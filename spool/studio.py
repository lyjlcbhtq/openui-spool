"""Interactive inspector. Feed the same bytes to the code pane and the renderer."""
import codecs
import json
from pathlib import Path
from queue import Empty, Full, Queue
import re
from threading import Thread
import tkinter as tk
from tkinter import ttk

from .renderer import Renderer, INK, FONT, PAPER, SUB, ACCENT, LINE
from .lang import MAX_SOURCE
from .pass_art import RailPass

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SAMPLES = {"Alpine pass": "alpine", "Dispatch": "dispatch", "Lost & found": "triage"}
NIGHT, DIM, MINT, MONO = "#112321", "#a2b9b0", "#93ebbe", "Consolas"
HIGHLIGHT = re.compile(r'("(?:\\.|[^"\\])*"|\$[a-zA-Z_]\w*|@?\b[A-Z]\w*(?=\()|\b(?:true|false|null|\d+)\b)')


def label(parent, value, size=14, color=INK, font=FONT, weight="normal"):
    return tk.Label(parent, text=value, bg=parent["bg"], fg=color, bd=0,
                    font=(font, -size, weight), anchor="w", padx=0, pady=0)


def button(parent, caption, action, bg, fg):
    return tk.Button(parent, text=caption, font=(FONT, -14, "bold"), fg=fg, bg=bg,
                     relief="flat", bd=0, cursor="hand2", padx=12, pady=6,
                     activebackground="#bddfd2", activeforeground=INK, command=action)


def sample(title):
    filename = SAMPLES[title] + ".oui"
    if EXAMPLES.is_dir():
        return (EXAMPLES / filename).read_text(encoding="utf-8")
    from importlib.resources import files
    return files("spool").joinpath("examples").joinpath(filename).read_text(encoding="utf-8")


class Studio(tk.Frame):
    def __init__(self, master):
        super().__init__(master, bg=PAPER)
        master.title("Spool   /   OpenUI Lang for Tk")
        master.minsize(860, 600)
        w, h = min(1300, master.winfo_screenwidth()-40), min(808, master.winfo_screenheight()-100)
        master.geometry(f"{w}x{h}")
        self.pack(fill="both", expand=True)
        self.timer = None
        self.source = ""
        self.dirty = self.private = self.reading = False
        self.last_event = self.event_state = None
        self.position = self.generation = 0
        self._build()
        self.code.bind("<Control-Return>", lambda _: self.run_edit() or "break")
        master.bind("<MouseWheel>", self._wheel)
        master.bind("<Button-4>", self._wheel)
        master.bind("<Button-5>", self._wheel)

    def _build(self):
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("TCombobox", fieldbackground="white", padding=4, arrowsize=16,
                        bordercolor="#c1d6cf", foreground=INK)
        style.map("TCombobox", fieldbackground=[("readonly", "#f7faf9")],
                  foreground=[("readonly", INK)])
        style.configure("Treeview", font=(FONT, -14), rowheight=26, background="white",
                        fieldbackground="white", bordercolor=LINE, foreground=INK)
        style.configure("Treeview.Heading", font=(FONT, -14, "bold"), background=PAPER,
                        bordercolor=LINE, foreground=INK)
        style.configure("TNotebook", background=PAPER, bordercolor=LINE, lightcolor=LINE, darkcolor=LINE)
        style.configure("TNotebook.Tab", font=(FONT, -14, "bold"), padding=(12, 7),
                        background="#dae9e2", foreground=ACCENT, bordercolor=LINE)
        style.map("TNotebook.Tab", background=[("selected", ACCENT)],
                  foreground=[("selected", "white")])
        bar = tk.Frame(self, bg="white", padx=24, pady=13)
        bar.pack(fill="x")
        logo = tk.Canvas(bar, width=40, height=36, bg="white", highlightthickness=0)
        logo.pack(side="left")
        for i, color in enumerate(("#145447", "#228669", "#ed8754")):
            logo.create_line(6, 12+9*i, 28, 5+9*i, fill=color, width=7, capstyle="round")
        label(bar, "Spool", 26, weight="bold").pack(side="left", padx=(4, 13))
        label(bar, "OpenUI Lang   /   Tk", 15, SUB).pack(side="left")
        self.controls = {}
        for title, action in (("Run edits", self.run_edit), ("Finish", self.finish),
                              ("Step", self.step), ("Replay", self.replay)):
            self.controls[title] = b = button(bar, title, action,
                                             ACCENT if title == "Run edits" else PAPER,
                                             "white" if title == "Run edits" else INK)
            b.pack(side="right", padx=(6, 0))
        self.sample = ttk.Combobox(bar, width=15, state="readonly",
                                   font=(FONT, -15), values=tuple(SAMPLES))
        self.sample.pack(side="right", padx=10)
        self.sample.current(0)
        self.sample.bind("<<ComboboxSelected>>", lambda _: self.load(sample(self.sample.get())))
        self.meter = tk.Canvas(self, height=3, bg=LINE, highlightthickness=0)
        self.meter.pack(fill="x")
        self.meter.bind("<Configure>", lambda _: self.progress())

        main = tk.Frame(self, bg=PAPER)
        main.pack(fill="both", expand=True)
        main.grid_columnconfigure(0, weight=55, uniform="side")
        main.grid_columnconfigure(1, weight=45, uniform="side")
        main.grid_rowconfigure(0, weight=1)
        left = tk.Frame(main, bg=NIGHT, padx=23, pady=17)
        left.grid(row=0, column=0, sticky="nsew")
        top = tk.Frame(left, bg=NIGHT)
        top.pack(fill="x", pady=(0, 10))
        label(top, "01    /    OPENUI LANG", 14, MINT, MONO, "bold").pack(side="left")
        self.stream_status = label(top, "", 14, DIM, MONO)
        self.stream_status.pack(side="right")
        self.console = tk.Frame(left, bg="#1b3430", padx=14, pady=10)
        self.console.pack(side="bottom", fill="x", pady=(12, 0))
        self.channel = label(self.console, "HOST   /   LOCAL ONLY", 13, MINT, MONO, "bold")
        self.channel.pack(fill="x")
        self.log = label(self.console, "", 15, "white", MONO)
        self.log.configure(height=2, justify="left", wraplength=540)
        self.log.bind("<Configure>", lambda e: self.log.configure(wraplength=max(e.width - 5, 100)))
        self.log.pack(fill="x", pady=(5, 0))
        self.code = tk.Text(left, width=1, height=2, font=(MONO, -16), bg=NIGHT, fg="#e1ede8",
                            relief="flat", selectbackground="#456e61", insertbackground="white",
                            bd=0, highlightthickness=0, wrap="word", undo=True, spacing1=2, spacing2=2)
        self.code.pack(fill="both", expand=True)
        for tag, color in (("string", "#f8d298"), ("state", "#b2baff"), ("fn", MINT), ("num", "#f79c88")):
            self.code.tag_configure(tag, foreground=color)
        self.code.tag_configure("current", background="#214039")
        self.code.bind("<<Modified>>", self._modified)
        right = tk.Frame(main, bg=PAPER, padx=20, pady=15)
        right.grid(row=0, column=1, sticky="nsew")
        top = tk.Frame(right, bg=PAPER)
        top.pack(fill="x", pady=(0, 12))
        label(top, "02    /    NATIVE VIEW", 14, ACCENT, MONO, "bold").pack(side="left")
        self.stats = label(top, "", 14, SUB, MONO)
        self.stats.pack(side="right")
        self.view = tk.Canvas(right, width=100, height=100, bg=PAPER, bd=0, highlightthickness=0)
        self.scroll = ttk.Scrollbar(right, orient="vertical", command=self.view.yview)
        self.view.configure(yscrollcommand=self.scroll.set)
        self.view.pack(side="left", fill="both", expand=True)
        self.ui = Renderer(self.view, components={"RailPass": RailPass}, on_change=self.status)
        self.win = self.view.create_window((0, 0), window=self.ui, anchor="nw")
        self.view.bind("<Configure>", self.resize)
        self.ui.bind("<Configure>", self.resize)

    def resize(self, _event=None):
        self.view.itemconfigure(self.win, width=max(self.view.winfo_width(), 100))
        content = self.ui.winfo_reqheight()
        self.view.configure(scrollregion=(0, 0, self.view.winfo_width(), content))
        if content > self.view.winfo_height():
            if not self.scroll.winfo_manager():
                self.scroll.pack(side="right", fill="y")
        else:
            self.scroll.pack_forget()
            self.view.yview_moveto(0)

    def _wheel(self, event):
        if str(event.widget).startswith(str(self.view)) and self.scroll.winfo_manager():
            self.view.yview_scroll(-1 if event.num == 4 or event.delta > 0 else 1, "units")

    def status(self, ui):
        rt = ui.runtime
        self.stats.configure(text=f"{len(rt.stream.definitions)} definitions   /   {len(rt.state)} vars")
        issues = rt.errors + rt.stream.errors + ui.diagnostics
        short = lambda obj: json.dumps(obj, ensure_ascii=False, separators=(", ", ": "))[:180]
        self.private |= any(slot.kind == "Input" and slot.widget["show"] == "*"
                            for slot in ui.walk())
        event = rt.events[-1] if rt.events else None
        if event is not self.last_event:
            self.last_event = event
            self.event_state = dict(rt.state)
        if rt.state != self.event_state:
            self.event_state = None
        if self.private:
            title, msg = "PRIVATE FIELDS", "State and event contents hidden. Use sample data only."
        elif issues:
            title, msg = "DIAGNOSTICS    /    RENDERING CONTINUES", issues[0]
        elif ui.notice:
            title, msg = "VALIDATION    /    LOCAL ONLY", ui.notice
        elif event and self.event_state is not None:
            e = rt.events[-1]
            title = f"HOST EVENT    /    {e['type']}    /    LOCAL ONLY"
            msg = e["humanFriendlyMessage"] + "\n" + short(e["params"].get("context", e["params"]))
        else:
            title = "STATE    /    LOCAL ONLY"
            msg = short(rt.state) if rt.state else "Waiting for a binding or action."
        self.channel.configure(text=title, fg="#ffad90" if issues or ui.notice else MINT)
        self.log.configure(text=msg)

    def _modified(self, _event):
        if self.code.edit_modified():
            self.code.edit_modified(False)
            self.dirty = True
            self.progress()

    def _highlight(self, start, chunk):
        for match in HIGHLIGHT.finditer(chunk):
            token = match[0]
            tag = ("string" if token[0] == '"' else "state" if token.startswith("$") else
                   "fn" if token[0].isupper() or token[0] == "@" else "num")
            self.code.tag_add(tag, f"{start}+{match.start()}c", f"{start}+{match.end()}c")

    def _append(self, chunk):
        self.code.configure(state="normal")
        self.code.insert("end", chunk)
        self.code.edit_modified(False)
        self.code.configure(state="disabled")
        self.position += len(chunk)
        self.ui.feed(chunk)
        if "\n" in chunk:
            begin = self.code.index(f"{self.highlighted}.0")
            last = int(self.code.index("end-1c").split(".")[0])
            self._highlight(begin, self.code.get(begin, f"{last}.0"))
            self.highlighted = last
        self.code.tag_remove("current", "1.0", "end")
        self.code.tag_add("current", "end-1c linestart", "end-1c")
        self.code.see("end")
        self.progress()

    def progress(self):
        self.meter.delete("all")
        ratio = self.position / max(1, len(self.source))
        self.meter.create_rectangle(0, 0, self.meter.winfo_width()*ratio, 3, fill="#ee8e55", outline="")
        if self.dirty:
            self.stream_status.configure(text="Edited    /    Ctrl + Enter to run")
            return
        self.stream_status.configure(text=f"{'Streaming' if self.ui.runtime.streaming else 'Editable'}    /    {self.position:,} chars")

    def _buttons(self):
        for name, btn in self.controls.items():
            enabled = (not self.reading and (name != "Finish" or self.ui.runtime.streaming)
                       and (name != "Run edits" or not self.ui.runtime.streaming))
            btn.configure(state="normal" if enabled else "disabled")

    def stop(self):
        self.generation += 1
        if self.timer:
            self.after_cancel(self.timer)
        self.timer = None
        self.controls["Replay"].configure(text="Replay")

    def start(self, source):
        self.stop()
        self.dirty = self.private = self.reading = False
        self.ui.reset()
        self._buttons()
        self.source = source
        self.position = 0
        self.highlighted = 1
        self.code.configure(state="normal")
        self.code.delete("1.0", "end")
        self.code.edit_reset()
        self.code.edit_modified(False)
        self.code.configure(state="disabled")
        self.progress()

    def destroy(self):
        self.stop()
        super().destroy()

    def load(self, source):
        self.start(source)
        self.finish()

    def run_edit(self):
        if self.code["state"] == "normal":
            self.load(self.code.get("1.0", "end-1c")[:MAX_SOURCE+1])

    def committed(self):
        if self.dirty or self.code.edit_modified():
            return self.code.get("1.0", "end-1c")[:MAX_SOURCE+1]
        return self.source

    def replay(self):
        if self.reading:
            return
        if self.timer:
            self.stop()
            self.controls["Replay"].configure(text="Resume")
        else:
            if self.position == len(self.source):
                self.start(self.committed())
            self.controls["Replay"].configure(text="Pause")
            self._tick()

    def _tick(self):
        self.timer = None
        if self.position >= len(self.source):
            self.finish()
            return
        self._append(self.source[self.position:self.position+7])
        self.timer = self.after(52, self._tick)

    def step(self):
        if self.reading:
            return
        self.stop()
        if self.position == len(self.source):
            self.start(self.committed())
        line = self.source.find("\n", self.position)
        self._append(self.source[self.position:line+1 if line >= 0 else None])
        if self.position == len(self.source):
            self.finish()
        else:
            self.controls["Replay"].configure(text="Resume")

    def finish(self):
        if self.reading or not self.ui.runtime.streaming:
            return
        self.stop()
        if self.position < len(self.source):
            self._append(self.source[self.position:])
        self.ui.finish()
        self._buttons()
        self.code.configure(state="normal")
        self.code.edit_reset()
        self.code.tag_remove("current", "1.0", "end")
        self._highlight(f"{self.highlighted}.0", self.code.get(f"{self.highlighted}.0", "end-1c"))
        self.code.yview_moveto(0)
        self.progress()

    def pipe(self, stdin):
        """Decode UTF-8 on a background reader. Only the Tk thread touches widgets."""
        self.start("")
        self.reading = True
        self._buttons()
        token = self.generation
        queue = Queue(maxsize=16)

        def send(chunk):
            while self.generation == token:
                try:
                    queue.put(chunk, timeout=0.1)
                    return True
                except Full:
                    continue
            return False

        def reader():
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            try:
                for block in iter(lambda: stdin.read1(2048), b""):
                    if not send(decoder.decode(block)):
                        return
                send(decoder.decode(b"", final=True))
            finally:
                send(None)

        def pump():
            if self.generation != token:
                return
            try:
                for _ in range(8):
                    chunk = queue.get_nowait()
                    if chunk is None:
                        self.reading = False
                        self.finish()
                        return
                    chunk = chunk[:MAX_SOURCE+1-len(self.source)]
                    self.source += chunk
                    self._append(chunk)
                    if len(self.source) > MAX_SOURCE:
                        self.reading = False
                        self.finish()
                        return
            except Empty:
                pass
            self.timer = self.after(28, pump)

        Thread(target=reader, daemon=True).start()
        pump()
