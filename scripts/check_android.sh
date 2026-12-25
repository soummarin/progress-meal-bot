#!/usr/bin/env bash
# Phone: Settings > About > tap Build number x7 > Developer options > enable USB debugging.
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
for d in "$HOME"/.nvm/versions/node/*/bin; do
  [ -d "$d" ] && export PATH="$d:$PATH"
done
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
export ANDROID_SDK_ROOT="${ANDROID_SDK_ROOT:-$ANDROID_HOME}"
adb start-server
adb devices -l
echo; echo "If your phone shows 'unauthorized', accept the RSA prompt on the phone."
echo "Appium doctor:"; appium driver list --installed 2>&1 | head
