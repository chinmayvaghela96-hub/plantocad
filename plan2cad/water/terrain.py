"""Square cells, row zero at the south, angles counterclockwise from east.

Barnes, Lehman & Mulla (2014), Priority-Flood. O'Callaghan & Mark (1984), D8.
Tarboton (1997), D-infinity triangular facets and angular weights.
"""

import heapq
import math
from collections import deque
from dataclasses import dataclass

import numpy as np

from ..model import DrawingError

Cell = tuple[int, int]
Point = tuple[float, float]
_OFFSETS = ((0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1))


@dataclass
class Flow:
    degrees: np.ndarray  # -1 at exits
    area: np.ndarray  # contributing m2, including this cell
    first: np.ndarray  # flat index of receiver, -1 at exits
    second: np.ndarray
    share: np.ndarray  # fraction sent to second


@dataclass
class Terrain:
    levels: np.ndarray
    cell: float
    origin: Point  # centre of cell (0, 0)
    filled: np.ndarray
    d8: Flow
    dinf: Flow
    order: list[int]  # downstream first


@dataclass
class Basin:
    fraction: np.ndarray
    area: float
    rings: list[list[Point]]  # closed, positive area outside, negative in holes


@dataclass
class Ponding:
    depth: np.ndarray
    stored: float
    overflow: float


def _number(x: float, low: float, high: float) -> float:
    if isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, bool):
        if low <= x <= high:
            return float(x)
    raise DrawingError(f"Enter a number from {low:g} to {high:g}.")


def _array(values, cols: int | None = None) -> np.ndarray:
    try:
        a = np.asarray(values)
    except (ValueError, TypeError, OverflowError):
        raise DrawingError("Give rows of numbers of the same length.") from None
    if a.ndim != 2 or min(a.shape) < 3 or a.dtype.kind not in "iuf":
        raise DrawingError("Give at least three rows and three columns of numbers.")
    if cols and a.shape[1] != cols:
        raise DrawingError("Give the easting, northing and level of each point.")
    if a.size > (750000 if cols else 250000):
        raise DrawingError("Use up to 250,000 points or cells.")
    if not np.isfinite(a).all() or a.max() > 1e8 or a.min() < -1e8:
        raise DrawingError("Keep coordinates and levels within 100 million metres of zero.")
    return a.astype(float)


def from_points(xyz: np.ndarray, cell: float) -> Terrain:
    """Use exact lattice samples or interpolate a plane plus inverse-distance squared residuals."""
    p = _array(xyz, 3)
    cell = _number(cell, 0.001, 1e5)
    origin = p[:, :2].min(0)
    xy = (p[:, :2] - origin) / cell
    nx, ny = (int(math.ceil(v - 1e-8)) + 1 for v in xy.max(0))
    if min(nx, ny) < 3 or nx * ny > 250000:
        raise DrawingError("Choose a spacing giving at least 3 by 3 and at most 250,000 cells.")
    ix, iy = np.rint(xy).astype(int).T
    if len(p) == nx * ny and np.max(np.abs(xy - np.rint(xy))) < 1e-8:
        if np.unique(iy * nx + ix).size != len(p):
            raise DrawingError("Give only one level for each position.")
        z = np.empty((ny, nx))
        z[iy, ix] = p[:, 2]
    else:
        if len(p) * nx * ny > 25000000:
            raise DrawingError("Thin the scattered points or use a coarser grid.")
        if len(np.unique(xy, axis=0)) != len(p):
            raise DrawingError("Give only one level for each position.")
        basis = np.column_stack((xy, np.ones(len(p))))
        fit, _, rank, _ = np.linalg.lstsq(basis, p[:, 2], rcond=None)
        if rank < 3:
            raise DrawingError("Include points away from the survey line.")
        residual = p[:, 2] - basis @ fit
        z = np.empty((ny, nx))
        batch = max(1, 250000 // len(p))
        for i in range(0, z.size, batch):
            y, x = np.divmod(np.arange(i, min(i + batch, z.size)), nx)
            r2 = (x[:, None] - xy[:, 0])**2 + (y[:, None] - xy[:, 1])**2
            weights = 1 / np.maximum(r2, 1e-24)
            values = (weights * residual).sum(1) / weights.sum(1)
            z.ravel()[i:i + batch] = x * fit[0] + y * fit[1] + fit[2] + values
    return analyse(z, cell, tuple(origin))


def _flood(z: np.ndarray) -> tuple[np.ndarray, list[int], np.ndarray]:
    h, w = z.shape
    edge = np.ones_like(z, dtype=bool)
    edge[1:-1, 1:-1] = False
    # Pad with a visited border so all eight neighbour offsets are safe.
    seen = np.pad(edge, 1, constant_values=True).ravel().tolist()
    index = np.pad(np.arange(z.size).reshape(z.shape), 1).ravel().tolist()
    levels = np.pad(z, 1).ravel().tolist()
    stride = w + 2
    jumps = [dy * stride + dx for dy, dx in _OFFSETS]
    queue = [(levels[i], int(i)) for i in np.flatnonzero(np.pad(edge, 1))]
    heapq.heapify(queue)
    pit = deque()
    order, parent = [], [-1] * z.size
    while queue or pit:
        level, i = pit.popleft() if pit else heapq.heappop(queue)
        k = index[i]
        order.append(k)
        for step in jumps:
            j = i + step
            if not seen[j]:
                seen[j] = True
                parent[index[j]] = k
                if levels[j] <= level:
                    levels[j] = level
                    pit.append((level, j))
                else:
                    heapq.heappush(queue, (levels[j], j))
    return np.asarray(levels).reshape(h + 2, stride)[1:-1, 1:-1], order, np.array(parent)


def _flow(z: np.ndarray, a: np.ndarray, b: np.ndarray, share: np.ndarray,
          order: list[int], cell: float) -> Flow:
    w = z.shape[1]
    area = [cell * cell] * z.size
    first, second, part = a.tolist(), b.tolist(), share.tolist()
    for i in reversed(order):
        if first[i] >= 0:
            extra = area[i] * part[i]
            area[first[i]] += area[i] - extra
            if extra:
                area[second[i]] += extra
    i = np.arange(z.size)

    def angle(index: np.ndarray) -> np.ndarray:
        return np.degrees(np.arctan2(index // w - i // w, index % w - i % w))

    start = angle(a)
    degrees = (start + share * ((angle(b) - start + 180) % 360 - 180)) % 360
    degrees[a < 0] = -1
    return Flow(*(v.reshape(z.shape) for v in (degrees, np.array(area), a, b, share)))


def analyse(levels: np.ndarray, cell: float, origin: Point = (0, 0)) -> Terrain:
    """Fill to the lowest spill, then route flats along the flood tree to an open edge."""
    z = _array(levels)
    cell = _number(cell, 0.001, 1e5)
    if not isinstance(origin, (list, tuple)) or len(origin) != 2:
        raise DrawingError("Give the easting and northing of the first cell centre.")
    origin = tuple(_number(v, -1e8, 1e8) for v in origin)
    filled, order, a = _flood(z)
    h, w = filled.shape
    pad = np.pad(filled, 1, constant_values=np.inf)
    drops, jumps = [], []
    best = np.zeros(z.size)
    idx = np.arange(z.size)
    for dy, dx in _OFFSETS:
        drop = (filled - pad[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]).ravel()
        drops.append(drop)
        jumps.append(dy * w + dx)
        slope = drop / math.hypot(dy, dx)
        take = slope > best
        a[take] = idx[take] + jumps[-1]
        best[take] = slope[take]
    b = np.full_like(a, -1)
    share = np.zeros(z.size)
    d8 = _flow(z, a.copy(), b.copy(), share.copy(), order, cell)
    # Only gradients strictly inside a facet can beat its bounding D8 rays.
    for j in range(0, 8, 2):
        for k in ((j - 1) % 8, j + 1):
            along = drops[j]
            inside = (along > 0) & (drops[k] > along) & (drops[k] < 2 * along)
            ii = idx[inside]
            across = drops[k][ii] - along[ii]
            slope = np.hypot(along[ii], across)
            take = slope > best[ii]
            ii = ii[take]
            best[ii] = slope[take]
            a[ii], b[ii] = ii + jumps[j], ii + jumps[k]
            share[ii] = np.arctan2(across[take], along[ii]) / (math.pi / 4)
    dinf = _flow(z, a, b, share, order, cell)
    return Terrain(z, cell, origin, filled, d8, dinf, order)


def _index(t: Terrain, point: Cell) -> int:
    if isinstance(point, (tuple, list)) and len(point) == 2 and all(
        isinstance(v, (int, np.integer)) and not isinstance(v, bool) and 0 <= v < n
        for v, n in zip(point, t.levels.shape)
    ):
        return int(point[0]) * t.levels.shape[1] + int(point[1])
    raise DrawingError("Choose a row and column inside the grid, starting at zero.")


def path(t: Terrain, start: Cell, *, dinf: bool = False) -> list[Cell]:
    """Downstream cells, following the larger share where flow divides."""
    f = t.dinf if dinf else t.d8
    i = _index(t, start)
    out = []
    a, b, share = f.first.ravel(), f.second.ravel(), f.share.ravel()
    while i >= 0:
        out.append(divmod(int(i), t.levels.shape[1]))
        i = b[i] if share[i] > 0.5 else a[i]
    return out


def _outline(t: Terrain, mask: np.ndarray) -> list[list[Point]]:
    # Directed edges with wet cells on the left. Turn left at a corner contact.
    edges = set()
    pad = np.pad(mask, 1)
    h, w = mask.shape
    for dy, dx in _OFFSETS[::2]:
        border = mask & ~pad[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
        for y, x in zip(*np.nonzero(border)):
            a = int(x) + (1 + dx + dy) // 2, int(y) + (1 + dy - dx) // 2
            edges.add((a, (a[0] - dy, a[1] + dx)))
    rings = []
    while edges:
        a, b = edges.pop()
        ring = [a, b]
        while b != ring[0]:
            dx, dy = b[0] - a[0], b[1] - a[1]
            for u, v in ((-dy, dx), (dx, dy), (dy, -dx)):
                c = b[0] + u, b[1] + v
                if (b, c) in edges:
                    edges.remove((b, c))
                    a, b = b, c
                    ring.append(b)
                    break
        rings.append([(t.origin[0] + (x - 0.5) * t.cell, t.origin[1] + (y - 0.5) * t.cell)
                      for x, y in ring])
    return rings


def catchment(t: Terrain, outlet: Cell, *, dinf: bool = False) -> Basin:
    """Fraction reaching the outlet and the outline of all contributing cells."""
    target = _index(t, outlet)
    f = t.dinf if dinf else t.d8
    a, b, part = (v.ravel().tolist() for v in (f.first, f.second, f.share))
    weight = [0.0] * t.levels.size
    weight[target] = 1.0
    for i in t.order:
        if i != target and a[i] >= 0:
            weight[i] = (1 - part[i]) * weight[a[i]] + part[i] * weight[b[i]]
    frac = np.asarray(weight).reshape(t.levels.shape)
    return Basin(frac, float(frac.sum() * t.cell**2), _outline(t, frac > 0))


def standing_water(t: Terrain, volume: float) -> Ponding:
    """Allocate m3 by common stage across hollows, capped locally at each spill."""
    volume = _number(volume, 0, 1e15)
    limit = t.filled - t.levels
    area = t.cell**2
    capacity = float(limit.sum() * area)
    if volume >= capacity:
        return Ponding(limit, capacity, volume - capacity)
    wet = limit > 0
    floor, ceiling = t.levels[wet], limit[wet]
    low, high = float(floor.min()), float(t.filled[wet].max())
    for _ in range(60):
        middle = (low + high) / 2
        if middle == low or middle == high:
            break
        depth = np.clip(middle - floor, 0, ceiling)
        if depth.sum() * area <= volume:
            low = middle
        else:
            high = middle
    depth = np.clip(low - t.levels, 0, limit)
    return Ponding(depth, float(depth.sum() * area), 0.0)
