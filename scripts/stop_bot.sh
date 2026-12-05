#!/usr/bin/env bash
PLIST="$HOME/Library/LaunchAgents/com.user.progress-meal-bot.plist"
launchctl unload "$PLIST" 2>/dev/null && echo "Stopped." || echo "Not loaded."
