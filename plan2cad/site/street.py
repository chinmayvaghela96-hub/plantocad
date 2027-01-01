"""A street for a given width: who gets how much, by the Indian Roads Congress codes."""

from dataclasses import dataclass

import numpy as np
from shapely.geometry import Point, Polygon, box

from ..cad_export import _Solid
from ..model import DrawingError
from ..pdf_writer import text_width
from .drawing import Drawing

FOOT = {"homes": 1.8, "shops": 2.5, "busy": 4.0}  # IRC 86 table 5.1 and IRC 103
LANE, KERB, FALL = 3.5, 0.15, 0.02
PIECE = 40.0  # metres of street in plan and in 3D
LOOK = {  # colour in plan and section, height over the road edge
    "Footpath": ("#d9cfc0", KERB), "Trees and lights": ("#a9c98f", KERB),
    "Cycle track": ("#d99a86", 0.1), "Parking": ("#c3c9d1", 0.0),
    "Carriageway": ("#8b929b", 0.0), "Median": ("#a9c98f", KERB), "Service road": ("#9aa1aa", 0.0),
    "Shared street": ("#c9c4ba", 0.0),
}
COLORS = {"STREET": 7, "MARKING": 7, "GROUND": 7, "TREE": 3, "PEOPLE": 8, "VEHICLE": 8,
          "DIMENSIONS": 8, "TEXT": 7, "BOUNDARY": 1}


@dataclass
class Wish:
    wide: float = 30.0
    use: str = "homes"
    lanes: int = 0  # each way, 0: by the width
    cycle: str = "auto"
    parking: str = "auto"


@dataclass
class Part:
    name: str
    least: float
    good: float
    most: float
    width: float = 0.0
    lanes: int = 0
    way: int = 0  # -1 left half, drives away from you; 1 right half, comes towards you


def _foot(wish: Wish) -> float:
    """Clear width of a footpath. Streets below 10 m may have a narrower one."""
    return 1.5 if wish.wide < 10 and wish.use == "homes" else FOOT[wish.use]


def _parts(wish: Wish, lanes: int, cycle: bool, parking: bool, trees: bool,
           service: bool = False) -> list[Part]:
    foot = _foot(wish)
    side = [Part("Footpath", foot, foot + 1.0, foot + 2.5)]
    if cycle:
        side.append(Part("Cycle track", 2.0, 2.5, 3.0))
    if trees:
        side.append(Part("Trees and lights", 1.0, 1.8, 99))
    if parking:
        side.append(Part("Parking", 2.0, 2.5, 2.5))
    if service:
        side += [Part("Service road", 4.5, 5.5, 6.0), Part("Trees and lights", 1.2, 2.0, 99)]
    if lanes == 1:
        middle = [Part("Carriageway", 5.5 if wish.wide < 12 else 2 * 3.0, 2 * LANE, 7.5, lanes=1)]
    else:
        road = lanes * LANE
        middle = [Part("Carriageway", road, road, road + 0.5, lanes=lanes, way=-1),
                  Part("Median", 1.2, 2.0, 6.0),
                  Part("Carriageway", road, road, road + 0.5, lanes=lanes, way=1)]
    return side + middle + [Part(**vars(p)) for p in reversed(side)]


def solve(wish: Wish) -> tuple[list[Part], list[str]]:
    """The fullest street that fits. What does not fit is left out in a fixed order."""
    w = wish.wide
    if not isinstance(w, (int, float)) or not 3 <= w <= 150:  # site.api.street_tool
        raise DrawingError("Give a street width from 3 to 150 m.")
    if (wish.use not in FOOT or not isinstance(wish.lanes, int) or wish.lanes < 0
            or {wish.cycle, wish.parking} - {"auto", "yes", "no"}):
        raise DrawingError("Choose the street use, lanes, cycle tracks and parking from the lists.")
    usual = 3 if w >= 45 else 2 if w >= 24 else 1
    lanes = wish.lanes or usual
    left = []
    cycles = [wish.cycle == "yes"] if wish.cycle != "auto" else [True, False]
    parkings = [wish.parking == "yes"] if wish.parking != "auto" else (
        [False] if lanes == 3 else [True, False])
    if lanes == 3 and wish.parking != "yes":
        parts = _parts(wish, 3, wish.cycle != "no", False, True, True)
        if sum(p.good for p in parts) <= w + 1e-9:
            return _fill(parts, w), left
    for trees in (True, False):
        for cycle in cycles:
            for parking in parkings:
                parts = _parts(wish, lanes, cycle, parking, trees)
                if sum(p.least for p in parts) <= w + 1e-9:
                    if not trees:
                        left.append("There is no room for trees")
                    if not cycle and wish.cycle == "auto":
                        left.append("There is no room for cycle tracks. Cycles share the road")
                    if not parking and wish.parking == "auto" and lanes < 3:
                        left.append("There is no room for parking")
                    return _fill(parts, w), left
    if wish.lanes or wish.cycle == "yes" or wish.parking == "yes":
        raise DrawingError("This does not fit in the width. Take fewer lanes, or leave out the "
                           "cycle track or the parking.")
    return [Part("Shared street", w, w, w, w)], [
        "Too narrow for footpaths beside a road. People and slow vehicles share the street"]


def _fill(parts: list[Part], wide: float) -> list[Part]:
    for p in parts:
        p.width = p.least
    for goal in ("good", "most"):
        spare = wide - sum(p.width for p in parts)
        room = [max(0.0, getattr(p, goal) - p.width) for p in parts]
        if goal == "most":  # what is left goes to people and trees first, a road stays a road
            foot = [i for i, p in enumerate(parts) if p.name == "Footpath"]
            green = [i for i, p in enumerate(parts) if p.name in ("Trees and lights", "Median")]
            room = [min(r, spare) if i in foot + green else 0.0 for i, r in enumerate(room)]
        share = min(1.0, spare / sum(room)) if sum(room) > 0 else 0.0
        for p, r in zip(parts, room):
            p.width += r * share
    for p in parts:
        p.width = np.floor(p.width / 0.05 + 1e-6) * 0.05
    spare = wide - sum(p.width for p in parts)
    foot = [p for p in parts if p.name == ("Trees and lights" if spare > 1 else "Footpath")] or [
        p for p in parts if p.name == "Footpath"]
    for p in foot:
        p.width += spare / len(foot)
    for p in parts:
        p.width = round(float(p.width), 4)
    return parts


def _ground(parts: list[Part]) -> list[np.ndarray]:
    """The surface of every part, from its left to its right end."""
    x, out = 0.0, []
    for p in parts:
        a, b = x, x + p.width
        x = b
        h = LOOK[p.name][1]
        if p.name in ("Carriageway", "Shared street"):
            if p.way:  # falls to the outer edge
                rise = FALL * p.width
                pts = [(a, 0.0), (b, rise)] if p.way < 0 else [(a, rise), (b, 0.0)]
            else:
                pts = [(a, 0.0), ((a + b) / 2, FALL * p.width / 2), (b, 0.0)]
        elif p.name == "Median":
            low = FALL * next(q.width for q in parts if q.way)
            pts = [(a, low + h), (b, low + h)]
        else:
            pts = [(a, h), (b, h)]
        out.append(np.array(pts))
    return out


def draw(wish: Wish) -> Drawing:
    parts, left = solve(wish)
    w = wish.wide
    ground = _ground(parts)
    length = min(PIECE, max(18.0, 0.7 * w))
    tall = 9.0 if w > 9 else 5.0
    plan = -0.2 * max(w, 25) - 4 - length  # where the plan begins, below the section
    pad = 0.05 * max(w, 25)
    out = Drawing((-pad - 2, plan - pad, w + pad + 2, tall + pad), f"Street of {w:g} m",
                  colors=COLORS)
    _section(out, parts, ground, tall)
    _plan(out, parts, plan, length)
    _judge(out, parts, wish, left)
    _tables(out, parts, wish)
    _model(out, parts, ground)
    out.notes += ["Widths by IRC 86 (2018), IRC 103 (2012) and IRC SP 118 (2018). Junctions, bus "
                  "stops, pipes and the ground on site still need a design."]
    return out


def _middles(parts):
    x = 0.0
    for p in parts:
        yield p, x, x + p.width
        x += p.width


def _section(out: Drawing, parts, ground, tall) -> None:
    base = -0.45
    for (p, a, b), g in zip(_middles(parts), ground):
        out.area(Polygon([*g, (b, base), (a, base)]), "STREET", LOOK[p.name][0], "#4c5866", 0.13)
    out.line(np.concatenate(ground), "GROUND", width=0.5)
    for x in (0.0, parts and sum(p.width for p in parts)):
        out.line([(x, base - 0.3), (x, tall)], "BOUNDARY", "#b3261e", 0.18, dash=True)
    y, deep = base - out.mm(5), 9.0
    for p, a, b in _middles(parts):
        out.dim((a, y), (b, y), 0.0, _size(b - a))
        room = 0.92 * (b - a) / out.mm(1)
        words = p.name.upper().split(" ") if p.name != "Trees and lights" else ["TREES,", "LIGHTS"]
        if text_width(p.name.upper(), 2.0) < room:
            words = [p.name.upper()]
        size = min(2.0, 2.0 * room / max(text_width(t, 2.0) for t in words))
        if size < 1.3:
            long = text_width(p.name.upper(), 1.6)
            deep = max(deep, 6 + long)
            out.text(((a + b) / 2, y - out.mm(4 + long / 2)), p.name.upper(), "TEXT", 1.6, 90)
            continue
        for n, word in enumerate(words):
            out.text(((a + b) / 2, y - out.mm(5 + 2.6 * n)), word, "TEXT", size)
    y -= out.mm(deep + 4)
    total = sum(p.width for p in parts)
    out.dim((0, y), (total, y), 0.0, size=2.6)
    out.text((total / 2, tall + out.mm(4)), f"SECTION, {total:.2f} m WIDE", "TEXT", 3, bold=True)
    for (p, a, b), g in zip(_middles(parts), ground):
        mid, h = (a + b) / 2, float(np.interp((a + b) / 2, g[:, 0], g[:, 1]))
        if p.name == "Footpath":
            for x in np.linspace(a, b, 2 + max(1, int((b - a) / 1.6)))[1:-1]:
                _person(out, x, h)
        elif p.name == "Trees and lights":
            _tree(out, mid, h, min(1.9, 0.9 * p.width + 0.6), 6.2)
        elif p.name == "Median":
            _tree(out, mid, h, min(1.3, 0.5 * p.width), 3.0)
        elif p.name == "Cycle track":
            _cycle(out, mid, h)
        elif p.name in ("Parking", "Service road"):
            _car(out, mid, h)
        elif p.name == "Carriageway":
            count = max(1, p.lanes * (1 if p.way else 2))
            for n in range(count):
                x = a + (n + 0.5) * p.width / count
                y0 = float(np.interp(x, g[:, 0], g[:, 1]))
                (_bus if p.way and n == (0 if p.way < 0 else count - 1) else _car)(out, x, y0)
        else:
            _person(out, mid - 0.8, h)
            _cycle(out, mid + 0.9, h)


def _size(v: float) -> str:
    text = f"{v:.3f}"
    return text[:-1] if text.endswith("0") else text


def _person(out, x, y) -> None:
    out.area(Point(x, y + 1.6).buffer(0.13, quad_segs=6), "PEOPLE", "#4c5866")
    out.area(Polygon([(x - 0.22, y + 1.42), (x + 0.22, y + 1.42), (x + 0.17, y + 0.8),
                      (x + 0.13, y), (x + 0.02, y), (x, y + 0.7), (x - 0.02, y), (x - 0.13, y),
                      (x - 0.17, y + 0.8)]), "PEOPLE", "#4c5866")


def _cycle(out, x, y) -> None:
    out.area(box(x - 0.03, y, x + 0.03, y + 0.7), "PEOPLE", "#1d2733")
    out.line([(x - 0.28, y + 1.05), (x + 0.28, y + 1.05)], "PEOPLE", "#1d2733", 0.25)
    _person(out, x, y + 0.25)


def _tree(out, x, y, r, high) -> None:
    out.area(box(x - 0.09, y, x + 0.09, y + high - 1.4 * r), "TREE", "#7a5c3a")
    crown = Point(x, y + high - r).buffer(r)
    for dx, dy, k in ((-0.55, -0.25, 0.7), (0.55, -0.2, 0.7), (0.1, 0.45, 0.75)):
        crown = crown.union(Point(x + dx * r, y + high - r + dy * r).buffer(k * r))
    out.area(crown.simplify(0.02), "TREE", "#7fae66", "#4f7f3a", 0.13, 0.85)


def _car(out, x, y) -> None:
    out.area(Polygon([(x - 0.85, y + 0.25), (x + 0.85, y + 0.25), (x + 0.87, y + 0.85),
                      (x + 0.62, y + 1.45), (x - 0.62, y + 1.45), (x - 0.87, y + 0.85)]),
             "VEHICLE", "#dfe6ee", "#4c5866", 0.18)
    out.area(Polygon([(x - 0.7, y + 0.88), (x + 0.7, y + 0.88), (x + 0.54, y + 1.36),
                      (x - 0.54, y + 1.36)]), "VEHICLE", "#9db4c9")
    for s in (-1, 1):
        out.area(box(x + s * 0.72 - 0.11, y, x + s * 0.72 + 0.11, y + 0.45), "VEHICLE", "#1d2733")


def _bus(out, x, y) -> None:
    out.area(box(x - 1.2, y + 0.35, x + 1.2, y + 3.1), "VEHICLE", "#f0d9a0", "#4c5866", 0.18)
    out.area(box(x - 1.05, y + 1.3, x + 1.05, y + 2.6), "VEHICLE", "#9db4c9")
    for s in (-1, 1):
        out.area(box(x + s * 0.95 - 0.15, y, x + s * 0.95 + 0.15, y + 0.5), "VEHICLE", "#1d2733")


def _plan(out: Drawing, parts, y0, length) -> None:
    y1 = y0 + length
    for p, a, b in _middles(parts):
        out.area(box(a, y0, b, y1), "STREET", LOOK[p.name][0], "#4c5866", 0.18)
    for p, a, b in _middles(parts):
        mid = (a + b) / 2
        if p.name in ("Trees and lights", "Median"):
            r = min(1.6, 0.55 * p.width + 0.4)
            for y in np.arange(y0 + 4, y1 - 1, 8.0):
                out.area(Point(mid, y).buffer(r, quad_segs=6), "TREE", "#7fae66", "#4f7f3a", 0.13,
                         0.8)
        elif p.name == "Parking":
            for y in np.arange(y0, y1 + 0.01, 6.0):
                out.line([(a, y), (b, y)], "MARKING", "#ffffff", 0.3)
        elif p.name == "Cycle track":
            for y in np.arange(y0 + 5, y1 - 2, 10.0):
                s = -1 if mid > sum(q.width for q in parts) / 2 else 1  # on the left, away
                out.line([(mid, y - s), (mid, y + s)], "MARKING", "#ffffff", 0.4)
                out.line([(mid - 0.35, y + 0.4 * s), (mid, y + s), (mid + 0.35, y + 0.4 * s)],
                         "MARKING", "#ffffff", 0.4)
        elif p.name == "Carriageway":
            count = p.lanes * (1 if p.way else 2)
            for n in range(1, count):
                x = a + n * p.width / count
                for y in np.arange(y0 + 1, y1 - 2, 6.0):  # IRC 35: 3 m line, 3 m gap
                    out.line([(x, y), (x, min(y + 3, y1))], "MARKING", "#ffffff", 0.4)
            for n in range(count):
                x = a + (n + 0.5) * p.width / count
                s = -p.way or (-1 if n else 1)
                for y in np.arange(y0 + 9, y1 - 4, 20.0):
                    out.area(Polygon([(x - 0.08, y - 2 * s), (x + 0.08, y - 2 * s),
                                      (x + 0.08, y + 0.7 * s), (x + 0.32, y + 0.7 * s),
                                      (x, y + 2.2 * s), (x - 0.32, y + 0.7 * s),
                                      (x - 0.08, y + 0.7 * s)]), "MARKING", "#ffffff")
    out.text((sum(p.width for p in parts) / 2, y0 - out.mm(5)), f"PLAN, {length:.0f} m LONG PIECE",
             "TEXT", 3, bold=True)


def _judge(out: Drawing, parts, wish: Wish, left) -> None:
    def size(name):
        return min((p.width for p in parts if p.name == name), default=0.0)

    total = sum(p.width for p in parts)
    out.check(abs(total - wish.wide) < 1e-3, f"The parts add up to {total:.2f} m")
    foot = size("Footpath")
    if foot:
        out.check(foot >= _foot(wish) - 1e-6,
                  f"Footpath {foot:.2f} m. {_foot(wish):g} m must stay clear", "IRC 103")
    if size("Cycle track"):
        out.check(True, f"Cycle track {size('Cycle track'):.2f} m each side. 2.0 m is needed",
                  "IRC 86, clause 5.2")
    roads = [p for p in parts if p.name == "Carriageway"]
    for p in roads[:1]:
        need = p.lanes * LANE if p.way else 5.5
        name = f"{p.lanes} lanes each way, {p.width:.2f} m" if p.way else \
            f"One lane each way, {p.width:.2f} m together"
        out.check(p.width >= need - 1e-6, f"{name}. {need:g} m is needed", "IRC 86, table 5.5")
        if not p.way and p.width < 7:
            out.check(None, "Below 7.0 m two buses cannot pass at speed", "IRC 86, table 5.5")
    if size("Median"):
        out.check(True, f"Median {size('Median'):.2f} m. 1.2 m is needed", "IRC 86, clause 5.6")
    if wish.parking == "yes" and roads and roads[0].lanes == 3:
        out.check(False, "Parking does not belong on a main road", "IRC SP 118")
    for text in left:
        out.check(None, text)


def _tables(out: Drawing, parts, wish: Wish) -> None:
    out.table("Widths, m", None, [[p.name, round(p.width, 3)] for p in parts]
              + [["Total", round(sum(p.width for p in parts), 3)]], digits=3)
    people = sum(p.width for p in parts if p.name in ("Footpath", "Cycle track", "Shared street"))
    motor = sum(p.width for p in parts if p.name in (
        "Carriageway", "Parking", "Service road"))
    out.table("Who gets the street", None, [
        ["Walking and cycling", f"{100 * people / wish.wide:.0f}%"],
        ["Cars, buses, parking", f"{100 * motor / wish.wide:.0f}%"],
        ["Trees", f"{100 * (1 - (people + motor) / wish.wide):.0f}%"]])

    def area(name):
        return round(1000 * sum(p.width for p in parts if p.name == name), 0)

    rows = [[f"{name}, sq m", area(name)] for name in LOOK if area(name)]
    steps = sum(abs(LOOK[a.name][1] - LOOK[b.name][1]) > 0.06 for a, b in zip(parts, parts[1:]))
    trees = sum(1000 / 8 for p in parts if p.name in ("Trees and lights", "Median")
                and p.width >= 1.0)
    lanes = sum(max(0, p.lanes * (1 if p.way else 2) - 1) for p in parts if p.lanes)
    rows += [["Kerb, m", 1000.0 * steps]] if steps else []
    rows += [["Trees, one every 8 m", int(trees)]] if trees else []
    rows += [["Lane line 3 m on, 3 m off, m of paint", 500.0 * lanes]] if lanes else []
    out.table("For 1 km of this street", None, rows)


def _model(out: Drawing, parts, ground) -> None:
    out.materials = {f"p{n}": (*(int(LOOK[name][0][i:i + 2], 16) / 255 for i in (1, 3, 5)), 1.0)
                     for n, name in enumerate(LOOK)}
    out.materials |= {"leaf": (0.45, 0.63, 0.36, 1.0), "trunk": (0.48, 0.36, 0.23, 1.0),
                      "car": (0.80, 0.84, 0.88, 1.0), "bus": (0.94, 0.80, 0.50, 1.0),
                      "line": (0.97, 0.97, 0.97, 1.0)}
    solids = []
    for (p, a, b), g in zip(_middles(parts), ground):
        n = list(LOOK).index(p.name)
        solids.append(_Solid(p.name, f"p{n}", Polygon([*g, (b, -0.45), (a, -0.45)]), 0.0, PIECE,
                             "Model", upright=True))
        mid, h = (a + b) / 2, float(np.interp((a + b) / 2, g[:, 0], g[:, 1]))
        if p.name in ("Trees and lights", "Median") and p.width >= 1.0:
            big = p.name != "Median"
            r, high = (min(1.8, 0.9 * p.width + 0.5), 6.2) if big else (min(1.2, 0.5 * p.width), 3)
            for y in np.arange(4, PIECE, 8.0):
                trunk = Point(mid, y).buffer(0.12, quad_segs=2)
                solids.append(_Solid("Tree", "trunk", trunk, h, h + high - 1.6 * r, "Model"))
                for k, low in ((0.75, 1.7), (1.0, 1.2), (0.65, 0.5)):
                    solids.append(_Solid("Tree", "leaf", Point(mid, y).buffer(k * r, quad_segs=3),
                                         h + high - low * r - 0.02, h + high - (low - 0.55) * r,
                                         "Model"))
        if p.name == "Parking":
            for y in np.arange(5, PIECE - 2, 12.0):
                solids += _box_car(mid, y, h)
        if p.name == "Service road":
            solids += _box_car(mid, 16, h)
        if p.name == "Carriageway":
            count = p.lanes * (1 if p.way else 2)
            for k in range(count):
                x = a + (k + 0.5) * p.width / count
                z = float(np.interp(x, g[:, 0], g[:, 1])) + 0.03
                if p.way and k == (0 if p.way < 0 else count - 1):
                    solids.append(_Solid("Bus", "bus", box(x - 1.25, 12, x + 1.25, 23), z + 0.3,
                                         z + 3.1, "Model"))
                else:
                    solids += _box_car(x, 7 + 11 * ((k * 2 + (p.way > 0)) % 3), z)
                if k:
                    e = a + k * p.width / count
                    z = float(np.interp(e, g[:, 0], g[:, 1])) + FALL * 0.06
                    solids += [_Solid("Line", "line", box(e - 0.06, y, e + 0.06, y + 3), z - 0.02,
                                      z + 0.02, "Model") for y in np.arange(1.5, PIECE - 3, 6.0)]
    out.solids = solids


def _box_car(x, y, z) -> list[_Solid]:
    return [_Solid("Car", "car", box(x - 0.86, y - 2.1, x + 0.86, y + 2.1), z + 0.25, z + 0.85,
                   "Model"),
            _Solid("Car", "car", box(x - 0.72, y - 1.2, x + 0.72, y + 1.1), z + 0.85, z + 1.45,
                   "Model")]
