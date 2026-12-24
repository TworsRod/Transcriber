"""The Mac's own sound (lt/mactap.py). Everything but the last test runs on any computer, with stand-ins for Apple's side."""
import collections
import ctypes
import importlib
import platform
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes
from lt import audio, config, engine, mactap, store, web


def test_structures_match_apples_headers():
    assert ctypes.sizeof(mactap._Address) == 12 and ctypes.sizeof(mactap._Format) == 40
    assert ctypes.sizeof(mactap._Buffer) == 16 and mactap._BufferList.buffers.offset == 8
    assert mactap._cc("glob") == 0x676C6F62
    assert mactap.status_text(0x77686F3F) == "2003332927 'who?'" and mactap.status_text(-50) == "-50"


@pytest.mark.parametrize("system, version, want", [("darwin", "15.7.3", True), ("darwin", "14.2", True), ("darwin", "14.1", False),
                                                   ("darwin", "13.6.9", False), ("darwin", "", False), ("win32", "15.0", False)])
def test_offered_from_macos_14_2(monkeypatch, system, version, want):
    monkeypatch.setattr(mactap.sys, "platform", system)
    monkeypatch.setattr(mactap.platform, "mac_ver", lambda: (version, ("", "", ""), ""))
    assert mactap.supported() is want


def test_reads_core_audio_buffers_and_mixes_them_to_mono():
    class Two(ctypes.Structure):
        _fields_ = [("count", ctypes.c_uint32), ("buffers", mactap._Buffer * 2)]

    def read(*channels_and_samples):
        keep = [(ch, (ctypes.c_float * len(x))(*x)) for ch, x in channels_and_samples]
        filled = [mactap._Buffer(ch, ctypes.sizeof(a), ctypes.addressof(a)) for ch, a in keep]
        memory = Two(len(filled), (mactap._Buffer * 2)(*filled))
        return mactap.to_mono(mactap.read_buffers(ctypes.addressof(memory)))
    assert read((2, [1, 0, 1, 0])).tolist() == [0.5, 0.5]  # interleaved stereo
    assert read((1, [1, 1]), (1, [0, 0])).tolist() == [0.5, 0.5]  # one buffer per channel
    assert mactap.read_buffers(None) == [] and len(mactap.to_mono([])) == 0


@pytest.mark.parametrize("rate", [48000, 44100])
def test_resampler_keeps_a_tone_and_drops_what_16k_cannot_hold(rate):
    rng = np.random.default_rng(1)
    t = np.arange(rate * 2) / rate
    for hz in (440, 12000):
        r = mactap.Resampler(rate)
        x = np.sin(2 * np.pi * hz * t).astype(np.float32)
        cuts = np.cumsum(rng.integers(0, 900, 1000))
        out = np.concatenate([r.process(part) for part in np.split(x, cuts[cuts < len(x)])])
        assert abs(len(out) - 32000) < 40
        if hz == 440:
            delay = (len(r.taps) - 1) / 2 / rate
            want = np.sin(2 * np.pi * hz * (np.arange(len(out)) / 16000 - delay))
            assert np.abs(out - want)[100:].max() < 0.02
        else:
            assert np.abs(out[100:]).max() < 0.02


def test_silence_is_filled_in_so_samples_keep_time_with_the_clock():
    now, blocks, out = [0.0], collections.deque(), []

    class Stop:
        ticks = 0

        def wait(self, seconds):
            self.ticks += 1
            now[0] += seconds
            if 100 <= self.ticks < 150:  # one second of sound after two of nothing
                blocks.append((16000, [(1, np.full(320, 0.5, np.float32).tobytes())]))
            return self.ticks > 300  # six seconds in all
    mactap.pump(blocks, out.append, Stop(), clock=lambda: now[0])
    x = np.concatenate(out)
    assert 6 * 16000 - 2000 <= len(x) <= 6 * 16000
    loud = np.flatnonzero(x > 0.4)
    assert abs(len(loud) - 16000) < 100 and loud[-1] - loud[0] == len(loud) - 1  # nothing lost, and no silence put inside it
    assert 1.8 * 16000 < loud[0] < 2.1 * 16000


# Stands in for `python -m lt.mactap`: the same stdout, stderr and stdin behaviour, with counting numbers for sound.
FAKE_HELPER = r"""
import os, sys, threading, time
import numpy as np
mode = sys.argv[1]
if mode == "refused":
    print("mactap: error: macOS couldn't create the tap (error -1)", file=sys.stderr)
    sys.exit(3)
threading.Thread(target=lambda: (os.read(0, 1), os._exit(0)), daemon=True).start()
print("mactap: ready", file=sys.stderr, flush=True)
n = 0
while True:
    if mode == "plays":
        os.write(1, (np.arange(n, n + 320) % 1000).astype("<f4").tobytes())
        n += 320
    time.sleep(0.02)
"""


def _fake(mode):
    return mactap.TapSource([sys.executable, "-c", FAKE_HELPER, mode])


def test_tap_source_reads_like_a_soundcard_device():
    source = _fake("plays")
    source.prepare()
    with source.recorder(samplerate=16000, channels=1, blocksize=512) as rec:
        a, b = rec.record(4000), rec.record(numframes=4000)
    assert a.shape == (4000, 1) and a.dtype == np.float32 and a.flags.writeable
    assert np.all(np.diff(np.concatenate([a, b]).ravel()) % 1000 == 1)  # whole samples, in order, none lost
    assert rec.proc.returncode == 0  # it left by itself when its stdin closed


def test_tap_source_says_why_it_could_not_start():
    with pytest.raises(RuntimeError, match="couldn't create the tap"):
        with _fake("refused").recorder():
            pass


def test_a_helper_that_goes_quiet_raises_so_the_engine_tries_again(monkeypatch):
    monkeypatch.setattr(mactap._Helper, "STALL_WAIT", 0.5)
    with _fake("stalls").recorder() as rec:
        with pytest.raises(RuntimeError, match="stopped"):
            rec.record(4000)


@pytest.mark.parametrize("devices, has_tap, want", [
    (["MacBook Air Microphone", "BlackHole 2ch"], True, ["BlackHole 2ch (computer audio)", mactap.LABEL]),
    (["MacBook Air Microphone"], True, [mactap.LABEL]),
    (["MacBook Air Microphone"], False, [])])
def test_computer_audio_choices_on_a_mac(monkeypatch, devices, has_tap, want):
    importlib.reload(audio)  # other tests swap in fake devices for good
    mics = [NS(name=n) for n in devices]
    sc = NS(all_microphones=lambda include_loopback: mics, default_microphone=lambda: mics[0])
    monkeypatch.setattr(audio, "import_soundcard", lambda: sc)
    monkeypatch.setattr(audio.sys, "platform", "darwin")
    monkeypatch.setattr(mactap, "supported", lambda: has_tap)
    computer, mic_sources = audio.list_sources()
    assert list(computer) == want and list(mic_sources) == devices


class SilentTap:
    """A tap that macOS does not let hear anything: every sample is exactly zero."""
    silent_hint = "allow Terminal"
    prepared = 0

    def prepare(self):
        self.prepared += 1

    def close(self):
        pass

    def recorder(self, samplerate, channels, blocksize):
        class Rec:
            def __enter__(self): return self
            def __exit__(self, *a): return False

            def record(self, numframes):
                time.sleep(0.02)
                return np.zeros((numframes, 1), np.float32)
        return Rec()


def test_a_tap_that_hears_exact_silence_says_where_to_allow_it(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: object())
    monkeypatch.setattr(engine.Engine, "NOT_ALLOWED_AFTER", 0.2)
    tap, status, problems = SilentTap(), [], []
    e = engine.Engine(store.Session.create("T", root=tmp_path), lambda i, seg: None, status.append)
    e.on_problem = problems.append
    e.start({mactap.LABEL: tap}, "small", "en", False, "")
    for _ in range(100):
        if problems:
            break
        time.sleep(0.05)
    e.t_start -= 60  # much later: no advice about a microphone for a recording without one, and the hint only once
    time.sleep(0.2)
    e.stop()
    assert tap.prepared == 1 and problems == ["allow Terminal"]
    assert not any("microphone" in m for m in status)


def test_start_records_the_chosen_computer_source_and_remembers_it(tmp_path, monkeypatch):
    both = {"BlackHole 2ch (computer audio)": fakes.Dev(pace=0.005), mactap.LABEL: fakes.Dev(pace=0.005)}
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)  # not fakes.install, which leaves its stand-ins behind for later tests
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(engine, "load_model", lambda name, progress=None: fakes.Model())
    monkeypatch.setattr(audio, "list_sources", lambda: (dict(both), {}))
    httpd, st = web.make_server()
    st.settings.update(auto_notes=False, bench_model="small")  # no speed check still saving settings after the test

    def wait(ready):
        for _ in range(300):
            if ready():
                return
            time.sleep(0.05)
        raise AssertionError("timed out")
    for asked, got in (("", next(iter(both))), (mactap.LABEL, mactap.LABEL), ("", mactap.LABEL)):
        st.start_recording(True, False, "", computer_source=asked)
        wait(lambda: not st.starting)
        assert list(st.engine.parts) == [got]
        st.stop_recording()
        wait(lambda: st.rec is None)
    assert st.settings["computer_source"] == mactap.LABEL
    httpd.server_close()


@pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")
def test_a_real_tap_on_this_mac(capsys):
    """Loads Apple's frameworks and makes, starts, stops and destroys a real tap. A refusal or no sound hardware is fine
    (a CI runner has no permission and no speakers); a crash, a hang or a Python error in the ctypes calls is not."""
    with capsys.disabled():
        print(f"\nmacOS {platform.mac_ver()[0]} on {platform.machine()}, taps supported: {mactap.supported()}")
        if not mactap.supported():
            pytest.skip("macOS older than 14.2")
        noise = subprocess.Popen(["sh", "-c", "sleep 1; afplay /System/Library/Sounds/Glass.aiff"])  # something to hear
        try:
            run = subprocess.run([sys.executable, "-X", "faulthandler", "-m", "lt.mactap", "--check", "3"],
                                 cwd=config.APP_DIR, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired as e:
            pytest.fail(f"the helper hung (a permission question nobody can answer?). It said: {e.stderr}")
        finally:
            noise.wait(30)
        print(f"{run.stdout}{run.stderr}exit code {run.returncode}")
        assert run.returncode in (0, 3), "the helper crashed"
        assert "Traceback" not in run.stderr, "a Python error in the helper"
        if run.returncode == 0:  # the tap opened: now the way the app records
            with mactap.TapSource().recorder() as rec:
                x = np.concatenate([rec.record(4000) for _ in range(8)])
            print(f"recorded {len(x)} samples through the app's path, loudest {np.abs(x).max():.4f}")
            assert x.shape == (32000, 1)
