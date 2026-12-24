"""'Test my setup' plays a ping and listens for it: finding computer audio isn't enough, a silent route records a silent class."""
import sys
from contextlib import contextmanager

import numpy as np

from lt import selftest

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
