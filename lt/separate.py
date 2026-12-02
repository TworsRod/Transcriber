"""Separate overlapping voices, after the recording. Free and offline.
Finds the moments where two people talk at once (from the same speaker pass as 'Label speakers'), splits only those short
clips into one track per voice with a small Conv-TasNet model, listens to each track, and adds the new lines under the right
speaker. The rest of the transcript is left alone. It helps with overlaps but isn't perfect: echo and noise leave traces of the other voice.
Model: ConvTasNet Libri2Mix (Cosentino et al., via Joris Cosentino's Asteroid recipe), ONNX export by iamdgarcia, licence CC BY-SA 4.0.
It is downloaded to the app's own folder on first use and is not part of this repository."""
import difflib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from . import config, diarize

MODEL_NAME = "convtasnet_sepnoisy_16k.onnx"
# Pinned to one exact upload (not "main", which the author could change) and checked against its SHA-256 after download.
MODEL_COMMIT = "87949f4de8062f0190a53c9ad2d6a6d2f18f817a"
MODEL_URL = f"https://huggingface.co/iamdgarcia/ConvTasNet_Libri2Mix_sepnoisy_16k-onnx/resolve/{MODEL_COMMIT}/{MODEL_NAME}"
MODEL_SHA256 = "3fa85c7bb2537ced4bb7acb2ea91255c7d6b222fd3d0fae5088e8a3999a963fd"  # as shown on the model's Hugging Face page
MIN_MODEL_BYTES = 5_000_000  # a real download is about 20 MB; anything tiny is an error page
MIN_OVERLAP = 0.6   # seconds of real overlap worth a clip
PAD = 0.3           # context kept on each side of an overlap
MERGE_GAP = 0.5     # overlaps closer than this become one clip
MAX_CLIP = 20.0     # keeps each run short on a laptop
MAX_TOTAL = 900.0   # never spend more than 15 minutes of audio on one note
QUIET = 0.12        # a separated track this much quieter than the mix is just leakage
SAME_TEXT = 0.75    # a new line this similar to an existing one is a repeat, not a recovered line

# Runs in its own process: the separation model uses the onnxruntime package, which must not share a process with sherpa-onnx's copy.
_WORKER = r"""
import sys, numpy as np, onnxruntime as ort
model, src, dst = sys.argv[1:4]
so = ort.SessionOptions(); so.intra_op_num_threads = min(4, __import__('os').cpu_count() or 2)
sess = ort.InferenceSession(model, so, providers=['CPUExecutionProvider'])
name = sess.get_inputs()[0].name
data = np.load(src); out = {}
for i, k in enumerate(sorted(data.files)):
    x = data[k].astype(np.float32)[None, :]
    y = np.asarray(sess.run(None, {name: x})[0]).reshape(-1, x.shape[1])
    out[k] = y[:2]
    print('done', i + 1, len(data.files), flush=True)
np.savez(dst, **out)
"""


def model_path():
    return diarize.MODEL_DIR / MODEL_NAME


def ensure_model(progress=lambda m: None):
    p = model_path()
    if p.exists() and p.stat().st_size > MIN_MODEL_BYTES:
        return str(p)
    diarize._download(MODEL_URL, p, progress, "the voice-separating model", sha256=MODEL_SHA256)
    if p.stat().st_size < MIN_MODEL_BYTES:
        p.unlink(missing_ok=True)
        raise RuntimeError("The voice-separating model didn't download properly. Check your internet and try again.")
    return str(p)


def overlap_regions(turns, duration, min_overlap=MIN_OVERLAP, pad=PAD, gap=MERGE_GAP, max_clip=MAX_CLIP):
    """turns: [(start, end, speaker)]. Returns [(t0, t1, [speakers, most overlap first])] for the moments two voices share."""
    raw = []
    for i, (a0, a1, sa) in enumerate(turns):
        for b0, b1, sb in turns[i + 1:]:
            if sa != sb and min(a1, b1) - max(a0, b0) > 0:
                raw.append((max(a0, b0), min(a1, b1), sa, sb))
    raw.sort()
    merged = []
    for s, e, sa, sb in raw:
        if merged and s - merged[-1][1] <= gap:
            m = merged[-1]
            m[1] = max(m[1], e)
            m[2].append((s, e, sa, sb))
        else:
            merged.append([s, e, [(s, e, sa, sb)]])
    out = []
    for s, e, parts in merged:
        if sum(y - x for x, y, _, _ in parts) < min_overlap:
            continue
        t0, t1 = max(0.0, s - pad), min(duration, e + pad)
        weight = {}
        for x, y, sa, sb in parts:
            for sp in (sa, sb):
                weight[sp] = weight.get(sp, 0.0) + (y - x)
        who = sorted(weight, key=weight.get, reverse=True)[:2]
        while t1 - t0 > max_clip:  # a very long overlap is cut into clips
            out.append((t0, t0 + max_clip, who))
            t0 += max_clip
        if t1 - t0 >= 0.5:
            out.append((t0, t1, who))
    return out


def _norm(text):
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def is_repeat(text, others):
    """True if `text` is (nearly) something already in `others`, so a recovered line doesn't just duplicate the transcript."""
    t = _norm(text)
    if not t:
        return True
    for o in others:
        o = _norm(o)
        if t in o or difflib.SequenceMatcher(None, t, o).ratio() >= SAME_TEXT:
            return True
    return False


def _run_worker(clips, progress):
    """clips: {key: samples}. Returns {key: array (2, n)}. Raises with plain words."""
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d) / "in.npz", Path(d) / "out.npz"
        np.savez(src, **clips)
        p = subprocess.Popen([sys.executable, "-c", _WORKER, str(model_path()), str(src), str(dst)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for line in p.stdout:
            parts = line.split()
            if parts[:1] == ["done"]:
                progress(f"Separating overlapping voices... {parts[1]} of {parts[2]}")
                if getattr(progress, "cancelled", lambda: False)():
                    p.kill()
                    break
        p.stderr.read()
        p.wait()
        if not dst.exists():
            if getattr(progress, "cancelled", lambda: False)():
                return {}
            raise RuntimeError("Separating voices stopped part way. Close the app, open it again and try once more. "
                               "If it keeps happening, turn the option off in Settings.")
        with np.load(dst) as z:
            return {k: z[k] for k in z.files}


def _speaker_names(session, turns):
    """Diarization speaker number -> the name its lines already carry in the transcript (names the student chose are kept)."""
    score = {}
    for seg in session.segments:
        name = seg.get("speaker")
        if not name or seg.get("separated"):
            continue
        for a, b, spk in turns:
            o = min(seg["t1"], b) - max(seg["t0"], a)
            if o > 0:
                score.setdefault(spk, {}).setdefault(name, 0.0)
                score[spk][name] += o
    names = {spk: max(v, key=v.get) for spk, v in score.items()}
    used = set(names.values())
    for spk in {s for _, _, s in turns} - set(names):
        k = 1
        while f"Speaker {k}" in used:
            k += 1
        names[spk] = f"Speaker {k}"
        used.add(names[spk])
    return names


def _voiceprint(ext, samples):
    s = ext.create_stream()
    s.accept_waveform(config.SAMPLE_RATE, samples)
    s.input_finished()
    e = np.asarray(ext.compute(s), np.float32)
    return e / (np.linalg.norm(e) or 1.0)


def _reference(samples, turns, spk, regions):
    """A speaker's own voice with no one else talking: up to 10 s from their turns outside every overlap clip."""
    sr, parts, total = config.SAMPLE_RATE, [], 0.0
    for a, b, s in sorted(turns, key=lambda t: t[0] - t[1]):  # longest turns first
        if s != spk or total >= 10:
            continue
        for lo, hi in _free_parts(a, b, regions):
            if hi - lo >= 1.0:
                parts.append(samples[int(lo * sr):int(hi * sr)])
                total += hi - lo
    return np.concatenate(parts)[:10 * sr] if parts else None


def _free_parts(a, b, regions):
    spans = [(a, b)]
    for r0, r1, _ in regions:
        nxt = []
        for x, y in spans:
            if r1 <= x or r0 >= y:
                nxt.append((x, y))
            else:
                if r0 > x:
                    nxt.append((x, r0))
                if r1 < y:
                    nxt.append((r1, y))
        spans = nxt
    return spans


def _assign(tracks, who, refs):
    """Which separated track belongs to which of the (up to two) speakers. Returns [speaker or None] per track."""
    if len(who) < 2 or any(refs.get(w) is None for w in who):
        return [None] * len(tracks)  # can't tell: the lines are added without a speaker rather than guessed
    sim = lambda t, w: float(tracks[t] @ refs[w])
    straight = sim(0, who[0]) + sim(1, who[1])
    swapped = sim(0, who[1]) + sim(1, who[0])
    if abs(straight - swapped) < 0.05:
        return [None, None]
    return [who[0], who[1]] if straight > swapped else [who[1], who[0]]


def separate_session(session, model_name, language, glossary, progress, num_speakers=None):
    """Returns the number of lines added."""
    if not session.has_audio:
        raise ValueError("This note has no saved audio, so voices can't be separated.")
    from . import extras
    extras.need("separate")
    ensure_model(progress)
    turns = []
    diarize.label_session(session, num_speakers, progress, turns_out=turns)
    samples = diarize.read_wav(session.audio_path)
    sr = config.SAMPLE_RATE
    regions = overlap_regions(turns, len(samples) / sr)
    total = 0.0
    kept = []
    for r in regions:  # earlier overlaps first, until the time budget is used
        if total + (r[1] - r[0]) > MAX_TOTAL:
            break
        kept.append(r)
        total += r[1] - r[0]
    regions = kept
    with session._lock:  # running it again replaces the earlier result instead of piling up
        session.segments[:] = [g for g in session.segments if not g.get("separated")]
    if not regions:
        session.meta["overlaps_separated"] = 0
        session.save()
        progress("No overlapping voices were found.")
        return 0

    clips = {f"c{i}": samples[int(a * sr):int(b * sr)] for i, (a, b, _) in enumerate(regions)}
    out = _run_worker(clips, progress)
    if progress.cancelled():
        return 0

    import sherpa_onnx
    _, emb_model = diarize.ensure_models(progress)
    ext = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=emb_model, num_threads=2))
    names = _speaker_names(session, turns)
    refs = {}
    from .engine import load_model
    model = load_model(model_name, progress)
    added = 0
    for i, (r0, r1, who) in enumerate(regions):
        if progress.cancelled():
            break
        progress(f"Listening to the separated voices... {i + 1} of {len(regions)}")
        tracks = out.get(f"c{i}")
        if tracks is None or len(tracks) < 2:
            continue
        mix = clips[f"c{i}"]
        mix_rms = float(np.sqrt(np.mean(mix ** 2))) or 1e-6
        tracks = [np.pad(t, (0, max(0, len(mix) - len(t))))[:len(mix)] for t in tracks[:2]]
        loud = [float(np.sqrt(np.mean(t ** 2))) / mix_rms >= QUIET for t in tracks]
        for w in who:
            if w not in refs:
                ref = _reference(samples, turns, w, regions)
                refs[w] = None if ref is None else _voiceprint(ext, ref)
        embs = [_voiceprint(ext, t) if len(t) > sr // 2 and ok else None for t, ok in zip(tracks, loud)]
        owners = _assign(embs, who, refs) if all(e is not None for e in embs) else [None, None]
        nearby = [g["text"] for g in session.segments if g["t1"] > r0 - 1 and g["t0"] < r1 + 1]
        seen = list(nearby)
        for t, ok, owner in zip(tracks, loud, owners):
            if not ok:
                continue
            peak = float(np.max(np.abs(t))) or 1.0
            segs, _ = model.transcribe((t * min(0.9 / peak, 8.0)).astype(np.float32), language=language, task="transcribe", vad_filter=True,
                                       beam_size=5, initial_prompt=glossary.strip() or None, condition_on_previous_text=False)
            for g in segs:
                text = g.text.strip()
                if len(text.split()) < 2 or is_repeat(text, seen):
                    continue
                seen.append(text)
                idx = session.add_segment(r0 + g.start, r0 + g.end, text)
                with session._lock:
                    line = session.segments[idx]
                    line["separated"] = True
                    line["speaker"] = names.get(owner, "") if owner is not None else ""
                added += 1
    session.meta["overlaps_separated"] = len(regions)
    session.save()
    progress(f"Done. {added} line{'s' if added != 1 else ''} recovered from {len(regions)} overlap{'s' if len(regions) != 1 else ''}.")
    return added
