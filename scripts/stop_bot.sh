#!/usr/bin/env bash
PLIST="$HOME/Library/LaunchAgents/com.user.progress-meal-bot.plist"
APPIUM_PLIST="$HOME/Library/LaunchAgents/com.user.progress-meal-bot.appium.plist"
launchctl unload "$PLIST" 2>/dev/null && echo "Stopped bot." || echo "Bot not loaded."
launchctl unload "$APPIUM_PLIST" 2>/dev/null && echo "Stopped Appium." || echo "Appium not loaded."
