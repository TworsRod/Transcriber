"""Small speed check for the parts that decide how laggy the app feels.  Run:  python tests/bench.py
Uses made-up audio and a fake speech model, so it measures the app's own work, not Whisper."""
import subprocess, sys, tempfile, time
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lt import audio, store

SR = 16000


def startup():
    t = time.time()
    subprocess.run([sys.executable, "-c", "import lt.web"], cwd=ROOT, check=True)
    return (time.time() - t) * 1000


def endpointing(noise_rms, speech_rms=0.1):
    """Speech bursts of 4 s with 1 s pauses over steady background noise.
    Returns (average seconds a spoken moment waits before its chunk is cut, number of cuts in 60 s).
    A fan that hides the pauses means no clean cuts: chunks only end at the 14 s cap, mid-sentence."""
    rng = np.random.default_rng(0)
    seg, waits, pending = audio.Segmenter(), [], []
    block = SR // 8
    for n in range(8 * 60):  # 60 s
        now = n / 8
        talking = (now % 5) < 4
        x = rng.standard_normal(block).astype(np.float32) * (speech_rms if talking else 0.0) + \
            rng.standard_normal(block).astype(np.float32) * noise_rms
        if talking:
            pending.append(now)
        got = seg.feed(x)
        if got is not None:
            waits += [now + 1 / 8 - t for t in pending]
            pending = []
    return (float(np.mean(waits)) if waits else float("nan")), len(waits) and sum(1 for _ in range(1))


def saving(n=3000):
    s = store.Session.create("B", root=tempfile.mkdtemp())
    t = time.time()
    for i in range(n):
        s.add_segment(i * 4.0, i * 4.0 + 3.5, "lessees recognise a right-of-use asset and a lease liability " * 2, "Mic")
    add_ms = (time.time() - t) * 1000 / n
    t = time.time()
    s.save()
    return add_ms, (time.time() - t) * 1000


if __name__ == "__main__":
    print(f"startup (import app code):            {startup():7.0f} ms")
    for label, nz in (("quiet room", 0.001), ("fan / aircon", 0.012), ("noisy room", 0.02)):
        d, _ = endpointing(nz)
        print(f"endpointing, {label:13s}: spoken words wait {d:5.2f} s on average before they're sent to be transcribed")
    a, s = saving()
    print(f"add one line to a 3,000-line note:    {a:7.2f} ms;  full save: {s:6.0f} ms")
