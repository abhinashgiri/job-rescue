#!/usr/bin/env bash
# One-command start for Job Rescue (macOS / Linux).
# First run: creates .venv, installs the libraries and the Chromium the apply agent drives.
# Later runs: just starts the app. Extra arguments go to the app (e.g. --port 9000, --no-open).
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "Python 3.11 or newer is needed (python3 was not found)." >&2
  exit 1
fi
if ! "$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python 3.11 or newer is needed; found $("$PYTHON" --version 2>&1)." >&2
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  echo "Setting up (first run only)..."
  "$PYTHON" -m venv .venv
fi

# Reinstall only when requirements.txt changed since the last successful install.
STAMP=.venv/.requirements.sha
WANT="$(.venv/bin/python -c 'import hashlib,sys; print(hashlib.sha256(open("requirements.txt","rb").read()).hexdigest())')"
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$WANT" ]; then
  echo "Installing libraries..."
  .venv/bin/python -m pip install --quiet --upgrade pip
  .venv/bin/python -m pip install --quiet -r requirements.txt
  echo "$WANT" > "$STAMP"
fi

# The browser the apply agent drives. Skipped when already installed.
if [ -z "${JOBRESCUE_SKIP_BROWSER:-}" ] && [ ! -f .venv/.chromium-installed ]; then
  echo "Installing Chromium for the apply agent (one time, about 150 MB)..."
  .venv/bin/python -m playwright install chromium
  touch .venv/.chromium-installed
fi

exec .venv/bin/python -m jobrescue "$@"
