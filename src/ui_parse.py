"""Pure parsers over Appium page_source XML (unit-testable without a phone).

SAFETY MODEL for the reservation list ("عرض حجوزاتي"): the screen was NOT in the supplied
screenshots, so nothing here is assumed to be right. A list is only reported when ALL hold:
  * the XML is well-formed and the reservations screen is positively detected (and the booking
    screen is not still showing),
  * no error marker is present,
  * every meal label belongs to exactly one row container with exactly one date and one meal,
  * at least one row parsed, OR an explicit configured empty-state marker is present,
  * two consecutive snapshots agree (done by reservation_reader).
Anything else -> NOT confident -> the caller must abort booking."""
from __future__ import annotations
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime

from .dates import WEEKDAYS_AR, resolve_day, weekday_index
from .models import MEAL_AR, DateOption, Key, Meal, norm

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def ascii_digits(s: str) -> str:
    return s.translate(_DIGITS)


# ----------------------------------------------------------------------- date chips
WD = "|".join(WEEKDAYS_AR)
CHIP = re.compile(rf"^\s*(?:ال)?({WD})\w*[\s,،]+(\d{{1,2}})\s*$")


def _own(el) -> list[str]:
    return [l for l in (el.attrib.get("text", ""), el.attrib.get("content-desc", "")) if l and l.strip()]


def parse_date_chips(xml: str, today: date) -> list[DateOption]:
    """Duplicate nodes for the same chip (parent+child) are merged; enabled = ALL agree (conservative)."""
    by_date: dict[date, bool] = {}
    for el in ET.fromstring(xml).iter():
        enabled = el.attrib.get("enabled", "true") == "true"
        for lab in _own(el):
            m = CHIP.match(norm(ascii_digits(lab.replace("\n", " "))))
            if m:
                d = resolve_day(int(m.group(2)), today, weekday_index(m.group(1)))
                by_date[d] = by_date.get(d, True) and enabled
    return [DateOption(d, e) for d, e in sorted(by_date.items())]


# ------------------------------------------------------------------ reservation screen
ISO = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
SLASH = re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})(?!\d)")
_BIDI = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")

MONTHS_AR = {
    "يناير": 1, "جانفي": 1,
    "فبراير": 2, "فيفري": 2,
    "مارس": 3,
    "ابريل": 4, "افريل": 4,
    "مايو": 5, "ماي": 5,
    "يونيو": 6, "يونية": 6, "يونيه": 6, "جوان": 6,
    "يوليو": 7, "يولية": 7, "يوليه": 7, "جويلية": 7,
    "اغسطس": 8, "اوت": 8,
    "سبتمبر": 9,
    "اكتوبر": 10,
    "نوفمبر": 11,
    "ديسمبر": 12,
}

AR_DATE = re.compile(
    rf"(?<![\u0621-\u064A\d])((?:ال)?(?:{WD}))[\s,،]+(\d+)(?:[\s,،]+([\u0621-\u064A]+)(?![\u0621-\u064A\d]))?(?:[\s,،]+(\d{{4}})(?![\d/.\-:]))?"
)


def _parse_arabic_dates(text: str, today: date | None) -> tuple[list[date], list[str]]:
    """Parse Arabic `<weekday> <day> <month>` labels using weekday_index() and resolve_day()."""
    ns = norm(_BIDI.sub("", text))
    out, probs = [], []
    ref_today = today.date() if isinstance(today, datetime) else today
    for m in AR_DATE.finditer(ns):
        raw, wd_tok, day_tok, month_tok, year_tok = m[0], m[1], m[2], m[3], m[4]
        wd = weekday_index(wd_tok)
        if wd is None:
            probs.append(f"unrecognized weekday '{wd_tok}' in '{raw}'")
            continue
        day = int(day_tok)
        if not 1 <= day <= 31:
            probs.append(f"invalid day '{day_tok}' in '{raw}'")
            continue
        if not month_tok:
            probs.append(f"missing month in Arabic date '{raw}'")
            continue
        month = MONTHS_AR.get(month_tok)
        if month is None:
            probs.append(f"unrecognized Arabic month '{month_tok}' in '{raw}'")
            continue
        if ref_today is None or not isinstance(ref_today, date):
            probs.append(f"cannot resolve year for Arabic date '{raw}' without reference date")
            continue
        try:
            d = resolve_day(day, ref_today, wd)
        except ValueError as e:
            probs.append(f"inconsistent Arabic date '{raw}': {e}")
            continue
        if d.month != month:
            probs.append(f"Arabic date '{raw}' month mismatch (resolved {d.isoformat()}, expected month {month})")
            continue
        if year_tok is not None and d.year != int(year_tok):
            probs.append(f"Arabic date '{raw}' year mismatch (resolved {d.isoformat()}, expected year {year_tok})")
            continue
        out.append(d)
    return out, probs


def find_dates(label: str, fmt: str = "ISO", today: date | None = None):
    """Returns (dates, problems). Non-ISO numeric dates are refused unless the format is configured
    (DD/MM vs MM/DD is ambiguous; guessing could book/skip the wrong day)."""
    s, out, probs, spans = ascii_digits(label), [], [], []
    for m in ISO.finditer(s):
        spans.append(m.span())
        try:
            out.append(date(int(m[1]), int(m[2]), int(m[3])))
        except ValueError:
            probs.append(f"invalid date '{m[0]}'")
    for m in SLASH.finditer(s):
        spans.append(m.span())
        if fmt == "ISO":
            probs.append(f"date '{m[0]}' is not ISO; set ui.reservation_date_format to DMY or MDY after checking the app")
            continue
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        dd, mm = (a, b) if fmt == "DMY" else (b, a)
        try:
            out.append(date(y, mm, dd))
        except ValueError:
            probs.append(f"invalid date '{m[0]}' for format {fmt}")
    if spans:
        chars = list(s)
        for a, b in spans:
            chars[a:b] = [" "] * (b - a)
        s = "".join(chars)
    ar_dates, ar_probs = _parse_arabic_dates(s, today)
    out.extend(ar_dates)
    probs.extend(ar_probs)
    return out, probs


# Reservation history ("حجوزاتي") uses short meal labels ("فطور", "غداء", "عشاء"),
# whereas the booking screen uses MEAL_AR ("فطور الصباح", "الغداء", "العشاء").
RESERVATION_MEALS = {
    Meal.BREAKFAST: (MEAL_AR[Meal.BREAKFAST], "فطور"),
    Meal.LUNCH: (MEAL_AR[Meal.LUNCH], "غداء"),
    Meal.DINNER: (MEAL_AR[Meal.DINNER], "عشاء"),
}
_MEAL_RE = {
    meal: re.compile("|".join(rf"(?<![\u0621-\u064A])و?{re.escape(norm(v))}(?![\u0621-\u064A])" for v in labels))
    for meal, labels in RESERVATION_MEALS.items()
}


def _find_meals(label: str) -> set[Meal]:
    n = norm(_BIDI.sub("", label))
    return {meal for meal, rx in _MEAL_RE.items() if rx.search(n)}


@dataclass
class ReaderCfg:
    screen_markers: list = field(default_factory=lambda: ["حجوزات"])          # UNVALIDATED default guess
    empty_markers: list = field(default_factory=list)                         # must be configured for "no reservations"
    error_markers: list = field(default_factory=lambda: ["خطأ", "إعادة المحاولة", "لا يوجد اتصال", "error", "retry"])
    booking_markers: list = field(default_factory=lambda: ["اختر تاريخ", "تأكيد الحجز"])
    exclusive: bool = True        # booking-screen texts must be gone (set false if the list is an overlay)
    date_format: str = "ISO"
    max_polls: int = 10
    max_scrolls: int = 15


def reader_cfg_from_ui(ui: dict) -> ReaderCfg:
    d = ReaderCfg()
    g = lambda k, dv: ui.get(k, dv) if ui.get(k) is not None else dv
    return ReaderCfg(
        screen_markers=list(g("reservations_screen_markers", d.screen_markers)),
        empty_markers=list(g("reservations_empty_markers", d.empty_markers)),
        error_markers=list(g("reservations_error_markers", d.error_markers)),
        booking_markers=list(g("booking_screen_markers", d.booking_markers)),
        exclusive=bool(g("reservations_exclusive_screen", d.exclusive)),
        date_format=str(g("reservation_date_format", d.date_format)).upper(),
        max_polls=int(g("reservations_max_polls", d.max_polls)),
        max_scrolls=int(g("reservations_max_scrolls", d.max_scrolls)),
    )


@dataclass
class ReservationParse:
    screen_ok: bool = False
    rows: list = field(default_factory=list)
    problems: list = field(default_factory=list)    # any problem => not confident
    notes: list = field(default_factory=list)       # tolerated oddities (scroll pages only)
    empty_confirmed: bool = False

    @property
    def confident(self) -> bool:
        return self.screen_ok and not self.problems and (bool(self.rows) or self.empty_confirmed)


def parse_reservation_screen(xml, restaurant: str, rc: ReaderCfg, tolerant_attach: bool = False,
                             require_content: bool = True, today: date | None = None) -> ReservationParse:
    """Structure-aware: a *row* is the smallest element whose subtree holds exactly one date and one
    meal, so date / meal / restaurant may live in different child elements. Never raises."""
    res = ReservationParse()
    try:
        if not isinstance(xml, str) or not xml.strip():
            res.problems.append("empty page source")
            return res
        try:
            root = ET.fromstring(xml)
        except ET.ParseError as e:
            res.problems.append(f"malformed XML: {e}")
            return res
        return _parse(root, restaurant, rc, tolerant_attach, require_content, res, today)
    except Exception as e:  # never let a parser bug look like "empty list"
        res.problems.append(f"parser error: {type(e).__name__}: {e}")
        return res


def _parse(root, restaurant, rc, tolerant, require_content, res, today=None):
    els = list(root.iter())
    own = {e: _own(e) for e in els}
    alltext = norm(" ".join(l for ls in own.values() for l in ls))

    if not rc.screen_markers:
        res.problems.append("ui.reservations_screen_markers is empty")
        return res
    missing = [m for m in rc.screen_markers if norm(m) not in alltext]
    if missing:
        res.problems.append(f"reservations screen not detected (missing marker(s): {missing})")
    still_booking = [m for m in rc.booking_markers if norm(m) in alltext] if rc.exclusive else []
    if still_booking:
        res.problems.append("booking screen still visible; reservations screen not isolated")
    if missing or still_booking:
        return res
    res.screen_ok = True

    errs = [m for m in rc.error_markers if norm(m) in alltext]
    if errs:
        res.problems.append(f"error/retry text on screen: {errs}")
        return res
    res.empty_confirmed = any(norm(m) in alltext for m in rc.empty_markers)

    info, own_date, own_meal = {}, {}, {}

    def walk(e):
        ds, ms = set(), set()
        own_date[e] = own_meal[e] = False
        for l in own[e]:
            found, probs = find_dates(l, rc.date_format, today=today)
            for p in probs:
                if p not in res.problems:
                    res.problems.append(p)
            if found:
                own_date[e] = True
                ds.update(found)
            for meal in _find_meals(l):
                ms.add(meal)
                own_meal[e] = True
        for c in e:
            cd, cm = walk(c)
            ds |= cd
            ms |= cm
        info[e] = (ds, ms)
        return ds, ms

    walk(root)
    cand = {e for e in els if len(info[e][0]) == 1 and len(info[e][1]) == 1}
    rows = [e for e in els if e in cand and not any(c in cand for c in e.iter() if c is not e)]
    covered = set()
    for r in rows:
        covered.update(r.iter())

    # ambiguity inside a row-like container (e.g. two dates or two meals, no smaller row inside)
    for e in els:
        ds, ms = info[e]
        if e not in covered and ds and ms and (len(ds) > 1 or len(ms) > 1) and \
                not any(len(info[c][0]) == 1 and len(info[c][1]) == 1 for c in e.iter() if c is not e):
            res.problems.append("a container holds several dates/meals that cannot be split into rows")
            break

    unatt_meals = sum(1 for e in els if own_meal[e] and e not in covered)
    unatt_dates = sum(1 for e in els if own_date[e] and e not in covered)
    if unatt_meals or unatt_dates:
        msg = f"{unatt_meals} meal label(s) and {unatt_dates} date label(s) not attachable to a single date+meal row"
        if not tolerant:
            res.problems.append(msg)
        else:
            res.notes.append(msg)
            if unatt_meals > len(rows):
                res.problems.append(msg + " (more unparsed than parsed)")

    seen, keys = set(), []
    for r in rows:
        (d,), (m,) = tuple(info[r][0]), tuple(info[r][1])
        txt = norm(" ".join(l for x in r.iter() for l in own[x]))
        rest = restaurant if norm(restaurant) and norm(restaurant) in txt else "UNKNOWN"
        k = Key(d, rest, m)
        if k not in seen:
            seen.add(k)
            keys.append(k)
    res.rows = keys

    if keys and res.empty_confirmed:
        res.problems.append("contradiction: empty-state marker visible but reservation rows were parsed")
    if require_content and not keys and not res.empty_confirmed:
        res.problems.append("no reservation rows parsed and no explicit empty-state marker "
                            "(cannot tell 'no reservations' from 'parser failed')")
    return res
