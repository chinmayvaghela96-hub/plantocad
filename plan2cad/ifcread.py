"""IFC physical files to floor plans. World coordinates in metres, plan items in mm.

STEP syntax follows ISO 10303-21 (tokens, exchange structure and entity instances).
Attribute order and local axes follow the named buildingSMART IFC2X3 and IFC4
EXPRESS entities. A missing representation is never replaced with a bounding box.
"""

from __future__ import annotations

import math
import re
from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import Polygon, box

from .model import DOOR, TEXT, WALL, WINDOW, DrawingError, Item, Pt

COLUMN, STAIR = "A-COLS", "A-STAIR"  # kept through convert.build_dxf via Item.src
_LIMIT = 160_000_000
_DEPTH = 64
_BAD = "Check the IFC data for damaged values or missing references and export it again."
_LARGE = "Export a smaller part of the IFC model with simpler geometry."


class _Limit(DrawingError):
    """Resource limits always stop the import, including inside a single product."""


def _check(ok: bool, message: str = _BAD) -> None:
    if not ok:
        if message == _LARGE:
            raise _Limit(message)
        raise DrawingError(message)


def _positive(x: float) -> float:
    _check(type(x) in (int, float, np.float64) and 0 < x < 1e12)
    return float(x)


def _path(path: tuple, ref: int) -> tuple:
    _check(len(path) < _DEPTH, _LARGE)
    _check(ref not in path, "Remove cycles from the IFC model.")
    return (*path, ref)


# A quote or a comment can contain a semicolon, a reference or even ENDSEC.
_COMMENT = rb"/\*.*?\*/"
_STRING = rb"'(?:[^']++|'')*+'"
_SPACE = rb"(?:\s++|" + _COMMENT + rb")*+"
_HEAD = re.compile(
    _SPACE
    + rb"#([0-9]{1,12})"
    + _SPACE
    + rb"="
    + _SPACE
    + rb"([a-zA-Z_][a-zA-Z_0-9]{0,99})"
    + _SPACE
    + rb"\(",
    re.S,
)
_END = re.compile(
    rb"(?:[^;'/\x00-\x08\x0b\x0e-\x1f]++|" + _COMMENT + rb"|" + _STRING + rb")*+;", re.S
)
_TOKEN = re.compile(
    _SPACE + rb"(" + _STRING + rb"|#[0-9]{1,12}|\.[A-Za-z0-9_]+\.|"
    rb"[+-]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?|[A-Za-z_]\w*|[(),$*])",
    re.S,
)
_ESCAPE = re.compile(
    rb"\\(?:\\|X\\([a-fA-F0-9]{2})|X([24])\\([a-fA-F0-9]++)\\X0\\"
    rb"|S\\(.)|P([A-I])\\)",
    re.S,
)


def _text(raw: bytes) -> str:
    raw = raw[1:-1].replace(b"''", b"'")
    page, start, out = 1, 0, []
    while (i := raw.find(b"\\", start)) >= 0:
        out.append(raw[start:i].decode())
        m = _ESCAPE.match(raw, i)
        _check(m is not None)
        byte, size, digits, high, change = m.groups()
        if change:
            page = change[0] - 64
        elif high:
            out.append(bytes([128 + high[0]]).decode(f"iso8859-{page}"))
        elif size:
            data = bytes.fromhex(digits.decode())
            out.append(data.decode("utf-16-be" if size == b"2" else "utf-32-be"))
        elif byte:
            out.append(chr(int(byte, 16)))
        else:
            out.append("\\")
        start = m.end()
    out.append(raw[start:].decode())
    return "".join(out)


class _Ref(int):
    pass


class _Entity(NamedTuple):
    kind: str
    args: tuple


def _parse(raw: bytes) -> tuple:
    pos = count = 0

    def token() -> bytes:
        nonlocal pos, count
        m = _TOKEN.match(raw, pos)
        _check(m is not None)
        pos = m.end()
        count += 1
        _check(count < 2_000_000, _LARGE)
        return m[1]

    def group(depth: int) -> tuple:
        _check(depth < _DEPTH, _LARGE)
        items = []
        part = token()
        if part == b")":
            return ()
        while True:
            first = part[:1]
            if part == b"(":
                value = group(depth + 1)
            elif first == b"#":
                value = _Ref(part[1:])
            elif first == b"'":
                value = _text(part)
            elif part in (b"$", b"*"):
                value = None
            elif first == b"." and part.endswith(b"."):
                value = part[1:-1].decode().upper()
            elif first.isalpha():
                _check(token() == b"(")
                value = _Entity(part.decode().upper(), group(depth + 1))
            else:
                _check(len(part) <= 100)
                value = float(part)
                _check(math.isfinite(value) and abs(value) <= 1e15)
            items.append(value)
            sep = token()
            if sep == b")":
                return tuple(items)
            _check(sep == b",")
            part = token()

    result = group(0)
    _check(re.fullmatch(_SPACE, raw[pos:], re.S) is not None)
    return result


class _File:
    """Index byte offsets once. Decode arguments on demand, with a bounded cache."""

    def __init__(self, data: bytes):
        _check(
            isinstance(data, bytes) and 0 < len(data) <= _LIMIT,
            "Choose a non-empty IFC physical file up to 160 MB.",
        )
        _check(b"\x00" not in data)
        self.data = data
        self.offsets: dict[int, int] = {}
        self.starts = array("I")
        self.ends = array("I")
        self.types = array("I")
        self.ids: dict[str, array] = defaultdict(lambda: array("Q"))
        self.cache: dict[int, _Entity] = {}
        self.work = 0
        self.bytes_left = 4 * _LIMIT
        pos = 3 if data.startswith(b"\xef\xbb\xbf") else 0

        def statement() -> bytes:
            nonlocal pos
            end = _END.match(data, pos)
            _check(end is not None and end.end() - pos < 1_000_000)
            pos = end.end()
            return re.sub(
                _STRING + rb"|" + _COMMENT,
                lambda m: m[0] if m[0].startswith(b"'") else b" ",
                end[0][:-1],
                flags=re.S,
            ).strip()

        _check(
            statement().upper() == b"ISO-10303-21" and statement().upper() == b"HEADER",
            "Choose an IFC STEP file beginning with ISO-10303-21.",
        )
        self.schema = ""
        while (row := statement()).upper() != b"ENDSEC":
            if m := re.match(rb"FILE_SCHEMA\s*\(", row, re.I):
                self.schema = _parse(row[m.end() :])[0][0].upper()
        _check(
            re.fullmatch(r"IFC(?:2X3|4|4X3)(?:_\w+)?", self.schema),
            "Export the model as IFC2X3, IFC4 or IFC4X3.",
        )
        _check(statement().upper() == b"DATA")
        types: dict[bytes, int] = {}
        while m := _HEAD.match(data, pos):
            ref = int(m[1])
            _check(ref > 0 and ref not in self.offsets)
            _check(len(self.offsets) < 4_000_000, _LARGE)
            end = _END.match(data, m.end())
            _check(end is not None)
            pos = end.end()
            _check(pos - m.end() <= 24_000_000, _LARGE)
            key = m[2].upper()
            if key not in types:
                _check(len(types) < 10000, _LARGE)
                types[key] = len(types)
                self.ids[key.decode()] = array("Q")
            self.ids[key.decode()].append(ref)
            self.offsets[ref] = len(self.ends)
            self.starts.append(m.end())
            self.ends.append(pos - 1)
            self.types.append(types[key])
        self.names = tuple(self.ids)
        _check(
            self.offsets
            and statement().upper() == b"ENDSEC"
            and statement().upper() == b"END-ISO-10303-21"
            and re.fullmatch(_SPACE, data[pos:], re.S) is not None
        )

    def __call__(self, ref: int, kind: str = "") -> _Entity:
        _check(isinstance(ref, _Ref))
        self.work += 1
        _check(self.work <= 12_000_000, _LARGE)
        if ref not in self.cache:
            i = self.offsets[ref]
            start, end = self.starts[i], self.ends[i]
            self.bytes_left -= end - start
            _check(self.bytes_left >= 0, _LARGE)
            record = _Entity(self.names[self.types[i]], _parse(self.data[start:end]))
            if end - start < 1024:
                if len(self.cache) >= 8192:
                    self.cache.clear()
                self.cache[ref] = record
        else:
            record = self.cache[ref]
        _check(not kind or record.kind == kind)
        return record

    def rows(self, *kinds: str):
        for kind in kinds:
            for n in self.ids.get(kind, ()):
                ref = _Ref(n)
                yield ref, self(ref).args


# A body is either an upright prism or a set of planar faces. Keep the common
# prism case small, and intersect the actual edges for inclined or faceted work.
def _parts(shape):
    return [p for p in shapely.get_parts(shape) if p.geom_type == "Polygon" and p.area > 0]


def _union(parts):
    return shapely.union_all(parts) if len(parts) != 1 else parts[0]


def _polygon(shell, holes=()) -> Polygon:
    p = Polygon(shell, holes)
    _check(p.is_valid and p.area > 0, "Check the IFC model for broken or empty outlines.")
    return p


def _unit(v):
    size = np.linalg.norm(v)
    _check(math.isfinite(size) and size > 1e-14)
    return np.array(v) / size


def _points(matrix: np.ndarray, coords) -> np.ndarray:
    p = np.asarray(coords, dtype=float)
    n = p.shape[-1]
    _check(n in (2, 3))
    result = p @ matrix[:3, :n].T + matrix[:3, 3]
    _check(np.max(np.abs(result)) < 1e10)
    return result


def _plane(x, y, z, origin) -> np.ndarray:
    m = np.eye(4)
    m[:3] = np.column_stack((x, y, z, origin))
    return m


def _section(faces: list, z: float, vertices=None):
    """Join even-odd intervals of each face, including concavities and holes."""
    lines = []
    for face in faces:
        hits = []
        for ring in face:
            a = ring[-1]
            for b in ring:
                if (a[2] <= z) != (b[2] <= z):
                    hits.append(a[:2] + (b[:2] - a[:2]) * ((z - a[2]) / (b[2] - a[2])))
                a = b
        if len(hits) > 2:
            axis = np.ptp(hits, axis=0).argmax()
            hits.sort(key=lambda p: p[axis])
        lines.extend(zip(hits[::2], hits[1::2]))
    if not lines:
        return Polygon()
    rounded = np.round(lines, 9)
    if vertices is not None:
        for key, point in zip(rounded.reshape(-1, 2), np.asarray(lines).reshape(-1, 2)):
            vertices[tuple(key)] = point
    edges = shapely.linestrings(rounded)
    return shapely.build_area(shapely.multilinestrings(edges))


@dataclass
class _Body:
    footprint: object
    low: float
    high: float
    faces: list = field(default_factory=list)
    closed: bool = True

    def cut(self, z: float):
        if not self.low <= z < self.high:
            return Polygon()
        return _section(self.faces, z) if self.faces else self.footprint

    def levels(self) -> set[float]:
        if self.faces:
            return {z for face in self.faces for r in face for z in r[:, 2]}
        return {self.low, self.high}

    def shell(self) -> list:
        if self.faces:
            return self.faces
        return [
            f
            for p in _parts(self.footprint)
            for f in _sides(p, np.eye(4), np.array([0, 0, self.low]), np.array([0, 0, self.high]))
        ]


def _sides(p, matrix, low, high):
    rings = [np.array(r.coords)[:-1] for r in (p.exterior, *p.interiors)]
    base = [_points(matrix, r) + low for r in rings]
    top = [_points(matrix, r) + high for r in rings]
    yield base
    yield top
    for a, b in zip(base, top):
        for i in range(len(a)):
            yield [np.array([a[i - 1], a[i], b[i], b[i - 1]])]


def _mesh(faces: list, closed=True, tolerance=1e-9) -> _Body:
    _check(len(faces) <= 200000, _LARGE)
    _check(bool(faces))
    projection, edges = [], Counter()
    low, high = math.inf, -math.inf
    for face in faces:
        for ring in face:
            _check(len(ring) >= 3)
            low, high = min(low, ring[:, 2].min()), max(high, ring[:, 2].max())
            if closed:
                points = list(map(tuple, ring))
                edges.update(
                    (min(a, b), max(a, b))
                    for a, b in zip(points, points[1:] + points[:1])
                    if a != b
                )
        # Vertical IfcFace loops can fold back on themselves in XY. Test their
        # projected width, not area (roundoff grows with the length of the wall).
        xy = face[0][:, :2]
        p = Polygon(xy, [r[:, :2] for r in face[1:]])
        if not p.is_valid:
            spans = xy - xy[0]
            x, y = spans[np.argmax(np.sum(spans**2, axis=1))]
            if np.max(abs(spans @ [-y, x])) <= tolerance * math.hypot(x, y):
                continue
            raise _Unknown("Invalid projected face")
        if p.area > 1e-15:
            projection.append(p)
    return _Body(
        _union(projection),
        float(low),
        float(high),
        faces,
        closed and all(n == 2 for n in edges.values()),
    )


def _sweep(p: Polygon, matrix, delta) -> _Body:
    if np.max(np.abs(matrix[2, :2])) < 1e-12 and np.max(np.abs(delta[:2])) < 1e-12:
        coeff = [*matrix[0, :2], *matrix[1, :2], *matrix[:2, 3]]
        shape = affinity.affine_transform(p, coeff)
        low, high = sorted((matrix[2, 3], matrix[2, 3] + delta[2]))
        _check(low < high and shape.is_valid and max(map(abs, shape.bounds)) < 1e10)
        return _Body(shape, low, high)
    return _mesh(list(_sides(p, matrix, np.zeros(3), delta)))


def _triangles(face):
    """Triangulate in the face's own plane, never its plan projection."""
    ring = face[0]
    if len(ring) == 3 and len(face) == 1:
        yield ring
        return
    o = ring[0]
    z = _unit(np.cross(ring - o, np.roll(ring, -1, axis=0) - o).sum(axis=0))
    x = _unit(ring[1] - o)
    basis = np.array([x, np.cross(z, x)])
    outer, *holes = [(r - o) @ basis.T for r in face]
    p = _polygon(outer, holes)
    for t in shapely.get_parts(shapely.constrained_delaunay_triangles(p)):
        yield o + np.array(t.exterior.coords)[:3] @ basis


def _clip(body: _Body, point, normal) -> list[_Body]:
    """Keep the positive side. Close the new face in coordinates of the cutting plane."""
    z = _unit(normal)
    x = _unit(np.cross(z, np.eye(3)[abs(z).argmin()]))
    basis = np.array([x, np.cross(z, x), z])
    local = [[(r - point) @ basis.T for r in face] for face in body.shell()]
    distances = np.concatenate([r[:, 2] for face in local for r in face])
    if min(distances) >= -1e-10:
        return [body]
    if max(distances) <= 1e-10:
        return []
    kept = []
    for face in local:
        for ring in face:
            ring[abs(ring[:, 2]) < 1e-10, 2] = 0
        if all(np.min(r[:, 2]) >= 0 for r in face):
            kept.append([r @ basis + point for r in face])
            continue
        if all(np.max(r[:, 2]) <= 0 for r in face):
            continue
        for tri in _triangles(face):
            tri[abs(tri[:, 2]) < 1e-10, 2] = 0
            part = []
            a = tri[-1]
            for b in tri:
                if a[2] * b[2] < 0:
                    part.append(a + (b - a) * (a[2] / (a[2] - b[2])))
                if b[2] >= 0:
                    part.append(b)
                a = b
            if len(part) >= 3:
                ring = np.array(part)
                if np.linalg.norm(np.cross(ring[1] - ring[0], ring[-1] - ring[0])) > 1e-15:
                    kept.append([ring @ basis + point])
    vertices = {}
    cap = _section(local, 0, vertices)
    _check(not body.closed or not cap.is_empty, "Cannot close the cut face.")
    for p in _parts(cap):
        kept.append(
            [
                np.array([vertices[q] for q in r.coords[:-1]]) @ basis[:2] + point
                for r in (p.exterior, *p.interiors)
            ]
        )
    result = _mesh(kept, closed=False)
    result.closed = body.closed and not cap.is_empty
    return [result]


def _convex_parts(mask):
    """Disjoint convex cells of a possibly concave extrusion boundary."""
    for p in _parts(mask):
        if p.equals(p.convex_hull):
            yield p
        else:
            yield from _parts(shapely.constrained_delaunay_triangles(p))


def _side_planes(p, frame):
    # The polygon bounds an infinite prism along Position.Z, not the base normal.
    dual = np.linalg.inv(frame[:3, :3]).T
    ring = np.array(shapely.orient_polygons(p).exterior.coords)
    for a, b in zip(ring, ring[1:]):
        dx, dy = b - a
        if dx or dy:
            yield _points(frame, a), dual @ [-dy, dx, 0]


@dataclass
class Object:
    global_id: str
    name: str


@dataclass
class Site(Object):
    latitude: float | None
    longitude: float | None
    north: Pt | None


@dataclass
class Layer:
    name: str
    thickness: float


@dataclass
class Element(Object):
    """Gross projection and net horizontal sections. Sill is relative to the storey."""

    kind: str
    footprint: object
    bottom: float
    height: float | None
    axis: tuple[Pt, ...] = ()
    thickness: float | None = None
    layers: list[Layer] = field(default_factory=list)
    width: float | None = None
    sill: float | None = None
    host: str = ""
    operation: str = ""
    opening_id: str = ""
    filled_by: str = ""
    long_name: str = ""
    openings: list[Element] = field(default_factory=list)
    parts: list[Element] = field(default_factory=list)
    issue: str = ""
    uncut_above: float | None = None
    _bodies: list[_Body] = field(default_factory=list, repr=False)
    _direction: Pt = field(default=(1.0, 0.0), repr=False)

    @property
    def outline(self):
        return self.footprint

    @property
    def area(self) -> float:
        return self.footprint.area

    def section(self, z: float):
        """Cut at an absolute elevation in metres, excluding related voids."""
        _check(isinstance(z, (int, float)) and -1e10 < z < 1e10)
        if self.uncut_above is not None and z >= self.uncut_above:
            return Polygon()
        area = _union([b.cut(z) for b in self._bodies])
        if self.openings:
            area = area.difference(_union([o.section(z) for o in self.openings]))
        return area

    @property
    def volume(self) -> float | None:
        """Net cubic metres. Open shells and missing geometry have no known volume."""
        bodies = self._bodies + [b for o in self.openings for b in o._bodies]
        if self.uncut_above is not None or not self._bodies or not all(b.closed for b in bodies):
            return None
        if len(bodies) == 1 and not bodies[0].faces:
            return self.area * (bodies[0].high - bodies[0].low)
        heights = sorted({z for b in bodies for z in b.levels()})
        _check(len(heights) * sum(1 + len(b.faces) for b in bodies) < 5_000_000, _LARGE)
        # A polyhedron's section area is quadratic between vertex levels.
        # Two-point Gauss-Legendre integration avoids sampling a horizontal face.
        total = 0.0
        for a, b in zip(heights, heights[1:]):
            mid, half = (a + b) / 2, (b - a) / 2
            if half > 1e-12:
                total += half * sum(
                    self.section(mid + s * half / math.sqrt(3)).area for s in (-1, 1)
                )
        return total


@dataclass
class Storey(Object):
    elevation: float
    building: str = ""
    walls: list[Element] = field(default_factory=list)
    doors: list[Element] = field(default_factory=list)
    windows: list[Element] = field(default_factory=list)
    columns: list[Element] = field(default_factory=list)
    beams: list[Element] = field(default_factory=list)
    slabs: list[Element] = field(default_factory=list)
    stairs: list[Element] = field(default_factory=list)
    spaces: list[Element] = field(default_factory=list)
    openings: list[Element] = field(default_factory=list)
    curtain_walls: list[Element] = field(default_factory=list)


@dataclass
class Building(Object):
    schema: str
    unit: float
    project: Object
    sites: list[Site]
    buildings: list[Object]
    storeys: list[Storey]
    unsupported: Counter
    notes: list[str]
    skipped: Counter = field(default_factory=Counter)

    @property
    def site(self) -> Site | None:
        return self.sites[0] if self.sites else None


class _Unknown(Exception):
    """Omit the unsupported representation, retaining its product and the reason."""


_SHAPE_ERRORS = (
    _Unknown,
    DrawingError,
    ArithmeticError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    shapely.errors.ShapelyError,
    np.linalg.LinAlgError,
)


def _reason(exc: Exception, kind: str) -> str:
    if isinstance(exc, _Limit):
        raise exc
    if isinstance(exc, _Unknown):
        return str(exc)
    if isinstance(exc, KeyError):
        return kind + " (missing reference)"
    if isinstance(exc, DrawingError) and str(exc) != _BAD:
        return kind + " (" + str(exc) + ")"
    return kind + " (invalid geometry)"


# IfcSIPrefix, powers of ten relative to the unprefixed SI unit.
_PREFIX = dict(
    zip(
        "EXA PETA TERA GIGA MEGA KILO HECTO DECA DECI CENTI MILLI MICRO NANO "
        "PICO FEMTO ATTO".split(),
        (18, 15, 12, 9, 6, 3, 2, 1, -1, -2, -3, -6, -9, -12, -15, -18),
    )
)


def _value(v):
    return v.args[0] if isinstance(v, _Entity) else v


def _at(values, i, default=None):
    return values[i] if len(values) > i and values[i] is not None else default


def _unit_size(f: _File, ref, base, path=()) -> float:
    path = _path(path, ref)
    kind, a = f(ref)
    if kind == "IFCSIUNIT" and a[3] == base:
        return 10.0 ** (_PREFIX[a[2]] if a[2] else 0)
    if kind == "IFCCONVERSIONBASEDUNIT":
        factor, unit = f(a[3], "IFCMEASUREWITHUNIT").args
        return _positive(_value(factor)) * _unit_size(f, unit, base, path)
    raise DrawingError("Export the IFC model with SI or conversion-based units.")


def _angle(dms, limit):
    if dms is None:
        return None
    _check(
        len(dms) in (3, 4)
        and abs(dms[1]) < 60
        and abs(dms[2]) < 60
        and abs(_at(dms, 3, 0)) < 1e6
        and min(dms) * max(dms) >= 0
    )
    angle = sum(a / b for a, b in zip(dms, (1, 60, 3600, 3600000000)))
    _check(abs(angle) <= limit)
    return angle


def _index(i, points):
    _check(type(i) is float and i.is_integer() and 1 <= i <= len(points))
    return points[int(i) - 1]


def _section_profile(kind: str, a: tuple) -> Polygon:
    """IfcParameterizedProfileDef subtypes in their own centred x,y axes."""
    if kind in ("IFCRECTANGLEPROFILEDEF", "IFCRECTANGLEHOLLOWPROFILEDEF"):
        x, y = _positive(a[3]) / 2, _positive(a[4]) / 2
        outer = box(-x, -y, x, y)
        if kind == "IFCRECTANGLEPROFILEDEF":
            return outer
        t = _positive(a[5])
        _check(t < min(x, y))
        return outer.difference(box(t - x, t - y, x - t, y - t))
    if kind not in (
        "IFCISHAPEPROFILEDEF",
        "IFCLSHAPEPROFILEDEF",
        "IFCTSHAPEPROFILEDEF",
        "IFCUSHAPEPROFILEDEF",
        "IFCCSHAPEPROFILEDEF",
    ):
        raise _Unknown(kind)
    h, w, t = _positive(a[3]), _positive(_at(a, 4, a[3])), _positive(a[5])
    if kind == "IFCISHAPEPROFILEDEF":
        w, h = h, w
    x, y = w / 2, h / 2
    _check(t < min(w, h))
    if kind == "IFCLSHAPEPROFILEDEF":
        return box(-x, -y, x, y).difference(box(t - x, t - y, x, y))
    if kind == "IFCCSHAPEPROFILEDEF":
        lip = _positive(a[6])
        _check(t <= lip < y and t < x)
        return _union(
            [
                box(-x, -y, t - x, y),
                box(-x, -y, x, t - y),
                box(-x, y - t, x, y),
                box(x - t, -y, x, lip - y),
                box(x - t, y - lip, x, y),
            ]
        )
    flange = _positive(a[6])
    _check(flange < h)
    top = box(-x, y - flange, x, y)
    web = box(-t / 2, -y, t / 2, y)
    if kind == "IFCTSHAPEPROFILEDEF":
        return top.union(web)
    _check(flange < y)
    if kind == "IFCUSHAPEPROFILEDEF":
        web = box(-x, -y, t - x, y)
    return _union([top, web, box(-x, -y, x, flange - y)])


class _Geometry:
    def __init__(self, f: _File, project: tuple, chord: float, default_unit: float):
        self.f = f
        self.chord = chord
        self.notes: list[str] = []
        self.unsupported = Counter()
        self.skipped = Counter()
        self.omitted = Counter()
        self.tolerance = 1e-6
        self.implicit = 0
        self.scale, self.radian = default_unit, 1.0
        self.north = None
        self.places = {}
        self.remaining = 4_000_000
        if _at(project, 8):
            units = f(project[8], "IFCUNITASSIGNMENT").args[0]
            length = False
            for u in units:
                kind, a = f(u)
                if kind == "IFCMONETARYUNIT":
                    continue
                if a[1] == "LENGTHUNIT":
                    _check(not length)
                    length = True
                    self.scale = _positive(_unit_size(f, u, "METRE"))
                if a[1] == "PLANEANGLEUNIT":
                    self.radian = _positive(_unit_size(f, u, "RADIAN"))
            _check(length, "Specify a length unit in the IFC project.")
        else:
            self.notes.append(f"No units supplied. Assumed {default_unit:g} m per file unit.")
        for context in _at(project, 7, ()):
            kind, a = f(context)
            if kind == "IFCGEOMETRICREPRESENTATIONCONTEXT" and _at(a, 5):
                self.north = tuple(self.vector(a[5])[:2])
                break
        self.world = np.diag([self.scale] * 3 + [1.0])

    def precision(self, context, path=()) -> float:
        if context:
            kind, a = self.f(context)
            if kind == "IFCGEOMETRICREPRESENTATIONSUBCONTEXT":
                return self.precision(a[6], _path(path, context))
            if kind == "IFCGEOMETRICREPRESENTATIONCONTEXT" and _at(a, 3):
                return _positive(a[3]) * self.scale
        return 1e-6

    def spend(self, n: int) -> None:
        self.remaining -= n
        _check(self.remaining >= 0, _LARGE)

    def point(self, ref) -> np.ndarray:
        q = self.f(ref, "IFCCARTESIANPOINT").args[0]
        _check(len(q) in (2, 3) and all(type(v) is float for v in q))
        return np.array((*q, 0.0) if len(q) == 2 else q, dtype=float)

    def vector(self, ref, default=None) -> np.ndarray:
        if not ref:
            return np.array(default, float)
        q = self.f(ref, "IFCDIRECTION").args[0]
        _check(len(q) in (2, 3) and all(type(v) is float for v in q))
        return _unit((*q, 0.0) if len(q) == 2 else q)

    def axis(self, ref) -> np.ndarray:
        if ref is None:
            return np.eye(4)
        kind, a = self.f(ref)
        if kind == "IFCAXIS2PLACEMENT3D":
            z = self.vector(a[1], (0, 0, 1))
            x = self.vector(a[2], (0, 1, 0) if abs(z[0]) == 1 else (1, 0, 0))
        elif kind == "IFCAXIS2PLACEMENT2D":
            z = np.array([0.0, 0.0, 1.0])
            x = self.vector(a[1], (1, 0, 0))
        else:
            raise _Unknown(kind)
        y = _unit(np.cross(z, x))
        return _plane(np.cross(y, z), y, z, self.point(a[0]))

    def place(self, ref, path=()) -> np.ndarray:
        if ref is None:
            return self.world
        if ref not in self.places:
            path = _path(path, ref)
            kind, a = self.f(ref)
            if kind != "IFCLOCALPLACEMENT":
                raise _Unknown(kind)
            m = self.place(a[0], path) @ self.axis(a[1])
            _check(np.max(abs(m)) < 1e10)
            self.places[ref] = m
        return self.places[ref]

    def mapping(self, ref) -> np.ndarray:
        kind, a = self.f(ref)
        base = "IFCCARTESIANTRANSFORMATIONOPERATOR"
        three = kind in (base + "3D", base + "3DNONUNIFORM")
        if not three and kind not in (base + "2D", base + "2DNONUNIFORM"):
            raise _Unknown(kind)
        z = self.vector(a[4] if three else None, (0, 0, 1))
        x = self.vector(a[0], (0, 1, 0) if abs(z[0]) == 1 else (1, 0, 0))
        y = _unit(np.cross(z, x))
        x = np.cross(y, z)
        if a[1] and self.vector(a[1]) @ y < 0:
            y = -y
        sx = _positive(_at(a, 3, 1.0))
        sy = _positive(_at(a, 5 if three else 4, sx))
        sz = _positive(_at(a, 6, sx)) if three else 1.0
        return _plane(x * sx, y * sy, z * sz, self.point(a[2]))

    def arc(self, centre, radius, start, sweep) -> np.ndarray:
        # Bound sagitta by chord (metres) and angular step by one degree.
        r = _positive(radius)
        step = min(math.pi / 180, math.sqrt(8 * self.chord / (r * self.scale)))
        count = math.ceil(abs(sweep) / step)
        _check(count <= 100000, _LARGE)
        _check(count > 0)
        self.spend(count)
        angles = np.linspace(start, start + sweep, count + 1)
        return centre + r * np.column_stack((np.cos(angles), np.sin(angles)))

    def circle(self, ref, trim=None) -> np.ndarray:
        placement, r = self.f(ref, "IFCCIRCLE").args
        m = self.axis(placement)
        if np.linalg.norm(m[2, :2]) > 1e-12:
            raise _Unknown("IFCCIRCLE (inclined profile)")
        start, sweep = 0.0, math.tau
        if trim:

            def parameter(values):
                for v in values:
                    if isinstance(v, _Ref):
                        x, y, _ = m[:3, :3].T @ (self.point(v) - m[:3, 3])
                        return math.atan2(y, x)
                    if isinstance(v, _Entity):
                        return _value(v) * self.radian
                raise _Unknown("IFCTRIMMEDCURVE")

            start, end = parameter(trim[1]), parameter(trim[2])
            sign = 1 if trim[3] == "T" else -1
            sweep = sign * ((sign * (end - start)) % math.tau or math.tau)
        return _points(m, self.arc(np.zeros(2), r, start, sweep))[:, :2]

    def curve(self, ref, path=()) -> np.ndarray:
        path = _path(path, ref)
        kind, a = self.f(ref)
        if kind == "IFCPOLYLINE":
            self.spend(len(a[0]))
            points = np.array([self.point(p) for p in a[0]])
            if np.ptp(points[:, 2]) * self.scale > self.tolerance:
                raise _Unknown(kind + " (non-planar)")
            return points[:, :2]
        if kind == "IFCCIRCLE":
            return self.circle(ref)
        if kind == "IFCTRIMMEDCURVE":
            base, args = self.f(a[0])
            if base == "IFCCIRCLE":
                return self.circle(a[0], a)
            if base == "IFCLINE":
                d, length = self.f(args[1], "IFCVECTOR").args
                delta = self.vector(d) * length
                o = self.point(args[0])
                return np.array(
                    [
                        (self.point(v) if isinstance(v, _Ref) else o + _value(v) * delta)
                        for v in (a[1][0], a[2][0])
                    ]
                )[:, :2]
            raise _Unknown(base)
        segments = []
        if kind == "IFCCOMPOSITECURVE":
            for s in a[0]:
                _, same, parent = self.f(s, "IFCCOMPOSITECURVESEGMENT").args
                p = self.curve(parent, path)
                segments.append(p if same == "T" else p[::-1])
        elif kind == "IFCINDEXEDPOLYCURVE":
            table = self.f(a[0]).args[0]
            self.spend(len(table))
            if len(table[0]) == 3 and np.ptp(np.array(table)[:, 2]) * self.scale > self.tolerance:
                raise _Unknown(kind + " (non-planar)")
            if not a[1]:
                return np.array(table)[:, :2]
            for name, indices in a[1]:
                self.spend(len(indices[0]))
                p = np.array([_index(i, table) for i in indices[0]])[:, :2]
                if name == "IFCARCINDEX":
                    u, v, w = p
                    q = p[1:] - u
                    c = u + np.linalg.solve(2 * q, (q * q).sum(axis=1))
                    start, mid, end = np.arctan2(*(p - c).T[::-1])
                    sweep = (end - start) % math.tau
                    if (mid - start) % math.tau > sweep:
                        sweep -= math.tau
                    p = self.arc(c, np.linalg.norm(u - c), start, sweep)
                elif name != "IFCLINEINDEX":
                    raise _Unknown(name)
                segments.append(p)
        else:
            raise _Unknown(kind)
        for p, q in zip(segments, segments[1:]):
            _check(math.dist(p[-1], q[0]) * self.scale <= self.tolerance)
        return np.concatenate([segments[0], *(p[1:] for p in segments[1:])])

    def ring(self, ref) -> np.ndarray:
        p = self.curve(ref)
        _check(len(p) >= 3)
        if math.dist(p[0], p[-1]) * self.scale <= self.tolerance:
            _check(len(p) >= 4)
            return p[:-1]
        # Some exporters omit the last straight edge in a closed profile.
        # Never close axes or bridge a broken chain of composite segments.
        kind, a = self.f(ref)
        if kind == "IFCPOLYLINE" or (
            kind == "IFCINDEXEDPOLYCURVE"
            and (not a[1] or all(s.kind == "IFCLINEINDEX" for s in a[1]))
        ):
            self.implicit += 1
            return p
        raise _Unknown(kind + " (open profile)")

    def profile(self, ref) -> tuple[Polygon, np.ndarray]:
        kind, a = self.f(ref)
        if kind in ("IFCARBITRARYCLOSEDPROFILEDEF", "IFCARBITRARYPROFILEDEFWITHVOIDS"):
            holes = [self.ring(r) for r in a[3]] if kind.endswith("VOIDS") else []
            return _polygon(self.ring(a[2]), holes), np.eye(4)
        if kind == "IFCCIRCLEPROFILEDEF":
            p = _polygon(self.arc(np.zeros(2), a[3], 0, math.tau)[:-1])
        else:
            p = _section_profile(kind, a)
            end = {"IFCRECTANGLEHOLLOWPROFILEDEF": 6, "IFCLSHAPEPROFILEDEF": 6}.get(kind, 7)
            if any(a[end:]):
                raise _Unknown(kind + " (rounded or sloping edges)")
        return p, self.axis(a[2])

    def mesh(self, kind, a, matrix) -> _Body:
        faces = []
        if kind in ("IFCTRIANGULATEDFACESET", "IFCPOLYGONALFACESET"):
            points = self.f(a[0], "IFCCARTESIANPOINTLIST3D").args[0]
            self.spend(len(points))
            xyz = _points(matrix, points)
            tri = kind == "IFCTRIANGULATEDFACESET"
            mapping = _at(a, 4 if tri else 3)

            def ring(indices):
                self.spend(len(indices))
                return np.array(
                    [_index(_index(i, mapping) if mapping else i, xyz) for i in indices]
                )

            for face in a[3 if tri else 2]:
                if tri:
                    _check(len(face) == 3)
                    faces.append([ring(face)])
                else:
                    name, args = self.f(face)
                    if name not in ("IFCINDEXEDPOLYGONALFACE", "IFCINDEXEDPOLYGONALFACEWITHVOIDS"):
                        raise _Unknown(name)
                    faces.append([ring(args[0]), *[ring(r) for r in _at(args, 1, ())]])
            return _mesh(faces, a[2 if tri else 1] != "F", self.tolerance)
        sets = a[0] if kind == "IFCFACEBASEDSURFACEMODEL" else (a[0],)
        for shell in sets:
            for face in self.f(shell).args[0]:
                rings = []
                for bound in self.f(face, "IFCFACE").args[0]:
                    name, (loop, same) = self.f(bound)
                    curve, (refs,) = self.f(loop)
                    if curve != "IFCPOLYLOOP":
                        raise _Unknown(curve)
                    self.spend(len(refs))
                    p = _points(matrix, [self.point(q) for q in refs])
                    rings.insert(
                        0 if name == "IFCFACEOUTERBOUND" else len(rings),
                        p if same == "T" else p[::-1],
                    )
                faces.append(rings)
        return _mesh(faces, tolerance=self.tolerance)

    def half_space(self, a, matrix):
        surface, plane = self.f(a[0])
        if surface != "IFCPLANE":
            raise _Unknown(surface)
        frame = matrix @ self.axis(plane[0])
        _check(a[1] in ("T", "F"))
        # AgreementFlag true means the normal points OUT of the half-space.
        inward = np.linalg.inv(frame)[2, :3] * (-1 if a[1] == "T" else 1)
        return frame[:3, 3], _unit(inward)

    def clip(self, body, point, normal) -> list[_Body]:
        size = (
            sum(len(r) for face in body.faces for r in face)
            if body.faces
            else 8 * shapely.get_num_coordinates(body.footprint)
        )
        self.spend(size)
        if not body.faces and np.linalg.norm(normal[:2]) < 1e-12:
            lo, hi = body.low, body.high
            if normal[2] > 0:
                lo = max(lo, point[2])
            else:
                hi = min(hi, point[2])
            return [_Body(body.footprint, lo, hi)] if lo < hi else []
        return _clip(body, point, normal)

    def partition(self, bodies, planes, subtract):
        """Peel off disjoint outside pieces, passing the inside to the next plane."""
        outside = []
        for index, (point, normal) in enumerate(planes):
            if not bodies:
                break
            normal = _unit(normal)
            if subtract:
                outside.extend(b for part in bodies for b in self.clip(part, point, -normal))
                if index == len(planes) - 1:
                    break
            bodies = [b for part in bodies for b in self.clip(part, point, normal)]
        return outside if subtract else bodies

    def bounded(self, bodies, mask, frame, planes, subtract):
        result, general = [], []
        upright = np.linalg.norm(_unit(frame[:3, 2])[:2]) < 1e-12
        if upright:
            xy = affinity.affine_transform(mask, [*frame[0, :2], *frame[1, :2], *frame[:2, 3]])
        for body in bodies:
            if not upright or body.faces:
                general.append(body)
                continue
            self.spend(
                shapely.get_num_coordinates(xy) + shapely.get_num_coordinates(body.footprint)
            )
            if subtract:
                outside = body.footprint.difference(xy)
                if outside.area:
                    result.append(_Body(outside, body.low, body.high))
            inside = body.footprint.intersection(xy)
            if inside.area:
                piece = _Body(_union(_parts(inside)), body.low, body.high)
                result.extend(self.partition([piece], planes, subtract))
        if general:
            for cell in _convex_parts(mask):
                self.spend(shapely.get_num_coordinates(cell))
                pieces = self.partition(general, [*_side_planes(cell, frame), *planes], subtract)
                if subtract:
                    general = pieces
                else:
                    result.extend(pieces)
            if subtract:
                result.extend(general)
        return result

    def extrusion(self, a, matrix):
        p, placement = self.profile(a[0])
        m = matrix @ self.axis(a[1])
        d = self.vector(a[2])
        _check(abs(d[2]) > 1e-14)
        return p, m @ placement, m[:3, :3] @ d * _positive(a[3])

    def boolean(self, left, op, ref, matrix, path):
        kind, a = self.f(ref)
        subtract = op == "DIFFERENCE"
        if kind in ("IFCHALFSPACESOLID", "IFCPOLYGONALBOUNDEDHALFSPACE"):
            if op not in ("DIFFERENCE", "INTERSECTION"):
                raise _Unknown("Unbounded boolean result")
            plane = self.half_space(a, matrix)
            if kind == "IFCHALFSPACESOLID":
                return self.partition(left, [plane], subtract)
            frame = matrix @ self.axis(a[2])
            return self.bounded(left, _polygon(self.ring(a[3])), frame, [plane], subtract)

        if kind == "IFCEXTRUDEDAREASOLID" and op in ("DIFFERENCE", "INTERSECTION"):
            # Work in the cutter's own oblique coordinates. Its two caps
            # need not be horizontal, or perpendicular to the extrusion.
            mask, frame, delta = self.extrusion(a, matrix)
            frame[:3, 2] = delta
            normal = np.linalg.inv(frame)[2, :3]
            base = frame[:3, 3]
            return self.bounded(
                left, mask, frame, [(base, normal), (base + delta, -normal)], subtract
            )

        right = self.body(ref, matrix, path)
        if op == "UNION":
            return left + right
        if op != "INTERSECTION" and not subtract:
            raise _Unknown("Unknown boolean operation")
        if not subtract and any(b.faces for b in right) and all(not b.faces for b in left):
            left, right = right, left
        result = []
        for cutter in right:
            if cutter.faces:
                raise _Unknown(kind + " (non-prismatic cutter)")
            planes = [
                (np.array([0, 0, cutter.low]), np.array([0, 0, 1])),
                (np.array([0, 0, cutter.high]), np.array([0, 0, -1])),
            ]
            pieces = self.bounded(left, cutter.footprint, np.eye(4), planes, subtract)
            if subtract:
                left = pieces
            else:
                result.extend(pieces)
        return left if subtract else result

    def lower_bound(self, ref, matrix, bodies=()):
        """Prove a minimum world Z without needing a valid profile or boundary."""
        kind, a = self.f(ref)
        if bodies:
            self.spend(sum(shapely.get_num_coordinates(b.footprint) for b in bodies))
        if kind in ("IFCHALFSPACESOLID", "IFCPOLYGONALBOUNDEDHALFSPACE") and bodies:
            point, normal = self.half_space(a, matrix)
            if normal[2] > 1e-12:
                xy = np.vstack([shapely.get_coordinates(b.footprint) for b in bodies])
                return point[2] - np.max((xy - point[:2]) @ normal[:2]) / normal[2]
        if kind == "IFCBOUNDINGBOX":
            size = np.array([_positive(v) for v in a[1:4]])
            return _points(matrix, self.point(a[0]))[2] + np.minimum(matrix[2, :3] * size, 0).sum()
        if kind == "IFCEXTRUDEDAREASOLID":
            m = matrix @ self.axis(a[1])
            if not np.any(m[2, :2]):
                return m[2, 3] + min(0, m[2, :3] @ self.vector(a[2]) * _positive(a[3]))
        if kind == "IFCSPHERE":
            m = matrix @ self.axis(a[0])
            return m[2, 3] - np.linalg.norm(m[2, :3]) * _positive(a[1])
        return None

    def opening_bound(self, ref):
        a = self.f(ref).args
        matrix = self.place(a[5])
        reps = [self.f(r).args for r in self.f(a[6]).args[2]]
        for labels in (("BOX",), ("BODY", "")):
            refs = [r for rep in reps if (rep[1] or "").upper() in labels for r in rep[3]]
            if refs:
                bounds = [self.lower_bound(r, matrix) for r in refs]
                if None not in bounds:
                    return min(bounds)
        return None

    def body(self, ref, matrix, path=(), wall=None) -> list[_Body]:
        path = _path(path, ref)
        self.spend(8)
        kind, a = self.f(ref)
        if kind == "IFCMAPPEDITEM":
            origin, rep = self.f(a[0], "IFCREPRESENTATIONMAP").args
            m = matrix @ self.mapping(a[1]) @ np.linalg.inv(self.axis(origin))
            context, _, _, items = self.f(rep).args
            previous = self.tolerance
            try:
                self.tolerance = self.precision(context)
                return [b for item in items for b in self.body(item, m, path, wall)]
            finally:
                self.tolerance = previous
        if kind == "IFCEXTRUDEDAREASOLID":
            return [_sweep(*self.extrusion(a, matrix))]
        if kind == "IFCBLOCK":
            m = matrix @ self.axis(a[0])
            return [
                _sweep(box(0, 0, _positive(a[1]), _positive(a[2])), m, m[:3, 2] * _positive(a[3]))
            ]
        if kind in (
            "IFCFACETEDBREP",
            "IFCTRIANGULATEDFACESET",
            "IFCPOLYGONALFACESET",
            "IFCFACEBASEDSURFACEMODEL",
        ):
            return [self.mesh(kind, a, matrix)]
        if kind in ("IFCBOOLEANCLIPPINGRESULT", "IFCBOOLEANRESULT"):
            left = self.body(a[1], matrix, path, wall)
            try:
                return self.boolean(left, a[0], a[2], matrix, path)
            except _SHAPE_ERRORS as exc:
                reason = _reason(exc, kind)
                if wall is not None and a[0] == "DIFFERENCE":
                    bound = self.lower_bound(a[2], matrix, left)
                    if _above_plan(wall, bound, reason):
                        return left
                raise _Unknown(reason) from exc
        raise _Unknown(kind)

    def shape(self, e: Element, a: tuple) -> None:
        matrix = self.place(a[5])
        if np.any(matrix[:2, 0]):
            e._direction = tuple(_unit(matrix[:2, 0]))
        if not a[6]:
            return
        reps = [self.f(r).args for r in self.f(a[6]).args[2]]
        bodies = []
        for rep in reps:
            label = (rep[1] or "").upper()
            if label == "AXIS":
                try:
                    if len(rep[3]) == 1:
                        self.tolerance = self.precision(rep[0])
                        line = _points(matrix, self.curve(rep[3][0]))
                        e.axis = tuple(map(tuple, line[:, :2]))
                except _SHAPE_ERRORS as exc:
                    self.omitted[_reason(exc, "Axis")] += 1
            elif label in ("BODY", ""):
                self.tolerance = self.precision(rep[0])
                wall = e if e.kind in _GROUPS["walls"] else None
                for ref in rep[3]:
                    bodies.extend(self.body(ref, matrix, wall=wall))
        if not bodies:
            raise _Unknown(e.kind + " (no body)")
        e._bodies = bodies
        _measure(e)
        _check(e.area > 0, "No projected area.")


_GROUPS = {
    "walls": ("IFCWALL", "IFCWALLSTANDARDCASE", "IFCWALLELEMENTEDCASE"),
    "doors": ("IFCDOOR", "IFCDOORSTANDARDCASE"),
    "windows": ("IFCWINDOW", "IFCWINDOWSTANDARDCASE"),
    "columns": ("IFCCOLUMN", "IFCCOLUMNSTANDARDCASE"),
    "beams": ("IFCBEAM", "IFCBEAMSTANDARDCASE"),
    "stairs": ("IFCSTAIR", "IFCSTAIRFLIGHT"),
    "slabs": ("IFCSLAB", "IFCSLABSTANDARDCASE", "IFCSLABELEMENTEDCASE"),
    "spaces": ("IFCSPACE",),
    "openings": ("IFCOPENINGELEMENT", "IFCOPENINGSTANDARDCASE"),
    "curtain_walls": ("IFCCURTAINWALL",),
}
_PLATES = ("IFCPLATE", "IFCPLATESTANDARDCASE")
_MEMBERS = ("IFCMEMBER", "IFCMEMBERSTANDARDCASE")
_SKIPPED = (
    _PLATES
    + _MEMBERS
    + (
        "IFCROOF",
        "IFCFOOTING",
        "IFCANNOTATION",
        "IFCELEMENTASSEMBLY",
        "IFCFURNITURE",
        "IFCFURNISHINGELEMENT",
        "IFCSYSTEMFURNITUREELEMENT",
        "IFCCOVERING",
        "IFCRAILING",
        "IFCBUILDINGELEMENTPROXY",
        "IFCPROXY",
        "IFCBUILDINGELEMENTPART",
    )
)


def _identity(a):
    _check(isinstance(a[0], str) and a[0] and isinstance(a[2] or "", str))
    return a[0], a[2] or ""


def _rectangle(p, direction=None) -> tuple[np.ndarray, np.ndarray, float]:
    """Ends and width of the long centre line, oriented with local +X where possible."""
    q = np.array(shapely.minimum_rotated_rectangle(p).exterior.coords)[:4]
    a, b, c, d = q
    if math.dist(a, b) < math.dist(b, c):
        a, b, c, d = b, c, d, a
    if direction is not None and (b - a) @ direction < 0:
        a, b, c, d = b, a, d, c
    return (a + d) / 2, (b + c) / 2, math.dist(a, d)


def _layers(g: _Geometry, ref) -> list[Layer]:
    if not ref:
        return []
    kind, a = g.f(ref)
    if kind == "IFCMATERIALLAYERSETUSAGE":
        kind, a = g.f(a[0])
    if kind != "IFCMATERIALLAYERSET":
        return []
    g.spend(len(a[0]))
    layers = []
    for r in a[0]:
        layer = g.f(r).args
        name = g.f(layer[0], "IFCMATERIAL").args[0] if layer[0] else _at(layer, 3, "")
        # IFC4 IfcMaterialLayer.LayerThickness is an IfcNonNegativeLengthMeasure.
        thickness = 0.0 if layer[1] == 0 and g.f.schema != "IFC2X3" else _positive(layer[1])
        layers.append(Layer(name, thickness * g.scale))
    return layers


def _operation(f: _File, a, style) -> str:
    op = _at(a, 11)
    if op in (None, "NOTDEFINED") and style:
        kind, args = f(style)
        if kind == "IFCDOORSTYLE":
            op = args[8]
        elif kind == "IFCDOORTYPE":
            op = args[9]
    return op if op and op != "NOTDEFINED" else ""


def _measure(e: Element) -> None:
    e.footprint = _union([b.footprint for b in e._bodies])
    if e._bodies:
        e.bottom = min(b.low for b in e._bodies)
        e.height = max(b.high for b in e._bodies) - e.bottom


def _above_plan(wall: Element, bound: float | None, reason: str, level=None) -> bool:
    # During shape construction bottom still holds the floor elevation.
    if level is None:
        level = wall.bottom
    if bound is None or not math.isfinite(bound) or bound <= level + 1.2:
        return False
    if wall.uncut_above is None or bound < wall.uncut_above:
        wall.uncut_above = float(bound)
    wall.issue = reason
    return True


def _omit(e: Element, reason: str) -> None:
    e._bodies = []
    e.footprint = Polygon()
    e.uncut_above = None
    e.issue = reason
    e.height = None


def _element(g: _Geometry, ref, a, group, floor, style, material) -> Element:
    e = Element(*_identity(a), g.f(ref).kind, Polygon(), floor.elevation, None)
    try:
        g.shape(e, a)
        if group == "walls" and e.area:
            start, end, thick = _rectangle(e.footprint, e._direction)
            if math.isclose(e.area, math.dist(start, end) * thick, rel_tol=1e-6):
                e.thickness = thick
                if not e.axis:
                    e.axis = (tuple(start), tuple(end))
        if group in ("windows", "doors", "openings") and e.area:
            e.sill = e.bottom - floor.elevation
            start, end, _ = _rectangle(e.footprint, e._direction)
            e.width = math.dist(start, end)
    except _SHAPE_ERRORS as exc:
        _omit(e, _reason(exc, e.kind))
    try:
        if group == "walls":
            e.layers = _layers(g, material)
            if e.thickness is None and e.layers:
                e.thickness = sum(layer.thickness for layer in e.layers)
        if group in ("windows", "doors"):
            if _at(a, 8) is not None:
                e.height = _positive(a[8]) * g.scale
            if _at(a, 9) is not None:
                e.width = _positive(a[9]) * g.scale
        if group == "doors":
            e.operation = _operation(g.f, a, style)
        if group == "spaces":
            e.long_name = _at(a, 7, "")
    except _SHAPE_ERRORS as exc:
        g.omitted[_reason(exc, e.kind + " attributes")] += 1
    return e


def _relations(f, kind):
    for _, a in f.rows(kind):
        yield a[4], a[5]


def _ancestor(parent, ref, targets):
    path = ()
    while ref and ref not in targets:
        path = _path(path, ref)
        ref = parent.get(ref)
    return ref


def _read(f: _File, chord: float, default_unit: float = 1.0) -> Building:
    # Limit expanded products and relation tables separately from the lazy STEP index.
    products = sum(_GROUPS.values(), ("IFCBUILDINGSTOREY", "IFCSITE", "IFCBUILDING")) + _SKIPPED
    _check(sum(len(f.ids.get(k, ())) for k in products) <= 200_000, _LARGE)
    _check(len(f.ids.get("IFCPROJECT", ())) == 1, "Choose an IFC file with one project.")
    projects = list(f.rows("IFCPROJECT"))
    project = projects[0][1]
    g = _Geometry(f, project, chord, default_unit)
    sites = [
        Site(*_identity(a), _angle(a[9], 90), _angle(a[10], 180), g.north)
        for _, a in f.rows("IFCSITE")
    ]
    buildings = {r: Object(*_identity(a)) for r, a in f.rows("IFCBUILDING")}
    first = next(iter(buildings.values()), Object(*_identity(project)))
    parent, styles, materials = {}, {}, {}
    for kind in ("IFCRELAGGREGATES", "IFCRELNESTS"):
        for host, parts in _relations(f, kind):
            g.spend(len(parts))
            for ref in parts:
                parent[ref] = host
    for refs, host in _relations(f, "IFCRELCONTAINEDINSPATIALSTRUCTURE"):
        g.spend(len(refs))
        for ref in refs:
            parent.setdefault(ref, host)
    for refs, style in _relations(f, "IFCRELDEFINESBYTYPE"):
        g.spend(len(refs))
        styles.update(dict.fromkeys(refs, style))
    for refs, material in _relations(f, "IFCRELASSOCIATESMATERIAL"):
        g.spend(len(refs))
        materials.update(dict.fromkeys(refs, material))
    voids = {v: w for w, v in _relations(f, "IFCRELVOIDSELEMENT")}
    fills = {d: v for v, d in _relations(f, "IFCRELFILLSELEMENT")}
    g.spend(len(voids) + len(fills))
    parent.update(voids)
    parent.update(fills)
    floors = {}
    for ref, a in f.rows("IFCBUILDINGSTOREY"):
        house = _ancestor(parent, ref, buildings)
        level = g.place(a[5])[2, 3] if a[5] else _at(a, 9, 0.0) * g.scale
        floors[ref] = Storey(
            *_identity(a), float(level), buildings[house].global_id if house else ""
        )
    sites_by_id = dict(zip(f.ids.get("IFCSITE", ()), sites))
    containers = {**sites_by_id, **buildings}
    if not floors:
        # A site-only exchange can consist entirely of products such as proxies.
        roots = {_ancestor(parent, r, containers) for r in parent if r not in containers}
        roots.discard(None)
        if roots:
            name = "Building" if roots.intersection(buildings) else "Site"
            house = next(iter(buildings.values())).global_id if len(buildings) == 1 else ""
            floors[0] = Storey("", name, 0.0, house)
            g.notes.append(f"No storey was given. Used one {name} storey at 0 m.")
    by_container = defaultdict(set)
    for level in floors:
        if level == 0:
            continue
        for targets in (buildings, sites_by_id):
            container = _ancestor(parent, level, targets)
            if container:
                by_container[container].add(level)

    inferred = Counter()

    def storey(ref):
        level = _ancestor(parent, ref, floors)
        if level is None:
            container = _ancestor(parent, ref, containers)
            if container and 0 in floors:
                return floors[0]
            if container and len(by_container[container]) == 1:
                inferred[f(ref).kind] += 1
                level = next(iter(by_container[container]))
        return floors.get(level)

    elements, groups, elevations = {}, {}, {}
    curtains = set(f.ids.get("IFCCURTAINWALL", ()))
    stairs = set(f.ids.get("IFCSTAIR", ()))
    for group, kinds in [*_GROUPS.items(), ("parts", _PLATES + _MEMBERS)]:
        for ref, a in f.rows(*kinds):
            owner = None
            if group == "parts":
                owner = _ancestor(parent, ref, curtains)
                if not owner:
                    continue
            elif f(ref).kind == "IFCSTAIRFLIGHT" or group == "slabs":
                owner = _ancestor(parent, ref, stairs)
            floor = storey(ref)
            if floor is None:
                if group != "parts":
                    g.skipped[f(ref).kind + " (no storey)"] += 1
                continue
            style = styles.get(ref)
            material = materials.get(ref, materials.get(style))
            e = _element(g, ref, a, group, floor, style, material)
            elements[ref] = e
            groups[ref] = group
            elevations[ref] = floor.elevation
            if owner in elements:
                elements[owner].parts.append(e)
            elif group != "parts":
                getattr(floor, group).append(e)
    for ref, host in voids.items():
        if host not in elements:
            continue
        wall = elements[host]
        hole = elements.get(ref)
        _check(wall.kind not in _GROUPS["openings"])
        if hole:
            _check(hole.kind in _GROUPS["openings"])
            hole.host = wall.global_id
            wall.openings.append(hole)
        if (not hole or not hole._bodies) and wall._bodies:
            reason = wall.kind + " (unresolved opening)"
            if hole and wall.kind in _GROUPS["walls"]:
                try:
                    bound = g.opening_bound(ref)
                    if _above_plan(wall, bound, reason, elevations[host]):
                        continue
                except _SHAPE_ERRORS as exc:
                    _reason(exc, reason)
            _omit(wall, reason)
    for ref, opening in fills.items():
        if ref in elements and opening in elements:
            e, hole = elements[ref], elements[opening]
            _check(hole.kind in _GROUPS["openings"] and not hole.filled_by)
            e.host = hole.host
            e.opening_id = hole.global_id
            hole.filled_by = e.global_id
            if not e._bodies and f(ref).args[6] is None and not e.issue:
                e._bodies = hole._bodies
                e.footprint, e.bottom, e.sill = hole.footprint, hole.bottom, hole.sill
                e.width, e.height = e.width or hole.width, e.height or hole.height

    missing = Counter()
    retained = 0
    for ref, e in elements.items():
        if e.parts and not e._bodies:
            try:
                e._bodies = [b for part in e.parts for b in part._bodies]
                _measure(e)
                if e._bodies:
                    e.issue = ""
            except _SHAPE_ERRORS as exc:
                _omit(e, _reason(exc, e.kind))
        if not e._bodies:
            e.issue = e.issue or e.kind + " (no body)"
            g.unsupported[e.issue] += 1
            missing[groups[ref]] += 1
        elif e.uncut_above is not None:
            retained += 1

    for kind in _SKIPPED:
        count = sum(r not in elements for r in f.ids.get(kind, ()))
        if count:
            g.skipped[kind] += count
    for ref in parent:
        if ref not in elements and ref not in floors and ref not in containers:
            if ref in f.offsets:
                name = f.names[f.types[f.offsets[ref]]]
                if name != "IFCPROJECT" and name not in products:
                    g.skipped[name] += 1
    if inferred:
        g.notes.append(
            f"Assigned {sum(inferred.values())} products to the only storey "
            "in their building or site."
        )
    if g.omitted:
        g.notes.append(f"Omitted {g.omitted.total()} invalid axes or optional attributes.")
    if g.implicit:
        g.notes.append(f"Joined the last point to the first in {g.implicit} closed profiles.")
    if missing:
        counts = []
        for group, count in missing.items():
            label = "curtain wall parts" if group == "parts" else group.replace("_", " ")
            counts.append(f"{count} {label if count != 1 else label[:-1]}")
        g.notes.append("No shape for " + ", ".join(counts) + ".")
    if retained:
        noun = "wall" if retained == 1 else "walls"
        g.notes.append(
            f"Kept {retained} {noun} before unresolved cuts wholly above the "
            "1.2 m plan. Higher sections and volumes are unavailable."
        )
    if any(not d.operation for floor in floors.values() for d in floor.doors):
        g.notes.append("Missing door operations default to an uncertain left swing in plan.")
    return Building(
        first.global_id,
        first.name,
        f.schema,
        g.scale,
        Object(*_identity(project)),
        sites,
        list(buildings.values()),
        sorted(floors.values(), key=lambda s: s.elevation),
        g.unsupported,
        g.notes,
        g.skipped,
    )


def read(content: bytes, *, chord: float = 0.0001, default_unit: float = 1.0) -> Building:
    """Read uncompressed IFC. Chord bounds arc sagitta before mapping, in metres.

    The default unit (metres per file unit) is used only if the project has no units.
    """
    try:
        _positive(chord)
        with np.errstate(all="raise"):
            return _read(_File(content), chord, _positive(default_unit))
    except DrawingError:
        raise
    except (
        ArithmeticError,
        ValueError,
        TypeError,
        LookupError,
        AttributeError,
        RecursionError,
        shapely.errors.ShapelyError,
        np.linalg.LinAlgError,
        _Unknown,
    ):
        raise DrawingError(_BAD) from None


def _mm(p) -> Pt:
    return float(p[0] * 1000), float(p[1] * 1000)


def _lines(items: list[Item], shape, layer: str, sure: bool = True) -> None:
    for part in _parts(shape):
        for ring in (part.exterior, *part.interiors):
            points = [_mm(p) for p in ring.coords[:-1]]
            items.append(
                Item(len(items), "poly", points, closed=True, layer=layer, src=layer, sure=sure)
            )


def _symbol(items: list[Item], e: Element, p, door: bool, assume_left: bool) -> None:
    if not p.area:
        return
    a, b, _ = _rectangle(p, e._direction)
    along = _unit(b - a)
    if door and e.operation:
        # A declared operation is relative to local axes, even for a very deep reveal.
        along = np.asarray(e._direction)
    left = np.array([-along[1], along[0]])
    if not door:
        _lines(items, p, WINDOW)
        items.append(Item(len(items), "poly", [_mm(a), _mm(b)], layer=WINDOW, src=WINDOW))
        return
    if (not e.operation and not assume_left) or (
        e.operation
        and e.operation
        not in ("SINGLE_SWING_LEFT", "SINGLE_SWING_RIGHT", "DOUBLE_DOOR_SINGLE_SWING")
    ):
        _lines(items, p, DOOR, bool(e.operation))
        return
    double = e.operation == "DOUBLE_DOOR_SINGLE_SWING"
    xy = shapely.get_coordinates(p)
    mid = (a + b) / 2
    face = mid + left * np.max((xy - mid) @ left)
    width = e.width or np.ptp(xy @ along)
    radius = width / (2 if double else 1)
    for right in [False, True] if double else [e.operation == "SINGLE_SWING_RIGHT"]:
        hinge = face + along * (width / 2 if right else -width / 2)
        start = math.degrees(math.atan2(along[1], along[0])) + (90 if right else 0)
        items.append(
            Item(
                len(items),
                "poly",
                [_mm(hinge), _mm(hinge + radius * left)],
                layer=DOOR,
                src=DOOR,
                sure=bool(e.operation),
            )
        )
        items.append(
            Item(
                len(items),
                "arc",
                c=_mm(hinge),
                r=radius * 1000,
                a0=start % 360,
                a1=(start + 90) % 360,
                layer=DOOR,
                src=DOOR,
                sure=bool(e.operation),
            )
        )


def plan(
    storey: Storey, at: float = 1.2, *, text_height: float = 180.0, assume_left: bool = True
) -> list[Item]:
    """Horizontal cut in mm. The assumed room label height is in mm (tests/plans.py)."""
    try:
        z = storey.elevation + _positive(at)
        _positive(text_height)
        items = []
        walls = [wall.section(z) for wall in storey.walls]
        _lines(items, shapely.union_all(walls, grid_size=1e-7), WALL)
        for column in storey.columns:
            _lines(items, column.section(z), COLUMN)
        for stair in storey.stairs:
            for body in stair._bodies:
                _lines(items, body.cut(z), STAIR)
        for curtain in storey.curtain_walls:
            for part in curtain.parts or [curtain]:
                section = part.section(z)
                if part.kind in _MEMBERS:
                    _lines(items, section, WINDOW)
                else:
                    _symbol(items, part, section, False, assume_left)
        reveals = {}
        for wall in storey.walls:
            if wall.openings and wall._bodies:
                gross = _union([body.cut(z) for body in wall._bodies])
                for hole in wall.openings:
                    p = gross.intersection(hole.section(z))
                    if p.area and math.isclose(
                        p.area, p.minimum_rotated_rectangle.area, rel_tol=1e-6
                    ):
                        reveals[hole.global_id] = p
        for door, group in ((True, storey.doors), (False, storey.windows)):
            for e in group:
                panel = e.section(z)
                if panel.area:
                    _symbol(items, e, reveals.get(e.opening_id, panel), door, assume_left)
        for room in storey.spaces:
            p = room.section(z)
            label = room.long_name or room.name
            if p.area and label:
                at_xy = p.representative_point()
                items.append(
                    Item(
                        len(items),
                        "text",
                        [_mm((at_xy.x, at_xy.y))],
                        text=label,
                        h=text_height,
                        layer=TEXT,
                        src=TEXT,
                    )
                )
        return items
    except (
        ArithmeticError,
        ValueError,
        TypeError,
        LookupError,
        AttributeError,
        shapely.errors.ShapelyError,
    ):
        raise DrawingError("Check the storey geometry and the plan cut height.") from None
