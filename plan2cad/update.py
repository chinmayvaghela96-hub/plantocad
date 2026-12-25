"""One drawing changed: every other CAD drawing made on it gets the same change.

The old and the new base drawing are compared object by object. In each other drawing the objects
of the old base are found again, wherever they lie and on whatever layer, and exchanged. What the
other drawing holds of its own stays; small things that sit on a moved wall go with it.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field

import ezdxf
import numpy as np
import shapely
from ezdxf import bbox
from ezdxf.addons import importer
from ezdxf.math import Matrix44
from shapely.geometry import LineString, MultiLineString, Point, box

from . import compare, dwg, dxf_reader
from .model import DrawingError, Item

CLOUD = "REV-CLOUD"
_SIZES = ("LINE", "LWPOLYLINE")


@dataclass
class Thing:
    """One object of a drawing, with what is needed to know it again."""

    entity: object
    layer: str
    mark: tuple  # kind of object and its words
    shape: np.ndarray  # box, middle and length
    lines: np.ndarray  # its straight pieces, n x 4

    @property
    def middle(self) -> np.ndarray:
        return (self.shape[:2] + self.shape[2:4]) / 2

    @property
    def reach(self) -> float:
        return float(np.hypot(*(self.shape[2:4] - self.shape[:2])))


@dataclass
class Base:
    """What changed between the two versions of the base drawing."""

    old: list[Thing]
    items: list[Item]
    gone: set[int]  # numbers in ``old``
    fresh: list[Thing]
    size: float
    move: tuple[float, float, float]  # old to new
    doc: object
    made: compare.Compared
    shifts: list = field(default_factory=list)  # (line that is gone, way it went or None)
    stay: list = field(default_factory=list)  # lines at their old place, in units of the new
    lone: list = field(default_factory=list)  # lines where there was nothing before


@dataclass
class Updated:
    name: str
    content: bytes | None = None  # the new file, if anything was exchanged
    made: compare.Compared | None = None
    before: bytes | None = None
    removed: int = 0
    added: int = 0
    moved: list[str] = field(default_factory=list)
    ask: list[tuple[str, tuple]] = field(default_factory=list)  # what, where
    note: str = ""
    fits: int = 0  # how often the base is on this drawing


def open_file(content: bytes, name: str):
    ending = name.rpartition(".")[2].lower()
    if ending not in ("dwg", "dxf"):
        raise DrawingError(f"{name}: only a DWG or DXF can be changed. A PDF holds no CAD objects. "
                           "Paper or PDF to CAD turns it into one.")
    return dxf_reader.load(dwg.to_dxf(content) if ending == "dwg" else content)


def _opened(doc, often: bool = False) -> None:
    """Some offices keep a whole plan in one block. It is opened, or one moved wall would look
    like another building. With ``often`` only blocks that are used more than once, as a change
    in one flat must not come up in its twin."""
    for _ in range(4):
        times = Counter(e.dxf.name for e in doc.entitydb.values() if e.dxftype() == "INSERT")
        big = [e for e in doc.modelspace().query("INSERT")
               if e.mcount == 1 and e.block() is not None and not e.block().block.is_xref
               and _count(doc, e.dxf.name) >= 40 and (not often or times[e.dxf.name] > 1)]
        if not big or len(big) > 60:
            return
        for e in big:
            try:
                e.explode()
            except (ezdxf.DXFError, ArithmeticError, ValueError):
                continue


def _count(doc, name: str, depth: int = 0) -> int:
    block = doc.blocks.get(name)
    if block is None or depth > 4:
        return 0
    return sum(_count(doc, e.dxf.name, depth + 1) if e.dxftype() == "INSERT" else 1 for e in block)


def things(doc, space=None) -> tuple[list[Thing], list[Item]]:
    space = doc.modelspace() if space is None else space
    items = dxf_reader.read_doc(doc, compare.MOST_LINES, space)["items"]
    by = defaultdict(list)
    for i in items:
        by[i.handle].append(i)
    out = []
    for e in space:
        own = by.get(e.dxf.handle, [])
        kind = e.dxftype()
        if own:
            points = np.array([p for i in own for p in (
                [i.text_center()] if i.kind == "text" else i.outline_points())], float)
            words = " ".join(" ".join(i.text.split()) for i in own if i.kind == "text")
            lines = compare._segments(own)
        else:
            try:
                extent = bbox.extents([e])
            except Exception:  # objects of other programs
                continue
            if not extent.has_data:
                continue
            a, b = extent.extmin, extent.extmax
            points, words = np.array([(a.x, a.y), (b.x, b.y)], float), ""
            lines = np.zeros((0, 4))
        length = float(np.hypot(*(lines[:, 2:] - lines[:, :2]).T).sum()) if len(lines) else 0.0
        shape = np.array([*points.min(0), *points.max(0), *points.mean(0), length])
        family = "line" if kind in ("LINE", "LWPOLYLINE", "POLYLINE") else \
            "text" if kind in ("TEXT", "MTEXT") else kind
        out.append(Thing(e, e.dxf.get("layer", "0"), (family, words), shape, lines))
    return out, items


def _twins(a: list[Thing], b: list[Thing], move, tol: float) -> dict[int, int]:
    """Which object of ``b`` is which of ``a``, after ``a`` was moved."""
    if not a or not b:
        return {}
    k, dx, dy = move
    one = np.array([t.shape for t in a]) * k
    one[:, [0, 2, 4]] += dx
    one[:, [1, 3, 5]] += dy
    two = np.array([t.shape for t in b])
    tree = shapely.STRtree(shapely.points(two[:, 4:6]))
    n, m = tree.query(shapely.points(one[:, 4:6]), predicate="dwithin", distance=tol)
    far = np.abs(one[n] - two[m])
    good = (far[:, :6].max(1) < tol) & (far[:, 6] < 4 * tol + 1e-3 * two[m][:, 6])
    out, used = {}, set()
    for i, j in zip(n[good].tolist(), m[good].tolist()):
        if i not in out and j not in used and a[i].mark == b[j].mark:
            out[i] = j
            used.add(j)
    return out


def changed(old_doc, new_doc) -> Base:
    _opened(old_doc)
    _opened(new_doc)
    old, old_items = things(old_doc)
    new, new_items = things(new_doc)
    made = compare.run(old_items, new_items)
    same = _twins(old, new, made.moved, 0.03 * made.size)
    kept = set(same.values())
    base = Base(old, old_items, {n for n in range(len(old)) if n not in same},
                [t for n, t in enumerate(new) if n not in kept], made.size, made.moved,
                new_doc, made)
    if not base.gone and not base.fresh:
        raise DrawingError("Nothing changed between the two versions.")
    k, dx, dy = base.move
    # A wall that only grew is another object, but most of it stands where it stood.
    before = np.concatenate([t.lines for t in old]) * k + [dx, dy, dx, dy]
    after = np.concatenate([t.lines for t in new])
    near = 0.04 * base.size
    none = np.zeros((0, 4))
    gone = np.concatenate([none, *(old[n].lines for n in base.gone)]) * k + [dx, dy, dx, dy]
    lost, still = compare._missing(gone, after, near) if len(gone) else ([], [])
    fresh = np.concatenate([none, *(t.lines for t in base.fresh)])
    base.lone = compare._missing(fresh, before, near)[0] if len(fresh) else []
    base.stay = [(t.lines * k + [dx, dy, dx, dy]).reshape(-1, 2, 2) for n, t in enumerate(old)
                 if n not in base.gone and len(t.lines)] + [s.reshape(1, 2, 2) for s in still]
    base.shifts = _shifts(base, np.array(lost).reshape(-1, 4), np.array(base.lone).reshape(-1, 4))
    return base


def _shifts(base: Base, a, b) -> list:
    """Every line that is gone, with the way it moved if the same line is there again."""
    k, dx, dy = base.move
    size = base.size
    gone = [t for n, t in enumerate(base.old) if n in base.gone]
    if not len(a):
        return []
    votes, offers, exact = Counter(), defaultdict(list), defaultdict(list)
    # The same object at another place.
    for t in gone:
        for f in base.fresh:
            if t.mark == f.mark and abs(t.shape[6] * k - f.shape[6]) < 0.05 * size and np.abs(
                    (t.shape[2:4] - t.shape[:2]) * k - (f.shape[2:4] - f.shape[:2])
                    ).max() < 0.05 * size:
                v = f.middle - (t.middle * k + [dx, dy])
                if np.hypot(*v) < 40 * size:
                    key = tuple(np.round(v / (0.05 * size)).astype(int))
                    votes[key] += t.shape[6] * k
                    exact[key].append(v)
    # Lines beside themselves: a wall that moved, its neighbours only grew or shrank.
    if len(b) and len(a) * len(b) < 4e6:
        d, e = a[:, 2:] - a[:, :2], b[:, 2:] - b[:, :2]
        la, lb = np.hypot(*d.T), np.hypot(*e.T)
        d, e = d / np.maximum(la, 1e-9)[:, None], e / np.maximum(lb, 1e-9)[:, None]
        n, m = np.nonzero((np.abs(d[:, :1] * e[:, 1] - d[:, 1:] * e[:, 0]) < 0.003)
                          & (la[:, None] > size) & (lb > size))
        mid = (b[m, :2] + b[m, 2:]) / 2 - a[n, :2]
        side = np.stack([-d[n, 1], d[n, 0]], 1)
        off = (mid * side).sum(1)
        along = (mid * d[n]).sum(1)
        over = np.minimum(la[n], along + lb[m] / 2) - np.maximum(0, along - lb[m] / 2)
        ok = (np.abs(off) > 0.02 * size) & (np.abs(off) < 25 * size) & (
            over > 0.5 * np.minimum(la[n], lb[m]))
        for i, v, w in zip(n[ok].tolist(), (side[ok] * off[ok, None]), over[ok].tolist()):
            key = tuple(np.round(v / (0.05 * size)).astype(int))
            votes[key] += w
            exact[key].append(v)
            offers[i].append(key)
    out = []
    for n, line in enumerate(a):
        best = max(offers.get(n, []), key=lambda key: votes[key], default=None)
        if best is None and votes:  # part of an object that moved as a whole
            key, weight = votes.most_common(1)[0]
            v = np.median(exact[key], axis=0)
            if len(b) and np.abs(b - (line + [*v, *v])).max(1).min() < 0.1 * size:
                best = key
        out.append((line, None if best is None else np.median(exact[best], axis=0)))
    return out


@dataclass
class Spot:
    """Where a part of the base lies: in the drawing itself or in one of its blocks."""

    space: object
    there: list[Thing]
    move: tuple[float, float, float]  # old base to here
    twins: dict[int, int]  # numbers in the old base and here
    out: Matrix44  # from here to the drawing


def _spaces(doc) -> list[tuple]:
    """The drawing and its large blocks, each with its way to the drawing."""
    ways, more = {}, [(e, Matrix44()) for e in doc.modelspace().query("INSERT")]
    times = Counter(e.dxf.name for e in doc.entitydb.values() if e.dxftype() == "INSERT")
    while more:  # also blocks in blocks
        e, outer = more.pop()
        block = e.block()
        if block is None or block.block.is_xref or times[e.dxf.name] > 1:
            continue
        ways[e.dxf.name] = way = e.matrix44() @ outer
        more += [(inner, way) for inner in block.query("INSERT")]
    blocks = sorted((b for b in map(doc.blocks.get, ways) if len(b) >= 4), key=len, reverse=True)
    return [(doc.modelspace(), Matrix44()), *((b, ways[b.name]) for b in blocks[:8])]


def _find(base: Base, doc, used: set[str]) -> list[Spot]:
    """The base in a drawing, but for the objects in ``used``: they are another copy of it."""
    one, found = compare._segments(base.items), []
    for space, way in _spaces(doc):
        try:
            there, items = things(doc, space)
        except DrawingError:
            continue
        there = [t for t in there if t.entity.dxf.handle not in used]
        items = [i for i in items if i.handle not in used]
        two = compare._segments(items)
        if not len(one) or not len(two):
            continue
        move = compare._fit(base.items, items, one, two, base.size)
        found.append(Spot(space, there, move, _twins(
            base.old, there, move, 0.03 * base.size * move[0]), way))
    found.sort(key=lambda f: -len(f.twins))
    taken, spots = set(), []
    for f in found:
        if spots:  # the parts of one plan lie right to each other
            first = spots[0]
            k, dx, dy = first.move
            back = f.out.copy()
            try:
                back.inverse()
            except ZeroDivisionError:  # flattened to no height
                continue
            way = Matrix44.scale(k, k, k) @ Matrix44.translate(dx, dy, 0) @ first.out @ back
            o, x, y = (way.transform(p) for p in ((0, 0, 0), (1, 0, 0), (0, 1, 0)))
            s = x.x - o.x
            if s > 0 and abs(x.y - o.y) + abs(y.x - o.x) + abs(y.y - o.y - s) < 1e-6 * s:
                f.move = (s, o.x, o.y)
                f.twins = _twins(base.old, f.there, f.move, 0.03 * base.size * s)
        f.twins = {n: m for n, m in f.twins.items() if n not in taken}
        if len(f.twins) >= (4 if spots else 1):
            taken |= set(f.twins)
            spots.append(f)
    return spots


def update(base: Base, content: bytes, name: str) -> Updated:
    doc = open_file(content, name)
    out = Updated(name)
    _opened(doc, often=True)
    links = [b.name for b in doc.blocks if b.block is not None and b.block.is_xref]
    count = Counter(t.layer for t in base.old)
    before, used, most = dxf_reader.dump(doc), set(), 0
    for _ in range(6):  # lights, power and water are often three plans in one file
        spots = _find(base, doc, used)
        found = Counter(base.old[n].layer for f in spots for n in f.twins)
        if sum(found.values()) < max(min(8, 0.8 * len(base.old)), 0.5 * most) or not any(
                found[la] >= 0.6 * n for la, n in count.items() if n >= min(4, max(
                    count.values()))):
            break
        out.fits, most = out.fits + 1, max(most, sum(found.values()))
        used |= {f.there[m].entity.dxf.handle for f in spots for m in f.twins.values()}
        used |= _exchange(base, doc, spots, count, found, out)
    if not out.fits:
        out.note = (f"The base is only linked here ({', '.join(links[:2])}). Put the new file in "
                    "its place and this drawing follows by itself." if links else
                    "This drawing does not show the base plan, so nothing was changed in it.")
        return out
    if not (out.removed or out.added or out.moved):
        out.note = "The parts that changed are not on this drawing."
        return out
    after = dxf_reader.dump(doc)
    out.made = compare.run(*(dxf_reader.read_dxf(c, compare.MOST_LINES)["items"]
                             for c in (before, after)))
    out.before = before
    out.content = _clouded(doc, out.made)
    if name.lower().endswith(".dwg"):
        out.content = dwg.from_dxf(out.content)
    return out


def _exchange(base, doc, spots: list[Spot], count, found, out) -> set[str]:
    """Old for new. The handles of what came in are returned."""
    at = {n: f for f in spots for n in f.twins}
    layers, homes = defaultdict(Counter), defaultdict(Counter)
    for n, f in at.items():
        layers[base.old[n].layer][f.there[f.twins[n]].layer] += 1
        homes[base.old[n].layer][spots.index(f)] += 1

    def home(layer) -> Spot:
        return spots[homes[layer].most_common(1)[0][0]] if homes[layer] else spots[0]

    turns = {id(f): _into(base, f.move) for f in spots}
    drop = {id(f): {f.twins[n] for n in base.gone if n in f.twins} for f in spots}
    missed, lost = [], defaultdict(list)  # the same lines, but joined or cut in another way
    for n in base.gone:
        layer = base.old[n].layer
        if n in at or found[layer] < 0.5 * count[layer]:
            continue
        if len(base.old[n].lines):
            lost[id(home(layer))].append(base.old[n])
        else:
            missed.append(base.old[n])
    for f in spots:
        k, dx, dy = f.move
        mine = set(range(len(f.there))) - set(f.twins.values())
        if lost[id(f)]:
            lines = np.concatenate([t.lines for t in lost[id(f)]]) * k + [dx, dy, dx, dy]
            old = MultiLineString(list(lines.reshape(-1, 2, 2))).buffer(0.03 * base.size * k)
            shapely.prepare(old)
            drop[id(f)] |= {m for m in mine if len(f.there[m].lines)
                            and f.there[m].mark[0] == "line"
                            and all(old.covers(LineString(s.reshape(2, 2)))
                                    for s in f.there[m].lines)}
            away = shapely.STRtree([box(*f.there[m].shape[:4]) for m in drop[id(f)]] or [Point()])
            missed += [t for t in lost[id(f)] if not len(away.query(LineString(
                (t.lines[0] * k + [dx, dy, dx, dy]).reshape(2, 2)), "dwithin", 0.05 * base.size * k
                ))]
        for m in drop[id(f)]:
            f.space.delete_entity(f.there[m].entity)
        out.removed += len(drop[id(f)])
    # What is new comes in on the layer and in the block its like has in this drawing.
    bring = importer.Importer(base.doc, doc)
    came, handles = [], set()
    share = sum(found.values()) / max(len(base.old), 1)
    for t in base.fresh:
        known = count[t.layer]
        if (found[t.layer] < 0.5 * known) if known else share < 0.7:
            continue
        f = home(t.layer)
        turn, space, size_before = turns[id(f)], f.space, len(f.space)
        for e in _loose(t.entity, doc):
            bring.import_entity(e, space)
            if len(space) > size_before and e.dxftype() == "DIMENSION":
                _picture(e, space[-1], doc, bring)
        if len(space) == size_before:
            out.ask.append((f"One {t.mark[0].lower()} of the new plan could not be copied",
                            _around(t, turn @ f.out)))
            continue
        for e in list(space)[size_before:]:
            e.transform(turn)
            handles.add(e.dxf.handle)
            if layers[t.layer] and (t.entity.dxftype() != "INSERT" or e.dxftype() == "INSERT"):
                e.dxf.layer = layers[t.layer].most_common(1)[0][0]
        came.append(t)
    bring.finalize()
    k, x, y = base.move
    for t in missed:
        (x0, y0), (x1, y1) = t.shape[:2] * k + [x, y], t.shape[2:4] * k + [x, y]
        f = home(t.layer)
        a, b = (turns[id(f)] @ f.out).transform((x0, y0, 0)), (turns[id(f)] @ f.out).transform(
            (x1, y1, 0))
        out.ask.append((f"{_name(t)} is gone from the plan, but was not found here",
                        (a.x, a.y, b.x, b.y)))
    out.added += len(came)
    first = spots[0]
    top = next((f for f in spots if f.space is doc.modelspace()), None)
    own = [t for m, t in enumerate(top.there) if m not in set(top.twins.values())
           and m not in drop[id(top)]] if top else things(doc)[0]
    _follow(base, own, turns[id(first)] @ first.out, came, out)
    return handles


def _into(base: Base, move) -> Matrix44:
    """From the new base to where the old one lies."""
    (k, dx, dy), (a, ax, ay) = move, base.move
    s = k / a
    return Matrix44.scale(s, s, s) @ Matrix44.translate(dx - ax * s, dy - ay * s, 0)


def _loose(e, doc) -> list:
    """The object, or its parts if this drawing has another block under the same name."""
    if e.dxftype() != "INSERT" or e.dxf.name not in doc.blocks or e.block() is None:
        return [e]
    one, two = (bbox.extents(b) for b in (e.block(), doc.blocks.get(e.dxf.name)))
    if one.has_data and two.has_data and len(e.block()) == len(doc.blocks.get(e.dxf.name)) and \
            max(abs(a - b) for p, q in ((one.extmin, two.extmin), (one.extmax, two.extmax))
                for a, b in zip(p.vec2, q.vec2)) < 1e-3 * max(one.size.x, one.size.y, 1e-9):
        return [e]
    return [*e.virtual_entities(), *e.attribs]


def _picture(source, copy, doc, bring) -> None:
    """A size is drawn from a block of its own, which does not come along by itself."""
    own = source.get_geometry_block()
    if own is None:
        return
    block = doc.blocks.new_anonymous_block(type_char="D")
    bring.import_entities(list(own), block)
    copy.dxf.geometry = block.name
    copy.virtual_block_content = None  # now the block is moved, not the copy in memory


def _around(t: Thing, turn) -> tuple:
    a, b = (turn.transform((*p, 0)) for p in (t.shape[:2], t.shape[2:4]))
    return a.x, a.y, b.x, b.y


def _name(t: Thing) -> str:
    kind, words = t.mark
    if kind == "INSERT":
        return f'"{t.entity.dxf.name}"'
    if words:
        return f'"{words[:30]}"'
    return {"DIMENSION": "a size", "line": "a line", "CIRCLE": "a circle",
            "ARC": "an arc"}.get(kind, f"a {kind.lower()}") + f" on {t.layer}"


def _follow(base, own: list[Thing], turn: Matrix44, came, out) -> None:
    """The own things of a drawing: they go with their wall, or a person is asked."""
    o, x = turn.transform((0, 0, 0)), turn.transform((1, 0, 0))
    y = turn.transform((0, 1, 0))
    m = np.array([[x.x - o.x, x.y - o.y], [y.x - o.x, y.y - o.y]])
    k = float(np.hypot(*m[0]))
    size, tol = base.size * k, 0.03 * base.size * k

    def here(points):  # from the new base into this drawing
        return np.asarray(points, float).reshape(-1, 2, 2) @ m + [o.x, o.y]

    lines = list(shapely.linestrings(here([line for line, _ in base.shifts])))
    ways = [None if way is None else way @ m for _, way in base.shifts]
    stay = list(shapely.linestrings(here(np.concatenate(base.stay)))) if base.stay else []
    if not own:
        return
    gone, kept = shapely.STRtree(lines or [Point()]), shapely.STRtree(stay or [Point()])
    # Lines where there was nothing before, as far as this drawing shows their kind.
    fresh = list(shapely.linestrings(here(base.lone))) if base.lone and came else []
    if fresh:
        shown = shapely.STRtree(shapely.linestrings(here(np.concatenate(
            [t.lines for t in came if len(t.lines)] or [np.zeros((0, 4))]))))
        fresh = [f for f in fresh if len(shown.query(
            f.interpolate(0.5, normalized=True), predicate="dwithin", distance=tol))]
    new = shapely.STRtree(fresh) if fresh else None
    moved = []
    small = [t for t in own if t.reach < 12 * size and t.mark[0] != "DIMENSION"
             and not (t.mark[0] == "line" and t.reach > 5 * size)]
    for t in small if lines else []:
        shape = box(*t.shape[:4])
        n = int(gone.nearest(shape))
        near = lines[n].distance(shape)
        if near > 1.2 * size or stay and stay[int(kept.nearest(shape))].distance(shape) \
                < near + tol:
            continue
        # Several lines may be as near; one that knows its way is asked first.
        ways_here = [ways[i] for i in gone.query(shape, predicate="dwithin", distance=near + tol)
                     if ways[i] is not None]
        if not ways_here:
            out.ask.append((f"{_name(t)} stood at something that is gone", tuple(t.shape[:4])))
            continue
        if t.mark[0] == "line" and any(gone.query(Point(p), predicate="dwithin", distance=1.2 * size
                                                  ).size == 0 for p in t.lines.reshape(-1, 2)):
            continue  # a wire to somewhere else: only its end goes along, below
        way = max(ways_here, key=lambda w: sum(np.allclose(w, v) for v in ways_here))
        try:
            t.entity.translate(float(way[0]), float(way[1]), 0)
        except (AttributeError, NotImplementedError, ezdxf.DXFError):
            out.ask.append((f"{_name(t)} should move with its wall", tuple(t.shape[:4])))
            continue
        moved.append((shape.buffer(0.1 * size), way, t))
        t.shape = t.shape + [*way, *way, *way, 0]
        out.moved.append(_name(t))
    done = {id(t) for *_, t in moved}
    # Wires and leaders keep hold of what they were tied to.
    for t in own:
        if id(t) in done or t.entity.dxftype() not in _SIZES:
            continue
        for shape, way, _ in moved:
            if shape.intersects(box(*t.shape[:4])):
                _stretch(t.entity, shape, way)
    for t in own:
        if t.mark[0] == "DIMENSION" and lines:
            _measure(t, gone, lines, ways, kept, stay, tol, out)
    if new is None:
        return
    for t in small:
        if id(t) in done:
            continue
        inner = box(*t.shape[:4]).buffer(-0.05 * min(t.shape[2:4] - t.shape[:2]))
        if inner.is_empty or t.mark[0] in ("text", "line"):
            continue
        if len(new.query(inner, predicate="intersects")):
            out.ask.append((f"{_name(t)} stands where the new plan has a line",
                            tuple(t.shape[:4])))


def _stretch(e, shape, way) -> None:
    if e.dxftype() == "LINE":
        for end in ("start", "end"):
            p = e.dxf.get(end)
            if shape.contains(Point(p.x, p.y)):
                e.dxf.set(end, p + (float(way[0]), float(way[1]), 0))
    else:
        points = [list(p) for p in e.get_points("xyseb")]
        for p in points:
            if shape.contains(Point(p[0], p[1])):
                p[0], p[1] = p[0] + float(way[0]), p[1] + float(way[1])
        e.set_points(points, "xyseb")


def _measure(t: Thing, gone, lines, ways, kept, stay, tol, out) -> None:
    """A size of the drawing itself is taken again where its end moved."""
    e = t.entity
    hit = False
    for end in ("defpoint2", "defpoint3"):
        p = e.dxf.get(end)
        if p is None:
            return
        spot = Point(p.x, p.y)
        near = gone.query(spot, predicate="dwithin", distance=2 * tol)
        if not len(near) or stay and stay[int(kept.nearest(spot))].distance(spot) < tol:
            continue
        way = next((ways[i] for i in near if ways[i] is not None), None)
        if way is None:
            out.ask.append(("A size stands at something that is gone", tuple(t.shape[:4])))
            return
        e.dxf.set(end, p + (float(way[0]), float(way[1]), 0))
        hit = True
    if not hit:
        return
    if e.dimtype not in (0, 1) or e.dxf.get("text", "") not in ("", "<>"):
        out.ask.append(("A size with typed text stands at a line that moved",
                        tuple(t.shape[:4])))
        return
    e.render()
    out.moved.append("a size")


def _clouded(doc, made: compare.Compared) -> bytes:
    """Clouds on a layer of their own; those of the last revision go."""
    space = doc.modelspace()
    if CLOUD in doc.layers:
        for e in list(space.query(f'*[layer=="{CLOUD}"]')):
            space.delete_entity(e)
    else:
        doc.layers.add(CLOUD, color=6)
    for n, c in enumerate(made.changes, 1):
        wide = max(c.box[2] - c.box[0], c.box[3] - c.box[1])
        points = compare.cloud(c.box, max(2 * made.size, wide / 14))
        space.add_polyline2d([(x, y, 0.7) for x, y in points], format="xyb", close=True,
                             dxfattribs={"layer": CLOUD})
        space.add_text(str(n), height=1.6 * made.size, dxfattribs={
            "layer": CLOUD, "insert": (c.box[2] + made.size, c.box[3] + made.size)})
    return dxf_reader.dump(doc)
