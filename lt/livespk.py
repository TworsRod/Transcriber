"""Speaker labels while recording. Each finished sentence gets a voice fingerprint (a small model, run on one CPU thread in the
background) and is matched to the people heard so far. It is lighter and less exact than the full pass after the recording,
which is why Stop can refine it. It switches itself off if the computer can't keep up."""
import queue
import threading
import time

import numpy as np

from . import config

MIN_SECONDS = 1.2    # shorter sentences give an unreliable fingerprint: leave them unlabelled
MAX_SPEAKERS = 8
SLOW = 0.4           # if the fingerprint takes longer than this fraction of the audio, a slow computer would fall behind
THRESHOLD = 0.5      # cosine similarity needed to be the same person (tuned on the test clips, see tools/diar_bench.py)


class Clusterer:
    """Online clustering: match a new voice fingerprint to the closest known person, or add a new person."""

    def __init__(self, threshold=THRESHOLD, max_speakers=MAX_SPEAKERS):
        self.threshold, self.max, self.sums, self.counts = threshold, max_speakers, [], []

    def assign(self, emb):
        e = np.asarray(emb, np.float32)
        e = e / (np.linalg.norm(e) or 1.0)
        if self.sums:
            cents = np.stack([s / (np.linalg.norm(s) or 1.0) for s in self.sums])
            sims = cents @ e
            k = int(np.argmax(sims))
            if sims[k] >= self.threshold or len(self.sums) >= self.max:
                self.sums[k] += e
                self.counts[k] += 1
                return k
        self.sums.append(e.copy())
        self.counts.append(1)
        return len(self.sums) - 1


class LiveSpeakers:
    def __init__(self, emb_model, on_label, threshold=THRESHOLD, on_off=lambda: None):
        import sherpa_onnx
        self._ext = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=emb_model, num_threads=1))
        self.cluster, self.names, self.on_label, self.on_off = Clusterer(threshold), {}, on_label, on_off
        self.q = queue.Queue(maxsize=20)
        self.ok, self.ratio, self.n = True, 0.0, 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def submit(self, samples, source, t0):
        """Called for every finished sentence. Never blocks the transcriber."""
        if not self.ok or len(samples) < MIN_SECONDS * config.SAMPLE_RATE:
            return
        try:
            self.q.put_nowait((np.asarray(samples, np.float32), source, t0))
        except queue.Full:
            self._switch_off()  # the fingerprints are not keeping up

    def _switch_off(self):
        if self.ok:
            self.ok = False
            self.on_off()

    def embed(self, samples):
        s = self._ext.create_stream()
        s.accept_waveform(config.SAMPLE_RATE, samples)
        s.input_finished()
        return self._ext.compute(s)

    def label(self, samples):
        k = self.cluster.assign(self.embed(samples))
        return self.names.setdefault(k, f"Speaker {k + 1}")

    def rename(self, old, new):
        """The student renamed a speaker: later sentences from that person get the new name (an existing name merges them)."""
        for k, v in list(self.names.items()):
            if v == old:
                self.names[k] = new

    def _run(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            samples, source, t0 = item
            t = time.time()
            try:
                name = self.label(samples)
            except Exception:
                self._switch_off()
                continue
            took = (time.time() - t) / (len(samples) / config.SAMPLE_RATE)
            self.n += 1
            self.ratio = took if self.n == 1 else 0.7 * self.ratio + 0.3 * took
            if self.n >= 3 and self.ratio > SLOW:
                self._switch_off()
            if self.ok:
                self.on_label(source, t0, name)

    def close(self):
        self.ok = False
        try:
            self.q.put_nowait(None)
        except queue.Full:
            pass
