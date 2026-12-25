"""The edge of a balcony is a railing or a low wall, never a wall up to the ceiling.

It is often drawn as two lines in the pen of the walls, so that a wall was made of it. The written
size of a balcony goes to its outer edge. A thin band just inside that edge is what people lean on.
"""

import re

import shapely
from shapely.geometry import LineString, Point, Polygon, box

from . import safe
from .fittings import _Faces, named_sizes

NAME = re.compile(r"\b(balcon(y|ies)|bal|sit[- ]?outs?|terrace|loggia)\b", re.I)
WIDEST = 0.12  # a thicker band is a wall,
TOLD = 0.26  # unless the plan says that it is a railing
_RAILING = re.compile(r"hand ?rail|railing|parapet|balustrade|guard ?rail", re.I)
WALL = (0.07, 0.32)  # from one face to the other
_LEAST = 0.8  # length of an edge


def _sizes(texts: list) -> list[tuple[Point, tuple[float, float]]]:
    """Where the size of a balcony is written."""
    return [(at, size) for at, size, name, spot in named_sizes(texts) if NAME.search(name)
            and abs(spot.x - at.x) <= 1.5 and abs(spot.y - at.y) <= 1.0]


def edges(texts: list, lines: list, filled, openings: list = ()
          ) -> tuple[list[Polygon], list[Polygon], list[Polygon]]:
    """What of the walls is the railing or low wall of a balcony, walls to add, and the balconies.

    Where the outer line of the edge is also the face of the wall behind it, that wall was not
    made, because its face was used up for the edge.
    """
    out: list[Polygon] = []
    more: list[Polygon] = []
    found: list[Polygon] = []
    rooms = None
    for at, size in _sizes(texts):
        a0, b0, a1, b1 = at.buffer(max(size) + 0.5).bounds
        near = [(p, q) for p, q in lines if max(p[0], q[0]) >= a0 and min(p[0], q[0]) <= a1
                and max(p[1], q[1]) >= b0 and min(p[1], q[1]) <= b1]
        faces = _Faces(near, Polygon())
        hit = faces.find(at, size)
        if hit is None:
            continue
        whole = hit[0]
        found.append(whole)
        told = any(_RAILING.search(text) and whole.distance(spot) <= 0.6 for text, spot in texts)
        w = TOLD if told else WIDEST
        band = safe.intersection(whole, filled, 0.0005)
        thick = band.buffer(-w / 2, join_style="mitre").buffer(
            w / 2 + 0.001, join_style="mitre")
        band = safe.difference(band, thick, 0.0005)
        if told:
            out += _outside(whole, filled, openings)
        if band.is_empty:
            continue
        x0, y0, x1, y1 = whole.bounds
        if rooms is None:
            free = filled.envelope.buffer(1.0, join_style="mitre").difference(filled)
            rooms = [p for p in shapely.get_parts(free) if isinstance(p, Polygon)]
            # The open air touches the border of the picture; what does not is closed in.
            rim = filled.envelope.buffer(0.9, join_style="mitre").exterior
            rooms = shapely.union_all([p for p in rooms if not p.intersects(rim)])
        for side, beyond, long, axis, face, way, low, high in (
            (box(x0, y0, x0 + w, y1), box(x0 - 0.3, y0 + w, x0 - 0.01, y1 - w), y1 - y0,
             0, x0, -1, y0, y1),
            (box(x1 - w, y0, x1, y1), box(x1 + 0.01, y0 + w, x1 + 0.3, y1 - w), y1 - y0,
             0, x1, 1, y0, y1),
            (box(x0, y0, x1, y0 + w), box(x0 + w, y0 - 0.3, x1 - w, y0 - 0.01), x1 - x0,
             1, y0, -1, x0, x1),
            (box(x0, y1 - w, x1, y1), box(x0 + w, y1 + 0.01, x1 - w, y1 + 0.3), x1 - x0,
             1, y1, 1, x0, x1),
        ):
            part = safe.intersection(band, side, 0.0005)
            if long < _LEAST or part.area < 0.02 * long:
                continue
            pieces = [p for p in shapely.get_parts(part) if isinstance(p, Polygon)
                      and p.bounds[3 - axis] - p.bounds[1 - axis] >= 0.5]
            if sum(p.bounds[3 - axis] - p.bounds[1 - axis] for p in pieces) < 0.7 * long:
                continue  # a pier or the wall of a pipe shaft, not an edge
            closing = beyond.intersection(rooms).area > 0.3 * beyond.area
            if closing and sum(p.area for p in pieces) > WIDEST * long:
                continue  # the wall of the room behind it
            behind = beyond.intersection(filled).area / beyond.area
            if behind < 0.8:
                gaps = [abs(v - face) for n, v in enumerate(faces.at[axis])
                        if WALL[0] <= (v - face) * way <= WALL[1]
                        and faces.cover(axis, n, low, high) >= 0.8]
                a, b = sorted((face, face + way * min(gaps, default=0.0)))
                ends = [box(a, low - 0.06, b, low - 0.01), box(a, high + 0.01, b, high + 0.06)]
                if axis:
                    ends = [box(e.bounds[1], a, e.bounds[3], b) for e in ends]
                goes_on = gaps and all(e.intersection(filled).area > 0.6 * e.area for e in ends)
                if gaps and (goes_on or closing) and _indoors(
                        axis, face, way, low, high, filled):
                    more.append(box(a, low, b, high) if axis == 0 else box(low, a, high, b))
                elif closing and behind < 0.12:
                    continue  # nothing but this keeps the room behind it closed
            out += pieces
    return out, more, found


def _outside(whole: Polygon, filled, openings: list) -> list[Polygon]:
    """A thin edge just outside the written size, with nothing but open air behind it.

    Where a door or window is in it, it is the wall of the room behind.
    """
    x0, y0, x1, y1 = whole.bounds
    out = []
    for axis, face, way, low, high in ((0, x0, -1, y0, y1), (0, x1, 1, y0, y1),
                                       (1, y0, -1, x0, x1), (1, y1, 1, x0, x1)):
        a, b = sorted((face, face + way * (WIDEST + 0.03)))
        strip = box(a, low, b, high) if axis == 0 else box(low, a, high, b)
        if any(o.intersection(strip).area > 0.3 * o.area for o in openings):
            continue
        pieces = [p for p in shapely.get_parts(strip.intersection(filled))
                  if isinstance(p, Polygon) and p.bounds[3 - axis] - p.bounds[1 - axis] >= 0.5
                  and p.bounds[2 + axis] - p.bounds[axis] <= WIDEST]
        run = sum(p.bounds[3 - axis] - p.bounds[1 - axis] for p in pieces)
        if high - low >= _LEAST and run >= 0.7 * (high - low) and not _indoors(
                axis, face, way, low, high, filled):
            out += pieces
    return out


def _indoors(axis: int, face: float, way: int, low: float, high: float, filled) -> bool:
    """Is there more of the building behind this side, and not the open air?"""
    met = 0
    for share in (0.2, 0.5, 0.8):
        at = low + share * (high - low)
        ends = [(face + way * 0.4, at), (face + way * 9.0, at)]
        met += LineString([p[::-1] for p in ends] if axis else ends).intersects(filled)
    return met >= 2
