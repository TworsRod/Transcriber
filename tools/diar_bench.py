"""Speaker-separation check (DER). Needs the sherpa-onnx test clips and pyannote sample.wav/.rttm in /tmp/dz (public data); see the numbers in the v2.19.0 release notes. Usage: diar_bench.py <segmentation.onnx> <embedding.onnx> <threshold>"""
import sys, wave, itertools, random, json
import numpy as np
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
from lt import diarize
D = "/tmp/dz/"
def rd(p):
    with wave.open(p) as r: return np.frombuffer(r.readframes(r.getnframes()), "<i2").astype(np.float32) / 32768
def der(ref, hyp, dur, step=0.01):
    n = int(dur / step) + 1
    rs = sorted({s for _, _, s in ref}); hs = sorted({s for _, _, s in hyp})
    R = {s: np.zeros(n, bool) for s in rs}; H = {s: np.zeros(n, bool) for s in hs}
    for a, b, s in ref: R[s][int(a / step):int(b / step)] = True
    for a, b, s in hyp: H[s][int(a / step):int(b / step)] = True
    nr = sum(R[s].sum() for s in rs)
    best = None
    k = max(len(rs), len(hs))
    for perm in itertools.permutations(range(k), len(rs)) if len(hs) >= len(rs) else [None]:
        pass
    # optimal mapping by brute force (<=5 speakers)
    hl = list(hs)
    cand = hl + [None] * len(rs)
    bestm = -1
    for assign in set(itertools.permutations(cand, len(rs))):
        m = sum((R[r] & H[h]).sum() for r, h in zip(rs, assign) if h is not None)
        bestm = max(bestm, m)
    nref = sum(R[s].astype(int) for s in rs); nhyp = sum((H[s].astype(int) for s in hs), np.zeros(n, int))
    # frame error: max(nref,nhyp) - matched
    # matched per frame needs mapping; approximate via totals: total matched = bestm
    tot_err = np.maximum(nref, nhyp).sum() - bestm
    return tot_err / max(nr, 1)
def load_cases():
    cases = []
    ref = []
    for l in open(D + "sample.rttm"):
        p = l.split(); ref.append((float(p[3]), float(p[3]) + float(p[4]), p[7]))
    cases.append(("pyannote-sample(2spk,real)", rd(D + "sample.wav"), ref, 2))
    spk = {"fang": ["fangjun-sr-1", "fangjun-sr-2", "fangjun-sr-3"], "lei": ["leijun-sr-1", "leijun-sr-2"], "liu": ["liudehua-sr-1", "liudehua-sr-2"]}
    utts = [(s, rd(D + f + ".wav")) for s, fs in spk.items() for f in fs]
    for seed in range(4):
        rnd = random.Random(seed); order = utts[:]; rnd.shuffle(order)
        t = 0.0; wav = []; rf = []
        for s, a in order:
            gap = rnd.uniform(0.2, 0.7); wav.append(np.zeros(int(gap * 16000), np.float32)); t += gap
            wav.append(a); rf.append((t, t + len(a) / 16000, s)); t += len(a) / 16000
        cases.append((f"synthetic-{seed}(3spk)", np.concatenate(wav), rf, 3))
    return cases
if __name__ == "__main__":
    seg, emb, thr = sys.argv[1], sys.argv[2], float(sys.argv[3])
    import sherpa_onnx, os
    out = []
    for name, wav, ref, nspk in load_cases():
        cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=seg), num_threads=4),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=emb, num_threads=4),
            clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=thr), min_duration_on=0.3, min_duration_off=float(os.environ.get("MOFF","0.5")))
        sd = sherpa_onnx.OfflineSpeakerDiarization(cfg)
        res = sd.process(wav).sort_by_start_time()
        hyp = [(r.start, r.end, r.speaker) for r in res]
        out.append((name, round(der(ref, hyp, len(wav) / 16000), 3), len({h[2] for h in hyp}), nspk))
    print(os.path.basename(emb)[:34].ljust(34), thr, " ".join(f"{n.split('(')[0][:14]}:DER={d} spk={k}/{t}" for n, d, k, t in out), "| mean DER", round(sum(o[1] for o in out) / len(out), 3))
