"""Cutting and joining shapes that never ends a whole drawing for one damaged shape.

A room whose outline crosses itself by a hair makes GEOS give up with a TopologyException. One such
room in a real approval plan stopped the reading of the whole sheet. Importing this module sets a
guard round the four operations of shapely: what works stays exactly as it was, and only what fails
is tried again with the shapes mended.
"""

import functools

import numpy as np
import shapely
from shapely.errors import GEOSException

NAMES = ("intersection", "difference", "union", "symmetric_difference", "union_all")
RAW = {name: getattr(shapely, name) for name in NAMES}


def _solid(shape):
    """The shape with an outline that does not cross itself. A surface stays a surface."""
    if shape is None or shape.is_valid:
        return shape
    good = shapely.make_valid(shape)
    if shape.geom_type in ("Polygon", "MultiPolygon") and good.geom_type == "GeometryCollection":
        return RAW["union_all"]([p for p in shapely.get_parts(good)
                                 if p.geom_type in ("Polygon", "MultiPolygon")])
    return good


def _mended(values, grid: float | None = None):
    def one(shape):
        shape = _solid(shape)
        return shape if grid is None or shape is None else _solid(
            shapely.set_precision(shape, grid))

    if values is None or isinstance(values, shapely.Geometry):
        return one(values)
    values = np.asarray(values, dtype=object)
    out = np.empty(values.shape, dtype=object)
    for at in np.ndindex(values.shape):
        out[at] = one(values[at])
    return out


def _guard(work, two: bool):

    @functools.wraps(work, updated=())
    def guarded(*args, **more):
        try:
            return work(*args, **more)
        except GEOSException as why:
            shapes, rest = args[:1 + two], args[1 + two:]
            if len(shapes) < 1 + two:
                raise
            size = max((float(np.nanmax(np.abs(b))) for v in shapes
                        if np.isfinite(b := shapely.bounds(v)).any()), default=1.0)
            # Mended only, then also moved to a grid far finer than any line of a drawing.
            for grid in (None, size * 1e-9, size * 1e-7):
                try:
                    return work(*(_mended(v, grid) for v in shapes), *rest, **more)
                except GEOSException:
                    continue
            raise why

    guarded.mends = True
    return guarded


if not getattr(shapely.intersection, "mends", False):
    for _name in NAMES:
        setattr(shapely, _name, _guard(RAW[_name], _name != "union_all"))
        # Shapes cut one by one (``a.intersection(b)``) take a shorter way in newer versions.
        for _way in (f"{_name}_scalar", f"{_name}_prec_scalar"):
            if _one := getattr(shapely.lib, _way, None):
                setattr(shapely.lib, _way, _guard(_one, True))
