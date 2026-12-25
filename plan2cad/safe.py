"""Unions and cuts that do not give up.

GEOS now and then fails with a TopologyException when many shapes that nearly touch are put
on a grid. On a slightly different grid the same shapes work, so these try again.
"""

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


def difference(one, two, grid_size: float):
    return _again(lambda s, g: shapely.difference(*s, grid_size=g), [one, two], grid_size)


def intersection(one, two, grid_size: float):
    return _again(lambda s, g: shapely.intersection(*s, grid_size=g), [one, two], grid_size)
