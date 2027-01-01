"""How sure every wall, door and window is, and where a person should look.

Each element is held against the lines of the drawing: a wall whose faces nobody drew, a door
without a symbol, a wall end that stops just short of the next one. The reason is always said, and
nothing is changed on its own.
"""

from dataclasses import replace

import numpy as np
import shapely
from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

from .. import marking
from ..model import DIMS, DOOR, TEXT, WINDOW, Item
from .change import Problem, _normal, _spot
from .elements import Model, bar

NEAR = 0.012  # metres; a drawn line this near to a face is the line of that face
SURE = 0.75


def _drawn(m: Model, items: list[Item]) -> tuple[np.ndarray, dict]:
    """All drawn pieces of line in metres, and the shapes of the symbols."""
    ends, symbols = [], {DOOR: [], WINDOW: []}
    for item in items:
        if item.kind == "text" or item.outline:
            continue
        p = (np.array(item.outline_points(), float) - m.origin) / m.per
        if item.closed and item.kind == "poly":
            p = np.vstack([p, p[:1]])
        if len(p) < 2:
            continue
        if item.layer in (DOOR, WINDOW):
            symbols[item.layer].append(LineString(p))
        if item.layer != DIMS and item.kind == "poly":
            ends.append(np.stack([p[:-1], p[1:]], 1))
    ends = np.concatenate(ends) if ends else np.empty((0, 2, 2))
    long = np.hypot(*(ends[:, 1] - ends[:, 0]).T) if len(ends) else np.empty(0)
    return ends[long > 0.01], symbols


def _share(a, b, gaps: list, tree, ends) -> tuple[float, float]:
    """How much of a face is drawn, and how long it is without the parts other walls cover."""
    run = float(np.hypot(*(b - a)))
    if run < 0.05:
        return 0.0, 0.0
    d = (b - a) / run
    n = np.array([-d[1], d[0]])

    def total(spans) -> list:
        out = []
        for lo, hi in sorted(spans):
            if out and lo <= out[-1][1]:
                out[-1][1] = max(out[-1][1], hi)
            else:
                out.append([lo, hi])
        return out

    free = [[0.0, run]]
    for lo, hi in total(gaps):
        free = [[x, y] for s, t in free for x, y in ((s, min(t, lo)), (max(s, hi), t)) if y > x]
    whole = sum(t - s for s, t in free)
    if whole < 0.1:
        return 0.0, 0.0
    hits = tree.query(LineString([a, b]), predicate="dwithin", distance=NEAR)
    p = ends[hits]
    off = (p - a) @ n
    t = (p - a) @ d
    slant = np.abs(off[:, 0] - off[:, 1]) <= 0.02 * np.abs(t[:, 0] - t[:, 1]) + 0.002
    spans = [(float(min(x)) - 0.01, float(max(x)) + 0.01)
             for x, o, s in zip(t, off, slant) if s and np.abs(o).max() < 2.5 * NEAR]
    got = 0.0
    for lo, hi in total(spans):
        got += sum(max(0.0, min(hi, y) - max(lo, x)) for x, y in free)
    return got, whole


def weigh(m: Model, items: list[Item]) -> None:
    """Sets ``sure`` and ``why`` of every element that was read from the drawing."""
    ends, symbols = _drawn(m, items)
    if not len(ends):
        return
    tree = STRtree(shapely.linestrings(ends))
    marks = {"door": STRtree(symbols[DOOR]), "window": STRtree(symbols[WINDOW])}
    every = [e for e in m.elements.values() if e.kind != "way"]
    shapes = STRtree([e.shape for e in every])
    for e in every:
        if e.state != "read" or e.kind == "block":
            continue
        if e.kind in ("door", "window"):
            if len(marks[e.kind].query(e.shape, "dwithin", distance=0.06)):
                continue
            m.elements[e.id] = replace(e, sure=0.6, why=f"No {e.kind} symbol is drawn here. This "
                                       f"{e.kind} was taken from the gap in the wall.")
            continue
        d, n = e.way, _normal(e)
        a = np.array(e.a)
        drawn = whole = 0.0
        near = [every[i] for i in shapes.query(e.shape, "intersects") if every[i].id != e.id]
        for s in (-0.5, 0.5):
            p, q = a + n * s * e.thick, np.array(e.b) + n * s * e.thick
            face = LineString([p, q])
            gaps = []
            for other in near:
                part = face.intersection(other.shape.buffer(0.015, join_style="mitre"))
                if not part.is_empty:
                    t = (shapely.get_coordinates(part) - p) @ d
                    gaps.append((float(t.min()), float(t.max())))
            got, full = _share(p, q, gaps, tree, ends)
            drawn, whole = drawn + got, whole + full
        if whole < 0.3:
            continue
        sure = min(1.0, drawn / whole)
        if sure < SURE:
            m.elements[e.id] = replace(e, sure=round(sure, 2), why=f"Only {sure * 100:.0f}% of "
                                       "the faces of this wall are drawn as lines. Check that "
                                       "it is a wall.")


def short_walls(m: Model) -> list[tuple[Problem, float, str, tuple[float, float]]]:
    """Wall ends that stop a little short of the next wall: how far, which end and where to."""
    shapes = [e.shape for e in m.elements.values() if e.kind != "way"]
    ids = [e.id for e in m.elements.values() if e.kind != "way"]
    tree, out, seen = STRtree(shapes), [], set()
    for w in m.of("wall"):
        if w.long < 0.4 or w.locked or w.state == "confirmed":
            continue
        for name, sign in (("a", -1), ("b", 1)):
            p = np.array(getattr(w, name))
            if len(tree.query(Point(p).buffer(0.02), "intersects")) > 1:
                continue
            ahead = bar(p, p + w.way * sign * 0.35, max(w.thick * 0.6, 0.03))
            hit = [i for i in tree.query(ahead, "intersects") if ids[i] != w.id]
            if not hit:
                continue
            i = min(hit, key=lambda k: shapes[k].distance(w.shape))
            gap = shapes[i].distance(w.shape)
            pair = frozenset((w.id, ids[i]))
            if gap < 0.003 or pair in seen:
                continue
            seen.add(pair)
            to = p + w.way * sign * gap
            out.append((Problem("warn", f"This wall stops {gap * 1000:.0f} mm short of the next "
                                "one.", (float(p[0]), float(p[1])), [w.id, ids[i]]),
                        gap, name, (float(to[0]), float(to[1]))))
    return out


def _closed_in(m: Model, rooms: list, titles: list) -> list[Problem]:
    """Rooms without a way in, and names of rooms that stand in no closed room."""
    out = []
    ways = [e.shape for e in m.of("door", "way")]
    tree = STRtree(ways) if ways else None
    for room in rooms:
        if room.area < 1.2 or tree is not None and len(
                tree.query(room, "dwithin", distance=0.05)):
            continue
        at = room.representative_point()
        out.append(Problem("warn", "No door leads into this room. One may be missing.",
                           (at.x, at.y)))
    if rooms and titles:
        inside = STRtree(rooms)
        hull = shapely.union_all([e.shape for e in m.elements.values()]).envelope
        for text, at in titles:
            if hull.contains(at) and not len(inside.query(at, "within")):
                out.append(Problem("info", f'"{text[:40]}" stands in no closed room. A wall may '
                                   "be missing.", (at.x, at.y)))
    return out


def doubts(m: Model, rooms: list, items: list[Item]) -> list[Problem]:
    """Places to look at, the least certain first."""
    out = []
    for e in m.elements.values():
        if e.locked or e.state in ("confirmed", "added", "changed") or e.kind == "way":
            continue
        if e.sure < SURE:
            out.append((e.sure, Problem("warn", e.why, _spot(e), [e.id])))
    titles = [(i.text.strip(), Point(m.to_plan(i.text_center()))) for i in items
              if i.kind == "text" and i.layer == TEXT and marking.is_room(i.text)]
    out += [(0.7, p) for p, *_ in short_walls(m)]
    out += [(0.75, p) for p in _closed_in(m, rooms, titles)]
    return [p for _, p in sorted(out, key=lambda x: x[0])]
