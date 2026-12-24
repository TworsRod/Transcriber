"""Stand-ins for the microphone, speech model and AI, so the app can be run and tested without any of them."""
import sys, time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lt import audio, config, engine, llm, selftest, store, web  # noqa: E402

SCRIPT = [
    "Today we're looking at IFRS 16 and how lessees account for leases.",
    "Under the old standard, operating leases stayed off the balance sheet.",
    "Now almost every lease creates a right-of-use asset and a lease liability.",
    "The liability is the present value of the remaining lease payments.",
    "Discount them at the rate implicit in the lease, or the incremental borrowing rate.",
    "Next week's tutorial covers the journal entries, so please read chapter seven.",
]
NOTES = """## Summary
The lecture introduced **IFRS 16** and how lessees now recognise almost every lease on the balance sheet.

## Key points
- Under the old standard, operating leases stayed off the balance sheet.
- A lease now creates a right-of-use asset and a lease liability.
- The liability is the present value of remaining lease payments, discounted at the rate implicit in the lease or the incremental borrowing rate.

## Definitions & terms
- **Right-of-use asset**: the lessee's right to use the leased item over the lease term.

## Action items / deadlines
- Read chapter seven before next week's tutorial on journal entries.
"""


class Seg:
    def __init__(self, text, start=0, end=1):
        self.text, self.start, self.end = text, start, end


class Model:
    def __init__(self):
        self.i = 0

    def transcribe(self, data, **kw):
        import os
        if os.environ.get("LT_FAKE_SLOW") and kw.get("beam_size") != 1:
            time.sleep(float(os.environ["LT_FAKE_SLOW"]))  # lets tests watch jobs queue up
        secs = len(data) / 16000
        sentence = SCRIPT[self.i % len(SCRIPT)]
        if kw.get("beam_size") == 1:  # live typing: only the words heard so far
            words = sentence.split()
            n = max(1, min(len(words), int(secs * 2.6)))
            return iter([Seg(" ".join(words[:n]), 0, secs)]), None
        self.i += 1
        return iter([Seg(sentence, 0, secs)]), None


class Rec:
    def __init__(self, level, pace):
        self.level, self.pace, self.n = level, pace, 0

    def __enter__(self): return self
    def __exit__(self, *a): return False

    def record(self, numframes):
        self.n += 1
        time.sleep(self.pace)
        talk = (self.n // 28) % 2 == 0   # 7 s of speech, 7 s of quiet
        x = np.random.default_rng(self.n).standard_normal(numframes) * (self.level if talk else 0.0)
        return x.reshape(-1, 1).astype(np.float32)


class Dev:
    def __init__(self, level=0.1, pace=0.25): self.level, self.pace = level, pace
    def recorder(self, samplerate, channels, blocksize): return Rec(self.level, self.pace)


class PingRec(Rec):
    def record(self, numframes):
        x = super().record(numframes)
        return x + (0.5 * np.sin(2 * np.pi * selftest.PING_HZ * np.arange(numframes) / 16000)).reshape(-1, 1).astype(np.float32)


class Speakers(Dev):
    """Computer audio that hears the setup test's ping."""
    def recorder(self, samplerate, channels, blocksize): return PingRec(self.level, self.pace)


def fake_generate(model, prompt, timeout=0, on_token=None, max_tokens=None, should_cancel=None):
    if "Question:" in prompt:
        text = "Lessees recognise a right-of-use asset and a lease liability for almost every lease [1]."
    elif "revision flashcards" in prompt:
        text = "Q: What does a lessee record at the start of a lease?\nA: A right-of-use asset and a lease liability.\n\nQ: How is the liability measured?\nA: The present value of the remaining lease payments."
    elif "practice questions" in prompt:
        text = "Q: A lessee signs a 3-year lease. What does it record on day one?\nA: A right-of-use asset and a lease liability, both at the present value of the payments."
    elif "Merge them into ONE result" in prompt:
        text = "## Revision pack\n- Merged: the liability is the present value of the lease payments."
    elif "Follow the instruction below" in prompt:
        text = "## Revision pack\n- Liability = present value of the lease payments."
    elif "Translate the following" in prompt:
        text = "## 摘要\n本讲介绍了 **IFRS 16**。"
    elif "JSON list" in prompt:
        text = '[{"title": "Read chapter 7", "date": "2026-12-05"}]'
    elif "zoned out" in prompt:
        text = "- Lessees now put almost every lease on the balance sheet."
    elif "MM:SS | Title" in prompt:
        text = "00:00 | Why leases changed\n00:14 | The liability\n00:28 | Next week"
    elif "comma-separated list" in prompt:
        text = "IFRS 16, right-of-use asset, lease liability, incremental borrowing rate"
    else:
        text = NOTES
    for w in text.split(" "):
        if on_token:
            on_token(w + " ")
            time.sleep(0.02)
    return text


def install(root, pace=0.25):
    """Point the app at a scratch folder and swap in the fakes."""
    root = Path(root)
    config.DATA_DIR = root
    config.SETTINGS_FILE = root / "settings.json"
    audio.list_sources = lambda: ({"Speakers (computer audio)": Speakers(0.1, pace)}, {"Built-in microphone": Dev(0.08, pace)})
    selftest._play = lambda path: True
    engine.load_model = lambda name, progress=lambda m: None: Model()
    llm.generate = fake_generate
    llm.check_model = lambda m: None
    llm.models = lambda: ["llama3.2:3b"]
    from datetime import datetime, timedelta
    now = datetime.now()
    seeds = [("ACC201", "Lease accounting: IFRS 16", now - timedelta(hours=3), True),
             ("FIN102", "Cost of capital", now - timedelta(days=1, hours=2), True),
             ("ACC201", "", now - timedelta(days=4), False),
             ("LAW210", "Contract formation", now - timedelta(days=12), True)]
    for mod, title, dt, notes in seeds:
        s = store.Session.create(module=mod, title=title, root=root)
        s.meta["created"] = dt.isoformat(timespec="seconds")
        t = 0.0
        for line in SCRIPT:
            s.add_segment(t, t + 6, line, "Built-in microphone")
            t += 7
        audio.write_wav(s.audio_path, np.random.default_rng(3).standard_normal(16000 * 3).astype(np.float32) * 0.05)
        if notes:
            s.write_text("notes.md", NOTES)
        if title.startswith("Lease"):  # one note comes with captured slides and chapters, so the screens can be checked
            (s.folder / "slides").mkdir()
            for n, colour in enumerate([(30, 80, 120), (120, 60, 40)], 1):
                try:
                    from PIL import Image
                    Image.new("RGB", (640, 360), colour).save(s.folder / "slides" / f"slide_{n:03d}.jpg")
                except ImportError:  # core-only install: a stand-in file is enough for the tests
                    (s.folder / "slides" / f"slide_{n:03d}.jpg").write_bytes(b"\xff\xd8\xff\xd9")
            s.write_text("slides.json", '[{"t": 0, "file": "slide_001.jpg"}, {"t": 14, "file": "slide_002.jpg"}]')
            s.write_text("chapters.json", '[{"t": 0, "title": "Why leases changed"}, {"t": 14, "title": "The liability"}, {"t": 28, "title": "Next week"}]')
        s.save()
    return root
