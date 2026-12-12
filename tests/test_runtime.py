"""Behavioral tests for the interpreter without a GUI, provider or network."""

import unittest

from spool.lang import Call, Ref
from spool.runtime import Runtime, Extension
from spool.validation import validate


def load(program, **options):
    rt = Runtime(**options)
    rt.feed(program)
    rt.finish()
    assert not rt.stream.errors, rt.stream.errors
    return rt


def result(expr):
    rt = load("root = Display(value)\nvalue = " + expr)
    value = rt.resolve(Ref("value"))
    assert not rt.errors, rt.errors
    return value


def click(rt, key, **kwargs):
    rt.dispatch(rt.resolve(Ref(key)).args[1], **kwargs)


class ExpressionTests(unittest.TestCase):
    def test_stream_keeps_calls_lazy(self):
        rt = Runtime()
        rt.feed('root = Stack([field, header, missing])\n')
        stack = rt.resolve(rt.root())
        self.assertEqual(rt.resolve(stack.args[0]), [])
        rt.feed('field = Input("note", "Memo", "text", null, $note)\n')
        rt.feed('header = TextContent("Saved " + $note)\n$note = "initial"')
        rt.finish()
        field, header = rt.resolve(stack.args[0])
        self.assertEqual(field.args[4], Ref("$note"))
        self.assertEqual(rt.resolve(header.args[0]), "Saved initial")
        rt.set(field.args[4].name, "雪")
        self.assertEqual(rt.resolve(header.args[0]), "Saved 雪")
        self.assertEqual(rt.errors, [])

    def test_entry_fallback(self):
        src = '$name = ""\nq = Query("lookup", {}, {})\nact = @Set($name, "a")\n'
        rt = load(src + 'a = Text("A")\nb = Stack([a])')
        self.assertEqual(rt.root(), Ref("a"))
        stack = load(src + 'a = Text("A")\nb = Stack([a])', root_component="Stack")
        self.assertEqual(stack.root(), Ref("b"))
        self.assertIn("no-root", stack.errors[0])
        self.assertIsNone(load('root = 1\nother = Card([])').root())
        self.assertIsNone(load('root = missing').root())

    def test_reactive_entry(self):
        rt = load('$mode = "day"\nroot = $mode == "day" ? Page("A") : Card("B")')
        self.assertEqual(rt.resolve(rt.root()).name, "Page")
        rt.set("$mode", "night")
        self.assertEqual(rt.resolve(rt.root()).name, "Card")


class FormBindingTests(unittest.TestCase):
    def test_field_reads_its_binding_on_each_event(self):
        rt = load("""$memo = "draft"
$other = "another form"
root = Button("Apply", Action([@ToAssistant("One"), @Set($memo,"edited"),
    @ToAssistant("Two"), @Reset($memo), @CopyToClipboard("Three")]))""")
        fields = {"note": {"value": "draft", "componentType": "input"}, "plain": "x"}
        click(rt, "root", fields=fields, form_name="editor", bindings={"note": "$memo"})
        notes = [event["formState"]["editor"]["note"]["value"] for event in rt.events]
        self.assertEqual(notes, ["draft", "edited", "draft"])
        self.assertEqual(rt.events[1]["formState"], {"editor": {
            "note": {"value": "edited", "componentType": "input"}, "plain": "x",
        }})
        self.assertEqual(fields["note"]["value"], "draft")

    def test_mutation_keeps_its_own_form_snapshot(self):
        rt = load("""$choice = 7
save = Mutation("save", {id:$choice})
root = Button("Save", Action([@Run(save), @Set($choice,8), @ToAssistant("Saved")]))""")
        fields = {"item": 7, "memo": "old"}
        bindings = {"item": "$choice"}
        click(rt, "root", fields=fields, form_name="sheet", bindings=bindings)
        fields["memo"] = "other"
        bindings.clear()
        rt.settle(rt.events[-1]["params"]["requestId"], {"ok": True})
        self.assertEqual(rt.events[-1]["formState"], {"sheet": {"item": 8, "memo": "old"}})

    def test_binding_names_are_checked_before_dispatch(self):
        rt = load('root = Button("Go", @ToAssistant("Send"))')
        for bindings in ({"x": "plain"}, {"missing": "$x"}, {"x": []}, {"x": "$a.z"}, []):
            click(rt, "root", fields={"x": 1}, bindings=bindings)
        self.assertEqual(rt.events, [])
        self.assertTrue(rt.errors)
        click(rt, "root", fields={"x": 1})
        self.assertEqual(rt.events[-1]["formState"]["x"], 1)

    def test_truncation_redefinition_preserves_edits(self):
        rt = Runtime()
        rt.feed('$note = "before"\nroot = Text($note)\n')
        rt.set("$note", "typed")
        rt.feed('$note = "after"\n')
        rt.finish()
        self.assertEqual(rt.state["$note"], "typed")
        rt.dispatch(Call("@Reset", (Ref("$note"),)))
        self.assertEqual(rt.state["$note"], "after")

    def test_defaults_and_order(self):
        rt = load("""$a = 4
$fixed = {count: $a * 2, future: $future, via: plain, tool: q, custom: @Upper("x")}
$future = 1
plain = @Sum([1,2])
q = Query("sample", {}, 88)
live = $a * 2
root = Text($a + $blank)""")
        self.assertIsNone(rt.state["$blank"])
        self.assertEqual(rt.state["$fixed"], {
            "count": 8, "future": None, "via": 3, "tool": None, "custom": None,
        })
        rt.set("$a", 10)
        self.assertEqual(rt.resolve(Ref("live")), 20)
        self.assertEqual(rt.state["$fixed"]["count"], 8)

    def test_missing_references_and_cycles(self):
        rt = load('root = Card([item])\nitem = [missing, null, 3, item]\na = b\nb = a')
        self.assertEqual(rt.resolve(Ref("item")), [None, 3])
        self.assertIsNone(rt.resolve(Ref("a")))
        self.assertIsNone(rt.resolve(Ref("missing")))
        self.assertEqual(rt.errors, [])

    def test_coercions_and_comparisons(self):
        self.assertEqual(result('["12" * 3, "n/a" - 4, true + true, null + 2, "n" + null]'),
                         [36, -4, 2, 2, "n"])
        self.assertEqual(result('[4 == "4", "" == 0, "x" == 0, false == 0, null == false]'),
                         [True, True, False, True, False])
        self.assertEqual(result('["0x10" - 1, "0b11" * 2, "0o10" * 2, "2e3" / 2, "1_2" * 9]'),
                         [15, 6, 16, 1000, 0])
        self.assertEqual(result('["22" > "5", 10 >= "10", false < "1", "x" <= -1]'),
                         [True, True, True, False])
        self.assertEqual(result('[7 / 0, 7 % 0, -7 % 3, -"4", !0]'), [0, 0, -1, -4, True])

    def test_string_numbers_and_arrays(self):
        self.assertEqual(result('["" + 1e-7, "" + 1e-6, "" + 1e21, "" + 2.5, "" + false]'),
                         ["1e-7", "0.000001", "1e+21", "2.5", "false"])
        self.assertEqual(result('["" + [2,null,4], "" + {}, [] == 0, [2] == 2]'),
                         ["2,,4", "[object Object]", True, True])

    def test_short_circuit(self):
        self.assertEqual(result('[0 && @Bad(), "ok" || @Bad(), [] ? 2 : @Bad(), !{}, ![]]'),
                         [0, "ok", 2, False, False])
        self.assertEqual(result('[!Card([]), Card([]).name, Card([]) + 1]'), [False, None, 1])

    def test_members_and_indexes(self):
        rt = load("""root = Table(columns)
rows = [{price: 7, shop: {name: "IT"}}, {price: 0}]
columns = [rows.length, rows.price, rows.shop.name, rows[0]["price"], rows[-1], rows[2],
           rows[0][null], rows[0].missing, rows[1].price, null.currency]""")
        self.assertEqual(rt.resolve(Ref("columns")),
                         [2, [7, 0], ["IT", None], 7, None, None, None, None, 0, None])

    def test_aggregate(self):
        self.assertEqual(result('[@Max(["1",true,2]), @Sum([true, "2", null]), @Min([2,1]), @Avg([2,6])]'),
                         [2, 3, 1, 4])
        self.assertEqual(result('[@Count("str"), @Avg([]), @Min([]), @Max(null), @First(1), @Last([])]'),
                         [0, 0, 0, 0, None, None])
        self.assertEqual(result('[@First([2,3]), @Last([2,3])]'), [2, 3])

    def test_rounding(self):
        self.assertEqual(result('@Round([-1.5, 1.5, [-0.5, 0.5, "2", null]])'), [-1, 2, [0, 1, 2, 0]])
        self.assertEqual(result('@Round([9.96, 1.25, -1.25], 1)'), [10, 1.3, -1.2])
        self.assertEqual(result('[@Abs([-1, 2]), @Ceil(-4.1), @Floor([1.3, -9.5])]'), [[1, 2], -4, [1, -10]])

    def test_filter_and_sort_are_stable(self):
        rt = load("""root = Table(answers)
rows = [{shop:{key:"Sky"}, id:1}, {shop:{key:"sky"}, id:2}, {shop:{key:"Sky"}, id:3}]
answers = [@Filter(rows,"shop.key","contains","Sk").id,
           @Sort(rows,"shop.key").id,
           @Filter([1, "1", 2], "", "==", "1"),
           @Filter([4,5],"","invalid",0)]""")
        self.assertEqual(rt.resolve(Ref("answers")), [[1, 3], [2, 1, 3], [1, "1"], []])
        self.assertEqual([x["id"] for x in rt.resolve(Ref("rows"))], [1, 2, 3])
        self.assertEqual(result('@Sort(["b","B","a","é","Z"], "")'), ["a", "b", "B", "é", "Z"])
        self.assertEqual(result('@Sort(["10","9","100"], "", "desc")'), ["100", "10", "9"])
        self.assertEqual(result('@Sort("x", "")'), "x")

    def test_each_row_captures_the_item_but_defers_click(self):
        rt = load("""$count = 0
$choice = ""
root = Stack(items)
rows = [{label:"pencil"}, {label:"pen"}]
items = @Each(rows, "r", Button(r.label, @Set($choice, r.label + $count)))""")
        items = rt.resolve(Ref("items"))
        self.assertEqual(rt.resolve(items[0].args[0]), "pencil")
        rt.set("$count", 7)
        rt.dispatch(items[1].args[1])
        self.assertEqual(rt.state["$choice"], "pen7")

    def test_each_lexical_shadowing(self):
        self.assertEqual(result('@Each([[1,2],[5]], "x", @Each(x, "x", x * 2))'), [[2, 4], [10]])
        self.assertEqual(result('@Each([1,2], "x", @Each([3], "y", x + y))'), [[4], [5]])
        self.assertEqual(result('@Each(7, "r", r)'), [])

    def test_extension_schemas(self):
        rt = load('root = Text(summary)\nsummary = @Total(2, null)\nbad = @Total("2")\n'
                  'absent = @Total(missing)\nextra = @Upper("hi","ignored")',
                  extensions={"Total": Extension({"count": int, "cost": (float, 2.5)},
                                                  lambda count, cost: count * cost, float)})
        self.assertEqual(rt.resolve(Ref("summary")), 5)
        self.assertIsNone(rt.resolve(Ref("absent")))
        self.assertEqual(rt.errors, [])
        self.assertIsNone(rt.resolve(Ref("bad")))
        self.assertEqual(rt.resolve(Ref("extra")), "HI")
        self.assertIn("type-mismatch", rt.errors[0])
        self.assertIn("excess-args", rt.errors[1])
        self.assertIsNone(rt.resolve(Call("@Undefined", ())))
        self.assertIn("unknown-function", rt.errors[2])


class ActionTests(unittest.TestCase):
    def test_reactive_steps_with_event_snapshots(self):
        rt = load("""$clicks = 4
$memo = ""
root = Button("Store", plan)
plan = Action([@Set($clicks, $clicks + 1), @Set($memo, "x"),
               @ToAssistant("Saved", {n:$clicks}), @Reset($memo,$clicks), @ToAssistant("Reset",0)])""")
        click(rt, "root")
        one, two = rt.events
        self.assertEqual(one["formState"], {"$clicks": 5, "$memo": "x"})
        self.assertEqual(one["params"], {"context": {"n": 5}})
        self.assertEqual(two["params"], {"context": 0})
        self.assertEqual(two["formState"], {"$clicks": 4, "$memo": ""})
        self.assertEqual(rt.state, two["formState"])

    def test_events_and_form_scope(self):
        rt = load("""root = Button("Review", Action([@OpenUrl("https://example.test/"),
               @CopyToClipboard("draft"), @ToAssistant("done", null)]))""")
        fields = {"note": {"value": "ok", "componentType": "input"}}
        click(rt, "root", fields=fields, form_name="check")
        fields["note"]["value"] = "overwritten"
        self.assertEqual([x["type"] for x in rt.events], ["open_url", "CopyToClipboard", "continue_conversation"])
        self.assertEqual(rt.events[0]["params"]["url"], "https://example.test/")
        self.assertEqual(rt.events[1]["params"], {"text": "draft"})
        self.assertEqual(rt.events[2]["params"], {})
        self.assertEqual(rt.events[2]["formState"]["check"]["note"]["value"], "ok")
        self.assertEqual(rt.events[2]["formName"], "check")

    def test_actions_are_not_data(self):
        rt = load("""$run = {type:"open_url", params:{url:"bad"}}
root = Button("Save", [@Set($x, 1), @ToAssistant("private")])""")
        click(rt, "root")
        rt.dispatch(Ref("$run"))
        rt.dispatch({"steps": [Call("@OpenUrl", ("bad",))]})
        self.assertFalse(rt.set("$x", Call("@ToAssistant", ("oops",))))
        self.assertIsNone(rt.state["$x"])
        self.assertEqual(rt.events, [])

    def test_invalid_steps_skip_and_nested_steps_run(self):
        rt = load("""$n = 1
root = Button("Go", wrapper)
next = @Action([@Set($n, $n + 1)])
wrapper = Action([@OpenUrl(9), next, @Set(12, 3), @ToAssistant("N" + $n)])""")
        click(rt, "root")
        self.assertEqual(rt.events[0]["humanFriendlyMessage"], "N2")

    def test_custom_action_and_defaults(self):
        rt = load("""root = Button("Go", Action([@Mark("A"), @Mark("B", "oops"), @Mark("C", 2)]))""",
                  extensions={"Mark": Extension({"key": str, "count": (int, 1)})})
        click(rt, "root")
        self.assertEqual([e["params"] for e in rt.events], [{"key": "A", "count": 1}, {"key": "C", "count": 2}])
        self.assertIn("type-mismatch", rt.errors[0])


class ToolTests(unittest.TestCase):
    def test_query_defaults_rerun_and_stale_reply(self):
        rt = Runtime()
        rt.feed('root = Dashboard(q.records)\n$n = 3\nfilter = {n:$n}\nq = Query("load", filter, {records:[]})\n')
        self.assertEqual(rt.events, [])
        self.assertEqual(rt.resolve(Ref("q")), {"records": []})
        rt.finish()
        q1 = rt.events[-1]["params"]
        self.assertEqual(q1["args"], {"n": 3})
        rt.set("$n", 4)
        q2 = rt.events[-1]["params"]
        self.assertEqual(q2["args"], {"n": 4})
        self.assertFalse(rt.settle(q1["requestId"], {"records": [111]}))
        self.assertTrue(rt.settle(q2["requestId"], {"records": [222]}))
        rt.set("$n", 5)
        self.assertEqual(rt.resolve(Ref("q")), {"records": [222]})
        self.assertFalse(rt.settle(q2["requestId"], {"records": [333]}))

    def test_dependencies_and_cycles(self):
        rt = load("""root = Dashboard(second)
second = Query("books", {isbn:ref}, {})
ref = first.item.code
first = Query("pick", {}, {})
stuck = Query("other", {a:loop}, {})
loop = Query("cyclic", {b:stuck}, {})""")
        self.assertEqual(len(rt.events), 1)
        self.assertIn("query-cycle", rt.errors[0])
        rt.settle(rt.events[-1]["params"]["requestId"], {"item": {"code": "A"}})
        self.assertEqual(rt.events[-1]["params"]["args"], {"isbn": "A"})
        self.assertEqual(len(rt.events), 2)

    def test_failed_query_blocks_dependency_until_retry(self):
        rt = load("""root = Button("Retry", @Run(first))
first = Query("search", {}, {})
second = Query("read", {item:first}, {})""")
        rt.settle(1, error="Unavailable")
        self.assertEqual(len(rt.events), 1)
        click(rt, "root")
        rt.settle(2, {"row": 3})
        self.assertEqual(rt.events[-1]["params"]["tool"], "read")

    def test_mutation_pauses_remaining_actions(self):
        rt = load("""$memo = "test"
root = Button("Submit", Action([@Run(save), @Run(refresh), @Reset($memo), @ToAssistant("Sent")]))
save = Mutation("put", {memo:$memo})
refresh = Query("get", {}, {items:[]})""")
        self.assertEqual(rt.resolve(Ref("save"))["status"], "idle")
        click(rt, "root")
        click(rt, "root")
        self.assertEqual(rt.resolve(Ref("save"))["status"], "loading")
        self.assertEqual([e["type"] for e in rt.events], ["query", "mutation"])
        self.assertEqual(rt.events[-1]["params"]["args"]["memo"], "test")
        rt.settle(2, error="denied")
        self.assertEqual(rt.resolve(Ref("save"))["status"], "error")
        self.assertEqual(len(rt.events), 2)
        rt.set("$memo", "allow")
        click(rt, "root")
        self.assertEqual(rt.events[-1]["params"]["args"]["memo"], "allow")
        rt.settle(3, {"ok": True})
        self.assertEqual(rt.resolve(Ref("save"))["status"], "success")
        self.assertEqual(rt.state["$memo"], "test")
        self.assertEqual([e["type"] for e in rt.events[-2:]], ["query", "continue_conversation"])

    def test_poll_is_host_driven(self):
        rt = load('root = Widget(data)\ndata = Query("ping", {}, {}, 60)')
        rt.settle(1, {})
        rt.poll(now=0)
        self.assertEqual(len(rt.events), 1)
        rt.poll(now=float("inf"))
        self.assertEqual(len(rt.events), 2)


class LimitTests(unittest.TestCase):
    def test_cycles_and_expansion(self):
        rt = load('root = Text(many)\n' + ''.join(f'x{i} = [x{i+1}, x{i+1}]\n' for i in range(28))
                  + 'x28 = 1\nmany = x0')
        self.assertIsNone(rt.resolve(Ref("many")))
        self.assertIn("limit", rt.errors[0])

    def test_action_cycle_and_bounded_diagnostics(self):
        rt = load('root = Button("Loop", loop)\nloop = Action([loop])')
        click(rt, "root")
        self.assertIn("limit", rt.errors[0])
        for _ in range(200):
            rt.dispatch(Call("@ToAssistant", ("sent",)))
            rt.resolve(Call("@Unknown", ()))
        self.assertLessEqual(len(rt.events), 128)
        self.assertEqual(len(rt.errors), 2)

    def test_rejects_excessive_strings_and_unsafe_data(self):
        rt = load('root = Text("OK")')
        self.assertFalse(rt.set("$x", "a" * 65537))
        self.assertFalse(rt.set("$x", float("inf")))
        self.assertFalse(rt.set("x", 7))
        self.assertFalse(rt.set("$x", {"key": Ref("root")}))
        self.assertIsNone(rt.resolve(Call("+", ("x" * 34000, "y" * 34000))))
        self.assertIsNone(rt.resolve(Call("*", (1e300, 1e300))))
        self.assertEqual(rt.resolve(rt.root()), Call("Text", ("OK",)))


class ValidationTests(unittest.TestCase):
    def test_empty_values(self):
        for v in (None, "", [], {}):
            with self.subTest(v=v):
                self.assertEqual(validate(v, {"required": True}), "This field is required.")
                self.assertIsNone(validate(v, {"url": True, "numeric": True, "minLength": 3}))
        for v in (False, 0, " ", [0]):
            self.assertIsNone(validate(v, {"required": True}))

    def test_email_and_url(self):
        self.assertIsNone(validate("a.b+c@example.test", {"email": True}))
        for addr in ("a b@example.test", "a@domain", "@x.net", "a@sub@host.xyz", "a@.co"):
            self.assertEqual(validate(addr, {"email": True}), "Enter a valid email address.")
        self.assertIsNone(validate("https://example.test:443/a?b=1", {"url": True}))
        for url in ("example.test", "//host/path", "file:///doc", "https://[", "https://bad:port"):
            self.assertIsNotNone(validate(url, {"url": True}))

    def test_numeric_prefix_and_limits(self):
        for value in (0, -1, 2.5, "+1.1e3", ".035", "  12abc"):
            self.assertIsNone(validate(value, {"numeric": True}))
        for value in (True, "NaN", " ", "abc12", "--1"):
            self.assertEqual(validate(value, {"numeric": True}), "Enter a number.")
        self.assertIsNone(validate(5, {"min": 5, "max": 5}))
        self.assertIsNotNone(validate("7", {"max": 0}))
        self.assertIsNotNone(validate("4", {"min": 5}))
        self.assertIsNotNone(validate("3", {"max": float("inf")}))
        self.assertIsNotNone(validate(1, {"min": 10 ** 5000}))

    def test_lengths_and_first_error(self):
        self.assertIsNotNone(validate("ab", {"minLength": 3}))
        self.assertIsNotNone(validate("abcd", {"maxLength": 3}))
        self.assertIsNone(validate("\U0001f4cc", {"minLength": 2, "maxLength": 2}))
        self.assertEqual(validate([1, 2], {"maxLength": 1}), "Use at most 1 item.")
        self.assertEqual(validate("a", {"numeric": True, "email": True}), "Enter a number.")
        self.assertEqual(validate("a", {"email": True, "numeric": True}), "Enter a valid email address.")

    def test_fixed_pattern_from_openui_source(self):
        rt = load(r'root = Input("ticket", "AA123", "text", {pattern: "^[A-Z]{2}\\d{3}$"})')
        rules = rt.resolve(rt.resolve(rt.root()).args[3])
        self.assertEqual(rules, {"pattern": r"^[A-Z]{2}\d{3}$"})
        for value in ("AA123", "ZB009"):
            self.assertIsNone(validate(value, rules))
        for value in ("aA123", "AA１２３", "AA12", "AA1234", "AA123\n", "AA12x", 12345):
            with self.subTest(value=value):
                self.assertEqual(validate(value, rules), "Enter a value in the requested format.")

    def test_pattern_literals_classes_and_escapes(self):
        for pattern, value in (("^abc$", "abc"), ("^单号-[0-9]{4}$", "单号-0042"),
                               (r"^\+[A-Za-z0-9_-]{4}\.io$", "+aZ-2.io"),
                               (r"^\[\d\]\$\^\\$", "[3]$^\\"),
                               ("^[-XY]{3}x{2}$", "Y-Xxx")):
            with self.subTest(pattern=pattern):
                self.assertIsNone(validate(value, {"pattern": pattern}))
                self.assertIsNotNone(validate(value[:-1] + "!", {"pattern": pattern}))

    def test_pattern_budget(self):
        self.assertIsNone(validate("x" * 254, {"pattern": "^" + "x" * 254 + "$"}))
        self.assertIsNone(validate("7" * 256, {"pattern": "^" + r"\d{64}" * 4 + "$"}))
        for body in ("a" * 255, "a{65}", "a{64}" * 4 + "b", "a{" + "9" * 200 + "}"):
            self.assertEqual(validate("aaa", {"pattern": "^" + body + "$"}),
                             "This renderer cannot verify a custom pattern.")

    def test_unsupported_patterns_fail_closed(self):
        for pattern in ("(a+)+$", "[", "abc$", "^abc", "^$", "^a+$", "^.*$", "^a?$",
                        "^a{1,2}$", "^a{2,}$", "^a{0}$", "^a{01}$", "^a{３}$", "^a{1}{2}$",
                        "^a{1$", "^z(a+)+$", r"^(a)\1$", "^a|b$", r"^\w$", r"^\$",
                        "^[^x]$", "^[]$", "^[z-a]$", "^[A-z]$", "^[1-9-0]$", "^[a-$",
                        "^[a-雪]$", r"^[\s]$", "^^abc$$", "^a\nb$", 123, True, [], {}):
            with self.subTest(pattern=pattern):
                self.assertEqual(validate("abc", {"pattern": pattern}),
                                 "This renderer cannot verify a custom pattern.")
        self.assertIsNone(validate("", {"pattern": "["}))
        self.assertIsNone(validate("any", {"pattern": ""}))
        self.assertIsNone(validate(456, None))


class BoundaryTests(unittest.TestCase):
    def test_only_changed_bindings_invalidate_queries(self):
        rt = load("""$a = {v:true}
$b = 5
feed = Query("stock", {a:$a,b:$b}, {})
root = Button("Reset", @Reset($a,$b))""")
        self.assertFalse(rt.set("$a", {"v": True}))
        self.assertTrue(rt.set("$a", {"v": 1}))
        self.assertTrue(rt.set("$b", 2))
        self.assertEqual(len(rt.events), 3)
        click(rt, "root")
        self.assertEqual(len(rt.events), 4)
        self.assertIs(rt.events[-1]["params"]["args"]["a"]["v"], True)
        self.assertEqual(rt.events[-1]["params"]["args"]["b"], 5)

    def test_state_default_follows_forward_plain_definition_until_finish(self):
        rt = Runtime()
        rt.feed('$a = p + 2\n')
        self.assertEqual(rt.state["$a"], 2)
        rt.feed('p = 4\n')
        self.assertEqual(rt.state["$a"], 6)
        rt.feed('root = Text($a)\n')
        rt.finish()
        self.assertEqual(rt.errors, [])

    def test_no_inline_tools_or_internal_member_access(self):
        rt = load("""root = Stack([Query("stray",{},{}), Text(test)])
test = Mutation("skip",{}) == null
q = Query("status", {}, {})
private = q.__openui_loading""")
        calls = rt.resolve(rt.resolve(rt.root()).args[0])
        self.assertEqual([x.name for x in calls], ["Text"])
        self.assertTrue(rt.resolve(Ref("test")))
        self.assertIn("inline-reserved", rt.errors[0])
        self.assertEqual(len(rt.events), 1)
        rt.settle(1, {"__openui_loading": True})
        self.assertIsNone(rt.resolve(Ref("private")))

    def test_invalid_reply_cannot_become_a_step(self):
        rt = load('root = Button("Click", q)\nq = Query("fetch", {}, {})')
        self.assertTrue(rt.settle(1, {"type": "open_url", "params": {"url": "untrusted"}}))
        click(rt, "root")
        self.assertEqual(len(rt.events), 1)

    def test_callback_failures_only_affect_their_own_expression(self):
        rt = load('root = Text(message)\nmessage = "items " + @Ratio(0) + @Wrong() + " left"',
                  extensions={"Ratio": Extension({"a": float}, lambda a: 1/a),
                              "Wrong": Extension({}, lambda: [], str)})
        self.assertEqual(rt.resolve(Ref("message")), "items  left")
        self.assertEqual(len(rt.errors), 2)
        with self.assertRaises(ValueError):
            Runtime(extensions={"Set": Extension({})})

    def test_host_values_are_bounded(self):
        rt = load('root = Card([])')
        self.assertFalse(rt.set("$name", "\ud800"))
        self.assertFalse(rt.set("$list", [0] * 4097))
        self.assertTrue(rt.set("$s", "x" * 62000))
        self.assertIsNone(rt.resolve([Ref("$s")] * 100))
        self.assertEqual(rt.resolve(rt.root()).name, "Card")
