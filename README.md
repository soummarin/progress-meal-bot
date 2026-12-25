# Progress Meal Bot

Automated university meal reservation bot for the **Progress Student Portal (`app.progres.webetu`)**, designed with fail-closed safety checks to prevent duplicate or mistaken bookings.

- **macOS (Production):** Fully functional and live-tested against the real Android app over USB via Appium 3 + UiAutomator2, scheduled daily at **`00:05 Africa/Algiers`** using `launchd`.
- **Android (Experimental — Phase 1 Complete):** Standalone Kotlin + Chaquopy app embedding the shared Python core. Verified on an **OPPO CPH2121 (Android 12 / API 31 / `arm64-v8a`)** for Python runtime initialization, SQLite, timezone handling, Arabic date parsing, and `FakePortal` dry-run only. Real on-device UI automation and booking are **not implemented yet**.

---

## Project Status

| Component / Platform | Status | Notes |
|---|---|---|
| Core reservation engine & safety logic (`src/`) | Verified | 91 automated tests passing on macOS |
| macOS live driver (`src/appium_device.py`) | **Live-tested** | Verified on OPPO CPH2121 (`7 VERIFIED`, `2 ALREADY_BOOKED`, `Status: COMPLETED`) |
| macOS scheduler & Appium daemon (`launchd`) | **Active** | Daily `00:05 Africa/Algiers` with catch-up grace window |
| macOS Keychain credentials & notifications | **Active** | Password stored via `security`; local report + optional Telegram |
| Android app — Phase 1 (`android/`) | **Verified (smoke test)** | Kotlin + Chaquopy `17.2.0` + Python `3.13.16` + SQLite + `tzdata` + `FakePortal` dry-run |
| Android UI automation (`AccessibilityService`) | Not implemented | Planned for Phase 2 |
| Android Keystore, config UI & `AlarmManager` | Not implemented | Planned for Phases 3–4 |

---

## Key Features & Safety Guarantees

The bot interacts exclusively with the normal visible Android UI (no private APIs or authentication bypasses) and enforces a fail-closed design:

- **Confident read before booking:** Existing reservations in `"عرض حجوزاتي"` must parse cleanly across two identical consecutive snapshots, with scroll-overlap checks and explicit empty-state confirmation (`"لا توجد حجوزات"`). Zero parsed rows without the empty marker aborts the run.
- **Arabic textual & short-label parsing:** Supports Arabic weekday/day/month dates (e.g., `الأربعاء 23 ديسمبر`), Arabic-Indic and Persian digits, optional ISO/DMY/MDY formats, and both full booking labels (`فطور الصباح` / `الغداء` / `العشاء`) and short history labels (`فطور` / `غداء` / `عشاء`).
- **Visual selection verification:** Samples rendered tile background colors in pure Python (no Pillow/ffmpeg dependency) so already-selected date chips are never toggled off and selection is verified before confirming.
- **Dialog & navigation handling:** Detects and dismisses real confirmation/error dialogs (`"تم الحجز بنجاح!"`, `"حجوزات مؤكدة"`, `"يرجى ملء جميع الحقول"`, `OK`) and handles automatic post-confirm navigation to `"حجوزاتي"`.
- **Idempotency & duplicate prevention:** Writes `SUBMITTING` to SQLite *before* clicking `"تأكيد الحجز"`, verifies bookings via `"عرض حجوزاتي"`, marks unresolved outcomes as `UNCERTAIN`, halts subsequent items on any uncertain submission, and never blindly resubmits.
- **Conflict protection:** Same date/meal booked at a different or unrecognized restaurant is flagged as `CONFLICT` and left untouched.
- **Bounded retries:** Whole-run retries apply only to pre-submission `ABORTED` runs; login failures and human challenges (CAPTCHA/OTP) are never retried in a loop.
- **Credential hygiene:** Registration number lives in gitignored `.env`; passwords are stored in macOS Keychain (never in YAML, git, logs, or reports).

> **Device note:** Android does not allow UI automation through a secure PIN, pattern, or fingerprint lock screen. On the macOS setup, the bot wakes an unlocked sleeping screen automatically (`KEYCODE_WAKEUP`), but fails closed if the device is securely locked.

---

## Architecture

A platform-independent Python core sits behind the abstract `Portal` interface (`src/portal.py`), allowing the same business logic and safety invariants to power both the macOS Appium runner and the experimental Android Chaquopy app.

```text
progress-meal-bot/
├── config/
│   └── settings.yaml           # Restaurant, meals, schedule, safety & UI markers
├── src/
│   ├── models.py               # Domain enums, Key, outcomes, Arabic normalization
│   ├── dates.py                # Arabic weekday/day resolution with boundary checks
│   ├── portal.py               # Abstract Portal interface & PortalError
│   ├── engine.py               # Fail-closed reservation state machine
│   ├── ui_parse.py             # Pure XML parsers (date chips & reservation history)
│   ├── reservation_reader.py   # Snapshot stability & scroll-overlap pagination
│   ├── db.py                   # SQLite idempotency & run ledger
│   ├── report.py               # Human-readable daily summary formatter
│   ├── config.py               # YAML config loader & validation
│   ├── scheduler.py            # Timezone-aware scheduling & bounded retries
│   ├── notify.py               # Local macOS notification, last_report.txt, Telegram
│   ├── appium_device.py        # macOS/Appium UiAutomator2 implementation of Portal
│   ├── credentials.py          # macOS Keychain integration
│   └── main.py                 # CLI entrypoint
├── scripts/
│   ├── setup_mac.sh            # Installs Homebrew deps, Appium, venv
│   ├── check_android.sh        # Verifies ADB device & installed Appium driver
│   ├── inspect_app.sh          # Captures foreground package & UI XML dump
│   ├── start_bot.sh            # Installs & loads Appium + scheduler LaunchAgents
│   └── stop_bot.sh             # Unloads both LaunchAgents
├── tests/
│   ├── fakes.py                # In-memory FakePortal for isolated tests
│   ├── test_all.py             # Booking, scheduler, date, config, DB & CLI tests
│   └── test_reservation_safety.py  # Parser, reader, dialog & fail-closed safety tests
└── android/                    # Experimental standalone Android app (Phase 1)
    ├── build.gradle.kts        # AGP 8.7.3, Kotlin 1.9.24, Chaquopy 17.2.0
    └── app/
        ├── build.gradle.kts    # syncSharedPython mirrors pure src/ modules (no fork)
        └── src/main/
            ├── java/com/progressmealbot/app/MainActivity.kt
            └── python/android_runner.py
```

---

## macOS Version (Production)

### Prerequisites
- macOS with Homebrew
- Python 3.12+ (tested with Python `3.14.7` in `.venv`)
- Node.js + Appium (`3.9.1`) with `uiautomator2` driver (`8.7.3`)
- Android Platform Tools (`adb`) and Android SDK (`ANDROID_HOME`)
- Android phone connected via USB with **USB Debugging** enabled and file-transfer USB mode active

### Installation
```bash
git clone <your-repo-url>
cd progress-meal-bot
./scripts/setup_mac.sh
```

Create a `.env` file in the repo root (gitignored):
```dotenv
PORTAL_REG_NUMBER=YOUR_REGISTRATION_NUMBER
```

Store your portal password securely in macOS Keychain and verify your device:
```bash
source .venv/bin/activate
python -m src.main setup-credentials
./scripts/check_android.sh
```

### Configuration (`config/settings.yaml`)
Key fields:
- `restaurant`: Exact restaurant name as shown in the Progress dropdown (e.g., `"الإقامة الجامعية زروقي ميمونة"`).
- `meals`: Enable/disable `breakfast`, `lunch`, and `dinner`.
- `schedule`: `time` (`"00:05"`), `timezone` (`"Africa/Algiers"`), `catch_up_grace_hours` (`6`).
- `dry_run`: Set `true` to validate without clicking `"تأكيد الحجز"`, or `false` for live booking.
- `safety.reservation_list_validated`: Must be `true` before live mode starts.
- `safety.require_selection_state`: Verifies tile selection before confirmation (supports Android attributes and rendered color detection).
- `app.package`: `"app.progres.webetu"`.
- `ui`: Login button text, success/error dialog texts, and reservation-list markers (including `reservations_empty_markers: ["لا توجد حجوزات"]`).
- `notifications`: Local macOS notifications (always writes `logs/last_report.txt`); optional Telegram via `telegram_enabled: true` plus `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`.

### Usage
```bash
source .venv/bin/activate

# Validate configuration
python -m src.main check-config

# Run once (follows dry_run in config/settings.yaml)
python -m src.main run

# Override to run live immediately
python -m src.main run --live

# View persisted reservation history
python -m src.main history

# Clear UNCERTAIN/SUBMITTING entries after verifying manually in the app
python -m src.main clear-uncertain
```

#### Automated Daily Scheduling (`launchd`)
`start_bot.sh` installs and loads two LaunchAgents — one for Appium (`127.0.0.1:4723`) and one for the scheduler (`00:05 Africa/Algiers`). Appium logs are written to `~/Library/Logs/progress-meal-bot/` to avoid macOS TCC `~/Documents` restrictions for `launchd`.

```bash
# Start both Appium and the daily scheduler
./scripts/start_bot.sh

# Check status
launchctl list | grep progress-meal-bot

# Stop both services
./scripts/stop_bot.sh
```

> Keep the Mac awake around `00:05` (e.g., `sudo pmset repeat wakeorpoweron MTWRFSU 00:00:00`) and keep the phone plugged in over USB without a blocking secure lock screen.

---

## Android Experimental Version

An isolated Gradle project under `android/` migrates the bot toward fully standalone execution on Android **without a Mac, USB cable, ADB, or Appium**.

### Current Capabilities (Phase 1 — Verified)
Verified on **OPPO CPH2121 (Android 12 / API 31 / `arm64-v8a`)**:
- Initializes embedded **Python `3.13.16`** via **Chaquopy `17.2.0`**
- Syncs the 12 reusable Python modules directly from `src/` (plus `tests/fakes.py`) via the Gradle `syncSharedPython` task — **no divergent fork**
- Loads `PyYAML 6.0.3` (`chaquopy-libyaml 0.2.5`) and `tzdata 2026.6` (`ZoneInfo("Africa/Algiers")`)
- Runs Arabic date parsing checks via `src/ui_parse.py`
- Persists run and reservation records to app-internal SQLite (`3.53.4`)
- Executes `src/engine.py` end-to-end against `FakePortal` in `DRY_RUN` mode (`0` real confirmations)

> **Honest limitation:** Real interaction with `app.progres.webetu` (`AccessibilityService`), Android Keystore credential storage, configuration UI, `AlarmManager` scheduling, and live booking are **not implemented yet** on Android.

### Prerequisites
- JDK 17 (`arm64`)
- Android SDK (`compileSdk 35`, `minSdk 30`, `targetSdk 34`, `build-tools`)
- Local Python `3.13` matching the embedded version (`/opt/homebrew/bin/python3.13` configured in `android/app/build.gradle.kts`)
- Gradle wrapper (`8.11.1`, included in `android/`)
- 64-bit Android device (`arm64-v8a`) with USB debugging for install/testing

### Build & Install Debug APK
```bash
cd android

# Build APK (approx. 28 MB debug build for arm64-v8a)
./gradlew assembleDebug --no-daemon

# Install on connected Android device
adb install -r app/build/outputs/apk/debug/app-debug.apk

# Launch and inspect Phase 1 smoke-test output
adb shell am start -W -n com.progressmealbot.app/.MainActivity
adb logcat -s ProgressMealBot:I AndroidRuntime:E
```

Note: Update `sdk.dir` in `android/local.properties` (gitignored) and `buildPython` in `android/app/build.gradle.kts` if your local SDK or Python 3.13 paths differ.

---

## Testing

Run the full macOS test suite and bytecode check from the repository root:

```bash
source .venv/bin/activate
python3 -m pytest -q
python3 -m compileall -q src tests
```

Latest verified test output:
- `91 passed` across `tests/test_all.py` and `tests/test_reservation_safety.py`
- Covers booking logic, duplicate prevention, uncertain-state halting, Arabic textual dates & digits, short reservation meal labels, real captured XML dumps, tile-color selection detection, dialog dismissal, scheduling, SQLite persistence, and CLI `history`.

---

## Roadmap

The macOS bot remains active and untouched throughout the Android migration. Planned phases:

1. **Phase 1 — Android Skeleton & Embedded Python *(Done)*:** Gradle + Chaquopy setup, direct reuse of core `src/` modules, `FakePortal` dry-run verified on OPPO CPH2121.
2. **Phase 2 — Accessibility Integration:** Implement `MealAccessibilityService` and `AndroidAccessibilityPortal`, serialize `AccessibilityNodeInfo` to Appium-compatible XML, and validate parser parity with real dumps.
3. **Phase 3 — Credentials & Configuration UI:** Add Android Keystore-backed `SecretStore`, full `MainActivity` controls (restaurant, meals, dry-run/live, history, clear uncertain), and app-internal storage for config/DB/reports.
4. **Phase 4 — Scheduling & Notifications:** Add `AlarmManager` (`setExactAndAllowWhileIdle`), `ForegroundService` with `WakeLock`, `BootReceiver`, timezone/clock-change rescheduling, and ColorOS battery/auto-launch checklist.
5. **Phase 5 — Parallel Dry-Run Validation & Cutover:** Run Android in dry-run mode alongside macOS, verify screen-off/reboot/lock-screen behavior, run one controlled single-meal live test, and only then manually stop the macOS LaunchAgents.

---

## Security & Repository Hygiene

- Never commit `.env`, `data/*.db`, `logs/`, `screenshots/`, `android/local.properties`, APKs, or signing keys (excluded via `.gitignore` and `android/.gitignore`).
- Passwords are never stored in YAML configuration files or printed in logs/notifications.
