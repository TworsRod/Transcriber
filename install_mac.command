#!/bin/bash
cd "$(dirname "$0")"
echo "=== Live Transcriber setup (Mac) ==="
if ! command -v python3 >/dev/null; then
  echo "Python 3 is missing. Install it from https://www.python.org/downloads/ then run this again."
  exit 1
fi
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
echo
echo "Setup done. Double-click start_mac.command to open the app."
