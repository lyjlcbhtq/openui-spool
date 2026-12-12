"""Geometry and interaction checks against an actual, withdrawn Tk canvas."""

import math
import tkinter as tk
import unittest
from decimal import Decimal
from types import SimpleNamespace

from spool.charts import Chart, _format, _normalize, _ticks
from spool.lang import Call, parse


class ChartDataTests(unittest.TestCase):
    def test_official_series_and_unequal_lengths_preserve_nulls(self):
        tree = parse('root = LineChart(["A", "B"], [Series("Sales", [3, null, 5])])')
        labels, series = tree["root"].args
        series.append({"category": "Target", "values": [7]})
        names, rows = _normalize(labels, series)
        self.assertEqual(names, ("A", "B", "3"))
        self.assertEqual(rows[0].name, "Sales")
        self.assertEqual(rows[0].values, (3, None, 5))
        self.assertEqual(rows[1].values, (7, None, None))
        self.assertEqual(labels, ["A", "B"])
        self.assertEqual(series[1]["values"], [7])

    def test_malformed_values_do_not_become_zero(self):
        raw = [float("inf"), "NaN", None, False, [], {}, 10**600, " 1.2 ", -4]
        names, rows = _normalize([], [None, {}, {"name": "A\nB", "data": raw}])
        self.assertEqual(len(names), 9)
        self.assertEqual(rows[0].name, "A B")
        self.assertEqual(rows[0].values, (None,) * 7 + (1.2, -4))

    def test_scale_is_zero_inclusive_with_evenly_spaced_ticks(self):
        for lo, hi in ((-2, 9), (-90, -1), (0, 0), (0.2, 0.25), (5e-324, 5e-324),
                       (-1.7e308, 1.7e308), (1e18, 1e19)):
            with self.subTest(lo=lo, hi=hi):
                ticks = _ticks(lo, hi)
                self.assertLessEqual(ticks[0], Decimal(str(lo)))
                self.assertGreaterEqual(ticks[-1], Decimal(str(hi)))
                self.assertIn(0, ticks)
                self.assertLessEqual(len(ticks), 6)
                self.assertEqual(len(set(b - a for a, b in zip(ticks, ticks[1:]))), 1)
                self.assertEqual(len(set(_format(t, True) for t in ticks)), len(ticks))

    def test_axis_and_tooltip_units(self):
        self.assertEqual(_format(1250000, True), "1.25M")
        self.assertEqual(_format(-12345.67), "-12,345.67")
        self.assertEqual(_format(None), "—")
        self.assertEqual(_format(-0.0), "0")
        self.assertEqual(_format(0.0000000025, True), "2.5e-9")

    def test_oversize_inputs_have_explicit_limits(self):
        with self.assertRaisesRegex(ValueError, "series"):
            _normalize([], [None] * 1000)
        with self.assertRaisesRegex(ValueError, "categories"):
            _normalize([""] * 4097, [])


class TkChartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"Tk display unavailable ({exc})") from exc
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.chart = Chart(self.root)
        self.addCleanup(self.chart.destroy)

    def resize(self, width, height=185):
        self.chart._resize(SimpleNamespace(width=width, height=height))

    def texts(self, tag):
        return [self.chart.itemcget(k, "text") for k in self.chart.find_withtag(tag)
                if self.chart.type(k) == "text"]

    def boxes(self, tag):
        return [self.chart.bbox(k) for k in self.chart.find_withtag(tag)
                if self.chart.type(k) == "text"]

    def test_grouped_bars_draw_on_opposite_sides_of_zero(self):
        c = self.chart
        c.update_data("BarChart", ["Jan", "Feb"], [
            Call("Series", ("Income", [10.25, None])),
            {"category": "Cost", "values": [-6, 3]},
        ])
        self.assertEqual(len(c.find_withtag("bar")), 3)
        top, bottom, _ = c.find_withtag("bar")
        self.assertEqual(c.itemcget(top, "fill"), "#13765e")
        self.assertEqual(c.itemcget(bottom, "fill"), "#714dea")
        self.assertLessEqual(max(c.coords(top)[1::2]), c._zero)
        self.assertGreaterEqual(min(c.coords(bottom)[1::2]), c._zero)
        self.assertEqual(self.texts("category"), ["Jan", "Feb"])
        self.assertEqual(self.texts("legend"), ["Income", "Cost"])
        c._hover(SimpleNamespace(x=c._xs[1], y=56))
        self.assertEqual(self.texts("readout"), ["—", "3"])
        c._clear()
        self.assertFalse(c.find_withtag("hover"))

    def test_line_and_area_segments_break_at_missing_values(self):
        c = self.chart
        for kind in ("AreaChart", "LineChart"):
            c.update_data(kind, [], [{"category": "A", "values": [1, 2, None, -4, -1, None, 2]}])
            self.assertEqual(len(c.find_withtag("area")), 2 if kind == "AreaChart" else 0)
            self.assertEqual(len(c.find_withtag("line")), 2)
            self.assertEqual(len(c.find_withtag("point")), 5)
            for item in c.find_withtag("line"):
                self.assertNotIn(c._xs[2], c.coords(item)[::2])
        c.update_data("LineChart", [], [{"category": "Only", "values": [0]}])
        self.assertEqual(len(c.find_withtag("point")), 1)
        self.assertEqual(len(c.find_withtag("line")), 0)

    def test_hover_is_bounded_and_updates_are_clean(self):
        c = self.chart
        c.update_data("LineChart", ["a", "b"], [{"category": "Tickets", "values": [21, 27]}])
        for i in range(20):
            c._hover(SimpleNamespace(x=c._xs[i % 2], y=65))
            self.assertEqual(len(c.find_withtag("guide")), 1)
        c._hover(SimpleNamespace(x=-5, y=20))
        self.assertFalse(c.find_withtag("hover"))
        c._focus(None)
        self.assertEqual(self.texts("readout"), ["21"])
        c.update_data("BarChart", [], [])
        self.assertFalse(c.find_withtag("line"))
        self.assertFalse(c.find_withtag("hover"))
        self.assertEqual(self.texts("empty"), ["No values yet"])

    def test_labels_and_readouts_stay_inside_at_several_widths(self):
        c = self.chart
        labels = [f"Quarter {j} / Central station revenue" for j in range(18)]
        c.update_data("BarChart", labels, [
            {"category": "Long group name " * 3, "values": [i * 1414.25 for i in range(18)]},
            {"category": "South", "values": [-2200] * 18},
        ])
        for width in (150, 182, 231, 314, 436, 799, 1200):
            with self.subTest(width=width):
                self.resize(width)
                for tag in ("category", "legend"):
                    boxes = sorted(self.boxes(tag))
                    self.assertGreater(len(boxes), 0)
                    for left, _, right, _ in boxes:
                        self.assertGreaterEqual(left, 0)
                        self.assertLessEqual(right, width)
                    for a, b in zip(boxes, boxes[1:]):
                        self.assertLessEqual(a[2], b[0])
                for x in (c._xs[0], c._xs[-1]):
                    c._hover(SimpleNamespace(x=x, y=61))
                    for left, top, right, bottom in self.boxes("hover"):
                        self.assertGreaterEqual(left, 0)
                        self.assertGreaterEqual(top, 0)
                        self.assertLessEqual(right, width)
                        self.assertLessEqual(bottom, 185)

    def test_paging_by_mouse_and_keyboard_keeps_the_scale(self):
        c = self.chart
        c.update_data("BarChart", [], [{"name": "Sample", "data": list(range(700))}])
        marks = self.texts("tick")
        self.assertTrue(c.find_withtag("range"))
        c._click(SimpleNamespace(x=c._next_x, y=13))
        self.assertEqual(c._first, c._count)
        c._click(SimpleNamespace(x=c._prev_x, y=13))
        self.assertEqual(c._first, 0)
        for key, value in (("End", "699"), ("Left", "698"), ("Home", "0"), ("Right", "1")):
            c._key(SimpleNamespace(keysym=key))
            self.assertEqual(self.texts("readout"), [value])
            self.assertEqual(self.texts("tick"), marks)
        c._key(SimpleNamespace(keysym="Escape"))
        self.assertFalse(c.find_withtag("hover"))

    def test_compact_six_series_chart_does_not_crowd_tick_or_readout_rows(self):
        c = self.chart
        c.update_data("AreaChart", [], [
            {"category": f"North {i}", "values": [-15238534000.565, 1e304]}
            for i in range(6)
        ])
        self.resize(180, 120)
        c._select(0)
        self.assertEqual(len(self.boxes("readout")), 6)
        for tag in ("tick", "readout"):
            boxes = sorted(self.boxes(tag), key=lambda b: b[1])
            for a, b in zip(boxes, boxes[1:]):
                self.assertLessEqual(a[3], b[1])

    def test_no_invalid_coordinates_with_extreme_or_missing_data(self):
        c = self.chart
        for data in ([0, 0, 0], [5e-324], [-1.7e308, 1.7e308], [None, math.nan, "-inf"]):
            c.update_data("AreaChart", ["x", "y"], [{"category": "Load", "values": data}])
            self.assertTrue(c.find_all())
            for item in c.find_all():
                self.assertTrue(all(math.isfinite(v) for v in c.coords(item)))
        self.assertEqual(self.texts("empty"), ["No values yet"])
        self.resize(66, 70)
        c.update_data("BarChart", ["x"], [{"values": [1]}])
        self.assertTrue(c.find_withtag("empty"))
        self.resize(520)
        self.assertTrue(c.find_withtag("bar"))


if __name__ == "__main__":
    unittest.main()
