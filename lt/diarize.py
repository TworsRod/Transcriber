"""Speaker labels ('who said what'), free and offline. Uses sherpa-onnx with small open models
that download once from GitHub (no account or token needed). Runs on the saved audio after the
session, so press it after you stop recording or import a file."""
import hashlib
import tarfile
import wave
from pathlib import Path

import numpy as np

from . import config

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEG_URL = f"{BASE}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
# 3D-Speaker ERes2Net: told apart 2 and 3 real/spliced voices correctly where the old WeSpeaker ResNet34 merged everyone into one
EMB_NAME = "3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx"
EMB_URL = f"{BASE}/speaker-recongition-models/{EMB_NAME}"
# SHA-256 of the files above, so a swapped or damaged download is refused instead of loaded.
SEG_SHA256 = "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488"
EMB_SHA256 = "c4947caf150b8502fdd75bbe4089b971ab1ec42e90ee3ba547faca2cde44d9ee"
THRESHOLD = 0.65  # cluster cut-off. 0.5 to 0.7 gave the right speaker counts on the test clips; the old 0.6 with the old model gave one speaker
MODEL_DIR = config.DATA_DIR / "models"


def _download(url, dest, progress, label="speaker model", sha256=None):
    from . import downloads
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    digest = hashlib.sha256()
    from .updater import _urlopen  # the updater's certificate fallbacks: python.org Python on a Mac has no root certificates of its own
    the = label if label.startswith("the ") else f"the {label}"
    with downloads.track(the, failed_text=f"Couldn't download {the}. Check your internet and try again.") as d:
        with _urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            if total:
                d.update(size=downloads.fmt_size(total))
            done = 0
            while True:
                block = r.read(1 << 20)
                if not block:
                    break
                f.write(block)
                digest.update(block)
                done += len(block)
                if total:
                    progress(f"Downloading {label}... {int(100 * done / total)}%")
                    d.update(pct=100 * done / total, note=f"{downloads.fmt_size(done)} of {downloads.fmt_size(total)}")
        if sha256 and digest.hexdigest() != sha256:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"The {label} download didn't match what was expected, so it was not used. Try again later.")
    tmp.replace(dest)


def _safe_extract(archive, dest):
    """Unpack a tar file, refusing any entry that would land outside dest (older Pythons have no built-in filter)."""
    root = Path(dest).resolve()
    with tarfile.open(archive, "r:bz2") as t:
        for m in t.getmembers():
            target = (root / m.name).resolve()
            if not (m.isfile() or m.isdir()) or (target != root and root not in target.parents):
                raise RuntimeError("The speaker model archive contained an unsafe file, so it was not used.")
        t.extractall(dest, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(dest)


def ensure_models(progress=lambda m: None, model_dir=None):
    d = Path(model_dir) if model_dir else MODEL_DIR
    seg = d / "sherpa-onnx-pyannote-segmentation-3-0" / "model.onnx"
    emb = d / EMB_NAME
    if not seg.exists():
        arc = d / "segmentation.tar.bz2"
        _download(SEG_URL, arc, progress, sha256=SEG_SHA256)
        _safe_extract(arc, d)
        arc.unlink(missing_ok=True)
    if not emb.exists():
        _download(EMB_URL, emb, progress, sha256=EMB_SHA256)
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
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=num_speakers or -1, threshold=THRESHOLD),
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


def _split_point(seg, overlaps):
    """If two people clearly share one line (A then B, each at least 1 s and a quarter of it), the time to cut at; else None."""
    big = [(spk, [(max(a, seg["t0"]), min(b, seg["t1"])) for a, b in iv]) for spk, iv in overlaps.items()]
    big = [(spk, iv) for spk, iv in big if sum(b - a for a, b in iv) >= max(1.0, 0.25 * (seg["t1"] - seg["t0"]))]
    if len(big) != 2:
        return None
    (_, a), (_, b) = sorted(big, key=lambda x: x[1][0][0])
    if max(y for _, y in a) > min(x for x, _ in b):  # they overlap or alternate: keep one speaker
        return None
    return (max(y for _, y in a) + min(x for x, _ in b)) / 2


def assign_speakers(segments, turns, prefix="Speaker", by_source=False):
    """Give each transcript line the speaker who talks most during it (a line with a clean A-then-B change is cut in two).
    Speakers are numbered in the order they first appear. With by_source, a voice heard on the microphone and the same
    voice cluster heard on the computer's sound count as different people (you versus the call). Returns the number of speakers."""
    names, out = {}, []

    def name(spk, seg):
        key = (spk, seg.get("source", "") if by_source else "")
        if key not in names:
            names[key] = f"{prefix} {len(names) + 1}"
        return names[key]
    for seg in segments:
        overlap, spans = {}, {}
        for a, b, spk in turns:
            o = min(seg["t1"], b) - max(seg["t0"], a)
            if o > 0:
                overlap[spk] = overlap.get(spk, 0.0) + o
                spans.setdefault(spk, []).append((a, b))
        if not overlap:
            seg["speaker"] = ""
            out.append(seg)
            continue
        cut = _split_point(seg, spans) if len(overlap) > 1 else None
        words = seg["text"].split()
        if cut is not None and len(words) >= 2:
            k = min(max(round(len(words) * (cut - seg["t0"]) / max(seg["t1"] - seg["t0"], 0.01)), 1), len(words) - 1)
            first = min(spans, key=lambda s: spans[s][0][0])
            second = next(s for s in spans if s != first and sum(min(seg["t1"], b) - max(seg["t0"], a) for a, b in spans[s]) >= 1.0)
            out.append({**seg, "t1": cut, "text": " ".join(words[:k]), "speaker": name(first, seg)})
            out.append({**seg, "t0": cut, "text": " ".join(words[k:]), "speaker": name(second, seg)})
            continue
        seg["speaker"] = name(max(overlap, key=overlap.get), seg)
        out.append(seg)
    segments[:] = out
    return len(names)


def carry_names(old, segments):
    """After a fresh pass, give each new 'Speaker k' the name the student already chose for that person while recording.
    old is [(t0, t1, name)] from before the pass. A name moves across when it covers at least 60% of that speaker's time; each name is used once."""
    import re
    generic = re.compile(r"Speaker \d+$")
    time_by = {}  # new name -> {old name: seconds}
    for seg in segments:
        new = seg.get("speaker", "")
        if not generic.match(new):
            continue
        for a, b, nm in old:
            o = min(seg["t1"], b) - max(seg["t0"], a)
            if o > 0 and nm and not generic.match(nm):
                time_by.setdefault(new, {})
                time_by[new][nm] = time_by[new].get(nm, 0.0) + o
    total = {}
    for seg in segments:
        total[seg.get("speaker", "")] = total.get(seg.get("speaker", ""), 0.0) + seg["t1"] - seg["t0"]
    pairs = sorted(((sec, new, nm) for new, d in time_by.items() for nm, sec in d.items()), reverse=True)
    mapping, used = {}, set()
    for sec, new, nm in pairs:
        if new in mapping or nm in used or sec < 0.6 * (total.get(new) or 1e9):
            continue
        mapping[new] = nm
        used.add(nm)
    for seg in segments:
        seg["speaker"] = mapping.get(seg.get("speaker", ""), seg.get("speaker", ""))
    return mapping


def label_session(session, num_speakers=None, progress=lambda m: None, turns_out=None):
    if not session.has_audio:
        raise ValueError("This session has no saved audio, so speakers can't be worked out.")
    from . import extras
    extras.need("speakers")
    seg_model, emb_model = ensure_models(progress)
    samples = read_wav(session.audio_path)
    turns = run_diarization(samples, seg_model, emb_model, num_speakers, progress)
    if turns_out is not None:  # the overlap step reuses these instead of running the pass twice
        turns_out.extend(turns)
    old = [(g["t0"], g["t1"], g.get("speaker", "")) for g in session.segments]
    n = assign_speakers(session.segments, turns, by_source=bool(session.meta.get("multi_source")))
    carry_names(old, session.segments)  # keep names the student chose while recording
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


def name_source(session, source, new):
    """Give a name to everyone heard on one input (for instance 'Microphone' becomes 'Rod'), including lines still to come while recording."""
    new = new.strip()
    with session._lock:
        names = dict(session.meta.get("source_names") or {})
        before = names.get(source, "")
        names[source] = new
        session.meta["source_names"] = names
        count = 0
        for seg in session.segments:
            if seg.get("source") == source and seg.get("speaker", "") in ("", before):  # not lines another speaker owns
                seg["speaker"] = new
                count += 1
    session.save()
    return count


def speakers_in(session):
    seen = []
    for seg in session.segments:
        s = seg.get("speaker")
        if s and s not in seen:
            seen.append(s)
    return seen
