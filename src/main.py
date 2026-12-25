from __future__ import annotations
import argparse, logging, sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from .config import ROOT, Config, load_config, load_dotenv
from .db import DB
from .engine import run_once
from .notify import notify
from .report import format_report
from .scheduler import run_with_retries, serve


def setup_logging():
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = RotatingFileHandler(ROOT / "logs" / "bot.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=[fh, sh])


def build_runner(cfg: Config, db: DB):
    from . import credentials
    from .appium_device import AppiumPortal

    def runner():
        portal = AppiumPortal(cfg, credentials.get_password, credentials.reg_number)
        try:
            rep = run_once(portal, cfg, db, datetime.now(timezone.utc))
        finally:
            portal.close()
        try:
            notify(cfg, "Progress Meal Bot", format_report(rep))
        except Exception:
            logging.getLogger("main").exception("notification failed")
        return rep
    return runner


def main(argv=None):
    ap = argparse.ArgumentParser(prog="progress-meal-bot")
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "schedule"):
        p = sub.add_parser(name)
        p.add_argument("--live", action="store_true", help="really press confirm (default: dry-run)")
    for name in ("setup-credentials", "check-config", "history", "clear-uncertain"):
        sub.add_parser(name)
    a = ap.parse_args(argv)

    load_dotenv()
    setup_logging()
    cfg = load_config(a.config)
    if a.cmd == "setup-credentials":
        from . import credentials
        credentials.setup_interactive(); return 0
    if a.cmd == "check-config":
        probs = cfg.validate() + ([] if cfg.app_package else ["app.package not set"])
        print("\n".join(probs) or "config OK"); return 1 if probs else 0

    db = DB(cfg.db_path)
    if a.cmd == "history":
        for r in db.history():
            print(r["res_date"], r["meal"], r["status"], r["restaurant"])
        return 0
    if a.cmd == "clear-uncertain":
        print(f"cleared {db.clear_uncertain()} unresolved entries"); return 0

    if getattr(a, "live", False):
        cfg.dry_run = False
    probs = cfg.validate()
    if not cfg.dry_run and not cfg.reservation_list_validated:
        probs.append("live mode requires safety.reservation_list_validated: true (see README Phase 4)")
    if probs:
        print("Refusing to start:\n- " + "\n- ".join(probs)); return 2
    runner = build_runner(cfg, db)
    if a.cmd == "run":
        try:
            rep = run_with_retries(runner, cfg.max_attempts, cfg.backoff_seconds)
        except Exception as e:
            logging.getLogger("main").exception("run failed before the engine started")
            print(f"Run failed before starting: {type(e).__name__}: {e}"); return 1
        return 0 if rep.status in ("COMPLETED", "DRY_RUN") else 1
    serve(cfg, db, runner)
    return 0


if __name__ == "__main__":
    sys.exit(main())
