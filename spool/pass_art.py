"""A host-installed travel component. The language supplies only five text values."""
from tkinter import Canvas

from .renderer import FONT, text


class RailPass(Canvas):
    def __init__(self, parent):
        super().__init__(parent, width=190, height=158, bg="#d4ebdf", bd=0, highlightthickness=0)
        self.data = ()
        self.bind("<Configure>", self.draw)

    def update_data(self, origin, destination, service, start, finish):
        values = (origin, destination, service, start, finish)
        if values != self.data:
            self.data = values
            self.draw()

    def draw(self, _event=None):
        w = self.winfo_width()
        if not self.data or w < 20:
            return
        self.delete("all")

        def hill(points, color):
            self.create_polygon([(x * w / 500, y) for x, y in points], fill=color, outline="")

        def label(x, y, value, size, anchor="w", color="#123d35"):
            self.create_text(x, y, text=text(value)[:22], anchor=anchor, fill=color,
                             font=(FONT, -size, "bold"))

        mid = w / 2
        self.create_oval(mid - 23, 39, mid + 23, 85, fill="#ffab60", outline="")
        hill([(0, 84), (50, 54), (103, 84), (190, 28), (237, 73), (271, 54),
              (314, 86), (387, 51), (500, 96), (500, 160), (0, 160)], "#85bba8")
        hill([(152, 53), (190, 28), (216, 53), (194, 44), (181, 54), (180, 45)], "#fff9e4")
        hill([(0, 54), (93, 100), (141, 68), (247, 104), (347, 68), (394, 88),
              (455, 56), (500, 81), (500, 160), (0, 160)], "#448b76")
        hill([(0, 74), (113, 116), (194, 105), (261, 119), (438, 79), (500, 94),
              (500, 160), (0, 160)], "#1e5b4f")
        self.create_rectangle(0, 100, w, 105, fill="#103b34", outline="")
        for x in range(10, w, 42):
            self.create_rectangle(x, 100, x + 6, 130, fill="#103b34", outline="")
        for x in (mid - 81, mid - 28, mid + 25):
            self.create_polygon(x, 98, x, 85, x + 40, 85, x + 51, 95, x + 51, 98,
                                fill="#fffbea", outline="")
            self.create_rectangle(x, 95, x + 51, 98, fill="#f28449", outline="")
            for i in range(5):
                self.create_rectangle(x + 3 + i * 8, 88, x + 9 + i * 8, 93,
                                      fill="#183f36", outline="")
        hill([(0, 87), (109, 116), (240, 130), (335, 113), (500, 89),
              (500, 160), (0, 160)], "#103b34")
        a, b, line, start, end = self.data
        label(15, 23, a, 21)
        label(w - 15, 23, b, 21, "e")
        label(mid, 19, line, 13, "center")
        label(15, 136, start, 19, color="#ffffff")
        label(w - 15, 136, end, 19, "e", "#ffffff")
        self.create_line(92, 137, w - 92, 137, fill="#93d1b0", dash=(3, 4))
        for x in (90, w - 90):
            self.create_oval(x - 4, 133, x + 4, 141, fill="#ffe6b1", outline="")
