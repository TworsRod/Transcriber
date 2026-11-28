"""
Live Transcriber: free, private, offline lecture/meeting transcriber with AI notes.
Speech to text: faster-whisper.  Notes, translation and Q&A: Ollama (local AI).
Everything is saved in the 'TranscribeNotes' folder in your home folder.
"""
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from lt import audio, config, diarize, exporters, llm, projects, rag, store, trash, updater
from lt.engine import LANGUAGES, NO_TRANSLATE_MODELS, WHISPER_MODELS, Engine
from lt.importer import import_file

LIVE_NOTE_CHOICES = {"Off": 0, "Every 5 min": 5, "Every 10 min": 10, "Every 15 min": 15}
FONT = ("TkDefaultFont", 11)


def open_folder(path):
    path = str(path)
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa
    elif sys.platform == "darwin":
        subprocess.run(["open", path])
    else:
        subprocess.run(["xdg-open", path])


class SegmentText(tk.Text):
    """Read-only transcript view. Each line is clickable (used to replay audio)."""

    def __init__(self, master, on_click=None, **kw):
        super().__init__(master, wrap="word", font=FONT, state="disabled", **kw)
        self.on_click = on_click
        self.tag_configure("time", foreground="#2a6fdb")
        self.tag_configure("spk", foreground="#a33333", font=("TkDefaultFont", 11, "bold"))
        self.tag_configure("playing", background="#fff3b0")
        self.tag_configure("interim", foreground="#888888")
        self.interim = {}   # label -> (who, text) typed so far, shown greyed at the end
        self._n = 0

    def clear(self):
        self.config(state="normal")
        self.delete("1.0", "end")
        self.config(state="disabled")
        self.interim = {}
        self._n = 0

    def _clear_interim_text(self):
        rng = self.tag_ranges("interim")
        for i in range(len(rng) - 2, -1, -2):
            self.delete(rng[i], rng[i + 1])

    def _draw_interim(self):
        for label, (who, text) in self.interim.items():
            if text:
                self.insert("end", (f"{who}: " if who else "") + text + "\n\n", ("interim",))

    def set_interim(self, label, text, who="", follow=True):
        """Words heard so far in the sentence being spoken (greyed, replaced when the sentence is final)."""
        self.config(state="normal")
        self._clear_interim_text()
        if text:
            self.interim[label] = (who, text)
        else:
            self.interim.pop(label, None)
        self._draw_interim()
        self.config(state="disabled")
        if follow:
            self.see("end")

    def add(self, tag_id, seg, who, follow=True, timed=True):
        tag = f"s{tag_id}"
        self.config(state="normal")
        self._clear_interim_text()
        if timed:
            self.insert("end", f"[{store.fmt_time(seg['t0'])}] ", ("time", tag))
        if who:
            self.insert("end", f"{who}: ", ("spk", tag))
        self.insert("end", seg["text"] + "\n\n", (tag,))
        self.tag_bind(tag, "<Button-1>", lambda e, i=tag_id: self.on_click and self.on_click(i))
        self.tag_bind(tag, "<Enter>", lambda e: self.config(cursor="hand2"))
        self.tag_bind(tag, "<Leave>", lambda e: self.config(cursor=""))
        self._draw_interim()
        self.config(state="disabled")
        if follow:
            self.see("end")

    def render(self, session):
        self.clear()
        for i, seg in enumerate(session.segments):
            self.add(i, seg, session.who(seg), follow=False, timed=session.timed)
        self.see("1.0")

    def highlight(self, idx, scroll=True):
        self.tag_remove("playing", "1.0", "end")
        rng = self.tag_ranges(f"s{idx}")
        if rng:
            self.tag_add("playing", rng[0], rng[1])
            if scroll:
                self.see(rng[0])

    def see_segment(self, idx):
        rng = self.tag_ranges(f"s{idx}")
        if rng:
            self.see(rng[0])
        self.highlight(idx, scroll=False)


def scrolled_text(parent, editable=True):
    frame = ttk.Frame(parent)
    sb = ttk.Scrollbar(frame, orient="vertical")
    t = tk.Text(frame, wrap="word", font=FONT, yscrollcommand=sb.set)
    sb.config(command=t.yview)
    sb.pack(side="right", fill="y")
    t.pack(side="left", fill="both", expand=True)
    return frame, t


def scrolled_segments(parent, on_click=None):
    frame = ttk.Frame(parent)
    sb = ttk.Scrollbar(frame, orient="vertical")
    t = SegmentText(frame, on_click=on_click, yscrollcommand=sb.set)
    sb.config(command=t.yview)
    sb.pack(side="right", fill="y")
    t.pack(side="left", fill="both", expand=True)
    return frame, t


def set_text(widget, text):
    widget.config(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", text)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Live Transcriber {config.app_version()}")
        self.geometry("1100x760")
        self.minsize(900, 600)
        self.ui_q = queue.Queue()
        self.settings = config.load_settings()
        self.engine = None
        self.rec = None            # session being recorded / imported
        self.busy = False          # recording or importing
        self.importing = False
        self.cancel_import = False
        self.rec_counter = 0
        self.cur = None            # session open in the Library
        self.sessions = []
        self.computer, self.mics = {}, {}
        self.live_t, self.last_live, self.live_busy = 0.0, time.time(), False
        self.interim_target = {}   # label -> words the model has heard so far
        self.interim_shown = {}    # label -> words already "typed" on screen
        self.playing_session = None
        self.player = audio.Player(
            on_position=lambda p: self.ui(lambda: self._on_play_pos(p)),
            on_error=lambda m: self.say(f"Couldn't play audio: {m}"))
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(150, self._pump)
        self.after(100, self._load_devices)
        self.after(200, self.refresh_library)
        self.after(20000, self._live_tick)
        self.after(60, self._type_tick)
        threading.Thread(target=self._check_update_bg, daemon=True).start()

    # ------------------------------------------------------------ helpers
    def ui(self, fn):
        self.ui_q.put(fn)

    def say(self, msg):
        self.ui(lambda: self.status.set(msg))

    def _pump(self):
        try:
            while True:
                fn = self.ui_q.get_nowait()
                try:
                    fn()
                except Exception as e:  # never let one bad update kill the app
                    print("UI error:", e)
        except queue.Empty:
            pass
        self.after(150, self._pump)

    def info(self, title, msg):
        self.ui(lambda: messagebox.showinfo(title, msg))

    # ------------------------------------------------------------ layout
    def _build(self):
        self.banner = ttk.Frame(self, padding=6)
        self.banner_label = ttk.Label(self.banner, text="")
        self.banner_label.pack(side="left")
        ttk.Button(self.banner, text="Update now", command=self.update_now).pack(side="left", padx=8)

        self.status = tk.StringVar(value="Ready.")
        bottom = ttk.Frame(self)
        bottom.pack(side="bottom", fill="x")
        ttk.Label(bottom, textvariable=self.status, foreground="#555").pack(side="left", padx=8, pady=3)
        ttk.Button(bottom, text="Check for updates", command=self.check_update_manual).pack(side="right", padx=8)
        ttk.Button(bottom, text="Open data folder", command=lambda: open_folder(self._data_dir())).pack(side="right", padx=4)
        ttk.Button(bottom, text="Where is my data?", command=self.show_data_locations).pack(side="right", padx=4)

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=6, pady=6)
        self.rec_tab = ttk.Frame(self.nb)
        self.lib_tab = ttk.Frame(self.nb)
        self.mat_tab = ttk.Frame(self.nb)
        self.ask_tab = ttk.Frame(self.nb)
        self.nb.add(self.rec_tab, text="  Record  ")
        self.nb.add(self.lib_tab, text="  Library  ")
        self.nb.add(self.mat_tab, text="  Course materials  ")
        self.nb.add(self.ask_tab, text="  Ask your lectures  ")
        self._build_record()
        self._build_library()
        self._build_materials()
        self._build_ask()
        self.nb.bind("<<NotebookTabChanged>>", lambda _e: self._on_tab_changed())
        self.update_mat_info()

    # ---- Record tab
    def _build_record(self):
        s = self.settings
        pad = {"padx": 8, "pady": 4}
        top = ttk.Frame(self.rec_tab)
        top.pack(fill="x", **pad)
        self.use_computer = tk.BooleanVar(value=s["use_computer"])
        self.use_mic = tk.BooleanVar(value=s["use_mic"])
        ttk.Checkbutton(top, text="Computer audio (Zoom/Teams/videos)", variable=self.use_computer).grid(row=0, column=0, sticky="w")
        self.computer_cb = ttk.Combobox(top, state="readonly", width=52)
        self.computer_cb.grid(row=0, column=1, **pad)
        ttk.Checkbutton(top, text="Microphone (in-person lectures)", variable=self.use_mic).grid(row=1, column=0, sticky="w")
        self.mic_cb = ttk.Combobox(top, state="readonly", width=52)
        self.mic_cb.grid(row=1, column=1, **pad)

        opts = ttk.Frame(self.rec_tab)
        opts.pack(fill="x", **pad)
        ttk.Label(opts, text="Accuracy/speed:").pack(side="left")
        self.model_cb = ttk.Combobox(opts, values=WHISPER_MODELS, state="readonly", width=15)
        self.model_cb.set(s["whisper_model"] if s["whisper_model"] in WHISPER_MODELS else "small")
        self.model_cb.pack(side="left", padx=4)
        ttk.Label(opts, text="Language:").pack(side="left", padx=(12, 0))
        self.lang_cb = ttk.Combobox(opts, values=list(LANGUAGES), state="readonly", width=12)
        self.lang_cb.set(s["language"] if s["language"] in LANGUAGES else "English")
        self.lang_cb.pack(side="left", padx=4)
        self.translate_en = tk.BooleanVar(value=s["translate_to_en"])
        ttk.Checkbutton(opts, text="Translate speech into English", variable=self.translate_en).pack(side="left", padx=12)

        self.live_typing = tk.BooleanVar(value=s["live_typing"])
        ttk.Checkbutton(opts, text="Live typing (see words as they're spoken)", variable=self.live_typing).pack(side="left", padx=12)

        meta = ttk.Frame(self.rec_tab)
        meta.pack(fill="x", **pad)
        ttk.Label(meta, text="Module (e.g. ACC201):").pack(side="left")
        self.module_var = tk.StringVar(value=s["module"])
        ttk.Entry(meta, textvariable=self.module_var, width=14).pack(side="left", padx=4)
        ttk.Label(meta, text="Course terms (optional, comma-separated):").pack(side="left", padx=(12, 0))
        self.glossary_var = tk.StringVar(value=s["glossary"])
        ttk.Entry(meta, textvariable=self.glossary_var).pack(side="left", fill="x", expand=True, padx=4)
        self.mat_info = tk.StringVar(value="")
        ttk.Label(self.rec_tab, textvariable=self.mat_info, foreground="#555").pack(anchor="w", padx=10)
        self.module_var.trace_add("write", lambda *_: self.update_mat_info())

        btns = ttk.Frame(self.rec_tab)
        btns.pack(fill="x", **pad)
        self.start_btn = ttk.Button(btns, text="Start", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(btns, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        self.import_btn = ttk.Button(btns, text="Import audio/video file...", command=self.import_file_dialog)
        self.import_btn.pack(side="left", padx=(16, 0))
        ttk.Label(btns, text="Live notes:").pack(side="left", padx=(20, 0))
        self.live_cb = ttk.Combobox(btns, values=list(LIVE_NOTE_CHOICES), state="readonly", width=12)
        inv = {v: k for k, v in LIVE_NOTE_CHOICES.items()}
        self.live_cb.set(inv.get(s["live_notes_min"], "Off"))
        self.live_cb.pack(side="left", padx=4)
        ttk.Label(btns, text="Notes AI model:").pack(side="left", padx=(16, 0))
        self.notes_model = ttk.Combobox(btns, width=16)
        self.notes_model.set(s["notes_model"])
        self.notes_model.pack(side="left", padx=4)

        pw = ttk.PanedWindow(self.rec_tab, orient="vertical")
        pw.pack(fill="both", expand=True, **pad)
        f1, self.rec_view = scrolled_segments(pw)
        f2, self.live_text = scrolled_text(pw)
        pw.add(f1, weight=4)
        pw.add(f2, weight=1)
        set_text(self.live_text, "Live notes appear here if you turn them on (needs a fairly fast computer).")

    # ---- Library tab
    def _build_library(self):
        pw = ttk.PanedWindow(self.lib_tab, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=6, pady=6)
        left = ttk.Frame(pw, width=340)
        right = ttk.Frame(pw)
        pw.add(left, weight=1)
        pw.add(right, weight=3)

        srow = ttk.Frame(left)
        srow.pack(fill="x", pady=(0, 4))
        self.search_var = tk.StringVar()
        e = ttk.Entry(srow, textvariable=self.search_var)
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda _e: self.do_search())
        ttk.Button(srow, text="Search all", command=self.do_search).pack(side="left", padx=4)
        ttk.Button(srow, text="Clear", command=self.clear_search).pack(side="left")

        self.tree = ttk.Treeview(left, columns=("date", "module", "len"), show="headings", selectmode="browse", height=12)
        for col, text, w in (("date", "Date", 120), ("module", "Module", 80), ("len", "Length", 60)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self.on_tree_select())
        lrow = ttk.Frame(left)
        lrow.pack(fill="x", pady=4)
        ttk.Button(lrow, text="Add recording...", command=lambda: self.import_file_dialog(ask_module=True)).pack(side="left")
        ttk.Button(lrow, text="Add transcript...", command=self.import_transcript_dialog).pack(side="left", padx=4)
        ttk.Button(lrow, text="Delete", command=self.delete_session).pack(side="left")

        self.hits_label = ttk.Label(left, text="")
        self.hits_label.pack(anchor="w", pady=(6, 0))
        self.hits = tk.Listbox(left, height=8, font=("TkDefaultFont", 10))
        self.hits.pack(fill="both", expand=True)
        self.hits.bind("<<ListboxSelect>>", lambda _e: self.open_hit())
        self.hit_list = []

        tb1 = ttk.Frame(right)
        tb1.pack(fill="x", pady=2)
        ttk.Button(tb1, text="Make notes", command=self.make_notes).pack(side="left")
        ttk.Label(tb1, text="  Translate to:").pack(side="left")
        self.tr_cb = ttk.Combobox(tb1, values=llm.LANGUAGES, state="readonly", width=20)
        self.tr_cb.set(llm.LANGUAGES[0])
        self.tr_cb.pack(side="left", padx=4)
        ttk.Button(tb1, text="Translate", command=self.translate).pack(side="left")
        ttk.Button(tb1, text="Stop audio", command=self.player.stop).pack(side="left", padx=(16, 0))
        self.tb1 = tb1

        tb2 = ttk.Frame(right)
        tb2.pack(fill="x", pady=2)
        ttk.Label(tb2, text="Export:").pack(side="left")
        ttk.Button(tb2, text="Word", command=lambda: self.export(".docx")).pack(side="left", padx=2)
        ttk.Button(tb2, text="PDF", command=lambda: self.export(".pdf")).pack(side="left", padx=2)
        ttk.Button(tb2, text="Markdown (Notion)", command=lambda: self.export(".md")).pack(side="left", padx=2)
        self.inc_transcript = tk.BooleanVar(value=True)
        ttk.Checkbutton(tb2, text="include transcript", variable=self.inc_transcript).pack(side="left", padx=6)
        ttk.Button(tb2, text="Open folder", command=self.open_session_folder).pack(side="left", padx=(12, 2))

        tb3 = ttk.Frame(right)
        tb3.pack(fill="x", pady=2)
        ttk.Label(tb3, text="Title:").pack(side="left")
        self.title_var = tk.StringVar()
        ttk.Entry(tb3, textvariable=self.title_var, width=30).pack(side="left", padx=4)
        ttk.Label(tb3, text="Module:").pack(side="left")
        self.mod_var = tk.StringVar()
        ttk.Entry(tb3, textvariable=self.mod_var, width=12).pack(side="left", padx=4)
        ttk.Button(tb3, text="Save details", command=self.save_details).pack(side="left")
        self.tb3 = tb3

        tb4 = ttk.Frame(right)
        tb4.pack(fill="x", pady=2)
        ttk.Button(tb4, text="Label speakers", command=self.label_speakers).pack(side="left")
        ttk.Label(tb4, text=" how many people (blank = auto):").pack(side="left")
        self.nspk_var = tk.StringVar()
        ttk.Entry(tb4, textvariable=self.nspk_var, width=4).pack(side="left", padx=4)
        ttk.Label(tb4, text="   Rename").pack(side="left")
        self.spk_cb = ttk.Combobox(tb4, state="readonly", width=14, values=[])
        self.spk_cb.pack(side="left", padx=4)
        ttk.Label(tb4, text="to").pack(side="left")
        self.spk_new = tk.StringVar()
        ttk.Entry(tb4, textvariable=self.spk_new, width=16).pack(side="left", padx=4)
        ttk.Button(tb4, text="Rename", command=self.rename_speaker).pack(side="left")

        self.inner = ttk.Notebook(right)
        self.inner.pack(fill="both", expand=True, pady=4)
        f, self.view = scrolled_segments(self.inner, on_click=self.on_line_click)
        self.inner.add(f, text=" Transcript (click a line to play) ")
        f, self.notes_text = scrolled_text(self.inner)
        self.inner.add(f, text=" Notes ")
        self.notes_text.bind("<FocusOut>", lambda _e: self.save_notes_edit())
        f, self.livenotes_view = scrolled_text(self.inner)
        self.inner.add(f, text=" Live notes ")
        f, self.trans_text = scrolled_text(self.inner)
        self.inner.add(f, text=" Translation ")
        self.view.clear()

    # ---- Course materials tab
    def _build_materials(self):
        pad = {"padx": 8, "pady": 4}
        ttk.Label(self.mat_tab, justify="left", wraplength=900,
                  text="Add the slides, PDFs or Word files your lecturer uses. The app reads them on your computer, finds the key terms, "
                       "and uses them to spell names and jargon correctly while transcribing, to write better notes, and to answer questions. "
                       "Materials are kept per module, so type the same module name you use when recording.").pack(anchor="w", **pad)
        top = ttk.Frame(self.mat_tab)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="Module:").pack(side="left")
        self.mat_module = ttk.Combobox(top, width=20, values=projects.list_projects())
        self.mat_module.pack(side="left", padx=4)
        self.mat_module.bind("<<ComboboxSelected>>", lambda _e: self.mat_reload())
        self.mat_module.bind("<Return>", lambda _e: self.mat_reload())
        ttk.Button(top, text="Open", command=self.mat_reload).pack(side="left")
        pw = ttk.PanedWindow(self.mat_tab, orient="horizontal")
        pw.pack(fill="both", expand=True, **pad)
        left = ttk.Frame(pw, width=320)
        right = ttk.Frame(pw)
        pw.add(left, weight=1)
        pw.add(right, weight=2)
        ttk.Label(left, text="Files for this module").pack(anchor="w")
        self.mat_files = tk.Listbox(left, height=10, font=("TkDefaultFont", 10))
        self.mat_files.pack(fill="both", expand=True, pady=4)
        row = ttk.Frame(left)
        row.pack(fill="x")
        ttk.Button(row, text="Add files...", command=self.mat_add_files).pack(side="left")
        ttk.Button(row, text="Remove selected", command=self.mat_remove).pack(side="left", padx=6)
        ttk.Label(right, text="Key terms (edit freely, separated by commas)").pack(anchor="w")
        f, self.mat_terms = scrolled_text(right)
        f.pack(fill="both", expand=True, pady=4)
        row = ttk.Frame(right)
        row.pack(fill="x")
        ttk.Button(row, text="Save terms", command=self.mat_save_terms).pack(side="left")
        ttk.Button(row, text="Find more terms with AI", command=self.mat_ai_terms).pack(side="left", padx=6)
        self.mat_status = tk.StringVar(value="")
        ttk.Label(self.mat_tab, textvariable=self.mat_status, foreground="#555").pack(anchor="w", **pad)

    def _on_tab_changed(self):
        try:
            if self.nb.select() == str(self.mat_tab) and not self.mat_module.get().strip():
                self.mat_module.set(self.module_var.get().strip())
                self.mat_reload()
        except Exception:
            pass

    def mat_project(self):
        return projects.Project(self.mat_module.get().strip() or "General")

    def mat_reload(self):
        proj = self.mat_project()
        self.mat_module["values"] = projects.list_projects()
        self.mat_files.delete(0, "end")
        for name in proj.files():
            self.mat_files.insert("end", name)
        set_text(self.mat_terms, ", ".join(proj.terms))
        n = len(proj.files())
        self.mat_status.set(f"{proj.name}: {n} file(s), {len(proj.terms)} term(s)." if proj.exists
                            else f"No materials yet for '{proj.name}'. Click Add files...")
        self.update_mat_info()

    def mat_add_files(self):
        paths = filedialog.askopenfilenames(
            title="Choose slides / PDFs / Word files",
            filetypes=[("Course materials", "*.pdf *.pptx *.docx *.txt *.md"), ("All files", "*.*")])
        if not paths:
            return
        proj = self.mat_project()

        def go():
            problems = []
            for i, path in enumerate(paths, 1):
                self.ui(lambda i=i, path=path: self.mat_status.set(f"Reading {os.path.basename(path)} ({i}/{len(paths)})..."))
                try:
                    proj.add_file(path)
                except Exception as e:
                    problems.append(f"{os.path.basename(path)}: {e}")
            self.ui(self.mat_reload)
            if problems:
                self.info("Some files couldn't be read", "\n".join(problems) + "\n\n(Scanned PDFs that are just pictures can't be read.)")
        threading.Thread(target=go, daemon=True).start()

    def mat_remove(self):
        sel = self.mat_files.curselection()
        if not sel:
            return
        self.mat_project().remove_file(self.mat_files.get(sel[0]))
        self.mat_reload()

    def mat_save_terms(self):
        import re
        proj = self.mat_project()
        proj.set_terms(re.split(r"[,\n]", self.mat_terms.get("1.0", "end")))
        self.mat_reload()
        self.mat_status.set(f"Saved {len(proj.terms)} term(s).")

    def mat_ai_terms(self):
        proj = self.mat_project()
        text = " ".join(p["text"] for p in proj.pages())
        if not text.strip():
            messagebox.showinfo("No files", "Add some files first.")
            return
        model = self.notes_model.get().strip()
        self.mat_status.set("Asking the AI for key terms...")

        def go():
            if not self._need_ollama(model):
                return
            try:
                found = llm.suggest_terms(text, model)
                proj.set_terms(proj.terms + found)
                self.ui(self.mat_reload)
            except Exception as e:
                self.say(f"Couldn't get terms: {e}")
        threading.Thread(target=go, daemon=True).start()

    def update_mat_info(self):
        try:
            module = self.module_var.get().strip()
            proj = projects.Project(module)
            if proj.exists and proj.terms:
                self.mat_info.set(f"Using {len(proj.terms)} course terms from {len(proj.files())} file(s) for '{proj.name}' to help transcription.")
            else:
                self.mat_info.set("No course materials for this module yet (optional: add them in the Course materials tab to improve accuracy).")
        except Exception:
            pass

    # ---- Ask tab
    def _build_ask(self):
        pad = {"padx": 8, "pady": 4}
        ttk.Label(self.ask_tab, text="Ask a question and the AI answers from your saved transcripts (everything stays on your computer).").pack(anchor="w", **pad)
        row = ttk.Frame(self.ask_tab)
        row.pack(fill="x", **pad)
        self.scope_cb = ttk.Combobox(row, state="readonly", width=34,
                                     values=["The session open in Library", "All my sessions"])
        self.scope_cb.current(1)
        self.scope_cb.pack(side="left")
        self.q_var = tk.StringVar()
        q = ttk.Entry(row, textvariable=self.q_var)
        q.pack(side="left", fill="x", expand=True, padx=6)
        q.bind("<Return>", lambda _e: self.ask())
        ttk.Button(row, text="Ask", command=self.ask).pack(side="left")
        f, self.answer = scrolled_text(self.ask_tab)
        f.pack(fill="both", expand=True, **pad)

    # ------------------------------------------------------------ devices
    def _load_devices(self):
        try:
            self.computer, self.mics = audio.list_sources()
        except Exception as e:
            messagebox.showerror("Audio setup", f"Could not read audio devices:\n{e}\n\nSee the README.")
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

    # ------------------------------------------------------------ recording
    def _set_busy(self, busy):
        self.busy = busy
        self.start_btn.config(state="disabled" if busy else "normal")
        self.import_btn.config(state="disabled" if busy else "normal")
        self.stop_btn.config(state="normal" if busy else "disabled")

    def start(self):
        sources = {}
        if self.use_computer.get() and self.computer_cb.get() in self.computer:
            sources["Audio"] = self.computer[self.computer_cb.get()]
        if self.use_mic.get() and self.mic_cb.get() in self.mics:
            sources["Mic"] = self.mics[self.mic_cb.get()]
        if not sources:
            messagebox.showinfo("Pick a source", "Tick computer audio and/or microphone first.")
            return
        model = self.model_cb.get()
        translate = self.translate_en.get()
        if translate and model in NO_TRANSLATE_MODELS:
            model = "small"
            self.say("Translation needs a different model, so using 'small' for this session.")
        sess = store.Session.create(module=self.module_var.get().strip(), language=LANGUAGES[self.lang_cb.get()])
        self.rec = sess
        self.rec_view.clear()
        self.interim_target.clear()
        self.interim_shown.clear()
        self.rec_counter = 0
        self.live_t, self.last_live = 0.0, time.time()
        set_text(self.live_text, "")
        self._set_busy(True)
        self.importing = False
        self.engine = Engine(sess, self._on_live_segment, self.say, on_partial=self._on_partial)
        glossary = projects.glossary_for(sess.meta.get("module", ""), self.glossary_var.get())
        args = (sources, model, LANGUAGES[self.lang_cb.get()], translate, glossary, self.live_typing.get())

        def go():
            try:
                self.engine.start(*args)
            except Exception as e:
                self.say(f"Could not start: {e}")
                self.ui(lambda: self._set_busy(False))
        threading.Thread(target=go, daemon=True).start()

    def _on_partial(self, label, text):
        words = text.split()

        def put():
            if self.engine is None:
                return
            if words:
                self.interim_target[label] = words
            else:
                self.interim_target.pop(label, None)
                self.interim_shown.pop(label, None)
                self.rec_view.set_interim(label, "")
        self.ui(put)

    def _type_tick(self):
        """Reveal the heard-so-far words a few at a time so you see them being typed."""
        self.after(60, self._type_tick)
        if not self.interim_target or not self.rec:
            return
        for label, tgt in list(self.interim_target.items()):
            shown = self.interim_shown.get(label, [])
            keep = 0
            while keep < len(shown) and keep < len(tgt) and shown[keep] == tgt[keep]:
                keep += 1
            new = shown[:keep]  # if the model revised an earlier word, back up to where it differs
            if len(new) < len(tgt):
                backlog = len(tgt) - len(new)
                new = new + tgt[len(new):len(new) + 1 + backlog // 5]
            if new != shown:
                self.interim_shown[label] = new
                self.rec_view.set_interim(label, " ".join(new), self.rec.who({"source": label}))

    def _clear_interims(self):
        self.interim_target.clear()
        self.interim_shown.clear()
        self.rec_view.interim = {}
        self.rec_view.set_interim("", "", follow=False)

    def _on_live_segment(self, idx, seg):
        sess = self.rec
        label = seg.get("source", "")

        def add():
            self.interim_target.pop(label, None)
            self.interim_shown.pop(label, None)
            self.rec_view.interim.pop(label, None)
            self.rec_view.add(self.rec_counter, seg, sess.who(seg))
            self.rec_counter += 1
        self.ui(add)

    def stop(self):
        if self.importing:
            self.cancel_import = True
            self.say("Stopping the import...")
            return
        if not self.engine:
            return
        self.say("Finishing the last bit of audio...")
        self.stop_btn.config(state="disabled")
        engine, sess = self.engine, self.rec

        def go():
            try:
                engine.stop()
            except Exception as e:
                self.say(f"Problem while stopping: {e}")
            self.ui(lambda: self._finished(sess, "Saved. Use 'Make notes' in the Library tab."))
        threading.Thread(target=go, daemon=True).start()

    def _finished(self, sess, msg):
        self._set_busy(False)
        self.engine = None
        self._clear_interims()
        self.status.set(msg)
        if not sess.segments and not sess.has_audio:
            shutil.rmtree(sess.folder, ignore_errors=True)
            self.refresh_library()
            self.status.set("Nothing was recorded.")
            return
        self.refresh_library(select=sess)
        self.nb.select(self.lib_tab)

    # ------------------------------------------------------------ import
    def import_file_dialog(self, ask_module=False):
        if self.busy:
            messagebox.showinfo("Busy", "Wait for the current recording or import to finish first.")
            return
        path = filedialog.askopenfilename(
            title="Choose a recording",
            filetypes=[("Audio / video", "*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.wma *.mp4 *.mov *.mkv *.webm *.avi"),
                       ("All files", "*.*")])
        if not path:
            return
        module = self.module_var.get().strip()
        if ask_module:
            answer = simpledialog.askstring("Module", "Which module is this for? (optional, e.g. ACC201)", initialvalue=module, parent=self)
            if answer is None:
                return
            module = answer.strip()
        model = self.model_cb.get()
        translate = self.translate_en.get()
        if translate and model in NO_TRANSLATE_MODELS:
            model = "small"
        stem = os.path.splitext(os.path.basename(path))[0]
        sess = store.Session.create(module=module, title=stem, source="import")
        self.rec = sess
        self.importing, self.cancel_import = True, False
        self._set_busy(True)
        glossary = projects.glossary_for(sess.meta.get("module", ""), self.glossary_var.get())
        lang = LANGUAGES[self.lang_cb.get()]

        def go():
            try:
                n = import_file(path, sess, model, lang, translate, glossary, self.say, lambda: self.cancel_import)
                msg = f"Imported '{stem}' ({n} lines). Use 'Make notes' to summarise it."
            except Exception as e:
                msg = f"Import failed: {e}"
            self.importing = False
            self.ui(lambda: self._finished(sess, msg))
        threading.Thread(target=go, daemon=True).start()

    # ------------------------------------------------------------ live notes
    def _live_tick(self):
        self.after(20000, self._live_tick)
        mins = LIVE_NOTE_CHOICES.get(self.live_cb.get(), 0)
        if not mins or not self.engine or self.importing or self.live_busy or not self.rec:
            return
        if time.time() - self.last_live < mins * 60:
            return
        segs = [g for g in list(self.rec.segments) if g["t0"] >= self.live_t]
        text = " ".join(g["text"] for g in segs)
        if len(text.split()) < 40:
            return
        t_from, t_to = segs[0]["t0"], max(g["t1"] for g in segs)
        sess, model = self.rec, self.notes_model.get().strip()
        self.live_busy = True

        def go():
            try:
                llm.check_model(model)
                notes = llm.rolling_notes(text, model)
                block = f"### {store.fmt_time(t_from)} - {store.fmt_time(t_to)}\n{notes}\n\n"
                sess.write_text("notes_live.md", sess.read_text("notes_live.md") + block)
                self.live_t, self.last_live = t_to, time.time()

                def show():
                    self.live_text.insert("end", block)
                    self.live_text.see("end")
                self.ui(show)
            except llm.OllamaError as e:
                self.say(f"Live notes stopped: {e}")
                self.ui(lambda: self.live_cb.set("Off"))
            except Exception as e:
                self.say(f"Live notes problem: {e}")
            finally:
                self.live_busy = False
        threading.Thread(target=go, daemon=True).start()

    # ------------------------------------------------------------ library
    def refresh_library(self, select=None):
        self.sessions = store.list_sessions()
        for row in self.tree.get_children():
            self.tree.delete(row)
        for s in self.sessions:
            self.tree.insert("", "end", iid=s.folder.name,
                             values=(s.meta.get("created", "")[:16].replace("T", " "),
                                     s.meta.get("module", ""), store.fmt_time(s.meta.get("duration", 0)) if s.timed else "text"))
        if select is not None:
            self.select_session(select)
        elif self.cur and self.cur.folder.name in self.tree.get_children():
            self.tree.selection_set(self.cur.folder.name)

    def find_session(self, folder_name):
        return next((s for s in self.sessions if s.folder.name == folder_name), None)

    def select_session(self, sess, seg_idx=None):
        name = sess.folder.name
        if name not in self.tree.get_children():
            self.refresh_library()
        sess = self.find_session(name) or sess
        self.open_session(sess)
        if name in self.tree.get_children():
            self.tree.selection_set(name)
            self.tree.see(name)
        if seg_idx is not None:
            self.inner.select(0)
            self.view.see_segment(seg_idx)

    def on_tree_select(self):
        sel = self.tree.selection()
        if not sel or (self.cur is not None and self.cur.folder.name == sel[0]):
            return
        sess = self.find_session(sel[0])
        if sess:
            self.open_session(sess)

    def open_session(self, sess):
        self.save_notes_edit()
        self.player.stop()
        self.cur = sess
        self.view.render(sess)
        set_text(self.notes_text, sess.read_text("notes.md"))
        set_text(self.livenotes_view, sess.read_text("notes_live.md"))
        tr = sorted(sess.folder.glob("translation_*.md"))
        set_text(self.trans_text, tr[-1].read_text(encoding="utf-8") if tr else "")
        self.title_var.set(sess.meta.get("title", ""))
        self.mod_var.set(sess.meta.get("module", ""))
        self._refresh_speakers()

    def _refresh_speakers(self):
        names = diarize.speakers_in(self.cur) if self.cur else []
        self.spk_cb["values"] = names
        self.spk_cb.set(names[0] if names else "")

    def label_speakers(self):
        sess = self.cur
        if not sess or not sess.segments:
            messagebox.showinfo("Nothing yet", "Open a session with a transcript first.")
            return
        if not sess.has_audio:
            messagebox.showinfo("No audio", "This session has no saved audio, so speakers can't be worked out.")
            return
        txt = self.nspk_var.get().strip()
        n = int(txt) if txt.isdigit() and int(txt) > 0 else None
        self.say("Preparing speaker detection (first time downloads about 35 MB)...")

        def go():
            try:
                found = diarize.label_session(sess, n, self.say)

                def show():
                    if self.cur is sess:
                        self.view.render(sess)
                        self._refresh_speakers()
                self.ui(show)
                self.say(f"Found {found} speaker(s). Rename them on the right if you like." if found
                         else "Couldn't tell speakers apart (too little speech?).")
            except Exception as e:
                self.say(f"Speaker labels failed: {e}")
        threading.Thread(target=go, daemon=True).start()

    def rename_speaker(self):
        old, new = self.spk_cb.get(), self.spk_new.get().strip()
        if not (self.cur and old and new):
            return
        diarize.rename_speaker(self.cur, old, new)
        self.spk_new.set("")
        self.view.render(self.cur)
        self._refresh_speakers()

    def save_notes_edit(self):
        if self.cur is None:
            return
        text = self.notes_text.get("1.0", "end").strip()
        if text != self.cur.read_text("notes.md").strip() and (text or self.cur.read_text("notes.md")):
            self.cur.write_text("notes.md", text + "\n")

    def save_details(self):
        if not self.cur:
            return
        self.cur.meta["title"] = self.title_var.get().strip()
        self.cur.meta["module"] = self.mod_var.get().strip()
        self.cur.save()
        self.refresh_library()
        self.say("Details saved.")

    def import_transcript_dialog(self):
        path = filedialog.askopenfilename(
            title="Choose a transcript or notes file",
            filetypes=[("Text / Word / PDF", "*.txt *.md *.docx *.pdf"), ("All files", "*.*")])
        if not path:
            return
        module = simpledialog.askstring("Module", "Which module is this for? (optional, e.g. ACC201)",
                                        initialvalue=self.module_var.get().strip(), parent=self)
        if module is None:
            return
        stem = os.path.splitext(os.path.basename(path))[0]

        def go():
            try:
                paras = projects.text_paragraphs(path)
                if not paras:
                    raise ValueError("No text found in that file (scanned PDFs that are just pictures can't be read).")
                sess = store.Session.create(module=module.strip(), title=stem, source="text")
                sess.add_text_import(paras)
                self.say(f"Added '{stem}' ({len(paras)} paragraphs). It has no audio or timestamps.")
                self.ui(lambda: self.refresh_library(select=sess))
            except Exception as e:
                self.say(f"Couldn't add that file: {e}")
        threading.Thread(target=go, daemon=True).start()

    def delete_session(self):
        if not self.cur:
            messagebox.showinfo("Nothing selected", "Click a session in the list first.")
            return
        if self.busy and self.rec is not None and self.rec.folder == self.cur.folder:
            messagebox.showinfo("In use", "This session is still being recorded. Press Stop first.")
            return
        bin_name = "Recycle Bin" if sys.platform.startswith("win") else "Trash"
        if not messagebox.askyesno("Delete session",
                                   f"Move this session to the {bin_name}?\nYou can restore it from there if you change your mind.\n\n{self.cur.label}"):
            return
        self.player.stop()
        folder = self.cur.folder
        if trash.move_to_trash(folder):
            self.say(f"Moved to the {bin_name}.")
        elif messagebox.askyesno("Can't use the " + bin_name,
                                 f"The {bin_name} isn't available here. Delete this session permanently instead? This can't be undone."):
            trash.delete_forever(folder)
            self.say("Deleted.")
        else:
            return
        self.cur = None
        self.view.clear()
        for w in (self.notes_text, self.livenotes_view, self.trans_text):
            set_text(w, "")
        self.refresh_library()

    def _data_dir(self):
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        return config.DATA_DIR

    def show_data_locations(self):
        lines = [f"{what}:\n    {path}" for what, path in config.where_is_everything()]
        lines.append("\nInside the first folder: one folder per session (audio.wav, transcript, notes, translations), "
                     "'projects' (your course materials), 'models' (speaker-label models) and settings.json. "
                     "Nothing is stored online.")
        messagebox.showinfo("Where is my data?", "\n\n".join(lines))

    def open_session_folder(self):
        open_folder(self.cur.folder if self.cur else config.DATA_DIR)

    # ---- search
    def do_search(self):
        q = self.search_var.get().strip()
        self.hits.delete(0, "end")
        self.hit_list = []
        if not q:
            self.hits_label.config(text="")
            return
        self.sessions = store.list_sessions()
        res = store.search(q, self.sessions)
        self.hits_label.config(text=f"{len(res)} match(es) for '{q}' - click one to open it")
        for s, i, text in res:
            snippet = text if len(text) < 90 else text[:87] + "..."
            self.hits.insert("end", f"{s.meta.get('created', '')[:10]} {s.meta.get('module', '')} {('[' + store.fmt_time(s.segments[i]['t0']) + '] ') if s.timed else ''}{snippet}")
            self.hit_list.append((s, i))

    def clear_search(self):
        self.search_var.set("")
        self.do_search()

    def open_hit(self):
        sel = self.hits.curselection()
        if not sel:
            return
        sess, idx = self.hit_list[sel[0]]
        self.select_session(sess, idx)

    # ---- replay
    def on_line_click(self, idx):
        if not self.cur or idx >= len(self.cur.segments):
            return
        if not self.cur.has_audio:
            self.say("No audio was saved for this session.")
            return
        self.playing_session = self.cur
        self.player.play(self.cur.audio_path, self.cur.segments[idx]["t0"])
        self.view.highlight(idx, scroll=False)

    def _on_play_pos(self, pos):
        sess = self.playing_session
        if sess is None or sess is not self.cur or not self.player.playing:
            return
        idx = None
        for i, g in enumerate(sess.segments):
            if g["t0"] <= pos + 0.2:
                idx = i
            else:
                break
        if idx is not None:
            self.view.highlight(idx)

    # ---- AI actions
    def _need_ollama(self, model):
        try:
            llm.check_model(model)
            return True
        except llm.OllamaError as e:
            self.say(str(e))
            self.info("Ollama needed", str(e))
            return False

    def make_notes(self):
        sess = self.cur
        if not sess or not sess.segments:
            messagebox.showinfo("Nothing yet", "Open a session with a transcript first.")
            return
        model = self.notes_model.get().strip()
        text = sess.plain_text(with_time=False, with_speaker=True)
        proj = projects.Project(sess.meta.get("module", ""))
        terms = proj.terms[:80] if proj.exists else None
        self.say("Writing notes...")

        def go():
            if not self._need_ollama(model):
                return
            try:
                notes = llm.make_notes(text, model, self.say, terms=terms)
                sess.write_text("notes.md", notes + "\n")
                self.say("Notes saved.")

                def show():
                    if self.cur is sess:
                        set_text(self.notes_text, notes)
                        self.inner.select(1)
                self.ui(show)
            except Exception as e:
                self.say(f"Notes failed: {e}")
        threading.Thread(target=go, daemon=True).start()

    def translate(self):
        sess = self.cur
        if not sess or not sess.segments:
            messagebox.showinfo("Nothing yet", "Open a session with a transcript first.")
            return
        self.save_notes_edit()
        model, lang = self.notes_model.get().strip(), self.tr_cb.get()
        source = sess.read_text("notes.md").strip() or sess.plain_text(with_time=False)
        self.say(f"Translating into {lang}...")

        def go():
            if not self._need_ollama(model):
                return
            try:
                out = llm.translate(source, lang, model, self.say)
                slug = "".join(c for c in lang.split()[0] if c.isalnum()).lower()
                sess.write_text(f"translation_{slug}.md", out + "\n")
                self.say(f"Translation saved ({lang}).")

                def show():
                    if self.cur is sess:
                        set_text(self.trans_text, out)
                        self.inner.select(3)
                self.ui(show)
            except Exception as e:
                self.say(f"Translation failed: {e}")
        threading.Thread(target=go, daemon=True).start()

    def ask(self):
        question = self.q_var.get().strip()
        if not question:
            return
        model = self.notes_model.get().strip()
        if self.scope_cb.current() == 0:
            if not self.cur:
                messagebox.showinfo("Pick a session", "Open a session in the Library first, or choose 'All my sessions'.")
                return
            pool = [self.cur]
        else:
            pool = store.list_sessions()
        chunks = [c for s in pool for c in rag.chunks_for(s)]
        for module in sorted({s.meta.get("module", "") for s in pool}):  # plus each module's slides/documents
            proj = projects.Project(module)
            if proj.exists:
                chunks += proj.chunks()
        top = rag.rank(question, chunks, k=6)
        set_text(self.answer, "Thinking...")
        self.say("Searching your transcripts and asking the AI...")

        def go():
            if not self._need_ollama(model):
                self.ui(lambda: set_text(self.answer, ""))
                return
            try:
                ans, sources = llm.ask(question, top, model)
                text = ans + ("\n\nSources:\n" + "\n".join(sources) if sources else "")
                self.ui(lambda: set_text(self.answer, text))
                self.say("Done.")
            except Exception as e:
                self.say(f"Question failed: {e}")
        threading.Thread(target=go, daemon=True).start()

    # ---- export
    def export(self, ext):
        sess = self.cur
        if not sess:
            messagebox.showinfo("Nothing selected", "Open a session in the Library first.")
            return
        self.save_notes_edit()
        types = {".docx": [("Word document", "*.docx")], ".pdf": [("PDF", "*.pdf")], ".md": [("Markdown", "*.md")]}[ext]
        path = filedialog.asksaveasfilename(defaultextension=ext, initialfile=exporters.default_filename(sess, ext), filetypes=types)
        if not path:
            return
        try:
            exporters.export(sess, path, sess.read_text("notes.md"), self.inc_transcript.get())
            self.say(f"Saved {path}")
        except Exception as e:
            messagebox.showerror("Export failed", str(e))

    # ------------------------------------------------------------ updates
    def _check_update_bg(self):
        v = updater.update_available()
        if v:
            self.ui(lambda: self._show_banner(v))

    def _show_banner(self, v):
        self.banner_label.config(text=f"A new version ({v}) is available.")
        self.banner.pack(side="top", fill="x", before=self.nb)

    def check_update_manual(self):
        def go():
            try:
                remote = updater.remote_version()
            except Exception:
                self.say("Couldn't check for updates (no internet, or the project page isn't public).")
                return
            if updater.vtuple(remote) > updater.vtuple(config.app_version()):
                self.ui(lambda: self._show_banner(remote))
                self.say(f"Version {remote} is available.")
            else:
                self.say(f"You're up to date (version {config.app_version()}).")
        threading.Thread(target=go, daemon=True).start()

    def update_now(self):
        if self.busy:
            messagebox.showinfo("Busy", "Finish or stop the recording first, then update.")
            return

        def go():
            try:
                changed = updater.apply_update(progress=self.say)
                msg = "Updated! Close this window and open the app again to use the new version."
                if not changed:
                    msg = "You already have the latest files."
                self.say(msg)
                self.info("Update", msg)
            except Exception as e:
                self.say(f"Update failed: {e}")
                self.info("Update failed", str(e))
        threading.Thread(target=go, daemon=True).start()

    # ------------------------------------------------------------ closing
    def collect_settings(self):
        return {
            "whisper_model": self.model_cb.get(), "language": self.lang_cb.get(),
            "notes_model": self.notes_model.get().strip() or "llama3.2:3b",
            "module": self.module_var.get().strip(), "glossary": self.glossary_var.get(),
            "translate_to_en": self.translate_en.get(), "live_typing": self.live_typing.get(),
            "live_notes_min": LIVE_NOTE_CHOICES.get(self.live_cb.get(), 0),
            "use_computer": self.use_computer.get(), "use_mic": self.use_mic.get(),
        }

    def on_close(self):
        if self.busy and not messagebox.askyesno("Still recording", "A recording/import is still running. Quit anyway?"):
            return
        self.save_notes_edit()
        config.save_settings(self.collect_settings())
        try:
            self.player.stop()
        except Exception:
            pass
        self.destroy()
        os._exit(0)  # stops background threads that are still finishing


if __name__ == "__main__":
    App().mainloop()
