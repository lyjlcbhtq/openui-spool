# How Spool reads OpenUI Lang

Spool reads the language directly in Python 3.10 or newer. The parser uses the
standard library. It produces data for a renderer and never invokes a component,
opens a URL, imports user code, or dispatches a tool.

## Follow a statement across chunks

The following example runs from the repository root.

```python
from spool.lang import Call, Ref, Stream

reader = Stream()
assert reader.feed('root = Card([title])\ntitle = TextContent("Hel') == {"root"}
assert reader.definitions["root"] == Call("Card", ([Ref("title")],))
assert reader.preview() == {"title": Call("TextContent", ("Hel",))}
assert "title" not in reader.definitions
assert reader.feed('lo")\n') == {"title"}
assert reader.finish() == set()
assert reader.errors == []
```

`feed` accepts decoded text. A physical newline commits a complete statement.
Open brackets, raw newlines inside strings, and unfinished ternary branches
extend it. A leading `?` on a later line can reopen the most recent statement.
Only that statement is reconsidered. `finish` flushes a final line without a
newline. It is safe to call twice.

The return set names the definitions a renderer needs to revisit. Replaying
the same declaration is a no-op. A change from `1` to `true` counts, even
inside nested objects. A new content section or the first valid fenced
program can invalidate earlier names.

`pending` exposes the unfinished text. `preview()` returns an optional,
read-only overlay containing at most one draft. It can close quotes and
brackets for display. A repaired draft cannot override a committed name.
The preview excludes direct actions, tool calls and unknown function calls.
References remain unresolved, so hosts must keep previews noninteractive.
Only `definitions` should enter event routing.

`incomplete` remains true when a response ends inside a string or an open
delimiter. After `finish()`, the overlay is restricted to a new `Text` or
`TextContent` component whose arguments are all literal strings. The
diagnostic stays visible and the draft stays out of `definitions`.

## Syntax and representation

| Source construct | Representation |
| --- | --- |
| `root = Card([title])` | A dictionary entry holding a frozen `Call` with positional arguments |
| `title`, `$filter` | Frozen `Ref` with the original spelling, including `$` |
| `orders.rows.name` | Two nested `Call("@Get", ...)` nodes for field access and column projection |
| `rows[i + 1]` | `Call("@Index", ...)` with a computed key |
| `@Sum(values)`, `@Set($n, 1)` | A call retaining the leading at sign |
| `!`, unary `-`, binary operators | The operator itself is the call name. Negative number literals are stored directly. |
| `cond ? yes : no` | A right-associative `Call("?:", (cond, yes, no))` |
| Objects, arrays and literals | `dict` with string keys, `list`, `str`, `int`, `float`, `bool` and `None` |

The expression parser applies the precedence in the
[OpenUI 1.1 grammar](https://github.com/thesysdev/openui/blob/eaac2468cb7248f69bcd2097c017a40ac5280868/spec/language.md#1-grammar).
It handles either quote style, JSON escapes in double quotes, optional and
trailing commas, line comments, CRLF, code fences, and the content section
of a stored message. It skips `openui-js` script blocks. Components and
functions are independent of any one component library. The runtime owns
reference resolution, type checks, state, and the semantics of actions.

## Strict boundaries

The parser deliberately takes a conservative approach to incomplete input.
`parse(text)` raises `ValueError` with line and column diagnostics.
`Stream` collects diagnostics and retains the last good definition. A fresh
assignment outside a string can recover from an unclosed group.

The reader requires a complete statement before committing it.
`finish` reports any missing delimiter as an error.
Unsupported characters, invalid escapes in double quotes, malformed fields,
trailing expressions and prose outside a selected program produce diagnostics.
One trailing semicolon is accepted. Inline assignment inside an expression
is unsupported. Declare state on its own line and use `@Set` in an action.
The parser reserves `@Get` and `@Index` internally. A host supplies a new
`Stream` for an independent response.

| Bound | Maximum |
| --- | ---: |
| Characters per stream | 1,048,576 |
| Characters per statement | 65,536 |
| Definitions | 2,048 |
| Tokens per statement | 8,192 |
| Numeric literal length | 128 |
| Nesting and expression depth | 64 |
| Stored diagnostics | 32 |

Non-finite numeric literals and unpaired Unicode surrogates are rejected.
Global source, statement length or definition exhaustion stops the reader.
Token and depth errors are local to the affected statement.

## Reproduce the checks

```sh
python -B -m unittest discover -s tests -p "test_lang.py"
```

The 26 local tests include a split at every character boundary of a mixed
CRLF program, a one-character-at-a-time replay, 250 seeded malformed streams,
Unicode and quoting checks, expression shape assertions, recovery after a
bad update and limit tests. These are focused parser tests. The upstream
[conformance fixtures](https://github.com/thesysdev/openui/tree/main/spec/fixtures/1.0)
also cover rendering and interaction.

The examples exercise the public [syntax](https://www.openui.com/docs/openui-lang/syntax),
[reactive state](https://www.openui.com/docs/openui-lang/reactive-state),
[functions](https://www.openui.com/docs/openui-lang/functions) and
[actions](https://www.openui.com/docs/openui-lang/actions) interfaces.
