"""Offline comparisons against an existing OpenUI spec/fixtures/1.0 directory.

Run with python -B tools/conformance.py PATH. No downloads or file writes.
The host only projects Spool's public results into the fixture vocabulary.
No GUI, external service, clipboard or URL handler is invoked.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spool import Call, Ref, Runtime
from spool.editing import dumps, merge
from spool.schema import LibrarySpec
from spool.validation import validate


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fingerprint(root):
    """Bind the report to file names and contents, ignoring checkout CRLFs."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda p: p.as_posix()):
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
    return digest.hexdigest()


def same(a, b):
    """JSON has a numeric type. Booleans are distinct, including inside arrays."""
    if type(a) in (int, float) and type(b) in (int, float):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def first_diff(a, b, path="root"):
    """Point to the first divergent field without printing fixture contents."""
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"{path} length {len(a)} != {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            if not same(x, y):
                return first_diff(x, y, f"{path}[{i}]")
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            return f"{path} keys differ {sorted(a.keys() ^ b.keys())}"
        for key in a:
            if not same(a[key], b[key]):
                return first_diff(a[key], b[key], f"{path}.{key}")
    return path


def component_data(value, library):
    """Restore positional component arguments from the fixture summary."""
    if isinstance(value, list):
        return [component_data(v, library) for v in value]
    if isinstance(value, dict) and set(value) == {"type", "props"}:
        name, props = value["type"], value["props"]
        fields = library["schema"]["$defs"][name]["properties"]
        args = [component_data(props.get(key), library) for key in fields]
        while args and args[-1] is None:
            args.pop()
        return Call(name, tuple(args))
    return value


def diagnostics_match(observed, expected):
    """Match every occurrence. The fixture specifies which fields count."""
    if len(observed) != len(expected):
        return False
    remaining = list(observed)
    for required in sorted(expected, key=len, reverse=True):
        for i, item in enumerate(remaining):
            if all(k in item and same(item[k], v) for k, v in required.items()):
                remaining.pop(i)
                break
        else:
            return False
    return not remaining


class FixtureHost:
    """Map positional calls to the supplied fixture library, without prop repair."""

    def __init__(self, library, chunks, *, recovery):
        self.schema = library["schema"]["$defs"]
        self.runtime = Runtime(root_component=library["root"])
        for chunk in chunks:
            self.runtime.feed(chunk)
        self.runtime.finish()
        stream = self.runtime.stream
        committed = dict(stream.definitions)
        messages = list(stream.errors)
        self.view = LibrarySpec(library).validate(self.runtime, recovery=recovery)
        if stream.definitions != committed or stream.errors != messages:
            raise ValueError("render view mutated the strict parser result")
        if self.view.recovered and (not recovery or self.view.recovered in committed):
            raise ValueError("invalid text recovery")
        self.ids = {id(v): k for k, v in self.view.definitions.items()
                    if isinstance(v, Call)}
        self.controls = {}
        self.fields = defaultdict(dict)
        self.bindings = defaultdict(dict)
        self.tools = {}
        self.calls = []
        self.events = []
        self.cursor = 0

    def action(self, call):
        if not isinstance(call, Call) or not call.name.startswith("@"):
            raise ValueError("invalid action step")
        name = call.name[1:]
        args = []
        for i, arg in enumerate(call.args):
            if isinstance(arg, Ref) and (name == "Reset" or i == 0 and name in ("Set", "Run")):
                args.append(arg.name)
            else:
                args.append(self.view.resolve(arg))
        return {"action": name, "args": args}

    def tree(self):
        return self.project(self.view.root)

    def project(self, value, scope=None, parents=()):
        if isinstance(value, list):
            return [self.project(x, scope, parents) for x in value]
        if isinstance(value, dict):
            return {k: self.project(v, scope, parents) for k, v in value.items()}
        if not isinstance(value, Call):
            return value
        if value.name in ("Action", "@Action"):
            steps = self.view.resolve(value.args[0])
            return {"actions": [self.action(step) for step in steps]}
        if value.name.startswith("@"):
            return {"actions": [self.action(value)]}
        if id(value) in parents or len(parents) > 64:
            raise ValueError("recursive component path")
        if value.name not in self.schema:
            raise ValueError(f"unrecognized component {value.name} was retained")
        keys = list(self.schema[value.name]["properties"])
        if len(value.args) > len(keys):
            raise ValueError("component retained extra arguments")
        if value.name == "Form":
            scope = self.view.resolve(value.args[0])
        if value.name in ("Input", "Button") and id(value) in self.ids:
            self.controls[self.ids[id(value)]] = (value, scope)
        props = {}
        for key, arg in zip(keys, value.args):
            if (value.name in ("Input", "Select") and key == "value"
                    and isinstance(arg, Ref) and arg.name.startswith("$")):
                props[key] = {"$binding": arg.name}
            else:
                prop = self.view.resolve(arg)
                if prop is not None:
                    props[key] = self.project(prop, scope, parents + (id(value),))
        return {"type": value.name, "props": props}

    def _drain(self):
        """Only calls reaching a registered fixture tool count as invocations."""
        while self.cursor < len(self.runtime.events):
            event = self.runtime.events[self.cursor]
            self.cursor += 1
            if event["type"] not in ("query", "mutation"):
                self.events.append(event)
                continue
            params = event["params"]
            tool = params["tool"]
            if tool not in self.tools:
                accepted = self.runtime.settle(params["requestId"], error="Tool not found")
            else:
                call = {"tool": tool, "args": params["args"]}
                if not self.calls or not same(self.calls[-1], call):
                    self.calls.append(call)
                accepted = self.runtime.settle(params["requestId"], self.tools[tool])
            if not accepted:
                raise ValueError("fixture reply was rejected")

    def interact(self, plan):
        if self.view.recovered or self.runtime.streaming:
            raise ValueError("preview is noninteractive")
        for step in plan["interactions"]:
            if "tool" in step:
                self.tools[step["tool"]] = step["result"]
                continue
            self._drain()
            if "type" in step:
                identifier, text = step["type"]
                node, scope = self.controls[identifier]
                if node.name != "Input":
                    raise ValueError("typing into a non-Input")
                key = self.view.resolve(node.args[0])
                self.fields[scope][key] = {"value": text, "componentType": "input"}
                if len(node.args) > 2 and isinstance(node.args[2], Ref):
                    binding = node.args[2].name
                    self.bindings[scope][key] = binding
                    self.runtime.set(binding, text)
            elif "click" in step:
                node, scope = self.controls[step["click"]]
                if node.name != "Button":
                    raise ValueError("clicking a non-Button")
                self.runtime.dispatch(node.args[1], self.fields[scope], scope,
                                      bindings=self.bindings[scope])
            else:
                raise ValueError("unsupported interaction")
            self._drain()
        self._drain()
        expected = plan["expected"]
        if set(expected) - {"events", "state", "toolCalls"}:
            raise ValueError("unrecognized interaction expectation")
        if len(expected["events"]) != len(self.events):
            return False
        for actual, wanted in zip(self.events, expected["events"]):
            for key, value in wanted.items():
                if key not in actual and not (key == "formName" and value is None):
                    return False
                if not same(actual.get(key), value):
                    return False
        for key, value in expected.get("state", {}).items():
            if key not in self.runtime.state or not same(self.runtime.state[key], value):
                return False
        return "toolCalls" not in expected or same(self.calls, expected["toolCalls"])


def run(root, recovery):
    library = load(root / "library.json")
    totals, passed = Counter(), Counter()
    cases = sorted(p for p in root.glob("*/*") if p.is_dir() and p.name[:1].isdigit())
    if not cases:
        raise ValueError("No fixture directories found")
    print("Local fixture fingerprint", fingerprint(root))
    print("Fixture directories", len(cases))
    print("View", "display" if recovery else "strict")

    def check(group, label, ok, detail=""):
        totals[group] += 1
        if ok:
            passed[group] += 1
        else:
            print("DIFF", group, label, detail)

    for folder in cases:
        label = folder.relative_to(root).as_posix()
        if (folder / "validation.json").exists():
            for n, item in enumerate(load(folder / "validation.json")["cases"], 1):
                actual = validate(item["value"], item["rules"]) is None
                check("validation", f"{label} #{n}", actual is item["valid"])
            continue
        expected = load(folder / "expected.json")
        unhandled = set(expected) - {"root", "errors", "errorObjects", "unresolved",
                                     "orphans", "state", "statements", "incomplete"}
        if unhandled:
            raise ValueError(f"unhandled expectations in {label}: {sorted(unhandled)}")
        prior_failures = sum(totals.values()) - sum(passed.values())
        if (folder / "patch.oui").exists():
            source = (folder / "input.oui").read_text(encoding="utf-8")
            patch = (folder / "patch.oui").read_text(encoding="utf-8")
            merged = merge(source, patch)
            names = re.findall(r"^(\$?[A-Za-z_]\w*)\s*=", merged, re.MULTILINE)
            check("edit order", label, names == expected["statements"])
            runs = [[merged]]
        elif (folder / "chunks.json").exists():
            chunks = load(folder / "chunks.json")
            runs = [chunks, ["".join(chunks)]]
        else:
            runs = [[(folder / "input.oui").read_text(encoding="utf-8")]]
        diagnostics, states, reasons, hosts = [], [], [], []
        for chunks in runs:
            host = FixtureHost(library, chunks, recovery=recovery)
            hosts.append(host)
            try:
                tree = host.tree()
                if not same(tree, expected["root"]):
                    reasons.append(first_diff(tree, expected["root"]))
            except ValueError as exc:
                reasons.append(str(exc))
            diagnostics.append(host.view.errors)
            states.append(host.runtime.state)
        check("root", label, not reasons, reasons[0] if reasons else "")
        if any(h.view.recovered for h in hosts):
            print("READ-ONLY TEXT", label, sorted({h.view.recovered for h in hosts if h.view.recovered}))
        if "-roundtrip-" in folder.name:
            ok = False
            if not reasons:
                text = dumps({"root": component_data(tree, library)})
                ok = same(FixtureHost(library, [text], recovery=recovery).tree(), expected["root"])
            check("round trip", label, ok)
        for key in ("errors", "errorObjects"):
            if key in expected:
                check(key, label, all(diagnostics_match(d, expected[key]) for d in diagnostics),
                      f"expected {expected[key]}, observed {diagnostics}")
        for key in ("unresolved", "orphans"):
            actual = [set(getattr(h.view, key)) for h in hosts]
            check(key, label, all(names == set(expected[key]) for names in actual),
                  f"expected {expected[key]}, observed {actual}")
        check("incomplete", label, all(h.runtime.stream.incomplete is expected["incomplete"]
                                       and h.view.incomplete is expected["incomplete"] for h in hosts))
        if "state" in expected:
            check("default state", label, all(same(s, expected["state"]) for s in states))
        failures = sum(totals.values()) - sum(passed.values())
        check("programs", label, failures == prior_failures)
        if (folder / "interactions.json").exists():
            try:
                ok = host.interact(load(folder / "interactions.json"))
            except (ValueError, KeyError, IndexError) as exc:
                check("interactions", label, False, str(exc))
            else:
                check("interactions", label, ok)
    for group in totals:
        print(f"{group}: {passed[group]}/{totals[group]}")
    print("Outside scope: native widget behavior and live tool providers.")
    return 0 if passed == totals else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path, help="Local spec/fixtures/1.0 directory")
    parser.add_argument("--strict", action="store_true",
                        help="Use only committed definitions, disabling display recovery")
    args = parser.parse_args()
    if not (args.fixtures / "library.json").is_file():
        parser.error("Expected a local fixture directory containing library.json")
    sys.exit(run(args.fixtures, recovery=not args.strict))
