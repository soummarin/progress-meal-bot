#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }
brew install node python@3.12 || true
brew install --cask android-platform-tools || true
npm install -g appium
appium driver install uiautomator2
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
echo "Setup done. Edit .env and config/settings.yaml, then run scripts/check_android.sh"
