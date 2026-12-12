"""Offline tests for complete, atomic OpenUI patch replies."""

import unittest

from spool import Call, Ref, Runtime, parse
from spool.editing import dumps, merge


class EditingTests(unittest.TestCase):
    def test_replace_append_and_retained_position(self):
        original = 'root = Card([heading, chart])\nchart = LineChart([], [])\nheading = Title("June")'
        edit = '''heading = Title("July")
root = Card([heading, chart, foot])
foot = Text("Provisional")
heading = Title("August")'''
        result = merge(original, edit)
        self.assertEqual(list(parse(result)), ["root", "chart", "heading", "foot"])
        self.assertEqual(parse(result)["heading"], Call("Title", ("August",)))
        self.assertEqual(merge(result, edit), result)

    def test_only_patch_top_level_null_deletes(self):
        current = 'root = Card([a, b])\na = Text("a")\nb = null\n$draft = true'
        edited = parse(merge(current, 'a = null\n$draft = null\nroot = Card([b, null], {hint:null})'))
        self.assertEqual(list(edited), ["root", "b"])
        self.assertIsNone(edited["b"])
        self.assertEqual(edited["root"].args, ([Ref("b"), None], {"hint": None}))

    def test_removing_default_leaves_live_store_untouched(self):
        current = 'root = Text($title)\n$title = "draft"'
        rt = Runtime()
        rt.feed(current)
        rt.finish()
        rt.set("$title", "user edit")
        self.assertNotIn("$title", parse(merge(current, "$title = null")))
        self.assertEqual(rt.state["$title"], "user edit")

    def test_gc_keeps_state_and_tools_with_dependencies(self):
        current = '''root = Card([old])
old = Metric("Sales", 4)
defaultLimit = 8
$limit = defaultLimit
params = {limit: $limit}
rows = Query("read", params, [])
payload = {hidden: true}
write = Mutation("commit", payload)
obsolete = Text("old")'''
        merged = parse(merge(current, 'root = Title("Current")'))
        self.assertEqual(list(merged), ["root", "defaultLimit", "$limit", "params",
                                        "rows", "payload", "write"])

    def test_global_shadowed_by_each_binding_is_collectible(self):
        original = '''root = Card([])
rows = [{note:"a"}]
item = "unrelated"
hint = "Edit"'''
        out = parse(merge(original, 'root = List(@Each(rows, "item", Button(item.note, @ToAssistant(hint))))'))
        self.assertEqual(list(out), ["root", "rows", "hint"])

    def test_no_gc_without_root_even_after_deletion(self):
        original = "root = Layout([a])\na = A()\nb = B()"
        self.assertEqual(list(parse(merge(original, "root = null"))), ["a", "b"])
        self.assertEqual(list(parse(merge("x = A()\ny = B()", "x = X()"))), ["x", "y"])

    def test_cycles_and_both_branches_are_reachable(self):
        source = """root = $show ? left : right
$show = true
left = Card([right])
right = Card([left, missing])
unused = Card([])"""
        self.assertEqual(list(parse(merge(source, ""))), ["root", "$show", "left", "right"])

    def test_fenced_multiline_patch_single_line_serialization(self):
        edit = '''Here's a change
```openui
label = $active
  ? Text("In
progress")
  : Text("Idle")
```
label = Text("outside")'''
        merged = merge('root = Card([label])\n$active = false\nlabel = Text("A")', edit)
        self.assertEqual(len(merged.splitlines()), 3)
        self.assertEqual(parse(merged)["label"].args[1].args, ("In\nprogress",))
        self.assertNotIn("outside", merged)

    def test_truncation_or_invalid_update_fails_atomically(self):
        for patch in ('root = View([', 'root = Button("send", @Run(write)', "key = 5 +",
                      'title = "new"\nroot = Bad(]'):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                merge("root = Main()", patch)

    def test_serializer_preserves_expression_shape(self):
        for expr in (
            "a - (b - c)", "(a + b) * c", "- 1", "-(-a)", "!!ready", "(-v).x",
            "(a ? b : c) ? (d ? e : f) : g", "(a ? b : c).label", "m.0.1", "m[0][1]",
            'Foo([(a || b) && c, a == (b != c), @Set($state, $state + 1)])',
            r'''{a: 1.4e-7, "$name": 'multi\nline', 3: [true, false, null]}''',
            r'''Text("Escaped \"quotes\" and \u96ea")''',
        ):
            with self.subTest(expr=expr):
                tree = parse("root = " + expr)
                self.assertEqual(parse(dumps(tree)), tree)

    def test_malformed_external_tree_cannot_add_assignments(self):
        with self.assertRaises(ValueError):
            dumps({"x = A()\ny": Call("B", ())})
        loop = []
        loop.append(loop)
        with self.assertRaises(ValueError):
            dumps({"x": loop})


if __name__ == "__main__":
    unittest.main()
