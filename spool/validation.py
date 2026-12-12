"""Local field checks with a bounded, character-by-character pattern reader."""

from __future__ import annotations

import math
import re
from urllib.parse import urlsplit


# parseFloat accepts a numeric prefix, including an incomplete exponent's base.
_NUMBER = re.compile(r"[+-]?(?:Infinity|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)")
_META = r"\[](){}.*+?^$|"
_DIGITS = frozenset("0123456789")
_MAX_PATTERN = 256
_MAX_REPEAT = 64
_MAX_WIDTH = 256


def _positive_class(body: str) -> frozenset[str] | None:
    """Read printable ASCII members and ranges within one alphanumeric group."""
    if not body or not body.isascii() or not body.isprintable() or any(c in body for c in "^[\\"):
        return None
    members = set()
    i = 0
    while i < len(body):
        first = body[i]
        if first == "-" and i not in (0, len(body) - 1):
            return None
        if i + 2 < len(body) and body[i + 1] == "-":
            last = body[i + 2]
            if not any(a <= first <= last <= b for a, b in ("09", "AZ", "az")):
                return None
            members.update(map(chr, range(ord(first), ord(last) + 1)))
            i += 3
        else:
            members.add(first)
            i += 1
    return frozenset(members)


def _positions(pattern) -> list[frozenset[str]] | None:
    """Read the entire rule before checking a value, even after an early mismatch."""
    if not isinstance(pattern, str) or not 3 <= len(pattern) <= _MAX_PATTERN:
        return None
    if pattern[0] != "^" or pattern[-1] != "$":
        return None
    body = pattern[1:-1]
    positions = []
    i = 0
    while i < len(body):
        char = body[i]
        i += 1
        if char == "[":
            end = body.find("]", i)
            if end == -1:
                return None
            allowed = _positive_class(body[i:end])
            if allowed is None:
                return None
            i = end + 1
        elif char == "\\":
            if i == len(body) or body[i] not in _META + "/-d":
                return None
            allowed = _DIGITS if body[i] == "d" else frozenset(body[i])
            i += 1
        elif char in _META or not char.isprintable():
            return None
        else:
            allowed = frozenset(char)

        count = 1
        if i < len(body) and body[i] == "{":
            end = body.find("}", i + 1)
            if end == -1:
                return None
            digits = body[i + 1:end]
            if not digits or digits[0] == "0" or not _DIGITS.issuperset(digits):
                return None
            count = int(digits)
            if count > _MAX_REPEAT:
                return None
            i = end + 1
        if len(positions) + count > _MAX_WIDTH:
            return None
        positions.extend([allowed] * count)
    return positions


def _number(value):
    if type(value) in (int, float):
        return None if value != value else value
    if isinstance(value, str):
        match = _NUMBER.match(value.lstrip().lstrip("\ufeff").lstrip())
        if match:
            return float(match[0])
    return None


def _email(value):
    if not isinstance(value, str) or any(c.isspace() for c in value):
        return False
    local, _, domain = value.partition("@")
    return bool(local and "@" not in domain and "." in domain[1:-1])


def _url(value):
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 for c in value):
        return False
    try:
        parts = urlsplit(value)
        # Accessing port validates both its format and range.
        return bool(parts.scheme and parts.hostname and (parts.port is None or parts.port >= 0))
    except ValueError:
        return False


def _bound(value, length):
    if type(value) not in (float, int) or abs(value) > 1e308 or not math.isfinite(value):
        return None
    if length and (int(value) != value or value < 0):
        return None
    return int(value) if int(value) == value else value


def validate(value, rules) -> str | None:
    """Return the first field error, or None when all applicable checks pass."""
    if rules is None:
        return None
    if not isinstance(rules, dict):
        return "Invalid field rules."
    if value is None or isinstance(value, (str, list, dict)) and not value:
        return "This field is required." if rules.get("required") else None

    for rule, arg in rules.items():
        if rule == "email" and arg and not _email(value):
            return "Enter a valid email address."
        if rule == "url" and arg and not _url(value):
            return "Enter a URL with a scheme and host."
        if rule == "numeric" and arg and _number(value) is None:
            return "Enter a number."
        if rule == "pattern" and arg is not None and arg != "":
            positions = _positions(arg)
            if positions is None:
                return "This renderer cannot verify a custom pattern."
            if (not isinstance(value, str) or len(value) != len(positions)
                    or any(c not in allowed for c, allowed in zip(value, positions))):
                return "Enter a value in the requested format."
        if rule not in ("minLength", "maxLength", "min", "max") or arg is None:
            continue
        length = rule in ("minLength", "maxLength")
        bound = _bound(arg, length)
        if bound is None:
            return f"Invalid {rule} rule."
        if length:
            if isinstance(value, str):
                size = len(value.encode("utf-16-le", "surrogatepass")) // 2
                unit = "character"
            elif isinstance(value, (list, dict)):
                size = len(value)
                unit = "item"
            else:
                continue
            unit += "" if bound == 1 else "s"
            if rule == "minLength" and size < bound:
                return f"Use at least {bound} {unit}."
            if rule == "maxLength" and size > bound:
                return f"Use at most {bound} {unit}."
        else:
            number = _number(value)
            if number is None:
                return "Enter a number."
            if rule == "min" and number < bound:
                return f"Enter a number at least {bound}."
            if rule == "max" and number > bound:
                return f"Enter a number no greater than {bound}."
    return None
