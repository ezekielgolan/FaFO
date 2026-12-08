#!/bin/bash
# Builds ~/Applications/FaFO.app — a real macOS app with the FaFO icon that starts the web UI
# in Terminal. Re-run this after moving the repo; it always rebuilds the app from scratch.
#
# (A hand-written .app whose executable is a shell script is what macOS kept refusing to
# launch from the Dock. osacompile produces a normal applet that launches reliably.)

set -euo pipefail

cd "$(cd -P "$(dirname "$0")" && pwd)"
REPO="$PWD"
LAUNCHER="$REPO/FaFO Web.command"
ICNS="$REPO/static/AppIcon.icns"
APP="$HOME/Applications/FaFO.app"

if [ ! -f "$LAUNCHER" ]; then
  echo "FaFO Web.command is missing next to this script."
  exit 1
fi

mkdir -p "$HOME/Applications"
rm -rf "$APP"

TMP="$(mktemp "${TMPDIR:-/tmp}/fafo.XXXXXX").applescript"
cat > "$TMP" <<APPLESCRIPT
on run
	do shell script "open -a Terminal " & quoted form of "$LAUNCHER"
end run
APPLESCRIPT

osacompile -o "$APP" "$TMP"
rm -f "$TMP"

# Give the applet the FaFO icon and name.
if [ -f "$ICNS" ]; then
  cp "$ICNS" "$APP/Contents/Resources/applet.icns"
fi
for key in CFBundleName CFBundleDisplayName; do
  /usr/libexec/PlistBuddy -c "Set :$key FaFO" "$APP/Contents/Info.plist" >/dev/null 2>&1 || true
done
/usr/libexec/PlistBuddy -c "Set :CFBundleIconFile applet" "$APP/Contents/Info.plist" >/dev/null 2>&1 || true

# Ad-hoc signature so macOS runs it without complaints, then refresh the icon caches.
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
touch "$APP"
killall Dock >/dev/null 2>&1 || true

echo "Built $APP"
echo "Drag it from the Finder window into the Dock."
open -R "$APP"
