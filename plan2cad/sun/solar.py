"""Solar potential on a level roof, in metres and apparent solar time.

North is +y, east is +x. Bearings run clockwise from true north. Day 1 is 1 January
in a 365-day year. Hourly amounts are kWh per square metre in the hour starting at h.
"""

import heapq
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, fields
from math import acos, atan2, cos, degrees, pi, radians, sin, tan

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import MultiPoint, Polygon, box

from ..model import DrawingError
from ..site import sun
from ..site.drawing import INK, SOFT, Drawing, number

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
# Klein (1977), average days for the twelve months, also Duffie & Beckman Table 1.6.1.
DATES = (17, 47, 75, 105, 135, 162, 198, 228, 258, 288, 318, 344)
Horizon = Sequence[tuple[float, float]]  # bearing, elevation in degrees


def _number(x: float, name: str, low: float, high: float) -> None:
    if (isinstance(x, bool) or not isinstance(x, (int, float)) or not low <= x <= high):
        raise DrawingError(f"Enter {name} between {low:g} and {high:g}.")


def _whole(x: int, name: str, high: int) -> None:
    _number(x, name, 1, high)
    if not isinstance(x, int):
        raise DrawingError(f"Enter a whole number for {name}.")


def _list(items: Sequence, name: str, limit: int) -> None:
    if not isinstance(items, (list, tuple)) or len(items) > limit:
        raise DrawingError(f"Give a list of at most {limit} entries for {name}.")


@dataclass(frozen=True)
class Sun:
    elevation: float
    azimuth: float


def position(lat: float, day: int, hour: float) -> Sun:
    """Spencer (1971) declination series via site.sun, geometric sun centre, no refraction."""
    _number(lat, "latitude", -90, 90)
    _whole(day, "day of year", 365)
    _number(hour, "solar hour", 0, 24)
    x, y, z = map(float, sun.to(lat, day, hour))
    elevation = degrees(atan2(z, math.hypot(x, y)))
    return Sun(0 if abs(elevation) < 1e-10 else elevation, degrees(atan2(x, y)) % 360)


def day_length(lat: float, day: int) -> float:
    """Hours above the geometric horizon, including polar night and midnight sun."""
    _number(lat, "latitude", -90, 90)
    _whole(day, "day of year", 365)
    c = -tan(radians(lat)) * tan(float(sun.tilt(day)))
    return 24 * acos(max(-1, min(1, c))) / pi


def air_mass(elevation: float) -> float | None:
    """Kasten & Young (1989) relative optical air mass, geometric height as apparent."""
    _number(elevation, "sun height in degrees", -90, 90)
    if elevation <= 0:
        return None
    return 1 / (sin(radians(elevation)) + 0.50572 * (6.07995 + elevation) ** -1.6364)


def _extra(day: int) -> float:
    # IAU 2015 Resolution B3 nominal irradiance, W/m2. Spencer (1971) distance factor.
    g = 2 * pi * (day - 1) / 365
    return 1361 * (1.000110 + 0.034221 * cos(g) + 0.001280 * sin(g)
                   + 0.000719 * cos(2*g) + 0.000077 * sin(2*g))


@dataclass(frozen=True)
class Clear:
    sun: Sun
    mass: float | None
    dni: float  # direct normal, W/m2
    dhi: float  # diffuse horizontal
    ghi: float  # global horizontal


def clear_sky(lat: float, day: int, hour: float, altitude_m: float) -> Clear:
    """Hottel (1976), standard atmosphere, 23 km visibility. Liu & Jordan diffuse."""
    s = position(lat, day, hour)
    _number(altitude_m, "altitude in metres", 0, 2500)
    if s.elevation <= 0:
        return Clear(s, None, 0, 0, 0)
    h = altitude_m / 1000
    a = 0.4237 - 0.00821 * (6 - h)**2
    b = 0.5055 + 0.00595 * (6.5 - h)**2
    k = 0.2711 + 0.01858 * (2.5 - h)**2
    z = sin(radians(s.elevation))
    beam = a + b * math.exp(-k / z)
    dni = _extra(day) * beam
    dhi = _extra(day) * z * (0.271 - 0.294 * beam)
    return Clear(s, air_mass(s.elevation), dni, dhi, dni*z + dhi)


@dataclass(frozen=True)
class Hour:
    hour: int
    sun: Sun
    duration: float  # sunlit part of this hour
    global_h: float
    diffuse_h: float
    extra_h: float  # outside atmosphere

    @property
    def beam_h(self) -> float:
        return self.global_h - self.diffuse_h


def _erbs(kt: float, sunset: float) -> float:
    # Erbs, Klein & Duffie (1982), monthly mean daily diffuse fraction, 0.3 <= Kt <= 0.8.
    if sunset <= 81.4:
        return 1.391 - 3.560*kt + 4.189*kt**2 - 2.137*kt**3
    return 1.311 - 3.022*kt + 3.427*kt**2 - 1.821*kt**3


def _outside(lat: float, day: int, length: float) -> float:
    """Integral of the up component of the sun vector over the day, kWh/m²."""
    ws = pi * length / 24
    p, dec = radians(lat), float(sun.tilt(day))
    return (24 / pi * _extra(day) / 1000 *
            (cos(p)*cos(dec)*sin(ws) + ws*sin(p)*sin(dec)))


def hourly(lat: float, day: int, global_day: float) -> list[Hour]:
    """One representative day. Input is monthly mean daily global horizontal kWh/m²."""
    length = day_length(lat, day)
    _number(global_day, "daily global radiation in kWh/m²", 0, 24)
    ws = pi * length / 24
    h0 = _outside(lat, day, length)
    if global_day > 0 and (length == 0 or global_day > h0):
        raise DrawingError(f"Check the daily radiation for day {day}, above {max(0, h0):.2f} "
                           "kWh/m² available outside the atmosphere.")
    # Outside the fit use its nearest end, reported on the drawing.
    kt = global_day / h0 if global_day else 0
    diffuse = global_day * _erbs(min(0.8, max(0.3, kt)), degrees(ws))
    # Collares-Pereira & Rabl (1979) global and Liu & Jordan (1960) diffuse.
    # The common denominator cancels when normalising the 24 weights.
    a = 0.409 + 0.5016*sin(ws - pi/3)
    b = 0.6609 - 0.4767*sin(ws - pi/3)
    times, total, sky = [], [], []
    for h in range(24):
        start, end = max(h, 12-length/2), min(h+1, 12+length/2)
        duration = max(0, end-start)
        middle = (start+end)/2 if duration else h+0.5
        s = position(lat, day, middle)
        c = cos(radians(15*(middle-12)))
        weight = duration * max(0, c-cos(ws))
        times.append((s, duration))
        sky.append(weight)
        total.append(weight * max(0, a+b*c))
    ghi = np.array(total) * (global_day / sum(total) if global_day else 0)
    weights = np.array(sky)
    # A diffuse hour cannot exceed its global amount. Redistribute excess to uncapped hours.
    dhi = np.zeros(24)
    for _ in range(24):
        if not weights.any():
            break
        trial = (diffuse - dhi.sum()) * weights / weights.sum()
        full = (trial > ghi) & (weights > 0)
        if not full.any():
            dhi += trial
            break
        dhi[full] = ghi[full]
        weights[full] = 0
    return [Hour(i, s, t, float(ghi[i]), float(dhi[i]),
                 _extra(day)*t*max(0, sin(radians(s.elevation)))/1000)
            for i, (s, t) in enumerate(times)]


@dataclass(frozen=True)
class Light:
    beam: float
    sky: float
    ground: float

    @property
    def total(self) -> float:
        return self.beam + self.sky + self.ground


def _angles(tilt: float, azimuth: float) -> None:
    _number(tilt, "tilt", 0, 90)
    _number(azimuth, "bearing", 0, 360)


def tilted(hour: Hour, tilt: float, azimuth: float, albedo: float,
           shade: float = 0, sky_view: float = 1) -> Light:
    """Hay & Davies (1980) plus isotropic ground. Sky view is relative to open tilted sky."""
    _angles(tilt, azimuth)
    _number(albedo, "ground reflectance", 0, 1)
    _number(shade, "shaded fraction", 0, 1)
    _number(sky_view, "visible sky fraction", 0, 1)
    if not isinstance(hour, Hour) or not isinstance(hour.sun, Sun):
        raise DrawingError("Supply an hour of radiation from hourly().")
    if type(hour.hour) is not int or not 0 <= hour.hour < 24:
        raise DrawingError("Give the starting hour as a whole number from 0 to 23.")
    _number(hour.duration, "daylight in this hour", 0, 1)
    _number(hour.global_h, "hourly global radiation", 0, 24)
    _number(hour.diffuse_h, "hourly diffuse radiation", 0, hour.global_h)
    _number(hour.extra_h, "hourly extraterrestrial radiation", 0, 24)
    _number(hour.sun.elevation, "solar elevation", -90, 90)
    _number(hour.sun.azimuth, "solar bearing", 0, 360)
    if not hour.global_h:
        return Light(0, 0, 0)
    if hour.sun.elevation < 1e-10 or not hour.extra_h or not hour.duration:
        raise DrawingError("Use a sunlit hour for positive radiation.")
    beta, e = radians(tilt), radians(hour.sun.elevation)
    rb = max(0, cos(beta) + sin(beta)*cos(radians(hour.sun.azimuth-azimuth))/tan(e))
    ai = min(1, hour.beam_h / hour.extra_h)
    sky = ai*rb*(1-shade) + (1-ai)*(1+cos(beta))/2*sky_view
    return Light(hour.beam_h * rb * (1-shade), hour.diffuse_h * sky,
                 hour.global_h * albedo * (1-cos(beta))/2)


@dataclass(frozen=True)
class Box:
    """Opaque, axis-aligned rectangle, height above the roof in metres."""
    west: float
    south: float
    east: float
    north: float
    height: float

    @property
    def footprint(self) -> Polygon:
        return box(self.west, self.south, self.east, self.north)


def _boxes(boxes: Sequence[Box]) -> None:
    _list(boxes, "obstacles", 100)
    for b in boxes:
        if not isinstance(b, Box):
            raise DrawingError("Give each obstacle as a box with a height.")
        for v in (b.west, b.south, b.east, b.north):
            _number(v, "box coordinate in metres", -1e7, 1e7)
        _number(b.height, "box height in metres", 0.001, 1000)
        if b.east <= b.west or b.north <= b.south:
            raise DrawingError("Give the south-west corner before the north-east corner.")


def _shape(p: Polygon) -> None:
    if (not isinstance(p, Polygon) or p.is_empty or p.has_z or
            shapely.get_num_coordinates(p) > 2000 or
            not (np.abs(shapely.get_coordinates(p)) <= 1e7).all() or
            not p.is_valid or p.area < 1e-6):
        raise DrawingError("Give a valid flat polygon in metres with at most 2000 points.")


def _horizon(profile: Horizon, bearings: np.ndarray) -> np.ndarray:
    _list(profile, "horizon", 720)
    if not profile:
        return np.zeros_like(bearings)
    points = {}
    for pair in profile:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise DrawingError("Give a bearing and an elevation for every horizon point.")
        a, e = pair
        _angles(e, a)
        if a % 360 in points:
            raise DrawingError("Use each horizon bearing only once, counting 360 as north.")
        points[a % 360] = e
    return np.interp(bearings, list(points), list(points.values()), period=360)


def shadow_share(field: Polygon, s: Sun, boxes: Sequence[Box] = (),
                 horizon: Horizon = ()) -> float:
    """Exact union of box shadows on a horizontal field at roof level, including footprints."""
    _shape(field)
    _boxes(boxes)
    if not isinstance(s, Sun):
        raise DrawingError("Give a sun position for the shadow.")
    _number(s.elevation, "solar elevation", -90, 90)
    _number(s.azimuth, "solar bearing", 0, 360)
    if s.elevation <= max(1e-10, _horizon(horizon, np.array([s.azimuth]))[0]):
        return 1.0
    a = radians(s.azimuth)
    shadows = []
    for b in boxes:
        reach = b.height / tan(radians(s.elevation))
        corners = np.array(b.footprint.exterior.coords[:4])
        far = corners - reach * np.array([sin(a), cos(a)])
        shadows.append(MultiPoint(np.vstack((corners, far))).convex_hull)
    return min(1.0, field.intersection(shapely.union_all(shadows)).area / field.area)


@dataclass(frozen=True)
class Panel:
    width: float  # short side
    length: float  # long side
    watts: float  # nameplate W at 1000 W/m² and 25 °C
    tilt: float
    azimuth: float


@dataclass(frozen=True)
class Row:
    y: float  # low edge in the rotated frame
    width: float
    depth: float  # horizontal projection of one module up the slope
    portrait: bool
    starts: tuple[float, ...]  # left edge of each panel


@dataclass(frozen=True)
class Layout:
    roof: Polygon
    usable: shapely.Geometry
    panel: Panel
    rows: tuple[Row, ...]
    panels: tuple[Polygon, ...]
    boxes: Sequence[Box]
    walkways: Sequence[Polygon]
    setback: float
    design: Sun
    pitch_ratio: float  # minimum pitch divided by horizontal row depth


# Numerical tolerance in metres for coincident edges, including after rotating survey points.
_EPS = 1e-8


def _edges(shape: shapely.Geometry) -> list[tuple[float, float, float, float]]:
    """Endpoints of the usable boundary, lower endpoint first, including holes."""
    edges = []
    for p in shapely.get_parts(shape):
        for ring in (p.exterior, *p.interiors):
            coords = list(ring.coords)
            for (x, y), (u, v) in zip(coords, coords[1:]):
                edges.append((x, y, u, v) if y <= v else (u, v, x, y))
    return edges


def _events(edges: list, bounds: tuple, width: float, depth: float) -> set[float]:
    """All heights where a row can start fitting a different number of panels.

    Project the outside of the roof within the row band onto x. Ends of blocked intervals
    are vertices or crossings of an edge with the top or bottom of the band. Between vertex
    events these move linearly. A free span changes capacity at a multiple of panel width.
    """
    low, high = bounds[1], bounds[3] - depth
    events = {low, high}
    lines = []
    for x, y, u, v in edges:
        for a, b in ((x, y), (u, v)):
            events.update((b, b-depth))
            lines.append((b-depth, b, a, 0.0))
        if v-y > _EPS:
            slope = (u-x)/(v-y)
            for offset in (0, depth):
                lines.append((y-offset, v-offset, x, slope))
    lines = sorted(set(lines))
    if len(lines) > 1500:
        raise DrawingError("Simplify the roof and openings before fitting rows.")
    for i, (y, end, x, m) in enumerate(lines):
        for v, stop, u, n in lines[i+1:]:
            if v > end:
                break
            lo, hi = max(v, low), min(stop, end, high)
            if hi <= lo or m == n:
                continue
            left = (x + m*(lo-y)) - (u + n*(lo-v))
            right = left + (m-n)*(hi-lo)
            for k in range(math.ceil(min(left, right)/width), math.floor(max(left, right)/width)+1):
                events.add(lo + (k*width-left)/(m-n))
                if len(events) > 12000:
                    raise DrawingError("Use fewer roof edges or a smaller roof for the row search.")
    return {y for y in events if low-_EPS <= y <= high+_EPS}


def _starts(edges: list, bounds: tuple, y: float,
            width: float, depth: float) -> tuple[float, ...]:
    left, bottom, right, top = bounds
    if y < bottom-_EPS or y+depth > top+_EPS:
        return ()
    # A vertical segment fits if its midpoint is inside and no boundary cuts it.
    # Use even/odd crossings for the midpoint and project the clipped edges onto x.
    mid = y+depth/2
    blocked, crossings = [], [left, right]
    for x, lo, u, hi in edges:
        if hi <= y+_EPS or lo >= y+depth-_EPS:
            continue
        if hi == lo:
            a, b = x, u
        else:
            slope = (u-x)/(hi-lo)
            a = x + slope*(max(y, lo)-lo)
            b = x + slope*(min(y+depth, hi)-lo)
            if lo <= mid < hi:
                crossings.append(x + slope*(mid-lo))
        blocked.append((min(a, b), max(a, b)))
    crossings.sort()
    blocked.extend(zip(crossings[::2], crossings[1::2]))
    starts = []
    for a, b in [*sorted(blocked), (right, right)]:
        starts.extend(left + i*width for i in range(math.floor((a-left+_EPS)/width)))
        left = max(left, b)
    return tuple(starts)


def _pack(shape: shapely.Geometry, panel: Panel, ratio: float, orientation: str) -> tuple[Row, ...]:
    modes = []
    todo = set()
    bounds = shape.bounds
    if shape.envelope.area / (panel.width*panel.length*cos(radians(panel.tilt))) > 5000:
        raise DrawingError("Divide the roof into fields of at most 5000 panel spaces.")
    edges = _edges(shape)
    for portrait in (True, False):
        if orientation != "auto" and portrait != (orientation == "portrait"):
            continue
        w, length = ((panel.width, panel.length) if portrait else (panel.length, panel.width))
        depth = length*cos(radians(panel.tilt))
        modes.append((w, depth, portrait))
        todo.update(_events(edges, bounds, w, depth))
    # Earliest finish for each improved count. An optimal row can slide down to a capacity
    # event or the pitch limit of its predecessor. Store links instead of copying layouts.
    events = todo.copy()
    queue = list(todo)
    heapq.heapify(queue)
    pending = {}
    most = {True: 0, False: 0}
    best = ready = (0, None)
    while queue:
        y = heapq.heappop(queue)
        if y in pending and pending[y][0] > ready[0]:
            ready = pending[y]
        elif y not in events:
            continue  # An earlier layout already fits at least this many panels.
        for width, depth, portrait in modes:
            starts = _starts(edges, bounds, y, width, depth)
            if not starts:
                continue
            count = ready[0] + len(starts)
            # For the same pitch, an earlier row with as many panels always finishes first.
            if count <= most[portrait]:
                continue
            most[portrait] = count
            finish = y + depth*ratio
            if count <= pending.get(finish, (0,))[0]:
                continue
            option = (count, (Row(y, width, depth, portrait, starts), ready[1]))
            if count > best[0]:
                best = option
            if finish <= bounds[3]:
                pending[finish] = option
                if finish not in todo:
                    todo.add(finish)
                    heapq.heappush(queue, finish)
                    if len(todo) > 24000:
                        raise DrawingError("Divide this roof into smaller fields to fit the rows.")
    rows = []
    link = best[1]
    while link:
        row, link = link
        rows.append(row)
    return tuple(reversed(rows))


def layout(roof: Polygon, panel: Panel, design: Sun, setback: float,
           walkways: Sequence[Polygon] = (), boxes: Sequence[Box] = (),
           orientation: str = "auto") -> Layout:
    """Maximise count in parallel rows, one orientation per row, with free horizontal shifts."""
    _shape(roof)
    _boxes(boxes)
    _list(walkways, "walkways", 100)
    for path in walkways:
        _shape(path)
    if not isinstance(panel, Panel) or not isinstance(design, Sun):
        raise DrawingError("Give panel details and a sun position for row spacing.")
    _number(panel.width, "short side in metres", 0.05, 20)
    _number(panel.length, "long side in metres", panel.width, 20)
    _number(panel.watts, "panel watts", 0.01, 100000)
    _angles(panel.tilt, panel.azimuth)
    _number(panel.tilt, "roof panel tilt", 0, 89)
    _number(design.elevation, "design sun height above the horizon", 0.001, 90)
    _number(design.azimuth, "design sun bearing", 0, 360)
    _number(setback, "setback in metres", 0, 1000)
    if orientation not in ("portrait", "landscape", "auto"):
        raise DrawingError("Choose portrait, landscape or auto for the panel rows.")
    # Rise times the shadow length per metre perpendicular to the rows.
    front = cos(radians(design.azimuth-panel.azimuth))
    ratio = 1 + tan(radians(panel.tilt))*front/tan(radians(design.elevation))
    if ratio <= 0:
        raise DrawingError("Choose a spacing hour when sunlight reaches the panel front.")
    ratio = max(1.0, ratio)
    usable = roof.buffer(-setback, join_style="mitre") if setback else roof
    if walkways or boxes:
        usable = usable.difference(shapely.union_all([*walkways, *(b.footprint for b in boxes)]))
    origin = roof.bounds[:2]
    local = affinity.rotate(affinity.translate(usable, -origin[0], -origin[1]),
                            panel.azimuth-180, origin=(0, 0))
    rows = () if usable.is_empty else _pack(local, panel, ratio, orientation)
    if not rows:
        raise DrawingError("No panel fits here, check the roof, setbacks and panel size.")
    panels = tuple(affinity.translate(affinity.rotate(
        box(x, r.y, x+r.width, r.y+r.depth), 180-panel.azimuth, origin=(0, 0)), *origin)
        for r in rows for x in r.starts)
    return Layout(roof, usable, panel, rows, panels, tuple(boxes), tuple(walkways),
                  setback, design, ratio)


@dataclass(frozen=True)
class Shade:
    sky_view: float  # visible fraction of the unobstructed isotropic sky on the tilted plane
    shares: tuple[float, ...]


def _sky_view(horizon: Horizon, slope: float, bearing: float,
              blocked: Callable[[float, float], float] | None) -> float:
    """Integrate the skyline separately from the more expensive local obstruction rays."""
    # Split at every entered bearing, even across north. Within each piece use midpoints
    # at most 1 degree apart in bearing and 5 degrees apart in horizon height.
    edges = np.unique([*range(361), *(az % 360 for az, _ in horizon)])
    levels = _horizon(horizon, edges)
    angles, widths = [], []
    for left, right, change in zip(edges, edges[1:], np.diff(levels)):
        count = max(1, math.ceil(abs(change)/5))
        step = (right-left)/count
        angles.extend(left+(i+0.5)*step for i in range(count))
        widths.extend([step]*count)
    az = np.array(angles)
    k = slope*np.cos(np.radians(az)-bearing)
    start = np.maximum(0, np.arctan(-k))  # lowest elevation facing the front

    def integral(e: np.ndarray | float) -> np.ndarray:
        # Projected solid angle integrated in elevation, divided by cos(tilt).
        return (np.sin(e)**2 + k*(e + np.sin(e)*np.cos(e)))/2

    total = np.sum(widths*(integral(pi/2)-integral(start)))
    low = np.maximum(start, np.radians(_horizon(horizon, az)))
    if blocked is None:
        visible = np.sum(widths*(integral(pi/2)-integral(low)))
    else:
        # One local ray per 10° patch, aimed at the visible part of the patch.
        sector = np.minimum(35, (az/10).astype(int))
        visible = 0.0
        for h in range(10, 91, 10):
            high = np.maximum(low, radians(h))
            weights = widths*np.maximum(0, integral(high)-integral(low))
            mass = np.bincount(sector, weights)
            bearings = np.bincount(sector, weights*az)
            heights = np.bincount(sector, weights*np.degrees((low+high)/2))
            for weight, a, e in zip(mass, bearings, heights):
                if weight > 0:
                    visible += weight*(1-blocked(a/weight, e/weight))
            low = high
    return float(max(0, min(1, visible/total)))


def shading(field: Layout, directions: Sequence[Sun], horizon: Horizon = (),
            samples: int = 4) -> Shade:
    """Trace a samples by samples grid per module to the sun and to patches of sky."""
    if not isinstance(field, Layout):
        raise DrawingError("Fit the panel rows before working out the shade.")
    _whole(samples, "samples per panel side", 32)
    _list(directions, "sun positions", 8760)
    for s in directions:
        if not isinstance(s, Sun):
            raise DrawingError("Give a list of sun positions for the shading.")
        _number(s.azimuth, "solar bearing", 0, 360)
        _number(s.elevation, "solar elevation", -90, 90)
    if len(field.panels)*samples**2 > 100000:
        raise DrawingError("Use fewer shadow samples or divide the roof into smaller fields.")
    panel = field.panel
    slope = tan(radians(panel.tilt))
    a = radians(panel.azimuth)
    grid = (np.arange(samples)+0.5)/samples
    u, v = np.meshgrid(grid, grid)
    x = np.concatenate([left + r.width*u.ravel() for r in field.rows for left in r.starts])
    base = np.repeat([r.y for r in field.rows], [len(r.starts)*samples**2 for r in field.rows])
    y = base + np.concatenate([r.depth*v.ravel() for r in field.rows for _ in r.starts])
    z = slope*(y-base)
    east = field.roof.bounds[0] - cos(a)*x - sin(a)*y
    north = field.roof.bounds[1] + sin(a)*x - cos(a)*y
    rows = [(r, np.asarray(r.starts)) for r in field.rows[:-1]]
    levels = np.array([r.y for r, _ in rows])
    depths = np.array([r.depth for r, _ in rows])
    following = np.searchsorted(base, levels, side="right")

    def blocked(bearing: float, height: float) -> float:
        # Work in horizontal metres per metre of rise. Ray / vertical box slab intersection.
        reach = 1/tan(radians(height))
        az = radians(bearing)
        dx, dy = sin(az)*reach, cos(az)*reach
        front = cos(az-a)*reach
        seen = np.zeros(len(x), dtype=bool)
        for b in field.boxes:
            near, far = np.zeros(len(x)), b.height-z
            for coord, delta, lo, hi in ((east, dx, b.west, b.east),
                                         (north, dy, b.south, b.north)):
                if abs(delta) < 1e-12:
                    far = np.where((coord >= lo) & (coord <= hi), far, -1)
                else:
                    first, last = (lo, hi) if delta > 0 else (hi, lo)
                    near = np.maximum(near, (first-coord)/delta)
                    far = np.minimum(far, (last-coord)/delta)
            seen |= near <= far
        # A ray hits another inclined row only where it crosses that row's plane inside a panel.
        factor = 1 + front*slope
        if front > 0 and factor > field.pitch_ratio + 1e-10:
            across = -sin(az-a)*reach
            # Row samples are sorted by low edge. A row can only shade the following
            # rows whose low edges lie within the shadow of its high edge on the roof.
            ends = np.searchsorted(base, levels+depths*factor, side="right")
            for (r, starts), first, end in zip(rows, following, ends):
                if end <= first:
                    continue
                possible = slice(first, end)
                rise = (base[possible]-r.y)*slope/factor
                at = x[possible] + across*rise
                index = np.searchsorted(starts, at, side="right") - 1
                seen[possible] |= ((y[possible]-front*rise <= r.y+r.depth)
                                   & (index >= 0) & (at <= starts[index]+r.width))
        return float(seen.mean())

    cut = _horizon(horizon, np.array([s.azimuth for s in directions]))
    shares = tuple(1.0 if s.elevation <= max(1e-10, limit) else blocked(s.azimuth, s.elevation)
                   for s, limit in zip(directions, cut))
    local = bool(field.boxes or (slope and rows))
    if not horizon and not local:
        return Shade(1, shares)
    return Shade(_sky_view(horizon, slope, a, blocked if local else None), shares)


@dataclass(frozen=True)
class Prices:
    cost: float  # installed, before subsidy, Rs
    tariff: float  # Rs/kWh
    export: float  # Rs/kWh
    subsidy: float  # Rs at installation
    interest: float  # discount rate, percent
    used: float  # percent consumed on site
    years: int


@dataclass(frozen=True)
class Money:
    prices: Prices
    saving: float
    payback: float | None  # simple, years
    npv: float
    irr: float | None  # fractional rate
    lcoe: float | None  # Rs per discounted kWh, after subsidy


def irr(flows: Sequence[float]) -> float:
    """Unique annual rate for one initial outlay followed by non-negative receipts."""
    _list(flows, "yearly cash flows", 101)
    for x in flows:
        _number(x, "cash flow", -1e15, 1e15)
    if len(flows) < 2 or flows[0] >= 0 or min(flows[1:]) < 0 or not any(flows[1:]):
        raise DrawingError("Enter one initial cost as negative and then positive receipts.")
    # Horner evaluation avoids powers overflowing for negative rates.
    low, high = -1.0, sum(flows[1:]) / -flows[0]
    if not math.isfinite(high) or high > 1e16:
        raise DrawingError("Check the size of the receipts against the initial cost.")
    for _ in range(120):
        mid = (low+high)/2
        if mid == low or mid == high:
            break
        value = 0.0
        for flow in reversed(flows[1:]):
            value = (value + flow)/(1+mid)
        if value > -flows[0]:
            low = mid
        else:
            high = mid
    return (low+high)/2


def finance(kwh: float, prices: Prices) -> Money:
    """Fixed annual output, energy prices and self-use. Receipts at each year end."""
    _number(kwh, "annual kWh", 0, 1e12)
    if not isinstance(prices, Prices):
        raise DrawingError("Supply the costs, prices, interest, use and study period.")
    p = prices
    _number(p.cost, "installed cost", 0.01, 1e15)
    _number(p.subsidy, "subsidy", 0, p.cost)
    _number(p.interest, "interest in percent", 0, 100)
    _number(p.tariff, "tariff per kWh", 0, 1e6)
    _number(p.export, "export price per kWh", 0, 1e6)
    _number(p.used, "percent used on site", 0, 100)
    _whole(p.years, "years", 100)
    cost = p.cost - p.subsidy
    saving = kwh*(p.tariff*p.used + p.export*(100-p.used))/100
    factor = sum((1+p.interest/100)**-i for i in range(1, p.years+1))
    rate = irr([-cost, *([saving]*p.years)]) if saving and cost else None
    return Money(p, saving, cost/saving if saving else None, saving*factor-cost, rate,
                 cost/(factor*kwh) if kwh else None)


@dataclass(frozen=True)
class Losses:
    """Assumed percentage losses, applied successively. Change to measured values here."""
    dirt: float = 2
    mismatch: float = 2
    wiring: float = 2
    inverter: float = 4
    downtime: float = 1


@dataclass(frozen=True)
class Wish:
    roof: Polygon
    panel: Panel
    lat: float
    spacing_day: int
    spacing_hour: float
    setback: float
    radiation: Sequence[float]  # monthly mean daily global horizontal kWh/m²
    air: Sequence[float]  # monthly daytime °C
    noct: float  # °C, module data sheet
    temperature_coefficient: float  # % of nameplate power per °C
    albedo: float
    losses: Losses = Losses()
    horizon: Horizon = ()
    boxes: Sequence[Box] = ()
    walkways: Sequence[Polygon] = ()
    orientation: str = "auto"
    samples: int = 4
    prices: Prices | None = None


@dataclass(frozen=True)
class Production:
    hour: Hour
    shade: float
    light: Light
    cell: float
    kwh: float


@dataclass(frozen=True)
class Month:
    day: int
    hours: tuple[Production, ...]
    kt: float
    kwh: float


@dataclass(frozen=True)
class Found:
    wish: Wish
    layout: Layout
    sky_view: float
    kwp: float
    months: tuple[Month, ...]
    kwh: float
    money: Money | None


def solve(wish: Wish) -> Found:
    """One typical day per month, with a constant daytime air temperature for that month."""
    w = wish
    if not isinstance(w, Wish) or not isinstance(w.losses, Losses):
        raise DrawingError("Give the roof details and percentage losses.")
    _number(w.noct, "nominal operating cell temperature in °C", 20, 100)
    _number(w.temperature_coefficient, "power change in percent per °C", -1, 0)
    _number(w.albedo, "ground reflectance", 0, 1)
    for values, name in ((w.radiation, "daily radiation"), (w.air, "daytime air temperature")):
        _list(values, name, 12)
        if len(values) != 12:
            raise DrawingError(f"Enter twelve monthly values of {name}, January to December.")
    for t in w.air:
        _number(t, "daytime air temperature in °C", -90, 70)
    efficiency = 1.0
    for f in fields(Losses):
        loss = getattr(w.losses, f.name)
        _number(loss, f"{f.name} loss in percent", 0, 100)
        efficiency *= 1-loss/100
    design = position(w.lat, w.spacing_day, w.spacing_hour)
    field = layout(w.roof, w.panel, design, w.setback, w.walkways, w.boxes, w.orientation)
    kwp = len(field.panels)*w.panel.watts/1000
    days = [hourly(w.lat, d, g) for d, g in zip(DATES, w.radiation)]
    shade = shading(field, [h.sun for day in days for h in day], w.horizon, w.samples)
    shares = iter(shade.shares)
    months = []
    for i, day in enumerate(days):
        entries = []
        for h in day:
            share = next(shares)
            light = tilted(h, w.panel.tilt, w.panel.azimuth, w.albedo, share, shade.sky_view)
            # Simple NOCT interpolation, e.g. Duffie & Beckman, Photovoltaic Conversion.
            # NOCT at 800 W/m², ambient 20 °C. STC at 1000 W/m² and cell 25 °C.
            irradiance = light.total*1000/h.duration if h.duration else 0
            cell = w.air[i] + (w.noct-20)*irradiance/800
            thermal = max(0, 1+w.temperature_coefficient*(cell-25)/100)
            entries.append(Production(h, share, light, cell, kwp*light.total*thermal*efficiency))
        extra = _outside(w.lat, DATES[i], day_length(w.lat, DATES[i]))
        kt = w.radiation[i]/extra if extra else 0
        months.append(Month(DATES[i], tuple(entries), kt, DAYS[i]*sum(e.kwh for e in entries)))
    annual = sum(m.kwh for m in months)
    return Found(w, field, shade.sky_view, kwp, tuple(months), annual,
                 finance(annual, w.prices) if w.prices is not None else None)


def project_values(found: Found) -> dict:
    """The figures that a project keeps."""
    return {"solar.panels": len(found.layout.panels), "solar.watts": found.layout.panel.watts,
            "solar.yield": round(found.kwh / found.kwp, 2)}


def _roof(f: Found) -> Drawing:
    w, field = f.wish, f.layout
    x0, y0, x1, y1 = field.roof.bounds
    pad = max(x1-x0, y1-y0)*0.12
    d = Drawing((x0-pad, y0-pad, x1+pad, y1+pad), "Solar roof",
                colors={"ROOF": 8, "PV": 5, "ACCESS": 3, "OBSTACLE": 1, "CLEAR": 9})
    d.area(field.roof, "ROOF", "#e1e5e9", INK, 0.45)
    d.area(field.usable, "CLEAR", "#ffffff", SOFT)
    for walk in field.walkways:
        d.area(walk.intersection(field.roof), "ACCESS", "#b6e1cc", "#18744c")
    for b in field.boxes:
        footprint = b.footprint.intersection(field.roof)
        d.area(footprint, "OBSTACLE", "#f2c1ab", "#a14826")
        if footprint.area:
            d.label(footprint, [(f"{b.height:g} m", 2, True)], "OBSTACLE")
    for panel in field.panels:
        d.area(panel, "PV", "#407da1", "#193e57", 0.25)
        # Shapely box starts at the bottom right. Mark the high edge of each panel.
        d.line(panel.exterior.coords[1:3], "PV", "#c2e1ed", 0.3)
    d.dim((x0, y0), (x1, y0), -pad/2)
    d.dim((x0, y0), (x0, y1), pad/2)
    x = x1+pad/2
    d.line([(x, y1-pad), (x, y1), (x-pad/6, y1-pad/3), (x+pad/6, y1-pad/3),
            (x, y1)], "NORTH", INK, 0.4)
    d.text((x, y1+pad/3), "N", "NORTH", 3, bold=True)
    d.check(None, f"{len(field.panels)} panels, {f.kwp:.2f} kWp, {number(f.kwh, 0)} kWh/year",
            "Confirm structural capacity, anchorage, clearances and electrical protection.")
    d.table("Array", None, [
        ["Panel size, m", f"{w.panel.width:g} x {w.panel.length:g}"],
        ["Panel rating, W", w.panel.watts], ["Tilt from level, degrees", w.panel.tilt],
        ["Bearing from true north, degrees", w.panel.azimuth], ["Setback, m", w.setback],
        ["Area after exclusions, sq m", field.usable.area],
        ["Spacing day of year and solar hour", f"{w.spacing_day}, {w.spacing_hour:g} h"],
        ["Design sun elevation, degrees", field.design.elevation],
        ["Design sun bearing, degrees", field.design.azimuth],
        ["Sky visible to panels, %", 100*f.sky_view]])
    d.table("Rows from low edge side", ["Orientation", "Rows", "Panels", "Min pitch, m"],
            [[name, len(group), sum(len(r.starts) for r in group),
              group[0].depth*field.pitch_ratio]
             for flag, name in ((True, "Portrait"), (False, "Landscape"))
             if (group := [r for r in field.rows if r.portrait == flag])], 3)
    d.notes += [
        "Blue panels have a pale line on the high edge. Green marks access, grey the setback "
        "and orange the obstacles on the roof. Holes stay clear.",
        "Parallel rows on a level roof, with no gap between panels in a row. Pitch prevents "
        "mutual shade at the chosen solar hour only.",
        "A structural engineer must check roof loads and wind fixings. An electrical engineer "
        "must check the installation. Confirm access with the fire officer."]
    d.signs = ["Structural engineer", "Electrical engineer"]
    return d


def _production(f: Found) -> Drawing:
    w = f.wish
    d = Drawing((-1.4, -0.9, 12.4, 8.4), "Monthly electricity", graph=True,
                colors={"OUTPUT": 4, "GRID": 8})
    peak = max(m.kwh for m in f.months) or 1
    for i in range(5):
        y = 1.75*i
        d.line([(0, y), (12, y)], "GRID", "#d4dde1", 0.15)
        d.text((-0.13, y), number(i*peak/4, 1), "GRID", 2, color=SOFT, align="right")
    d.text((0, 8), f"Electricity, kWh     /     {number(f.kwh, 1)} kWh in a year",
           "OUTPUT", 3, align="left", bold=True)
    rows = []
    for i, m in enumerate(f.months):
        y = 7*m.kwh/peak
        if y:
            d.area(box(i+0.14, 0, i+0.86, y), "OUTPUT", "#167a83")
        d.text((i+0.5, -0.3), MONTHS[i], "OUTPUT", 2.4)
        d.text((i+0.5, y+0.22), number(m.kwh, 1), "OUTPUT", 2.0)
        rows.append([MONTHS[i], w.radiation[i], w.air[i],
                     sum(h.light.total for h in m.hours), m.kwh])
    d.table("Daily light in kWh/sq m and monthly output",
            ["Month", "Horizontal", "Air °C", "On panels", "kWh"], rows, 2)
    d.table("Losses applied in sequence", ["Loss", "Used %", "Default % (assumed)"],
            [[item.name.capitalize(), getattr(w.losses, item.name), item.default]
             for item in fields(Losses)])
    d.notes += [
        f"NOCT {w.noct:g} °C, power change {w.temperature_coefficient:g}% per °C, ground "
        f"reflectance {w.albedo:g}. Daytime air temperature is constant within each month.",
        "One typical day per month. Erbs split, Collares-Pereira and Rabl hourly global, "
        "Liu and Jordan diffuse, Hay-Davies tilted sky. Actual cloud and wiring patterns vary."]
    ends = [MONTHS[i] for i, m in enumerate(f.months) if w.radiation[i] and not 0.3 <= m.kt <= 0.8]
    if ends:
        d.check(None, "Erbs fit used at its nearest limit in " + ", ".join(ends),
                "Monthly clearness index outside 0.3 to 0.8.")
    if f.money:
        mny, p = f.money, f.money.prices
        d.table("Value over the study period", None, [
            ["Installed cost / subsidy, Rs", f"{number(p.cost)} / {number(p.subsidy)}"],
            ["Tariff / export, Rs per kWh", f"{p.tariff:g} / {p.export:g}"],
            ["Used on site, %", p.used], ["Interest, %", p.interest], ["Years", p.years],
            ["Saved and earned per year, Rs", mny.saving],
            ["Simple payback, years", mny.payback if mny.payback is not None else "None"],
            ["Net present value, Rs", mny.npv],
            ["Internal rate of return, %", 100*mny.irr if mny.irr is not None else "Undefined"],
            ["Discounted cost, Rs/kWh", mny.lcoe if mny.lcoe is not None else "Undefined"]])
        d.notes.append("Constant yearly output and prices. Subsidy at installation. Excludes "
                       "maintenance, replacements, taxes, loans and degradation.")
    return d


def _path(f: Found) -> Drawing:
    w = f.wish
    d = Drawing((-108, -105, 108, 105), "Sun paths and horizon", graph=True,
                colors={"SKY": 8, "JUNE": 3, "MARCH": 30, "DECEMBER": 5, "HORIZON": 1})

    def point(a: float, e: float) -> tuple[float, float]:
        return (90-e)*sin(radians(a)), (90-e)*cos(radians(a))

    bearings = np.unique([*range(360), *(a % 360 for a, _ in w.horizon)])
    for e in (0, 30, 60):
        d.line([point(a, e) for a in bearings], "SKY", "#adbcc4", 0.18, closed=True)
        if e:
            d.text((3, 90-e), f"{e}°", "SKY", 2, color=SOFT, align="left")
    for a, label in enumerate(("N", "E", "S", "W")):
        d.line([(0, 0), point(90*a, 0)], "SKY", "#adbcc4", 0.15)
        d.text(point(90*a, -7), label, "SKY", 3.2, bold=True)
    d.line([point(a, h) for a, h in zip(bearings, _horizon(w.horizon, bearings))],
           "HORIZON", "#ae4338", 0.5, closed=True)
    for name, day, color in (("June", 172, "#258765"), ("March", 80, "#c67614"),
                             ("December", 355, "#3366ad")):
        length = day_length(w.lat, day)
        if not length:
            continue
        curve = [position(w.lat, day, float(h))
                 for h in np.linspace(12-length/2, 12+length/2, 145)]
        d.line([point(s.azimuth, s.elevation) for s in curve], name.upper(), color, 0.5)
        for hour in (9, 12, 15):
            s = position(w.lat, day, hour)
            if s.elevation > 0:
                x, y = point(s.azimuth, s.elevation)
                label = f"21 {name}, noon" if hour == 12 else str(hour)
                d.text((x, y+3), label, name.upper(), 2.1, color=color, halo=True)
    d.table("At solar noon", ["Date", "Elevation, degrees", "Daylight, h"],
            [[name, position(w.lat, day, 12).elevation, day_length(w.lat, day)]
             for name, day in sun.DAYS.items()], 2)
    d.notes += [
        f"Latitude {w.lat:g}°. Zenith at centre. Red shows the entered horizon. Boxes cast "
        "different shadows across the roof and are included separately in generation.",
        "Apparent solar hours, without refraction. The Spencer declination fit is accurate "
        "to about 0.04° for its reference year. Actual dates vary, especially near equinox.",
        f"Shade sampled at {w.samples} by {w.samples} points per panel. Skyline integrated "
        "between entered bearings. Local shade uses 10° sky patches and may miss small "
        "obstacles. Ground reflection assumes open ground."]
    return d


def draw(found: Found) -> Drawing:
    """Scaled plan with two graph sheets, ready for Drawing exports."""
    d = _roof(found)
    d.pages = [_production(found), _path(found)]
    return d
