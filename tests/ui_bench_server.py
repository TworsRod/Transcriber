"""Demo server with one 3-hour-style note (3,000 lines) for tests/ui_bench.js."""
import sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import store, web

root = Path(fakes.install(tempfile.mkdtemp(prefix="lt-bench-")))
s = store.Session.create("LONG", "Three hour lecture", root=root)
for i in range(3000):
    s.add_segment(i * 3.6, i * 3.6 + 3.4, f"Line {i}: lessees recognise a right-of-use asset and a lease liability under IFRS 16.", "Mic")
s.save()
httpd, state = web.make_server(8766)
state.token = "demo"
print("ready", flush=True)
httpd.serve_forever()
