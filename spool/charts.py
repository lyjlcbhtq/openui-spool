"""Native OpenUI categorical charts. All drawing and hit testing stay in Tk."""

from __future__ import annotations

import math
import re
import tkinter as tk
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from tkinter import font as tkfont

from .lang import Call

__all__ = ["Chart"]

_INK, _MUTED = "#182623", "#526761"
_COLORS = ("#13765e", "#714dea", "#d67943", "#3274aa", "#ac5684", "#748532")
_LIGHT = ("#e0f2eb", "#eeeafa", "#fbeee5", "#e6f1fa", "#f9eaf1", "#f0f4df")
_KINDS = {"BarChart", "LineChart", "AreaChart"}
_POINT_LIMIT = 4096


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (float, int, str)):
        return None
    try:
        result = float(value)
    except (ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _label(value, fallback: str) -> str:
    if isinstance(value, str):
        text = value[:160]
    elif _number(value) is not None:
        text = str(value)
    else:
        return fallback
    clean = re.sub(r"[\x00-\x1f\ud800-\udfff]", " ", text)
    return " ".join(clean.split()) or fallback


@dataclass(frozen=True)
class _Series:
    name: str
    values: tuple[float | None, ...]


def _normalize(labels, series) -> tuple[tuple[str, ...], tuple[_Series, ...]]:
    """Preserve category positions. A missing sample remains a gap."""
    labels = labels if isinstance(labels, (tuple, list)) else []
    series = series if isinstance(series, (tuple, list)) else []
    if len(series) > len(_COLORS):
        raise ValueError(f"Chart supports up to {len(_COLORS)} series")
    rows = []
    size = len(labels)
    for item in series:
        if isinstance(item, Call) and item.name == "Series" and len(item.args) >= 2:
            name, values = item.args[:2]
        elif isinstance(item, dict):
            props = item["props"] if isinstance(item.get("props"), dict) else item
            name = props.get("category") or props.get("label") or props.get("name")
            values = props.get("values", props.get("data"))
        else:
            continue
        if isinstance(values, (list, tuple)):
            size = max(size, len(values))
            rows.append((_label(name, f"Series {len(rows) + 1}"), values))
    if size > _POINT_LIMIT:
        raise ValueError(f"Chart supports up to {_POINT_LIMIT:,} categories")
    names = tuple(_label(labels[i], str(i + 1)) if i < len(labels) else str(i + 1)
                  for i in range(size))
    data = tuple(_Series(name, tuple(map(_number, seq)) + (None,) * (size - len(seq)))
                 for name, seq in rows)
    return names, data


def _ticks(low: float, high: float) -> tuple[Decimal, ...]:
    """Choose a zero-inclusive domain with about four equal intervals."""
    lo = Decimal(str(min(low, 0.0)))
    hi = Decimal(str(max(high, 0.0)))
    if lo == hi:
        hi = Decimal(1)
    rough = (hi - lo) / 4
    base = Decimal(1).scaleb(rough.adjusted())
    step = next(base * x for x in (1, 2, Decimal("2.5"), 5, 10) if base * x >= rough)
    first = int((lo / step).to_integral_value(rounding=ROUND_FLOOR))
    last = int((hi / step).to_integral_value(rounding=ROUND_CEILING))
    return tuple(i * step for i in range(first, last + 1))


def _format(value, compact=False) -> str:
    if value is None:
        return "\u2014"
    if value == 0:
        return "0"
    n = Decimal(str(value))
    exp = n.adjusted()
    if exp < -3 or exp >= 15:
        mantissa, exponent = f"{n:.4E}".split("E")
        return f"{mantissa.rstrip('0').rstrip('.')}e{int(exponent)}"
    rank = max(0, exp // 3) if compact else 0
    scaled = n.scaleb(-3 * rank)
    text = format(scaled, ",f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text + ("", "K", "M", "B", "T")[rank]


def _fit(font, text: str, width: float) -> str:
    if font.measure(text) <= width:
        return text
    if font.measure("…") > width:
        return ""
    lo, hi = 0, len(text)
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if font.measure(text[:mid] + "…") <= width:
            lo = mid
        else:
            hi = mid
    return text[:lo] + "…"


class Chart(tk.Canvas):
    """Grouped bars, linear lines and areas with pointer and keyboard readouts."""

    def __init__(self, parent):
        super().__init__(parent, width=360, height=185, background="#ffffff",
                         borderwidth=0, highlightthickness=0, takefocus=True)
        self._axis = tkfont.Font(root=self, family="Segoe UI", size=-11)
        self._body = tkfont.Font(root=self, family="Segoe UI", size=-12)
        self._bold = tkfont.Font(root=self, family="Segoe UI", size=-12, weight="bold")
        self._kind = ""
        self._labels = ()
        self._series = ()
        self._ticks = ()
        self._message = "No values yet"
        self._width, self._height = 360, 185
        self._first = self._count = 0
        self._selected = None
        self._xs = []
        self.bind("<Configure>", self._resize)
        self.bind("<Motion>", self._hover)
        self.bind("<Button-1>", self._click)
        self.bind("<Leave>", self._clear)
        self.bind("<FocusOut>", self._clear)
        self.bind("<FocusIn>", self._focus)
        for key in ("Left", "Right", "Home", "End", "Prior", "Next", "Escape"):
            self.bind(f"<{key}>", self._key)

    def update_data(self, kind, labels, series):
        """Replace the entire dataset. Input values are never mutated."""
        self._kind = kind
        self._first = 0
        self._labels = self._series = self._ticks = ()
        self._message = "No values yet"
        try:
            if not isinstance(kind, str) or kind not in _KINDS:
                raise ValueError("Unsupported chart")
            self._labels, self._series = _normalize(labels, series)
        except ValueError as exc:
            self._message = str(exc)
        values = [v for s in self._series for v in s.values if v is not None]
        if values:
            self._ticks = _ticks(min(values), max(values))
        self._draw()

    def _resize(self, event):
        if (event.width, event.height) != (self._width, self._height):
            self._width, self._height = event.width, event.height
            self._draw()

    def _draw(self):
        self.delete("all")
        self._selected = None
        self._xs = []
        w, h = self._width, self._height
        if not self._ticks or w < 150 or h < 120:
            msg = self._message if not self._ticks else "Widen chart"
            self.create_text(w / 2, h / 2, text=_fit(self._body, msg, w - 8),
                             font=self._body, fill=_MUTED, tags="empty")
            return
        marks = [_format(t, True) for t in self._ticks]
        self._left = max(self._axis.measure(t) for t in marks) + 12
        self._right = w - 8
        self._top, self._bottom = 37, h - 27
        self._zero = self._y(0)
        width = self._right - self._left
        # Large datasets keep their exact values on stable axes. Page through
        # them instead of dropping peaks or drawing multiple bars per pixel.
        minimum = 7 + 4 * len(self._series) if self._kind == "BarChart" else 2
        self._count = min(len(self._labels), max(1, int(width // minimum)))
        self._first = min(self._first, len(self._labels) - self._count)
        self._step = width / self._count
        self._xs = [self._left + (i + 0.5) * self._step for i in range(self._count)]
        self._legend()
        if self._kind == "AreaChart":
            # Layer larger areas behind smaller ones. All outlines are drawn
            # after the fills, including where two series cross.
            def extent(index):
                row = self._series[index].values
                return sum(abs(v) for v in row[self._first:self._first + self._count]
                           if v is not None)

            for i in sorted(range(len(self._series)), key=extent, reverse=True):
                self._curve(i, fill=True)
        gap = (self._bottom - self._top) / (len(marks) - 1)
        stride = math.ceil((self._axis.metrics("linespace") + 2) / gap)
        zero = self._ticks.index(0)
        for i, (value, mark) in enumerate(zip(self._ticks, marks)):
            y = round(self._y(value))
            self.create_line(self._left, y, self._right, y,
                             fill="#bdd1c9" if value == 0 else "#e6eeea",
                             tags="baseline" if value == 0 else "grid")
            if (i - zero) % stride == 0:
                self.create_text(self._left - 8, y, anchor="e", text=mark,
                                 fill=_MUTED, font=self._axis, tags="tick")
        for i in range(len(self._series)):
            if self._kind == "BarChart":
                self._bars(i)
            else:
                self._curve(i)
        self._categories()

    def _y(self, value):
        lo, hi = self._ticks[0], self._ticks[-1]
        fraction = float((Decimal(str(value)) - lo) / (hi - lo))
        return self._bottom - fraction * (self._bottom - self._top)

    def _legend(self):
        x, right = 6, self._width - 6
        if self._count < len(self._labels):
            page = f"{self._first + 1}\u2013{self._first + self._count} / {len(self._labels)}"
            self.create_text(right - 22, 13, anchor="e", text=page, fill=_MUTED,
                             font=self._axis, tags="range")
            self._next_x = right - 8
            self._prev_x = right - self._axis.measure(page) - 36
            for cx, sign in ((self._prev_x, -1), (self._next_x, 1)):
                self.create_line(cx - 2 * sign, 9, cx + 2 * sign, 13, cx - 2 * sign, 17,
                                 fill=_MUTED, width=2, tags="range")
            right = self._prev_x - 16
        space = right - x
        count = min(len(self._series), max(0, int(space // 56)))
        extra = len(self._series) - count
        if extra:
            self.create_text(right, 13, anchor="e", text=f"+{extra}",
                             font=self._axis, fill=_MUTED, tags="legend")
            right -= 24
        for i, series in enumerate(self._series[:count]):
            room = (right - x) / (count - i)
            name = _fit(self._body, series.name, room - 22)
            self.create_oval(x, 9, x + 8, 17, fill=_COLORS[i], outline="", tags="legend")
            self.create_text(x + 13, 13, text=name, anchor="w", font=self._body,
                             fill=_INK, tags="legend")
            x += 30 + self._body.measure(name)

    def _categories(self):
        n = self._count
        width = self._right - self._left
        labels = self._labels[self._first:self._first + n]
        ideal = min(88, max(32, max(self._axis.measure(s) for s in labels) + 12))
        count = max(1, min(n, int(width // ideal)))
        indices = ([n // 2] if count == 1 else
                   [round(i * (n - 1) / (count - 1)) for i in range(count)])
        centers = [self._xs[i] for i in indices]
        edges = [self._left, *((a + b) / 2 for a, b in zip(centers, centers[1:])), self._right]
        for i, left, right in zip(indices, edges, edges[1:]):
            text = _fit(self._axis, labels[i], right - left - 8)
            half = self._axis.measure(text) / 2
            x = min(right - half - 3, max(left + half + 3, self._xs[i]))
            self.create_text(x, self._bottom + 15, text=text, fill=_MUTED,
                             font=self._axis, tags="category")

    def _bars(self, index):
        series = self._series[index]
        group = min(self._step * 0.72, 38 * len(self._series))
        slot = group / len(self._series)
        bar = slot - min(3, slot / 6)
        base = self._zero
        for i, x in enumerate(self._xs):
            value = series.values[self._first + i]
            if value is None or value == 0:
                continue
            tip = self._y(value)
            center = x - group / 2 + slot * (index + 0.5)
            left, right = center - bar / 2, center + bar / 2
            radius = min(2.5, bar / 4, abs(tip - base) / 2)
            shoulder = tip + (radius if value > 0 else -radius)
            self.create_polygon(
                left, base, left, shoulder, left + radius, tip,
                right - radius, tip, right, shoulder, right, base,
                fill=_COLORS[index], outline="", tags=("bar", f"series{index}"),
            )

    def _curve(self, index, fill=False):
        series = self._series[index]
        points = []
        for i in range(self._count + 1):
            value = series.values[self._first + i] if i < self._count else None
            if value is not None:
                points.append((self._xs[i], self._y(value)))
                continue
            if not points:
                continue
            if fill and len(points) > 1:
                self.create_polygon((points[0][0], self._zero), *points,
                                    (points[-1][0], self._zero),
                                    fill=_LIGHT[index], outline="", tags="area")
            if not fill:
                if len(points) > 1:
                    self.create_line(*points, fill=_COLORS[index], width=2.5,
                                     joinstyle="round", capstyle="round",
                                     tags=("line", f"series{index}"))
                if self._step >= 21 or len(points) == 1:
                    for x, y in points:
                        self.create_oval(x - 3, y - 3, x + 3, y + 3, fill="#ffffff",
                                         outline=_COLORS[index], width=2, tags="point")
            points = []

    def _clear(self, event=None):
        self.delete("hover")
        self._selected = None

    def _focus(self, event):
        if self._xs and self._selected is None:
            self._select(self._first)

    def _hover(self, event):
        if (self._xs and self._left <= event.x < self._right
                and self._top - 8 <= event.y <= self._bottom + 20):
            self._select(self._first + int((event.x - self._left) / self._step))
        else:
            self._clear()

    def _click(self, event):
        if not self._xs:
            return
        self.focus_set()
        if self._count < len(self._labels) and event.y < 25:
            if abs(event.x - self._prev_x) <= 11:
                self._page(-1)
                return
            if abs(event.x - self._next_x) <= 11:
                self._page(1)
                return
        self._hover(event)

    def _page(self, delta):
        end = len(self._labels) - self._count
        self._first = max(0, min(end, self._first + delta * self._count))
        self._draw()

    def _key(self, event):
        if not self._xs:
            return
        current = self._selected if self._selected is not None else self._first
        moves = {
            "Left": current - 1, "Right": current + 1,
            "Home": 0, "End": len(self._labels) - 1,
            "Prior": current - self._count, "Next": current + self._count,
        }
        if event.keysym == "Escape":
            self._clear()
        elif event.keysym in moves:
            self._select(moves[event.keysym])
        return "break"

    def _select(self, position):
        if not self._xs:
            return
        position = min(len(self._labels) - 1, max(0, position))
        if position == self._selected:
            return
        if not self._first <= position < self._first + self._count:
            self._first = (position // self._count) * self._count
            self._draw()
        self._clear()
        self._selected = position
        x = self._xs[position - self._first]
        self.create_line(x, self._top, x, self._bottom, fill="#819f94", dash=(2, 3),
                         tags=("hover", "guide"))
        if self._kind != "BarChart":
            for i, series in enumerate(self._series):
                value = series.values[position]
                if value is not None:
                    y = self._y(value)
                    self.create_oval(x - 4, y - 4, x + 4, y + 4, fill=_COLORS[i],
                                     outline="#ffffff", width=1.5, tags="hover")
        self._tooltip(position, x)

    def _tooltip(self, position, x):
        title = self._labels[position]
        values = [_format(row.values[position]) for row in self._series]
        widest = max(self._bold.measure(v) for v in values)
        names = max(self._body.measure(row.name) for row in self._series)
        width = min(self._width - 8, max(136, names + widest + 52, self._bold.measure(title) + 22))
        spacing = min(18, (self._height - 38) / len(values))
        body, bold = (self._axis, self._axis) if spacing < 16 else (self._body, self._bold)
        height = 30 + spacing * len(values)
        left = x + 14 if x + width + 18 < self._width else x - width - 14
        left = max(4, min(left, self._width - width - 4))
        top = max(4, min(self._top, self._height - height - 4))
        right, bottom = left + width, top + height
        self.create_polygon(left + 5, top, right - 5, top, right, top + 5,
                            right, bottom - 5, right - 5, bottom, left + 5, bottom,
                            left, bottom - 5, left, top + 5, fill=_INK, outline="", tags="hover")
        self.create_text(left + 10, top + 14, anchor="w", fill="#ffffff", font=self._bold,
                         text=_fit(self._bold, title, width - 20), tags="hover")
        for i, (row, value) in enumerate(zip(self._series, values)):
            y = top + 24 + (i + 0.5) * spacing
            self.create_oval(left + 10, y - 3, left + 16, y + 3, fill=_COLORS[i],
                             outline=_LIGHT[i], tags="hover")
            if bold.measure(value) > width - 60:
                value = format(row.values[position], ".4g")
            space = width - bold.measure(value) - 42
            self.create_text(left + 22, y, anchor="w", text=_fit(body, row.name, space),
                             fill="#e1ebe7", font=body, tags="hover")
            self.create_text(right - 10, y, anchor="e", text=value,
                             fill="#ffffff", font=bold, tags=("hover", "readout"))
