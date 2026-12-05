"""Fail-closed tests for reading the reservation list and for the engine's use of it.
ALL XML here is SYNTHETIC (shaped from the screenshots' vocabulary); it is NOT a real dump of the app."""
import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

from src.config import Config
from src.db import DB
from src.engine import run_once
from src.models import *
from src.portal import PortalError
from src.reservation_reader import ReservationReadError, read_reservations
from src.scheduler import is_due, serve
from src.ui_parse import ReaderCfg, find_dates, parse_reservation_screen
from tests.fakes import FakePortal

REST = "الإقامة الجامعية زروقي ميمونة"
TODAY = date(2026, 12, 6)
NOW = datetime(2026, 12, 6, 0, 5, tzinfo=ZoneInfo("Africa/Algiers"))
RC = ReaderCfg()
TITLE = '<node text="حجوزاتي"/>'


def screen(body, title=TITLE):
    return f"<hierarchy>{title}{body}</hierarchy>"


CARD_SINGLE = lambda meal, d, rest=REST: f'<node text="{meal} {d} {rest}"/>'
CARD_SPLIT = lambda meal, d, rest=REST: (f'<node class="card"><node text="{meal}"/><node content-desc="{d}"/>'
                                         f'<node text="{rest}"/></node>')


def parse(xml, **kw):
    return parse_reservation_screen(xml, REST, kw.pop("rc", RC), **kw)


class TestParser(unittest.TestCase):
    def test_single_element_rows(self):
        p = parse(screen(CARD_SINGLE("الغداء", "2026-12-07") + CARD_SINGLE("العشاء", "2026-12-07")))
        self.assertTrue(p.confident, p.problems)
        self.assertEqual({(k.meal, k.restaurant) for k in p.rows}, {(Meal.LUNCH, REST), (Meal.DINNER, REST)})

    def test_date_meal_restaurant_in_separate_elements(self):
        p = parse(screen(CARD_SPLIT("الغداء", "2026-12-07") + CARD_SPLIT("فطور الصباح", "2026-12-08")))
        self.assertTrue(p.confident, p.problems)
        self.assertEqual({(k.date.day, k.meal) for k in p.rows}, {(7, Meal.LUNCH), (8, Meal.BREAKFAST)})
        self.assertTrue(all(k.restaurant == REST for k in p.rows))

    def test_arabic_indic_digits(self):
        p = parse(screen(CARD_SINGLE("الغداء", "٢٠٢٦-١٢-٠٧")))
        self.assertTrue(p.confident, p.problems)
        self.assertEqual(p.rows[0].date, date(2026, 12, 7))

    def test_unknown_restaurant_is_marked_unknown_not_assumed(self):
        p = parse(screen(CARD_SPLIT("الغداء", "2026-12-07", rest="مطعم آخر")))
        self.assertTrue(p.confident)
        self.assertEqual(p.rows[0].restaurant, "UNKNOWN")

    def test_empty_without_marker_is_NOT_confident(self):
        p = parse(screen(""))
        self.assertFalse(p.confident)
        self.assertTrue(any("empty-state" in x for x in p.problems))

    def test_empty_with_configured_marker_is_confident_and_empty(self):
        rc = ReaderCfg(empty_markers=["لا توجد حجوزات"])
        p = parse(screen('<node text="لا توجد حجوزات"/>'), rc=rc)
        self.assertTrue(p.confident)
        self.assertEqual(p.rows, [])

    def test_empty_marker_plus_rows_is_contradiction(self):
        rc = ReaderCfg(empty_markers=["لا توجد حجوزات"])
        p = parse(screen('<node text="لا توجد حجوزات"/>' + CARD_SINGLE("الغداء", "2026-12-07")), rc=rc)
        self.assertFalse(p.confident)

    def test_malformed_and_garbage_xml(self):
        for bad in ("<hierarchy><node", "", "   ", None, "not xml at all", 12345):
            p = parse(bad)
            self.assertFalse(p.confident, bad)
            self.assertTrue(p.problems)

    def test_wrong_screen_booking_screen_rejected(self):
        booking = ('<hierarchy><node text="اختر تاريخاً"/><node text="الغداء"/><node text="فطور الصباح"/>'
                   '<node text="العشاء"/><node text="تأكيد الحجز"/><node text="عرض حجوزاتي"/></hierarchy>')
        p = parse(booking)
        self.assertFalse(p.screen_ok)
        self.assertFalse(p.confident)

    def test_unrelated_screen_rejected(self):
        p = parse('<hierarchy><node text="الجدول الزمني"/></hierarchy>')
        self.assertFalse(p.screen_ok)

    def test_no_markers_configured_fails(self):
        p = parse(screen(CARD_SINGLE("الغداء", "2026-12-07")), rc=ReaderCfg(screen_markers=[]))
        self.assertFalse(p.confident)

    def test_error_marker_fails(self):
        p = parse(screen('<node text="خطأ في التحميل"/><node text="إعادة المحاولة"/>'))
        self.assertFalse(p.confident)

    def test_meal_without_date_header_layout_fails_closed(self):
        body = '<node text="2026-12-07"/><node text="الغداء"/><node text="العشاء"/>'
        p = parse(screen(body))
        self.assertFalse(p.confident)

    def test_row_with_two_dates_is_ambiguous(self):
        p = parse(screen(f'<node class="card"><node text="الغداء"/><node text="2026-12-07"/><node text="2026-12-01"/></node>'))
        self.assertFalse(p.confident)

    def test_row_with_two_meals_is_ambiguous(self):
        p = parse(screen('<node class="card"><node text="الغداء"/><node text="العشاء"/><node text="2026-12-07"/></node>'))
        self.assertFalse(p.confident)

    def test_incomplete_row_meal_only(self):
        p = parse(screen(CARD_SINGLE("الغداء", "2026-12-07") + '<node text="العشاء"/>'))
        self.assertFalse(p.confident)           # one good row does not excuse an unparsable one

    def test_incomplete_row_date_only(self):
        p = parse(screen(CARD_SINGLE("الغداء", "2026-12-07") + '<node text="2026-12-08"/>'))
        self.assertFalse(p.confident)

    def test_non_iso_dates_refused_until_configured(self):
        x = screen(CARD_SINGLE("الغداء", "07/12/2026"))
        self.assertFalse(parse(x).confident)
        p = parse(x, rc=ReaderCfg(date_format="DMY"))
        self.assertTrue(p.confident, p.problems)
        self.assertEqual(p.rows[0].date, date(2026, 12, 7))
        p2 = parse(x, rc=ReaderCfg(date_format="MDY"))
        self.assertEqual(p2.rows[0].date, date(2026, 7, 12))

    def test_invalid_dates(self):
        self.assertFalse(parse(screen(CARD_SINGLE("الغداء", "2026-13-45"))).confident)
        self.assertFalse(parse(screen(CARD_SINGLE("الغداء", "31/02/2026")), rc=ReaderCfg(date_format="DMY")).confident)

    def test_tolerant_mode_for_scroll_pages(self):
        body = CARD_SINGLE("الغداء", "2026-12-07") + '<node text="2026-12-08"/>'   # clipped row at the edge
        p = parse(screen(body), tolerant_attach=True, require_content=False)
        self.assertTrue(p.confident)
        self.assertTrue(p.notes)
        many = '<node text="العشاء"/><node text="الغداء"/>' + CARD_SINGLE("الغداء", "2026-12-07")
        self.assertFalse(parse(screen(many), tolerant_attach=True, require_content=False).confident)

    def test_duplicate_rows_collapsed(self):
        p = parse(screen(CARD_SINGLE("الغداء", "2026-12-07") * 2))
        self.assertEqual(len(p.rows), 1)


class TestReader(unittest.TestCase):
    def _reader(self, sources, scrollable=False, scrolls=(), rc=RC):
        it = iter(sources)
        last = {"v": None}
        def get():
            try:
                last["v"] = next(it)
            except StopIteration:
                pass
            return last["v"]
        sc = iter(scrolls)
        return lambda: read_reservations(get, lambda: next(sc), lambda: scrollable, lambda s: None, REST, rc)

    GOOD = screen(CARD_SINGLE("الغداء", "2026-12-07"))

    def test_stable_reads_ok(self):
        keys = self._reader([self.GOOD] * 5)()
        self.assertEqual([(k.date.day, k.meal) for k in keys], [(7, Meal.LUNCH)])

    def test_waits_through_loading_then_reads(self):
        loading = screen("")      # looks empty while loading: must NOT be accepted as empty list
        keys = self._reader([loading, loading, self.GOOD, self.GOOD, self.GOOD])()
        self.assertEqual(len(keys), 1)

    def test_partial_load_not_accepted_until_stable(self):
        a = screen(CARD_SINGLE("الغداء", "2026-12-07"))
        b = screen(CARD_SINGLE("الغداء", "2026-12-07") + CARD_SINGLE("العشاء", "2026-12-07"))
        keys = self._reader([a, b, b, b])()
        self.assertEqual(len(keys), 2)

    def test_never_readable_raises(self):
        for src in (screen(""), "<broken", "", self.GOOD.replace("حجوزاتي", "شيء")):
            with self.assertRaises(ReservationReadError):
                self._reader([src] * 20)()

    def test_flapping_never_stable_raises(self):
        a = screen(CARD_SINGLE("الغداء", "2026-12-07"))
        b = screen(CARD_SINGLE("العشاء", "2026-12-07"))
        with self.assertRaises(ReservationReadError):
            self._reader([a, b] * 10)()

    def test_scroll_pagination_merges_with_overlap(self):
        r = lambda m, d: CARD_SINGLE(m, d)
        p1 = screen(r("الغداء", "2026-12-07") + r("العشاء", "2026-12-07"))
        p2 = screen(r("العشاء", "2026-12-07") + r("الغداء", "2026-12-08"))
        p3 = screen(r("الغداء", "2026-12-08") + r("العشاء", "2026-12-08"))
        keys = self._reader([p1, p1, p2, p3], scrollable=True, scrolls=[True, False])()
        self.assertEqual(len(keys), 4)

    def test_scroll_gap_without_overlap_raises(self):
        r = lambda m, d: CARD_SINGLE(m, d)
        p1 = screen(r("الغداء", "2026-12-07"))
        p2 = screen(r("الغداء", "2026-12-20"))
        with self.assertRaises(ReservationReadError):
            self._reader([p1, p1, p2], scrollable=True, scrolls=[True, False])()

    def test_scroll_not_progressing_raises(self):
        p1 = screen(CARD_SINGLE("الغداء", "2026-12-07"))
        with self.assertRaises(ReservationReadError):
            self._reader([p1] * 20, scrollable=True, scrolls=[True] * 20)()

    def test_scroll_never_ends_raises(self):
        pages = [screen(CARD_SINGLE("الغداء", f"2026-12-{d:02d}") + CARD_SINGLE("العشاء", f"2026-12-{d:02d}")
                        + CARD_SINGLE("الغداء", f"2026-12-{d+1:02d}")) for d in range(1, 30)]
        pages = [pages[0]] + pages        # first page twice for stability
        rc = ReaderCfg(max_scrolls=3)
        with self.assertRaises(ReservationReadError):
            self._reader(pages, scrollable=True, scrolls=[True] * 20, rc=rc)()

    def test_scroll_gesture_failure_propagates(self):
        def boom(): raise PortalError("no scrollable")
        with self.assertRaises(PortalError):
            read_reservations(lambda: self.GOOD, boom, lambda: True, lambda s: None, REST, RC)

    def test_page_lost_during_scroll_raises(self):
        p1 = screen(CARD_SINGLE("الغداء", "2026-12-07"))
        with self.assertRaises(ReservationReadError):
            self._reader([p1, p1, "<hierarchy><node text='other'/></hierarchy>"], scrollable=True, scrolls=[True])()


class ReaderBackedPortal(FakePortal):
    """FakePortal whose reservation list goes through the REAL parser/reader (scripted XML)."""
    def __init__(self, xml_sequence, **kw):
        super().__init__(TODAY, days=1, **kw)
        self.xml = xml_sequence
        self.i = 0
    def get_my_reservations(self):
        def src():
            return self.xml[min(self.i, len(self.xml) - 1)]
        keys = read_reservations(src, lambda: False, lambda: False, lambda s: None, REST, RC)
        self.i += 1
        return ReservationList(True, keys)


def cfg(**kw):
    c = Config(restaurant=REST, dry_run=False, meals={"breakfast": False, "lunch": True, "dinner": False})
    for k, v in kw.items():
        setattr(c, k, v)
    return c


class TestEngineFailsClosed(unittest.TestCase):
    def _p(self, xmls, **kw):
        return ReaderBackedPortal(xmls, restaurants=(REST,), **kw)

    def test_unparsable_screen_aborts_and_never_submits(self):
        for bad in (screen(""), "<broken", "", screen('<node text="الغداء"/>')):
            p = self._p([bad] * 40)
            rep = run_once(p, cfg(), DB(), NOW)
            self.assertEqual(rep.status, "ABORTED", bad)
            self.assertEqual(p.confirm_calls, [])

    def test_parsed_existing_reservation_skips(self):
        good = screen(CARD_SPLIT("الغداء", "2026-12-06"))
        p = self._p([good] * 40)
        rep = run_once(p, cfg(), DB(), NOW)
        self.assertEqual(rep.items[0].outcome, Outcome.ALREADY_BOOKED)
        self.assertEqual(p.confirm_calls, [])

    def test_real_empty_list_with_marker_allows_booking_then_verifies(self):
        rc_empty = screen('<node text="لا توجد حجوزات"/>')
        rc_after = screen(CARD_SPLIT("الغداء", "2026-12-06"))
        global RC
        saved, RC = RC, ReaderCfg(empty_markers=["لا توجد حجوزات"])
        try:
            p = self._p([rc_empty, rc_after])   # indexed per read: before submit / after submit
            rep = run_once(p, cfg(), DB(), NOW)
            self.assertEqual(rep.items[0].outcome, Outcome.VERIFIED)
            self.assertEqual(len(p.confirm_calls), 1)
        finally:
            RC = saved

    def test_incomplete_flag_aborts(self):
        class P(FakePortal):
            def get_my_reservations(s): return ReservationList(False, [], ["half parsed"])
        p = P(TODAY, days=1)
        rep = run_once(p, cfg(), DB(), NOW)
        self.assertEqual(rep.status, "ABORTED")
        self.assertIn("half parsed", rep.error)
        self.assertEqual(p.confirm_calls, [])

    def test_portal_error_during_initial_read_aborts(self):
        class P(FakePortal):
            def get_my_reservations(s): raise ReservationReadError("nope")
        p = P(TODAY, days=1)
        self.assertEqual(run_once(p, cfg(), DB(), NOW).status, "ABORTED")
        self.assertEqual(p.confirm_calls, [])

    def test_unreadable_verification_is_uncertain_and_halts_later_items(self):
        class P(FakePortal):
            n = 0
            def get_my_reservations(s):
                s.n += 1
                if s.n >= 2: raise ReservationReadError("cannot verify")
                return super().get_my_reservations()
        p = P(TODAY, days=2, restaurants=(REST,))
        rep = run_once(p, cfg(), DB(), NOW)
        self.assertEqual(len(p.confirm_calls), 1)
        self.assertEqual(rep.items[0].outcome, Outcome.UNCERTAIN)
        self.assertEqual(rep.items[1].outcome, Outcome.FAILED)
        self.assertIn("not attempted", rep.items[1].detail)

    def test_uncertain_submission_halts_remaining_submissions(self):
        p = FakePortal(TODAY, days=1, confirm_mode="ambiguous_not_added")
        rep = run_once(p, Config(restaurant="R1", dry_run=False), DB(), NOW)
        self.assertEqual(len(p.confirm_calls), 1)
        self.assertEqual(sum(i.outcome is Outcome.UNCERTAIN for i in rep.items), 1)
        self.assertEqual(sum(i.outcome is Outcome.FAILED for i in rep.items), 2)

    def test_dry_run_preserved_with_real_reader(self):
        good = screen(CARD_SPLIT("العشاء", "2026-12-06"))
        p = self._p([good] * 40)
        rep = run_once(p, cfg(dry_run=True), DB(), NOW)
        self.assertEqual(p.confirm_calls, [])
        self.assertEqual(rep.items[0].outcome, Outcome.WOULD_BOOK)

    def test_empty_or_implausible_date_window_aborts(self):
        class Empty(FakePortal):
            def get_available_dates(s, t): return []
        class Far(FakePortal):
            def get_available_dates(s, t): return [DateOption(date(2027, 3, 1), True)]
        class Past(FakePortal):
            def get_available_dates(s, t): return [DateOption(date(2026, 11, 1), True)]
        for cls in (Empty, Far, Past):
            p = cls(TODAY, days=1)
            self.assertEqual(run_once(p, Config(restaurant="R1", dry_run=False), DB(), NOW).status, "ABORTED", cls)
            self.assertEqual(p.confirm_calls, [])


class TestSchedulerLoopSafety(unittest.TestCase):
    Z = ZoneInfo("Africa/Algiers")

    def _clock(self):
        from datetime import timedelta
        c = {"t": datetime(2026, 12, 6, 0, 4, tzinfo=self.Z)}
        return c, lambda: c["t"], lambda s: c.__setitem__("t", c["t"] + timedelta(seconds=s))

    def test_login_failure_not_retried_in_a_loop(self):
        db, calls = DB(), []
        c = Config(restaurant="R", max_attempts=3, backoff_seconds=1)
        clock, now, sleep = self._clock()
        def runner():
            calls.append(1)
            rid = db.start_run("2026-12-06", "x"); db.finish_run(rid, "LOGIN_FAILED", "")
            class R_: status = "LOGIN_FAILED"; error = ""
            return R_()
        serve(c, db, runner, now_fn=now, sleep=sleep, max_loops=500)
        self.assertEqual(len(calls), 1)

    def test_runner_exception_is_bounded_not_hot_loop(self):
        db, calls = DB(), []
        c = Config(restaurant="R", max_attempts=3, backoff_seconds=1)
        clock, now, sleep = self._clock()
        def runner():
            calls.append(1); raise RuntimeError("appium not running")
        serve(c, db, runner, now_fn=now, sleep=sleep, max_loops=500)
        self.assertLessEqual(len(calls), 3)
        self.assertGreaterEqual(len(calls), 1)

    def test_aborted_runs_use_bounded_attempts(self):
        db, calls = DB(), []
        c = Config(restaurant="R", max_attempts=3, backoff_seconds=1)
        clock, now, sleep = self._clock()
        def runner():
            calls.append(1)
            rid = db.start_run("2026-12-06", "x"); db.finish_run(rid, "ABORTED", "boom")
            class R_: status = "ABORTED"; error = "boom"
            return R_()
        serve(c, db, runner, now_fn=now, sleep=sleep, max_loops=500)
        self.assertEqual(len(calls), 3)

    def test_crashed_running_run_counts_as_attempt(self):
        db = DB()
        for _ in range(3):
            db.start_run("2026-12-06", "x")      # left RUNNING (process died)
        self.assertFalse(is_due(datetime(2026, 12, 6, 3, 0, tzinfo=self.Z), "00:05", "Africa/Algiers", 6, db, 3))


if __name__ == "__main__":
    unittest.main()
