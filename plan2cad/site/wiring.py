"""A first electrical layout: lights, fans, sockets, switchboards and circuits for every room."""

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import Point, Polygon

from ..model import DrawingError
from . import board, fitout
from .drawing import INK, SOFT, Drawing
from .rooms import Opening, Plan, Room

# What a room gets: square metres for one light, for one fan (0: none), then 6 A sockets,
# 16 A sockets, and special points. Usual numbers of Indian homes: the architect changes them.
NEEDS = {
    "bed": (9, 16, 3, 1, ("ac",)), "living": (9, 14, 4, 2, ("ac",)), "work": (7, 12, 3, 1, ()),
    "room": (9, 14, 2, 1, ()), "kitchen": (8, 0, 3, 2, ("exhaust",)),
    "toilet": (5, 0, 1, 0, ("geyser", "exhaust")), "passage": (6, 0, 1, 0, ()),
    "store": (8, 0, 1, 0, ()), "outside": (8, 0, 1, 0, ()), "stair": (8, 0, 0, 0, ()),
}
WATTS = {"light": 20, "fan": 60, "exhaust": 60, "socket": 100, "power": 1000, "ac": 2000,
         "geyser": 2000}
TITLES = {"light": "Light", "fan": "Ceiling fan", "exhaust": "Exhaust fan",
          "socket": "Socket 6 A", "power": "Socket 16 A", "ac": "AC point 16 A",
          "geyser": "Geyser point 16 A"}
SMALL = ("light", "fan", "exhaust", "socket")
MOST_POINTS, MOST_WATTS = 10, 800
LAMP, POWER, WIRE, BOARD = "#c47a00", "#b3261e", "#7d8896", "#1f4fa3"


@dataclass
class Spot:
    kind: str
    at: np.ndarray
    way: np.ndarray | None = None  # into the room, for a point on a wall


@dataclass
class Wired:
    room: Room
    board: Spot | None
    spots: list[Spot] = field(default_factory=list)
    light: str = ""  # circuit names
    power: list[str] = field(default_factory=list)


def _free(room: Room, margin: float = 0.12) -> list[tuple[int, float, float]]:
    """Stretches of wall without door, window or door leaf."""
    out = []
    for n, (_, _, length) in enumerate(room.sides):
        spans = [(margin, length - margin)]
        for a, b, _ in room.cuts(n):
            spans = [r for s, e in spans for r in ((s, min(e, a - margin)),
                                                   (max(s, b + margin), e)) if r[1] - r[0] > 0.1]
        out += [(n, a, b) for a, b in spans if b - a > 0.1]
    return out


def _wall(room: Room, side: int, t: float) -> tuple[np.ndarray, np.ndarray]:
    p, d, _ = room.sides[side]
    return p + d * t, np.array([-d[1], d[0]])


def _board(room: Room, door: Opening) -> Spot | None:
    """Beside the door, on the side of the handle, and not behind the leaf."""
    best = None
    for n in range(len(room.sides)):
        for a, b, o in room.cuts(n, "door"):
            if o is not door:
                continue
            for t, end in ((a - 0.2, a), (b + 0.2, b)):
                if not 0.08 < t < room.sides[n][2] - 0.08:
                    continue
                at, way = _wall(room, n, t)
                edge, _ = _wall(room, n, end)
                cost = 0.0
                if o.hinge is not None and np.hypot(*(edge - o.hinge.coords[0])) < 0.3:
                    cost += 1  # behind the open door
                if any(s - 0.05 < t < e + 0.05 for s, e, x in room.cuts(n) if x is not o):
                    cost += 3
                if best is None or cost < best[0]:
                    best = cost, Spot("board", at, way)
    if best:
        return best[1]
    # no wall beside it: the nearest free piece of wall
    spans = _free(room)
    if not spans:
        return None
    goal = np.array(door.shape.centroid.coords[0])
    spots = [_wall(room, n, t) for n, a, b in spans for t in np.arange(a, b + 0.01, 0.1)]
    at, way = min(spots, key=lambda s: np.hypot(*(s[0] - goal)))
    return Spot("board", at, way)


def _ceiling(room: Room, lights: int, fans: int) -> list[Spot]:
    """Fans in the middle of equal parts of the ceiling, lights between and beside them."""
    x0, y0, x1, y1 = shapely.maximum_inscribed_circle(room.shape).envelope.bounds
    ring = shapely.maximum_inscribed_circle(room.shape)
    centre = np.array(ring.coords[0])
    a0, b0, a1, b1 = room.shape.bounds
    long = 0 if a1 - a0 >= b1 - b0 else 1
    way = np.eye(2)[long]
    line = room.shape.intersection(shapely.LineString([centre - way * 50, centre + way * 50]))
    line = min(shapely.get_parts(line), key=lambda g: g.distance(Point(centre)))
    p = shapely.get_coordinates(line)
    low, high = p[:, long].min(), p[:, long].max()

    def spread(count):
        for i in range(count):
            q = centre.copy()
            q[long] = low + (high - low) * (i + 0.5) / count
            yield q

    out = [Spot("fan", q) for q in spread(fans)]
    if not fans:
        return out + [Spot("light", q) for q in spread(lights)]
    # between the fans and the ends, never under the blades
    ends = [low + (high - low) * f for f in np.linspace(0, 1, 2 * (fans + 1) + 1)[1::2]]
    spots = []
    for v in ends:
        q = centre.copy()
        q[long] = v
        if min(abs(v - s.at[long]) for s in out) < 0.75:  # beside the blades
            q[1 - long] += 0.75 * ring.length
        spots.append(q)
    while len(spots) < lights:
        spots += [q * 1 + np.eye(2)[1 - long] * -1.5 * (q[1 - long] - centre[1 - long])
                  for q in spots[:lights - len(spots)]]
    return out + [Spot("light", q) for q in spots[:max(lights, 2)]]


def _walls(room: Room, board: Spot | None, count: int, taken: list[np.ndarray]) -> list:
    """Places for points along the free walls, as far from each other as they can be."""
    spots = [_wall(room, n, t) for n, a, b in _free(room) for t in np.arange(a, b + 0.01, 0.1)]
    if not spots:
        return []
    xy = np.array([s[0] for s in spots])
    seen = [*taken, *([board.at] if board else [])]
    near = np.min([np.hypot(*(xy - q).T) for q in seen], axis=0) if seen else np.full(len(xy), 9.)
    out = []
    for _ in range(count):
        n = int(np.argmax(near))
        if near[n] < 0.3:
            break
        out.append(spots[n])
        near = np.minimum(near, np.hypot(*(xy - xy[n]).T))
    return out


def wire(plan: Plan) -> tuple[list[Wired], Spot | None]:
    out = []
    for room in plan.rooms:
        if room.kind == "shaft" or room.shape.area < 0.9:
            continue
        light, fan, small, big, more = NEEDS[room.kind]
        doors = [o for o in room.openings if o.kind == "door"]
        main = max(doors, key=lambda o: _worth(plan, room, o), default=None)
        inside = room
        if room.kind == "toilet" and main:  # keep the switches out of the wet room
            inside = next((r for r in plan.rooms if r is not room and any(
                o is main for o in r.openings)), room)
        board = _board(inside, main) if main else None
        area = room.shape.area
        w = Wired(room, board)
        w.spots = _ceiling(room, max(1, round(area / light)),
                           max(1, round(area / fan)) if fan and area > 5 else 0)
        fits = []
        if room.kind in ("kitchen", "toilet"):
            own = room.lines and sum(s.length for s in room.lines) > 1.5
            fits = fitout.drawn(room) if own else (
                fitout.kitchen(room) if room.kind == "kitchen" else fitout.toilet(room))[0]
        taken = []
        if "ac" in more:  # high on a wall to the open air, beside or above the window
            glass = [(n, a, b) for n in range(len(room.sides))
                     for a, b, _ in room.cuts(n, "window")]
            if glass:
                n, a, b = max(glass, key=lambda g: g[2] - g[1])
                w.spots.append(Spot("ac", *_wall(room, n, (a + b) / 2)))
            else:
                w.spots += [Spot("ac", *s) for s in _walls(room, board, 1, [])]
            taken.append(w.spots[-1].at)
        if "exhaust" in more:
            glass = [(n, a, b) for n in range(len(room.sides))
                     for a, b, _ in room.cuts(n, "window")]
            if glass:
                n, a, b = glass[0]
                w.spots.append(Spot("exhaust", *_wall(room, n, b - 0.15)))
        if "geyser" in more:
            shower = next((f for f in fits if f.kind == "shower"), None)
            if shower:
                w.spots.append(Spot("geyser", *_wall(room, shower.side, shower.a + 0.15)))
            else:
                w.spots += [Spot("geyser", *s) for s in _walls(room, board, 1, taken)]
        if room.kind == "kitchen" and any(f.kind == "counter" for f in fits):
            top = [f for f in fits if f.kind == "counter"]
            wet = [np.array(f.shape.centroid.coords[0]) for f in fits if f.kind in ("sink", "hob")]
            spots = [_wall(room, f.side, t) for f in top for t in np.arange(f.a + .2, f.b - .15, .1)
                     if not any(a - 0.05 < t < b + 0.05 for a, b, _ in room.cuts(f.side))]
            spots = [s for s in spots if all(np.hypot(*(s[0] - q)) > 0.55 for q in wet)]
            kinds = ["power", "socket", "power", "socket", "socket"][:small + big]
            for k, s in zip(kinds, _far(spots, len(kinds))):
                w.spots.append(Spot(k, *s))
        elif room.kind == "toilet":
            basin = next((f for f in fits if f.kind == "basin"), None)
            if basin:
                w.spots.append(Spot("socket", *_wall(room, basin.side, min(
                    basin.b + 0.12, room.sides[basin.side][2] - 0.05))))
        else:
            kinds = [*["power"] * big, *["socket"] * small]
            for k, s in zip(kinds, _walls(room, board, len(kinds), taken)):
                w.spots.append(Spot(k, *s))
        out.append(w)
    return out, _supply(plan, out)


def _far(spots: list, count: int) -> list:
    if not spots:
        return []
    xy = np.array([s[0] for s in spots])
    out, near = [], np.hypot(*(xy - xy.mean(0)).T)
    for _ in range(count):
        n = int(np.argmax(near))
        if out and near[n] < 0.3:
            break
        near = np.minimum(near if out else np.full(len(xy), 99.0), np.hypot(*(xy - xy[n]).T))
        out.append(spots[n])
    return out


def _worth(plan: Plan, room: Room, door: Opening) -> float:
    """People come in through the passage or living room, not through the toilet."""
    kinds = [r.kind for r in plan.rooms if r is not room and any(o is door for o in r.openings)]
    rank = {"passage": 5, "living": 4, "room": 3, "bed": 3, "work": 3, "stair": 3, "kitchen": 2}
    return max((rank.get(k, 0) for k in kinds), default=2.5) + 0.1 * door.width


def _supply(plan: Plan, wired: list[Wired]) -> Spot | None:
    """The distribution board: inside the front door."""
    out = []
    for w in wired:
        for door in (o for o in w.room.openings if o.kind == "door"):
            beyond = [r.kind for r in plan.rooms if r is not w.room and any(
                o is door for o in r.openings)]
            if (not beyond or beyond == ["stair"]) and w.room.kind in (
                    "living", "passage", "work", "room"):
                out.append((door.width + (w.room.kind in ("living", "passage")), w.room, door))
    if not out:
        return next((Spot("supply", w.board.at, w.board.way) for w in wired if w.board), None)
    _, room, door = max(out, key=lambda q: q[0])
    beside = _board(room, door)
    if beside is None:
        return None
    n = int(np.argmin([abs((beside.at - p) @ np.array([-d[1], d[0]])) + (0 if -0.1 < (
        beside.at - p) @ d < length + 0.1 else 9) for p, d, length in room.sides]))
    p, d, length = room.sides[n]
    t = (beside.at - p) @ d
    door_t = (np.array(door.shape.centroid.coords[0]) - p) @ d
    t += math.copysign(0.45, t - door_t)
    return Spot("supply", *_wall(room, n, min(max(t, 0.1), length - 0.1)))


def circuits(wired: list[Wired]) -> list[dict]:
    """Rooms that lie together share a circuit, until it has ten points or 800 watts."""
    out: list[dict] = []
    left = [w for w in wired if any(s.kind in SMALL for s in w.spots)]
    at = np.zeros(2)
    count = 0
    while left:
        count += 1
        name, points, watts, rooms = f"L{count}", 0, 0, []
        while True:
            fit = [w for w in left if not rooms or (
                points + _points(w)[0] <= MOST_POINTS and watts + _points(w)[1] <= MOST_WATTS)]
            if not fit:
                break
            w = min(fit, key=lambda w: np.hypot(*(np.array(w.room.shape.centroid.coords[0]) - at)))
            left.remove(w)
            n, load = _points(w)
            points, watts = points + n, watts + load
            w.light, at = name, np.array(w.room.shape.centroid.coords[0])
            rooms.append(w.room.name)
        out.append({"name": name, "rooms": rooms, "points": points, "watts": watts,
                    "wire": "1.5", "breaker": "10 A"})
    number = 0
    for w in wired:
        big = [s for s in w.spots if s.kind == "power"]
        for group in ([big[i:i + 2] for i in range(0, len(big), 2)]
                      + [[s] for s in w.spots if s.kind in ("ac", "geyser")]):
            number += 1
            w.power.append(f"P{number}")
            special = group[0].kind != "power"
            out.append({"name": f"P{number}", "rooms": [w.room.name + (
                f" ({group[0].kind.upper() if group[0].kind == 'ac' else group[0].kind})"
                if special else "")], "points": len(group),
                "watts": sum(WATTS[s.kind] for s in group), "wire": "4", "breaker": "20 A"})
    return out


def _points(w: Wired) -> tuple[int, int]:
    small = [s for s in w.spots if s.kind in SMALL]
    return len(small), sum(WATTS[s.kind] for s in small)


# --------------------------------------------------------------------------- #
# The sheet
# --------------------------------------------------------------------------- #


def sheet(plan: Plan, compose, pane, tall: float = 3.0) -> list[Drawing]:
    wired, supply = wire(plan)
    lines = circuits(wired)
    made, why = None, ""
    try:
        made = board.solve(wired, supply, lines, WATTS, tall)
    except DrawingError as e:  # the layout stands without a board
        why = str(e)
    x0, y0, x1, y1 = plan.filled.bounds
    leaves = [o.swing for o in plan.openings if o.swing is not None]
    if leaves:
        a0, b0, a1, b1 = shapely.union_all(leaves).bounds
        x0, y0, x1, y1 = min(x0, a0), min(y0, b0), max(x1, a1), max(y1, b1)

    def draw(d: Drawing, x, y):
        from .details import _openings

        shift = np.array([x - x0, y - y0])

        def put(s):
            return shapely.affinity.translate(s, *shift)

        d.area(put(plan.walls), "A-WALL", "#e3e6eb", "#8b95a1", 0.18)
        _openings(d, plan.openings, put)
        for w in wired:
            for s in w.spots:
                if w.board and s.kind in ("light", "fan", "exhaust"):
                    _curve(d, w.board.at + shift, s.at + shift)
        for w in wired:
            for s in w.spots:
                _sign(d, s, shift)
            if w.board:
                _box(d, w.board, shift, "S", BOARD, w.light)
            low = w.room.shape.bounds
            middle = shapely.maximum_inscribed_circle(w.room.shape)
            c = np.array(middle.coords[0]) + shift
            if w.room.name != "Room":
                size = min(2.0, 2.0 * 0.8 * (low[2] - low[0]) / max(
                    0.62 * d.mm(2.0) * len(w.room.name), 1e-6))
                d.text(c - (0, min(0.55 * middle.length, 0.45 + d.mm(2))), w.room.name.upper(),
                       "TEXT", size, color=SOFT)
        if supply:
            _box(d, supply, shift, "DB", "#7a1fa2", "")

    out = compose("Electrical layout", [pane("Lights, fans, sockets and switches", x1 - x0,
                                             y1 - y0, draw)], (8.0, 6.0))
    count = {k: sum(s.kind == k for w in wired for s in w.spots) for k in TITLES}
    total = sum(c["watts"] for c in lines)
    heavy = [c["name"] for c in lines if c["name"][0] == "L" and (
        c["points"] > MOST_POINTS or c["watts"] > MOST_WATTS)]
    out.check(not heavy or None, f"{sum(c['name'][0] == 'L' for c in lines)} light circuits, each "
              f"with at most {MOST_POINTS} points and {MOST_WATTS} W" if not heavy else
              f"Circuit {', '.join(heavy)} has more than {MOST_POINTS} points or {MOST_WATTS} W",
              "CPWD general specifications for electrical works")
    bare = [w.room.name for w in wired if w.board is None]
    out.check(not bare or None, "Every room has its switches beside the door, on the handle side"
              if not bare else f"No door was found for {', '.join(bare[:6])}")
    wet = [w.room.name for w in wired if w.room.kind == "toilet" and w.board and
           w.room.shape.buffer(-0.02).distance(Point(w.board.at)) < 0.05]
    if any(w.room.kind == "toilet" for w in wired):
        out.check(None if wet else True, "Toilet switches are outside the toilet" if not wet else
                  f"Switches are inside {', '.join(wet)}")
    out.check(None, f"Connected load {total / 1000:.1f} kW", "What runs at once, wires and "
              "breakers: next sheet. The electrical engineer decides, and designs the earthing")
    out.table("Points", ["Point", "Number", "W each", "W"], [
        [TITLES[k], n, WATTS[k], n * WATTS[k]] for k, n in count.items() if n])
    out.table("Circuits", ["Circuit", "Rooms", "Points", "W", "Wire, sq mm", "Breaker"], [
        [w.name, ", ".join(w.rooms), w.points, w.watts, f"{w.wire:g}", f"{w.breaker} A"]
        for w in made.ways] if made else [
        [c["name"], ", ".join(c["rooms"]), c["points"], c["watts"], c["wire"], c["breaker"]]
        for c in lines])
    if not made:
        out.check(False, f"No distribution board: {why}", "Several homes on one plan each need "
                  "a board of their own")
    out.table("Heights, m", None, [["Switchboard", 1.25], ["Sockets", 0.23],
                                   ["Sockets above a worktop", 0.23], ["Ceiling fan", 2.75],
                                   ["AC point", 2.2], ["Geyser point", 1.8]])
    out.notes += ["Switch, socket and fan heights follow a copy of the CPWD specification. Loads, "
                  "breakers, AC and geyser heights are usual values. A licensed electrical "
                  "engineer must check this sheet before work starts."]
    return [out, board.sheet(made)] if made else [out]


def _curve(d: Drawing, a, b) -> None:
    way = b - a
    side = np.array([-way[1], way[0]]) * 0.14
    t = np.linspace(0, 1, 13)[:, None]
    d.line(a * (1 - t) ** 2 + 2 * (a + way / 2 + side) * t * (1 - t) + b * t ** 2, "E-WIRE", WIRE,
           0.13, dash=True)


def _sign(d: Drawing, s: Spot, shift) -> None:
    at, r = s.at + shift, d.mm(1.5)

    def ring(q, size):
        return Polygon([(q[0] + size * math.cos(a), q[1] + size * math.sin(a))
                        for a in np.linspace(0, 2 * math.pi, 17)[:-1]])

    if s.kind == "light":
        d.area(ring(at, r), "E-LITE", "#fff3d6", LAMP, 0.25)
        k = r * 0.707
        for a, b in (((-k, -k), (k, k)), ((-k, k), (k, -k))):
            d.line([at + a, at + b], "E-LITE", LAMP, 0.18)
    elif s.kind == "fan":
        for n in range(3):
            a = math.pi / 2 + n * 2 * math.pi / 3
            way, side = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
            size = 1.8 * r
            d.area(Polygon([at, at + way * size + side * 0.22 * size,
                            at + way * size - side * 0.22 * size]), "E-LITE", "#ffffff", LAMP, 0.18)
        d.area(ring(at, 0.4 * r), "E-LITE", LAMP)
    elif s.kind == "exhaust":
        q = at + s.way * r * 1.1
        d.area(ring(q, r), "E-LITE", "#ffffff", LAMP, 0.25)
        d.text(q, "EX", "E-LITE", 1.3, color=LAMP)
    elif s.kind in ("ac", "geyser"):
        q = at + s.way * r * 1.1
        d.area(ring(q, 1.15 * r), "E-POWR", "#ffffff", POWER, 0.3)
        d.text(q, "AC" if s.kind == "ac" else "GY", "E-POWR", 1.4, color=POWER)
    else:
        way, side = s.way, np.array([-s.way[1], s.way[0]])
        half = [at + side * r * math.cos(a) + way * r * math.sin(a)
                for a in np.linspace(0, math.pi, 11)]
        big = s.kind == "power"
        d.area(Polygon(half), "E-POWR", POWER if big else "#ffffff", POWER, 0.25)
        d.line([at + way * r, at + way * 1.7 * r], "E-POWR", POWER, 0.25)


def _box(d: Drawing, s: Spot, shift, text: str, color: str, below: str) -> None:
    at, side = s.at + shift, np.array([-s.way[1], s.way[0]])
    w, t = d.mm(1.6 if len(text) == 1 else 2.4), d.mm(2.6)
    d.area(Polygon([at - side * w, at + side * w, at + side * w + s.way * t,
                    at - side * w + s.way * t]), "E-BORD", color, INK, 0.13)
    d.text(at + s.way * t / 2, text, "E-BORD", 1.6, color="#ffffff")
    if below:
        d.text(at + s.way * (t + d.mm(1.6)), below, "E-BORD", 1.5, color=color)
