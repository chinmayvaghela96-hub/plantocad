"""The drawings for a building permission in Gujarat, made from a floor plan and a plot.

What has to be shown, at which scale and in which colour comes from CGDCR 2017: Schedule 4a (list
of drawings), Schedule 5 (sizes, colours) and Form 6A (area statement). Everything is in metres.
What a plan cannot tell is left open and listed, never invented.
"""

import math
import re
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
import shapely.ops
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box

from .. import fittings, working
from ..model import DrawingError
from . import analysis, around, comply, details, land, rules
from . import plot as plots
from .drawing import INK, PAPERS, SIDE, SOFT, Drawing, _columns, text_width, wrap
from .rooms import Plan

_SKY = re.compile(r"court|open|garden|lawn|chowk|yard", re.I)
RED, PALE, STREET, LINE, YELLOW = "#c8102e", "#f3b9b3", "#1b8a3a", "#000000", "#d9a400"
COLORS = {"PROPOSED": 1, "PLOT-LINE": 7, "STREET": 3, "BUILDING-LINE": 7, "DRAINAGE": 1,
          "WATER": 7, "A-DOOR": 30, "A-GLAZ": 4, "A-FIXT": 8, "A-STRS": 2, "TEXT": 7,
          "DIMENSIONS": 8, "PARKING": 5, "TREES": 3, "PAVING": 8, "GREEN": 3, "COMMON-PLOT": 3,
          "TABLE": 7, "LEVELS": 8, "RAINWATER": 5, "ROOF": 8}
CAR, BIKE = (2.5, 5.5), (0.9, 2.0)  # CGDCR 21.2
SLAB, PARAPET, CABIN, WAIST = 0.125, 1.15, 2.4, 0.15
SIDES = ("FRONT", "RIGHT SIDE", "REAR", "LEFT SIDE")
LOOKS = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}
FLOORS = ("GROUND", "FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH", "EIGHTH",
          "NINTH", "TENTH")
SIGNS = ["Owner", "Architect or engineer on record, registration number",
         "Structural engineer on record", "For the authority"]


@dataclass
class Wish(comply.Wish):
    stilt: bool = False  # the ground is open for parking, the plans begin above it
    front: float | None = None  # where the building stands, as typed: from the road
    left: float | None = None  # and from the left side
    look: str = "S"  # where the road lies, seen from the plot
    number: str = ""  # of the plot, with the scheme and the village
    owner: str = ""
    by: str = ""


@dataclass
class Storey:
    plan: Plan
    name: str
    base: float  # height of its floor above the ground
    same: int  # which plan file it comes from


@dataclass
class Job:
    wish: Wish
    storeys: list[Storey]
    site: dict
    foot: Polygon  # outline of the building on the plot
    move: tuple[float, float]  # from the plan to the plot
    asks: list[str] = field(default_factory=list)

    @property
    def lot(self) -> Polygon:
        return self.site["lot"]

    @property
    def top(self) -> float:
        return self.storeys[-1].base + self.wish.tall


# --------------------------------------------------------------------------- #
# The floors, one above the other
# --------------------------------------------------------------------------- #


def _moved(plan: Plan, how) -> Plan:
    """The whole plan through one move of its shapes."""
    def points(line):
        return tuple(how(LineString(line)).coords)

    seen = {}
    for o in plan.openings:
        seen[id(o)] = replace(o, shape=how(o.shape), hinge=o.hinge and how(o.hinge),
                              swing=None if o.swing is None else how(o.swing))
    rooms = [replace(r, shape=how(r.shape), openings=[seen.get(id(o), o) for o in r.openings],
                     lines=[how(v) for v in r.lines]) for r in plan.rooms]
    stairs = [fittings.Stair([fittings.Flight([points(v) for v in f.lines], f.known, f.head)
                              for f in s.flights], [how(p) for p in s.landings], s.goes, s.guess,
                             s.written) for s in plan.stairs]
    return replace(plan, rooms=rooms, walls=how(plan.walls), filled=how(plan.filled),
                   openings=[seen[id(o)] for o in plan.openings], stairs=stairs)


def outline(plan: Plan) -> Polygon:
    """The outer edge of a floor. Small gaps between its parts are closed."""
    whole = shapely.union_all([plan.filled, *(r.shape for r in plan.rooms)])
    first = None
    for gap in (0.02, 0.15, 0.4):
        parts = shapely.get_parts(whole.buffer(gap, join_style="mitre").buffer(
            -gap, join_style="mitre"))
        best = max(parts, key=lambda g: g.area)
        first = first or best
        if best.area > 0.95 * sum(g.area for g in parts):
            return Polygon(best.exterior)
    return Polygon(first.exterior)


def _parts(plan: Plan) -> bool:
    """A piece of the plan lies apart from the outline and is not counted."""
    return any(not r.shape.representative_point().within(outline(plan).buffer(0.01))
               for r in plan.rooms)


def _over(below: Plan, plan: Plan) -> tuple[float, float]:
    """How far to move a floor so that it lies on the one below: corners or stairs meet."""
    a, b = outline(below), outline(plan)
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = a.bounds, b.bounds
    ways = [(x, y) for x in (ax0 - bx0, ax1 - bx1, (ax0 + ax1 - bx0 - bx1) / 2)
            for y in (ay0 - by0, ay1 - by1, (ay0 + ay1 - by0 - by1) / 2)]
    for s in below.stairs:
        for t in plan.stairs:
            p, q = s.area.bounds, t.area.bounds
            ways += [(p[0] - q[0], p[1] - q[1]), (p[2] - q[2], p[3] - q[3])]

    def fits(way):
        up = affinity.translate(plan.filled, *way)
        stairs = sum(affinity.translate(t.area, *way).intersection(s.area).area
                     for s in below.stairs for t in plan.stairs)
        return up.intersection(below.filled).area + stairs

    return max(ways, key=fits)


def _stack(plans: list[Plan], wish: Wish) -> tuple[list[Storey], list[str]]:
    turn, asks = comply.FACES[wish.face], []
    plans = [_moved(p, lambda g: affinity.rotate(g, turn, origin=(0, 0))) for p in plans]
    for n in range(1, len(plans)):
        x, y = _over(plans[n - 1], plans[n])
        plans[n] = _moved(plans[n], lambda g, x=x, y=y: affinity.translate(g, x, y))
    out, z = [], plots.PLINTH + (plots.STILT if wish.stilt else 0)
    for n in range(wish.floors):
        same = min(n, len(plans) - 1)
        level = n + wish.stilt
        name = FLOORS[level] if level < len(FLOORS) else f"{level}TH"
        out.append(Storey(plans[same], f"{name} FLOOR", z, same))
        z += wish.tall
    if wish.floors > len(plans):
        first = out[len(plans)].name.lower() if len(plans) < len(out) else ""
        if len(plans) == 1 and not wish.stilt:
            asks.append(f"The {first} {'is' if wish.floors == 2 else 'and above are'} drawn like "
                        "the ground floor. Open the real plan of it")
    for s in {s.same: s for s in out}.values():
        if _parts(s.plan):
            asks.append(f"The plan of the {s.name.lower()} is in pieces that do not touch. Only "
                        "the largest is counted. Give every building its own file")
    if not wish.stilt and not _front(out[0].plan):
        asks.append("No door to the outside was found on the ground floor")
    if len(plans) > wish.floors:
        asks.append(f"{len(plans)} plans were opened for {wish.floors} "
                    f"floor{'s' if wish.floors > 1 else ''}. The last ones are left out")
    return out, asks


def _front(plan: Plan):
    """The front door of the house: the widest one in an outer wall, best out of a living room."""
    edge, best = outline(plan).exterior.buffer(0.05), None
    for o in plan.openings:
        if o.kind == "door" and o.shape.intersects(edge):
            rooms = [r.kind for r in plan.rooms if any(x is o for x in r.openings)]
            rank = o.width + (2 if set(rooms) & {"living", "passage", "stair", "work"} else 0) \
                - 3 * ("outside" in rooms)
            if best is None or rank > best[0]:
                best = rank, o
    return best[1] if best else None


def _core(plan: Plan):
    """Stairs and lifts, which are not counted in the FSI (CGDCR, areas not counted)."""
    named = [r.shape for r in plan.rooms if r.kind == "stair" or (
        r.kind == "shaft" and "lift" in r.name.lower())]
    drawn = [s.area for s in plan.stairs if not any(g.intersects(s.area) for g in named)]
    return shapely.union_all([*named, *drawn] or [Polygon()])


def _open(plan: Plan):
    """Ducts and courts that are open to the sky."""
    return shapely.union_all([r.shape for r in plan.rooms if r.kind == "shaft" and
                              "lift" not in r.name.lower() or r.kind == "outside" and
                              _SKY.search(r.name)] or [Polygon()])


def built(plan: Plan) -> float:
    return outline(plan).difference(_open(plan)).area


def counted(plan: Plan) -> float:
    return outline(plan).difference(shapely.union_all([_core(plan), _open(plan)])).area


def carpet(plan: Plan) -> float:
    """Rooms and the walls between them, without outer walls, balconies, ducts and stairs."""
    edge = outline(plan)
    own = shapely.union_all([r.shape.intersection(edge) for r in plan.rooms if r.kind not in (
        "outside", "shaft", "stair")] or [Polygon()])
    whole = own.buffer(0.2, join_style="mitre").buffer(-0.2, join_style="mitre")
    return whole.difference(shapely.union_all([_core(plan), _open(plan), *(
        r.shape for r in plan.rooms if r.kind == "outside")])).area


def homes(plan: Plan) -> tuple[int, int]:
    """Homes on this floor, by their kitchens, and the bedrooms on it."""
    return (sum(r.kind == "kitchen" for r in plan.rooms), sum(r.kind == "bed" for r in plan.rooms))


# --------------------------------------------------------------------------- #
# Putting several drawings of one scale on one sheet
# --------------------------------------------------------------------------- #


def _shifted(a: dict, x: float, y: float) -> dict:
    def go(p):
        return [round(p[0] + x, 4), round(p[1] + y, 4)]

    a = dict(a)
    if a["kind"] == "area":
        a["points"] = [[go(p) for p in ring] for ring in a["points"]]
    elif a["kind"] == "line":
        a["points"] = [go(p) for p in a["points"]]
    else:
        a["at"] = go(a["at"])
    if "dim" in a:
        p, q, off = a["dim"]
        a["dim"] = go(p), go(q), off
    return a


def _words(a: dict) -> Polygon:
    """The room a text takes."""
    half, tall = text_width(a["text"], a["size"]) / 2, 0.6 * a["size"]
    turn = math.radians(a["turn"])
    off = {"center": 0, "left": half, "right": -half}[a["align"]]
    x, y = a["at"][0] + off * math.cos(turn), a["at"][1] + off * math.sin(turn)
    return affinity.rotate(box(x - half, y - tall, x + half, y + tall), a["turn"], origin=(x, y))


def _tight(d: Drawing) -> Drawing:
    """A drawing with its box around what is in it."""
    x, y = [], []
    for a in d.art:
        if a["kind"] == "text":
            a0, b0, a1, b1 = _words(a).bounds
            x += [a0, a1]
            y += [b0, b1]
        else:
            for ring in a["points"] if a["kind"] == "area" else [a["points"]]:
                x += [p[0] for p in ring]
                y += [p[1] for p in ring]
    d.box = min(x), min(y), max(x), max(y)
    return d


def _room_on(paper: str, scale: int) -> tuple[float, float]:
    """Metres that fit on a sheet beside its side panel."""
    w, h = PAPERS[paper]
    return (w - SIDE - 32) * scale / 1000, (h - 44) * scale / 1000


def _board(name: str, panes: list[Drawing], scale: int, gap=8.0, least="A3") -> Drawing:
    """The drawings in rows on the smallest paper that takes them."""
    space, best = gap * scale / 1000, None
    for across in range(1, len(panes) + 1):
        rows = [panes[n:n + across] for n in range(0, len(panes), across)]
        wide = [sum(p.box[2] - p.box[0] for p in r) + space * (len(r) - 1) for r in rows]
        high = [max(p.box[3] - p.box[1] for p in r) for r in rows]
        size = max(wide), sum(high) + space * (len(rows) - 1)
        paper = next((k for k in PAPERS if k <= least and all(
            a <= b + 1e-6 for a, b in zip(size, _room_on(k, scale)))), None)
        rank = (list(PAPERS).index(paper) if paper else 9, size[0] * size[1])
        if best is None or rank < best[0]:
            best = rank, rows, high, size, paper
    _, rows, high, (wide, tall), paper = best
    if paper is None:
        raise DrawingError(f"{name} does not fit on an A0 sheet at 1:{scale}, the scale the rules "
                           "ask for.")
    out = Drawing((0, 0, wide, tall), name, colors=COLORS, scale=scale, paper=paper,
                  signs=list(SIGNS))
    y = tall
    for row, h in zip(rows, high):
        free = (wide - sum(p.box[2] - p.box[0] for p in row)) / (len(row) + 1)
        x = free
        for p in row:
            dx, dy = x - p.box[0], y - h - p.box[1]
            out.art += [_shifted(a, dx, dy) for a in p.art]
            for s in p.more.get("sides", []):
                q = [v + (dy if i % 2 else dx) for i, v in enumerate(s["points"])]
                out.more.setdefault("sides", []).append({**s, "points": q})
            x += p.box[2] - p.box[0] + free
        y -= h + space
    return out


def _below(d: Drawing, x: float, y: float, title: str, small: str = "") -> None:
    d.text((x, y), title, "TEXT", 3.4, bold=True)
    if small:
        d.text((x, y - d.mm(5)), small, "TEXT", 2.2)


# --------------------------------------------------------------------------- #
# Floor plans
# --------------------------------------------------------------------------- #


def _tags(plans: list[Plan]) -> dict[tuple, str]:
    kinds = {"door": "D", "window": "W", "small": "V"}
    found = sorted({_size(o) for p in plans for o in p.openings}, key=lambda k: (k[0], -k[1]))
    count, out = {}, {}
    for key in found:
        count[key[0]] = count.get(key[0], 0) + 1
        out[key] = f"{kinds[key[0]]}{count[key[0]]}"
    return out


def _size(o) -> tuple[str, float]:
    kind = "small" if o.kind == "window" and o.width <= 0.61 else o.kind
    return kind, round(o.width, 3)


def _floor(plan: Plan, title: str, tags: dict, scale: int, cuts=()) -> Drawing:
    d = Drawing((0, 0, 1, 1), title, scale=scale)
    d.area(plan.walls, "PROPOSED", PALE, RED, 0.35)
    details._openings(d, plan.openings, lambda s: s)
    busy = shapely.union_all([*(o.swing.envelope.buffer(0.04) for o in plan.openings if o.swing), *(
        f.area for s in plan.stairs for f in s.flights)] or [Polygon()])
    for room in plan.rooms:
        for line in room.lines:
            d.line(line.coords, "A-FIXT", "#8a94a0", 0.13)
        a, b, c, e = room.shape.bounds
        square = room.shape.area > 0.97 * (c - a) * (e - b)
        size = f"{c - a:.2f} x {e - b:.2f}" if square else f"{room.shape.area:.2f} sq m"
        name = [] if room.name.startswith("Room") else [(room.name.upper(), 2.3, True)]
        free = max(shapely.get_parts(room.shape.difference(busy)), key=lambda g: g.area,
                   default=room.shape)
        free = free if free.area > (0.15 if room.kind == "stair" else 0.35) * room.shape.area \
            else room.shape
        d.label(free, [*name, (size, 2.0, False)], "TEXT")
    for stair in plan.stairs:
        _stair_plan(d, stair)
    _marks(d, plan, tags, busy)
    # Outer sizes: every corner of the outline, then the whole.
    foot = outline(plan).simplify(0.02)
    x0, y0, x1, y1 = foot.bounds
    points = np.array(foot.exterior.coords)[:-1]
    for axis, whole in ((0, ((x0, y0), (x1, y0))), (1, ((x0, y0), (x0, y1)))):
        marks = [v for v in np.unique(points[:, axis].round(3))]
        kept = marks[:1]
        for v in marks[1:]:
            if v - kept[-1] > 0.3:
                kept.append(v)
        sign = -1 if axis == 0 else 1
        if 2 < len(kept) <= 14:
            for a, b in zip(kept, kept[1:]):
                p, q = ((a, y0), (b, y0)) if axis == 0 else ((x0, a), (x0, b))
                d.dim(p, q, sign * d.mm(8), size=1.9)
        d.dim(*whole, sign * d.mm(15 if 2 < len(kept) <= 14 else 8))
    for letter, side, at in cuts:
        p, q, look = (((x0, at), (x1, at), (0, 1)) if side == 0 else
                      ((-at, y0), (-at, y1), (-1, 0)))
        way = np.subtract(q, p) / math.dist(p, q)
        for end, s in ((p, -1), (q, 1)):
            e = np.add(end, way * s * d.mm(4))
            d.line([e, e + way * s * d.mm(6)], "TEXT", LINE, 0.5)
            tip = e + way * s * d.mm(6)
            details._arrow(d, tip, tip + np.array(look) * d.mm(4), "TEXT", LINE)
            d.text(tip + way * s * d.mm(3), letter, "TEXT", 3.0, bold=True)
    low = _tight(d).box[1]
    _below(d, (x0 + x1) / 2, low - d.mm(7), title, f"Built-up area {built(plan):.2f} sq m, in FSI "
           f"{counted(plan):.2f} sq m   Scale 1:{scale}")
    return _tight(d)


def _marks(d: Drawing, plan: Plan, tags: dict, busy) -> None:
    """D1, W2 and so on beside every opening, off the names and the swings."""
    taken = [_words(a) for a in d.art if a["kind"] == "text"]
    for o in plan.openings:
        x0, y0, x1, y1 = o.shape.bounds
        lies = x1 - x0 > y1 - y0
        mid, best = np.array([(x0 + x1) / 2, (y0 + y1) / 2]), None
        for n, far in enumerate((1.8, 4.2)):
            off = np.array([0, (y1 - y0) / 2 + d.mm(far)] if lies else [
                (x1 - x0) / 2 + d.mm(far), 0])
            for s in (mid + off, mid - off):
                words = _words({"text": tags[_size(o)], "size": d.mm(1.7), "at": s,
                                "turn": 0 if lies else 90, "align": "center"})
                rank = (5 * any(words.intersects(t) for t in taken)
                        + 3 * (words.intersection(plan.filled).area > 0.1 * words.area)
                        + words.intersects(busy) + 0.5 * n)
                if best is None or rank < best[0]:
                    best = rank, s, words
        taken.append(best[2])
        d.text(best[1], tags[_size(o)], "TEXT", 1.7, 0 if lies else 90, "#7a3d12")


def _stair_plan(d: Drawing, stair) -> None:
    middle = []
    for f in stair.flights:
        for a, b in f.lines:
            d.line([a, b], "A-STRS", INK, 0.18)
        middle += [np.mean(f.lines[0], axis=0), np.mean(f.lines[-1], axis=0)]
    for p in stair.landings:
        d.line(p.exterior.coords[:-1], "A-STRS", INK, 0.18, closed=True)
    if len(middle) > 1:
        d.line(middle, "A-STRS", INK, 0.18)
        details._arrow(d, middle[-2], middle[-1], "A-STRS", INK)


def _cabin(plan: Plan):
    """The room over the stair on the roof."""
    core = _core(plan)
    if core.is_empty:
        return Polygon()
    core = max(shapely.get_parts(core), key=lambda g: g.area)
    return box(*core.bounds).buffer(0.23, join_style="mitre").intersection(outline(plan))


def _terrace(plan: Plan, scale: int) -> Drawing:
    d = Drawing((0, 0, 1, 1), "Terrace", scale=scale)
    foot, cabin = outline(plan), _cabin(plan)
    inner = foot.buffer(-0.115, join_style="mitre")
    d.area(foot.difference(inner), "PROPOSED", PALE, RED, 0.35)
    floor = inner.difference(cabin)
    if not cabin.is_empty:
        d.area(cabin, "PROPOSED", PALE, RED, 0.35)
        d.area(cabin.buffer(-0.23, join_style="mitre"), "PROPOSED", "#ffffff", RED, 0.18)
        d.label(cabin, [("STAIR CABIN", 2.0, False), ("WATER TANK ABOVE", 1.7, False)], "TEXT")
    d.label(floor, [("OPEN TERRACE", 2.6, True), (f"{floor.area:.2f} sq m", 2.0, False),
                    ("SLOPE 1 IN 100 TO THE PIPES", 1.7, False),
                    (f"PARAPET {PARAPET:.2f} m HIGH", 1.7, False)], "TEXT")
    for p in _pipes(foot):
        d.area(Point(p).buffer(d.mm(1.0)), "RAINWATER", "#ffffff", "#1259c3", 0.25)
        way = 1 if p[1] < foot.centroid.y else -1
        d.text((p[0], p[1] + way * d.mm(2.6)), "RWP", "RAINWATER", 1.6, color="#1259c3")
    x0, y0, x1, y1 = foot.bounds
    d.dim((x0, y0), (x1, y0), -d.mm(8))
    d.dim((x0, y0), (x0, y1), d.mm(8))
    _below(d, (x0 + x1) / 2, y0 - d.mm(18), "TERRACE PLAN", f"Scale 1:{scale}")
    return _tight(d)


def _pipes(foot: Polygon) -> list[tuple[float, float]]:
    """Rainwater pipes: the corners, one for every 40 sq m or so, just inside the parapet."""
    ring = foot.simplify(0.3).buffer(-0.35, join_style="mitre")
    ring = max(shapely.get_parts(ring), key=lambda g: g.area)
    if ring.is_empty:
        return []
    want = max(2, min(8, math.ceil(foot.area / 40)))
    return _spread([Point(p) for p in ring.exterior.coords[:-1]], want)


def _spread(points: list[Point], want: int) -> list[tuple[float, float]]:
    """Some of the points, as far from each other as can be."""
    out = points[:1]
    while points and len(out) < min(want, len(points)):
        out.append(max(points, key=lambda p: min(p.distance(q) for q in out)))
    return [(p.x, p.y) for p in out]


# --------------------------------------------------------------------------- #
# Elevations and sections
# --------------------------------------------------------------------------- #


def _solid(s: Storey, wish: Wish) -> working.Building:
    names = [(r.shape.representative_point(), r.name.upper()) for r in s.plan.rooms
             if not r.name.startswith("Room") and r.kind != "stair"]
    openings = []
    for o in s.plan.openings:
        sill, head = o.heights
        if _size(o)[0] == "window":
            head = sill + wish.glass
        openings.append((o.shape, o.kind, sill, head))
    return working.Building(s.plan.filled, openings, names, wish.tall - SLAB, 0.0, "m")


_LOOK = {working.CUT: ("PROPOSED", RED, 0.35), working.BEYOND: ("A-FIXT", "#8a94a0", 0.13),
         working.FACE: ("PROPOSED", RED, 0.25), working.DOOR: ("A-DOOR", "#a3541a", 0.18),
         working.WINDOW: ("A-GLAZ", "#0b7285", 0.18), working.TEXT: ("TEXT", INK, 0.18)}


def _strokes(d: Drawing, view: working.View, up: float, well=None) -> None:
    for s in view.strokes:
        layer, color, pen = _LOOK.get(s[1], ("TEXT", INK, 0.18))
        if s[0] == "text":
            _, _, (x, y), text, h, turn, _ = s
            d.text((x / 1000, y / 1000 + up), text, layer, h / 1000 / d.mm(1), turn)
            continue
        _, _, pts, closed, fill, _ = s
        pts = [(x / 1000, y / 1000 + up) for x, y in pts]
        if fill:
            tone = "#ffffff" if fill == (1, 1, 1) else PALE if fill[0] > 0.6 else "#dd6b6b"
            shape = Polygon(pts) if well is None else Polygon(pts).difference(well)
            for part in shapely.get_parts(shape):
                if part.area > 1e-6:
                    d.area(part, layer, tone, color, pen)
        else:
            d.line(pts, layer, color, pen, closed=closed)


def _seen(shape, side: int):
    m = [(1, 0, 0, 1), (0, 1, -1, 0), (-1, 0, 0, -1), (0, -1, 1, 0)][side]
    return affinity.affine_transform(shape, (*m, 0, 0))


def _levels(d: Drawing, job: Job, x: float) -> None:
    marks = [(0.0, "GROUND LEVEL")]
    if job.wish.stilt:
        marks.append((plots.PLINTH, "PARKING"))
    marks += [(s.base, s.name) for s in job.storeys]
    marks += [(job.top, "TERRACE"), (job.top + PARAPET, "TOP OF PARAPET")]
    if not _cabin(job.storeys[-1].plan).is_empty:
        marks.append((job.top + CABIN, "TOP OF STAIR CABIN"))
    last = -math.inf
    for z, name in marks:
        y = max(z, last + d.mm(3.4))
        last = y
        d.line([(x, z), (x + d.mm(4), z), (x + d.mm(6), y), (x + d.mm(8), y)], "LEVELS", SOFT, 0.13)
        d.text((x + d.mm(9), y), f"{'+' if z else ''}{z:.2f}  {name}", "LEVELS", 1.9, align="left",
               color=SOFT)


def _elevation(job: Job, side: int, scale: int) -> Drawing:
    d = Drawing((0, 0, 1, 1), SIDES[side], scale=scale)
    wish = job.wish
    foot = _seen(outline(job.storeys[0].plan), side)
    x0, _, x1, _ = foot.bounds
    roof = _seen(_cabin(job.storeys[-1].plan), side)
    if not roof.is_empty:  # behind the parapet
        a, _, b, _ = roof.bounds
        d.area(box(a, job.top, b, job.top + CABIN), "PROPOSED", "#ffffff", RED, 0.25)
    if wish.stilt:
        d.area(box(x0, 0, x1, plots.PLINTH), "PROPOSED", "#ffffff", RED, 0.25)
        d.area(box(x0, job.storeys[0].base - SLAB, x1, job.storeys[0].base), "PROPOSED",
               "#ffffff", RED, 0.25)
        for x in _columns_at(x0, x1):
            d.area(box(x - 0.15, plots.PLINTH, x + 0.15, job.storeys[0].base - SLAB), "PROPOSED",
                   PALE, RED, 0.25)
    else:
        d.area(box(x0, 0, x1, plots.PLINTH), "PROPOSED", "#ffffff", RED, 0.25)
    for s in job.storeys:
        _strokes(d, working.elevation(_solid(s, wish), side, 200, levels=False), s.base)
    a, _, b, _ = _seen(outline(job.storeys[-1].plan), side).bounds
    d.area(box(a, job.top, b, job.top + PARAPET), "PROPOSED", "#ffffff", RED, 0.25)
    d.line([(x0 - 1.2, 0), (x1 + 1.2, 0)], "TEXT", LINE, 0.6)
    right = max(x1, b)
    _levels(d, job, right + d.mm(5))
    _below(d, (x0 + x1) / 2, -d.mm(7), f"{SIDES[side]} ELEVATION", f"Scale 1:{scale}")
    return _tight(d)


def _columns_at(x0: float, x1: float) -> np.ndarray:
    return np.linspace(x0 + 0.15, x1 - 0.15, max(2, math.ceil((x1 - x0) / 4.5) + 1))


def _through_stairs(job: Job) -> tuple[int, float] | None:
    """The way to look and the line that cuts the first flight along its steps."""
    plan = job.storeys[0].plan
    if not plan.stairs:
        return None
    way = plan.stairs[0].flights[0].way
    side = 0 if abs(way[0]) > abs(way[1]) else 1
    flights = [_seen(f.area, side) for f in plan.stairs[0].flights]
    near = min(flights, key=lambda g: g.centroid.y)  # the others are seen behind it
    return side, near.centroid.y


def _section(job: Job, side: int, y: float | None, letter: str, scale: int) -> tuple:
    d = Drawing((0, 0, 1, 1), f"Section {letter}", scale=scale)
    wish, first = job.wish, job.storeys[0]
    drawn = []
    for s in job.storeys:
        view, y = working.section(_solid(s, wish), side, letter, 200, y, levels=False)
        drawn.append((s, view))
    foot = _seen(outline(first.plan), side)
    x0, _, x1, _ = foot.bounds
    cut = LineString([(x0 - 1, y), (x1 + 1, y)])
    # What stands on the ground: plinth walls, or columns with parking between them.
    walls = working._intervals(_seen(first.plan.filled, side).intersection(cut))
    lowest = first.base
    if wish.stilt:
        ends = [(x - 0.15, x + 0.15) for x in _columns_at(x0, x1)]
        d.area(box(x0, lowest - SLAB, x1, lowest), "PROPOSED", "#dd6b6b", RED, 0.35)
        d.area(box(x0, plots.PLINTH - 0.1, x1, plots.PLINTH), "PROPOSED", "#dd6b6b", RED, 0.25)
        for a, b in ends:
            d.area(box(a, plots.PLINTH, b, lowest - SLAB), "PROPOSED", PALE, RED, 0.35)
        d.text(((x0 + x1) / 2, plots.PLINTH + 1.2), "PARKING", "TEXT", 2.2)
    else:
        ends = walls
        for a, b in working._intervals(foot.intersection(cut)):
            d.area(box(a, lowest - 0.1, b, lowest), "PROPOSED", "#dd6b6b", RED, 0.35)
    for a, b in ends:
        d.area(box(a, 0, b, plots.PLINTH - 0.1), "PROPOSED", PALE, RED, 0.35)
        wide = max(0.45, (b - a) / 2 + 0.3)
        m = (a + b) / 2
        d.line([(a, 0), (a, -1.2), (m - wide, -1.2), (m - wide, -1.5), (m + wide, -1.5),
                (m + wide, -1.2), (b, -1.2), (b, 0)], "PROPOSED", RED, 0.18, dash=True)
    for s, view in drawn:  # the slab above is open over the stair
        well = [box(a, s.base + wish.tall - SLAB - 0.01, b, s.base + wish.tall + 0.01)
                for t in s.plan.stairs for a, b in working._intervals(
                    _seen(t.area, side).intersection(cut))]
        _strokes(d, view, s.base, shapely.union_all(well) if well else None)
    done = _steps(d, job, side, y)
    # The roof: parapet, and the cabin over the stair if the line runs through it.
    last = _seen(outline(job.storeys[-1].plan), side)
    for a, b in working._intervals(last.intersection(cut)):
        for p, q in ((a, a + 0.115), (b - 0.115, b)):
            d.area(box(p, job.top, q, job.top + PARAPET), "PROPOSED", PALE, RED, 0.35)
    cabin = _seen(_cabin(job.storeys[-1].plan), side)
    for a, b in working._intervals(cabin.intersection(cut)) if not cabin.is_empty else []:
        for p, q in ((a, a + 0.23), (b - 0.23, b)):
            d.area(box(p, job.top, q, job.top + CABIN - SLAB), "PROPOSED", PALE, RED, 0.35)
        d.area(box(a, job.top + CABIN - SLAB, b, job.top + CABIN), "PROPOSED", "#dd6b6b", RED, .35)
    d.line([(x0 - 1.2, 0), (x0, 0)], "TEXT", LINE, 0.6)
    d.line([(x1, 0), (x1 + 1.2, 0)], "TEXT", LINE, 0.6)
    d.text(((x0 + x1) / 2, -1.5 - d.mm(3)), "FOOTINGS AS PER THE STRUCTURAL DRAWING", "TEXT", 1.7,
           color=SOFT)
    for s in job.storeys:
        d.dim((x0, s.base), (x0, s.base + wish.tall), d.mm(7), size=1.9)
    d.dim((x0, 0), (x0, job.top), d.mm(14))
    _levels(d, job, x1 + d.mm(5))
    _below(d, (x0 + x1) / 2, -1.5 - d.mm(10), f"SECTION {letter}-{letter}", f"Scale 1:{scale}")
    return _tight(d), y, done


def _steps(d: Drawing, job: Job, side: int, y: float) -> bool:
    """The stairs of every floor, cut or seen from the side."""
    done = False
    for s in job.storeys:
        if not s.plan.stairs:
            continue
        stair = s.plan.stairs[0]
        rise = job.wish.tall / stair.risers
        way = _seen(LineString([(0, 0), stair.flights[0].way]), side).coords[1]
        if rise > 0.25 or abs(way[0]) < 0.9:
            continue
        z, shapes = s.base, []
        for n, f in enumerate(stair.flights):
            area = _seen(f.area, side)
            xs = [_seen(LineString(v), side).centroid.x for v in f.lines]
            top = []
            for x in xs:
                top += [(x, z), (x, z + rise)]
                z += rise
            run = abs(xs[-1] - xs[0]) / max(len(xs) - 1, 1) or 0.25
            drop = WAIST * math.hypot(run, rise) / run
            body = Polygon([*top, (xs[-1], z - rise - drop), (xs[0], max(
                top[0][1] - drop, s.base if n == 0 else -9))]).buffer(0)
            a, b = area.bounds[1], area.bounds[3]
            if b > y - 0.02:  # not on the near side of the line
                shapes.append((a, a < y < b, body))
            if n < len(stair.flights) - 1 and n < len(stair.landings):
                land_ = _seen(stair.landings[n], side).bounds
                shapes.append((land_[1], True, box(land_[0], z - WAIST, land_[2], z)))
        for _, cut, body in sorted(shapes, key=lambda q: -q[0]):
            d.area(body, "PROPOSED" if cut else "A-STRS", "#dd6b6b" if cut else "#f4f5f7",
                   RED if cut else INK, 0.35 if cut else 0.18)
            done = True
    return done


# --------------------------------------------------------------------------- #
# The plot
# --------------------------------------------------------------------------- #


@dataclass
class Ground:
    """Everything on the plot besides the building."""

    gate: tuple[float, float] = (0, 0)
    drive: list = field(default_factory=list)
    path: Polygon = field(default_factory=Polygon)
    cars: list = field(default_factory=list)
    trees: list = field(default_factory=list)
    pits: list = field(default_factory=list)
    tank: Polygon | None = None
    drain: list = field(default_factory=list)  # lines
    chambers: list = field(default_factory=list)
    supply: list = field(default_factory=list)
    needs: dict = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    short: int = 0  # cars without a place
    stilt_cars: int = 0

    @property
    def paved(self):
        return shapely.union_all([*self.drive, *self.cars, self.path])


def _put(zone, wide: float, deep: float, score, step=0.25, good=None) -> Polygon | None:
    """The best place for a rectangle inside a shape, the least score.

    With ``good`` both take many at once, and the slow question is asked for the best ones first.
    """
    if zone.is_empty:
        return None
    x0, y0, x1, y1 = zone.bounds
    step = max(step, max(x1 - x0, y1 - y0) / 160)
    xs, ys = np.arange(x0, x1 - wide + 1e-6, step), np.arange(y0, y1 - deep + 1e-6, step)
    if not len(xs) or not len(ys):
        return None
    gx, gy = (g.ravel() for g in np.meshgrid(xs, ys))
    boxes = shapely.box(gx, gy, gx + wide, gy + deep)
    zone = zone.buffer(1e-3)
    shapely.prepare(zone)
    fine = boxes[shapely.covers(zone, boxes)]
    if not len(fine):
        return None
    if good is None:
        return min(fine, key=score)
    value = score(fine)
    order = np.argsort(value, kind="stable")[:np.isfinite(value).sum()]
    for k in range(0, len(order), 200):
        some = order[k:k + 200]
        if (right := good(fine[some])).any():
            return fine[some[np.argmax(right)]]
    return None


def _ground(job: Job) -> Ground:
    lot, foot, wish, g = job.lot, job.foot, job.wish, Ground()
    common = job.site["choice"].common or Polygon()
    free = lot.buffer(-0.1, join_style="mitre").difference(shapely.union_all([foot, common]))
    x0, _, x1, _ = lot.bounds
    front = _front(job.storeys[0].plan)
    x, y = foot.centroid.x, foot.bounds[1]
    door = affinity.translate(front.shape, *job.move).centroid if front else Point(x, y)
    total = math.fsum(built(s.plan) for s in job.storeys)
    fsi = math.fsum(counted(s.plan) for s in job.storeys)
    area = job.site["base"]["area"]
    place = job.site["base"]["place"]
    house = wish.use == rules.HOUSE
    g.needs = need = {
        "parking": rules.parking(place, wish.use, area, total if house else fsi,
                                 round(foot.area, 7)),
        "trees": 3 * math.ceil(area / 200 - 1e-9) if area > 100 else 0,
        "wells": math.ceil(area / 4000 - 1e-9) if area > 500 else 0,
        "pit": area <= 500 and foot.area >= 80, "built": total, "fsi": fsi}
    # Cars: straight in from the road, as far from the front door as can be.
    want = need["parking"].get("cars", 0) if house else math.ceil(
        max(0.0, need["parking"]["area"] - (_stilt_room(job) if wish.stilt else 0)) / 16)
    if house and wish.stilt:
        g.stilt_cars = len(_stilt_bays(job.storeys[0].plan)[0])
        want = max(0, want - g.stilt_cars)
    taken, low = Polygon(), 4.5 if area > 750 else 0.0
    line = _road(job)
    gate = 3.0 if house else 6.0
    shut = lot.buffer(-0.1).difference(free.buffer(0.35))  # no lane may run over it
    shapely.prepare(shut)
    for _ in range(min(want, 40)):
        zone = free.difference(taken)
        best = None
        for wide, deep in (CAR, CAR[::-1]):
            def ways(b, off=0.0):  # a lane 3 m wide from the road
                a, c, e, _ = shapely.bounds(b).T
                more = np.maximum(0.0, (3.0 - (e - a)) / 2) - off
                return shapely.box(a - more, line + off, e + more, np.maximum(
                    c, line + 0.01) - off)

            def score(b):
                at = shapely.bounds(b)
                return np.where((at[..., 1] >= line + low) & ~shapely.intersects(
                    shut, ways(b, 1e-6)), 3 * (at[..., 2] - at[..., 0] > 3) + at[..., 1]
                    - 0.3 * shapely.distance(b, door), math.inf)

            def good(b, taken=taken):
                return shapely.area(shapely.intersection(ways(b), taken)) <= 0.5

            spot = _put(zone, wide, deep, score, good=good)
            if spot is not None and (value := float(score(spot))) < (
                    best[0] if best else math.inf):
                best = value, spot, ways(spot)
        if best is None:
            break
        g.cars.append(best[1])
        g.drive.append(best[2])
        taken = shapely.union_all([taken, best[1].buffer(0.05), best[2]])
    g.short = want - len(g.cars)
    if g.short:
        g.missing.append(f"Only {len(g.cars)} of {want} car spaces of 2.5 x 5.5 m fit beside the "
                         "building")
    # The gate where the cars go in, else in front of the door.
    middle = float(np.mean([p.bounds[0] + p.bounds[2] for p in g.drive[:1]])) / 2 if g.drive \
        else door.x
    front_line = lot.intersection(LineString([(x0 - 1, line + 0.05), (x1 + 1, line + 0.05)]))
    a, b = front_line.bounds[0], front_line.bounds[2]
    walk = 1.3 if house and g.drive else 0.0  # a way in beside the car
    gate = min(gate + walk, b - a)
    left = min(max(middle - gate / 2 + (walk / 2 if door.x > middle else -walk / 2), a), b - gate)
    g.gate = left, left + gate
    # A path from the gate to the front door, around the building.
    start = Point(min(max(door.x, left + 0.6), left + gate - 0.6), line + 0.1)
    g.path = _walk(free, start, door, foot) or Polygon()
    taken = shapely.union_all([taken, g.path, box(left, line, left + gate, line + 1.5)])
    zone = free.difference(taken.buffer(0.05))
    rear = lot.bounds[3]
    if need["pit"] or need["wells"]:
        for _ in range(max(1, need["wells"])):
            size = 1.2 if need["wells"] else 1.0
            spot = _put(zone, size, size, lambda b: rear - b.bounds[3] - 0.5 * min(
                (b.distance(p) for p in g.pits), default=0))
            if spot is None:
                g.missing.append("No room was found for the rainwater percolation "
                                 f"{'well' if need['wells'] else 'pit'}")
                break
            g.pits.append(spot)
            zone = zone.difference(spot.buffer(0.3))
    for size in ((2.0, 2.0), (1.5, 2.0), (2.0, 1.5), (1.2, 2.0), (2.0, 1.2)):
        behind = zone.intersection(box(x0, foot.bounds[1], x1, rear))  # not in the front margin
        g.tank = _put(behind, *size, lambda b: b.bounds[1])
        if g.tank is not None:
            zone = zone.difference(g.tank.buffer(0.3))
            break
    else:
        g.missing.append("No room was found for an underground water tank beside the building")
    _trees(g, zone, lot, need["trees"])
    _pipes_on_site(job, g, line, door)
    return g


def _road(job: Job) -> float:
    """How far up the sheet the front side of the plot lies."""
    side = job.site["base"]["sides"][job.site["base"]["wish"].roads[0] - 1]
    return float((side[0][1] + side[-1][1]) / 2)


def _walk(free, start: Point, door: Point, foot) -> Polygon | None:
    """A path 1.2 m wide from the gate to the door that stays off the building."""
    if start.distance(door) < 0.3:
        return None
    ring = foot.simplify(0.15).buffer(0.65, join_style="mitre").exterior
    straight = LineString([start, door])
    if straight.intersection(foot).length < 0.8:
        low = max(foot.bounds[1] - 0.75, start.y + 0.6)
        line = LineString([start, (start.x, low), (door.x, low), door]) if abs(
            start.x - door.x) > 0.05 and door.y > low else straight
    else:
        line = _round(ring, start, door, free.buffer(0.7))
    return line.simplify(0.05).buffer(0.6, cap_style="flat", join_style="mitre").intersection(
        free.buffer(0.1)).difference(foot).buffer(0)


def _round(ring, start: Point, end: Point, allowed) -> LineString:
    """From one point to the other along a ring, the shorter way that is free."""
    a, b = ring.project(start), ring.project(end)
    both = [shapely.ops.substring(ring, min(a, b), max(a, b))]
    ends = [p for p in (shapely.ops.substring(ring, max(a, b), ring.length),
                        shapely.ops.substring(ring, 0, min(a, b))) if p.geom_type == "LineString"]
    rest = shapely.ops.linemerge(ends) if len(ends) == 2 else [*ends, Point()][0]
    both += [rest] if rest.geom_type == "LineString" else []
    both = [v for v in both if v.intersection(allowed).length > 0.97 * v.length] or both
    points = list(min(both, key=lambda v: v.length).coords)
    if Point(points[0]).distance(start) > Point(points[-1]).distance(start):
        points.reverse()
    return LineString([start, *points, end])


def _trees(g: Ground, zone, lot: Polygon, want: int) -> None:
    ring = lot.buffer(-0.75, join_style="mitre")
    if want <= 0 or ring.is_empty:
        return
    inner = zone.buffer(-0.35)
    spots = []
    for off in (0.75, 1.5, 2.5, 4.0):  # along the boundary first
        ring = lot.buffer(-off, join_style="mitre")
        for part in shapely.get_parts(ring):
            if part.is_empty:
                continue
            edge = part.exterior
            spots += [p for p in (edge.interpolate(t) for t in np.arange(0, edge.length, 0.5))
                      if inner.contains(p)]
        far = _spread(spots, want)
        if len(far) == want and (want < 2 or min(
                math.dist(a, b) for i, a in enumerate(far) for b in far[:i]) > 1.6):
            break
    g.trees = _spread(spots, want)
    if len(g.trees) < want:
        g.missing.append(f"Only {len(g.trees)} of {want} trees fit on the plot")


def _pipes_on_site(job: Job, g: Ground, line: float, door: Point) -> None:
    """Drain along the building to the road, and water from the road to the tank and building."""
    foot, lot = job.foot, job.lot
    wet = [affinity.translate(r.shape, *job.move).centroid for r in job.storeys[0].plan.rooms
           if r.kind in ("toilet", "kitchen")]
    inside = lot.buffer(-0.05)
    gap = next((v for v in (0.6, 0.45, 0.3) if inside.covers(
        foot.buffer(v, join_style="mitre"))), None)
    if wet:
        ring = foot.simplify(0.3).buffer(gap or 0.3, join_style="mitre").exterior
        at = [ring.project(p) for p in wet]
        whole = ring.length
        # Out at one of the two front corners: the one that needs less pipe inside the plot.
        x0, y0, x1, _ = Polygon(ring).bounds
        best = None
        for corner in (Point(x0, y0), Point(x1, y0)):
            end = ring.project(corner)
            for sign in (1, -1):
                far = max((sign * (end - t)) % whole for t in at)
                pipe = _along(ring, end, far, -sign)
                outside = pipe.difference(inside).length if gap is None else 0
                near = 2.0 if g.gate[0] < corner.x < g.gate[1] else 0
                rank = outside * 20 + far + near
                if best is None or rank < best[0]:
                    best = rank, pipe, corner, outside
        _, pipe, corner, outside = best
        if outside > 0.5:
            g.missing.append("There is no room for a drain beside the building. It has to run "
                             "below the floor")
        g.drain = [LineString([(corner.x, corner.y), (corner.x, line - 1.5)]), pipe]
        g.drain = [v for w in g.drain for v in shapely.get_parts(
            w.difference(shapely.difference(box(-1e4, line, 1e4, 1e4), inside)))
            if v.geom_type == "LineString" and v.length > 0.05]
        g.chambers = [p for p in [ring.interpolate(t) for t in at] + [
            Point(p) for p in pipe.simplify(0.05).coords[1:-1]] + [corner] if inside.contains(p)]
    x = min(max(g.gate[1] + 0.4, lot.bounds[0] + 0.3), lot.bounds[2] - 0.3)
    if g.tank is not None:
        c = g.tank.centroid
        near = foot.exterior.interpolate(foot.exterior.project(c))
        way = LineString([(x, line - 1.0), (x, line + 0.35), (c.x, line + 0.35), (c.x, c.y)])
        if way.intersects(foot):  # the tank is behind: around the building
            low = LineString([(x, line - 1.0), (x, line + 0.35)])
            ring = foot.simplify(0.3).buffer(min(gap or 0.3, 0.45) / 2, join_style="mitre")
            rest = _round(ring.exterior, Point(x, line + 0.35), c, inside)
            way = LineString([*low.coords, *rest.coords[1:]])
        g.supply = [way
                    .difference(g.tank),
                    LineString([(c.x, c.y), (near.x, near.y)]).difference(g.tank)]
        g.supply = [v for v in g.supply if v.geom_type == "LineString" and not v.is_empty]


def _along(ring, start: float, far: float, sign: int) -> LineString:
    steps = np.linspace(0, far, max(2, int(far / 0.1)))
    points = [ring.interpolate((start + sign * t) % ring.length) for t in steps]
    return LineString(points).simplify(0.02)


def _stilt_room(job: Job) -> float:
    """Parking below the building: all but the stairs and 16.5 sq m of small rooms."""
    return max(0.0, job.foot.area - _core(job.storeys[0].plan).area - 16.5)


def _bays(zone: Polygon) -> tuple[list, list]:
    """Car spaces in rows with a lane of 5.5 m (3 m for a single row) between them."""
    best = [], []
    for turn in (0, 90):
        z = affinity.rotate(zone, turn, origin=(0, 0))
        x0, y0, x1, y1 = z.bounds
        cars, lanes, y = [], [], y0
        while y + CAR[1] + 3.0 <= y1 + 1e-6:
            two = y + 2 * CAR[1] + 5.5 <= y1 + 1e-6
            lane = 5.5 if two else 3.0
            aisle = box(x0, y + CAR[1], x1, y + CAR[1] + lane).intersection(z)
            lanes.extend(p for p in shapely.get_parts(aisle) if p.area > 0)
            for x in np.arange(x0, x1 - CAR[0] + 1e-6, CAR[0]):
                front = box(x, y + CAR[1], x + CAR[0], y + CAR[1] + lane)
                if aisle.buffer(1e-7).covers(front):
                    for foot in (y, y + CAR[1] + lane) if two else (y,):
                        cars.append(box(x, foot, x + CAR[0], foot + CAR[1]))
            y += (2 if two else 1) * CAR[1] + lane
        cars = [c for c in cars if z.buffer(0.01).covers(c)]
        if len(cars) > len(best[0]):
            best = ([affinity.rotate(c, -turn, origin=(0, 0)) for c in cars],
                    [affinity.rotate(v, -turn, origin=(0, 0)) for v in lanes])
    return best


def _stilt_bays(plan: Plan) -> tuple[list, list]:
    foot, core = outline(plan), _core(plan)
    zone = foot.buffer(-0.3, join_style="mitre").difference(core.buffer(0.2, join_style="mitre"))
    return _bays(max(shapely.get_parts(zone), key=lambda g: g.area)) if not zone.is_empty else (
        [], [])


def _parking_plan(job: Job, scale: int) -> tuple[Drawing, int]:
    d = Drawing((0, 0, 1, 1), "Parking", scale=scale)
    plan = job.storeys[0].plan
    foot, core = outline(plan), _core(plan)
    cars, lanes = _stilt_bays(plan)
    d.line(foot.exterior.coords[:-1], "PROPOSED", RED, 0.5, closed=True)
    for v in lanes:
        d.label(v, [("LANE", 1.8, False)], "PARKING", SOFT)
    for n, c in enumerate(cars, 1):
        d.line(c.exterior.coords[:-1], "PARKING", "#1259c3", 0.25, closed=True)
        d.label(c, [(f"P{n}", 2.0, False), ("2.5 x 5.5", 1.5, False)], "PARKING", "#1259c3")
    for stair in plan.stairs:
        _stair_plan(d, stair)
    for g in shapely.get_parts(core):
        if not g.is_empty:
            d.line(g.exterior.coords[:-1], "PROPOSED", RED, 0.35, closed=True)
    x0, y0, x1, y1 = foot.bounds
    d.dim((x0, y0), (x1, y0), -d.mm(8))
    d.dim((x0, y0), (x0, y1), d.mm(8))
    _below(d, (x0 + x1) / 2, y0 - d.mm(18), "GROUND LEVEL, PARKING ON STILTS",
           f"Columns as per the structural drawing   Scale 1:{scale}")
    return _tight(d), len(cars)


def _north(d: Drawing, at, look: str) -> None:
    turn = math.radians(270 + LOOKS[look])
    way, r = np.array([math.cos(turn), math.sin(turn)]), d.mm(8)
    at = np.array(at)
    side = np.array([-way[1], way[0]])
    d.area(Polygon([at + way * r, at - way * r * 0.6 + side * r * 0.45, at - way * r * 0.25]),
           "TEXT", LINE)
    d.line([at + way * r, at - way * r * 0.6 - side * r * 0.45, at - way * r * 0.25], "TEXT", LINE,
           0.25, closed=True)
    d.text(at + way * r * 1.4, "N", "TEXT", 3.4, bold=True)


def _site_scale(lot: Polygon, extra: float) -> int:
    """1:100 or 1:200 if the sheet stays handy, else what the rules still allow."""
    x0, y0, x1, y1 = lot.bounds
    need = x1 - x0 + 6, y1 - y0 + extra
    for scale, paper in ((100, "A3"), (100, "A2"), (200, "A2"), (200, "A1"), (500, "A1"),
                         (500, "A0")):
        w, h = _room_on(paper, scale)
        if need[0] + 0.03 * scale < w and need[1] + 0.05 * scale < h:
            return scale
    if lot.area > 100000:
        return 1000
    raise DrawingError("This plot does not fit on an A0 sheet at 1:500, the scale the rules ask "
                       "for.")


def _street(d: Drawing, job: Job, show: float) -> None:
    lot, base, strips = job.lot, job.site["base"], []
    for n in base["wish"].roads:
        side = LineString(base["sides"][n - 1])
        a, b = np.array(side.coords[0]), np.array(side.coords[-1])
        way = (b - a) / max(np.hypot(*(b - a)), 1e-9) * min(2.0, show)
        long = LineString([a - way, *side.coords, b + way])
        strips.append((n, long.buffer(-show, single_sided=True, join_style="mitre")))
    d.area(shapely.union_all([s for _, s in strips]).difference(lot), "STREET", "#e3f3e6",
           STREET, 0.35)
    for n, strip in strips:
        name = f"EXISTING STREET {job.wish.road:g} m WIDE"
        d.label(strip.difference(lot), [(name if n == base["wish"].roads[0] else
                                         "EXISTING STREET", 2.8, False)], "STREET", STREET, 0.5)


def _site_plan(job: Job, g: Ground) -> Drawing:
    lot, foot, c, wish = job.lot, job.foot, job.site["choice"], job.wish
    show = min(wish.road, 6.0)
    scale = _site_scale(lot, show)
    d = Drawing((0, 0, 1, 1), "Site", scale=scale)
    x0, _, x1, y1 = lot.bounds
    y0 = _road(job)
    _street(d, job, show)
    if not g.path.is_empty:
        d.area(g.path, "PAVING", "#eef0f3", SOFT, 0.13)
    for v in g.drive:
        d.area(v.intersection(lot), "PAVING", "#eef0f3", SOFT, 0.13)
    if c.common is not None:
        d.area(c.common, "COMMON-PLOT", "#ffffff", STREET, 0.35)
        d.label(c.common, [("COMMON PLOT", 2.4, True), (f"{c.common.area:.2f} sq m", 2.1, False)],
                "COMMON-PLOT", STREET)
    d.area(foot, "PROPOSED", PALE, RED, 0.5)
    for p in shapely.get_parts(c.ground):
        if not p.is_empty:
            d.line(p.exterior.coords[:-1], "BUILDING-LINE", LINE, 0.5, closed=True, dash=True)
    for n, car in enumerate(g.cars, 1):
        d.line(car.exterior.coords[:-1], "PARKING", "#1259c3", 0.25, closed=True)
        d.label(car, [(f"P{n}", 2.2, True), ("2.5 x 5.5", 1.7, False)], "PARKING", "#1259c3")
    _services(d, g)
    d.line(lot.exterior.coords[:-1], "PLOT-LINE", LINE, 0.9, closed=True)
    a, b = g.gate
    d.line([(a, y0), (b, y0)], "PLOT-LINE", "#ffffff", 1.1)
    d.line([(a, y0), (b, y0)], "PLOT-LINE", LINE, 0.25)
    d.text(((a + b) / 2, y0 - d.mm(2.2)), f"GATE {b - a:.2f}", "TEXT", 1.8)
    levels = f"G + {wish.floors - 1}" if not wish.stilt else f"STILTS + {wish.floors}"
    d.label(foot, [("PROPOSED BUILDING", 2.8, True),
                   ({"house": "HOUSE", "flats": "FLATS", "shops": "SHOPS AND OFFICES"}[wish.use]
                    + f", {levels}, {_height(job):.2f} m HIGH", 2.1, False),
                   (f"{foot.area:.2f} sq m", 2.1, False)], "TEXT")
    for _, _, _, p, q in _gaps(job):
        if math.dist(p, q) > d.mm(1.2):
            d.dim(p, q, 0.0, size=2.0)
    for s in land.sides(lot):
        for p, q in zip(s, s[1:]):
            if math.dist(p, q) > d.mm(8):
                d.dim(p, q, -d.mm(7) if land.facing(s)[1] > -0.7 else -d.mm(6))
    d.more["sides"] = []
    roads = job.site["base"]["wish"].roads
    for n, s in enumerate(land.sides(lot), 1):
        d.more["sides"].append({"n": n, "road": n in roads,
                                "points": [round(float(v), 3) for v in s.ravel()]})
        if n not in roads and LineString(s).length > d.mm(26):
            at = np.array(LineString(s).interpolate(0.5, normalized=True).coords[0])
            way = s[-1] - s[0]
            turn = (math.degrees(math.atan2(way[1], way[0])) + 90) % 180 - 90
            d.text(at + land.facing(s) * d.mm(14), "ADJOINING PLOT", "TEXT", 2.0,
                   90 if abs(turn + 90) < 1e-6 else turn, SOFT)
    _north(d, (_tight(d).box[2] + d.mm(14), y1 - d.mm(4)), wish.look)
    _below(d, (x0 + x1) / 2, min(lot.bounds[1], y0 - show) - d.mm(8), "SITE PLAN",
           f"Scale 1:{scale}")
    return _tight(d)


def _services(d: Drawing, g: Ground) -> None:
    for v in g.drain:
        d.line(v.coords, "DRAINAGE", RED, 0.35, dash=True)
    for p in g.chambers:
        r = d.mm(0.9)
        d.area(box(p.x - r, p.y - r, p.x + r, p.y + r), "DRAINAGE", "#ffffff", RED, 0.25)
    for v in g.supply:
        d.line(v.coords, "WATER", LINE, 0.13, dash=True)
    if g.tank is not None:
        d.line(g.tank.exterior.coords[:-1], "WATER", LINE, 0.25, closed=True)
        d.label(g.tank, [("UG WATER", 1.6, False), ("TANK", 1.6, False)], "WATER")
    for p in g.pits:
        d.area(p.centroid.buffer(p.bounds[2] / 2 - p.bounds[0] / 2), "RAINWATER", "#ffffff",
               "#1259c3", 0.3)
        d.label(p, [("RWH", 1.6, False)], "RAINWATER", "#1259c3")


def _gaps(job: Job) -> list[tuple]:
    """Role, needed and real distance of the building from every side of the plot."""
    base, c, out = job.site["base"], job.site["choice"], []
    for side, role, need in zip(base["sides"], base["roles"], c.wide):
        near = shapely.shortest_line(LineString(side), job.foot)
        p, q = near.coords
        # Measured across the middle of the face where the sides are parallel.
        way, m = land.facing(side), np.array(job.foot.centroid.coords[0])
        ray = LineString([m, m + way * 1e4])
        a, b = ray.intersection(LineString(side)), ray.intersection(job.foot.exterior)
        if a.geom_type == "Point" and not b.is_empty:
            b = max(shapely.get_parts(b), key=lambda v: Point(m).distance(v))
            if abs(a.distance(b) - near.length) < 0.02:
                p, q = a.coords[0], b.coords[0]
        if role in ("left", "right"):  # as on the sheet, seen from the road
            role = "left" if way[0] < 0 else "right"
        out.append((role, float(need), near.length, p, q))
    return out


def _height(job: Job) -> float:
    """From the ground to the terrace, without stilts, parapet and cabin (CGDCR 8.3)."""
    return job.top - (plots.STILT if job.wish.stilt else 0)


def _landscape(job: Job, g: Ground) -> tuple[Drawing, dict]:
    lot, wish = job.lot, job.wish
    scale = 100 if lot.area < 500 else _site_scale(lot, 6)
    d = Drawing((0, 0, 1, 1), "Landscape", scale=scale)
    common = job.site["choice"].common or Polygon()
    open_ = lot.difference(job.foot)
    paved = g.paved.intersection(open_)
    green = open_.difference(shapely.union_all([paved, *g.pits, *([g.tank] if g.tank else [])]))
    beds = green.intersection(lot.difference(lot.buffer(-1.0, join_style="mitre")))
    beds = shapely.union_all([beds, common]).difference(paved)
    loose = green.difference(beds)
    d.area(loose, "PAVING", "#f3ead9")
    d.area(beds, "GREEN", "#cfe8c9", "#5b9a57", 0.13)
    d.area(paved, "PAVING", "#d5d8dc", SOFT, 0.18)
    d.area(job.foot, "PROPOSED", PALE, RED, 0.5)
    d.label(job.foot, [("BUILDING", 2.8, True)], "TEXT")
    for n, car in enumerate(g.cars, 1):
        d.line(car.exterior.coords[:-1], "PARKING", "#1259c3", 0.25, closed=True)
        d.label(car, [(f"P{n}", 2.0, False)], "PARKING", "#1259c3")
    for name, shapes in (("TANK", [g.tank] if g.tank else []), ("RWH", g.pits)):
        for p in shapes:
            d.area(p, "PAVING", "#ffffff", SOFT, 0.13)
            d.label(p, [(name, 1.6, False)], "TEXT", SOFT)
    for x, y in g.trees:
        crown = Point(x, y)
        d.area(crown.buffer(0.7), "TREES", "#7fbf7a", "#2f7d3a", 0.18, alpha=0.75)
        d.area(crown.buffer(0.12), "TREES", "#6b4a2b")
    d.line(lot.exterior.coords[:-1], "PLOT-LINE", LINE, 0.9, closed=True)
    x0, y0, x1, y1 = lot.bounds
    y = y0 - d.mm(7)
    share = max(x1 - x0, d.mm(110)) / 4
    left = (x0 + x1) / 2 - 2 * share
    for n, (color, name) in enumerate((("#d5d8dc", "PAVED"), ("#cfe8c9", "GREEN"),
                                       ("#f3ead9", "UNPAVED"), ("#7fbf7a", "NEW TREE"))):
        a = left + n * share
        d.area(box(a, y - d.mm(3), a + d.mm(5), y), "TEXT", color, SOFT, 0.13)
        d.text((a + d.mm(6.5), y - d.mm(1.5)), name, "TEXT", 2.0, align="left")
    _north(d, (x1 + d.mm(18), y1 - d.mm(6)), wish.look)
    _below(d, (x0 + x1) / 2, y - d.mm(12), "LANDSCAPE PLAN", f"Scale 1:{scale}")
    return _tight(d), {"open": open_.area, "paved": paved.area, "green": beds.area,
                       "loose": loose.area}


def _wall_and_gate(job: Job, g: Ground, scale: int = 0) -> Drawing:
    """The boundary wall and gate, asked for as a detail drawing."""
    side = job.site["base"]["sides"][job.site["base"]["wish"].roads[0] - 1]
    x0, x1 = float(side[:, 0].min()), float(side[:, 0].max())
    scale = scale or next(s for s in (50, 100, 200) if x1 - x0 + 3 < _room_on("A1", s)[0]
                          or s == 200)
    d = Drawing((0, 0, 1, 1), "Boundary wall", scale=scale)
    a, b = g.gate
    for p, q in ((x0, a), (b, x1)):
        if q - p > 0.05:
            d.area(box(p, 0, q, 1.5), "PROPOSED", "#ffffff", RED, 0.3)
            d.line([(p, 1.42), (q, 1.42)], "PROPOSED", RED, 0.18)
            for x in np.linspace(p, q, max(2, math.ceil((q - p) / 3) + 1)):
                x = min(max(x, p + 0.115), max(q - 0.115, p + 0.115))
                d.area(box(x - 0.115, 0, x + 0.115, 1.5), "PROPOSED", PALE, RED, 0.18)
    half = (a + b) / 2
    for p, q in ((a, half), (half, b)):
        d.line([(p + .03, .08), (q - .03, .08), (q - .03, 1.45), (p + .03, 1.45)], "A-DOOR",
               "#a3541a", 0.35, closed=True)
        for x in np.arange(p + 0.18, q - 0.1, 0.15):
            d.line([(x, 0.08), (x, 1.45)], "A-DOOR", "#a3541a", 0.13)
    d.line([(x0 - 0.5, 0), (x1 + 0.5, 0)], "TEXT", LINE, 0.6)
    d.dim((x0, 0), (x1, 0), -d.mm(8))
    d.dim((a, 1.5), (b, 1.5), d.mm(5))
    d.dim((x0, 0), (x0, 1.5), d.mm(6))
    _below(d, (x0 + x1) / 2, -d.mm(17), "ROAD SIDE WALL AND GATE", "Gate opens inwards"
           f"   Scale 1:{scale}")
    x = x1 + d.mm(26)
    for high, name in ((1.5, "ROAD SIDE"), (1.8, "OTHER SIDES")):
        d.area(box(x, -0.6, x + 0.23, high), "PROPOSED", PALE, RED, 0.35)
        d.area(box(x - 0.2, -0.75, x + 0.43, -0.6), "PROPOSED", "#dd6b6b", RED, 0.35)
        d.line([(x - 0.7, 0), (x, 0)], "TEXT", LINE, 0.5)
        d.line([(x + 0.23, 0), (x + 0.93, 0)], "TEXT", LINE, 0.5)
        d.dim((x, 0), (x, high), d.mm(5))
        d.text((x + 0.115, -0.75 - d.mm(4)), name, "TEXT", 1.8)
        x += d.mm(30)
    return _tight(d)


# --------------------------------------------------------------------------- #
# Form 6A and the list of papers
# --------------------------------------------------------------------------- #

OPEN = "to fill in"


def _form(job: Job, g: Ground, land_: dict, stilt_cars: int) -> list[dict]:
    lot, wish, base = job.lot.area, job.wish, job.site["base"]
    c, need = job.site["choice"], g.needs
    foot, fsi = job.foot.area, need["fsi"]
    gaps = _gaps(job)

    def sides(road: bool, real: bool) -> str:
        got = [(r, v if real else n) for r, n, v, *_ in gaps if (r == "road") == road]
        return ", ".join(("" if road else f"{r} ") + f"{v:.2f}" for r, v in got) + " m"

    common = c.common.area if c.common is not None else 0.0
    want = rules.common_plot(base["place"], lot, _height(job))[0]
    rows = [
        ["A.1", "Building-unit area, revenue record", "", OPEN],
        ["A.2", "Building-unit area, TP scheme record", "", OPEN],
        ["A.3", "Building-unit area, site condition", "", round(lot, 2)],
        ["B", "Deductions: roads, reservations, not in possession", "", OPEN],
        ["C", "Net area, if nothing is deducted", "", round(lot, 2)],
        ["13", "Common plot", round(want, 2), round(common, 2)],
        ["13.2", "Percolation wells or pits", need["wells"] or int(need["pit"]), len(g.pits)],
        ["13.3", "Trees", need["trees"], len(g.trees)],
        ["14", "Road side margin", sides(True, False), sides(True, True)],
        ["14.1", "Other margins", sides(False, False), sides(False, True)],
        ["14.2", "Total margin area", "", round(lot - foot - common, 2)],
        ["15", "Internal road", "", "none"],
        ["16", "Built-up area in the common plot and margins", 0,
         round(job.foot.difference(c.ground).area, 2)],
        ["17", "Total developable area, with chargeable FSI", "", round(base["most"] * lot, 2)],
        ["18", "Permissible FSI, base", base["base"], round(min(fsi / lot, base["base"]), 2)],
        ["18.1", "Permissible FSI with chargeable", base["most"],
         round(max(0.0, fsi / lot - base["base"]), 2)],
        ["18.2", "FSI utilised", "", round(fsi / lot, 2)],
        ["19", "Ground coverage, sq m and share", "", f"{foot:.2f} = {foot / lot:.0%}"]]
    out = [{"title": "Form 6A: land, margins and FSI", "rows": rows,
            "head": ["No.", "Title", "Required or allowed", "Proposed"]}]
    # Floor by floor.
    floors, paid, used = [], 0.0, 0.0
    if wish.stilt:
        floors.append(["21.2", "Hollow plinth, parking", "", round(foot, 2), 0.0, 0.0])
    for s in job.storeys:
        n, area = homes(s.plan)[0], counted(s.plan)
        over = max(0.0, used + area - base["base"] * lot) - paid
        used, paid = used + area, paid + over
        floors.append(["21.3" if s.name.startswith("GROUND") else "21.5", s.name.capitalize(), n,
                       round(built(s.plan), 2), round(area, 2), round(over, 2)])
    floors.append(["21.6", "Total", sum(f[2] or 0 for f in floors),
                   round(need["built"] + (foot if wish.stilt else 0), 2), round(fsi, 2),
                   round(max(0.0, fsi - base["base"] * lot), 2)])
    out.append({"title": "Form 6A: floors", "rows": floors, "head": [
        "No.", "Floor", "Homes", "Built-up area, sq m", "Counted in FSI, sq m",
        "Chargeable FSI, sq m"]})
    kind = {rules.HOUSE: ("20.1", "Dwelling"), rules.FLATS: ("20.1", "Dwelling"),
            rules.SHOPS: ("20.2", "Mercantile or business")}[wish.use]
    rows = [[kind[0], f"Proposed use: {kind[1]}", f"{need['built']:.2f} sq m built-up"]]
    kitchens, beds = (sum(v) for v in zip(*(homes(s.plan) for s in job.storeys)))
    if wish.use == rules.HOUSE and kitchens == 1 or wish.use == rules.HOUSE and len(
            {s.same for s in job.storeys}) == wish.floors:
        rows.append(["22", "Dwelling unit", f"1 home, {beds} BHK"])
    elif wish.use != rules.SHOPS:
        rows.append(["22", "Dwelling units by size", OPEN])
    for s in _distinct(job):
        rows.append(["23", f"Carpet area, {s.name.lower()}", f"{carpet(s.plan):.2f} sq m"])
    rows.append(["24", "Building height, without stilts, parapet and stair cabin",
                 f"{_height(job):.2f} m"])
    rows.append(["24", "Number of floors", ("stilts + " if wish.stilt else "") + str(wish.floors)])
    park = need["parking"]
    room = _stilt_room(job) if wish.stilt else 0.0
    beside = shapely.union_all([*g.cars, *g.drive]).area if g.cars else 0.0
    cars = len(g.cars) + stilt_cars
    if "cars" in park:
        rows += [["24.1", "Cars, parking required", park["cars"]],
                 ["24.2", "Cars, parking proposed", cars]]
    else:
        rows += [["24.1", "Parking area required", f"{park['area']:.2f} sq m, with "
                  f"{park['visitors']:.0%} for visitors"],
                 ["24.2", "Parking area proposed", f"{room + beside:.2f} sq m"],
                 ["25", "Car spaces shown", f"{cars}"], ["25", "Two-wheeler spaces", OPEN]]
    out.append({"title": "Form 6A: use, homes, height and parking", "rows": rows,
                "head": ["No.", "Title", "Proposed"]})
    out.append({"title": "Open areas", "head": ["Part", "sq m"], "rows": [
        ["Open space on the plot", round(land_["open"], 2)], ["Paved", round(land_["paved"], 2)],
        ["Green", round(land_["green"], 2)], ["Unpaved", round(land_["loose"], 2)]]})
    return [{"digits": 2, "drawn": True, **t} for t in out]


PAPERWORK = (
    "Proof of ownership: property register, record of rights or registered sale deed",
    "Certificate of the approved subdivision or layout, with area and measurements of the plot",
    "Copy of the sanctioned layout with its date and number",
    "Soil test report, for more than 3 floors or a frame structure",
    "Certified part plan and zoning certificate",
    "Form 5: application for development permission",
    "Forms 2 or 2A, 2B, 2C and 2D: undertakings of architect or engineer, structural engineer, "
    "clerk of works, and hazard safety",
    "Form 6A: area statement, filled in here as far as the plan tells",
    "Clearances (NOC) that apply, such as airport, fire or telecom lines",
    "Statement of the fees and the receipt of the scrutiny fee",
    "Photo identity of the owner, and a photo of the plot",
    "Specifications signed by the architect and the structural engineer")


def _table(d: Drawing, t: dict, x: float, y: float, wide: float) -> float:
    """A table drawn on the sheet itself. Returns where it ends."""
    size, mm = 2.3, d.mm(1)
    share = _columns(t, wide / mm)
    if len(share) > 2 and share[0] < 11:
        more, share[0] = 11 - share[0], 11
        share[max(range(len(share)), key=lambda i: share[i])] -= more
    d.text((x, y), t["title"].upper(), "TABLE", 3.0, align="left", bold=True)
    y -= 4 * mm
    top, edges = y, [x + mm * v for v in np.cumsum([0, *share])]
    for n, row in enumerate([t["head"], *t["rows"]]):
        cells = [wrap(f"{v:.2f}" if isinstance(v, float) else str(v), size, w - 3)
                 for v, w in zip(row, share)]
        tall = (4.0 * max(map(len, cells)) + 1.6) * mm
        if n == 0:
            d.area(box(x, y - tall, x + wide, y), "TABLE", "#e6eaf0")
        d.line([(x, y), (x + wide, y)], "TABLE", LINE, 0.13)
        for left, lines, w, v in zip(edges, cells, share, row):
            for i, text in enumerate(lines):
                at = y - (2.9 + 4.0 * i) * mm
                if isinstance(v, (int, float)) and n:
                    d.text((left + (w - 1.5) * mm, at), text, "TABLE", size, align="right")
                else:
                    d.text((left + 1.5 * mm, at), text, "TABLE", size, align="left",
                           color="#a86400" if text == OPEN else INK)
        y -= tall
    d.line([(x, y), (x + wide, y)], "TABLE", LINE, 0.13)
    for e in edges:
        d.line([(e, top), (e, y)], "TABLE", LINE, 0.13)
    return y


def _area_sheet(tables: list[dict]) -> Drawing:
    panes = []
    for group, wide in ((tables[:1], 128), (tables[1:], 128)):
        d = Drawing((0, 0, 1, 1), "Area", scale=100)
        y = 0.0
        for t in group:
            y = _table(d, t, 0, y, d.mm(wide)) - d.mm(9)
        panes.append(_tight(d))
    out = _board("Area statement, Form 6A", panes, 100, 9)
    out.tables, out.graph = tables, True
    return out


# --------------------------------------------------------------------------- #


def _distinct(job: Job) -> list[Storey]:
    """One storey for every different plan, the one it is drawn as."""
    seen, out = set(), []
    for s in job.storeys:
        if s.same not in seen:
            seen.add(s.same)
            out.append(s)
    return out


def _named(job: Job, s: Storey) -> str:
    alike = [v.name for v in job.storeys if v.same == s.same]
    if len(alike) == 1:
        return f"{alike[0]} PLAN"
    first, last = (v.removesuffix(" FLOOR") for v in (alike[0], alike[-1]))
    joint = "AND" if len(alike) == 2 else "TO"
    return f"{first} {joint} {last} FLOOR PLAN"


def plan_job(plans: list[Plan], wish: Wish) -> Job:
    comply._validate(wish)
    if rules.PLACES[wish.place].kind != "gujarat" or wish.use not in (
            rules.HOUSE, rules.FLATS, rules.SHOPS):
        raise DrawingError("Choose a Gujarat house, flats or shops for these approval drawings.")
    if any(not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0
           for v in (wish.front, wish.left) if v is not None):
        raise DrawingError("Give non-negative distances from the front and left edges.")
    if not plans or any(not p.rooms for p in plans):
        raise DrawingError("No closed rooms were found on this plan. Open it in Paper or PDF to "
                           "CAD and look at the walls first.")
    if wish.lot is None and not (wish.wide and wish.deep):
        raise DrawingError("Type the width and the depth of the plot.")
    storeys, asks = _stack(plans, wish)
    lot, roads = wish.lot, wish.roads
    if lot is None and roads:
        lot = land.typed(wish.wide, wish.deep)
    if lot is not None:  # turned so that its road lies at the bottom
        if not isinstance(lot, Polygon) or lot.is_empty or not lot.is_valid:
            raise DrawingError("Give a closed plot without crossing sides.")
        sides = land.sides(lot)
        roads = roads or (1 + min(range(len(sides)), key=lambda i: land.facing(sides[i])[1]),)
        if any(type(r) is not int or not 1 <= r <= len(sides) for r in roads):
            raise DrawingError("Choose the road sides by their numbers on the plot.")
        way = land.facing(sides[roads[0] - 1])
        turn = -90 - math.degrees(math.atan2(way[1], way[0]))
        if abs((turn + 180) % 360 - 180) > 1e-6:
            lot = affinity.rotate(lot, turn, origin=(0, 0))
        lot = affinity.translate(lot, -lot.bounds[0], -lot.bounds[1])
    ground = replace(wish, face="bottom", lot=lot, roads=roads)
    site = comply.stand(storeys[0].plan, ground, reduce_floors=False)
    x0, y0, _, _ = outline(storeys[0].plan).bounds
    lot = site["lot"]
    a, b = lot.bounds[0], lot.bounds[2]
    at = site["at"] or (max((a + b - site["size"][0]) / 2, a), site["choice"].margin.front)
    whole = outline(storeys[0].plan)

    def job(at) -> Job:
        move = at[0] - x0, at[1] - y0
        return Job(ground, storeys, site, affinity.translate(whole, *move), move, list(asks))

    if wish.front is not None or wish.left is not None:
        line = _road(job(at))
        mid = line + (wish.front if wish.front is not None else at[1] - line)
        edge = lot.intersection(LineString([(a - 1, mid), (b + 1, mid)]))
        if not edge.is_empty:
            placed = job((edge.bounds[0] + wish.left if wish.left is not None else at[0], mid))
            if lot.buffer(1e-7).covers(placed.foot):
                return placed
        raise DrawingError("Choose front and left distances that keep the building on the plot.")
    return _with_cars(job, at, site)


def _with_cars(job, at, site) -> Job:
    """The building where it stands, or moved inside its margins until the cars fit."""
    first, area = job(at), site["choice"].ground
    g = _ground(first)
    if site["at"] is None or not g.short:
        return first
    x0, y0, x1, y1 = first.foot.bounds
    ax, ay, bx, by = area.bounds
    line, best = _road(first), (g.short, _close(first), 0.0, first)
    zone = area.buffer(0.005)
    spots = {(round(x, 3), round(y, 3)) for x in (0, ax - x0, bx - x1)
             for y in (0, max(0.0, line + CAR[1] + 0.15 - y0), by - y1)}
    for x, y in sorted(spots, key=lambda v: math.hypot(*v)):
        if zone.covers(affinity.translate(first.foot, x, y)):
            other = job((at[0] + x, at[1] + y))
            rank = _ground(other).short, _close(other), math.hypot(x, y)
            if rank < best[:3]:
                best = *rank, other
    return best[3]


def _close(job: Job, least=1.0) -> int:
    """Windows and doors that look at a neighbour from less than a metre."""
    base = job.site["base"]
    sides = [LineString(s) for s, r in zip(base["sides"], base["roles"]) if r != "road"]
    edge, out = job.foot.exterior.buffer(0.05), 0
    for o in job.storeys[0].plan.openings:
        at = affinity.translate(o.shape, *job.move)
        if at.intersects(edge):
            near = min(sides, key=at.distance, default=None)
            out += near is not None and at.distance(near) < least - 0.005 and (
                LineString(shapely.shortest_line(at, near)).intersection(
                    job.foot.buffer(-0.3)).is_empty)
    return int(out)


def _key_plan(place: around.Place) -> Drawing:
    """The streets around at 1:8000, with landmarks."""
    reach = min(995.0, place.reach)
    frame = box(-reach, -reach, reach, reach)
    d = Drawing(frame.bounds, "Key plan", scale=8000, signs=list(SIGNS), colors={
        "BUILDINGS": 8, "ROADS": 9, "WATER": 5, "GREEN": 3, "SITE": 1, "RAILWAY": 7,
        "POWER LINES": 6, "PLACES": 1, "ROAD NAMES": 7, "NORTH": 7})
    analysis._map(d, place, frame)
    room = analysis._Room(d)
    d.area(Point(0, 0).buffer(d.mm(1.6)), "SITE", RED, "#ffffff", 0.25)
    room.put((0, -d.mm(4)), "SITE", "SITE", 3.0, color=RED, bold=True, keep=True)
    dots = []
    for _, name, shape in sorted(place.spots, key=lambda s: s[2].distance(Point(0, 0))):
        at = shape.centroid
        if name and frame.contains(at) and all(at.distance(o) > d.mm(3) for o in dots) and \
                room.put((at.x + d.mm(1.6), at.y), name, "PLACES", 1.8, align="left",
                         color="#7b2c1d"):
            dots.append(at)
            d.area(at.buffer(d.mm(0.9)), "PLACES", RED, "#ffffff", 0.13)
        if len(dots) == 30:
            break
    analysis._streets(room, place, frame, 1.9)
    analysis._north(d)
    d.notes += [analysis.MAPS, f"Site at {place.lat:.6f}, {place.lon:.6f}. Up is north."]
    return d


def make(plans: list[Plan], wish: Wish, place: around.Place | None = None) -> list[Drawing]:
    job = plan_job(plans, wish)
    g = _ground(job)
    different = _distinct(job)
    tags = _tags([s.plan for s in different])
    through = _through_stairs(job)
    side, y = through or (0, None)
    one, y, stairs = _section(job, side, y, "A", 100)
    other = 1 - side
    two, y2, _ = _section(job, other, None, "B", 100)
    cuts = [("A", side, y), ("B", other, y2)]
    site = _board("Site plan", [_site_plan(job, g)], _site_scale(job.lot, min(wish.road, 6.0)),
                  least="A2")
    green, land_ = _landscape(job, g)
    floors, cars = [], 0
    if job.wish.stilt:
        park, cars = _parking_plan(job, 100)
        floors.append(park)
    floors += [_floor(s.plan, _named(job, s), tags, 100, cuts if n == 0 else ())
               for n, s in enumerate(different)]
    floors.append(_terrace(job.storeys[-1].plan, 100))
    out = [site, _board("Floor plans", floors, 100)]
    views = [_elevation(job, n, 100) for n in range(4)]
    alone, both = _board("Elevations", views, 100), _board(
        "Elevations and sections", [*views, one, two], 100)
    out += [both] if both.paper in ("A3", "A2", alone.paper) else [
        alone, _board("Sections", [one, two], 100)]
    if green.scale == 100:
        out.append(_board("Landscape, boundary wall and gate",
                          [green, _wall_and_gate(job, g, 100)], 100))
    else:
        wall = _wall_and_gate(job, g)
        out += [_board("Landscape plan", [green], green.scale),
                _board("Boundary wall and gate", [wall], wall.scale)]
    out.append(_area_sheet(_form(job, g, land_, cars)))
    if place is not None:
        out.append(_key_plan(place))  # last: it is 2 km wide beside the others in CAD
    _checks(job, g, land_, out, stairs)
    _panels(job, out, different, tags, place is not None)
    return out


def _checks(job: Job, g: Ground, land_: dict, out: list[Drawing], stairs: bool) -> None:
    site, wish, base, need = out[0], job.wish, job.site["base"], g.needs
    place, lot = base["place"], job.lot.area
    done = {i.key: i for i in job.site["issues"]}
    fsi = need["fsi"] / lot
    site.check(need["fsi"] <= base["most"] * lot + 1e-7,
               f"FSI {fsi:.5g}. {base['base']:g} comes with the plot, {base['most']:g} is the most",
               f"{base['fsi_clause']}. Stairs and lifts are not counted")
    if need["fsi"] > base["base"] * lot + 1e-7:
        site.check(None, f"{need['fsi'] - base['base'] * lot:.2f} sq m of FSI must be bought",
                   base["fsi_clause"])
    high = _height(job)
    site.check(high <= base["limit"] + 1e-6, f"{high:.2f} m high, {base['limit']:g} m is the most "
               "on this road", base["limit_clause"])
    for role, least, real, *_ in _gaps(job):
        if least > 0:
            name = "Road side" if role == "road" else role.capitalize()
            value = f"{real:.3f}" if 1e-7 < least - real < 0.005 else f"{real:.2f}"
            site.check(real >= least - 1e-7, f"{name} margin {value} m, {least:.2f} m is "
                       "needed", job.site["choice"].margin.clause)
    common = job.site["choice"].common
    if common is not None and not job.site["choice"].ground.buffer(1e-7).covers(job.foot):
        gap = 6.0 if high > 25 else 3.0
        if job.foot.distance(common) < gap - 1e-7:
            site.check(False, f"Keep {gap:g} m between the building and common plot",
                       "Check the proposed position against the building line")
    for s in _distinct(job)[1:]:
        upper = affinity.translate(outline(s.plan), *job.move)
        if not job.lot.buffer(1e-7).covers(upper):
            site.check(False, f"The {s.name.lower()} extends beyond the plot",
                       "Check the alignment of the floors and the plot boundary")
        elif not job.site["choice"].ground.buffer(1e-7).covers(upper):
            site.check(None, f"The {s.name.lower()} extends beyond the building line",
                       "Ask the architect to check the projection and margins")
    for key in ("margin", "common"):
        if key in done:
            site.check(False, done[key].text, done[key].why)
    use = rules.use_check(place, wish.use, wish.road, wish.zone)
    if use:
        site.check(*use)
    park = need["parking"]
    if "cars" in park:
        cars = len(g.cars) + g.stilt_cars
        site.check(cars >= park["cars"], f"{cars} car space"
                   f"{'' if cars == 1 else 's'} of 2.5 x 5.5 m, {park['cars']} "
                   f"{'is' if park['cars'] == 1 else 'are'} needed" if park["cars"] else
                   "No car space is needed", park["clause"])
    else:
        have = (_stilt_room(job) if wish.stilt else 0.0) + (
            shapely.union_all([*g.cars, *g.drive]).area if g.cars else 0.0)
        site.check(have >= park["area"] - 1e-7, f"Parking of {have:.2f} sq m, {park['area']:.2f} "
                   "sq m is needed", park["clause"])
    site.check(len(g.trees) >= need["trees"], f"{len(g.trees)} trees, {need['trees']} are needed",
               "CGDCR, tree plantation: 3 for every 200 sq m")
    if need["wells"] or need["pit"]:
        site.check(len(g.pits) >= max(1, need["wells"]), "Rainwater percolation "
                   + ("well" if need["wells"] else "pit"), "CGDCR 25.2")
    share = land_["paved"] / max(land_["open"], 1e-9)
    site.check(share <= 0.5, f"{share:.0%} of the open space is paved, 50% is the most",
               "CGDCR, paving in building unit")
    close = _close(job)
    if close:
        site.check(None, f"{close} window{'s' if close > 1 else ''} or doors look at a neighbour "
                   "from less than 1 m", "Turn the plan or move the building")
    for text in g.missing:
        if "trees" not in text and "car spaces" not in text and "percolation" not in text:
            site.check(None, text)
    wrong, incomplete = {}, False
    plans = next(d for d in out if d.name == "Floor plans")
    for s in _distinct(job):
        for i in comply.check(s.plan, wish)[0]:
            if i.law:
                wrong.setdefault((i.text, i.why), s.name.lower())
            elif i.key == "steps":
                incomplete = True
                plans.check(None, f"{s.name.capitalize()}: {i.text}", i.why)
    for (text, why), where in wrong.items():
        plans.check(False, f"{where.capitalize()}: {text}", why)
    if wrong:
        site.check(False, f"The floor plans break {len(wrong)} rule{'s' if len(wrong) > 1 else ''}"
                   ". See the sheet Floor plans, and correct them with the Rule check", "CGDCR 13")
    elif not incomplete:
        plans.check(True, "No breach found in the measured rooms and openings", "CGDCR 13")
    cut = next(d for d in out if "ections" in d.name)
    if not stairs and wish.floors > 1:
        cut.check(None, "The steps could not be drawn in the section. The plan must show the "
                     "whole stair", "Schedule 4a asks for a section through the stair")
    elif stairs:
        cut.check(True, "Section A-A runs through the stair", "Schedule 4a, 4e")
    for text in job.asks:
        site.check(None, text)


def _panels(job: Job, out: list[Drawing], different: list[Storey], tags: dict, mapped) -> None:
    wish, site = job.wish, out[0]
    plans = next(d for d in out if d.name == "Floor plans")
    place = job.site["base"]["place"]
    facts = [["Plot", wish.number or OPEN], ["Owner", wish.owner or OPEN],
             ["Architect or engineer", wish.by or OPEN], ["Authority", place.name],
             ["Zone", wish.zone], ["Plot area", f"{job.lot.area:.2f} sq m"]]
    for d in out:
        d.table("Project", None, facts)
    names = {"door": "Door", "window": "Window", "small": "Ventilator"}
    count: dict[str, int] = {}
    for s in job.storeys:
        for o in s.plan.openings:
            count[tags[_size(o)]] = count.get(tags[_size(o)], 0) + 1
    high = {"door": "2.10", "window": f"{wish.glass:.2f}", "small": "0.60"}
    plans.table("Doors and windows", ["Mark", "Kind", "Width, m", "Height, m", "Number"],
                [[tag, names[k], f"{w:.3f}", high[k], count[tag]]
                 for (k, w), tag in tags.items()])
    site.table("Colours, Schedule 5", None, [
        ["Thick black", "Plot line"], ["Thick dotted black", "Permissible building line"],
        ["Green", "Existing street"], ["Red", "Proposed work"],
        ["Red dotted", "Drainage and sewerage"], ["Thin dotted black", "Water supply"]])
    site.table("Still to add by you", None, [
        [t] for t in (*(() if mapped else ("Key plan at 1:8000: type the place on the map",)),
                      "Numbers of the adjoining plots, and buildings on them",
                      "Existing trees, wells, lines and buildings on the plot",
                      "Level of the plot and street against the datum", "Sizes and slope of the "
                      "drains, and the place and level of the outfall",
                      "Steps and ramp at the entrance",
                      "Structure: columns, "
                      "beams, slabs and footings by the structural engineer")])
    site.tables.append({"title": "Papers for the application, Schedule 4a", "digits": 0,
                        "head": None, "rows": [[t] for t in PAPERWORK]})
    site.notes += [*dict.fromkeys(n for s in different for n in s.plan.notes),
                   f"Rules: {place.code}. Newer changes are not in it. The authority decides.",
                   "Drains, water line, tank, percolation and trees are placed by the software as "
                   "a proposal. The engineer must confirm them.",
                   "For the online system take the file For the online portal. It has the closed "
                   "outlines and layer names that AutoDCR reads."]
    plans.notes += [f"Assumed: doors 2.1 m and windows {wish.glass:g} m high. The plan shows no "
                     "heights."]
    for d in out:
        if "levations" not in d.name and d.name != "Sections":
            continue
        d.notes += [f"Assumed: plinth {plots.PLINTH:g} m, slab {SLAB * 1000:g} mm, parapet "
                     f"{PARAPET:g} m, stair cabin {CABIN:g} m, windows from 0.9 to "
                     f"{0.9 + wish.glass:g} m, ventilators from 1.5 to 2.1 m. "
                    "Measured from the ground of the plot."]
    green = next(d for d in out if d.name.startswith("Landscape"))
    green.notes += ["Trees: shade-giving, from Schedule 24. The green strip is a proposal."]
    wall = next(d for d in out if "wall" in d.name)
    wall.notes += ["Most height by the rules: 1.5 m to the road and 1.8 m on the other sides, "
                     "from the crown of the road."]
    form = next(d for d in out if "Form 6A" in d.name)
    form.notes += [f"“{OPEN}” cannot be read from a drawing. Fill it from the land papers."]
