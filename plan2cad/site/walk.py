"""Walking along the streets to what is near, and how good the public transport is there.

Streets, paths and places come from the free map. A walk starts at the edge of the plot, goes to
the nearest street and follows streets and paths that are open to everyone. The level of public
transport is worked out by the published method of Transport for London ("Assessing transport
connectivity in London", tables 2.1 and 2.2), with the services that the user types: the map does
not know how often a bus comes.
"""

import heapq
import math
import re
from bisect import bisect_right
from dataclasses import dataclass, field

import numpy as np
import shapely
import shapely.ops
from shapely.geometry import LineString, Point, Polygon, box

from ..model import DrawingError
from . import analysis, around
from .analysis import MAPS, RED
from .around import Place
from .drawing import INK, SOFT, Drawing
from .lists import number

SPEED = 80.0  # metres a minute: 4.8 km/h, also the 800 m in 10 minutes of URDPFI table 8.22
FAR = 800.0
NEAR = (300.0, 500.0, 800.0)
TONES = ("#1f8a4c", "#8dbb3c", "#e8a13a")
BEYOND = "#a9afb6"
GATE = 150.0  # a street further off than this is not the street of a place
SIDE = 15.0  # a gate may be on any side that is nearly as close to a street
FRONT = 2.0  # the front of a plot is never quite along the street
BIG = ("trunk", "primary", "secondary")
DAILY = ("School", "Hospital or clinic", "Market or grocery")  # URDPFI 8.4.10.2: 300 to 800 m
MODES = {  # kind: (words of the map, most metres to walk, minutes that it may be late)
    "bus": ("Bus stop", 640.0, 2.0), "metro": ("Railway or metro station", 960.0, 0.75),
    "rail": ("Railway or metro station", 960.0, 0.75), "tram": ("Bus stop", 960.0, 0.75)}
LEVELS = ((0.0, "0"), (2.5, "1a"), (5.0, "1b"), (10.0, "2"), (15.0, "3"), (20.0, "4"),
          (25.0, "5"), (40.0, "6a"), (math.inf, "6b"))


@dataclass(frozen=True)
class Service:
    mode: str
    name: str
    often: float  # an hour, in the busier direction
    stop: str = ""  # the nearest of its kind if not given
    metres: float | None = None  # a walk measured by the user


@dataclass(frozen=True)
class Wish:
    x: float = 0.0
    y: float = 0.0
    wide: float = 20.0
    deep: float = 25.0
    turn: float | None = None
    speed: float = SPEED
    services: tuple[Service, ...] = ()


@dataclass
class Trip:
    kind: str
    name: str
    shape: object
    straight: float
    metres: float | None  # None: no way along the streets
    path: list[tuple[float, float]] = field(default_factory=list)
    used: list[int | None] = field(default_factory=list)
    crossed: int = 0  # big roads
    fast: float = 0.0  # metres along a highway


@dataclass
class Ride:
    service: Service
    metres: float | None
    stop: str
    counts: bool
    why: str = ""
    wait: float = 0.0
    total: float = 0.0
    door: float = 0.0  # as often as it would feel if it came to the door
    weight: float = 0.0


@dataclass
class Access:
    rides: list[Ride]
    index: float
    level: str


def services(text: str) -> tuple[Service, ...]:
    """Lines like “Bus, 101, 6” or “Metro, Blue line, 8, Paldi” or “Bus, 101, 6, 350 m”."""
    out = []
    for n, line in enumerate(filter(None, (t.strip() for t in re.split(r"[\n;]", text))), 1):
        cells = [c.strip() for c in line.split(",")]
        if not 3 <= len(cells) <= 4 or not all(cells[:3]):
            raise DrawingError(f"Line {n}, “{line[:40]}”, needs: bus, metro, rail or tram, then "
                               "the route, how many come in an hour, and if you like the stop.")
        mode = cells[0].lower()
        if mode not in MODES:
            raise DrawingError(f"Line {n}: “{cells[0][:20]}” is not known. Write bus, metro, rail "
                               "or tram.")
        often = number(cells[2], "how many come in an hour")
        if not 0 < often <= 120:
            raise DrawingError(f"Line {n}: from more than 0 to 120 can come in an hour.")
        stop, metres = cells[3] if len(cells) == 4 else "", None
        if found := re.fullmatch(r"(\d+(?:\.\d+)?)\s*m", stop, re.I):
            stop, metres = "", float(found[1])
        out.append(Service(mode, cells[1][:30], often, stop[:60], metres))
        if len(out) > 60:
            raise DrawingError("Type at most 60 services.")
    return tuple(out)


# --------------------------------------------------------------------------- #
# The streets as a net
# --------------------------------------------------------------------------- #

class Net:
    """Streets and paths for people on foot. Two of them meet where they share a point of the map:
    a bridge and the road under it do not."""

    def __init__(self, place: Place) -> None:
        self.at: list[tuple[float, float]] = []
        self.ways: list[around.Way] = []
        self.edges: list[tuple[int, int, float, int]] = []
        self.known: dict = {}
        for way in place.roads:
            if way.kind == "motorway" or not way.walk:
                continue
            self.ways.append(way)
            last = None
            for p in way.line.coords:
                key = round(p[0], 3), round(p[1], 3)
                if key not in self.known:
                    self.known[key] = len(self.at)
                    self.at.append(key)
                here = self.known[key]
                if last is not None and last != here:
                    self.edges.append((last, here, math.dist(self.at[last], self.at[here]),
                                       len(self.ways) - 1))
                last = here
        if not self.edges:
            raise DrawingError("The map shows no street here that people can walk on.")
        self.next: dict[int, list[tuple[int, float, int]]] = {}
        for n, (a, b, long, _) in enumerate(self.edges):
            self.next.setdefault(a, []).append((b, long, n))
            self.next.setdefault(b, []).append((a, long, n))
        self.lines = np.array([LineString([self.at[a], self.at[b]])
                               for a, b, _, _ in self.edges], dtype=object)
        self.tree = shapely.STRtree(self.lines)
        # What nobody walks across between a street and a gate.
        self.walls = shapely.union_all([w.line for w in place.lines if w.kind in (
            "rail", "river", "canal")] + [w.line for w in place.roads if w.kind in (
                "motorway", *BIG)])
        shapely.prepare(self.walls)

    def open(self, spot: Point, shape) -> bool:
        """Can one leave the street here for this place, without a big road or rails between?"""
        x, y = spot.coords[0]
        u, v = shapely.shortest_line(spot, shape).coords[1]
        far = math.hypot(u - x, v - y)
        if far < 0.1:
            return True
        k = 0.05 / far  # the street that one stands on is not in the way
        return not self.walls.intersects(LineString([(x + (u - x) * k, y + (v - y) * k), (u, v)]))

    def doors(self, shape) -> list[tuple[int, float, float]]:
        """Where one can leave a street for this place: edge, metres along it, metres beside it.
        Straight from the street, not slantwise over the land of others."""
        close = self.tree.query_nearest(shape, max_distance=GATE, return_distance=True)
        if not len(close[0]):
            return []
        reach = float(close[1][0]) + SIDE
        out = []
        for n in self.tree.query(shape, "dwithin", reach):
            edge = self.lines[n]
            spots = [edge.project(Point(shapely.shortest_line(edge, shape).coords[0]))]
            if shape.geom_type != "Point":  # a long side can have its gate anywhere
                beside = edge.distance(shape) + FRONT
                sides = shapely.line_locate_point(edge, shapely.points(
                    shapely.get_coordinates(shape)))
                low, high = float(sides.min()), float(sides.max())
                for part in shapely.get_parts(edge.intersection(shape.buffer(beside))):
                    if not part.is_empty:
                        ends = [min(max(edge.project(Point(c)), low), high)
                                for c in (part.coords[0], part.coords[-1])]
                        spots += np.linspace(*ends, 2 + int(abs(ends[1] - ends[0]) / 3)).tolist()
            for s in dict.fromkeys(spots):
                p = edge.interpolate(s)
                if self.open(p, shape):
                    out.append((int(n), s, p.distance(shape)))
        return out


@dataclass
class Walks:
    """How far everything is from one place."""

    net: Net
    start: object
    gates: list[tuple[int, float, float]]
    far: dict[int, float]
    back: dict[int, tuple[int, int] | None]  # the point before and the edge; None: from the gate
    first: dict[int, tuple[int, float, float]]  # by which gate

    def along(self, n: int, s: float) -> tuple[float, int | tuple]:
        """Metres to a spot on an edge, and the point (or the gate) one comes from."""
        a, b, long, _ = self.net.edges[n]
        best = min((self.far.get(a, math.inf) + s, a), (self.far.get(b, math.inf) + long - s, b))
        for gate in self.gates:
            if gate[0] == n and gate[2] + abs(gate[1] - s) < best[0]:
                best = gate[2] + abs(gate[1] - s), gate
        return best

    def to(self, shape) -> tuple[float | None, list[tuple[float, float]], list[int | None]]:
        """Metres to a place, the way there, and the edge of the net under each piece of it."""
        best = None
        for n, s, beside in self.net.doors(shape):
            far, before = self.along(n, s)
            if far < math.inf and (best is None or far + beside < best[0]):
                best = far + beside, before, n, s
        if best is None:
            return None, [], []
        far, before, n, s = best
        spot = self.net.lines[n].interpolate(s)
        path, used = [shapely.shortest_line(spot, shape).coords[1], spot.coords[0]], [None]
        gate = before if isinstance(before, tuple) else None
        while gate is None:
            path.append(self.net.at[before])
            used.append(n)
            if self.back[before] is None:
                gate = self.first[before]
                n = gate[0]
            else:
                before, n = self.back[before]
        foot = self.net.lines[gate[0]].interpolate(gate[1])
        path += [foot.coords[0], shapely.shortest_line(foot, self.start).coords[1]]
        used += [n, None]
        return far, path[::-1], used[::-1]


def walks(net: Net, start) -> Walks:
    gates = net.doors(start)
    if not gates:
        raise DrawingError(f"No street within {GATE:.0f} m of the plot is on the map. Move the "
                           "plot nearer to a street.")
    far, back, first, queue = {}, {}, {}, []
    for gate in gates:
        a, b, long, _ = net.edges[gate[0]]
        for node, run in ((a, gate[1]), (b, long - gate[1])):
            heapq.heappush(queue, (gate[2] + run, node, -1, -1, gate))
    while queue:
        d, node, before, edge, gate = heapq.heappop(queue)
        if node in far:
            continue
        far[node], back[node], first[node] = d, (before, edge) if before >= 0 else None, gate
        for other, long, n in net.next[node]:
            if other not in far:
                heapq.heappush(queue, (d + long, other, node, n, gate))
    return Walks(net, start, gates, far, back, first)


def _turn(v) -> float:
    return math.atan2(v[1], v[0])


def _left(v, ahead, back) -> bool:
    """On which side of a road one is that comes from ``back`` and goes on to ``ahead``."""
    full = 2 * math.pi
    return (_turn(v) - _turn(ahead)) % full < (_turn(back) - _turn(ahead)) % full


def beside_highway(net: Net, path, used) -> float:
    """Metres along a trunk road: other programs never send people there."""
    return sum(math.dist(a, b) for a, b, n in zip(path, path[1:], used)
               if n is not None and net.ways[net.edges[n][3]].kind == "trunk")


def crossings(net: Net, path: list[tuple[float, float]], used: list[int | None]) -> int:
    """How often a way changes the side of a big road. Two carriageways are one road.
    ``used``: the edge of the net under each piece of the way, None beside the streets."""
    def big(n) -> bool:
        return n is not None and net.ways[net.edges[n][3]].kind in BIG

    def arms(k: int) -> list[np.ndarray]:
        """Where big roads go from this point of the way."""
        node = net.known.get(path[k])
        if node is not None:
            return [np.subtract(net.at[o], path[k]) for o, _, n in net.next[node] if big(n)]
        on = next((n for n in (used[k - 1] if k else None, used[k] if k < len(used) else None)
                   if big(n)), None)
        if on is None:
            return []
        way = np.subtract(net.at[net.edges[on][1]], net.at[net.edges[on][0]])
        return [way, -way]

    def other(ahead, all_):
        """The arm that goes most nearly the other way."""
        most = min(all_, key=lambda v: v @ ahead / max(np.hypot(*v), 1e-9))
        return most if most @ ahead < 0 else -ahead

    run, at = np.concatenate([[0], np.cumsum([math.dist(a, b) for a, b in zip(path, path[1:])])
                              ]), []
    k = 1
    while k < len(path) - 1:
        here = arms(k)
        if not here or big(used[k - 1]):
            k += 1
            continue
        end = k
        while end < len(used) and big(used[end]):
            end += 1
        if end < len(path) - 1:
            came, goes = np.subtract(path[k - 1], path[k]), np.subtract(path[end + 1], path[end])
            if end == k:
                ahead = here[0]
                back, last = other(ahead, here), ahead
                before = back
            else:
                ahead = np.subtract(path[k + 1], path[k])
                back = other(ahead, here)
                before = np.subtract(path[end - 1], path[end])
                last = other(before, arms(end))
            if np.hypot(*came) > 0.5 and np.hypot(*goes) > 0.5 and \
                    _left(came, ahead, back) != _left(goes, last, before):
                at.append((run[k], run[end]))
        k = end + 1
    return sum(1 for n, s in enumerate(at) if not n or s[0] - at[n - 1][1] > 40)


# --------------------------------------------------------------------------- #
# What is near
# --------------------------------------------------------------------------- #

def trips(place: Place, made: Walks, plot) -> dict[str, list[Trip]]:
    """Every place that the map knows, the shortest walk first."""
    out: dict[str, list[Trip]] = {}
    for kind, name, shape in place.spots:
        straight = shape.distance(plot)
        if straight > place.reach:
            continue
        far, path, used = made.to(shape) if straight else (0.0, [], [])
        out.setdefault(kind, []).append(Trip(kind, name, shape, straight, far, path, used))
    for found in out.values():
        found.sort(key=lambda t: (t.metres is None, t.metres or 0, t.straight))
    return out


def homes(place: Place, made: Walks, plot, reach: float = FAR) -> tuple[int, int, float]:
    """Buildings within this distance in a straight line, those within it on foot, and how much
    longer the walk is than the straight line (the middle one of all)."""
    near = [b.shape for b in place.buildings if b.shape.distance(plot) <= reach]
    if not near:
        return 0, 0, 0.0
    tree, ratio, inside = made.net.tree, [], 0
    for shape in near:
        n = tree.query_nearest(shape, all_matches=False)
        edge = made.net.lines[int(n[0])]
        s = edge.project(shape.centroid)  # the door is in the middle of the front
        far = made.along(int(n[0]), s)[0] + edge.interpolate(s).distance(shape)
        inside += far <= reach
        straight = shape.distance(plot)
        if straight >= 100 and far < math.inf:
            ratio.append(far / straight)
    return len(near), inside, float(np.median(ratio)) if ratio else 0.0


def between(place: Place, trip: Trip, plot) -> str:
    """What makes a walk so much longer than the straight line."""
    line = shapely.shortest_line(plot, trip.shape)
    for kind, words in (("rail", "the railway"), ("river", "the river"), ("canal", "the canal")):
        if any(w.kind == kind and w.line.intersects(line) for w in place.lines):
            return f"{words} lies between"
    if any(w.intersects(line) for _, w in place.water):
        return "water lies between"
    return "no street on the map goes there directly"


# --------------------------------------------------------------------------- #
# Public transport
# --------------------------------------------------------------------------- #

def level(index: float) -> str:
    return next(name for top, name in LEVELS if round(index, 2) <= top)


def access(wanted: tuple[Service, ...], near: dict[str, list[Trip]], speed: float) -> Access:
    """Tables 2.1 and 2.2 of the method: walk, wait, and then as often as if it came to the door."""
    rides = []
    for s in wanted:
        kind, most, late = MODES[s.mode]
        metres, stop = s.metres, s.stop
        if metres is None:
            found = [t for t in near.get(kind, []) if t.metres is not None]
            if s.stop:
                named = [t for t in found if s.stop.casefold() in t.name.casefold()]
                if not named:
                    names = sorted({t.name for t in found if t.name})
                    raise DrawingError(
                        f"No stop “{s.stop}” is on the map near the plot. " + (
                            f"It knows: {', '.join(names[:12])}. " if names else "")
                        + "Or write the walk, like 350 m.")
                found = named
            if found:
                metres, stop = found[0].metres, found[0].name
        ride = Ride(s, metres, stop, metres is not None and metres <= most)
        if metres is None:
            ride.why = "no stop on the map"
        elif not ride.counts:
            ride.why = f"further than {most:.0f} m"
        else:
            ride.wait = 30 / s.often + late
            ride.total = metres / speed + ride.wait
            ride.door = 30 / ride.total
        rides.append(ride)
    for a in rides:  # of a route with several stops only the nearest counts
        same = [b for b in rides if b.counts and (b.service.mode, b.service.name.casefold()) == (
            a.service.mode, a.service.name.casefold())]
        if a.counts and a is not max(same, key=lambda b: b.door):
            a.counts, a.why = False, "the same route has a better stop"
    index = 0.0
    for mode in MODES:
        use = sorted((r for r in rides if r.counts and r.service.mode == mode),
                     key=lambda r: -r.door)
        for n, r in enumerate(use):
            r.weight = 0.5 if n else 1.0
            index += r.weight * r.door
    return Access(rides, index, level(index))


# --------------------------------------------------------------------------- #
# The sheets
# --------------------------------------------------------------------------- #

def _bands(made: Walks):
    """The streets cut where the walk passes 300, 500 and 800 m."""
    out: list[list] = [[] for _ in range(len(NEAR) + 1)]
    for n, (a, b, long, _) in enumerate(made.net.edges):
        da, db = made.far.get(a, math.inf), made.far.get(b, math.inf)
        cuts = {0.0, long}
        cuts.update(g[1] for g in made.gates if g[0] == n)
        if max(da, db) < math.inf:
            cuts.add(min(long, max(0.0, (db + long - da) / 2)))  # where both ways are as long
        for top in NEAR:
            cuts.update(c for c in (top - da, long - (top - db)) if 0 < c < long)
            for g in made.gates:
                if g[0] == n:
                    cuts.update(c for c in (g[1] + top - g[2], g[1] - top + g[2]) if 0 < c < long)
        cuts = sorted(cuts)
        for s, t in zip(cuts, cuts[1:]):
            if t - s > 0.01:
                far = made.along(n, (s + t) / 2)[0]
                band = bisect_right(NEAR, far - 1e-6) if far < math.inf else len(NEAR)
                out[band].append(shapely.ops.substring(made.net.lines[n], s, t))
    return out


def _ten(metres: float) -> int:
    return int(round(metres, -1))


def _name(t: Trip) -> str:
    return t.name or "no English name on the map"


def make(place: Place, wish: Wish) -> list[Drawing]:
    plot, _ = analysis.stand(place, analysis.Wish(wish.x, wish.y, wish.wide, wish.deep, wish.turn))
    made = walks(Net(place), plot)
    near = trips(place, made, plot)
    for found in near.values():
        for t in found[:1]:
            t.crossed = crossings(made.net, t.path, t.used)
            t.fast = beside_highway(made.net, t.path, t.used)
    got = access(wish.services, near, wish.speed) if wish.services else None
    out = [_walking(place, plot, made, near, got, wish)]
    if got:
        out.append(_riding(got, wish))
    x, y = plot.centroid.coords[0]
    for d in out:
        d.more |= {"plot": [round(x, 2), round(y, 2)], "facts": out[0].more["facts"]}
    return out


def _walking(place, plot: Polygon, made: Walks, near, got: Access | None, wish: Wish) -> Drawing:
    x, y = plot.centroid.coords[0]
    reach = min(FAR, place.reach - max(abs(x), abs(y)))
    frame = box(x - reach, y - reach, x + reach, y + reach)
    d = Drawing(frame.bounds, "Walking", colors={
        "BUILDINGS": 8, "ROADS": 9, "WATER": 5, "GREEN": 3, "PLOT": 1, "RAILWAY": 7, "WALK 300": 3,
        "WALK 500": 62, "WALK 800": 30, "WALK FAR": 8, "ROUTES": 5, "PLACES": 1})
    analysis._map(d, place, frame)
    names = [f"WALK {top:.0f}" for top in NEAR] + ["WALK FAR"]
    for lines, layer, tone in reversed(list(zip(_bands(made), names, (*TONES, BEYOND)))):
        joined = shapely.line_merge(shapely.union_all(lines)).intersection(frame)
        for part in shapely.get_parts(joined):
            if part.geom_type == "LineString":
                d.line(part.coords, layer, tone, 0.25 if layer == "WALK FAR" else 0.6)
    room = analysis._Room(d)
    d.area(plot, "PLOT", RED, "#7c1a13", 0.5)
    room.put((x, plot.bounds[1] - d.mm(3)), "PLOT", "PLOT", 2.6, color=RED, bold=True, keep=True)
    first = {k: f[0] for k, f in near.items() if f[0].metres is not None}
    for t in first.values():
        if len(t.path) > 1 and t.metres <= FAR:
            line = LineString(t.path).intersection(frame)
            for part in shapely.get_parts(line):
                if part.geom_type == "LineString":
                    d.line(part.coords, "ROUTES", "#2c5fa8", 0.35, dash=True)
    dots = []
    for t in sorted((t for f in near.values() for t in f if t.metres is not None),
                    key=lambda t: (t is not first[t.kind], t.metres)):
        at = t.shape.centroid
        if not frame.contains(at) or any(at.distance(o) < d.mm(2) for o in dots):
            continue
        text = f"{t.name or t.kind}, {_ten(t.metres)} m"
        if room.put((at.x + d.mm(1.6), at.y), text, "PLACES", 1.6, align="left", color="#7b2c1d",
                    bold=t is first[t.kind]):
            dots.append(at)
            d.area(at.buffer(d.mm(0.9)), "PLACES", RED, "#ffffff", 0.13)
    analysis._streets(room, place, frame)
    analysis._north(d)
    _checks(d, place, plot, near, first, got)

    rows = []
    for kind in around.KINDS:
        if t := first.get(kind):
            close = sum(1 for o in near[kind] if o.metres is not None and o.metres <= FAR)
            rows.append([kind, _name(t), _ten(t.metres), math.ceil(t.metres / wish.speed),
                         _ten(t.straight), t.crossed, close])
    if rows:
        d.table("The shortest walk", ["What", "Name", "Walk, m", "Min", "Straight, m",
                                      "Big roads", "In 800 m"], rows)
    lost = [[k, _name(t), _ten(t.straight)] for k, f in near.items() for t in f
            if t.metres is None]
    if lost:
        d.table("No way on the map", ["What", "Name", "Straight, m"], lost[:12])
    everyone, inside, longer = homes(place, made, plot, min(FAR, reach))
    lengths = [sum(p.length for p in part) for part in _bands(made)]
    rows = [[f"Streets and paths within {top:.0f} m on foot, km",
             round(sum(lengths[:n + 1]) / 1000, 1)] for n, top in enumerate(NEAR)]
    if everyone:
        rows += [[f"Buildings within {min(FAR, reach):.0f} m in a straight line", everyone],
                 ["of them within the same distance on foot, %", round(100 * inside / everyone)]]
    if longer:
        rows.append(["A walk is longer than the straight line by, %", round(100 * (longer - 1))])
    d.table("The streets around", None, rows, digits=1)
    d.table("Colours of the streets", None, [
        ["Green", "up to 300 m on foot"], ["Light green", "300 to 500 m"],
        ["Orange", "500 to 800 m"], ["Grey", "further, or no way to it"]])
    d.notes += [MAPS, "A walk goes from the edge of the plot to the nearest street and along "
                "streets and paths. The gate of a place is taken on the side nearest to a street.",
                f"Minutes at {wish.speed:.0f} m a minute. Old people and children need longer, and "
                "waiting at a crossing is not in it.",
                "The map does not say how good the footpath is, if it is lit or if it is blocked. "
                "Walk it once.",
                f"Centre of the map: {place.lat:.6f}, {place.lon:.6f}. 1 unit is 1 m, up is north."]
    told = {k: round(first[w].metres) for k, w in (
        ("walk.bus", "Bus stop"), ("walk.station", "Railway or metro station"),
        ("walk.school", "School"), ("walk.health", "Hospital or clinic"),
        ("walk.market", "Market or grocery"), ("walk.park", "Park or garden")) if w in first}
    if got:
        told |= {"transit.index": round(got.index, 2), "transit.level": got.level}
    d.more |= {"facts": told}
    return d


def _checks(d: Drawing, place, plot, near, first, got: Access | None) -> None:
    for kind in DAILY:
        t = first.get(kind)
        if t is None:
            d.check(None, f"{kind}: none on the map that can be walked to",
                    "The map may miss small ones. Ask on the spot")
        else:
            d.check(True if t.metres <= FAR else None, f"{kind}: {_ten(t.metres)} m on foot",
                    "The national guidelines (URDPFI 8.4.10.2) want schools, health and markets "
                    "within 300 to 800 m" + ("" if t.metres <= FAR else
                                             ". The map may miss a nearer one"))
    t = first.get("Bus stop")
    if t is None:
        d.check(None, "Bus stop: none on the map that can be walked to", "Ask the bus company")
    else:
        d.check(True if t.metres <= 400 else None,
                f"Bus stop: {_ten(t.metres)} m on foot", "Good is up to 400 m")
    far = [t for f in near.values() for t in f if t.metres is not None and t.straight >= 50
           and t.straight <= 500 and t.metres > 2 * t.straight and t.metres - t.straight > 200]
    for t in sorted(far, key=lambda t: t.straight - t.metres)[:3]:
        d.check(None, f"{t.name or t.kind}: {_ten(t.straight)} m away, but "
                f"{_ten(t.metres)} m on foot", between(place, t, plot).capitalize())
    for t in first.values():
        if t.kind in DAILY and t.crossed and t.metres <= FAR:
            d.check(None, f"{t.kind}: {t.crossed} big road{'s' if t.crossed > 1 else ''} to cross",
                    "Look if there is a safe crossing")
    for t in first.values():
        if t.kind in (*DAILY, "Bus stop", "Railway or metro station") and t.fast > 30:
            d.check(None, f"{t.kind}: {_ten(t.fast)} m of the walk go along a highway",
                    "If it has no footpath, the real way is longer")
    if got:
        d.check(None if got.index else False, f"Public transport: level {got.level}, index "
                f"{number_(got.index)}", "From 0, worst, to 6b, best, by the method of London. "
                "It says how near and how often, not where it goes or how full it is")


def number_(v: float) -> str:
    return f"{v:.2f}"


def _riding(got: Access, wish: Wish) -> Drawing:
    """How often each service would feel if it came to the door: one bar for each."""
    rides = sorted(got.rides, key=lambda r: (-r.weight * r.door, r.service.name))[:30]
    top = max([r.weight * r.door for r in rides] + [1.0])
    step, wide = 1.0, 20.0
    high = step * len(rides)
    d = Drawing((-9.0, -1.6, wide + 4, high + 0.8), "Public transport", graph=True, colors={
        "BARS": 3, "WORDS": 7})
    for n, r in enumerate(rides):
        y = high - (n + 0.5) * step
        d.text((-0.3, y), f"{r.service.mode.capitalize()} {r.service.name}", "WORDS", 2.4,
               align="right")
        value = r.weight * r.door
        if value:
            d.area(box(0, y - 0.32, wide * value / top, y + 0.32), "BARS",
                   TONES[0] if r.weight == 1 else TONES[1])
        d.text((wide * value / top + 0.3, y), number_(value) if value else f"0: {r.why}", "WORDS",
               2.2, align="left", color=INK if value else SOFT)
    d.line([(0, 0), (0, high)], "WORDS", SOFT, 0.18)
    d.text((0, -0.7), f"Index {number_(got.index)}: level {got.level}", "WORDS", 3.2, bold=True,
           align="left")
    d.check(None if got.index else False, f"Level {got.level}, index {number_(got.index)}",
            "0 is the worst, 6b the best")
    d.table("Each service", ["Service", "Stop", "An hour", "Walk, m", "Walk, min", "Wait, min",
                             "Together, min", "At the door", "Weight"],
            [[f"{r.service.mode.capitalize()} {r.service.name}", r.stop or "as typed" if
              r.metres is not None else "none", r.service.often,
              "" if r.metres is None else round(r.metres), *(
                  (r.metres / wish.speed, r.wait, r.total, r.door, r.weight) if r.counts
                  else ("", "", r.why, "", 0))] for r in got.rides], digits=2)
    d.table("Levels", ["Level", "Index up to"], [
        [name, "more" if top == math.inf else top] for top, name in LEVELS], digits=1)
    d.notes += ["Method: Transport for London, Assessing transport connectivity in London, tables "
                "2.1 and 2.2. Wait: half the time between two, and 2 minutes more for a bus, 0.75 "
                "for a train, metro or tram. Up to 640 m to a bus and 960 m to the others.",
                "At the door: 30 divided by walk and wait. The best of each kind counts whole, "
                "the others half.",
                "The levels were made for London. Use them to compare places, not as a rule in "
                "India.",
                "How often they come is as typed. Take the busiest hour of a working day, the "
                "busier direction."]
    return d
