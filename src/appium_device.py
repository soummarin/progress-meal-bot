"""Real Appium/UiAutomator2 implementation. NOT validated against the real app (no device was
available). Selectors use only visible Arabic labels from the supplied screenshots; the login screen
and the reservation-list screen were NOT in the PDF and must be calibrated in Phase 4.
Fail-closed everywhere: if the UI is not what we expect, raise PortalError -> nothing is submitted."""
from __future__ import annotations
import logging, re, struct, time, zlib
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .config import ROOT, Config
from .dates import weekday_index
from .models import MEAL_AR, DateOption, LoginState, Meal, MealState, ReservationList, SubmitResult, norm
from .portal import Portal, PortalError
from .reservation_reader import ReservationReadError, read_reservations
from .ui_parse import CHIP, ascii_digits, parse_date_chips, reader_cfg_from_ui

log = logging.getLogger("appium")
T_SERVICES, T_CATERING = "خدمات جامعية", "الإطعام"
T_DATE_HDR = "اختر تاريخ"          # prefix: tolerant to the tanween in "تاريخاً"
T_RESTAURANT_DROPDOWN, T_CONFIRM, T_MY_RES = "اختر مطعم", "تأكيد الحجز", "عرض حجوزاتي"


_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def _parse_bounds(bounds: str) -> tuple[int, int, int, int] | None:
    m = _BOUNDS_RE.match(bounds or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return (x1, y1, x2, y2) if (x2 > x1 and y2 > y1) else None


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)


def _sample_png_rgb(png: bytes, x1: int, y1: int, x2: int, y2: int) -> tuple[float, float, float] | None:
    """Pure-Python 8-bit RGB/RGBA PNG region average (no Pillow/ffmpeg dependency)."""
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    pos, width, height, bit_depth, color_type, idat = 8, 0, 0, 0, 0, []
    while pos + 8 <= len(png):
        ln, ctype = struct.unpack(">I4s", png[pos:pos + 8])
        data = png[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(">IIBBBBB", data)
            if bit_depth != 8 or color_type not in (2, 6) or interlace != 0:
                return None
        elif ctype == b"IDAT":
            idat.append(data)
        elif ctype == b"IEND":
            break
    if not width or not height or not idat:
        return None
    bpp = 4 if color_type == 6 else 3
    stride = width * bpp
    raw = zlib.decompress(b"".join(idat))
    cx1, cy1 = max(0, min(x1, width - 1)), max(0, min(y1, height - 1))
    cx2, cy2 = max(cx1 + 1, min(x2, width)), max(cy1 + 1, min(y2, height))
    prev = bytearray(stride)
    rs = gs = bs = count = 0
    off = 0
    for y in range(cy2):
        ftype = raw[off]
        row = bytearray(raw[off + 1:off + 1 + stride])
        off += 1 + stride
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(a, b, c)) & 0xFF
        if y >= cy1:
            for x in range(cx1, cx2):
                p = x * bpp
                rs += row[p]; gs += row[p + 1]; bs += row[p + 2]
                count += 1
        prev = row
    if not count:
        return None
    return (rs / count, gs / count, bs / count)


def _tile_color_is_selected(png: bytes, bounds: str) -> bool | None:
    """App renders selected date/meal tiles with saturated color (green/orange/red/blue)
    vs neutral dark gray/white when unselected. Returns None if screenshot/bounds unavailable."""
    b = _parse_bounds(bounds)
    if b is None:
        return None
    x1, y1, x2, y2 = b
    w, h = x2 - x1, y2 - y1
    sx1, sy1 = x1 + min(20, max(2, w // 12)), y1 + min(17, max(2, h // 12))
    sx2, sy2 = min(x2 - 2, sx1 + 40), min(y2 - 2, sy1 + 40)
    rgb = _sample_png_rgb(png, sx1, sy1, sx2, sy2)
    if rgb is None:
        return None
    r, g, bl = rgb
    return (max(r, g, bl) - min(r, g, bl) >= 40) and (max(r, g, bl) >= 80)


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
        o.ignore_hidden_api_policy_error = True
        if self.cfg.udid:
            o.udid = self.cfg.udid
        self.d = webdriver.Remote(self.cfg.appium_url, options=o)
        self.d.implicitly_wait(0)
        self.d.update_settings({"enforceXPath1": True})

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
        """True if el (or one of 3 ancestors) reports selected/checked=true, or if its
        rendered background corner is visibly saturated (green/orange/red/blue vs neutral)."""
        try:
            hit = el.find_elements("xpath", "./ancestor-or-self::*[position()<=4][@selected='true' or @checked='true']")
            if hit:
                return True
        except Exception:
            pass
        try:
            bounds = el.get_attribute("bounds")
            if bounds and self.d is not None:
                vis = _tile_color_is_selected(self.d.get_screenshot_as_png(), bounds)
                if vis is not None:
                    return vis
        except Exception:
            pass
        return False

    def _assert_selected(self, el, what: str):
        ok = self._is_selected(el)
        log.info("selection state visible for %s: %s", what, ok)
        if self._strict() and not ok:
            raise PortalError(f"cannot confirm that {what} is selected (UI does not report it). "
                              "Live mode fails closed; see README (safety.require_selection_state)")

    def _ensure_screen_awake(self):
        try:
            if not self.d.is_locked():
                return
            self.d.press_keycode(224)  # KEYCODE_WAKEUP
            time.sleep(0.5)
            if self.d.is_locked():
                self.d.unlock()
                time.sleep(0.5)
            if self.d.is_locked():
                raise PortalError("phone screen is locked (PIN/pattern/password); unlock it to run booking")
        except PortalError:
            raise
        except Exception as e:
            log.warning("could not verify/wake phone lock state: %s", e)

    def _dismiss_known_dialog(self) -> bool:
        """If a known app success/error AlertDialog is blocking the screen, click OK."""
        btn = self._dialog_ok()
        if btn is None:
            return False
        src = norm(self._source())
        known = [norm(t) for t in (*self.cfg.ui.get("success_texts", []), *self.cfg.ui.get("error_texts", []))]
        if known and any(t in src for t in known):
            btn.click()
            time.sleep(0.5)
            return True
        return False

    # ---- workflow -------------------------------------------------------------------------
    def ensure_logged_in(self) -> LoginState:
        self._ensure_session()
        self._ensure_screen_awake()
        self.d.activate_app(self.cfg.app_package)
        ui = self.cfg.ui
        challenge = lambda src: any(norm(t) in norm(src) for t in ui.get("human_challenge_texts", []))
        fields, deadline = [], time.time() + 30
        while time.time() < deadline:
            if self._dismiss_known_dialog():
                continue
            if self._visible(T_SERVICES, 1) or self._visible(T_DATE_HDR, 0.5):
                return LoginState.OK
            if self._visible("حجوزاتي", 0.5):
                self.d.back()
                continue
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
        if self._visible(T_DATE_HDR, 1):
            return
        if not self._visible(T_CATERING, 1):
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
            m = CHIP.match(lab)
            if m and int(m.group(2)) == d.day and weekday_index(m.group(1)) == d.weekday():
                return el
        return None

    def select_date(self, d: date):
        self._require_booking_screen()
        el = self._chip_scan(d)
        if el is None:
            raise PortalError(f"date chip for {d} not found")
        # In app.progres.webetu, tapping an already-selected date chip toggles it OFF.
        if self._is_selected(el):
            log.info("date %s already selected; skipping tap to avoid toggling off", d)
            return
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
        if not self._is_selected(el):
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

    def _dialog_ok(self):
        from appium.webdriver.common.appiumby import AppiumBy
        els = self.d.find_elements(AppiumBy.ID, "android:id/button1")
        if els:
            return els[0]
        els = self.d.find_elements(AppiumBy.XPATH, _xp("OK", exact=True))
        return els[0] if els else None

    def confirm(self) -> SubmitResult:
        self._click(T_CONFIRM)       # exactly ONE click; never retried here
        time.sleep(1.5)              # let React Native dispatch the press & API call before dumping XML
        ui = self.cfg.ui
        ok_texts = [norm(t) for t in ui.get("success_texts", [])]
        err_texts = [norm(t) for t in ui.get("error_texts", [])]
        deadline = time.time() + 15
        src = ""
        btn = None
        while time.time() < deadline:
            btn = self._dialog_ok()
            if btn is not None:
                src = norm(self._source())
                break
            src = norm(self._source())
            if any(t in src for t in err_texts) or any(t in src for t in ok_texts):
                btn = self._dialog_ok()
                break
            if "حجوزاتي" in src and norm(T_DATE_HDR) not in src:
                return SubmitResult.AMBIGUOUS
            time.sleep(1.0)
        if any(t in src for t in err_texts):
            if btn is not None:
                btn.click()
                time.sleep(0.5)
            return SubmitResult.REJECTED
        if any(t in src for t in ok_texts):
            if btn is not None:
                btn.click()
                time.sleep(1.5)
            return SubmitResult.SUCCESS
        if btn is not None:
            log.warning("unexpected dialog after confirm; clicking OK to dismiss")
            btn.click()
            time.sleep(1.5)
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
        end = time.time() + 10
        while time.time() < end:
            if self._dismiss_known_dialog():
                continue
            if self._visible(T_DATE_HDR, 1):
                return
        raise PortalError("could not return to the booking screen")

    def get_my_reservations(self, today: date | None = None) -> ReservationList:
        # After pressing "تأكيد الحجز", the real app auto-navigates straight to "حجوزاتي".
        if self._visible(T_DATE_HDR, 2):
            self._click(T_MY_RES)
        elif not self._visible("حجوزاتي", 3):
            raise PortalError("not on the booking screen or reservations screen (unexpected UI state)")
        ref_today = today if today is not None else datetime.now(ZoneInfo(self.cfg.timezone)).date()
        try:
            keys = read_reservations(self._source, self._scroll, self._is_scrollable, time.sleep,
                                     self.cfg.restaurant, self.rc, today=ref_today)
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
