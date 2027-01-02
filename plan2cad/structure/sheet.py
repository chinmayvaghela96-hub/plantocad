"""The drawings of a concrete frame: beams and columns, footings, and the steel in them."""

import math
from itertools import groupby

import numpy as np
import shapely
from shapely.geometry import Point, box

from .. import cad_export as cad
from ..site.drawing import INK, SOFT, Drawing
from . import concrete as rc
from .design import COVER, DRIFT, MORE_SOIL, SIDE_COVER, Design, tied

WEIGHT = 7850e-9  # kg for a cu mm of steel
LAPS = 1.10  # laps, hooks and waste on top of the drawn length
BEAM, COLUMN, FOOT, WALL = "#c4842f", "#a8382f", "#7d8f6a", "#dfe4e3"
_COLORS = {"COLUMNS": 1, "BEAMS": 30, "FOOTINGS": 3, "PLAN": 8, "SLABS": 5, "WORDS": 7,
           "STEEL": 1, "LINKS": 4}
SHOWN = 24  # cross sections on the sheet of the steel


def _close(box_: tuple, name: str) -> Drawing:
    """A sheet of details, at the largest usual scale that fits."""
    need = Drawing(box_, graph=True).scale
    return Drawing(box_, name, colors=_COLORS, scale=next(
        (v for v in (10, 20, 25, 40, 50, 75, 100) if v >= need), need))


def _floors(ns: list, last: int) -> str:
    """Floor numbers in words: 0 is the plinth."""
    if ns == [0]:
        return "Plinth"
    if ns == [last]:
        return "Roof"
    return f"Floor {ns[0]}" if len(ns) == 1 else f"Floors {ns[0]} to {ns[-1]}"


def _mm(size) -> str:
    return " x ".join(f"{round(1000 * v)}" for v in size)


def _steps(items: list) -> list:
    """Neighbours that are alike: (their numbers, the thing)."""
    return [([n for n, _ in g], k) for k, g in groupby(list(enumerate(items)), key=lambda x: x[1])]


class _Marks:
    """Members that are built alike share a mark."""

    def __init__(self, d: Design):
        self.d, self.last = d, len(d.beams) - 1
        keys = []
        for c in range(len(d.layout.columns)):
            keys.append(tuple((d.columns[n][c], str(s.cage), s.cage.along, s.link, s.legs, s.close,
                               s.wide, round(s.zone, -1)) for n, s in enumerate(
                                   row[c] for row in d.column_steel)))
        load = {}
        for c, k in enumerate(keys):
            load[k] = max(load.get(k, 0), d.column_steel[0][c].load)
        order = sorted(load, key=load.get)
        self.column_types = order
        self.column = [f"C{order.index(k) + 1}" for k in keys]
        keys = []
        for r, run in enumerate(d.runs):
            keys.append(tuple((d.beams[n][run[0]], *map(str, (*s.top, *s.bottom)), s.link, s.legs,
                               s.close, s.wide) for n, s in enumerate(
                                   row[r] for row in d.beam_steel)))
        order = list(dict.fromkeys(keys))
        self.beam_types = order
        self.beam = [f"B{order.index(k) + 1}" for k in keys]
        feet = [(f.side, round(f.deep, 2), f.steel) for f in d.footings]
        order = sorted(set(feet), key=lambda f: (f[0], f[1]))
        self.foot_types = order
        self.foot = [f"F{order.index(k) + 1}" for k in feet]


def _long(d: Design, r: int) -> float:
    return sum(math.dist(*(d.layout.joints[j] for j in d.layout.beams[k])) for k in d.runs[r])


def _ends(d: Design, r: int):
    run = d.runs[r]
    return (d.layout.joints[d.layout.beams[run[0]][0]],
            d.layout.joints[d.layout.beams[run[-1]][1]])


def _strip(a, b, wide: float):
    return shapely.LineString([a, b]).buffer(wide / 2, cap_style="square")


def _column(d: Design, n: int, c: int):
    x, y = d.columns[n][c]
    px, py = d.layout.joints[d.layout.columns[c]]
    return box(px - x / 2, py - y / 2, px + x / 2, py + y / 2)


def amounts(d: Design) -> dict:
    """Concrete in cu m, steel in kg and shuttering in sq m of the whole frame, by kind."""
    w, last = d.wish, len(d.beams) - 1
    out = {k: [0.0, 0.0, 0.0] for k in ("Footings", "Columns", "Beams", "Slabs")}

    def add(kind, concrete, steel, boards):
        for i, v in enumerate((concrete, steel * WEIGHT * LAPS, boards)):
            out[kind][i] += v

    thick = d.slab[0].thick
    for f in d.footings:
        if math.isfinite(f.side):
            dia, gap = f.steel
            deep = f.deep + 0.06
            add("Footings", f.side**2 * deep,
                2 * (f.side * 1000 / gap + 1) * rc.area(dia) * f.side * 1000, 4 * f.side * deep)
    for n in range(last + 1):
        high = w.high if n > 1 else w.high if n else w.deep
        for c, s in enumerate(d.column_steel[n]):
            x, y = d.columns[n][c]
            count = 2 * s.zone / s.close + max(0.0, high * 1000 - 2 * s.zone) / s.wide
            ring = s.legs[0] * (y * 1000 - 80) + s.legs[1] * (x * 1000 - 80)
            add("Columns", x * y * high, s.cage.area * high * 1000 + count * ring * rc.area(s.link),
                2 * (x + y) * high)
        for r, s in enumerate(d.beam_steel[n]):
            wide, deep = d.beams[n][d.runs[r][0]]
            long = _long(d, r)
            rib = deep - (thick if n else 0)
            bars = sum(0.3 * (b[0].area + b[2].area) + 0.4 * b[1].area for b in (s.top, s.bottom))
            zone = min(2 * (deep * 1000 - 50), long * 500)
            count = 2 * zone / s.close + max(0.0, long * 1000 - 2 * zone) / s.wide
            ring = 2 * (wide * 1000 - 50) + s.legs * (deep * 1000 - 50)
            add("Beams", wide * rib * long,
                bars * long * 1000 + count * ring * rc.area(s.link), (wide + 2 * rib) * long)
        if n:
            for p, s in zip(d.layout.panels, d.slab):
                a, b = p.sides
                steel = 0.0
                for i, (dia, gap) in enumerate(s.steel):
                    # Bars above run a quarter of the span in from either side.
                    steel += rc.area(dia) * a * b * 1e6 / gap * (1.0 if i in (0, 2) else 0.5)
                add("Slabs", a * b * s.thick, steel, a * b)
    return out


def _plan(d: Drawing, plan, tone=WALL) -> None:
    if plan is not None:
        d.area(plan.walls, "PLAN", tone)


def _first(d: Design, m: _Marks, plan) -> Drawing:
    lo, hi = d.layout.joints.min(0), d.layout.joints.max(0)
    pad = max(1.2, 0.08 * float((hi - lo).max()))
    s = Drawing((lo[0] - pad, lo[1] - pad, hi[0] + pad / 2, hi[1] + pad / 2), "Beams and columns",
                colors=_COLORS)
    _plan(s, plan)
    n = min(1, m.last)
    for r in range(len(d.runs)):
        a, b = _ends(d, r)
        size = d.beams[n][d.runs[r][0]]
        link = d.runs[r][0] in d.links
        s.area(_strip(a, b, size[0]), "BEAMS", "#f0d9b8" if not link else "#f2efe9", BEAM, 0.18,
               alpha=0.85)
    for r in range(len(d.runs)):
        a, b = _ends(d, r)
        size = d.beams[n][d.runs[r][0]]
        way = (b - a) / np.hypot(*(b - a))
        side = np.array([-way[1], way[0]])
        words = f"{m.beam[r]}  {_mm(size)}"
        fits = s.mm(0.62 * 1.8 * len(words)) < np.hypot(*(b - a)) - s.mm(13)
        s.text((a + b) / 2 + side * (size[0] / 2 + s.mm(1.5)),
               words if fits else m.beam[r], "WORDS", 1.8,
               math.degrees(math.atan2(way[1], way[0])), "#8a5a1c", halo=True)
    for c in range(len(d.layout.columns)):
        shape = _column(d, n, c)
        s.area(shape, "COLUMNS", COLUMN)
        x0, y0, x1, y1 = shape.bounds
        s.text((x1 + s.mm(0.8), y1 + s.mm(1.5)), m.column[c], "WORDS", 2.3, align="left", bold=True,
               color=COLUMN, halo=True)
    for p, slab in zip(d.layout.panels, d.slab):
        a, b = p.sides
        room = box(p.x0, p.y0, p.x1, p.y1).buffer(-0.25, join_style="mitre")
        if room.is_empty:
            continue
        dia, gap = slab.steel[0]
        s.label(room, [(f"{1000 * slab.thick:.0f} mm slab", 1.9, False),
                       (f"{dia} mm @ {gap}", 1.9, False)], "SLABS", "#4a6d8c", 0.8)
    for axis in (0, 1):
        at = sorted({round(float(d.layout.joints[j][axis]), 2) for j in d.layout.columns})
        kept = [v for i, v in enumerate(at) if not i or v - at[i - 1] > 0.15]
        off = pad * 0.6
        for v, q in zip(kept, kept[1:]):
            if axis == 0:
                s.dim((v, lo[1]), (q, lo[1]), -off)
            else:
                s.dim((lo[0], v), (lo[0], q), off)
    s.solids, s.storeys = _model(d)
    s.materials = {"column": (0.68, 0.30, 0.26, 1.0), "beam": (0.80, 0.60, 0.36, 1.0),
                   "slab": (0.80, 0.82, 0.84, 0.55), "footing": (0.52, 0.58, 0.46, 1.0)}
    return s


def _model(d: Design):
    out, names = [], ["Below the ground"]
    level = 0.0
    for n in range(len(d.beams)):
        high = d.wish.deep if n == 0 else d.wish.high
        group = names[0] if n == 0 else f"Floor {n}" if n < len(d.beams) - 1 else "Roof"
        if n:
            names.append(group)
            level += high
        for c in range(len(d.layout.columns)):
            out.append(cad._Solid(f"Column {c + 1}", "column", _column(d, n, c), level - high,
                                  level, group))
        for r in range(len(d.runs)):
            wide, deep = d.beams[n][d.runs[r][0]]
            a, b = _ends(d, r)
            out.append(cad._Solid(f"Beam {r + 1}", "beam", _strip(a, b, wide), level - deep,
                                  level, group))
        if n:
            for i, (p, s) in enumerate(zip(d.layout.panels, d.slab)):
                out.append(cad._Solid(f"Slab {i + 1}", "slab", box(p.x0, p.y0, p.x1, p.y1),
                                      level - s.thick, level + 0.002, group))
    for c, f in enumerate(d.footings):
        if math.isfinite(f.side):
            x, y = d.layout.joints[d.layout.columns[c]]
            h = f.side / 2
            out.append(cad._Solid(f"Footing {c + 1}", "footing", box(x - h, y - h, x + h, y + h),
                                  -d.wish.deep - f.deep - 0.06, -d.wish.deep, names[0]))
    return out, names


def _feet(d: Design):
    """Footings as shapes, the pairs that lie over each other and those that fit nowhere."""
    shapes = []
    for c, f in enumerate(d.footings):
        x, y = d.layout.joints[d.layout.columns[c]]
        h = f.side / 2 if math.isfinite(f.side) else 0
        shapes.append(box(x - h, y - h, x + h, y + h) if h else Point(x, y).buffer(0.01))
    tree = shapely.STRtree(shapes)
    over = [(c, int(k)) for c, s in enumerate(shapes) for k in tree.query(s)
            if k > c and s.intersection(shapes[k]).area > 0.01]
    return shapes, over, [c for c, f in enumerate(d.footings) if not math.isfinite(f.side)]


def _second(d: Design, m: _Marks, plan) -> Drawing:
    shapes, over, _ = _feet(d)
    x0, y0, x1, y1 = shapely.union_all(shapes).bounds
    pad = max(1.0, 0.06 * max(x1 - x0, y1 - y0))
    s = Drawing((x0 - pad, y0 - pad, x1 + pad, y1 + pad), "Footings", colors=_COLORS)
    _plan(s, plan, "#eceeed")
    for r in range(len(d.runs)):
        a, b = _ends(d, r)
        s.area(_strip(a, b, d.beams[0][d.runs[r][0]][0]), "BEAMS", "#f7efe2", "#d9c3a0", 0.13)
    bad = {c for pair in over for c in pair}
    for c, shape in enumerate(shapes):
        f = d.footings[c]
        if math.isfinite(f.side):
            s.area(shape, "FOOTINGS", "#d5dfc9" if c not in bad else "#eccbc4", FOOT if c not in bad
                   else COLUMN, 0.25, alpha=0.7)
    for c in range(len(shapes)):
        s.area(_column(d, 0, c), "COLUMNS", COLUMN)
        f = d.footings[c]
        x, y = d.layout.joints[d.layout.columns[c]]
        words = f"{m.foot[c]}  {f.side:.2f} m" if math.isfinite(f.side) else "No footing fits"
        low = y - (f.side / 2 if math.isfinite(f.side) else 0.5) + s.mm(1.8)
        s.text((x, low), words, "WORDS", 1.9, color="#3c4a2c", halo=True)
    rows = []
    for k, (side, deep, (dia, gap)) in enumerate(m.foot_types):
        own = [c for c, f in enumerate(m.foot) if f == f"F{k + 1}"]
        if math.isfinite(side):
            rows.append([f"F{k + 1}", len(own), f"{side:.2f} x {side:.2f}",
                         round(1000 * (deep + 0.06)), f"{dia} mm @ {gap} both ways",
                         round(max(d.footings[c].load for c in own))])
    s.table("Footings", ["Mark", "Number", "Size, m", "Depth, mm", "Steel", "Load, kN"], rows)
    return s


def _section(s: Drawing, x: float, y: float, size, bars: list, links: list, name: str, say: list):
    """A cross section with its lower left corner at x, y. All in m."""
    wide, deep = size
    s.area(box(x, y, x + wide, y + deep), "COLUMNS", "#f1f1ee", INK, 0.3)
    for a, b in links:
        s.line([(x + a[0], y + a[1]), (x + b[0], y + b[1])], "LINKS", "#3f7f93", 0.3)
    for bx, by, dia in bars:
        s.area(Point(x + bx, y + by).buffer(dia / 2000, 6), "STEEL", COLUMN)
    s.text((x + wide / 2, y + deep + s.mm(2.2)), name, "WORDS", 2.6, bold=True)
    for i, t in enumerate(say):
        s.text((x + wide / 2, y - s.mm(2.6 + 3.1 * i)), t, "WORDS", 1.9, color=SOFT)


def _cage(size, steel) -> tuple:
    b, h = size
    nx, ny = steel.cage.along
    edge = SIDE_COVER / 1000 + steel.link / 1000 + steel.cage.dia / 2000
    xs, ys = np.linspace(edge, b - edge, nx), np.linspace(edge, h - edge, ny)
    bars = [(x, y, steel.cage.dia) for i, x in enumerate(xs) for j, y in enumerate(ys)
            if i in (0, nx - 1) or j in (0, ny - 1)]
    o = SIDE_COVER / 1000 + steel.link / 2000
    ring = [(o, o), (b - o, o), (b - o, h - o), (o, h - o)]
    links = list(zip(ring, ring[1:] + ring[:1]))

    for axis, (count, legs) in enumerate(zip(steel.cage.along, steel.legs)):
        for v in tied(1000 * size[axis], count, legs, steel.link, steel.cage.dia)[1:-1]:
            v /= 1000
            links.append(((v, o), (v, h - o)) if axis == 0 else ((o, v), (b - o, v)))
    return bars, links


def _third(d: Design, m: _Marks) -> Drawing:
    """Cross sections of the columns."""
    cells = []
    for k in range(len(m.column_types)):
        c = m.column.index(f"C{k + 1}")
        for ns, _ in _steps([(d.columns[n][c], str(d.column_steel[n][c].cage), d.column_steel[n][
                c].close, d.column_steel[n][c].wide) for n in range(m.last + 1)]):
            cells.append((f"C{k + 1}", ns, d.columns[ns[0]][c], d.column_steel[ns[0]][c]))
    shown = cells[:SHOWN]
    biggest = max(max(size) for _, _, size, _ in shown)
    cw, ch = max(1.1, biggest + 0.45), biggest + 0.55
    across = next(n for n in range(3, 99) if n * cw / (math.ceil(len(shown) / n) * ch) > 1.1)
    rows = math.ceil(len(shown) / across)
    s = _close((-0.1, -0.1, across * cw + 0.1, rows * ch + 0.1), "Column steel")
    for i, (name, ns, size, steel) in enumerate(shown):
        x = (i % across) * cw + (cw - size[0]) / 2
        y = (rows - 1 - i // across) * ch + 0.32 + (biggest - size[1]) / 2
        bars, links = _cage(size, steel)
        _section(s, x, y, size, bars, links, name, [
            f"{_mm(size)}, {steel.cage.count} bars of {steel.cage.dia}",
            f"links {steel.link} mm @ {steel.close} / {steel.wide}",
            _storeys(ns)])
    if len(cells) > SHOWN:
        s.notes.append(f"The first {SHOWN} of {len(cells)} sections are drawn. The table has all.")
    s.notes += ["The links stand close, the first number, near each floor: see End zone in the "
                f"table of the columns. Cover {SIDE_COVER:g} mm. Lap the bars only in the "
                "middle half of a storey, not more than half of them at one place."]
    return s


def _fourth(d: Design, m: _Marks) -> Drawing:
    """The longest beam from the side."""
    r = max((r for r in range(len(d.runs)) if d.runs[r][0] not in d.links),
            key=lambda r: _long(d, r))
    s = _close((0, -2.2, _long(d, r) + 1.2, -0.3), "Beam steel")
    _side_view(s, d, m, r, _long(d, r))
    s.notes += ["The other beams are built the same way: the table of the beams gives their steel. "
                f"Cover {COVER:g} mm. The further bars above end at 0.3 of the span. Anchor the "
                "bars in the last column by their full length with a bend."]
    return s


def _storeys(ns: list) -> str:
    """The storeys whose columns are meant, counted like the floor above them."""
    def name(n):
        return "the footing" if n == 0 else "the ground" if n == 1 else f"floor {n - 1}"
    return f"from {name(ns[0])} up to {'the plinth' if ns[-1] == 0 else f'floor {ns[-1]}'}"


def _side_view(s: Drawing, d: Design, m: _Marks, r: int, long: float) -> None:
    n = min(1, m.last)
    wide, deep = d.beams[n][d.runs[r][0]]
    steel = d.beam_steel[n][r]
    x0, y0, y1 = 0.6, -1.25 - deep / 2, -1.25 + deep / 2
    halves = []
    run = d.runs[r]
    a, b = _ends(d, r)
    axis = int(abs((b - a)[1]) > abs((b - a)[0]))
    for j in (d.layout.beams[run[0]][0], d.layout.beams[run[-1]][1]):
        at = d.layout.columns.index(j) if j in d.layout.columns else None
        halves.append(d.columns[n][at][axis] / 2 if at is not None else 0.115)
    s.area(box(x0 - halves[0], y0, x0 + long + halves[1], y1), "BEAMS", "#f1f1ee", INK, 0.3)
    for at, half in ((x0, halves[0]), (x0 + long, halves[1])):
        for side in (-1, 1):
            s.line([(at + side * half, y) for y in (y0 - 0.25, y1 + 0.2)], "COLUMNS", INK, 0.3)
    c = COVER / 1000 + 0.012
    for y, out in ((y1 - c, steel.top), (y0 + c, steel.bottom)):
        s.line([(x0 - halves[0] + 0.04, y), (x0 + long + halves[1] - 0.04, y)], "STEEL", COLUMN,
               0.5)
        flip = -1 if y > (y0 + y1) / 2 else 1
        for lo, hi, i in ((x0 - halves[0] + 0.04, x0 + 0.3 * long, 0),
                          (x0 + 0.7 * long, x0 + long + halves[1] - 0.04, 2)):
            if out[i].count > out[1].count:
                s.line([(lo, y + flip * 0.03), (hi, y + flip * 0.03)], "STEEL", COLUMN, 0.5)
        over = y1 + s.mm(2.0) if flip < 0 else y0 - s.mm(2.2)
        for i, at in enumerate((x0 + halves[0] + 0.02, x0 + long / 2,
                                x0 + long - halves[1] - 0.02)):
            s.text((at, over), f"{out[i].count} bars of {out[i].dia}", "WORDS", 2.0,
                   align=("left", "center", "right")[i])
    zone = min(2 * (deep - 0.05), long / 2 - max(halves))
    lo, hi = x0 + halves[0] + 0.05, x0 + long - halves[1] - 0.05
    at = lo
    while at < hi + 1e-6:
        s.line([(at, y0 + 0.025), (at, y1 - 0.025)], "LINKS", "#3f7f93", 0.18)
        at += (steel.close if at < lo + zone or at > hi - zone else steel.wide) / 1000
    s.text((x0 + long / 2, y1 + s.mm(6.4)), f"{m.beam[r]}, {_mm((wide, deep))}, links "
           f"{steel.link} mm with {steel.legs} legs @ {steel.close}, then @ {steel.wide}", "WORDS",
           2.6, bold=True)
    s.dim((lo - 0.05, y0), (lo - 0.05 + zone, y0), -0.30, f"@ {steel.close}")
    s.dim((hi + 0.05 - zone, y0), (hi + 0.05, y0), -0.30, f"@ {steel.close}")


def _schedules(s: Drawing, d: Design, m: _Marks) -> None:
    rows = []
    for k in range(len(m.column_types)):
        own = [c for c, name in enumerate(m.column) if name == f"C{k + 1}"]
        c = own[0]
        for ns, _ in _steps([(d.columns[n][c], str(d.column_steel[n][c].cage), d.column_steel[n][
                c].close, d.column_steel[n][c].wide) for n in range(m.last + 1)]):
            x = d.column_steel[ns[0]][c]
            rows.append([f"C{k + 1}", len(own), _storeys(ns), _mm(d.columns[ns[0]][c]),
                         f"{x.cage.count} x {x.cage.dia}", f"{x.link} @ {x.close}",
                         f"{x.link} @ {x.wide}", round(x.zone),
                         round(100 * max(d.column_steel[n][q].used for n in ns for q in own))])
    s.table("Columns", ["Mark", "Number", "Storey", "Size, mm", "Bars", "Links at the ends",
                        "Links between", "End zone, mm", "Used, %"], rows)
    s.tables[-1]["wide"] = True
    rows = []
    for k, kind in enumerate(m.beam_types):
        own = [r for r, name in enumerate(m.beam) if name == f"B{k + 1}"]
        for ns, x in _steps(list(kind)):
            size, *bars, link, legs, close, wide = x
            bars = [b.replace("-", " x ") for b in bars]
            rows.append([f"B{k + 1}", len(own), _floors(ns, m.last), _mm(size), *bars,
                         f"{link} @ {close}", f"{link} @ {wide}", legs])
    s.table("Beams", ["Mark", "Number", "Where", "Size, mm",
                      "Top, start", "Top, middle", "Top, end",
                      "Below, start", "Below, middle", "Below, end", "Links at the ends",
                      "Links between", "Legs"], rows)
    s.tables[-1]["wide"] = True
    rows = []
    for (thick, steel), own in groupby(sorted((x.thick, x.steel) for x in d.slab)):
        short, short_up, far, far_up = (f"{a} @ {b}" for a, b in steel)
        rows.append([len(list(own)), round(1000 * thick), short, short_up, far, far_up])
    s.table("Slabs", ["Number", "Thick, mm", "Short way, below", "Short way, above",
                      "Long way, below", "Long way, above"], rows)
    s.tables[-1]["wide"] = True


def _judge(s: Drawing, d: Design, m: _Marks, plan) -> None:
    w, q = d.wish, d.quake
    worst = float(d.drift.max())
    s.check(True, f"{len(d.layout.columns)} columns carry {w.floors} floors",
            f"A building of {d.dead + d.live:,.0f} kN, {q.static.max():,.0f} kN push in an "
            f"earthquake of zone {w.zone}")
    s.check(worst <= DRIFT, f"A storey moves {1000 * worst * w.high:.1f} mm sideways",
            f"{1000 * DRIFT * w.high:.0f} mm is allowed (IS 1893-1, 7.11.1)")
    for t in d.left:
        s.check(None, t.split(". ")[0].rstrip("."), ". ".join(t.split(". ")[1:]))
    shapes, over, none = _feet(d)
    if none:
        s.check(False, f"{len(none)} column{'' if len(none) == 1 else 's'}: no single footing is "
                "large enough", "The building needs a raft or piles. They are not designed here")
    if over:
        names = sorted({f"{m.foot[a]} and {m.foot[b]}" for a, b in over})
        s.check(False, f"{len(over)} footing{'s lie' if len(over) > 1 else ' lies'} over the next",
                "Join them or use a raft: " + ", ".join(names[:4]))
    if plan is not None:
        free = []
        for c in range(len(d.layout.columns)):
            shape = _column(d, min(1, m.last), c)
            if plan.filled.distance(shape.centroid) > 0.15:
                free.append(m.column[c])
        if free:
            s.check(None, f"{len(free)} column{' stands' if len(free) == 1 else 's stand'} free in "
                    "a room", "Move a wall or the column: " + ", ".join(dict.fromkeys(free[:8])))
    if d.layout.loose:
        s.check(None, "No beam lies beside some balconies",
                "Not in this design: " + ", ".join(d.layout.loose[:4]))
    if d.layout.reach > 1.5:
        s.check(None, f"A balcony stands out {d.layout.reach:.1f} m", "Over about 1.5 m it needs "
                "beams of its own")
    if d.layout.others:
        s.check(None, f"{d.layout.others} more building{'' if d.layout.others == 1 else 's'} or "
                "floors on this sheet", "Only one is designed. Choose the next one by its number")
    s.check(None, "A structural engineer must check and sign this",
            "It is a first design. It is not enough for a permit or for building")


def _said(d: Design) -> list:
    w = d.wish
    what = {"hard": "rock or hard soil", "medium": "medium soil", "soft": "soft soil"}[w.soil]
    return [
        f"Concrete M{w.fck:g}, steel Fe {w.fy:g}. Loads by IS 875, earthquake zone {w.zone} on "
        f"{what} by IS 1893-1:2016, importance {w.importance:g}, members by IS 456, ductile frame "
        "by IS 13920:2016.",
        f"{w.floors} floors of {w.high:g} m, footings {w.deep:g} m below the plinth on soil that "
        f"safely takes {w.bearing:g} kN/sq m, {100 * (MORE_SOIL[w.soil] - 1):.0f}% more in an "
        "earthquake. This number must come from a soil test.",
        "Every floor was taken to have the same plan and the same walls, as heavy as solid brick. "
        "Floor 1 is the first slab above the ground. Roof tanks, lifts and their machines are not "
        "in the loads.",
        "Beams lie in the middle of the walls or where a slab would be too wide. A beam may show "
        "under the ceiling. The slab of a stair is counted as a floor with its steps on it.",
        "Wind, sinking of the soil, heat, fire, retaining walls, basements and neighbours' "
        "foundations are not checked. Widths of cracks are kept by the spacing of the bars only.",
        "Steel for the same beam over several floors is the same. Links stand close over twice the "
        "depth of a beam from each column. Laps, hooks and bends follow SP 34 and IS 13920.",
        "First design by computer. Never build from it before a licensed structural engineer has "
        "checked and signed it."]


def draw(d: Design, plan=None) -> list:
    m = _Marks(d)
    first, second, *more = _first(d, m, plan), _second(d, m, plan), _third(d, m), _fourth(d, m)
    _judge(first, d, m, plan)
    used = amounts(d)
    first.table("Concrete and steel", ["Part", "Concrete, cu m", "Steel, kg", "Shuttering, sq m"], [
        [k, round(a, 1), round(b), round(c)] for k, (a, b, c) in used.items()] + [
        ["All", *(f(sum(v[i] for v in used.values())) for i, f in (
            (0, lambda x: round(x, 1)), (1, round), (2, round)))]], digits=1)
    _schedules(first, d, m)
    first.notes += _said(d)
    second.notes += [f"Every column stands in the middle of its footing. The soil safely takes "
                     f"{d.wish.bearing:g} kN/sq m: "
                     "ask for a soil test."]
    facts = {"structure.concrete": round(sum(v[0] for v in used.values()), 1),
             "structure.steel": round(sum(v[1] for v in used.values())),
             "structure.columns": len(d.layout.columns)}
    for s in (first, second, *more):
        s.more |= {"facts": facts}
    return [first, second, *more]


__all__ = ["amounts", "draw"]
