"""Abstract interface the engine talks to. The real implementation is AppiumPortal;
tests use a fake. Contract: after get_my_reservations() the portal must be back on the
booking screen."""
from __future__ import annotations
from abc import ABC, abstractmethod
from datetime import date

from .models import DateOption, LoginState, Meal, MealState, ReservationList, SubmitResult


class PortalError(Exception):
    pass


class Portal(ABC):
    @abstractmethod
    def ensure_logged_in(self) -> LoginState: ...
    @abstractmethod
    def open_catering(self) -> None: ...
    @abstractmethod
    def get_available_dates(self, today: date) -> list[DateOption]: ...
    @abstractmethod
    def get_my_reservations(self) -> ReservationList: ...
    @abstractmethod
    def select_date(self, d: date) -> None: ...
    @abstractmethod
    def select_restaurant(self, name: str) -> bool: ...
    @abstractmethod
    def meal_state(self, meal: Meal) -> MealState: ...
    @abstractmethod
    def select_meal(self, meal: Meal) -> None: ...
    @abstractmethod
    def confirm(self) -> SubmitResult: ...
    def screenshot(self, label: str) -> None:  # optional
        pass
    def close(self) -> None:
        pass
