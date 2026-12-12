"""Contract tests for the OpenUI reader. No network, fixtures or UI required."""

import random
import unittest
from dataclasses import FrozenInstanceError

from spool.lang import (
    MAX_DEFINITIONS, MAX_DEPTH, MAX_ERRORS, MAX_SOURCE, MAX_STATEMENT,
    MAX_TOKENS, Call, Ref, Stream, parse,
)


class GrammarTests(unittest.TestCase):
    def rhs(self, text):
        return parse("answer = " + text)["answer"]

    def test_forward_references_and_call_shape(self):
        tree = parse('root = Card([hero, details])\nhero = Title("Sailing")\ndetails = hero')
        self.assertEqual(list(tree), ["root", "hero", "details"])
        self.assertEqual(tree["root"], Call("Card", ([Ref("hero"), Ref("details")],)))
        self.assertEqual(tree["hero"], Call("Title", ("Sailing",)))
        self.assertEqual(tree["details"], Ref("hero"))
        with self.assertRaises(FrozenInstanceError):
            tree["details"].name = "new"
        with self.assertRaises(FrozenInstanceError):
            tree["hero"].name = "new"

    def test_literals_keys_and_glued_minus(self):
        data = self.rhs("""{
            $size: -7, Active: true, "quoted key": false,
            10: null, _data: [-0.25 5e-3, -3.2E+2, 1 -2,],
            badge: Tag("active" "green"),
        }""")
        self.assertEqual(data, {
            "size": -7, "Active": True, "quoted key": False, "10": None,
            "_data": [-0.25, 0.005, -320.0, Call("-", (1, 2))],
            "badge": Call("Tag", ("active", "green")),
        })
        self.assertIs(type(data["size"]), int)
        self.assertIs(type(data["Active"]), bool)
        self.assertIs(type(data["_data"][2]), float)

    def test_quoted_punctuation_cannot_become_tokens(self):
        self.assertEqual(
            self.rhs('["", "]", "}", ")", ",", ":", "?", "true", "!", "==", "@Set", "$q"]'),
            ["", "]", "}", ")", ",", ":", "?", "true", "!", "==", "@Set", "$q"],
        )

    def test_escapes_utf8_comments_and_literal_newlines(self):
        data = parse(r'''# a heading
title = Text("A\"B\\C\n\u6d77\uD83C\uDF0A") // trailing ()[{'
url = 'https://sample.test/a#b?c=d'
copy = 'it\'s a \\ and a \t and \n'
note = "first
# no comment // still here
end" # "open quote
''')
        self.assertEqual(data["title"], Call("Text", ('A"B\\C\n海\U0001f30a',)))
        self.assertEqual(data["url"], "https://sample.test/a#b?c=d")
        self.assertEqual(data["copy"], "it's a \\ and a \t and \n")
        self.assertEqual(data["note"], "first\n# no comment // still here\nend")

    def test_postfix_projection_and_computed_index(self):
        self.assertEqual(self.rhs("$rows.0"), Call("@Get", (Ref("$rows"), "0")))
        self.assertEqual(self.rhs("rows[0]"), Call("@Index", (Ref("rows"), 0)))
        self.assertEqual(self.rhs("rows.0.1"), Call("@Get", (Ref("rows"), "0.1")))
        self.assertEqual(self.rhs('r."display label"'), Call("@Get", (Ref("r"), "display label")))
        choice = Call("?:", (Ref("$p"), Ref("a"), Ref("b")))
        idx = Call("+", (Ref("i"), 1))
        self.assertEqual(self.rhs("($p ? a : b)[i + 1].price"),
                         Call("@Get", (Call("@Index", (choice, idx)), "price")))

    def test_operator_precedence_associativity_and_single_logic(self):
        a, b, c = Ref("a"), Ref("b"), Ref("c")
        self.assertEqual(self.rhs("a - b - c"), Call("-", (Call("-", (a, b)), c)))
        self.assertEqual(self.rhs("a * -b % c"), Call("%", (Call("*", (a, Call("-", (b,)))), c)))
        self.assertEqual(self.rhs("!!a"), Call("!", (Call("!", (a,)),)))
        expr = self.rhs("a | b & 2 + 3 * 4 >= 5 == !c")
        total = Call("+", (2, Call("*", (3, 4))))
        test = Call("==", (Call(">=", (total, 5)), Call("!", (c,))))
        self.assertEqual(expr, Call("||", (a, Call("&&", (b, test)))))
        self.assertEqual(self.rhs("a ? b ? c : 1 : c ? 2 : 3"), Call("?:", (
            a, Call("?:", (b, c, 1)), Call("?:", (c, 2, 3)),
        )))
        for op in ("+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">=", "&&", "||"):
            with self.subTest(op=op):
                self.assertEqual(self.rhs(f"a{op}b"), Call(op, (a, b)))

    def test_state_actions_functions_and_query(self):
        tree = parse("""$q = ""
$ready = false
items = Query("search", {query: $q}, {rows: []})
act = Mutation("save", {q: $q})
button = Button("Add", Action([
  @Run(act), @Set($ready, true), @Run(items), @Reset($q),
  @ToAssistant("Done", {ids: items.rows.id}),
]))
tags = @Each(items.rows, "item", Tag(item.name))
summary = TextContent("Total: " + @Count(@Filter(items.rows, "new", "==", true)))
""")
        self.assertEqual(tree["$q"], "")
        self.assertIs(tree["$ready"], False)
        self.assertEqual(tree["items"], Call("Query", ("search", {"query": Ref("$q")}, {"rows": []})))
        self.assertEqual(tree["act"], Call("Mutation", ("save", {"q": Ref("$q")})))
        action = tree["button"].args[1]
        self.assertEqual(action.name, "Action")
        self.assertEqual([v.name for v in action.args[0]], ["@Run", "@Set", "@Run", "@Reset", "@ToAssistant"])
        self.assertEqual(action.args[0][1].args, (Ref("$ready"), True))
        self.assertEqual(tree["tags"].args[2], Call("Tag", (Call("@Get", (Ref("item"), "name")),)))
        self.assertEqual(tree["summary"].args[0].args[1].name, "@Count")

    def test_fences_selection_and_script_exclusion(self):
        data = parse('''Outside the program
```openui root = Card([head, body])
head = Title("A")
```
```openui-js
root = Script()
```
Further notes
```
# Comment
body = Text("Nested
```
fence")
''')
        self.assertEqual(list(data), ["root", "head", "body"])
        self.assertEqual(data["body"], Call("Text", ("Nested\n```\nfence",)))
        self.assertEqual(parse('root = Main()\n```js\nconsole.log(1)\n```'), {"root": Call("Main", ())})

    def test_latest_protocol_section_supersedes_previous_content(self):
        response = """]]>openui:content?library=alpha%401
discarded = Old()
cut = "part]]>openui:content
root = Main()
]]>openui:context
root = ContextMustNotRender()
]]>openui:end"""
        self.assertEqual(parse(response), {"root": Call("Main", ())})

    def test_markers_in_quoted_text_and_prose_before_fence(self):
        self.assertEqual(parse('note = "]]>openui:content?x=23"'),
                         {"note": "]]>openui:content?x=23"})
        self.assertEqual(parse("\ufeffroot = Start()"), {"root": Call("Start", ())})
        self.assertEqual(parse("Here's a choice\n```openui\nroot = View()\n```"),
                         {"root": Call("View", ())})

    def test_strict_parse_rejects_malformed_input(self):
        for raw in (
            "nonsense", "=", "root =", "@bad = A()", "null = 1", "a = @Run",
            "a = (1 + )", "a = @Run(", "a = A({m: [1})", "a = q = 3",
            "a = Test(,1)", "a = {key :}", "a = 2 3", "a = 1e",
            "a = 1e+", "a = 1e800", "a = " + "9" * 129, "a = 1.",
            "a = @A() ? true", "a = b ? : c", "a = !", "a = a[]",
            r'a = "\uDC00"', r'a = "\uD800"', r'a = "\u12xy"', r'a = "\x42"',
            'a = obj.method("oops")', 'a = __import__("sys")', "a = 42; b = 3",
        ):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, r"line [0-9]+, column [0-9]+:"):
                parse(raw)

    def test_empty_text_and_trailing_semicolon(self):
        self.assertEqual(parse("  \n # comment\n// nothing\n"), {})
        self.assertEqual(parse("result = 1;"), {"result": 1})


class StreamingTests(unittest.TestCase):
    def test_incomplete_flag_tracks_delimiters_and_a_truncated_literal(self):
        s = Stream()
        self.assertFalse(s.incomplete)
        s.feed("root = Stack([")
        self.assertTrue(s.incomplete)
        s.feed("note])")
        self.assertFalse(s.incomplete)
        s.feed('\nnote = Text("C:\\')
        self.assertTrue(s.incomplete)
        self.assertEqual(s.finish(), set())
        self.assertEqual(s.finish(), set())
        self.assertTrue(s.incomplete)
        self.assertEqual(s.preview(), {"note": Call("Text", ("C:\\",))})
        self.assertNotIn("note", s.definitions)
        self.assertEqual(len(s.errors), 1)
        self.assertEqual(s.incomplete_error, s.errors[0])
        s.feed('note = Text("Complete")\n')
        self.assertFalse(s.incomplete)
        self.assertIsNone(s.incomplete_error)
        self.assertEqual(s.preview(), {})

    def test_final_preview_never_exposes_bindings_tools_or_controls(self):
        for partial in ('x = Button("Label"', 'x = Text($name', '$x = Text("data',
                        'x = Text(@Upper("a"', 'x = Text("ok", @Run(write)',
                        'x = Mutation("save"', 'x = TextContent("x", someRef'):
            with self.subTest(partial=partial):
                s = Stream()
                s.feed(partial)
                s.finish()
                self.assertTrue(s.incomplete)
                self.assertEqual(s.preview(), {})
                self.assertEqual(s.definitions, {})
                self.assertTrue(s.errors)
        s = Stream()
        s.feed('x = Text("A")\nx = Text("B')
        s.finish()
        self.assertEqual(s.preview(), {})
        self.assertEqual(s.definitions["x"], Call("Text", ("A",)))

    def test_preview_repairs_only_an_isolated_read_only_tree(self):
        r = Stream()
        r.feed('root = Card([title])\ntitle = Title("Part')
        before = (r.pending, dict(r.definitions), list(r.errors))
        self.assertEqual(r.preview(), {"title": Call("Title", ("Part",))})
        self.assertEqual((r.pending, r.definitions, r.errors), before)
        r.feed("\\")
        self.assertEqual(r.preview(), {"title": Call("Title", ("Part\\",))})
        r.feed('nTwo")\ntitle = Title("Not yet')
        self.assertEqual(r.preview(), {})
        self.assertEqual(r.definitions["title"].args, ("Part\nTwo",))
        self.assertEqual(r.errors, [])

    def test_preview_nested_data_and_no_effects(self):
        r = Stream()
        r.feed('root = Card([\nTitle("Details"),\nValue(@Count(items')
        self.assertEqual(r.preview()["root"].args[0][-1],
                         Call("Value", (Call("@Count", (Ref("items"),)),)))
        self.assertEqual(r.definitions, {})
        for partial in ('@Set($q, true', '@OpenUrl("https:', '@Custom("x"',
                        'Query("search"', 'Mutation("save"', "Action([@Run(save)", "x ?"):
            with self.subTest(partial=partial):
                r = Stream()
                r.feed("button = Button('Open', " + partial)
                self.assertEqual(r.preview(), {})
                self.assertEqual(r.errors, [])
                self.assertEqual(r.definitions, {})

    def test_exact_changes_and_pending(self):
        r = Stream()
        self.assertEqual(r.feed("root = Card([t])\n$ok = t"), {"root"})
        self.assertEqual(r.pending, "$ok = t")
        self.assertEqual(r.feed('rue\nt = Title("R'), {"$ok"})
        self.assertEqual(r.pending, 't = Title("R')
        self.assertNotIn("t", r.definitions)
        self.assertEqual(r.feed('ed")\n$ok = true\n'), {"t"})
        self.assertEqual(r.feed('$ok = false\nt = null'), {"$ok"})
        self.assertEqual(r.finish(), {"t"})
        self.assertIsNone(r.definitions["t"])
        self.assertEqual(r.finish(), set())
        self.assertEqual(r.errors, [])

    def test_redefinition_is_atomic_through_escaped_strings(self):
        r = Stream()
        r.feed('save = Button("old")\n')
        replacement = r'save = Button("new", Action([@Set($saved, true), @ToAssistant("a\"b")]))'
        for char in replacement:
            self.assertEqual(r.feed(char), set())
            self.assertEqual(r.definitions["save"], Call("Button", ("old",)))
            self.assertEqual(r.errors, [])
        self.assertEqual(r.feed("\n"), {"save"})
        self.assertEqual(r.definitions["save"].args[0], "new")
        self.assertEqual(r.errors, [])

    def test_incomplete_action_never_replaces_a_complete_one(self):
        r = Stream()
        original = 'go = Button("idle")'
        r.feed(original + '\ngo = Button("send", Action([\n  @Run(write),\n  @Set($done, true)')
        self.assertIn("@Run(write)", r.pending)
        self.assertEqual(r.errors, [])
        self.assertEqual(r.finish(), set())
        self.assertEqual(r.definitions, parse(original))
        self.assertEqual(len(r.errors), 1)
        self.assertIn("line 2", r.errors[0])

    def test_multiline_ternary_does_not_publish_an_unfinished_branch(self):
        r = Stream()
        r.feed('$tab = 0\nroot = $tab > 1\n')
        r.feed('  ? Text("summary")\n')
        self.assertNotEqual(r.definitions.get("root"), Call("Text", ("summary",)))
        r.feed('  : # last branch\n')
        self.assertEqual(r.feed('    Text("details")\n'), {"root"})
        self.assertEqual(r.definitions["root"], Call("?:", (
            Call(">", (Ref("$tab"), 1)), Call("Text", ("summary",)), Call("Text", ("details",)),
        )))
        self.assertEqual(r.errors, [])

    def test_single_character_and_all_two_chunk_splits(self):
        source = r'''Note
```openui
root = Card([
  Button("a\\\"b", @Set($s, true)), // } [ "
  label,
])
$s = false
label = $s
  ? Text("海\u96ea")
  : Text('line
# kept')
```
Goodbye'''.replace("\n", "\r\n")
        expected = parse(source)
        self.assertEqual(expected["root"].args[0][1], Ref("label"))
        self.assertEqual(expected["label"].args[1], Call("Text", ("海雪",)))
        for i in range(len(source) + 1):
            with self.subTest(split=i):
                r = Stream()
                r.feed(source[:i])
                r.feed(source[i:])
                r.finish()
                self.assertEqual(r.errors, [])
                self.assertEqual(r.definitions, expected)
        r = Stream()
        for char in source:
            r.feed(char)
        r.finish()
        self.assertEqual(r.definitions, expected)
        self.assertEqual(r.errors, [])

    def test_unclosed_string_cannot_turn_body_into_a_statement(self):
        r = Stream()
        r.feed('label = Text("notes:\nact = @Run(tool)\n')
        self.assertEqual(r.definitions, {})
        self.assertEqual(r.feed('end")\n'), {"label"})
        self.assertIn("act = @Run(tool)", r.definitions["label"].args[0])

    def test_recovery_keeps_prior_and_following_definitions(self):
        r = Stream()
        changed = r.feed('top = A()\nfail = Bad(]\ntop = A(\nend = Good()\n')
        self.assertEqual(changed, {"top", "end"})
        self.assertEqual(r.definitions, {"top": Call("A", ()), "end": Call("Good", ())})
        self.assertEqual(len(r.errors), 2)
        self.assertIn("line 2", r.errors[0])
        self.assertIn("line 3", r.errors[1])

    def test_boolean_and_numeric_nested_props_are_distinct(self):
        r = Stream()
        r.feed("x = List([{v: 1}])\n")
        self.assertEqual(r.feed("x = List([{v: true}])\n"), {"x"})
        self.assertIs(r.definitions["x"].args[0][0]["v"], True)

    def test_reproducible_malformed_streams_never_crash(self):
        rng = random.Random(4027)
        alphabet = "012.$-@xy_{}[]()<>!=|&'\\\"/:?,#\t\n \x60"
        for _ in range(250):
            text = "root = " + "".join(rng.choices(alphabet, k=rng.randrange(1, 120))) + "\n"
            a, b = Stream(), Stream()
            a.feed(text)
            for i in range(0, len(text), 3):
                b.feed(text[i:i + 3])
            a.finish()
            b.finish()
            self.assertEqual((a.definitions, a.errors), (b.definitions, b.errors))

    def test_limits_are_diagnostics_not_recursion_or_memory_errors(self):
        for expr in (
            "!" * (MAX_DEPTH + 1) + "true",
            "a" + ".field" * (MAX_DEPTH + 1),
            "1" + " + 1" * (MAX_DEPTH + 1),
            "[" * (MAX_DEPTH + 1) + "]" * (MAX_DEPTH + 1),
            "[" + "0 " * MAX_TOKENS + "]",
            '"' + "q" * MAX_STATEMENT + '"',
        ):
            with self.subTest(size=len(expr)), self.assertRaisesRegex(ValueError, "limit exceeded"):
                parse("x = " + expr)
        r = Stream()
        r.feed("bad = ?\n" * (MAX_ERRORS + 25))
        r.finish()
        self.assertEqual(len(r.errors), MAX_ERRORS)
        r = Stream()
        r.feed("".join(f"item{i} = {i}\n" for i in range(MAX_DEFINITIONS + 10)))
        self.assertEqual(len(r.definitions), MAX_DEFINITIONS)
        self.assertIn("definition limit", r.errors[0])
        r = Stream()
        r.feed("#" * 4095 + "\n")
        r.feed(("#" * 4095 + "\n") * (MAX_SOURCE // 4096) + "no = 1\n")
        self.assertIn("source character limit", r.errors[0])
        self.assertEqual(r.definitions, {})


if __name__ == "__main__":
    unittest.main()
