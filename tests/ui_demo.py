"""Run the app with fake devices so you can look at it:  python tests/ui_demo.py  (then open the printed address)."""
import sys, tempfile, threading
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import web

if __name__ == "__main__":
    root = fakes.install(tempfile.mkdtemp(prefix="lt-demo-"))
    httpd, state = web.make_server(int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
    state.token = "demo"
    print(f"http://127.0.0.1:{httpd.server_address[1]}/?t=demo", flush=True)
    httpd.serve_forever()
