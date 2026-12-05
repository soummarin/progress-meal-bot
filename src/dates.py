from __future__ import annotations
from datetime import date, timedelta

# Python weekday(): Monday=0 ... Sunday=6. App labels come from the screenshots (أحد/إثنين/ثلاثاء).
WEEKDAYS_AR = {"احد": 6, "اثنين": 0, "ثلاثاء": 1, "اربعاء": 2, "خميس": 3, "جمعة": 4, "سبت": 5}


def weekday_index(label: str) -> int | None:
    from .models import norm
    t = norm(label)
    for k, v in WEEKDAYS_AR.items():
        if k in t:
            return v
    return None


def resolve_day(day_number: int, today: date, weekday: int | None = None) -> date:
    """The app shows only weekday + day-of-month. Resolve to the nearest date in [today-1, today+40]
    with that day number; if a weekday is known it must agree (guards month-boundary mistakes)."""
    for off in range(-1, 41):
        d = today + timedelta(days=off)
        if d.day == day_number and (weekday is None or d.weekday() == weekday):
            return d
    raise ValueError(f"cannot resolve day {day_number} (weekday={weekday}) near {today}")
