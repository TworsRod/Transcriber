#!/bin/bash
cd "$(dirname "$0")" || exit 1
echo "=== Live Transcriber setup (Mac) ==="
if [ ! -f requirements.txt ]; then
  echo "ERROR: requirements.txt not found in $(pwd). Keep all files together (unzip the whole project)."
  read -n 1 -s -r -p "Press any key to close..."; exit 1
fi
# Find Python 3.10-3.12 (3.13+ is too new for some parts)
PY=""
for c in python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,12) else 1)' 2>/dev/null; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  echo "ERROR: No suitable Python found. This app needs Python 3.10, 3.11 or 3.12."
  echo "Install Python 3.12 (macOS 64-bit universal installer) from:"
  echo "  https://www.python.org/downloads/release/python-31210/"
  echo "Then double-click install_mac.command again."
  read -n 1 -s -r -p "Press any key to close..."; exit 1
fi
echo "Using: $($PY --version)"
rm -rf .venv
"$PY" -m venv .venv || { echo "ERROR: could not create environment."; read -n 1 -s -r -p "Press any key..."; exit 1; }
source .venv/bin/activate
pip install --upgrade pip && pip install --only-binary=:all: -r requirements.txt || {
  echo; echo "ERROR: Setup failed (see above). Screenshot this window and send it to Claude."
  read -n 1 -s -r -p "Press any key to close..."; exit 1; }
# Desktop shortcut
cat > "$HOME/Desktop/Live Transcriber.command" <<LAUNCH
#!/bin/bash
exec "$(pwd)/start_mac.command"
LAUNCH
chmod +x "$HOME/Desktop/Live Transcriber.command" 2>/dev/null
echo
echo "Setup done. Open 'Live Transcriber' from your Desktop (or double-click start_mac.command)."
