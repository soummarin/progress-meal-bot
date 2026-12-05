from __future__ import annotations
import logging, os, subprocess, sys, urllib.parse, urllib.request
from pathlib import Path

from .config import ROOT, Config

log = logging.getLogger("notify")


def notify(cfg: Config, title: str, body: str) -> None:
    """Local notification first; Telegram optional. Never include credentials in `body`."""
    (ROOT / "logs").mkdir(exist_ok=True)
    (ROOT / "logs" / "last_report.txt").write_text(body, encoding="utf-8")
    print(body)
    if not cfg.notifications_enabled:
        return
    if sys.platform == "darwin":
        short = body.splitlines()[-1][:200].replace('"', "'")
        try:
            subprocess.run(["osascript", "-e", f'display notification "{short}" with title "{title}"'],
                           timeout=10, check=False)
        except Exception:
            log.warning("local notification failed")
    if cfg.telegram_enabled:
        _telegram(body)


def _telegram(text: str) -> None:
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        log.warning("telegram enabled but TELEGRAM_BOT_TOKEN/CHAT_ID missing")
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=data, timeout=15)
    except Exception as e:
        log.warning("telegram send failed: %s", type(e).__name__)  # don't log URL (contains token)
