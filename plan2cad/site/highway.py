"""A road along a line on surveyed ground: curves, levels, long and cross sections, earthwork."""

import math
import re
from dataclasses import dataclass, field

import numpy as np
import shapely
from ezdxf import path as cad_path
from shapely import affinity
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box

from .. import dwg, dxf_reader
from ..cad_export import _Solid
from ..model import DrawingError
from . import curves, survey
from .curves import KINDS, LAND, Curve, Levels, Line, Rules
from .drawing import INK, SOFT, Drawing

MOST = 25000.0  # metres of road
STEP = 0.25  # between two ground levels across the road
KERB, PAVED, SIDE_CRUST = 0.15, 0.03, 0.20
COLORS = {"CENTRE-LINE": 1, "CARRIAGEWAY": 7, "SIDE": 8, "TOE": 30, "CUT": 1, "FILL": 5,
          "EXISTING": 9, "CONTOUR": 33, "CHAINAGE": 7, "CURVES": 3, "GROUND": 32, "ROAD-LEVEL": 1,
          "GRID": 9, "FRAME": 7, "DIMENSIONS": 8, "MEDIAN": 3}
RED, BLUE, EARTH, GREEN = "#b3261e", "#1259c3", "#7a4a18", "#1c7c3c"


@dataclass(frozen=True)
class Wish:
    kind: str = "collector"
    land: str = "auto"
    speed: int = 0
    wide: float = 0.0  # one carriageway
    apart: str = "auto"  # two carriageways with a median
    side: float = 0.0  # footpath or shoulder on each side
    crust: float = 0.5
    lift: float | None = None  # road over the ground, 0: as the ground is
    every: float = 0.0
    cut: float = 1.0  # metres sideways for one metre of height
    fill: float = 2.0
    camber: float = 0.025


@dataclass
class Section:
    s: float
    off: np.ndarray  # left is positive
    ground: np.ndarray
    left: list[tuple[float, float]]  # finished surface from the middle to the edge
    right: list[tuple[float, float]]
    toes: tuple[tuple[float, float], tuple[float, float]] = ((0, 0), (0, 0))
    cut: float = 0.0
    fill: float = 0.0
    known: bool = True  # the survey reaches as far as the earthwork


@dataclass
class Road:
    wish: Wish
    rules: Rules
    line: Line
    levels: Levels
    ground: survey.Ground
    points: survey.Points
    strings: list
    wrong: list[int]
    every: float
    side: float
    median: float
    grade: float  # the steepest allowed gradient that was needed, percent
    gap: float | None  # largest distance from the line that was measured
    sections: list[Section] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def speed(self, s: float) -> int:
        return min([self.rules.speed, *(c.speed for c in self.line.curves if c.radius
                                        and c.points[0] <= s <= c.points[3])])

    def arrives(self, s: float) -> int:
        """The highest speed from which somebody looks at this place."""
        far = self.rules.stop(self.rules.speed)
        return max(self.speed(v) for v in np.linspace(s - far, s + far, 41))


# --------------------------------------------------------------------------- #
# The line
# --------------------------------------------------------------------------- #


def read_line(content: bytes, name: str) -> tuple[np.ndarray, np.ndarray]:
    """Corner points of a road and their radii, 0 where none is given."""
    ending = name.rpartition(".")[2].lower()
    if ending in ("dwg", "dxf"):
        return _drawn(dwg.to_dxf(content) if ending == "dwg" else content)
    # With no header, decimal commas can tie the actual separator in survey.rows.
    if ending in ("csv", "txt", "asc", "xyz", "pnt"):
        encoding = "utf-16" if b"\0" in content[:200] else "utf-8-sig"
        raw = content.decode(encoding, "replace")
        lines = [t for t in raw.splitlines() if t.strip() and not t.lstrip().startswith("#")]
        separated = bool(lines) and any(all(mark in t for t in lines) for mark in (";", "\t"))
        if separated:
            raw = re.sub(r"(?<=\d),(?=\d{3}(?:,\d{3})*\.\d)", "", raw)
            content = re.sub(r"(?<=\d),(?=\d)", ".", raw).encode()
    rows, where = survey.rows(content, name), {}
    for n, row in enumerate(rows[:10]):
        low = [c.lower() for c in row]
        found = {key: next((i for i, c in enumerate(low) if re.match(how, c)), None)
                 for key, how in (("x", survey._HEAD["x"]), ("y", survey._HEAD["y"]),
                                  ("r", r"^(r|rad(ius)?)\b"))}
        if found["x"] is not None and found["y"] is not None:
            where, rows = found, rows[n + 1:]
            break

    def number(c):
        if re.fullmatch(r"[+-]?\d+,\d{1,2}|[+-]?\d+,\d{4,}", c):
            return survey._value(c.replace(",", "."))
        return survey._value(c)

    values = [[number(c) for c in r] for r in rows]
    if not where:
        body = [(r, v) for r, v in zip(rows, values) if any(x is not None for x in v)]
        rows, values = [r for r, v in body], [v for r, v in body]
        first = [v[0] for v in values]
        # 1, 2, 3 in front are the numbers of the points.
        skip = int(all(len(v) >= 3 for v in values) and (
            first == list(range(1, len(first) + 1)) or all(v is None for v in first)))
        where = {"x": skip, "y": skip + 1, "r": skip + 2}
    out = []
    for row, v in zip(rows, values):
        x, y, r = (v[i] if i is not None and i < len(v) else None
                   for i in (where["x"], where["y"], where["r"]))
        if x is None or y is None:
            raise DrawingError("Give a numeric easting and northing at each road point.")
        col = where["r"]
        if col is not None and col < len(row) and row[col] and (r is None or r < 0):
            raise DrawingError("Give a non-negative radius in metres or leave the cell blank.")
        out.append((x, y, r or 0.0))
    if len(out) < 2:
        raise DrawingError("The line of the road needs at least two points, each with easting and "
                           "northing. A third column may give the radius.")
    made = np.array(out)
    return made[:, :2], made[:, 2]


def _drawn(content: bytes) -> tuple[np.ndarray, np.ndarray]:
    lines: dict[bool, list] = {True: [], False: []}
    for e in dxf_reader.load(content).modelspace():
        if e.dxftype() in ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "SPLINE"):
            try:
                p = [(v.x, v.y) for v in cad_path.make_path(e).flattening(0.02)]
            except (TypeError, ValueError):
                continue
            if len(p) > 1 and LineString(p).length > 1e-6:
                named = re.search(r"CEN(T|TRE|TER)|C[-_/ ]?L\b|ALIGN|ROAD", e.dxf.layer.upper())
                lines[bool(named)].append(LineString(p))
    some = lines[True] or lines[False]
    if not some:
        raise DrawingError("No line was found in this drawing. Draw the middle of the road as one "
                           "polyline.")
    joined = shapely.line_merge(shapely.union_all([shapely.set_precision(p, 1e-3) for p in some]))
    path = np.array(max(shapely.get_parts(joined), key=lambda p: p.length).coords)
    return path, np.zeros(len(path))


def _middle(strings, points) -> np.ndarray | None:
    """The measured centre line, or the middle between two measured edges."""
    found = {}
    for layer, _, _, run in strings:
        found.setdefault(layer, []).append(points.xyz[run, :2])

    def long(p):
        return LineString(p).length

    if "CENTRE-LINE" in found:
        return max(found["CENTRE-LINE"], key=long)
    for layer in ("ROAD-EDGE", "KERB"):
        edges = sorted(found.get(layer, []), key=long, reverse=True)[:2]
        if len(edges) == 2 and long(edges[1]) > 0.5 * long(edges[0]):
            a, b = (LineString(p) for p in edges)
            at = np.linspace(0, a.length, max(3, round(a.length / 10)))
            p = shapely.line_interpolate_point(a, at)
            q = shapely.line_interpolate_point(b, shapely.line_locate_point(b, p))
            return (shapely.get_coordinates(p) + shapely.get_coordinates(q)) / 2
    return None


def _inside(way: np.ndarray, g: survey.Ground) -> np.ndarray:
    """Easting first or northing first: only one of them lies on the survey."""
    land = MultiPoint(g.xyz[:, :2]).convex_hull.buffer(1.0)
    for one in (way, way[:, ::-1]):
        if shapely.covers(land, shapely.points(one)).mean() > 0.6:
            return one
    raise DrawingError("The line of the road does not lie on the survey. Both need the same "
                       "coordinates.")


def _clip(way, radii, g: survey.Ground):
    """The part of the line that has ground below it."""
    area = shapely.union_all(shapely.polygons(g.xyz[g.faces, :2])).buffer(0.01)
    path = LineString(way)
    if area.covers(path):
        return way, radii, 0.0
    parts = [p for p in shapely.get_parts(path.intersection(area)) if p.geom_type == "LineString"]
    best = max(parts, key=lambda p: p.length, default=None)
    if best is None or best.length < 30:
        raise DrawingError("Too little of the road lies on the measured ground.")
    new = np.array(best.coords)
    if path.project(Point(new[0])) > path.project(Point(new[-1])):
        new = new[::-1]
    size = [next((r for p, r in zip(way, radii) if np.hypot(*(p - q)) < 1e-6), 0.0) for q in new]
    return new, np.array(size), path.length - best.length


# --------------------------------------------------------------------------- #
# The design
# --------------------------------------------------------------------------- #


def design(points: survey.Points, wish: Wish, given=None) -> Road:
    if wish.kind not in KINDS or wish.land not in ("auto", *LAND) or wish.apart not in (
            "yes", "no", "auto"):
        raise DrawingError("Choose the road type, terrain and carriageways from the lists.")
    values = (wish.speed, wish.wide, wish.side, wish.every, wish.crust, wish.cut, wish.fill,
              wish.camber, 0 if wish.lift is None else wish.lift)
    if not all(isinstance(v, (int, float, np.number)) and math.isfinite(v) for v in values):
        raise DrawingError("Give finite numbers for all road dimensions, slopes and speeds.")
    if min(values[:4]) < 0 or min(values[4:8]) <= 0:
        raise DrawingError("Use positive road dimensions, slopes and speeds or select automatic.")
    # Keep cross-section arrays within the dimensions supported by site.api.highway_tool.
    if (wish.wide > 20 or wish.side > 15 or wish.cut > 5 or wish.fill > 6
            or wish.lift is not None and not -5 <= wish.lift <= 12 or 0 < wish.every < 5):
        raise DrawingError("Check the widths, lift, slopes and section interval on the road form.")
    if wish.speed > max(curves.STOP):
        raise DrawingError("Choose a speed within the stopping distance table for this road.")
    strings = survey.strings(points)
    g, wrong = survey.ground(points, strings)
    notes = []
    if given is not None:
        way, radii = _inside(given[0], g), given[1]
    else:
        way = _middle(strings, points)
        if way is None:
            raise DrawingError("Where shall the road run? Add its line: a CAD file with one "
                               "polyline, or a list of its corner points. A survey with points "
                               "coded CL works without it.")
        radii = np.zeros(len(way))
    keep = np.r_[True, np.hypot(*np.diff(way, axis=0).T) > 0.05]
    way, radii = way[keep], radii[keep]
    if len(way) < 2 or LineString(way).length < 30:
        raise DrawingError("The road needs a line of at least 30 m.")
    way, radii, lost = _clip(way, radii, g)
    if LineString(way).length > MOST:
        raise DrawingError("Up to 25 km can be designed at once.")
    if lost > 1:
        notes.append(f"{lost:,.0f} m of the line lie outside the measured ground and are left out.")

    kind = KINDS[wish.kind]
    apart = kind.lanes >= 4 if wish.apart == "auto" else wish.apart == "yes"
    wide = wish.wide or (3.75 if kind.lanes == 1 else 7.0)
    land = wish.land if wish.land in LAND else _land(g, way)
    side = wish.side or (2.0 if kind.town else 2.5 if wish.kind == "highway" else
                         1.5 if land in ("hilly", "steep") else 2.0)
    if kind.town and wish.speed > 80:
        raise DrawingError("Town roads are made for up to 80 km/h.")
    speeds = [wish.speed] if wish.speed else list(dict.fromkeys(kind.speed[land]))
    fault = None
    for speed in speeds:  # the lower speed only where the wanted one is not possible
        rules = Rules(kind, land, speed, wish.camber, wide, apart)
        try:
            road = _road(points, g, strings, wrong, way, radii, rules, wish, side, notes)
            if road.rules.speed < speeds[0]:
                road.notes.append(f"{speeds[0]} km/h is not possible here, so the road is made "
                                  f"for {speed} km/h.")
            return road
        except DrawingError as exc:
            fault = exc
    raise fault


def _land(g: survey.Ground, way: np.ndarray) -> str:
    """Plain, rolling, hilly or steep, by the slope across the road. IRC 73 table 3.1."""
    path = LineString(way)
    at = np.linspace(0, path.length, 60)
    p = shapely.get_coordinates(shapely.line_interpolate_point(path, at))
    d = np.gradient(p, axis=0)
    d /= np.maximum(np.hypot(*d.T), 1e-9)[:, None]
    side = np.c_[-d[:, 1], d[:, 0]]
    slopes = []
    for reach in (15, 8, 4):
        a, b = survey.heights(g, p + side * reach), survey.heights(g, p - side * reach)
        slopes = np.abs(a - b)[np.isfinite(a - b)] / (2 * reach)
        if len(slopes) > 20:
            break
    steep = float(np.median(slopes)) if len(slopes) else 0.0
    return "plain" if steep < 0.10 else "rolling" if steep < 0.25 else \
        "hilly" if steep < 0.60 else "steep"


def _road(points, g, strings, wrong, way, radii, rules, wish, side, notes) -> Road:
    gap = None
    legs = np.hypot(*np.diff(way, axis=0).T)
    if radii.any() or len(way) < 41 and np.median(legs) >= 40:
        line, _ = curves.plan(way, rules, {i: float(r) for i, r in enumerate(radii[1:-1]) if r})
    else:
        line, gap = curves.follow(way, rules)
    every = wish.every or next(v for most, v in (
        (300, 10), (1500, 20), (5000, 25), (1e9, 50)) if line.length <= most)
    # Ground along the middle.
    s = np.linspace(0, line.length, max(30, min(4000, math.ceil(line.length / 2))) + 1)
    z = survey.heights(g, line.at(s)[0])
    good = np.isfinite(z)
    if good.mean() < 0.9:
        raise DrawingError("Large parts of the road have no measured ground. Measure more points "
                           "along it.")
    z = np.interp(s, s[good], z[good])
    lift = (0.0 if rules.kind.town else wish.crust) if wish.lift is None else wish.lift
    road = Road(wish, rules, line, None, g, points, strings, wrong, every, side,
                (1.2 if rules.kind.town else 2.5) if rules.apart else 0.0, 0.0, gap,
                notes=list(notes))
    road.levels, road.grade = curves.climb(s, z, z + lift, (round(z[0], 3), round(z[-1], 3)),
                                           road.arrives, rules)
    _sections(road)
    return road


def stations(road: Road) -> np.ndarray:
    """Every so many metres, and where something begins or ends."""
    n = np.arange(0, road.line.length - 0.3 * road.every, road.every)
    more = [p for c in road.line.curves if c.radius for p in c.points]
    more += [p for b in road.levels.bends if b.length
             for p in (b.at - b.length / 2, b.at, b.at + b.length / 2)]
    return np.unique(np.clip([0.0, *n, *more, road.line.length], 0, road.line.length))


def template(road: Road, s: np.ndarray) -> list[tuple[list, list]]:
    """The finished surface at chainages: points from the middle to both edges."""
    left, right, wider = curves.falls(road.line, s, road.rules.camber)
    z = road.levels(s)
    half = road.median / 2
    lane = road.rules.wide if road.rules.apart else road.rules.wide / 2
    c, out = road.rules.camber, []
    for i in range(len(s)):
        pair = []
        for fall in (float(left[i]), float(right[i])):
            w = lane + float(wider[i]) / (1 if road.rules.apart else 2)
            edge = half + w, float(z[i]) + fall * w
            pts = [(0.0, float(z[i]))] + ([(half, float(z[i]))] if half else []) + [edge]
            if road.rules.kind.town:
                pts += [(edge[0], edge[1] + KERB),
                        (edge[0] + road.side, edge[1] + KERB + PAVED * road.side)]
            else:
                # A raised side sends the water of its shoulder outward, not over the road.
                flat = min(max(fall + c, 0) / c, 1)
                slope = min(fall, -(c + 0.01)) if fall <= -c else -(c + 0.01) + flat * (c + 0.005)
                pts.append((edge[0] + road.side, edge[1] + slope * road.side))
            pair.append(pts)
        out.append(tuple(pair))
    return out


def _sections(road: Road) -> None:
    s = stations(road)
    made = template(road, s)
    widest = max(p[-1][0] for pair in made for p in pair)
    reach = widest + max(6, abs(road.wish.lift or 0)) * max(road.wish.fill, road.wish.cut) + 4
    n = math.ceil(reach / STEP)
    off = np.arange(-n, n + 1) * STEP

    def across(s):
        spot, way, _ = road.line.at(s)
        side = np.c_[-np.sin(way), np.cos(way)]
        where = spot[:, None] + side[:, None] * off[None, :, None]
        return survey.heights(road.ground, where.reshape(-1, 2)).reshape(len(s), -1)

    z = across(s)
    borrowed = np.zeros(len(s), dtype=bool)
    core = np.abs(off) <= widest
    bare = ~np.isfinite(z[:, core]).all(1)
    if bare.any():
        # The survey may end askew at the end of the road: take the nearest full ground.
        for move in (0.5, 1, 2, 4, 8):
            for sign in (1, -1):
                look = np.flatnonzero(bare)
                near = np.clip(s[look] + sign * move, 0, road.line.length)
                other = across(near)
                more = np.isfinite(other[:, core]).sum(1) > np.isfinite(z[look][:, core]).sum(1)
                z[look[more]] = other[more]
                borrowed[look[more]] = True
                bare = ~np.isfinite(z[:, core]).all(1)
            if not bare.any():
                break
    for i, at in enumerate(s):
        good = np.isfinite(z[i])
        if good.sum() < 2:
            raise DrawingError(f"There is no measured ground at {at_text(at)}. Measure more "
                               "points there.")
        ground = np.interp(off, off[good], z[i][good])
        sec = Section(float(at), off, ground, *made[i])
        ends = [_toe(sec, pts, sign, road.wish) for pts, sign in ((sec.left, 1), (sec.right, -1))]
        sec.toes = (ends[0], ends[1])
        needed = (off >= ends[1][0]) & (off <= ends[0][0])
        sec.known = (not borrowed[i] and good[needed].all()
                     and off[good].max() >= ends[0][0] and off[good].min() <= ends[1][0]
                     and all(abs(np.interp(a, off, ground) - b) < 1e-6 for a, b in ends))
        sec.cut, sec.fill = _areas(sec, road)
        road.sections.append(sec)
    if len(road.sections) < 2:
        raise DrawingError("The ground beside the road was not measured.")


def _toe(sec: Section, pts, sign: int, wish: Wish) -> tuple[float, float]:
    """Where the slope from the edge of the road meets the ground."""
    x0, z0 = pts[-1]
    x = np.r_[x0, sec.off[sec.off * sign > x0 + 1e-9] * sign]
    x.sort()
    g = np.interp(sign * x, sec.off, sec.ground)
    rise = 1 / wish.cut if g[0] > z0 else -1 / wish.fill
    d = (z0 + (x - x0) * rise - g) * (1 if rise > 0 else -1)
    hit = np.flatnonzero(d >= 0)
    if not len(hit):
        return sign * float(x[-1]), float(z0 + (x[-1] - x0) * rise)
    k = int(hit[0])
    if k == 0:
        return sign * x0, z0
    t = d[k - 1] / (d[k - 1] - d[k])
    at = float(x[k - 1] + (x[k] - x[k - 1]) * t)
    return sign * at, float(z0 + (at - x0) * rise)


def _formation(sec: Section, road: Road):
    """Ground and formation over each strip, including the slopes to the toes."""
    for pts, sign, toe in ((sec.left, 1, sec.toes[0]), (sec.right, -1, sec.toes[1])):
        lines = []
        for a, b in zip(pts, pts[1:]):
            if b[0] - a[0] > 1e-9:
                carriage = a[0] >= road.median / 2 - 1e-9 and a[0] < pts[-1][0] - road.side - 1e-6
                deep = road.wish.crust if carriage else SIDE_CRUST
                lines.append((a[0], a[1] - deep, b[0], b[1] - deep))
        lines.append((*pts[-1], abs(toe[0]), toe[1]))
        for xa, za, xb, zb in lines:
            if xb - xa < 1e-9:
                continue
            x = np.r_[xa, np.sort(sign * sec.off[(sign * sec.off > xa) & (sign * sec.off < xb)]),
                      xb]
            yield sign * x, np.interp(sign * x, sec.off, sec.ground), (
                za + (x - xa) * (zb - za) / (xb - xa))


def _areas(sec: Section, road: Road) -> tuple[float, float]:
    """Cut and fill between the ground and the earth below the road, exact between samples."""
    cut = fill = 0.0
    for x, ground, formation in _formation(sec, road):
        d = ground - formation
        p, q, w = d[:-1], d[1:], np.abs(np.diff(x))
        total = (p + q) / 2 * w
        with np.errstate(divide="ignore", invalid="ignore"):
            part = np.where(p * q < 0, np.maximum(p, q) ** 2 / (2 * np.abs(p - q)) * w,
                            np.maximum(total, 0))
        cut += float(part.sum())
        fill += float((part - total).sum())
    return cut, fill


def volumes(road: Road) -> np.ndarray:
    """Between the sections, by the mean of their areas: cut and fill."""
    s = np.array([x.s for x in road.sections])
    a = np.array([(x.cut, x.fill) for x in road.sections])
    if (len(s) < 2 or not np.isfinite(s).all() or (np.diff(s) <= 0).any()
            or not np.isfinite(a).all() or (a < 0).any()):
        raise DrawingError("Give sections in increasing chainage with non-negative cut and fill.")
    return (a[1:] + a[:-1]) / 2 * np.diff(s)[:, None]


# --------------------------------------------------------------------------- #
# Drawings
# --------------------------------------------------------------------------- #


def at_text(s: float) -> str:
    """0+120, as chainages are written."""
    km, m = divmod(round(s, 2), 1000)
    return f"{int(km)}+{m:03.0f}" if abs(m - round(m)) < 0.005 else f"{int(km)}+{m:06.2f}"


def draw(points: survey.Points, wish: Wish, given=None) -> list[Drawing]:
    road = design(points, wish, given)
    first = _whole(road)
    out = [first, *_strips(road), *_crosses(road)]
    _judge(first, road)
    _tables(first, road)
    _model(first, road)
    for page in out[1:]:
        page.checks, page.notes = first.checks, first.notes
    return out


class _Map:
    """The plan, straight or turned so that a piece of the road lies level."""

    def __init__(self, out: Drawing, road: Road, turn=0.0, about=(0.0, 0.0), shift=(0.0, 0.0),
                 window=None):
        self.out, self.road, self.window = out, road, window
        c, s = math.cos(turn), math.sin(turn)
        self.turn, self.how = turn, np.array([[c, -s], [s, c]])
        self.about, self.shift = np.array(about), np.array(shift)

    def to(self, p) -> np.ndarray:
        return (np.atleast_2d(p) - self.about) @ self.how.T + self.shift

    def line(self, p, layer, color=INK, width=0.25, closed=False, dash=False) -> None:
        q = self.to(p)
        if self.window is None:
            self.out.line(q, layer, color, width, closed, dash)
            return
        if closed:
            q = np.vstack([q, q[:1]])
        for part in shapely.get_parts(LineString(q).intersection(self.window)):
            if part.geom_type == "LineString":
                self.out.line(part.coords, layer, color, width, False, dash)

    def area(self, ring, layer, color, alpha=1.0) -> None:
        shape = shapely.make_valid(Polygon(self.to(ring)))
        if self.window is not None:
            shape = shape.intersection(self.window)
        self.out.area(shape, layer, color, alpha=alpha)

    def text(self, at, text, layer, size, turn=0.0, color=INK, halo=True) -> None:
        q = self.to(at)[0]
        if self.window is None or self.window.contains(Point(q)):
            self.out.text(q, text, layer, size, math.degrees(turn + self.turn), color, halo=halo)


def _bands(road: Road, s: np.ndarray) -> dict[str, np.ndarray]:
    """Offsets of every edge of the road at chainages, left positive."""
    made = template(road, s)
    at = [x.s for x in road.sections]
    out = {}
    for n, name in enumerate(("left", "right")):
        sign = 1 - 2 * n
        out[name + " edge"] = sign * np.array([p[n][-1][0] - road.side for p in made])
        out[name + " side"] = sign * np.array([p[n][-1][0] for p in made])
        out[name + " toe"] = np.interp(s, at, [x.toes[n][0] for x in road.sections])
        far = sign * out[name + " toe"] < sign * out[name + " side"]
        out[name + " toe"][far] = out[name + " side"][far]
    return out


def _plan(m: _Map, begin: float, end: float, every: float) -> None:
    out, road, line = m.out, m.road, m.road.line
    s = np.unique(np.r_[np.arange(begin, end, 2.0 if end - begin < 3000 else 5.0), end])
    b = _bands(road, s)

    def edge(name):
        return line.beside(s, b[name])

    # Existing things first, so the road lies over them.
    for _, _, close, run in road.strings:
        m.line(road.points.xyz[run, :2], "EXISTING", "#8d97a3", 0.18, close)
    for n, name in enumerate(("left", "right")):
        high = np.interp(s, [x.s for x in road.sections], [
            getattr(x, name)[-1][1] - x.toes[n][1] for x in road.sections]) > 0
        runs = np.split(np.arange(len(s)), np.flatnonzero(np.diff(high.astype(int))) + 1)
        side, toe = edge(name + " side"), edge(name + " toe")
        for run in runs:
            run = np.r_[run, min(run[-1] + 1, len(s) - 1)]
            ring = np.vstack([side[run], toe[run][::-1]])
            if Polygon(ring).area > 0.05:
                up = bool(high[run[0]])
                m.area(ring, "FILL" if up else "CUT", "#9dbfe8" if up else "#e8a08f", 0.55)
    m.area(np.vstack([edge("left side"), edge("right side")[::-1]]), "SIDE",
           "#d9cfc0" if road.rules.kind.town else "#d8cfae")
    m.area(np.vstack([edge("left edge"), edge("right edge")[::-1]]), "CARRIAGEWAY", "#b9c0c8")
    if road.median:
        half = road.median / 2
        m.area(np.vstack([line.beside(s, half), line.beside(s, -half)[::-1]]), "MEDIAN",
               "#a9c98f")
    for name in ("left", "right"):
        m.line(edge(name + " edge"), "CARRIAGEWAY", INK, 0.35)
        m.line(edge(name + " side"), "SIDE", SOFT, 0.18)
        m.line(edge(name + " toe"), "TOE", "#a14a00", 0.13, dash=True)
    m.line(line.at(s)[0], "CENTRE-LINE", RED, 0.3, dash=True)
    mm = out.mm(1)
    wide = float(np.abs(np.r_[b["left side"], b["right side"]]).max())
    for at in np.arange(math.ceil(begin / every - 1e-6), math.floor(end / every + 1e-6) + 1) \
            * every:
        p, way, _ = line.at(at)
        side = np.array([-math.sin(way[0]), math.cos(way[0])])
        m.line([p[0] - side * mm, p[0] + side * mm], "CHAINAGE", INK, 0.2)
        if round(at / every) % 5 == 0 or (end - begin) / every < 12:
            m.text(p[0] + side * (wide + 3 * mm), at_text(at), "CHAINAGE", 1.9,
                   way[0] + math.pi / 2)
    for n, c in enumerate((c for c in line.curves if c.radius), 1):
        if c.points[3] < begin or c.points[0] > end:
            continue
        inner = math.copysign(1, c.angle)
        for name, at in zip(("TS", "SC", "CS", "ST") if c.ease else ("TC", "", "", "CT"),
                            c.points):
            if name and begin <= at <= end:
                p, way, _ = line.at(at)
                side = np.array([-math.sin(way[0]), math.cos(way[0])]) * -inner
                m.line([p[0], p[0] + side * (wide + 5 * mm)], "CURVES", GREEN, 0.18)
                m.text(p[0] + side * (wide + 7 * mm), f"{name} {at_text(at)}", "CURVES", 1.6,
                       way[0] + math.pi / 2, GREEN)
        mid = (c.points[0] + c.points[3]) / 2
        if begin <= mid <= end:
            p, way, _ = line.at(mid)
            side = np.array([-math.sin(way[0]), math.cos(way[0])]) * inner
            up = math.cos(way[0] + m.turn) * inner > 0  # the words read downwards on the page
            rows = [f"BEND {n}", f"R = {c.radius:g} m"]
            rows += [f"Ls = {c.ease:g} m"] if c.ease else []
            rows += [f"e = {100 * c.lift:.1f}%"] if c.lift else []
            for k, text in enumerate(rows):
                place = len(rows) - 1 - k if up else k
                m.text(p[0] + side * (wide + (4 + 2.7 * place) * mm), text, "CURVES", 1.9,
                       way[0], GREEN)


def _whole(road: Road) -> Drawing:
    s = np.linspace(0, road.line.length, 400)
    b = _bands(road, s)
    edge = np.vstack([road.line.beside(s, b["left toe"]), road.line.beside(s, b["right toe"])])
    low, high = edge.min(0), edge.max(0)
    pad = 0.06 * (high - low).max() + 8
    name = f"Road plan, {road.line.length:,.1f} m"
    out = Drawing((*(low - pad), *(high + pad)), name, colors=COLORS)
    frame = box(*out.box)
    z = road.ground.xyz[:, 2]
    step = next((v for v in survey.STEPS if (z.max() - z.min()) / v <= 18), 100)
    m = _Map(out, road, window=frame)
    _contours(m, step)
    survey._grid(out)
    _plan(m, 0.0, road.line.length, road.every if road.line.length < 2500 else 100.0)
    return out


def _contours(m: _Map, step: float) -> None:
    for v, line in survey.contours(m.road.ground, step):
        main = abs(v / (5 * step) - round(v / (5 * step))) < 1e-6
        m.line(line.coords, "CONTOUR", "#c79b6d", 0.22 if main else 0.09)


def _nice(value: float) -> float:
    return next(v for v in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)
                if v >= value - 1e-9)


def _strips(road: Road) -> list[Drawing]:
    """Plan and long section of each piece on one sheet, as road drawings are made."""
    length = road.line.length
    scale, piece = next(((k, p) for k, p in ((250, 60), (500, 120), (1000, 240)) if length <= p),
                        (1000, 240) if length <= 720 else (2000, 480))
    count = max(1, math.ceil(length / piece - 0.02))
    piece = max(length / count, 1) if count == 1 else piece
    z = road.ground.xyz[:, 2]
    step = next((v for v in survey.STEPS if (z.max() - z.min()) / v <= 30), 100)
    out = []
    for n in range(count):
        begin, end = n * piece, length if n == count - 1 else (n + 1) * piece
        mm = scale / 1000
        wide, high = 262 * mm, 241 * mm
        page = Drawing((-22 * mm, 0.0, wide - 22 * mm, high), "", colors=COLORS, scale=scale)
        page.name = f"Plan and long section {at_text(begin)} to {at_text(end)}"
        # The piece of the road lies level in the upper half.
        a, b = road.line.at([begin, end])[0]
        turn = -math.atan2(*(b - a)[::-1])
        spots = road.line.at(np.linspace(begin, end, 60))[0]
        c, d = math.cos(turn), math.sin(turn)
        level = (spots - a) @ np.array([[c, d], [-d, c]])
        top, base = high - 4 * mm, 128 * mm
        middle = (level[:, 1].min() + level[:, 1].max()) / 2
        start = ((end - begin) - (level[:, 0].max() + level[:, 0].min())) / 2
        window = box(page.box[0] + mm, base, page.box[2] - mm, top)
        m = _Map(page, road, turn, a, (start, (top + base) / 2 - middle), window)
        _contours(m, step)
        _plan(m, begin, end, road.every)
        _north(page, turn, (page.box[2] - 12 * mm, top - 12 * mm))
        page.line([(page.box[0], base), (page.box[2], base)], "FRAME", width=0.18)
        _long(page, road, begin, end, mm)
        out.append(page)
    return out


def _north(page: Drawing, turn: float, at) -> None:
    r = page.mm(8)
    shape = affinity.rotate(Polygon([(0, 1), (0.35, -0.7), (0, -0.4), (-0.35, -0.7)]),
                            turn, origin=(0, 0), use_radians=True)
    page.area(affinity.translate(affinity.scale(shape, r, r, origin=(0, 0)), *at), "FRAME",
              "#ffffff", INK, 0.25)
    tip = np.array([-math.sin(turn), math.cos(turn)]) * r * 1.35
    page.text((at[0] + tip[0], at[1] + tip[1]), "N", "FRAME", 3, 0, bold=True)


def _long(page: Drawing, road: Road, begin: float, end: float, mm: float) -> None:
    line, levels = road.line, road.levels
    s = np.unique(np.r_[np.linspace(begin, end, 300), begin, end])
    ground = survey.heights(road.ground, line.at(s)[0])
    good = np.isfinite(ground)
    finish = levels(s)
    both = np.r_[ground[good], finish]
    foot, tall = 62 * mm, 52 * mm  # the graph stands over the rows
    times = 10
    while (both.max() - both.min() + 0.4) * times > tall:
        times = {10: 5, 5: 2, 2: 1}.get(times, times / 2)
    datum = math.floor((both.min() - 0.05 * tall / times) * 2) / 2
    page.text(((end - begin) / 2, 122.5 * mm), f"LONG SECTION {at_text(begin)} TO {at_text(end)}, "
              f"HEIGHTS DRAWN {times:g} TIMES", "FRAME", 2.6, bold=True)

    def y(v):
        return foot + (np.asarray(v) - datum) * times

    # Heights at the left, and light lines across.
    rise = _nice((tall / times) / 6)
    for v in np.arange(math.ceil(datum / rise), math.floor((datum + tall / times) / rise) + 1) \
            * rise:
        page.line([(0, y(v)), (end - begin, y(v))], "GRID", "#d5dbe2", 0.07)
        page.text((-1.5 * mm, y(v)), f"{v:.2f}", "FRAME", 1.6, color=SOFT, align="right")
    marks = [at for at in stations(road) if begin - 1e-6 <= at <= end + 1e-6]
    main = [at for at in marks if abs(at / road.every - round(at / road.every)) < 1e-4
            or at in (marks[0], marks[-1])]
    gap, shown = 2.6 * mm, []
    for at in main:
        if not shown or at - shown[-1] >= gap:
            shown.append(at)
    at = np.array(shown)
    have = np.interp(at, s[good], ground[good])
    want = levels(at)
    for a, g, f in zip(at, have, want):
        page.line([(a - begin, foot), (a - begin, y(max(g, f)))], "GRID", "#c3c9d1", 0.09)
    runs = np.split(np.arange(len(s)), np.flatnonzero(np.diff(good.astype(int))) + 1)
    for run in runs:
        if good[run[0]] and len(run) > 1:
            page.line(np.c_[s[run] - begin, y(ground[run])], "GROUND", EARTH, 0.3)
    page.line(np.c_[s - begin, y(finish)], "ROAD-LEVEL", RED, 0.5)
    # Gradients: a line per straight, with its figures.
    rows = (("CHAINAGE", 0, 13), ("GROUND LEVEL", 13, 26), ("ROAD LEVEL", 26, 39),
            ("CUT - FILL +", 39, 47), ("GRADIENT", 47, 54), ("BENDS", 54, 61))
    for text, low, high in rows:
        page.line([(-21 * mm, low * mm), (end - begin, low * mm)], "FRAME", INK, 0.13)
        page.text((-20 * mm, (low + high) / 2 * mm), text, "FRAME", 1.7, align="left")
    page.line([(-21 * mm, 61 * mm), (end - begin, 61 * mm)], "FRAME", INK, 0.13)
    for x in (-21 * mm, 0.0, end - begin):
        page.line([(x, 0), (x, 61 * mm)], "FRAME", INK, 0.13)
    page.text((-1.5 * mm, foot + 1.2 * mm), f"DATUM {datum:.2f}", "FRAME", 1.6, align="right")
    for a, g, f in zip(at, have, want):
        x = min(max(a - begin, 0.9 * mm), end - begin - 0.9 * mm)
        page.line([(a - begin, 47 * mm), (a - begin, 46 * mm)], "GRID", SOFT, 0.09)
        page.text((x, 6.5 * mm), at_text(a), "FRAME", 1.7, 90)
        page.text((x, 19.5 * mm), f"{g:.3f}", "GROUND", 1.7, 90, EARTH)
        page.text((x, 32.5 * mm), f"{f:.3f}", "ROAD-LEVEL", 1.7, 90, RED)
        page.text((x, 43 * mm), f"{f - g:+.2f}", "FRAME", 1.6, 90,
                  BLUE if f > g else RED)
    slopes = np.diff(levels.level) / np.diff(levels.at)
    for a, b, g in zip(levels.at, levels.at[1:], slopes):
        lo, hi = max(a, begin), min(b, end)
        if hi - lo < 1e-6:
            continue
        up = 1.6 * mm * np.sign(g)
        page.line([(lo - begin, 50.5 * mm - up), (hi - begin, 50.5 * mm + up)], "ROAD-LEVEL", INK,
                  0.18)
        if a > begin:
            page.line([(a - begin, 47 * mm), (a - begin, 54 * mm)], "FRAME", INK, 0.13)
        if hi - lo > 22 * mm:
            page.text(((lo + hi) / 2 - begin, 52.6 * mm if g <= 0 else 48.4 * mm),
                      f"{100 * g:+.2f}% in {b - a:.0f} m", "ROAD-LEVEL", 1.6)
    for b in levels.bends:
        if not b.length or not begin <= b.at <= end:
            continue
        x, top = b.at - begin, float(y(b.level))
        for e in (-1, 1):
            e = b.at + e * b.length / 2
            if begin <= e <= end:
                page.line([(e - begin, y(levels(e)) - mm), (e - begin, y(levels(e)) + mm)],
                          "CURVES", GREEN, 0.2)
        sign = 1 if b.summit or top - 9 * mm < foot else -1
        spot = min(max(top + sign * 5 * mm, foot + 5 * mm), 118 * mm)
        page.text((x, spot + 1.3 * mm), f"{'SUMMIT' if b.summit else 'VALLEY'} L = {b.length:g}",
                  "CURVES", 1.6, color=GREEN)
        page.text((x, spot - 1.3 * mm), f"{at_text(b.at)}  RL {b.level:.2f}", "CURVES", 1.6,
                  color=GREEN)
    # Bends: up is to the left, down is to the right.
    way = [(0.0, 57.5 * mm)]
    for n, c in enumerate((c for c in line.curves if c.radius), 1):
        h = 2.2 * mm * math.copysign(1, c.angle)
        for p, v in zip(c.points, (0, h, h, 0)):
            way.append((min(max(p, begin), end) - begin, 57.5 * mm + v * (begin <= p <= end or
                                                                         c.points[0] < p)))
        lo, hi = max(c.points[0], begin), min(c.points[3], end)
        if hi - lo > 20 * mm:
            slope = f"  e {100 * c.lift:.1f}%" if c.lift else ""
            page.text(((lo + hi) / 2 - begin, 57.5 * mm), f"{n}: R {c.radius:g}{slope}", "CURVES",
                      1.6, color=GREEN)
    way.append((end - begin, 57.5 * mm))
    way = [p for i, p in enumerate(way) if i == 0 or p[0] >= way[i - 1][0]]
    page.line(way, "CURVES", GREEN, 0.25)


def _crosses(road: Road) -> list[Drawing]:
    """A cross section every so many metres, at the same scale up and across."""
    some = [x for x in road.sections if abs(x.s / road.every - round(x.s / road.every)) < 1e-4]
    if road.sections[-1] not in some:
        some.append(road.sections[-1])
    # The widest of them sets the size of all.
    half = max(max(abs(x.toes[0][0]), abs(x.toes[1][0])) for x in some) + 2
    tall = max(np.ptp(_near(x)) for x in some) + road.wish.crust + 1.1
    scale = next(k for k in (100, 200, 250, 500, 1000) if 2 * half * 1000 / k <= 124 or k == 1000)
    mm = scale / 1000
    cell = max(tall + 21 * mm, 40 * mm)
    rows = max(1, int(241 * mm // cell))
    out = []
    for n in range(0, len(some), 2 * rows):
        here = some[n:n + 2 * rows]
        page = Drawing((0, 0, 262 * mm, 241 * mm), "", colors=COLORS, scale=scale)
        page.name = f"Cross sections {at_text(here[0].s)} to {at_text(here[-1].s)}"
        for i, x in enumerate(here):
            middle = (65.5 + 131 * (i % 2)) * mm
            foot = 241 * mm - (i // 2 + 1) * cell
            _cross(page, road, x, middle, foot, half, mm)
        out.append(page)
    return out


def _near(x: Section) -> np.ndarray:
    lo, hi = x.toes[1][0] - 1.5, x.toes[0][0] + 1.5
    g = x.ground[(x.off >= lo) & (x.off <= hi)]
    return np.r_[g, [p[1] for p in (*x.left, *x.right)]]


def _cross(page: Drawing, road: Road, x: Section, middle, foot, half, mm) -> None:
    z = _near(x)
    datum = math.floor((z.min() - road.wish.crust) * 2 - 0.2) / 2

    def at(off, level):
        return middle - off, foot + 14 * mm + (level - datum)  # seen along the road

    keep = (x.off >= -half) & (x.off <= half)
    ground = [at(a, b) for a, b in zip(x.off[keep], x.ground[keep])]
    surface = [x.toes[1], *[(-a, b) for a, b in reversed(x.right)], *x.left[1:], x.toes[0]]
    for offsets, ground_z, formation in _formation(x, road):
        base = min(ground_z.min(), formation.min()) - 1
        bottom = [at(offsets[-1], base), at(offsets[0], base)]
        land, bank = [Polygon([at(a, b) for a, b in zip(offsets, heights)] + bottom)
                      for heights in (ground_z, formation)]
        page.area(bank.difference(land), "FILL", "#cfe0f5")
        page.area(land.difference(bank), "CUT", "#f6d5cd")
    edge = [p[-1][0] - road.side for p in (x.left, x.right)]
    for pts, sign in ((x.left, 1), (x.right, -1)):
        top = [p for p in pts if road.median / 2 - 1e-9 <= p[0] <= edge[sign < 0] + 1e-9]
        top = top[:-1] if len(top) > 2 and abs(top[-1][0] - top[-2][0]) < 1e-9 else top
        ring = [at(sign * a, b) for a, b in top] + [
            at(sign * a, b - road.wish.crust) for a, b in reversed(top)]
        page.area(Polygon(ring), "CARRIAGEWAY", "#8b929b", INK, 0.13)
    page.line(ground, "GROUND", EARTH, 0.25, dash=True)
    page.line([at(a, b) for a, b in surface], "ROAD-LEVEL", RED, 0.4)
    top = at(0, max(z.max(), datum + 0.5))[1] + 3 * mm
    page.line([(middle, foot + 14 * mm), (middle, top)], "CENTRE-LINE", RED, 0.09, dash=True)
    page.text((middle, top + 1.6 * mm), f"CH {at_text(x.s)}", "FRAME", 2.2, bold=True)
    # Offsets and levels of every point that is set out.
    page.line([(middle - half, foot + 14 * mm), (middle + half, foot + 14 * mm)], "FRAME",
              INK, 0.13)
    page.text((middle - 64 * mm, foot + 15.4 * mm), f"DATUM {datum:.2f}", "FRAME", 1.4,
              align="left", color=SOFT)
    taken = []
    both = (x.left, 1), (x.right, -1)
    spots = [(0.0, x.left[0][1]), *((s * p[-1][0], p[-1][1]) for p, s in both),
             *((s * (p[-1][0] - road.side), _edge(p, road)) for p, s in both), *x.toes]
    for off, level in spots:
        a, b = at(off, level)
        if any(abs(a - c) < 2.4 * mm for c in taken):
            continue
        taken.append(a)
        page.line([(a, foot + 14 * mm), (a, b)], "GRID", "#c3c9d1", 0.07)
        page.text((a, foot + 9.7 * mm), f"{level:.3f}", "ROAD-LEVEL", 1.5, 90, RED)
        page.text((a, foot + 2.6 * mm), f"{abs(off):.2f}", "FRAME", 1.5, 90)
    page.text((middle + 64 * mm, top + 1.6 * mm), f"Cut {x.cut:.2f}  Fill {x.fill:.2f} sq m",
              "FRAME", 1.6, align="right", color=SOFT)


def _edge(pts, road: Road) -> float:
    """Level of the outer edge of the carriageway."""
    return next(z for a, z in pts if abs(a - (pts[-1][0] - road.side)) < 1e-6)


# --------------------------------------------------------------------------- #
# Checks, tables, 3D
# --------------------------------------------------------------------------- #


def _judge(out: Drawing, road: Road) -> None:
    rules, line = road.rules, road.line
    code = "IRC 86" if rules.kind.town else "IRC 73"
    bends = [c for c in line.curves if c.radius]
    spots = out.more.setdefault("spots", [])
    out.check(True, f"{rules.kind.name}, {rules.land} land, made for {rules.speed} km/h")
    slow = [n for n, c in enumerate(bends, 1) if c.speed < rules.speed]
    if bends and not slow:
        out.check(True, f"The {_many(len(bends), 'bend is', 'bends are')} wide enough. The "
                  f"tightest has {min(c.radius for c in bends):g} m, "
                  f"{rules.tight(rules.speed):g} m is needed",
                  f"{code}, minimum radius")
    for n in slow:
        c = bends[n - 1]
        out.check(None, f"Bend {n} has only {c.radius:g} m. Check the reduced design speed of "
                  f"{c.speed} km/h or increase the radius",
                  f"{code}: {rules.tight(rules.speed):g} m for {rules.speed} km/h")
        _spot(spots, f"Slow bend {n}", f"{c.speed} km/h", *c.at, max(c.tangent, 15))
    slopes = np.abs(np.diff(road.levels.level) / np.diff(road.levels.at)) * 100
    ruling = rules.kind.grade[rules.land][0]
    out.check(True if slopes.max() <= ruling + 1e-6 else None,
              f"The steepest gradient is {slopes.max():.2f}%, {ruling:g}% is the normal limit",
              f"{code}, gradients")
    tops = [b for b in road.levels.bends if b.length]
    if tops:
        dim = [b for b in tops if b.lamps]
        out.check(not dim or None, "Vertical curves meet the calculated stopping sight lengths"
                  if not dim else "Dips at " + ", ".join(at_text(b.at) for b in dim)
                  + " are short: they need street lights",
                  f"{rules.stop(rules.speed)} m at {rules.speed} km/h, {code}")
    if rules.kind.town:
        out.check(slopes.min() >= 0.3 - 1e-6, f"Minimum tangent grade {slopes.min():.2f}%. "
                  "Check kerb drainage through curves", "IRC 86 table 9.1: 0.3%")
    if road.gap is not None:
        out.check(road.gap <= 1.0 or None, f"Largest sampled lateral offset from the fitted "
                  f"road is {road.gap:.2f} m")
    _obstacles(out, road, spots)
    lost = [x.s for x in road.sections if not x.known]
    if lost:
        out.check(None, f"At {len(lost)} of {len(road.sections)} sections the ground or toe "
                  "is estimated. Cut and fill may be incomplete",
                  "First at " + at_text(lost[0]) + ". Check the survey and slope intersections")
    if road.wrong:
        out.check(None, _many(len(road.wrong), "survey level looks wrong and is",
                                    "survey levels look wrong and are") + " not used")
    out.notes += road.notes
    out.notes += [
        f"Curves by {'IRC 86 (2018)' if rules.kind.town else 'IRC 73 (2023)'} and IRC SP 23. "
        + ("Each carriageway turns about its inner edge. " if road.rules.apart else
           "The road turns about its middle line. ") + "End levels follow the ground.",
        f"Earthwork: {road.wish.crust:g} m of road layers, {SIDE_CRUST:g} m under the sides, "
        f"slopes 1 in {road.wish.fill:g} in fill and 1 in {road.wish.cut:g} in cut. Volumes by the "
        "mean of the section areas, natural ground.",
        "A highway engineer must check geometry, visibility, drainage, pavement and soil."]


def _many(n: int, one: str, more: str) -> str:
    return f"{n} {one if n == 1 else more}"


def _spot(spots, title, text, x, y, r) -> None:
    spots.append({"title": title, "text": text, "box": [float(v) for v in (
        x - r, y - r, x + r, y + r)]})


def _obstacles(out: Drawing, road: Road, spots) -> None:
    """Things in the way of the road, and things that hide the view inside a bend."""
    line = road.line
    s = np.linspace(0, line.length, max(50, math.ceil(line.length / 2)))
    b = _bands(road, s)
    corridor = shapely.union_all([shapely.make_valid(Polygon(np.vstack([
        line.beside(s[i:i + 12], b["left toe"][i:i + 12]),
        line.beside(s[i:i + 12], b["right toe"][i:i + 12])[::-1]])))
        for i in range(0, len(s) - 1, 11)])
    things = []
    for layer, _, close, run in road.strings:
        if layer in ("BUILDING", "WALL-BOUNDARY", "FENCE"):
            p = road.points.xyz[run, :2]
            shape = Polygon(p) if close and len(p) > 2 else LineString(p)
            things.append((layer.split("-")[0].capitalize(), shapely.make_valid(shape)))
    for p, code in zip(road.points.xyz, road.points.codes):
        layer, _, kind, _ = survey._code(code)
        if kind == "mark" and layer in ("TREE", "POLE", "WELL-VALVE"):
            things.append((layer.split("-")[0].capitalize(), Point(p[:2])))
    hit = [(name, shape) for name, shape in things if shape.intersects(corridor)]
    if hit:
        count = {}
        for name, shape in hit:
            count[name] = count.get(name, 0) + 1
            x, y = shape.intersection(corridor).representative_point().coords[0]
            _spot(spots, f"{name} in the way", at_text(line.drawn(2).project(Point(x, y))), x, y,
                  out.mm(12))
        out.check(None, "In the way of the road: " + ", ".join(
            f"{k.lower()} {v}" for k, v in count.items()), "Click the places on the list")
    elif things:
        out.check(True, "No measured building, wall, tree or pole stands in the way")
    lane = road.median / 2 + 1.75
    for n, c in enumerate((c for c in line.curves if c.radius), 1):
        free = curves.setback(c.radius, c.round + c.ease, road.rules.stop(c.speed), lane)
        a = np.linspace(c.points[0], c.points[3], 60)
        share = np.clip(np.minimum(a - a[0], a[-1] - a) / max(c.ease, 1), 0, 1)
        sign = math.copysign(1, c.angle)
        view = shapely.make_valid(Polygon(np.vstack([
            line.at(a)[0], line.beside(a, sign * free * share)[::-1]])))
        shut = [(name, t) for name, t in things if name in ("Building", "Wall", "Tree")
                and t.intersects(view)]
        if shut:
            out.check(None, f"In bend {n} {shut[0][0].lower()}s inside hide the view. "
                      f"{free:.1f} m from the middle must be free",
                      f"To see {road.rules.stop(c.speed)} m far, IRC 73 section 6.6")
            x, y = shut[0][1].intersection(view).representative_point().coords[0]
            _spot(spots, f"View in bend {n}", shut[0][0], x, y, out.mm(12))


def _tables(out: Drawing, road: Road) -> None:
    line, levels = road.line, road.levels
    v = volumes(road)
    cut, fill = (float(x) for x in v.sum(0))
    # Each linear widening ramp contributes half its length at full extra width.
    paved = (2 if road.rules.apart else 1) * (line.length * road.rules.wide + sum(
        c.wider * (c.round + c.ease) for c in line.curves if c.radius))
    out.table("The road", None, [
        ["Length", f"{line.length:,.2f} m"], ["Design speed", f"{road.rules.speed} km/h"],
        ["Carriageway", f"{'2 x ' if road.rules.apart else ''}{road.rules.wide:g} m"],
        ["Footpath each side" if road.rules.kind.town else "Shoulder each side",
         f"{road.side:g} m"],
        ["Paved area", f"{paved:,.0f} sq m"],
        ["Road layers", f"{paved * road.wish.crust:,.0f} cu m"]])
    out.table("Earthwork", None, [
        ["Cut", f"{cut:,.0f} cu m"], ["Fill", f"{fill:,.0f} cu m"],
        ["Left over" if cut > fill else "To bring in", f"{abs(cut - fill):,.0f} cu m"]])
    bends = [c for c in line.curves if c.radius]
    if bends:
        out.table("Bends", ["No.", "Turn", "Radius", "Transition", "Slope %", "Wider", "km/h"], [
            [n, f"{_angle(c.angle)} {'left' if c.angle > 0 else 'right'}", f"{c.radius:g}",
             f"{c.ease:g}", f"{100 * c.lift:.1f}" if c.lift else "camber", f"{c.wider:g}",
             c.speed] for n, c in enumerate(bends, 1)])
        out.table("Bends to set out", [
            "Bend", "Easting of corner", "Northing of corner", "Tangent", "Transition starts",
            "Curve starts", "Curve ends", "Transition ends", "Length of curve", "Corner to curve"],
            [[n, float(c.at[0]), float(c.at[1]), c.tangent, *map(float, c.points), c.round,
              float(np.hypot(*(line.at((c.points[0] + c.points[3]) / 2)[0][0] - c.at)))]
             for n, c in enumerate(bends, 1)], digits=3)
        out.tables[-1]["wide"] = True
    if tops := [b for b in levels.bends if b.length]:
        out.table("Level curves", ["At", "Kind", "From %", "To %", "Length", "Level"], [
            [at_text(b.at), "Summit" if b.summit else "Valley", f"{100 * b.before:+.2f}",
             f"{100 * b.after:+.2f}", f"{b.length:g}", f"{b.level:.3f}"] for b in tops])
    s = np.array([x.s for x in road.sections])
    p, way, _ = line.at(s)
    z = levels(s)
    sum_ = np.vstack([[0, 0], np.cumsum(v, 0)])
    rows = []
    for i, x in enumerate(road.sections):
        north = (90 - math.degrees(way[i])) % 360
        rows.append([at_text(x.s), float(p[i, 0]), float(p[i, 1]), north,
                     float(np.interp(0, x.off, x.ground)), float(z[i]), _edge(x.left, road),
                     _edge(x.right, road), x.left[-1][0] - road.side, x.right[-1][0] - road.side])
    out.table("Setting out", ["Chainage", "Easting", "Northing", "Bearing, degrees",
                              "Ground level", "Road level", "Left edge level", "Right edge level",
                              "Left edge from middle", "Right edge from middle"], rows, digits=3)
    out.tables[-1]["wide"] = True
    out.table("Earthwork by section", [
        "Chainage", "Cut, sq m", "Fill, sq m", "Cut, cu m", "Fill, cu m", "Sum of cut",
        "Sum of fill", "Cut less fill"], [
        [at_text(x.s), x.cut, x.fill, *(map(float, v[i - 1]) if i else (0.0, 0.0)),
         float(sum_[i, 0]), float(sum_[i, 1]), float(sum_[i, 0] - sum_[i, 1])]
        for i, x in enumerate(road.sections)], digits=2)
    out.tables[-1]["wide"] = True


def _angle(a: float) -> str:
    whole = round(abs(math.degrees(a)) * 60)
    return f"{whole // 60}°{whole % 60:02d}'"


def _model(out: Drawing, road: Road) -> None:
    """The road in its slopes, and the land with a gap where the road runs."""
    line, g = road.line, road.ground
    shift = np.floor(g.xyz[:, :2].min(0) / 100) * 100
    s = np.array([x.s for x in road.sections])
    if len(s) > 900:
        s = s[np.unique(np.linspace(0, len(s) - 1, 900).astype(int))]
    keep = {x.s: x for x in road.sections}
    parts = {"carriageway": [], "side": [], "median": [], "slope": []}
    toes = []
    for at in s:
        x = keep[at]
        p, way, _ = line.at(at)
        side = np.array([-math.sin(way[0]), math.cos(way[0])])

        def place(off, z, p=p, side=side):
            q = p[0] + side * off - shift
            return float(q[0]), float(q[1]), float(z)

        row = {k: [] for k in parts}
        for pts, sign, toe in ((x.left, 1, x.toes[0]), (x.right, -1, x.toes[1])):
            edge = pts[-1][0] - road.side
            inner = road.median / 2
            a = place(sign * inner, x.left[0][1])
            b = place(sign * edge, _edge(pts, road))
            top = pts[-2][1] if road.rules.kind.town else _edge(pts, road)
            row["carriageway"].append((a, b))
            row["side"].append((place(sign * edge, top), place(sign * pts[-1][0], pts[-1][1])))
            row["slope"].append((place(sign * pts[-1][0], pts[-1][1]), place(*toe)))
            if inner:
                row["median"].append((place(0, x.left[0][1] + KERB),
                                      place(sign * inner, x.left[0][1] + KERB)))
            toes.append(place(*toe))
        for k, v in row.items():
            parts[k].append(v)
    left, right = np.array(toes[::2]), np.array(toes[1::2])
    ring = shapely.union_all([shapely.make_valid(Polygon([
        left[i, :2], left[i + 1, :2], right[i + 1, :2], right[i, :2]]))
        for i in range(len(left) - 1)]).buffer(0.02)
    land = g.xyz - [*shift, 0]
    outside = ~shapely.contains(ring, shapely.points(land[:, :2]))
    xyz = np.vstack([land[outside], left, right])
    _, first = np.unique(np.round(xyz[:, :2], 3), axis=0, return_index=True)
    xyz = xyz[np.sort(first)]
    shapes = shapely.get_parts(shapely.delaunay_triangles(MultiPoint(xyz[:, :2])))
    spot = {tuple(p): i for i, p in enumerate(xyz[:, :2].tolist())}
    was = shapely.union_all(shapely.polygons(land[g.faces, :2])).buffer(0.01)
    middle = shapely.centroid(shapes)
    good = ~shapely.contains(ring, middle) & shapely.contains(was, middle)
    corners = shapely.get_coordinates(shapes[good]).reshape(-1, 4, 2)[:, :3]
    if len(corners):
        faces = np.array([[spot[tuple(p)] for p in t] for t in corners.tolist()])
        earth = survey.Ground(xyz, faces)
        earth.faces = np.where((earth.area() < 0)[:, None], faces[:, ::-1], faces)
        survey._model(out, earth, np.zeros(2))
    out.materials = {"land": (0.72, 0.68, 0.52, 1.0), "asphalt": (0.33, 0.35, 0.38, 1.0),
                     "paving": (0.80, 0.76, 0.68, 1.0), "verge": (0.55, 0.62, 0.38, 1.0),
                     "bank": (0.62, 0.56, 0.40, 1.0)}
    looks = {"carriageway": ("Carriageway", "asphalt", road.wish.crust),
             "side": ("Footpath", "paving", 0.3) if road.rules.kind.town
             else ("Shoulder", "verge", 0.3),
             "median": ("Median", "verge", 0.3), "slope": ("Slope", "bank", 0.1)}
    for k, rows in parts.items():
        for n in range(2):
            strip = [r[n] for r in rows if len(r) > n]
            if len(strip) > 1:
                name, look, deep = looks[k]
                word = f"{name} {'left' if n == 0 else 'right'}"
                out.solids.append(_ribbon(word, look, strip, deep))


def _ribbon(name: str, look: str, strip, deep: float) -> _Solid:
    """A long slab between two edges that rise and fall."""
    top = np.array(strip)  # stations, two edges, xyz
    a, b, c = top[0, 0], top[0, 1], top[1, 0]
    if (b - a)[0] * (c - a)[1] - (b - a)[1] * (c - a)[0] < 0:
        top = top[:, ::-1]
    low = top - [0, 0, deep]
    points = [tuple(map(float, p)) for p in np.stack([
        top[:, 0], top[:, 1], low[:, 0], low[:, 1]], 1).reshape(-1, 3)]
    faces = [[0, 2, 3, 1]]
    for i in range(len(top) - 1):
        k, m = 4 * i, 4 * i + 4
        faces += [[k, k + 1, m + 1, m], [k + 2, m + 2, m + 3, k + 3], [k, m, m + 2, k + 2],
                  [k + 1, k + 3, m + 3, m + 1]]
    k = 4 * (len(top) - 1)
    faces.append([k, k + 1, k + 3, k + 2])
    return _Solid(name, look, Polygon(), float(low[:, :, 2].min()), 0.0, "Model",
                  mesh=(points, faces))


__all__ = ["Curve", "Wish", "design", "draw", "read_line", "volumes"]
