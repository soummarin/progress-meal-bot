"""Reads the whole reservation list through callables (so it is testable without a phone).
Raises ReservationReadError whenever the result is not trustworthy."""
from __future__ import annotations
from datetime import date

from .portal import PortalError
from .ui_parse import ReaderCfg, parse_reservation_screen


class ReservationReadError(PortalError):
    pass


def read_reservations(get_source, scroll, is_scrollable, sleep, restaurant: str, rc: ReaderCfg,
                      today: date | None = None) -> list:
    """get_source() -> page XML; is_scrollable() -> bool; scroll() -> bool 'more content remains'
    (must raise on gesture failure)."""
    prev_keys, last, scr = None, None, False
    for _ in range(rc.max_polls):                      # 1) wait for two identical confident snapshots
        scr = bool(is_scrollable())
        p = parse_reservation_screen(get_source(), restaurant, rc, tolerant_attach=scr, require_content=True, today=today)
        last = p
        if p.confident:
            keys = frozenset(p.rows)
            if prev_keys is not None and keys == prev_keys:
                break
            prev_keys = keys
        else:
            prev_keys = None
        sleep(1)
    else:
        raise ReservationReadError("reservation list not confidently readable: " + "; ".join(last.problems or ["unstable"]))

    first = set(p.rows)
    if not scr:
        return sorted(first, key=lambda k: (k.date, k.meal.value, k.restaurant))

    allk, prev, stagnant = set(first), first, 0        # 2) scrollable list: page through with overlap checks
    for _ in range(rc.max_scrolls):
        more = scroll()
        sleep(0.5)
        q = parse_reservation_screen(get_source(), restaurant, rc, tolerant_attach=True, require_content=False, today=today)
        if not q.screen_ok or q.problems:
            raise ReservationReadError("scroll page not trustworthy: " + "; ".join(q.problems or ["screen lost"]))
        cur = set(q.rows)
        if cur != prev and not (cur & prev):
            raise ReservationReadError("no overlap between consecutive scroll pages; rows may have been skipped")
        stagnant = stagnant + 1 if (cur == prev and more) else 0
        if stagnant >= 2:
            raise ReservationReadError("scrolling is not making progress")
        allk |= cur
        prev = cur
        if not more:
            return sorted(allk, key=lambda k: (k.date, k.meal.value, k.restaurant))
    raise ReservationReadError("reservation list did not end within max_scrolls")
