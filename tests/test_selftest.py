"""'Test my setup' plays a ping and listens for it: finding computer audio isn't enough, a silent route records a silent class."""
import sys
from contextlib import contextmanager

import numpy as np

from lt import audio, engine, llm, mactap, selftest

SR = 16000


class Dev:
    """A computer-audio source that records `sound` (over and over)."""
    def __init__(self, sound):
        self.sound = sound

    @contextmanager
    def recorder(self, samplerate, channels, blocksize):
        class Rec:
            def record(_, numframes):
                return np.resize(self.sound, numframes).reshape(-1, 1).astype(np.float32)
        yield Rec()


def _row(monkeypatch, sound, platform="darwin"):
    monkeypatch.setattr(selftest, "_play", lambda path: True)
    monkeypatch.setattr(selftest.time, "time", iter(np.arange(0, 100, 0.25)).__next__)  # no real waiting
    monkeypatch.setattr(sys, "platform", platform)
    return selftest._computer_row("BlackHole 2ch (computer audio)", Dev(sound))


def test_a_ping_that_arrives_is_reported_as_working(monkeypatch):
    other = np.random.default_rng(1).standard_normal(SR) * 0.02  # something else playing at the same time
    row = _row(monkeypatch, selftest._ping()[:4000] + other[:4000])
    assert row["ok"] and "heard it through BlackHole 2ch" in row["text"]


def test_a_silent_route_is_caught_with_the_mac_steps(monkeypatch):
    row = _row(monkeypatch, np.zeros(SR))
    assert not row["ok"] and "Multi-Output Device" in row["text"] and "Microphone" in row["text"]


def test_other_sounds_are_not_mistaken_for_the_ping(monkeypatch):
    t = np.arange(SR) / SR
    music = 0.3 * np.sin(2 * np.pi * 440 * t) + np.random.default_rng(2).standard_normal(SR) * 0.05
    assert not selftest.heard_ping(music)
    assert not _row(monkeypatch, music, platform="win32")["ok"]


def test_the_macs_own_sound_gets_its_own_steps(monkeypatch):
    class Tap(mactap.TapSource):
        sound = np.zeros(SR)
        recorder = Dev.recorder
    monkeypatch.setattr(selftest, "_play", lambda path: True)
    monkeypatch.setattr(selftest.time, "time", iter(np.arange(0, 100, 0.25)).__next__)
    row = selftest._computer_row(mactap.LABEL, Tap())
    assert not row["ok"] and "System Audio Recording Only" in row["text"] and "Multi-Output" not in row["text"]


def test_the_source_tested_is_the_one_a_recording_would_use(monkeypatch):
    both = {"BlackHole 2ch (computer audio)": Dev(np.zeros(SR)), mactap.LABEL: mactap.TapSource()}
    monkeypatch.setattr(audio, "list_sources", lambda: (both, {}))
    monkeypatch.setattr(llm, "check_model", lambda model: None)
    monkeypatch.setattr(engine, "load_model", lambda *a: None)
    monkeypatch.setattr(engine, "benchmark", lambda model: 5.0)
    seen = []
    monkeypatch.setattr(selftest, "_computer_row", lambda label, dev: seen.append(label) or selftest._row("Computer audio", True, ""))
    selftest.run("m", "base", computer_source=mactap.LABEL)
    selftest.run("m", "base", computer_source="gone")
    assert seen == [mactap.LABEL, "BlackHole 2ch (computer audio)"]
