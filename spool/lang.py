"""A bounded, non-executing OpenUI Lang reader.

Each statement becomes a tree of ordinary Python literals, Call and Ref.
The reader never looks up a name, invokes a tool or imports program content.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from io import StringIO
from json.decoder import scanstring

__all__ = ["Call", "Ref", "Stream", "parse"]


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple


@dataclass(frozen=True)
class Ref:
    name: str


MAX_SOURCE = 1_048_576
MAX_STATEMENT = 65_536
MAX_DEFINITIONS = 2_048
MAX_TOKENS = 8_192
MAX_DEPTH = 64
MAX_ERRORS = 32

_NAME = r"[A-Za-z_][A-Za-z_0-9]*"
_ASSIGN = re.compile(r"\s*\$?" + _NAME + r"\s*=(?!=)")
_TOKEN = re.compile(
    r"(?P<space>\s+)"
    r"|(?P<name>[$@]?" + _NAME + r")"
    r"|(?P<number>[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?)"
    r"|(?P<punct>==|!=|<=|>=|&&|\|\||.)"
)
_SINGLE = re.compile(r"'(?:[^'\\]|\\[\s\S])*'")
_SURROGATE = re.compile(r"[\ud800-\udfff]")
_LITERALS = {"null": None, "false": False, "true": True}
_BINARY = {
    "||": 2, "&&": 3,
    "==": 4, "!=": 4,
    "<": 5, ">": 5, "<=": 5, ">=": 5,
    "+": 6, "-": 6,
    "*": 7, "/": 7, "%": 7,
}


def _error(source: str, offset: int, line: int, message: str) -> ValueError:
    row = line + source.count("\n", 0, offset)
    column = offset - source.rfind("\n", 0, offset)
    return ValueError(f"line {row}, column {column}: {message}")


def _single_escape(match: re.Match) -> str:
    return {"n": "\n", "t": "\t", "'": "'", "\\": "\\"}.get(match[1], match[0])


def _lex(source: str, line: int):
    """Yield (kind, token text or decoded string, source offset)."""
    pos = count = 0
    while pos < len(source):
        start = pos
        m = _TOKEN.match(source, pos)
        kind, value, pos = m.lastgroup, m[0], m.end()
        if kind == "space":
            continue
        count += 1
        if count > MAX_TOKENS:
            raise _error(source, start, line, "statement token limit exceeded")
        if value in ('"', "'"):
            if value == '"':
                try:
                    value, pos = scanstring(source, pos, False)
                except ValueError as exc:
                    raise _error(source, start, line, "invalid double-quoted string") from exc
            else:
                m = _SINGLE.match(source, start)
                if m is None:
                    raise _error(source, start, line, "unterminated string")
                value = re.sub(r"\\(.)", _single_escape, m[0][1:-1])
                pos = m.end()
            if _SURROGATE.search(value):
                raise _error(source, start, line, "unpaired Unicode surrogate")
            kind = "string"
        elif kind == "number":
            if len(value) > 128 or source[pos:pos + 1] in ("E", "e"):
                raise _error(source, start, line, "invalid or oversized number")
            if not math.isfinite(float(value)):
                raise _error(source, start, line, "number out of range")
        elif kind == "punct":
            if value in ("&", "|"):
                value *= 2
            if value not in _BINARY and value not in "!?:=.,()[]{};":
                raise _error(source, start, line, "unexpected character")
        yield kind, value, start
    yield "end", "", len(source)


def _check_depth(tree: object) -> None:
    """Left-associative and postfix chains can also create deep trees."""
    todo = [(tree, 0)]
    while todo:
        node, depth = todo.pop()
        if depth > MAX_DEPTH:
            raise ValueError("expression depth limit exceeded")
        if isinstance(node, Call):
            values = node.args
        elif isinstance(node, list):
            values = node
        elif isinstance(node, dict):
            values = node.values()
        else:
            continue
        todo.extend((value, depth + 1) for value in values)


def _same(left, right) -> bool:
    """Python treats True as 1, even inside lists and dataclass fields."""
    if type(left) is not type(right):
        return False
    if isinstance(left, Call):
        return left.name == right.name and _same(left.args, right.args)
    if isinstance(left, dict):
        return list(left) == list(right) and all(_same(left[k], right[k]) for k in left)
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right))
    return left == right


class _Parser:
    """Pratt parser for one complete, comment-free statement."""

    def __init__(self, source: str, line: int):
        self.source = source
        self.line = line
        self.tokens = _lex(source, line)
        self.kind, self.text, self.pos = next(self.tokens)

    def error(self, message: str) -> ValueError:
        return _error(self.source, self.pos, self.line, message)

    def pop(self) -> str:
        text = self.text
        self.kind, self.text, self.pos = next(self.tokens)
        return text

    def accept(self, token: str) -> bool:
        if self.kind != "punct" or self.text != token:
            return False
        self.pop()
        return True

    def expect(self, token: str) -> None:
        if not self.accept(token):
            raise self.error(f"expected {token!r}")

    def statement(self) -> tuple[str, object]:
        if self.kind != "name" or self.text.startswith("@") or self.text in _LITERALS:
            raise self.error("expected a statement name")
        name = self.pop()
        self.expect("=")
        value = self.expr()
        self.accept(";")
        if self.kind != "end":
            raise self.error("unexpected text after expression")
        try:
            _check_depth(value)
        except ValueError as exc:
            raise self.error(str(exc)) from exc
        return name, value

    def expr(self, minimum: int = 1, depth: int = 0):
        if depth > MAX_DEPTH:
            raise self.error("expression depth limit exceeded")
        left = self.primary(depth)
        while self.kind == "punct":
            if self.accept("."):
                left = Call("@Get", (left, self.key()))
            elif self.accept("["):
                index = self.expr(depth=depth + 1)
                self.expect("]")
                left = Call("@Index", (left, index))
            elif minimum == 1 and self.accept("?"):
                yes = self.expr(depth=depth + 1)
                self.expect(":")
                no = self.expr(depth=depth + 1)
                left = Call("?:", (left, yes, no))
            else:
                priority = _BINARY.get(self.text, 0)
                if priority < minimum:
                    break
                op = self.pop()
                right = self.expr(priority + 1, depth + 1)
                left = Call(op, (left, right))
        return left

    def key(self) -> str:
        if self.kind == "name" and not self.text.startswith("@"):
            return self.pop().removeprefix("$")
        if self.kind in ("number", "string"):
            return self.pop()
        if self.accept("-") and self.kind == "number":
            return "-" + self.pop()
        raise self.error("expected a field name")

    def series(self, close: str, depth: int) -> list:
        values = []
        while not self.accept(close):
            values.append(self.expr(depth=depth + 1))
            self.accept(",")
        return values

    def number(self):
        text = self.pop()
        return int(text) if text.isdigit() else float(text)

    def primary(self, depth: int):
        if self.kind == "string":
            return self.pop()
        if self.kind == "number":
            return self.number()
        if self.kind == "name":
            name = self.pop()
            if name in _LITERALS:
                return _LITERALS[name]
            if (name.startswith("@") or name[0].isupper()) and self.accept("("):
                return Call(name, tuple(self.series(")", depth)))
            if name.startswith("@"):
                raise self.error("expected '(' after function or action name")
            return Ref(name)
        if self.accept("("):
            value = self.expr(depth=depth + 1)
            self.expect(")")
            return value
        if self.accept("["):
            return self.series("]", depth)
        if self.accept("{"):
            obj = {}
            while not self.accept("}"):
                key = self.key()
                self.expect(":")
                obj[key] = self.expr(depth=depth + 1)
                self.accept(",")
            return obj
        if self.kind == "punct" and self.text in ("!", "-"):
            offset = self.pos
            op = self.pop()
            if op == "-" and self.kind == "number" and self.pos == offset + 1:
                return -self.number()
            return Call(op, (self.expr(8, depth + 1),))
        raise self.error("expected an expression")


_PAIRS = {"(": ")", "[": "]", "{": "}"}
_MARKER = re.compile(r"\]\]>openui:(content|context|end)(?:\?[\w@+%./&=:*-]*)?$")
_PREVIEW_FUNCTIONS = {
    "@Get", "@Index", "@Count", "@First", "@Last", "@Sum", "@Avg",
    "@Min", "@Max", "@Round", "@Floor", "@Ceil", "@Abs",
    "@Sort", "@Filter", "@Each",
}


def _display_only(value) -> bool:
    """Reject tool calls, action steps and unknown extensions in a draft."""
    if isinstance(value, Call):
        if value.name in ("Action", "Mutation", "Query"):
            return False
        if value.name.startswith("@") and value.name not in _PREVIEW_FUNCTIONS:
            return False
        value = value.args
    if isinstance(value, dict):
        return all(_display_only(v) for v in value.values())
    if isinstance(value, (tuple, list)):
        return all(_display_only(v) for v in value)
    return True


class _Statement:
    """Track lexical context across physical lines, including literal newlines."""

    def __init__(self, line: int):
        self.line = line
        self.parts: list[str] = []
        self.size = 0
        self.closers: list[str] = []
        self.quote = ""
        self.questions = 0
        self.need_arm = False

    def append(self, text: str) -> bool:
        i = 0
        while i < len(text):
            c = text[i]
            if self.quote:
                if c == "\\":
                    i += 1
                elif c == self.quote:
                    self.quote = ""
            elif c == "#" or text.startswith("//", i):
                text = text[:i]
                break
            elif not c.isspace():
                self.need_arm = False
                if c in ("'", '"'):
                    self.quote = c
                elif c in _PAIRS:
                    if len(self.closers) >= MAX_DEPTH:
                        raise _error(text, i, self.line + len(self.parts), "nesting limit exceeded")
                    self.closers.append(_PAIRS[c])
                elif c in ")]}":
                    if not self.closers or self.closers.pop() != c:
                        raise _error(text, i, self.line + len(self.parts), "mismatched bracket")
                elif not self.closers:
                    if c == "?":
                        self.questions += 1
                    elif c == ":" and self.questions:
                        self.questions -= 1
                        self.need_arm = True
            i += 1
        self.parts.append(text)
        self.size += len(text) + 1
        return not (self.quote or self.closers or self.questions or self.need_arm)

    def source(self) -> str:
        return "\n".join(self.parts)

    def truncation_error(self) -> ValueError:
        message = "unterminated string" if self.quote else "incomplete statement"
        return _error("", 0, self.line, message)


class Stream:
    """Read a stream without exposing partially supplied statements.

    feed() and finish() return names to invalidate. A completed line can be
    extended by a following '?' line. Until its branches are complete, the
    last successfully parsed definition remains available.
    """

    def __init__(self):
        self.definitions: dict[str, object] = {}
        self.errors: list[str] = []
        self._partial = StringIO()
        self._line = 1
        self._size = 0
        self._halted = False
        self._body = True
        self._in_fence = False
        self._skip_fence = False
        self._selected = False
        self._current = _Statement(1)
        self._previous: _Statement | None = None
        self._truncated: _Statement | None = None

    @property
    def pending(self) -> str:
        """Uncommitted logical line, with any line comments already removed."""
        prefix = self._current.source() + "\n" if self._current.parts else ""
        return prefix + self._partial.getvalue()

    def _draft(self) -> _Statement | None:
        if self._truncated:
            return self._truncated
        if self._halted or not self._body or self._skip_fence:
            return None
        if self._selected and not self._in_fence:
            return None
        text = self.pending
        if text.lstrip().startswith("?") and self._previous:
            text = self._previous.source() + "\n" + text
        if len(text) > MAX_STATEMENT or not _ASSIGN.match(text):
            return None
        draft = _Statement(1)
        try:
            for line in text.split("\n"):
                draft.append(line)
        except ValueError:
            return None
        return draft

    @property
    def incomplete(self) -> bool:
        """The latest program ends inside a string or an open delimiter."""
        draft = self._draft()
        return bool(draft and (draft.quote or draft.closers))

    @property
    def incomplete_error(self) -> str | None:
        """The strict diagnostic belonging to the final truncated statement."""
        if self._truncated:
            message = str(self._truncated.truncation_error())
            if message in self.errors:
                return message
        return None

    def preview(self) -> dict[str, object]:
        """Return at most one provisional statement for a read-only display.

        This is an opt-in overlay. Never route events or effects through it.
        Only this view may infer missing quotes and brackets. After finish(),
        only a literal text component can survive as a noninteractive draft.
        """
        draft = self._draft()
        if draft is None:
            return {}
        source = draft.source()
        repaired = bool(draft.quote or draft.closers)
        if draft.quote:
            if (len(source) - len(source.rstrip("\\"))) % 2:
                source += "\\"
            source += draft.quote
        source += "".join(reversed(draft.closers))
        try:
            name, value = _Parser(source, 1).statement()
        except ValueError:
            return {}
        if self._truncated and not (
            not name.startswith("$") and isinstance(value, Call)
            and value.name in ("Text", "TextContent") and value.args
            and all(isinstance(arg, str) for arg in value.args)
        ):
            return {}
        if name in self.definitions and repaired:
            return {}
        if name not in self.definitions and len(self.definitions) >= MAX_DEFINITIONS:
            return {}
        return {name: value} if _display_only(value) else {}

    def _report(self, error: ValueError) -> None:
        if len(self.errors) < MAX_ERRORS:
            self.errors.append(str(error))

    def _stop(self, message: str) -> None:
        self._report(_error("", 0, self._line, message))
        self._halted = True
        self._partial = StringIO()
        self._current = _Statement(self._line)
        self._previous = None
        self._truncated = None

    def _restart(self, changed: set[str]) -> None:
        changed.update(self.definitions)
        self.definitions.clear()
        self.errors.clear()
        self._current = _Statement(self._line)
        self._previous = None
        self._truncated = None

    def _incomplete(self, *, final=False) -> None:
        if self._current.parts:
            if final and (self._current.quote or self._current.closers):
                self._truncated = self._current
            self._report(self._current.truncation_error())
            self._current = _Statement(self._line)

    def _body_line(self, text: str, changed: set[str]) -> str | None:
        """Select the latest content section and prefer fenced program blocks."""
        marker = _MARKER.search(text)
        if marker and (marker.start() == 0 or marker[1] == "content"):
            self._body = marker[1] == "content"
            if self._body:
                self._restart(changed)
                self._selected = self._in_fence = self._skip_fence = False
            else:
                self._incomplete(final=True)
            return None
        if not self._body:
            return None
        stripped = text.lstrip()
        if not self._current.quote and stripped.startswith("```"):
            suffix = stripped[3:].strip()
            if "```" in suffix:
                return None
            if self._in_fence:
                self._in_fence = self._skip_fence = False
                return None
            self._in_fence = True
            if suffix and not _ASSIGN.match(suffix):
                tag, *tail = suffix.split(maxsplit=1)
                self._skip_fence = tag.lower() == "openui-js"
                suffix = tail[0] if tail else ""
            text = suffix
        if self._in_fence:
            if self._skip_fence:
                return None
            if not self._selected:
                if not text.strip() or text.lstrip().startswith(("#", "//")):
                    return None
                if not _ASSIGN.match(text):
                    self._skip_fence = True
                    return None
                self._restart(changed)
                self._selected = True
        elif self._selected:
            return None
        return text

    def _read_line(self, text: str, changed: set[str]) -> None:
        if self._line == 1:
            text = text.removeprefix("\ufeff")
        text = self._body_line(text, changed)
        if text is None:
            return
        cur = self._current
        if cur.parts and not cur.quote and _ASSIGN.match(text):
            # A fresh definition is an unambiguous recovery point. A line
            # inside a multiline string must never be promoted this way.
            self._incomplete()
            self._previous = None
            cur = self._current
        if not cur.parts:
            if not text.strip() or text.lstrip().startswith(("#", "//")):
                return
            if text.lstrip().startswith("?") and self._previous:
                cur = self._current = self._previous
            elif not _ASSIGN.match(text):
                # Quotes in introductory prose cannot swallow a later fence.
                self._report(_error("", 0, self._line, "expected name = expression"))
                self._previous = None
                return
            else:
                cur.line = self._line
            self._previous = None
        if cur.size + len(text) > MAX_STATEMENT:
            self._stop("statement character limit exceeded")
            return
        try:
            if not cur.append(text):
                return
            name, value = _Parser(cur.source(), cur.line).statement()
            if name not in self.definitions and len(self.definitions) >= MAX_DEFINITIONS:
                self._stop("definition limit exceeded")
                return
            if name not in self.definitions or not _same(self.definitions[name], value):
                self.definitions[name] = value
                changed.add(name)
            self._previous = cur
        except ValueError as exc:
            self._report(exc)
        self._current = _Statement(self._line + 1)

    def feed(self, chunk: str) -> set[str]:
        """Consume a text chunk and publish every newly complete line."""
        if not isinstance(chunk, str):
            raise TypeError("OpenUI input must be text")
        if chunk and self._body:
            self._truncated = None
        changed: set[str] = set()
        room = MAX_SOURCE - self._size
        self._size += len(chunk)
        start = 0
        while start < min(room, len(chunk)) and not self._halted:
            end = chunk.find("\n", start, room)
            stop = min(room, len(chunk)) if end < 0 else end
            if self._partial.tell() + stop - start > MAX_STATEMENT + 1:
                self._stop("statement character limit exceeded")
                break
            self._partial.write(chunk[start:stop])
            if end < 0:
                break
            self._read_line(self._partial.getvalue().removesuffix("\r"), changed)
            self._partial = StringIO()
            self._line += 1
            start = end + 1
        if len(chunk) > room and not self._halted:
            self._stop("source character limit exceeded")
        return changed

    def finish(self) -> set[str]:
        """Flush the final line without inserting missing quotes or brackets."""
        changed: set[str] = set()
        if self._partial.tell() and not self._halted:
            self._read_line(self._partial.getvalue(), changed)
            self._partial = StringIO()
            self._line += 1
        self._incomplete(final=True)
        self._previous = None
        return changed


def parse(text: str) -> dict[str, object]:
    """Parse a complete program, raising ValueError on a malformed statement."""
    reader = Stream()
    reader.feed(text)
    reader.finish()
    if reader.errors:
        raise ValueError("\n".join(reader.errors))
    return reader.definitions
