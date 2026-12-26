"""In-memory GIS interchange. No file name from an upload is opened on disk."""

import io
import json
import math
import re
import sqlite3
import struct
import warnings
import zipfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import numpy as np
import shapely
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPoint,
    MultiPolygon,
    Point,
    Polygon,
)
from shapely.geometry.base import BaseGeometry

from ..model import DrawingError
from .crs import _wkt, from_prj

MAX_BYTES = 200_000_000
MAX_POINTS = 2_000_000
MAX_FEATURES = 200_000
_ROUND = 1e-9  # degrees, a tenth of a millimetre: published world maps pass 180° by rounding
_TYPES = (Point, LineString, Polygon, MultiPoint, MultiLineString, MultiPolygon, GeometryCollection)
_NAMES = tuple(cls.__name__ for cls in _TYPES)


@dataclass
class Feature:
    geometry: BaseGeometry | None
    values: dict
    id: int | str | float | None = None
    # Flat arrays in Shapely vertex order, including closing vertices.
    z: list[float] | None = None
    m: list[float | None] | None = None


@dataclass
class Layer:
    name: str
    crs: int | str | None
    fields: list[str]
    features: list[Feature]
    notes: list[str] = field(default_factory=list)
    wkt: str | None = None


def _require(ok, message="Check the file for missing or damaged data.") -> None:
    if not ok:
        raise DrawingError(message)


@dataclass
class _Budget:
    points: int = 0
    rows: int = 0
    parts: int = 0

    def add(self, points=0, rows=0, parts=0):
        self.points += points
        self.rows += rows
        self.parts += parts
        _require(self.points <= MAX_POINTS, "Split the map into files of at most 2 million points.")
        _require(self.rows <= MAX_FEATURES, "Split the map into files of at most 200,000 features.")
        _require(self.parts <= MAX_POINTS, "Split the map into fewer geometry parts.")


def _size(n: int) -> None:
    _require(n <= MAX_BYTES, "Split the map into files under 200 MB unpacked.")


def _finite(values):
    _require(
        all(
            isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
            for x in values
        ),
        "Give finite numeric coordinates.",
    )


def _fields(features):
    return list(dict.fromkeys(k for f in features for k in f.values))


def _stem(name: str) -> str:
    leaf = re.split(r"[/\\]", name)[-1]
    return leaf.rpartition(".")[0] or leaf


def read(content: bytes, name: str) -> list[Layer]:
    """Read a complete upload, with one shared budget across all layers."""
    _require(
        isinstance(content, bytes) and content and isinstance(name, str) and name.strip(),
        "Choose a non-empty GIS file with its file name.",
    )
    _size(len(content))
    budget = _Budget()
    try:
        suffix = name.rpartition(".")[-1].lower()
        if suffix in ("json", "geojson"):
            return [_geojson(content, _stem(name), budget)]
        if suffix == "shp":
            return [_shapefile({"shp": content}, _stem(name), budget)]
        if suffix == "zip":
            return _archive(content, budget)
        if suffix == "gpkg":
            return _package(content, budget)
        raise DrawingError("Choose GeoJSON, a zipped Shapefile, a .shp or a GeoPackage.")
    except DrawingError:
        raise
    except Exception as exc:
        raise DrawingError("Check the GIS file for damage or export it again.") from exc


def _validate(layers):
    budget = _Budget()
    _require(layers, "Give at least one layer to write.")
    for layer in layers:
        budget.add(rows=len(layer.features))
        _require(isinstance(layer.name, str) and layer.name.strip(), "Give each layer a name.")
        keys = list(layer.fields)
        _require(len(keys) == len(set(keys)) and all(isinstance(k, str) for k in keys))
        for f in layer.features:
            _require(isinstance(f.values, dict) and all(isinstance(k, str) for k in f.values))
            _require(f.id is None or type(f.id) in (str, int, float))
            for value in (*f.values.values(), f.id):
                if isinstance(value, float):
                    _finite([value])
            g = f.geometry
            if g is not None:
                _require(
                    isinstance(g, BaseGeometry) and not g.has_z and not g.has_m,
                    "Give 2D geometry and put heights and measures in the separate arrays.",
                )
                count = int(shapely.get_num_coordinates(g))
                budget.add(points=count)
                _require(
                    np.isfinite(shapely.get_coordinates(g)).all(),
                    "Give finite numbers for all points.",
                )
                for extra in (f.z, f.m):
                    if extra is not None:
                        _require(len(extra) == count, "Give one height or measure per vertex.")
                        _finite(x for x in extra if x is not None or extra is f.z)
            else:
                _require(f.z is None and f.m is None)


def write(layers: list[Layer], kind: str) -> bytes:
    """Write geojson, shp (a zip), or gpkg. DBF name changes issue a UserWarning."""
    try:
        layers = list(layers)
        _validate(layers)
        kind = kind.lower().lstrip(".")
        if kind in ("geojson", "json"):
            _require(len(layers) == 1, "Write one layer per GeoJSON file.")
            data = _json_bytes(layers[0])
        elif kind in ("shp", "shapefile", "zip"):
            data = _zip_bytes(layers)
        elif kind in ("gpkg", "geopackage"):
            data = _package_bytes(layers)
        else:
            raise DrawingError("Choose GeoJSON, Shapefile or GeoPackage for the output.")
        _size(len(data))
        return data
    except DrawingError:
        raise
    except Exception as exc:
        raise DrawingError("Check the geometry and fields before saving the layer.") from exc


# RFC 7946 sections 3 and 4, plus the 2008 named CRS member.
def _epsg(value):
    match = re.search(r"EPSG(?:[:/][^:/]*)*[:/](\d+)$", value, re.I)
    if match:
        return int(match[1])
    if value.upper().endswith("CRS84"):
        return 4326
    return value


def _make(t, parts):
    if not parts:
        return _TYPES[t]()
    if t == 2:
        return Polygon(parts[0], parts[1:])
    return _TYPES[t](parts)


def _ring(points):
    _require(
        len(points) >= 4 and points[0] == points[-1],
        "Close every polygon ring with its first point.",
    )


def _json_shape(obj, budget, z, depth=0):
    _require(depth < 64 and isinstance(obj, dict))
    t = _NAMES.index(obj["type"])
    if t == 6:
        items = obj["geometries"]
        _require(isinstance(items, list))
        budget.add(parts=len(items))
        return GeometryCollection([_json_shape(g, budget, z, depth + 1) for g in items])
    coords = obj["coordinates"]
    _require(isinstance(coords, list))
    if not coords:
        return _TYPES[t]()
    if t == 0:
        _require(len(coords) in (2, 3), "Give two or three numbers per GeoJSON position.")
        budget.add(points=1)
        _finite(coords)
        if len(coords) == 3:
            z.append(coords[2])
        return Point(coords[:2])
    if t in (1, 3):
        budget.add(points=len(coords))
        for p in coords:
            _require(isinstance(p, list) and len(p) in (2, 3))
            _finite(p)
            if len(p) == 3:
                z.append(p[2])
        return _TYPES[t]([p[:2] for p in coords])
    budget.add(parts=len(coords))
    if t == 2:
        for ring in coords:
            _ring(ring)
    child = 1 if t == 2 else t - 3
    items = [
        _json_shape({"type": _NAMES[child], "coordinates": p}, budget, z, depth + 1) for p in coords
    ]
    _require(all(not g.is_empty for g in items))
    return _make(t, items)


def _object(pairs):
    data = dict(pairs)
    _require(len(data) == len(pairs), "Remove duplicate names in the GeoJSON object.")
    return data


def _number(value):
    x = float(value)
    _finite([x])
    return x


def _lon_lat(g: BaseGeometry | None) -> None:
    if g is not None and not g.is_empty:
        left, bottom, right, top = g.bounds
        _require(
            -180 - _ROUND <= left <= right <= 180 + _ROUND
            and -90 - _ROUND <= bottom <= top <= 90 + _ROUND,
            "Check the WGS 84 coordinates or specify the projected system.",
        )


def _geojson(data, name, budget):
    obj = json.loads(
        data.decode("utf-8-sig"),
        object_pairs_hook=_object,
        parse_constant=_number,
        parse_float=_number,
    )
    code = 4326
    if "crs" in obj:
        crs = obj["crs"]
        if crs is None:
            code = None
        else:
            p = crs["properties"]
            code = int(p["code"]) if crs["type"].lower() == "epsg" else _epsg(p["name"])
    _require(
        isinstance(obj.get("name", name), str) and obj.get("name", name).strip(),
        "Give the GeoJSON layer a name.",
    )
    rows = obj["features"] if obj["type"] == "FeatureCollection" else [obj]
    _require(isinstance(rows, list))
    budget.add(rows=len(rows))
    features = []
    for row in rows:
        if row["type"] == "Feature":
            geom, fields, fid = row["geometry"], row.get("properties"), row.get("id")
            _require(fields is None or isinstance(fields, dict))
            _require(fid is None or type(fid) in (str, int, float))
        else:
            _require(obj is row)
            geom, fields, fid = row, {}, None
        z = []
        g = None if geom is None else _json_shape(geom, budget, z)
        if code == 4326:
            _lon_lat(g)
        _require(
            not z or len(z) == shapely.get_num_coordinates(g),
            "Use the same coordinate dimension throughout each geometry.",
        )
        features.append(Feature(g, fields or {}, fid, z or None))
    return Layer(obj.get("name") or name, code, _fields(features), features)


def _json_bytes(layer):
    obj = {"type": "FeatureCollection", "name": layer.name, "features": []}
    if layer.crs != 4326:
        code = layer.crs
        if isinstance(code, int):
            code = f"EPSG:{code}" if code > 0 else None
        obj["crs"] = {"type": "name", "properties": {"name": code}} if code else None
    for f in layer.features:
        _require(f.m is None, "Use GeoPackage or Shapefile to keep measures.")
        geom = None
        if f.geometry is not None:
            g = f.geometry
            if layer.crs == 4326:
                _lon_lat(g)
            if f.z is not None:
                xyz = np.column_stack((shapely.get_coordinates(g), f.z))
                g = shapely.set_coordinates(shapely.force_3d(g), xyz)
            geom = shapely.orient_polygons(g).__geo_interface__
        row = {"type": "Feature", "geometry": geom, "properties": f.values}
        if f.id is not None:
            row["id"] = f.id
        obj["features"].append(row)
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def take(self, n):
        end = self.pos + n
        _require(n >= 0 and end <= len(self.data))
        block = self.data[self.pos : end]
        self.pos = end
        return block

    def unpack(self, fmt):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))

    def left(self):
        return len(self.data) - self.pos


# ESRI Shapefile Technical Description (1998), main file and index records.
def _archive(data, budget):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        _size(sum(i.file_size for i in archive.infolist()))
        groups = {}
        for entry in archive.infolist():
            path, _, ext = entry.filename.rpartition(".")
            ext = ext.lower()
            if ext in ("shp", "shx", "dbf", "prj", "cpg") and not entry.is_dir():
                group = groups.setdefault(path.casefold(), {})
                _require(ext not in group, "Remove duplicate files from the Shapefile archive.")
                group[ext] = entry
        layers = []
        for group in groups.values():
            if "shp" in group:
                files = {k: archive.read(i) for k, i in group.items()}
                layers.append(_shapefile(files, _stem(group["shp"].filename), budget))
        _require(layers, "Include a .shp file in the archive.")
        return layers


def _decode(raw, encoding=None):
    if encoding:
        return raw.decode(encoding)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _dbf(data, cpg, total):
    # dBASE III field descriptors and fixed-width records.
    codec = cpg.decode("utf-8-sig").strip().lower().replace("-", "").replace(" ", "")
    encoding = {
        "utf8": "utf-8",
        "65001": "utf-8",
        "latin1": "latin-1",
        "88591": "latin-1",
        "iso88591": "latin-1",
        "28591": "latin-1",
        "1252": "cp1252",
        "cp1252": "cp1252",
        "ansi1252": "cp1252",
        "": None,
    }
    _require(codec in encoding, "Export the DBF as UTF-8 or Latin-1.")
    enc = encoding[codec]
    n, start, width = struct.unpack_from("<IHH", data, 4)
    if not enc:
        try:
            for offset in range(32, start - 1, 32):
                data[offset : offset + 11].split(b"\0")[0].decode("utf-8")
            data[start : start + n * width].decode("utf-8")
            enc = "utf-8"
        except UnicodeDecodeError:
            enc = "latin-1"
    _require(
        n == total
        and start >= 33
        and (start - 33) % 32 == 0
        and data[start - 1] == 13
        and start + n * width <= len(data),
        "Check that the DBF belongs to this Shapefile.",
    )
    columns = {}
    for i in range(32, start - 1, 32):
        key = _decode(data[i : i + 11].split(b"\0")[0], enc).rstrip()
        kind, size = chr(data[i + 11]), data[i + 16]
        _require(
            key and key not in columns and size and kind in "CNFLD",
            "Check the DBF field names and use text, numbers, dates or logical values.",
        )
        columns[key] = (kind, size)
    _require(width == 1 + sum(w for _, w in columns.values()))
    rows = []
    for pos in range(start, start + n * width, width):
        if data[pos] == 42:
            rows.append(None)
            continue
        _require(data[pos] == 32)
        pos += 1
        values = {}
        for key, (kind, size) in columns.items():
            value = _decode(data[pos : pos + size], enc).rstrip(" \0")
            pos += size
            if kind != "C":
                value = value.strip()
                if not value or set(value) == {"*"} or value == "?":
                    value = None
                elif kind in "NF":
                    value = int(value) if re.fullmatch(r"[+-]?\d+", value) else _number(value)
                elif kind == "L":
                    _require(value.upper() in ("Y", "N", "T", "F"))
                    value = value.upper() in ("Y", "T")
            values[key] = value
        rows.append(values)
    return list(columns), rows, enc


def _header(data):
    r = _Reader(data)
    magic, words = r.unpack(">i20xi")
    version, t = r.unpack("<ii")
    _require(
        magic == 9994
        and words * 2 == len(data)
        and version == 1000
        and t in (0, 1, 3, 5, 8, 11, 13, 15, 18, 21, 23, 25, 28),
        "Check the Shapefile header and use points, lines or polygons.",
    )
    _finite(r.unpack("<8d"))
    return r, t


def _shapefile(files, name, budget):
    r, t = _header(files["shp"])
    index = None
    if "shx" in files:
        index, it = _header(files["shx"])
        _require(it == t)
    records = []
    while r.left():
        budget.add(rows=1)
        start = r.pos // 2
        num, length = r.unpack(">ii")
        _require(num == len(records) + 1 and length >= 2)
        if index:
            _require(index.unpack(">ii") == (start, length), "Rebuild the Shapefile index.")
        records.append(r.take(2 * length))
    _require(not index or not index.left())
    notes = []
    if "dbf" in files:
        fields, rows, enc = _dbf(files["dbf"], files.get("cpg", b""), len(records))
        if not files.get("cpg"):
            notes.append(f"No code page was supplied. Check the DBF text read as {enc}.")
    else:
        fields, rows = [], [{} for _ in records]
    features = []
    for i, (record, values) in enumerate(zip(records, rows), 1):
        feature = _record(record, t, budget)
        if values is not None:
            feature.values, feature.id = values, i
            features.append(feature)
    wkt = _decode(files.get("prj", b"")).strip() or None
    code = from_prj(wkt) if wkt else None
    if not code:
        notes.append("The coordinate system could not be identified.")
    return Layer(name, code, fields, features, notes, wkt)


def _polygons(parts):
    # Clockwise shells, counterclockwise holes. Parts need not be adjacent.
    rings = []
    for part in parts:
        _ring(part)
        rings.append(Polygon(part))
    shells = [i for i, g in enumerate(rings) if not g.exterior.is_ccw]
    _require(shells, "Check the direction of the outer Shapefile rings.")
    tree = shapely.STRtree([rings[i] for i in shells])
    holes = {i: [] for i in shells}
    for i, g in enumerate(rings):
        if i not in holes:
            parents = tree.query(g, predicate="within")
            _require(len(parents), "Place each hole inside an outer Shapefile ring.")
            owner = min((shells[j] for j in parents), key=lambda k: rings[k].area)
            holes[owner].append(i)
    order = [j for i in shells for j in [i, *holes[i]]]
    polygons = [Polygon(parts[i], [parts[j] for j in holes[i]]) for i in shells]
    return (polygons[0] if len(polygons) == 1 else MultiPolygon(polygons)), order


def _record(data, t, budget):
    r = _Reader(data)
    (typ,) = r.unpack("<i")
    if typ == 0:
        _require(not r.left())
        return Feature(None, {})
    _require(typ == t)
    base = t % 10
    if base == 1:
        count, starts = 1, [0]
    else:
        _finite(r.unpack("<4d"))
        n = 1 if base == 8 else r.unpack("<i")[0]
        (count,) = r.unpack("<i")
        _require(0 < n <= count)
        budget.add(parts=n)
        starts = [0] if base == 8 else [i for (i,) in struct.iter_unpack("<i", r.take(4 * n))]
        _require(
            starts[0] == 0 and starts[-1] < count and all(a < b for a, b in zip(starts, starts[1:]))
        )
    budget.add(points=count)
    xy = list(struct.iter_unpack("<dd", r.take(16 * count)))
    _finite(c for p in xy for c in p)
    spans = list(zip(starts, [*starts[1:], count]))
    order = range(len(spans))
    if base == 1:
        g = Point(xy[0])
    elif base == 8:
        g = MultiPoint(xy)
    else:
        parts = [xy[a:b] for a, b in spans]
        if base == 3:
            g = LineString(parts[0]) if len(parts) == 1 else MultiLineString(parts)
        else:
            g, order = _polygons(parts)

    def ordinates(measure=False):
        if base != 1:
            _finite(r.unpack("<dd"))
        values = [v for (v,) in struct.iter_unpack("<d", r.take(count * 8))]
        _finite(values)
        return [
            None if measure and v < -1e38 else v for i in order for v in values[slice(*spans[i])]
        ]

    z = ordinates() if 10 < t < 20 else None
    m = ordinates(True) if t == 21 or (t > 10 and r.left()) else None
    _require(not r.left())
    return Feature(g, {}, None, z, m)


def _keys(layer):
    return list(dict.fromkeys([*layer.fields, *_fields(layer.features)]))


def _column(values):
    kinds = {type(v) for v in values if v is not None}
    if not kinds or kinds == {str}:
        return "TEXT"
    if kinds == {bool}:
        return "BOOLEAN"
    if kinds == {int}:
        return "INTEGER"
    if kinds <= {int, float}:
        return "REAL"
    if kinds == {bytes}:
        return "BLOB"
    raise DrawingError("Use one simple data type in each column.")


def _dbf_bytes(layer):
    used, changes, columns = set(), [], []
    keys = _keys(layer)
    _require(len(keys) <= 255, "Use at most 255 DBF fields.")
    for key in keys or ["FID"]:
        raw = re.sub("[^a-zA-Z0-9_]", "_", key) or "FIELD"
        if not raw[0].isalpha():
            raw = "F_" + raw
        name = raw[:10]
        num = 1
        while name.upper() in used:
            suffix = "_" + str(num)
            name = raw[: 10 - len(suffix)] + suffix
            num += 1
        used.add(name.upper())
        if name != key:
            changes.append(f"{key} → {name}")
        values = (
            [f.values.get(key) for f in layer.features]
            if keys
            else list(range(1, len(layer.features) + 1))
        )
        kind = _column(values)
        _require(kind != "BLOB", "Use GeoPackage to keep binary fields.")
        typ = {"TEXT": "C", "BOOLEAN": "L", "INTEGER": "N", "REAL": "N"}[kind]
        cells = []
        decimals = 0
        for v in values:
            if v is None:
                cell = b""
            elif typ == "L":
                cell = b"T" if v else b"F"
            elif typ == "N":
                cell = format(Decimal(str(v)), "f").encode()
                decimals = max(decimals, len(cell.partition(b".")[2]))
            else:
                cell = v.encode()
                _require(
                    len(cell) <= 254,
                    f"Shorten {key} to 254 UTF-8 bytes per DBF value or use GeoPackage.",
                )
                _require(not cell.endswith((b" ", b"\0")), "Remove trailing spaces from DBF text.")
            cells.append(cell)
        if decimals:
            cells = [
                c.partition(b".")[0] + b"." + c.partition(b".")[2].ljust(decimals, b"0") if c else c
                for c in cells
            ]
        size = max(1, max(map(len, cells), default=0))
        _require(
            typ != "N" or size <= 20, "Use GeoPackage for numbers wider than 20 DBF characters."
        )
        columns.append((name, typ, size, decimals, cells))
    if any(f.id is not None and f.id != i for i, f in enumerate(layer.features, 1)):
        warnings.warn(
            "Shapefile IDs follow record order. Keep original IDs in a field.",
            UserWarning,
            stacklevel=4,
        )
    if changes:
        warnings.warn("DBF names (10 characters): " + ", ".join(changes), UserWarning, stacklevel=4)
    now = date.today()
    width = 1 + sum(c[2] for c in columns)
    start = 33 + 32 * len(columns)
    _size(start + width * len(layer.features) + 1)
    out = io.BytesIO()
    out.write(
        struct.pack(
            "<4BIHH20x", 3, now.year - 1900, now.month, now.day, len(layer.features), start, width
        )
    )
    for name, typ, size, decimals, _ in columns:
        out.write(struct.pack("<11sc4xBB14x", name.encode(), typ.encode(), size, decimals))
    out.write(b"\r")
    for i in range(len(layer.features)):
        out.write(b" ")
        for _, typ, size, _, cells in columns:
            out.write(cells[i].rjust(size) if typ == "N" else cells[i].ljust(size))
    return out.getvalue() + b"\x1a"


def _bounds(layer):
    shapes = [
        f.geometry for f in layer.features if f.geometry is not None and not f.geometry.is_empty
    ]
    return tuple(shapely.total_bounds(shapes)) if shapes else (None,) * 4


def _range(values):
    valid = [v for v in values if v is not None]
    return (min(valid), max(valid)) if valid else (-1e39, -1e39)


def _record_bytes(f, t):
    g = f.geometry
    if g is None:
        return struct.pack("<i", 0)
    _require(not g.is_empty, "Use GeoPackage to distinguish empty and null geometries.")
    out = io.BytesIO()
    out.write(struct.pack("<i", t))
    order = []
    starts = []
    if t % 10 == 5:
        for poly in g.geoms if isinstance(g, MultiPolygon) else [g]:
            for i, ring in enumerate([poly.exterior, *poly.interiors]):
                start = len(order)
                starts.append(start)
                ids = range(start, start + len(ring.coords))
                order.extend(reversed(ids) if ring.is_ccw != (i > 0) else ids)
    elif t % 10 == 3:
        start = 0
        for line in g.geoms if isinstance(g, MultiLineString) else [g]:
            starts.append(start)
            start += len(line.coords)
    xy = shapely.get_coordinates(g)
    if t % 10 != 1:
        out.write(struct.pack("<4d", *g.bounds))
        if starts:
            out.write(struct.pack("<i", len(starts)))
        out.write(struct.pack("<i", len(xy)))
        out.write(np.asarray(starts, dtype="<i4").tobytes())
    if order:
        xy = xy[order]
    out.write(xy.astype("<f8", copy=False).tobytes())
    for values in (f.z, f.m):
        if values is not None:
            if t % 10 != 1:
                out.write(struct.pack("<2d", *_range(values)))
            arr = np.array([-1e39 if v is None else v for v in values], dtype="<f8")
            out.write((arr[order] if order else arr).tobytes())
    return out.getvalue()


def _shape_bytes(layer):
    rows = [f for f in layer.features if f.geometry is not None]
    families = {
        Point: 1,
        MultiPoint: 8,
        LineString: 3,
        MultiLineString: 3,
        Polygon: 5,
        MultiPolygon: 5,
    }
    types = {families.get(type(f.geometry)) for f in rows}
    _require(len(types) <= 1 and None not in types, "Use one geometry family per Shapefile.")
    base = next(iter(types), 0)
    z = any(f.z is not None for f in rows)
    m = any(f.m is not None for f in rows)
    _require(
        all((f.z is not None) == z and (f.m is not None) == m for f in rows),
        "Use the same dimensions throughout a Shapefile.",
    )
    _require(
        all(v is None or v >= -1e38 for f in rows for v in (f.m or [])),
        "Use GeoPackage for measures below the Shapefile no-data threshold.",
    )
    t = base + (10 if z else 20 if m else 0)
    bounds = _bounds(layer) if rows else (0,) * 4
    zr = _range(v for f in rows for v in f.z) if z else (0, 0)
    mr = _range(v for f in rows for v in f.m) if m else (0, 0)
    shp, shx = io.BytesIO(), io.BytesIO()
    for i, f in enumerate(layer.features, 1):
        record = _record_bytes(f, t)
        size = len(record) // 2
        shx.write(struct.pack(">ii", 50 + shp.tell() // 2, size))
        shp.write(struct.pack(">ii", i, size))
        shp.write(record)

    def finish(stream):
        return (
            struct.pack(">i20xi", 9994, 50 + stream.tell() // 2)
            + struct.pack("<ii8d", 1000, t, *bounds, *zr, *mr)
            + stream.getvalue()
        )

    return finish(shp), finish(shx)


def _zip_bytes(layers):
    output = io.BytesIO()
    used = set()
    total = 0
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for layer in layers:
            name = layer.name
            _require(
                not re.search(r'[/\\:*?"<>|\x00-\x1f]', name)
                and name not in (".", "..")
                and name.casefold() not in used,
                "Use distinct simple Shapefile names.",
            )
            used.add(name.casefold())
            shp, shx = _shape_bytes(layer)
            files = {"shp": shp, "shx": shx, "dbf": _dbf_bytes(layer), "cpg": b"UTF-8"}
            if layer.wkt or layer.crs:
                files["prj"] = (layer.wkt or _wkt(layer.crs)).encode()
            for ext, data in files.items():
                total += len(data)
                _size(total)
                archive.writestr(name + "." + ext, data)
    return output.getvalue()


# OGC GeoPackage 1.2–1.4, StandardGeoPackageBinary and ISO SQL/MM WKB.
def _wkb(r, budget, z, m, depth=0, parent=None):
    _require(depth < 64)
    endian = r.take(1)
    _require(endian in (b"\0", b"\1"))
    order = "<" if endian == b"\1" else ">"
    dims, code = divmod(r.unpack(order + "I")[0], 1000)
    _require(dims <= 3 and 1 <= code <= 7 and (parent is None or dims == parent))
    has_z, has_m = bool(dims & 1), bool(dims & 2)
    fmt = order + "d" * (2 + has_z + has_m)

    def count():
        return r.unpack(order + "I")[0]

    def position(point=False):
        p = r.unpack(fmt)
        if point and all(math.isnan(c) for c in p):
            return ()
        _finite(p)
        if has_z:
            z.append(p[2])
        if has_m:
            m.append(p[-1])
        return p[:2]

    def line():
        n = count()
        budget.add(points=n)
        _require(n * struct.calcsize(fmt) <= r.left())
        return [position() for _ in range(n)]

    if code == 1:
        xy = position(True)
        budget.add(points=int(bool(xy)))
        g = Point(xy) if xy else Point()
    elif code == 2:
        g = LineString(line())
    elif code == 3:
        n = count()
        budget.add(parts=n)
        rings = []
        for _ in range(n):
            ring = line()
            _ring(ring)
            rings.append(ring)
        g = _make(2, rings)
    else:
        n = count()
        budget.add(parts=n)
        _require(n * 5 <= r.left())
        parts = []
        for _ in range(n):
            part, _ = _wkb(r, budget, z, m, depth + 1, dims)
            if code != 7:
                _require(type(part) is _TYPES[code - 4] and not part.is_empty)
            parts.append(part)
        g = _make(code - 1, parts)
    return g, dims


def _binary(data, srid, budget):
    r = _Reader(data)
    magic, version, flags = r.unpack("<2sBB")
    env = (flags >> 1) & 7
    empty = bool(flags & 16)
    _require(
        magic == b"GP" and version == 0 and flags < 32 and env <= 4,
        "Export standard GeoPackage geometries without extensions.",
    )
    order = "<" if flags & 1 else ">"
    _require(r.unpack(order + "i")[0] == srid, "Check the coordinate system of each geometry.")
    _finite(r.unpack(order + "d" * (0, 4, 6, 6, 8)[env]))
    z, m = [], []
    g, dims = _wkb(r, budget, z, m)
    _require(not r.left() and g.is_empty == empty)
    return Feature(g, {}, None, z if dims & 1 else None, m if dims & 2 else None)


def _binary_bytes(f, srid):
    if f.geometry is None:
        return None
    out = io.BytesIO()
    empty = f.geometry.is_empty
    out.write(struct.pack("<2sBBi", b"GP", 0, 17 if empty else 3, srid))
    if not empty:
        x, y, u, v = f.geometry.bounds
        out.write(struct.pack("<4d", x, u, y, v))
    dims = int(f.z is not None) + 2 * int(f.m is not None)
    extras = [iter(seq) for seq in (f.z, f.m) if seq is not None]
    fmt = "<" + "d" * (2 + len(extras))

    def coords(points):
        out.write(struct.pack("<I", len(points)))
        for p in points:
            out.write(struct.pack(fmt, *p, *(next(seq) for seq in extras)))

    def geometry(g):
        code = _TYPES.index(type(g)) + 1
        out.write(struct.pack("<BI", 1, 1000 * dims + code))
        if code == 1:
            if g.is_empty:
                out.write(struct.pack(fmt, *([math.nan] * (2 + len(extras)))))
            else:
                out.write(struct.pack(fmt, g.x, g.y, *(next(seq) for seq in extras)))
        elif code == 2:
            coords(g.coords)
        elif code == 3:
            rings = [] if g.is_empty else [g.exterior, *g.interiors]
            out.write(struct.pack("<I", len(rings)))
            for ring in rings:
                coords(ring.coords)
        else:
            out.write(struct.pack("<I", len(g.geoms)))
            for child in g.geoms:
                geometry(child)

    _require(f.m is None or None not in f.m, "Fill missing measures before writing GeoPackage.")
    geometry(f.geometry)
    return out.getvalue()


def _quote(name):
    _require(
        isinstance(name, str) and name and "\0" not in name, "Give each table and field a name."
    )
    return '"' + name.replace('"', '""') + '"'


def _package(data, budget):
    _require(data.startswith(b"SQLite format 3\0"), "Choose a complete GeoPackage file.")
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(data)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_BYTES)
        steps = iter(range(100_000))
        db.set_progress_handler(lambda: int(next(steps, None) is None), 10000)
        app = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
        _require(
            app == 0x47504B47 and 10200 <= version < 10500,
            "Use a GeoPackage from version 1.2 to 1.4.",
        )
        tables = {
            name
            for schema, name, kind, *_ in db.execute("PRAGMA table_list")
            if schema == "main" and kind == "table"
        }
        _require(
            {"gpkg_contents", "gpkg_geometry_columns", "gpkg_spatial_ref_sys"} <= tables,
            "Check the GeoPackage metadata tables.",
        )
        layers = []
        for name, sid in db.execute(
            "SELECT table_name,srs_id FROM gpkg_contents WHERE data_type='features'"
        ):
            _require(name in tables)
            column, geom_type, gsid, z, m = db.execute(
                "SELECT column_name,geometry_type_name,srs_id,z,m FROM gpkg_geometry_columns "
                "WHERE table_name=?",
                (name,),
            ).fetchone()
            _require(sid == gsid and z in (0, 1, 2) and m in (0, 1, 2))
            org, num, wkt = db.execute(
                "SELECT organization,organization_coordsys_id,definition "
                "FROM gpkg_spatial_ref_sys WHERE srs_id=?",
                (sid,),
            ).fetchone()
            code = int(num) if org.upper() == "EPSG" else None
            if sid == 0:
                code = 0
            if code is None and wkt and wkt.lower() != "undefined":
                code = from_prj(wkt)
            info = list(db.execute(f"PRAGMA table_info({_quote(name)})"))
            (pk,) = [k for _, k, _, _, _, primary in info if primary]
            keys = [k for _, k, *_ in info if k not in (pk, column)]
            bools = {k for _, k, t, *_ in info if t.upper() == "BOOLEAN"}
            _require(column in [r[1] for r in info] and pk != column)
            columns = ",".join(map(_quote, [pk, column, *keys]))
            features = []
            for fid, blob, *values in db.execute(f"SELECT {columns} FROM {_quote(name)}"):
                budget.add(rows=1)
                f = Feature(None, {}) if blob is None else _binary(blob, sid, budget)
                if f.geometry is not None:
                    _require(geom_type.upper() in ("GEOMETRY", f.geometry.geom_type.upper()))
                    _require(z in (2, int(f.z is not None)) and m in (2, int(f.m is not None)))
                _finite(v for v in values if isinstance(v, float))
                f.values = {
                    k: bool(v) if k in bools and v is not None else v for k, v in zip(keys, values)
                }
                f.id = fid
                features.append(f)
            layers.append(
                Layer(name, code, keys, features, wkt=wkt if sid not in (-1, 0) else None)
            )
        _require(layers, "Choose a GeoPackage with at least one vector table.")
        return layers


_SCHEMA = """
PRAGMA application_id=1196444487;
PRAGMA user_version=10300;
PRAGMA foreign_keys=ON;
CREATE TABLE gpkg_spatial_ref_sys (
    srs_name TEXT NOT NULL, srs_id INTEGER NOT NULL PRIMARY KEY, organization TEXT NOT NULL,
    organization_coordsys_id INTEGER NOT NULL, definition TEXT NOT NULL, description TEXT);
CREATE TABLE gpkg_contents (
    table_name TEXT NOT NULL PRIMARY KEY, data_type TEXT NOT NULL, identifier TEXT UNIQUE,
    description TEXT DEFAULT '', last_change DATETIME NOT NULL
    DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE,
    srs_id INTEGER REFERENCES gpkg_spatial_ref_sys(srs_id));
CREATE TABLE gpkg_geometry_columns (
    table_name TEXT NOT NULL REFERENCES gpkg_contents(table_name), column_name TEXT NOT NULL,
    geometry_type_name TEXT NOT NULL, srs_id INTEGER NOT NULL REFERENCES gpkg_spatial_ref_sys,
    z TINYINT NOT NULL, m TINYINT NOT NULL,
    PRIMARY KEY(table_name,column_name), UNIQUE(table_name));
"""


def _package_bytes(layers):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(_SCHEMA)
        insert = "INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,NULL)"
        db.executemany(
            insert,
            [
                ("Undefined Cartesian", -1, "NONE", -1, "undefined"),
                ("Undefined Geographic", 0, "NONE", 0, "undefined"),
                ("WGS 84", 4326, "EPSG", 4326, _wkt(4326)),
            ],
        )
        refs = {-1, 0, 4326}
        for layer in layers:
            sid = layer.crs if layer.crs is not None else -1
            _require(
                isinstance(sid, int) and not (sid == -1 and layer.wkt),
                "Assign a supported EPSG system before saving this layer.",
            )
            if sid not in refs:
                definition = layer.wkt or _wkt(sid)
                db.execute(insert, (f"EPSG:{sid}", sid, "EPSG", sid, definition))
                refs.add(sid)
            _package_table(db, layer, sid)
        db.commit()
        return db.serialize()


def _package_table(db, layer, sid):
    keys = _keys(layer)
    used = {k.casefold() for k in keys}
    _require(len(used) == len(keys), "Give the GeoPackage fields distinct names.")
    pk, column = "fid", "geom"
    while pk in used:
        pk += "_"
    while column in used:
        column += "_"
    name = layer.name
    _require(not name.lower().startswith(("sqlite_", "gpkg_")), "Choose a non-reserved table name.")
    rows = [f for f in layer.features if f.geometry is not None]
    kinds = {f.geometry.geom_type.upper() for f in rows}
    geom = next(iter(kinds)) if len(kinds) == 1 else "GEOMETRY"
    defs = [f"{pk} INTEGER PRIMARY KEY AUTOINCREMENT", f"{column} {geom}"]
    for k in keys:
        defs.append(_quote(k) + " " + _column(f.values.get(k) for f in layer.features))
    table = _quote(name)
    db.execute(f"CREATE TABLE {table} ({','.join(defs)})")
    db.execute(
        "INSERT INTO gpkg_contents (table_name,data_type,identifier,min_x,min_y,max_x,"
        "max_y,srs_id) VALUES (?,'features',?,?,?,?,?,?)",
        (name, name, *_bounds(layer), sid),
    )

    def dimension(attr):
        flags = {getattr(f, attr) is not None for f in rows}
        return 2 if len(flags) > 1 else int(True in flags)

    db.execute(
        "INSERT INTO gpkg_geometry_columns VALUES (?,?,?,?,?,?)",
        (name, column, geom, sid, dimension("z"), dimension("m")),
    )
    placeholders = ",".join(["?"] * (len(keys) + 2))
    seen = {f.id for f in layer.features if f.id is not None}
    _require(all(type(i) is int for i in seen), "Use integer feature IDs in GeoPackage.")
    new = 1
    for f in layer.features:
        fid = f.id
        if fid is None:
            while new in seen:
                new += 1
            fid = new
            new += 1
        db.execute(
            f"INSERT INTO {table} VALUES ({placeholders})",
            (fid, _binary_bytes(f, sid), *(f.values.get(k) for k in keys)),
        )
