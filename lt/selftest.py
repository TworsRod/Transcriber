"""'Test my setup': checks the things that usually go wrong, in plain words."""
import time

import numpy as np

from . import audio, engine, llm


def _row(name, ok, text):
    return {"name": name, "ok": ok, "text": text}


def _listen(dev, secs=1.5):
    with dev.recorder(samplerate=16000, channels=1, blocksize=audio.blocksize(4000)) as rec:
        end, peak = time.time() + secs, 0.0
        while time.time() < end:
            block = np.asarray(rec.record(numframes=4000), dtype=np.float32)
            peak = max(peak, float(np.sqrt(np.mean(block ** 2))))
    return peak


def run(notes_model, speech_model, progress=lambda m: None):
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
    out.append(_row("Computer audio", bool(computer),
                    "Found, for Zoom, Teams and videos." if computer else
                    "Not found. On a Mac this needs BlackHole (see Help). Windows should have it already."))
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
