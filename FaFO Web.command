#!/bin/bash
# Double-click launcher for the FaFO web UI on macOS.
# Keep the Terminal window open while you use the app; Ctrl-C or closing it stops the server.

set -euo pipefail

# Find the repo folder even when this file is reached through a Desktop alias/symlink.
SOURCE="${BASH_SOURCE[0]}"
while [ -L "$SOURCE" ]; do
  DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
  SOURCE="$(readlink "$SOURCE")"
  [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
cd "$(cd -P "$(dirname "$SOURCE")" && pwd)"

URL="http://localhost:3000"

# Already running? Just bring up the browser.
if curl -sf "$URL/" >/dev/null 2>&1; then
  echo "FaFO is already running — opening it. Quit it in its own Terminal window to pick up changes."
  open "$URL"
  exit 0
fi

# Optional local secrets, the same file the CLI launcher reads.
ENV_FILE="files and folders organizer - .env"
if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
  if [ -n "${OPENAI_API_KEY:-}" ]; then
    echo "OpenAI key loaded from $PWD/$ENV_FILE"
  else
    echo "Note: $PWD/$ENV_FILE exists but has no OPENAI_API_KEY=sk-... line."
  fi
else
  echo "Note: no key file at $PWD/$ENV_FILE"
fi

if [ ! -x .venv/bin/python3 ]; then
  echo "Setting up the Python environment (first run only)…"
  python3 -m venv .venv
  .venv/bin/pip install --quiet --upgrade pip
  .venv/bin/pip install --quiet -r web_requirements.txt
  echo "Done."
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "Note: ffmpeg is not installed (only needed for video files)."
fi

if [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "AI renaming is off (organize-only still works) until a key is set."
fi

export WORKSPACE_DIR="${WORKSPACE_DIR:-$HOME/FaFO-workspace}"

( sleep 2; open "$URL" ) &
exec .venv/bin/python3 web_app.py
