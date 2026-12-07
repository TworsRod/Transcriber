"""Transcribe an existing audio or video file (lecture recording, Zoom/Teams .mp4, voice memo...)."""
from pathlib import Path

from . import audio
from .config import SAMPLE_RATE
from .engine import is_loop, load_model


def import_file(path, session, model_name, language, translate, glossary, progress, should_cancel=lambda: False):
    """Decode, save as audio.wav, transcribe with timestamps. Returns number of segments."""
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
    segments, _ = model.transcribe(
        samples, language=language, task="translate" if translate else "transcribe",
        vad_filter=True, beam_size=5, initial_prompt=glossary.strip() or None,
        condition_on_previous_text=False)
    n = 0
    for seg in segments:  # lazy: transcribes as we iterate
        if should_cancel():
            break
        text = seg.text.strip()
        if text:
            session.add_segment(seg.start, seg.end, text, source="File")
            n += 1
        progress(f"Transcribing... {int(100 * min(seg.end / duration, 1))}%")
    session.save()
    return n


def repolish(session, model_name, language, glossary, progress, fix=lambda t: t, reduce_noise=False):
    """Re-transcribe the saved audio with a (usually bigger) model and replace the transcript.
    The old transcript is kept as segments_before_polish.json. Returns the number of lines."""
    import json
    from faster_whisper.audio import decode_audio
    if not session.has_audio:
        raise ValueError("This note has no saved audio to re-listen to.")
    progress("Reading the audio...")
    samples = decode_audio(str(session.audio_path), sampling_rate=SAMPLE_RATE)
    duration = len(samples) / SAMPLE_RATE
    if reduce_noise:
        samples = audio.denoise(samples)
    model = load_model(model_name, progress)
    segments, _ = model.transcribe(samples, language=language, vad_filter=True, beam_size=5,
                                   initial_prompt=glossary.strip() or None, condition_on_previous_text=False)
    new = []
    for seg in segments:
        text = fix(seg.text.strip())
        if text and not is_loop(text):
            new.append({"t0": round(seg.start, 2), "t1": round(seg.end, 2), "text": text, "source": "", "speaker": ""})
        progress(f"Improving the transcript... {int(100 * min(seg.end / duration, 1))}%")
    if not new:
        raise ValueError("The better pass heard nothing, so the original transcript was kept.")
    (session.folder / "segments_before_polish.json").write_text(json.dumps(session.segments, ensure_ascii=False), encoding="utf-8")
    with session._lock:
        session.segments = new
        session.meta["multi_source"] = False
        session.meta["polished_with"] = model_name
    session.save()
    return len(new)
