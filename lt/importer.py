"""Transcribe an existing audio or video file (lecture recording, Zoom/Teams .mp4, voice memo...)."""
from pathlib import Path

from . import audio
from .config import SAMPLE_RATE
from .engine import load_model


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
        condition_on_previous_text=True)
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
