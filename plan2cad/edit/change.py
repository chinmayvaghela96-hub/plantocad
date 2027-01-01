"""Changes to the elements of a floor plan: tried on a copy, checked, then taken or refused.

A change is a small dict such as {"op": "move", "id": "W4", "by": 0.3}. Lengths are in metres.
Several changes make one step: all of them hold or none. What stands on a moved wall comes with it:
walls that end on it grow or shrink, its doors and windows move along, its own ends stay on the
walls they stood on.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.strtree import STRtree

from .. import cad_export as cad
from .. import marking, safe
from ..model import DrawingError
from .elements import GRID, SWINGS, Element, Model, _one, _pt, _runs, bar, way

OPEN = 2.5  # a passage wider than this joins two rooms, as in marking.py
STUB = 1.5  # shorter than this many times its thickness, a piece is only a corner
REACH = 0.02  # metres; an end this near to a wall stands on it
FINE = 1e-7  # below this, lengths are the same
SHORTEST = 0.02
SLANT = 0.17  # sine of the angle (10 degrees) from which two walls cross each other
KINDS = ("move", "end", "thick", "slide", "width", "kind", "add_wall", "add_opening", "delete",
         "cut", "shift", "lock", "confirm", "swing",
         "room", "merge", "open")


_NAME = re.compile(r"(?:\b[Tt]he (?:door|window|opening) )?\b([WDNCP])(\d{1,7})\b")
_WORDS = {"W": "wall", "D": "door", "N": "window", "C": "solid part", "P": "passage"}


def plain(text: str) -> str:
    """A message for people: "this wall" and "another wall" in place of W12 and W40."""
    seen: dict[str, list[str]] = {}

    def word(found) -> str:
        kind, number = found.groups()
        known = seen.setdefault(kind, [])
        if number not in known:
            known.append(number)
        out = ("this ", "another ", "a third ")[min(known.index(number), 2)] + _WORDS[kind]
        start = found.start() == 0 or text[:found.start()].rstrip().endswith((".", ":"))
        return out[0].upper() + out[1:] if start else out

    return _NAME.sub(word, text)


class Refused(DrawingError):
    """The change makes no sense here. The message says why and is safe to show."""


@dataclass
class Problem:
    level: str  # "stop": cannot be built, "warn": look at it, "info"
    text: str
    at: tuple[float, float]
    ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"level": self.level, "text": plain(self.text), "ids": self.ids,
                "at": [round(self.at[0], 4), round(self.at[1], 4)]}


@dataclass
class Result:
    model: Model
    problems: list[Problem]
    changed: list[str]  # exchanged or added
    gone: list[str]
    rooms: list[Polygon]  # of the whole floor afterwards
    before: list[Polygon]  # the rooms near the change, as they were
    after: list[Polygon]

    @property
    def ok(self) -> bool:
        return not any(p.level == "stop" for p in self.problems)


class _Rows:
    """Many walls as arrays, to ask all of them at once how far away a point is."""

    def __init__(self, walls: list[Element]):
        self.walls = walls
        self.a = np.array([w.a for w in walls], float).reshape(-1, 2)
        self.b = np.array([w.b for w in walls], float).reshape(-1, 2)
        run = self.b - self.a
        self.long = np.hypot(run[:, 0], run[:, 1])
        self.d = run / np.maximum(self.long, 1e-9)[:, None]
        self.n = np.stack([-self.d[:, 1], self.d[:, 0]], 1)
        self.half = np.array([w.thick / 2 for w in walls], float)

    def far(self, p) -> np.ndarray:
        """Distance from the point to the rectangle of every wall."""
        v = np.asarray(p, float) - self.a
        t, o = (v * self.d).sum(1), np.abs((v * self.n).sum(1))
        return np.hypot(np.maximum(np.maximum(-t, t - self.long), 0), np.maximum(o - self.half, 0))

    def across(self, n) -> np.ndarray:
        return np.abs(self.d @ n)


def _apart(wall: Element, points: np.ndarray) -> np.ndarray:
    """Distance from every point to the rectangle of one wall."""
    v = points - np.array(wall.a)
    t, o = v @ wall.way, np.abs(v @ _normal(wall))
    return np.hypot(np.maximum(np.maximum(-t, t - wall.long), 0),
                    np.maximum(o - wall.thick / 2, 0))


def _normal(e: Element) -> np.ndarray:
    d = e.way
    return np.array([-d[1], d[0]])


def _faces(e: Element) -> tuple[float, float]:
    """Both faces of a wall, measured across it from the origin."""
    middle = float(_normal(e) @ e.a)
    return middle - e.thick / 2, middle + e.thick / 2


def _number(change: dict, name: str, low: float, high: float) -> float:
    try:
        if isinstance(change[name], bool):
            raise ValueError
        value = float(change[name])
    except (KeyError, TypeError, ValueError, OverflowError):
        raise Refused(f"The number for '{name}' is missing.") from None
    if not math.isfinite(value) or not low <= value <= high:
        raise Refused(f"{value * 1000:.0f} mm is not possible here. It must be from "
                      f"{low * 1000:.0f} to {high * 1000:.0f} mm.")
    return value


def _place(change: dict, name: str) -> np.ndarray:
    try:
        if not isinstance(change[name], (list, tuple, np.ndarray)) or any(
                isinstance(v, bool) for v in change[name]):
            raise ValueError
        x, y = (float(v) for v in change[name])
    except (KeyError, TypeError, ValueError, OverflowError):
        raise Refused(f"The place for '{name}' is missing.") from None
    if not (math.isfinite(x) and math.isfinite(y) and abs(x) < 1e6 and abs(y) < 1e6):
        raise Refused("This place is not on the drawing.")
    return np.array([x, y])


def _get(m: Model, change: dict, *kinds: str) -> Element:
    e = m.elements.get(str(change.get("id", "")))
    if e is None and "spot" in change:  # one that an earlier change of the same list has made
        spot = _place(change, "spot")
        e = min((x for x in m.of(change.get("of")) if x.shape.distance(Point(spot)) < 0.05),
                key=lambda x: math.dist(spot, ((x.a[0] + x.b[0]) / 2, (x.a[1] + x.b[1]) / 2)),
                default=None)
    if e is None:
        raise Refused(f"There is no element {change.get('id', '')} any more.")
    if kinds and e.kind not in kinds:
        raise Refused(f"{e.id} is a {e.kind}. This change is for a {' or '.join(kinds)}.")
    if e.locked and change["op"] != "lock":
        raise Refused(f"{e.id} is locked. Unlock it first.")
    return e


def _put(m: Model, old: Element, **new) -> Element:
    fresh = replace(old, **new)
    if fresh.state not in ("added",):
        fresh = replace(fresh, state="changed")
    if old.locked:
        raise Refused(f"{old.id} is locked, and this change would move it too.")
    m.elements[old.id] = fresh
    return fresh


def _with_ends(e: Element, a, b) -> Element:
    """The same element with its ends moved along it. What was drawn stays as drawn."""
    d = e.way
    a, b = np.asarray(a, float), np.asarray(b, float)
    if (b - a) @ d < SHORTEST - FINE:
        raise Refused(f"{e.id} would have no length left.")
    old = float(d @ e.a), float(d @ e.b)
    new = float(d @ a), float(d @ b)
    made = e.shape
    n = _normal(e)
    corners = shapely.get_coordinates(made)
    along, middle = corners @ d, float(n @ e.a)
    wide = 2 * max(abs(corners @ n - middle).max(), e.thick) + 0.1
    # Only the end that gets shorter is cut; the other one stays as it is drawn.
    low = new[0] if new[0] > old[0] + FINE else along.min() - 1
    high = new[1] if new[1] < old[1] - FINE else along.max() + 1
    if low > along.min() or high < along.max():
        made = made.intersection(bar(d * low + n * middle, d * high + n * middle, wide))
    more = []
    if new[0] < old[0] - FINE:
        more.append(bar(d * new[0] + n * middle, d * min(old[0] + 0.01, new[1]) + n * middle,
                        e.thick))
    if new[1] > old[1] + FINE:
        more.append(bar(d * max(old[1] - 0.01, new[0]) + n * middle, d * new[1] + n * middle,
                        e.thick))
    if more:
        made = safe.union_all([made, *more], GRID / 5)
    whole = bar(a, b, e.thick)
    return replace(e, a=_pt(a), b=_pt(b), shape=_one(made, whole) if made.area else whole)


def _reface(m: Model, wall: Element, low: float, high: float) -> None:
    """Puts the faces of a wall somewhere else and takes along what stands on it."""
    moved_only = abs(high - low - wall.thick) < 1e-9
    group = _straight_on(m, wall) if moved_only else [wall]
    n = _normal(wall)
    lo, hi = _faces(wall)
    by = (low + high) / 2 - (lo + hi) / 2
    if abs(by) < 1e-9 and abs(high - low - hi + lo) < 1e-9:
        return
    ids = {w.id for w in group}
    others = [e for e in m.elements.values() if e.id not in ids and e.host not in ids
              and (e.kind in ("wall", "way") or (e.kind in ("door", "window") and not e.host))
              and e.long > 1e-6]
    rows = _Rows(others)
    crossing = rows.across(n) > SLANT
    first = np.min([_apart(w, rows.a) for w in group], axis=0) <= REACH + FINE
    last = np.min([_apart(w, rows.b) for w in group], axis=0) <= REACH + FINE
    ends = [(others[i], bool(first[i]), bool(last[i])) for i in np.flatnonzero(crossing)
            if first[i] != last[i]]

    def across(p) -> float:
        """How far a point that stood on the wall moves across it."""
        if moved_only or hi - lo < 1e-9:
            return by
        o = float(n @ np.asarray(p))
        part = min(1.0, max(0.0, (o - lo) / (hi - lo)))
        return low + part * (high - low) - (lo + part * (hi - lo))

    stands = {}  # the crossing walls on which the ends of the group stand
    solid = np.array([e.kind == "wall" for e in others], bool)
    slope = rows.across(n)
    for w in group:
        for name in "ab":
            on = np.flatnonzero(crossing & solid
                                & (rows.far(getattr(w, name)) <= REACH + FINE))
            stands[w.id, name] = others[on[np.argmax(slope[on])]] if len(on) else None
    old = shapely.union_all([bar(w.a, w.b, w.thick) for w in group])
    for e, first, _ in ends:
        d = e.way
        a, b = np.array(e.a), np.array(e.b)
        if first:
            a = a + d * across(a) / float(d @ n)
        else:
            b = b + d * across(b) / float(d @ n)
        if (b - a) @ d < SHORTEST - FINE:
            if e.kind == "way":
                if e.locked:
                    raise Refused(f"{e.id} is locked. Unlock it first.")
                del m.elements[e.id]
                continue
            raise Refused(f"{wall.id} would go past the end of {e.id}.")
        fresh = _with_ends(e, a, b)
        # Bits of the old corner that belonged to this wall go with the corner.
        rest = old.buffer(0.01, join_style="mitre").difference(bar(a, b, e.thick))
        shape = _one(fresh.shape.difference(rest), bar(a, b, e.thick))
        _put(m, e, a=fresh.a, b=fresh.b, shape=shape)
    for w in group:
        new = {}
        for name in "ab":
            p, on = np.array(getattr(w, name)), stands[w.id, name]
            if on is not None and abs(by) > 1e-9:
                new[name] = p + on.way * by / float(on.way @ n)
            else:
                new[name] = p + n * by
        if moved_only:
            moved = replace(w, a=_pt(np.array(w.a) + n * by), b=_pt(np.array(w.b) + n * by),
                            shape=affinity.translate(w.shape, *(n * by)))
            moved = _with_ends(moved, new["a"], new["b"])
        else:
            if (new["b"] - new["a"]) @ w.way < SHORTEST - FINE:
                raise Refused(f"{w.id} would have no length left.")
            moved = replace(w, a=_pt(new["a"]), b=_pt(new["b"]), thick=high - low,
                            shape=bar(new["a"], new["b"], high - low))
        _put(m, w, a=moved.a, b=moved.b, shape=moved.shape, thick=moved.thick)
        for o in m.inside(w.id):
            if moved_only:
                _put(m, o, a=_pt(np.array(o.a) + n * by), b=_pt(np.array(o.b) + n * by),
                     shape=affinity.translate(o.shape, *(n * by)))
            else:
                a, b = np.array(o.a) + n * by, np.array(o.b) + n * by
                _put(m, o, a=_pt(a), b=_pt(b), thick=high - low, shape=bar(a, b, high - low))
    for w in group:  # a crossing wall that would end before the moved one is carried on to it
        for name in "ab":
            was, now = stands[w.id, name], m.elements[w.id]
            cross = m.elements.get(was.id) if was is not None else None
            if cross is None:
                continue
            d = was.way
            old = float(d @ was.a) - 0.005, float(d @ was.b) + 0.005
            if not old[0] <= float(d @ getattr(w, name)) <= old[1]:
                continue
            at, half = float(d @ getattr(now, name)), now.thick / 2
            t0, t1 = float(d @ cross.a), float(d @ cross.b)
            low, high = min(t0, at - half), max(t1, at + half)
            if low < t0 - 0.002 or high > t1 + 0.002:
                fresh = _with_ends(cross, np.array(cross.a) + d * (low - t0),
                                   np.array(cross.b) + d * (high - t1))
                _put(m, cross, a=fresh.a, b=fresh.b, shape=fresh.shape)
    old = shapely.union_all([bar(w.a, w.b, w.thick) for w in group])
    bits = [e for e in m.of("block") if e.shape.area < 0.05 and not e.locked
            and e.shape.distance(old) < 0.005]
    walls = [e.shape for e in m.of("wall") if e.id not in ids] if bits else []
    tree = STRtree(walls)
    for part in bits:  # small bits drawn on this wall alone
        if not walls or not len(tree.query(part.shape, predicate="dwithin", distance=0.005)):
            _put(m, part, a=_pt(np.array(part.a) + n * by), b=_pt(np.array(part.b) + n * by),
                 shape=affinity.translate(part.shape, *(n * by)))


def _straight_on(m: Model, wall: Element) -> list[Element]:
    """The wall with those that carry straight on from its ends, with no wall across between."""
    out, todo = [wall], [wall]
    n, (lo, hi) = _normal(wall), _faces(wall)
    rows = _Rows(m.of("wall"))
    lean = rows.across(n)
    offset = rows.a @ n
    # In one line: the middles lie within the thicker of both walls.
    line = (lean < 0.02) & (np.abs(offset - (lo + hi) / 2) < np.maximum(rows.half, (hi - lo) / 2))
    seen = {wall.id}
    while todo:
        w = todo.pop()
        for name in "ab":
            p = np.array(getattr(w, name))
            if ((rows.far(p) <= REACH + FINE) & (lean > SLANT)).any():
                continue
            t = p @ w.way
            near = np.minimum(np.abs(rows.a @ w.way - t), np.abs(rows.b @ w.way - t)) <= REACH
            for i in np.flatnonzero(line & near):
                e = rows.walls[i]
                if e.id not in seen:
                    seen.add(e.id)
                    out.append(e)
                    todo.append(e)
    return out


def _span(wall: Element, o: Element) -> tuple[float, float]:
    t = sorted((float(wall.way @ o.a), float(wall.way @ o.b)))
    return t[0], t[1]


def _free(m: Model, wall: Element, o: Element) -> tuple[float, float]:
    """From where to where the wall runs free around one of its openings: to its ends, the walls
    that cross it and the openings beside."""
    d, t = wall.way, _span(wall, o)
    lo, hi = float(d @ wall.a), float(d @ wall.b)
    for e in m.elements.values():
        if e.id in (wall.id, o.id) or e.kind == "way" or not e.shape.intersects(wall.shape):
            continue
        if e.kind == "wall" and abs(float(e.way @ d)) > 0.98:
            continue
        part = e.shape.intersection(wall.shape)
        if part.area < 1e-4:
            continue
        s = shapely.get_coordinates(part) @ d
        if s.max() <= t[0] + 0.005:
            lo = max(lo, float(s.max()))
        elif s.min() >= t[1] - 0.005:
            hi = min(hi, float(s.min()))
    return lo, hi


def _fill(m: Model, wall: Element, o: Element) -> None:
    """Wall where an opening was."""
    piece = bar(o.a, o.b, wall.thick)
    if wall.shape.intersection(piece).area < 0.999 * piece.area:
        _put(m, wall, shape=_one(safe.union_all([wall.shape, piece], GRID / 5), wall.shape))


def _set_opening(m: Model, wall: Element, o: Element | None, kind: str, t0: float, t1: float
                 ) -> Element:
    d, n = wall.way, _normal(wall)
    lo, hi = float(d @ wall.a), float(d @ wall.b)
    if t0 < lo - 1e-6 or t1 > hi + 1e-6:
        raise Refused(f"The {kind} does not fit: {wall.id} is {wall.long * 1000:.0f} mm long and "
                      "the opening would reach past its end.")
    middle = float(n @ wall.a)
    a, b = d * t0 + n * middle, d * t1 + n * middle
    shape = bar(a, b, wall.thick)
    if o is None:
        o = Element(m.fresh(kind), kind, shape, _pt(a), _pt(b), wall.thick, wall.id, state="added")
        m.elements[o.id] = o
        return o
    _fill(m, wall, o)
    if o.way @ d < 0:  # keep the physical hinge and swing after joining opposite runs
        a, b = b, a
    return _put(m, o, kind=kind, a=_pt(a), b=_pt(b), thick=wall.thick, shape=shape,
                swing=o.swing if kind == "door" else "")


def _to_wall(m: Model, p: np.ndarray, d: np.ndarray, thick: float) -> np.ndarray:
    """The end of a new wall, carried through the wall it is meant to stand on."""
    best, far = None, 0.0
    for e in m.of("wall"):
        n = _normal(e)
        slope = float(d @ n)
        if abs(slope) < SLANT or _apart(e, p[None])[0] > max(0.15, thick):
            continue
        lo, hi = _faces(e)
        t = ((hi if slope > 0 else lo) - float(n @ p)) / slope
        if best is None or abs(t) < abs(far):
            best, far = e, t
    return p + d * far if best is not None else p


def _do(m: Model, change: dict) -> None:
    op = change.get("op")
    if op not in KINDS:
        raise Refused("This change is not known.")
    if op in ("thick", "width") and change.get("keep", "middle") not in ("low", "high", "middle"):
        raise Refused("Choose which side to keep fixed.")
    if op == "move":
        wall = _get(m, change, "wall")
        by = _number(change, "by", -200, 200)
        lo, hi = _faces(wall)
        _reface(m, wall, lo + by, hi + by)
    elif op == "thick":
        wall = _get(m, change, "wall")
        thick = _number(change, "thick", 0.02, 3)
        lo, hi = _faces(wall)
        keep = change.get("keep", "middle")
        low = {"low": lo, "high": hi - thick}.get(keep, (lo + hi - thick) / 2)
        _reface(m, wall, low, low + thick)
    elif op == "end":
        wall = _get(m, change, "wall", "way")
        name = change.get("end")
        if name not in ("a", "b"):
            raise Refused("Choose which end should move.")
        d = wall.way
        p = np.array(getattr(wall, name))
        p = p + d * float(d @ (_place(change, "to") - p))
        if wall.kind == "wall":
            p = _to_wall(m, p, d if name == "b" else -d, 0.03)
        ends = {"a": wall.a, "b": wall.b, name: p}
        fresh = _with_ends(wall, ends["a"], ends["b"])
        _put(m, wall, a=fresh.a, b=fresh.b, shape=fresh.shape)
    elif op == "slide":
        o, wall = _hosted(m, change)
        t = _span(wall, o)
        if "to" in change:
            by = float(wall.way @ _place(change, "to")) - sum(t) / 2
        else:
            by = _number(change, "by", -200, 200)
        _set_opening(m, wall, o, o.kind, t[0] + by, t[1] + by)
    elif op == "width":
        o, wall = _hosted(m, change)
        width = _number(change, "width", 0.1, 30)
        t = _span(wall, o)
        t0 = {"low": t[0], "high": t[1] - width}.get(change.get("keep"))
        if t0 is None:  # both ways alike, or away from the corner that is near
            t0 = (sum(t) - width) / 2
            low, high = _free(m, wall, o)
            if high - low >= width - FINE and t[0] > low - FINE and t[1] < high + FINE:
                t0 = min(max(t0, low), high - width)
        _set_opening(m, wall, o, o.kind, t0, t0 + width)
    elif op == "kind":
        o = _get(m, change, "door", "window")
        if change.get("kind") not in ("door", "window"):
            raise Refused("An opening is a door or a window.")
        _put(m, o, kind=change["kind"], swing="")
    elif op == "add_wall":
        a, b = _place(change, "a"), _place(change, "b")
        thick = _number(change, "thick", 0.02, 3)
        if math.dist(a, b) < 0.05 - FINE:
            raise Refused("A wall must be at least 50 mm long.")
        d = (b - a) / math.dist(a, b)
        a, b = _to_wall(m, a, -d, thick), _to_wall(m, b, d, thick)
        e = Element(m.fresh("wall"), "wall", bar(a, b, thick), _pt(a), _pt(b), thick,
                    state="added")
        m.elements[e.id] = e
    elif op == "add_opening":
        spot = {} if change.get("wall") else {"spot": change.get("at"), "of": "wall"}
        wall = _get(m, {**change, "id": change.get("wall"), **spot}, "wall")
        kind = change.get("kind")
        if kind not in ("door", "window"):
            raise Refused("An opening is a door or a window.")
        width = _number(change, "width", 0.1, 30)
        t = float(wall.way @ _place(change, "at"))
        _set_opening(m, wall, None, kind, t - width / 2, t + width / 2)
    elif op == "delete":
        e = _get(m, change)
        for o in m.inside(e.id):
            if o.locked:
                raise Refused(f"{o.id} in this wall is locked.")
            del m.elements[o.id]
        del m.elements[e.id]
        if e.host in m.elements:
            _fill(m, m.elements[e.host], e)
    elif op == "cut":
        _cut(m, change)
    elif op == "room":
        _room(m, change)
    elif op == "merge":
        _merge(m, change)
    elif op == "open":  # a way between two rooms where no wall stands
        a, b = _place(change, "a"), _place(change, "b")
        thick = _number(change, "thick", 0.02, 3)
        if math.dist(a, b) < 0.3:
            raise Refused("An open way must be at least 300 mm wide.")
        e = Element(m.fresh("way"), "way", bar(a, b, thick), _pt(a), _pt(b), thick, state="added")
        m.elements[e.id] = e
    elif op == "shift":
        e = _get(m, change, "block")
        by = _place(change, "by")
        _put(m, e, a=_pt(np.array(e.a) + by), b=_pt(np.array(e.b) + by),
             shape=affinity.translate(e.shape, *by))
    elif op == "swing":
        o = _get(m, change, "door")
        if change.get("swing") not in SWINGS:
            raise Refused("A door has its hinge at one end and opens to one side.")
        _put(m, o, swing=change["swing"])
    elif op == "lock":
        e = _get(m, change)
        if not isinstance(change.get("on", True), bool):
            raise Refused("Say whether to lock or unlock this element.")
        m.elements[e.id] = replace(e, locked=change.get("on", True))
    elif op == "confirm":
        e = _get(m, change)
        m.elements[e.id] = replace(e, sure=1.0, why="", state="confirmed")


def _hosted(m: Model, change: dict) -> tuple[Element, Element]:
    o = _get(m, change, "door", "window")
    wall = m.elements.get(o.host)
    if wall is None:
        raise Refused(f"{o.id} does not stand in one straight wall. Delete it and put a new one "
                      "in the wall you mean.")
    return o, wall


def clear(m: Model, at, way) -> tuple:
    """What stands on both sides of a point: (free length back, element, free length ahead,
    element). Both None where nothing stands within 60 m."""
    at, way = np.asarray(at, float), np.asarray(way, float)
    ray = LineString([at - way * 60, at + way * 60])
    found: list = [None, None, None, None]
    for e in m.elements.values():
        if e.kind == "way" or not e.shape.intersects(ray):
            continue
        for part in shapely.get_parts(e.shape.intersection(ray)):
            t = (shapely.get_coordinates(part) - at) @ way
            if t.min() <= 0 <= t.max():
                raise Refused("This place is inside a wall. Choose a place in the room.")
            side, far = (2, float(t.min())) if t.min() > 0 else (0, float(-t.max()))
            if found[side] is None or far < found[side]:
                found[side], found[side + 1] = far, e
    return tuple(found)


def _room(m: Model, change: dict) -> None:
    """Gives a room this clear size along a direction by moving one of its walls, or both."""
    at, way = _place(change, "at"), _place(change, "way")
    if not 0.99 < np.hypot(*way) < 1.01:
        raise Refused("The direction of this size is not clear.")
    way = way / np.hypot(*way)
    size = _number(change, "size", 0.3, 100)
    back, first, ahead, second = clear(m, at, way)
    if first is None or second is None:
        raise Refused("The room is open on this side, so it has no size here.")
    grow = size - back - ahead
    side = change.get("side", "ahead")
    if side not in ("ahead", "back", "both"):
        raise Refused("Say which wall moves.")
    shares = {"ahead": ((second, 1.0),), "back": ((first, -1.0),),
              "both": ((second, 0.5), (first, -0.5))}[side]
    for e, share in shares:
        wall = m.elements.get(e.host) if e.kind in ("door", "window") else m.elements.get(e.id)
        if wall is None or wall.kind != "wall":
            raise Refused("What stands on this side is not a straight wall. Move it by hand.")
        n = _normal(wall)
        turn = float(n @ way)
        if abs(turn) < 0.9998:
            raise Refused("The wall on this side is not square to this size.")
        if abs(grow * share) > FINE:
            _do(m, {"op": "move", "id": wall.id, "by": grow * share * turn})


def _merge(m: Model, change: dict) -> None:
    """Pieces of one straight wall become one wall, with all their doors and windows."""
    ids = change.get("ids")
    if not isinstance(ids, list) or len(ids) > 50 or not all(
            isinstance(i, str) for i in ids) or len(set(ids)) < 2:
        raise Refused("Choose at least two walls to join.")
    walls = [_get(m, {**change, "id": i}, "wall") for i in dict.fromkeys(ids)]
    first = max(walls, key=lambda w: w.long)
    d, (lo, hi) = first.way, _faces(first)
    n = _normal(first)
    for w in walls:
        near = sorted((float(n @ w.a), float(n @ w.b)))
        if abs(float(w.way @ n)) > SLANT or near[0] < lo - 0.02 or near[1] > hi + 0.02 or abs(
                w.thick - first.thick) > 0.05:
            raise Refused(f"{w.id} does not run straight on from {first.id}.")
    spans = sorted(tuple(sorted((float(d @ w.a), float(d @ w.b)))) for w in walls)
    middle = n * float(n @ first.a)
    gaps, end = [], spans[0][1]
    for start, stop in spans[1:]:
        if start - end > 0.6:
            raise Refused("There is a gap between these walls.")
        if start - end > 1e-6:
            gaps.append(bar(d * end + middle, d * start + middle, first.thick))
        end = max(end, stop)
    a, b = d * spans[0][0] + middle, d * end + middle
    shape = _one(safe.union_all([*(w.shape for w in walls), *gaps], GRID / 5),
                 bar(a, b, first.thick))
    for w in walls:
        for o in m.inside(w.id):
            m.elements[o.id] = replace(o, host=first.id)
        if w is not first:
            del m.elements[w.id]
    _put(m, first, a=_pt(a), b=_pt(b), shape=shape)


def _cut(m: Model, change: dict) -> None:
    """Takes a piece out of a wall and leaves the way open."""
    wall = _get(m, change, "wall")
    d, n = wall.way, _normal(wall)
    t0, t1 = sorted((float(d @ _place(change, "a")), float(d @ _place(change, "b"))))
    lo, hi = float(d @ wall.a), float(d @ wall.b)
    t0, t1 = max(t0, lo), min(t1, hi)
    if t1 - t0 < 0.05 - FINE:
        raise Refused("The piece to take out must be at least 50 mm long.")
    middle = n * float(n @ wall.a)
    for o in m.inside(wall.id):
        s = _span(wall, o)
        if s[0] < t1 - 1e-6 and s[1] > t0 + 1e-6:
            if s[0] < t0 - 1e-6 or s[1] > t1 + 1e-6:
                raise Refused(f"This would cut through {o.id}.")
            if o.locked:
                raise Refused(f"{o.id} in this piece is locked.")
            del m.elements[o.id]
    left, right = t0 - lo >= SHORTEST, hi - t1 >= SHORTEST
    if not left and not right:
        raise Refused("This takes out the whole wall. Delete it instead.")
    second = None
    if right:
        part = _with_ends(wall, d * t1 + middle, wall.b)
        if left:
            second = replace(part, id=m.fresh("wall"), state="added")
            m.elements[second.id] = second
        else:
            _put(m, wall, a=part.a, b=part.b, shape=part.shape)
    if left:
        part = _with_ends(wall, wall.a, d * t0 + middle)
        _put(m, wall, a=part.a, b=part.b, shape=part.shape)
    if second is not None:
        for o in m.inside(wall.id):
            if _span(wall, o)[0] > t1 - 1e-6:
                _put(m, o, host=second.id)
        a, b = d * t0 + middle, d * t1 + middle
        e = Element(m.fresh("way"), "way", bar(a, b, wall.thick), _pt(a), _pt(b), wall.thick,
                    state="added")
        m.elements[e.id] = e


# --------------------------------------------------------------------------- #
# Afterwards
# --------------------------------------------------------------------------- #


def _ways(m: Model, before: Model, touched: set[str]) -> None:
    """Open passages near the change: cut where a wall now stands, gone where none is left."""
    zone = [x.elements[i].shape for x in (before, m) for i in touched if i in x.elements]
    if not zone:
        return
    zone = shapely.union_all(zone).buffer(0.03)
    was, solid = ([e for e in x.elements.values() if e.kind != "way"] for x in (before, m))
    old, tree = (STRtree([e.shape for e in s]) if s else None for s in (was, solid))
    for e in m.of("way"):
        if tree is None or not e.shape.intersects(zone):
            continue
        if e.long > OPEN and old is not None and safe.union_all(
                [was[i].shape for i in old.query(e.shape)], GRID).intersection(
                    e.shape).area > 0.02 * e.thick:
            continue  # a line of sight across walls: it closed no room and its parts must not
        near = safe.union_all([solid[i].shape for i in tree.query(e.shape.buffer(0.03))], GRID)
        d, n = e.way, _normal(e)
        middle = n * float(n @ e.a)
        free = safe.difference(e.shape, near, GRID)
        parts = [p for p in cad._polygons(free, 1e-4)]
        spans = []
        for p in parts:
            t = shapely.get_coordinates(p) @ d
            piece = bar(d * t.min() + middle, d * t.max() + middle, e.thick)
            if np.ptp(t) >= SHORTEST and p.area > 0.5 * piece.area:
                spans.append((float(t.min()), float(t.max())))
        # Both ends must still stand at something.
        spans = [s for s in spans if all(
            near.distance(Point(d * t + middle)) < 0.03 for t in s)]
        whole = (float(d @ e.a), float(d @ e.b))
        if len(spans) == 1 and max(abs(np.subtract(spans[0], whole))) < 0.002:
            continue
        if e.locked:
            raise Refused(f"{e.id} is locked. Unlock it first.")
        del m.elements[e.id]
        for t0, t1 in spans:
            a, b = d * t0 + middle, d * t1 + middle
            m.count += 1
            fresh = replace(e, id=f"P{m.count}", a=_pt(a), b=_pt(b), shape=bar(a, b, e.thick),
                            state="changed")
            m.elements[fresh.id] = fresh
    # A new wall that stops short of another one leaves a passage, as when a plan is read.
    whole = None
    for i in touched - set(before.elements):
        e = m.elements.get(i)
        if e is None or e.kind != "wall" or e.long < STUB * e.thick:
            continue
        free = [Point(p) for p in (e.a, e.b) if not any(
            w.id != e.id and w.shape.distance(Point(p)) <= REACH for w in solid)]
        if not free:
            continue
        if whole is None:
            whole = m.filled()
        for gap in cad._find_gaps(_runs(e, []), whole):
            strip = gap.run.strip(gap.start, gap.end)
            if not any(strip.distance(p) < 0.03 for p in free):
                continue
            if any(w.shape.intersection(strip).area > 0.5 * strip.area for w in m.of("way")):
                continue
            made = way(m, gap)
            m.elements[made.id] = replace(made, state="added")


def _spot(e: Element) -> tuple[float, float]:
    return (e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2


def _mm(value: float) -> str:
    return f"{value * 1000:.0f} mm"


def _loose(m: Model, w: Element, name: str, walls: list[Element], tree) -> bool:
    p = Point(getattr(w, name))
    if w.long < STUB * w.thick:
        return False  # the corner that is left of a wall, inside the others
    return not any(walls[i].id != w.id for i in tree.query(p, predicate="dwithin",
                                                           distance=REACH))


def check(before: Model, after: Model, touched: set[str]) -> list[Problem]:
    """What the change broke. What was already so before is not reported."""
    out = []
    moved = {i for i in touched if i not in before.elements or i in after.elements
             and before.elements[i].shape is not after.elements[i].shape}
    solid = after.of("wall", "block")
    tree = STRtree([e.shape for e in solid]) if solid else None
    was = before.of("wall", "block")
    old_tree = STRtree([e.shape for e in was]) if was else None
    hosts = {e.id if e.kind == "wall" else e.host for i in touched
             if (e := after.elements.get(i)) is not None}
    openings = after.of("door", "window")
    inside: dict[str, list[Element]] = {}
    for o in openings:
        inside.setdefault(o.host, []).append(o)
    # Openings must lie inside their wall, clear of each other and of walls that cross it.
    for wall in (after.elements[h] for h in sorted(hosts) if h in after.elements):
        if wall.kind != "wall":
            continue
        row = sorted(((*_span(wall, o), o) for o in inside.get(wall.id, [])),
                     key=lambda x: (x[0], x[1], x[2].id))
        lo, hi = float(wall.way @ wall.a), float(wall.way @ wall.b)
        for n, (t0, t1, o) in enumerate(row):
            if t0 < lo - 0.002 or t1 > hi + 0.002:
                if max(lo - t0, t1 - hi) > _was_out(before, wall.id, o.id) + 0.002:
                    out.append(Problem("stop", f"The {o.kind} {o.id} would reach past the end of "
                                       f"its wall by {_mm(max(lo - t0, t1 - hi))}.", _spot(o),
                                       [o.id, wall.id]))
            for _, end, p in row[:n]:
                if min(end, t1) - t0 > max(0.0, _met(before, p.id, o.id)) + 0.002:
                    out.append(Problem("stop", f"{p.id} and {o.id} would overlap by "
                                       f"{_mm(min(end, t1) - t0)}.", _spot(o), [p.id, o.id]))
    zone = shapely.union_all([after.elements[i].shape for i in touched if i in after.elements])
    for o in openings:
        host = after.elements.get(o.host)
        if not ({o.id, o.host} & touched) and not o.shape.intersects(zone):
            continue
        near = [solid[i] for i in tree.query(o.shape, predicate="intersects")] if solid else []
        for e in near:
            if e.id == o.host or not ({e.id, o.id, o.host} & touched):
                continue
            if host is not None and e.kind == "wall" and abs(e.way @ _normal(host)) < SLANT \
                    and e.id not in moved and o.id not in moved:
                continue
            inner = o.shape.intersection(e.shape)
            covered = inner.area / max(o.shape.area, 1e-9)
            x, y = before.elements.get(o.id), before.elements.get(e.id)
            old = x.shape.intersection(y.shape).area / max(x.shape.area, 1e-9) if x and y else 0
            if covered > 0.03 and covered > old + 0.02:
                out.append(Problem("stop", f"{e.id} would stand in the {o.kind} {o.id}.",
                                   _spot(o), [o.id, e.id]))
    for i in sorted(touched):
        e, old = after.elements.get(i), before.elements.get(i)
        if e is None or e.kind != "wall":
            continue
        for k in tree.query(e.shape, predicate="intersects"):
            w = solid[k]
            if w.id == e.id or w.kind != "wall" or abs(w.way @ _normal(e)) > SLANT \
                    or (w.id in touched and w.id < e.id):
                continue
            shared = e.shape.intersection(w.shape)
            both = shared.area
            if both > 0.003:  # two walls may meet inside a third one that crosses both
                n = _normal(e)
                for c in tree.query(shared, predicate="intersects"):
                    if solid[c].kind == "wall" and abs(solid[c].way @ n) > 0.98:
                        shared = shared.difference(solid[c].shape)
                both = shared.area
            if both <= 0.003:
                continue
            # What lay on each other before, also under the name of a wall that was joined.
            y, already = before.elements.get(w.id), 0.0
            if y is not None and old_tree is not None:
                already = old.shape.intersection(y.shape).area if old else 0.0
                already += sum(was[c].shape.intersection(y.shape).intersection(shared).area
                               for c in old_tree.query(shared, predicate="intersects")
                               if was[c].id not in after.elements and was[c].kind == "wall"
                               and abs(was[c].way @ _normal(e)) <= SLANT)
            if both > already + max(0.003, 0.05 * min(e.shape.area, w.shape.area)):
                out.append(Problem("stop", f"{e.id} would run into {w.id}.", _spot(w),
                                   [e.id, w.id]))
        for name in "ab":
            if _loose(after, e, name, solid, tree):
                if old is None or not _loose(before, old, name, was, old_tree):
                    out.append(Problem("warn", f"One end of {e.id} stands free.",
                                       getattr(e, name), [e.id]))
    # Walls that stood on a wall that is gone.
    lost = [before.elements[i] for i in touched if i in before.elements
            and i not in after.elements and before.elements[i].kind == "wall"]
    if lost and solid:
        gone = shapely.union_all([e.shape for e in lost]).buffer(REACH)
        for w in after.of("wall"):
            if w.id in touched:
                continue
            for name in "ab":
                p = Point(getattr(w, name))
                if gone.intersects(p) and _loose(after, w, name, solid, tree):
                    out.append(Problem("warn", f"{w.id} loses the wall it stands on.",
                                       getattr(w, name), [w.id]))
    for e in before.of("door", "window"):
        now = after.elements.get(e.id)
        if now is not None and not e.host and abs(now.long - e.long) > 0.001:
            out.append(Problem("warn", f"The {e.kind} {e.id} fills the space between two walls: "
                               f"it changes from {_mm(e.long)} to {_mm(now.long)}.", _spot(now),
                               [e.id]))
    for part in before.of("block"):
        if part.shape.area < 0.03 or after.elements.get(part.id) != part:
            continue
        for i in touched:
            x, y = before.elements.get(i), after.elements.get(i)
            if x is not None and x.kind == "wall" and part.shape.distance(x.shape) < 0.005 and (
                    y is None or part.shape.distance(y.shape) > 0.02):
                out.append(Problem("warn", f"{part.id} stood at {i} and stays where it is. If it "
                                   "is a column, ask the structural engineer.", _spot(part),
                                   [part.id, i]))
                break
    return out


def _was_out(m: Model, wall: str, o: str) -> float:
    w, e = m.elements.get(wall), m.elements.get(o)
    if w is None or e is None or e.host != wall:
        return 0.0
    t = _span(w, e)
    return max(0.0, float(w.way @ w.a) - t[0], t[1] - float(w.way @ w.b))


def _met(m: Model, one: str, two: str) -> float:
    """How far two openings of a wall reached over each other before the change."""
    a, b = m.elements.get(one), m.elements.get(two)
    if a is None or b is None or a.host != b.host or a.host not in m.elements:
        return 0.0
    s, t = _span(m.elements[a.host], a), _span(m.elements[a.host], b)
    return min(s[1], t[1]) - max(s[0], t[0])


def rooms_of(m: Model) -> list[Polygon]:
    return marking._rooms(m.layout())[0]


def _shut(elements, grid=0.001) -> list[Polygon]:
    """Walls, openings and short passages, with cracks of up to 8 cm closed."""
    shapes = [e.shape for e in elements if e.kind != "way" or e.long <= OPEN]
    if not shapes:
        return []
    return cad._polygons(safe.union_apart(shapes, grid).buffer(0.04, join_style="mitre"), 0)


def _shut_after(old: list[Polygon], m: Model, near) -> list[Polygon]:
    """The same for a changed plan: only the place of the change is made again."""
    x0, y0, x1, y1 = near.bounds
    window = box(x0 - 0.3, y0 - 0.3, x1 + 0.3, y1 + 0.3)
    wide = window.buffer(0.3, join_style="mitre")
    here = _shut([e for e in m.elements.values() if e.shape.intersects(wide)])
    met = shapely.intersects(old, window) if old else []
    # The pieces overlap a little, or the seam would be a crack.
    lap = window.buffer(0.02, join_style="mitre")
    parts = [safe.difference(p, window, 0.001) for p, hit in zip(old, met) if hit]
    parts += [p.intersection(lap) for p in here]
    made = cad._polygons(safe.union_all(parts, 0.001), 0) if parts else []
    return [p for p, hit in zip(old, met) if not hit] + made


def _rooms_after(old: Model, m: Model, rooms: list[Polygon], zone) -> tuple[list, list, list]:
    """The rooms after a change, found again only where something changed."""
    near = zone.buffer(0.12)
    shapely.prepare(near)
    kept, before = [], []
    for room in rooms:
        (before if near.intersects(room) else kept).append(room)
    if old.shut is None:
        old.shut = _shut(old.elements.values())
    m.shut = _shut_after(old.shut, m, near)
    # A wall can close a room that reaches far away: every closed space at the change counts.
    spaces = [Polygon(ring) for p in m.shut for ring in p.interiors]
    spaces = [s for s in spaces if near.intersects(s)]
    x0, y0, x1, y1 = shapely.union_all([near, *before, *spaces]).bounds
    window = box(x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 0.8)
    part = replace(m, shut=None, elements={i: e for i, e in m.elements.items()
                                           if e.shape.intersects(window)})
    # A door whose wall lies outside still counts, so hosts come along.
    for e in list(part.elements.values()):
        if e.host and e.host not in part.elements and e.host in m.elements:
            part.elements[e.host] = m.elements[e.host]
    # A room at the change can fall into pieces, and one of them may lie further away.
    after = [r for r in marking._rooms(part.layout())[0] if near.intersects(r)
             or any(r.intersection(b).area > 0.5 * r.area for b in before)
             and not any(r.intersection(k).area > 0.5 * r.area for k in kept)]
    return kept + after, before, after


def apply(m: Model, changes: list[dict], rooms: list[Polygon] | None = None) -> Result:
    """All changes together on a copy. Raises Refused when one of them makes no sense."""
    if not isinstance(changes, list) or not 0 < len(changes) <= 200:
        raise Refused("There is nothing to change.")
    new = m.copy()
    for change in changes:
        if not isinstance(change, dict):
            raise Refused("This change is not known.")
        _do(new, change)
    if not any(e.kind != "way" for e in new.elements.values()):
        raise Refused("This would delete the whole plan.")
    if rooms is None:
        rooms = rooms_of(m)
    touched = {i for i in m.elements.keys() | new.elements.keys()
               if m.elements.get(i) is not new.elements.get(i)}
    _ways(new, m, touched)
    problems = check(m, new, touched)
    touched = {i for i in m.elements.keys() | new.elements.keys()
               if m.elements.get(i) is not new.elements.get(i)}
    shapes = [x.elements[i].shape for x in (m, new) for i in touched if i in x.elements
              and not (x.elements[i].kind == "way" and x.elements[i].long > OPEN)  # closes no room
              and not (i in m.elements and i in new.elements
                       and m.elements[i].shape is new.elements[i].shape
                       and m.elements[i].kind == new.elements[i].kind)]
    before: list[Polygon] = []
    after: list[Polygon] = []
    if shapes:
        rooms, before, after = _rooms_after(m, new, rooms, shapely.union_all(shapes))
        problems += _about_rooms(before, after)
    return Result(new, problems, sorted(i for i in touched if i in new.elements),
                  sorted(i for i in touched if i not in new.elements), rooms, before, after)


def pairs(before: list[Polygon], after: list[Polygon]) -> list[tuple[list[int], list[int]]]:
    """Which rooms became which: ([before], [after]) for every group that shares its floor."""
    tree = STRtree(after)
    links = [(i, int(k)) for i, r in enumerate(before)
             for k in sorted(tree.query(r, predicate="intersects"))
             if r.intersection(after[k]).area > 0.15 * min(r.area, after[k].area)]
    group = {("b", i): i for i in range(len(before))}
    group |= {("a", k): len(before) + k for k in range(len(after))}
    for i, k in links:
        x, y = group["b", i], group["a", k]
        for key, value in group.items():
            if value == y:
                group[key] = x
    out = []
    for g in dict.fromkeys(group.values()):
        out.append(([i for (s, i), v in group.items() if s == "b" and v == g],
                    [i for (s, i), v in group.items() if s == "a" and v == g]))
    return out


def _about_rooms(before: list[Polygon], after: list[Polygon]) -> list[Problem]:
    out = []
    for old, new in pairs(before, after):
        at = (after[new[0]] if new else before[old[0]]).representative_point()
        if old and not new:
            out.append(Problem("warn", f"A room of {before[old[0]].area:.1f} m² is no longer "
                               "closed.", (at.x, at.y)))
        elif len(old) > 1 and len(new) == 1:
            out.append(Problem("warn", f"{len(old)} rooms become one.", (at.x, at.y)))
        elif len(new) > 1 and len(old) == 1:
            out.append(Problem("info", f"One room becomes {len(new)}.", (at.x, at.y)))
        elif new and not old:
            out.append(Problem("info", f"A new room of {after[new[0]].area:.1f} m² is closed.",
                               (at.x, at.y)))
    return out


def difference(before: Model, after: Model) -> dict:
    """What to send and to keep for undo: only the elements that differ."""
    step = {"set": [e.to_dict() for i, e in after.elements.items() if before.elements.get(i) != e],
            "gone": [i for i in before.elements if i not in after.elements], "count": after.count}
    if any(i not in before.elements for i in after.elements):
        step["positions"] = [[n, i] for n, i in enumerate(after.elements)
                             if i not in before.elements]
    return step


def ordered(kept: dict, step: dict) -> dict:
    """Put restored entries back in their original drawing order."""
    if not (places := step.get("positions")):
        return kept
    slots = {n: i for n, i in places}
    ids = set(slots.values())
    if len(slots) != len(places) or len(ids) != len(places) or not ids <= kept.keys() or any(
            type(n) is not int or not 0 <= n < len(kept) for n in slots):
        raise ValueError("bad positions")
    rest = iter(i for i in kept if i not in ids)
    order = (slots[n] if n in slots else next(rest) for n in range(len(kept)))
    return {i: kept[i] for i in order}


def patch(data: dict, step: dict) -> dict:
    """A plan as sent to the page, with such a difference put in."""
    kept = {e["id"]: e for e in data["elements"] if e["id"] not in step["gone"]}
    kept.update({e["id"]: e for e in step["set"]})
    return {**data, "elements": list(ordered(kept, step).values()), "count": step["count"]}


def same(one: Model, two: Model) -> bool:
    return one.elements == two.elements and Counter(one.elements) == Counter(two.elements)
