import unittest
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from src.config import Config
from src.db import DB
from src.dates import resolve_day
from src.engine import run_once
from src.models import *
from src.scheduler import next_run, run_with_retries, serve, should_catch_up
from src.ui_parse import parse_date_chips
from tests.fakes import FakePortal

TODAY = date(2026, 12, 6)
NOW = datetime(2026, 12, 6, 0, 5, tzinfo=ZoneInfo("Africa/Algiers"))
R = "R1"


def cfg(**kw):
    c = Config(restaurant=R, dry_run=False)
    for k, v in kw.items():
        setattr(c, k, v)
    return c


def outcomes(rep):
    return {(i.key.date, i.key.meal): i.outcome for i in rep.items}


class TestBooking(unittest.TestCase):
    def test_1_already_booked_skipped(self):
        p = FakePortal(TODAY, days=1, reservations={(TODAY, R, Meal.LUNCH)})
        rep = run_once(p, cfg(meals={"breakfast": False, "lunch": True, "dinner": False}), DB(), NOW)
        self.assertEqual(outcomes(rep)[(TODAY, Meal.LUNCH)], Outcome.ALREADY_BOOKED)
        self.assertEqual(p.confirm_calls, [])

    def test_2_missing_meal_booked_and_only_missing(self):
        p = FakePortal(TODAY, days=1, reservations={(TODAY, R, Meal.LUNCH)})
        rep = run_once(p, cfg(), DB(), NOW)
        o = outcomes(rep)
        self.assertEqual(o[(TODAY, Meal.BREAKFAST)], Outcome.VERIFIED)
        self.assertEqual(o[(TODAY, Meal.DINNER)], Outcome.VERIFIED)
        self.assertEqual(o[(TODAY, Meal.LUNCH)], Outcome.ALREADY_BOOKED)
        self.assertEqual(len(p.confirm_calls), 2)
        self.assertEqual(rep.status, "COMPLETED")

    def test_respects_meal_preferences(self):
        p = FakePortal(TODAY, days=1)
        run_once(p, cfg(meals={"breakfast": False, "lunch": True, "dinner": False}), DB(), NOW)
        self.assertEqual([c[2] for c in p.confirm_calls], [Meal.LUNCH])

    def test_3_ineligible_date_and_meal_skipped(self):
        p = FakePortal(TODAY, days=3, enabled_dates={TODAY + timedelta(days=1)},
                       disabled_meals={(TODAY + timedelta(days=1), Meal.DINNER)})
        rep = run_once(p, cfg(), DB(), NOW)
        o = outcomes(rep)
        self.assertEqual(o[(TODAY, Meal.LUNCH)], Outcome.NOT_ELIGIBLE)
        self.assertEqual(o[(TODAY + timedelta(days=1), Meal.DINNER)], Outcome.NOT_ELIGIBLE)
        self.assertEqual(o[(TODAY + timedelta(days=1), Meal.LUNCH)], Outcome.VERIFIED)
        self.assertEqual(len(p.confirm_calls), 2)

    def test_4_failed_login_prevents_booking(self):
        for st, status in ((LoginState.FAILED, "LOGIN_FAILED"), (LoginState.HUMAN_REQUIRED, "HUMAN_REQUIRED")):
            p = FakePortal(TODAY, login=st)
            rep = run_once(p, cfg(), DB(), NOW)
            self.assertEqual(rep.status, status)
            self.assertFalse(p.opened)
            self.assertEqual(p.confirm_calls, [])
            self.assertTrue(p.shots)

    def test_5_ambiguous_submission_never_duplicates(self):
        db = DB()
        p = FakePortal(TODAY, days=1, confirm_mode="ambiguous_not_added")
        c = cfg(meals={"breakfast": False, "lunch": True, "dinner": False})
        rep1 = run_once(p, c, db, NOW)
        self.assertEqual(outcomes(rep1)[(TODAY, Meal.LUNCH)], Outcome.UNCERTAIN)
        rep2 = run_once(p, c, db, NOW)           # next run: still absent in app
        rep3 = run_once(p, c, db, NOW)
        self.assertEqual(len(p.confirm_calls), 1)
        self.assertEqual(outcomes(rep3)[(TODAY, Meal.LUNCH)], Outcome.UNCERTAIN)
        self.assertEqual(rep1.status, "COMPLETED_WITH_ISSUES")

    def test_ambiguous_but_visible_is_verified(self):
        p = FakePortal(TODAY, days=1, confirm_mode="ambiguous_added")
        rep = run_once(p, cfg(meals={"breakfast": True, "lunch": False, "dinner": False}), DB(), NOW)
        self.assertEqual(rep.items[0].outcome, Outcome.VERIFIED)

    def test_crash_after_click_blocks_resubmission(self):
        db = DB()
        p = FakePortal(TODAY, days=1, confirm_mode="raise")
        c = cfg(meals={"breakfast": True, "lunch": False, "dinner": False})
        self.assertEqual(run_once(p, c, db, NOW).items[0].outcome, Outcome.UNCERTAIN)
        run_once(p, c, db, NOW)
        self.assertEqual(len(p.confirm_calls), 1)

    def test_6_verified_stored_in_sqlite(self):
        db = DB()
        p = FakePortal(TODAY, days=1)
        run_once(p, cfg(meals={"breakfast": False, "lunch": True, "dinner": False}), db, NOW)
        row = db.get(Key(TODAY, R, Meal.LUNCH))
        self.assertEqual(row["status"], "VERIFIED")
        self.assertIsNotNone(row["submitted_at"])
        self.assertIsNotNone(row["verified_at"])

    def test_7_restart_does_not_duplicate(self):
        import tempfile, os
        path = os.path.join(tempfile.mkdtemp(), "t.db")
        p = FakePortal(TODAY, days=2)
        run_once(p, cfg(), DB(path), NOW)
        n = len(p.confirm_calls)
        run_once(p, cfg(), DB(path), NOW)        # "restart": new DB connection, same app state
        self.assertEqual(len(p.confirm_calls), n)
        # even with a stale/empty app view but DB says VERIFIED -> no blind resubmit
        p2 = FakePortal(TODAY, days=2)
        rep = run_once(p2, cfg(), DB(path), NOW)
        self.assertEqual(p2.confirm_calls, [])
        self.assertTrue(all(i.outcome is Outcome.UNCERTAIN for i in rep.items))

    def test_8_window_shift_adapts(self):
        db = DB()
        p = FakePortal(TODAY, days=3)
        run_once(p, cfg(), db, NOW)
        tomorrow = TODAY + timedelta(days=1)
        p.today = tomorrow
        p.window = [tomorrow + timedelta(days=i) for i in range(3)]   # app rolls forward
        n = len(p.confirm_calls)
        rep = run_once(p, cfg(), db, NOW + timedelta(days=1))
        new_day = tomorrow + timedelta(days=2)
        booked = {c[0] for c in p.confirm_calls[n:]}
        self.assertEqual(booked, {new_day})
        self.assertEqual(len(p.confirm_calls) - n, 3)

    def test_9_wrong_restaurant_not_touched(self):
        p = FakePortal(TODAY, days=1, reservations={(TODAY, "R2", Meal.LUNCH)})
        rep = run_once(p, cfg(meals={"breakfast": False, "lunch": True, "dinner": False}), DB(), NOW)
        self.assertEqual(rep.items[0].outcome, Outcome.CONFLICT)
        self.assertEqual(p.confirm_calls, [])
        # booking always uses configured restaurant
        p = FakePortal(TODAY, days=1)
        run_once(p, cfg(meals={"breakfast": True, "lunch": False, "dinner": False}), DB(), NOW)
        self.assertEqual(p.confirm_calls[0][1], R)

    def test_unknown_restaurant_in_dropdown_fails_safely(self):
        p = FakePortal(TODAY, days=1, restaurants=("Other",))
        rep = run_once(p, cfg(), DB(), NOW)
        self.assertTrue(all(i.outcome is Outcome.FAILED for i in rep.items))
        self.assertEqual(p.confirm_calls, [])

    def test_10_network_failure_safe(self):
        for where in ("dates", "list"):
            p = FakePortal(TODAY, fail_at=where)
            rep = run_once(p, cfg(), DB(), NOW)
            self.assertEqual(rep.status, "ABORTED")
            self.assertEqual(p.confirm_calls, [])
            self.assertIn("aborted", p.shots)

    def test_network_failure_during_verification_is_uncertain(self):
        class P(FakePortal):
            n = 0
            def get_my_reservations(s):
                s.n += 1
                if s.n >= 2: raise ConnectionError("x")
                return super().get_my_reservations()
        p = P(TODAY, days=1)
        rep = run_once(p, cfg(meals={"breakfast": True, "lunch": False, "dinner": False}), DB(), NOW)
        self.assertEqual(rep.items[0].outcome, Outcome.UNCERTAIN)

    def test_dry_run_never_confirms(self):
        p = FakePortal(TODAY, days=3)
        rep = run_once(p, cfg(dry_run=True), DB(), NOW)
        self.assertEqual(p.confirm_calls, [])
        self.assertEqual(rep.status, "DRY_RUN")
        self.assertTrue(all(i.outcome is Outcome.WOULD_BOOK for i in rep.items))

    def test_retries_only_for_aborted(self):
        calls = []
        class Rep:  # minimal
            def __init__(s, st): s.status, s.error = st, ""
        seq = iter(["ABORTED", "ABORTED", "COMPLETED"])
        r = run_with_retries(lambda: (calls.append(1), Rep(next(seq)))[1], 3, 0, sleep=lambda s: None)
        self.assertEqual((r.status, len(calls)), ("COMPLETED", 3))


class TestScheduler(unittest.TestCase):
    def test_next_run_uses_algiers_tz(self):
        utc = datetime(2026, 12, 5, 22, 0, tzinfo=timezone.utc)        # 23:00 Algiers
        n = next_run(utc, "00:05", "Africa/Algiers")
        self.assertEqual(n.isoformat(), "2026-12-06T00:05:00+01:00")
        after = datetime(2026, 12, 5, 23, 5, tzinfo=timezone.utc)      # 00:05 Algiers exactly
        self.assertEqual(next_run(after, "00:05", "Africa/Algiers").date(), date(2026, 12, 7))

    def test_catch_up_rules(self):
        db = DB()
        z = ZoneInfo("Africa/Algiers")
        cu = lambda t: should_catch_up(t, "00:05", "Africa/Algiers", 6, db, 3)
        self.assertFalse(cu(datetime(2026, 12, 6, 0, 1, tzinfo=z)))
        self.assertTrue(cu(datetime(2026, 12, 6, 3, 0, tzinfo=z)))
        self.assertFalse(cu(datetime(2026, 12, 6, 9, 0, tzinfo=z)))
        rid = db.start_run("2026-12-06", "x"); db.finish_run(rid, "COMPLETED", "")
        self.assertFalse(cu(datetime(2026, 12, 6, 3, 0, tzinfo=z)))

    def test_serve_fires_once_at_slot_and_not_again(self):
        db = DB(); c = cfg()
        z = ZoneInfo("Africa/Algiers")
        clock = {"t": datetime(2026, 12, 5, 23, 59, tzinfo=z)}
        runs = []
        def runner():
            rid = db.start_run("2026-12-06", "x"); db.finish_run(rid, "COMPLETED", "")
            runs.append(clock["t"])
            class R_: status = "COMPLETED"; error = ""
            return R_()
        def sleep(s): clock["t"] += timedelta(seconds=s)
        serve(c, db, runner, now_fn=lambda: clock["t"], sleep=sleep, max_loops=40)
        self.assertEqual(len(runs), 1)
        self.assertGreaterEqual(runs[0], datetime(2026, 12, 6, 0, 5, tzinfo=z))


class TestDatesAndParsing(unittest.TestCase):
    def test_resolve_day_month_boundary(self):
        self.assertEqual(resolve_day(1, date(2026, 12, 30)), date(2027, 1, 1))
        self.assertEqual(resolve_day(6, TODAY, weekday=6), date(2026, 12, 6))  # Sunday
        with self.assertRaises(ValueError):
            resolve_day(6, TODAY, weekday=0)

    # NOTE: XML below is SYNTHETIC (shaped like the screenshots), not a real dump.
    CHIPS = """<hierarchy><node text="أحد&#10;6" enabled="true"/><node content-desc="إثنين 7" enabled="true"/>
    <node text="ثلاثاء&#10;8" enabled="false"/><node text="اختر تاريخاً"/></hierarchy>"""

    def test_parse_date_chips(self):
        o = parse_date_chips(self.CHIPS, TODAY)
        self.assertEqual([(x.date.day, x.enabled) for x in o], [(6, True), (7, True), (8, False)])

    def test_norm_arabic(self):
        self.assertEqual(norm("الإقامة  الجامعية"), norm("الاقامة الجامعية"))


class TestConfigDb(unittest.TestCase):
    def test_config_validation(self):
        self.assertTrue(Config(restaurant="MY_SELECTED_RESTAURANT").validate())
        self.assertFalse(Config(restaurant="X").validate())

    def test_yaml_loads(self):
        from src.config import load_config
        c = load_config()
        self.assertIsInstance(c.dry_run, bool)
        self.assertEqual((c.time, c.timezone), ("00:05", "Africa/Algiers"))

    def test_clear_uncertain(self):
        db = DB(); k = Key(TODAY, R, Meal.LUNCH)
        db.begin_submit(k); self.assertEqual(db.clear_uncertain(), 1); self.assertIsNone(db.get(k))

    def test_report_format(self):
        from src.report import format_report
        p = FakePortal(TODAY, days=1)
        out = format_report(run_once(p, cfg(), DB(), NOW))
        self.assertIn("Verified reservations", out); self.assertIn("Status: COMPLETED", out)

    def test_cli_history_prints_all_rows(self):
        import io, os, tempfile
        from contextlib import redirect_stdout
        from src.main import main
        tmp = tempfile.mkdtemp()
        db_path = os.path.join(tmp, "bot.db")
        cfg_path = os.path.join(tmp, "settings.yaml")
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write(f'restaurant: "{R}"\n')
        db = DB(db_path)
        db.set_status(Key(TODAY, R, Meal.BREAKFAST), "SEEN", "found")
        db.set_status(Key(TODAY, R, Meal.LUNCH), "VERIFIED", "ok")
        db.close()
        from unittest.mock import patch
        buf = io.StringIO()
        real_load = __import__("src.config", fromlist=["load_config"]).load_config
        def load_tmp(p=None):
            c = real_load(p)
            c.db_path = db_path
            return c
        with patch("src.main.load_config", side_effect=load_tmp), patch("src.main.setup_logging"), redirect_stdout(buf):
            rc = main(["--config", cfg_path, "history"])
        self.assertEqual(rc, 0)
        lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 2)


if __name__ == "__main__":
    unittest.main()
