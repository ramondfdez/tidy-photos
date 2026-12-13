#!/usr/bin/env bash
# Start Tidy Photos and open the browser. Usage: ./start.sh [--port 9000] [--no-browser]
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is required (https://www.python.org/downloads/ or 'brew install python')." >&2
  exit 1
fi

exec python3 app.py "$@"
