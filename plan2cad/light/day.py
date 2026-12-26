"""Daylight factors (%) on a horizontal plane. All lengths are in metres.

Sky law: Moon & Spencer, Illumination from a Non-Uniform Sky (1942), the traditional
CIE overcast sky. Split flux: Hopkinson, Petherbridge & Longmore, Daylighting (1966).
BRE average factor as recorded in research_notes (methods.md, §6). See HANDOVER.md for
derivations and the differences between the two estimates. Defaults are assumptions
to edit, including the optical properties, grid spacing and size of alterations.
"""

import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from numbers import Real

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon

from ..model import DrawingError
from ..site.drawing import INK, SOFT, Drawing
from ..site.rooms import Opening, Room


@dataclass(frozen=True)
class Glass:
    transmission: float = 0.75
    frame: float = 0.15  # fraction of gross area
    dirt: float = 0.9  # fraction of light retained

    @property
    def net(self) -> float:
        return self.transmission * (1 - self.frame) * self.dirt


@dataclass(frozen=True)
class Window:
    side: int  # zero based, along the exterior ring, room on the left
    a: float
    b: float
    sill: float
    head: float
    glass: Glass = Glass()

    @property
    def area(self) -> float:
        return (self.b - self.a) * (self.head - self.sill)


@dataclass(frozen=True)
class Shade:
    """Horizontal opaque slab from a to b on a wall, projecting outwards."""

    side: int
    a: float
    b: float
    depth: float
    height: float


@dataclass(frozen=True)
class Box:
    """Opaque, axis-aligned outside block, elevations relative to the room floor."""

    x0: float
    y0: float
    x1: float
    y1: float
    top: float
    base: float = 0


@dataclass(frozen=True)
class Reflectance:
    floor: float = 0.2
    wall: float = 0.5
    ceiling: float = 0.8
    window: float = 0.1
    ground: float = 0.2
    outside: float = 0.1  # obstruction luminance / replaced sky luminance


@dataclass(frozen=True)
class Changes:
    wider: float = 0.4  # total increase, centred on the same point
    higher: float = 0.3
    lower: float = 0.3
    second: Window | None = None  # caller identifies an available exterior wall


@dataclass(frozen=True)
class Wish:
    room: Polygon | Room
    height: float
    plane: float
    target: float  # daylight factor in %, supplied by the designer
    outdoor_lux: float
    windows: Sequence[Window | Opening] | None = None  # None reads Room.openings
    shades: Sequence[Shade] = ()
    boxes: Sequence[Box] = ()
    reflectance: Reflectance = Reflectance()
    plan_glass: Glass = Glass()
    sky: str = "overcast"
    step: float = 0.5
    changes: Changes | None = Changes()


@dataclass(frozen=True)
class Components:
    sky: np.ndarray
    external: np.ndarray
    internal: float  # split flux is uniform across the room

    @property
    def total(self) -> np.ndarray:
        return self.sky + self.external + self.internal


@dataclass(frozen=True)
class Change:
    name: str
    window: Window
    average: float
    gain: float  # percentage points


@dataclass
class Found:
    wish: Wish
    shape: Polygon
    windows: tuple[Window, ...]
    points: np.ndarray
    cells: np.ndarray
    components: Components
    lux: np.ndarray
    average: float
    least: float
    uniformity: float  # least / average
    share: float  # fraction of floor at or above target
    depth: float  # furthest qualifying sample from its nearest window in plan
    bre_average: float
    changes: list[Change]
    notes: list[str]

    @property
    def best(self) -> Change | None:
        return self.changes[0] if self.changes and self.changes[0].gain > 0 else None


@dataclass
class _Side:
    start: np.ndarray
    along: np.ndarray
    inside: np.ndarray
    length: float

    def local(self, xy: np.ndarray) -> np.ndarray:
        return (xy - self.start) @ np.column_stack((self.along, self.inside))

    def at(self, x: float) -> np.ndarray:
        return self.start + x * self.along


@dataclass
class _Scene:
    wish: Wish
    shape: Polygon
    sides: list[_Side]
    windows: tuple[Window, ...]
    notes: list[str]


def _number(v: float, name: str, low: float = 0, high: float = 10000) -> None:
    if isinstance(v, bool) or not isinstance(v, Real) or not low <= v <= high:
        raise DrawingError(f"Enter {name} between {low:g} and {high:g}.")


def _list(items: Sequence, name: str, limit: int = 32) -> None:
    if not isinstance(items, (list, tuple)) or len(items) > limit:
        raise DrawingError(f"Give a list of at most {limit} {name}.")


def _glass(g: Glass) -> None:
    if not isinstance(g, Glass):
        raise DrawingError("Give the glass, frame and dirt factors for the window.")
    for name, v in vars(g).items():
        _number(v, name, 0, 1)


def _span(w: Window | Shade, sides: list[_Side]) -> None:
    if type(w.side) is not int or not 0 <= w.side < len(sides):
        raise DrawingError("Choose a wall number starting at zero.")
    length = sides[w.side].length
    _number(w.a, "the start along the wall", 0, length)
    _number(w.b, "the end along the wall", 0, length)
    if w.b <= w.a:
        raise DrawingError("Put the end after the start on the wall.")


def _fits(w: Window, others: Sequence[Window]) -> bool:
    return all(w.side != o.side or w.a >= o.b or w.b <= o.a or w.sill >= o.head
               or w.head <= o.sill for o in others)


def _clear_of_slabs(w: Window, shades: Sequence[Shade]) -> bool:
    return all(s.side != w.side or s.b <= w.a or s.a >= w.b or not w.sill < s.height < w.head
               for s in shades)


def _window(w: Window, sides: list[_Side], h: float) -> None:
    if not isinstance(w, Window):
        raise DrawingError("Give a window with a wall, span, sill and head.")
    _span(w, sides)
    _number(w.sill, "the sill", 0, h)
    _number(w.head, "the head", 0, h)
    if w.sill >= w.head:
        raise DrawingError("Set the head above the sill.")
    _glass(w.glass)


def _polygon(p: Polygon) -> None:
    if (not isinstance(p, Polygon) or p.is_empty or len(p.interiors)
            or not 4 <= shapely.get_num_coordinates(p) <= 257 or p.has_z or p.has_m
            or not (np.abs(shapely.get_coordinates(p)) <= 1e7).all()
            or not p.is_valid or p.area < 1e-6 or p.length > 10000):
        raise DrawingError("Use a simple 2D polygon without holes and up to 256 sides.")


def _opening(o: Opening, sides: list[_Side], g: Glass) -> Window:
    _polygon(o.shape)
    _number(o.width, "the plan window width", 1e-6)
    coords = shapely.get_coordinates(o.shape)
    matches = []
    for i, side in enumerate(sides):
        x, y = side.local(coords).T
        a, b = max(0., x.min()), min(side.length, x.max())
        # Same wall search depth as Room.cuts, also accept symbols on the wall line.
        if b > a and y.min() <= 1e-6 and y.max() >= -0.46 and y.min() >= -0.46:
            matches.append((b - a, i, a, b))
    if not matches:
        raise DrawingError("Place the plan window against a wall or enter its span by hand.")
    _, i, a, b = max(matches)
    return Window(i, a, b, *o.heights, g)


def _scene(w: Wish) -> _Scene:
    if not isinstance(w, Wish):
        raise DrawingError("Give the room and daylight settings together.")
    _number(w.height, "the room height", 0.01, 1000)
    _number(w.plane, "the work plane height", 0, w.height)
    if w.plane >= w.height:
        raise DrawingError("Put the work plane below the ceiling.")
    _number(w.target, "the target daylight factor in percent", 0, 100)
    _number(w.outdoor_lux, "outdoor illuminance in lux", 0, 1e7)
    _number(w.step, "the grid step", 0.001, 1000)
    if not isinstance(w.sky, str) or w.sky not in ("uniform", "overcast"):
        raise DrawingError("Choose uniform or overcast sky.")
    if not isinstance(w.reflectance, Reflectance):
        raise DrawingError("Give the surface reflectances.")
    for name, v in vars(w.reflectance).items():
        _number(v, name + " reflectance or ratio", 0, 1)
    _glass(w.plan_glass)
    plan = isinstance(w.room, Room)
    shape = w.room.shape if plan else w.room
    _polygon(shape)
    shape = shapely.orient_polygons(shape)
    ring = shapely.get_coordinates(shape)
    sides = []
    for a, b in zip(ring, ring[1:]):
        length = math.dist(a, b)
        if length < 1e-7:
            raise DrawingError("Remove repeated corners or very short wall edges.")
        d = (b - a) / length
        sides.append(_Side(a, d, np.array([-d[1], d[0]]), length))
    items = w.windows if w.windows is not None else (w.room.openings if plan else ())
    _list(items, "openings", 64)
    windows, notes = [], []
    for item in items:
        if isinstance(item, Opening):
            if item.kind == "door":
                continue
            if item.kind != "window":
                raise DrawingError("Mark each plan opening as a door or a window.")
            item = _opening(item, sides, w.plan_glass)
            if not notes:
                notes.append("Check plan sills, heads, glass and which walls face outdoors.")
        _window(item, sides, w.height)
        if not _fits(item, windows):
            raise DrawingError("Separate overlapping windows on the same wall.")
        windows.append(item)
    _list(w.shades, "shades")
    for s in w.shades:
        if not isinstance(s, Shade):
            raise DrawingError("Give each shade a wall, span, depth and height.")
        _span(s, sides)
        _number(s.depth, "the shade depth", 1e-6)
        _number(s.height, "the shade height", 1e-6)
    if any(not _clear_of_slabs(v, w.shades) for v in windows):
        raise DrawingError("Move the shade clear of the window opening.")
    _list(w.boxes, "outside boxes")
    for b in w.boxes:
        if not isinstance(b, Box):
            raise DrawingError("Give the two corners, base and top of each outside box.")
        for v in vars(b).values():
            _number(v, "each box coordinate", -1e7, 1e7)
        if b.x0 >= b.x1 or b.y0 >= b.y1 or b.base >= b.top:
            raise DrawingError("Put the box limits in increasing order along each axis.")
        if shape.intersection(shapely.box(b.x0, b.y0, b.x1, b.y1)).area > 0:
            raise DrawingError("Move each obstruction outside the room.")
    if w.changes is not None:
        if not isinstance(w.changes, Changes):
            raise DrawingError("Give window changes or leave the comparison off.")
        for v in (w.changes.wider, w.changes.higher, w.changes.lower):
            _number(v, "the proposed change")
        if w.changes.second is not None:
            _window(w.changes.second, sides, w.height)
            if (not _fits(w.changes.second, windows)
                    or not _clear_of_slabs(w.changes.second, w.shades)):
                raise DrawingError("Place the proposed window clear of windows and slabs.")
    return _Scene(w, shape, sides, tuple(windows), notes)


@dataclass
class _Mask:
    xy: np.ndarray  # local coordinates along wall and out from it
    base: float
    top: float
    shade: bool = False


def _outside(scene: _Scene, side: _Side) -> list[_Mask]:
    """Clip footprints to the outside half-plane, including returning wings."""
    masks = []

    def add(xy: np.ndarray, base: float, top: float, shade: bool = False) -> None:
        local = side.local(xy) * (1, -1)
        if local[:, 1].max() < -1e-9:
            return
        kept = []
        for p, q in zip(local, np.roll(local, -1, axis=0)):
            if p[1] >= -1e-9:
                kept.append((p[0], max(p[1], 0.)))
            if min(p[1], q[1]) < -1e-9 and max(p[1], q[1]) > 0:
                kept.append((p[0] - p[1] * (q[0] - p[0]) / (q[1] - p[1]), 0.))
        if len(kept) >= 2:
            masks.append(_Mask(np.array(kept), base, top, shade))

    for s in scene.wish.shades:
        wall = scene.sides[s.side]
        a, b = wall.at(s.a), wall.at(s.b)
        off = wall.inside * s.depth
        add(np.array([a, b, b - off, a - off]), s.height, s.height, True)
    for o in scene.wish.boxes:
        add(np.array([(o.x0, o.y0), (o.x1, o.y0), (o.x1, o.y1), (o.x0, o.y1)]),
            o.base, o.top)
    ring = shapely.get_coordinates(scene.shape)
    if side.local(ring)[:, 1].min() < -1e-9:
        for a, b in zip(ring, ring[1:]):
            if side.local(np.array([a, b]))[:, 1].min() < -1e-9:
                add(np.array([a, b]), 0, scene.wish.height)
    return masks


def _interior(scene: _Scene, side: _Side, x: np.ndarray, d: np.ndarray,
              opening: np.ndarray, w: Window) -> None:
    """Subtract the projected spans of full-height walls between eye and glass."""
    ring = side.local(shapely.get_coordinates(scene.shape))
    for p, q in zip(ring, ring[1:]):
        if q[1] < p[1]:
            p, q = q, p
        if q[1] <= 1e-9:
            continue
        if p[1] < 0:
            p = p - p[1] * (q - p) / (q[1] - p[1])
        take = np.flatnonzero(d > p[1] + 1e-10)
        if not len(take):
            continue
        dist, eye = d[take], x[take]
        a = eye + (p[0] - eye) * dist / (dist - p[1])
        # A segment crossing the eye's parallel projects to a half-line.
        b = eye + (q[0] - eye) * dist / np.maximum(dist - q[1], 1e-12)
        if q[1] > p[1]:
            cross = p[0] + (dist - p[1]) * (q[0] - p[0]) / (q[1] - p[1])
            b = np.where(dist <= q[1], np.where(cross > eye, w.b, w.a), b)
        left = np.maximum(np.minimum(a, b), w.a)
        right = np.minimum(np.maximum(a, b), w.b)
        hit = right - left > 1e-10
        if hit.any():
            cut = shapely.box(left[hit], w.sill, right[hit], w.head)
            ids = take[hit]
            opening[ids] = shapely.difference(opening[ids], cut)


def _moments(holes: np.ndarray, x: np.ndarray, d: np.ndarray, plane: float,
             sky: str) -> np.ndarray:
    """Integrate horizontal illuminance exactly along oriented great-circle arcs.

    On the unit sphere, s = sin(altitude), Laplacian(s) = -2s and
    Laplacian(s²) = 2 - 6s². Surface divergence reduces both integrals to edges.
    The inward normal n is constant on an arc; integral(s dl) = (s0+s1) tan(arc/2).
    """
    parts, owner = shapely.get_parts(holes, return_index=True)
    rings, part = shapely.get_rings(shapely.orient_polygons(parts), return_index=True)
    uv, ring = shapely.get_coordinates(rings, return_index=True)
    edge = np.flatnonzero(ring[:-1] == ring[1:])
    if not len(edge):
        return np.zeros(len(x))
    ids = owner[part[ring]]
    v = np.column_stack((uv[:, 0] - x[ids], uv[:, 1] - plane, d[ids]))
    v /= np.linalg.norm(v, axis=1)[:, None]
    a, b = v[edge], v[edge + 1]
    cross = np.cross(a, b)
    sine = np.linalg.norm(cross, axis=1)
    dot = np.einsum("ij,ij->i", a, b)
    angle = np.arctan2(sine, dot)
    ny = cross[:, 1] / np.where(sine == 0, 1, sine)
    first = ny * angle / 2
    value = first / math.pi
    if sky == "overcast":
        # Solid angle of triangles with the outward wall normal as common vertex.
        omega = 2 * np.arctan2(cross[:, 2], 1 + dot + a[:, 2] + b[:, 2])
        second = (omega + ny * (a[:, 1] + b[:, 1]) * np.tan(angle / 2)) / 3
        # L proportional to 1+2s; whole-sky integral of s(1+2s) is 7 pi / 3.
        value = (first + 2 * second) * (3 / (7 * math.pi))
    return np.maximum(0, np.bincount(ids[edge], value, minlength=len(x)))


def _direct(scene: _Scene, w: Window, masks: list[_Mask],
            points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    side = scene.sides[w.side]
    wish = scene.wish
    sc, erc = np.zeros(len(points)), np.zeros(len(points))
    bottom = max(w.sill, wish.plane)
    if bottom >= w.head or not w.glass.net:
        return sc, erc
    xy = side.local(points)
    take = xy[:, 1] > 1e-10
    if not take.any():
        return sc, erc
    x, d = xy[take].T
    visible = shapely.box(np.full_like(x, w.a), bottom, w.b, w.head)
    if not scene.shape.equals(scene.shape.convex_hull):
        _interior(scene, side, x, d, visible, w)
    clear = None
    for mask in masks:  # black shades first, then the union of reflecting obstructions
        if mask.top <= wish.plane:
            continue
        if not mask.shade and clear is None:
            clear = _moments(visible, x, d, wish.plane, wish.sky)
        u, out = mask.xy.T
        ratio = d[:, None] / (d[:, None] + out)
        along = x[:, None] + (u - x[:, None]) * ratio
        corners = [np.stack((along, wish.plane + (z - wish.plane) * ratio), axis=2)
                   for z in {mask.base, mask.top}]
        shadow = shapely.convex_hull(shapely.multipoints(np.concatenate(corners, axis=1)))
        visible = shapely.difference(visible, shadow)
    seen = _moments(visible, x, d, wish.plane, wish.sky)
    sc[take] = 100 * w.glass.net * seen
    if clear is not None:
        erc[take] = 100 * w.glass.net * wish.reflectance.outside * np.maximum(clear - seen, 0)
    return sc, erc


def _ranges(mask: _Mask, centre: float, az: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Nearest and furthest intersections of horizontal rays with a convex footprint."""
    xy = mask.xy - (centre, 0)
    # Coordinates perpendicular and parallel to each ray.
    across = np.cos(az[:, None]) * xy[:, 0] - np.sin(az[:, None]) * xy[:, 1]
    along = np.sin(az[:, None]) * xy[:, 0] + np.cos(az[:, None]) * xy[:, 1]
    other = np.roll(across, -1, axis=1)
    cut = (across * other <= 0) & (across != other)
    t = np.divide(across, across - other, out=np.zeros_like(across), where=cut)
    dist = along + t * (np.roll(along, -1, axis=1) - along)
    near = np.where(cut, dist, np.inf).min(axis=1)
    far = np.where(cut, dist, -np.inf).max(axis=1)
    return np.maximum(near, 0), far


def _flux(w: Window, masks: list[_Mask], wish: Wish) -> tuple[float, float]:
    """Downward flux / outdoor horizontal illuminance / aperture area, and sky angle.

    BRE split flux uses a sky coefficient. Derive it from vertical illuminance
    instead of assuming a tabulated obstruction angle. Midpoint azimuth quadrature,
    analytic elevation integral. The extra central ray gives the BRE sky angle.
    """
    count = 180
    az = np.r_[0., ((np.arange(count) + 0.5) / count - 0.5) * math.pi]
    mid = (w.sill + w.head) / 2
    ends = [np.zeros_like(az), np.full_like(az, math.pi / 2)]
    coverage = [(0, 0), (0, 0)]
    for m in masks:
        if m.top <= mid:
            continue
        near, far = _ranges(m, (w.a + w.b) / 2, az)
        lo = np.arctan2(max(m.base - mid, 0), np.maximum(far, 0))
        hi = np.arctan2(m.top - mid, near)
        ends.extend((np.where(far >= 0, lo, 0), np.where(far >= 0, hi, 0)))
        coverage.extend([(1, 0), (-1, 0)] if m.shade else [(0, 1), (0, -1)])
    order = np.argsort(ends, axis=0)
    el = np.take_along_axis(np.array(ends), order, axis=0)
    shade, obstacle = np.cumsum(np.array(coverage)[order], axis=0)[:-1].transpose(2, 0, 1)
    visible = (shade == 0) & (obstacle == 0)
    angle = np.degrees(np.diff(el[:, 0]) @ visible[:, 0])
    light = visible + wish.reflectance.outside * ((shade == 0) & (obstacle > 0))
    # Vertical incidence and solid angle together give cos²(elevation) cos(azimuth).
    integral = el / 2 + np.sin(2 * el) / 4
    if wish.sky == "overcast":
        integral = (integral - 2 * np.cos(el)**3 / 3) * (3 / 7)
    per_ray = (np.diff(integral, axis=0) * light).sum(axis=0)
    # Integrate cos(azimuth) exactly across each strip.
    flux = 2 * math.sin(math.pi / (2 * count)) * (np.cos(az[1:]) @ per_ray[1:]) / math.pi
    return float(flux), float(angle)


def _reflections(scene: _Scene, windows: tuple[Window, ...],
                 flux: list[tuple[float, float]]) -> tuple[float, float]:
    """BRE split flux and independent average DF, both in percent."""
    r = scene.wish.reflectance
    floor, perimeter = scene.shape.area, scene.shape.length
    h = scene.wish.height
    walls = h * perimeter
    area = 2 * floor + walls
    glazed = sum(w.area for w in windows)
    mean = (floor * (r.floor + r.ceiling) + (walls - glazed) * r.wall
            + glazed * r.window) / area
    if mean >= 1 - 1e-12:
        raise DrawingError("Reduce reflectances so the room absorbs some light.")
    internal = average = 0.
    for w, (down, angle) in zip(windows, flux):
        mid = (w.sill + w.head) / 2
        lower = sum((v.b - v.a) * max(0, min(mid, v.head) - v.sill) for v in windows)
        below = perimeter * mid - lower
        above = walls - glazed - below
        low = (floor * r.floor + below * r.wall) / (floor + below)
        high = (floor * r.ceiling + above * r.wall) / (floor + above)
        # Uniform Lambertian ground: a vertical pane sees half the lower hemisphere's
        # horizontal reference illuminance, scaled by ground reflectance.
        transmitted = w.area * w.glass.net
        internal += transmitted * (down * low + r.ground / 2 * high)
        average += transmitted * angle
    return 100 * internal / (area * (1 - mean)), average / (area * (1 - mean**2))


def _evaluate(
    scene: _Scene, points: np.ndarray, *, compare: bool = False,
) -> Callable[[tuple[Window, ...]], tuple[Components, float]]:
    """Reuse unchanged apertures when comparing alternatives on the same grid."""
    # Bound the product as well as the individual input sizes on small machines.
    changes = scene.wish.changes if compare else None
    variants = (4 if changes else 1) * len(scene.windows) + int(bool(changes and changes.second))
    extra = 0 if scene.shape.equals(scene.shape.convex_hull) else len(scene.sides)
    cost = variants * (1 + extra + len(scene.wish.boxes) + len(scene.wish.shades))
    if cost * len(points) > 500_000:
        raise DrawingError("Use a coarser grid, fewer points or fewer window changes.")
    cache = {}
    masks = {}

    def calculate(windows: tuple[Window, ...]) -> tuple[Components, float]:
        sky, external = np.zeros(len(points)), np.zeros(len(points))
        flux = []
        for w in windows:
            if w not in cache:
                if w.side not in masks:
                    masks[w.side] = _outside(scene, scene.sides[w.side])
                blocks = masks[w.side]
                cache[w] = (*_direct(scene, w, blocks, points), _flux(w, blocks, scene.wish))
            sc, erc, incoming = cache[w]
            sky += sc
            external += erc
            flux.append(incoming)
        internal, average = _reflections(scene, windows, flux)
        return Components(sky, external, internal), average

    return calculate


def components(wish: Wish, points: Sequence[tuple[float, float]] | np.ndarray) -> Components:
    """Factors at interior plan points in input order, at the specified work height."""
    scene = _scene(wish)
    try:
        if not 1 <= len(points) <= 10000:
            raise ValueError
        xy = np.asarray(points)
        if (xy.dtype.kind not in "fiu" or xy.shape != (len(points), 2)
                or not np.isfinite(xy).all() or not shapely.contains_xy(scene.shape, *xy.T).all()):
            raise ValueError
    except (ValueError, TypeError, OverflowError) as exc:
        raise DrawingError("Give 1 to 10000 finite x, y pairs inside the room.") from exc
    return _evaluate(scene, xy)(scene.windows)[0]


def _grid(scene: _Scene) -> tuple[np.ndarray, np.ndarray]:
    x, y, right, top = scene.shape.bounds
    nx, ny = (math.ceil(span / scene.wish.step) for span in (right - x, top - y))
    if nx * ny > 10000:
        raise DrawingError("Increase the grid step to keep at most 10000 cells.")
    xs, ys = np.linspace(x, right, nx + 1), np.linspace(y, top, ny + 1)
    boxes = shapely.box(xs[:-1], ys[:-1, None], xs[1:], ys[1:, None])
    parts = shapely.get_parts(shapely.intersection(boxes.ravel(), scene.shape))
    # A clipped cell can contain disconnected parts and boundary lines.
    parts = shapely.get_parts(parts)
    cells = parts[shapely.area(parts) > 0]
    centres = shapely.centroid(cells)
    outside = ~shapely.contains(cells, centres)
    centres[outside] = shapely.point_on_surface(cells[outside])
    return shapely.get_coordinates(centres), cells


def _alternatives(scene: _Scene) -> Iterator[tuple[str, Window, tuple[Window, ...]]]:
    c = scene.wish.changes
    if c is None:
        return
    for i, w in enumerate(scene.windows):
        before, after = scene.windows[:i], scene.windows[i + 1:]
        for name, alt in (
            ("Wider", replace(w, a=w.a - c.wider / 2, b=w.b + c.wider / 2)),
            ("Higher head", replace(w, head=w.head + c.higher)),
            ("Lower sill", replace(w, sill=w.sill - c.lower)),
        ):
            if (alt != w and alt.a >= 0 and alt.b <= scene.sides[w.side].length
                    and alt.sill >= 0 and alt.head <= scene.wish.height
                    and _fits(alt, before + after) and _clear_of_slabs(alt, scene.wish.shades)):
                yield f"{name} {i + 1}", alt, before + (alt,) + after
    if c.second is not None:
        yield "Second window", c.second, (*scene.windows, c.second)


def solve(wish: Wish) -> Found:
    """Area-weighted results over clipped cells; compare each feasible change alone."""
    scene = _scene(wish)
    points, cells = _grid(scene)
    weights = shapely.area(cells) / scene.shape.area
    calculate = _evaluate(scene, points, compare=True)
    factors, bre = calculate(scene.windows)
    total = factors.total
    average = float(weights @ total)
    least = float(total.min())
    lit = total >= wish.target
    depth = 0.
    if scene.windows and lit.any():
        spans = [LineString([scene.sides[w.side].at(t) for t in (w.a, w.b)])
                 for w in scene.windows]
        depth = float(shapely.distance(shapely.points(points[lit]), shapely.union_all(spans)).max())
    changes = []
    for name, alt, windows in _alternatives(scene):
        value = float(weights @ calculate(windows)[0].total)
        changes.append(Change(name, alt, value, value - average))
    changes.sort(key=lambda c: -c.gain)
    notes = scene.notes + [
        "Factors use diffuse light only. Check glass, dirt retention and surface reflectances.",
        "Reflections use a sky brightness ratio and uniform split flux from window centres.",
        "Depth is the furthest passing sample from its nearest opening in plan.",
        "The designer supplies the target. Have a lighting engineer check local requirements.",
    ]
    if wish.changes and wish.changes.second is None:
        notes.append("Supply a second window on an exterior wall to include it in the comparison.")
    return Found(wish, scene.shape, scene.windows, points, cells, factors,
                 total * wish.outdoor_lux / 100, average, least, least / average if average else 0.,
                 float(weights[lit].sum()), depth, bre, changes, notes)


# Light to dark boundaries follow the supplied target.
_PALETTE = ("#c4d3e8", "#8ccbc8", "#f6e7a1", "#efa55e")
_BLUE, _RED = "#16558c", "#973d2c"


def _contours(out: Drawing, f: Found, levels: list[float]) -> None:
    if len(f.points) < 3:
        return
    triangles = shapely.get_parts(shapely.delaunay_triangles(shapely.multipoints(f.points)))
    triangles = triangles[shapely.covers(f.shape, triangles)]
    if not len(triangles):
        return
    values = dict(zip(map(tuple, f.points), f.components.total))
    p = shapely.get_coordinates(triangles).reshape(-1, 4, 2)
    z = np.array([values[tuple(q)] for q in p.reshape(-1, 2)]).reshape(-1, 4)
    for level in levels:
        row, col = np.nonzero((z[:, 1:] >= level) != (z[:, :-1] >= level))
        a, b = z[row, col], z[row, col + 1]
        start, end = p[row, col], p[row, col + 1]
        cuts = start + ((level - a) / (b - a))[:, None] * (end - start)
        if len(cuts):
            lines = shapely.line_merge(shapely.multilinestrings(cuts.reshape(-1, 2, 2)))
            main = level == f.wish.target
            for line in shapely.get_parts(lines):
                if line.length > 1e-9:
                    out.line(line.coords, "TARGET" if main else "CONTOUR",
                             _RED if main else SOFT, 0.42 if main else 0.18)


def _sky_spans(w: Window, plane: float, length: float,
               blocks: list[tuple[float, float, float, float]]) -> list[tuple[float, float, bool]]:
    """Exact sky intervals in the normal section. Slopes change order only when
    a pair of silhouette corners lines up with a point on the work plane.
    """
    low, high = max(0., w.sill - plane), w.head - plane
    corners = [(0., low), (0., high)]
    for near, far, base, top in blocks:
        if top > plane:
            corners.extend([(near, top - plane), (far, max(0., base - plane))])
    breaks = {0., length}
    for i, (x, z) in enumerate(corners):
        for u, v in corners[:i]:
            if z != v:
                distance = (v * x - z * u) / (z - v)
                if 0 < distance < length:
                    breaks.add(distance)
    spans = []
    ordered = sorted(breaks)
    for a, b in zip(ordered, ordered[1:]):
        d = (a + b) / 2
        bottom = low / d
        for start, stop in sorted(((base - plane) / (far + d), (top - plane) / (near + d))
                                  for near, far, base, top in blocks if top > plane):
            if start <= bottom:
                bottom = max(bottom, stop)
        sky = bottom < high / d
        if spans and spans[-1][2] == sky:
            spans[-1] = (spans[-1][0], b, sky)
        else:
            spans.append((a, b, sky))
    return spans


_Block = tuple[float, float, float, float]


def _section_blocks(scene: _Scene) -> list[_Block]:
    w = scene.windows[0]
    blocks = []
    for mask in _outside(scene, scene.sides[w.side]):
        near, far = _ranges(mask, (w.a + w.b) / 2, np.zeros(1))
        if far[0] >= 0:
            blocks.append((near[0], far[0], mask.base, mask.top))
    return blocks


def _section(out: Drawing, f: Found, scene: _Scene, origin: np.ndarray, blocks: list[_Block],
             ext: float, high: float) -> None:
    w = f.windows[0]
    wall = scene.sides[w.side]
    mid = (w.a + w.b) / 2
    start = wall.at(mid)
    axis = LineString([start, start + wall.inside * f.shape.length])
    parts = shapely.get_parts(axis.intersection(f.shape))
    length = next(p.length for p in parts if p.distance(shapely.Point(start)) < 1e-7
                  and p.length > 0)
    out.line([start, start + wall.inside * length], "CUT", INK, 0.15, dash=True)
    h, plane = f.wish.height, f.wish.plane
    for near, far, base, top in blocks:
        if near >= ext or top < 0 or base > high:
            continue
        if base == top:
            out.line([origin + (-min(far, ext), base), origin + (-near, top)], "SHADE", INK, 0.6)
        else:
            out.area(shapely.box(origin[0] - min(far, ext), origin[1] + max(base, 0),
                                 origin[0] - near, origin[1] + min(top, high)), "BLOCK", "#b6bdc5")
    outline = [(0, w.sill), (0, 0), (length, 0), (length, h), (0, h), (0, w.head)]
    out.line(origin + np.array(outline), "SECTION", INK, 0.45)
    out.line([origin + (0, w.sill), origin + (0, w.head)], "GLASS", _BLUE, 0.7)
    spans = _sky_spans(w, plane, length, blocks)
    for a, b, sky in spans:
        out.line([origin + (a, plane), origin + (b, plane)], "SKY" if sky else "NO-SKY",
                 _BLUE if sky else _RED, 0.65)
        if a:
            out.line([origin + (a, 0), origin + (a, h)], "NO-SKY-LINE", _RED, 0.25, dash=True)
            out.text(origin + (a, -out.mm(3)), f"{a:.2f} m", "DEPTH", 2, color=_RED)
            # Trace the last clear ray, which may graze a slab instead of the head.
            slope = (w.head - plane) / a
            for lower, upper in sorted((((base - plane) / (far + a), (top - plane) / (near + a))
                                        for near, far, base, top in blocks), reverse=True):
                if lower < slope < upper - 1e-10:
                    slope = lower
            if slope > 0:
                dx = min(ext, (high - plane) / slope - a)
                out.line([origin + (a, plane), origin + (-dx, plane + slope * (a + dx))],
                         "SIGHT", SOFT, 0.18, dash=True)
    out.text(origin + (-ext, high + out.mm(4)), "Section through window 1", "TITLE", 2.6,
             align="left", bold=True)
    out.notes.append("In this section blue sees sky and red does not. Side views can differ.")
    if any(far > ext or top > high or base < 0 for _, far, base, top in blocks):
        out.notes.append("The calculation includes objects cropped in this section.")


def draw(found: Found) -> Drawing:
    """Plan, normal section through the first opening and tabulated checks."""
    f, w = found, found.wish
    scene = _scene(w)
    x, y, right, top = f.shape.bounds
    extent = max(right - x, top - y, w.height)
    pad = max(0.7, extent / 8)
    width = max(math.hypot(right - x, top - y) if f.windows else right - x, 5.)
    blocks = _section_blocks(scene) if f.windows else []
    ext = min(extent, max((b[1] for b in blocks), default=0))
    high = max(w.height, min(extent, max((b[3] for b in blocks), default=0)))
    bottom = y - (high + 2 * pad if f.windows else 0)
    out = Drawing((x - pad - ext, bottom - pad, x + width + pad, top + 2 * pad),
                  "Room daylight", signs=["Lighting engineer"],
                  colors={"GLASS": 5, "SKY": 5, "NO-SKY": 1, "NO-SKY-LINE": 1, "TARGET": 1})
    target = w.target or f.average or 1.
    levels = [target / 2, target, 2 * target]
    for cell, band in zip(f.cells, np.searchsorted(levels, f.components.total, side="right")):
        out.area(cell, "DAYLIGHT", _PALETTE[band], "#fbfbfb", 0.08)
    _contours(out, f, levels)
    out.line(f.shape.exterior.coords, "ROOM", INK, 0.45)
    for i, window in enumerate(f.windows):
        wall = scene.sides[window.side]
        a, b = wall.at(window.a), wall.at(window.b)
        out.line([a, b], "GLASS", _BLUE, 0.9)
        out.text((a + b) / 2 - wall.inside * out.mm(3), str(i + 1), "WINDOW", 2, color=_BLUE)
    out.text((x, top + pad * 1.45), f"Daylight factor (%)   /   {w.sky} sky   /   {w.plane:g} m",
             "TITLE", 2.8, bold=True, align="left")
    for i, color in enumerate(_PALETTE):
        left, base = x + width * i / 4, top + pad * 0.7
        size = out.mm(3)
        out.area(shapely.box(left, base, left + size, base + size), "KEY", color)
        label = f"< {levels[0]:.3g}" if not i else f">= {levels[i - 1]:.3g}"
        out.text((left + size * 1.4, base + size / 2), label, "KEY", 2, align="left")
    if f.windows:
        _section(out, f, scene, np.array([x, bottom]), blocks, ext, high)
    out.table("Work plane", None, [
        ["Average factor", f"{f.average:.2f}%"],
        ["Least factor", f"{f.least:.2f}%"],
        ["Least / average", f"{f.uniformity:.3f}"],
        [f"Floor at or above {w.target:g}%", f"{f.share:.1%}"],
        ["Depth to sampled target", f"{f.depth:.2f} m"],
        ["BRE average estimate", f"{f.bre_average:.2f}%"],
        [f"Mean at {w.outdoor_lux:g} lux outside", f"{f.average * w.outdoor_lux / 100:.1f} lux"],
    ])
    if f.windows:
        out.table("Windows in metres", ["No.", "Width", "Sill", "Head", "Net T"],
                  [[i, float(v.b - v.a), float(v.sill), float(v.head), v.glass.net]
                   for i, v in enumerate(f.windows, 1)], digits=3)
    if f.changes and w.changes:
        c = w.changes
        out.notes.append(f"Width +{c.wider:g} m, head +{c.higher:g} m, sill -{c.lower:g} m. "
                         "Only changes that fit are listed.")
        if c.second:
            s = c.second
            out.notes.append(f"Extra window on side {s.side} from {s.a:g} to {s.b:g} m, "
                             f"sill {s.sill:g} m and head {s.head:g} m.")
        if f.best:
            out.notes.append(f"{f.best.name} gives the largest increase in average daylight.")
        out.table("One change at a time", ["Change", "Mean %", "Gain, points"],
                  [[c.name, f"{c.average:.2f}", f"{c.gain:+.2f}"] for c in f.changes])
    out.check(f.share >= 0.5, f"{f.share * 100:.0f}% of the floor gets {w.target:g}% daylight "
              f"or more", "The factor is typed, and half the floor is a usual aim, no rule of law")
    out.notes.extend(f.notes)
    out.table("Grid", ["X m", "Y m", "Area m2", "Sky %", "Ext %", "Int %", "DF %", "Lux"],
              [[float(x), float(y), float(a), float(s), float(e), float(f.components.internal),
                float(t), float(lux)] for (x, y), a, s, e, t, lux in zip(
                    f.points, shapely.area(f.cells), f.components.sky, f.components.external,
                    f.components.total, f.lux)], digits=3)
    out.tables[-1]["wide"] = True
    return out

