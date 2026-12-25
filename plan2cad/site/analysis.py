"""Site analysis: five sheets about a place, made from free maps and simple geometry."""

import math
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box

from .. import safe
from ..cad_export import _Solid
from ..pdf_writer import text_width
from . import around, rules, sun, survey
from .around import Place
from .drawing import INK, SOFT, Drawing

ROUND = 500  # metres shown to each side
CLOSE = 80
MASS = 200  # neighbours in 3D
WAYS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")
WORDS = {"N": "north", "NE": "north east", "E": "east", "SE": "south east", "S": "south",
         "SW": "south west", "W": "west", "NW": "north west"}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
RED, WATER, GREEN = "#c8372d", "#9cc7ea", "#cfe5c4"
RUNOFF = 0.8  # of the rain on a hard roof reaches the tank
MAPS = "Map: © OpenStreetMap contributors, ODbL. Something new or small may be missing on it."


@dataclass(frozen=True)
class Wish:
    x: float = 0.0  # the plot from the middle of the map
    y: float = 0.0
    wide: float = 20.0
    deep: float = 25.0
    turn: float | None = None  # degrees; by the nearest road if not given
    floors: float = 2  # of buildings whose height is not on the map


def make(place: Place, wish: Wish) -> list[Drawing]:
    place = replace(place, buildings=[b if b.known else replace(
        b, high=wish.floors * around.FLOOR) for b in place.buildings])
    plot, road = stand(place, wish)
    near = [b for b in place.buildings if b.shape.intersection(plot).area < 0.5 * b.shape.area]
    gone = len(place.buildings) - len(near)
    place = replace(place, buildings=near, weather=_lifted(place, plot))
    out = [_surroundings(place, plot, road), _shadows(place, plot, gone, wish.floors)]
    if place.weather:
        out += [_sun(place), _climate(place)]
    else:
        out.append(_sun(place))
    if place.ground is not None:
        out.append(_ground(place, plot))
    if place.late:
        out[0].check(None, f"The {' and '.join(place.late)} did not come from the free server",
                     "Press Show again in a minute")
    x, y = plot.centroid.coords[0]
    for d in out:
        d.more |= {"plot": [round(x, 2), round(y, 2)]}
    return out


def _lifted(place: Place, plot: Polygon) -> dict | None:
    """In hills the weather is that of a wide area, higher or lower than the plot: 6.5 degrees
    for every 1000 m."""
    w = place.weather
    if not w or place.ground is None or "level" not in w:
        return w
    more = 0.0065 * (w["level"] - _level(place.ground, *plot.centroid.coords[0]))
    if abs(more) < 1:
        return w
    return w | {"lifted": round(more, 1)} | {
        k: [round(v + more, 1) for v in w[k]] for k in ("warm", "high", "low")}


def stand(place: Place, wish: Wish) -> tuple[Polygon, around.Way | None]:
    """The plot, with its front along the nearest road and not lying on it."""
    here = Point(wish.x, wish.y)
    drive = [w for w in place.roads if w.kind not in (
        "footway", "path", "cycleway", "steps", "track", "pedestrian")]
    near = min(drive, key=lambda w: w.line.distance(here), default=None)
    if near is not None and near.line.distance(here) > 120:
        near = None
    shape = box(-wish.wide / 2, -wish.deep / 2, wish.wide / 2, wish.deep / 2)
    middle = np.array([wish.x, wish.y])
    if near is None:
        return affinity.translate(affinity.rotate(shape, wish.turn or 0.0, origin=(0, 0)),
                                  *middle), None
    s = near.line.project(here)
    a, b = (np.array(near.line.interpolate(v).coords[0]) for v in (
        max(0, s - 4), min(near.line.length, s + 4)))
    d = (b - a) / max(np.hypot(*(b - a)), 1e-9)
    foot = np.array(near.line.interpolate(s).coords[0])
    out = np.array([-d[1], d[0]])
    if out @ (middle - foot) < 0:
        out = -out
    turn = wish.turn if wish.turn is not None else math.degrees(math.atan2(out[1], out[0])) - 90
    shape = affinity.rotate(shape, turn, origin=(0, 0))
    # As near as it can to the chosen spot, but not on a road, in water or half in a house.
    reach = here.buffer(wish.wide + wish.deep + 60)
    roads = shapely.union_all([w.line.buffer(w.size / 2, quad_segs=2) for w in drive
                               if w.line.intersects(reach)] + [
                              w for _, w in place.water if w.intersects(reach)])
    houses = [b.shape for b in place.buildings if b.shape.intersects(reach)]
    best = None
    for along in range(-24, 25, 3):
        for off in range(-9, 31, 3):
            move = d * along + out * off
            one = affinity.translate(shape, *(middle + move))
            cost = float(np.hypot(*move)) + 3 * one.intersection(roads).area
            if best is not None and cost >= best[0]:
                continue
            for h in houses:
                part = one.intersection(h).area
                cost += min(part, h.area - part) if part else 0  # wholly on it: taken as replaced
            if best is None or cost < best[0]:
                best = cost, one
    return best[1], near


# --------------------------------------------------------------------------- #
# The map
# --------------------------------------------------------------------------- #


def _map(d: Drawing, place: Place, frame) -> None:
    def cut(shape):
        return shape.intersection(frame)

    for g in place.green:
        d.area(cut(g), "GREEN", GREEN)
    for _, w in place.water:
        d.area(cut(w), "WATER", WATER)
    for w in place.lines:
        if w.kind in ("river", "canal", "stream", "drain", "ditch"):
            for p in _lines(cut(w.line)):
                d.line(p, "WATER", "#5b9bd0", 0.35 if w.kind in ("river", "canal") else 0.2)
    order = list(around.WIDTHS)
    for kind in reversed(order):
        size = [w.line.buffer(w.size / 2, cap_style="round", quad_segs=4)
                for w in place.roads if w.kind == kind and w.line.intersects(frame)]
        if size:
            color = {"motorway": "#f0b36b", "trunk": "#f0b36b", "primary": "#f4cf8f",
                     "secondary": "#f7e2b0"}.get(kind, "#e3e6ea")
            d.area(cut(shapely.union_all(size)), "ROADS", color)
    for b in place.buildings:
        if b.shape.intersects(frame):
            d.area(cut(b.shape), "BUILDINGS", _tone(b), "#8b95a1", 0.08)
    for w in place.lines:
        if w.kind == "rail":
            for p in _lines(cut(w.line)):
                d.line(p, "RAILWAY", "#30363d", 0.5, dash=True)
        elif w.kind in ("power", "pipe"):
            for p in _lines(cut(w.line)):
                d.line(p, "POWER LINES", "#a03bb0", 0.3, dash=True)


def _lines(shape) -> list:
    return [g.coords for g in shapely.get_parts(shape)
            if g.geom_type == "LineString" and not g.is_empty]


def _tone(b: around.Building) -> str:
    if not b.known:
        return "#dfe3e8"
    share = min(1.0, b.high / 40)
    low, top = np.array([201, 209, 219]), np.array([70, 88, 112])
    return "#%02x%02x%02x" % tuple(np.round(low + (top - low) * share).astype(int))


def _north(d: Drawing) -> None:
    x1, y1 = d.box[2], d.box[3]
    r = d.mm(5)
    x, y = x1 - 1.6 * r, y1 - 1.8 * r
    d.area(Point(x, y).buffer(1.35 * r), "NORTH", "#ffffff", SOFT, 0.13)
    d.area(Polygon([(x, y + r), (x - 0.4 * r, y - 0.7 * r), (x, y - 0.4 * r)]), "NORTH", INK)
    d.line([(x, y + r), (x + 0.4 * r, y - 0.7 * r), (x, y - 0.4 * r)], "NORTH", INK, 0.18,
           closed=True)
    d.text((x, y + 1.75 * r), "N", "NORTH", 2.6, bold=True, halo=True)


class _Room:
    """Places words so that none lies on another."""

    def __init__(self, d: Drawing) -> None:
        self.d, self.taken = d, []

    def put(self, at, text: str, layer: str, size: float, turn=0.0, color=INK, bold=False,
            align="center", keep=False) -> bool:
        half = self.d.mm(text_width(text, size)) / 2 * 1.1
        a = math.radians(turn)
        shift = {"center": 0, "left": half, "right": -half}[align]
        mid = at[0] + shift * math.cos(a), at[1] + shift * math.sin(a)
        shape = affinity.translate(affinity.rotate(
            box(-half, -self.d.mm(size * 0.8), half, self.d.mm(size * 0.8)), turn), *mid)
        x0, y0, x1, y1 = self.d.box
        if not keep and (any(shape.intersects(t) for t in self.taken)
                         or not box(x0, y0, x1, y1).contains(shape)):
            return False
        self.taken.append(shape)
        self.d.text(at, text, layer, size, turn, color, align, bold, halo=True)
        return True


def _streets(room: _Room, place: Place, frame, size=1.7) -> None:
    """The name of every street once, on its longest straight part."""
    best = {}
    for w in place.roads:
        if not w.name:
            continue
        for p in _lines(w.line.intersection(frame)):
            line = LineString(p).simplify(3)
            q = np.array(line.coords)
            steps = np.hypot(*np.diff(q, axis=0).T)
            n = int(np.argmax(steps))
            if steps[n] > best.get(w.name, (0,))[0]:
                best[w.name] = steps[n], (q[n] + q[n + 1]) / 2, q[n + 1] - q[n]
    for name, (length, at, way) in sorted(best.items(), key=lambda v: -v[1][0]):
        if length > 0.6 * room.d.mm(text_width(name, size)):
            turn = (math.degrees(math.atan2(way[1], way[0])) + 90) % 180 - 90
            room.put(at, name, "ROAD NAMES", size, turn, "#5a4a2a")


def _surroundings(place: Place, plot: Polygon, road) -> Drawing:
    x, y = plot.centroid.coords[0]
    reach = min(ROUND, place.reach - max(abs(x), abs(y)))
    frame = box(x - reach, y - reach, x + reach, y + reach)
    d = Drawing(frame.bounds, "Surroundings", colors={
        "BUILDINGS": 8, "ROADS": 9, "WATER": 5, "GREEN": 3, "PLOT": 1, "RAILWAY": 7,
        "POWER LINES": 6, "PLACES": 1, "DISTANCE": 8})
    _map(d, place, frame)
    for r in (100, 250, 500):
        if r <= reach:
            d.line(Point(x, y).buffer(r - 1e-6, quad_segs=24).exterior.coords[:-1], "DISTANCE",
                   SOFT, 0.13, closed=True, dash=True)
    room = _Room(d)
    d.area(plot, "PLOT", RED, "#7c1a13", 0.5)
    room.put((x, plot.bounds[1] - d.mm(3)), "PLOT", "PLOT", 2.6, color=RED, bold=True, keep=True)
    for r in (100, 250, 500):
        if r <= reach:
            room.put((x, y + r - d.mm(2.2)), f"{r} m", "DISTANCE", 1.7, color=SOFT)
    nearest = {}
    for kind, name, shape in place.spots:
        far = shape.distance(plot)
        nearest.setdefault(kind, []).append((far, name, shape))
    rows = []
    for kind in around.KINDS:
        found = sorted(nearest.get(kind, []), key=lambda v: v[0])
        found = [f for f in found if f[0] <= place.reach]
        if found:
            named = next((f for f in found if f[1]), found[0])
            first = named if named[0] < found[0][0] + 60 else found[0]
            rows.append([kind, first[1] or "no English name on the map", round(first[0] / 10) * 10,
                         len(found)])
    spots = sorted(((s.distance(plot), k, n, s) for k, n, s in place.spots), key=lambda v: v[0])
    dots = []
    for _, kind, name, shape in spots:
        at = shape.centroid
        if not frame.contains(at) or any(at.distance(o) < d.mm(2) for o in dots):
            continue
        if room.put((at.x + d.mm(1.6), at.y), name or kind, "PLACES", 1.6, align="left",
                    color="#7b2c1d"):
            dots.append(at)
            d.area(at.buffer(d.mm(0.9)), "PLACES", RED, "#ffffff", 0.13)
    _streets(room, place, frame)
    _north(d)

    _rules(d, place, plot, road)
    if rows:
        d.table(f"Nearest, within {place.reach:.0f} m", ["What", "Name", "Metres", "Count"], rows)
    here = [b for b in place.buildings if b.shape.intersects(frame)]
    if here:
        known = [b for b in here if b.known]
        built = shapely.union_all([b.shape for b in here]).intersection(frame).area
        rows = [["Buildings on the map", len(here)],
                ["Ground covered by buildings, %", round(100 * built / frame.area)]]
        if known:
            size = np.array([b.shape.area for b in known])
            tall = np.array([b.high for b in known])
            rows += [["Usual height, m", round(float(size @ tall / size.sum()), 1)],
                     ["Highest, m", round(float(tall.max()), 1)],
                     ["With floors or height on the map, %",
                      round(100 * len(known) / len(here))]]
        d.table("Built around the plot", None, rows)
    d.notes += [MAPS, "Distances are straight lines from the edge of the plot, not walks.",
                "The distances to water, electric lines and railways are Gujarat's (CGDCR 2017). "
                "Other states have their own.",
                f"Centre of the map: {place.lat:.6f}, {place.lon:.6f}. 1 unit is 1 m, up is north."]
    _model(d, place, plot)
    return d


def _far(metres: float) -> str:
    return f"{metres:.1f} m" if metres < 40 else f"{metres:.0f} m"


def _rules(d: Drawing, place: Place, plot: Polygon, road) -> None:
    """What near the plot has a distance or a permission in Gujarat's rules."""
    india = sun.clock(12, 1, place.lon) and 6 < place.lat < 37

    def least(*kinds, of=None):
        found = [(w.line.distance(plot), w) for w in place.lines if w.kind in kinds
                 and (of is None or of(w))]
        return min(found, key=lambda v: v[0], default=(math.inf, None))

    if any(w.intersection(plot).area > 1 for _, w in place.water):
        d.check(False, "The plot lies in water on the map. Pick a place beside it")
    if shapely.union_all(place.green).intersection(plot).area > 0.5 * plot.area:
        d.check(None, "The map shows a park or green land here. Look up its use in the "
                "development plan")
    far, bank = least("river bank")
    if bank is None:
        far, bank = least("river")
    if far < 100:
        d.check(far >= 30, f"The river is {_far(far)} away. 30 m must stay free from its bank, "
                "15 m where it has an embankment", "CGDCR 25.1")
    far, w = least("lake bank", "canal", "stream", "drain", "ditch")
    if far < 50:
        word = {"lake bank": "lake or pond"}.get(w.kind, w.kind)
        d.check(far >= 9, f"A {word} is {_far(far)} away. 9 m must stay free", "CGDCR 25.1")
    lines = []
    for w in place.lines:
        far = w.line.distance(plot)
        if w.kind == "power" and far < 60:
            free = rules.line_distance(w.size or 220)
            lines.append((far - free, far, free, w))
    if lines:
        _, far, free, w = min(lines, key=lambda v: v[0])
        said = f"{w.size:g} kV" if w.known else "size not on the map"
        d.check(False if far < free else True if w.known else None,
                f"An electric line ({said}) is {_far(far)} away. {free:g} m must stay free from "
                "its middle", "CGDCR table 20.1, November 2026")
    far, w = least("pipe", of=lambda w: w.name in ("", "oil", "gas", "fuel", "petroleum"))
    if far < 60:
        d.check(far >= 12, f"A pipeline is {_far(far)} away. A petroleum line needs 12 m free",
                "CGDCR 28, trunk infrastructure")
    far, w = least("rail")
    if far < 100:
        d.check(None if far < 45 else True, f"A railway is {_far(far)} away. Within 30 m of its "
                "boundary the railway must agree", "CGDCR 28, NOC from Railway")
    for kind, most, text, why in (
            ("jail", 300, "A jail is {far} away. It must agree within 300 m",
             "CGDCR 28, NOC from Jail Authority"),
            ("monument", 300, "{name} is {far} away. If it is protected, no new building "
             "within 100 m, and permission up to 300 m", "AMASR Act 1958, as amended in 2010")):
        found = min(((s.distance(plot), n) for k, n, s in place.near if k == kind),
                    default=(math.inf, ""))
        if found[0] <= most and india:
            d.check(None, text.format(far=_far(found[0]), name=found[1] or "An old monument"), why)
    if india:
        name, km = around.airport(place.lat, place.lon)
        if km < 20:
            d.check(None, f"{name} is {km:.1f} km away. Look up the height it allows",
                    "CGDCR 28, NOC from Airport Authority")
    if road is not None:
        size = f"{road.size:g} m wide on the map" if road.known else "its width is not on the map"
        d.check(None, f"The road is {road.name or 'without a name'}, {size}. Measure it: floors "
                "and margins depend on it")
        loud = min(((w.line.distance(plot), w) for w in place.roads
                    if w.kind in ("motorway", "trunk", "primary")), key=lambda v: v[0],
                   default=(math.inf, None))
        if loud[0] < 60:
            way = _side(plot, loud[1].line)
            d.check(None, f"A main road is {loud[0]:.0f} m to the {way}. Keep bedrooms away from "
                    "that side")
    else:
        d.check(None, "No road for cars is near this place on the map")
    if not india:
        d.check(None, "The distances are those of Gujarat. This place has its own rules")
    if len(d.checks) < 2:
        d.check(True, "No water, railway, power line or monument is near on the map")


def _side(plot: Polygon, line) -> str:
    a = plot.centroid
    b = line.interpolate(line.project(a))
    turn = math.degrees(math.atan2(b.x - a.x, b.y - a.y)) % 360
    return WORDS[WAYS[::2][round(turn / 45) % 8]]


def _model(d: Drawing, place: Place, plot: Polygon) -> None:
    """The neighbours as blocks, to design between them."""
    ring = plot.centroid.buffer(MASS)
    d.materials = {"land": (0.88, 0.89, 0.86, 1.0), "road": (0.62, 0.64, 0.67, 1.0),
                   "mass": (0.93, 0.93, 0.91, 1.0), "guess": (0.82, 0.85, 0.89, 1.0),
                   "green": (0.62, 0.76, 0.55, 1.0), "lake": (0.55, 0.74, 0.88, 1.0),
                   "plot": (0.85, 0.35, 0.28, 1.0)}
    out = [_Solid("Ground", "land", ring, -0.5, 0.0, "Surroundings")]

    def add(name, look, shape, low, high):
        for p in shapely.get_parts(shape):
            if p.geom_type == "Polygon" and p.area > 1:
                out.append(_Solid(name, look, shapely.geometry.polygon.orient(p), low, high,
                                  "Surroundings"))

    def union(shapes):
        return shapely.union_all([s for s in shapes if s.intersects(ring)]
                                 ).intersection(ring).simplify(0.1)

    roads = union([w.line.buffer(w.size / 2, quad_segs=3) for w in place.roads])
    water = union([w for _, w in place.water])
    add("Road", "road", roads.difference(plot), 0.0, 0.06)
    add("Water", "lake", water, 0.0, 0.03)
    add("Green", "green", union(place.green).difference(shapely.union_all([roads, water, plot])),
        0.0, 0.04)
    add("Plot", "plot", plot, 0.0, 0.1)
    for n, b in enumerate((b for b in place.buildings if b.shape.within(ring)), 1):
        add(b.name or f"Neighbour {n}", "mass" if b.known else "guess",
            b.shape.simplify(0.05), 0.0, b.high)
    d.solids, d.storeys = out, ["Surroundings"]


# --------------------------------------------------------------------------- #
# Shadows
# --------------------------------------------------------------------------- #


def light(place: Place, plot: Polygon, day: int, step=0.25) -> tuple[float, float]:
    """Hours of sun on the ground of the plot: with nothing around, and between the neighbours.

    A spot is in the shade if a building stands towards the sun, nearer than its shadow is long.
    """
    x0, y0, x1, y1 = plot.bounds
    grid = np.array([(a, b) for a in np.linspace(x0, x1, 9)[1:-1]
                     for b in np.linspace(y0, y1, 9)[1:-1] if Point(a, b).within(plot)]
                    or [plot.centroid.coords[0]])
    first = sun.rise(place.lat, day)
    s = sun.to(place.lat, day, np.arange(first + step / 2, 24 - first, step))
    s = s[s[:, 2] > math.sin(math.radians(5))]  # lower than that it is always behind something
    free = step * len(s)
    if not place.buildings or not len(s):
        return free, free
    high = np.array([b.high for b in place.buildings])
    flat = np.hypot(s[:, 0], s[:, 1])
    way = s[:, :2] / np.maximum(flat, 1e-9)[:, None]
    longest = flat / s[:, 2]  # shadow of 1 m
    spots = np.repeat(grid[None], len(s), 0).reshape(-1, 2)
    hour = np.repeat(np.arange(len(s)), len(grid))
    reach = np.maximum(longest[hour] * high.max(), 0.01)
    rays = shapely.linestrings(np.stack([spots, spots + way[hour] * reach[:, None]], 1))
    shapes = np.array([b.shape for b in place.buildings])
    ray, n = shapely.STRtree(shapes).query(rays, predicate="intersects")
    gap = shapely.distance(shapely.points(spots[ray]), shapely.intersection(rays[ray], shapes[n]))
    dark = np.zeros(len(rays), bool)
    dark[ray[gap <= longest[hour[ray]] * high[n]]] = True
    return free, free * float(1 - dark.mean())


def _shadows(place: Place, plot: Polygon, gone: int, floors: float) -> Drawing:
    x, y = plot.centroid.coords[0]
    size = np.array(plot.bounds)
    reach = CLOSE + max(size[2] - size[0], size[3] - size[1]) / 2
    frame = box(x - reach, y - reach, x + reach, y + reach)
    d = Drawing(frame.bounds, "Shadows", colors={
        "BUILDINGS": 8, "ROADS": 9, "WATER": 5, "GREEN": 3, "PLOT": 1})
    day = sun.DAYS["21 December"]
    if place.lat < 0:
        day = sun.DAYS["21 June"]
    _map(d, replace(place, buildings=[]), frame)
    d.area(plot, "PLOT", "#f3c9c4")
    near = [b for b in place.buildings if b.shape.distance(plot) < 4 * reach]
    hours = (9, 12, 15)
    for hour, color in zip(hours, ("#5b7fb5", "#39434f", "#b0703c")):
        s = sun.to(place.lat, day, hour)
        # The plot shows which hour throws which shadow, so the three lie over each other.
        whole = shapely.union_all([sun.shadow(b.shape, b.high, s) for b in near] or [Polygon()])
        d.area(whole.intersection(frame), f"SHADOW {hour}", color, alpha=0.28)
        d.colors[f"SHADOW {hour}"] = {9: 5, 12: 8, 15: 30}[hour]
    room = _Room(d)
    for b in near:
        if b.shape.intersects(frame):
            d.area(b.shape.intersection(frame), "BUILDINGS", _tone(b), "#5e6976", 0.18)
    d.line(plot.exterior.coords[:-1], "PLOT", RED, 0.7, closed=True)
    room.put((x, y), "PLOT", "PLOT", 3.2, color=RED, bold=True, keep=True)
    for b in sorted(near, key=lambda b: b.shape.distance(plot)):
        part = b.shape.intersection(frame)
        if part.area > 25:
            at = part.representative_point()
            room.put((at.x, at.y), f"{b.high:.0f} m" + ("" if b.known else "?"), "BUILDINGS",
                     1.9, color="#ffffff" if b.known and b.high > 22 else INK)
    _streets(room, place, frame, 2.0)
    x0, y1 = d.box[0], d.box[3]
    d.area(box(x0 + d.mm(2), y1 - d.mm(18), x0 + d.mm(34), y1 - d.mm(2)), "LEGEND", "#ffffff",
           "#cfd6de", 0.1)
    for n, (hour, color) in enumerate(zip(hours, ("#5b7fb5", "#39434f", "#b0703c"))):
        at = x0 + d.mm(4), y1 - d.mm(5 + 5 * n)
        d.area(box(at[0], at[1] - d.mm(1.2), at[0] + d.mm(5), at[1] + d.mm(1.2)),
               f"SHADOW {hour}", color, alpha=0.5)
        d.text((at[0] + d.mm(6.5), at[1]), f"Shadow at {hour}:00", "LEGEND", 2.0, align="left",
               halo=True)
    _north(d)

    rows, worst = [], None
    for name, n in sun.DAYS.items():
        free, lit = light(place, plot, n)
        rows.append([name, round(free, 1), round(lit, 1)])
        if n == day:
            worst = free, lit
    d.table("Hours of sun on the plot", ["Day", "Nothing around", "With neighbours"], rows, 1)
    free, lit = worst
    share = lit / max(free, 0.1)
    unknown = [b for b in near if b.shape.distance(plot) < 40 and not b.known]
    d.check(True if share > 0.6 and not unknown else None,
            f"On the shortest day the plot gets {lit:.1f} of {free:.1f} hours of sun",
            "Neighbours in the way" if share <= 0.6 else "")
    if unknown:
        d.check(None, f"{len(unknown)} of the buildings within 40 m have no height on the map. "
                f"They were taken as {floors:g} floors", "Marked with ? on the drawing. Type the "
                "usual number of floors here if you know it")
    if gone:
        d.check(None, f"{gone} {'building' if gone == 1 else 'buildings'} on the plot left out",
                "Taken as pulled down")
    d.table("Shadow of a building 10 m high, m", ["Day", *(f"{h}:00" for h in hours)], [
        [name, *(round(10 * math.hypot(s[0], s[1]) / s[2], 1)
                 for s in (sun.to(place.lat, n, h) for h in hours))]
        for name, n in sun.DAYS.items()], 1)
    d.notes += [f"Times are sun time: at 12:00 the sun is highest.{_shift(place, day)} The ground "
                "is taken as level.", "Floors were counted as 3 m each.", MAPS]
    _model(d, place, plot)
    return d


def _shift(place: Place, day: int) -> str:
    said = sun.clock(12, day, place.lon)
    return f" On India's clock that is {said} on this day." if said else ""


# --------------------------------------------------------------------------- #
# Sun
# --------------------------------------------------------------------------- #


def _sun(place: Place) -> Drawing:
    d = Drawing((-5.6, -5.4, 11.4 if place.weather else 5.6, 5.4), "Sun", graph=True,
                colors={"GRID": 8, "SUN": 30, "WALLS": 1})
    radius = 4.6

    def at(v):
        high = math.degrees(math.asin(min(1.0, float(v[2]))))
        flat = math.hypot(v[0], v[1]) or 1e-9
        r = radius * (90 - high) / 90
        return r * v[0] / flat, r * v[1] / flat

    for high in (0, 30, 60):
        r = radius * (90 - high) / 90
        d.line(Point(0, 0).buffer(r, quad_segs=24).exterior.coords[:-1], "GRID",
               INK if not high else "#b9c1cb", 0.3 if not high else 0.13, closed=True)
        if high:
            d.text((0.05, r + 0.12), f"{high}°", "GRID", 1.7, color=SOFT, align="left")
    for n in range(8):
        a = math.radians(45 * n)
        d.line([(0, 0), (radius * math.sin(a), radius * math.cos(a))], "GRID", "#d5dae1", 0.13)
        d.text((1.075 * radius * math.sin(a), 1.075 * radius * math.cos(a)), WAYS[2 * n], "GRID",
               2.8, bold=True)
    curves = [(172, "21 Jun"), (141, "21 May"), (111, "21 Apr"), (80, "21 Mar"), (52, "21 Feb"),
              (21, "21 Jan"), (355, "21 Dec")]
    for day, name in curves:
        first = sun.rise(place.lat, day)
        path = [at(sun.to(place.lat, day, h)) for h in np.linspace(first + 0.06, 24 - first - 0.06,
                                                                    97)]
        main = day in (172, 80, 355)
        d.line(path, "SUN", "#d9731a" if main else "#efbd8c", 0.5 if main else 0.2)
        if main:
            d.text((0.06, path[48][1] - 0.17), name, "SUN", 1.8, color="#a04e08", align="left",
                   halo=True)
    for hour in range(6, 19):
        line = [at(v) for v in sun.to(place.lat, np.array([c[0] for c in curves]), hour)
                if v[2] > 0]
        if len(line) > 1:
            d.line(line, "SUN", "#e39a55", 0.13)
        v = sun.to(place.lat, 172 if place.lat >= 0 else 355, hour)
        if v[2] > 0:
            x, y = at(v)
            north = 0.17 if place.lat >= 0 else -0.17
            d.text((x, y + north), str(hour), "SUN", 1.8, color="#a04e08", halo=True)
    rows = []
    for name, day in sun.DAYS.items():
        first = sun.rise(place.lat, day)
        times = [sun.clock(h, day, place.lon) or _plain(h) for h in (first, 24 - first)]
        noon = math.degrees(math.asin(min(1.0, float(sun.to(place.lat, day, 12)[2]))))
        rows.append([name, *times, f"{noon:.0f}°"])
    d.table("Sun", ["Day", "Rises", "Sets", "Highest"], rows)
    if place.weather:
        _walls(d, place)
    d.notes += ["The circle is the sky seen from the plot: the edge is the horizon, the middle is "
                "straight up. The numbers on the lines are hours of sun time.",
                "Rising and setting are on India's clock." if sun.clock(12, 1, place.lon) else
                "Rising and setting are in sun time."]
    return d


def _plain(hour: float) -> str:
    return f"{int(hour)}:{int(hour % 1 * 60):02d}"


def _walls(d: Drawing, place: Place) -> None:
    w = place.weather
    hot, cool = np.array(w["walls"]["hot"]), np.array(w["walls"]["cool"])
    top = max(hot.max(), cool.max())
    x0, y0, high = 6.2, -3.2, 6.2
    d.text((x0 + 2.4, y0 + high + 1.1), "Sun on a wall, kWh for a sq m in a day", "WALLS", 2.6,
           bold=True)
    for v in range(0, math.ceil(top) + 1):
        if v <= top * 1.02:
            y = y0 + high * v / top
            d.line([(x0, y), (x0 + 4.9, y)], "GRID", "#d5dae1", 0.13)
            d.text((x0 - 0.1, y), str(v), "GRID", 1.8, color=SOFT, align="right")
    for n in range(8):
        x = x0 + 0.12 + n * 0.6
        for k, (v, color) in enumerate(((hot[n], "#e07a3a"), (cool[n], "#5b8fc9"))):
            d.area(box(x + 0.23 * k, y0, x + 0.21 + 0.23 * k, y0 + high * v / top), "WALLS", color)
        d.text((x + 0.22, y0 - 0.25), WAYS[2 * n], "WALLS", 2.2, bold=True)
    for k, (name, color) in enumerate((("hot", "#e07a3a"), ("cool", "#5b8fc9"))):
        y = y0 - 0.82 - 0.4 * k
        d.area(box(x0, y - 0.12, x0 + 0.25, y + 0.12), "WALLS", color)
        d.text((x0 + 0.35, y), f"{name.capitalize()} months, {_span(w['months'][name])}",
               "WALLS", 1.9, align="left")
    d.table("Sun on walls, kWh a sq m and day", ["Wall", "Hot months", "Cool months"], [
        [WORDS[WAYS[2 * n]].capitalize(), float(hot[n]), float(cool[n])] for n in range(8)], 2)
    worst, best = int(np.argmax(hot)), int(np.argmin(hot))
    d.check(None, f"In the hot months the {WORDS[WAYS[2 * worst]]} wall gets the most sun, "
            f"{hot[worst] / hot[best]:.1f} times the {WORDS[WAYS[2 * best]]} wall. "
            "Give it few windows, or shade it")
    side = 4 if place.lat >= 0 else 0
    deep, lit = shade(place.lat, w["months"]["hot"])
    name = WORDS[WAYS[2 * side]]
    if deep > 0:
        d.check(None, f"A shade {deep:.2f} m deep keeps the midday sun of the hot months off a "
                f"window 1.2 m high to the {name}. On the shortest day the sun still reaches "
                f"{100 * lit:.0f}% of it", "From 10:00 to 14:00, shade right above the window")
    if abs(place.lat) < 45:
        d.check(None, "Low sun from the east and west comes under a shade. There, upright fins, "
                "trees or closed walls help more")
    d.notes.append(f"Sun on walls: hours of {w['year']} from NASA POWER, clouds included, without "
                   "neighbours.")


def shade(lat: float, months: list[int], tall=1.2) -> tuple[float, float]:
    """Depth over a window to the midday side, and the share of it lit at noon in winter."""
    days = np.array([d for d in range(1, 366)
                     if around.date.fromordinal(around.date(2025, 1, 1).toordinal() + d - 1).month
                     - 1 in months])
    front = -1 if lat >= 0 else 1
    need = 0.0
    for hour in (10, 11, 12, 13, 14):
        v = sun.to(lat, days, hour)
        ahead = v[:, 1] * front
        on = ahead > 0.02
        if on.any():
            need = max(need, float((tall * ahead[on] / v[on, 2]).max()))
    v = sun.to(lat, 355 if lat >= 0 else 172, 12)
    need = math.ceil(need * 20 - 1e-6) / 20
    ahead = max(1e-6, float(v[1]) * front)
    return need, min(1.0, max(0.0, 1 - need * float(v[2]) / ahead / tall))


def _span(months: list[int]) -> str:
    """Mar to Jun, also over the end of the year."""
    n = len(months)
    start = next((m for m in months if all((m + i) % 12 in months for i in range(n))), None)
    if start is None:
        return ", ".join(MONTHS[m] for m in months)
    return f"{MONTHS[start]} to {MONTHS[(start + n - 1) % 12]}"


# --------------------------------------------------------------------------- #
# Wind, heat and rain
# --------------------------------------------------------------------------- #


def _climate(place: Place) -> Drawing:
    w = place.weather
    d = Drawing((0, 0, 17, 11), "Wind and rain", graph=True,
                colors={"GRID": 8, "WIND": 5, "HEAT": 1, "RAIN": 4})
    names = {"hot": "Hot months", "wet": "Rainy months", "cool": "Cool months"}
    top = max(sum(r) for rose in w["roses"].values() for r in rose)
    tones = ("#cfe0f2", "#8fb8e0", "#4d86c2", "#1f4f86")
    for n, key in enumerate(("hot", "wet", "cool")):
        cx, cy, radius = 2.9 + 5.6 * n, 7.6, 2.1
        d.text((cx, cy + 2.95), f"{names[key]}, {_span(w['months'][key])}", "WIND", 2.6, bold=True)
        step = 0.1 if top > 0.16 else 0.05
        for v in np.arange(step, top + step / 2, step):
            r = radius * v / top
            if r <= radius * 1.02:
                d.line(Point(cx, cy).buffer(r, quad_segs=16).exterior.coords[:-1], "GRID",
                       "#ccd3db", 0.13, closed=True)
                d.text((cx + r * 0.707, cy - r * 0.707), f"{100 * v:.0f}%", "GRID", 1.5,
                       color=SOFT, halo=True)
        for k in range(16):
            a, half, low = math.radians(22.5 * k), math.radians(9), 0.0
            for share, tone in zip(w["roses"][key][k], tones):
                r0, r1 = radius * low / top, radius * (low + share) / top
                low += share
                if r1 - r0 > 0.004:
                    ends = [(cx + r * math.sin(b), cy + r * math.cos(b)) for r, b in (
                        (r0, a - half), (r1, a - half), (r1, a), (r1, a + half), (r0, a + half))]
                    d.area(Polygon(ends).buffer(0), "WIND", tone, "#ffffff", 0.05)
        for k in range(0, 16, 4):
            a = math.radians(22.5 * k)
            d.text((cx + 2.4 * math.sin(a), cy + 2.4 * math.cos(a)), WAYS[k], "WIND", 2.4,
                   bold=True)
    for n, (tone, text) in enumerate(zip(tones, ("1 to 3 m/s", "3 to 5", "5 to 8", "over 8"))):
        x = 4.2 + 2.4 * n
        d.area(box(x, 4.55, x + 0.3, 4.8), "WIND", tone)
        d.text((x + 0.42, 4.67), text, "WIND", 1.9, align="left")
    _year(d, w)
    for key in ("hot", "cool"):
        way, share, clear = main_wind(w["roses"][key])
        if clear:
            across = WAYS[(WAYS.index(way) + 8) % 16]
            text = f"In the {names[key].lower()} {100 * share:.0f}% of the wind comes from " \
                   f"around {WORDS[way]}"
            if key == "hot":
                text += f". Openings to the {WORDS[way]} and the {WORDS[across]} let it through"
            else:
                text += ". It is cold: keep the openings on that side small" \
                    if min(w["warm"]) < 14 else ""
            d.check(None, text)
        else:
            d.check(None, f"In the {names[key].lower()} the wind comes from many sides")
    total = sum(w["rain"])
    litres = round(total * 100 * RUNOFF / 1000, 1)
    d.check(None, f"{total:.0f} mm of rain in a usual year. A roof of 100 sq m can gather about "
            f"{litres:.0f} cubic metres of water", "80% of the rain taken as gathered")
    wettest = int(np.argmax(w["rain"]))
    if w["rain"][wettest] > 0.25 * total and total > 200:
        d.check(None, f"{100 * w['rain'][wettest] / total:.0f}% of it falls in "
                f"{MONTHS[wettest]}: drains and tanks must be sized for that")
    d.table("Usual year", ["Month", "Mean °C", "Hottest °C", "Coldest °C", "Rain mm", "Damp %"], [
        [MONTHS[n], w["warm"][n], w["high"][n], w["low"][n], w["rain"][n], w["damp"][n]]
        for n in range(12)], 1)
    d.notes += [f"Weather: NASA POWER. Wind from the hours of {w['year']}, 10 m above open ground, "
                "for an area of about 50 km. Between buildings it turns and is weaker.",
                "Heat and rain are the mean of many years. Hottest and coldest are extremes of the "
                "month."]
    if w.get("lifted"):
        d.notes.append(f"{w['lifted']:+.1f} °C was added, because the area as a whole lies at "
                       f"{w['level']} m and the plot does not.")
    return d


def main_wind(rose: list) -> tuple[str, float, bool]:
    """The main one of eight directions, the share of wind around it, and if that is clear."""
    v = np.array(rose).sum(1)
    total = max(v.sum(), 1e-9)
    # Three sectors of 22.5 degrees together, for each of the eight main directions.
    sums = [(v[k - 1] + v[k] + v[(k + 1) % 16]) / total for k in range(0, 16, 2)]
    n = int(np.argmax(sums))
    return WAYS[2 * n], float(sums[n]), bool(sums[n] > 0.35)


def _year(d: Drawing, w: dict) -> None:
    x0, x1, y0, high = 1.2, 15.8, 0.75, 3.2
    wide = (x1 - x0) / 12
    most, warm = max(max(w["rain"]), 1.0), max(max(w["high"]), 1.0)
    cold = min(0.0, min(w["low"]))

    def level(t):
        return y0 + high * (t - cold) / (warm - cold)

    d.text((x0, y0 + high + 0.22), "°C", "HEAT", 2.0, color="#b4511b", align="right")
    d.text((x1, y0 + high + 0.22), "mm of rain", "RAIN", 2.0, color="#2f6fb0", align="left")
    for t in range(math.ceil(cold / 10) * 10, int(warm) + 1, 10):
        d.line([(x0, level(t)), (x1, level(t))], "GRID", "#d5dae1", 0.13)
        d.text((x0 - 0.1, level(t)), str(t), "GRID", 1.8, color=SOFT, align="right")
    mark = next(s for s in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000) if most / s <= 5 or s == 1000)
    for v in range(0, int(most) + 1, mark):
        d.text((x1 + 0.1, y0 + high * v / most), str(v), "GRID", 1.8, color="#2f6fb0",
               align="left")
    for n in range(12):
        x = x0 + wide * n
        d.area(box(x + 0.12, y0, x + wide - 0.12, y0 + high * w["rain"][n] / most), "RAIN",
               "#a9cdec")
        d.text((x + wide / 2, y0 - 0.25), MONTHS[n], "GRID", 2.0)
        d.line([(x + wide / 2, level(w["low"][n])), (x + wide / 2, level(w["high"][n]))], "HEAT",
               "#e6a27c", 0.5)
    d.line([(x0 + wide * (n + 0.5), level(t)) for n, t in enumerate(w["warm"])], "HEAT", "#c8511b",
           0.6)


# --------------------------------------------------------------------------- #
# Ground
# --------------------------------------------------------------------------- #


def slope(grid: np.ndarray) -> tuple[np.ndarray, float]:
    """The even slope that lies best in the ground: downhill vector, and how much it explains."""
    p = grid.reshape(-1, 3)
    a = np.column_stack([p[:, :2], np.ones(len(p))])
    c, *_ = np.linalg.lstsq(a, p[:, 2], rcond=None)
    rest = p[:, 2] - a @ c
    whole = ((p[:, 2] - p[:, 2].mean()) ** 2).sum()
    return -c[:2], float(1 - (rest ** 2).sum() / whole) if whole > 1e-9 else 0.0


def _ground(place: Place, plot: Polygon) -> Drawing:
    grid = place.ground
    x0, y0, x1, y1 = (grid[..., 0].min(), grid[..., 1].min(), grid[..., 0].max(),
                      grid[..., 1].max())
    d = Drawing((x0, y0, x1, y1), "Ground", colors={
        "CONTOURS": 32, "ROADS": 9, "WATER": 5, "PLOT": 1, "BUILDINGS": 9})
    frame = box(x0, y0, x1, y1)
    z = grid[..., 2]
    low, top = float(z.min()), float(z.max())
    step = next((s for s in (1, 2, 5, 10, 20) if (top - low) / s <= 14), 50)
    rows, cols = z.shape
    tones = np.array([[226, 238, 220], [250, 243, 220], [233, 205, 176]])
    for level in np.arange(math.floor(low / step), math.ceil(top / step)) * step:
        share = (level + step / 2 - low) / max(top - low, step)
        share = min(max(share, 0), 1) * 2
        n = min(1, int(share))
        color = "#%02x%02x%02x" % tuple(np.round(
            tones[n] + (tones[n + 1] - tones[n]) * (share - n)).astype(int))
        d.area(_band(grid, level, level + step), "HEIGHT", color)
    _map(d, replace(place, buildings=[], green=[]), frame)
    d.art = [{**a, "alpha": 0.55} if a["layer"] == "ROADS" else a for a in d.art]
    k = np.arange(rows * cols).reshape(rows, cols)
    a, b, c, e = (v.ravel() for v in (k[:-1, :-1], k[:-1, 1:], k[1:, 1:], k[1:, :-1]))
    faces = np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, e], 1)])
    net = survey.Ground(grid.reshape(-1, 3), faces)
    room = _Room(d)
    d.area(plot, "PLOT", RED, "#7c1a13", 0.5)
    x, y = plot.centroid.coords[0]
    room.put((x, plot.bounds[1] - d.mm(3)), "PLOT", "PLOT", 2.6, color=RED, bold=True, keep=True)
    for level, line in survey.contours(net, step):
        line = line.simplify(1.5)
        thick = round(level / step) % 5 == 0
        d.line(line.coords, "CONTOURS", "#a5673a", 0.35 if thick else 0.15)
        if line.length > d.mm(25):
            at = line.interpolate(0.5, normalized=True)
            to = line.interpolate(0.5 * line.length + d.mm(2))
            turn = math.degrees(math.atan2(to.y - at.y, to.x - at.x))
            room.put((at.x, at.y), f"{level:g}", "CONTOURS", 1.8, (turn + 90) % 180 - 90,
                     "#8a4f24")
    down, fits = slope(grid)
    steep = float(np.hypot(*down))
    if steep > 1e-6 and fits > 0.4:
        way = down / steep
        side = np.array([-way[1], way[0]])
        start = np.array([x, y]) + way * d.mm(8)
        end = start + way * d.mm(22)
        d.line([start, end], "FLOW", "#1f6fb5", 0.9)
        d.area(Polygon([end + way * d.mm(4), end + side * d.mm(2), end - side * d.mm(2)]), "FLOW",
               "#1f6fb5")
        room.put(end + way * d.mm(8) + (0, d.mm(-4)), "WATER RUNS THIS WAY", "FLOW", 2.0,
                 color="#1f6fb5", bold=True)
        word = WORDS[WAYS[::2][round(math.degrees(math.atan2(*way)) / 45) % 8]]
        d.check(None, f"The land falls to the {word}, about 1 in {1 / steep:.0f}. Put drains and "
                "the water tank on that side")
    else:
        d.check(None, "The land has no clear slope to one side. Survey the plot before you plan "
                "the drains")
    here = _level(grid, x, y)
    share = float((z < here).mean())
    if share < 0.15 and top - low > 3:
        d.check(None, "The plot is among the lowest places around. Water may gather here: ask how "
                "high it stood in the past", f"{100 * (1 - share):.0f}% of the land around is "
                "higher")
    else:
        d.check(True, "The plot is not in the lowest part of the land around")
    _north(d)
    d.table("Ground", None, [
        ["Height at the plot, m", round(here, 1)], ["Lowest around, m", round(low, 1)],
        ["Highest around, m", round(top, 1)], ["Lines at every, m", step]], 1)
    d.notes += ["Heights from space (open terrain tiles, in India mainly SRTM of NASA and USGS), "
                "above sea level. They can be wrong by several metres and are only for the shape "
                "of the land. Levels for building need a survey.", MAPS]
    return d


def _level(grid: np.ndarray, x: float, y: float) -> float:
    ax, ay = grid[0, :, 0], grid[:, 0, 1]
    i = min(max((x - ax[0]) / (ax[1] - ax[0]), 0), len(ax) - 1.001)
    j = min(max((y - ay[0]) / (ay[1] - ay[0]), 0), len(ay) - 1.001)
    n, m, u, v = int(i), int(j), i % 1, j % 1
    z = grid[..., 2]
    return float((z[m, n] * (1 - u) + z[m, n + 1] * u) * (1 - v)
                 + (z[m + 1, n] * (1 - u) + z[m + 1, n + 1] * u) * v)


def _band(grid: np.ndarray, low: float, top: float):
    """The land between two heights, exact for the triangles of the grid."""
    out = []
    rows, cols = grid.shape[:2]
    for i in range(rows - 1):
        z = grid[i:i + 2, :, 2]
        if z.min() > top or z.max() < low:
            continue
        for j in range(cols - 1):
            a, b, c, e = (grid[i, j], grid[i, j + 1], grid[i + 1, j + 1], grid[i + 1, j])
            q = (a[2], b[2], c[2], e[2])
            if min(q) > top or max(q) < low:
                continue
            if min(q) >= low and max(q) <= top:
                out.append(box(a[0], a[1], c[0], c[1]))
                continue
            for t in ((a, b, c), (a, c, e)):
                p = _keep(_keep([tuple(v) for v in t], low, 1), top, -1)
                if len(p) > 2:
                    out.append(Polygon([v[:2] for v in p]))
    return safe.union_all([p for p in out if p.area > 1e-9], grid_size=0.001)


def _keep(points: list, level: float, sign: int) -> list:
    """The part of a triangle above (1) or below (-1) a height."""
    out = []
    for p, q in zip(points, points[1:] + points[:1]):
        a, b = sign * (p[2] - level), sign * (q[2] - level)
        if a >= 0:
            out.append(p)
        if a * b < 0:
            t = a / (a - b)
            out.append(tuple(u + (v - u) * t for u, v in zip(p, q)))
    return out
