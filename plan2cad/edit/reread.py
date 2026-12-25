"""Walls taken from the lines again, after lines of walls were changed one by one.

Only what lies at the change is exchanged. Everything else keeps its name and all that was decided
about it, even where the reader would now see it in another way.
"""

from dataclasses import replace

import shapely
from shapely.affinity import translate

from .. import convert
from ..model import WALL, DrawingError, Item, Items
from . import elements
from .doubt import weigh
from .elements import Element, Model

SAME = 0.999  # share of the area that two elements have in common
NEAR = 0.4  # metres around a changed line


def _alike(a: Element, b: Element) -> float:
    if a.kind != b.kind:
        return 0.0
    both = a.shape.intersection(b.shape).area
    return both / max(a.shape.area + b.shape.area - both, 1e-9)


def _moved(e: Element, dx: float, dy: float) -> Element:
    return replace(e, shape=translate(e.shape, dx, dy), a=(e.a[0] + dx, e.a[1] + dy),
                   b=(e.b[0] + dx, e.b[1] + dy))


def reread(m: Model, items: list[Item], touched: list[Item]) -> Model:
    """The model after the lines ``touched`` came or went. ``items``: all lines as they are now."""
    segments = [s for i in touched if i.layer == WALL for s in i.segments()]
    if not segments:
        return m
    lines = Items([replace(i, made=False) if i.made else i for i in items])
    try:
        plan, origin, _ = convert.layout(lines, 1000 / m.per, m.box)
    except DrawingError as exc:
        raise DrawingError("With this change no walls can be read any more.") from exc
    new = elements.take_apart(plan, origin, m.per, m.box)
    weigh(new, lines)
    dx, dy = ((a - b) / m.per for a, b in zip(origin, m.origin))
    fresh = [_moved(e, dx, dy) for e in new.elements.values()]
    old = list(m.elements.values())
    tree = shapely.STRtree([e.shape for e in old])
    beside = [[old[k] for k in tree.query(e.shape, "intersects")] for e in fresh]
    likeness = [sorted(((_alike(e, o), o.id) for o in near), reverse=True)
                for e, near in zip(fresh, beside)]
    same = {n: ranks[0][1] for n, ranks in enumerate(likeness) if ranks and ranks[0][0] > SAME}
    kept = set(same.values())
    # From the changed lines on to all that is different and touches.
    zone = shapely.union_all([shapely.linestrings([m.to_plan(p) for p in s])
                              for s in segments]).buffer(NEAR)
    odd_new = {n for n in range(len(fresh)) if n not in same}
    odd_old = {e.id for e in old if e.id not in kept}
    use: set[int] = set()
    drop: set[str] = set()
    while True:
        more = {n for n in odd_new - use if fresh[n].shape.intersects(zone)}
        less = {i for i in odd_old - drop if m.elements[i].shape.intersects(zone)}
        if not more and not less:
            break
        use |= more
        drop |= less
        zone = shapely.union_all([zone, *(fresh[n].shape for n in more),
                                  *(m.elements[i].shape for i in less)])
    if not use and not drop:
        return m
    out = m.copy()
    for i in drop:
        del out.elements[i]
    names = {fresh[n].id: i for n, i in same.items()}
    free = set(drop)
    for n in sorted(use, key=lambda n: -max((s for s, _ in likeness[n]), default=0)):
        e = fresh[n]
        was = next((i for s, i in likeness[n] if s > 0.3 and i in free), None)
        free.discard(was)
        names[e.id] = was or out.fresh(e.kind)
    for n in use:
        e = fresh[n]
        was = m.elements.get(names[e.id])
        out.elements[names[e.id]] = replace(
            e, id=names[e.id], state="changed", locked=bool(was and was.locked),
            host=names.get(e.host, ""))
    # An opening that stayed may stand in a wall that has another name now.
    walls = [e for e in out.elements.values() if e.kind == "wall"]
    for e in [e for e in out.elements.values() if e.host and e.host not in out.elements]:
        near = [w for w in walls if w.shape.buffer(0.02).intersects(e.shape)]
        best = max(near, key=lambda w: abs(w.way @ e.way), default=None)
        out.elements[e.id] = replace(e, host=best.id if best else "")
    out.shut = None
    return out
