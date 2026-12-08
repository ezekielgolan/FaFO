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
  echo "Note: OPENAI_API_KEY is not set — AI renaming is off (organize-only still works)."
  echo "      Put it in \"$PWD/$ENV_FILE\" as: OPENAI_API_KEY=sk-..."
fi

export WORKSPACE_DIR="${WORKSPACE_DIR:-$HOME/FaFO-workspace}"

( sleep 2; open "$URL" ) &
exec .venv/bin/python3 web_app.py
