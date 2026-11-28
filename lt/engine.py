"""Live transcription: listens to one or more sources, saves audio, writes timestamped segments."""
import os
import queue
import threading

import numpy as np

from . import audio
from .config import SAMPLE_RATE

# Bigger = more accurate but slower. "small" is a good default on a normal laptop CPU.
# "turbo" and "distil-large-v3" are the most accurate but need a stronger computer
# (they cannot translate; distil-large-v3 is English only).
WHISPER_MODELS = ["tiny", "base", "small", "turbo", "distil-large-v3", "medium"]
NO_TRANSLATE_MODELS = {"turbo", "distil-large-v3"}
LANGUAGES = {
    "Auto-detect": None, "English": "en", "Chinese": "zh", "Malay": "ms",
    "Tamil": "ta", "Japanese": "ja", "Korean": "ko", "French": "fr",
    "German": "de", "Spanish": "es", "Indonesian": "id", "Vietnamese": "vi",
}


def load_model(name, progress=lambda m: None):
    progress(f"Loading speech model '{name}' (first time it downloads)...")
    from faster_whisper import WhisperModel
    return WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=min(8, os.cpu_count() or 4))


def prepare_chunk(chunk):
    """Quiet mics: scale up so speech is clearly audible to the model."""
    peak = float(np.max(np.abs(chunk))) if len(chunk) else 0.0
    if 0.005 < peak < 0.5:
        chunk = chunk * min(0.7 / peak, 12.0)
    return chunk


class Engine:
    def __init__(self, session, on_segment, on_status):
        self.session = session
        self.on_segment = on_segment  # (index, segment dict)
        self.on_status = on_status
        self.stop_flag = threading.Event()
        self.threads = []
        self.chunks = queue.Queue()
        self.model = None
        self.last_text = {}
        self.parts = {}

    def start(self, sources, model_name, language, translate, glossary=""):
        """sources: {label: soundcard device}"""
        self.stop_flag.clear()
        self.model = load_model(model_name, self.on_status)
        if self.stop_flag.is_set():  # Stop was pressed while the model was loading
            return
        self.language, self.translate = language, translate
        self.glossary = glossary.strip()
        self.session.meta["multi_source"] = len(sources) > 1
        self.session.meta["language"] = language
        self.session.save()
        self.parts = {}
        t = threading.Thread(target=self._transcribe_loop, daemon=True)
        t.start()
        self.threads = [t]
        for label, dev in sources.items():
            self.parts[label] = self.session.folder / f"audio_{label}.wav"
            c = threading.Thread(target=self._capture_loop, args=(label, dev), daemon=True)
            c.start()
            self.threads.append(c)
        self.on_status("Listening...")

    def stop(self):
        self.stop_flag.set()
        for t in self.threads:
            t.join(timeout=15)
        audio.mix_wavs(list(self.parts.values()), self.session.audio_path)
        self.session.meta["duration"] = max(self.session.meta.get("duration", 0),
                                            audio.wav_duration(self.session.audio_path) if self.session.has_audio else 0)
        self.session.save()

    def _capture_loop(self, label, dev):
        seg = audio.Segmenter()
        writer = audio.open_wav_writer(self.parts[label])
        try:
            with dev.recorder(samplerate=SAMPLE_RATE, channels=1, blocksize=SAMPLE_RATE // 4) as rec:
                while not self.stop_flag.is_set():
                    data = rec.record(numframes=SAMPLE_RATE // 4)
                    block = np.asarray(data, dtype=np.float32).reshape(-1)
                    audio.write_block(writer, block)
                    got = seg.feed(block)
                    if got is not None:
                        self.chunks.put((label, got[0], got[1]))
                got = seg.flush()
                if got is not None:
                    self.chunks.put((label, got[0], got[1]))
        except Exception as e:  # device problems should not crash the app
            self.on_status(f"Audio problem with '{label}': {e}")
        finally:
            writer.close()

    def _transcribe_loop(self):
        while not (self.stop_flag.is_set() and self.chunks.empty() and
                   not any(t.is_alive() for t in self.threads[1:])):
            try:
                label, start, chunk = self.chunks.get(timeout=0.3)
            except queue.Empty:
                continue
            try:
                chunk = prepare_chunk(chunk)
                prompt = " ".join(p for p in (self.glossary, self.last_text.get(label, "")) if p) or None
                segments, _ = self.model.transcribe(
                    chunk, language=self.language,
                    task="translate" if self.translate else "transcribe",
                    vad_filter=True, beam_size=5, initial_prompt=prompt,
                    condition_on_previous_text=False)
                text = " ".join(s.text.strip() for s in segments).strip()
                if text:
                    self.last_text[label] = text[-200:]
                    end = start + len(chunk) / SAMPLE_RATE
                    idx = self.session.add_segment(start, end, text, source=label)
                    self.on_segment(idx, self.session.segments[idx])
            except Exception as e:
                self.on_status(f"Transcription problem: {e}")
        self.on_status("Stopped.")
