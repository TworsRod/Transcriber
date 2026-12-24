"""Transcribe an existing audio or video file (lecture recording, Zoom/Teams .mp4, voice memo...)."""
from pathlib import Path

from . import audio
from .config import SAMPLE_RATE, atomic_write
from .engine import clean_text, load_model


def import_file(path, session, model_name, language, translate, glossary, progress, should_cancel=lambda: False, fix=lambda t: t, slides=None):
    """Decode, save as audio.wav, transcribe with timestamps. Returns number of segments.
    fix: the module's remembered corrections. slides: (pages, ignored words) so clear slide-term mis-hearings are swapped, as in Improve."""
    from faster_whisper.audio import decode_audio

    progress("Reading the file...")
    samples = decode_audio(str(path), sampling_rate=SAMPLE_RATE)  # handles video files too
    duration = len(samples) / SAMPLE_RATE
    if duration < 1:
        raise ValueError("That file has no audio in it.")
    audio.write_wav(session.audio_path, samples)
    session.meta["duration"] = duration
    session.meta["source"] = "import"
    session.meta["imported_from"] = Path(path).name
    session.meta["language"] = language
    session.save()

    model = load_model(model_name, progress)
    n = 0
    for t0, t1, text in _transcribe(model, samples, language, glossary, fix, progress, should_cancel,
                                    task="translate" if translate else "transcribe"):
        session.add_segment(t0, t1, text, source="File")
        n += 1
    if slides and n:
        _fix_slide_terms(session, slides)
    session.save()
    return n


def _transcribe(model, samples, language, glossary, fix, progress, should_cancel=lambda: False, task="transcribe",
                reduce_noise=False, label="Transcribing"):
    """Yields (start, end, text) for the whole recording, one ~3 minute piece at a time, cleaned the way the live recording is
    (glitch loops and silence ghosts dropped, the module's corrections applied). The fast Mac engine only hands back words when
    a whole piece is done, so pieces are also what gives it a progress bar and a Cancel that works."""
    duration = len(samples) / SAMPLE_RATE
    for start, end in _windows(samples):
        if should_cancel():
            return
        piece = samples[int(start * SAMPLE_RATE):int(end * SAMPLE_RATE)]
        if reduce_noise:  # one piece at a time: the whole lecture at once needs several gigabytes of memory
            piece = audio.denoise(piece)
        segments, _ = model.transcribe(piece, language=language, task=task, vad_filter=True, beam_size=5,
                                       initial_prompt=glossary.strip() or None, condition_on_previous_text=False)
        for seg in segments:  # lazy on the normal engine: transcribes as we iterate
            if should_cancel():
                return
            text = clean_text(fix(seg.text.strip()))
            if text:
                yield round(start + seg.start, 2), round(start + seg.end, 2), text
            progress(f"{label}... {int(100 * min((start + seg.end) / duration, 1))}%")
        progress(f"{label}... {int(100 * min(end / duration, 1))}%")


def _fix_slide_terms(session, slides):
    """Swap clear slide-term mis-hearings in place and note what changed (the Improve pass shows it as 'fixed from your slides')."""
    from . import factcheck
    with session._lock:
        swaps = factcheck.auto_apply(session.segments, *slides)
        session.meta["slide_fixes"] = [{"heard": a, "now": b, "lines": n} for a, b, n in swaps]


def _windows(samples, piece=180, look=15):
    """(start, end) seconds of ~3 minute pieces, each cut at the quietest second near its end so a word isn't split."""
    import numpy as np
    n, out, a = len(samples) / SAMPLE_RATE, [], 0.0
    while n - a > piece + look:
        lo = int((a + piece - look) * SAMPLE_RATE)
        sec = np.abs(samples[lo:lo + look * SAMPLE_RATE]).reshape(look, SAMPLE_RATE).mean(axis=1)
        b = a + piece - look + int(sec.argmin()) + 0.5
        out.append((a, b))
        a = b
    return out + [(a, n)]


def repolish(session, model_name, language, glossary, progress, fix=lambda t: t, reduce_noise=False, slides=None):
    """Re-transcribe the saved audio with a (usually bigger) model and replace the transcript.
    The original transcript is kept as segments_before_polish.json (the first improve only). Returns the number of lines."""
    import json
    from faster_whisper.audio import decode_audio
    if not session.has_audio:
        raise ValueError("This note has no saved audio to re-listen to.")
    progress("Reading the audio...")
    samples = decode_audio(str(session.audio_path), sampling_rate=SAMPLE_RATE)
    model = load_model(model_name, progress)
    new = [{"t0": t0, "t1": t1, "text": text, "source": "", "speaker": ""}
           for t0, t1, text in _transcribe(model, samples, language, glossary, fix, progress, reduce_noise=reduce_noise,
                                           label="Improving the transcript")]
    if not new:
        raise ValueError("The better pass heard nothing, so the original transcript was kept.")
    swaps = []
    if slides:  # module slides + ignored words: fix clear slide-term mis-hearings (the old transcript is kept below)
        from . import factcheck
        swaps = factcheck.auto_apply(new, *slides)
    backup = session.folder / "segments_before_polish.json"
    if not backup.exists():  # improving again must not overwrite the first copy: that is the only record of what was heard live
        atomic_write(backup, json.dumps(session.segments, ensure_ascii=False))
    with session._lock:
        session.segments = new
        session.meta["multi_source"] = False
        session.meta["polished_with"] = model_name
        session.meta["slide_fixes"] = [{"heard": a, "now": b, "lines": n} for a, b, n in swaps]
    session.save()
    return len(new)
