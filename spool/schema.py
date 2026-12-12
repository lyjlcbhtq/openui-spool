"""An optional OpenUI LibrarySpec pass over a program, before widget creation."""

from __future__ import annotations

from copy import copy
from dataclasses import dataclass, replace

from .editing import _references
from .lang import Call, Ref
from .runtime import (
    Runtime, _ACTIONS, _FUNCTIONS, _OPERATORS, _TOOLS, _Budget, _component, _data,
)

__all__ = ["LibrarySpec", "View"]

_DROP = object()
_MISSING = object()
_COMPONENT = object()
_ACTION = object()
_MAX_ERRORS = 64


def _equal(x, y):
    """JSON numbers form one type, distinct from booleans."""
    if type(x) in (float, int):
        return type(y) in (float, int) and x == y
    if type(x) is not type(y):
        return False
    if isinstance(x, list):
        return len(x) == len(y) and all(_equal(a, b) for a, b in zip(x, y))
    if isinstance(x, dict):
        return x.keys() == y.keys() and all(_equal(v, y[k]) for k, v in x.items())
    return x == y


def _kind(value):
    if _component(value):
        return "component"
    if isinstance(value, Call):
        return "action"
    return {str: "string", int: "number", float: "number", bool: "boolean",
            list: "array", dict: "object", type(None): "null"}.get(type(value))


def _mapping(value, label):
    if not isinstance(value, dict):
        raise ValueError("Expected an object in " + label)
    return value


def _shape(rule):
    props = _mapping(rule.get("properties", {}), "properties")
    required = rule.get("required", [])
    if not isinstance(required, list) or not all(isinstance(k, str) and k in props for k in required):
        raise ValueError("Required properties must have a declaration")
    return props, set(required)


class LibrarySpec:
    """Reusable, detached library metadata. Only local #/$defs references exist."""

    def __init__(self, library: dict):
        try:
            source = _mapping(_data(library, _Budget(262144)), "LibrarySpec")
        except (OverflowError, RecursionError) as exc:
            raise ValueError("Invalid library data") from exc
        schema = _mapping(source.get("schema"), "schema")
        self._defs = _mapping(schema.get("$defs", {}), "$defs")
        self.root = source.get("root")
        exported = schema.get("properties")
        if exported is None:
            names = _mapping(source.get("components", self._defs), "components")
            exported = {key: {"$ref": "#/$defs/" + key} for key in names}
        self.components = {}
        self._component_defs = set()
        for name, rule in _mapping(exported, "schema.properties").items():
            key = self._ref(_mapping(rule, name))
            if key is not None:
                self._component_defs.add(key)
                rule = self._defs[key]
            self.components[name] = rule
        if self.root is not None and (not isinstance(self.root, str) or self.root not in self.components):
            raise ValueError("Library root must name an exported component")
        self.extensions = {}
        self.actions = {"ActionExpression"} | {k[1:] for k in _ACTIONS if k.startswith("@")}
        for kind in ("functions", "actions"):
            for name, decl in _mapping(schema.get(kind, {}), kind).items():
                if (name in self.components or name in self.extensions or name in _TOOLS
                        or "@" + name in _FUNCTIONS | _ACTIONS):
                    raise ValueError("Conflicting library name " + name)
                self.extensions[name] = _mapping(decl, name).get("params", {})
                if kind == "actions":
                    self.actions.add(name)
        # Check the schema once, without dereferencing recursive component slots.
        for rule in (*self._defs.values(), *self.components.values(), *self.extensions.values()):
            self._check_rule(rule)

    def _ref(self, rule):
        if "$ref" not in rule:
            return None
        target = rule["$ref"]
        if not isinstance(target, str) or not target.startswith("#/$defs/"):
            raise ValueError("Only local #/$defs schema references are supported")
        key = target[len("#/$defs/"):].replace("~1", "/").replace("~0", "~")
        if key not in self._defs:
            raise ValueError("Unresolved schema reference " + key)
        return key

    def _check_rule(self, rule):
        self._ref(_mapping(rule, "schema rule"))
        props, _ = _shape(rule)
        for child in props.values():
            self._check_rule(child)
        if "items" in rule:
            self._check_rule(rule["items"])
        if "additionalProperties" in rule and not isinstance(rule["additionalProperties"], bool):
            self._check_rule(rule["additionalProperties"])
        for name in ("enum", "anyOf", "oneOf"):
            if name in rule and not isinstance(rule[name], list):
                raise ValueError("Expected a list for " + name)
        for child in rule.get("anyOf", []) + rule.get("oneOf", []):
            self._check_rule(child)

    def options(self, rule, budget):
        """Flatten alternatives without expanding the component graph."""
        todo, seen = [rule], set()
        while todo:
            choice = todo.pop()
            budget.spend()
            if id(choice) in seen:
                continue
            seen.add(id(choice))
            key = self._ref(choice)
            if key in self._component_defs:
                yield _COMPONENT
            elif key in self.actions:
                yield _ACTION
            elif key is not None:
                todo.append(self._defs[key])
            elif "anyOf" in choice or "oneOf" in choice:
                todo.extend(reversed(choice.get("anyOf", choice.get("oneOf", []))))
            else:
                yield choice

    def validate(self, runtime: Runtime, *, recovery: bool = True) -> View:
        """Build a fresh render view. Pass recovery=False to read only committed text."""
        return _Pass(self, runtime, recovery).run()


class View:
    """Read repaired definitions with live state and tool results from the host."""

    def __init__(self, runtime):
        self._reader = copy(runtime)
        self._reader.stream = copy(runtime.stream)
        self._reader.errors = []
        self.definitions = self._reader.stream.definitions = {}
        self.root: Call | None = None
        self.incomplete = runtime.stream.incomplete
        self.recovered: str | None = None
        self.errors: list[dict] = []
        self.unresolved: set[str] = set()
        self.orphans: set[str] = set()

    def resolve(self, value):
        result = self._reader.resolve(value)
        for message in self._reader.errors:
            code = message.partition(":")[0]
            item = {"source": "runtime", "code": code, "message": message}
            if len(self.errors) < _MAX_ERRORS and item not in self.errors:
                self.errors.append(item)
        self._reader.errors.clear()
        return result


@dataclass(frozen=True)
class _At:
    statement: str
    component: str = ""
    path: str = ""
    bound: frozenset = frozenset()

    def child(self, key):
        part = str(key).replace("~", "~0").replace("/", "~1")
        return replace(self, path=self.path + "/" + part)


class _Pass:
    def __init__(self, library, runtime, recovery):
        self.lib = library
        stream = runtime.stream
        self.raw = stream.definitions
        self.view = View(runtime)
        self.streaming = runtime.streaming
        self.budget = _Budget(131072)
        self.path = []
        self.cyclic = set()
        self.done = {}
        errors = list(stream.errors)
        if recovery and self.view.incomplete:
            draft = stream.preview()
            if len(draft) == 1:
                key, text = next(iter(draft.items()))
                # Never promote a provisional action, binding or expression.
                # The host that dispatches actions keeps the committed map.
                if (key not in self.raw and not key.startswith("$") and isinstance(text, Call)
                        and text.name in ("Text", "TextContent") and text.name in self.lib.components
                        and text.args and all(type(arg) is str for arg in text.args)):
                    self.raw = {**self.raw, key: text}
                    self.view.recovered = key
                    if stream.incomplete_error in errors:
                        errors.remove(stream.incomplete_error)
        for message in errors:
            self.error("parse-failed", message=message)
        for message in runtime.errors:
            if message.startswith("query-cycle:"):
                self.error("query-cycle", message=message)

    def error(self, code, at=None, *, message=None, warning=False, source="parser"):
        if len(self.view.errors) >= _MAX_ERRORS:
            return
        # A second traversal of a cycle can have a different cut point, but
        # each source occurrence still contributes at most one diagnostic.
        if at and at.statement in self.done:
            return
        item = {"source": source, "code": code}
        if at:
            item["statementId"] = at.statement
            if at.component:
                item["component"] = at.component
            if at.path:
                item["path"] = at.path
        if warning:
            item["severity"] = "warning"
        item["message"] = message or (code.replace("-", " ") + (f" at {at.path}" if at and at.path else ""))
        if code == "unknown-component":
            item["hint"] = "Available components: " + ", ".join(self.lib.components)[:240]
        elif at and at.component in self.lib.components:
            props, required = _shape(self.lib.components[at.component])
            labels = (k + ("*" if k in required else "") for k in props)
            item["hint"] = f"Signature: {at.component}(" + ", ".join(labels)[:240] + ")"
        self.view.errors.append(item)

    def run(self):
        entry = "root" if "root" in self.raw else next((
            key for key, value in self.raw.items() if not key.startswith("$")
            and _component(value) and value.name == self.lib.root), None)
        try:
            if entry:
                self.metadata(entry)
                self.statement(entry, 0)
            for name in self.raw:
                if name not in self.done:
                    self.statement(name, 0)
            self.view.definitions.update((k, self.done[k]) for k in self.raw if self.done[k] is not _DROP)
            resolved = self.view.resolve(Ref(entry)) if entry else None
            if _component(resolved):
                self.view.root = resolved
            if not self.streaming and (entry != "root" or self.view.root is None):
                self.error("no-root", warning=self.view.root is not None,
                           source="runtime" if entry == "root" else "parser")
        except (ValueError, RecursionError):
            self.error("runtime-error", message="Validation work limit exceeded", source="runtime")
        return self.view

    def metadata(self, entry):
        todo = [entry] + [k for k, v in self.raw.items()
                          if k.startswith("$") or isinstance(v, Call) and v.name in _TOOLS]
        seen = set()
        while todo:
            key = todo.pop()
            if key not in self.raw or key in seen:
                continue
            seen.add(key)
            todo.extend(_references(self.raw[key]))
        self.view.orphans = self.raw.keys() - seen

    def statement(self, name, depth):
        if name in self.path:
            self.view.unresolved.add(name)
            self.cyclic.update(self.path[self.path.index(name):])
            return _DROP
        if name in self.done and name not in self.cyclic:
            return self.done[name]
        self.path.append(name)
        try:
            result = self.visit(self.raw[name], {}, _At(name), depth, "statement")
            self.done.setdefault(name, result)
            return result
        finally:
            self.path.pop()

    def choose(self, value, rule):
        """OpenUI accepts any component in a component-only slot."""
        kind = _kind(value)
        for choice in self.lib.options(rule, self.budget):
            if choice is _COMPONENT:
                if kind == "component":
                    return {}
                continue
            if choice is _ACTION:
                if kind in ("action", "array"):
                    return {}
                continue
            types = choice.get("type")
            if types is not None:
                types = types if isinstance(types, list) else [types]
                if kind not in types and not (kind == "number" and "integer" in types and value == int(value)):
                    continue
            if "const" in choice and not _equal(value, choice["const"]):
                continue
            if "enum" in choice and not self.streaming:
                self.budget.spend(cost=len(choice["enum"]))
                if not any(_equal(value, x) for x in choice["enum"]):
                    continue
            return choice
        return None

    def visit(self, value, rule, at, depth, mode="computed"):
        self.budget.spend(depth)
        if value is None:
            return None
        if isinstance(value, Ref):
            key = value.name
            if key.startswith("$") or key in at.bound:
                return value
            if key not in self.raw:
                self.view.unresolved.add(key)
                return value
            target = self.statement(key, depth + 1)
            if target is _DROP:
                return _DROP
            if rule and isinstance(target, (list, dict)):
                # Two slots can use the same data statement with different
                # element contracts. Repair only this occurrence when needed.
                checked = self.visit(target, rule, at, depth + 1)
                if checked is not target:
                    return checked
            elif rule and target is not None and not isinstance(target, Ref):
                dynamic = isinstance(target, Call) and not _component(target) and not self.is_action(target)
                if not dynamic and self.choose(target, rule) is None:
                    self.error("type-mismatch", at)
                    return _DROP
            # A shared cycle must be cut at the back edge of *this* branch.
            return value if target is self.done[key] else target
        if isinstance(value, Call):
            if not _component(value):
                return self.expression(value, rule, at, depth, mode)
            slot = replace(at, component=value.name, path="")
            if value.name not in self.lib.components:
                self.error("unknown-component", slot)
                return _DROP
            if rule and self.choose(value, rule) is None:
                self.error("type-mismatch", at)
                return _DROP
            return self.arguments(value, self.lib.components[value.name], slot, depth)
        shape = self.choose(value, rule) if rule else {}
        if shape is None:
            self.error("type-mismatch", at)
            return _DROP
        if isinstance(value, list):
            items = shape.get("items", {})
            result = []
            for index, node in enumerate(value):
                child = self.visit(node, items, at.child(index), depth + 1, "value")
                if child is _DROP and "default" in items:
                    child = _data(items["default"], self.budget)
                if child is not _DROP:
                    result.append(child)
            return value if len(value) == len(result) and all(a is b for a, b in zip(value, result)) else result
        if isinstance(value, dict):
            return self.object(value, shape, at, depth)
        return value

    def field(self, raw, rule, required, at, depth, mode, *, strict=False):
        if raw is None or raw is _MISSING:
            if required:
                self.error("null-required" if raw is None else "missing-required", at)
            item = _DROP
        else:
            item = self.visit(raw, rule, at, depth + 1, mode)
        if item is _DROP and "default" in rule and not strict:
            return _data(rule["default"], self.budget)
        return item

    def object(self, value, rule, at, depth):
        props, required = _shape(rule)
        self.budget.spend(cost=len(props))
        extra = rule.get("additionalProperties", True)
        result = {}
        for key, raw in value.items():
            if key not in props and extra is False:
                self.error("type-mismatch", at.child(key))
                continue
            child = props.get(key, extra if isinstance(extra, dict) else {})
            item = self.field(raw, child, key in required, at.child(key), depth, "computed")
            if item is not _DROP:
                result[key] = item
            elif key in required:
                return _DROP
            elif raw is None:
                result[key] = None
        for key, child in props.items():
            if key not in value and (key in required or "default" in child):
                item = self.field(_MISSING, child, key in required, at.child(key), depth, "computed")
                if item is _DROP:
                    return _DROP
                result[key] = item
        return value if len(result) == len(value) and all(result.get(k, _MISSING) is v for k, v in value.items()) else result

    def arguments(self, call, shape, at, depth):
        props, required = _shape(shape)
        self.budget.spend(cost=len(props))
        args = call.args
        if len(args) > len(props):
            self.error("excess-args", at)
        result = []
        valid = True
        action = self.is_action(call)
        for i, (key, rule) in enumerate(props.items()):
            raw = args[i] if i < len(args) else _MISSING
            strict = action and raw is not _MISSING and raw is not None
            item = self.field(raw, rule, key in required, at.child(key), depth, "value", strict=strict)
            if item is _DROP:
                if key in required or strict:
                    valid = False
                if raw is _MISSING:
                    continue
                item = None
            result.extend([None] * (i - len(result)))
            result.append(item)
        if not valid:
            return _DROP if _component(call) else None
        if len(result) == len(args) and all(x is y for x, y in zip(args, result)):
            return call
        return Call(call.name, tuple(result))

    def is_action(self, call):
        return call.name in _ACTIONS or (call.name.startswith("@") and call.name[1:] in self.lib.actions)

    def expression(self, call, rule, at, depth, mode):
        name = call.name
        if rule and self.is_action(call) and self.choose(call, rule) is None:
            self.error("type-mismatch", at)
            return _DROP
        if name in _TOOLS and mode != "statement":
            if mode == "value":
                self.error("inline-reserved", at)
                return _DROP
            return None
        if name not in _FUNCTIONS | _ACTIONS | _TOOLS | _OPERATORS:
            spec = self.lib.extensions.get(name[1:])
            if spec is None:
                self.error("unknown-function", at)
                return None
            return self.arguments(call, spec, at, depth)
        values = []
        for i, node in enumerate(call.args):
            location = at.child(i)
            expected = {}
            if name == "@Each" and i == 2 and isinstance(call.args[1], str):
                location = replace(location, bound=at.bound | {call.args[1]})
                expected = rule.get("items", {})
            elif name == "?:" and i > 0:
                expected = rule
            item = self.visit(node, expected, location, depth + 1)
            values.append(None if item is _DROP else item)
        if all(x is y for x, y in zip(call.args, values)):
            return call
        return Call(name, tuple(values))
