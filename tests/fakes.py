from datetime import date, timedelta
from src.models import *
from src.portal import Portal, PortalError


class FakePortal(Portal):
    """In-memory stand-in for the app. NOT the real app: tests logic only."""
    def __init__(self, today, days=3, reservations=(), login=LoginState.OK, restaurants=("R1", "R2"),
                 enabled_dates=None, disabled_meals=(), confirm_mode="success", fail_at=None):
        self.today = today
        self.window = [today + timedelta(days=i) for i in range(days)]
        self.res = set(reservations)  # (date, restaurant, meal)
        self.login, self.restaurants = login, restaurants
        self.enabled_dates = enabled_dates
        self.disabled_meals = set(disabled_meals)  # (date, meal)
        self.confirm_mode, self.fail_at = confirm_mode, fail_at
        self.confirm_calls, self.opened, self.shots = [], False, []
        self.cd = self.cr = self.cm = None

    def _maybe_fail(self, where):
        if self.fail_at == where:
            raise ConnectionError(f"network down at {where}")

    def ensure_logged_in(self): return self.login
    def open_catering(self): self.opened = True
    def get_available_dates(self, today):
        self._maybe_fail("dates")
        return [DateOption(d, self.enabled_dates is None or d in self.enabled_dates) for d in self.window]
    def get_my_reservations(self):
        self._maybe_fail("list")
        return ReservationList(True, [Key(d, r, m) for d, r, m in self.res])
    def select_date(self, d): self.cd = d
    def select_restaurant(self, n):
        self.cr = n if n in self.restaurants else None
        return self.cr is not None
    def meal_state(self, m):
        return MealState.DISABLED if (self.cd, m) in self.disabled_meals else MealState.ENABLED
    def select_meal(self, m): self.cm = m
    def confirm(self):
        self.confirm_calls.append((self.cd, self.cr, self.cm))
        if self.confirm_mode == "raise":
            raise ConnectionError("lost connection after click")
        if self.confirm_mode in ("success", "ambiguous_added"):
            self.res.add((self.cd, self.cr, self.cm))
        if self.confirm_mode == "rejected":
            return SubmitResult.REJECTED
        return SubmitResult.SUCCESS if self.confirm_mode == "success" else SubmitResult.AMBIGUOUS
    def screenshot(self, label): self.shots.append(label)
