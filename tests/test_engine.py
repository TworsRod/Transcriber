import sys, time, types
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lt import engine, importer, store, audio


class FakeSeg:
    def __init__(self, text, start=0, end=1): self.text, self.start, self.end = text, start, end


WORDS = ["alpha bravo charlie", "delta echo foxtrot", "golf hotel india", "juliet kilo lima", "mike november oscar", "papa quebec romeo"]


class FakeModel:
    calls = 0

    def transcribe(self, data, **kw):
        n = len(data) / 16000
        FakeModel.calls += 1  # a different sentence every time, so the echo filter sees two real speakers
        a, b = WORDS[FakeModel.calls % 6], WORDS[(FakeModel.calls + 3) % 6]
        return iter([FakeSeg(a, 0, n / 2), FakeSeg(b, n / 2, n)]), None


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


def test_mic_lines_wait_for_computer_audio_but_still_arrive(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: FakeModel())
    monkeypatch.setattr(engine.Engine, "ECHO_HOLD", 0.5)
    s = store.Session.create("T0", root=tmp_path)
    e = engine.Engine(s, lambda i, seg: None, lambda m: None)
    e.start({"Speakers (computer audio)": FakeDev(0.1), "Mic": FakeDev(0.05)}, "small", "en", False, "")
    time.sleep(3.5)
    e.stop()
    assert {g["source"] for g in store.Session.load(s.folder).segments} == {"Speakers (computer audio)", "Mic"}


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
            assert kw["condition_on_previous_text"] is False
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


def test_echo_is_dropped_and_real_lines_kept(tmp_path):
    s = store.Session.create("E", root=tmp_path)
    e = engine.Engine(s, lambda i, g: None, lambda m: None)
    e.parts = {"Computer": 1, "Mic": 2}
    s.add_segment(10, 14, "Under the old standard operating leases stayed off the balance sheet", "Computer")
    assert e.is_echo("Mic", 10.4, 14.4, "under the old standard, operating leases stayed off the balance sheet.")
    assert not e.is_echo("Mic", 10.4, 14.4, "I have a question about the tutorial")
    assert not e.is_echo("Mic", 40, 44, "under the old standard operating leases stayed off the balance sheet")  # said again much later
    assert not e.is_echo("Computer", 10, 14, "under the old standard operating leases stayed off the balance sheet")  # same source
    assert e.is_echo("Mic", 11, 14, "under the old standard operating leases stay off the balance")  # a rougher hearing of the same words
    assert e.is_echo("Mic", 13, 17, "stayed off the balance sheet")  # only the tail of it, cut at a different pause
    assert not e.is_echo("Mic", 10.4, 14.4, "yes")
    e.parts = {"Mac speakers (computer audio)": 1, "Mic": 2}
    s.add_segment(20, 24, "I have a question", "Mic")
    assert not e.is_echo("Mac speakers (computer audio)", 20.2, 24, "I have a question")  # computer audio is always kept
    e.parts = {"Mic": 2}
    assert not e.is_echo("Mic", 10.4, 14.4, "under the old standard operating leases stayed off the balance sheet")


def test_segmenter_in_a_noisy_room():
    import numpy as np
    rng = np.random.default_rng(1)
    seg, cuts, spoken = audio.Segmenter(), 0, 0
    for n in range(8 * 60):
        talking = (n / 8) % 5 < 4
        x = rng.standard_normal(2000).astype(np.float32) * (0.03 if talking else 0.0) + rng.standard_normal(2000).astype(np.float32) * 0.012
        got = seg.feed(x)
        if got is not None:
            cuts += 1
            spoken += len(got[1])
    assert cuts >= 10                      # cuts at the pauses, not only at the 14 s cap
    assert spoken > 0.85 * 16000 * 60      # a quiet speaker over a fan is still kept


def test_pause_skips_audio_and_keeps_times_in_step(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: FakeModel())
    written = []
    real = audio.write_block
    monkeypatch.setattr(audio, "write_block", lambda w, b: (written.append(1), real(w, b)))
    s = store.Session.create("T2", root=tmp_path)
    e = engine.Engine(s, lambda i, seg: None, lambda m: None)
    e.start({"Mic": FakeDev(0.1)}, "small", "en", False, "")
    time.sleep(1.0)
    e.pause()
    time.sleep(0.3)                               # let the capture loop notice
    n, at_pause = len(written), e.elapsed()
    time.sleep(1.5)
    assert len(written) == n                      # nothing is saved while paused
    assert abs(e.elapsed() - at_pause) < 0.01     # the clock stands still
    e.resume()
    time.sleep(1.0)
    assert len(written) > n                       # and it carries on after
    e.stop()
    s2 = store.Session.load(s.folder)
    assert len(s2.meta["pauses"]) == 1 and s2.meta["pauses"][0]["s"] >= 1.7


def test_echo_canceller_removes_speaker_sound_but_keeps_the_voice():
    sr = 16000
    rng = np.random.default_rng(3)

    def speechlike(n):
        x = np.convolve(rng.standard_normal(n), np.hanning(8), "same")
        return (x * np.clip(np.sin(np.arange(n) / sr * 9.4) + 0.3, 0, None) * 0.1).astype(np.float32)
    n = sr * 30
    ref = speechlike(n)
    h = np.zeros(3000)
    h[640], h[730], h[1040] = 0.6, 0.25, -0.1  # 40 ms delay plus a couple of room bounces
    near = np.zeros(n, dtype=np.float32)
    near[20 * sr:28 * sr] = speechlike(8 * sr) * 3  # you talking over the video
    mic = (np.convolve(ref, h)[:n] + near).astype(np.float32)
    ec = audio.EchoCanceller()
    outs = []
    for i in range(0, n, 2000):
        ec.push_ref(ref[i:i + 2000])
        outs.append(ec.process(mic[i:i + 2000]))
    outs.append(ec.flush())
    out = np.concatenate(outs)
    assert len(out) == n
    db = lambda a: 10 * np.log10(np.mean(a ** 2) + 1e-12)
    assert db(mic[10 * sr:19 * sr]) - db(out[10 * sr:19 * sr]) > 15  # speaker sound mostly gone
    assert np.corrcoef(out[20 * sr:28 * sr], near[20 * sr:28 * sr])[0, 1] > 0.8  # your voice survives


def test_talking_over_the_video_keeps_your_words():
    s = store.Session.create("E2", root=Path(__import__("tempfile").mkdtemp()))
    e = engine.Engine(s, lambda i, g: None, lambda m: None)
    e.parts = {"Speakers (computer audio)": 1, "Mic": 2}
    s.add_segment(10, 14, "under the old standard operating leases stayed off the balance sheet", "Speakers (computer audio)")
    out = e.strip_echo("Mic", 10.2, 14.4, "under the old standard operating leases wait can you repeat that stayed off the balance sheet")
    assert out == "wait can you repeat that"
    assert e.strip_echo("Mic", 10.2, 14.4, "under the old standard operating leases stayed off the balance sheet") == ""
    assert e.strip_echo("Mic", 10.2, 14.4, "can you repeat that") == "can you repeat that"


def test_turbo_is_selectable_and_labelled():
    from lt import engine
    assert "turbo" in engine.WHISPER_MODELS
    assert "accents" in engine.MODEL_LABELS["turbo"]
    assert set(engine.MODEL_LABELS) == set(engine.WHISPER_MODELS)


def test_fast_mac_engine_is_used_on_apple_silicon_and_falls_back(tmp_path, monkeypatch):
    """Apple Silicon picks the fast engine (mocked here); Intel/Windows, 'off', or any failure keep the standard one."""
    import sys, types
    import importlib
    from lt import config, extras, macfast
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    eng = importlib.reload(engine)  # other tests swap load_model for a fake; this one needs the real one
    calls = []
    fake_mlx = types.SimpleNamespace(transcribe=lambda audio, **kw: (calls.append(kw), {"segments": [{"start": 0, "end": 1.5, "text": " hello there"}]})[1])
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake_mlx)
    monkeypatch.setattr(macfast, "apple_silicon", lambda: True)
    monkeypatch.setattr(extras, "have", lambda f: True)
    monkeypatch.setattr(macfast, "_fetch", lambda name, mb: "/fake/path")
    macfast._failed.clear()
    msgs = []
    m = eng.load_model("turbo", msgs.append)
    assert isinstance(m, macfast.Model) and eng.current_device() == "mac-fast" and "Apple Silicon" in msgs[-1]
    segs, _ = m.transcribe(np.zeros(16000, dtype=np.float32), language="vi", task="transcribe", vad_filter=True, beam_size=5,
                           initial_prompt="IFRS", condition_on_previous_text=False, without_timestamps=True, temperature=0.0)
    seg = list(segs)[0]
    assert (seg.text.strip(), seg.start, seg.end) == ("hello there", 0.0, 1.5)
    assert calls[-1]["path_or_hf_repo"] == "/fake/path" and calls[-1]["language"] == "vi" and calls[-1]["temperature"] == (0.0, 0.4)
    # switched off in Settings: the standard engine is used (no mlx call made)
    s = config.load_settings(); s["fast_mac"] = "off"; config.save_settings(s)
    assert macfast.load("turbo", 1620) is None
    s["fast_mac"] = "auto"; config.save_settings(s)
    # not an Apple Silicon Mac
    monkeypatch.setattr(macfast, "apple_silicon", lambda: False)
    assert macfast.load("turbo", 1620) is None
    # failure while starting: plain message, standard engine, and no retry this time round
    monkeypatch.setattr(macfast, "apple_silicon", lambda: True)
    monkeypatch.setattr(macfast, "_fetch", lambda name, mb: (_ for _ in ()).throw(OSError("no internet")))
    out = []
    assert macfast.load("turbo", 1620, out.append) is None
    assert "standard one is used" in out[0] and "turbo" in macfast._failed
    macfast._failed.clear()


def test_low_memory_mac_keeps_speech_model_and_notes_ai_apart(tmp_path, monkeypatch):
    from lt import power
    monkeypatch.setattr(power, "_ram", {"gb": 8})
    assert power.low_memory()
    monkeypatch.setattr(power, "_ram", {"gb": 16})
    assert not power.low_memory()


def test_is_loop():
    assert engine.is_loop(" ".join(["in a,"] * 40))
    assert not engine.is_loop("So the effective interest rate method spreads the discount over the life of the bond, which is why interest expense rises each year.")
    assert not engine.is_loop("yes yes yes")


def test_clean_text():
    real = "So the effective interest rate method spreads the discount over the life of the bond."
    loop = " ".join(["in a,"] * 40)
    assert engine.clean_text(loop) == "" and engine.clean_text(real + " " + loop) == real and engine.clean_text(loop + " " + real) == real
    assert engine.clean_text("Thank you for watching.") == "" and engine.clean_text("...... ......") == ""
    assert engine.clean_text("No, no, no, no, no, that's wrong.") == "No, no, no, no, no, that's wrong."
    assert engine.clean_text("One, two, three, four, five, six.") == "One, two, three, four, five, six."
    assert engine.clean_text("Okay so, " + " ".join(["in a,"] * 10) + " then it matures.") == "Okay so, then it matures."
    assert engine.clean_text(" ".join(["Cảm ơn các bạn."] * 12)) == ""
    assert engine.clean_text("") == ""


JUNK = [" ".join(["in a,"] * 60), "Thank you for watching.", "Real point about leases. " + " ".join(["so the"] * 20), "no, no, no, no, that's wrong",
        " ".join(["Cảm ơn các bạn."] * 15), "...", "", "Lease liability is measured at the present value of payments."]


class JunkModel:
    """Every call returns the next bad-or-real line, and remembers what hint it was given."""
    def __init__(self): self.n, self.hints = 0, []

    def transcribe(self, data, **kw):
        self.hints.append(kw.get("initial_prompt") or "")
        t = JUNK[self.n % len(JUNK)]
        self.n += 1
        return iter([FakeSeg(t, 0, len(data) / 16000)]), None


def test_engine_survives_junk(tmp_path, monkeypatch):
    m = JunkModel()
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: m)
    s = store.Session.create("J", root=tmp_path)
    e = engine.Engine(s, lambda i, seg: None, lambda x: None)
    e.start({"Mic": FakeDev(0.1)}, "small", "en", False, "glossary")
    time.sleep(6)
    e.stop()
    texts = [g["text"] for g in store.Session.load(s.folder).segments]
    assert texts, "nothing was written at all"
    for t in texts:
        assert not engine.is_loop(t) and "in a" not in t and "watching" not in t and "Cảm ơn" not in t, t
    assert any("Lease liability" in t for t in texts)
    assert not any("in a, in a" in h or "Cảm ơn các bạn. Cảm ơn" in h for h in m.hints), "a glitch was fed back as the next hint"


def test_repolish_skips_junk(tmp_path, monkeypatch):
    m = JunkModel()
    monkeypatch.setattr(importer, "load_model", lambda name, progress=None: m)
    s = store.Session.create("R", "lecture", source="import", root=tmp_path)
    audio.write_wav(s.audio_path, np.random.default_rng(0).standard_normal(16000 * 3).astype(np.float32) * 0.1)
    class Multi(JunkModel):
        def transcribe(self, data, **kw):
            return iter([FakeSeg(t, i, i + 1) for i, t in enumerate(JUNK)]), None
    monkeypatch.setattr(importer, "load_model", lambda name, progress=None: Multi())
    n = importer.repolish(s, "small", "en", "", lambda x: None)
    texts = [g["text"] for g in s.segments]
    assert n == len(texts) and any("Lease liability" in t for t in texts) and any("Real point" in t for t in texts)
    assert not any(engine.is_loop(t) or "watching" in t or "in a" in t for t in texts)
    assert (s.folder / "segments_before_polish.json").exists()
