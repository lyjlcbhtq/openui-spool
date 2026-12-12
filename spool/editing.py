"""Merge a completed OpenUI edit reply into a program without running it."""

from __future__ import annotations

import json
import re

from .lang import Call, Ref, MAX_DEPTH, MAX_SOURCE, _BINARY, _same, parse

__all__ = ["dumps", "merge"]

_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _literal(value):
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    return text.replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")


def _field(name: str) -> str:
    return name if _FIELD.fullmatch(name) else _literal(name)


def _expression(value, minimum=1, depth=0) -> str:
    """Serialize the parsed tree while preserving precedence and association."""
    if depth > MAX_DEPTH:
        raise ValueError("expression depth limit exceeded")

    def emit(node, priority=1):
        return _expression(node, priority, depth + 1)

    if isinstance(value, Ref):
        return value.name
    if isinstance(value, list):
        return "[" + ", ".join(emit(x) for x in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_field(k)}: {emit(v)}" for k, v in value.items()) + "}"
    if not isinstance(value, Call):
        return _literal(value)

    op, args = value.name, value.args
    if op == "?:":
        precedence = 1
        text = f"{emit(args[0], 2)} ? {emit(args[1])} : {emit(args[2])}"
    elif op in ("!", "-") and len(args) == 1:
        precedence = 8
        # A directly adjacent minus and digit is a signed number token.
        text = ("- " if op == "-" else "!") + emit(args[0], precedence)
    elif op in _BINARY:
        precedence = _BINARY[op]
        text = f"{emit(args[0], precedence)} {op} {emit(args[1], precedence + 1)}"
    elif op == "@Get" and len(args) == 2 and isinstance(args[1], str):
        return f"{emit(args[0], 9)}.{_field(args[1])}"
    elif op == "@Index" and len(args) == 2:
        return f"{emit(args[0], 9)}[{emit(args[1])}]"
    else:
        return f"{op}(" + ", ".join(emit(x) for x in args) + ")"
    return f"({text})" if precedence < minimum else text


def dumps(definitions: dict[str, object]) -> str:
    """Write one normalized statement per line. Verify it parses back exactly."""
    lines = []
    size = 0
    try:
        for key, value in definitions.items():
            line = f"{key} = {_expression(value)}\n"
            size += len(line)
            if size > MAX_SOURCE:
                raise ValueError("source character limit exceeded")
            lines.append(line)
    except (IndexError, TypeError, RecursionError) as exc:
        raise ValueError("invalid OpenUI expression") from exc
    source = "".join(lines)
    if not _same(definitions, parse(source)):
        raise ValueError("program changed during serialization")
    return source


def _references(node, bound=frozenset()):
    if isinstance(node, Ref):
        if node.name not in bound:
            yield node.name
        return
    if isinstance(node, Call):
        args = node.args
        if node.name == "@Each" and len(args) == 3 and isinstance(args[1], str):
            yield from _references(args[0], bound)
            yield from _references(args[2], bound | {args[1]})
            return
        children = args
    elif isinstance(node, list):
        children = node
    elif isinstance(node, dict):
        children = node.values()
    else:
        return
    for child in children:
        yield from _references(child, bound)


def _reachable(definitions):
    # State defaults survive edits. Queries and mutations have their own
    # lifetime, and their inputs can be outside the component tree.
    pending = [key for key, value in definitions.items()
               if key == "root" or key.startswith("$")
               or isinstance(value, Call) and value.name in ("Query", "Mutation")]
    visited = set()
    while pending:
        key = pending.pop()
        if key in visited or key not in definitions:
            continue
        visited.add(key)
        pending.extend(_references(definitions[key]))
    return {k: v for k, v in definitions.items() if k in visited}


def merge(program: str, patch: str) -> str:
    """Apply one complete patch, or raise ValueError without publishing an edit.

    Existing names retain their positions. New names append in patch order.
    A top-level null is a deletion only in the patch. No live store is touched.
    """
    current = parse(program)
    changes = parse(patch)
    for key, value in changes.items():
        if value is None:
            current.pop(key, None)
        else:
            current[key] = value
    if "root" in current:
        current = _reachable(current)
    return dumps(current)
