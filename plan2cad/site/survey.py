"""Survey points to a map: lines by code, contours, cut and fill, a profile, the land in 3D."""

import csv
import io
import math
import re
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import shapely
from openpyxl import load_workbook
from shapely.geometry import LineString, MultiPoint, Point, Polygon

from .. import dwg, dxf_reader
from ..cad_export import _Solid
from ..model import DrawingError
from .drawing import Drawing

MOST = 20000
STEPS = (0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 20, 50)
# What crews write for the things they measure: layer, colour, line or a mark, symbol.
CODES = (
    (r"^(C/?L|CENT(ER|RE)\s*LINE|RCL)", "CENTRE-LINE", "#b3261e", "line"),
    (r"^(ER|EOR|EDGE|RE|RD|ROAD|BT|EP\s*ROAD|CARR)", "ROAD-EDGE", "#4c5866", "line"),
    (r"^(KB|KERB|CURB|KRB)", "KERB", "#6b4f9a", "line"),
    (r"^(MED|DIV)", "MEDIAN", "#2f7d3a", "line"),
    (r"^(FP|FOOT|PATH)", "FOOTPATH", "#8a6d3b", "line"),
    (r"^(BLD|BLDG|BUILD|BL|HOUSE|HSE|SHED|BD|TEMPLE)", "BUILDING", "#1d2733", "close"),
    (r"^(CW|C/W|COMP|WALL|BW|RW|BOUND|PLOT|PB)", "WALL-BOUNDARY", "#a14a00", "line"),
    (r"^(FEN|FN|WIRE)", "FENCE", "#a14a00", "line"),
    (r"^(DR|DRAIN|SWD|GUTTER|NALA|NALLA|CANAL|TOE|TOP|BANK|RIVER|POND|LAKE)", "WATER", "#1259c3",
     "line"),
    (r"^(TR|TREE)", "TREE", "#2f7d3a", "mark"),
    (r"^(MH|MAN|CHAMBER|IC|INSP|SEWER)", "MANHOLE", "#6b4f9a", "mark"),
    (r"^(EP|E\.?P|POLE|ELEC|LP|LAMP|LIGHT|TP|TEL|HT|LT|TRANS)", "POLE", "#b3261e", "mark"),
    (r"^(BM|TBM|CP|STN|STA|CTRL|GCP)", "BENCH-MARK", "#b3261e", "mark"),
    (r"^(WELL|BORE|BW|TAP|VALVE|SV|HYD)", "WELL-VALVE", "#1259c3", "mark"),
    (r"^(SIGN|SB|HOARD)", "SIGN", "#a14a00", "mark"),
)
COLORS = {"CONTOUR": 33, "CONTOUR-MAIN": 30, "SPOT-LEVEL": 8, "CUT": 1, "FILL": 5, "GRID": 9,
          "ROAD-EDGE": 7, "BUILDING": 7, "TREE": 3, "WATER": 5, "CENTRE-LINE": 1, "KERB": 6,
          "WALL-BOUNDARY": 30, "POLE": 1, "MANHOLE": 6, "BENCH-MARK": 1, "PROFILE": 7}


@dataclass
class Points:
    xyz: np.ndarray
    codes: list[str]
    names: list[str]
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

_HEAD = {
    "x": r"^(e|east(ing)?|x|longitude\s*\(m\))\b", "y": r"^(n|north(ing)?|y)\b",
    "z": r"^(z|rl|r\.l|level|lvl|elev(ation)?|height|h|reduced)",
    "code": r"^(code|desc|remark|feat|type|note)",
    "name": r"^(p|pt|point|no|sr|s\.?\s*n|id|station|name|#)",
}


def read(content: bytes, name: str, order: str = "auto") -> Points:
    ending = name.rpartition(".")[2].lower()
    if ending in ("dwg", "dxf"):
        return _drawn(dwg.to_dxf(content) if ending == "dwg" else content)
    return _table(rows(content, name), order)


def rows(content: bytes, name: str) -> list[list[str]]:
    """The cells of a list, from CSV, text or Excel."""
    ending = name.rpartition(".")[2].lower()
    if ending in ("xlsx", "xlsm"):
        try:
            sheet = load_workbook(io.BytesIO(content), read_only=True, data_only=True).active
            out = [["" if v is None else str(v) for v in r] for r in sheet.iter_rows(
                values_only=True)]
        except Exception as exc:
            raise DrawingError("This Excel file could not be opened.") from exc
    elif ending in ("csv", "txt", "asc", "xyz", "pnt"):
        text = content.decode("utf-8-sig", "replace") if b"\0" not in content[:200] else \
            content.decode("utf-16", "replace")
        lines = [t for t in text.splitlines() if t.strip() and not t.lstrip().startswith("#")]
        mark = max(",;\t", key=lambda c: sum(c in t for t in lines[:50]))
        if sum(mark in t for t in lines[:50]) > 0.7 * len(lines[:50]):
            out = list(csv.reader(lines, delimiter=mark))
        else:
            out = [t.split(maxsplit=4) for t in lines]
    else:
        raise DrawingError("Open the list as CSV, TXT or Excel. A drawing can be DWG or DXF.")
    return [[c.strip() for c in r] for r in out if any(c.strip() for c in r)]


def _value(text: str) -> float | None:
    try:
        v = float(text.replace(" ", "").replace(",", ""))
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _table(rows: list[list[str]], order: str) -> Points:
    notes, where = [], {}
    for n, row in enumerate(rows[:15]):
        found = {}
        for i, cell in enumerate(row):
            for key, how in _HEAD.items():
                if key not in found and re.match(how, cell.strip().lower()):
                    found[key] = i
                    break
        if {"x", "y"} <= found.keys():
            where, rows = found, rows[n + 1:]
            break
    if not where:
        body = [r for r in rows if sum(_value(c) is not None for c in r) >= 3]
        if not body:
            raise DrawingError("No points were found. Each row needs a point number, easting, "
                               "northing and level.")
        count = Counter(map(len, body)).most_common(1)[0][0]
        body = [r for r in body if len(r) >= min(count, 4)]
        plain = [i for i in range(min(count, len(body[0]))) if np.mean(
            [i < len(r) and _value(r[i]) is not None for r in body]) > 0.9]
        # Four numbers in front: the first is the point number.
        first = 0 not in plain or len(plain) > 3
        plain = plain[1:4] if first and 0 in plain else plain[:3]
        if len(plain) < 3:
            raise DrawingError("The columns could not be told apart. Put point number, easting, "
                               "northing, level and code in this order, with these names on top.")
        a, b, c = plain
        p, q = (np.median([_value(r[i]) for r in body if _value(r[i]) is not None])
                for i in (a, b))
        if order == "auto":
            # Northings in India are millions of metres, eastings are below one million.
            north = p > 1e6 > q or not (q > 1e6 > p) and first
            if not (p > 1e6 > q or q > 1e6 > p):
                notes.append("The file does not name its columns. It was read as "
                             + ("number, northing, easting, level" if north else
                                "easting, northing, level")
                             + ". If the map is mirrored, change the order under More settings.")
        else:
            north = order == "north"
        where = {"y": a, "x": b, "z": c} if north else {"x": a, "y": b, "z": c}
        if first:
            where["name"] = 0
        rest = [i for i in range(count) if i > c]
        if rest:
            where["code"] = rest[0]
    out, codes, names, lost = [], [], [], 0
    for r in rows:
        x, y = (_value(r[where[k]]) if where[k] < len(r) else None for k in "xy")
        z = _value(r[where["z"]]) if "z" in where and where["z"] < len(r) else None
        if x is None or y is None:
            lost += 1
            continue
        out.append((x, y, np.nan if z is None else z))
        codes.append(r[where["code"]] if "code" in where and where["code"] < len(r) else "")
        names.append(r[where["name"]] if "name" in where and where["name"] < len(r) else "")
    if lost:
        notes.append(f"{lost} row{'s' if lost > 1 else ''} without a position left out.")
    return _clean(np.array(out, float).reshape(-1, 3), codes, names, notes)


def _drawn(content: bytes) -> Points:
    """Levels in a CAD file: points and blocks at their height, or numbers written on the map."""
    doc = dxf_reader.load(content)
    out, codes, written = [], [], []
    for e in doc.modelspace():
        kind = e.dxftype()
        if kind in ("POINT", "INSERT"):
            p = e.dxf.location if kind == "POINT" else e.dxf.insert
            if abs(p.z) > 1e-6:
                out.append((p.x, p.y, p.z))
                codes.append("" if e.dxf.layer == "0" else e.dxf.layer)
        elif kind in ("TEXT", "MTEXT") and re.fullmatch(r"[+-]?\d{1,4}\.\d{1,3}", (
                e.plain_text() or "").strip()):
            p = e.dxf.insert
            written.append((p.x, p.y, float(e.plain_text().strip())))
    notes = []
    if len(out) < 4:
        out, codes = written, [""] * len(written)
        notes.append("The levels were read from the numbers written on the drawing.")
    if len(out) < 4:
        raise DrawingError("No survey levels were found in this drawing. Open the point list of "
                           "the instrument as CSV, TXT or Excel.")
    return _clean(np.array(out, float), codes, [""] * len(out), notes)


def _clean(xyz, codes, names, notes) -> Points:
    if len(xyz) < 3:
        raise DrawingError("At least three points are needed.")
    if len(xyz) > MOST:
        raise DrawingError(f"This survey has {len(xyz):,} points. Up to {MOST:,} can be drawn. "
                           "Split it, or thin out the scan.")
    zero = np.isfinite(xyz[:, 2]) & (xyz[:, 2] == 0)
    if 0 < zero.sum() < 0.5 * len(xyz) and np.nanmin(np.abs(xyz[~zero, 2])) > 2:
        xyz[zero, 2] = np.nan
        notes.append(f"{zero.sum()} points with level 0 are drawn but not used for the ground.")
    return Points(xyz, codes, names, notes)


# --------------------------------------------------------------------------- #
# Ground
# --------------------------------------------------------------------------- #


@dataclass
class Ground:
    xyz: np.ndarray
    faces: np.ndarray  # three corners each, counter-clockwise

    def area(self) -> np.ndarray:
        a, b, c = (self.xyz[self.faces[:, i], :2] for i in range(3))
        return ((b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0]) / 2


def _code(text: str) -> tuple[str, str, str, str]:
    """Layer, colour, kind and the name of the line this point belongs to."""
    word = text.strip().upper()
    for how, layer, color, kind in CODES:
        if re.match(how, word):
            return layer, color, kind, word.split(" ")[0]
    return "", "", "", word


def strings(points: Points) -> list[tuple[str, str, bool, list[int]]]:
    """Lines through the points of one code, in the order they were measured."""
    groups: dict[str, list[int]] = {}
    look = {}
    for i, text in enumerate(points.codes):
        layer, color, kind, word = _code(text)
        if kind in ("line", "close"):
            groups.setdefault(word, []).append(i)
            look[word] = layer, color, kind
    out = []
    for word, ids in groups.items():
        layer, color, kind = look[word]
        p = points.xyz[ids, :2]
        gap = np.hypot(*np.diff(p, axis=0).T) if len(ids) > 1 else np.array([])
        usual = np.median(gap) if len(gap) else 0
        runs, run = [], [ids[0]]
        for n, g in enumerate(gap):
            order = points.codes[ids[n + 1]].upper()
            # A new line starts at a jump, or where the crew wrote so.
            if g > max(6 * usual, 1) or re.search(r"\s(ST|START|BEG|B)$", order):
                runs.append(run)
                run = []
            run.append(ids[n + 1])
        runs.append(run)
        for run in runs:
            if len(run) > 1:
                close = len(run) > 2 and (kind == "close" or bool(re.search(
                    r"\s(CL|CLS|CLOSE|C)$", points.codes[run[-1]].upper())))
                out.append((layer, color, close, run))
    return out


def ground(points: Points, lines) -> tuple[Ground, list[int]]:
    """Triangles between the points. Edges of roads, walls and drains stay edges."""
    good = np.flatnonzero(np.isfinite(points.xyz[:, 2]))
    if len(good) < 3:
        raise DrawingError("The survey has no levels, so no contours can be drawn.")
    xyz = points.xyz[good]
    wrong = [int(good[i]) for i in _odd(xyz)]
    keep = ~np.isin(good, wrong)
    xyz = xyz[keep]
    more = []
    spacing = math.sqrt(MultiPoint(xyz[:, :2]).convex_hull.area / len(xyz))
    for layer, _, close, run in lines:
        if layer == "BUILDING":
            continue
        run = [i for i in run if np.isfinite(points.xyz[i, 2]) and i not in wrong]
        for i, j in zip(run, run[1:] + run[:1] if close else run[1:]):
            a, b = points.xyz[i], points.xyz[j]
            n = min(int(np.hypot(*(b - a)[:2]) / max(spacing / 2, 0.2)), 60)
            more += [a + (b - a) * t for t in np.linspace(0, 1, n + 1)[1:-1]]
    if more and len(more) < 3 * MOST:
        xyz = np.concatenate([xyz, more])
    _, first = np.unique(np.round(xyz[:, :2], 3), axis=0, return_index=True)
    xyz = xyz[np.sort(first)]
    shapes = shapely.get_parts(shapely.delaunay_triangles(MultiPoint(xyz[:, :2])))
    if not len(shapes):
        raise DrawingError("All points lie on one line, so there is no ground between them.")
    corners = shapely.get_coordinates(shapes).reshape(-1, 4, 2)[:, :3]
    place = {tuple(p): i for i, p in enumerate(xyz[:, :2].tolist())}
    faces = np.array([[place[tuple(p)] for p in t] for t in corners.tolist()])
    out = Ground(xyz, faces)
    out.faces = np.where((out.area() < 0)[:, None], faces[:, ::-1], faces)
    return _trim(out, spacing), wrong


def _odd(xyz) -> list[int]:
    """Points far above or below everything around them: a wrong staff or prism height."""
    if len(xyz) < 12:
        return []
    tree = shapely.STRtree(shapely.points(xyz[:, :2]))
    reach = 3 * math.sqrt(max(MultiPoint(xyz[:, :2]).convex_hull.area, 1e-6) / len(xyz))
    a, b = tree.query(shapely.points(xyz[:, :2]), predicate="dwithin", distance=reach)
    off = np.zeros(len(xyz))
    order = np.argsort(a, kind="stable")
    a, b = a[order], b[order]
    start = np.searchsorted(a, np.arange(len(xyz) + 1))
    for i in range(len(xyz)):
        near = b[start[i]:start[i + 1]]
        near = near[near != i]
        if len(near) >= 4:
            # Against a plane through its neighbours, so a slope is no fault.
            d = xyz[near] - [*xyz[i, :2], 0]
            fit, *_ = np.linalg.lstsq(np.c_[d[:, :2], np.ones(len(d))], d[:, 2], rcond=None)
            rest = np.abs(d @ [-fit[0], -fit[1], 1] - fit[2])
            off[i] = abs(xyz[i, 2] - np.median(d[:, 2] - d[:, :2] @ fit[:2])) - 4 * np.median(rest)
    usual = np.median(np.abs(off[off != 0])) if (off != 0).any() else 0
    return [int(i) for i in np.flatnonzero(off > max(1.0, 8 * usual))][:max(3, len(xyz) // 50)]


def _trim(g: Ground, spacing: float) -> Ground:
    """Long thin triangles along the rim join points that do not belong together."""
    faces = g.faces
    p = g.xyz[:, :2]
    for _ in range(60):
        edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), 1)
        _, back, count = np.unique(edges, axis=0, return_inverse=True, return_counts=True)
        rim = (count[back.ravel()] == 1).reshape(3, -1).T
        sides = np.stack([np.hypot(*(p[faces[:, i]] - p[faces[:, (i + 1) % 3]]).T)
                          for i in range(3)], 1)
        long = sides.max(1)
        area = np.abs(Ground(g.xyz, faces).area())
        flat = 2 * area / np.maximum(long, 1e-9) < 0.12 * long
        worst = np.where(rim, sides, 0).max(1)
        bad = (worst >= long * 0.999) & ((worst > 8 * spacing) | flat & (worst > 5 * spacing))
        if not bad.any() or bad.sum() >= len(faces) - 1:
            break
        faces = faces[~bad]
    return Ground(g.xyz, faces)


def contours(g: Ground, step: float) -> list[tuple[float, LineString]]:
    """Exact lines on the triangles."""
    z = g.xyz[:, 2]
    out = []
    for level in np.arange(math.ceil(z.min() / step), math.floor(z.max() / step) + 1) * step:
        d = z - level
        d = np.where(np.abs(d) < 1e-7, 1e-7, d)  # a corner exactly at the level lies above it
        t = d[g.faces]
        up = (t > 0).sum(1)
        cuts = []
        for one in (1, 2):
            rows = np.flatnonzero(up == one)
            if not len(rows):
                continue
            lone = np.argmax((t[rows] > 0) == (one == 1), axis=1)
            a, b, c = (g.faces[rows, (lone + i) % 3] for i in range(3))
            ends = []
            for other in (b, c):
                lo, hi = np.minimum(a, other), np.maximum(a, other)  # the same from both sides
                share = d[lo] / (d[lo] - d[hi])
                ends.append(g.xyz[lo, :2] + (g.xyz[hi, :2] - g.xyz[lo, :2]) * share[:, None])
            cuts.append(np.stack(ends, 1))
        if cuts:
            merged = shapely.line_merge(shapely.multilinestrings(np.concatenate(cuts)))
            out += [(round(float(level), 3), p) for p in shapely.get_parts(merged)
                    if p.length > 1e-6]
    return out


def volumes(g: Ground, level: float) -> tuple[float, float]:
    """Cut above and fill below a flat level, exact for the triangles."""
    d = np.sort(g.xyz[g.faces, 2] - level, axis=1)[:, ::-1]
    a, b, c = d.T
    area = np.abs(g.area())
    whole = area * d.sum(1) / 3
    with np.errstate(divide="ignore", invalid="ignore"):
        top = area * a ** 3 / (3 * (a - b) * (a - c))
        low = area * (-c) ** 3 / (3 * (a - c) * (b - c))
    cut = np.where(c >= 0, whole, np.where(a <= 0, 0, np.where(b <= 0, top, whole + low)))
    return float(np.nansum(cut)), float(np.nansum(cut - whole))


def _parts(g: Ground, level: float):
    """The land above and below a level."""
    d = g.xyz[g.faces, 2] - level
    p = g.xyz[g.faces, :2]
    above, below = list(shapely.polygons(p[(d >= 0).all(1)])), list(
        shapely.polygons(p[(d <= 0).all(1)]))
    for h, t in zip(d[((d > 0).any(1)) & ((d < 0).any(1))], p[((d > 0).any(1)) & (
            (d < 0).any(1))]):
        up, down = [], []
        for i in range(3):
            j = (i + 1) % 3
            if h[i] >= 0:
                up.append(t[i])
            if h[i] <= 0:
                down.append(t[i])
            if h[i] * h[j] < 0:
                at = t[i] + (t[j] - t[i]) * h[i] / (h[i] - h[j])
                up.append(at)
                down.append(at)
        above += [Polygon(up)] if len(up) > 2 else []
        below += [Polygon(down)] if len(down) > 2 else []
    return tuple(shapely.union_all(shapely.set_precision(s, 1e-4)) if s else Polygon()
                 for s in (above, below))


def heights(g: Ground, at: np.ndarray) -> np.ndarray:
    """Ground level at places, nan outside."""
    tree = shapely.STRtree(shapely.polygons(g.xyz[g.faces, :2]))
    n, m = tree.query(shapely.points(at), predicate="intersects")
    out = np.full(len(at), np.nan)
    a, b, c = (g.xyz[g.faces[m, i]] for i in range(3))
    q = at[n]
    full = (b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0]
    u = ((q - a[:, :2])[:, 0] * (c - a)[:, 1] - (q - a[:, :2])[:, 1] * (c - a)[:, 0]) / full
    v = ((b - a)[:, 0] * (q - a[:, :2])[:, 1] - (b - a)[:, 1] * (q - a[:, :2])[:, 0]) / full
    out[n] = a[:, 2] + u * (b - a)[:, 2] + v * (c - a)[:, 2]
    return out


# --------------------------------------------------------------------------- #
# The drawing
# --------------------------------------------------------------------------- #


def draw(points: Points, step: float = 0.0, level: float | None = None,
         earth: bool = True) -> Drawing:
    lines = strings(points)
    g, wrong = ground(points, lines)
    shift = np.floor(points.xyz[:, :2].min(0) / 100) * 100
    z = g.xyz[:, 2]
    if not step:
        step = next((s for s in STEPS if (z.max() - z.min()) / s <= 18), 100)
    elif (z.max() - z.min()) / step > 400:
        raise DrawingError("These contours are too close together. Choose a larger step.")
    area = float(np.abs(g.area()).sum())
    balance = float((np.abs(g.area()) * z[g.faces].mean(1)).sum() / area)
    flat = balance if level is None else level
    low, high = points.xyz[:, :2].min(0), points.xyz[:, :2].max(0)
    pad = 0.05 * (high - low).max() + 1
    out = Drawing((*(low - pad), *(high + pad)), "Survey map", colors=COLORS)
    cut, fill = volumes(g, flat)
    if earth:
        above, below = _parts(g, flat)
        out.area(above, "CUT", "#e8a08f", alpha=0.45)
        out.area(below, "FILL", "#9dbfe8", alpha=0.45)
    _grid(out)
    rows = contours(g, step)
    for v, line in rows:
        main = abs(v / (5 * step) - round(v / (5 * step))) < 1e-6
        out.line(line.coords, "CONTOUR-MAIN" if main else "CONTOUR", "#a0662b",
                 0.3 if main else 0.12)
        if main and line.length > out.mm(35):
            for share in np.arange(0.5, line.length / out.mm(120) + 0.5) / max(
                    1, math.floor(line.length / out.mm(120) + 0.5)):
                if share < 1:
                    a, b = (np.array(line.interpolate(share * line.length + e).coords[0])
                            for e in (-out.mm(1), out.mm(1)))
                    out.text((a + b) / 2, f"{v:g}", "CONTOUR-MAIN", 1.8,
                             math.degrees(math.atan2(*(b - a)[::-1])), "#7a4a18", halo=True)
    for layer, color, close, run in lines:
        out.line(points.xyz[run, :2], layer, color, 0.35, closed=close)
    _marks(out, points, wrong)
    _judge(out, points, wrong, lines)
    left = MultiPoint(g.xyz[:, :2]).convex_hull.area - area
    if left > 0.03 * area:
        out.check(None, f"{left:,.0f} sq m along the edge is left out",
                  "The points there are too far apart. Measure more points on the boundary to "
                  "include it")
    _empty(out, g, points)
    out.table("Land", None, [
        ["Area", f"{area:,.1f} sq m"], ["Lowest level", f"{z.min():.3f}"],
        ["Highest level", f"{z.max():.3f}"], ["Average level", f"{balance:.3f}"],
        ["Contours every", f"{step:g} m"], ["Points", len(points.xyz)]])
    if earth:
        out.table("Earthwork to make it flat", None, [
            ["Level", f"{flat:.3f}" + (" (cut and fill balance)" if level is None else "")],
            ["Cut", f"{cut:,.1f} cu m"], ["Fill", f"{fill:,.1f} cu m"],
            *([["Left over" if cut > fill else "To bring in", f"{abs(cut - fill):,.1f} cu m"]]
              if abs(cut - fill) > 0.5 else [])])
        out.notes.append("Red is cut, blue is fill. Volumes are for natural ground. Loose earth "
                         "takes more room.")
    out.table("Points", ["No.", "Easting", "Northing", "Level", "Code"], [
        [n or str(i + 1), round(float(x), 3), round(float(y), 3),
         round(float(h), 3) if math.isfinite(h) else "", c]
        for i, ((x, y, h), c, n) in enumerate(zip(points.xyz, points.codes, points.names))],
        digits=3)
    out.notes += points.notes
    _profile(out, g, points, lines, flat if earth else None)
    _model(out, g, shift)
    return out


def _grid(out: Drawing) -> None:
    x0, y0, x1, y1 = out.box
    step = next(s for s in (5, 10, 20, 50, 100, 200, 500, 1000, 5000, 1e5)
                if max(x1 - x0, y1 - y0) / s <= 8)
    arm = out.mm(2)
    for x in np.arange(math.ceil(x0 / step), math.floor(x1 / step) + 1) * step:
        for y in np.arange(math.ceil(y0 / step), math.floor(y1 / step) + 1) * step:
            out.line([(x - arm, y), (x + arm, y)], "GRID", "#9aa4b0", 0.09)
            out.line([(x, y - arm), (x, y + arm)], "GRID", "#9aa4b0", 0.09)
        out.text((x, y0 + out.mm(2)), f"E {x:.0f}", "GRID", 1.6, 0, "#6b7786")
    for y in np.arange(math.ceil(y0 / step), math.floor(y1 / step) + 1) * step:
        out.text((x0 + out.mm(2), y), f"N {y:.0f}", "GRID", 1.6, 90, "#6b7786")


def _marks(out: Drawing, points: Points, wrong) -> None:
    taken = []
    arm = out.mm(0.7)
    for i, ((x, y, h), text) in enumerate(zip(points.xyz, points.codes)):
        layer, color, kind, _ = _code(text)
        if kind == "mark":
            ring = Point(x, y).buffer(out.mm(1.3), quad_segs=4).exterior.coords[:-1]
            out.line(ring, layer, color, 0.25, closed=True)
            out.text((x, y + out.mm(2.6)), text.strip()[:16], layer, 1.5, 0, color)
        out.line([(x - arm, y), (x + arm, y)], "SPOT-LEVEL", "#6b7786", 0.13)
        out.line([(x, y - arm), (x, y + arm)], "SPOT-LEVEL", "#6b7786", 0.13)
        if not math.isfinite(h):
            continue
        spot = (x + out.mm(1.2), y - out.mm(1.4))
        # Only levels that do not run into each other, the rest is in the table.
        if i in wrong or all(abs(spot[0] - a) > out.mm(9) or abs(spot[1] - b) > out.mm(2.4)
                             for a, b in taken[-400:]):
            taken.append(spot)
            out.text(spot, f"{h:.2f}", "SPOT-LEVEL", 1.5, 0,
                     "#b3261e" if i in wrong else "#4c5866", "left")


def _empty(out: Drawing, g: Ground, points: Points) -> None:
    """Places far from any measured point: the levels there are only a straight line between."""
    p = g.xyz[:, :2]
    longest = np.max([np.hypot(*(p[g.faces[:, i]] - p[g.faces[:, (i + 1) % 3]]).T)
                      for i in range(3)], axis=0)
    wide = longest > 5 * math.sqrt(np.abs(g.area()).sum() / len(points.xyz))
    if not wide.any():
        return
    for hole in shapely.get_parts(shapely.union_all(shapely.polygons(p[g.faces[wide]]))):
        x, y, r = shapely.get_coordinates(shapely.maximum_inscribed_circle(hole))[0].tolist() + [
            shapely.maximum_inscribed_circle(hole).length]
        if hole.area > 0.03 * np.abs(g.area()).sum() and r > 0:
            out.check(None, f"{hole.area:,.0f} sq m have no measured points inside",
                      "Contours and volumes there are a guess. Measure some points in it")
            out.more.setdefault("spots", []).append({
                "title": "No points here", "text": f"{hole.area:,.0f} sq m",
                "box": [x - r, y - r, x + r, y + r]})


def _judge(out: Drawing, points: Points, wrong, lines) -> None:
    n = len(points.xyz)
    out.check(True, f"{n:,} points read")
    if wrong:
        out.check(None, f"{len(wrong)} level{'s look' if len(wrong) > 1 else ' looks'} wrong and "
                  f"{'are' if len(wrong) > 1 else 'is'} not used for the ground",
                  "Far above or below the points around")
        r = out.mm(8)
        out.more["spots"] = [{
            "title": f"Point {points.names[i] or i + 1}", "text": f"Level {points.xyz[i, 2]:.2f}",
            "box": [float(points.xyz[i, 0] - r), float(points.xyz[i, 1] - r),
                    float(points.xyz[i, 0] + r), float(points.xyz[i, 1] + r)]} for i in wrong]
    _, count = np.unique(np.round(points.xyz[:, :2], 2), axis=0, return_counts=True)
    if (count > 1).any():
        out.check(None, f"{int((count > 1).sum())} places were measured twice. The first level "
                  "counts")
    if lines:
        count = Counter(layer for layer, *_ in lines)
        out.check(True, "Joined by code: " + ", ".join(
            f"{k.replace('-', ' ').lower()} {v}" for k, v in count.most_common()))
    known = {c.strip().upper() for c in points.codes if c.strip() and not _code(c)[2]}
    known = {k for k in known if not re.match(r"^(GL|NGL|G\.?L|SPOT|SL|LVL|LEVEL|GRID|G$|TOPO)", k)}
    if known:
        out.check(None, "Codes that are not known, drawn as plain points: "
                  + ", ".join(sorted(known)[:8]))


def _profile(out: Drawing, g: Ground, points: Points, lines, flat) -> None:
    """The ground along the centre line, or across the middle of the site."""
    paths = [points.xyz[run, :2] for layer, _, _, run in lines if layer == "CENTRE-LINE"]
    if paths:
        path, name = max((LineString(p) for p in paths), key=lambda p: p.length), "Centre line"
    else:
        frame = shapely.oriented_envelope(MultiPoint(g.xyz[:, :2]))
        if frame.geom_type != "Polygon":
            return
        c = np.array(frame.exterior.coords)[:4]
        a, b = ((c[0] + c[3]) / 2, (c[1] + c[2]) / 2) if np.hypot(*(c[1] - c[0])) > np.hypot(
            *(c[2] - c[1])) else ((c[0] + c[1]) / 2, (c[2] + c[3]) / 2)
        path, name = LineString([a, b]), "Longest way through the middle"
    count = 400
    at = np.linspace(0, path.length, count)
    z = heights(g, shapely.get_coordinates(shapely.line_interpolate_point(path, at)))
    good = np.isfinite(z)
    if good.sum() < 10:
        return
    rise = float(z[good].max() - z[good].min())
    tall = next((s for s in (1, 2, 5, 10, 20, 50, 100) if rise * s > 0.16 * path.length), 100)
    base = math.floor(z[good].min()) - 1
    top = (z[good].max() - base) * tall
    page = Drawing((-0.08 * path.length, -0.16 * path.length, 1.04 * path.length,
                    max(top, 0.2 * path.length) + 0.06 * path.length),
                   f"Ground profile, heights drawn {tall} times", colors=COLORS)
    runs = np.split(np.arange(count), np.flatnonzero(np.diff(good.astype(int))) + 1)
    for run in runs:
        if good[run[0]] and len(run) > 1:
            page.line(np.c_[at[run], (z[run] - base) * tall], "PROFILE", "#7a4a18", 0.5)
    if flat is not None:
        page.line([(0, (flat - base) * tall), (path.length, (flat - base) * tall)], "FILL",
                  "#1259c3", 0.25, dash=True)
    page.line([(0, 0), (path.length, 0)], "PROFILE", width=0.25)
    step = next(s for s in (1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000, 5000)
                if path.length / s <= 24)
    marks = [*np.arange(0, path.length - 0.4 * step, step), path.length]
    levels = np.interp(marks, at[good], z[good])
    rows = []
    for x, h in zip(marks, levels):
        page.line([(x, 0), (x, (h - base) * tall)], "PROFILE", "#c3c9d1", 0.09)
        page.text((x, -page.mm(9)), f"{h:.3f}", "PROFILE", 1.8, 90)
        page.text((x, -page.mm(24)), f"{x:.2f}", "PROFILE", 1.8, 90)
        rows.append([round(float(x), 2), round(float(h), 3)])
    for y, text in ((-9, "LEVEL"), (-24, "CHAINAGE"), (2, f"DATUM {base:.2f}")):
        page.text((-page.mm(3), page.mm(y)), text, "PROFILE", 1.8, align="right")
    page.table(f"Profile: {name}", ["Chainage", "Level"], rows, digits=3)
    out.pages.append(page)


def _model(out: Drawing, g: Ground, shift) -> None:
    p = g.xyz - [*shift, 0]
    base = math.floor(p[:, 2].min() - max(1.0, 0.1 * np.ptp(p[:, 2])))
    used, back = np.unique(g.faces, return_inverse=True)
    faces, n = back.reshape(-1, 3), len(used)
    top = [tuple(map(float, q)) for q in p[used]]
    points = top + [(x, y, float(base)) for x, y, _ in top]
    out_faces = faces.tolist() + [[c + n, b + n, a + n] for a, b, c in faces.tolist()]
    edges = {(a, b) for t in faces.tolist() for a, b in zip(t, t[1:] + t[:1])}
    out_faces += [[b, a, a + n, b + n] for a, b in edges if (b, a) not in edges]
    out.materials = {"land": (0.72, 0.68, 0.52, 1.0)}
    out.solids = [_Solid("Ground", "land", Polygon(), base, 0.0, "Model",
                         mesh=(points, out_faces))]
