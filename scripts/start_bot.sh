#!/usr/bin/env bash
# Installs a LaunchAgent that keeps the scheduler alive across logins/restarts.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLIST="$HOME/Library/LaunchAgents/com.user.progress-meal-bot.plist"
mkdir -p "$HOME/Library/LaunchAgents" "$ROOT/logs"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.user.progress-meal-bot</string>
<key>WorkingDirectory</key><string>$ROOT</string>
<key>ProgramArguments</key><array>
<string>$ROOT/.venv/bin/python</string><string>-m</string><string>src.main</string><string>schedule</string></array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
<key>StandardOutPath</key><string>$ROOT/logs/launchd.out</string>
<key>StandardErrorPath</key><string>$ROOT/logs/launchd.err</string>
</dict></plist>
PL
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "Started. Status: launchctl list | grep progress-meal-bot"
echo "Note: Appium server must be running (appium &) - see README. Prevent sleep at 00:05, see README."
