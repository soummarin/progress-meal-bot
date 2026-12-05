"""Real Appium/UiAutomator2 implementation. NOT validated against the real app (no device was
available). Selectors use only visible Arabic labels from the supplied screenshots; the login screen
and the reservation-list screen were NOT in the PDF and must be calibrated in Phase 4.
Fail-closed everywhere: if the UI is not what we expect, raise PortalError -> nothing is submitted."""
from __future__ import annotations
import logging, time
from datetime import date, datetime

from .config import ROOT, Config
from .models import MEAL_AR, DateOption, LoginState, Meal, MealState, ReservationList, SubmitResult, norm
from .portal import Portal, PortalError
from .reservation_reader import ReservationReadError, read_reservations
from .ui_parse import ascii_digits, parse_date_chips, reader_cfg_from_ui

log = logging.getLogger("appium")
T_SERVICES, T_CATERING = "خدمات جامعية", "الإطعام"
T_DATE_HDR = "اختر تاريخ"          # prefix: tolerant to the tanween in "تاريخاً"
T_RESTAURANT_DROPDOWN, T_CONFIRM, T_MY_RES = "اختر مطعم", "تأكيد الحجز", "عرض حجوزاتي"
WEEKDAY_WORDS = ("احد", "اثنين", "ثلاثاء", "اربعاء", "خميس", "جمعة", "سبت")


def _q(s: str) -> str:
    return "'" + s + "'" if "'" not in s else '"' + s + '"'


def _xp(text: str, exact=False) -> str:
    if exact:
        return f"//*[@text={_q(text)} or @content-desc={_q(text)}]"
    return f"//*[contains(@text,{_q(text)}) or contains(@content-desc,{_q(text)})]"


class AppiumPortal(Portal):
    def __init__(self, cfg: Config, password_getter, reg_getter):
        if not cfg.app_package:
            raise PortalError("app.package is empty: discover it with scripts/inspect_app.sh (it is not guessed)")
        self.cfg, self._pw, self._reg = cfg, password_getter, reg_getter
        self.d = None
        self.rc = reader_cfg_from_ui(cfg.ui)
        self.shots = ROOT / "screenshots"

    # ---- session / diagnostics ------------------------------------------------------------
    def _ensure_session(self):
        if self.d is not None:
            return
        from appium import webdriver
        from appium.options.android import UiAutomator2Options
        o = UiAutomator2Options()
        o.platform_name = "Android"
        o.app_package = self.cfg.app_package
        o.no_reset = True
        o.auto_launch = False
        o.new_command_timeout = 300
        if self.cfg.udid:
            o.udid = self.cfg.udid
        self.d = webdriver.Remote(self.cfg.appium_url, options=o)
        self.d.implicitly_wait(0)

    def close(self):
        if self.d:
            try:
                self.d.quit()
            finally:
                self.d = None

    def screenshot(self, label: str):
        if self.d:
            self.shots.mkdir(exist_ok=True)
            self.d.save_screenshot(str(self.shots / f"{datetime.now():%Y%m%d-%H%M%S}-{label}.png"))

    def _dump(self, label: str):
        """Local-only XML dump for calibration (may contain your name/ID: don't share unredacted)."""
        try:
            self.shots.mkdir(exist_ok=True)
            (self.shots / f"{datetime.now():%Y%m%d-%H%M%S}-{label}.xml").write_text(self.d.page_source, encoding="utf-8")
        except Exception:
            log.warning("could not dump page source")

    # ---- element helpers ------------------------------------------------------------------
    def _wait(self, fn, timeout):
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.common.exceptions import TimeoutException
        try:
            return WebDriverWait(self.d, timeout).until(lambda d: fn() or False) or None
        except TimeoutException:
            return None

    def _find(self, text, exact=False, timeout=10):
        from appium.webdriver.common.appiumby import AppiumBy
        return self._wait(lambda: (self.d.find_elements(AppiumBy.XPATH, _xp(text, exact)) or [None])[0], timeout)

    def _find_norm(self, text, timeout=5, match=None):
        """Normalised match (diacritics/alef variants tolerated). match='exact' (default) or 'endswith'."""
        from appium.webdriver.common.appiumby import AppiumBy
        want = norm(text)

        def scan():
            for el in self.d.find_elements(AppiumBy.XPATH, "//*[@text or @content-desc]"):
                lab = norm(ascii_digits((el.get_attribute("text") or el.get_attribute("content-desc") or "").replace("\n", " ")))
                if (lab.endswith(want) if match == "endswith" else lab == want):
                    return el
            return None
        return self._wait(scan, timeout)

    def _visible(self, text, timeout=2):
        return self._find(text, timeout=timeout) is not None

    def _click(self, text, exact=False, timeout=10):
        el = self._find(text, exact, timeout)
        if el is None:
            raise PortalError(f"element not found: {text}")
        el.click()

    def _source(self):
        return self.d.page_source

    def _require_booking_screen(self):
        if not self._visible(T_DATE_HDR, 3):
            raise PortalError("not on the booking screen (unexpected UI state)")

    def _strict(self) -> bool:
        return (not self.cfg.dry_run) and self.cfg.require_selection_state

    def _is_selected(self, el) -> bool:
        """True if el (or one of 3 ancestors) reports selected/checked=true."""
        try:
            hit = el.find_elements("xpath", "./ancestor-or-self::*[position()<=4][@selected='true' or @checked='true']")
            return bool(hit)
        except Exception:
            return False

    def _assert_selected(self, el, what: str):
        ok = self._is_selected(el)
        log.info("selection state visible for %s: %s", what, ok)
        if self._strict() and not ok:
            raise PortalError(f"cannot confirm that {what} is selected (UI does not report it). "
                              "Live mode fails closed; see README (safety.require_selection_state)")

    # ---- workflow -------------------------------------------------------------------------
    def ensure_logged_in(self) -> LoginState:
        self._ensure_session()
        self.d.activate_app(self.cfg.app_package)
        ui = self.cfg.ui
        challenge = lambda src: any(norm(t) in norm(src) for t in ui.get("human_challenge_texts", []))
        fields, deadline = [], time.time() + 30
        while time.time() < deadline:
            if self._visible(T_SERVICES, 1):
                return LoginState.OK
            if challenge(self._source()):
                return LoginState.HUMAN_REQUIRED
            fields = self.d.find_elements("class name", "android.widget.EditText")  # generic Android class
            if len(fields) >= 2:
                break
            time.sleep(1)
        else:
            return LoginState.FAILED
        btns = ui.get("login_button_texts", [])
        if not btns:
            log.error("ui.login_button_texts not configured; cannot log in automatically")
            return LoginState.FAILED
        fields[0].clear(); fields[0].send_keys(self._reg())
        fields[1].clear(); fields[1].send_keys(self._pw())
        self._click(btns[0])
        end = time.time() + 30
        while time.time() < end:
            if self._visible(T_SERVICES, 1):
                return LoginState.OK
            src = self._source()
            if challenge(src):
                return LoginState.HUMAN_REQUIRED
            if any(norm(t) in norm(src) for t in ui.get("login_error_texts", [])):
                return LoginState.FAILED
        return LoginState.FAILED

    def open_catering(self):
        self._click(T_SERVICES)
        self._click(T_CATERING)
        if self._find(T_DATE_HDR, timeout=15) is None:
            raise PortalError("catering screen did not load")

    def get_available_dates(self, today: date) -> list[DateOption]:
        self._require_booking_screen()
        opts = parse_date_chips(self._source(), today)
        if not opts:
            raise PortalError("no date chips found (selector needs adapting)")
        return opts

    def _chip_scan(self, d: date):
        from appium.webdriver.common.appiumby import AppiumBy
        for el in self.d.find_elements(AppiumBy.XPATH, "//*[@text or @content-desc]"):
            lab = norm(ascii_digits((el.get_attribute("text") or el.get_attribute("content-desc") or "").replace("\n", " ")))
            parts = lab.split()
            if len(parts) == 2 and parts[1] == str(d.day) and any(parts[0].startswith(w) for w in WEEKDAY_WORDS):
                return el
        return None

    def select_date(self, d: date):
        self._require_booking_screen()
        el = self._chip_scan(d)
        if el is None:
            raise PortalError(f"date chip for {d} not found")
        el.click()
        time.sleep(0.5)
        el2 = self._chip_scan(d)
        if el2 is None:
            raise PortalError(f"date chip for {d} vanished after click")
        self._assert_selected(el2, f"date {d}")

    def select_restaurant(self, name: str) -> bool:
        self._require_booking_screen()
        if self._visible(T_RESTAURANT_DROPDOWN, 1):          # placeholder visible => nothing selected yet
            self._click(T_RESTAURANT_DROPDOWN, timeout=5)
            opt = self._find_norm(name, timeout=5)
            if opt is None:
                return False
            opt.click()
            end = time.time() + 6
            while time.time() < end:                         # list closed, placeholder replaced by the name
                if not self._visible(T_RESTAURANT_DROPDOWN, 0.5) and self._find_norm(name, timeout=0.5):
                    return True
            return False
        if self._find_norm(name, timeout=2):
            return True
        raise PortalError("cannot determine which restaurant is currently selected")

    def meal_state(self, meal: Meal) -> MealState:
        el = self._find(MEAL_AR[meal], timeout=5)
        if el is None:
            return MealState.MISSING
        try:
            if el.get_attribute("enabled") == "false" or \
                    el.find_elements("xpath", "./ancestor::*[position()<=4][@enabled='false']"):
                return MealState.DISABLED
        except Exception:
            raise PortalError("could not read meal enabled state")
        return MealState.ENABLED

    def select_meal(self, meal: Meal):
        el = self._find(MEAL_AR[meal], timeout=5)
        if el is None:
            raise PortalError("meal tile not found")
        el.click()
        time.sleep(0.5)
        el2 = self._find(MEAL_AR[meal], timeout=3)
        if el2 is None:
            raise PortalError("meal tile vanished after click")
        self._assert_selected(el2, f"meal {meal.value}")
        conf = self._find(T_CONFIRM, timeout=3)
        if conf is None:
            raise PortalError("confirm button not found")
        if conf.get_attribute("enabled") == "false":
            raise PortalError("confirm button is disabled after selecting date/restaurant/meal")

    def confirm(self) -> SubmitResult:
        self._click(T_CONFIRM)       # exactly ONE click; never retried here
        time.sleep(2)
        src = norm(self._source())
        ui = self.cfg.ui
        if any(norm(t) in src for t in ui.get("error_texts", [])):
            return SubmitResult.REJECTED
        if any(norm(t) in src for t in ui.get("success_texts", [])):
            return SubmitResult.SUCCESS
        return SubmitResult.AMBIGUOUS   # truth comes from the reservation list, not from toasts

    # ---- reservation list -----------------------------------------------------------------
    def _is_scrollable(self) -> bool:
        return bool(self.d.find_elements("xpath", "//*[@scrollable='true']"))

    def _scroll(self) -> bool:
        els = self.d.find_elements("xpath", "//*[@scrollable='true']")
        if not els:
            raise PortalError("no scrollable container found")
        return bool(self.d.execute_script("mobile: scrollGesture", {
            "elementId": els[0].id, "direction": "down", "percent": 0.5}))

    def _back_to_booking(self):
        self.d.back()
        if self._find(T_DATE_HDR, timeout=10) is None:
            raise PortalError("could not return to the booking screen")

    def get_my_reservations(self) -> ReservationList:
        self._require_booking_screen()
        self._click(T_MY_RES)
        try:
            keys = read_reservations(self._source, self._scroll, self._is_scrollable, time.sleep,
                                     self.cfg.restaurant, self.rc)
        except Exception as e:
            if isinstance(e, ReservationReadError):
                self._dump("reservations_unreadable")
            try:
                self.d.back()
            except Exception:
                pass
            raise
        self._back_to_booking()
        return ReservationList(complete=True, items=keys)
