# OpenUI fixture replay

**The display view matched all 58 programs, all 12 interaction plans and all
19 validation checks.** A separate run restricted to committed definitions
matched 57 of the 58 programs. Both modes used the same upstream files and
the same comparisons. The difference concerns one truncated text string.

Tested on Windows with CPython 3.12.10, 13 December 2026. This is a local
replay against the [upstream OpenUI 1.0 fixture suite](https://github.com/thesysdev/openui/tree/d347e541969ff2757e9f699977e5177bbfa3eb97/spec/fixtures/1.0).
The test host uses the supplied library and checks the outputs of Spool's
parser, runtime, schema pass, editor and field validator. Native Tk layout
and external tool services are outside this test.

## Reproduce offline

From the Spool repository root, point the runner at the fixture directory of
a local OpenUI checkout at commit `d347e541969ff2757e9f699977e5177bbfa3eb97`.
The directory must contain `library.json` and all eight case areas.

```sh
python -B tools/conformance.py ../openui/spec/fixtures/1.0
python -B tools/conformance.py ../openui/spec/fixtures/1.0 --strict
```

The first command uses the normal `LibrarySpec.validate` display view and
returned **0**. The second passes `recovery=False` to the same API and
returned **1** for the documented mismatch. Both commands return a nonzero
status whenever a requested comparison fails.

The [runner](../tools/conformance.py) reads local files only. It prints the
fixture fingerprint, each differing field, and a count for every comparison.
The upstream samples are external to this repository. The tested input
contained 144 files and 59 case directories. One directory supplies the
19 validation checks. The other 58 supply programs. The 12 interaction plans
are additional checks on those same programs.

The SHA-256 fingerprint of the fixture tree was
`f8e0223a6033fba495682c2752c8ab9d754a0cdd15ed05b35c306be85c7b950a`.
The runner hashes each sorted relative path, a zero byte, and the binary
SHA-256 of that file after normalizing CRLF to LF. Compare this fingerprint
before comparing counts across checkouts.

## Program results

| Area | Display | Strict | What the cases exercise |
| --- | ---: | ---: | --- |
| Actions | 10 / 10 | 10 / 10 | Single steps, ordered plans, custom actions, context and references |
| Editing | 5 / 5 | 5 / 5 | Replace, append, delete, remove unreachable definitions, fenced patches and fallback entry |
| Entry | 7 / 7 | 7 / 7 | Root selection, invalid entries and multiline conditions |
| Errors | 12 / 12 | 12 / 12 | Component slots, required props, excess arguments and function diagnostics |
| Evaluation | 9 / 9 | 9 / 9 | Reference cycles, coercion, projection, sorting and custom functions |
| Grammar | 7 / 7 | 7 / 7 | Fences, comments, literals, precedence, digit fields and serialization |
| State | 4 / 4 | 4 / 4 | Default store, binding and form scope |
| Streaming | 4 / 4 | 3 / 4 | Chunk boundaries, late fences, multiline conditions and a cut-off string |

The [fixture contract](https://github.com/thesysdev/openui/blob/d347e541969ff2757e9f699977e5177bbfa3eb97/spec/fixtures/1.0/README.md)
defines the comparison. Booleans are distinct from numbers throughout.
Both the supplied chunk sequence and the joined text must match for each
streaming case. The serializer case also rebuilds a positional component
tree from the rendered summary, serializes it and checks the reparsed result.

| Comparison | Display | Strict |
| --- | ---: | ---: |
| Complete root tree, including action arguments and binding markers | 58 / 58 | 57 / 58 |
| Diagnostic multiset with every requested statement ID | 58 / 58 | 57 / 58 |
| Unresolved names | 58 / 58 | 57 / 58 |
| Orphan names | 58 / 58 | 58 / 58 |
| Incomplete flag | 58 / 58 | 58 / 58 |
| Exact initial state when supplied | 17 / 17 | 17 / 17 |
| Merged statement order | 5 / 5 | 5 / 5 |
| Requested structured error fields | 1 / 1 | 1 / 1 |
| Rendered tree round trip | 1 / 1 | 1 / 1 |

### The single difference

[Streaming case 006](https://github.com/thesysdev/openui/tree/d347e541969ff2757e9f699977e5177bbfa3eb97/spec/fixtures/1.0/streaming/006-truncated-string-escape)
ends immediately after a backslash in an unfinished string. Upstream
implicitly closes the string and its component. Spool's strict view after
`finish()` keeps the root, omits its unfinished child, reports
`parse-failed`, and leaves `t` unresolved. Both modes report `incomplete = true`.

The display view can show a new `Text` or `TextContent` node whose
arguments are all literal strings. It resolves the missing text in this
case and removes the corresponding truncation error from its own display
diagnostics. The runner checks that constructing the view
leaves the parser's committed definitions and errors unchanged. It reports
the recovered name and refuses to dispatch interactions on a recovered view.

## Interaction and validation results

The test host mounts the fixture library's Input, Form and Button roles in
memory. A typed input updates Spool's state binding when present. Clicks use
`Runtime.dispatch`. Tool replies use only the fixture's canned data.
Unknown tools return an error to the runtime. URL and clipboard requests
are captured as events without opening a URL or changing the clipboard.

All **12 / 12** plans matched the event count, event order, requested event
fields, specified final state keys and any listed tool calls. Only consecutive
identical tool invocations are collapsed, as the upstream contract requires.
The independent [validation suite](https://github.com/thesysdev/openui/tree/d347e541969ff2757e9f699977e5177bbfa3eb97/spec/fixtures/1.0/state/005-validation-rules)
matched **19 / 19** pass-or-fail outcomes. Its pattern examples exercise
the supported fixed-width subset.

## Editing contract

`spool.editing.merge(program, patch)` consumes a completed edit reply. It
returns normalized OpenUI text and raises `ValueError` for an invalid
program or patch. Apply the result only after the call succeeds.

```python
from spool.editing import merge

page = 'root = Stack([note])\nnote = Text("Draft")'
updated = merge(page, 'note = Text("Reviewed")')
```

Replacement keeps the original position. New names append in patch order.
Top-level `null` in a patch removes a declaration. The editor follows
references from `root`, state defaults and tools, respecting local `@Each`
bindings. It keeps every surviving name if `root` is absent. The host owns
the live state store. A patch changes source declarations only. Comments
and original formatting are discarded. `dumps` verifies that the normalized
text parses back to the same typed expression tree.
