"""Fail-closed tests for reading the reservation list and for the engine's use of it.
ALL XML here is SYNTHETIC (shaped from the screenshots' vocabulary); it is NOT a real dump of the app."""
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.config import Config
from src.db import DB
from src.engine import run_once
from src.models import *
from src.portal import PortalError
from src.reservation_reader import ReservationReadError, read_reservations
from src.scheduler import is_due, serve
from src.ui_parse import ReaderCfg, find_dates, parse_date_chips, parse_reservation_screen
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

    def test_arabic_textual_dates_resolved_with_explicit_today(self):
        ref = date(2026, 12, 5)
        self.assertEqual(find_dates("السبت 5 ديسمبر", today=ref), ([date(2026, 12, 5)], []))
        self.assertEqual(find_dates("الأحد 6 ديسمبر", today=ref), ([date(2026, 12, 6)], []))
        self.assertEqual(find_dates("الأحد 6 ديسمبر", today=date(2026, 12, 6)), ([date(2026, 12, 6)], []))
        self.assertEqual(find_dates("السبت 5 ديسمبر", today=date(2026, 12, 6)), ([date(2026, 12, 5)], []))

        xml = screen(CARD_SPLIT("الغداء", "السبت 5 ديسمبر") + CARD_SPLIT("العشاء", "الأحد 6 ديسمبر"))
        p = parse(xml, today=ref)
        self.assertTrue(p.confident, p.problems)
        self.assertEqual(
            {(k.date, k.meal, k.restaurant) for k in p.rows},
            {(date(2026, 12, 5), Meal.LUNCH, REST), (date(2026, 12, 6), Meal.DINNER, REST)},
        )

    def test_arabic_textual_dates_preserve_iso_dmy_mdy_and_digits(self):
        ref = date(2026, 12, 5)
        # Arabic-Indic and Persian digits
        self.assertEqual(find_dates("السبت ٥ ديسمبر", today=ref), ([date(2026, 12, 5)], []))
        self.assertEqual(find_dates("الأحد ۶ ديسمبر", today=ref), ([date(2026, 12, 6)], []))
        self.assertEqual(find_dates("الثلاثاء ١٥ ديسمبر", today=ref), ([date(2026, 12, 15)], []))
        self.assertEqual(find_dates("الثلاثاء ۱۵ ديسمبر", today=ref), ([date(2026, 12, 15)], []))
        self.assertEqual(find_dates("الأحد ۰۶ ديسمبر", today=ref), ([date(2026, 12, 6)], []))

        # Diacritics, bidi marks, Arabic comma, and embedded text
        self.assertEqual(find_dates("\u200fالسَّبت، ٥ دِيسَمبِر", today=ref), ([date(2026, 12, 5)], []))
        # Residence name containing historical date without weekday does not false-trigger
        xml = screen(CARD_SINGLE("الغداء", "السبت 5 ديسمبر", rest="الإقامة الجامعية 19 مايو 1956"))
        p = parse_reservation_screen(xml, "الإقامة الجامعية 19 مايو 1956", RC, today=ref)
        self.assertTrue(p.confident, p.problems)
        self.assertEqual(p.rows[0].date, date(2026, 12, 5))

        # Existing ISO, DMY, and MDY remain unchanged (and Arabic works under all fmt settings)
        self.assertEqual(find_dates("2026-12-07"), ([date(2026, 12, 7)], []))
        self.assertEqual(find_dates("٢٠٢٦-١٢-٠٧"), ([date(2026, 12, 7)], []))
        d_slash, probs_slash = find_dates("07/12/2026", "ISO")
        self.assertEqual(d_slash, [])
        self.assertTrue(probs_slash)
        self.assertEqual(find_dates("07/12/2026", "DMY"), ([date(2026, 12, 7)], []))
        self.assertEqual(find_dates("07/12/2026", "MDY"), ([date(2026, 7, 12)], []))
        self.assertEqual(find_dates("۰۷/۱۲/۲۰۲۶", "DMY"), ([date(2026, 12, 7)], []))
        for fmt in ("ISO", "DMY", "MDY"):
            self.assertEqual(find_dates("السبت 5 ديسمبر", fmt=fmt, today=ref), ([date(2026, 12, 5)], []))
        self.assertEqual(find_dates("السبت 2026-12-05", today=ref), ([date(2026, 12, 5)], []))

    def test_arabic_dates_month_and_year_boundaries(self):
        # Month boundary forward & backward
        self.assertEqual(find_dates("الإثنين 30 نوفمبر", today=date(2026, 11, 29)), ([date(2026, 11, 30)], []))
        self.assertEqual(find_dates("الثلاثاء 1 ديسمبر", today=date(2026, 11, 29)), ([date(2026, 12, 1)], []))
        self.assertEqual(find_dates("الإثنين 30 نوفمبر", today=date(2026, 12, 1)), ([date(2026, 11, 30)], []))

        # Year boundary forward & backward (MSA and Algerian month names)
        self.assertEqual(find_dates("الخميس 31 ديسمبر", today=date(2026, 12, 30)), ([date(2026, 12, 31)], []))
        self.assertEqual(find_dates("الجمعة 1 يناير", today=date(2026, 12, 30)), ([date(2027, 1, 1)], []))
        self.assertEqual(find_dates("الجمعة 1 جانفي", today=date(2026, 12, 30)), ([date(2027, 1, 1)], []))
        self.assertEqual(find_dates("السبت 2 يناير", today=date(2026, 12, 30)), ([date(2027, 1, 2)], []))
        self.assertEqual(find_dates("الخميس 31 ديسمبر", today=date(2027, 1, 1)), ([date(2026, 12, 31)], []))

        # Leap-year vs non-leap-year February boundary
        self.assertEqual(find_dates("الثلاثاء 29 فبراير", today=date(2028, 2, 28)), ([date(2028, 2, 29)], []))
        self.assertEqual(find_dates("الأربعاء 1 مارس", today=date(2028, 2, 28)), ([date(2028, 3, 1)], []))
        bad_leap, probs_leap = find_dates("الأحد 29 فبراير", today=date(2026, 2, 28))
        self.assertEqual(bad_leap, [])
        self.assertTrue(probs_leap)

        # All Algerian / MSA month names resolve consistently
        self.assertEqual(find_dates("الأحد 5 أفريل", today=date(2026, 4, 4)), ([date(2026, 4, 5)], []))
        self.assertEqual(find_dates("الأحد 5 أبريل", today=date(2026, 4, 4)), ([date(2026, 4, 5)], []))
        self.assertEqual(find_dates("الأحد 5 جويلية", today=date(2026, 7, 4)), ([date(2026, 7, 5)], []))
        self.assertEqual(find_dates("الأربعاء 5 أوت", today=date(2026, 8, 4)), ([date(2026, 8, 5)], []))

    def test_arabic_dates_incorrect_weekday_or_month_rejected(self):
        ref = date(2026, 12, 5)
        bad_cases = [
            ("الأحد 5 ديسمبر", ref),        # wrong weekday for 2026-12-05
            ("الثلاثاء 5 ديسمبر", ref),     # 2027-01-05 is Tuesday within +40d -> month mismatch!
            ("السبت 5 نوفمبر", ref),        # wrong month for 2026-12-05
            ("السبت 5 يناير", ref),         # wrong month
            ("السبت 5 دسمير", ref),         # unknown/misspelled month
            ("الخميس 31 نوفمبر", date(2026, 11, 30)),  # Nov has 30 days; Dec 31 is Thursday -> month mismatch
            ("السبت 5 ديسمبر 2025", ref),   # explicit year mismatch
        ]
        for label, td in bad_cases:
            dates, probs = find_dates(label, today=td)
            self.assertEqual(dates, [], label)
            self.assertTrue(probs, label)
            p = parse(screen(CARD_SINGLE("الغداء", label)), today=td)
            self.assertFalse(p.confident, label)
            self.assertTrue(p.problems, label)

    def test_arabic_dates_ambiguous_or_invalid_fail_closed(self):
        ref = date(2026, 12, 5)
        # Missing reference date fails closed instead of guessing system year
        dates, probs = find_dates("السبت 5 ديسمبر", today=None)
        self.assertEqual(dates, [])
        self.assertTrue(probs)
        self.assertFalse(parse(screen(CARD_SINGLE("الغداء", "السبت 5 ديسمبر")), today=None).confident)

        # Invalid day numbers, missing month, trailing garbage, out-of-window date
        for bad, td in [
            ("السبت 0 ديسمبر", ref),
            ("السبت 32 ديسمبر", ref),
            ("السبت 100 ديسمبر", ref),
            ("السبت 5", ref),
            ("السبت 5 ديسمبر12", ref),
            ("السبت 5 ديسمبر", date(2026, 10, 1)),   # > 40 days out
            ("السبت 5 ديسمبر", date(2026, 12, 8)),   # > 1 day in past
        ]:
            d, pr = find_dates(bad, today=td)
            self.assertEqual(d, [], bad)
            self.assertTrue(pr, bad)
            self.assertFalse(parse(screen(CARD_SINGLE("الغداء", bad)), today=td).confident, bad)

        # Missing or corrupted weekday never resolves and fails closed in screen parser
        for missing_wd in ("5 ديسمبر", "السبتت 5 ديسمبر"):
            d, pr = find_dates(missing_wd, today=ref)
            self.assertEqual(d, [], missing_wd)
            self.assertFalse(parse(screen(CARD_SINGLE("الغداء", missing_wd)), today=ref).confident, missing_wd)

        # Multiple Arabic dates in one container fail closed as ambiguous
        multi = screen(CARD_SINGLE("الغداء", "السبت 5 ديسمبر - الأحد 6 ديسمبر"))
        self.assertFalse(parse(multi, today=ref).confident)

    def test_short_reservation_meal_labels_and_word_boundaries(self):
        ref = date(2026, 12, 5)
        xml = screen(
            CARD_SPLIT(" فطور", "الأحد 6 ديسمبر")
            + f'<node class="card"><node text="السبت 5 ديسمبر"/><node content-desc=",  غداء,  {REST}"/><node text="{REST}"/></node>'
            + CARD_SPLIT(" عشاء", "السبت 5 ديسمبر")
        )
        p = parse(xml, today=ref)
        self.assertTrue(p.confident, p.problems)
        self.assertEqual(
            {(k.date, k.meal, k.restaurant) for k in p.rows},
            {
                (date(2026, 12, 6), Meal.BREAKFAST, REST),
                (date(2026, 12, 5), Meal.LUNCH, REST),
                (date(2026, 12, 5), Meal.DINNER, REST),
            },
        )
        # Substring inside another Arabic word must not falsely match as a meal
        self.assertFalse(parse(screen(CARD_SINGLE("فطوري", "السبت 5 ديسمبر")), today=ref).confident)
        # Two short meal labels in one container fail closed as ambiguous
        self.assertFalse(parse(screen(CARD_SINGLE("فطور وعشاء", "السبت 5 ديسمبر")), today=ref).confident)

    def test_captured_real_reservations_xml(self):
        xml_path = Path(__file__).resolve().parent.parent / "screenshots" / "reservations.xml"
        xml = xml_path.read_text(encoding="utf-8")
        p = parse_reservation_screen(xml, REST, RC, today=date(2026, 12, 5))
        self.assertTrue(p.confident, p.problems)
        self.assertEqual(p.problems, [])
        self.assertEqual(
            {(k.date, k.meal, k.restaurant) for k in p.rows},
            {
                (date(2026, 12, 5), Meal.LUNCH, REST),
                (date(2026, 12, 5), Meal.DINNER, REST),
                (date(2026, 12, 6), Meal.BREAKFAST, REST),
                (date(2026, 12, 6), Meal.LUNCH, REST),
            },
        )

    def test_captured_real_empty_reservations_xml(self):
        from src.config import load_config
        from src.ui_parse import reader_cfg_from_ui
        empty_xml = (
            '<hierarchy index="0" class="hierarchy" rotation="0">'
            '<android.widget.FrameLayout package="app.progres.webetu">'
            '<android.widget.TextView text="حجوزاتي"/>'
            '<android.widget.ScrollView scrollable="true">'
            '<android.view.ViewGroup>'
            '<android.widget.TextView text="لا توجد حجوزات."/>'
            '</android.view.ViewGroup></android.widget.ScrollView>'
            '</android.widget.FrameLayout></hierarchy>'
        )
        rc = reader_cfg_from_ui(load_config().ui)
        p = parse_reservation_screen(empty_xml, REST, rc, today=date(2026, 12, 22))
        self.assertTrue(p.confident, p.problems)
        self.assertTrue(p.empty_confirmed)
        self.assertEqual(p.rows, [])
        # Fails closed when empty_markers is not configured
        self.assertFalse(parse_reservation_screen(empty_xml, REST, ReaderCfg(), today=date(2026, 12, 22)).confident)

    def test_date_chips_with_al_prefix_and_comma(self):
        xml = '<hierarchy><node text="السبت&#10;5" enabled="true"/><node content-desc="أحد, 6" enabled="true"/></hierarchy>'
        opts = parse_date_chips(xml, date(2026, 12, 5))
        self.assertEqual([(o.date, o.enabled) for o in opts], [(date(2026, 12, 5), True), (date(2026, 12, 6), True)])

        booking_xml = Path(__file__).resolve().parent.parent / "screenshots" / "booking_selected.xml"
        if booking_xml.exists():
            real_opts = parse_date_chips(booking_xml.read_text(encoding="utf-8"), date(2026, 12, 5))
            self.assertEqual(
                [(o.date, o.enabled) for o in real_opts],
                [(date(2026, 12, 6), True), (date(2026, 12, 7), True), (date(2026, 12, 8), True)],
            )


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

    def test_reader_passes_today_for_arabic_dates(self):
        ref = date(2026, 12, 5)
        good = screen(CARD_SPLIT("الغداء", "السبت 5 ديسمبر") + CARD_SPLIT("العشاء", "الأحد 6 ديسمبر"))
        keys = read_reservations(lambda: good, lambda: False, lambda: False, lambda s: None, REST, RC, today=ref)
        self.assertEqual([(k.date, k.meal) for k in keys], [(date(2026, 12, 5), Meal.LUNCH), (date(2026, 12, 6), Meal.DINNER)])
        # Missing today on Arabic dates fails closed in reader
        with self.assertRaises(ReservationReadError):
            read_reservations(lambda: good, lambda: False, lambda: False, lambda s: None, REST, ReaderCfg(max_polls=2))

    def test_appium_portal_passes_today_to_reader(self):
        from src.appium_device import AppiumPortal, T_DATE_HDR
        xml = screen(CARD_SPLIT("الغداء", "السبت 5 ديسمبر"))
        class StubAppiumPortal(AppiumPortal):
            def _visible(self, text, timeout=2): return text == T_DATE_HDR
            def _click(self, text, exact=False, timeout=10): pass
            def _source(self): return xml
            def _is_scrollable(self): return False
            def _scroll(self): return False
            def _back_to_booking(self): pass
        portal = StubAppiumPortal(Config(app_package="app.progres.webetu", restaurant=REST), lambda: "", lambda: "")
        rl = portal.get_my_reservations(today=date(2026, 12, 5))
        self.assertTrue(rl.complete)
        self.assertEqual(rl.items, [Key(date(2026, 12, 5), REST, Meal.LUNCH)])

    def test_appium_portal_open_catering_idempotent_and_session_settings(self):
        from unittest.mock import patch
        from src.appium_device import AppiumPortal, T_CATERING, T_DATE_HDR
        clicked = []
        class StubPortal(AppiumPortal):
            def __init__(self, visible):
                super().__init__(Config(app_package="app.progres.webetu", restaurant=REST), lambda: "", lambda: "")
                self._vis = visible
            def _visible(self, text, timeout=2): return text in self._vis
            def _click(self, text, exact=False, timeout=10): clicked.append(text)
            def _find(self, text, exact=False, timeout=10): return object()

        StubPortal({T_DATE_HDR}).open_catering()
        self.assertEqual(clicked, [])
        StubPortal({T_CATERING}).open_catering()
        self.assertEqual(clicked, [T_CATERING])

        class FakeDriver:
            def __init__(self):
                self.settings = None
                self.wait = None
            def implicitly_wait(self, s): self.wait = s
            def update_settings(self, st): self.settings = st

        captured = {}
        fake_driver = FakeDriver()
        def fake_remote(url, options=None):
            captured["caps"] = options.to_capabilities()
            return fake_driver

        p = StubPortal(set())
        with patch("appium.webdriver.Remote", side_effect=fake_remote):
            p._ensure_session()
        self.assertTrue(captured["caps"]["appium:ignoreHiddenApiPolicyError"])
        self.assertEqual(fake_driver.wait, 0)
        self.assertEqual(fake_driver.settings, {"enforceXPath1": True})

    def test_appium_portal_ensure_logged_in_resumes_from_booking_or_reservations(self):
        from src.appium_device import AppiumPortal, T_DATE_HDR
        class ResumePortal(AppiumPortal):
            def __init__(self, screens):
                super().__init__(Config(app_package="app.progres.webetu", restaurant=REST), lambda: "", lambda: "")
                self.screens = list(screens)
                self.backs = 0
                self.d = self
            def _ensure_session(self): pass
            def _ensure_screen_awake(self): pass
            def _dismiss_known_dialog(self): return False
            def activate_app(self, pkg): pass
            def back(self):
                self.backs += 1
                self.screens.pop(0)
            def _visible(self, text, timeout=2):
                return text in self.screens[0]

        self.assertIs(ResumePortal([{T_DATE_HDR}]).ensure_logged_in(), LoginState.OK)
        p = ResumePortal([{"حجوزاتي"}, {T_DATE_HDR}])
        self.assertIs(p.ensure_logged_in(), LoginState.OK)
        self.assertEqual(p.backs, 1)

    def test_appium_portal_reads_reservations_after_auto_navigation(self):
        from src.appium_device import AppiumPortal
        xml = screen(CARD_SPLIT("فطور", "الأربعاء 23 ديسمبر"))
        clicked = []
        backed = []
        class PostConfirmPortal(AppiumPortal):
            def _visible(self, text, timeout=2): return text == "حجوزاتي"
            def _click(self, text, exact=False, timeout=10): clicked.append(text)
            def _source(self): return xml
            def _is_scrollable(self): return False
            def _scroll(self): return False
            def _back_to_booking(self): backed.append(True)
        portal = PostConfirmPortal(Config(app_package="app.progres.webetu", restaurant=REST), lambda: "", lambda: "")
        rl = portal.get_my_reservations(today=date(2026, 12, 22))
        self.assertTrue(rl.complete)
        self.assertEqual(clicked, [])
        self.assertEqual(backed, [True])
        self.assertEqual(rl.items, [Key(date(2026, 12, 23), REST, Meal.BREAKFAST)])

    def test_appium_portal_screen_wake_fail_closed_if_still_locked(self):
        from src.appium_device import AppiumPortal
        class LockedDriver:
            def __init__(self, states):
                self.states = list(states)
                self.keys = []
                self.unlocked = False
            def is_locked(self): return self.states.pop(0) if len(self.states) > 1 else self.states[0]
            def press_keycode(self, k): self.keys.append(k)
            def unlock(self): self.unlocked = True
        p = AppiumPortal(Config(app_package="app.progres.webetu", restaurant=REST), lambda: "", lambda: "")
        p.d = LockedDriver([True, False])
        p._ensure_screen_awake()
        self.assertEqual(p.d.keys, [224])
        self.assertFalse(p.d.unlocked)

        p2 = AppiumPortal(Config(app_package="app.progres.webetu", restaurant=REST), lambda: "", lambda: "")
        p2.d = LockedDriver([True, True, True])
        with self.assertRaises(PortalError):
            p2._ensure_screen_awake()
        self.assertTrue(p2.d.unlocked)

    def test_tile_color_selection_detection_on_real_screenshots(self):
        from src.appium_device import _tile_color_is_selected
        shots = Path(__file__).resolve().parent.parent / "screenshots"
        s1 = shots / "test_step1_initial.png"
        s2 = shots / "test_step2_tap_date23.png"
        s3 = shots / "test_step3_tap_date23_again.png"
        if s1.exists() and s2.exists() and s3.exists():
            p1, p2, p3 = s1.read_bytes(), s2.read_bytes(), s3.read_bytes()
            self.assertFalse(_tile_color_is_selected(p1, "[60,423][360,633]"))
            self.assertTrue(_tile_color_is_selected(p2, "[60,423][360,633]"))
            self.assertFalse(_tile_color_is_selected(p3, "[60,423][360,633]"))
            self.assertFalse(_tile_color_is_selected(p2, "[390,423][690,633]"))
            self.assertFalse(_tile_color_is_selected(p2, "[720,423][1020,633]"))
            self.assertTrue(_tile_color_is_selected(p1, "[382,984][698,1300]"))
            self.assertFalse(_tile_color_is_selected(p1, "[734,984][1050,1300]"))
            self.assertFalse(_tile_color_is_selected(p1, "[30,984][346,1300]"))

    def test_confirm_clicks_ok_on_success_and_error_dialogs(self):
        from src.appium_device import AppiumPortal
        class FakeBtn:
            def __init__(self, clicks): self._clicks = clicks
            def click(self): self._clicks.append("OK")
        class DialogPortal(AppiumPortal):
            def __init__(self, ui, xml):
                super().__init__(Config(app_package="app.progres.webetu", restaurant=REST, ui=ui), lambda: "", lambda: "")
                self._xml = xml
                self.clicks = []
            def _click(self, text, exact=False, timeout=10): self.clicks.append(text)
            def _source(self): return self._xml
            def _dialog_ok(self): return FakeBtn(self.clicks)

        ui = {"success_texts": ["تم الحجز بنجاح", "حجوزات مؤكدة"], "error_texts": ["يرجى ملء جميع الحقول", "خطأ"]}
        ok_p = DialogPortal(ui, '<hierarchy><node text="تم الحجز بنجاح!"/><node text="حجوزات مؤكدة"/><node text="OK"/></hierarchy>')
        self.assertIs(ok_p.confirm(), SubmitResult.SUCCESS)
        self.assertEqual(ok_p.clicks, ["تأكيد الحجز", "OK"])

        err_p = DialogPortal(ui, '<hierarchy><node text="خطأ"/><node text="يرجى ملء جميع الحقول"/><node text="OK"/></hierarchy>')
        self.assertIs(err_p.confirm(), SubmitResult.REJECTED)
        self.assertEqual(err_p.clicks, ["تأكيد الحجز", "OK"])

    def test_back_to_booking_dismisses_success_dialog(self):
        from src.appium_device import AppiumPortal, T_DATE_HDR
        events = []
        class BackPortal(AppiumPortal):
            def __init__(self):
                super().__init__(Config(app_package="app.progres.webetu", restaurant=REST), lambda: "", lambda: "")
                self.dialog_open = True
                class D:
                    def back(self): events.append("back")
                self.d = D()
            def _dismiss_known_dialog(self):
                if self.dialog_open:
                    self.dialog_open = False
                    events.append("dismiss_ok")
                    return True
                return False
            def _visible(self, text, timeout=2):
                return (not self.dialog_open) and text == T_DATE_HDR
        BackPortal()._back_to_booking()
        self.assertEqual(events, ["back", "dismiss_ok"])


class ReaderBackedPortal(FakePortal):
    """FakePortal whose reservation list goes through the REAL parser/reader (scripted XML)."""
    def __init__(self, xml_sequence, **kw):
        super().__init__(TODAY, days=1, **kw)
        self.xml = xml_sequence
        self.i = 0
    def get_my_reservations(self):
        def src():
            return self.xml[min(self.i, len(self.xml) - 1)]
        keys = read_reservations(src, lambda: False, lambda: False, lambda s: None, REST, RC, today=self.today)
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
