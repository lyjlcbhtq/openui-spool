# Spool runtime

The runtime uses Python 3.10 or newer with only standard-library dependencies.
`Runtime` owns the value store and the host event queue. A renderer owns the
widgets and reads their props from the runtime on each update. Importing this
module creates no windows or background tasks.

## Try a round trip

Run this from the project directory. It exercises the same API as the Tk view.

```python
from spool import Ref, Runtime

rt = Runtime()
rt.feed('root = Stack([note, save, summary])\n$note = ""\n$n = 0\n')
rt.feed('note = Input("memo", "Write a memo", "text", null, $note)\n')
rt.feed('save = Button("Save " + $n, Action([@Set($n, $n + 1), '
        '@ToAssistant("Saved", {memo:$note, count:$n})]))\n')
rt.feed('summary = $n > 0 ? TextContent($note + " × " + $n) : null')
rt.finish()

field = rt.resolve(Ref("note"))
binding = field.args[4]
assert rt.resolve(binding) == ""
rt.set(binding.name, "Graph paper")
button = rt.resolve(Ref("save"))
assert rt.resolve(button.args[0]) == "Save 0"
rt.dispatch(button.args[1])
assert rt.resolve(button.args[0]) == "Save 1"
summary = rt.resolve(Ref("summary"))
assert rt.resolve(summary.args[0]) == "Graph paper × 1"
assert rt.events[-1]["params"]["context"] == {"memo": "Graph paper", "count": 1}
```

Keep the original `Ref` when wiring an input. `resolve` returns the selected
component or action with its arguments deferred. For a conditional layout, read
`rt.resolve(rt.root())` again after edits. An explicit `root` has priority. The
default fallback is the first component call. Set `Runtime(root_component="Stack")`
to require that particular fallback. Both fallbacks report a `no-root` warning.

## Values and state

The [language reference](https://github.com/thesysdev/openui/blob/d347e541969ff2757e9f699977e5177bbfa3eb97/spec/language.md#3-evaluation)
defines the operator behavior. Logical operators return the deciding operand.
Array projection retains null cells for missing properties. A missing direct
reference in an array is omitted, keeping a streamed list compact.

Spool handles all 14 [documented built-ins](https://www.openui.com/docs/openui-lang/functions).
`@Count`, `@First`, `@Last`, `@Sum`, `@Avg`, `@Min` and `@Max` aggregate
arrays. `@Sort` and `@Filter` accept dotted field paths. `@Round`, `@Abs`,
`@Floor` and `@Ceil` operate on scalars and nested arrays. `@Each` captures
the current item inside an inline component or action, leaving references
to live state intact. A nested iterator can shadow an outer variable.

[State defaults](https://www.openui.com/docs/openui-lang/reactive-state)
read prior defaults and ordinary statements. Editing an input writes its
`$variable` through `set`. Later chunks preserve the edit. `@Reset` restores
the latest declared default. Use one runtime per independent program.

## Events and tool replies

Pass the raw action to `dispatch(action, fields=None, form_name=None, *, bindings=None)`.
An [action plan](https://www.openui.com/docs/openui-lang/actions) uses
`Action([...])`. Nested plans run in order. A bare list is data.
`@ToAssistant` and `@OpenUrl` emit `continue_conversation` and `open_url`.
A page event includes the state at that step plus the host's field snapshot.
A named form scopes the supplied fields under the form name.
Pass `bindings={"memo": "$note"}` alongside a field named `memo` to read its
live value at every event, including after an earlier `@Set`, a reset or a
completed mutation. Use the host's field map to provide bindings. Each key
must identify an existing field and each target must be a `$variable`.
Unbound fields keep their value from the start of the click.

[Queries and mutations](https://www.openui.com/docs/openui-lang/queries-mutations)
are requests to the host. No URL, database, clipboard or shell is accessed.
Only host code can authorize a tool, run it and report the result.

```python
from spool import Ref, Runtime

rt = Runtime()
rt.feed('root = TextContent(@Count(stock.rows))\n')
rt.feed('stock = Query("inventory", {room:7}, {rows:[]})')
rt.finish()
event = rt.events[-1]
assert event["type"] == "query"
request = event["params"]
assert request["args"] == {"room": 7}
assert rt.settle(request["requestId"], {"rows": [{"id": 2}]})
assert rt.resolve(Ref("stock"))["rows"][0]["id"] == 2
```

Read new events after each update. The host can clear `events` after consuming
them. Each request includes `requestId`, `ref`, `tool` and `args` under
`params`. A query starts only after `finish()`. Dependent queries wait for
their inputs. Superseded replies return `False` from `settle`. A host can
call `poll()` on its timer for periodic refresh. The previous result stays
visible while a request is pending.

A mutation starts only through `@Run`. Its plan waits until the host replies.
A second click cannot submit the same pending mutation. On failure, call
`rt.settle(request_id, error="Unavailable")`. The remaining steps are canceled.
An offline viewer can leave the request pending and inspect the event.

### Registering a function or action

```python
from spool import Extension, Runtime

rt = Runtime(extensions={
    "LineTotal": Extension({"qty": int, "rate": (float, 2.5)},
                           lambda qty, rate: qty * rate, float),
    "Mark": Extension({"id": str}),
})
```

The host supplies trusted, synchronous functions. Parameter order defines
argument order. A type alone means required. A pair gives a type and default.
Both `int` and `float` describe the language's number type. An extension
without a function emits its name as an event with named parameters.
`@Upper` and `@CopyToClipboard` are included examples. Unknown calls evaluate
to null with an `unknown-function` diagnostic.

## Field checks

`spool.validation.validate(value, rules)` returns the first English error or
`None`. It checks `required`, `email`, `url`, `numeric`, `minLength`,
`maxLength`, `min`, `max` and a fixed-width subset of `pattern`. Optional
empty values pass. String length rules use
UTF-16 code units. Numeric checks accept a decimal prefix as in the
[form rules](https://github.com/thesysdev/openui/blob/d347e541969ff2757e9f699977e5177bbfa3eb97/spec/language.md#54-validation-rules).
For example, `12abc` passes `numeric`. URL checks inspect the scheme and host
locally.

### Fixed-width patterns

For a ticket with two uppercase letters and three ASCII digits, use
`^[A-Z]{2}\d{3}$`. Write the backslash twice in the OpenUI string.

```text
root = Input("ticket", "AA123", "text", {pattern: "^[A-Z]{2}\\d{3}$"})
```

The rule accepts `AA123` and rejects `aa123`, `AA１２３` and trailing whitespace.
Both anchors are required. Each position accepts a printable literal, an
escaped metacharacter, `\d` or a positive class such as `[A-Za-z0-9_-]`.
Classes contain printable ASCII members. Ranges stay within `0-9`, `A-Z`
or `a-z`. A literal hyphen goes first or last. Classes exclude brackets,
backslashes and carets. A fixed `{n}` repeats the preceding position 1–64
times using decimal digits without leading zeros. The decoded pattern and
the total matched width each have a separate 256-character limit.

The reader builds one allowed character set per position and compares the
entire string by Unicode code point. It never passes supplied patterns to
a regular expression engine or backtracks. An empty pattern disables this
check. Unsupported syntax, including groups, alternation, wildcards and
variable repeats, reports an error on a nonempty field. A mismatch gets
a separate format error.

## Boundaries and verification

A read has 32,768 work units and a depth limit of 96. Data collections allow
4,096 items, individual strings 65,536 characters and action plans 128 steps
including wrappers. The runtime retains up to 64 distinct diagnostics and
the 128 most recent events. A failed expression leaves other props readable.
The rendered tree has separate widget limits.

Numeric operations use finite values. For portability, text sorting uses
Unicode decomposition, case folding and lower-case precedence. It can differ
from locale-specific ICU collation. Extensions use the Python type declarations
above, with no general JSON Schema validator. The renderer and host decide
which components to support and how to store form fields.

```sh
python -B -m unittest discover -s tests -p "test_runtime.py"
```

The 46 local tests cover streaming, references, coercion, built-ins, row
actions, extension schemas, field rules, query ordering, stale replies,
mutation failure and resource limits. These tests use independent examples
guided by the [upstream fixtures](https://github.com/thesysdev/openui/tree/d347e541969ff2757e9f699977e5177bbfa3eb97/spec/fixtures/1.0).
They do not establish full language conformance.
