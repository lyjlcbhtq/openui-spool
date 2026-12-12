"""Toolkit-independent OpenUI expression interpreter and host event queue.

No program text is executed as Python. Only a trusted host can register a
function, service a tool request, or decide what to do with an emitted event.
"""
from __future__ import annotations

import math
import re
import time
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from functools import cmp_to_key
from graphlib import CycleError, TopologicalSorter
from typing import Callable

from .lang import Call, Ref, Stream

_OPERATORS = {"+", "-", "*", "/", "%", "!", "==", "!=", ">", "<", ">=", "<=", "||", "&&", "?:"}
_AGGREGATES = {"@Count", "@Sum", "@Avg", "@Min", "@Max", "@First", "@Last"}
_MATH = {"@Round", "@Ceil", "@Floor", "@Abs"}
_FUNCTIONS = _AGGREGATES | _MATH | {"@Each", "@Sort", "@Filter", "@Get", "@Index"}
_ACTIONS = {"Action", "@Action", "@Set", "@Reset", "@ToAssistant", "@OpenUrl", "@Run"}
_TOOLS = {"Query", "Mutation"}
_STATE = re.compile(r"\$[a-zA-Z_][a-zA-Z_0-9]*")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_RADIX = re.compile(r"0(?:[xX][0-9a-fA-F]+|[oO][0-7]+|[bB][01]+)")
_SURROGATE = re.compile(r"[\ud800-\udfff]")
_MISSING = object()
_MAX_DEPTH = 96
_MAX_ITEMS = 4096
_MAX_STRING = 65536
_MAX_EVENTS = 128
_MAX_STEPS = 128


class _Limit(ValueError):
    """Abort this expression rather than growing an unbounded result."""


@dataclass
class _Budget:
    remaining: int = 32768

    def spend(self, depth=0, cost=1):
        self.remaining -= cost
        if self.remaining < 0 or depth > _MAX_DEPTH:
            raise _Limit("expression depth or work limit exceeded")

    def text(self, value):
        if len(value) > _MAX_STRING:
            raise _Limit("string length limit exceeded")
        if _SURROGATE.search(value):
            raise ValueError("unpaired surrogate")
        self.spend(cost=len(value) // 32)
        return value


def _data(value, budget=None, depth=0):
    """Validate and detach a JSON-like value across a host or state boundary."""
    budget = budget or _Budget()
    budget.spend(depth)
    if value is None or type(value) is bool:
        return value
    if type(value) is str:
        return budget.text(value)
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise ValueError("non-finite number")
        return value
    if type(value) in (list, dict):
        if len(value) > _MAX_ITEMS:
            raise _Limit("collection size limit exceeded")
        if isinstance(value, list):
            return [_data(v, budget, depth + 1) for v in value]
        if all(type(k) is str for k in value):
            return {budget.text(k): _data(v, budget, depth + 1) for k, v in value.items()}
    raise ValueError("expected plain data")


def _same(a, b):
    """Keep nested booleans distinct from numbers when checking for changes."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _parse_number(value):
    """Return None for a non-number, preserving the distinction from zero."""
    if type(value) in (int, float):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip().strip("\ufeff").strip()
    if not text:
        return 0
    if _DECIMAL.fullmatch(text):
        number = float(text)
    elif _RADIX.fullmatch(text):
        try:
            number = float(int(text, 0))
        except OverflowError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _num(value):
    if value is True:
        return 1
    return _parse_number(value) or 0


def _truth(value):
    return isinstance(value, (dict, list, Call)) or bool(value)


def _text(value, budget):
    if value is None:
        return ""
    if type(value) is str:
        return budget.text(value)
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) in (float, int):
        if not value:
            return "0"
        rep = repr(float(value))
        if 1e-6 <= abs(value) < 1e21:
            return format(Decimal(rep), "f").removesuffix(".0")
        return rep.replace("e-0", "e-").replace("e+0", "e+")
    if isinstance(value, list):
        budget.spend(cost=len(value))
        return budget.text(",".join(_text(v, budget) for v in value))
    return "[object Object]"


def _equal(a, b, budget):
    if a is None or b is None:
        return a is b
    objects = (list, dict, Call)
    if isinstance(a, objects) and isinstance(b, objects):
        return a is b
    if isinstance(a, objects):
        a = _text(a, budget)
    if isinstance(b, objects):
        b = _text(b, budget)
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    x = int(a) if isinstance(a, bool) else _parse_number(a)
    y = int(b) if isinstance(b, bool) else _parse_number(b)
    return x is not None and x == y


def _binary(op, a, b, budget):
    if op == "+" and (isinstance(a, str) or isinstance(b, str)):
        return budget.text(_text(a, budget) + _text(b, budget))
    if op in ("==", "!="):
        return _equal(a, b, budget) == (op == "==")
    x, y = _num(a), _num(b)
    if op == "+":
        return x + y
    if op == "-":
        return x - y
    if op == "*":
        return x * y
    if op == "/":
        return x / y if y else 0
    if op == "%":
        return math.fmod(x, y) if y else 0
    return {">": x > y, "<": x < y, ">=": x >= y, "<=": x <= y}.get(op, False)


def _member(obj, key, pluck, budget):
    if obj is None or key is None:
        return None
    if isinstance(key, str) and key in {"__openui_errors", "__openui_loading", "__openui_refetching"}:
        return None
    if isinstance(obj, dict):
        return obj.get(key) if isinstance(key, str) else None
    if isinstance(obj, list):
        if type(key) in (float, int) and 0 <= key < len(obj) and int(key) == key:
            return obj[int(key)]
        if pluck and isinstance(key, str):
            if key == "length":
                return len(obj)
            budget.spend(cost=len(obj))
            index = int(key) if re.fullmatch(r"0|[1-9][0-9]{0,5}", key) else None
            return [
                row.get(key) if isinstance(row, dict) else
                row[index] if isinstance(row, list) and index is not None and index < len(row)
                else None for row in obj
            ]
    return None


def _collation(text):
    # Locale independent fallback for Python installations without ICU.
    decomposed = unicodedata.normalize("NFD", text)
    base = "".join(c for c in decomposed if not unicodedata.combining(c))
    return base.casefold(), decomposed.casefold(), text.swapcase()


def _select(name, args, budget):
    rows, field, op, value = (args + [None] * 4)[:4]
    if not isinstance(rows, list):
        return rows if name == "@Sort" else []
    path = field.split(".") if isinstance(field, str) and field else []
    budget.spend(cost=len(rows) * max(1, len(path)))

    def lookup(row):
        for key in path:
            row = _member(row, key, False, budget)
        return row

    if name == "@Filter":
        if isinstance(value, str):
            budget.spend(cost=(len(rows) * len(value)) // 32)
        if op == "contains":
            needle = _text(value, budget)
            return [row for row in rows if needle in _text(lookup(row), budget)]
        if op is None:
            op = "=="
        if op not in ("==", "!=", ">", "<", ">=", "<="):
            return []
        return [row for row in rows if _binary(op, lookup(row), value, budget)]

    def order(row):
        value = lookup(row)
        return _parse_number(value), _collation(_text(value, budget))

    def compare(left, right):
        index = 0 if left[0] is not None and right[0] is not None else 1
        return (left[index] > right[index]) - (left[index] < right[index])

    wrap = cmp_to_key(compare)
    return sorted(rows, key=lambda row: wrap(order(row)), reverse=op == "desc")


def _builtin(name, args, budget):
    first = args[0] if args else None
    if name in _AGGREGATES:
        values = first if isinstance(first, list) else []
        if name == "@Count":
            return len(values)
        if name in ("@First", "@Last"):
            return values[0 if name == "@First" else -1] if values else None
        if not values:
            return 0
        budget.spend(cost=len(values))
        numbers = map(_num, values)
        if name == "@Avg":
            return sum(numbers) / len(values)
        return {"@Sum": sum, "@Min": min, "@Max": max}[name](numbers)
    if name in ("@Get", "@Index"):
        return _member(first, args[1], name == "@Get", budget)
    if name in ("@Filter", "@Sort"):
        return _select(name, args, budget)

    digits = _num(args[1]) if name == "@Round" and len(args) > 1 else 0
    factor = 10.0 ** max(-308, min(308, digits))

    def apply(value, depth=0):
        budget.spend(depth)
        if isinstance(value, list):
            return [apply(item, depth + 1) for item in value]
        number = _num(value)
        if name == "@Round":
            scaled = number * factor
            if not math.isfinite(scaled):
                return number
            lower = math.floor(scaled)
            return (lower + (scaled - lower >= 0.5)) / factor
        return {"@Floor": math.floor, "@Ceil": math.ceil, "@Abs": abs}[name](number)

    return apply(first)


def _capture(expr, name, item, budget, depth=0):
    """Substitute one lexical binding without evaluating deferred action arguments."""
    budget.spend(depth)
    if isinstance(expr, Ref):
        return item if expr.name == name else expr

    def bind(node):
        return _capture(node, name, item, budget, depth + 1)

    if isinstance(expr, Call):
        args = expr.args
        if expr.name == "@Each" and len(args) == 3 and args[1] == name:
            return Call(expr.name, (bind(args[0]), args[1], args[2]))
        return Call(expr.name, tuple(bind(x) for x in args))
    if isinstance(expr, list):
        return [bind(x) for x in expr]
    if isinstance(expr, dict):
        return {k: bind(v) for k, v in expr.items()}
    return expr


def _component(expr):
    return isinstance(expr, Call) and not (
        expr.name.startswith("@") or expr.name in _OPERATORS | _TOOLS | _ACTIONS
    )


@dataclass(frozen=True)
class Extension:
    """Host declaration. The order of params defines positional arguments."""

    params: dict[str, type | tuple]
    fn: Callable | None = None
    returns: type | tuple | None = None


def _matches(value, kind):
    if kind in (int, float):
        return type(value) in (int, float)
    return isinstance(value, kind)


class _Eval:
    """A fresh, bounded traversal for each read. Components stay lazy."""

    def __init__(self, rt, defaults=None, budget=None):
        self.rt = rt
        self.defaults = defaults
        self.budget = budget or _Budget()
        self.path = set()

    def stored(self, value):
        # Charge every read, including a large result reused many times in a
        # small program. Use the original object for JS identity comparisons.
        if isinstance(value, (dict, list, str)):
            _data(value, self.budget)
        return value

    def read(self, node, depth=0, *, element=False):
        self.budget.spend(depth)
        if isinstance(node, Ref):
            key = node.name
            if self.defaults is not None:
                self.rt._default_refs.add(key)
            if key.startswith("$"):
                store = self.rt.state if self.defaults is None else self.defaults
                return self.stored(store.get(key))
            expr = self.rt.stream.definitions.get(key, _MISSING)
            if expr is _MISSING or key in self.path:
                return _MISSING if element else None
            self.path.add(key)
            try:
                if isinstance(expr, Call) and expr.name in _TOOLS:
                    if self.defaults is not None:
                        return None
                    if expr.name == "Mutation":
                        status = self.rt.mutations.get(key, {"status": "idle", "data": None, "error": None})
                        return self.stored(status)
                    if key in self.rt.results:
                        return self.stored(self.rt.results[key])
                    return self.read(expr.args[2], depth + 1) if len(expr.args) > 2 else None
                return self.read(expr, depth + 1)
            finally:
                self.path.remove(key)
        if isinstance(node, list):
            if len(node) > _MAX_ITEMS:
                raise _Limit("array size limit exceeded")
            return [x for v in node if (x := self.read(v, depth + 1, element=True)) is not _MISSING]
        if isinstance(node, dict):
            return {k: self.read(v, depth + 1) for k, v in node.items()}
        if type(node) is str:
            return self.budget.text(node)
        if type(node) is int and abs(node) >= 2**53:
            return float(node)
        if not isinstance(node, Call):
            return node
        if element and node.name in _TOOLS:
            self.rt._error("inline-reserved: " + node.name)
            return _MISSING
        try:
            result = self.call(node, depth + 1)
            if type(result) in (int, float):
                if not math.isfinite(result):
                    raise ArithmeticError("non-finite number")
                if abs(result) >= 2**53:
                    return float(result)
            return result
        except _Limit:
            raise
        except (ArithmeticError, TypeError, ValueError, IndexError):
            self.rt._error("runtime-error: invalid expression " + node.name)
            return None

    def call(self, call, depth):
        name, args = call.name, call.args

        def read(node):
            return self.read(node, depth)

        if name in _OPERATORS:
            first = read(args[0])
            if name == "!" or (name == "-" and len(args) == 1):
                return not _truth(first) if name == "!" else -_num(first)
            if name == "?:":
                return read(args[1] if _truth(first) else args[2])
            if name == "&&":
                return read(args[1]) if _truth(first) else first
            if name == "||":
                return first if _truth(first) else read(args[1])
            return _binary(name, first, read(args[1]), self.budget)
        if name == "@Each":
            rows = read(args[0])
            if len(args) != 3 or not isinstance(rows, list) or not isinstance(args[1], str):
                return []
            return [read(_capture(args[2], args[1], item, self.budget)) for item in rows]
        if name in _FUNCTIONS:
            return _builtin(name, [read(x) for x in args], self.budget)
        if name in _TOOLS:
            return None
        if self.defaults is not None:
            return None
        if name in _ACTIONS or _component(call):
            return call
        ext = self.rt.extensions.get(name[1:])
        if ext is None:
            self.rt._error("unknown-function: " + name)
            return None
        if ext.fn is None:
            return call
        params = self.parameters(call, ext, depth)
        if params is None:
            return None
        try:
            result = ext.fn(**params)
            if ext.returns and not _matches(result, ext.returns):
                raise TypeError()
            return _data(result, self.budget)
        except Exception:
            self.rt._error("runtime-error: " + name + " failed")
            return None

    def parameters(self, call, ext, depth=0):
        if len(call.args) > len(ext.params):
            self.rt._error("excess-args: " + call.name)
        params = {}
        for index, (key, spec) in enumerate(ext.params.items()):
            kind, default = spec if isinstance(spec, tuple) else (spec, _MISSING)
            raw = call.args[index] if index < len(call.args) else _MISSING
            value = self.read(raw, depth) if raw is not _MISSING else None
            if value is None:
                if default is _MISSING:
                    if raw is None or raw is _MISSING:
                        error = "null-required" if raw is None else "missing-required"
                        self.rt._error(f"{error}: {call.name}.{key}")
                    return None
                value = default
            elif not _matches(value, kind):
                code = "runtime-error" if isinstance(raw, (Call, Ref)) else "type-mismatch"
                self.rt._error(f"{code}: {call.name}.{key}")
                if ext.fn is None or default is _MISSING:
                    return None
                value = default
            params[key] = _data(value, self.budget)
        return params


def _references(nodes):
    work = list(nodes)
    while work:
        node = work.pop()
        if isinstance(node, Ref):
            yield node.name
        elif isinstance(node, Call):
            work.extend(node.args)
        elif isinstance(node, list):
            work.extend(node)
        elif isinstance(node, dict):
            work.extend(node.values())


@dataclass(frozen=True)
class _Form:
    """The host supplies field descriptors and trusted two-way bindings."""

    fields: dict
    name: str | None
    bindings: dict

    def __post_init__(self):
        if self.name is not None and not isinstance(self.name, str):
            raise ValueError("invalid form name")
        if not isinstance(self.fields, dict) or not isinstance(self.bindings, dict):
            raise ValueError("invalid form fields")
        for key, target in self.bindings.items():
            if key not in self.fields or not isinstance(target, str) or not _STATE.fullmatch(target):
                raise ValueError("invalid field binding")

    def snapshot(self, state):
        fields = self.fields.copy()
        for key, target in self.bindings.items():
            field = fields[key]
            value = state.get(target)
            if isinstance(field, dict) and "value" in field:
                fields[key] = {**field, "value": value}
            else:
                fields[key] = value
        return {self.name: fields} if self.name else {**fields, **state}


class Runtime:
    """One state store per stream. Redraw by resolving props after a change."""

    def __init__(self, *, root_component=None, extensions=None):
        self.stream = Stream()
        self.root_component = root_component
        self.extensions = {
            "Upper": Extension({"value": str}, lambda value: value.upper(), str),
            "CopyToClipboard": Extension({"text": str}),
        }
        for name, spec in (extensions or {}).items():
            if name in _TOOLS or name == "Action" or "@" + name in _FUNCTIONS | _ACTIONS:
                raise ValueError(f"reserved name {name}")
            self.extensions[name] = spec
        self.state: dict = {}
        self.defaults: dict = {}
        self._default_refs = set()
        self.errors: list[str] = []
        self.events: list[dict] = []
        self._written = set()
        self.streaming = True
        self.results = {}
        self.mutations = {}
        self._queries = {}
        self._dependencies = {}
        self._active = {}
        self._fresh = set()
        self._due = {}
        self._serial = 0

    def _error(self, message):
        if self.streaming and not message.startswith("limit"):
            return
        message = message[:240]
        if len(self.errors) < 64 and message not in self.errors:
            self.errors.append(message)

    def feed(self, text):
        self.streaming = True
        changed = self.stream.feed(text)
        if any(key.startswith("$") or key in self._default_refs for key in changed):
            self._initialize()
        return changed

    def finish(self):
        if not self.streaming:
            return set()
        changed = self.stream.finish()
        self.streaming = False
        for message in self.stream.errors:
            self._error(message)
        self._initialize()
        self._plan_queries()
        self.root()
        return changed

    def _initialize(self):
        defaults = {}
        self._default_refs.clear()
        reader = _Eval(self, defaults, _Budget(131072))
        for name, expr in self.stream.definitions.items():
            if not name.startswith("$") or isinstance(expr, Call) and expr.name in _TOOLS:
                continue
            try:
                defaults[name] = _data(reader.read(expr), reader.budget)
            except (ValueError, ArithmeticError, RecursionError) as exc:
                defaults[name] = None
                self._error("limit: invalid state default " + str(exc))
        self.defaults = defaults
        for key, value in defaults.items():
            if key not in self._written:
                self.state[key] = value
        if not self.streaming:
            for key in _references(self.stream.definitions.values()):
                if key.startswith("$") and len(self.state) < _MAX_ITEMS:
                    self.state.setdefault(key, None)

    def root(self):
        definitions = self.stream.definitions
        if "root" in definitions:
            if _component(self.resolve(Ref("root"))):
                return Ref("root")
            self._error("no-root: root does not resolve to a component")
            return None
        for key, expr in definitions.items():
            if not key.startswith("$") and _component(expr):
                if self.root_component is None or expr.name == self.root_component:
                    self._error("no-root: using " + key)
                    return Ref(key)
        if definitions:
            self._error("no-root: no entry component")
        return None

    def resolve(self, value):
        """Read one expression. The renderer resolves a Call's arguments itself."""
        try:
            if isinstance(value, Call) and value.name in _TOOLS:
                self._error("inline-reserved: " + value.name)
                return None
            return _Eval(self).read(value)
        except (_Limit, RecursionError):
            self._error("limit: expression too large")
            return None
        except (ValueError, ArithmeticError):
            self._error("runtime-error: invalid input")
            return None

    def set(self, name, value):
        """Commit a two-way binding. Return True only on a value change."""
        changed = self._write(name, value)
        if changed and not self.streaming:
            self._refresh({name})
        return changed

    def _write(self, name, value):
        if not isinstance(name, str) or not _STATE.fullmatch(name):
            self._error("runtime-error: expected a $variable")
            return False
        if name not in self.state and len(self.state) >= _MAX_ITEMS:
            self._error("limit: too many state keys")
            return False
        try:
            value = _data(value)
        except (ValueError, ArithmeticError, RecursionError):
            self._error("runtime-error: invalid state value")
            return False
        old = self.state.get(name, _MISSING)
        self._written.add(name)
        if _same(old, value):
            return False
        self.state[name] = value
        return True

    def _emit(self, kind, params, message="", form=None):
        event = {"type": kind, "params": params, "humanFriendlyMessage": message}
        if form is not None:
            event["formName"] = form.name
            event["formState"] = form.snapshot(self.state)
        snapshot = _data(event)
        self.events.append(snapshot)
        del self.events[:-_MAX_EVENTS]

    def dispatch(self, action, fields=None, form_name=None, *, bindings=None):
        """Run a plan with an optional field-name to $variable binding map."""
        try:
            form = _Form(_data({} if fields is None else fields), _data(form_name),
                         _data({} if bindings is None else bindings))
            self._steps([action], form, _MAX_STEPS)
        except (TypeError, ValueError, ArithmeticError, RecursionError):
            self._error("runtime-error: invalid action or form data")

    def _steps(self, todo, form, remaining):
        reader = _Eval(self)
        while todo:
            remaining -= 1
            if remaining < 0 or len(todo) > _MAX_STEPS:
                self._error("limit: action plan too large")
                return
            step = reader.read(todo.pop())
            if not isinstance(step, Call):
                continue
            name, args = step.name, step.args
            if name in ("Action", "@Action"):
                if len(args) == 1 and isinstance(args[0], list):
                    todo.extend(reversed(args[0]))
            elif name == "@Set":
                if len(args) == 2 and isinstance(args[0], Ref):
                    self.set(args[0].name, reader.read(args[1]))
            elif name == "@Reset":
                if len(args) > _MAX_STEPS:
                    self._error("limit: too many reset targets")
                    continue
                if all(isinstance(a, Ref) and a.name.startswith("$") for a in args):
                    changed = {r.name for r in args if self._write(r.name, self.defaults.get(r.name))}
                    if changed and not self.streaming:
                        self._refresh(changed)
            elif name == "@Run" and len(args) == 1 and isinstance(args[0], Ref):
                key = args[0].name
                expr = self.stream.definitions.get(key)
                if self.streaming:
                    return
                if key in self._queries:
                    self._refresh(set(), {key})
                elif isinstance(expr, Call) and expr.name == "Mutation":
                    if key not in self._active:
                        continuation = (todo, form, remaining)
                        self._request(key, expr, continuation)
                    return
            elif name in ("@ToAssistant", "@OpenUrl") and args:
                value = reader.read(args[0])
                if not isinstance(value, str):
                    continue
                if name == "@OpenUrl":
                    self._emit("open_url", {"url": value}, "", form)
                else:
                    context = reader.read(args[1]) if len(args) > 1 else None
                    params = {} if context is None else {"context": context}
                    self._emit("continue_conversation", params, value, form)
            elif name.startswith("@") and name[1:] in self.extensions:
                ext = self.extensions[name[1:]]
                if ext.fn is None:
                    params = reader.parameters(step, ext)
                    if params is not None:
                        self._emit(name[1:], params, "", form)

    def _plan_queries(self):
        """Trace references through plain statements once, then run in DAG order."""
        definitions = self.stream.definitions
        queries = {k: e for k, e in definitions.items() if isinstance(e, Call) and e.name == "Query"}
        self._queries.clear()
        self._active.clear()
        self._fresh.clear()
        self._due.clear()
        if not queries:
            return
        if len(queries) > _MAX_EVENTS:
            self._error("limit: too many queries")
            return
        graph = {}
        self._dependencies.clear()
        budget = _Budget(131072)
        for key, expr in queries.items():
            deps, seen = set(), set()
            todo = list(_references(expr.args[:2]))
            while todo:
                if budget.remaining <= 0:
                    self._error("limit: query dependencies too large")
                    return
                budget.spend()
                ref = todo.pop()
                if ref in seen:
                    continue
                seen.add(ref)
                if ref.startswith("$") or ref in queries:
                    deps.add(ref)
                elif ref in definitions:
                    todo.extend(_references([definitions[ref]]))
            self._dependencies[key] = deps
            graph[key] = deps & queries.keys()
        sorter = TopologicalSorter(graph)
        try:
            sorter.prepare()
        except CycleError as exc:
            self._error("query-cycle: " + " -> ".join(exc.args[1]))
        while sorter.is_active():
            ready = sorter.get_ready()
            for key in ready:
                self._queries[key] = queries[key]
            sorter.done(*ready)
        self._refresh(set(), set(self._queries))

    def _refresh(self, changed, force=()):
        dirty = set(changed)
        for key, expr in self._queries.items():
            deps = self._dependencies[key]
            if key not in force and dirty.isdisjoint(deps):
                continue
            self._fresh.discard(key)
            self._active.pop(key, None)
            self._due.pop(key, None)
            dirty.add(key)
            if all(name.startswith("$") or name in self._fresh for name in deps):
                self._request(key, expr)

    def _request(self, key, expr, continuation=None):
        """Queue an intent. Only the embedding app can answer it via settle()."""
        is_write = expr.name == "Mutation"
        if len(self._active) >= _MAX_EVENTS:
            self._error("limit: too many pending tools")
            return
        try:
            reader = _Eval(self)
            tool = reader.read(expr.args[0])
            args = reader.read(expr.args[1]) if len(expr.args) > 1 else {}
            if not isinstance(tool, str) or not tool or not isinstance(args, dict):
                raise ValueError()
            self._serial += 1
            params = {"requestId": self._serial, "ref": key, "tool": tool, "args": args}
            self._emit("mutation" if is_write else "query", params)
        except (ValueError, IndexError, ArithmeticError, RecursionError):
            self._error("runtime-error: invalid tool request " + key)
            return
        self._active[key] = (self._serial, continuation)
        if is_write:
            self.mutations[key] = {"status": "loading", "data": None, "error": None}
        elif len(expr.args) > 3:
            interval = _num(self.resolve(expr.args[3]))
            if interval > 0:
                self._due[key] = time.monotonic() + interval

    def poll(self, now=None):
        """Let a host timer collect any due refreshes. No background threads."""
        if not self.streaming:
            now = time.monotonic() if now is None else now
            due = {key for key, when in self._due.items() if when <= now and key not in self._active}
            if due:
                self._refresh(set(), due)

    def settle(self, request_id, result=None, *, error=None):
        """Apply a host response. A stale or already-consumed reply returns False."""
        if type(request_id) is not int or self.streaming:
            return False
        key = next((k for k, (n, _) in self._active.items() if n == request_id), None)
        if key is None:
            return False
        _, continuation = self._active.pop(key)
        try:
            data = _data(result) if error is None else None
            error = _data(error)
        except (ValueError, ArithmeticError, RecursionError):
            data, error = None, "Invalid host response"
        if continuation is None:
            if error is None:
                self.results[key] = data
                self._fresh.add(key)
                self._refresh({key})
            else:
                self._error("query-error: " + key)
        else:
            status = "success" if error is None else "error"
            self.mutations[key] = {"status": status, "data": data, "error": error}
            if error is None:
                try:
                    self._steps(*continuation)
                except (TypeError, ValueError, ArithmeticError, RecursionError):
                    self._error("runtime-error: invalid action continuation")
        return True
