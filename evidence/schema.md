# Checking a component library

Use `spool.schema.LibrarySpec` to check a program against an application’s
component contract. The input is a Python dictionary of JSON data. Construct
the library once and create a new view after a chunk, edit, state change or
tool reply. The original stream remains available for editing and dispatch.

```python
from spool import Runtime
from spool.schema import LibrarySpec

description = {
    "root": "Stack",
    "schema": {
        "properties": {
            "Stack": {"$ref": "#/$defs/Stack"},
            "Text": {"$ref": "#/$defs/Text"},
        },
        "$defs": {
            "Stack": {
                "type": "object",
                "properties": {"children": {"type": "array", "items": {"$ref": "#/$defs/Text"}}},
                "required": ["children"],
            },
            "Text": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
}

library = LibrarySpec(description)
runtime = Runtime(root_component=library.root)
runtime.feed('root = Stack([label, Unknown()])\nlabel = Text("Room " + $room)\n$room = 3')
runtime.finish()
view = library.validate(runtime)
assert [error["code"] for error in view.errors] == ["unknown-component"]
label, = view.resolve(view.root.args[0])
assert view.resolve(label.args[0]) == "Room 3"
runtime.set("$room", 4)
assert view.resolve(label.args[0]) == "Room 4"
```

For Tk, pass `library=library` or `library=description` to `Renderer(master, ...)`.
Omit the keyword to keep the default component behavior. Library metadata
defines positional arguments. The host still supplies the matching widget
implementations and trusted function implementations.

## Reading the result

| Field | Meaning |
| --- | --- |
| `view.root` | Selected component call or `None`. Read a new view when the entry condition changes. |
| `view.definitions` | Checked statements in source order. Treat the surviving syntax trees as read-only. |
| `view.resolve(expr)` | Read one expression against the repaired definitions and the host’s live store. |
| `view.errors` | Diagnostic dictionaries with a source, code, message and available location or hint. |
| `view.unresolved` | Missing names and the references that close cycles. |
| `view.orphans` | Value statements outside entry, state and tool reachability. |
| `view.incomplete` | The original stream ended inside a string or delimiter. |
| `view.recovered` | The displayed tail’s statement name, otherwise `None`. |

Valid calls and references keep their object identity. A repaired argument
rebuilds only the affected branch. Inputs can retain their original
`Ref("$name")`. Use the original runtime for `set`, `dispatch` and `settle`.
The validation pass never dispatches actions or starts tools. Resolving a
computed entry can evaluate a registered pure function.

## Recovery

By default a display can show an incomplete terminal `Text` or `TextContent`
statement. This requires a single preview with one or more string literal
arguments and a fresh, non-state name. The component must belong to the
library. Only the view receives that definition. Only its matching tail
diagnostic is left out of the display. The strict errors, committed definitions
and incomplete flag stay intact. Bindings, computed arguments, interactive
components, actions and tool calls cannot enter through this path.

Use `library.validate(runtime, recovery=False)` for checks of committed
statements alone. This difference is observable for an unterminated text
literal. A draft never authorizes the host to run an action.

The [OpenUI recovery rules](https://github.com/thesysdev/openui/blob/d347e541969ff2757e9f699977e5177bbfa3eb97/spec/language.md#8-errors-and-recovery)
guide the handling of malformed input. An invalid component drops out of
its parent. An invalid optional prop leaves an empty slot so that later
arguments keep their positions. Defaults can fill bad or missing arguments. Extra arguments are
ignored. Explicit null array entries survive. A recursive reference stops
at the back edge on that particular path.

## Scope and limits

- The pass reads `schema.properties`, `$defs`, ordered properties, `required`,
  `default`, scalar and array types, `items`, `enum`, `const`, nested objects,
  `additionalProperties` and local references. External references are rejected.
  It accepts the first compatible shape in an `anyOf` or `oneOf`.
- Component-only slots accept any registered component. Action slots support
  single steps, action plans and plain lists as data. Library functions and
  actions use the declared parameter order. Dynamic arguments stay deferred
  for the runtime. Enum checks and missing-entry errors wait for stream end.
- This is a subset of JSON Schema. It does not assert exclusive branch
  matching, numeric bounds, pattern keywords or all possible combinations
  of schema keywords. The host must register extensions with matching types.
- Schema input and program validation have separate budgets of 262,144 and
  131,072 work units. Validation limits nesting to 96 and diagnostics to 64.
  The reader performs no file, network or URL lookup.

## Verification

Run `python -B -m unittest discover -s tests -p "test_schema.py"` in the
project directory. The 27 tests use an independent library, including
different component names and nested data contracts. They cover source
identity, two-way binding, action timing, shared loops, lexical variables,
local references, strict parsing and display-only recovery.

The separate fixture runner compared the
[published 1.0 library and cases](https://github.com/thesysdev/openui/tree/d347e541969ff2757e9f699977e5177bbfa3eb97/spec/fixtures/1.0).
The default display matched 58 of 58 programs. With `--strict`, 57 of 58
matched. The remaining case, `streaming/006-truncated-string-escape`,
expects visible text after an unterminated escape. The strict stream reports
an unterminated string and leaves the text reference unresolved. Both modes
matched all 12 interaction plans and 19 field validation cases. These checks
use a local host adapter and do not exercise native widgets or live providers.
