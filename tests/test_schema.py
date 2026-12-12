"""A small independent library exercises the optional schema pass without Tk."""

import unittest

from spool.lang import Call, Ref
from spool.runtime import Extension, Runtime
from spool.schema import LibrarySpec


def link(key):
    return {"$ref": "#/$defs/" + key}


def record(*required, **fields):
    return {"type": "object", "properties": fields, "required": list(required)}


def library():
    string = {"type": "string"}
    count = {"type": "integer"}
    contents = {"type": "array", "items": {"anyOf": [link("Label"), link("Board")]}}
    defs = {
        "Board": record("tiles", tiles=contents, flow={"type": "string", "enum": ["x", "y"]}),
        "Label": record("title", title=string, count=count, tone=string),
        "Knob": record("name", name=string, pressed=link("ActionExpression"), binding=string),
        "Gauge": record("low", "high", low={"type": "number", "default": 3},
                        high={"type": "number", "default": 9}, mute={"type": "boolean", "default": False}),
        "Tile": record("body", body=link("Label"), details=link("Info")),
        "Info": {
            **record("tag", tag={"const": "v2"}, units={"type": "array", "items": count},
                     text={"type": ["string", "number"]}),
            "additionalProperties": False,
        },
        "ActionExpression": {"type": "object"},
    }
    names = ("Board", "Label", "Knob", "Gauge", "Tile")
    return {"root": "Board", "schema": {
        "$defs": defs,
        "properties": {name: link(name) for name in names},
        "actions": {"Record": {"params": record("code", code=string)}},
        "functions": {"Twice": {"params": record("n", n=count), "returns": count}},
    }}


def read(text, *, final=True, **kwargs):
    rt = Runtime(root_component="Board", **kwargs)
    rt.feed(text)
    if final:
        rt.finish()
    return rt


def codes(view):
    return [error["code"] for error in view.errors]


def tiles(view, board=None):
    return view.resolve((board or view.root).args[0])


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.spec = LibrarySpec(library())

    def test_identity_and_no_effects(self):
        rt = read('''$key = "A"
root = Board([go])
go = Knob("Save " + $key, Action([@Set($key, "B"), @ToAssistant($key)]), $key)''')
        original = rt.stream.definitions
        view = self.spec.validate(rt)
        self.assertEqual(view.errors, [])
        self.assertIs(view.root, original["root"])
        self.assertIs(view.root.args[0][0], original["root"].args[0][0])
        control, = tiles(view)
        self.assertIs(control, original["go"])
        self.assertIs(control.args[2], original["go"].args[2])
        self.assertEqual(view.resolve(control.args[0]), "Save A")
        self.assertEqual(rt.events, [])
        rt.dispatch(control.args[1])
        self.assertEqual(rt.events[-1]["humanFriendlyMessage"], "B")
        self.assertEqual(view.resolve(control.args[0]), "Save B")

    def test_optional_recovery_keeps_positions_and_control_binding(self):
        rt = read('''$name = "Eli"
root = Board([knob])
knob = Knob("Name", 4, $name, false)''')
        view = self.spec.validate(rt)
        original = rt.stream.definitions["knob"]
        knob, = tiles(view)
        self.assertEqual(knob.args, ("Name", None, Ref("$name")))
        self.assertIs(knob.args[2], original.args[2])
        self.assertIs(knob, view.definitions["knob"])
        self.assertEqual(original.args, ("Name", 4, Ref("$name"), False))
        self.assertCountEqual(codes(view), ["type-mismatch", "excess-args"])
        self.assertEqual(rt.errors, [])

    def test_bad_components_and_explicit_null(self):
        view = self.spec.validate(read('''root = Board([Label("one"), Chart(123), broken, null, missing, Label("two")])
broken = Label()'''))
        self.assertEqual(tiles(view), [Call("Label", ("one",)), None, Call("Label", ("two",))])
        self.assertEqual(view.unresolved, {"missing"})
        self.assertEqual(view.orphans, set())
        self.assertEqual(codes(view), ["unknown-component", "missing-required"])
        error = view.errors[1]
        self.assertEqual([error[k] for k in ("source", "statementId", "component", "path")],
                         ["parser", "broken", "Label", "/title"])
        self.assertIn("title*", error["hint"])

    def test_component_slot_accepts_other_exported_components(self):
        view = self.spec.validate(read('root = Tile(Gauge(1, 4, true))'))
        self.assertEqual(view.root.args[0].name, "Gauge")
        self.assertFalse(view.errors)

    def test_wrong_slot_and_nested_bad_literals(self):
        view = self.spec.validate(read('''root = Board(["oops", {name: "X"}, [Label("x")], false, 2, good, bad])
good = Label("A", true, "dim")
bad = Tile(12)'''))
        self.assertEqual(tiles(view), [Call("Label", ("A", None, "dim"))])
        self.assertEqual(codes(view), ["type-mismatch"] * 7)
        self.assertEqual(view.errors[0]["path"], "/tiles/0")
        self.assertEqual(view.errors[-1]["statementId"], "bad")

    def test_defaults_and_required_null(self):
        view = self.spec.validate(read('root = Board([Gauge(), Gauge(false, null), Gauge(1.5, 3, null), Label(null)])'))
        self.assertEqual([node.args for node in tiles(view)], [(3, 9, False), (3, 9, False), (1.5, 3, False)])
        self.assertCountEqual(codes(view), ["missing-required"] * 2 + ["type-mismatch", "null-required", "null-required"])

    def test_nested_data_definition_and_additional_keys(self):
        view = self.spec.validate(read('root = Tile(Label("A"), {tag:"v2", units:[0, false, 2.2, null, 3], text:2, debug:true})'))
        self.assertEqual(view.root.args[1], {"tag": "v2", "units": [0, None, 3], "text": 2})
        self.assertEqual([e["path"] for e in view.errors], ["/details/units/1", "/details/units/2", "/details/debug"])
        view = self.spec.validate(read('root = Tile(Label("A"), {tag:"v1"})'))
        self.assertIsNone(view.root.args[1])
        self.assertEqual(view.errors[0]["path"], "/details/tag")

    def test_conditional_and_shared_references(self):
        rt = read('''$second = false
root = $second ? later : start
start = Board([unit, unit])
later = Label("other")
unit = Label("unit", false)''')
        view = self.spec.validate(rt)
        self.assertEqual(len(tiles(view)), 2)
        self.assertEqual(codes(view), ["type-mismatch"])
        self.assertEqual(view.orphans, set())
        rt.set("$second", True)
        self.assertEqual(self.spec.validate(rt).root, Call("Label", ("other",)))

    def test_cut_cycle_at_current_branch(self):
        view = self.spec.validate(read('''root = Board([a, b])
a = Board([Label("A"), b])
b = Board([Label("B"), a])'''))
        first, second = tiles(view)
        for board, title in ((first, "A"), (second, "B")):
            label, nested = tiles(view, board)
            self.assertEqual(label.args, (title,))
            self.assertEqual(len(tiles(view, nested)), 1)
        self.assertEqual(view.unresolved, {"a", "b"})
        self.assertFalse(view.errors)

    def test_metadata_keeps_tool_inputs_and_excludes_lexical_names(self):
        rt = read('''root = Board(@Each(rows, "row", Label(row.name)))
rows = [{name:"A"}, {name:"B"}]
row = Label("unused")
unused = 1
lookup = Query("numbers", {x:limit}, [])
limit = 3''')
        before = list(rt.events)
        view = self.spec.validate(rt)
        self.assertEqual(view.unresolved, set())
        self.assertEqual(view.orphans, {"row", "unused"})
        self.assertEqual([view.resolve(item.args[0]) for item in tiles(view)], ["A", "B"])
        self.assertEqual(rt.events, before)

    def test_reserved_tools_and_unknown_function(self):
        view = self.spec.validate(read('''root = Board([Query("x", {}, []), Label(Mutation("x", {}) == null ? "ok" : "bad"), z])
z = Label(@Unlisted() == null ? "empty" : "bad")'''))
        self.assertEqual([view.resolve(item.args[0]) for item in tiles(view)], ["ok", "empty"])
        self.assertEqual(codes(view), ["inline-reserved", "unknown-function"])

    def test_registered_functions_and_actions_stay_deferred(self):
        calls = []
        def twice(n):
            calls.append(n)
            return n * 2

        rt = read('''root = Board([Label("A", @Twice(2, 3)), Knob("Go", @Record("Hello"))])''',
                  extensions={"Twice": Extension({"n": int}, twice, int),
                              "Record": Extension({"code": str})})
        view = self.spec.validate(rt)
        self.assertEqual(calls, [])
        self.assertEqual(rt.events, [])
        self.assertEqual(codes(view), ["excess-args"])
        label, button = tiles(view)
        self.assertEqual(view.resolve(label.args[1]), 4)
        self.assertEqual(calls, [2])
        rt.dispatch(button.args[1])
        self.assertEqual(rt.events[0]["params"], {"code": "Hello"})

    def test_invalid_literal_function_arguments(self):
        view = self.spec.validate(read('root = Board([Label("A", @Twice(false)), Label("B", @Twice())])'))
        self.assertEqual(codes(view), ["type-mismatch", "missing-required"])
        self.assertEqual([node.args[1] for node in tiles(view)], [None, None])

    def test_bare_component_in_array_field(self):
        view = self.spec.validate(read('root = Board([Board(Label("A")), Label("B")])'))
        self.assertEqual(tiles(view), [Call("Label", ("B",))])
        self.assertEqual(codes(view), ["type-mismatch"])

    def test_named_data_is_filtered_only_in_the_typed_slot(self):
        rt = read('root = Board(rows)\nrows = [Label("ok"), 12, null]')
        view = self.spec.validate(rt)
        self.assertEqual(tiles(view), [Call("Label", ("ok",)), None])
        self.assertEqual(view.resolve(Ref("rows")), [Call("Label", ("ok",)), 12, None])
        self.assertEqual(codes(view), ["type-mismatch"])

    def test_actions_require_a_compatible_slot(self):
        data = library()
        params = data["schema"]["actions"]["Record"]["params"]
        params["properties"]["count"] = {"type": "number", "default": 1}
        rt = read('root = Board([Label(@Set($key, 1)), Knob("Stop", @Record("x", false))])')
        view = LibrarySpec(data).validate(rt)
        self.assertEqual(tiles(view), [Call("Knob", ("Stop", None))])
        self.assertEqual(codes(view), ["type-mismatch", "type-mismatch"])
        self.assertIsNone(rt.state["$key"])
        self.assertFalse(rt.events)

    def test_fallback_and_explicit_bad_root(self):
        rt = read('note = Label("stray")\npage = Board([Label("page")])')
        view = self.spec.validate(rt)
        self.assertEqual(view.root.name, "Board")
        self.assertEqual(view.orphans, {"note"})
        self.assertEqual(codes(view), ["no-root"])
        self.assertEqual(view.errors[0]["severity"], "warning")
        rt = read('root = absent\npage = Board([])')
        view = self.spec.validate(rt)
        self.assertIsNone(view.root)
        self.assertEqual(view.orphans, {"page"})
        self.assertEqual(view.unresolved, {"absent"})
        self.assertNotIn("severity", view.errors[0])
        self.assertEqual(codes(view), ["no-root"])
        self.assertFalse(self.spec.validate(read('only = Label("hi")')).orphans)

    def test_stream_defers_enums_and_no_root(self):
        rt = read('page = Board([later], "z")\n', final=False)
        draft = self.spec.validate(rt)
        self.assertEqual(draft.errors, [])
        self.assertEqual(tiles(draft), [])
        self.assertEqual(draft.root.args[1], "z")
        rt.feed('later = Label("ok")\n')
        rt.finish()
        final = self.spec.validate(rt)
        self.assertCountEqual(codes(final), ["type-mismatch", "no-root"])
        self.assertIsNone(final.root.args[1])
        self.assertEqual(tiles(final)[0].name, "Label")
        self.assertEqual(rt.stream.definitions["page"].args[1], "z")

    def test_parse_errors_are_visible(self):
        view = self.spec.validate(read('root = Board([])\nbad = Label("'))
        self.assertEqual(codes(view), ["parse-failed"])
        self.assertEqual(view.root.name, "Board")

    def test_detached_library_and_inline_component_shape(self):
        data = {"schema": {"properties": {"Word": record("n", n={"type": "number"})}}}
        spec = LibrarySpec(data)
        data["schema"]["properties"].clear()
        self.assertEqual(spec.validate(read('root = Word(1)')).root.name, "Word")
        self.assertIsNone(spec.validate(read('page = Word(1)')).root)

    def test_invalid_configuration(self):
        for bad in ("https://example.invalid/data", "file:///data", "#/$defs/Absent"):
            with self.subTest(bad=bad):
                data = library()
                data["schema"]["$defs"]["Label"]["properties"]["count"] = {"$ref": bad}
                with self.assertRaises(ValueError):
                    LibrarySpec(data)
        data = library()
        data["schema"]["functions"]["Sort"] = {"params": {}}
        with self.assertRaises(ValueError):
            LibrarySpec(data)
        data = library()
        data["schema"]["$defs"]["Label"]["properties"]["x"] = lambda: None
        with self.assertRaises(ValueError):
            LibrarySpec(data)

    def test_depth_and_error_limits(self):
        source = "root = item0\n" + "".join(f"item{i} = Board([item{i + 1}])\n" for i in range(160))
        view = self.spec.validate(read(source))
        self.assertIsNone(view.root)
        self.assertIn("runtime-error", codes(view))
        view = self.spec.validate(read('root = Board([' + "Missing()," * 200 + 'Label("safe")])'))
        self.assertLessEqual(len(view.errors), 64)
        self.assertEqual(tiles(view), [Call("Label", ("safe",))])


class DisplayRecoveryTests(unittest.TestCase):
    def setUp(self):
        data = library()
        for name in ("Text", "TextContent"):
            data["schema"]["properties"][name] = record("text", text={"type": "string"},
                                                       size={"type": "string"})
        self.spec = LibrarySpec(data)

    def test_terminal_escape_read_only(self):
        rt = read('root = Board([note])\nnote = Text("Line' + "\\")
        before = dict(rt.stream.definitions), list(rt.stream.errors), list(rt.errors)
        display = self.spec.validate(rt)
        self.assertTrue(display.incomplete)
        self.assertEqual(display.recovered, "note")
        self.assertEqual(display.errors, [])
        self.assertEqual(display.unresolved, set())
        self.assertEqual(tiles(display), [Call("Text", ("Line\\",))])
        strict = self.spec.validate(rt, recovery=False)
        self.assertTrue(strict.incomplete)
        self.assertIsNone(strict.recovered)
        self.assertEqual(codes(strict), ["parse-failed"])
        self.assertEqual(strict.unresolved, {"note"})
        self.assertEqual(tiles(strict), [])
        self.assertEqual((rt.stream.definitions, rt.stream.errors, rt.errors), before)
        self.assertIsNone(rt.resolve(Ref("note")))

    def test_preserve_unrelated_errors(self):
        rt = read('broken = Label("missing"\nroot = Board([note])\nnote = TextContent("A", "sm"')
        self.assertEqual(len(rt.stream.errors), 2)
        display = self.spec.validate(rt)
        self.assertEqual(tiles(display)[0], Call("TextContent", ("A", "sm")))
        self.assertEqual([error["message"] for error in display.errors], rt.stream.errors[:1])
        self.assertEqual(len(rt.stream.errors), 2)

    def test_cannot_shadow_a_committed_name(self):
        rt = read('root = Board([note])\nnote = Text("kept")\nnote = Text("pending')
        display = self.spec.validate(rt)
        self.assertIsNone(display.recovered)
        self.assertEqual(tiles(display), [Call("Text", ("kept",))])
        self.assertEqual(codes(display), ["parse-failed"])

    def test_reject_nonliteral_or_interactive_drafts(self):
        for final in (False, True):
            for tail in ('Knob("go", @Set($x, 1)', 'Text(@Upper("hi")', 'Text("hi" + "there"',
                         'Text("hi", @Run(q)', 'Text("hi", $name', 'Text("hi", 12',
                         'Query("read", {}, {}', 'Label("hello', 'Text('):
                with self.subTest(tail=tail, final=final):
                    rt = read("root = Board([tail])\ntail = " + tail, final=final)
                    display = self.spec.validate(rt)
                    self.assertIsNone(display.recovered)
                    self.assertEqual(tiles(display), [])
                    self.assertEqual(rt.events, [])
                    if final:
                        self.assertIn("parse-failed", codes(display))

    def test_streaming_preview_expires_on_commit(self):
        rt = read('root = Board([note])\nnote = Text("par', final=False)
        draft = self.spec.validate(rt)
        self.assertEqual(tiles(draft), [Call("Text", ("par",))])
        self.assertTrue(draft.incomplete)
        self.assertNotIn("note", rt.stream.definitions)
        rt.feed('tial")')
        rt.finish()
        final = self.spec.validate(rt)
        self.assertEqual(tiles(final), [Call("Text", ("partial",))])
        self.assertFalse(final.incomplete)
        self.assertIsNone(final.recovered)
