"""Reservation engine. The app is the source of truth; SQLite is an extra safety net.
Golden rules: (1) never submit unless the existing-reservation list was read confidently,
(2) never resubmit a key whose previous submission is unresolved, (3) stop submitting after
any unresolved submission in the same run."""
from __future__ import annotations
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import Config
from .db import DB
from .models import ItemResult, Key, LoginState, MealState, Outcome, RunReport, SubmitResult
from .portal import Portal

log = logging.getLogger("engine")
MAX_WINDOW_DAYS = 14   # the app shows ~3 days; anything far beyond means the chips were misread


def _keyset(rl):
    return {k.nkey() for k in rl.items}


def run_once(portal: Portal, cfg: Config, db: DB, now: datetime) -> RunReport:
    tz = ZoneInfo(cfg.timezone)
    local_now = now.astimezone(tz)
    rep = RunReport(local_now.date(), local_now, cfg.restaurant, cfg.dry_run)
    rid = db.start_run(local_now.date().isoformat(), local_now.isoformat(timespec="seconds"))
    try:
        _run(portal, cfg, db, rep)
        if rep.status == "RUNNING":
            bad = any(i.outcome in (Outcome.FAILED, Outcome.UNCERTAIN) for i in rep.items)
            rep.status = "DRY_RUN" if cfg.dry_run else ("COMPLETED_WITH_ISSUES" if bad else "COMPLETED")
    except Exception as e:  # any pre-submission failure aborts the whole run: nothing is booked
        rep.status = "ABORTED"
        rep.error = f"{type(e).__name__}: {str(e)[:300]}"
        log.exception("run aborted")
        _safe_shot(portal, "aborted")
    db.finish_run(rid, rep.status, rep.error)
    return rep


def _safe_shot(portal, label):
    try:
        portal.screenshot(label)
    except Exception:
        log.warning("screenshot failed")


def _run(portal: Portal, cfg: Config, db: DB, rep: RunReport):
    st = portal.ensure_logged_in()
    if st is LoginState.FAILED:
        rep.status, rep.error = "LOGIN_FAILED", "Login failed; booking skipped."
        _safe_shot(portal, "login_failed")
        return
    if st is LoginState.HUMAN_REQUIRED:
        rep.status, rep.error = "HUMAN_REQUIRED", "Human verification (CAPTCHA/OTP) needed; please act manually."
        _safe_shot(portal, "human_required")
        return

    portal.open_catering()
    raw = portal.get_available_dates(rep.run_date)
    if not raw:
        raise RuntimeError("no dates found in the app's date selector (UI misread?)")
    if any(o.date > rep.run_date + timedelta(days=MAX_WINDOW_DAYS) for o in raw):
        raise RuntimeError("date window looks implausible (dates too far ahead); refusing to book")
    window = [o for o in raw if o.date >= rep.run_date]
    if not window:
        raise RuntimeError("every date shown by the app is in the past (UI misread?)")

    existing = portal.get_my_reservations()   # may raise -> whole run aborted, nothing submitted
    if not existing.complete:
        raise RuntimeError("reservation list not confidently read: " + "; ".join(existing.problems or ["incomplete"]))
    ex_keys = _keyset(existing)
    ex_dm = {(k.date, k.meal) for k in existing.items}
    state = {"halt": False}

    for opt in sorted(window, key=lambda o: o.date):
        for meal in cfg.wanted_meals:
            key = Key(opt.date, cfg.restaurant, meal)
            res = _one(portal, cfg, db, key, opt.enabled, ex_keys, ex_dm, state)
            log.info("%s %s %s -> %s %s", key.date, key.restaurant, meal.value, res.outcome.value, res.detail)
            rep.items.append(res)


def _one(portal, cfg, db, key, date_enabled, ex_keys, ex_dm, state) -> ItemResult:
    R = lambda o, d="": ItemResult(key, o, d)
    if not date_enabled:
        return R(Outcome.NOT_ELIGIBLE, "date not selectable in the app")
    if key.nkey() in ex_keys:
        if not db.get(key):
            db.set_status(key, "SEEN", "found in app")
        return R(Outcome.ALREADY_BOOKED)
    if (key.date, key.meal) in ex_dm:
        return R(Outcome.CONFLICT, "already reserved at a DIFFERENT (or unrecognised) restaurant; not touching it")

    prior = db.get(key)
    if prior is not None and prior["status"] in ("SUBMITTING", "UNCERTAIN", "VERIFIED"):
        db.set_status(key, "UNCERTAIN", "db/app discrepancy", "app list does not show it")
        return R(Outcome.UNCERTAIN, f"DB={prior['status']} but app does not list it; not resubmitting "
                                    "(check manually, then run `clear-uncertain`)")
    if state["halt"]:
        return R(Outcome.FAILED, "not attempted: an earlier submission in this run is unresolved")

    try:
        portal.select_date(key.date)
        if not portal.select_restaurant(cfg.restaurant):
            return R(Outcome.FAILED, "restaurant not found in dropdown")
        ms = portal.meal_state(key.meal)
    except Exception as e:
        return R(Outcome.FAILED, f"UI error before submit: {type(e).__name__}: {str(e)[:120]}")
    if ms is MealState.MISSING:
        return R(Outcome.FAILED, "meal button not found")
    if ms is MealState.DISABLED:
        return R(Outcome.NOT_ELIGIBLE, "meal not selectable (deadline passed or not open yet)")
    if cfg.dry_run:
        return R(Outcome.WOULD_BOOK, "dry-run: confirm NOT pressed")

    try:
        portal.select_meal(key.meal)
    except Exception as e:
        return R(Outcome.FAILED, f"could not select meal: {type(e).__name__}: {str(e)[:120]}")

    db.begin_submit(key)          # persisted BEFORE the click
    try:
        res = portal.confirm()
    except Exception as e:        # unknown whether the click registered
        db.set_status(key, "UNCERTAIN", "confirm raised", f"{type(e).__name__}: {e}")
        _safe_shot(portal, "confirm_error")
        state["halt"] = True
        return R(Outcome.UNCERTAIN, "error during confirm; will not resubmit")
    try:
        after = portal.get_my_reservations()
    except Exception as e:
        db.set_status(key, "UNCERTAIN", res.value, f"verify failed: {type(e).__name__}")
        state["halt"] = True
        return R(Outcome.UNCERTAIN, "could not verify; will not resubmit")
    if after.complete and key.nkey() in _keyset(after):
        db.set_status(key, "VERIFIED", res.value)
        ex_keys.add(key.nkey()); ex_dm.add((key.date, key.meal))
        return R(Outcome.VERIFIED)
    if res is SubmitResult.REJECTED and after.complete:
        db.set_status(key, "REJECTED", "rejected by app")
        return R(Outcome.NOT_ELIGIBLE, "app rejected the booking")
    db.set_status(key, "UNCERTAIN", res.value, "not visible in reservation list after submit")
    _safe_shot(portal, "unverified")
    state["halt"] = True
    return R(Outcome.UNCERTAIN, "submitted but not visible in my reservations")
