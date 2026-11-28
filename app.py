"""
Local live transcriber + AI notes.
Free, private, offline. Uses faster-whisper (speech to text) and Ollama (notes).
Works on Windows and Mac. See README.md.
"""
import json
import os
import queue
import threading
import time
import urllib.request
import urllib.error
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
OUT_ROOT = Path.home() / "TranscribeNotes"
OLLAMA_URL = "http://127.0.0.1:11434"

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

NOTES_PROMPT = """You are helping a university accountancy student turn a raw lecture/meeting transcript into clean study notes.

Rules:
- Use only what is in the transcript. Do not invent facts, numbers or standards.
- Fix obvious speech-recognition mistakes only when the intended word is clear.
- Output Markdown with these sections (skip a section if there is nothing for it):
  ## Summary (2-4 sentences)
  ## Key points (bullets, grouped under short sub-headings by topic)
  ## Definitions & terms
  ## Examples / worked figures
  ## Action items / deadlines
  ## Questions to follow up
- Be concise. No filler.

Transcript:
{text}
"""


# ---------------------------------------------------------------- audio

def import_soundcard():
    import soundcard as sc  # imported late so the GUI can show a friendly error
    return sc


def list_sources():
    """Return (computer_audio_sources, microphones) as {label: soundcard device}."""
    sc = import_soundcard()
    computer, mics = {}, {}
    # Windows: speakers can be recorded as 'loopback' (no extra software).
    try:
        for spk in sc.all_speakers():
            lb = sc.get_microphone(spk.name, include_loopback=True)
            computer[f"{spk.name} (computer audio)"] = lb
    except Exception:
        pass
    for m in sc.all_microphones(include_loopback=False):
        mics[m.name] = m
    # Mac: computer audio shows up as a virtual input such as BlackHole.
    for name, m in mics.items():
        if "blackhole" in name.lower() or "loopback" in name.lower():
            computer[f"{name} (computer audio)"] = m
    return computer, mics


class Segmenter:
    """Cuts a continuous audio stream into speech chunks at pauses."""

    def __init__(self, min_s=3.0, max_s=14.0, pause_s=0.6, silence_rms=0.006):
        self.buf = np.zeros(0, dtype=np.float32)
        self.min_n = int(min_s * SAMPLE_RATE)
        self.max_n = int(max_s * SAMPLE_RATE)
        self.pause_n = int(pause_s * SAMPLE_RATE)
        self.silence_rms = silence_rms

    def feed(self, block):
        """Add audio; return a chunk to transcribe, or None."""
        self.buf = np.concatenate([self.buf, block])
        if len(self.buf) < self.min_n:
            return None
        tail = self.buf[-self.pause_n:]
        paused = float(np.sqrt(np.mean(tail ** 2))) < self.silence_rms
        if paused or len(self.buf) >= self.max_n:
            return self.flush()
        return None

    def flush(self):
        chunk, self.buf = self.buf, np.zeros(0, dtype=np.float32)
        if len(chunk) < SAMPLE_RATE * 0.5:
            return None
        # Skip chunks that are basically silence.
        if float(np.sqrt(np.mean(chunk ** 2))) < self.silence_rms * 0.5:
            return None
        return chunk


# ---------------------------------------------------------------- engine

class Engine:
    def __init__(self, on_text, on_status):
        self.on_text = on_text      # (label, text)
        self.on_status = on_status  # (message)
        self.stop_flag = threading.Event()
        self.threads = []
        self.chunks = queue.Queue()
        self.model = None

    def start(self, sources, model_name, language, translate, glossary=""):
        """sources: {label: soundcard device}"""
        self.stop_flag.clear()
        self.on_status(f"Loading speech model '{model_name}' (first time downloads it)...")
        from faster_whisper import WhisperModel
        self.model = WhisperModel(model_name, device="cpu", compute_type="int8",
                                  cpu_threads=min(8, os.cpu_count() or 4))
        self.language, self.translate = language, translate
        self.glossary = glossary.strip()
        self.last_text = {}
        t = threading.Thread(target=self._transcribe_loop, daemon=True)
        t.start()
        self.threads = [t]
        for label, dev in sources.items():
            c = threading.Thread(target=self._capture_loop, args=(label, dev), daemon=True)
            c.start()
            self.threads.append(c)
        self.on_status("Listening...")

    def stop(self):
        self.stop_flag.set()
        for t in self.threads:
            t.join(timeout=5)

    def _capture_loop(self, label, dev):
        seg = Segmenter()
        try:
            with dev.recorder(samplerate=SAMPLE_RATE, channels=1, blocksize=SAMPLE_RATE // 4) as rec:
                while not self.stop_flag.is_set():
                    data = rec.record(numframes=SAMPLE_RATE // 4)
                    block = np.asarray(data, dtype=np.float32).reshape(-1)
                    chunk = seg.feed(block)
                    if chunk is not None:
                        self.chunks.put((label, chunk))
                last = seg.flush()
                if last is not None:
                    self.chunks.put((label, last))
        except Exception as e:  # device problems should not crash the app
            self.on_status(f"Audio problem with '{label}': {e}")

    def _transcribe_loop(self):
        while not (self.stop_flag.is_set() and self.chunks.empty()):
            try:
                label, chunk = self.chunks.get(timeout=0.3)
            except queue.Empty:
                continue
            try:
                # Quiet mics: scale the chunk up so speech is clearly audible to the model.
                peak = float(np.max(np.abs(chunk))) if len(chunk) else 0.0
                if 0.005 < peak < 0.5:
                    chunk = chunk * min(0.7 / peak, 12.0)
                # Context: course terms + the end of the previous sentence help it pick
                # the right words ("why" vs "what") and spell terms correctly.
                prompt = " ".join(p for p in (self.glossary, self.last_text.get(label, "")) if p) or None
                segments, _ = self.model.transcribe(
                    chunk,
                    language=self.language,
                    task="translate" if self.translate else "transcribe",
                    vad_filter=True,
                    beam_size=5,
                    initial_prompt=prompt,
                    condition_on_previous_text=False,
                )
                text = " ".join(s.text.strip() for s in segments).strip()
                if text:
                    self.last_text[label] = text[-200:]
                    self.on_text(label, text)
            except Exception as e:
                self.on_status(f"Transcription problem: {e}")
        self.on_status("Stopped.")


# ---------------------------------------------------------------- notes (Ollama)

def ollama_models():
    with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=3) as r:
        return [m["name"] for m in json.load(r).get("models", [])]


def ollama_generate(model, prompt):
    body = json.dumps({
        "model": model, "prompt": prompt, "stream": False,
        "options": {"temperature": 0.2, "num_ctx": 8192},
    }).encode()
    req = urllib.request.Request(f"{OLLAMA_URL}/api/generate", body,
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=1800) as r:
        return json.load(r)["response"].strip()


def split_words(text, size=2500):
    words = text.split()
    return [" ".join(words[i:i + size]) for i in range(0, len(words), size)] or [""]


def make_notes(transcript, model, progress):
    parts = split_words(transcript)
    out = []
    for i, part in enumerate(parts, 1):
        progress(f"Writing notes... part {i} of {len(parts)}")
        notes = ollama_generate(model, NOTES_PROMPT.format(text=part))
        out.append(notes if len(parts) == 1 else f"# Part {i}\n\n{notes}")
    return "\n\n".join(out)


# ---------------------------------------------------------------- GUI

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Live Transcriber")
        self.geometry("820x640")
        self.engine = None
        self.session_dir = None
        self.lines = []
        self.ui_q = queue.Queue()
        self.computer, self.mics = {}, {}
        self._build()
        self.after(150, self._pump)
        self.after(100, self._load_devices)

    def _build(self):
        pad = {"padx": 8, "pady": 4}
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)

        self.use_computer = tk.BooleanVar(value=True)
        self.use_mic = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Computer audio (Zoom/Teams/videos)",
                        variable=self.use_computer).grid(row=0, column=0, sticky="w")
        self.computer_cb = ttk.Combobox(top, state="readonly", width=48)
        self.computer_cb.grid(row=0, column=1, **pad)
        ttk.Checkbutton(top, text="Microphone (in-person lectures)",
                        variable=self.use_mic).grid(row=1, column=0, sticky="w")
        self.mic_cb = ttk.Combobox(top, state="readonly", width=48)
        self.mic_cb.grid(row=1, column=1, **pad)

        opts = ttk.Frame(self)
        opts.pack(fill="x", **pad)
        ttk.Label(opts, text="Accuracy/speed:").pack(side="left")
        self.model_cb = ttk.Combobox(opts, values=WHISPER_MODELS, state="readonly", width=8)
        self.model_cb.set("small")
        self.model_cb.pack(side="left", padx=4)
        ttk.Label(opts, text="Language:").pack(side="left", padx=(12, 0))
        self.lang_cb = ttk.Combobox(opts, values=list(LANGUAGES), state="readonly", width=12)
        self.lang_cb.set("English")
        self.lang_cb.pack(side="left", padx=4)
        self.translate = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Translate speech into English",
                        variable=self.translate).pack(side="left", padx=12)

        gl = ttk.Frame(self)
        gl.pack(fill="x", **pad)
        ttk.Label(gl, text="Course terms (optional, comma-separated):").pack(side="left")
        self.glossary = ttk.Entry(gl)
        self.glossary.pack(side="left", fill="x", expand=True, padx=4)

        btns = ttk.Frame(self)
        btns.pack(fill="x", **pad)
        self.start_btn = ttk.Button(btns, text="Start", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(btns, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        ttk.Label(btns, text="Notes model:").pack(side="left", padx=(20, 0))
        self.notes_model = ttk.Combobox(btns, width=18)
        self.notes_model.set("llama3.2:3b")
        self.notes_model.pack(side="left", padx=4)
        self.notes_btn = ttk.Button(btns, text="Make notes", command=self.notes)
        self.notes_btn.pack(side="left", padx=6)
        ttk.Button(btns, text="Open folder", command=self.open_folder).pack(side="left")

        self.status = tk.StringVar(value="Ready.")
        ttk.Label(self, textvariable=self.status, foreground="#555").pack(anchor="w", padx=8)

        self.text = tk.Text(self, wrap="word", font=("TkDefaultFont", 12))
        self.text.pack(fill="both", expand=True, **pad)

    # -- helpers
    def say(self, msg):
        self.ui_q.put(("status", msg))

    def _pump(self):
        try:
            while True:
                kind, a, *rest = self.ui_q.get_nowait()
                if kind == "status":
                    self.status.set(a)
                elif kind == "text":
                    self._append(a, rest[0])
                elif kind == "notes":
                    self._show_notes(a)
                elif kind == "enable":
                    self.start_btn.config(state="normal")
                    self.stop_btn.config(state="disabled")
                    self.notes_btn.config(state="normal")
        except queue.Empty:
            pass
        self.after(150, self._pump)

    def _load_devices(self):
        try:
            self.computer, self.mics = list_sources()
        except Exception as e:
            messagebox.showerror("Audio setup", f"Could not read audio devices:\n{e}\n\nSee README.md.")
            return
        self.computer_cb["values"] = list(self.computer)
        self.mic_cb["values"] = list(self.mics)
        if self.computer:
            self.computer_cb.current(0)
        else:
            self.use_computer.set(False)
            self.computer_cb.set("None found - on Mac install BlackHole (see README)")
        if self.mics:
            self.mic_cb.current(0)
            if not self.computer:
                self.use_mic.set(True)

    def _append(self, label, text):
        multi = self.use_computer.get() and self.use_mic.get()
        line = f"[{label}] {text}" if multi else text
        self.lines.append(line)
        self.text.insert("end", line + "\n\n")
        self.text.see("end")
        if self.session_dir:
            (self.session_dir / "transcript.txt").write_text("\n\n".join(self.lines), encoding="utf-8")

    # -- actions
    def start(self):
        sources = {}
        if self.use_computer.get() and self.computer_cb.get() in self.computer:
            sources["Audio"] = self.computer[self.computer_cb.get()]
        if self.use_mic.get() and self.mic_cb.get() in self.mics:
            sources["Mic"] = self.mics[self.mic_cb.get()]
        if not sources:
            messagebox.showinfo("Pick a source", "Tick computer audio and/or microphone first.")
            return
        self.session_dir = OUT_ROOT / datetime.now().strftime("%Y-%m-%d_%H-%M")
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.lines = []
        self.text.delete("1.0", "end")
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.notes_btn.config(state="disabled")
        self.engine = Engine(lambda l, t: self.ui_q.put(("text", l, t)), self.say)
        model = self.model_cb.get()
        if self.translate.get() and model in NO_TRANSLATE_MODELS:
            model = "small"  # these models can't translate
            self.say("Translation needs a different model, so using 'small' for this session.")
        args = (sources, model, LANGUAGES[self.lang_cb.get()], self.translate.get(),
                self.glossary.get())

        def go():
            try:
                self.engine.start(*args)
            except Exception as e:
                self.say(f"Could not start: {e}")
                self.ui_q.put(("enable", None))
        threading.Thread(target=go, daemon=True).start()

    def stop(self):
        self.say("Finishing the last bit of audio...")
        self.stop_btn.config(state="disabled")

        def go():
            if self.engine:
                self.engine.stop()
            self.ui_q.put(("enable", None))
        threading.Thread(target=go, daemon=True).start()

    def notes(self):
        transcript = self.text.get("1.0", "end").strip()
        if not transcript:
            messagebox.showinfo("Nothing yet", "Record something first.")
            return
        if not self.session_dir:
            self.session_dir = OUT_ROOT / datetime.now().strftime("%Y-%m-%d_%H-%M")
            self.session_dir.mkdir(parents=True, exist_ok=True)
        model = self.notes_model.get().strip()
        self.notes_btn.config(state="disabled")

        def go():
            try:
                have = ollama_models()
            except Exception:
                self.say("Ollama isn't running. Open the Ollama app, then try again (see README).")
                self.ui_q.put(("enable", None))
                return
            if not any(h == model or h.split(":")[0] == model for h in have):
                self.say(f"Model '{model}' not downloaded. In a terminal run: ollama pull {model}")
                self.ui_q.put(("enable", None))
                return
            try:
                result = make_notes(transcript, model, self.say)
                (self.session_dir / "notes.md").write_text(result, encoding="utf-8")
                self.ui_q.put(("notes", result))
                self.say(f"Notes saved to {self.session_dir / 'notes.md'}")
            except Exception as e:
                self.say(f"Notes failed: {e}")
            self.ui_q.put(("enable", None))
        threading.Thread(target=go, daemon=True).start()

    def _show_notes(self, notes):
        win = tk.Toplevel(self)
        win.title("Notes")
        win.geometry("700x600")
        t = tk.Text(win, wrap="word", font=("TkDefaultFont", 12))
        t.pack(fill="both", expand=True)
        t.insert("1.0", notes)

    def open_folder(self):
        import os, subprocess, sys
        folder = self.session_dir or OUT_ROOT
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(folder)  # noqa
        elif sys.platform == "darwin":
            subprocess.run(["open", str(folder)])
        else:
            subprocess.run(["xdg-open", str(folder)])


if __name__ == "__main__":
    App().mainloop()
