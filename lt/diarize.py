"""Speaker labels ('who said what'), free and offline. Uses sherpa-onnx with small open models
that download once from GitHub (no account or token needed). Runs on the saved audio after the
session, so press it after you stop recording or import a file."""
import tarfile
import urllib.request
import wave
from pathlib import Path

import numpy as np

from . import config

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEG_URL = f"{BASE}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
EMB_URL = f"{BASE}/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx"
MODEL_DIR = config.DATA_DIR / "models"


def _download(url, dest, progress):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "LiveTranscriber"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            block = r.read(1 << 20)
            if not block:
                break
            f.write(block)
            done += len(block)
            if total:
                progress(f"Downloading speaker model... {int(100 * done / total)}%")
    tmp.replace(dest)


def ensure_models(progress=lambda m: None, model_dir=None):
    d = Path(model_dir) if model_dir else MODEL_DIR
    seg = d / "sherpa-onnx-pyannote-segmentation-3-0" / "model.onnx"
    emb = d / "wespeaker_en_voxceleb_resnet34_LM.onnx"
    if not seg.exists():
        arc = d / "segmentation.tar.bz2"
        _download(SEG_URL, arc, progress)
        with tarfile.open(arc, "r:bz2") as t:
            t.extractall(d, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(d)
        arc.unlink(missing_ok=True)
    if not emb.exists():
        _download(EMB_URL, emb, progress)
    return str(seg), str(emb)


def read_wav(path):
    with wave.open(str(path), "rb") as r:
        if r.getframerate() != config.SAMPLE_RATE:
            raise ValueError("Unexpected audio format.")
        return np.frombuffer(r.readframes(r.getnframes()), dtype="<i2").astype(np.float32) / 32768


def run_diarization(samples, seg_model, emb_model, num_speakers=None, progress=lambda m: None):
    """Returns [(start, end, speaker_int)]."""
    import os

    import sherpa_onnx
    threads = min(4, os.cpu_count() or 2)
    cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=seg_model),
            num_threads=threads, provider="cpu"),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=emb_model, num_threads=threads, provider="cpu"),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=num_speakers or -1, threshold=0.6),
        min_duration_on=0.3, min_duration_off=0.5)
    if not cfg.validate():
        raise RuntimeError("The speaker models could not be loaded.")
    sd = sherpa_onnx.OfflineSpeakerDiarization(cfg)

    def cb(done, total):
        progress(f"Working out who is speaking... {int(100 * done / max(total, 1))}%")
        return 0
    try:
        result = sd.process(samples, callback=cb).sort_by_start_time()
    except TypeError:
        result = sd.process(samples).sort_by_start_time()
    return [(r.start, r.end, r.speaker) for r in result]


def assign_speakers(segments, turns, prefix="Speaker"):
    """Give each transcript segment the speaker who talks most during it.
    Speakers are numbered in the order they first appear. Returns number of speakers."""
    names = {}
    for seg in segments:
        overlap = {}
        for a, b, spk in turns:
            o = min(seg["t1"], b) - max(seg["t0"], a)
            if o > 0:
                overlap[spk] = overlap.get(spk, 0.0) + o
        if not overlap:
            seg["speaker"] = ""
            continue
        best = max(overlap, key=overlap.get)
        if best not in names:
            names[best] = f"{prefix} {len(names) + 1}"
        seg["speaker"] = names[best]
    return len(names)


def label_session(session, num_speakers=None, progress=lambda m: None):
    if not session.has_audio:
        raise ValueError("This session has no saved audio, so speakers can't be worked out.")
    from . import extras
    extras.need("speakers")
    seg_model, emb_model = ensure_models(progress)
    samples = read_wav(session.audio_path)
    turns = run_diarization(samples, seg_model, emb_model, num_speakers, progress)
    n = assign_speakers(session.segments, turns)
    session.meta["speakers_labelled"] = True
    session.save()
    return n


def rename_speaker(session, old, new):
    new = new.strip()
    count = 0
    for seg in session.segments:
        if seg.get("speaker") == old:
            seg["speaker"] = new
            count += 1
    if count:
        session.save()
    return count


def speakers_in(session):
    seen = []
    for seg in session.segments:
        s = seg.get("speaker")
        if s and s not in seen:
            seen.append(s)
    return seen
