#!/bin/bash
# Always run from the folder this file lives in
cd "$(dirname "$0")" || exit 1
if [ ! -f app.py ]; then
  echo "ERROR: app.py was not found next to this file ($(pwd))."
  echo "Keep ALL the files together in one folder. Download the whole project as a ZIP and unzip it."
  read -n 1 -s -r -p "Press any key to close..."; exit 1
fi
if [ ! -f .venv/bin/activate ]; then
  echo "Setup has not been run yet. Double-click install_mac.command first."
  read -n 1 -s -r -p "Press any key to close..."; exit 1
fi
source .venv/bin/activate
python app.py || read -n 1 -s -r -p "Something went wrong. Press any key to close..."
