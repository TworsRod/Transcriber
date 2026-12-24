"""'Test my setup': checks the things that usually go wrong, in plain words."""
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from . import audio, engine, llm, mactap

PING_HZ = 1000


def _row(name, ok, text):
    return {"name": name, "ok": ok, "text": text}


def _listen(dev, secs=1.5):
    with dev.recorder(samplerate=16000, channels=1, blocksize=audio.blocksize(4000)) as rec:
        end, peak = time.time() + secs, 0.0
        while time.time() < end:
            block = np.asarray(rec.record(numframes=4000), dtype=np.float32)
            peak = max(peak, float(np.sqrt(np.mean(block ** 2))))
    return peak


def _ping():
    """Half a second of a steady tone, faded at both ends so it doesn't click."""
    t = np.arange(int(0.6 * 16000)) / 16000
    return (0.5 * np.sin(2 * np.pi * PING_HZ * t) * np.minimum(1, np.minimum(t, t[::-1]) / 0.02)).astype(np.float32)


def _play(path):
    """Play through whatever the computer is playing through now, as Zoom would. False if there's nothing to play it with."""
    if sys.platform == "win32":
        import winsound
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        return True
    player = shutil.which("afplay") or shutil.which("paplay") or shutil.which("aplay")
    if player:
        subprocess.Popen([player, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return bool(player)


def heard_ping(x):
    """Is the tone in this recording? At least a fifth of a second where it is most of the sound."""
    frames = np.asarray(x, dtype=np.float32)[:len(x) // 1024 * 1024].reshape(-1, 1024)
    power = np.abs(np.fft.rfft(frames * np.hanning(1024), axis=1)) ** 2
    k = round(PING_HZ * 1024 / 16000)
    share = power[:, k - 2:k + 3].sum(axis=1) / (power[:, 1:].sum(axis=1) + 1e-12)
    loud = np.sqrt((frames ** 2).mean(axis=1)) > 0.001
    return int((loud & (share > 0.5)).sum()) >= 3


def _record_ping(dev):
    """Play the ping while recording this computer-audio source. The recording, or None if the ping couldn't be played."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ping.wav"
        audio.write_wav(path, _ping())
        with dev.recorder(samplerate=16000, channels=1, blocksize=audio.blocksize(4000)) as rec:
            blocks = [rec.record(numframes=4000)]  # the recording is running before the ping starts
            if not _play(path):
                return None
            end = time.time() + 2
            while time.time() < end:
                blocks.append(rec.record(numframes=4000))
    return np.concatenate([np.asarray(b, dtype=np.float32).reshape(-1) for b in blocks])


def _computer_row(label, dev):
    """Don't just check that computer audio exists: play a ping and listen for it, as a silent setup records a silent class."""
    name = label.removesuffix(" (computer audio)")
    try:
        heard = _record_ping(dev)
    except Exception as e:
        return _row("Computer audio", False, f"Couldn't open {name}: {e}")
    if heard is None:
        return _row("Computer audio", True, f"{name} was found, but this computer couldn't play a test sound.")
    if heard_ping(heard):
        return _row("Computer audio", True, f"Played a ping and heard it through {name}, so Zoom, Teams and videos will be recorded.")
    fail = f"Played a ping but {name} didn't hear it, so a class on Zoom would record silent. "
    if isinstance(dev, mactap.TapSource):  # the Mac's own sound: no BlackHole or output device involved
        return _row("Computer audio", False, fail + "To let Terminal record it, " + mactap.ALLOW)
    if sys.platform == "darwin":
        return _row("Computer audio", False, fail + "In System Settings > Sound > Output, choose your Multi-Output Device (speakers + BlackHole) "
                    "and turn the volume up. If it's already chosen, allow Terminal under Privacy & Security > Microphone, then reopen the app.")
    return _row("Computer audio", False, fail + "Turn the volume up, check nothing is muted, and check your sound plays through this device.")


def run(notes_model, speech_model, progress=lambda m: None, computer_source=""):
    out = []
    progress("Looking for microphones...")
    try:
        computer, mics = audio.list_sources()
    except Exception as e:
        return [_row("Audio", False, f"Couldn't read audio devices ({e}). See Help in Settings.")]
    if mics:
        name = next(iter(mics))
        try:
            peak = _listen(mics[name])
            out.append(_row("Microphone", peak >= engine.Engine.SILENT,
                            f"{name} is working." if peak >= engine.Engine.SILENT else
                            f"{name} is picking up no sound. Check it isn't muted, then speak while testing."))
        except Exception as e:
            out.append(_row("Microphone", False, f"Couldn't open {name}: {e}"))
    else:
        out.append(_row("Microphone", False, "No microphone found. Plug one in, or allow microphone access for this app."))
    if computer:
        progress("Playing a ping...")
        label = computer_source if computer_source in computer else next(iter(computer))  # the one a recording would use
        out.append(_computer_row(label, computer[label]))
    else:
        out.append(_row("Computer audio", False, "Not found. A Mac needs macOS 14.2 or later, or BlackHole (see Help). Windows should have it already."))
    progress("Checking the AI helper...")
    try:
        llm.check_model(notes_model)
        out.append(_row("Notes AI", True, f"Ollama is running and {notes_model} is ready."))
    except llm.OllamaError as e:
        out.append(_row("Notes AI", False, str(e)))
    progress("Timing the speech model... the first time this also downloads it.")
    try:
        rtf = engine.benchmark(engine.load_model(speech_model, progress))
        ok = rtf >= 2
        out.append(_row("Speed", ok, f"The speech model runs about {rtf:.1f}x faster than real time. " +
                        ("That keeps up with live typing." if ok else "That's slow. Choose a smaller speech model in Settings.")))
    except Exception as e:
        out.append(_row("Speed", False, f"Couldn't load the speech model: {e}"))
    return out
