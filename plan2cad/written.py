"""The written size of a room is its clear size, from the face of one wall to that of the other.

Where all four sides of a room are drawn at exactly that distance, a wall that reaches a little into
the room is wrong. And a room that always has walls all round, like a toilet or a lift, misses one
where only a line is left of it while the second face of the wall is drawn right behind.
"""

import math
import re

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box

from . import safe, shafts
from .fittings import _Faces, named_sizes

CLOSED = re.compile(
    r"\b(toilets?|toi|w\.?c|bath(room)?|shower|sh|ch|chang(e|ing)( ?room)?|lavatory|powder|"
    r"bed ?room|dress(ing)?|(fire ?|bed ?|stretcher ?)?lifts?|elevator|store( ?room)?|"
    r"elec(\.|trical)? ?r(oo)?m|class ?rooms?|lab(oratory)?|staff ?room|office|cabin|ward|"
    r"consult(ing|ation)( ?room)?)\b", re.I)
_OPEN = re.compile(r"lobby|passage|corridor|area|note|see|counter|below|above", re.I)
_INTO = 0.16  # a wall that reaches farther into the room is another wall
_DEEP = 0.24  # and one that goes along a whole side may reach in so far
_LEAST = 0.01  # the walls between cubicles are boards of 12 mm and more
_HOLLOW = re.compile(r"shaft|\bducts?\b|\bvoid|\blifts?\b|\bo\.?t\.?s\b", re.I)


def boxes(texts: list, lines: list, filled) -> list[tuple[Polygon, str]]:
    """The rooms whose four sides are drawn at the written size, with their names.

    Where a wall runs through the middle, the lines of other rooms happen to fit the size. Not
    in a shaft with its size in it: there it was made of the hatching or of the lift car.
    """
    lines = [line for line in lines if line[0] != line[1]]
    tree = shapely.STRtree([LineString(line) for line in lines])
    out = []
    for at, size, name, spot in named_sizes(texts):
        if min(size) < 0.3 or max(size) > 25:
            continue
        reach = at.buffer(max(size) + 1.0).envelope
        faces = _Faces([lines[n] for n in np.sort(tree.query(reach))], Polygon())
        hit = faces.find(at, size)
        if hit is None and spot is not None and spot is not at and spot.distance(at) <= 1.0:
            hit = faces.find(spot, size)
        if hit is None:
            continue
        x0, y0, x1, y1 = hit[0].bounds
        cover = [max((faces.cover(axis, n, low, high)
                      for n in np.flatnonzero(np.abs(faces.at[axis] - place) <= 0.006)), default=0)
                 for axis, place, low, high in ((0, x0, y0, y1), (0, x1, y0, y1),
                                                (1, y0, x0, x1), (1, y1, x0, x1))]
        middle = box(x0 + _INTO, y0 + _INTO, x1 - _INTO, y1 - _INTO) if (
            min(x1 - x0, y1 - y0) > 3 * _INTO) else hit[0].centroid
        if min(cover) >= 0.9 and (middle.intersection(filled).area <= 0.02 * hit[0].area
                                  or _hollow(hit[0], name, at, spot)):
            out.append((hit[0], name))
    return out


def _hollow(room: Polygon, name: str, at, spot) -> bool:
    return (bool(_HOLLOW.search(name)) and not _OPEN.search(name) and room.area <= 12
            and min(room.distance(p) for p in (at, spot) if p is not None) <= 0.3)


def _closed(name: str) -> bool:
    return bool(CLOSED.search(re.sub(r"\d", " ", name)) and not _OPEN.search(name))


def reaching_in(rooms: list, lines: list, filled) -> list[tuple[Polygon, Polygon | None]]:
    """Bands along the sides of the rooms that are no wall, as the wall stands behind them.

    Behind a side the second face may only be drawn: then the band was made from the wrong two
    lines, and the right wall is still to come. Unless the room is always closed, the place where
    it must come is returned too, so that the band can be put back if nothing comes there.
    """
    shapely.prepare(filled)
    drawn = shafts.Drawn(lines, [])
    out = []
    for room, name in rooms:
        always = _closed(name) or bool(shafts.NAME.search(name))
        x0, y0, x1, y1 = room.bounds
        w = min(_DEEP, (x1 - x0) / 4, (y1 - y0) / 4)
        if _HOLLOW.search(name) and not _OPEN.search(name) and room.area <= 12:
            # Nothing stands in a shaft, whatever was made of its hatching or of the lift car.
            inside = safe.intersection(room, filled, 0.0005)
            out += [(piece, None) for piece in shapely.get_parts(inside)
                    if isinstance(piece, Polygon)]
            continue
        for side, behind, axis, way in (
            (box(x0, y0, x0 + w, y1), box(x0 - 0.04, y0, x0, y1), 1, -1),
            (box(x1 - w, y0, x1, y1), box(x1, y0, x1 + 0.04, y1), 1, 1),
            (box(x0, y0, x1, y0 + w), box(x0, y0 - 0.04, x1, y0), 0, -1),
            (box(x0, y1 - w, x1, y1), box(x0, y1, x1, y1 + 0.04), 0, 1),
        ):
            part = safe.intersection(side, filled, 0.0005)
            long = side.bounds[axis + 2] - side.bounds[axis]
            if part.area < 0.004 * long:
                continue
            wait = None
            if behind.intersection(filled).area < 0.7 * behind.area:
                place = room.bounds[(1 - axis) + (2 if way > 0 else 0)]
                a, b = ((np.array([place, y0]), np.array([place, y1])) if axis else
                        (np.array([x0, place]), np.array([x1, place])))
                beyond = np.array([way, 0.0]) if axis else np.array([0.0, way])
                if drawn.beside(a, b, beyond) is None:
                    continue
                wait = None if always else behind
            # What reaches in from the sides next to this one is not measured with it.
            u0, u1 = side.bounds[axis] + w, side.bounds[axis + 2] - w
            clip = box(-1e6, u0, 1e6, u1) if axis else box(u0, -1e6, u1, 1e6)
            for piece in shapely.get_parts(part.intersection(clip)):
                if not isinstance(piece, Polygon):
                    continue
                run = piece.bounds[axis + 2] - piece.bounds[axis]
                deep = piece.bounds[3 - axis] - piece.bounds[1 - axis]
                if piece.is_empty or run < 0.6 * (u1 - u0) or deep >= w - 0.005:
                    continue
                # To the corners, as deep as here.
                b0, b1 = list(side.bounds[:2]), list(side.bounds[2:])
                if way > 0:
                    b0[1 - axis] = b1[1 - axis] - deep
                else:
                    b1[1 - axis] = b0[1 - axis] + deep
                whole = box(*b0, *b1)
                if run < 0.9 * (u1 - u0):
                    whole = whole.intersection(piece.envelope.buffer(0.001))
                band = safe.intersection(whole, filled, 0.0005)
                out += [(p, wait) for p in shapely.get_parts(band) if isinstance(p, Polygon)]
    return out


def missing(rooms: list, lines: list, doors: list, filled) -> list[Polygon]:
    """Walls round rooms that are always closed, where both their faces are drawn."""
    cells: list[Polygon] = []
    for room, name in rooms:
        if (_closed(name) or shafts.NAME.search(name)) and not any(
                c.intersection(room).area > 0.5 * min(c.area, room.area) for c in cells):
            cells.append(room)
    if not cells:
        return []
    return shafts.around(cells, shafts.Drawn(lines, []), doors, filled, least=_LEAST,
                         assume=False)[0]


_DOOR_TAG = re.compile(r"^\W*(d|sd|fd|md|ld|shd|ds|rs|gd|cd|bd|pd|sld)\W*\d*\W*$", re.I)
_WINDOW_TAG = re.compile(r"^\W*(w|v|kw|fg|sw|gw|bw)\W*\d*\W*$", re.I)
_OPEN_TAG = re.compile(r"^\W*(op?|opening|open|arch)\W*\d*\W*$", re.I)


def unfinished(rooms: list, lines: list, symbols: list, texts: list, filled
               ) -> list[tuple[str, Polygon]]:
    """("wall", "door" or "window", its outline) for the sides of rooms that stand open in the
    model although both faces of a wall are drawn there.

    ``symbols`` are ("door" or "window", its outline). What goes across from one wall to the
    next is a door or window if one is drawn or written there. Without that it is a wall only
    if the wall goes on in line at both ends, as an opening is often left without a sign.
    """
    if not rooms:
        return []
    drawn = shafts.Drawn(lines, [])
    marks = shapely.STRtree([shape for _, shape in symbols]) if symbols else None
    out: list[tuple[str, Polygon]] = []
    corners = []
    for room, name in rooms:
        near = safe.intersection(filled, room.buffer(0.5, join_style="mitre"), 0.0005)
        fat = near.buffer(0.02, join_style="mitre")
        x0, y0, x1, y1 = room.bounds
        for a, b, beyond in (((x0, y0), (x1, y0), (0, -1)), ((x1, y0), (x1, y1), (1, 0)),
                             ((x1, y1), (x0, y1), (0, 1)), ((x0, y1), (x0, y0), (-1, 0))):
            way = np.subtract(b, a) / np.hypot(*np.subtract(b, a))
            deep = np.array(beyond, dtype=float)
            # A little outside, where the wall would be.
            line = LineString([np.add(a, deep * 0.025), np.add(b, deep * 0.025)])
            for part in shapely.get_parts(line.difference(fat)):
                if part.length < 0.3:
                    continue
                p, q = (np.array(c) - deep * 0.025 for c in part.coords)
                if (q - p) @ way < 0:
                    p, q = q, p
                p, q = p - way * 0.02, q + way * 0.02  # as wide as the walls were made
                thick = drawn.beside(p, q, deep, _LEAST)
                if thick is None:
                    continue
                strip = Polygon([p, q, q + deep * thick, p + deep * thick])
                long = float((q - p) @ way)
                kind, low, high = _kind(strip, long, way, symbols, marks, texts)
                if kind is None:
                    ends = [Polygon([e, e + way * s * 0.1, e + way * s * 0.1 + deep * thick,
                                     e + deep * thick]) for e, s in ((p, -1), (q, 1))]
                    held = [near.intersection(e).area >= 0.8 * e.area for e in ends]
                    if not (all(held) and _closed(name)):
                        continue
                    kind = "wall"
                if kind == "open":
                    continue
                if any(strip.intersection(o).area > 0.3 * strip.area for _, o in out):
                    continue
                for end, side in ((p, -way), (q, way)):
                    if min(math.dist(end, c) for c in (a, b)) <= 0.03:
                        corners.append((end, side, deep, thick))
                # The jambs that are left beside a door are wall.
                cuts = [0.0, *(c for c in (low, high) if 0.005 < c < long - 0.005), long]
                for u, v in zip(cuts, cuts[1:]):
                    here = kind if low - 0.01 <= (u + v) / 2 <= high + 0.01 else "wall"
                    f, t = p + way * u, p + way * v
                    out.append((here, Polygon([f, t, t + deep * thick, f + deep * thick])))
    return out + _corners(corners, [shape for _, shape in out], filled)


def _corners(corners: list, made: list, filled) -> list[tuple[str, Polygon]]:
    """What is missing between the end of a new piece and the wall round the corner."""
    if not corners:
        return []
    near = shapely.union_all([Point(end).buffer(0.8) for end, *_ in corners])
    standing = safe.union_all([safe.intersection(filled, near, 0.0005), *made], 0.0005)
    out = []
    for end, side, deep, thick in corners:
        start = end - deep * 0.1
        cut = LineString([start, start + side * 0.4]).intersection(standing)
        for part in shapely.get_parts(cut):
            if part.length < 0.03 or part.distance(Point(start)) > 0.02:
                continue
            wide = side * (part.length + part.distance(Point(start)))
            square = Polygon([end, end + wide, end + wide + deep * thick, end + deep * thick])
            if square.intersection(standing).area < 0.9 * square.area:
                out.append(("wall", square))
    return out


def _kind(strip: Polygon, long: float, way, symbols: list, marks, texts: list
          ) -> tuple[str | None, float, float]:
    """What is drawn or written in this stretch of a wall, and from where to where."""
    along: dict = {}
    ends: dict = {}
    if marks is not None:
        origin = np.array(strip.exterior.coords[0])
        for n in marks.query(strip.buffer(0.03), predicate="intersects"):
            kind, shape = symbols[n]
            spots = (np.array(shape.envelope.exterior.coords) - origin) @ way
            low, high = max(0.0, spots.min()), min(long, spots.max())
            along[kind] = along.get(kind, 0.0) + max(0.0, high - low)
            if high > low:
                was = ends.get(kind, (long, 0.0))
                ends[kind] = min(was[0], low), max(was[1], high)
    best = max(along, key=along.get, default=None)
    if best and along[best] >= 0.5 * long:
        low, high = ends[best]
        # More than a jamb is left: the symbol is not all of what goes across.
        return best, low if low <= 0.15 else 0.0, high if high >= long - 0.15 else long
    zone, found = strip.buffer(0.35), []
    for text, at in texts:
        if zone.contains(at) and strip.buffer(0.02).envelope.distance(at) <= 0.35:
            for kind, tag in (("door", _DOOR_TAG), ("window", _WINDOW_TAG), ("open", _OPEN_TAG)):
                if tag.match(text):
                    found.append((strip.distance(at), kind))
    return min(found)[1] if found else None, 0.0, long
