"""Run the app with fake devices so you can look at it:  python tests/ui_demo.py  (then open the printed address)."""
import os, sys, tempfile, threading
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import config, web

if __name__ == "__main__":
    root = fakes.install(tempfile.mkdtemp(prefix="lt-demo-"))
    if os.environ.get("LT_DEMO_SLIDES"):  # a module with slides, and a note that mis-hears one of its words
        import json
        from lt import projects, store
        pr = projects.Project("Leases"); pr._ensure()
        (pr.files_dir / "w.pptx").write_bytes(b"")
        (pr.files_dir / "w.pptx.json").write_text(json.dumps([{"loc": f"slide {i}", "text": t} for i, t in enumerate(
            ["Lease accounting overview", "Right-of-use asset", "Depreciation schedule", "Lessee obligations"], 1)]))
        m = store.list_metas()[0]
        se = store.Session.load(config.DATA_DIR / m["id"])
        se.meta["module"] = "Leases"; se.segments[0]["text"] += " The deprecation charge is straight line."; se.save()
    httpd, state = web.make_server(int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
    state.token = "demo"
    print(f"http://127.0.0.1:{httpd.server_address[1]}/?t=demo", flush=True)
    httpd.serve_forever()
