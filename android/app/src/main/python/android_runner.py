"""Android Phase 1 smoke-test runner.

Directly imports the existing repository Python core (`src/*`) and `tests/fakes.py`
synced into the APK by Gradle. Runs ONLY against FakePortal with `dry_run=True`.
No real Progress app interaction or booking occurs in Phase 1.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from src.config import Config
from src.db import DB
from src.engine import run_once
from src.models import Meal
from src.report import format_report
from src.scheduler import next_run
from src.ui_parse import find_dates
from tests.fakes import FakePortal

TIMEZONE = "Africa/Algiers"
RESTAURANT = "الإقامة الجامعية زروقي ميمونة"


def run_phase1_smoke_test(files_dir: str) -> str:
    """Exercise Python runtime, PyYAML, tzdata/ZoneInfo, SQLite, ui_parse, scheduler, and engine."""
    tz = ZoneInfo(TIMEZONE)
    now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(tz)
    today = now_local.date()

    # 1) PyYAML round-trip check
    sample_cfg = yaml.safe_load(
        f'restaurant: "{RESTAURANT}"\ndry_run: true\nschedule:\n  time: "00:05"\n  timezone: "{TIMEZONE}"\n'
    )

    # 2) Scheduler check (pure function, no polling loop)
    nxt = next_run(now_utc, "00:05", TIMEZONE)

    # 3) Arabic date parsing check using existing src/ui_parse.py
    parsed_dates, date_problems = find_dates("الأربعاء 23 ديسمبر", today=date(2026, 12, 22))

    # 4) SQLite persistence check in app-internal filesDir (isolated Phase 1 DB)
    db_path = Path(files_dir) / "phase1_smoke.db"
    if db_path.exists():
        db_path.unlink()
    db = DB(str(db_path))
    try:
        # 5) Run existing src/engine.py against FakePortal with dry_run=True ONLY
        cfg = Config(
            restaurant=RESTAURANT,
            dry_run=True,
            timezone=TIMEZONE,
            db_path=str(db_path),
            meals={"breakfast": True, "lunch": True, "dinner": True},
        )
        portal = FakePortal(
            today=today,
            days=3,
            reservations={(today, RESTAURANT, Meal.LUNCH)},
            restaurants=(RESTAURANT,),
        )
        rep = run_once(portal, cfg, db, now_utc)
        report_text = format_report(rep)

        history_rows = db.history()
        confirm_calls = len(portal.confirm_calls)
        runs_count = db.c.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    finally:
        db.close()

    reused_modules = [
        "src.models",
        "src.dates",
        "src.portal",
        "src.engine",
        "src.ui_parse",
        "src.reservation_reader",
        "src.db",
        "src.report",
        "src.config",
        "src.scheduler",
        "src.notify",
        "tests.fakes",
    ]
    # Ensure reservation_reader and notify also import cleanly in the embedded runtime.
    import src.dates  # noqa: F401
    import src.notify  # noqa: F401
    import src.reservation_reader  # noqa: F401

    ok = (
        rep.status == "DRY_RUN"
        and confirm_calls == 0
        and len(history_rows) == 1
        and runs_count == 1
        and parsed_dates == [date(2026, 12, 23)]
        and not date_problems
        and sample_cfg["dry_run"] is True
        and sample_cfg["restaurant"] == RESTAURANT
    )

    result = {
        "ok": ok,
        "python_version": sys.version.split()[0],
        "yaml_version": getattr(yaml, "__version__", "unknown"),
        "sqlite_version": sqlite3.sqlite_version,
        "timezone": TIMEZONE,
        "local_now": now_local.isoformat(timespec="seconds"),
        "next_run": nxt.isoformat(timespec="seconds"),
        "date_parse_sample": [d.isoformat() for d in parsed_dates],
        "date_parse_problems": date_problems,
        "db_path": str(db_path),
        "db_runs_count": runs_count,
        "db_history_count": len(history_rows),
        "run_status": rep.status,
        "confirm_calls": confirm_calls,
        "reused_modules": reused_modules,
        "report": report_text,
    }
    return json.dumps(result, ensure_ascii=False, indent=2)
