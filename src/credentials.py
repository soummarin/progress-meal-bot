"""macOS Keychain storage. The password is typed only into the `security` prompt (never
passes through this program's argv/logs). Registration number comes from env PORTAL_REG_NUMBER."""
from __future__ import annotations
import os, subprocess

SERVICE = "progress-meal-bot"


def reg_number() -> str:
    v = os.environ.get("PORTAL_REG_NUMBER", "")
    if not v:
        raise RuntimeError("PORTAL_REG_NUMBER missing (set it in .env)")
    return v


def setup_interactive() -> None:
    user = reg_number()
    # `-w` as last option => security prompts for the password itself (hidden input).
    subprocess.run(["security", "add-generic-password", "-a", user, "-s", SERVICE, "-U", "-w"], check=True)
    print("Password stored in macOS Keychain.")


def get_password() -> str:
    r = subprocess.run(["security", "find-generic-password", "-a", reg_number(), "-s", SERVICE, "-w"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("password not found in Keychain; run: python -m src.main setup-credentials")
    return r.stdout.rstrip("\n")
