from __future__ import annotations
import logging, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

log = logging.getLogger("scheduler")


def _hm(hhmm):
    h, m = hhmm.split(":")
    return int(h), int(m)


def next_run(now: datetime, hhmm: str, tz: str) -> datetime:
    z = ZoneInfo(tz)
    n = now.astimezone(z)
    h, m = _hm(hhmm)
    t = n.replace(hour=h, minute=m, second=0, microsecond=0)
    return t if t > n else t + timedelta(days=1)


def is_due(now: datetime, hhmm: str, tz: str, grace_hours: int, db, max_attempts: int) -> bool:
    """Due = today's slot has passed, we are inside the grace window, and the day is not settled.
    Covers both the normal 00:05 trigger and catch-up after sleep/restart. Bounded: a day is
    settled after any terminal run, or after max_attempts aborted/crashed runs."""
    n = now.astimezone(ZoneInfo(tz))
    h, m = _hm(hhmm)
    slot = n.replace(hour=h, minute=m, second=0, microsecond=0)
    return slot <= n <= slot + timedelta(hours=grace_hours) and not db.day_settled(n.date().isoformat(), max_attempts)


should_catch_up = is_due  # backwards-compatible alias


def run_with_retries(runner, max_attempts: int, backoff: float, sleep=time.sleep):
    """Retry only ABORTED runs (nothing was submitted without a DB record, so this is safe)."""
    rep = None
    for attempt in range(1, max_attempts + 1):
        rep = runner()
        if rep.status != "ABORTED":
            break
        log.warning("attempt %d aborted: %s", attempt, rep.error)
        if attempt < max_attempts:
            sleep(backoff)
    return rep


def serve(cfg, db, runner, now_fn=lambda: datetime.now(timezone.utc), sleep=time.sleep, max_loops=None):
    loops = 0
    while max_loops is None or loops < max_loops:
        loops += 1
        now = now_fn()
        if is_due(now, cfg.time, cfg.timezone, cfg.catch_up_grace_hours, db, cfg.max_attempts):
            try:
                run_with_retries(runner, cfg.max_attempts, cfg.backoff_seconds, sleep)
            except Exception as e:
                # e.g. Appium not running / bad config before the engine could record anything:
                # record the attempt ourselves so this can never become a hot loop.
                log.exception("runner crashed")
                local = now.astimezone(ZoneInfo(cfg.timezone))
                rid = db.start_run(local.date().isoformat(), local.isoformat(timespec="seconds"))
                db.finish_run(rid, "ABORTED", f"{type(e).__name__}: {str(e)[:200]}")
                sleep(cfg.backoff_seconds)
            continue
        nxt = next_run(now, cfg.time, cfg.timezone)
        log.debug("next run at %s", nxt.isoformat())
        sleep(min(max(1.0, (nxt - now).total_seconds()), 60))  # wake every minute: survives sleep/clock jumps
