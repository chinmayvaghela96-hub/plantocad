"""One drawing in metres, and every file made from it: page, PDF, CAD, Excel, 3D."""

import io
import math
from dataclasses import dataclass, field

import ezdxf
import numpy as np
import shapely
from ezdxf.enums import TextEntityAlignment
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from .. import boq, building
from .. import cad_export as cad
from ..pdf_writer import Page, text_width, write

W, H = 420.0, 297.0  # A3
SIDE = 118.0
PAPERS = {"A3": (420.0, 297.0), "A2": (594.0, 420.0), "A1": (841.0, 594.0),
          "A0": (1189.0, 841.0)}
SCALES = (50, 100, 200, 250, 300, 400, 500, 600, 800, 1000, 1250, 1500, 2000, 2500, 3000, 4000,
          5000, 7500, 10000, 20000, 25000, 50000)
INK, SOFT = "#1d2733", "#6b7786"
_ALIGN = {"left": TextEntityAlignment.MIDDLE_LEFT, "center": TextEntityAlignment.MIDDLE_CENTER,
          "right": TextEntityAlignment.MIDDLE_RIGHT}


def rgb(color: str) -> tuple[float, float, float]:
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def number(v: float, digits: int = 2) -> str:
    """12,34,567.89 as it is written in India."""
    whole, _, rest = f"{abs(v):.{digits}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    parts = []
    while head:
        parts.append(head[-2:])
        head = head[:-2]
    sign = "-" if v < 0 and float(f"{v:.{digits}f}") else ""
    return sign + ",".join([*reversed(parts), tail]) + (f".{rest}" if rest else "")


@dataclass
class Drawing:
    box: tuple[float, float, float, float]
    name: str = ""
    art: list[dict] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    tables: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    solids: list = field(default_factory=list)
    materials: dict = field(default_factory=dict)
    storeys: list[str] = field(default_factory=lambda: ["Model"])
    colors: dict[str, int] = field(default_factory=dict)  # CAD colour of each layer
    more: dict = field(default_factory=dict)  # only for the page
    pages: list["Drawing"] = field(default_factory=list)  # further sheets
    space: tuple[float, float] = (1.0, 1.0)  # a graph is drawn taller than it is
    scale: int = 0
    graph: bool = False  # it has no scale
    paper: str = "A3"
    signs: list[str] = field(default_factory=list)  # boxes for signatures
    digits: int = 4  # of a coordinate; degrees need more than metres

    def __post_init__(self) -> None:
        x0, y0, x1, y1 = self.box
        wide, high = PAPERS[self.paper][0] - SIDE - 40, PAPERS[self.paper][1] - 56
        need = max((x1 - x0) / wide, (y1 - y0) / high, 1e-9) * 1000
        if self.graph:
            self.scale = self.scale or math.ceil(need)
        self.scale = self.scale or next((s for s in SCALES if s >= need), math.ceil(need))

    def _points(self, points) -> list[list[float]]:
        return [[round(float(p[0]), self.digits), round(float(p[1]), self.digits)] for p in points]

    # -- drawing -- #

    def mm(self, size: float) -> float:
        """Metres on the ground for a size on paper."""
        return size * self.scale / 1000

    def line(self, points, layer: str, color=INK, width=0.25, closed=False, dash=False) -> None:
        self.art.append({"kind": "line", "points": self._points(points), "layer": layer,
                         "color": color, "width": width, "closed": closed, "dash": dash})

    def area(self, shape, layer: str, color, edge=None, width=0.18, alpha=1.0) -> None:
        for p in shapely.get_parts(shape):
            if p.geom_type == "Polygon" and not p.is_empty:
                rings = [self._points(r.coords[:-1]) for r in (p.exterior, *p.interiors)]
                self.art.append({"kind": "area", "points": rings, "layer": layer, "color": color,
                                 "edge": edge, "width": width, "alpha": alpha})

    def text(self, at, text: str, layer: str, size=2.5, turn=0.0, color=INK, align="center",
             bold=False, halo=False) -> None:
        turn = (turn + 90) % 180 - 90  # never upside down
        turn = 90 if turn == -90 else turn
        self.art.append({"kind": "text", "at": self._points([at])[0], "text": text, "layer": layer,
                         "size": self.mm(size), "turn": round(turn, 3), "color": color,
                         "align": align, "bold": bold, "halo": halo})

    def label(self, shape, rows: list[tuple[str, float, bool]], layer: str, color=INK,
              fill=0.95) -> None:
        """Words in the middle of a shape, turned along it and small enough to fit."""
        shape = max(shapely.get_parts(shape), key=lambda g: g.area)
        if shape.is_empty or shape.geom_type != "Polygon":
            return
        frame = np.array(shapely.oriented_envelope(shape).exterior.coords)[:4]
        d = max((frame[1] - frame[0], frame[2] - frame[1]), key=lambda v: np.hypot(*v))
        ring = shapely.maximum_inscribed_circle(shape)
        at, free = np.array(ring.coords[0]), 2 * ring.length
        turn = math.degrees(math.atan2(d[1], d[0]))
        turn = 90.0 if round((turn + 90) % 180, 6) in (0, 180) else (turn + 90) % 180 - 90
        if free > 0.45 * np.hypot(*d) and abs(turn) > 20:
            turn = 0.0  # as wide as it is long: easier to read level
        way = np.array([math.cos(math.radians(turn)), math.sin(math.radians(turn))])
        across = shape.intersection(shapely.LineString(
            [at - way * shape.length, at + way * shape.length]))
        across = next((p for p in shapely.get_parts(across) if p.distance(
            shapely.Point(at)) < 1e-6), across)
        if across.geom_type == "LineString" and len(across.coords) > 1:
            middle = across.interpolate(0.5, normalized=True)
            if shape.boundary.distance(middle) > 0.35 * free:
                at = np.array(middle.coords[0])
            else:  # round a corner: stay in the wide part
                short = min(np.hypot(*(at - np.array(c))) for c in across.coords)
                across = shapely.LineString([at - way * short, at + way * short])
        tall = 1.9 * sum(s for _, s, _ in rows)
        need = max(text_width(t, s) for t, s, _ in rows)
        fit = min(1.0, 0.9 * across.length / self.mm(need), fill * free / self.mm(tall))
        if self.mm(fit * max(s for _, s, _ in rows)) < self.mm(0.8):
            return
        up = np.array([-way[1], way[0]])
        y = self.mm(tall * fit) / 2
        for text, size, bold in rows:
            y -= self.mm(0.95 * size * fit)
            self.text(at + up * y, text, layer, size * fit, turn, color, bold=bold)
            y -= self.mm(0.95 * size * fit)

    def dim(self, a, b, off: float, text: str = "", layer="DIMENSIONS", size=2.2) -> None:
        """Measured from a to b, the line ``off`` metres to the left of that direction."""
        a, b = np.asarray(a, float), np.asarray(b, float)
        d = b - a
        length = float(np.hypot(*d))
        if length < 1e-6:
            return
        d /= length
        side = np.array([-d[1], d[0]])
        p, q, h = a + side * off, b + side * off, self.mm(size)
        parts, sign = [], math.copysign(1, off or 1)
        for s, e in ((a, p), (b, q)):
            if abs(off) > 1.2 * h:
                parts.append([s + side * sign * 0.6 * h, e + side * sign * 0.5 * h])
            parts.append([e - (d + side) * 0.45 * h, e + (d + side) * 0.45 * h])
        parts.append([p, q])
        text = text or f"{length:.2f}"
        turn = math.degrees(math.atan2(d[1], d[0]))
        flip = -1 if (turn + 90) % 360 > 180 else 1
        fits = text_width(text, h) < length - 0.5 * h
        at = (p + q) / 2 + side * flip * h * (1.0 if fits else -1.2)
        for s in parts:
            self.line(s, layer, SOFT, 0.13)
            self.art[-1]["of"] = "dim"
        self.text(at, text, layer, size, turn, SOFT)
        self.art[-1] |= {"of": "dim", "dim": (a.tolist(), b.tolist(), off), "own": text}

    def check(self, ok: bool | None, text: str, why: str = "") -> None:
        self.checks.append({"ok": None if ok is None else bool(ok), "text": text, "why": why})

    def table(self, title: str, head: list[str] | None, rows: list[list], digits=0) -> None:
        """``digits``: survey numbers, written plain with so many places."""
        self.tables.append({"title": title, "head": head, "rows": rows, "digits": digits})

    # -- the page -- #

    def outline(self) -> dict:
        art = [{**a, "group": a["layer"], "width": max(a.get("width", 0.2) * 4.5, 0.7),
                "text": a.get("text", "")} for a in self.art]
        out = {"box": [round(v, self.digits - 1) for v in self.box], "art": art,
               "checks": self.checks, "tables": self.tables, "notes": self.notes, **self.more}
        if self.solids:
            out["view"] = building.view(self.solids, self.storeys)
            out["view"]["colors"] |= self.materials
        return out

    # -- PDF -- #

    def to_pdf(self, title: str = "", date: str = "") -> bytes:
        pages: list[Page] = []
        for sheet in (self, *self.pages):
            sheet._sheet(pages, title or sheet.name, date)
        for t in (t for t in self.tables if t.get("wide")):
            _long(pages, t, title or self.name, date)
        return write(pages, title or self.name)

    def _sheet(self, pages: list[Page], title: str, date: str) -> None:
        page = _frame(title, self.name, date,
                      "" if self.graph else f"Scale 1:{self.scale} on {self.paper}", self.paper)
        pages.append(page)
        x0, y0, x1, y1 = self.box
        k = 1000 / self.scale
        W, H = PAPERS[self.paper]
        wide, high = W - SIDE - 24, H - 34
        ox, oy = 14 + (wide - (x1 - x0) * k) / 2, 20 + (high - (y1 - y0) * k) / 2

        def at(p):
            return ox + (p[0] - x0) * k, oy + (p[1] - y0) * k

        page.clip(8.2, 14.2, W - SIDE - 16.4 + 4, H - 22.4)
        for a in self.art:
            color = rgb(a["color"])
            if a["kind"] == "area":
                pale = tuple(1 - (1 - c) * a["alpha"] for c in color)
                _fill(page, [[at(p) for p in r] for r in a["points"]], pale)
                if a["edge"]:
                    for r in a["points"]:
                        page.path([at(p) for p in r], closed=True, width=a["width"],
                                  color=rgb(a["edge"]))
            elif a["kind"] == "line":
                page.path([at(p) for p in a["points"]], closed=a["closed"], width=a["width"],
                          color=color, dash=(2.2, 1.4) if a["dash"] else None)
            else:
                size, (x, y) = a["size"] * k, at(a["at"])
                turn = math.radians(a["turn"])
                if a["align"] != "center":
                    half = text_width(a["text"], size) / 2 * (1 if a["align"] == "left" else -1)
                    x, y = x + half * math.cos(turn), y + half * math.sin(turn)
                page.text((x, y), a["text"], size, turn=a["turn"], align="center", color=color)
        page.unclip()
        if not self.graph:
            _bar(page, self.scale)
        self._panel(pages, page, title, date)

    def _panel(self, pages, page, title, date) -> None:
        W, H = PAPERS[self.paper]
        left, y = W - SIDE - 4, H - 16
        page.path([(left - 4, 14), (left - 4, H - 8)], width=0.25)
        wide, low = SIDE - 8, 17 + 15 * len(self.signs)
        for n, who in enumerate(self.signs):
            foot = 14 + 15 * (len(self.signs) - 1 - n)
            page.path([(left - 4, foot + 15), (W - 8, foot + 15)], width=0.25)
            page.text((left, foot + 11.5), who, 1.9)

        def room(need):
            nonlocal page, y, left, low
            if y - need < low:
                if left < W - SIDE - 5 and left + 2 * (wide + 8) < W:
                    left, y = left + wide + 8, H - 16
                else:
                    page = _frame(title, self.name, date, "", self.paper)
                    pages.append(page)
                    left, y, low = 14, H - 16, 17

        for c in self.checks:
            rows = wrap(c["text"], 2.1, wide - 7)
            room(4 * len(rows) + 1)
            mark, color = {True: ("OK", "#1c7c3c"), False: ("NO", "#b3261e")}.get(
                c["ok"], ("?", "#9a6200"))
            page.text((left, y), mark, 2.1, color=rgb(color))
            for row in rows:
                page.text((left + 7, y), row, 2.1)
                y -= 3.7
            y -= 0.6
        y -= 3
        for t in [t for t in self.tables if not t.get("wide") and not t.get("drawn")]:
            sizes = _columns(t, wide)
            room(16)
            page.text((left, y), t["title"], 2.6)
            y -= 5
            for n, row in enumerate([*([t["head"]] if t["head"] else []), *t["rows"]]):
                cells = [wrap(_cell(v, t), 1.9, w - 2) for v, w in zip(row, sizes)]
                tall = 3.3 * max(map(len, cells)) + 1.4
                room(tall)
                head = bool(t["head"]) and n == 0
                x = left
                if head:
                    page.path([(left, y + 2.6), (left + wide, y + 2.6),
                               (left + wide, y + 2.6 - tall), (left, y + 2.6 - tall)],
                              closed=True, width=0.05, color=(0.9, 0.92, 0.95),
                              fill=(0.9, 0.92, 0.95))
                for v, rows, w in zip(row, cells, sizes):
                    for i, text in enumerate(rows):
                        right = isinstance(v, (int, float))
                        page.text((x + (w - 1 - text_width(text, 1.9) if right else 1),
                                   y - 3.3 * i), text, 1.9)
                    x += w
                y -= tall
                page.path([(left, y + 2.6), (left + wide, y + 2.6)], width=0.08,
                          color=(0.7, 0.72, 0.76))
            y -= 5
        for text in self.notes:
            rows = wrap(text, 1.8, wide)
            room(3.3 * len(rows) + 1)
            for row in rows:
                page.text((left, y), row, 1.8, color=(0.35, 0.38, 0.42))
                y -= 3.2
            y -= 1

    # -- CAD -- #

    def to_dxf(self) -> bytes:
        doc = ezdxf.new("R2010", units=6)
        doc.linetypes.add("P2C-DASH", [1.0, 0.6, -0.4])
        doc.styles.add("P2C", font="arial.ttf")
        right, low, high = 0.0, self.box[1], self.box[3]
        for n, sheet in enumerate((self, *self.pages)):
            shift = (right - sheet.box[0], 0.0) if n else (0.0, 0.0)
            if sheet.box[1] > self.box[3] or sheet.box[3] < self.box[1]:
                # The first sheet lies at its real place on the earth. The others go beside it,
                # or the drawing would open thousands of kilometres high.
                shift = shift[0], self.box[1] - sheet.box[1]
            sheet._cad(doc, shift)
            # The names stand on the frames of the paper, which CAD does not have.
            if self.pages and sheet.name:
                doc.modelspace().add_text(
                    sheet.name, height=5 * sheet.scale / 1000,
                    dxfattribs={"layer": "SHEET-NAME", "style": "P2C"}).set_placement(
                        (sheet.box[0] + shift[0], sheet.box[3] + shift[1] + 6 * sheet.scale / 1000))
            low, high = min(low, sheet.box[1] + shift[1]), max(high, sheet.box[3] + shift[1])
            end = max(right, sheet.box[2] + shift[0])
            right = end + 0.1 * (sheet.box[2] - sheet.box[0]) + 5
        left = self.box[0]
        doc.set_modelspace_vport(1.05 * max(high - low, (end - left) / 1.6),
                                 ((left + end) / 2, (low + high) / 2))
        stream = io.StringIO()
        doc.write(stream)
        return doc.encode(stream.getvalue())

    def _cad(self, doc, shift) -> None:
        space, mm = doc.modelspace(), self.scale / 1000
        style = f"P2C-{self.scale}"
        if style not in doc.dimstyles:
            size, h = doc.dimstyles.new(style), 2.2 * mm
            size.dxf.dimtxt, size.dxf.dimasz, size.dxf.dimtsz = h, 0.7 * h, 0.45 * h
            size.dxf.dimexo, size.dxf.dimexe, size.dxf.dimgap = 0.6 * h, 0.5 * h, 0.4 * h
            size.dxf.dimtad, size.dxf.dimtih, size.dxf.dimtoh, size.dxf.dimtix = 1, 0, 0, 1
            size.dxf.dimscale, size.dxf.dimdec, size.dxf.dimzin = 1, 2, 0
            size.dxf.dimclrd = size.dxf.dimclre = size.dxf.dimclrt = 0

        def at(p):
            return p[0] + shift[0], p[1] + shift[1]

        for a in self.art:
            if a["layer"] not in doc.layers:
                doc.layers.add(a["layer"], color=self.colors.get(a["layer"], 7))
            here = {"layer": a["layer"]}
            if a["kind"] == "area":
                hatch = space.add_hatch(color=256, dxfattribs=here)
                hatch.rgb = tuple(round(255 * (1 - (1 - v) * a["alpha"])) for v in rgb(a["color"]))
                for ring in a["points"]:
                    hatch.paths.add_polyline_path([at(p) for p in ring], is_closed=True)
                    if a["edge"]:
                        space.add_lwpolyline([at(p) for p in ring], close=True, dxfattribs=here)
            elif "dim" in a:
                p, q, off = a["dim"]
                own = "" if a["own"] == f"{math.dist(p, q):.2f}" else a["own"]
                space.add_aligned_dim(p1=at(p), p2=at(q), distance=off, text=own or "<>",
                                      dimstyle=style, dxfattribs=here).render()
            elif a.get("of") == "dim":
                continue
            elif a["kind"] == "line":
                if a["dash"]:
                    here |= {"linetype": "P2C-DASH", "ltscale": 4 * mm}
                space.add_lwpolyline([at(p) for p in a["points"]], close=a["closed"],
                                     dxfattribs=here)
            else:
                space.add_text(a["text"], height=a["size"], rotation=a["turn"],
                               dxfattribs={**here, "style": "P2C"}
                               ).set_placement(at(a["at"]), align=_ALIGN[a["align"]])

    # -- the rest -- #

    def to_xlsx(self, title: str = "") -> bytes:
        book = Workbook()
        first = True
        checks = [{"title": "Checks", "head": ["Result", "Check", "Rule"], "rows": [
            [{True: "OK", False: "NO"}.get(c["ok"], "Check"), c["text"], c["why"]]
            for c in self.checks]}] if self.checks else []
        for t in [*self.tables, *(t for p in self.pages for t in p.tables), *checks]:
            page = book.active if first else book.create_sheet()
            first = False
            name = "".join(c for c in t["title"] if c not in "[]:*?/\\")[:28] or "Table"
            page.title = name if name not in book.sheetnames else f"{name} {len(book.sheetnames)}"
            page["A1"] = boq._safe(f"{title}: {t['title']}" if title else t["title"])
            page["A1"].font = Font(bold=True, size=14)
            row = 3
            if t["head"]:
                boq._row(page, row, t["head"], True)
                row += 1
            for values in t["rows"]:
                boq._row(page, row, [boq._safe(v) if isinstance(v, str) else v for v in values])
                for cell in page[row]:
                    if isinstance(cell.value, float):
                        cell.number_format = "0." + "0" * t["digits"] if t.get("digits") \
                            else "#,##0.00"
                    elif isinstance(cell.value, int) and t.get("formulas"):
                        cell.number_format = "#,##0"
                for i, how in t.get("formulas", {}).items():
                    page.cell(row, i + 1).value = how.format(r=row)
                if t.get("sums") and values is t["rows"][-1]:
                    for i in t["sums"]:
                        c = get_column_letter(i + 1)
                        page.cell(row, i + 1).value = f"=SUM({c}4:{c}{row - 1})"
                row += 1
            for n, text in enumerate(self.notes):
                page.cell(row + 1 + n, 1, boq._safe(text)).font = Font(italic=True, size=9)
            count = max(len(r) for r in [t["head"] or [], *t["rows"], [""]])
            boq._widths(page, [max(10, min(60, 3 + max(
                [len(str(r[i])) for r in [t["head"] or [], *t["rows"]] if i < len(r)] or [0])))
                for i in range(count)])
            boq._print(page)
        stream = io.BytesIO()
        book.save(stream)
        return stream.getvalue()

    def to_dae(self) -> bytes:
        return cad._write_dae(self.solids, {**cad._MATERIALS, **self.materials}).encode()

    def file(self, kind: str, title: str = "", date: str = "") -> bytes:
        from .. import dwg

        if kind == "pdf":
            return self.to_pdf(title, date)
        if kind == "xlsx":
            return self.to_xlsx(title)
        if kind == "dae":
            return self.to_dae()
        return dwg.from_dxf(self.to_dxf()) if kind == "dwg" else self.to_dxf()


def _cell(v, t: dict) -> str:
    if t.get("digits") and isinstance(v, float):
        return f"{v:.{t['digits']}f}"
    return (number(v) if isinstance(v, float) else number(v, 0) if isinstance(v, int) else
            "" if v is None else str(v))


def _columns(t: dict, wide: float) -> list[float]:
    rows = [*([t["head"]] if t["head"] else []), *t["rows"]]
    need = [max(min(text_width(_cell(r[i], t), 1.9), 60) for r in rows if i < len(r)) + 3
            for i in range(max(map(len, rows), default=1))]
    fixed = [i for i in range(len(need)) if any(isinstance(r[i], (int, float)) for r in t["rows"]
                                                if i < len(r))]
    solid, words = sum(need[i] for i in fixed), sum(need) - sum(need[i] for i in fixed)
    if sum(need) > wide and words and wide - solid >= 0.3 * wide:
        return [n if i in fixed else n * (wide - solid) / words for i, n in enumerate(need)]
    return [n * wide / sum(need) for n in need]  # a number does not break, words do


def _long(pages: list[Page], t: dict, title: str, date: str) -> None:
    """A table with many columns on pages of its own."""
    wide, y, page = W - 28, 0.0, None
    sizes = _columns({**t, "head": None}, wide)
    head = [wrap(v, 1.9, w - 2) for v, w in zip(t["head"], sizes)]
    for row in t["rows"]:
        cells = [wrap(_cell(v, t), 1.9, w - 2) for v, w in zip(row, sizes)]
        tall = 3.3 * max(map(len, cells)) + 1.4
        lines = [(cells, tall, row)]
        if page is None or y - tall < 17:
            page, y = _frame(title, t["title"], date, ""), H - 18
            pages.append(page)
            lines.insert(0, (head, 3.3 * max(map(len, head)) + 1.4, None))
        for texts, high, values in lines:
            x = 14.0
            for n, (rows, w) in enumerate(zip(texts, sizes)):
                right = isinstance(row[n], (int, float))
                for i, text in enumerate(rows):
                    page.text((x + (w - 1 - text_width(text, 1.9) if right else 1), y - 3.3 * i),
                              text, 1.9, color=(0, 0, 0) if values else (0.25, 0.3, 0.36))
                x += w
            y -= high
            page.path([(14, y + 2.6), (14 + wide, y + 2.6)], width=0.08 if values else 0.25,
                      color=(0.7, 0.72, 0.76) if values else (0, 0, 0))


def wrap(text: str, size: float, wide: float) -> list[str]:
    out = [""]
    for word in str(text).split():
        longer = f"{out[-1]} {word}".strip()
        if out[-1] and text_width(longer, size) > wide:
            out.append(word)
        else:
            out[-1] = longer
    return out


def _fill(page: Page, rings, color) -> None:
    """A shape with holes, filled."""
    steps = []
    for ring in rings:
        steps += [f"{x:.3f} {y:.3f} {'l' if n else 'm'}" for n, (x, y) in enumerate(ring)] + ["h"]
    page._out.append("{:.3f} {:.3f} {:.3f} rg ".format(*color) + " ".join(steps) + " f*")


def _bar(page: Page, scale: int) -> None:
    step = next(s for s in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000)
                if s * 1000 / scale >= 12 or s == 5000)
    x, y, w = 14, 17.5, step * 1000 / scale
    for n in range(4):
        page.path([(x + n * w, y), (x + (n + 1) * w, y), (x + (n + 1) * w, y + 1.2),
                   (x + n * w, y + 1.2)], closed=True, width=0.13,
                  fill=(0, 0, 0) if n % 2 == 0 else (1, 1, 1))
        page.text((x + n * w, y + 2.6), str(n * step), 1.7, align="left")
    page.text((x + 4 * w + 1, y + 2.6), f"{4 * step} m", 1.7)


def _frame(title: str, name: str, date: str, scale: str, paper: str = "A3") -> Page:
    W, H = PAPERS[paper]
    page = Page(W, H)
    page.path([(8, 14), (W - 8, 14), (W - 8, H - 8), (8, H - 8)], closed=True, width=0.35)
    page.text((12, 7), title or name, 3.2)
    note = "   ".join(t for t in (name if title and title != name else "", scale, date,
                                  "Automatic draft: check before use") if t)
    page.text((W - 12 - text_width(note, 2), 7), note, 2)
    return page
