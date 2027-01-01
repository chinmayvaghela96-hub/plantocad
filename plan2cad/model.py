"""Shared drawing model.

Coordinates stay in the source file's own units (PDF points or DXF units) from reading
to export; ``mm_per_unit`` converts them. Nothing is rounded or moved on the way.
"""

import math
from dataclasses import dataclass, field

from . import mend  # noqa: F401  its guard has to stand before any shape is cut

Pt = tuple[float, float]

WALL, DOOR, WINDOW = "A-WALL", "A-DOOR", "A-GLAZ"
TEXT, DIMS, PATTERN, OTHER = "A-ANNO-TEXT", "A-ANNO-DIMS", "A-PATT", "A-OTHER"
LAYERS = {WALL: 7, DOOR: 30, WINDOW: 4, TEXT: 3, DIMS: 1, PATTERN: 8, OTHER: 9}

HOLE = " hole"  # after a fill colour: this outline is an opening in a larger fill


class DrawingError(Exception):
    """The file cannot be used; the message is safe to show the user."""


@dataclass
class Item:
    id: int
    kind: str  # "poly" | "arc" | "circle" | "text"
    pts: list[Pt] = field(default_factory=list)  # poly vertices; text insertion point
    closed: bool = False
    c: Pt | None = None
    r: float = 0.0
    a0: float = 0.0  # degrees, counter-clockwise from a0 to a1
    a1: float = 0.0
    text: str = ""
    h: float = 0.0
    w: float = 0.0  # text width
    rot: float = 0.0
    pen: str = ""
    dashed: bool = False
    filled: bool = False
    fill: str = ""  # colour inside, when it is filled
    src: str = ""  # layer name in the source file
    layer: str = OTHER
    sure: bool = True
    handle: str = ""  # top-level DXF entity this came from
    outline: bool = False  # text already drawn as lines, or one of those lines
    made: bool = False  # drawn by an edit here, not in the file

    def segments(self) -> list[tuple[Pt, Pt]]:
        if self.kind == "poly":
            pts = [*self.pts, self.pts[0]] if self.closed else self.pts
            return [(a, b) for a, b in zip(pts, pts[1:]) if a != b]
        if self.kind in ("arc", "circle"):
            pts = self.outline_points()
            return list(zip(pts, pts[1:]))
        return []

    def outline_points(self) -> list[Pt]:
        if self.kind in ("arc", "circle"):
            start = self.a0 if self.kind == "arc" else 0.0
            sweep = (self.a1 - self.a0) % 360 if self.kind == "arc" else 360.0
            steps = max(2, math.ceil(sweep / 7.5))
            angles = [math.radians(start + sweep * i / steps) for i in range(steps + 1)]
            return [
                (self.c[0] + self.r * math.cos(a), self.c[1] + self.r * math.sin(a))
                for a in angles
            ]
        return self.pts

    def text_center(self) -> Pt:
        a = math.radians(self.rot)
        x, y = self.pts[0]
        return (
            x + self.w / 2 * math.cos(a) - self.h / 2 * math.sin(a),
            y + self.w / 2 * math.sin(a) + self.h / 2 * math.cos(a),
        )

    def to_dict(self) -> dict:
        return {**self.__dict__, "pts": list(self.pts)}


class Items(list):
    """The lines of a drawing. After an edit ``model`` holds the walls and openings: they are then
    taken from there and not read from the lines again."""

    model = None
    cut: frozenset = frozenset()  # handles of the entities of the file that an edit changed
    key: str = ""  # the same key means the same lines: walls once read are not read again


_FAR = 1e12  # drawing units; nothing real lies further from the origin


def flaw(item: Item) -> str:
    """What makes a shape impossible, or nothing: no size, no length, numbers that are none."""
    numbers = [*(v for p in item.pts for v in p), *(item.c or ()), item.r, item.a0, item.a1,
               item.h, item.w, item.rot]
    if not all(math.isfinite(v) and abs(v) < _FAR for v in numbers):
        return "a coordinate that is not a usable number"
    if item.kind in ("arc", "circle"):
        return "" if item.c and item.r > 0 else "a circle or arc without a size"
    if item.kind == "text":
        return "" if item.pts else "a text without a place"
    if item.kind != "poly":
        return "an unknown kind of shape"
    corners = len(set(item.pts))
    if corners < 2:
        return "a line without length"
    return "a closed outline with fewer than three corners" if item.closed and corners < 3 else ""


def usable(items: list[Item]) -> list[Item]:
    """What a reader found, without the shapes that nothing can be done with. An outline that is
    flat, such as a window of no depth, stays as the line that it is."""
    out = []
    for item in items:
        if item.kind == "poly" and item.closed and len(ends := sorted(set(item.pts))) == 2:
            item.pts, item.closed, item.filled = ends, False, False
        if not flaw(item):
            out.append(item)
    return out


def item_from_dict(data: dict) -> Item:
    data = {k: v for k, v in data.items() if k in Item.__dataclass_fields__}
    data["pts"] = [(float(p[0]), float(p[1])) for p in data.get("pts", [])]
    if data.get("c"):
        data["c"] = (float(data["c"][0]), float(data["c"][1]))
    for name in ("r", "a0", "a1", "h", "w", "rot"):
        if name in data:
            data[name] = float(data[name] or 0)
    for name in ("text", "layer", "src", "pen", "handle"):
        if name in data:
            data[name] = str(data[name])
    item = Item(**data)
    if wrong := flaw(item):
        raise DrawingError(f"The drawing data is not valid: {wrong}.")
    return item


def fit_circle(points: list[Pt]) -> tuple[Pt, float, float] | None:
    """Least-squares circle: (centre, radius, worst deviation)."""
    # Plain sums instead of numpy: a page can hold 30,000 short curves of a few points.
    n = len(points)
    ox, oy = sum(p[0] for p in points) / n, sum(p[1] for p in points) / n
    q = [(x - ox, y - oy) for x, y in points]
    xx = sum(x * x for x, _ in q)
    yy = sum(y * y for _, y in q)
    xy = sum(x * y for x, y in q)
    det = xx * yy - xy * xy
    if det <= 1e-18 * (xx + yy) ** 2:  # on one line
        return None
    p = sum(x * (x * x + y * y) for x, y in q) / 2
    r = sum(y * (x * x + y * y) for x, y in q) / 2
    cx, cy = (p * yy - r * xy) / det, (r * xx - p * xy) / det
    radius = math.sqrt((xx + yy) / n + cx * cx + cy * cy)
    error = max(abs(math.hypot(x - cx, y - cy) - radius) for x, y in q)
    center = (cx + ox, cy + oy)
    return center, radius, error


def arc_angles(center: Pt, points: list[Pt]) -> tuple[float, float, float]:
    """(a0, a1, signed sweep) of an arc through ordered points; a0->a1 is CCW."""
    angles = [math.atan2(y - center[1], x - center[0]) for x, y in points]
    sweep = sum(
        (b - a + math.pi) % (2 * math.pi) - math.pi for a, b in zip(angles, angles[1:])
    )
    first, last = math.degrees(angles[0]) % 360, math.degrees(angles[-1]) % 360
    return (first, last, math.degrees(sweep)) if sweep > 0 else (last, first, math.degrees(sweep))
