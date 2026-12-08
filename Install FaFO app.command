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
PLIST="$APP/Contents/Info.plist"
PB=/usr/libexec/PlistBuddy
if [ -f "$ICNS" ]; then
  cp "$ICNS" "$APP/Contents/Resources/FaFO.icns"
  cp "$ICNS" "$APP/Contents/Resources/applet.icns"
fi

# An asset catalog, when present, wins over CFBundleIconFile — drop the reference to it.
"$PB" -c "Delete :CFBundleIconName" "$PLIST" >/dev/null 2>&1 || true

for key in CFBundleName CFBundleDisplayName; do
  "$PB" -c "Set :$key FaFO" "$PLIST" >/dev/null 2>&1 \
    || "$PB" -c "Add :$key string FaFO" "$PLIST" >/dev/null 2>&1 || true
done
"$PB" -c "Set :CFBundleIconFile FaFO.icns" "$PLIST" >/dev/null 2>&1 \
  || "$PB" -c "Add :CFBundleIconFile string FaFO.icns" "$PLIST" >/dev/null 2>&1 || true

# Ad-hoc signature so macOS runs it without complaints, then refresh the icon caches.
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
touch "$APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" >/dev/null 2>&1 || true
killall Dock >/dev/null 2>&1 || true

if ! "$PB" -c "Print :CFBundleIconFile" "$PLIST" 2>/dev/null | grep -qi icns; then
  echo "Warning: could not point the app at FaFO.icns — set it by hand (see README)."
fi

echo "Built $APP"
echo "Drag it from the Finder window into the Dock."
open -R "$APP"
