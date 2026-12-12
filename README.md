# Spool

**Start typing before the answer finishes.** Spool turns a stream of [OpenUI Lang](https://www.openui.com/docs/openui-lang/syntax) into native Python/Tk widgets. A passenger can type a name while the seat selector, price and action buttons are still arriving. Each new definition fills its own place in the widget tree.

[Watch the 85-second demo](https://youtu.be/b4tyV8BLMQQ) · [Read the fixture results](evidence/conformance.md) · [See the native renderer](spool/renderer.py)

![The Spool inspector shows OpenUI Lang at left and a native fare selector at right. A local host event includes the chosen fare.](evidence/action.png)

## Install and run

Use Python 3.10+ with Tk 8.6 and a desktop display. The application imports only the Python standard library. On Linux, install your distribution's Tk bindings if `python -m tkinter` cannot open the test window. On Windows the launcher `py` can replace `python`.

```sh
git clone https://github.com/lyjlcbhtq/openui-spool.git
cd openui-spool
python -m spool --tour
```

The tour drives real controls with illustrative local data. Press **Esc** to take over. No account, key or network connection is needed after checkout.

For a single portable file, run `python tools/package.py` and then `python Spool.pyz --tour`. The archive contains the same source and three sample programs. A local Python installation with Tk is still required.

## Try to break it

| What to do | What to watch |
| --- | --- |
| Run `python -m spool` and choose **Replay**. Type in Passenger as soon as it appears. | The original entry survives subsequent chunks. Try moving the caret into the middle of the name. |
| Choose **First class** and click **Request seat**. | The total changes to CHF 98. The host receives the passenger, class and computed fare. No reservation is made. |
| Click **Reset**, then **Request seat**. | Required-field validation blocks the next request. |
| Open **Dispatch**, select a table row, then choose **Delayed**. | Bars become lines. The table retains its selection. Hover over data or use the arrow keys in the chart. |
| Open **Lost & found**, filter by priority, review the first item. | `@Filter` and `@Each` select two rows. The event carries ID A84 and the counter increments. |
| Edit a statement on the left and press **Ctrl+Enter**. | Diagnostics stay local. A broken statement need not invalidate the next one. **Run edits** starts a fresh session. |

![A native table and two chart series in the dispatch example](evidence/dispatch.png)

### Stream any compatible answer

The inspector accepts UTF-8 on standard input. An incrementally decoded, bounded queue keeps the producer off the Tk thread. For a repeatable example on any platform, run this from the project directory.

```sh
python -u examples/producer.py | python -m spool --stdin
```

To apply an OpenUI edit reply before replay, run the following.

```sh
python -m spool examples/alpine.oui --patch examples/upgrade.patch --replay
```

### Embed in an existing window

```python
import tkinter as tk
from spool.renderer import Renderer

window = tk.Tk()
view = Renderer(window)
view.pack(fill="both", expand=True)
view.feed('root = Card([heading, name, send])\n$who = ""\n')
view.feed('heading = TextContent("Who is travelling?", "lg")\n')
view.feed('name = Input("person", "", "text", null, $who)\n')

def complete():
    view.feed('send = Button("Continue", @ToAssistant("Next", {name: $who}))\n')
    view.finish()

window.after(3000, complete)
window.mainloop()
```

Read `view.runtime.events` in an `on_change` callback. Feed text and call `view.render()` after host-driven changes on the Tk thread. See the [runtime examples](evidence/runtime.md) for query replies, mutations, named forms and extensions. Supply `components={"RailPass": RailPass}` to register a trusted widget that accepts positional props via `update_data`. [RailPass](spool/pass_art.py) draws the mountains and train with Tk Canvas. It is a sample extension.

## How a chunk becomes a control

```mermaid
flowchart LR
    A[UTF-8 chunks] --> B[Bounded parser]
    B --> C[Committed definitions]
    B -. literal text preview .-> E
    C --> D[Runtime and state]
    D --> E[Optional library validation]
    E --> F[Retained Tk slots]
    F -->|field edits and clicks| D
    D --> G[Host events]
    G -->|explicit reply| D
```

- [Reader](evidence/language.md) handles forward references, fences, multiline calls, member access, indexing and operators. An incomplete literal can appear read-only. An incomplete action cannot become a button.
- [Runtime](spool/runtime.py) evaluates expressions on demand. A named form snapshots its own fields. A mutation waits for an explicit host reply before continuing its action chain.
- [Library checks](evidence/schema.md) accept an optional OpenUI LibrarySpec. This is a focused JSON Schema subset. The inspector uses the built-in Tk widget signatures and permissive diagnostics by default.
- [Renderer](spool/renderer.py) keys widgets by their source slot and kind. Bound fields also carry form, name, input type and binding identity. A new sibling cannot erase a draft. Changing a password field into a different input cannot reuse its text.
- [Editor](spool/editing.py) applies completed patches atomically, prunes unreachable definitions, and round-trips the result through the reader.

**Widget coverage** includes Stack, Card, CardHeader, TextContent, Text, Heading, Title, Stat, Metric, Tag, Divider, Separator, Form, FormControl, Input, Select, SelectItem, Checkbox, Switch, Buttons, Button, Tabs, TabItem, Table, Col, BarChart, LineChart, AreaChart and Series. SelectItem, TabItem, Col and Series provide configuration for their parent.

## Verification and limits

```sh
python -B -m unittest discover -s tests
```

[Local test output](evidence/test-output.txt) covers the parser, runtime, edit replies, schema, chart geometry and real Tk widgets. A desktop display is needed for all GUI checks. The [pinned OpenUI 1.0 fixture replay](evidence/conformance.md) compares the display view against 58 programs, 12 interaction plans and 19 field checks. All matched. With display recovery disabled, 57 programs match. The strict reader preserves an error when a stream ends midway through a quoted escape. The view can show the literal without changing the committed program. These comparisons do not certify full language or visual compatibility.

The current focus is forms, typed data and interactive charts. Layout and typography use Tk conventions. Some optional style props and placeholders are ignored. Tables cap data at 80 rows and ten columns, and the renderer caps the live tree at 256 slots and 24 levels. The inspector shows local events and sample state. Use synthetic inputs. A host must decide which requests to service and which fields may leave the machine. No tool, clipboard action, URL navigation or model call is automatically performed by the demo.

Built for the **Renderer** track of [Burn the Chat](https://www.burnthechat.com/). Development, testing and documentation used OpenAI Codex. The screencast uses synthetic narration. The examples replay authored OpenUI Lang fixtures. The itinerary, fares, dispatch data and lost items are illustrative. Spool is an independent implementation informed by the [OpenUI language specification](https://github.com/thesysdev/openui/blob/d347e541969ff2757e9f699977e5177bbfa3eb97/spec/language.md).
