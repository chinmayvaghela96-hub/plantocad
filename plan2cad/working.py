"""Working drawings: scaled sheets with the plan, four elevations and two sections.

Widths and positions come from the plan. Heights are not on a floor plan, so the user gives the
wall and plinth height, and doors and windows get the standard heights of the schedule. Every
sheet says so.
"""

import io
import math
from dataclasses import dataclass, field

import shapely
from ezdxf.enums import TextEntityAlignment
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box

from . import boq, convert, marking, pdf_writer
from .model import DIMS, DOOR, PATTERN, TEXT, WALL, WINDOW, DrawingError, Item

PAPERS = {"A3": (420, 297), "A2": (594, 420), "A1": (841, 594)}
SCALES = (20, 25, 50, 75, 100, 125, 150, 200, 500, 1000)
SLAB = 0.125  # roof slab, metres
FLOOR = 0.1  # floor slab drawn on top of the plinth filling
MARGIN, STRIP = 10, 24  # sheet border and height of the title block, mm

# Layer -> colour in CAD, colour on paper, pen in mm.
PENS = {
    WALL: (7, (0, 0, 0), 0.4), DOOR: (30, (0.55, 0.25, 0), 0.2),
    WINDOW: (4, (0, 0.35, 0.55), 0.2), TEXT: (3, (0.1, 0.1, 0.1), 0.18),
    DIMS: (1, (0.45, 0.1, 0.15), 0.13), PATTERN: (8, (0.65, 0.65, 0.65), 0.1),
    "A-OTHER": (9, (0.4, 0.4, 0.4), 0.13),
    marking.L_DIMS: (1, (0.5, 0, 0.08), 0.13), marking.L_TAGS: (30, (0.6, 0.25, 0), 0.15),
    marking.L_ROOMS: (3, (0.05, 0.35, 0.15), 0.15), marking.L_TABLE: (7, (0, 0, 0), 0.18),
    "A-SECT-CUTS": (7, (0, 0, 0), 0.5), "A-SECT-BYND": (8, (0.35, 0.35, 0.35), 0.13),
    "A-SECT-MARK": (6, (0.45, 0, 0.45), 0.35), "A-ELEV": (7, (0, 0, 0), 0.25),
    "A-ELEV-GRND": (7, (0, 0, 0), 0.6), "A-LEVL": (1, (0.5, 0, 0.08), 0.13),
    "A-SHEET": (7, (0, 0, 0), 0.35),
}
CUT, BEYOND, MARKS, FACE, GROUND, LEVELS, SHEET = (
    "A-SECT-CUTS", "A-SECT-BYND", "A-SECT-MARK", "A-ELEV", "A-ELEV-GRND", "A-LEVL", "A-SHEET")


@dataclass
class View:
    """Strokes in millimetres of the real building."""

    title: str
    strokes: list = field(default_factory=list)

    def line(self, layer, *pts, closed=False, fill=None, dash=False):
        self.strokes.append(("path", layer, [tuple(p) for p in pts], closed, fill, dash))

    def rect(self, layer, x0, y0, x1, y1, fill=None):
        self.line(layer, (x0, y0), (x1, y0), (x1, y1), (x0, y1), closed=True, fill=fill)

    def text(self, layer, at, text, h, turn=0.0, align="center"):
        self.strokes.append(("text", layer, tuple(at), text, h, turn, align))

    def bounds(self):
        xs, ys = [], []
        for s in self.strokes:
            if s[0] == "path":
                xs += [p[0] for p in s[2]]
                ys += [p[1] for p in s[2]]
            else:
                _, _, (x, y), text, h, turn, align = s
                w = pdf_writer.text_width(text, h)
                u0, v0 = (-w / 2, -h / 2) if align == "center" else (0, 0)
                c, d = math.cos(math.radians(turn)), math.sin(math.radians(turn))
                for u, v in ((u0, v0), (u0 + w, v0), (u0 + w, v0 + h), (u0, v0 + h)):
                    xs.append(x + u * c - v * d)
                    ys.append(y + u * d + v * c)
        return min(xs), min(ys), max(xs), max(ys)


@dataclass
class Building:
    """The plan turned so that its walls run along x and y, in metres."""

    filled: object
    openings: list  # (footprint, kind, sill, head) in metres, heights above the floor
    names: list  # (Point, room name)
    wall: float
    plinth: float
    units: str

    def seen_from(self, side: int) -> "Building":
        """Turned so the viewer stands below. 0 bottom, 1 right, 2 top, 3 left of the plan."""
        m = [(1, 0, 0, 1), (0, 1, -1, 0), (-1, 0, 0, -1), (0, -1, 1, 0)][side]

        def turn(shape):
            return affinity.affine_transform(shape, (*m, 0, 0))

        return Building(turn(self.filled), [(turn(o[0]), *o[1:]) for o in self.openings],
                        [(turn(p), t) for p, t in self.names], self.wall, self.plinth, self.units)


SIDES = ("BOTTOM SIDE", "RIGHT SIDE", "TOP SIDE", "LEFT SIDE")


# --------------------------------------------------------------------------- #
# Elevations and sections
# --------------------------------------------------------------------------- #


def _facade(b: Building) -> list[tuple[float, float, float, float]]:
    """What is seen from below: pieces (x0, x1, distance at x0, distance at x1)."""
    corners = {round(p[0], 4) for part in marking.cad._polygons(b.filled, 0)
               for p in part.exterior.coords}
    xs = []
    for x in sorted(corners):
        if not xs or x - xs[-1] > 0.004:
            xs.append(x)
    out = []
    for a, c in zip(xs, xs[1:]):
        e = min(0.002, (c - a) / 4)
        one, two = marking._profile(b.filled, a + e), marking._profile(b.filled, c - e)
        if one is None or two is None:
            continue
        if out and abs(out[-1][1] - a) < 1e-6 and max(
                abs(out[-1][3] - one), abs(out[-1][2] - out[-1][3]), abs(one - two)) < 0.02:
            out[-1] = (out[-1][0], c, out[-1][2], two)
        else:
            out.append((a, c, one, two))
    return out


def _across(shape) -> bool:
    x0, y0, x1, y1 = shape.bounds
    return x1 - x0 > y1 - y0


def _opening(view: View, layer_of, kind, x0, x1, sill, head) -> None:
    """A door or window seen from the front, in metres."""
    x0, x1, sill, head = (v * 1000 for v in (x0, x1, sill, head))
    frame = min(60.0, (x1 - x0) / 8)
    layer = layer_of(kind)
    view.rect(layer, x0, sill, x1, head, fill=(1, 1, 1))
    if kind == "door":
        view.line(layer, (x0 + frame, sill), (x0 + frame, head - frame),
                  (x1 - frame, head - frame), (x1 - frame, sill))
        if x1 - x0 > 1150:
            view.line(layer, ((x0 + x1) / 2, sill), ((x0 + x1) / 2, head - frame))
    else:
        view.rect(layer, x0 + frame, sill + frame, x1 - frame, head - frame)
        parts = max(1, int((x1 - x0) / 600 + 0.45))
        for n in range(1, parts):
            x = x0 + (x1 - x0) * n / parts
            view.line(layer, (x, sill + frame), (x, head - frame))


def _levels(view: View, b: Building, x: float, marks: list[tuple[float, str]], h: float) -> None:
    """Level marks in a column at ``x``, all in millimetres above the floor."""
    last = -math.inf
    for level, name in sorted(marks):
        y = max(level, last + 1.5 * h)
        last = y
        sign = "+" if level > 0 else "-" if level < 0 else "±"
        size = marking.format_length(abs(level), b.units)
        view.line(LEVELS, (x, level), (x + 2 * h, level), (x + 3 * h, y), (x + 4 * h, y))
        view.text(LEVELS, (x + 4.6 * h, y - h / 2), f"{sign}{size}  {name}", h, align="left")


def _usual_levels(b: Building, openings) -> list[tuple[float, str]]:
    marks = [(0.0, "FLOOR"), (b.wall * 1000, "CEILING"), ((b.wall + SLAB) * 1000, "ROOF")]
    if b.plinth:
        marks.append((-b.plinth * 1000, "GROUND"))
    if openings:
        heads = [min(o[3], b.wall) for o in openings]
        head = max(set(heads), key=heads.count)
        marks.append((head * 1000, "LINTEL"))
        sills = [o[2] for o in openings if o[2]]
        if sills:
            marks.append((max(set(sills), key=sills.count) * 1000, "SILL"))
    return marks


def elevation(b: Building, side: int, h: float, levels: bool = True) -> View:
    b = b.seen_from(side)
    view = View(f"ELEVATION {side + 1}: {SIDES[side]} OF PLAN")
    pieces = _facade(b)
    if not pieces:
        return view
    top, low = (b.wall + SLAB) * 1000, -b.plinth * 1000
    seen = []
    for n, (x0, x1, near, far) in enumerate(pieces):
        a, c = x0 * 1000, x1 * 1000
        view.line(FACE, (a, top), (c, top))
        view.line(FACE, (a, b.wall * 1000), (c, b.wall * 1000))
        if b.plinth:
            view.line(FACE, (a, 0), (c, 0))
        before = pieces[n - 1] if n else None
        if not before or before[1] < x0 - 1e-6 or abs(before[3] - near) > 0.02 or (
                abs(before[2] - before[3]) > 0.02 or abs(near - far) > 0.02):
            view.line(FACE, (a, low), (a, top))
        after = pieces[n + 1] if n + 1 < len(pieces) else None
        if not after or after[0] > x1 + 1e-6:
            view.line(FACE, (c, low), (c, top))
    for shape, kind, sill, head in b.openings:
        x0, y0, x1, _ = shape.bounds
        middle = (x0 + x1) / 2
        front = next((p for p in pieces if p[0] <= middle <= p[1]), None)
        if not front or not _across(shape):
            continue
        t = (middle - front[0]) / max(front[1] - front[0], 1e-9)
        if y0 > front[2] + (front[3] - front[2]) * t + 0.06:
            continue  # behind another wall
        _opening(view, lambda k: DOOR if k == "door" else WINDOW, kind, x0, x1, sill,
                 min(head, b.wall))
        seen.append((shape, kind, sill, head))
    left, right = pieces[0][0] * 1000, pieces[-1][1] * 1000
    if not levels:
        return view
    view.line(GROUND, (left - 800, low), (right + 800, low))
    _levels(view, b, right + 1000, _usual_levels(b, seen), h)
    return view


def _intervals(shape) -> list[tuple[float, float]]:
    parts = [p.bounds for p in getattr(shape, "geoms", [shape]) if not p.is_empty]
    return sorted((p[0], p[2]) for p in parts if p[2] - p[0] > 0.01)


def best_cut(b: Building) -> float:
    """Where a section line shows most: through doors and windows, not along a wall."""
    x0, y0, x1, y1 = b.filled.bounds
    crossed = [o for o in b.openings if not _across(o[0])]
    best = (-math.inf, (y0 + y1) / 2)
    steps = max(20, int((y1 - y0) / 0.05))
    for n in range(1, steps):
        y = y0 + (y1 - y0) * n / steps
        cut = LineString([(x0 - 1, y), (x1 + 1, y)])
        walls = _intervals(b.filled.intersection(cut))
        if not walls:
            continue
        thick = max(c - a for a, c in walls)
        hits = sum(1.0 if o[1] == "door" else 1.4 for o in crossed
                   if o[0].bounds[1] + 0.1 < y < o[0].bounds[3] - 0.1)
        score = (hits + 0.8 * len(walls) - 6 * max(0, thick - 0.7)
                 - 0.8 * abs(y - (y0 + y1) / 2) / (y1 - y0))
        best = max(best, (score, y))
    return best[1]


def section(b: Building, side: int, name: str, h: float, y: float | None = None,
            levels: bool = True) -> tuple[View, float]:
    b = b.seen_from(side)
    y = best_cut(b) if y is None else y
    view = View(f"SECTION {name}-{name}")
    x0, _, x1, _ = b.filled.bounds
    cut = LineString([(x0 - 1, y), (x1 + 1, y)])
    walls = _intervals(b.filled.intersection(cut))
    if not walls:
        return view, y
    wall, low = b.wall * 1000, -b.plinth * 1000
    grey, dark = (0.86, 0.86, 0.86), (0.45, 0.45, 0.45)
    shell = shapely.union_all([Polygon(p.exterior)
                               for p in marking.cad._polygons(b.filled, 0)])
    # What stands behind the cut and is not hidden by another wall.
    shown = []
    for shape, kind, sill, head in b.openings:
        a, near, c, _ = shape.bounds
        if near < y + 0.05 or not _across(shape):
            continue
        middle = (a + c) / 2
        sight = LineString([(middle, y), (middle, near - 0.02)])
        if not b.filled.intersects(sight) and shell.contains(Point(middle, y)):
            _opening(view, lambda k: BEYOND, kind, a, c, sill, min(head, b.wall))
            shown.append((shape, kind, sill, head))
    # Floors and roof run from wall to wall.
    for a, c in _intervals(shell.intersection(cut)):
        a, c = a * 1000, c * 1000
        view.rect(CUT, a, wall, c, wall + SLAB * 1000, fill=dark)
        if b.plinth:
            view.rect(CUT, a, -FLOOR * 1000, c, 0, fill=dark)
    crossed = [o for o in b.openings if o[0].intersects(cut) and not _across(o[0])]
    for a, c in walls:
        mine = [o for o in crossed if min(c, o[0].bounds[2]) - max(a, o[0].bounds[0]) > 0.02]
        a, c = a * 1000, c * 1000
        if b.plinth:
            view.rect(CUT, a, low, c, -FLOOR * 1000, fill=grey)
        if not mine:
            view.rect(CUT, a, 0, c, wall, fill=grey)
            continue
        _, kind, sill, head = mine[0]
        shown.append(mine[0])
        sill, head = sill * 1000, min(head * 1000, wall)
        if sill:
            view.rect(CUT, a, 0, c, sill, fill=grey)
        if head < wall:
            view.rect(CUT, a, head, c, min(head + 150, wall), fill=dark)
            if head + 150 < wall:
                view.rect(CUT, a, head + 150, c, wall, fill=grey)
        middle = (a + c) / 2
        layer = DOOR if kind == "door" else WINDOW
        view.rect(layer, middle - 20, sill, middle + 20, head)
    heads = [o[3] * 1000 for o in shown if o[3] * 1000 < wall - 2 * h]
    above = (max(heads, default=0) + wall) / 2 if heads else wall / 2
    for (_, a), (c, _) in zip(walls, walls[1:]):
        for point, text in b.names:
            path = LineString([(point.x, point.y), (point.x, y)])
            if a < point.x < c and (path.length < 0.01 or not b.filled.intersects(path)):
                place = ((a + c) * 500, above)
                if pdf_writer.text_width(text, h) < (c - a) * 1000 * 0.95:
                    view.text(TEXT, place, text, h)
                break
    left, right = walls[0][0] * 1000, walls[-1][1] * 1000
    if not levels:
        return view, y
    view.line(GROUND, (left - 800, low), (left, low))
    view.line(GROUND, (right, low), (right + 800, low))
    _levels(view, b, right + 1000, _usual_levels(b, shown), h)
    return view, y


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #


def plan_view(items: list[Item], marks: dict, at, k: float) -> View:
    """The plan with its marking, for paper."""
    view = View("FLOOR PLAN")
    for item in items:
        layer = item.layer if item.layer in PENS else "A-OTHER"
        if item.kind == "text":
            if not item.outline and item.text.strip():
                view.text(layer, at(item.text_center()), item.text, item.h * k, item.rot)
        else:
            view.line(layer, *map(at, item.outline_points()), closed=item.closed,
                      dash=item.dashed)
    h = marks["h"] * k
    for d in marks["dims"]:
        _dim(view, d, at, h)
    for tag in marks["tags"]:
        if not tag["own"]:
            x, y = at(tag["at"])
            ring = [(x + 1.25 * h * math.cos(a / 12 * math.pi),
                     y + 1.25 * h * math.sin(a / 12 * math.pi)) for a in range(24)]
            view.line(marking.L_TAGS, *ring, closed=True)
            view.text(marking.L_TAGS, (x, y), tag["text"], 0.8 * h)
    for room in marks["rooms"]:
        view.text(marking.L_ROOMS, at(room["at"]), room["text"], 0.9 * h)
    return view


def _dim(view: View, d: dict, at, h: float) -> None:
    layer = marking.L_DIMS
    a, b, base = at(d["a"]), at(d["b"]), at(d["line"])
    turn = math.radians(d["angle"])
    u = (math.cos(turn), math.sin(turn))
    if (b[0] - a[0]) * u[0] + (b[1] - a[1]) * u[1] < 0:
        a, b = b, a
    ends = []
    for p in (a, b):
        t = (p[0] - base[0]) * u[0] + (p[1] - base[1]) * u[1]
        q = (base[0] + t * u[0], base[1] + t * u[1])
        far = math.dist(p, q)
        if far > 1.2 * h:
            e = ((q[0] - p[0]) / far, (q[1] - p[1]) / far)
            view.line(layer, (p[0] + 0.8 * h * e[0], p[1] + 0.8 * h * e[1]),
                      (q[0] + 0.8 * h * e[0], q[1] + 0.8 * h * e[1]))
        tick = [0.45 * h * v for v in (u[0] - u[1], u[1] + u[0])]
        view.line(layer, (q[0] - tick[0], q[1] - tick[1]), (q[0] + tick[0], q[1] + tick[1]))
        ends.append(q)
    view.line(layer, *ends)
    angle = d["angle"]
    if d.get("at"):
        place = at(d["at"])
    else:
        place = ((ends[0][0] + ends[1][0]) / 2 - u[1] * 0.95 * h,
                 (ends[0][1] + ends[1][1]) / 2 + u[0] * 0.95 * h)
    view.text(layer, place, d["text"], h, angle)


def _cut_mark(view: View, a, b, look, name: str, h: float) -> None:
    """Section line on the plan: heavy ends, arrows that look ``look``, letters."""
    size = math.dist(a, b)
    u = ((b[0] - a[0]) / size, (b[1] - a[1]) / size)
    for p, way in ((a, 1), (b, -1)):
        view.line(MARKS, p, (p[0] + way * u[0] * 2.4 * h, p[1] + way * u[1] * 2.4 * h))
        tip = (p[0] + look[0] * 2.4 * h, p[1] + look[1] * 2.4 * h)
        view.line(MARKS, (p[0] - u[0] * h, p[1] - u[1] * h), tip,
                  (p[0] + u[0] * h, p[1] + u[1] * h), closed=True, fill=PENS[MARKS][1])
        view.text(MARKS, (p[0] - look[0] * 1.6 * h, p[1] - look[1] * 1.6 * h), name, 1.4 * h)


# --------------------------------------------------------------------------- #
# Sheets
# --------------------------------------------------------------------------- #


@dataclass
class Place:
    view: View
    window: tuple  # x, y, width, height on the sheet, mm
    scale: int


@dataclass
class Sheet:
    number: str
    title: str
    size: tuple
    places: list
    extra: View  # strokes in sheet millimetres


def _scale_for(views: list[View], w: float, h: float) -> int:
    for scale in SCALES:
        if all(b[2] - b[0] <= w * scale and b[3] - b[1] <= h * scale
               for b in (v.bounds() for v in views)):
            return scale
    raise DrawingError("The plan is too large for this sheet. Pick a larger sheet.")


def _title(sheet: View, size, number, count, title, scale, info: dict, note: str) -> None:
    w, h = size
    m = MARGIN
    sheet.rect(SHEET, m, m, w - m, h - m)
    sheet.line(SHEET, (m, m + STRIP), (w - m, m + STRIP))
    cells = [("PROJECT", info["project"], 0.30), ("DRAWING", title, 0.25),
             ("SCALE", scale, 0.10), ("DATE", info["date"], 0.11), ("DRAWN BY", info["by"], 0.13),
             ("SHEET", f"{number} of {count}", 0.11)]
    x, wide = m, w - 2 * m
    for name, value, share in cells:
        if x > m:
            sheet.line(SHEET, (x, m + 7), (x, m + STRIP))
        sheet.text(SHEET, (x + 2, m + STRIP - 4), name, 1.8, align="left")
        high = min(3.5, 3.5 * (share * wide - 4) / max(pdf_writer.text_width(value, 3.5), 1))
        sheet.text(SHEET, (x + 2, m + 10.5), value, high, align="left")
        x += share * wide
    sheet.line(SHEET, (m, m + 7), (w - m, m + 7))
    small = min(1.9, 1.9 * (wide - 4) / pdf_writer.text_width(note, 1.9))
    sheet.text(SHEET, (m + 2, m + 2.6), note, small, align="left")


def _table(sheet: View, marks: dict, x: float, top: float, wide: float) -> None:
    rows = marking.table_rows(marks)
    widths = [max(len(r[i]) for r in rows) + 1.5 for i in range(6)]
    h = min(2.2, wide / (sum(widths) * 0.78))
    widths = [w * wide / sum(widths) for w in widths]
    tall = 2.3 * h
    layer = marking.L_TABLE
    sheet.text(layer, (x, top - 3), "DOOR AND WINDOW SCHEDULE", 2.5, align="left")
    top -= 6
    for n in range(len(rows) + 1):
        sheet.line(layer, (x, top - n * tall), (x + wide, top - n * tall))
    edge = x
    for i, width in enumerate([*widths, 0]):
        sheet.line(layer, (edge, top), (edge, top - len(rows) * tall))
        if i < 6:
            for n, row in enumerate(rows):
                sheet.text(layer, (edge + width / 2, top - (n + 0.5) * tall), row[i], h)
        edge += width


# What a floor plan cannot tell, in the words of Form 6A of the Gujarat building rules (CGDCR 2017).
BY_HAND = ("Net plot area", "Common plot", "Built-up area of all floors",
           "Ground coverage, permissible / proposed", "Permissible FSI, base",
           "Permissible FSI, chargeable", "FSI utilised", "Road side margin, required / provided",
           "Other margins, required / provided", "Parking area, required / proposed",
           "Number of floors / building height")


def _areas(sheet: View, marks: dict, built: float, x: float, top: float,
           tall: float) -> None:
    """Room by room, then carpet and built-up area, and lines to fill in by hand."""
    def size(area):
        return f"{area:.2f}", f"{area / 0.09290304:.1f}"

    rows = [("ROOM", "SQ M", "SQ FT")]
    rows += [(r["name"] or f"Room {n}", *size(r["area"])) for n, r in enumerate(marks["rooms"], 1)]
    carpet = sum(r["area"] for r in marks["rooms"])
    total = [("TOTAL", "SQ M", "SQ FT"), ("Carpet area (clear floor of the rooms)", *size(carpet)),
             ("Area under walls", *size(max(0.0, built - carpet))),
             ("Built-up area of this floor", *size(built)),
             *((name, "", "") for name in BY_HAND)]
    step, widths = 6.5, (92, 26, 26)
    fits = max(4, int((tall - 12) // step))

    def table(title, lines, left):
        sheet.text(SHEET, (left, top - 3), title, 3, align="left")
        y = top - 7
        for n in range(len(lines) + 1):
            sheet.line(SHEET, (left, y - n * step), (left + sum(widths), y - n * step))
        edge = left
        for i, wide in enumerate((*widths, 0)):
            sheet.line(SHEET, (edge, y), (edge, y - len(lines) * step))
            for n, line in enumerate(lines if i < 3 else []):
                text = line[i]
                high = min(2.3, 2.3 * (wide - 4) / max(pdf_writer.text_width(text, 2.3), 1))
                sheet.text(SHEET, (edge + 2, y - (n + 0.66) * step), text, high, align="left")
            edge += wide

    table("AREA STATEMENT", total, x)
    # Rooms that do not fit are counted in the totals; they are listed in the quantities file.
    if len(rows) > fits:
        rows = [*rows[:fits - 1], (f"and {len(rows) - fits + 1} more rooms", "", "")]
    table("ROOMS", rows, x + sum(widths) + 14)


def _around(plan: list[float], items: list[Item], reach: float, near: float):
    """The plan with its notes and sizes, up to halfway to any other plan on the sheet.

    A wall closer than `near` belongs to the plan itself.
    """
    room = [reach] * 4  # left, below, right, above
    for item in items:
        if item.layer != WALL or item.kind == "text":
            continue
        xs, ys = zip(*item.outline_points())
        away = [plan[0] - max(xs), plan[1] - max(ys), min(xs) - plan[2], min(ys) - plan[3]]
        side = away.index(max(away))
        if away[side] > near:
            room[side] = min(room[side], away[side] / 2)
    return box(plan[0] - room[0], plan[1] - room[1], plan[2] + room[2], plan[3] + room[3])


def make(items: list[Item], mm_per_unit: float, plan_box=None, *, units="mm", paper="A3",
         wall_height_m=3.0, plinth_m=0.45, project="", by="", date="") -> dict:
    """All sheets, and what the CAD file needs besides."""
    if not isinstance(wall_height_m, (int, float)) or not 0 < wall_height_m < math.inf:
        raise DrawingError("Enter a positive, finite wall height in metres.")
    if not 0 <= plinth_m <= 3:
        raise DrawingError("The plinth height must be between 0 and 3 m.")
    plan, origin, _ = convert.layout(items, mm_per_unit, plan_box)
    marks = convert.mark(items, mm_per_unit, plan_box, units)
    if not marks["dims"]:
        raise DrawingError("No walls were found to draw sheets from.")
    k = 1000 / mm_per_unit
    # Only the plan itself goes on the sheet, not the old sheet's border and title block.
    x0, y0, x1, y1 = plan.filled.bounds
    zone = _around([x0 * k + origin[0], y0 * k + origin[1], x1 * k + origin[0],
                    y1 * k + origin[1]], items, 3.5 * k, 1.0 * k)
    left, below, right, above = zone.bounds
    kept = [i for i in items
            if all(left <= x <= right and below <= y <= above for x, y in (
                *i.outline_points(), *([i.text_center()] if i.kind == "text" else [])))]
    # The new sizes stand round the walls: old notes and titles there would run into them.
    walls = box(x0 * k + origin[0], y0 * k + origin[1], x1 * k + origin[0], y1 * k + origin[1])
    ends = [p for d in marks["dims"] for p in (d["a"], d["b"], d["line"])]
    strip = box(min(p[0] for p in ends), min(p[1] for p in ends),
                max(p[0] for p in ends), max(p[1] for p in ends)).buffer(2 * marks["h"])

    def replaced(item) -> bool:
        if item.kind == "text":
            place = Point(item.text_center())
        elif item.layer == DIMS:
            place = LineString(item.outline_points()).centroid
        else:
            return False
        return strip.contains(place) and not walls.contains(place)

    kept = [i for i in kept if not replaced(i)]
    corner = convert.corner_of(kept)

    def at(p):
        return (p[0] - corner[0]) * mm_per_unit, (p[1] - corner[1]) * mm_per_unit

    angle = marks["angle"]
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def level(shape):
        return affinity.rotate(shape, -angle, origin=(0, 0))

    def on_plan(x, y):  # turned metres -> millimetres of the CAD file
        return at(((x * cos - y * sin) * k + origin[0], (x * sin + y * cos) * k + origin[1]))

    heights = {r["tag"]: (r["sill"] / 1000, (r["sill"] + r["height"]) / 1000)
               for r in marks["schedule"]}
    openings = [
        (level(plan.openings[t["opening"]].footprint), plan.openings[t["opening"]].kind,
         *heights[t["text"]])
        for t in marks["tags"] if t["text"] in heights
    ]
    names = []
    for i in kept:
        if i.kind == "text" and i.layer == TEXT and marking._ROOM_WORDS.search(i.text) \
                and len(i.text) <= 30:
            c = i.text_center()
            p = ((c[0] - origin[0]) / k, (c[1] - origin[1]) / k)
            names.append((Point(p[0] * cos + p[1] * sin, -p[0] * sin + p[1] * cos),
                          i.text.strip()))
    building = Building(level(plan.filled), openings, names, wall_height_m, plinth_m, units)

    h = marks["h"] * mm_per_unit
    size = PAPERS[paper]
    inner_w, inner_h = size[0] - 2 * MARGIN - 8, size[1] - 2 * MARGIN - STRIP - 8
    # The plan, with the lines the sections are cut along.
    view = plan_view(kept, marks | {"schedule": []}, at, mm_per_unit)
    cuts = []
    bx0, by0, bx1, by1 = building.filled.bounds
    out = 3.9 * h / 1000
    marks_only = View("")
    for name, side in (("A", 0), ("B", 1)):
        cut, y = section(building, side, name, h)
        cuts.append(cut)
        if side == 0:
            a, b, look = on_plan(bx0 - out, y), on_plan(bx1 + out, y), (-sin, cos)
        else:
            a, b, look = on_plan(-y, by0 - out), on_plan(-y, by1 + out), (-cos, -sin)
        _cut_mark(marks_only, a, b, look, name, h)
    view.strokes += marks_only.strokes
    table_w = 88 if marks["schedule"] else 0
    note = ("Widths come from the plan. Confirm the chosen wall and plinth heights and the "
            "assumed slab and opening sizes before building. Ask a structural engineer to "
            "check the structure and foundations.")
    info = {"project": project or "-", "by": by or "-", "date": date or "-"}
    sheets = []
    m, bottom = MARGIN + 4, MARGIN + STRIP + 4

    def add(title, places, extra=None):
        extra = extra or View("")
        scales = {p.scale for p in places}
        text = f"1:{scales.pop()}" if len(scales) == 1 else "As shown" if scales else "-"
        for p in places:
            x, y, w, _ = p.window
            extra.text(SHEET, (x + w / 2, y + 2.5), f"{p.view.title}   1:{p.scale}", 2.8)
        sheets.append((title, text, Sheet(f"A-{len(sheets) + 1:02d}", title, size, places, extra)))

    extra = View("")
    room_w = inner_w - table_w
    if table_w:
        _table(extra, marks, m + room_w + 4, size[1] - m, table_w - 4)
    scale = _scale_for([view], room_w, inner_h - 8)
    add("FLOOR PLAN", [Place(view, (m, bottom, room_w, inner_h), scale)], extra)
    faces = [elevation(building, side, h) for side in range(4)]
    w, tall = inner_w / 2, inner_h / 2
    scale = _scale_for(faces, w - 6, tall - 10)
    add("ELEVATIONS", [
        Place(v, (m + (n % 2) * w, bottom + (1 - n // 2) * tall, w, tall), scale)
        for n, v in enumerate(faces)])
    scale = _scale_for(cuts, inner_w, tall - 10)
    add("SECTIONS", [Place(v, (m, bottom + (1 - n) * tall, inner_w, tall), scale)
                     for n, v in enumerate(cuts)])
    if marks["rooms"]:
        extra = View("")
        _areas(extra, marks, boq.built_up(plan), m + 4, size[1] - m - 4, inner_h - 8)
        add("AREA STATEMENT", [], extra)
    for title, text, sheet in sheets:
        _title(sheet.extra, size, sheet.number, len(sheets), title, text, info, note)
    return {"sheets": [s for _, _, s in sheets], "items": kept, "marks": marks,
            "cut_marks": marks_only, "project": project}


def to_pdf(made: dict) -> bytes:
    pages = []
    for sheet in made["sheets"]:
        page = pdf_writer.Page(*sheet.size)
        for place in sheet.places:
            x0, y0, x1, y1 = place.view.bounds()
            x, y, w, h = place.window
            ox = x + w / 2 - (x0 + x1) / 2 / place.scale
            oy = y + 4 + h / 2 - (y0 + y1) / 2 / place.scale
            page.clip(x, y, w, h)
            _paint(page, place.view, 1 / place.scale, ox, oy)
            page.unclip()
        _paint(page, sheet.extra, 1, 0, 0)
        pages.append(page)
    return pdf_writer.write(pages, made["project"] or "Working drawings")


def _paint(page, view: View, k: float, ox: float, oy: float) -> None:
    for s in view.strokes:
        _, color, pen = PENS[s[1]]
        if s[0] == "path":
            _, _, pts, closed, fill, dash = s
            page.path([(x * k + ox, y * k + oy) for x, y in pts], closed=closed, width=pen,
                      color=color, fill=fill, dash=(3, 1.5) if dash else None)
        else:
            _, _, (x, y), text, h, turn, align = s
            page.text((x * k + ox, y * k + oy), text, h * k, turn=turn, align=align, color=color)


def to_dxf(made: dict, mm_per_unit: float) -> bytes:
    """Everything at real size in model space, and one ready layout per sheet."""
    doc = convert.dxf_document(made["items"], mm_per_unit, marks=made["marks"] | {"schedule": []})
    for name, (color, _, _) in PENS.items():
        if name not in doc.layers:
            doc.layers.add(name, color=color)
    space = doc.modelspace()
    _draw(space, made["cut_marks"], 0, 0)
    first = made["sheets"][0].places[0].view
    x0, y0, x1, y1 = first.bounds()
    next_x, homes = x1 + 5000, {id(first): (0.0, 0.0)}
    for sheet in made["sheets"][1:]:
        level = y0
        widest = next_x
        for place in sheet.places:
            b = place.view.bounds()
            home = (next_x - b[0], level - b[1])
            homes[id(place.view)] = home
            _draw(space, place.view, *home)
            level += b[3] - b[1] + 3000
            widest = max(widest, next_x + b[2] - b[0])
        next_x = widest + 5000
    for sheet in made["sheets"]:
        page = doc.layouts.new(f"{sheet.number} {sheet.title}")
        page.page_setup(size=sheet.size, margins=(0, 0, 0, 0), units="mm")
        for place in sheet.places:
            b = place.view.bounds()
            x, y, w, h = place.window
            hx, hy = homes[id(place.view)]
            port = page.add_viewport(
                center=(x + w / 2, y + 4 + h / 2), size=(w, h - 8),
                view_center_point=((b[0] + b[2]) / 2 + hx, (b[1] + b[3]) / 2 + hy),
                view_height=(h - 8) * place.scale, dxfattribs={"layer": "A-SHEET-VIEW"})
            port.dxf.status = max(2, port.dxf.status)
        _draw(page, sheet.extra, 0, 0)
    if "A-SHEET-VIEW" not in doc.layers:  # window edges are not printed
        doc.layers.add("A-SHEET-VIEW", color=8).dxf.plot = 0
    doc.layouts.delete("Layout1")
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _draw(space, view: View, ox: float, oy: float) -> None:
    for s in view.strokes:
        style = {"layer": s[1]}
        if s[0] == "path":
            _, _, pts, closed, fill, dash = s
            pts = [(x + ox, y + oy) for x, y in pts]
            if fill and fill != (1, 1, 1):
                gray = round(255 * sum(fill) / 3)
                hatch = space.add_hatch(dxfattribs=style)
                hatch.set_solid_fill(rgb=(gray, gray, gray))
                hatch.paths.add_polyline_path(pts, is_closed=True)
            if dash:
                style |= {"linetype": "DASHDOT", "ltscale": 20}
            space.add_lwpolyline(pts, close=closed, dxfattribs=style)
        else:
            _, _, (x, y), text, h, turn, align = s
            where = TextEntityAlignment.MIDDLE_CENTER if align == "center" else (
                TextEntityAlignment.LEFT)
            space.add_text(text, height=h, rotation=turn, dxfattribs=style).set_placement(
                (x + ox, y + oy), align=where)
