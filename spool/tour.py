"""An optional replay through real Tk controls. No screen or desktop access."""
import time
import tkinter as tk

from .studio import FONT, MONO, sample

# Start time, chapter, visible caption, voice script.
SCENES = (
    (0, "SPOOL", "An OpenUI answer you can use before the last token arrives.",
     "Would you wait for the last token to start filling out a form?"),
    (5, "STREAMING", "A sample answer replayed as small OpenUI Lang chunks.",
     "Spool brings Open U I to Python's native Tk widgets. Here is a replay of a local example."),
    (12, "INPUT", "Type while the rest of the form is still arriving.",
     "The passenger field is live. The tour types Mira while the stream is still running."),
    (18, "IDENTITY", "Later definitions fill empty slots. The original input stays mounted.",
     "The price and buttons appear. The entry, its text, and its cursor all survive."),
    (24, "STATE", "Choose First class. A bound variable recalculates the price.",
     "Choosing first class updates a bound variable. The expression now gives ninety eight francs."),
    (31, "ACTIONS", "Request seat emits structured data to the local host.",
     "Request seat emits a structured event. The host decides what to send. This demo stays offline."),
    (38, "VALIDATION", "Reset. Try again with an empty name. The request is blocked.",
     "Reset the form, then try again. Local validation blocks the incomplete request."),
    (44, "DATA", "The same renderer builds a chart and a native table.",
     "A second answer builds a dispatch dashboard. Select a row and watch the chart."),
    (50, "REACTIVITY", "Switch to Delayed. The table keeps its selection.",
     "A state change swaps the chart. The native table still has the same row selected."),
    (56, "LISTS", "Filter the list. Each button keeps the identity of its own row.",
     "In lost and found, filter by priority. Each generated button remembers its own item."),
    (63, "CONTEXT", "One action updates the count and passes item A84 to the host.",
     "Review increments the count and passes the right item to the host, in order."),
    (69, "RECOVERY", "One broken statement. The next valid control still works.",
     "Even with a broken statement, the next valid control still works. Errors stay visible."),
    (76, "TRY IT", "python -m spool --tour      /      python -m spool --stdin",
     "Clone the project and run the tour. Or pipe in your own stream. Python and Tk are all you need."),
)
DURATION = 85
BROKEN = '''root = Stack([heading, bad, meter, button])
heading = CardHeader("Recovery test", "A local example with a deliberate syntax error")
bad = TextContent(])
$count = 0
meter = TextContent("Successful clicks    /    " + $count, "lg")
button = Button("Try the next control", @Set($count, $count + 1))
'''


class Tour:
    def __init__(self, studio):
        self.studio = studio
        self.root = studio.master
        self.rail = sample("Alpine pass")
        self.done = set()
        self.scene = -1
        self.panel = panel = tk.Frame(self.root, bg="#071715", padx=24, pady=12)
        panel.pack(side="bottom", fill="x", before=studio)
        self.tag = tk.Label(panel, fg="#112321", bg="#f8b780", font=(MONO, -16, "bold"),
                            padx=12, pady=4)
        self.tag.pack(side="left")
        self.caption = tk.Label(panel, fg="white", bg=panel["bg"], font=(FONT, -20, "bold"),
                                justify="left", anchor="w", padx=18, wraplength=1050)
        self.caption.pack(side="left", fill="x", expand=True)
        self.root.bind("<Escape>", lambda _: self.end())
        self.active = True
        self.load("Alpine pass")

    def load(self, name, source=None):
        self.studio.sample.set(name)
        self.studio.load(source if source is not None else sample(name))

    def find(self, kind, title=""):
        return next(s.widget for s in self.studio.ui.walk()
                    if s.kind == kind and (not title or s.widget["text"].startswith(title)))

    def press(self, name):
        btn = self.find("Button", name)
        btn.focus_set()
        btn.invoke()

    def tick(self, t):
        s = self.studio
        if not self.active:
            return
        for i, (at, tag, line, _) in enumerate(SCENES):
            if i > self.scene and t >= at:
                self.scene = i
                self.tag.configure(text=f"{i+1:02d}   {tag}")
                self.caption.configure(text=line)

        def once(at):
            if at > t or at in self.done:
                return False
            self.done.add(at)
            return True

        if once(5.2):
            s.start(self.rail)
        if 5.2 <= t and 22 not in self.done:
            count = min(len(self.rail), int((t-5.2)*67))
            if s.position < count:
                s._append(self.rail[s.position:count])
        for i, letter in enumerate("Mira"):
            if once(13.2+i*0.48):
                entry = self.find("Input")
                entry.focus_set()
                entry.insert("end", letter)
        if once(22):
            s.finish()
        if once(25):
            pick = self.find("Select")
            pick.focus_set()
            pick.current(1)
            pick.event_generate("<<ComboboxSelected>>")
        if once(31.5):
            self.press("Request seat")
        if once(38.3):
            self.press("Reset")
        if once(40.2):
            self.press("Request seat")
        if once(44):
            self.load("Dispatch")
        if once(46):
            table = self.find("Table")
            table.selection_set(table.get_children()[1])
        if once(50.6):
            self.press("Delayed")
        if once(56):
            self.load("Lost & found")
        if once(58):
            self.press("Priority")
        if once(63.4):
            self.press("Review")
        if once(69):
            self.load("Recovery", BROKEN)
        if once(71.5):
            self.press("Try the next")
        if once(73):
            self.press("Try the next")
        if once(76):
            self.load("Alpine pass")

    def play(self):
        started = time.monotonic()

        def advance():
            t = time.monotonic() - started
            if not self.active or t >= DURATION:
                self.end()
                return
            try:
                self.tick(t)
            except (tk.TclError, StopIteration):
                self.end()
                return
            self.root.after(55, advance)
        advance()

    def end(self):
        if self.active:
            self.active = False
            self.panel.destroy()
            self.root.unbind("<Escape>")
