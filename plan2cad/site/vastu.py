"""Vastu: in which direction the rooms of a home lie, against old texts and today's custom, and
which rooms could change places.

Vastu is custom, not law, and its sources do not agree. So every rule here says where it is from,
and each can be typed anew. "Text" is Varahamihira's Brihat Samhita, chapter 53 (translated by
N. C. Iyer, 1884), or the Agni and Matsya Purana as summed up by Sharda Devi, Architectural data in
the Puranas (2005). "Custom" is what consultants commonly ask for today; no old text is claimed.
"""

import math
import re
from dataclasses import dataclass, field, replace

import networkx as nx
import numpy as np
import shapely
from shapely.geometry import Point, box

from ..model import DrawingError
from . import comply
from .drawing import Drawing
from .rooms import Plan, Room

ZONES = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
WORDS = {"N": "north", "NE": "north-east", "E": "east", "SE": "south-east", "S": "south",
         "SW": "south-west", "W": "west", "NW": "north-west", "C": "centre"}
GOOD, BAD, OTHER = "#cdeed6", "#fbdcd8", "#eef1f5"
MOVED = "#2563c9"
MOST = 13  # rooms that can change places at once
BED = (1.8, 2.0)  # a double bed, metres


@dataclass(frozen=True)
class Rule:
    name: str
    good: tuple[str, ...]
    never: tuple[str, ...]
    source: str


RULES = {
    "kitchen": Rule("Kitchen", ("SE",), ("NE",),
                    "Text: Brihat Samhita 53.118 has it south-east. Custom: not north-east"),
    "shrine": Rule("Pooja room", ("NE",), (), "Text: Brihat Samhita 53.118"),
    "store": Rule("Store", ("SW", "NW"), (),
                  "Text: Brihat Samhita 53.118, utensils south-west, grain and valuables "
                  "north-west"),
    "master": Rule("Main bedroom", ("SW", "S"), (),
                   "Custom: south-west. Text: Agni Purana, bedroom in the south"),
    "bed": Rule("Bedroom", ("S", "SW", "W", "NW"), (),
                "Text: Agni Purana, south. Custom: west and north-west for children"),
    "living": Rule("Living room", ("N", "E", "NE"), (), "Custom"),
    "dining": Rule("Dining", ("W",), (), "Text: Agni Purana, dining in the west"),
    "study": Rule("Study", ("W", "SW"), (), "Custom"),
    "toilet": Rule("Toilet", ("NW", "W"), ("NE", "C"),
                   "Custom. Text: the Garuda Purana has the bath in the west"),
    "stair": Rule("Staircase", ("S", "SW", "W"), ("NE", "C"), "Custom"),
    "entrance": Rule("Front door", ("N", "E", "NE"), ("SW",), "Custom"),
}
_WORDS = (("shrine", r"pooja|puja|mandir|temple|dev\s?ghar|prayer"), ("dining", r"dining"),
          ("study", r"study|library|office|work"), ("master", r"master|m\.?\s?bed"))
_KINDS = {"kitchen": "kitchen", "toilet": "toilet", "stair": "stair", "bed": "bed",
          "living": "living", "store": "store", "work": "study"}
CAN_MOVE = ("kitchen", "shrine", "store", "master", "bed", "living", "dining", "study")


@dataclass
class Wish:
    north: float = 0.0  # degrees clockwise from the top of the drawing
    rules: str = ""  # own lines: "Kitchen: SE, NW; not NE"
    wet: bool = False  # may the kitchen change places as well


@dataclass
class Placed:
    room: Room
    use: str
    zone: str
    share: float  # of the room that lies in this zone
    verdict: bool | None = None  # True: wished, False: a place to avoid, None: neither
    name: str = ""  # of the use, where it has moved into another room

    def __post_init__(self) -> None:
        self.name = self.name or self.room.name


@dataclass
class Home:
    rooms: list[Room]
    frame: tuple[float, float, float, float]
    north: np.ndarray  # a unit vector on the sheet
    placed: list[Placed] = field(default_factory=list)
    door: tuple[str, bool | None, Point] | None = None  # zone, verdict, where
    moves: dict[int, int] = field(default_factory=dict)  # use of room i goes into room j
    after: list[Placed] = field(default_factory=list)
    kept: dict[int, str] = field(default_factory=dict)  # rooms that cannot change, and why

    @property
    def score(self) -> tuple[int, int, int]:
        return tally(self.placed, self.door)


def tally(placed: list[Placed], door) -> tuple[int, int, int]:
    """Rooms and front door in a wished place, in one to avoid, and all that a rule speaks of."""
    said = [p.verdict for p in placed] + ([door[1]] if door else [])
    return said.count(True), said.count(False), len(said)


def read_rules(text: str) -> dict[str, Rule]:
    """The rules with the lines of the user over them."""
    out = dict(RULES)
    known = {r.name.lower(): k for k, r in RULES.items()}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        name, colon, rest = line.partition(":")
        key = known.get(" ".join(name.lower().split()))
        if not colon or key is None:
            raise DrawingError(f"Line {n} of your rules: begin with one of "
                               f"{', '.join(r.name for r in RULES.values())} and a colon.")
        good, _, never = rest.partition(";")
        never = re.sub(r"^\s*not\b", "", never, flags=re.I)
        lists = [tuple(dict.fromkeys(re.findall(r"[A-Z]+", part.upper())))
                 for part in (good, never)]
        for zone in (*lists[0], *lists[1]):
            if zone not in ZONES and zone != "C":
                raise DrawingError(f"Line {n} of your rules: “{zone}” is no direction. Use N, NE, "
                                   "E, SE, S, SW, W, NW or C for the centre.")
        if not lists[0] or set(lists[0]) & set(lists[1]):
            raise DrawingError(f"Line {n} of your rules: write it like “Kitchen: SE, NW; not NE”.")
        out[key] = Rule(RULES[key].name, *lists, "Your own rule")
    return out


def zone_at(column: int, row: int, north: np.ndarray) -> str:
    """The direction of one of nine fields; column and row are -1, 0 or 1 from the middle."""
    if not column and not row:
        return "C"
    bearing = math.degrees(math.atan2(column, row) - math.atan2(north[0], north[1]))
    return ZONES[round(bearing / 45) % 8]


def fields(frame, north: np.ndarray) -> dict[str, object]:
    x0, y0, x1, y1 = frame
    w, h = (x1 - x0) / 3, (y1 - y0) / 3
    return {zone_at(i - 1, j - 1, north): box(x0 + i * w, y0 + j * h, x0 + (i + 1) * w,
                                              y0 + (j + 1) * h) for i in range(3) for j in range(3)}


def use_of(room: Room, main: Room | None) -> str:
    """What a rule calls this room; empty where no rule speaks of it."""
    for use, words in _WORDS:
        if re.search(words, room.name, re.I) and not (use == "study" and room.kind != "work"):
            if use != "master" or room.kind == "bed":
                return use
    if room is main:
        return "master"
    if room.name.startswith("Room") or room.kind == "store" and not re.search(
            r"stor", room.name, re.I):  # a wardrobe or dressing room is no store
        return ""
    return _KINDS.get(room.kind, "")


def _verdict(rule: Rule, zone: str) -> bool | None:
    return True if zone in rule.good else False if zone in rule.never else None


def _place(shape, cells: dict) -> tuple[str, float]:
    zone = max(cells, key=lambda z: shape.intersection(cells[z]).area)
    return zone, shape.intersection(cells[zone]).area / shape.area


def _uses(rooms: list[Room]) -> list[str]:
    beds = [r for r in rooms if r.kind == "bed"]
    named = [r for r in beds if re.search(_WORDS[3][1], r.name, re.I)]
    main = None if named or not beds else max(beds, key=lambda r: r.shape.area)
    return [use_of(r, main) for r in rooms]


def _links(plan: Plan) -> nx.Graph:
    g = nx.Graph()
    g.add_nodes_from(range(len(plan.rooms)))
    ends: dict[int, list[int]] = {}
    for i, r in enumerate(plan.rooms):
        for o in r.openings:
            if o.kind == "door":
                ends.setdefault(id(o), []).append(i)
    g.add_edges_from(e for e in ends.values() if len(e) == 2 and e[0] != e[1])
    return g


def homes_of(plan: Plan) -> tuple[list[list[int]], nx.Graph]:
    """Vastu looks at one home. A floor of flats falls apart at its stairs and common passages."""
    g = _links(plan)
    kitchens = [i for i, r in enumerate(plan.rooms) if r.kind == "kitchen"]
    if len(kitchens) < 2:
        return [list(range(len(plan.rooms)))], g
    cut = g.copy()
    cut.remove_nodes_from([i for i, r in enumerate(plan.rooms) if r.kind in ("stair", "shaft")])

    def groups(graph) -> list[set[int]]:
        return [c for c in nx.connected_components(graph) if c & set(kitchens)]

    for i in sorted((i for i in cut if plan.rooms[i].kind in ("passage", "outside")),
                    key=lambda i: -cut.degree(i)):
        less = cut.copy()
        less.remove_node(i)
        if len(groups(less)) > len(groups(cut)):
            cut = less
    found = [sorted(c) for c in groups(cut) if len(c) > 1]
    return sorted(found, key=lambda c: (-round(plan.rooms[c[0]].shape.centroid.y),
                                        plan.rooms[c[0]].shape.centroid.x)), g


def study(plan: Plan, wish: Wish) -> list[Home]:
    if not math.isfinite(wish.north):
        raise DrawingError("Type the direction of north in degrees.")
    if not plan.rooms:
        raise DrawingError("No closed rooms were found on this plan, so there is nothing to look "
                           "at. Open it in Paper or PDF to CAD and look at the walls first.")
    rules = read_rules(wish.rules)
    a, (c, s) = math.radians(wish.north), plan.turn
    x, y = math.sin(a), math.cos(a)
    north = np.array([x * c + y * s, -x * s + y * c])
    groups, links = homes_of(plan)
    if not groups:
        raise DrawingError("This floor has several kitchens, and the doors between the rooms were "
                           "not found, so its homes cannot be told apart. Bring in one home only.")
    front = comply.entrance(plan)
    out = []
    for members in groups:
        rooms = [plan.rooms[i] for i in members]
        whole = shapely.union_all([r.shape for r in rooms if r.kind not in ("shaft",)])
        home = Home(rooms, whole.bounds, north)
        cells = fields(home.frame, north)
        uses = _uses(rooms)
        for room, use in zip(rooms, uses):
            zone, share = _place(room.shape, cells)
            if use:
                home.placed.append(Placed(room, use, zone, share, _verdict(rules[use], zone)))
        door = _front(plan, home, members, links, front if len(groups) == 1 else None)
        if door is not None:
            near = min(cells, key=lambda z: (cells[z].distance(door), cells[z].centroid.distance(
                door)) if z != "C" else (math.inf, 0))
            home.door = near, _verdict(rules["entrance"], near), door
        _swap(plan, home, uses, rules, cells, links.subgraph(members), members, wish.wet)
        out.append(home)
    if not any(h.placed for h in out):
        raise DrawingError("No room name was found on this plan. Vastu needs to know which room is "
                           "the kitchen, the bedroom and so on: write the names into the rooms.")
    return out


def _front(plan: Plan, home: Home, members, links, front) -> Point | None:
    """The middle of the front door: for a flat the door to the common passage or stair."""
    if front:
        return front[1].shape.centroid
    inside = set(members)
    ways = [(i, j) for i in members for j in links[i] if j not in inside
            and plan.rooms[j].kind in ("stair", "passage", "shaft")]
    for i, j in sorted(ways, key=lambda w: plan.rooms[w[0]].kind not in ("living", "passage")):
        for o in plan.rooms[i].openings:
            if o.kind == "door" and any(o is q for q in plan.rooms[j].openings):
                return o.shape.centroid
    return None


# --------------------------------------------------------------------------- #
# Which rooms could change places
# --------------------------------------------------------------------------- #


def _swap(plan: Plan, home: Home, uses, rules, cells, links, members, wet: bool) -> None:
    """The exchange of uses that puts most rooms right and moves as few as it can."""
    rooms, front = home.rooms, home.door[2] if home.door else None
    at = {id(r): i for i, r in enumerate(rooms)}
    movable = []
    for i, use in enumerate(uses):
        room = rooms[i]
        if use not in CAN_MOVE:
            continue
        beside = [plan.rooms[j].kind for j in links[members[i]]]
        if front is not None and room.shape.distance(front) < 0.4:
            home.kept[i] = "the front door opens into it"
        elif members[i] in set(nx.articulation_points(links)) and use in ("living", "dining"):
            home.kept[i] = "it is the way to other rooms"
        elif use == "kitchen" and not wet:
            home.kept[i] = "its pipes and gas stay"
        elif use == "living" and "toilet" in beside:
            home.kept[i] = "a toilet opens into it"
        else:
            movable.append(i)
    movable = sorted(movable, key=lambda i: -rooms[i].shape.area)[:MOST]
    n = len(movable)
    if n < 2:
        home.after = list(home.placed)
        return
    zones = {i: _place(rooms[i].shape, cells)[0] for i in movable}

    def cost(i: int, j: int) -> float:
        """The use of room i in room j."""
        if i != j and not _fits(plan, rooms[i], uses[i], rooms[j], links, members[j]):
            return math.inf
        verdict = _verdict(rules[uses[i]], zones[j])
        change = abs(rooms[j].shape.area / rooms[i].shape.area - 1)
        return {True: 0, None: 100, False: 1000}[verdict] + (10 + min(change, 1) if i != j else 0)

    price = [[cost(i, j) for j in movable] for i in movable]
    best = {0: (0.0, ())}  # by the set of rooms that are taken
    for row in price:
        after: dict[int, tuple] = {}
        for taken, (sum_, way) in best.items():
            for j in range(n):
                if not taken >> j & 1 and row[j] < math.inf:
                    key, value = taken | 1 << j, (sum_ + row[j], (*way, j))
                    if key not in after or value < after[key]:
                        after[key] = value
        best = after
    way = best[(1 << n) - 1][1]
    home.moves = {movable[k]: movable[j] for k, j in enumerate(way) if k != j}
    for p in home.placed:
        i = at[id(p.room)]
        if i in home.moves:
            to = rooms[home.moves[i]]
            zone, share = _place(to.shape, cells)
            home.after.append(Placed(to, p.use, zone, share, _verdict(rules[p.use], zone), p.name))
        else:
            home.after.append(p)


def _fits(plan: Plan, room: Room, use: str, to: Room, links, node: int) -> bool:
    """Whether a room can take the use of another one: size, light, and what opens into it."""
    if to.shape.area < 0.85 * room.shape.area and use not in ("store", "shrine"):
        return False
    need = comply._needs(plan, replace(to, name=room.name, kind=room.kind))
    if not comply._enough(to.shape, need):
        return False
    light = use not in ("store", "shrine")
    if light and not any(o.kind == "window" for o in to.openings) and any(
            o.kind == "window" for o in room.openings):
        return False
    beside = [plan.rooms[j].kind for j in links[node]]
    if "toilet" in beside and use not in ("bed", "master"):
        return False
    if use in ("bed", "master") and node in set(nx.articulation_points(links)) and any(
            k != "toilet" and k != "outside" and k != "store" for k in _behind(plan, links, node)):
        return False  # others would have to walk through this bedroom
    return True


def _behind(plan: Plan, links, node: int) -> list[str]:
    """The rooms that are cut off without this one, but for the largest part."""
    less = nx.Graph(links)
    less.remove_node(node)
    parts = sorted(nx.connected_components(less), key=len)
    joined = {j for j in links[node]}
    return [plan.rooms[i].kind for part in parts[:-1] if part & joined for i in part]


# --------------------------------------------------------------------------- #
# Inside the rooms
# --------------------------------------------------------------------------- #


def bed_place(room: Room, north: np.ndarray, taken=()) -> tuple[str, object, object] | None:
    """A double bed with its head to the south or else to the east, clear of doors: the side, the
    bed and its pillows. Brihat Samhita 53.124: not with the head to the north or west."""
    best = None
    doors = [o.swing if o.swing is not None else o.shape.buffer(0.4) for o in room.openings
             if o.kind == "door"]
    for n, (_, d, length) in enumerate(room.sides):
        out = np.array([d[1], -d[0]])
        bearing = math.degrees(math.atan2(*out) - math.atan2(*north)) % 360
        side = ZONES[round(bearing / 45) % 8]
        rank = {"S": 0, "E": 1, "SE": 1}.get(side)
        if rank is None or length < BED[0]:
            continue
        for a in np.arange(0, length - BED[0] + 1e-6, 0.1):
            bed = room.patch(n, a, a + BED[0], BED[1])
            if not room.shape.buffer(0.02).covers(bed) or any(
                    bed.intersects(x) for x in (*doors, *taken)):
                continue
            off = abs(a + BED[0] / 2 - length / 2)
            if best is None or (rank, off) < best[:2]:
                best = rank, off, side, bed, room.patch(n, a + 0.1, a + BED[0] - 0.1, 0.4, 0.05)
    return best[2:] if best else None


def cook_place(room: Room, north: np.ndarray) -> object | None:
    """Where the cook can face east: a stretch of worktop at an east wall without a door."""
    for n, (_, d, length) in enumerate(room.sides):
        out = np.array([d[1], -d[0]])
        bearing = math.degrees(math.atan2(*out) - math.atan2(*north)) % 360
        if round(bearing / 45) % 8 != 2 or length < 0.9:
            continue
        doors = [(a, b) for a, b, _ in room.cuts(n, "door")]
        south = d @ north < 0  # the corner next to the south, the place of fire
        spots = np.arange(0.3, length - 0.9 + 1e-6, 0.1)
        for a in spots[::-1] if south else spots:
            hob = room.patch(n, a, a + 0.6, 0.55, 0.03)
            if room.shape.buffer(0.02).covers(hob) and not any(
                    x < a + 0.6 and a < y for x, y in doors):
                return hob
    return None


# --------------------------------------------------------------------------- #
# The sheets
# --------------------------------------------------------------------------- #


def turned(home: Home, rules: dict[str, Rule]) -> list[list]:
    """The same plan with its front to other directions, and mirrored: for a new design."""
    out, spots = [], [(i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)]
    for mirrored in (False, True):
        for turn in range(0, 360, 90):
            a = math.radians(turn)
            c, s = math.cos(a), math.sin(a)
            north = np.array([home.north[0] * c - home.north[1] * s,
                              home.north[0] * s + home.north[1] * c])
            names = {zone_at(i, j, home.north): zone_at(-i if mirrored else i, j, north)
                     for i, j in spots}
            said = [_verdict(rules[p.use], names[p.zone]) for p in home.placed]
            if home.door:
                said.append(_verdict(rules["entrance"], names[home.door[0]]))
            how = ("Mirrored" if mirrored else "") + (
                f"{', turned' if mirrored else 'Turned'} {turn}°" if turn else "")
            out.append([how or "As drawn", said.count(True), said.count(False),
                        len(said) - said.count(True) - said.count(False)])
    return out


def make(plan: Plan, wish: Wish) -> list[Drawing]:
    rules = read_rules(wish.rules)
    homes = study(plan, wish)
    out = []
    for n, home in enumerate(homes, 1):
        of = f" of home {n}" if len(homes) > 1 else ""
        first = _sheet(plan, home, home.placed, f"Directions{of}")
        _say(first, home, home.placed, rules)
        first.table("The same plan turned clockwise or mirrored", [
            "Plan", "Wished", "To avoid", "Neither"], turned(home, rules))
        out.append(first)
        if home.moves:
            second = _sheet(plan, home, home.after, f"Rooms changed{of}", home.moves)
            _say(second, home, home.after, rules, moved=True)
            out.append(second)
    for d in out:
        d.notes += [
            *plan.notes, "Blue: a double bed with its head to the south or east, and a hob at "
            "which the cook faces east. C is the centre.",
            "Vastu is custom and belief, not a building rule. The old texts and today's "
            "consultants do not agree on every room, so each rule names its source and can be "
            "typed anew.",
            "The home is divided into nine equal fields inside its outer rooms. A room counts "
            "where most of it lies."]
        if len(homes) > 1:
            d.notes.append(f"This floor has {len(homes)} homes. Each has its own fields.")
    return out


def _sheet(plan: Plan, home: Home, placed, name: str, moves=()) -> Drawing:
    color = {True: GOOD, False: BAD, None: OTHER}
    d = comply._sheet(plan, name, [(p.room.shape, "VASTU", color[p.verdict]) for p in placed])
    d.colors = d.colors | {"VASTU": 8, "VASTU-GRID": 6}
    x0, y0, x1, y1 = home.frame
    for k in (0, 1, 2, 3):
        x, y = x0 + (x1 - x0) * k / 3, y0 + (y1 - y0) * k / 3
        d.line([(x, y0), (x, y1)], "VASTU-GRID", "#7a5ea8", 0.25, dash=True)
        d.line([(x0, y), (x1, y)], "VASTU-GRID", "#7a5ea8", 0.25, dash=True)
    for zone, cell in fields(home.frame, home.north).items():
        cx0, _, _, cy1 = cell.bounds
        d.text((cx0 + d.mm(1.2), cy1 - d.mm(2.4)), zone, "VASTU-GRID", 2.6, color="#5b3f8f",
               align="left", bold=True, halo=True)
    for i, j in dict(moves).items():
        old, new = home.rooms[i], home.rooms[j]
        a, b = (np.array(shapely.maximum_inscribed_circle(r.shape).coords[0]) for r in (old, new))
        d.text(b - (0, d.mm(6)), f"NOW {old.name.upper()}", "VASTU", 2.2, color=MOVED, bold=True,
               halo=True)
    for p in placed:
        if p.use in ("bed", "master"):
            spot = bed_place(p.room, home.north)
            if spot:
                for s in spot[1:]:
                    d.line(s.exterior.coords[:-1], "A-FIXT", MOVED, 0.25, closed=True)
        elif p.use == "kitchen" and (hob := cook_place(p.room, home.north)) is not None:
            d.line(hob.exterior.coords[:-1], "A-FIXT", MOVED, 0.3, closed=True)
    if home.door:
        d.area(Point(home.door[2]).buffer(d.mm(1.6)), "VASTU", {
            True: "#2f9e58", False: "#c8372d", None: "#8a94a3"}[home.door[1]], "#ffffff", 0.2)
    # The arrow for north, beside the plan.
    bx0, by0, bx1, by1 = d.box
    size = 0.05 * max(bx1 - bx0, by1 - by0)
    c = np.array([bx1 + 1.2 * size, by1 - 1.6 * size])
    side = np.array([home.north[1], -home.north[0]])
    d.box = (bx0, by0, bx1 + 2.8 * size, by1)
    tip, back = c + home.north * size, c - home.north * size
    d.line([back, tip], "NORTH", "#1f2937", 0.4)
    d.line([tip - home.north * 0.5 * size + side * 0.3 * size, tip,
            tip - home.north * 0.5 * size - side * 0.3 * size], "NORTH", "#1f2937", 0.4)
    d.text(tip + home.north * 0.45 * size, "N", "NORTH", 3.0, color="#1f2937", bold=True)
    return d


def _say(d: Drawing, home: Home, placed, rules, moved=False) -> None:
    good, bad, all_ = tally(placed, home.door)
    if moved:
        was = home.score
        pairs = {i for i, j in home.moves.items() if home.moves[j] == i}
        names = [f"{home.rooms[i].name} and {home.rooms[j].name} change places"
                 for i, j in home.moves.items() if i in pairs and i < j]
        names += [f"{home.rooms[i].name} goes where {home.rooms[j].name} is"
                  for i, j in home.moves.items() if i not in pairs]
        d.check(True, f"{good} of {all_} in a wished direction, before {was[0]}",
                f"To avoid: {bad}, before {was[1]}. Only the use changes, no wall moves")
        d.check(None, "; ".join(names), "Look at the doors, wardrobes and pipes. "
                "Sizes and windows were compared")
    else:
        d.check(not bad and None if good < all_ else not bad,
                f"{good} of {all_} in a wished direction, {bad} in one to avoid")
    for p in sorted(placed, key=lambda p: (p.verdict is not False, p.verdict is True)):
        if p.verdict is True:
            continue
        rule = rules[p.use]
        d.check(p.verdict, f"{p.name} lies in the "
                f"{WORDS[p.zone]}", f"Wished: {', '.join(WORDS[z] for z in rule.good)}. "
                f"{rule.source}")
    if home.door and home.door[1] is not True:
        rule = rules["entrance"]
        d.check(home.door[1], f"The front door is in the {WORDS[home.door[0]]}",
                f"Wished: {', '.join(WORDS[z] for z in rule.good)}. {rule.source}")
    if not home.door:
        d.check(None, "The front door was not found", "Look at its direction yourself")
    no_bed = [p.name for p in placed if p.use in ("bed", "master")
              and bed_place(p.room, home.north) is None]
    if no_bed:
        d.check(None, f"No free wall for a double bed with its head south or east: "
                f"{', '.join(no_bed[:5])}", "Text: Brihat Samhita 53.124, not north or west")
    cooks = [p.room for p in placed if p.use == "kitchen"]
    if cooks and cook_place(cooks[0], home.north) is None:
        d.check(None, "In the kitchen no free wall lets the cook face east", "Custom")
    centre = fields(home.frame, home.north)["C"]
    if home.placed:
        heavy = [r.name for r in home.rooms if r.kind in ("toilet", "stair")
                 and r.shape.intersection(centre).area > 0.1 * centre.area]
        if heavy and not any(p.zone == "C" and p.verdict is False for p in placed):
            d.check(None, f"{', '.join(heavy)} reaches into the centre",
                    "Text: Brihat Samhita 53.66, the middle is kept clean")
    if not moved and home.kept:
        d.table("Rooms that were not moved", ["Room", "Because"],
                [[home.rooms[i].name, why] for i, why in home.kept.items()])
    d.table("Rooms", ["Room", "As", "Direction", "Share there, %", "Wished", "Source"], [
        [p.name, rules[p.use].name, WORDS[p.zone].capitalize(), round(100 * p.share),
         {True: "Yes", False: "No, to avoid", None: "No"}[p.verdict], rules[p.use].source]
        for p in placed])
