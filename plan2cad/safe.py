"""Unions and cuts that do not give up.

GEOS now and then fails with a TopologyException when many shapes that nearly touch are put
on a grid. On a slightly different grid the same shapes work, so these try again.
"""

import numpy as np
import shapely
from shapely.errors import GEOSException


def _flat(shape):
    """Only the areas of a mix: a cut along an edge can leave a line behind."""
    if shape.geom_type != "GeometryCollection":
        return shape
    return shapely.union_all([g for g in shapely.get_parts(shape)
                              if g.geom_type in ("Polygon", "MultiPolygon")])


def _again(work, shapes, grid: float):
    try:
        return work(shapes, grid)
    except GEOSException:
        shapes = [_flat(s) for s in shapes]
    try:
        return work(shapes, grid)
    except GEOSException:
        pass
    for other in (grid / 7, grid * 1.37, grid * 2.9):
        try:
            return work(shapes, other)
        except GEOSException:
            continue
    # Mended one by one and joined without a grid; this cannot fail on valid shapes.
    return shapely.make_valid(work([_flat(shapely.make_valid(s)) for s in shapes], None))


def union_all(shapes, grid_size: float):
    return _again(lambda s, g: shapely.union_all(s, grid_size=g), list(shapes), grid_size)


def union_apart(shapes, grid_size: float):
    """The same as ``union_all`` for many shapes of which few touch: only those that lie at each
    other are joined, which is much quicker. Corners can differ by the rounding to the grid."""
    shapes = np.array([s for s in shapes if not s.is_empty], dtype=object)
    if len(shapes) < 2:
        return union_all(shapes, grid_size)
    one, other = shapely.STRtree(shapes).query(shapes, predicate="dwithin", distance=4 * grid_size)
    first = list(range(len(shapes)))

    def root(n: int) -> int:
        while first[n] != n:
            first[n] = first[first[n]]
            n = first[n]
        return n

    for a, b in zip(one.tolist(), other.tolist()):
        a, b = root(a), root(b)
        first[max(a, b)] = min(a, b)
    groups: dict[int, list] = {}
    for n, shape in enumerate(shapes):
        groups.setdefault(root(n), []).append(shape)
    return shapely.multipolygons([part for g in groups.values() for part in shapely.get_parts(
        _flat(union_all(g if len(g) > 1 else g * 2, grid_size)))])


def difference(one, two, grid_size: float):
    return _again(lambda s, g: shapely.difference(*s, grid_size=g), [one, two], grid_size)


def intersection(one, two, grid_size: float):
    return _again(lambda s, g: shapely.intersection(*s, grid_size=g), [one, two], grid_size)
