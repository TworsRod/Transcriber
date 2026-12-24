"""A lecture must survive a microphone that drops out, and the student must be told when it can't."""
import sys
import threading
import time
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lt import audio, engine, store  # noqa: E402


class _Seg:
    def __init__(self, text, start, end):
        self.text, self.start, self.end = text, start, end


class _Model:
    n = 0

    def transcribe(self, data, **kw):
        _Model.n += 1
        secs = len(data) / 16000
        return iter([_Seg(f"sentence number {_Model.n}", 0, secs)]), None


class _Rec:
    def __init__(self, dev):
        self.dev = dev

    def __enter__(self):
        if time.time() < self.dev.down_until:
            raise RuntimeError("the device isn't available")
        return self

    def __exit__(self, *a):
        return False

    def record(self, numframes):
        d = self.dev
        d.blocks += 1
        if d.hang_after and d.blocks == d.hang_after:
            threading.Event().wait()              # a device that never answers again
        if d.stall_at and d.blocks == d.stall_at:
            time.sleep(d.stall_for)               # a device that is only slow for a while
        if d.fail_at and d.blocks == d.fail_at:
            d.down_until = time.time() + d.down_for
            raise RuntimeError("the device was unplugged")
        time.sleep(0.005)
        talk = (d.blocks // 24) % 2 == 0          # 3 s of speech, 3 s of quiet
        x = np.random.default_rng(d.blocks).standard_normal(numframes) * (0.1 if talk else 0.0)
        return x.reshape(-1, 1).astype(np.float32)


class _Dev:
    def __init__(self, fail_at=0, down_for=0.0, hang_after=0, stall_at=0, stall_for=0.0):
        self.fail_at, self.down_for, self.hang_after = fail_at, down_for, hang_after
        self.stall_at, self.stall_for = stall_at, stall_for
        self.blocks, self.down_until = 0, 0.0

    def recorder(self, samplerate, channels, blocksize):
        return _Rec(self)


class _Tracked:
    """A WAV writer that remembers whether it was closed."""
    def __init__(self, w):
        self.w, self.closed = w, False

    def __getattr__(self, name):
        return getattr(self.w, name)

    def close(self):
        self.closed = True
        self.w.close()


def _track_writers(monkeypatch):
    opened, real = [], audio.open_wav_writer
    monkeypatch.setattr(audio, "open_wav_writer", lambda path: opened.append(_Tracked(real(path))) or opened[-1])
    return opened


def _wait(cond, secs):
    for _ in range(int(secs / 0.05)):
        if cond():
            return True
        time.sleep(0.05)
    return False


def _run(tmp_path, monkeypatch, sources):
    """An engine on fake devices. Returns (engine, session, status lines, pop-up problems)."""
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: _Model())
    monkeypatch.setattr(audio, "list_sources", lambda: ({}, dict(sources)))  # what a re-plugged device is looked up in
    s = store.Session.create("T9", root=tmp_path)
    status, problems = [], []
    e = engine.Engine(s, lambda i, seg: None, status.append)
    e.on_problem = problems.append
    e.start(dict(sources), "small", "en", False, "")
    return e, s, status, problems


def test_a_microphone_that_drops_out_comes_back_and_the_gap_is_kept(tmp_path, monkeypatch):
    dev = _Dev(fail_at=30, down_for=1.5)   # unplugged after 3.75 s of sound, back 1.5 s later
    e, s, status, problems = _run(tmp_path, monkeypatch, {"Mic": dev})
    assert _wait(lambda: any("is back" in m for m in status), 20), (status, problems)
    time.sleep(1.0)                       # and it carries on afterwards
    e.stop()
    assert len([m for m in problems if "Lost the sound" in m]) == 1, problems  # said once, however often it retried
    s2 = store.Session.load(s.folder)
    heard = (dev.blocks - 1) * 0.125      # seconds of real sound the device gave (one call raised)
    assert audio.wav_duration(s2.audio_path) > heard + 2.5   # the outage is silence in the file, so later lines stay in step
    assert any(g["t0"] > 6.5 for g in s2.segments), s2.segments   # lines kept coming after it was back
    assert s2.meta["recording"] is False


def test_a_source_that_stops_answering_gets_a_loud_warning_and_stop_still_works(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.Engine, "STALL_AFTER", 0.5)
    monkeypatch.setattr(engine.Engine, "WATCH_EVERY", 0.1)
    monkeypatch.setattr(engine.Engine, "STOP_WAIT", 5.0)
    opened = _track_writers(monkeypatch)
    e, s, status, problems = _run(tmp_path, monkeypatch, {"Mic": _Dev(hang_after=40)})
    assert _wait(lambda: any("No sound is coming from 'Mic'" in m for m in problems), 10), (status, problems)
    t0 = time.time()
    e.stop()                               # must not wait for ever for a device that will never answer
    assert time.time() - t0 < 4
    assert opened and all(w.closed for w in opened)   # Windows can't rename a file that is still open, so Stop lets go of it
    s2 = store.Session.load(s.folder)
    assert s2.has_audio and s2.meta["recording"] is False
    assert audio.wav_duration(s2.audio_path) > 3.5   # what was heard before it stopped is kept


def test_a_slow_source_is_announced_back_when_it_wakes_up(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.Engine, "STALL_AFTER", 0.4)
    monkeypatch.setattr(engine.Engine, "WATCH_EVERY", 0.1)
    e, s, status, problems = _run(tmp_path, monkeypatch, {"Mic": _Dev(stall_at=20, stall_for=1.5)})
    assert _wait(lambda: any("No sound is coming" in m for m in problems), 10)
    assert _wait(lambda: any("is back" in m for m in status), 10), status
    e.stop()


def test_a_device_name_with_a_slash_or_colon_still_records(tmp_path, monkeypatch):
    label = "USB Audio: Front/Back mic"      # a file name can't hold these two characters
    e, s, status, problems = _run(tmp_path, monkeypatch, {label: _Dev()})
    time.sleep(1.2)
    e.stop()
    s2 = store.Session.load(s.folder)
    assert s2.has_audio and audio.wav_duration(s2.audio_path) > 1.0, (status, problems)
    assert not problems


def test_a_full_disk_while_recording_is_reported_once_and_the_typing_carries_on(tmp_path, monkeypatch):
    real, calls = audio.write_block, {"n": 0}

    def flaky(w, block):
        calls["n"] += 1
        if calls["n"] > 40:
            raise OSError(28, "No space left on device")
        return real(w, block)
    monkeypatch.setattr(audio, "write_block", flaky)
    e, s, status, problems = _run(tmp_path, monkeypatch, {"Mic": _Dev()})
    assert _wait(lambda: any("can't be saved" in m for m in problems), 10), (status, problems)
    time.sleep(2.0)
    e.stop()
    assert len([m for m in problems if "can't be saved" in m]) == 1
    s2 = store.Session.load(s.folder)
    assert any(g["t0"] > 5 for g in s2.segments), s2.segments    # lines were still typed after the disk filled up


class _PhoneRec:
    """What a phone looks like to the engine: it keeps time with silence when nothing arrives, and says when sound last came."""
    def __init__(self):
        self.last_audio, self.sending = 0.0, True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def record(self, numframes):
        time.sleep(0.005)
        if self.sending:
            self.last_audio = time.time()
        return np.zeros((numframes, 1), dtype=np.float32)


def test_a_phone_that_stops_sending_is_flagged_even_though_silence_keeps_arriving(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.Engine, "STALL_AFTER", 0.5)
    monkeypatch.setattr(engine.Engine, "WATCH_EVERY", 0.1)
    rec = _PhoneRec()
    e, s, status, problems = _run(tmp_path, monkeypatch, {"Phone": types.SimpleNamespace(recorder=lambda **kw: rec)})
    time.sleep(0.8)
    assert not problems                                    # while it is sending, all is quiet
    rec.sending = False                                    # the phone locked its screen
    assert _wait(lambda: any("No sound is coming from 'Phone'" in m for m in problems), 5), (status, problems)
    rec.sending = True
    assert _wait(lambda: any("is back" in m for m in status), 5), status
    e.stop()


def test_the_voice_detector_is_loaded_before_the_sources_start(tmp_path, monkeypatch):
    first = []
    monkeypatch.setattr(audio, "_speech_spans", lambda x: first.append(threading.current_thread()) or [])
    e, s, status, problems = _run(tmp_path, monkeypatch, {"Mic": _Dev()})
    e.stop()
    assert first[0] is threading.current_thread()   # not inside a capture thread, in the middle of a lecture
