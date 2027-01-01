"""The drawn lines after a change: only what the change touched is drawn again.

Faces of walls that are gone are cut out of the lines, new faces are added, and the symbol of a door
or window goes with it. A written size follows when the drawing proves which wall it is measured to;
one that cannot be followed is named, never left silently wrong.
"""

import math
import re
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import linemerge
from shapely.strtree import STRtree

from .. import cad_export as cad
from .. import measure, safe, scale
from ..model import DIMS, DOOR, OTHER, PATTERN, TEXT, WALL, WINDOW, Item
from .change import Problem, _normal, pairs
from .elements import Element, Model

NEAR = 0.008  # a drawn face may lie this far from the wall as it was read
FACE = 0.012  # and a dimension line may end this far from the face it means


@dataclass
class Redrawn:
    gone: list[int]
    items: list[Item]
    handles: list[str]  # entities of the file that are no longer whole
    notes: list[Problem] = field(default_factory=list)


class _Page:
    """The lines in metres of the plan, near a change."""

    def __init__(self, items: list[Item], m: Model):
        self.m, self.next = m, max((i.id for i in items), default=0) + 1
        self.items = {i.id: i for i in items}
        self.gone: set[int] = set()
        self.new: dict[int, Item] = {}
        self.notes: list[Problem] = []

    def points(self, item: Item) -> np.ndarray:
        p = np.array(item.outline_points(), float)
        if item.closed and item.kind == "poly":
            p = np.vstack([p, p[:1]])
        return (p - self.m.origin) / self.m.per

    def exchange(self, old: Item, new: list[Item]) -> None:
        if old.id in self.new:
            del self.new[old.id]
        else:
            self.gone.add(old.id)
        for item in new:
            self.add(item)

    def add(self, item: Item) -> Item:
        item = replace(item, id=self.next, made=True, handle="")
        self.new[item.id] = item
        self.next += 1
        return item

    def line(self, like: Item | None, points, layer: str, closed=False, dashed=False) -> Item:
        pts = [self.m.to_drawing(p) for p in points]
        base = like or Item(0, "poly")
        return self.add(Item(0, "poly", pts=pts, closed=closed, layer=layer, pen=base.pen,
                             src=base.src, dashed=dashed))

    def moved(self, item: Item, by) -> Item:
        dx, dy = by[0] * self.m.per, by[1] * self.m.per
        return replace(item, pts=[(x + dx, y + dy) for x, y in item.pts],
                       c=(item.c[0] + dx, item.c[1] + dy) if item.c else None)

    def now(self) -> list[Item]:
        return [i for n, i in self.items.items() if n not in self.gone] + list(self.new.values())


def _near(items: list[Item], m: Model, bounds) -> list[Item]:
    x0, y0 = m.to_drawing(bounds[:2])
    x1, y1 = m.to_drawing(bounds[2:])
    out = []
    for item in items:
        if item.kind in ("arc", "circle"):
            (x, y), r = item.c, item.r
            if x - r <= x1 and x + r >= x0 and y - r <= y1 and y + r >= y0:
                out.append(item)
            continue
        xs, ys = [p[0] for p in item.pts], [p[1] for p in item.pts]
        if min(xs) <= x1 and max(xs) >= x0 and min(ys) <= y1 and max(ys) >= y0:
            out.append(item)
    return out


def _solid(m: Model, window) -> object:
    """Walls less openings inside a window."""
    walls, holes = [], []
    for e in m.elements.values():
        if e.kind != "way" and e.shape.intersects(window):
            (holes if e.kind in ("door", "window") else walls).append(e.shape)
    whole = safe.union_all([*walls, *holes], 0.0005) if walls else Polygon()
    return safe.difference(whole, safe.union_all(holes, 0.0005), 0.0005) if holes else whole


def _lines_of(shape) -> list[LineString]:
    parts = [p for p in shapely.get_parts(shape) if p.geom_type in ("LineString", "LinearRing")]
    if not parts:
        return []
    merged = linemerge(parts) if len(parts) > 1 else parts[0]
    return [p for p in shapely.get_parts(merged) if p.length > 0.002]


def _simple(shape) -> list[Polygon]:
    """Polygons without holes."""
    out, todo = [], cad._polygons(shape, 1e-5)
    while todo:
        p = todo.pop()
        if not p.interiors:
            out.append(p)
            continue
        x = Polygon(p.interiors[0]).centroid.x
        x0, y0, x1, y1 = p.bounds
        for half in (box(x0 - 1, y0 - 1, x, y1 + 1), box(x, y0 - 1, x1 + 1, y1 + 1)):
            todo += cad._polygons(p.intersection(half), 1e-5)
    return out


def _sides(o: Element) -> list[LineString]:
    """The two lines where the faces of the wall go on across an opening."""
    n = _normal(o) * o.thick / 2
    a, b = np.array(o.a), np.array(o.b)
    return [LineString([a + n * s, b + n * s]) for s in (-1, 1)]


def _through(page: _Page, before: Model, after: Model, touched: set[str], near: list[Item]
             ) -> tuple[list, list]:
    """Many plans draw the faces of the wall on through a window. Old and new such lines."""
    old = [before.elements[i] for i in sorted(touched) if i in before.elements
           and before.elements[i].kind in ("door", "window")]
    if not old:
        return [], []
    walls = [LineString(p) for i in near if i.layer == WALL and i.kind == "poly" and not i.filled
             and len(p := page.points(i)) > 1]
    tree = STRtree(walls)
    gone, fresh = [], []
    for o in old:
        new = after.elements.get(o.id)
        for k, side in enumerate(_sides(o)):
            band = side.buffer(NEAR, cap_style="flat")
            on = [walls[i].intersection(band).length for i in tree.query(band, "intersects")]
            if sum(on) > 0.8 * side.length:
                gone.append(band)
                if new is not None:
                    fresh.append(_sides(new)[k])
    return gone, fresh


def _faces(page: _Page, before: Model, after: Model, zone, touched: set[str]
           ) -> tuple[object, object]:
    """Cuts old faces out of the wall lines and draws the new ones."""
    window = box(*zone.bounds).buffer(0.6, join_style="mitre")
    old, new = _solid(before, window), _solid(after, window)
    lost = safe.difference(old, new, 0.0005) if not old.is_empty else old
    won = safe.difference(new, old, 0.0005) if not new.is_empty else new
    inner = window.buffer(-0.05)
    gone = old.boundary.difference(new.boundary.buffer(0.001)).intersection(inner)
    fresh = new.boundary.difference(old.boundary.buffer(0.001)).intersection(inner)
    # What stays a face is never cut, even where it touches what went.
    stays = old.boundary.intersection(new.boundary.buffer(0.001))
    near = _near(list(page.items.values()), before, window.bounds)
    across, again = _through(page, before, after, touched, near)
    wipe = shapely.union_all([gone.buffer(NEAR, cap_style="flat"), lost.buffer(0.004),
                              won.buffer(0.004), *across])
    wipe = wipe.difference(stays.buffer(0.0045, cap_style="flat"))
    shapely.prepare(wipe)
    corners = shapely.points(shapely.get_coordinates(new.boundary))
    known = STRtree(corners)

    def cornered(point) -> tuple:
        """The corner that a cut end or a new face belongs to; both miss it by about 1 mm."""
        hit = known.query_nearest(Point(point), max_distance=0.0025)
        return corners[hit[0]].coords[0] if len(hit) else tuple(point)

    like, filled, extra = None, None, {n: cad._polygons(won, 1e-5) for n in (WALL, PATTERN)}
    fills: list[Polygon] = []
    for item in near:
        if item.layer not in (WALL, PATTERN) or item.kind == "text":
            continue
        p = page.points(item)
        if len(p) < 2:
            continue
        if item.layer == WALL and like is None and not item.filled:
            like = item
        solid = item.filled and item.closed and len(p) > 3
        area = shapely.make_valid(Polygon(p)) if solid else None
        # A fill that also covers rooms is a background or an outline, not a wall.
        if area is not None and area.intersection(old).area > 0.9 * area.area:
            if item.layer == WALL:
                filled = item
                fills.append(area)
            if not area.intersects(lost) and not area.intersects(won):
                continue
            # What is new and touches this shape becomes part of it, so no line stays between them.
            mine = [q for q in extra[item.layer] if q.distance(area) < 0.002]
            extra[item.layer] = [q for q in extra[item.layer] if not any(q is x for x in mine)]
            left = safe.union_all([area, *mine], 0.0005) if mine else area
            left = safe.difference(left, lost.buffer(0.001, join_style="mitre"), 0.0005)
            if left.symmetric_difference(area).area > 1e-4:
                page.exchange(item, [replace(item, pts=[
                    before.to_drawing(q) for q in part.exterior.coords[:-1]])
                    for part in _simple(left)])
            continue
        if area is not None and item.layer == PATTERN:
            continue
        line = LineString(p)
        if not wipe.intersects(line):
            continue
        left = line.difference(wipe)
        if left.length > line.length - 0.002:
            continue
        parts = []
        for part in shapely.get_parts(left):
            if part.length > 0.003:
                q = [tuple(v) for v in part.coords]
                for k in (0, -1):
                    if math.dist(q[k], p[k]) > 1e-6:  # cut here, not an end that was drawn
                        q[k] = cornered(q[k])
                parts.append(LineString(q))
        if item.kind != "poly":  # a cut arc becomes a chain of short lines
            page.exchange(item, [replace(item, kind="poly", c=None, closed=False, pts=[
                before.to_drawing(q) for q in part.coords]) for part in parts])
        else:
            page.exchange(item, [replace(item, closed=False, pts=[
                before.to_drawing(q) for q in part.coords]) for part in parts])
    for part in _lines_of(fresh):
        points = list(part.simplify(0.0002).coords)
        if not part.is_ring:  # up to the corner, not to where the old face was left alone
            points = [cornered(points[0]), *points[1:-1], cornered(points[-1])]
        page.line(like, points[:-1] if part.is_ring else points, WALL, closed=part.is_ring)
    for line in again:
        page.line(like, line.coords, WALL)
    # A new wall is filled only where the walls round it are, and not because a column is.
    ground = lost if lost.area > 0.01 else old
    if filled is not None and len(extra[WALL]) and shapely.union_all(fills).intersection(
            ground).area > 0.5 * ground.area:
        for part in _simple(shapely.union_all(extra[WALL])):
            page.add(replace(filled, pts=[after.to_drawing(q) for q in part.exterior.coords[:-1]]))
    return lost, won


def _symbols(page: _Page, m: Model, wanted: list[Element]) -> dict[str, list[Item]]:
    """The drawn lines of each of these openings."""
    if not wanted:
        return {}
    reach = shapely.union_all([o.shape for o in wanted]).buffer(3.2)
    openings = [o for o in m.of("door", "window") if o.shape.intersects(reach)]
    lines = []
    for item in _near(page.now(), m, reach.bounds):
        if item.layer in (DOOR, WINDOW) and item.kind != "text":
            p = page.points(item)
            if len(p) > 1:
                lines.append((item, LineString(p)))
    if not lines:
        return {o.id: [] for o in wanted}
    shapes = [line for _, line in lines]
    owner = np.full(len(shapes), -1)
    line_at, open_at = STRtree([o.shape for o in openings]).query(shapes, "dwithin", distance=0.06)
    for n in np.unique(line_at):
        near = open_at[line_at == n]
        door = lines[n][0].layer == DOOR
        near = [i for i in near if (openings[i].kind == "door") == door] or list(near)
        # The middle decides between two openings that the same line touches.
        middle = shapes[n].centroid
        owner[n] = min(near, key=lambda i: (round(shapes[n].distance(openings[i].shape), 3),
                                            middle.distance(openings[i].shape)))
    tree = STRtree(shapes)
    todo = [n for n in range(len(shapes)) if owner[n] >= 0]
    while todo:  # the end of a door leaf touches the leaf and not the wall
        n = todo.pop()
        for k in tree.query(shapes[n], predicate="dwithin", distance=0.012):
            if owner[k] < 0 and lines[k][0].layer == lines[n][0].layer \
                    and shapes[k].distance(openings[owner[n]].shape) < 2.6:
                owner[k] = owner[n]
                todo.append(int(k))
    ids = {o.id for o in wanted}
    out = {o.id: [] for o in wanted}
    for n, i in enumerate(owner):
        if i >= 0 and openings[i].id in ids:
            out[openings[i].id].append(lines[n][0])
    return out


def swing_of(page: _Page, o: Element, items: list[Item]) -> str:
    """Hinge and side of a door as drawn."""
    n = _normal(o)
    for item in items:
        if item.kind == "arc":
            c = np.array(page.m.to_plan(item.c))
            p = page.points(item).mean(axis=0)
            end = "a" if math.dist(c, o.a) < math.dist(c, o.b) else "b"
            return end + ("+" if n @ (p - np.array(o.a)) > 0 else "-")
    return ""


def _usual_swing(m: Model, o: Element) -> str:
    """Hinge at the nearer end of the wall, opening to the side with more room."""
    wall = m.elements.get(o.host)
    end = "a"
    if wall is not None:
        d = wall.way
        end = "a" if min(abs(d @ (np.array(o.a) - w)) for w in (wall.a, wall.b)) <= min(
            abs(d @ (np.array(o.b) - w)) for w in (wall.a, wall.b)) else "b"
    n, best = _normal(o), []
    for sign, name in ((1, "+"), (-1, "-")):
        a, b = np.array(o.a) + n * sign * o.thick * 0.6, np.array(o.b) + n * sign * o.thick * 0.6
        leaf = Polygon([a, b, b + n * sign * o.long, a + n * sign * o.long])
        busy = sum(e.shape.intersection(leaf).area for e in m.elements.values()
                   if e.kind in ("wall", "block") and e.shape.intersects(leaf))
        best.append((busy, name))
    return end + min(best)[1]


def _draw_opening(page: _Page, m: Model, o: Element, like: Item | None, swing: str) -> None:
    a, b, n, half = np.array(o.a), np.array(o.b), _normal(o), o.thick / 2
    if o.kind == "window":
        for off in (-half, -half / 3, half / 3, half):
            page.line(like, [a + n * off, b + n * off], WINDOW)
        return
    hinge, other = (a, b) if swing[0] == "a" else (b, a)
    side = 1.0 if swing[1] == "+" else -1.0
    hinge, other = hinge + n * side * half, other + n * side * half
    tip = hinge + n * side * o.long
    page.line(like, [hinge, tip], DOOR)
    angles = [math.degrees(math.atan2(*(p - hinge)[::-1])) % 360 for p in (tip, other)]
    if abs((angles[1] - angles[0]) % 360 - 90) > 1:
        angles.reverse()
    base = like or Item(0, "poly")
    page.add(Item(0, "arc", c=m.to_drawing(hinge), r=o.long * m.per, a0=angles[0], a1=angles[1],
                  layer=DOOR, pen=base.pen, src=base.src))


def _openings(page: _Page, before: Model, after: Model, touched: set[str]) -> None:
    ids = [i for i in sorted(touched) for m in (before, after)
           if i in m.elements and m.elements[i].kind in ("door", "window")]
    ids = list(dict.fromkeys(ids))
    drawn = _symbols(page, before, [before.elements[i] for i in ids if i in before.elements])
    for i in ids:
        old, new, items = before.elements.get(i), after.elements.get(i), drawn.get(i, [])
        if new is None:
            for item in items:
                page.exchange(item, [])
            continue
        if old is not None and old.kind == new.kind and old.swing == new.swing and items \
                and abs(old.long - new.long) < 1e-6 and abs(old.thick - new.thick) < 1e-6:
            by = np.array(new.a) - old.a
            if np.hypot(*by) > 1e-9:
                for item in items:
                    page.exchange(item, [page.moved(item, by)])
            continue
        swing = new.swing
        if new.kind == "door" and not swing:
            swing = (swing_of(page, old, items) if old is not None and old.kind == "door" else "") \
                or _usual_swing(after, new)
        for item in items:
            page.exchange(item, [])
        _draw_opening(page, after, new, items[0] if items else None, swing)


# --------------------------------------------------------------------------- #
# Written sizes
# --------------------------------------------------------------------------- #

_FEET = re.compile(r"(\d+)(\s*(?:'|’|′|ft\b\.?|feet\b)\s*[-–]?\s*)(\d+(?:\.\d+)?(?!\s*/))?"
                   r"(\s*-?\s*\d+\s*/\s*\d+)?(\s*(?:\"|”|″|''|in\b))?", re.I)
_PLAIN = re.compile(r"\d+(?:[.,]\d+)?")
_DECIMAL_FEET = re.compile(r"\d+\.\d+\s*(?:'|’|′|ft\b|feet\b)", re.I)


def near(value: float, digits: int = 0) -> str:
    """A half goes up, on every sheet the same: 4732.5 is 4733, also when the computer holds
    4732.4999999 for it."""
    k = 10 ** digits
    return f"{math.floor(value * k + 0.5 + 1e-4) / k:.{digits}f}"


def _feet(text: str, found, mm: float) -> str:
    parts = 8 if found[4] else 1
    inch = found[3] or found[4]
    if not inch and 13 < mm % 304.8 < 291.8:  # 12' becomes 12'-4"
        inch = True
    total = int(near(mm / 25.4 * parts))
    feet, rest = divmod(total, 12 * parts)
    whole, part = divmod(rest, parts)
    out = f"{feet}{found[2] if inch else found[2].rstrip(' -–')}"
    if inch:
        out += str(whole).zfill(len(found[3]) if found[3] and found[3].isdigit() else 1)
        if part:
            g = math.gcd(part, parts)
            out += f" {part // g}/{parts // g}"
        out += found[5] or ('"' if re.search("['’′]", found[2]) else "")
    return text[:found.start()] + out + text[found.end():]


def like(text: str, mm: float, was: float | None = None) -> str | None:
    """This length written in the same way as ``text``, or None if that way is not known.
    ``was`` is what the old text stood for, in millimetres: bare numbers can be centimetres."""
    text = scale.plain_fractions(text)
    if both := scale.both_ways(text):
        one, two = (like(part, mm, was if "'" not in part else None) for part in both.groups())
        if not one or not two:
            return None
        # From the back, as both parts may read the same.
        return text[:both.start(1)] + one + text[both.end(1):both.start(2)] + two \
            + text[both.end(2):] if text == text.strip() else like(text.strip(), mm, was)
    if not _DECIMAL_FEET.search(text) and (found := _FEET.search(text)):
        out = _feet(text, found, mm)
        back = scale.parse_length(out)
        return out if back and abs(back - mm) < 13 else None
    found = _PLAIN.search(text)
    old = scale.parse_length(text) or scale.parse_length(text, 10.0)
    value = float(found[0].replace(",", ".")) if found else 0
    if not value or not old:
        return None
    units = (1.0, 10.0, 25.4, 304.8, 1000.0)
    unit = min(units, key=lambda u: abs(value * u - (was or old)))
    digits = len(re.split(r"[.,]", found[0])[1]) if re.search(r"[.,]", found[0]) else 0
    # A size in whole metres gets as many places as it takes to stay true to 5 mm.
    while digits < 3 and abs(float(near(mm / unit, digits)) * unit - mm) > 5:
        digits += 1
    out = near(mm / unit, digits).replace(".", "," if "," in found[0] else ".")
    return text[:found.start()] + out + text[found.end():]


@dataclass
class _Face:
    way: np.ndarray  # square to the face
    at: float
    to: float | None  # None: the face is gone
    a: np.ndarray  # its two ends
    b: np.ndarray
    ids: str


def _all_faces(before: Model, after: Model, touched: set[str]) -> list[_Face]:
    """Every face of a wall and every side of an opening, with where it goes."""
    out = []
    for e in before.elements.values():
        if e.kind not in ("wall", "door", "window") or e.long < 1e-6:
            continue
        new = after.elements.get(e.id)
        moved = e.id in touched
        d, n = e.way, _normal(e)
        a, b = np.array(e.a), np.array(e.b)
        if e.kind == "wall":
            for s in (-0.5, 0.5):
                off = float(n @ a) + s * e.thick
                to = off
                if moved:
                    to = None if new is None or new.kind != "wall" else (
                        float(n @ new.a) + s * new.thick)
                out.append(_Face(n, off, to, a + n * s * e.thick, b + n * s * e.thick, e.id))
        for p, name in ((a, "a"), (b, "b")):
            off = float(d @ p)
            to = off
            if moved:
                to = None if new is None else float(d @ np.array(getattr(new, name)))
            half = n * e.thick / 2
            out.append(_Face(d, off, to, p - half, p + half, e.id))
    return out


def _small_sizes(m: Model, items: list[Item], found: list[dict], mm: float) -> list[dict]:
    """Sizes beside a short line, such as the thickness of a wall. The matching above needs more
    room; here the line itself must be as long as the number says."""
    taken = {r["id"] for r in found}
    texts = []
    for i in items:
        if i.kind == "text" and i.id not in taken:
            for bare in (None, 10.0, 1.0):
                value = scale.parse_length(i.text, bare)
                if value and value < 700:
                    texts.append((i, value, i.text_center()))
    out = []
    for i in items if texts else []:
        if i.layer != DIMS or i.kind != "poly" or len(i.pts) != 2:
            continue
        run = math.dist(*i.pts)
        if not 30 < run * mm < 700:
            continue
        c = ((i.pts[0][0] + i.pts[1][0]) / 2, (i.pts[0][1] + i.pts[1][1]) / 2)
        fits = {t.id: (t, v) for t, v, at in texts
                if abs(v - run * mm) <= max(3.0, 0.01 * v) and math.dist(at, c) < 3 * t.h + run
                and t.id not in taken}
        if len(fits) == 1:
            text, value = next(iter(fits.values()))
            taken.add(text.id)
            out.append({"id": text.id, "text": text.text, "ok": True, "line": list(i.pts)})
    return out


def _dimensions(page: _Page, before: Model, after: Model, faces: list[_Face], zone,
                mm: float) -> None:
    """Dimension lines that end on a face that moved."""
    moved = [f for f in faces if f.to is None or abs(f.to - f.at) > 0.0005]
    if not moved:
        return
    # When a wall is cut in two, its far end still stands and belongs to the new half.
    here = _solid(after, box(*zone.bounds).buffer(0.3))
    edge = here.boundary.buffer(0.002) if not here.is_empty else here
    for f in moved:
        line = LineString([f.a, f.b])
        if line.length > 0 and line.intersection(edge).length > 0.6 * line.length:
            f.to = f.at
    reach = box(*zone.bounds).buffer(9)
    near = _near(page.now(), before, reach.bounds)
    texts = {i.id for i in near if i.kind == "text" and i.layer in (DIMS, TEXT)
             and (scale.parse_length(i.text) or scale.parse_length(i.text, 10.0))}
    if not texts:
        return
    # Faces are taken from the drawing as it was, so the old wall lines are matched too.
    old = _near(list(page.items.values()), before, reach.bounds)
    old = [replace(i) for i in old if i.kind != "text" or i.id in texts]
    found: list[dict] = []
    for bare in (None, 10.0):
        got = scale.check_dimensions(scale.match_dimensions(old, bare), mm)[0]
        found = max(found, got, key=lambda rows: sum(r["ok"] for r in rows))
    found += _small_sizes(before, old, found, mm)
    way = np.array([f.way for f in faces])
    at = np.array([f.at for f in faces])
    ends_a, ends_b = np.array([f.a for f in faces]), np.array([f.b for f in faces])
    shifts: dict[tuple, tuple] = {}
    for r in found:
        p, q = (np.array(before.to_plan(v)) for v in r["line"])
        run = float(np.hypot(*(q - p)))
        if run < 0.02:
            continue
        u = (q - p) / run
        by, unsure = [0.0, 0.0], False
        for k, end in enumerate((p, q)):
            turn = way @ u
            off = np.where(turn > 0, at, -at)
            hits = np.flatnonzero((np.abs(turn) > 0.9998) & (np.abs(off - u @ end) < FACE))
            if not len(hits):
                continue
            dist = shapely.distance(shapely.points(end), shapely.linestrings(
                np.stack([ends_a[hits], ends_b[hits]], 1)))
            best = float(dist.min())
            nearest = [faces[h] for h, v in zip(hits, dist) if v < best + 0.02]
            go = {None if f.to is None else round((f.to - f.at) * (1 if f.way @ u > 0 else -1), 5)
                  for f in nearest}
            if len(go) > 1 and go != {0.0}:
                unsure = True
            elif go == {None}:
                unsure = True
            else:
                by[k] = next(iter(go))
        text = page.items.get(r["id"])
        if text is None or text.id in page.gone:
            continue
        spot = tuple(before.to_plan(text.text_center()))
        if not r["ok"]:
            if unsure or by != [0.0, 0.0]:
                page.notes.append(Problem("warn", f"The written size {text.text} did not fit its "
                                          "line before this change. It was left as it is.", spot))
            continue
        if unsure:
            page.notes.append(Problem("warn", f"The written size {text.text} ends at a place that "
                                      "changed. Check it.", spot))
            continue
        if by == [0.0, 0.0] or abs(by[1] - by[0]) < 0.0005 and abs(by[0]) < 0.0005:
            continue
        fresh = (run + by[1] - by[0]) * 1000
        words = like(text.text, fresh, run * 1000) if fresh > 20 else None
        check = (scale.parse_length(words) or scale.parse_length(words, 10.0)) if words else None
        if not check or min(abs(check * f / fresh - 1) for f in (1, 10)) > 0.02 and abs(
                check - fresh) > 13:
            page.notes.append(Problem("warn", f"The written size {text.text} no longer holds: it "
                                      f"is now {fresh:.0f} mm.", spot))
            continue
        shift = u * (by[0] + by[1]) / 2
        page.exchange(text, [replace(page.moved(text, shift), text=words)])
        high = text.h / before.per
        for end, d in ((p, by[0]), (q, by[1])):
            if abs(d) > 0.0005:
                key = (round(float(u @ end), 2), round(float(u[0] * end[1] - u[1] * end[0]), 2),
                       round(abs(float(u[0])), 2))
                shifts[key] = (end, u, d, high, run)
    if not shifts:
        return
    for item in _near(page.now(), before, reach.bounds):
        if item.kind == "text" or item.layer != DIMS:
            continue
        p = page.points(item) if item.kind == "poly" else np.array([before.to_plan(item.c)])
        if item.closed and item.kind == "poly":
            p = p[:-1]
        made = p.copy()
        done = np.zeros(len(p), bool)
        # The nearest end first: two sizes often meet at one wall.
        for end, u, d, high, run in sorted(shifts.values(), key=lambda s: float(
                np.hypot(*(p - s[0]).T).min())):
            n = np.array([-u[1], u[0]])
            along, across = (p - end) @ u, np.abs((p - end) @ n)
            tick = (np.abs(along) < 1.2 * high) & (across < 1.2 * high)
            own = len(p) == 2 and np.ptp(p @ u) > 0.7 * run and np.ptp(p @ n) < 0.1 * high
            small = np.ptp(p @ u) < 3 * high and not own  # not the dimension line itself
            if own:
                tick = np.abs(along) < min(1.2 * high, 0.4 * run)
            # Ticks and arrows move whole; of a dimension line only its end; extension lines are
            # square to it and lie exactly at the face.
            hit = tick if small else (np.abs(along) < max(0.004, 0.25 * high)) & (
                across < 1.2 * high)
            if len(p) > 1 and np.ptp(p @ u) < 0.004 and np.abs(along).max() < 0.006 \
                    and across.min() < 3 * high:
                hit = np.ones(len(p), bool)
            if small and hit.any():
                hit = np.ones(len(p), bool)
            hit &= ~done
            made[hit] += u * d
            done |= hit
        if np.abs(made - p).max() > 1e-9:
            if item.kind == "poly":
                page.exchange(item, [replace(item, pts=[before.to_drawing(v) for v in made])])
            else:
                page.exchange(item, [page.moved(item, made[0] - p[0])])


_AREA = re.compile(r"(\d+(?:[.,]\d+)?)(\s*)(sq\.?\s*m(?:t|tr|trs)?\b\.?|m2|m²"
                   r"|sq\.?\s*f(?:t|eet)?\b\.?|sft\b|s\.?ft\b)", re.I)


def _rooms(page: _Page, before: Model, rooms_before: list, rooms_after: list, solids) -> None:
    """Sizes and areas written in rooms that changed."""
    if not rooms_before:
        return
    old_free, new_free = (measure.Free([
        (p, q) for poly in cad._polygons(s, 0) for ring in (poly.exterior, *poly.interiors)
        for p, q in zip(list(ring.coords), list(ring.coords)[1:])]) for s in solids)
    texts = [(i, Point(before.to_plan(i.text_center()))) for i in
             _near(page.now(), before, shapely.union_all(rooms_before).bounds) if i.kind == "text"]
    for olds, news in pairs(rooms_before, rooms_after):
        if not olds:
            continue
        for i, at in texts:
            home = [rooms_before[o] for o in olds if rooms_before[o].contains(at)]
            if not home or (i.id in page.gone):
                continue
            if found := _AREA.search(i.text):
                feet = "f" in found[3].lower()
                value = float(found[1].replace(",", ".")) * (0.09290304 if feet else 1)
                if len(news) == 1 and abs(value / home[0].area - 1) < 0.03:
                    area = rooms_after[news[0]].area
                    digits = len(re.split(r"[.,]", found[1])[1]) if re.search("[.,]", found[1]) \
                        else 0
                    fresh = f"{area / (0.09290304 if feet else 1):.{digits}f}"
                    if fresh != found[1]:
                        page.exchange(i, [replace(i, text=i.text[:found.start(1)] + fresh
                                                  + i.text[found.end(1):])])
                elif len(news) != 1 or abs(home[0].area / rooms_after[news[0]].area - 1) > 0.005:
                    page.notes.append(Problem("warn", f"The written area {i.text.strip()} may no "
                                              "longer hold.", (at.x, at.y)))
                continue
            size = scale.parse_room_size(i.text)
            if not size:
                continue
            parts = re.split(r"(\s*[x×*X]\s*)", i.text, maxsplit=1)
            spot = (at.x, at.y)
            fresh, ok = [], len(parts) == 3
            axes = ((0, 1), (1, 0)) if ok else ()
            if min(size) < 1000 and not re.search(r"[.'′]", i.text) and not any(
                    abs(s[1] - s[0] - v / 1000) < 0.02 for v in size for axis in (0, 1)
                    for s in old_free.stretches(axis, spot)):
                size = tuple(v * 10 for v in size)  # centimetres
            for order in axes:
                fresh = []
                for value, axis in zip(size, order):
                    was = [s for s in old_free.stretches(axis, spot)
                           if abs(s[1] - s[0] - value / 1000) < 0.02]
                    now = new_free.stretches(axis, spot)
                    if not was or not now:
                        break
                    s = was[0]
                    t = min(now, key=lambda x: abs(x[0] - s[0]) + abs(x[1] - s[1]))
                    fresh.append((t[1] - t[0]) * 1000)
                if len(fresh) == 2:
                    break
            if len(fresh) == 2 and len(news) == 1:
                if max(abs(f - v) for f, v in zip(fresh, size)) < 14 and all(
                        abs(f - v) < 1 or abs(f - v) < 14 and "'" in i.text
                        for f, v in zip(fresh, size)):
                    if abs(home[0].area / rooms_after[news[0]].area - 1) > 0.005:
                        page.notes.append(Problem("warn", "The room changed, but its written size "
                                                  f"{i.text.strip()} still fits one part of it. "
                                                  "Check it.", spot))
                    continue
                # A number that did not change stays exactly as it was written.
                one, two = (part if abs(f - v) < 14 and "'" in part or abs(f - v) < 1
                            else like(part, f, v)
                            for part, f, v in zip((parts[0], parts[2]), fresh, size))
                label = one + parts[1] + two if one and two else ""
                said = [r for bare in (None, 10.0) if (r := scale.parse_room_size(label, bare))]
                if any(max(abs(a - b) for a, b in zip(r, fresh)) < 14 for r in said):
                    page.exchange(i, [replace(i, text=label)])
                    continue
            page.notes.append(Problem("warn", f"The written room size {i.text.strip()} may no "
                                      "longer hold.", spot))


def redraw(items: list[Item], before: Model, after: Model, rooms_before: list,
           rooms_after: list, leaving: frozenset = frozenset()) -> Redrawn:
    """What to take out of the drawing and what to put in. ``leaving``: words that are erased in
    the same step, so nothing is written in their place."""
    touched = {i for i in before.elements.keys() | after.elements.keys()
               if before.elements.get(i) is not after.elements.get(i)
               and before.elements.get(i) != after.elements.get(i)}
    shapes = [m.elements[i].shape for m in (before, after) for i in touched
              if i in m.elements and m.elements[i].kind != "way"]
    page = _Page(items, before)
    for i in leaving:
        page.items.pop(i, None)
    if not shapes:
        return Redrawn([], [], [])
    zone = shapely.union_all(shapes)
    _openings(page, before, after, touched)
    _, won = _faces(page, before, after, zone, touched)
    _dimensions(page, before, after, _all_faces(before, after, touched), zone,
                1000 / before.per)
    if rooms_before:
        window = shapely.union_all([*rooms_before, *rooms_after, zone]).envelope.buffer(1)
        _rooms(page, before, rooms_before, rooms_after,
               (_whole(before, window), _whole(after, window)))
    for item in _near(page.now(), before, won.bounds) if not won.is_empty else []:
        if item.layer == OTHER and item.kind == "poly" and len(item.pts) > 1 and not item.outline:
            p = page.points(item)
            line = LineString(p)
            if line.length > 0.15 and line.intersection(won.buffer(-0.01)).length > 0.1:
                c = line.centroid
                page.notes.append(Problem("info", "Something is drawn where the wall now stands. "
                                          "Move or delete it if needed.", (c.x, c.y)))
                break
    handles = sorted({page.items[i].handle for i in page.gone if page.items[i].handle})
    return Redrawn(sorted(page.gone), list(page.new.values()), handles, page.notes)


def _whole(m: Model, window):
    return safe.union_all([e.shape for e in m.elements.values() if e.kind != "way"
                           and e.shape.intersects(window)], 0.0005)
