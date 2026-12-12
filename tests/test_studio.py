"""End-to-end exercises using the same editor and Tk widgets as python -m spool."""
import io
import time
import tkinter as tk
import unittest

from spool import Ref, Runtime
from spool.studio import Studio, sample, SAMPLES


class NativeStudio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.window = tk.Tk()
        except tk.TclError as error:
            raise unittest.SkipTest(f"Tk needs a display: {error}") from error
        cls.window.withdraw()
        cls.addClassCleanup(cls.window.destroy)

    def setUp(self):
        self.errors = []
        self.window.report_callback_exception = lambda *e: self.errors.append(str(e[1]))
        self.app = Studio(self.window)
        self.view = self.app.ui

    def tearDown(self):
        self.app.destroy()
        self.window.update()
        self.assertEqual(self.errors, [])

    def widgets(self, kind):
        return [s.widget for s in self.view.walk() if s.kind == kind]

    def click(self, caption):
        next(b for b in self.widgets("Button") if b["text"].startswith(caption)).invoke()
        self.window.update()

    def test_one_character_at_a_time(self):
        for name in SAMPLES:
            source = sample(name)
            self.app.start(source)
            for char in source:
                self.view.feed(char)
            self.view.finish()
            self.assertFalse(self.view.diagnostics, name)
            self.assertFalse(self.view.runtime.errors, name)
            self.assertFalse(self.view.runtime.events, name)
            self.assertGreater(len(self.widgets("Button")), 1)

    def test_live_draft_cannot_run_actions(self):
        self.view.feed('root = Stack([t, a])\nt = Text("Sea')
        self.assertEqual(self.widgets("TextContent")[0]["text"], "Sea")
        self.assertNotIn("t", self.view.runtime.stream.definitions)
        self.view.feed('t")\na = Button("Pay", @ToAssistant("Request"')
        self.assertFalse(self.widgets("Button"))
        self.view.feed("))\n")
        self.assertFalse(self.view.runtime.events)
        self.click("Pay")
        self.assertEqual(self.view.runtime.events[0]["humanFriendlyMessage"], "Request")

    def test_compact_library_form_and_cycle(self):
        self.app.load('''$memo = "ready"
root = Card("Hello", [c, f])
c = Stack([root])
f = Form("tag", [Input("label", "", $memo), Button("Confirm")])''')
        self.assertIn("Cyclic", self.view.diagnostics[0])
        self.assertEqual(len(self.widgets("Card")), 1)
        self.click("Confirm")
        self.assertEqual(self.view.runtime.events[-1]["formState"]["tag"]["label"]["value"], "ready")

    def test_preserve_focus_target_across_future_fields(self):
        src = sample("Alpine pass")
        self.app.start(src)
        self.app._append(src[:src.index("cabin =")])
        field = self.widgets("Input")[0]
        field.insert(0, "Mira")
        field.icursor(2)
        self.app.finish()
        self.assertIs(field, self.widgets("Input")[0])
        self.assertEqual(field.index("insert"), 2)
        pick = self.widgets("Select")[0]
        pick.current(1)
        pick.event_generate("<<ComboboxSelected>>")
        self.click("Request seat")
        self.assertEqual(self.view.runtime.events[-1]["params"]["context"],
                         {"passenger": "Mira", "seat": "First class", "chf": 98})
        self.click("Reset")
        self.assertEqual(field.get(), "")
        self.assertIn("STATE", self.app.channel["text"])
        self.click("Request seat")
        self.assertIn("VALIDATION", self.app.channel["text"])
        self.assertEqual(len(self.view.runtime.events), 1)

    def test_change_chart_preserves_table_selection(self):
        self.app.load(sample("Dispatch"))
        grid = self.widgets("Table")[0]
        first = grid.get_children()[0]
        grid.selection_set(first)
        self.assertTrue(self.widgets("BarChart"))
        self.click("Delayed")
        self.assertTrue(self.widgets("LineChart"))
        self.assertIs(self.widgets("Table")[0], grid)
        self.assertEqual(grid.selection(), (first,))

    def test_filtered_rows_keep_action_context(self):
        self.app.load(sample("Lost & found"))
        self.click("Priority")
        self.assertEqual(len(self.widgets("Button")), 4)
        self.click("Review")
        self.assertEqual(self.view.runtime.state["$visits"], 1)
        self.assertEqual(self.view.runtime.events[-1]["params"]["context"], {"id": "A84"})

    def test_hide_masked_state_and_events(self):
        self.app.load('''$secret = ""
root = Stack([Input("key", "", "password", null, $secret), Button("Read", @ToAssistant($secret))])''')
        self.widgets("Input")[0].insert(0, "test-string")
        self.click("Read")
        self.assertNotIn("test-string", self.app.log["text"])
        self.assertIn("PRIVATE", self.app.channel["text"])

    def test_edited_source_survives_step_replay(self):
        self.app.load('root = TextContent("first")')
        self.app.code.delete("1.0", "end")
        self.app.code.insert("1.0", 'root = TextContent("second")\nunused = "here"')
        self.window.update()
        self.assertTrue(self.app.dirty)
        self.app.step()
        self.app.replay()
        self.app.finish()
        self.assertEqual(self.widgets("TextContent")[0]["text"], "second")
        self.assertFalse(self.app.dirty)

    def test_stdin_multibyte_splits(self):
        class Chunks(io.BytesIO):
            def read1(self, _n):
                return super().read1(1)
        self.app.pipe(Chunks('root = TextContent("雪")'.encode()))
        self.app.replay()
        limit = time.monotonic()+3
        while self.app.reading and time.monotonic() < limit:
            self.window.update()
            time.sleep(.005)
        self.assertFalse(self.app.reading)
        self.assertEqual(self.widgets("TextContent")[0]["text"], "雪")

    def test_schema_checks_slot_and_text_recovery(self):
        from spool import LibrarySpec
        self.view.library = LibrarySpec({"root": "Stack", "schema": {"$defs": {
            "Stack": {"type": "object", "properties": {"children": {"type": "array",
                      "items": {"$ref": "#/$defs/Text"}}}, "required": ["children"]},
            "Text": {"type": "object", "properties": {"text": {"type": "string"}},
                     "required": ["text"]}
        }}})
        self.view.feed('root = Stack([a])\na = Text("Dar')
        self.assertEqual(self.widgets("Text")[0]["text"], "Dar")
        self.view.feed("jeeling")
        self.view.finish()
        self.assertEqual(self.widgets("Text")[0]["text"], "Darjeeling")
        self.assertNotIn("a", self.view.runtime.stream.definitions)
        self.assertTrue(self.view.runtime.stream.incomplete)
        self.assertFalse(self.view.view.errors)

    def test_tour(self):
        from spool.tour import Tour
        tour = Tour(self.app)
        for t in (0, 5.2, 12, 13.2, 17, 22, 25.4, 31.9):
            tour.tick(t)
            self.window.update()
        self.assertEqual(self.view.runtime.events[-1]["params"]["context"]["chf"], 98)
        tour.tick(41)
        self.assertTrue(self.view.notice)
        for t in (45, 47, 51, 56, 59, 64):
            tour.tick(t)
            self.window.update()
        self.assertEqual(self.view.runtime.events[-1]["params"]["context"]["id"], "A84")
        tour.tick(75)
        self.assertEqual(self.view.runtime.state["$count"], 2)
        self.assertTrue(self.view.runtime.errors)
        tour.tick(80)
        self.assertFalse(self.view.runtime.errors)
        tour.end()

    def test_projection(self):
        rt = Runtime()
        rt.feed('matrix = [[1, 2], [3], [], {"0": "x"}]\nfirst = matrix.0\n')
        self.assertEqual(rt.resolve(Ref("first")), [1, 3, None, "x"])
