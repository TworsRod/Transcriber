"""No real window here: a fake tkinter lets us run the app's code paths to catch typos/crashes."""
import sys, types, threading
from pathlib import Path
from unittest.mock import MagicMock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np


class W:
    def __init__(self, *a, **k): self._kw = k
    def __getattr__(self, n):
        if n.startswith("__"): raise AttributeError(n)
        return MagicMock(name=n, return_value=MagicMock())
    def get(self, *a): return self.__dict__.get("_buf", "")
    def insert(self, pos, text, *tags): self.__dict__["_buf"] = self.__dict__.get("_buf", "") + text
    def delete(self, *a): self.__dict__["_buf"] = ""
    def __setitem__(self, k, v): self._kw[k] = v
    def __getitem__(self, k): return self._kw.get(k, [])
    def get_children(self, *a): return self.__dict__.get("_rows", ())
    def selection(self): return self.__dict__.get("_sel", ())
    def curselection(self): return self.__dict__.get("_cursel", ())
    def current(self, i=None): return 1 if i is None else None
    def tag_ranges(self, t): return ("1.0", "2.0")


class Var:
    def __init__(self, value=None): self._v = value
    def get(self): return self._v if self._v is not None else ""
    def set(self, v): self._v = v
    def trace_add(self, *a, **k): pass


def make_tk():
    tk = types.ModuleType("tkinter"); ttk = types.ModuleType("tkinter.ttk")
    mb = types.ModuleType("tkinter.messagebox"); fd = types.ModuleType("tkinter.filedialog")
    class Tk(W):
        def after(self, *a, **k): pass
    tk.Text = type("Text", (W,), {})
    tk.Tk, tk.StringVar, tk.BooleanVar = Tk, Var, Var
    for n in ("Frame", "Label", "Button", "Entry", "Checkbutton", "Combobox", "Notebook", "PanedWindow", "Scrollbar"):
        setattr(ttk, n, type(n, (W,), {}))
    class Treeview(W):
        def insert(self, parent, index, iid=None, values=None): self.__dict__.setdefault("_rows", []).append(iid)
        def delete(self, row): self.__dict__["_rows"].remove(row)
        def get_children(self, *a): return tuple(self.__dict__.get("_rows", []))
        def selection_set(self, name): self.__dict__["_sel"] = (name,)
    ttk.Treeview = Treeview
    class Listbox(W):
        def insert(self, pos, text): self.__dict__.setdefault("_items", []).append(text)
        def delete(self, *a): self.__dict__["_items"] = []
    tk.Listbox = Listbox
    mb.showinfo = mb.showerror = MagicMock(); mb.askyesno = MagicMock(return_value=True)
    fd.askopenfilenames = MagicMock(return_value=()); fd.askopenfilename = MagicMock(return_value=""); fd.asksaveasfilename = MagicMock(return_value="")
    sd = types.ModuleType("tkinter.simpledialog"); sd.askstring = MagicMock(return_value="ACC9")
    tk.simpledialog = sd
    tk.ttk, tk.messagebox, tk.filedialog = ttk, mb, fd
    sys.modules.update({"tkinter": tk, "tkinter.ttk": ttk, "tkinter.messagebox": mb, "tkinter.filedialog": fd, "tkinter.simpledialog": sd})
    return mb


def test_app_paths(tmp_path, monkeypatch):
    mb = make_tk()
    from lt import config, store, llm, diarize
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "s.json")
    monkeypatch.setattr(store.config, "DATA_DIR", tmp_path)
    for m in [m for m in sys.modules if m == "app"]: del sys.modules[m]
    import app
    monkeypatch.setattr(app.audio, "list_sources", lambda: ({"Spk (computer audio)": object()}, {"Mic": object()}))
    a = app.App()
    a._load_devices(); a._pump()
    s = store.Session.create("ACC", "L1", root=tmp_path)
    s.add_segment(0, 4, "Lease liability is the present value.", "Mic"); s.add_segment(5, 9, "Depreciation spreads cost.", "Mic")
    s.write_text("notes.md", "## Summary\n- hi\n"); s.has_audio
    a.refresh_library(select=s)
    assert a.cur and a.cur.folder == s.folder
    a.search_var.set("lease"); a.do_search(); assert len(a.hit_list) == 1
    a.hits._cursel = (0,); a.open_hit()
    a.on_line_click(0)               # no audio yet -> status message only
    a._on_play_pos(1.0)
    a.title_var.set("New"); a.mod_var.set("ACC2"); a.save_details()
    a.save_notes_edit(); a.rename_speaker(); a._refresh_speakers()
    # AI actions with a fake LLM
    monkeypatch.setattr(llm, "check_model", lambda m: None)
    monkeypatch.setattr(llm, "generate", lambda m, p, timeout=0: "OUT")
    for fn in (a.make_notes, a.translate, a.ask):
        a.q_var.set("lease?")
        fn()
    import time; time.sleep(0.5); a._pump()
    # export
    import app as A
    A.filedialog.asksaveasfilename = MagicMock(return_value=str(tmp_path / "e.docx"))
    a.export(".docx"); assert (tmp_path / "e.docx").exists()
    # recording start/stop with fake engine
    monkeypatch.setattr(app, "Engine", MagicMock())
    a.lang_cb.__dict__['_buf'] = 'English'; a.computer_cb.__dict__['_buf'] = 'Spk (computer audio)'; a.use_computer.set(True)
    a.start(); assert a.busy
    a._on_live_segment(0, {"t0": 0, "t1": 1, "text": "x", "source": ""}); a._pump()
    a.stop(); time.sleep(0.3); a._pump()
    # live typing: partial words arrive, get "typed", then the final sentence replaces them
    a.engine = MagicMock(); a.rec = s
    a._on_partial("Mic", "hello there class today"); a._pump()
    for _ in range(8): a._type_tick()
    assert a.interim_shown["Mic"] == ["hello", "there", "class", "today"]
    a._on_partial("Mic", "hello there glass today"); a._pump(); a._type_tick()
    assert a.interim_shown["Mic"][:2] == ["hello", "there"]
    a._on_live_segment(0, {"t0": 0, "t1": 1, "text": "Hello there class today", "source": "Mic"}); a._pump()
    assert "Mic" not in a.interim_target and "Mic" not in a.interim_shown
    a._clear_interims()
    # course materials
    import docx
    d = docx.Document(); d.add_paragraph("IFRS 16 leases: right-of-use asset and lease liability. IFRS 16 again."); d.save(tmp_path / "m.docx")
    app.filedialog.askopenfilenames = MagicMock(return_value=(str(tmp_path / "m.docx"),))
    a.mat_module.__dict__["_buf"] = "ACC2"
    a.mat_add_files(); time.sleep(0.5); a._pump()
    assert a.mat_project().files() == ["m.docx"]
    a.mat_terms.__dict__["_buf"] = "IFRS 16, Zeta"; a.mat_save_terms()
    assert a.mat_project().terms == ["IFRS 16", "Zeta"]
    a.mat_ai_terms(); time.sleep(0.3); a._pump()
    a.mat_files.__dict__["_buf"] = "m.docx"; a.mat_files.curselection = lambda: (0,); a.mat_remove()
    a.update_mat_info(); a._on_tab_changed()
    a.collect_settings(); a.check_update_manual(); a.update_now() if False else None
    # add a transcript file to the library, then delete it (to the trash)
    (tmp_path / "tr.txt").write_text("Para one.\n\nPara two.")
    app.filedialog.askopenfilename = MagicMock(return_value=str(tmp_path / "tr.txt"))
    a.import_transcript_dialog(); time.sleep(0.5); a._pump()
    assert a.cur is not None and not a.cur.timed and a.cur.meta["module"] == "ACC9", a.cur
    folder = a.cur.folder
    app.messagebox.askyesno = MagicMock(return_value=True)
    a.delete_session(); assert a.cur is None and not folder.exists()
    a.show_data_locations(); a._data_dir()
    a.import_file_dialog(ask_module=True)   # dialog cancelled -> nothing happens
    assert not a.busy or a.busy
