from __future__ import annotations
import os
from dataclasses import dataclass, field
from pathlib import Path

from .models import Meal

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path | None = None) -> None:
    p = path or ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass
class Config:
    restaurant: str = ""
    meals: dict = field(default_factory=lambda: {"breakfast": True, "lunch": True, "dinner": True})
    time: str = "00:05"
    timezone: str = "Africa/Algiers"
    catch_up_grace_hours: int = 6
    notifications_enabled: bool = True
    telegram_enabled: bool = False
    max_attempts: int = 3
    backoff_seconds: int = 30
    dry_run: bool = True
    reservation_list_validated: bool = False
    require_selection_state: bool = True
    appium_url: str = "http://127.0.0.1:4723"
    udid: str = ""
    app_package: str = ""
    ui: dict = field(default_factory=dict)
    db_path: str = str(ROOT / "data" / "bot.db")

    @property
    def wanted_meals(self):
        return [m for m in Meal if self.meals.get(m.value, False)]

    def validate(self):
        problems = []
        if not self.restaurant or self.restaurant == "MY_SELECTED_RESTAURANT":
            problems.append("restaurant is not configured")
        if not self.wanted_meals:
            problems.append("no meals enabled")
        try:
            h, m = map(int, self.time.split(":"))
            assert 0 <= h < 24 and 0 <= m < 60
        except Exception:
            problems.append("schedule.time must be HH:MM")
        return problems


def load_config(path: str | Path | None = None) -> Config:
    import yaml
    p = Path(path) if path else ROOT / "config" / "settings.yaml"
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    sch, nt, rt = raw.get("schedule", {}), raw.get("notifications", {}), raw.get("retries", {})
    ap, app, sf = raw.get("appium", {}), raw.get("app", {}), raw.get("safety", {})
    return Config(
        restaurant=raw.get("restaurant", ""),
        meals={**{"breakfast": True, "lunch": True, "dinner": True}, **raw.get("meals", {})},
        time=sch.get("time", "00:05"),
        timezone=sch.get("timezone", "Africa/Algiers"),
        catch_up_grace_hours=int(sch.get("catch_up_grace_hours", 6)),
        notifications_enabled=bool(nt.get("enabled", True)),
        telegram_enabled=bool(nt.get("telegram_enabled", False)),
        max_attempts=int(rt.get("max_attempts", 3)),
        backoff_seconds=int(rt.get("backoff_seconds", 30)),
        dry_run=bool(raw.get("dry_run", True)),
        reservation_list_validated=bool(sf.get("reservation_list_validated", False)),
        require_selection_state=bool(sf.get("require_selection_state", True)),
        appium_url=ap.get("url", "http://127.0.0.1:4723"),
        udid=ap.get("udid", ""),
        app_package=app.get("package", ""),
        ui=raw.get("ui", {}) or {},
    )
