"""Plots of land out of a drawing, in metres."""

import re
from collections import defaultdict

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon

from .. import dwg, dxf_reader, pdf_reader
from ..model import DrawingError

_LAND = re.compile(r"plot|bound|site|propert|land|survey|parcel|block|khata|compound|limit", re.I)
_NOTE = re.compile(r"\b1\s*:\s*(\d{2,5})\b")
SMALLEST = 15.0  # square metres


def shapes(content: bytes, name: str, page: int = 1) -> tuple[list, float, list[str]]:
    """Every closed shape of a drawing with its layer, in metres; the size of the sheet; notes."""
    ending = name.rpartition(".")[2].lower()
    notes = []
    if ending == "pdf":
        found = pdf_reader.read_pdf(content, page)
        if found["is_scan"]:
            raise DrawingError("This page is a picture. Open a PDF saved from CAD, a DWG or DXF, "
                               "or type the size of the plot.")
        scales = {int(m) for i in found["items"] if i.kind == "text"
                  for m in _NOTE.findall(i.text)}
        if len(scales) != 1:
            raise DrawingError("The scale of this PDF is not clear. Open the DWG or DXF, or type "
                               "the size of the plot.")
        unit = scales.pop() * 0.0254 / 72
        notes.append(f"The size comes from the scale 1:{round(unit * 72 / 0.0254)} that is "
                     "written on the sheet. Compare one side.")
        whole = found["size"][0] * found["size"][1] * unit ** 2
    elif ending in ("dwg", "dxf"):
        found = dxf_reader.read_dxf(dwg.to_dxf(content) if ending == "dwg" else content)
        unit = (found["mm_per_unit"] or 0) / 1000
        whole = float("inf")
    else:
        raise DrawingError("Open the plot as DWG, DXF or PDF.")
    closed = _closed(found["items"])
    if not closed:
        raise DrawingError("No closed boundary was found. Draw the plot as one closed line, or "
                           "type its size.")
    if not unit:
        size = max(np.ptp(np.array(p.exterior.coords), axis=0).max() for _, p in closed)
        unit = 0.001 if size > 5000 else 1.0
        notes.append(f"The file does not say its unit. {'Millimetres' if unit < 1 else 'Metres'} "
                     "fit the size. Compare one side.")
    return [(k, shapely.affinity.scale(p, unit, unit, origin=(0, 0))) for k, p in closed], \
        whole, notes


def pick(found: list, whole: float) -> list[Polygon]:
    """Those that can be land, the likeliest first."""
    out = [(bool(_LAND.search(layer)), p) for layer, p in found
           if SMALLEST <= p.area < 0.8 * whole]
    if not out:
        raise DrawingError("No closed boundary has the size of a plot. Check the unit of the "
                           "drawing, or type the size.")
    out.sort(key=lambda a: (-a[0], -a[1].area))
    kept: list[Polygon] = []
    for _, p in out:
        if not any(p.symmetric_difference(k).area < 0.01 * k.area for k in kept[-40:]):
            kept.append(p)
        if len(kept) == 60:
            break
    return kept


def read(content: bytes, name: str, page: int = 1) -> tuple[list[Polygon], list[str]]:
    """Closed shapes that can be land, the likeliest first, moved near to 0,0."""
    found, whole, notes = shapes(content, name, page)
    kept = pick(found, whole)
    x, y, *_ = kept[0].bounds
    return [shapely.affinity.translate(p, -x, -y) for p in kept], notes


def _closed(items) -> list[tuple[str, Polygon]]:
    out, loose = [], defaultdict(list)
    for i in items:
        if i.kind != "poly" or len(i.pts) < 2:
            if i.kind == "arc":
                loose[i.src].append(LineString(i.outline_points()))
            continue
        p = np.array(i.pts)
        if len(p) > 3 and (i.closed or np.hypot(*(p[0] - p[-1])) < 1e-3 * np.ptp(p, axis=0).max()) \
                or len(p) == 3 and i.closed:
            shape = Polygon(p)
            shape = shape if shape.is_valid else shapely.make_valid(shape)
            shape = max(shapely.get_parts(shape), key=lambda g: g.area)
            if shape.geom_type == "Polygon" and shape.area > 0:
                out.append((i.src, Polygon(shape.exterior)))
        else:
            loose[i.src].append(LineString(p))
    for layer, lines in loose.items():
        if _LAND.search(layer) and len(lines) < 5000:
            whole = shapely.union_all(shapely.snap(lines, shapely.MultiLineString(lines), 1e-6))
            out += [(layer, Polygon(p.exterior)) for p in shapely.get_parts(
                shapely.polygonize([whole]))]
    return out


def typed(width: float, depth: float, width2: float = 0, depth2: float = 0) -> Polygon:
    """Front side at the bottom. With other sizes for back and right it is a crooked plot."""
    return Polygon([(0, 0), (width, 0), (width2 or width, depth2 or depth), (0, depth)])


def sides(plot: Polygon, bend: float = 12.0) -> list[np.ndarray]:
    """The sides of a plot, counter-clockwise. Small bends stay one side."""
    p = np.array(shapely.geometry.polygon.orient(plot.simplify(0.02)).exterior.coords)[:-1]
    step = np.roll(p, -1, 0) - p
    turn = np.degrees(np.arctan2(step[:, 1], step[:, 0]))
    corner = np.abs((turn - np.roll(turn, 1) + 180) % 360 - 180) > bend
    if corner.sum() < 3:
        return [np.array([a, b]) for a, b in zip(p, np.roll(p, -1, 0))]
    first = np.flatnonzero(corner)
    out = []
    for a, b in zip(first, [*first[1:], first[0] + len(p)]):
        out.append(p[np.arange(a, b + 1) % len(p)])
    return out


def facing(side: np.ndarray) -> np.ndarray:
    """Unit direction out of the plot, for a counter-clockwise side."""
    d = side[-1] - side[0]
    return np.array([d[1], -d[0]]) / max(np.hypot(*d), 1e-9)
