#!/usr/bin/env bash
# 1) Open the Student Portal app on the phone (leave it in front). 2) Run this script.
set -euo pipefail
echo "== Foreground app (package/activity) =="
adb shell dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -3
echo; echo "Put the package name (before the '/') into config/settings.yaml -> app.package"
mkdir -p screenshots
adb shell uiautomator dump /sdcard/ui.xml >/dev/null && adb pull /sdcard/ui.xml screenshots/ui_dump.xml >/dev/null
echo "UI hierarchy saved to screenshots/ui_dump.xml (review it before sharing: it may contain on-screen text)."
echo "If the dump is nearly empty, the app hides its UI (FLAG_SECURE/Flutter w/o semantics) - tell me."
