"""A small retained Tk tree. Only committed definitions can create live controls."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .lang import Call, Ref
from .runtime import Runtime
from .schema import LibrarySpec
from .validation import validate

INK, SUB, ACCENT, PAPER, LINE = "#162824", "#536864", "#116c55", "#f2f5f3", "#d9e5e0"
FONT = "Segoe UI"
MAX_NODES, MAX_DEPTH, MAX_CHILDREN = 256, 24, 80


def arg(call, index, default=None):
    return call.args[index] if index < len(call.args) else default


def text(value):
    if value is None or isinstance(value, Call):
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).replace("\x00", "")[:4096]


def binding_for(call):
    index = 4 if call.name in ("Input", "Select") else 2
    # The compact spec library puts value third, unlike the default UI library.
    if index == 4 and len(call.args) < 5 and isinstance(arg(call, 2), Ref):
        if arg(call, 2).name.startswith("$"):
            index = 2
    return arg(call, index)


def array(obj):
    return obj[:MAX_CHILDREN] if isinstance(obj, list) else []


class Slot(tk.Frame):
    """Identity is a parent's logical slot plus component kind, never display order."""
    def __init__(self, parent, kind):
        super().__init__(parent, bg="white" if isinstance(parent, ttk.Notebook) else parent["bg"], bd=0, highlightthickness=0)
        self.kind = kind
        self.slots = {}
        self.widget = None
        self.var = None
        self.cache = None

    def destroy(self):
        if getattr(self, "trace", None):
            self.var.trace_remove("write", self.trace)
            self.trace = None
        super().destroy()

    def label(self, message, size=15, weight="normal", color=INK):
        if self.widget is None:
            self.widget = tk.Label(self, bg=self["bg"], anchor="w", justify="left", bd=0,
                                   wraplength=410, padx=0, pady=0)
            self.widget.pack(fill="x")
            self.widget.bind("<Configure>", self._wrap)
        self.widget.configure(text=text(message), font=(FONT, -size, weight), fg=color)

    def _wrap(self, event):
        width = max(40, event.width - 3)
        if abs(int(self.widget["wraplength"]) - width) > 2:
            self.widget.configure(wraplength=width)


class Renderer(tk.Frame):
    """Embeddable native view. Use feed/finish on the Tk thread; actions emit data."""
    def __init__(self, master, *, runtime=None, components=None, library=None, on_change=None, **options):
        super().__init__(master, bg=options.pop("bg", PAPER), **options)
        self.runtime = runtime or Runtime()
        self.components = components or {}
        self.library = LibrarySpec(library) if isinstance(library, dict) else library
        self.view = None
        self.on_change = on_change
        self.slots = {}
        self.fields = {}
        self.diagnostics = []
        self.notice = ""
        self._working = False
        self._draft = {}
        self._idle = None
        self._footer = tk.Label(self, bg=self["bg"], fg="#a53729", font=(FONT, -14),
                                justify="left", wraplength=440)
        self._footer.grid(row=1, column=0, sticky="ew")
        self.columnconfigure(0, weight=1)

    def destroy(self):
        if self._idle is not None:
            self.after_cancel(self._idle)
            self._idle = None
        super().destroy()

    def reset(self, runtime=None):
        self.runtime = runtime or Runtime()
        self._draft = {}
        for slot in self.slots.values():
            slot.destroy()
        self.slots.clear()
        self.notice = ""
        self.render()

    def feed(self, chunk):
        changed = self.runtime.feed(chunk)
        # Provisional text is inert. Never admit draft nodes, bindings or actions.
        overlay = {}
        if self.library is None and len(self.runtime.stream.pending) < 4096:
            for key, candidate in self.runtime.stream.preview().items():
                if (key not in self.runtime.stream.definitions and isinstance(candidate, Call)
                        and candidate.name in ("Text", "TextContent")
                        and isinstance(arg(candidate, 0), str)):
                    if not key.startswith("$") and all(isinstance(a, str) for a in candidate.args):
                        overlay[key] = Call("TextContent", (arg(candidate, 0),))
        schema_draft = self.library is not None and (
            self.runtime.stream.incomplete or self.view is not None and self.view.recovered)
        if changed or overlay != self._draft or schema_draft:
            self._draft = overlay
            self.render()
        return changed

    def finish(self):
        self.runtime.finish()
        if not self.runtime.stream.incomplete:
            self._draft = {}
        self.render()

    def render(self):
        if self._working:
            return
        if self._idle is not None:
            self.after_cancel(self._idle)
            self._idle = None
        self._working = True
        try:
            self.fields = {}
            self.diagnostics = []
            self._room = MAX_NODES
            self._ancestors = set()
            self.view = self.library.validate(self.runtime) if self.library else None
            entry = self.view.root if self.view else self.runtime.root()
            if self.view:
                for issue in self.view.errors:
                    self._warn(issue["code"] + " " + str(issue.get("path", "")))
            if entry is None and "root" in self._draft:
                entry = Ref("root")
            self._children(self, [entry], None, 0, gap=0)
            if self.notice:
                self._footer.configure(text=self.notice)
                self._footer.grid()
            else:
                self._footer.grid_remove()
        finally:
            self._working = False
        if self.on_change:
            self.on_change(self)

    def _resolve(self, expr):
        return (self.view or self.runtime).resolve(expr)

    def _warn(self, reason):
        if len(self.diagnostics) < 12 and reason not in self.diagnostics:
            self.diagnostics.append(reason)

    def _children(self, parent, values, form, depth, *, row=False, gap=7):
        used = set()
        if depth >= MAX_DEPTH:
            self._warn("Stopped at the nesting limit (possible cycle)")
            values = []
        if not isinstance(values, list):
            values = self._resolve(values)
        if not isinstance(values, list):
            values = [values]
        if len(values) > MAX_CHILDREN:
            self._warn("Child list truncated")
        for i, expr in enumerate(array(values)):
            if self._room <= 0:
                self._warn("View size limit reached")
                break
            call = self._resolve(expr)
            if call is None and isinstance(expr, Ref):
                call = self._draft.get(expr.name)
            if call is None:
                if (isinstance(expr, Ref) and expr.name not in self.runtime.stream.definitions
                        and not self.runtime.streaming):
                    self._warn("Missing reference: " + expr.name)
                continue
            if not isinstance(call, Call):
                call = Call("TextContent", (call,))
            if id(call) in self._ancestors:
                self._warn("Cyclic reference: " + (expr.name if isinstance(expr, Ref) else call.name))
                continue
            self._room -= 1
            key = (i, expr.name if isinstance(expr, Ref) else None)
            if call.name in ("Input", "Select", "Checkbox", "CheckBox", "Switch"):
                field = text(self._resolve(arg(call, 0)))
                mode = text(self._resolve(arg(call, 2))) if call.name == "Input" else None
                bound = binding_for(call)
                key += (form, field, mode, bound.name if isinstance(bound, Ref) else None)
            slot = parent.slots.get(key)
            if slot is None or slot.kind != call.name:
                if slot is not None:
                    slot.destroy()
                slot = parent.slots[key] = Slot(parent, call.name)
            j = len(used)
            slot.grid(row=0 if row else j, column=j if row else 0, sticky="nsew",
                      padx=(gap if row and j else 0, 0), pady=(gap if not row and j else 0, 0))
            used.add(key)
            self._ancestors.add(id(call))
            try:
                self._update(slot, call, form, depth + 1)
            except (ValueError, TypeError, IndexError, tk.TclError, ArithmeticError) as exc:
                self._warn(f"{call.name}: {str(exc)[:120]}")
                slot.destroy()
                del parent.slots[key]
            finally:
                self._ancestors.discard(id(call))
        for key in set(parent.slots) - used:
            parent.slots.pop(key).destroy()
        columns = max(1, len(used)) if row else 1
        for i in range(max(getattr(parent, "_cols", 1), columns)):
            parent.columnconfigure(i, weight=int(i < columns), uniform="slot" if i < columns else "")
        parent._cols = columns

    def _update(self, slot, call, form, depth):
        name = call.name

        def get(i, default=None):
            value = self._resolve(arg(call, i))
            return default if value is None else value

        def children(values, **layout):
            self._children(slot, values, form, depth, **layout)

        if name in ("Stack", "Card", "Buttons"):
            k = 2 if name == "Card" else 1
            if name == "Card":
                slot.configure(bg="white", highlightbackground=LINE, highlightcolor=ACCENT, highlightthickness=1,
                               padx=18, pady=15)
            gap = {"none": 0, "xs": 3, "sm": 6, "md": 10, "lg": 16, "xl": 22}.get(
                text(get(k + 1)), 9)
            direction = get(k, "row" if name == "Buttons" else "column")
            body = arg(call, 0)
            if name == "Card" and isinstance(get(0), str):
                items = arg(call, 1)
                if not isinstance(items, list):
                    items = array(get(1))
                body = [Call("TextContent", (get(0), "lg")), *items]
            children(body, row=direction in ("row", "horizontal"), gap=gap)
        elif name in ("Stat", "Metric", "CardHeader"):
            stat = name != "CardHeader"
            title, sub = get(0), get(1)
            children([Call("TextContent", (title, "sm" if stat else "xl")),
                      Call("TextContent", (sub, "xl" if stat else "sm")) if sub is not None else None], gap=0)
        elif name == "Tag":
            slot.configure(bg="#e3f0e9", padx=8, pady=4)
            slot.label(get(0), 14, "bold", color=ACCENT)
        elif name in ("TextContent", "Text", "Heading", "Title"):
            size = text(get(1, "xl" if name in ("Heading", "Title") else "md")).lower()
            px = {"heading": 21, "xs": 12, "sm": 14, "md": 16, "lg": 19, "xl": 24, "2xl": 30}.get(size, 16)
            slot.label(get(0), px, "bold" if px >= 19 else "normal", SUB if px < 16 else INK)
        elif name == "Separator" or name == "Divider":
            slot.configure(bg=LINE, height=1)
        elif name == "Form":
            form = text(get(0))
            if isinstance(get(1), list) and len(call.args) == 2:
                children(arg(call, 1), gap=10)
                return
            fields = arg(call, 2)
            if not isinstance(fields, list):
                fields = self._resolve(fields)
            children([*(fields if isinstance(fields, list) else [fields]), arg(call, 1)], gap=10)
        elif name == "FormControl":
            children([Call("TextContent", (get(0), "sm")), arg(call, 1),
                      Call("TextContent", (get(2), "xs")) if get(2) else None], gap=4)
        elif name in ("Input", "Select", "CheckBox", "Checkbox", "Switch"):
            self._field(slot, call, form, get)
        elif name == "Button":
            if slot.widget is None:
                slot.widget = tk.Button(slot, font=(FONT, -16, "bold"), bd=0, relief="flat",
                                        pady=9, padx=8, cursor="hand2", highlightthickness=0)
                slot.widget.pack(fill="x")
                slot.widget.configure(command=lambda: self._act(*slot.action))
                slot.widget.bind("<Return>", lambda _e: slot.widget.invoke())
            action = arg(call, 1, Call("@ToAssistant", (text(get(0)),)))
            slot.action = (action, form, get(3))
            slot.submit_for = form if get(3) in (None, "submit") else None
            primary = get(2, "primary") == "primary"
            fg = "white" if primary else ACCENT
            slot.widget.configure(text=text(get(0))[:110], bg=ACCENT if primary else "#e4efeb",
                                  activeforeground=fg, activebackground="#11513f" if primary else "#d2e7e1",
                                  fg=fg,
                                  state="normal" if self._resolve(action) is not None else "disabled")
        elif name == "Tabs":
            self._tabs(slot, array(get(0)), form, depth)
        elif name == "Table":
            self._table(slot, array(get(0)))
        elif name in ("BarChart", "LineChart", "AreaChart"):
            from .charts import Chart
            if slot.widget is None:
                slot.widget = Chart(slot)
                slot.widget.pack(fill="x")
            series = [Call(s.name, tuple(self._resolve(v) for v in s.args))
                      if isinstance(s, Call) else s for s in array(get(1))]
            slot.widget.update_data(name, array(get(0)), series)
        elif name in self.components:
            if slot.widget is None:
                slot.widget = self.components[name](slot)
                slot.widget.pack(fill="x")
            slot.widget.update_data(*(self._resolve(v) for v in call.args))
        else:
            self._warn("Unsupported component: " + name)
            slot.label("Unsupported component  /  " + name, 14, color="#a34828")

    def _field(self, slot, call, form, get):
        name = text(get(0))
        toggle = call.name not in ("Input", "Select")
        binding = binding_for(call)
        slot.binding = binding.name if isinstance(binding, Ref) and binding.name.startswith("$") else None
        value = self._resolve(binding)
        slot.field = (name, call.name.lower(), get(3))
        self.fields.setdefault(form, {})[name] = slot
        if slot.var is None:
            slot.var = tk.BooleanVar(slot) if toggle else tk.StringVar(slot)
            if toggle:
                slot.widget = tk.Checkbutton(slot, variable=slot.var, bg=slot["bg"],
                                             fg=INK, font=(FONT, -15), anchor="w")
            elif call.name == "Select":
                slot.widget = ttk.Combobox(slot, state="readonly", textvariable=slot.var,
                                           font=(FONT, -16), width=6)
                slot.widget.bind("<<ComboboxSelected>>", lambda _e: self._edit(slot))
            else:
                slot.widget = tk.Entry(slot, textvariable=slot.var, font=(FONT, -16), fg=INK,
                                       bg="#f8fbfa", relief="flat", bd=5, width=8,
                                       highlightthickness=1, highlightbackground="#c5d6d0",
                                       highlightcolor=ACCENT, insertbackground=ACCENT)
                slot.widget.bind("<Return>", lambda _e: self._submit(form))
            slot.widget.pack(fill="x", ipady=3)
            if call.name != "Select":
                slot.trace = slot.var.trace_add("write", lambda *_: self._edit(slot))
        if call.name == "Select":
            choices = {}
            for item in array(get(1)):
                if isinstance(item, Call):
                    key, label = (self._resolve(arg(item, k)) for k in (0, 1))
                    if label is None:
                        label = key
                elif isinstance(item, dict):
                    key = item.get("value")
                    label = item.get("label", key)
                else:
                    key = label = item
                choices[text(label)] = key if key is not None else label
            slot.choices = choices
            slot.widget.configure(values=tuple(choices))
            target = next((k for k, v in choices.items() if v == value), text(get(2)))
        elif toggle:
            slot.widget.configure(text=text(get(1, name)))
            target = bool(value)
        else:
            slot.widget.configure(show="*" if get(2) == "password" else "")
            target = text(value)
        if (slot.binding or slot.cache is None) and slot.var.get() != target:
            slot.var.set(target)
        slot.cache = True

    @staticmethod
    def _value(slot):
        value = slot.var.get()
        return slot.choices.get(value) if hasattr(slot, "choices") else value

    def _edit(self, slot):
        if self._working:
            return
        self.notice = ""
        if slot.binding:
            self.runtime.set(slot.binding, self._value(slot))
        if self._idle is None:
            self._idle = self.after_idle(self.render)

    def _submit(self, form):
        if form is None:
            return
        for slot in self.walk():
            if slot.kind == "Button" and getattr(slot, "submit_for", None) == form:
                slot.widget.invoke()
                return

    def _act(self, action, form, kind):
        fields = {}
        self.notice = ""
        for name, slot in self.fields.get(form, {}).items():
            value = self._value(slot)
            if form is not None and kind in ("submit", None):
                error = validate(value, slot.field[2])
                if error:
                    self.notice = f"{name}: {error}"
                    slot.widget.focus_set()
                    self.render()
                    return
            fields[name] = {"componentType": slot.field[1], "value": value}
        bindings = {name: s.binding for name, s in self.fields.get(form, {}).items() if s.binding}
        self.runtime.dispatch(action, fields, form, bindings=bindings)
        self.render()

    def walk(self, parent=None):
        for slot in (parent or self).slots.values():
            yield slot
            yield from self.walk(slot)
            for page in getattr(slot, "pages", ()):
                yield from self.walk(page)

    def _tabs(self, slot, items, form, depth):
        tabs = [s for s in items if isinstance(s, Call) and s.name == "TabItem"]
        labels = [text(self._resolve(arg(s, 1))) for s in tabs]
        if slot.widget is None:
            slot.widget = ttk.Notebook(slot)
            slot.widget.pack(fill="both", expand=True)
            slot.pages = []
        while len(slot.pages) > len(tabs):
            slot.pages.pop().destroy()
        while len(slot.pages) < len(tabs):
            page = Slot(slot.widget, "TabItem")
            slot.pages.append(page)
            slot.widget.add(page)
        for page, title, item in zip(slot.pages, labels, tabs):
            slot.widget.tab(page, text="  " + title + "  ")
            self._children(page, arg(item, 2), form, depth)

    def _table(self, slot, items):
        cols = [s for s in items if isinstance(s, Call) and s.name == "Col"][:10]
        headers = [text(self._resolve(arg(s, 0))) for s in cols]
        data = [array(self._resolve(arg(s, 1))) for s in cols]
        if slot.cache == (headers, data):
            return
        slot.cache = (headers, data)
        if slot.widget:
            slot.widget.destroy()
        count = max(map(len, data), default=0)
        grid = slot.widget = ttk.Treeview(slot, show="headings", columns=list(range(len(cols))),
                                         height=min(7, count), selectmode="browse")
        for i, header in enumerate(headers):
            grid.heading(i, text=header, anchor="w")
            grid.column(i, anchor="w", width=70, minwidth=35)
        for i in range(count):
            grid.insert("", "end", values=[text(c[i]) if i < len(c) else "" for c in data])
        grid.pack(fill="x")
