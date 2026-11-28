import sys, time, types
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lt import engine, importer, store, audio


class FakeSeg:
    def __init__(self, text, start=0, end=1): self.text, self.start, self.end = text, start, end


class FakeModel:
    def transcribe(self, data, **kw):
        n = len(data) / 16000
        return iter([FakeSeg("hello world", 0, n / 2), FakeSeg("second part", n / 2, n)]), None


class FakeRec:
    def __init__(self, level): self.level, self.n = level, 0
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def record(self, numframes):
        self.n += 1
        time.sleep(0.005)
        rng = np.random.default_rng(self.n)
        talk = (self.n // 24) % 2 == 0   # 6s speech, 6s silence
        x = rng.standard_normal(numframes) * (self.level if talk else 0.0)
        return x.reshape(-1, 1).astype(np.float32)


class FakeDev:
    def __init__(self, level): self.level = level
    def recorder(self, samplerate, channels, blocksize): return FakeRec(self.level)


def test_engine_two_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: FakeModel())
    s = store.Session.create("T1", root=tmp_path)
    got, status = [], []
    e = engine.Engine(s, lambda i, seg: got.append(seg), status.append)
    e.start({"Audio": FakeDev(0.1), "Mic": FakeDev(0.05)}, "small", "en", False, "IFRS")
    time.sleep(3.5)
    e.stop()
    s2 = store.Session.load(s.folder)
    assert s2.meta["multi_source"] is True
    assert len(s2.segments) >= 2, status
    assert {g["source"] for g in s2.segments} == {"Audio", "Mic"}
    assert s2.has_audio and audio.wav_duration(s2.audio_path) > 3
    assert not list(s2.folder.glob("audio_*.wav"))
    assert s2.segments == sorted(s2.segments, key=lambda g: g["t0"])
    assert "[" in (s2.folder / "transcript.txt").read_text()


def test_import(tmp_path, monkeypatch):
    class M(FakeModel):
        def transcribe(self, data, **kw):
            assert kw["condition_on_previous_text"] is True
            return iter([FakeSeg("one", 0, 2), FakeSeg("two", 2, 4)]), None
    monkeypatch.setattr(importer, "load_model", lambda name, progress=None: M())
    src = tmp_path / "lecture.wav"
    audio.write_wav(src, np.random.default_rng(0).standard_normal(16000 * 4).astype(np.float32) * 0.1)
    s = store.Session.create("X", "lecture", source="import", root=tmp_path)
    msgs = []
    n = importer.import_file(src, s, "small", "en", False, "", msgs.append)
    assert n == 2 and s.has_audio and abs(s.meta["duration"] - 4) < 0.1
    assert [g["text"] for g in store.Session.load(s.folder).segments] == ["one", "two"]
    assert any("100%" in m for m in msgs)


def test_engine_partials(tmp_path, monkeypatch):
    seen = []
    class M(FakeModel):
        def transcribe(self, data, **kw):
            time.sleep(0.02)
            return super().transcribe(data, **kw)
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: M())
    monkeypatch.setattr(engine.Engine, "PARTIAL_EVERY", 0.05)
    s = store.Session.create("P", root=tmp_path)
    finals = []
    e = engine.Engine(s, lambda i, seg: finals.append(seg), lambda m: None, on_partial=lambda l, t: seen.append((l, t)))
    e.start({"Mic": FakeDev(0.1)}, "small", "en", False, "", partials=True)
    time.sleep(3.0)
    e.stop()
    assert any(t for _, t in seen), "no live text arrived"
    assert finals


def test_partials_off_by_default_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: FakeModel())
    s = store.Session.create("Q", root=tmp_path)
    seen = []
    e = engine.Engine(s, lambda i, g: None, lambda m: None, on_partial=lambda l, t: seen.append(t))
    e.start({"Mic": FakeDev(0.1)}, "small", "en", False, "", partials=False)
    time.sleep(1.5); e.stop()
    assert not [t for t in seen if t]
