from __future__ import annotations
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum


class Meal(str, Enum):
    BREAKFAST = "breakfast"
    LUNCH = "lunch"
    DINNER = "dinner"


MEAL_AR = {Meal.BREAKFAST: "فطور الصباح", Meal.LUNCH: "الغداء", Meal.DINNER: "العشاء"}


class LoginState(Enum):
    OK = "ok"
    FAILED = "failed"
    HUMAN_REQUIRED = "human_required"


class MealState(Enum):
    ENABLED = "enabled"
    DISABLED = "disabled"
    MISSING = "missing"


class SubmitResult(Enum):
    SUCCESS = "success"
    REJECTED = "rejected"
    AMBIGUOUS = "ambiguous"


class Outcome(str, Enum):
    VERIFIED = "VERIFIED"
    ALREADY_BOOKED = "ALREADY_BOOKED"
    NOT_ELIGIBLE = "NOT_ELIGIBLE"
    FAILED = "FAILED"
    UNCERTAIN = "UNCERTAIN"
    WOULD_BOOK = "WOULD_BOOK"
    CONFLICT = "CONFLICT"


_TASHKEEL = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u0640]")


def norm(text: str) -> str:
    """Normalise Arabic/Latin text for comparison (diacritics, alef variants, spacing)."""
    t = _TASHKEEL.sub("", text or "")
    t = t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي")
    return re.sub(r"\s+", " ", t).strip().lower()


@dataclass(frozen=True)
class Key:
    date: date
    restaurant: str
    meal: Meal

    def nkey(self):
        return (self.date, norm(self.restaurant), self.meal)


@dataclass
class DateOption:
    date: date
    enabled: bool = True


@dataclass
class ReservationList:
    complete: bool
    items: list = field(default_factory=list)  # list[Key]
    problems: list = field(default_factory=list)


@dataclass
class ItemResult:
    key: Key
    outcome: Outcome
    detail: str = ""


@dataclass
class RunReport:
    run_date: date
    started: datetime
    restaurant: str
    dry_run: bool
    status: str = "RUNNING"
    items: list = field(default_factory=list)
    error: str = ""
