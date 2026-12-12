"""Native Tk boundary checks. All input is synthetic and the root stays hidden."""

import tkinter as tk
import unittest
from tkinter import ttk

from spool.renderer import MAX_CHILDREN, MAX_DEPTH, MAX_NODES, Renderer


class HiddenTkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.app = tk.Tk()
        except tk.TclError as error:
            raise unittest.SkipTest(f"Tk needs a display: {error}") from error
        cls.app.withdraw()
        cls.addClassCleanup(cls.app.destroy)

    def setUp(self):
        self.failures = []
        self.app.report_callback_exception = lambda *args: self.failures.append(str(args[1]))
        self.view = Renderer(self.app)
        self.view.pack()

    def tearDown(self):
        if self.view.winfo_exists():
            self.view.destroy()
        self.app.update_idletasks()
        self.assertFalse(self.app.winfo_viewable())
        self.assertEqual(self.failures, [])

    def load(self, program):
        self.view.feed(program)
        self.view.finish()
        self.app.update_idletasks()
        self.assertEqual(self.view.runtime.stream.errors, [])
        return self.view.runtime

    def slots(self, kind):
        return [s for s in self.view.walk() if s.kind == kind]

    def test_late_sibling_does_not_erase_typing_or_cursor(self):
        self.view.feed('root = Stack([heading, note])\nnote = Input("memo")\n')
        entry = self.view.fields[None]["memo"].widget
        entry.insert(0, "AB雪D")
        entry.icursor(2)
        self.view.feed('heading = TextContent("Draft")\n')
        self.view.finish()
        self.assertIs(entry, self.view.fields[None]["memo"].widget)
        self.assertEqual(entry.get(), "AB雪D")
        self.assertEqual(entry.index(tk.INSERT), 2)

    def test_action_in_unfinished_statement_never_runs(self):
        self.view.feed('root = Stack([save])\n')
        self.view.feed('save = Button("Commit", @Set($amount, 12')
        self.assertEqual(self.slots("Button"), [])
        self.assertEqual(self.view.runtime.events, [])
        self.view.feed('))\n')
        self.view.finish()
        self.assertIsNone(self.view.runtime.state.get("$amount"))
        self.slots("Button")[0].widget.invoke()
        self.assertEqual(self.view.runtime.state["$amount"], 12)

    def test_named_forms_with_the_same_field_stay_separate(self):
        rt = self.load("""root = Stack([a, b])
a = Form("first", Button("Log", @ToAssistant("A")), [Input("memo")])
b = Form("second", Button("Log", @ToAssistant("B")), [Input("memo")])""")
        self.view.fields["first"]["memo"].widget.insert(0, "alpha")
        self.view.fields["second"]["memo"].widget.insert(0, "beta")
        self.view._submit("second")
        event, = rt.events
        self.assertEqual(event["formName"], "second")
        self.assertEqual(event["formState"], {"second": {"memo": {"componentType": "input", "value": "beta"}}})

    def test_validation_prevents_the_submit_then_recovers(self):
        rt = self.load("""root = Form("check", save, [Input("count", "", "text", {required:true,min:2})])
save = Button("Save", @ToAssistant("OK"), "primary", "submit")""")
        self.view._submit("check")
        self.assertTrue(self.view.notice)
        self.assertFalse(rt.events)
        entry = self.view.fields["check"]["count"].widget
        entry.insert(0, "1")
        self.view._submit("check")
        self.assertFalse(rt.events)
        entry.insert(tk.END, "0")
        self.view._submit("check")
        self.assertEqual(rt.events[-1]["humanFriendlyMessage"], "OK")
        self.assertFalse(self.view.notice)

    def test_reused_slot_does_not_copy_old_values_into_new_fields(self):
        rt = self.load("""$draft = true
root = Stack([field, Button("Share", @ToAssistant("done"))])
field = $draft ? Input("draftCode", "", "password") : Input("label")""")
        self.view.fields[None]["draftCode"].widget.insert(0, "synthetic draft")
        rt.set("$draft", False)
        self.view.render()
        self.assertEqual(self.view.fields[None]["label"].widget.get(), "")
        self.slots("Button")[0].widget.invoke()
        self.assertEqual(rt.events[-1]["formState"]["label"]["value"], "")

    def test_scope_change_does_not_leak_unbound_field(self):
        rt = self.load("""$a = true
root = Form($a ? "one" : "two", Button("Save", @ToAssistant("Go")), [Input("note")])""")
        self.view.fields["one"]["note"].widget.insert(0, "temporary")
        rt.set("$a", False)
        self.view.render()
        self.assertEqual(self.view.fields["two"]["note"].widget.get(), "")

    def test_tabbed_forms_support_keyboard_submission(self):
        rt = self.load("""root = Tabs([TabItem("plan","Plan",[booking])])
booking = Form("booking", Button("Reserve", @ToAssistant("Booked")), [Input("note")])""")
        self.assertIsInstance(self.slots("Tabs")[0].widget, ttk.Notebook)
        self.assertIn("booking", self.view.fields)
        self.view._submit("booking")
        self.assertEqual([e["humanFriendlyMessage"] for e in rt.events], ["Booked"])

    def test_form_event_reads_binding_after_set(self):
        rt = self.load("""$memo = "before"
root = Form("edit", save, [Input("note", "", "text", null, $memo)])
save = Button("Update", Action([@Set($memo, "after"), @ToAssistant("Done")]))""")
        self.view._submit("edit")
        self.assertEqual(rt.state["$memo"], "after")
        self.assertEqual(rt.events[-1]["formState"]["edit"]["note"]["value"], "after")

    def test_no_action_prop_uses_button_label(self):
        rt = self.load('root = Button("Explain the total")')
        self.slots("Button")[0].widget.invoke()
        self.assertEqual([e["humanFriendlyMessage"] for e in rt.events], ["Explain the total"])

    def test_select_distinguishes_label_and_stored_key(self):
        rt = self.load("""$days = "7"
root = Select("days", [SelectItem("7","7 days"),SelectItem("30","30 days")], null, null, $days)""")
        pick = self.view.fields[None]["days"].widget
        self.assertEqual(pick.get(), "7 days")
        pick.current(1)
        pick.event_generate("<<ComboboxSelected>>")
        self.app.update()
        self.assertEqual(rt.state["$days"], "30")

    def test_button_does_not_accumulate_tcl_callbacks_on_redraw(self):
        rt = self.load('$v = 1\nroot = Button("Save " + $v, @ToAssistant("Item " + $v))')
        commands = set()
        for i in range(24):
            rt.set("$v", i)
            self.view.render()
            commands.add(str(self.slots("Button")[0].widget.cget("command")))
        alive = [cmd for cmd in commands if self.app.tk.call("info", "commands", cmd)]
        self.assertEqual(len(alive), 1)
        self.slots("Button")[0].widget.invoke()
        self.assertEqual(rt.events[-1]["humanFriendlyMessage"], "Item 23")

    def test_removed_entry_releases_write_trace(self):
        rt = self.load('$on = true\nroot = Stack([$on ? Input("draft") : null])')
        variable = str(self.view.fields[None]["draft"].var)
        rt.set("$on", False)
        self.view.render()
        self.assertFalse(self.app.tk.call("trace", "info", "variable", variable))

    def test_destroy_cancels_queued_redraw(self):
        self.load('root = Input("name")')
        self.view.fields[None]["name"].widget.insert(0, "a")
        timer = self.view._idle
        self.view.destroy()
        pending = self.app.tk.call("after", "info")
        if timer is not None and timer in pending:
            self.app.tk.call("after", "cancel", timer)
            self.fail("An idle callback survived its renderer")

    def test_ragged_table_keeps_columns_aligned(self):
        self.load('root = Table([Col("Name", ["x","y"]), Col("Code", ["a {b}"])])')
        table = self.slots("Table")[0].widget
        self.assertIsInstance(table, ttk.Treeview)
        first, second = table.get_children()
        self.assertEqual(table.set(first, 1), "a {b}")
        self.assertEqual(table.set(second, 0), "y")
        self.assertEqual(table.set(second, 1), "")

    def test_boolean_and_zero_children_are_visible(self):
        self.load('root = Stack([false, true, 0, null])')
        labels = [s.widget.cget("text") for s in self.slots("TextContent")]
        self.assertEqual(labels, ["false", "true", "0"])

    def test_cycle_is_bounded(self):
        self.load('root = Stack([a])\na = Card([b])\nb = Stack([a])')
        self.assertLessEqual(len(list(self.view.walk())), MAX_DEPTH)
        self.assertTrue(self.view.diagnostics)

    def test_wide_graph_respects_budget_and_recovers_on_reset(self):
        names = ", ".join("group" for _ in range(MAX_CHILDREN + 3))
        self.load(f'root = Stack([{names}])\ngroup = Card([1,2,3,4,5,6])')
        self.assertLessEqual(len(list(self.view.walk())), MAX_NODES)
        self.assertTrue(self.view.diagnostics)
        self.view.reset()
        self.load('root = TextContent("A clean program")')
        self.assertEqual(len(self.slots("TextContent")), 1)
        self.assertEqual(self.view.diagnostics, [])

    def test_unknown_component_preserves_healthy_sibling(self):
        self.load('root = Stack([FutureThing(), TextContent("Still here")])')
        self.assertTrue(self.view.diagnostics)
        self.assertEqual(self.slots("TextContent")[0].widget.cget("text"), "Still here")
