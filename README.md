# Progress Meal Reservation Bot (Student Portal / بوابة الطالب)

Books university meals through the **normal visible Android app UI** (Appium 2 + UiAutomator2), daily at
**00:05 Africa/Algiers**. No private APIs, no auth bypass.

## HONEST STATUS
| Part | Status |
|---|---|
| Reservation engine, duplicate prevention, SQLite, scheduler logic, reports, config | Implemented; unit-tested with a fake portal |
| Reservation-list parser + reader (`ui_parse.py`, `reservation_reader.py`) | Implemented **fail-closed**; tested only on SYNTHETIC XML, never on a real dump |
| `src/appium_device.py` (real phone driver) | Written, **NEVER run against the real app** (no device/Appium/ADB in the build environment) |
| Login screen automation | **Unknown**: no login screenshot was supplied. Fields = first two generic `EditText`s; login button text must be configured |
| "عرض حجوزاتي" screen | **Unknown structure** (not in the PDF). Defaults are guesses; you must calibrate them (Phase 4, step 5) |
| Keychain, launchd, notifications, Telegram | Written, not run (Linux sandbox) |

**Nothing here has been validated on the real Android app.** Dry-run is the default and never presses "تأكيد الحجز".

Derived from the PDF: portal home → خدمات جامعية → الإطعام → date chips (weekday + day number only, no month: resolved
against today and cross-checked by weekday) → restaurant dropdown (اختر مطعم) → meal tiles (فطور الصباح / الغداء / العشاء)
→ تأكيد الحجز → عرض حجوزاتي. Notes shown by the app: booking is 24h before the meal; a meal can't be eaten at a different restaurant.

## How duplicates are prevented (fail-closed design)
1. **No confident read of "my reservations" = no booking.** The list is accepted only if: the XML is well-formed; the reservations screen is
   positively detected (configured marker texts present, booking-screen texts gone); no error/retry text; every meal label belongs to exactly one
   row (the smallest element holding exactly one date and one meal: date, meal and restaurant may sit in different child elements); at least one row
   parsed **or** an explicit configured empty-state marker is shown; two consecutive snapshots are identical; for scrollable lists, consecutive pages
   must overlap and the list must end (otherwise rows could have been skipped). Anything else raises `ReservationReadError` → run `ABORTED`, nothing submitted.
   A screen with zero parsed rows and no empty marker is treated as "parser failed", **never** as "no reservations".
2. Numeric dates must be ISO (`2026-12-07`) unless you set `ui.reservation_date_format` to `DMY`/`MDY` (DD/MM vs MM/DD is ambiguous; guessing is refused).
3. Existing reservation (same date+restaurant+meal) → skipped. Same date+meal at a different or unrecognised restaurant → `CONFLICT`, never touched.
4. A DB row (`SUBMITTING`) is written **before** the single confirm click. Crash / ambiguous reply / network error / unreadable verification →
   `UNCERTAIN`, never auto-resubmitted (even if the app list doesn't show it), and **all further submissions in that run are halted**.
   After checking the app manually: `python -m src.main clear-uncertain`.
5. After each submit the list is re-read; only a confident read that contains the key makes it `VERIFIED`.
6. Other abort conditions: empty date selector, dates implausibly far ahead (>14 days), all dates in the past, not on the booking screen, restaurant selection state unknown.
7. Live mode: after clicking a date / meal the UI must report it as `selected`/`checked` (`safety.require_selection_state`, default true) and the confirm button must be enabled.
   If your app doesn't expose selection state, live runs fail closed until you consciously disable this after inspecting the dump.
8. Retries only apply to whole runs that aborted before any submission; never to the confirm click. The scheduler does **not** retry login failures / CAPTCHA
   (to avoid lock-outs) and bounds aborted attempts per day (`retries.max_attempts`).

## Setup on the MacBook Air M2
```bash
cd progress-meal-bot
./scripts/setup_mac.sh            # brew: node, python, android-platform-tools; appium + uiautomator2; venv
nano .env                         # PORTAL_REG_NUMBER=...  (no password here)
source .venv/bin/activate
python -m src.main setup-credentials   # password typed into macOS `security` prompt -> Keychain
```
Phone: enable Developer options → USB debugging, connect by USB, accept the RSA prompt, then:
```bash
./scripts/check_android.sh        # phone must show as "device"
```

## Phase 4: validate on the real app (you must do this)
1. Open the Student Portal app on the phone, run `./scripts/inspect_app.sh`. Put the package name into `config/settings.yaml → app.package`.
2. Open the **login screen** (log out first) and run the script again; check `screenshots/ui_dump.xml` (it can contain on-screen text, so don't share
   it unredacted). Fill `ui.login_button_texts`. If the dump is nearly empty the app hides its UI from accessibility. Tell me; automation may be impossible.
3. Set `restaurant` to the exact dropdown text (e.g. copied from the app).
4. Start Appium in a terminal: `appium`.  In another: `python -m src.main check-config` then `python -m src.main run` (**dry run**).
   Read the report: it should list the dates the app shows and `Would book`/`Already booked` correctly.
5. **Calibrate the reservation list** (critical). With some reservations present, open "عرض حجوزاتي" and run `./scripts/inspect_app.sh`; then with *no*
   reservations (if possible) dump the empty state too. Compare `screenshots/ui_dump.xml` with the parser rules above and set in `config/settings.yaml → ui`:
   `reservations_screen_markers` (texts that identify this screen), `reservations_empty_markers` (empty-state text), `reservation_date_format`,
   `reservations_exclusive_screen` (false if it is an overlay). Then run a dry run: if the bot cannot read the list it **aborts and saves
   `screenshots/*-reservations_unreadable.xml`**: send me that file (redact personal data) and I will adapt the parser. A dry run that lists your existing meals
   as "Already booked" with the right dates/meals is your evidence that parsing works.
6. Only when the reservations are parsed correctly set `safety.reservation_list_validated: true`, and book **one** meal first: set only one meal true in `meals`, then
   `python -m src.main run --live`. Check the result in the app yourself.
7. Then set `dry_run: false` in the config for scheduled runs.

## Scheduling (persistent)
```bash
appium > logs/appium.log 2>&1 &   # Appium must be running; add it as its own LaunchAgent if you want it persistent
./scripts/start_bot.sh            # LaunchAgent: starts at login, restarts if killed
launchctl list | grep progress-meal-bot   # status
tail -f logs/bot.log              # logs
./scripts/stop_bot.sh             # stop
```
The scheduler computes 00:05 in Africa/Algiers regardless of the Mac's timezone, checks every minute, and runs a **catch-up** if the Mac was asleep
(within `catch_up_grace_hours`). A closed lid sleeps the Mac: keep it awake/charging and the phone connected, or schedule a wake:
`sudo pmset repeat wakeorpoweron MTWRFSU 00:00:00`. The phone screen must be unlockable (disable the lock screen or keep it unlocked) for UI automation.

Unknown (discover in practice, not assumed): when exactly the app opens each new date, and the exact reservation deadline per meal. The bot relies only on what the app shows (enabled/disabled).

## Notifications
Local macOS notification + `logs/last_report.txt` (full report). Optional Telegram: `telegram_enabled: true` and `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` in `.env`.
Reports never include credentials.

## Commands
`run [--live]`, `schedule [--live]`, `setup-credentials`, `check-config`, `history`, `clear-uncertain`. Tests: `python -m unittest discover -s tests -t .` (or `pytest`). Results of the last run: `docs/TEST_RESULTS.txt`.

## Troubleshooting
- `adb devices` empty/unauthorized: replug, accept prompt, `adb kill-server && adb start-server`.
- "restaurant not found in dropdown": config text must equal the app's text (diacritics/alef variants are normalised; other spelling differences are not).
- `ABORTED ... reservation list not confidently readable`: the safety gate is working; follow Phase 4 step 5.
- `UNCERTAIN` items: check "عرض حجوزاتي" manually, then `clear-uncertain`.
- CAPTCHA/OTP: the bot stops and notifies; solve it by hand. It never tries to bypass it.
- Layout of the repo differs slightly from the suggested tree (flatter `src/`) to keep the engine free of Android dependencies; behaviour is the same.

## Changelog: review round 2 (safety fixes)
- **Fixed:** `get_my_reservations()` used to return `complete=True` whenever the screen opened, so a failed parse looked like an empty list. Now fail-closed (see above).
- **Fixed:** scheduler could re-run a failed day in a tight loop (login failures / crashes before the engine recorded a run). Now bounded and persisted.
- **Added:** halt after any unresolved submission; abort on empty/implausible date window; chip `enabled` merged conservatively; selection-state checks; booking-screen guard before each UI step;
  restaurant selection verified (placeholder gone + name shown) instead of "name visible anywhere"; Arabic-Indic digit support; normalised restaurant matching.
- Still **not** validated on a real device.
