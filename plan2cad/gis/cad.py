"""A CAD drawing as map layers, and its place on the earth from points that are known in both."""

import re
from dataclasses import replace

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon

from .. import dwg, dxf_reader
from ..model import DrawingError
from .crs import Fit, fit
from .vector import MAX_FEATURES, Feature, Layer

FIELDS = ["layer", "text", "size"]


def read(content: bytes, name: str) -> list[Layer]:
    """Areas, lines and words of a drawing, in metres. Heights are not kept."""
    if name.lower().endswith(".dwg"):
        content = dwg.to_dxf(content)
    found = dxf_reader.read_dxf(content)
    unit, notes = (found["mm_per_unit"] or 0) / 1000, []
    shapes: dict[str, list] = {"areas": [], "lines": [], "words": []}
    for i in found["items"]:
        text, size = None, None
        if i.kind == "text":
            if not i.text.strip():
                continue
            kind, g, text, size = "words", Point(i.pts[0]), i.text.strip(), i.h
        else:
            pts = i.pts if i.kind == "poly" else i.outline_points()
            pts = [p for n, p in enumerate(pts) if not n or p != pts[n - 1]]
            closed = i.closed or i.kind == "circle" or len(pts) > 3 and pts[0] == pts[-1]
            if closed and len(set(pts)) > 2:
                kind, g = "areas", Polygon(pts)
            elif len(pts) > 1:
                kind, g = "lines", LineString(pts)
            else:
                continue
        shapes[kind].append((g, {"layer": i.src or "0", "text": text, "size": size}))
    if not any(shapes.values()):
        raise DrawingError("Nothing was found in this drawing. Save it again as DXF or DWG.")
    if sum(map(len, shapes.values())) > MAX_FEATURES:
        raise DrawingError("This drawing is too large. Save only the part that you need.")
    if not unit:
        every = [g for part in shapes.values() for g, _ in part]
        box = shapely.total_bounds(every)
        unit = 0.001 if 5000 < max(box[2] - box[0], box[3] - box[1]) < 5e5 and (
            np.abs(box).max() < 1e5) else 1.0
        notes.append(f"The file does not say its unit. {'Millimetres' if unit < 1 else 'Metres'} "
                     "were taken. Measure one side.")
    out = []
    for kind, part in shapes.items():
        if part:
            moved = shapely.transform([g for g, _ in part], lambda c: c * unit)
            rows = [Feature(g, {**v, "size": v["size"] and round(v["size"] * unit, 4)}, n)
                    for n, (g, (_, v)) in enumerate(zip(moved, part), 1)]
            keep = [k for k in FIELDS if any(f.values[k] is not None for f in rows)]
            for f in rows:
                f.values = {k: f.values[k] for k in keep}
            out.append(Layer(kind, None, keep, rows, list(notes)))
    return out


def pairs(text: str) -> list[tuple[float, float, float, float]]:
    """``x y = east north``, one point on a line or with a semicolon between them."""
    out = []
    for row in filter(str.strip, re.split(r"[;\n]", text)):
        found = re.findall(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", row)
        rest = re.sub(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", "", row)
        if len(found) != 4 or re.sub(r"[\s,=:>/|()-]", "", rest):
            raise DrawingError(f"Write a known point as x y = east north, without commas inside "
                               f"the numbers. This one is not clear: {row.strip()[:60]}")
        out.append(tuple(map(float, found)))
    if len(out) > 500:
        raise DrawingError("Give at most 500 known points.")
    return out


def place(layers: list[Layer], known: list, kind: str, crs: int | None) -> tuple[list[Layer], Fit]:
    """The layers moved to where the known points are. Metres on both sides."""
    if kind == "auto":
        kind = "shift" if len(known) == 1 else "similar"
    made = fit(known, kind)
    m = made.matrix
    if abs(np.linalg.det(m[:, :2])) < 1e-9:
        raise DrawingError("The known points do not fit together. Look for one typed twice.")
    out = []
    for layer in layers:
        moved = shapely.transform([f.geometry for f in layer.features],
                                  lambda c: c @ m[:, :2].T + m[:, 2])
        out.append(replace(layer, crs=crs, wkt=None, notes=list(layer.notes), features=[
            replace(f, geometry=g, values=dict(f.values)) for f, g in zip(layer.features, moved)]))
    return out, made
