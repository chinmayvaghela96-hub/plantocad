"""A floor plan against the building rules, and the plan again with what breaks them put right.

Only what a rule states is a mistake. Room sizes come from the National Building Code, which
Gujarat's rules do not repeat: they are advice, and can be left out.
"""

import copy
import math
from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import Point, Polygon, box

from .. import fittings
from ..model import DrawingError
from . import details, land, rules
from . import plot as plots
from .drawing import INK, Drawing
from .rooms import Opening, Plan, Room

LIVED = ("bed", "living", "work", "room")
GOOD, BAD, ASK = "#1b7f3b", "#c0271d", "#a86400"
COLORS = {"A-WALL": 7, "A-DOOR": 1, "A-GLAZ": 4, "A-FIXT": 8, "A-STRS": 2, "TEXT": 7,
          "DIMENSIONS": 8, "CHANGED": 3, "WRONG": 1, "PLOT": 7, "ROAD": 8, "MARGIN": 30}
STEP = 0.05
FACES = {"bottom": 0, "right": -90, "top": 180, "left": 90}


@dataclass
class Wish:
    place: str = "auda"
    zone: str = "R1"
    use: str = rules.HOUSE
    road: float = 9.0
    floors: int = 2
    tall: float = 3.0
    glass: float = 1.2  # height of a window
    advice: bool = True  # room sizes of the National Building Code as well
    wide: float = 0.0  # the plot, if it is known
    deep: float = 0.0
    face: str = "bottom"  # which side of the plan looks at the road
    lot: Polygon | None = None  # the plot, its road side at the bottom
    roads: tuple[int, ...] = ()  # its sides at a road, the first one in front

    @property
    def height(self) -> float:
        """Height as the rules count it: in Gujarat stilts for parking are left out (CGDCR 8.3)."""
        stilt = self.use == rules.FLATS and rules.PLACES[self.place].kind != "gujarat"
        return plots.PLINTH + self.floors * self.tall + (plots.STILT if stilt else 0.0)


@dataclass
class Issue:
    key: str
    text: str
    why: str
    law: bool
    at: Polygon | None = None
    room: str = ""
    done: str = ""  # how it was put right
    index: int = -1  # room names need not be unique


# --------------------------------------------------------------------------- #
# What lies behind a wall
# --------------------------------------------------------------------------- #


# A size read from a print is rarely nearer than this: at 1:200 one hundredth of a point, which is
# how finely most files are written, is 0.7 mm. A door drawn 900 wide must not fail as 899.6.
READ = 0.002  # m
READ_AREA = 0.003  # sq m, the same over the height of a window


class Behind:
    """For every place along a side of a room: how thick the wall is and what follows."""

    def __init__(self, plan: Plan):
        self.plan = plan
        parts = [*shapely.get_parts(plan.filled), *(r.shape for r in plan.rooms)]
        whole = shapely.union_all([p.buffer(0.02) for p in parts])
        self.body = shapely.union_all([Polygon(p.exterior) for p in shapely.get_parts(whole)])
        self.open = shapely.union_all([r.shape for r in plan.rooms if r.kind == "outside" or (
            r.kind == "shaft" and not _lift(r) and _wide(r.shape) >= 0.9)] or [Polygon()])
        self.inside = shapely.union_all([r.shape for r in plan.rooms if r.kind not in (
            "outside", "shaft") or _lift(r)])
        for g in (self.body, self.open, self.inside, plan.filled):
            shapely.prepare(g)

    def look(self, room: Room, side: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Places along the side, the thickness of the wall there, and s(ky), r(oom) or ?."""
        p, d, length = room.sides[side]
        t = np.arange(STEP / 2, length, STEP)
        deep = np.arange(0.01, 0.75, 0.01)
        out = np.array([d[1], -d[0]])
        q = p + t[:, None, None] * d + deep[None, :, None] * out
        solid = shapely.contains_xy(self.plan.filled, q[..., 0], q[..., 1])
        solid[:, 0] = True
        end = np.where(solid.all(1), len(deep) - 1, np.argmin(solid, axis=1))
        thick = deep[end]
        far = p + t[:, None] * d + (thick + 0.12)[:, None] * out
        kind = np.where(solid.all(1), "?", np.where(
            ~shapely.contains_xy(self.body, *far.T) | shapely.contains_xy(self.open, *far.T), "s",
            np.where(shapely.contains_xy(self.inside, *far.T), "r", "?")))
        return t, thick, kind

    def at(self, room: Room, side: int, a: float, b: float) -> str:
        t, _, kind = self.look(room, side)
        near = kind[(t > a) & (t < b)]
        if not len(near):
            return "?"
        names, count = np.unique(near, return_counts=True)
        return str(names[np.argmax(count)])


def _lift(room: Room) -> bool:
    return room.kind == "shaft" and "lift" in room.name.lower()


def _wide(shape: Polygon) -> float:
    """The widest square-on passage: for a rectangle its shorter side."""
    return 2 * shapely.maximum_inscribed_circle(shape, tolerance=0.001).length


def _glass(o: Opening, wish: Wish) -> float:
    low, high = o.heights
    tall = high - low if o.kind == "door" or o.width <= 0.61 else wish.glass
    return o.width * tall


def _needs(plan: Plan, room: Room) -> tuple[float, float, str] | None:
    """Least area and width by NBC 2016 Part 3."""
    if room.name.startswith("Room"):
        return None
    if room.kind == "kitchen":
        return 5.0, 1.8, "NBC 2016 Part 3, 12.3"
    if room.kind == "toilet":
        word = room.name.lower().replace(".", "")
        only_wc = "wc" in word.split() or "powder" in word or "w c" in word
        return (1.1, 0.9, "NBC 2016 Part 3, 12.4") if only_wc else (
            2.8, 1.2, "NBC 2016 Part 3, 12.4")
    if room.kind in ("bed", "living", "work"):
        lived = [r for r in plan.rooms if r.kind in ("bed", "living", "work")]
        most = max(lived, key=lambda r: r.shape.area)
        return (9.5, 2.4, "NBC 2016 Part 3, 12.2") if room is most else (
            7.5, 2.1, "NBC 2016 Part 3, 12.2")
    return None


def _enough(shape: Polygon, need) -> bool:
    return need is None or (shape.area >= need[0] - READ_AREA
                            and _wide(shape) >= need[1] - 2 * READ)


def stair_rule(wish: Wish) -> tuple[float, float, float]:
    """Least width and tread, largest riser, for a building of this height."""
    use = {rules.HOUSE: "house", rules.FLATS: "flats"}.get(wish.use, "other")
    wide, tread, riser, _ = details.RULES[use]
    if use == "house" and wish.height > 12:
        return 1.2, 0.25, 0.18
    if use == "flats" and wish.height > 12:
        return (1.5, 0.25, 0.18) if wish.height <= 25 else (2.0, 0.30, 0.16)
    if use == "other" and wish.height > 25:
        return 2.0, 0.30, 0.16
    return wide, tread, riser


def entrance(plan: Plan) -> tuple[Room, Opening] | None:
    """The front door: the widest one that leads out of a living room or passage."""
    best = None
    for room in plan.rooms:
        if room.kind not in ("living", "passage", "work", "room"):
            continue
        for o in room.openings:
            beyond = [r.kind for r in plan.rooms if r is not room and any(
                x is o for x in r.openings)]
            if o.kind == "door" and (not beyond or beyond in (["stair"], ["outside"])):
                rank = o.width + (room.kind in ("living", "passage")) + (beyond == ["stair"])
                if best is None or rank > best[0]:
                    best = rank, room, o
    return best[1:] if best else None


# --------------------------------------------------------------------------- #
# The check
# --------------------------------------------------------------------------- #


def _validate(wish: Wish) -> None:
    if wish.place not in rules.PLACES or wish.use not in rules.PLACES[wish.place].uses \
            or wish.face not in FACES:
        raise DrawingError("Choose a listed place, building use and road direction.")
    if type(wish.floors) is not int or not 1 <= wish.floors <= 60:
        raise DrawingError("Give a whole number of floors from 1 to 60.")
    if any(not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0
           for v in (wish.tall, wish.glass, wish.road)):
        raise DrawingError("Give positive numbers for the floor and window heights and road width.")
    if wish.lot is None and any(not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0
                                for v in (wish.wide, wish.deep)):
        raise DrawingError("Give positive plot dimensions or leave both blank.")


def check(plan: Plan, wish: Wish) -> tuple[list[Issue], int, list[list]]:
    """What breaks a rule, how many rules were kept, and a row for every room."""
    _validate(wish)
    if not plan.rooms or any(not r.shape.is_valid or r.shape.area <= 0 for r in plan.rooms):
        raise DrawingError("Give a plan with closed rooms of positive area.")
    if any(not s.flights or any(not f.lines for f in s.flights) for s in plan.stairs):
        raise DrawingError("Show the risers of each stair flight.")
    out, kept, rows = [], 0, []
    behind = Behind(plan)
    homes = wish.use != rules.SHOPS
    place = rules.PLACES[wish.place]
    local = place.kind == "gujarat"
    light, vent = ("CGDCR 13.4.1", "CGDCR 13.4.4") if local else (
        "NBC 2016 Part 3, 20.1", "NBC 2016 Part 3, 12.4")

    def test(ok, *issue, **more):
        nonlocal kept
        if ok:
            kept += 1
        else:
            out.append(Issue(*issue, **more))

    least = 2.9 if local else 2.75
    test(wish.tall >= least - 1e-9, "height", f"Floors are {wish.tall:.2f} m high, {least:g} m is "
         "the least", "CGDCR 13.1.7" if local else "NBC 2016 Part 3, 12.2", True)
    for index, room in enumerate(plan.rooms):
        area, wide = room.shape.area, _wide(room.shape)
        cuts = [(behind.at(room, n, a, b), o) for n in range(len(room.sides))
                for a, b, o in room.cuts(n)]
        sky = [o for what, o in cuts if what == "s"]
        # What lies behind these was not read: a duct without a name, or a wall drawn as a block.
        maybe = [*sky, *(o for what, o in cuts if what == "?")]
        glass = _light_of(room, wish, sky, local)
        need = _needs(plan, room) if homes and wish.advice else None
        wanted = 0.0
        name = {"room": room.name, "at": room.shape, "index": index}
        if homes and local and room.kind == "toilet" and area < 0.9 - READ_AREA:
            test(False, "size", f"{room.name} is {area:.2f} sq m, 0.9 sq m is the least",
                 "CGDCR 13.9.1", True, **name)
        elif need:
            test(_enough(room.shape, need), "size", f"{room.name} is {area:.2f} sq m and "
                 f"{wide:.2f} m wide. {need[0]:g} sq m and {need[1]:g} m are advised", need[2],
                 False, **name)
        elif homes and local and room.kind == "toilet":
            kept += 1
        known = not room.name.startswith("Room")
        unread = (f"{room.name}: what lies behind its window or door could not be read. Check that "
                  "it opens to the open air")
        if not known and area < 9:
            pass  # a small room without a name may be a store or a shaft
        elif room.kind in LIVED or room.kind == "kitchen":
            wanted = area / 7 if local else area / 10
            could = _light_of(room, wish, maybe, local)
            short = bool(maybe) and glass < wanted - READ_AREA
            if maybe and not sky or short and could >= wanted - READ_AREA:
                out.append(Issue("open", unread, light, False, **name))
            else:
                test(sky, "window", f"{room.name} has no window or door to the open air", light,
                     known, **name)
            if short and could < wanted - READ_AREA:
                test(False, "light", f"{room.name} has {'at most ' if could > glass else ''}"
                     f"{could:.2f} sq m of doors and windows, {wanted:.2f} is the least", light + (
                         ": one seventh of the floor" if local else ": one tenth of the floor"),
                     known, **name)
            elif sky and not short:
                kept += 1
        elif room.kind == "toilet":
            wanted = 0.25 if local else 0.3
            got, could = (sum(_glass(o, wish) for o in q if o.kind == "window")
                          for q in (sky, maybe))
            glass = got
            if got < wanted - READ_AREA <= could:
                out.append(Issue("open", unread, vent, False, **name))
            else:
                test(got >= wanted - READ_AREA, "vent", f"{room.name} has " + (
                    f"{could:.2f} sq m of window, {wanted:g} is the least" if could else
                    "no ventilator to the open air"), vent, True, **name)
        elif room.kind == "stair" and homes:
            wanted = 1.2
            glass = sum(_glass(o, wish) for o in sky if o.kind == "window")
            test(glass >= wanted - READ_AREA, "stairlight", f"The stair has {glass:.3f} sq m, 1.2 "
                 "is the least at every landing", "CGDCR 13.4.5", wish.use == rules.HOUSE and local,
                 **name)
        rows.append([room.name, round(area, 2), round(wide, 2), round(glass, 2) or "",
                     round(wanted, 2) or ""])
    least, tread, riser = stair_rule(wish)
    for n, stair in enumerate(plan.stairs):
        wide, low, _ = details._measure(stair)
        rise = wish.tall / stair.risers
        wrong = []
        if wide < least - READ:
            wrong.append(f"{wide:.3f} m wide, {least:g} m is the least")
        if low and low < tread - READ:
            wrong.append(f"treads of {low * 1000:.0f} mm, {tread * 1000:.0f} is the least")
        if rise > riser + 1e-9 and rise <= fittings.RISER[1]:
            wrong.append(f"risers of {rise * 1000:.1f} mm, {riser * 1000:.0f} is the most")
        name = "The stair" if len(plan.stairs) == 1 else f"Stair {n + 1}"
        test(not wrong, f"stair{n}", f"{name}: {'; '.join(wrong)}", "CGDCR table 13.2" if local
             else "CGDCR table 13.2, as advice", local, at=stair.area.envelope,
             room=name.removeprefix("The ").capitalize())
        if rise > fittings.RISER[1]:
            out.append(Issue("steps", f"{name} shows only {stair.risers} steps for "
                             f"{wish.tall:.2f} m", "The rest may be on the next floor plan", False,
                             stair.area.envelope, name.removeprefix("The ").capitalize()))
    front = entrance(plan)
    if front and wish.use != rules.HOUSE and local:
        room, door = front
        test(door.width >= 0.9 - READ, "entry", f"The front door is {door.width:.3f} m wide, "
             "0.90 m is the least", "CGDCR 13.1.6", True, room=room.name, at=door.shape.buffer(0.3),
             index=next(n for n, r in enumerate(plan.rooms) if r is room))
    if homes and any(not r.name.startswith("Room") for r in plan.rooms):
        test(any(r.kind == "toilet" for r in plan.rooms), "wc", "No toilet was found",
             "CGDCR 13.9.1: every home needs one of 0.9 sq m", False)
    if plan.stairs and local:
        far = max(((min(max(Point(c).distance(s.area) for c in r.shape.exterior.coords)
                        for s in plan.stairs), r) for r in plan.rooms), key=lambda q: q[0],
                  default=None)
        if far:
            most = 30 if homes else 25
            test(far[0] <= most, "way", f"{far[1].name} is {far[0]:.0f} m from the stair, {most} m "
                 "is the most", "CGDCR Part III, travel distance", True, room=far[1].name,
                 at=far[1].shape)
    return out, kept, rows


# --------------------------------------------------------------------------- #
# Putting it right
# --------------------------------------------------------------------------- #


def _settle(plan: Plan) -> None:
    """After a change: which opening belongs to which room, and where the walls stand."""
    plan.walls = plan.filled.difference(shapely.union_all([o.shape for o in plan.openings])) \
        if plan.openings else plan.filled
    for r in plan.rooms:
        r.openings = [o for o in plan.openings if o.shape.distance(r.shape) < 0.05]


def _runs(room: Room, side: int, behind: Behind, but: Opening | None = None, margin=0.15):
    """Free stretches of a wall to the open air: from, to, thickness."""
    t, thick, kind = behind.look(room, side)
    ok = (kind == "s") & (t > margin) & (t < room.sides[side][2] - margin)
    for a, b, o in room.cuts(side):
        if o is not but:
            ok &= (t < a - margin) | (t > b + margin)
    out, start = [], None
    for i in range(len(t) + 1):
        if i < len(t) and ok[i] and (start is None or abs(thick[i] - thick[start]) < 0.03):
            start = i if start is None else start
            continue
        if start is not None:
            out.append((t[start] - STEP / 2, t[i - 1] + STEP / 2, float(thick[start])))
        start = i if i < len(t) and ok[i] else None
    return out


def _window(plan: Plan, room: Room, side: int, a: float, b: float, thick: float) -> Opening:
    o = Opening("window", room.patch(side, a, b, thick, -thick), b - a)
    plan.openings.append(o)
    _settle(plan)
    return o


def _round_up(v: float) -> float:
    return math.ceil(v / STEP - 1e-6) * STEP


def _light_of(room: Room, wish: Wish, sky: list[Opening], local: bool) -> float:
    """The openings that count for light and air. In Gujarat (CGDCR 13.4.1) these are all doors and
    windows of a room, elsewhere only those to the open air."""
    return sum(_glass(o, wish) for o in room.openings if local or any(o is s for s in sky))


def _more_light(plan: Plan, room: Room, missing: float, wish: Wish) -> tuple[str, Polygon] | None:
    """A wider window, or one more, on a wall to the open air."""
    behind = Behind(plan)
    said, marks, fresh = [], [], []
    old = [(b - a, n, a, b, o) for n in range(len(room.sides))
           for a, b, o in room.cuts(n, "window") if behind.at(room, n, a, b) == "s"]
    for _, n, a, b, o in sorted(old, key=lambda w: -w[0]):
        if missing <= 1e-9:
            break
        run = next((r for r in _runs(room, n, behind, o) if r[0] < (a + b) / 2 < r[1]), None)
        if not run:
            continue
        before = _glass(o, wish)
        want = _round_up((before + missing) / wish.glass)
        want = min(max(want, 0.65), 3.0, run[1] - run[0])
        if want <= o.width + 0.04:
            continue
        s = min(max((a + b) / 2 - want / 2, run[0]), run[1] - want)
        new = Opening("window", room.patch(n, s, s + want, run[2], -run[2]), want)
        plan.openings = [new if x is o else x for x in plan.openings]
        _settle(plan)
        missing -= _glass(new, wish) - before
        said.append(f"window made {want:.2f} m wide, it was {o.width:.2f}")
        marks.append(new.shape)
    while missing > 1e-9:
        spots = [(r[1] - r[0], n, *r) for n in range(len(room.sides))
                 for r in _runs(room, n, behind) if r[1] - r[0] >= 0.65]
        if not spots:
            break
        size, n, a, b, thick = max(spots, key=lambda s: s[0])
        want = min(max(_round_up(missing / wish.glass), 0.9), 2.4, size)  # one frame
        m = (a + b) / 2
        new = _window(plan, room, n, m - want / 2, m + want / 2, thick)
        missing -= _glass(new, wish)
        fresh.append(want)
        marks.append(new.shape)
    if len(said) > 2:
        said = [f"{len(said)} windows made wider"]
    if fresh:
        said.append(f"new window {fresh[0]:.2f} m wide" if len(fresh) == 1 else
                    f"{len(fresh)} new windows, {sum(fresh):.2f} m in all")
    if not said:
        return None
    return " and ".join(said), shapely.union_all(marks)


def _vent(plan: Plan, room: Room, wanted: float) -> tuple[str, Polygon] | None:
    behind = Behind(plan)
    for n in range(len(room.sides)):  # a small one that can be widened
        for a, b, o in room.cuts(n, "window"):
            run = next((r for r in _runs(room, n, behind, o, 0.1)
                        if r[0] < (a + b) / 2 < r[1]), None)
            if run and run[1] - run[0] >= 0.6:
                s = min(max((a + b) / 2 - 0.3, run[0]), run[1] - 0.6)
                new = Opening("window", room.patch(n, s, s + 0.6, run[2], -run[2]), 0.6)
                plan.openings = [new if x is o else x for x in plan.openings]
                _settle(plan)
                return f"ventilator made 0.60 m wide, it was {o.width:.2f}", new.shape
    spots = [(min(r[1] - r[0], 0.6), n, *r) for n in range(len(room.sides))
             for r in _runs(room, n, behind, margin=0.1)]
    spots = [s for s in spots if s[0] * 0.6 >= wanted - 1e-6]
    if not spots:
        return None
    size, n, a, b, thick = max(spots, key=lambda s: (s[0], s[3] - s[2]))
    m = (a + b) / 2
    new = _window(plan, room, n, m - size / 2, m + size / 2, thick)
    return f"ventilator {size:.2f} x 0.60 m added", new.shape


def _move(plan: Plan, room: Room, side: int, by: float, fine: Callable) -> Plan | None:
    """The same plan with one wall of a room moved outwards, if nothing stands in the way."""
    p, d, length = room.sides[side]
    out = np.array([d[1], -d[0]])
    t, thick, kind = Behind(plan).look(room, side)
    if not len(t) or (kind != "r").any() or np.ptp(thick) > 0.03:
        return None
    wall = float(np.median(thick))
    ends = []
    for near, at in ((side - 1, -1), ((side + 1) % len(room.sides), 0)):
        _, deep, _ = Behind(plan).look(room, near)
        ends.append(float(deep[at]) if len(deep) else 0.0)
    if max(ends) > 0.5:
        return None
    grown = shapely.union(room.shape, room.patch(side, 0, length, by + 0.001, -by))
    if grown.geom_type != "Polygon":
        return None
    band = room.patch(side, -ends[0], length + ends[1], by + wall, -(by + wall))
    old_wall = room.patch(side, 0, length, wall + 0.02, -(wall + 0.01))
    new = replace(plan, rooms=[], openings=[], notes=plan.notes)
    lost = []
    for r in plan.rooms:
        if r is room:
            new.rooms.append(replace(r, shape=grown))
            continue
        left = r.shape.difference(band)
        if left.area > r.shape.area - 1e-6:
            new.rooms.append(r)
            continue
        left = left.buffer(0)
        need = fine(r)
        if left.geom_type != "Polygon" or (_enough(r.shape, need) and not _enough(left, need)) \
                or r.kind in ("passage", "stair", "outside") and _wide(left) < min(
                    0.9 if r.kind != "stair" else 9, _wide(r.shape)) - 1e-6:
            return None
        lost.append(r.shape.difference(left))
        new.rooms.append(replace(r, shape=left, lines=[
            q for q in r.lines if not q.intersects(band.buffer(-0.01))]))
    if any(s.area.intersects(band) for s in plan.stairs):
        return None
    new.filled = shapely.union_all([plan.filled, *lost]).difference(grown).buffer(0)
    # Slivers from joining shapes are not walls.
    new.filled = new.filled.buffer(-0.004, join_style="mitre").buffer(0.004, join_style="mitre")
    for o in plan.openings:
        if o.shape.intersection(old_wall).area > 0.5 * o.shape.area:
            shift = out * by
            o = replace(o, shape=affinity.translate(o.shape, *shift),
                        hinge=affinity.translate(o.hinge, *shift) if o.hinge else None,
                        swing=affinity.translate(o.swing, *shift) if o.swing else None)
        elif o.shape.intersection(band).area > 0.02 * o.shape.area:
            return None  # a door or window stands where the wall would go
        if o.swing is not None and o.swing.intersection(new.filled).area > 0.06 * o.swing.area + (
                o.swing.intersection(plan.filled).area):
            return None
        new.openings.append(o)
    _settle(new)
    return new


def _lines(plan: Plan, room: Room, side: int) -> list[float]:
    """How far outwards the walls of other rooms run that look the same way, near ones first."""
    p, d, length = room.sides[side]
    out = np.array([d[1], -d[0]])
    found = set()
    for r in plan.rooms:
        if r is room:
            continue
        for q, e, size in r.sides:
            if e @ d > 0.9998:
                a, b = sorted(((q - p) @ d, (q - p) @ d + size))
                if b > -0.4 and a < length + 0.4:
                    found.add(round(float((q - p) @ out), 3))
    return sorted(found)


def _grow(plan: Plan, room: Room, good: Callable, fine: Callable, most=1.5):
    """Moves one or two walls until ``good`` holds, as little as possible."""
    index = next(i for i, r in enumerate(plan.rooms) if r is room)

    def single(plan, limit):
        here = plan.rooms[index]
        best = None
        for n, (_, _, length) in enumerate(here.sides):
            if length < 0.6:
                continue
            for by in np.arange(STEP, limit + 1e-6, STEP):
                if best and by * length >= best[0]:
                    break
                big = shapely.union(here.shape, here.patch(n, 0, length, by + 0.001, -by))
                if big.geom_type == "Polygon" and good(big):
                    # rather in line with the next wall than with a small step
                    more = [x for x in _lines(plan, here, n) if by - 1e-6 < x < by + 0.25]
                    new = next((m for x in more if (m := _move(plan, here, n, by := x, fine))),
                               None) or _move(plan, here, n, float(by), fine)
                    if new:
                        best = by * length, new, [(n, float(by))]
                    break
        return best

    best = single(plan, most)
    if not best:  # two walls, the first a little
        for n in range(len(room.sides)):
            for by in (0.15, 0.3, 0.45, 0.6):
                new = _move(plan, room, n, by, fine) if room.sides[n][2] >= 0.6 else None
                if not new:
                    break
                more = single(new, most)
                cost = by * room.sides[n][2]
                if more and (best is None or more[0] + cost < best[0]):
                    best = more[0] + cost, more[1], [(n, by), *more[2]]
    return best


def _new_stair(room: Room, old: fittings.Stair | None, wish: Wish):
    """A stair with two flights in a rectangular room that keeps to the rules."""
    x0, y0, x1, y1 = room.shape.bounds
    if room.shape.area < 0.97 * (x1 - x0) * (y1 - y0):
        return None
    way = old.flights[0].way if old else np.array([0.0, 1.0] if y1 - y0 > x1 - x0 else [1.0, 0.0])
    turn = round(math.degrees(math.atan2(way[1], way[0])) / 90) * 90 - 90  # 0: climbs along y
    wide, deep = (x1 - x0, y1 - y0) if turn % 180 == 0 else (y1 - y0, x1 - x0)
    stair, fits = details.stair_for(wide, deep, wish.tall, stair_rule(wish))
    if not fits:
        return None
    centre = np.array([(x0 + x1) / 2, (y0 + y1) / 2])
    cos, sin = round(math.cos(math.radians(turn))), round(math.sin(math.radians(turn)))

    def put(q):
        x, y = q[0] - wide / 2, q[1] - deep / 2
        return centre[0] + x * cos - y * sin, centre[1] + x * sin + y * cos

    return fittings.Stair(
        [fittings.Flight([tuple(map(put, line)) for line in f.lines], f.known, f.head)
         for f in stair.flights],
        [Polygon([put(q) for q in s.exterior.coords]) for s in stair.landings], "up")


def _wider_door(plan: Plan, room: Room, door: Opening, want: float) -> Opening | None:
    for n in range(len(room.sides)):
        length = room.sides[n][2]
        for a, b, o in room.cuts(n, "door"):
            if o is not door:
                continue
            extra = want - (b - a)
            stops = [0.05, length - 0.05]
            for s, e, x in room.cuts(n):
                if x is not door:
                    stops += [e + 0.1] if e <= a else [s - 0.1]
            low = max(s for s in stops if s <= a + 0.05)
            high = min(s for s in stops if s >= b - 0.05)
            if high - low < want:
                return None
            hinge_low = door.hinge is not None and np.hypot(
                *(room.sides[n][0] + room.sides[n][1] * a - door.hinge.coords[0])) < 0.3
            s = min(max(a if hinge_low else a - extra, low), high - want)
            deep = -(np.array(shapely.get_coordinates(door.shape)) - room.sides[n][0]) @ np.array(
                [-room.sides[n][1][1], room.sides[n][1][0]])
            thick = float(deep.max())
            new = Opening("door", room.patch(n, s, s + want, thick, -thick), want)
            if door.swing is not None and door.hinge is not None:
                at = room.sides[n][0] + room.sides[n][1] * (s if hinge_low else s + want)
                far = np.array(door.hinge.coords[0])
                normal = np.array([-room.sides[n][1][1], room.sides[n][1][0]])
                at = at + normal * ((far - room.sides[n][0]) @ normal)
                size = want / max(door.width, 1e-6)
                new.hinge = Point(at)
                new.swing = affinity.translate(affinity.scale(door.swing, size, size, origin=tuple(
                    far)), *(at - far))
            return new
    return None


def mend(plan: Plan, wish: Wish) -> tuple[Plan, Wish, list[Issue], list[tuple[str, Polygon]]]:
    """The corrected plan, the issues with what was done to each, and where it changed."""
    issues, _, _ = check(plan, wish)
    new, wish = copy.deepcopy(plan), replace(wish)
    marks: list[tuple[str, Polygon]] = []

    def done(issue, text, shape=None):
        issue.done = text
        if shape is not None:
            marks.append((f"{issue.room}: {text}" if issue.room else text, shape))

    def fine(room):
        return _needs(new, room) if wish.advice else None

    for i in issues:  # walls first: they change how much light a room needs
        if i.key == "height":
            low = 2.9 if rules.PLACES[wish.place].kind == "gujarat" else 2.75
            done(i, f"floor height raised to {low:.2f} m")
            wish.tall = low
        elif i.key == "size":
            room = new.rooms[i.index]
            need = _needs(new, room) if wish.advice and not i.law else (0.9, 0.0, "")
            grown = _grow(new, room, lambda s, need=need: _enough(s, need), fine)
            if grown:
                before = room.shape
                new = grown[1]
                after = new.rooms[i.index].shape
                moves = " and ".join(f"{by:.2f} m" for _, by in grown[2])
                done(i, f"wall moved by {moves}. Now {after.area:.2f} sq m and "
                     f"{_wide(after):.2f} m wide", after.difference(before.buffer(0.005)))
    for i in issues:
        if not i.key.startswith("stair") or not i.key[5:].isdigit():
            continue
        old = new.stairs[int(i.key[5:])]
        room = max(new.rooms, key=lambda r: r.shape.intersection(old.area).area, default=None)
        if room is None or room.shape.intersection(old.area).area < 0.6 * old.area.area:
            continue
        stair = _new_stair(room, old, wish)
        if stair is None and room.kind == "stair" and room.shape.area > 0.97 * \
                room.shape.envelope.area:
            grown = _grow(new, room, lambda s, r=room, o=old: _new_stair(
                replace(r, shape=s.envelope), o, wish) is not None, fine, 1.2)
            if grown:
                spot = next(n for n, r in enumerate(new.rooms) if r is room)
                new = grown[1]
                room = new.rooms[spot]
                stair = _new_stair(room, old, wish)
        if stair:
            wide, tread, _ = details._measure(stair)
            new.stairs = [stair if s is old else s for s in new.stairs]
            room.lines = [q for q in room.lines if not q.intersects(old.area.buffer(0.05))]
            done(i, f"new steps, {stair.risers} risers of {wish.tall / stair.risers * 1000:.0f} mm,"
                 f" treads of {tread * 1000:.0f} mm, {wide:.2f} m wide", stair.area)
    for i in issues:
        if i.key == "entry":
            room, door = entrance(new)
            wide = _wider_door(new, room, door, 0.9)
            if wide:
                new.openings = [wide if o is door else o for o in new.openings]
                _settle(new)
                done(i, f"door made 0.90 m wide, it was {door.width:.2f}", wide.shape)
    for _ in range(2):  # a larger room may need more light than it did
        again = check(new, wish)[0]
        for i in again:
            if i.key not in ("window", "light", "vent", "stairlight"):
                continue
            room = new.rooms[i.index]
            first = next((k for k in issues if k.index == i.index and k.key == i.key), None)
            if first is None:
                issues.append(first := i)
            if i.key == "vent":
                got = _vent(new, room, 0.25 if rules.PLACES[wish.place].kind == "gujarat" else 0.3)
                if got:
                    done(first, *got)
                else:
                    first.done = "exhaust fan"
                continue
            behind = Behind(new)
            sky = [o for n in range(len(room.sides)) for a, b, o in room.cuts(n)
                   if behind.at(room, n, a, b) == "s"]
            if i.key == "stairlight":
                missing = 1.2 - sum(_glass(o, wish) for o in sky if o.kind == "window")
            else:
                share = 7 if rules.PLACES[wish.place].kind == "gujarat" else 10
                missing = max(room.shape.area / share - _light_of(room, wish, sky, share == 7),
                              0.9 * wish.glass if i.key == "window" else 0)
            got = _more_light(new, room, missing, wish)
            if got:
                done(first, *got)
    left = {(i.key, i.index, i.law) for i in check(new, wish)[0]}
    for i in issues:  # nothing counts as done until the new plan passes the same check
        if (i.key, i.index, i.law) in left and i.done and i.done != "exhaust fan":
            i.done, i.text = "", f"{i.text}. Better now ({i.done}), but not enough"
    return new, wish, issues, marks


# --------------------------------------------------------------------------- #
# On the plot
# --------------------------------------------------------------------------- #


def stand(plan: Plan, wish: Wish, turning=True, *, reduce_floors=True) -> dict:
    """Where the building stands on its plot, and how many floors it may have."""
    _validate(wish)
    ground = plan.filled if not plan.rooms else shapely.union_all(
        [plan.filled, *(r.shape for r in plan.rooms)])
    if ground.is_empty:
        raise DrawingError("Give a floor plan with a closed outline.")
    closed = ground.buffer(0.02, join_style="mitre").buffer(-0.02, join_style="mitre")
    foot = max(shapely.get_parts(closed), key=lambda g: g.area)
    foot = Polygon(foot.exterior)
    detached = any(not foot.covers(r.shape.representative_point()) for r in plan.rooms)
    foot = affinity.rotate(foot, FACES[wish.face], origin=(0, 0))
    x0, y0, x1, y1 = foot.bounds
    foot = affinity.translate(foot, -x0, -y0)
    wide, deep = x1 - x0, y1 - y0
    lot = wish.lot if wish.lot is not None else land.typed(wish.wide, wish.deep)
    if lot.is_empty or not lot.is_valid or lot.area <= 0:
        raise DrawingError("Give a closed plot of positive area without crossing sides.")
    front = min(range(len(land.sides(lot))), key=lambda i: land.facing(land.sides(lot)[i])[1])
    place = rules.PLACES[wish.place]
    base = plots.solve(lot, plots.Wish(wish.place, wish.zone, wish.use, wish.road,
                                       roads=wish.roads or (front + 1,),
                                       floor=wish.tall))
    out, floors, best = [], wish.floors, None
    base_wish = base["wish"]
    area, plate = base["area"], round(foot.area, 7)
    cover = base["cover"]
    covered = not cover or plate <= cover[0] * area + 1e-7
    first = plots.PLINTH + base["pick"].counted_stilt + wish.floors * wish.tall
    while floors:
        high = plots.PLINTH + base["pick"].counted_stilt + floors * wish.tall
        need, clause = rules.common_plot(place, area, high, wish.use)
        c = plots._choice(lot, base["sides"], base["roles"], base_wish, place, high, need, plate)
        c.floors = floors
        room = _spot(foot, c.ground)
        built = floors * plate
        ok = (room is not None, built <= base["allowed"] * area + 1e-7,
              high <= base["limit"] + 1e-7, covered, not need or c.common is not None)
        if best is None:
            first_room, first_choice = room, c
            if need and c.common is None:
                out.append(Issue("common", f"No common plot of {need:g} sq m was found",
                                 clause, True))
        if best is None or all(ok):
            best = c, room, built, high, ok, floors
        if all(ok) or not reduce_floors or not covered:
            break
        floors -= 1
    c, at, built, high, ok, floors = best
    full = wish.floors * plate
    if not covered:
        out.append(Issue("cover", f"Ground cover is {plate:.2f} sq m. At most "
                         f"{cover[0] * area:.2f} sq m is allowed", cover[1], True))
    if full > base["allowed"] * area + 1e-7:
        out.append(Issue("fsi", f"FSI {full / lot.area:.2f} with {wish.floors} floors, "
                         f"{base['allowed']:g} is the most", place.code + ", " +
                         base["fsi_clause"], True))
    if first > base["limit"] + 1e-7:
        out.append(Issue("high", f"{first:.2f} m high, {base['limit']:g} m is the most on this "
                         "road", base["limit_clause"], True))
    if first_room is None:
        free = first_choice.ground
        gx0, gy0, gx1, gy1 = free.bounds if not free.is_empty else (0, 0, 0, 0)
        short = []
        if wide > gx1 - gx0 + 1e-6:
            short.append(f"{wide - (gx1 - gx0):.2f} m too wide")
        if deep > gy1 - gy0 + 1e-6:
            short.append(f"{deep - (gy1 - gy0):.2f} m too deep")
        text = "The building does not fit between the margins: it is " + (
            " and ".join(short) or "in the way of the common plot")
        for face in ("bottom", "right", "left", "top") if turning and at is None else ():
            if stand(plan, replace(wish, face=face), False, reduce_floors=False)["ok"]:
                text += f". It fits if the {face} side of the plan looks at the road"
                break
        out.append(Issue("margin", text, first_choice.margin.clause, True))
    if floors < wish.floors and all(ok):
        for i in out:
            i.done = f"{floors} floor{'s' if floors > 1 else ''} instead of {wish.floors}"
    if detached:
        out.append(Issue("parts", "Only the largest connected part was checked",
                         "Give separate buildings their own plans", True))
    return {"issues": out, "lot": lot, "base": base, "choice": c, "foot": foot, "at": at,
            "built": built, "high": high, "floors": floors if all(ok) else wish.floors,
            "ok": all(ok) and not detached, "size": (wide, deep)}


def _spot(foot: Polygon, ground) -> tuple[float, float] | None:
    """The place nearest to the road, in the middle of what is free there."""
    if ground.is_empty:
        return None
    x0, y0, x1, y1 = ground.bounds
    _, _, wide, deep = foot.bounds
    if wide > x1 - x0 + 1e-6 or deep > y1 - y0 + 1e-6:
        return None
    inside = ground.buffer(1e-4, join_style="mitre")
    for y in np.linspace(y0, y1 - deep, 25):
        xs = np.linspace(x0, x1 - wide, 41)
        for x in xs[np.argsort(np.abs(xs - (x0 + x1 - wide) / 2), kind="stable")]:
            if inside.covers(affinity.translate(foot, x, y)):
                return float(x), float(y)
    return None


# --------------------------------------------------------------------------- #
# The sheets
# --------------------------------------------------------------------------- #


def make(plan: Plan, wish: Wish) -> list[Drawing]:
    if bool(wish.wide) != bool(wish.deep):
        raise DrawingError("Give both plot dimensions or leave both blank.")
    if not plan.rooms:
        raise DrawingError("No closed rooms were found on this plan, so there is nothing to check. "
                           "Open it in Paper or PDF to CAD and look at the walls first.")
    before, kept, rows = check(plan, wish)
    new, wish2, issues, marks = mend(plan, wish)
    site = None
    if wish.wide and wish.deep:
        site = stand(new, wish2)
        issues += site["issues"]
        kept += 3 - len(site["issues"])
    good = _sheet(new, "Corrected plan", [(s, "CHANGED", "#cdeed6") for _, s in marks])
    spots = []
    for n, (text, shape) in enumerate(marks, 1):
        for part in shapely.get_parts(shape):
            good.line(part.exterior.coords[:-1], "CHANGED", GOOD, 0.5, closed=True)
        _tag(good, shape, n, GOOD, "CHANGED")
        name, _, what = text.partition(": ") if ": " in text else (text, "", "")
        spots.append({"title": f"{n}. {name}", "text": what, "box": _around(shape)})
    good.more["spots"] = spots
    spots = []
    placed = [i for i in before if i.at is not None]
    by_room: dict[bytes, list] = {}
    for i in placed:
        by_room.setdefault(i.at.wkb, []).append(i)
    groups = [(g[0].at, any(i.law for i in g), g) for g in by_room.values()]
    wrong = _sheet(plan, "What was wrong", [
        (at, "WRONG", "#fbdcd8" if law else "#fcecd2") for at, law, _ in groups])
    for n, (at, law, group) in enumerate(groups, 1):
        _tag(wrong, at, n, BAD if law else ASK, "WRONG")
        spots.append({"title": f"{n}. {group[0].room}",
                      "text": ". ".join(i.text for i in group), "box": _around(at)})
    wrong.more["spots"] = spots
    for i in issues:
        if i.done == "exhaust fan":
            good.check(None, f"{i.text}. Put in an exhaust fan", i.why + " allows a fan where no "
                       "wall reaches the open air")
        elif i.done:
            good.check(True, f"Corrected. {i.room + ': ' if i.room else ''}{i.done}",
                       f"Before: {i.text}. {i.why}")
        else:
            good.check(False if i.law else None, i.text, i.why + (
                ". This needs your decision" if i.law else ""))
    good.checks.sort(key=lambda c: (c["ok"] is not False, c["ok"] is not None))
    good.check(True, f"{kept} other checks passed" if issues else
               f"All {kept} checks passed. Nothing had to change")
    for i in [*before, *(site["issues"] if site else [])]:
        wrong.check(False if i.law else None, i.text, i.why)
    if not wrong.checks:
        wrong.check(True, f"Nothing. All {kept} checks passed")
    after = check(new, wish2)[2]
    good.table("Rooms", ["Room", "Area, sq m", "It was", "Width, m", "Openings, sq m", "Needed"],
               [[r[0], r[1], old[1], r[2], r[3], r[4]] for old, r in zip(rows, after)])
    place = rules.PLACES[wish.place]
    common = [*plan.notes, f"Rules: {place.code}. Newer changes are not in it. The authority "
              "decides.", f"Taken as usual: windows {wish.glass:g} m high, small ventilators 0.6 m,"
              " doors 2.1 m. The plan does not show heights.",
              "Room sizes are advice of NBC 2016 Part 3. Gujarat's rules do not give any."]
    moved = [i for i in issues if i.key == "size" and i.done]
    if moved:
        common.append("A wall was moved. Ask the structural engineer if it carries the slab.")
    good.notes += common
    wrong.notes += common
    out = [good, wrong]
    if site:
        out.append(_site(site, wish2))
    return out


def _around(shape) -> list[float]:
    x0, y0, x1, y1 = shape.bounds
    pad = 0.6
    return [round(v, 3) for v in (x0 - pad, y0 - pad, x1 + pad, y1 + pad)]


def _tag(d: Drawing, shape, n: int, color: str, layer: str) -> None:
    """A number in the upper left corner of a room, or at the end of something thin."""
    x0, y0, x1, y1 = shape.bounds
    r = d.mm(2.2)
    if min(x1 - x0, y1 - y0) > 5 * r:
        at = x0 + 1.4 * r, y1 - 1.4 * r
    else:
        at = ((x0 + x1) / 2, y1 - r) if y1 - y0 > x1 - x0 else (x1 + 1.3 * r, (y0 + y1) / 2)
    d.area(Point(at).buffer(r), layer, color, "#ffffff", 0.18)
    d.text(at, str(n), layer, 2.2, color="#ffffff", bold=True)


def _sheet(plan: Plan, name: str, under=(), says=None) -> Drawing:
    """``says``: words under the name of a room in place of its area, by ``id`` of the room."""
    whole = shapely.union_all([plan.filled, *(o.swing for o in plan.openings
                                              if o.swing is not None)])
    x0, y0, x1, y1 = whole.bounds
    pad = 0.06 * max(x1 - x0, y1 - y0) + 0.8
    d = Drawing((x0 - pad, y0 - pad, x1 + pad, y1 + pad), name, colors=COLORS)
    for shape, layer, color in under:
        d.area(shape, layer, color)
    d.area(plan.walls, "A-WALL", "#39434f", INK, 0.25)
    details._openings(d, plan.openings, lambda s: s)
    for room in plan.rooms:
        for line in room.lines:
            d.line(line.coords, "A-FIXT", "#9aa5b1", 0.13)
        told = (says or {}).get(id(room), f"{room.shape.area:.2f} sq m")
        rows = [(told, 2.0, says is not None)]
        if not room.name.startswith("Room"):
            rows.insert(0, (room.name.upper(), 2.4, False))
        d.label(room.shape, rows, "TEXT")
    for stair in plan.stairs:
        middle = []
        for f in stair.flights:
            for a, b in f.lines:
                d.line([a, b], "A-STRS", INK, 0.18)
            middle += [np.mean(f.lines[0], axis=0), np.mean(f.lines[-1], axis=0)]
        for p in stair.landings:
            d.line(p.exterior.coords[:-1], "A-STRS", INK, 0.18, closed=True)
        if len(middle) > 1:
            d.line(middle, "A-STRS", BAD, 0.18)
            details._arrow(d, middle[-2], middle[-1], "A-STRS", BAD)
    fx0, fy0, fx1, fy1 = plan.filled.bounds
    d.dim((fx0, fy0), (fx1, fy0), -d.mm(8))
    d.dim((fx0, fy0), (fx0, fy1), d.mm(8))
    return d


def _site(site: dict, wish: Wish) -> Drawing:
    lot, c, base = site["lot"], site["choice"], site["base"]
    road = min(max(wish.road, 3), 0.35 * max(wish.wide, wish.deep))
    pad = 0.08 * max(wish.wide, wish.deep) + 1
    d = Drawing((-pad, -road - pad, wish.wide + pad, wish.deep + pad), "On the plot",
                colors=COLORS)
    d.area(box(0, -road, wish.wide, 0), "ROAD", "#dfe3e8")
    d.text((wish.wide / 2, -road / 2), f"ROAD {wish.road:g} m WIDE", "ROAD", 2.8, color="#4c5866")
    d.area(lot, "MARGIN", "#fdf0df")
    if c.common is not None:
        d.area(c.common, "COMMON-PLOT", "#cfe9cf", "#2f7d3a")
        d.label(c.common, [("COMMON PLOT", 2.4, False)], "COMMON-PLOT", "#22602b")
    d.area(c.ground, "MARGIN", "#e7effb", "#7fa3d8", 0.18)
    d.line(lot.exterior.coords[:-1], "PLOT", width=0.6, closed=True)
    x, y = site["at"] or (max((wish.wide - site["size"][0]) / 2, 0), base["pick"].margin.front)
    foot = affinity.translate(site["foot"], x, y)
    d.area(foot, "A-WALL", "#bcd4f6" if site["at"] else "#f3c0bb", INK, 0.5)
    d.label(foot, [("BUILDING", 2.7, False), (f"{foot.area:.1f} sq m", 2.4, True)], "TEXT")
    x0, y0, x1, y1 = foot.bounds
    m = (x0 + x1) / 2, (y0 + y1) / 2
    for a, b in (((m[0], 0), (m[0], y0)), ((m[0], y1), (m[0], wish.deep)),
                 ((0, m[1]), (x0, m[1])), ((x1, m[1]), (wish.wide, m[1]))):
        if math.dist(a, b) > d.mm(1.5):
            d.dim(a, b, 0.0)
    d.dim((0, wish.deep), (wish.wide, wish.deep), d.mm(6))
    d.dim((wish.wide, 0), (wish.wide, wish.deep), -d.mm(6))
    for i in site["issues"]:
        d.check(True if i.done else False, f"Corrected: {i.done}" if i.done else i.text,
                f"Before: {i.text}. {i.why}" if i.done else i.why)
    if site["at"]:
        d.check(True, "The building fits between the margins", c.margin.clause)
    area = lot.area
    if site["built"] <= base["allowed"] * area + 1e-7:
        d.check(True, f"FSI {site['built'] / area:.2f}, {base['allowed']:g} is allowed. Stairs and "
                "lifts were counted too", base["fsi_clause"])
    use = rules.use_check(base["place"], wish.use, wish.road, wish.zone)
    if use:
        d.check(*use)
    park = rules.parking(base["place"], wish.use, base["area"], site["built"], round(foot.area, 7))
    if park and park.get("scooters"):
        cars, bikes = park["cars"], park["scooters"]
        d.check(None, f"Parking for {cars} car{'' if cars == 1 else 's'} and {bikes} "
                f"scooter{'' if bikes == 1 else 's'} before the city factor", park["clause"])
    elif park:
        d.check(None, f"Parking for {park['cars']} car{'' if park['cars'] == 1 else 's'} is needed"
                if "cars" in park and park["cars"] else "No car parking is needed" if "cars" in park
                else f"Parking of {park['area']:.0f} sq m is needed", park["clause"])
    d.table("Plot", None, [
        ["Plot area, sq m", round(area, 2)], ["Building on the ground, sq m", round(foot.area, 2)],
        ["Floors", site["floors"]], ["Built, sq m", round(site["floors"] * foot.area, 2)],
        ["Height, m", round(site["high"], 2)]])
    d.notes += ["The building was put as near to the road as the front margin allows, in the "
                "middle. The plot is taken as a rectangle.",
                "For any other shape of plot use What can I build here."]
    return d

