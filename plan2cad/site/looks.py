"""More checks of a floor plan: walls that do not meet, sizes that are missing, floors that do not
lie over each other, and the building rules.

Like in audit.py a finding is a mistake only when the drawing proves it. Each one says how it can
be put right and, where that is one clear step, holds the change for the editor.
"""

import math
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree

from ..edit import doubt
from ..model import DIMS, DOOR, WALL, WINDOW
from ..scale import parse_room_size
from . import comply, permit, rooms, rules
from .findings import Finding, Sheet, around, say, texts

SHUT = ("shaft", "outside", "stair")
MANY = 6  # of one kind; the rest is told as a number


# --------------------------------------------------------------------------- #
# Walls
# --------------------------------------------------------------------------- #


def loose_walls(s: Sheet) -> None:
    """Walls that stop a little short of the next one."""
    if s.model is None:
        return
    found = doubt.short_walls(s.model)
    seen = [Point(s.from_edit(p.at)) for p, *_ in found]
    drawn = [g for g in short_ends(s) if all(g.spot.distance(p) > 0.3 for p in seen)]
    same = [g for g in {round(gap, 2) for _, gap, *_ in found}
            if g > 0.03 and sum(abs(gap - g) < 0.006 for _, gap, *_ in found) > 2]
    often = [f for f in found if any(abs(f[1] - g) < 0.006 for g in same)]
    if often:  # the same gap again and again is how this office draws something
        at = s.from_edit(often[0][0].at)
        s.findings.append(Finding(
            "wall", None, f"{len(often)} walls stop {say(often[0][1] * 1000, s)} short of the next "
            "one", "The same gap every time, so it may be meant", around([at], 0.4), len(often)))
        found = [f for f in found if f not in often]
    for p, gap, end, to in found[:MANY]:
        at = s.from_edit(p.at)
        s.findings.append(Finding(
            "wall", True if gap < 0.03 else None,
            f"A wall stops {say(gap * 1000, s)} short of the next one",
            "The rooms beside it are not closed off from each other",
            around([at, s.from_edit(to)], 0.25), fix="Make the wall longer until they meet",
            ops=[{"op": "end", "id": p.ids[0], "end": end, "to": [round(v, 5) for v in to]}]))
    if len(drawn) <= MANY:
        for g in drawn:
            s.findings.append(Finding(
                "wall", True if g.gap < 0.03 else None,
                f"A wall stops {say(g.gap * 1000, s)} short of the next one",
                "The rooms beside it are not closed off from each other",
                g.spot.buffer(0.3).envelope, fix="Make the wall longer until they meet", ops=[{
                    "op": "stretch", "items": g.items, "near": [s.to_edit(p) for p in g.ends],
                    "by": [round(float(v), 6) for v in s.way_to_edit(g.way * g.gap)]}]))
    else:
        often = often or drawn
        s.findings.append(Finding("wall", None, f"{len(drawn)} walls stop short of the next one",
                                  "So often that it may be meant", None, len(drawn)))
    if len(found) > MANY:
        s.findings.append(Finding("wall", None, f"{len(found) - MANY} more walls stop short", "",
                                  None, len(found) - MANY))
    if not found and not often and not drawn and s.model.of("wall"):
        s.passed.append("Every wall reaches the next one")


@dataclass
class _End:
    """The end of a wall as it is drawn: a short line across, both faces going back from it."""

    ends: tuple  # both corners
    way: np.ndarray  # outwards
    gap: float
    items: list[int]
    spot: Point


def short_ends(s: Sheet, most=0.35) -> list[_End]:
    """Ends of walls with a free gap and then another wall. The reader closes such gaps so that the
    rooms are found, but on the drawing they are open."""
    ends, owner = [], []
    for i in s.items:
        if i.layer == WALL and i.kind == "poly" and not i.outline:
            for a, b in i.segments():
                ends.append((*s.at(a), *s.at(b)))
                owner.append(i.id)
    if len(ends) < 8:
        return []
    ends = np.array(ends).reshape(-1, 2, 2)
    owner = np.array(owner)
    long = np.hypot(*(ends[:, 1] - ends[:, 0]).T)
    tree = STRtree(shapely.linestrings(ends))
    symbols = [LineString([s.at(p) for p in i.outline_points()]) for i in s.items
               if i.layer in (DOOR, WINDOW) and i.kind != "text" and len(i.outline_points()) > 1]
    marks = STRtree(symbols)
    out: list[_End] = []
    for n in np.flatnonzero((long > 0.04) & (long < 0.5)):
        a, b = ends[n]
        d = (b - a) / long[n]
        side = np.array([-d[1], d[0]])
        back = []
        for p in (a, b):
            found = None
            for k in tree.query(Point(p), "dwithin", distance=0.002):
                u, v = ends[k] if np.hypot(*(ends[k, 0] - p)) < 0.003 else ends[k][::-1]
                if k == n or np.hypot(*(u - p)) > 0.003 or long[k] < 0.3:
                    continue
                turn = (v - u) / long[k]
                if abs(turn @ d) < 0.02:
                    found = turn, owner[k]
            back.append(found)
        if None in back or back[0][0] @ back[1][0] < 0.99:
            continue
        way = -back[0][0] if abs(back[0][0] @ side) > 0.9 else side
        ahead = Polygon([a + way * 0.004, b + way * 0.004, b + way * most, a + way * most])
        hit = [k for k in tree.query(ahead, "intersects") if k != n]
        if not hit or symbols and len(marks.query(ahead, "intersects")):
            continue
        level = [(float((ends[k, 0] - a) @ way), *np.sort((ends[k] - a) @ d)) for k in hit
                 if abs((ends[k, 1] - ends[k, 0]) @ way) < 0.02 * long[k]]
        if not level:
            continue
        gap = min(g for g, *_ in level)
        t = [0.0, 0.0]  # the face may be drawn in several pieces
        for g, lo, hi in sorted(level, key=lambda v: v[1]):
            if g < gap + 0.003 and lo < t[1] + 0.01:
                t = [min(t[0], lo), max(t[1], hi)]
        strip = Polygon([a + way * 0.004, b + way * 0.004, b + way * (gap - 0.004),
                         a + way * (gap - 0.004)])
        # The whole end looks at the other wall, and nothing stands in between.
        if gap < 0.01 or t[0] > 0.01 or t[1] < long[n] - 0.01 or len(tree.query(
                strip, "intersects")):
            continue
        spot = Point((a + b) / 2 + way * gap / 2)
        if all(spot.distance(o.spot) > 0.1 for o in out):
            out.append(_End((a, b), way, gap, sorted({int(owner[n]), int(back[0][1]),
                                                      int(back[1][1])}), spot))
    return out


def doubled(s: Sheet) -> None:
    """A wall drawn twice, a little beside itself."""
    ends = np.array([(*s.at(a), *s.at(b)) for i in s.items
                     if i.layer == WALL and i.kind == "poly" and not i.filled and not i.outline
                     for a, b in i.segments()], float).reshape(-1, 2, 2)
    long = np.hypot(*(ends[:, 1] - ends[:, 0]).T)
    ends, long = ends[long > 0.3], long[long > 0.3]
    if len(ends) < 8:
        return
    lines = shapely.linestrings(ends)
    one, two = STRtree(lines).query(lines, predicate="dwithin", distance=0.04)
    keep = one < two
    one, two = one[keep], two[keep]
    d = (ends[one, 1] - ends[one, 0]) / long[one, None]
    p, q = ends[two, 0] - ends[one, 0], ends[two, 1] - ends[one, 0]
    off = np.c_[d[:, 0] * p[:, 1] - d[:, 1] * p[:, 0], d[:, 0] * q[:, 1] - d[:, 1] * q[:, 0]]
    t = np.sort(np.c_[(d * p).sum(1), (d * q).sum(1)], axis=1)
    both = np.minimum(t[:, 1], long[one]) - np.maximum(t[:, 0], 0)
    gap = np.abs(off).mean(1)
    hit = np.flatnonzero((np.abs(off[:, 0] - off[:, 1]) < 0.002) & (both > 0.3)
                         & (gap > 0.003) & (gap < 0.04))
    spots: list[tuple] = []
    for n in hit:
        mid = Point(ends[one[n]].mean(0))
        if all(mid.distance(m) > 0.6 for m, *_ in spots):
            spots.append((mid, n))
    # Plaster and linings are drawn all over a plan, a slip only once or twice.
    if 0 < len(spots) <= 3 and both[hit].sum() < 0.12 * long.sum():
        for _, n in spots:
            s.findings.append(Finding(
                "wall", None, f"Two wall lines lie only {say(gap[n] * 1000, s)} apart",
                "The wall may be drawn twice", around([*ends[one[n]], *ends[two[n]]], 0.15),
                fix="Delete one of them"))


def lost_names(s: Sheet) -> None:
    """Names of rooms that stand in no closed room."""
    if not s.plan or len(s.plan.rooms) < 2 or s.model is None:
        return
    from . import audit

    hull = s.plan.filled.envelope
    every = STRtree([r.shape for r in s.plan.rooms])
    out = []
    for i in texts(s):
        at = Point(s.at(i.text_center()))
        if i.layer != DIMS and len(i.text) < 40 and hull.buffer(-0.3).contains(at) and \
                audit.is_name(i.text) and not len(every.query(at, "intersects")) and \
                s.plan.filled.distance(at) > 0.02:
            out.append((i, at))
    # A plan with several such names was read badly, or its parts are open on purpose.
    if 0 < len(out) <= max(1, len(s.plan.rooms) // 6):
        for i, at in out:
            s.findings.append(Finding(
                "wall", None, f'"{i.text.strip()[:40]}" stands in no closed room',
                "A wall or a door may be missing", at.buffer(0.6).envelope,
                fix="Close the walls around it"))


# --------------------------------------------------------------------------- #
# Sizes that are missing
# --------------------------------------------------------------------------- #


def _rows(s: Sheet) -> tuple[dict, dict]:
    """Where the written sizes begin and end: {row: places} for sizes along x and along y."""
    out = defaultdict(set), defaultdict(set)
    for d in s.found["dimensions"]:
        if not d["ok"]:
            continue
        a, b = (s.at(p) for p in d["line"])
        run = math.dist(a, b)
        for axis in (0, 1):
            if run > 0.05 and abs(a[1 - axis] - b[1 - axis]) < 0.02 * run:
                out[axis][round((a[1 - axis] + b[1 - axis]) / 2 / 0.05)] |= {a[axis], b[axis]}
    return out


def missing_sizes(s: Sheet) -> None:
    """Rooms and outsides that nobody can measure off the drawing."""
    if not s.plan or s.model is None or sum(d["ok"] for d in s.found["dimensions"]) < 4:
        return  # "no written size" is said elsewhere
    rows = _rows(s)
    lists = [[np.array(sorted(v)) for v in r.values()] for r in rows]

    def told(axis: int, low: float, high: float, out: float) -> bool:
        """One row has a mark at both faces, or at the middle or far side of these walls."""
        return any(((r > low - out) & (r < low + 0.04)).any()
                   and ((r < high + out) & (r > high - 0.04)).any() for r in lists[axis])

    bare, whole = [], 0
    for room in s.plan.rooms:
        x0, y0, x1, y1 = room.shape.bounds
        box = (x1 - x0) * (y1 - y0)
        if room.name.startswith("Room") or room.kind in SHUT or not (
                room.shape.area > max(2, 0.9 * box)):
            continue
        whole += 1
        if any(parse_room_size(i.text) for i in s.words_in(room.shape)):
            continue
        gone = [axis for axis, (low, high) in enumerate(((x0, x1), (y0, y1)))
                if not told(axis, low, high, 0.3)]
        if gone:
            bare.append((room, gone))
    if whole and not bare:
        s.passed.append("Every room can be measured by its written sizes")
    elif len(bare) > max(1, 0.4 * whole):
        s.findings.append(Finding(
            "size", None, f"{len(bare)} of {whole} rooms have no full size written",
            "On site they would have to be measured off the paper", None,
            fix="Write the width and the depth of every room", ops=[
                op for room, gone in bare for axis in gone if (op := _inside_size(s, room, axis))]))
    else:
        for room, gone in bare:
            what = "No size" if len(gone) == 2 else "No width" if gone == [0] else "No depth"
            s.findings.append(Finding(
                "size", None, f"{what} of {room.name} is written", "Every other room has its size",
                room.shape, fix="Add the size",
                ops=[op for axis in gone if (op := _inside_size(s, room, axis))]))
    _overall(s, lists)


def _inside_size(s: Sheet, room, axis: int) -> dict | None:
    """A size from face to face through a free part of the room."""
    x0, y0, x1, y1 = room.shape.bounds
    low, high, base, top = ((x0, x1, y0, y1), (y0, y1, x0, x1))[axis]
    words = [Point(s.at(i.text_center())) for i in texts(s)]
    best = None
    for share in (0.2, 0.8, 0.35, 0.65, 0.1, 0.9):
        level = base + share * (top - base)
        line = [(low, level), (high, level)] if axis == 0 else [(level, low), (level, high)]
        way = LineString(line)
        if way.difference(room.shape.buffer(0.01)).length > 0.02:
            continue
        free = min((way.distance(p) for p in words), default=9.0)
        if best is None or free > best[0]:
            best = free, line
        if free > 0.4:
            break
    if best is None:
        return None
    a, b = (s.to_edit(p) for p in best[1])
    return {"op": "size", "a": a, "b": b, "off": 0.0}


def _overall(s: Sheet, lists) -> None:
    edge = permit.outline(s.plan)
    if edge.is_empty:
        return
    x0, y0, x1, y1 = edge.bounds
    for axis, name, low, high in ((0, "length", x0, x1), (1, "depth", y0, y1)):
        if any((np.abs(r - low) < 0.3).any() and (np.abs(r - high) < 0.3).any()
               for r in lists[axis]):
            continue
        marks = [r for r in lists[axis] if len(r)]
        if not marks:
            continue
        a, b = ((low, y0), (high, y0)) if axis == 0 else ((x0, low), (x0, high))
        used = [p for d in s.found["dimensions"] for p in map(s.at, d["line"])]
        far = max([0.6, *(y0 - p[1] + 0.5 for p in used if p[1] < y0)][:200]) if axis == 0 else \
            max([0.6, *(x0 - p[0] + 0.5 for p in used if p[0] < x0)][:200])
        n = s.way_to_edit((0, -1) if axis == 0 else (-1, 0))
        p, q = np.array(s.to_edit(a)), np.array(s.to_edit(b))
        left = np.array([-(q - p)[1], (q - p)[0]])
        s.findings.append(Finding(
            "size", None, f"The whole {name} of the plan is not written",
            f"It is {say((high - low) * 1000, s)}", None, fix="Add one size over the whole plan",
            ops=[{"op": "size", "a": list(p), "b": list(q),
                  "off": round(min(far, 6.0) * (1 if left @ n > 0 else -1), 3)}]))


# --------------------------------------------------------------------------- #
# Doors
# --------------------------------------------------------------------------- #

_FROM = {"passage": 0, "living": 1, "stair": 2, "room": 3, "work": 3, "kitchen": 4, "bed": 5}


def new_door(s: Sheet, room: rooms.Room) -> dict | None:
    """The best place for a door of a room without one: from the passage, near a corner."""
    if s.model is None:
        return None
    wide = 0.75 if room.kind in ("toilet", "store") else 0.9
    best = None
    for side, (p, d, length) in enumerate(room.sides):
        n = np.array([-d[1], d[0]])
        busy = [(a - 0.1, b + 0.1) for a, b, _ in room.cuts(side)]
        for start in np.arange(0.1, length - wide - 0.1 + 1e-9, 0.1):
            if any(start < b and start + wide > a for a, b in busy):
                continue
            middle = p + d * (start + wide / 2)
            wall = s.model and s.element(Point(middle - n * 0.03).buffer(0.01), "wall")
            if not wall:
                continue
            beyond = Point(middle - n * (wall.thick + 0.3))
            other = next((r for r in s.plan.rooms if r is not room and r.shape.contains(beyond)),
                         None)
            if other is None or other.kind not in _FROM:
                continue
            ends = [Point(p + d * (start + k) - n * (wall.thick + 0.05)) for k in (0, wide)]
            if not all(other.shape.buffer(0.03).contains(e) for e in ends):
                continue
            rank = _FROM[other.kind], round(min(start, length - start - wide), 2)
            if best is None or rank < best[0]:
                best = rank, {"op": "add_opening", "wall": wall.id, "kind": "door",
                              "width": wide, "at": [round(v, 5) for v in s.to_edit(
                                  middle - n * wall.thick / 2)]}, other
    if best is None:
        return None
    return {"fix": f"Put a door in it, from {best[2].name}", "ops": [best[1]]}


def other_swing(s: Sheet, door, others: list) -> dict | None:
    """Another way to hang a door, so that it opens freely."""
    e = s.element(door.shape, "door")
    if e is None or door.hinge is None:
        return None
    a, b = np.array(s.from_edit(e.a)), np.array(s.from_edit(e.b))
    d = (b - a) / max(np.hypot(*(b - a)), 1e-9)
    n = np.array([-d[1], d[0]])
    at_a = Point(a).distance(door.hinge) < Point(b).distance(door.hinge)
    up = (np.array(door.swing.centroid.coords[0]) - a) @ n > 0
    walls = s.plan.walls
    for hinge, side in ((not at_a, up), (at_a, not up), (not at_a, not up)):
        foot, way = (a, d) if hinge else (b, -d)
        turn = n if side else -n
        foot = foot + turn * e.thick / 2
        angles = np.linspace(0, math.pi / 2, 13)
        fan = Polygon([foot, *(foot + e.long * (way * math.cos(t) + turn * math.sin(t))
                               for t in angles)])
        if fan.buffer(-0.03).intersection(walls).area < 0.02 and all(
                fan.intersection(o.swing).area < 0.02 for o in others):
            return {"op": "swing", "id": e.id,
                    "swing": ("a" if hinge else "b") + ("+" if side else "-")}
    return None


# --------------------------------------------------------------------------- #
# Building rules
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Rules:
    """Which rules to hold the plan against."""

    place: str = "auda"
    use: str = rules.HOUSE
    tall: float = 3.0
    glass: float = 1.2
    advice: bool = True
    fixes: bool = True  # also find out how each could be put right, which takes longer

    def wish(self) -> comply.Wish:
        return comply.Wish(place=self.place, use=self.use, tall=self.tall, glass=self.glass,
                           advice=self.advice)


def by_rules(s: Sheet, asked: Rules) -> None:
    if not s.plan or not s.plan.rooms:
        s.skipped.append("The building rules: no closed rooms were found")
        return
    wish = asked.wish()
    issues, kept, _ = comply.check(s.plan, wish)
    book = rules.PLACES[asked.place].name
    if kept:
        s.passed.append(f"{kept} rules of {book} are kept")
    if not issues:
        return
    better, _, mended, _ = comply.mend(s.plan, wish) if asked.fixes else (s.plan, 0, [], 0)
    done = {(i.key, i.index): i.done for i in mended if i.done}
    new = _new_openings(s.plan, better, by_index=True) if s.model is not None else {}
    for i in issues:
        fix = done.get((i.key, i.index), "")
        s.findings.append(Finding(
            "rule", True if i.law and s.found["scale"]["proven"] else None, i.text,
            f"{i.why} ({book})", i.at, fix=fix[:1].upper() + fix[1:],
            ops=[op for old, o in new.get(i.index, ()) for op in _opening_ops(s, old, o)]
            if i.key in ("window", "light", "vent", "stairlight", "entry") else []))


def _new_openings(was: rooms.Plan, now: rooms.Plan, *, by_index=False) -> dict:
    """{room: (opening before or None, opening now)} where no wall of the room has moved."""
    out = defaultdict(list)
    for i, (a, b) in enumerate(zip(was.rooms, now.rooms)):
        if not a.shape.equals_exact(b.shape, 1e-6):
            continue
        for o in b.openings:
            if any(o.kind == p.kind and o.shape.equals_exact(p.shape, 1e-6) for p in a.openings):
                continue
            old = [p for p in a.openings if p.kind == o.kind and p.shape.intersects(o.shape)]
            out[i if by_index else a.name].append((old[0] if old else None, o))
    return out


def _opening_ops(s: Sheet, old, new) -> list[dict]:
    """A new or a wider opening, as the editor makes it."""
    at = [round(v, 5) for v in s.to_edit(new.shape.centroid.coords[0])]
    if old is not None:
        e = s.element(old.shape, old.kind)
        if e is None:
            return []
        return [{"op": "width", "id": e.id, "width": round(float(new.width), 4)},
                {"op": "slide", "id": e.id, "to": at}]
    wall = s.element(new.shape, "wall")
    if wall is None:
        return []
    return [{"op": "add_opening", "wall": wall.id, "kind": new.kind, "at": at,
             "width": round(float(new.width), 4)}]


# --------------------------------------------------------------------------- #
# Floor over floor
# --------------------------------------------------------------------------- #


def over_each_other(sheets: list[Sheet]) -> None:
    """Stairs, lifts and columns of one floor against the floor below."""
    known = sorted((s for s in sheets if s.plan and s.found.get("level") is not None),
                   key=lambda s: s.found["level"])
    for below, s in zip(known, known[1:]):
        if s.found["level"] - below.found["level"] != 1:
            continue
        x, y = permit._over(below.plan, s.plan)
        up = shapely.affinity.translate(s.plan.filled, x, y)
        # Only floors whose walls mostly stand on each other are known to be laid right.
        if up.intersection(below.plan.filled.buffer(0.03)).area < 0.55 * up.area:
            s.skipped.append(f"{s.name} over {below.name.lower()}: they are too different to be "
                             "laid on each other for sure")
            continue
        good = 0
        for t in s.plan.stairs:
            here = shapely.affinity.translate(t.area, x, y)
            if not below.plan.stairs:
                continue
            if any(here.intersection(b.area).area > 0.15 * min(here.area, b.area.area)
                   for b in below.plan.stairs):
                good += 1
                continue
            far = min(here.distance(b.area) for b in below.plan.stairs)
            s.findings.append(Finding(
                "floor", True if far > 0.3 else None,
                f"The stair does not stand over the one of the {below.name.lower()}",
                f"{say(far * 1000, s)} between them", t.area.envelope.buffer(0.1),
                fix="Put both stairs in one place"))
        for r in s.plan.rooms:
            if r.kind != "shaft" or not r.name.strip():
                continue
            here = shapely.affinity.translate(r.shape, x, y)
            same = [b for b in below.plan.rooms if b.kind == "shaft"
                    and b.name.split()[:1] == r.name.split()[:1]]
            if not same:
                continue
            best = max(same, key=lambda b: (b.shape.intersection(here).area,
                                            -b.shape.centroid.distance(here.centroid)))
            off = math.dist(best.shape.centroid.coords[0], here.centroid.coords[0])
            alike = 0.85 < best.shape.area / here.area < 1.18
            if off < 0.05:
                good += 1
            elif alike and off < 1.5:
                s.findings.append(Finding(
                    "floor", True, f"{r.name} is {say(off * 1000, s)} beside the one of the "
                    f"{below.name.lower()}", "A shaft must run straight up", r.shape,
                    fix="Put the shaft in one place on every floor"))
        if good and good == len(s.plan.stairs) + sum(r.kind == "shaft" for r in s.plan.rooms):
            s.passed.append(f"Stairs and shafts stand over the {below.name.lower()}")
