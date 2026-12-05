#!/usr/bin/env bash
# Phone: Settings > About > tap Build number x7 > Developer options > enable USB debugging.
adb start-server
adb devices -l
echo; echo "If your phone shows 'unauthorized', accept the RSA prompt on the phone."
echo "Appium doctor:"; appium driver list --installed 2>&1 | head
