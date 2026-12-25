#!/usr/bin/env bash
# Installs LaunchAgents that keep Appium and the scheduler alive across logins/restarts.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
for d in "$HOME"/.nvm/versions/node/*/bin; do
  [ -d "$d" ] && export PATH="$d:$PATH"
done
APPIUM_BIN="$(command -v appium || true)"
if [ -z "$APPIUM_BIN" ]; then
  echo "appium not found in PATH or ~/.nvm; run ./scripts/setup_mac.sh first" >&2
  exit 1
fi
NODE_BIN="$(dirname "$APPIUM_BIN")"
NODE_EXE="$NODE_BIN/node"
if [ ! -x "$NODE_EXE" ]; then
  NODE_EXE="$(command -v node || true)"
fi
APPIUM_JS="$("$NODE_EXE" -e 'console.log(require("fs").realpathSync(process.argv[1]))' "$APPIUM_BIN")"
ANDROID_SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"

APPIUM_PLIST="$HOME/Library/LaunchAgents/com.user.progress-meal-bot.appium.plist"
PLIST="$HOME/Library/LaunchAgents/com.user.progress-meal-bot.plist"
LOG_DIR="$HOME/Library/Logs/progress-meal-bot"
mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR" "$ROOT/logs"

# Keep LaunchAgent stdout/stderr outside ~/Documents to avoid macOS TCC xpcproxy spawn denials (exit 78),
# and run node directly rather than a #!/usr/bin/env symlink.
cat > "$APPIUM_PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.user.progress-meal-bot.appium</string>
<key>WorkingDirectory</key><string>$HOME</string>
<key>EnvironmentVariables</key><dict>
  <key>PATH</key><string>$NODE_BIN:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  <key>ANDROID_HOME</key><string>$ANDROID_SDK</string>
  <key>ANDROID_SDK_ROOT</key><string>$ANDROID_SDK</string>
</dict>
<key>ProgramArguments</key><array>
<string>$NODE_EXE</string><string>$APPIUM_JS</string><string>--address</string><string>127.0.0.1</string><string>--port</string><string>4723</string></array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
<key>StandardOutPath</key><string>$LOG_DIR/appium.log</string>
<key>StandardErrorPath</key><string>$LOG_DIR/appium.err</string>
</dict></plist>
PL

cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.user.progress-meal-bot</string>
<key>WorkingDirectory</key><string>$ROOT</string>
<key>ProgramArguments</key><array>
<string>$ROOT/.venv/bin/python</string><string>-m</string><string>src.main</string><string>schedule</string></array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
<key>StandardOutPath</key><string>$LOG_DIR/launchd.out</string>
<key>StandardErrorPath</key><string>$LOG_DIR/launchd.err</string>
</dict></plist>
PL

launchctl unload "$APPIUM_PLIST" 2>/dev/null || true
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$APPIUM_PLIST"
launchctl load "$PLIST"
echo "Started Appium + scheduler. Status: launchctl list | grep progress-meal-bot"
echo "Prevent Mac sleep at 00:05 and keep phone unlocked/plugged in (see README)."
