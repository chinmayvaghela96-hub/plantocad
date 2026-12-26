"""Map files on a sheet, and out again as another kind of file."""

import math
import re
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.geometry import MultiLineString, MultiPoint, MultiPolygon

from ..model import DrawingError
from ..site.drawing import SOFT, Drawing, number
from . import cad, crs, vector
from .vector import Feature, Layer

SAVED = {"geojson": "application/geo+json", "shp": "application/zip",
         "gpkg": "application/geopackage+sqlite3"}
KINDS = ["pdf", "dwg", "dxf", "xlsx", *SAVED]
SYSTEMS = ("auto", "file", "utm", "4326", "3857")
PALETTE = ("#3f7fb3", "#c2703d", "#5b9a5f", "#a8577e", "#8a7a3b", "#5d6bb0", "#3d9a94", "#b3524c")
CODES = (150, 30, 100, 220, 42, 170, 130, 12)
ROWS = 200  # of a table on the page and on paper; the Excel file has them all
FINE = 60_000  # points that a page draws at ease
CAD = {"areas", "lines", "words"}  # what gis/cad.py makes of a drawing
NAME = re.compile(r"(^|_)(name|label|title|text|plot_?no|survey_?no|ward)($|_)", re.I)


@dataclass
class Wish:
    own: str = "auto"  # the system of the file: auto, local or an EPSG number
    to: str = "auto"
    known: str = ""
    way: str = "auto"
    words: str = "auto"  # the field that is written on the map


def read(content: bytes, name: str) -> list[Layer]:
    if name.lower().endswith((".dwg", ".dxf")):
        return cad.read(content, name)
    return vector.read(content, name)


def called(code) -> str:
    if code in (None, 0, -1):
        return "own grid, place unknown"
    if code == 4326:
        return "WGS 84, degrees"
    if code == 3857:
        return "Web Mercator"
    if isinstance(code, int) and code in crs._ZONES:
        return f"UTM zone {code - 32600}N on WGS 84"
    return f"EPSG {code}" if isinstance(code, int) else str(code)


def _known(code) -> bool:
    return isinstance(code, int) and (code in crs._ZONES or code in (4326, 3857))


def _box(layers) -> np.ndarray:
    shapes = [f.geometry for a in layers for f in a.features if f.geometry is not None]
    box = shapely.total_bounds(shapes) if shapes else np.array([math.nan] * 4)
    if not np.isfinite(box).all():
        raise DrawingError("There is no shape in this file, only a table.")
    return box


def _zone(layers) -> int | None:
    """The UTM zone of the middle, when all of it lies near enough."""
    boxes = [_box([a]) for a in layers if any(f.geometry is not None and not f.geometry.is_empty
                                              for f in a.features)]
    codes = [a.crs for a in layers if any(f.geometry is not None and not f.geometry.is_empty
                                          for f in a.features)]
    points = [crs.inverse(x, y, c) for (a, b, d, e), c in zip(boxes, codes)
              for x, y in ((a, b), (d, e), (a, e), (d, b))]
    lon, lat = np.array(points).T
    if lat.min() < 0 or lat.max() > 84 or np.ptp(lon) > 9:
        return None
    return 32600 + crs.utm_zone((lon.min() + lon.max()) / 2, (lat.min() + lat.max()) / 2)


def prepare(layers: list[Layer], wish: Wish) -> tuple[list[Layer], object, list[str]]:
    """The layers in the system that is asked for, the fit to known points, and what was done."""
    said = []
    if wish.own != "auto":
        code = None if wish.own == "local" else int(wish.own)
        was = {a.crs for a in layers if a.crs not in (None, 0, -1, code)}
        if was:
            said.append(f"The file says {' and '.join(sorted(map(called, was)))}. "
                        f"You set {called(code)}, and that was used.")
        layers = [replace(a, crs=code, wkt=None) for a in layers]
    made, known = None, cad.pairs(wish.known)
    if known:
        if any(a.crs == 4326 for a in layers) and wish.own != "4326":
            raise DrawingError("This file has its place already, in degrees. Known points are for "
                               "a drawing without one.")
        code = next((a.crs for a in layers), None) if wish.own != "local" else None
        if code == 4326:
            raise DrawingError("Give the known points in metres, for example in UTM.")
        layers, made = cad.place(layers, known, wish.way, code)
    if wish.to == "file":
        return layers, made, said
    if not all(_known(a.crs) for a in layers):
        if wish.to != "auto":
            raise DrawingError("Say first in which system the file is, under “The file is in”.")
        return layers, made, said
    code = int(wish.to) if wish.to.isdigit() else None
    if code is None:
        same = {a.crs for a in layers}
        if wish.to == "auto" and len(same) == 1 and same <= set(crs._ZONES):
            return layers, made, said
        code = _zone(layers)
        if code is None:
            if wish.to == "utm":
                raise DrawingError("This map is too wide for one UTM zone, or south of the "
                                   "equator. Take degrees or Web Mercator.")
            code = 4326
            said.append("The map is too wide for one zone in metres. It is shown in degrees.")
    return [a if a.crs == code else crs.to(a, code) for a in layers], made, said


def _family(g) -> str:
    return "" if g is None or g.is_empty else {
        "Point": "points", "MultiPoint": "points", "LineString": "lines",
        "LinearRing": "lines", "MultiLineString": "lines", "Polygon": "areas",
        "MultiPolygon": "areas"}.get(g.geom_type, "mixed")


def _simple(name: str) -> str:
    return re.sub(r'[/\\:*?"<>|\x00-\x1f]+', "-", name).strip(" .")[:60] or "layer"


def split(layers: list[Layer]) -> list[Layer]:
    """A Shapefile holds one kind of shape. A layer with more of them becomes several."""
    out, used = [], set()
    for a in layers:
        rows: dict[str, list[Feature]] = {}
        for f in a.features:
            kind = _family(f.geometry)
            if kind != "mixed":
                rows.setdefault(kind, []).append(f)
                continue
            for part in ("areas", "lines", "points"):
                inside = [g for g in _flat(f.geometry) if _family(g) == part]
                if inside:
                    make = {"areas": MultiPolygon, "lines": MultiLineString,
                            "points": MultiPoint}[part]
                    rows.setdefault(part, []).append(Feature(make(inside), f.values))
        nothing = rows.pop("", [])
        if not rows:
            rows["table"] = []
        for n, (kind, features) in enumerate(rows.items()):
            if not n:
                features = features + [replace(f, geometry=None, z=None, m=None) for f in nothing]
            flat = {f.z is None for f in features if f.geometry is not None}
            even = {f.m is None for f in features if f.geometry is not None}
            features = [replace(f, id=None, z=f.z if len(flat) == 1 else None,
                                m=f.m if len(even) == 1 else None) for f in features]
            name = first = _simple(a.name if len(rows) == 1 else f"{a.name} {kind}")
            count = 2
            while name.casefold() in used:
                name, count = f"{first} {count}", count + 1
            used.add(name.casefold())
            out.append(replace(a, name=name, features=features))
    return out


def _flat(g):
    for part in getattr(g, "geoms", [g]):
        if hasattr(part, "geoms"):
            yield from _flat(part)
        elif not part.is_empty:
            yield part


def save(layers: list[Layer], kind: str) -> bytes:
    if kind == "geojson" and len(layers) > 1:
        if len({a.crs for a in layers}) > 1:
            raise DrawingError("These layers are in different systems. Choose one under “Save in”.")
        keys = list(dict.fromkeys(["map_layer", *(k for a in layers for k in a.fields)]))
        rows = [replace(f, id=None, m=None, values={"map_layer": a.name, **f.values})
                for a in layers for f in a.features]
        layers = [replace(layers[0], name="map", fields=keys, features=rows)]
    if kind == "geojson":
        layers = [replace(a, features=[replace(f, m=None) for f in a.features]) for a in layers]
    if kind == "shp":
        layers = split(layers)
    if kind == "gpkg":
        layers = [replace(a, crs=a.crs if _known(a.crs) else None,
                          wkt=None if _known(a.crs) or not isinstance(a.crs, int) else a.wkt,
                          features=[f if type(f.id) is int else replace(f, id=None)
                                    for f in a.features]) for a in layers]
    return vector.write(layers, kind)


def _short(layers: list[Layer]) -> list[str]:
    """Field names that a Shapefile cannot hold."""
    return sorted({k for a in layers for k in a.fields if len(k) > 10 or
                   re.search(r"[^A-Za-z0-9_]", k)})


def _long(a: Layer) -> bool:
    return any(isinstance(v, str) and len(v.encode()) > 254 for f in a.features
               for v in f.values.values())


def draw(layers: list[Layer], wish: Wish, whole=False, rows=False) -> list[Drawing]:
    """First sheet all layers, then one for each. ``whole``: every point, for a file. ``rows``:
    every value, for Excel."""
    layers, made, said = prepare(layers, wish)
    names = [f"{n}. {a.name}"[:40] for n, a in enumerate(layers, 1)]
    out = [_sheet(layers, range(len(layers)), "All layers" if len(layers) > 1 else layers[0].name,
                  wish, whole, rows)]
    if len(layers) > 1:
        out += [_sheet([a], [n], names[n], wish, whole, rows) for n, a in enumerate(layers)
                if any(_family(f.geometry) for f in a.features)]
    first = out[0]
    first.notes = [*said, *first.notes]
    if made:
        _fitted(first, made, cad.pairs(wish.known), wish.way)
    for d in out:
        d.more |= {"kinds": KINDS}
    return out


def _sheet(layers, numbers, name, wish, whole, rows) -> Drawing:
    box = _box(layers)
    code = layers[0].crs
    wide = max(box[2] - box[0], box[3] - box[1]) or (0.001 if code == 4326 else 10)
    pad = 0.03 * wide
    d = Drawing((box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad), name[:60],
                graph=code == 4326, digits=9 if code == 4326 else 4)
    points = sum(int(shapely.get_num_coordinates([f.geometry for f in a.features]).sum())
                 for a in layers)
    coarse = 0 if whole or points <= FINE else wide / 1500
    used: dict[str, int] = {}
    for n, a in zip(numbers, layers):
        drawn = "layer" in a.fields and a.name in CAD
        words = _words(a, wish)
        for f in a.features:
            key = str(f.values.get("layer") or a.name) if drawn else a.name
            layer = "G-" + (re.sub(r'[<>/\\":;?*|=`,]', "-", key)[:60] or "0")
            at = used.setdefault(layer, len(used) if drawn else n) % len(PALETTE)
            d.colors.setdefault(layer, CODES[at])
            _put(d, f, layer, PALETTE[at], coarse)
        if words and len(a.features) <= (5000 if whole else 400):
            for f in a.features:
                text = f.values.get(words)
                if text not in (None, "") and _family(f.geometry):
                    if _family(f.geometry) == "areas":
                        d.label(f.geometry, [(str(text)[:40], 2.2, False)], "G-TEXT", SOFT)
                    else:
                        p = f.geometry.representative_point()
                        d.text((p.x + d.mm(1), p.y + d.mm(0.6)), str(text)[:60], "G-TEXT", 1.8,
                               color=SOFT, align="left")
    _tables(d, layers, rows)
    _judge(d, layers)
    if coarse:
        d.notes.append("The picture on the page leaves out fine detail. The files have every "
                       "point.")
    return d


def _words(a: Layer, wish: Wish) -> str:
    if wish.words == "none":
        return ""
    if wish.words != "auto":
        return next((k for k in a.fields if k.lower() == wish.words.lower()), "")
    if a.name == "words" and "text" in a.fields:
        return "text"
    return next((k for k in a.fields if NAME.search(k)), "")


def _put(d: Drawing, f: Feature, layer: str, color: str, coarse: float) -> None:
    for g in _flat(f.geometry) if f.geometry is not None else ():
        if coarse:
            if g.geom_type != "Point" and g.length < coarse:
                continue
            g = g.simplify(coarse, preserve_topology=False)
            if g.is_empty:
                continue
        for p in _flat(g):
            if p.geom_type == "Polygon":
                d.area(p, layer, color, color, 0.2, 0.25)
            elif p.geom_type == "Point":
                s = d.mm(0.7)
                d.line([(p.x - s, p.y), (p.x + s, p.y)], layer, color, 0.3)
                d.line([(p.x, p.y - s), (p.x, p.y + s)], layer, color, 0.3)
            else:
                d.line(p.coords, layer, color, 0.3)


def _tables(d: Drawing, layers, whole) -> None:
    rows = []
    for a in layers:
        metres = a if a.crs != 4326 else None
        if a.crs == 4326:
            zone = _zone([a]) if any(_family(f.geometry) for f in a.features) else None
            metres = crs.to(a, zone) if zone else None
        shapes = [f.geometry for f in metres.features if f.geometry is not None] if metres else []
        area = sum(g.area for g in shapes) / 1e4
        line = sum(g.length for g in shapes if _family(g) == "lines") / 1000
        kinds = sorted({_family(f.geometry) or "no shape" for f in a.features})
        rows.append([a.name, len(a.features), ", ".join(kinds),
                     number(area, 2 if area >= 1 else 4) if area else "",
                     number(line) if line else "", called(a.crs)])
    d.table("Layers", ["Layer", "Pieces", "Kind", "Area, ha", "Length, km", "System"], rows)
    for a in layers if len(layers) == 1 else ():
        if a.fields:
            keys = a.fields if whole else a.fields[:12]
            part = a.features if whole else a.features[:ROWS]
            d.table(f"Values of {a.name}"[:60], keys, [[_cell(f.values.get(k)) for k in keys]
                                                       for f in part])
            if len(part) < len(a.features) or len(keys) < len(a.fields):
                d.notes.append(f"The table shows {len(part)} of {len(a.features)} rows and "
                               f"{len(keys)} of {len(a.fields)} columns. Excel has all of them.")


def _cell(v):
    if v is None or isinstance(v, str):
        return "" if v is None else v[:200]
    return ("yes" if v else "no") if isinstance(v, bool) else (
        f"{v:.10g}" if isinstance(v, float) else str(v)[:60])


def _judge(d: Drawing, layers) -> None:
    lost = [a.name for a in layers if not _known(a.crs)]
    systems = {called(a.crs) for a in layers if _known(a.crs)}
    if lost:
        d.check(None, "The place on the earth is not known"
                + (f" for {', '.join(lost)[:80]}" if systems else ""),
                "Say in which system it is, or give points that you know in both.")
    if len(systems) > 1:
        d.check(False, "The layers lie in different systems", "Choose one under “Save in”.")
    elif systems and not lost:
        d.check(True, f"The place is known: {next(iter(systems))}")
    shapes = [f.geometry for a in layers for f in a.features if f.geometry is not None]
    bad = int((~shapely.is_valid(shapes)).sum())
    d.check(None if bad else True, f"{number(bad, 0)} of {number(len(shapes), 0)} shapes cross "
            "themselves" if bad else f"All {number(len(shapes), 0)} shapes are sound",
            "Their area can be wrong. They were left as they are." if bad else "")
    empty = sum(not _family(f.geometry) for a in layers for f in a.features)
    if empty:
        d.check(None, f"{number(empty, 0)} rows have no shape", "They stay in the table.")
    short = _short(layers)
    if short:
        d.notes.append("A Shapefile allows ten letters, digits and _ in a column name. These get "
                       f"a shorter name there: {', '.join(short[:8])}"
                       f"{' and more' if len(short) > 8 else ''}. GeoPackage keeps them.")
    if any(map(_long, layers)):
        d.notes.append("Some texts are too long for a Shapefile. Take GeoPackage or GeoJSON.")
    if any(f.z is not None or f.m is not None for a in layers for f in a.features):
        d.notes.append("The heights stay in the map files. The CAD drawing is flat.")
    for text in dict.fromkeys(t for a in layers for t in a.notes):
        if "coordinate system" not in text:
            d.notes.append(text)
    if any(a.crs in crs._ZONES for a in layers):
        d.notes.append("Lengths in UTM are up to 0.04 % shorter than on the ground in the middle "
                       "of a zone, and longer at its edge. Set out from ground measurements.")
    if any(a.crs == 3857 for a in layers):
        d.notes.append("Web Mercator is for pictures. Its lengths and areas are too large, in "
                       "Gujarat by about 9 % and 18 %.")


def _fitted(d: Drawing, made, known, way: str) -> None:
    turn = math.degrees(math.atan2(made.matrix[1, 0], made.matrix[0, 0]))
    size = math.sqrt(abs(np.linalg.det(made.matrix[:, :2])))
    off = np.hypot(*made.residuals.T)
    d.table("Known points", ["Point", "East", "North", "Off by, m", ""],
            [[str(n), f"{e:.3f}", f"{m:.3f}", f"{r:.3f}", "look here" if n - 1 in made.outliers
              else ""] for n, ((_, _, e, m), r) in enumerate(zip(known, off), 1)])
    d.table("The fit", None, [["Turned by", f"{turn:.4f}°"], ["Size times", f"{size:.6f}"],
                              ["Middle error (RMS)", f"{made.rms:.3f} m"]])
    if way == "auto":
        way = "shift" if len(known) == 1 else "similar"
    spare = len(known) - {"shift": 1, "similar": 2, "affine": 3}[way]
    if spare < 1:
        d.check(None, "No known point is left to check the others",
                "Give at least one more. A typing mistake cannot be seen now.")
    else:
        d.check(not made.outliers and made.rms < 0.5, f"The known points fit to {made.rms:.3f} m",
                "Look at the points marked in the table." if made.outliers else
                "More than half a metre. Compare the points." if made.rms >= 0.5 else "")
    if abs(size - 1) > 0.002:
        d.check(None, f"The drawing was made {size:.4f} times as large",
                "Its unit or its scale may be wrong.")
    if np.linalg.det(made.matrix[:, :2]) < 0:
        d.check(False, "The drawing was mirrored", "East and north may be swapped.")
    d.notes += made.notes
