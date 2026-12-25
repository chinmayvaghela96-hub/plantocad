"""Real apartment layouts for practice drawings.

Room shapes come from Modified Swiss Dwellings (van Engelenburg et al., CC BY 4.0,
https://zenodo.org/records/17294451), read straight from the zip. The rooms are real, the walls
are the space between them; doors, windows and furniture are placed at random.
"""

import json
import math
import zipfile
from functools import cache
from pathlib import Path

import numpy as np
import shapely
from shapely.affinity import rotate, scale
from shapely.geometry import LineString, Polygon

from .plans import Plan, add_opening

ZIP = Path(__file__).parent / "real" / "msd" / "msd_01_json.zip"


@cache
def _zip():
    archive = zipfile.ZipFile(ZIP)
    return archive, sorted(n for n in archive.namelist() if n.endswith("_geom.json"))


def rooms_of(name: str) -> list[tuple[str, Polygon]]:
    """(apartment, shape in mm) of every room of one floor."""
    archive, _ = _zip()
    out = {}
    for entry in json.loads(archive.read(name)):
        about = entry.get("dictionary", {})
        if entry.get("type") != "Face" or not isinstance(about.get("geom"), str):
            continue
        shape = shapely.from_wkt(about["geom"])
        if isinstance(shape, Polygon) and shape.is_valid and shape.area > 0.3:
            out[about.get("area_id")] = (str(about.get("apartment_id")),
                                         scale(shape, 1000, 1000, origin=(0, 0)))
    return list(out.values())


def _square_up(rooms: list[Polygon]) -> list[Polygon]:
    """Turn the building so that most of its walls run level or upright."""
    weights = np.zeros(900)
    for room in rooms:
        c = np.array(room.exterior.coords)
        d = np.diff(c, axis=0)
        angle = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 90
        np.add.at(weights, (angle * 10).astype(int) % 900, np.hypot(*d.T))
    weights = weights + np.roll(weights, 1) + np.roll(weights, -1)
    turn = (int(np.argmax(weights)) + 0.5) / 10
    middle = shapely.union_all(rooms).centroid
    return [shapely.simplify(rotate(r, -turn, origin=middle), 15) for r in rooms]


def make(rnd) -> Plan:
    _, names = _zip()
    rooms = rooms_of(rnd.choice(names))
    flats = sorted({a for a, _ in rooms if a != "None"})
    if flats and rnd.random() < 0.75:
        chosen = set(rnd.sample(flats, min(len(flats), rnd.choice([1, 1, 1, 2]))))
        rooms = [r for r in rooms if r[0] in chosen]
    shapes = _square_up([r for _, r in rooms])
    if rnd.random() < 0.5:
        shapes = [scale(r, -1, 1, origin=(0, 0)) for r in shapes]
    if len(shapes) < 3:
        raise ValueError("too few rooms")
    outer = rnd.choice([150, 200, 230, 250, 300, 350, 450, 600])
    whole = shapely.union_all(shapes)
    floor = whole.buffer(300, join_style="mitre").buffer(-300, join_style="mitre")
    if isinstance(floor, Polygon):
        parts = [floor]
    else:
        parts = [g for g in floor.geoms if g.area > 4e6]
    floor = max(parts, key=lambda g: g.area)
    floor = Polygon(floor.exterior, [h for h in floor.interiors if Polygon(h).area > 1.5e6])
    shapes = [r for r in shapes if r.intersection(floor).area > 0.9 * r.area]
    x0, y0, x1, y1 = floor.bounds
    if len(shapes) < 3 or max(x1 - x0, y1 - y0) > 45000:
        raise ValueError("not a usable floor")
    walls = floor.buffer(outer, join_style="mitre").difference(shapely.union_all(shapes))
    walls = walls.buffer(-15, join_style="mitre").buffer(15, join_style="mitre")
    plan = Plan(shapes, walls, outer=outer, inner=115, clear=True)

    edges = []
    for n, room in enumerate(shapes):
        c = list(shapely.geometry.polygon.orient(room).exterior.coords)
        for a, b in zip(c, c[1:]):
            size = math.dist(a, b)
            if size > 700:
                u = ((b[0] - a[0]) / size, (b[1] - a[1]) / size)
                edges.append((n, a, u, size))
    order = list(range(len(edges)))
    rnd.shuffle(order)
    met = {}
    for i in order:
        n, a, u, size = edges[i]
        out = (u[1], -u[0])  # away from the room
        shared = False
        for m, p, v, other in edges:
            if m == n or u[0] * v[0] + u[1] * v[1] > -0.999:
                continue
            gap = (p[0] - a[0]) * out[0] + (p[1] - a[1]) * out[1]
            if not 40 < gap < 520:
                continue
            t0 = (p[0] - a[0]) * u[0] + (p[1] - a[1]) * u[1]
            lo, hi = max(0.0, t0 - other), min(size, t0)
            if hi - lo < 500:
                continue
            shared = True
            pair = min(m, n), max(m, n)
            if hi - lo > 900 and pair not in met and rnd.random() < 0.7:
                mid = [(a[0] + u[0] * t + out[0] * gap / 2, a[1] + u[1] * t + out[1] * gap / 2)
                       for t in (lo, hi)]
                before = len(plan.openings)
                add_opening(plan, rnd, LineString(mid), gap,
                            ["swing"] * 9 + ["gap", "sliding", "double"],
                            [700, 750, 800, 800, 900, 900, 1000, 1200, 1500], 60)
                if len(plan.openings) > before:
                    met[pair] = True
        if shared or size < 1100:
            continue
        middle = (a[0] + u[0] * size / 2 + out[0] * (outer + 60),
                  a[1] + u[1] * size / 2 + out[1] * (outer + 60))
        if floor.contains(shapely.Point(middle)):
            continue
        line = LineString([(a[0] + u[0] * t + out[0] * outer / 2,
                            a[1] + u[1] * t + out[1] * outer / 2) for t in (0, size)])
        if rnd.random() < 0.1:
            add_opening(plan, rnd, line, outer, ["swing"] * 3 + ["sliding", "double"],
                        [900, 1000, 1200, 1800, 2100], 60)
        for _ in range(rnd.choice([0, 1, 1, 1, 2])):
            add_opening(plan, rnd, line, outer, ["window"],
                        [600, 900, 1200, 1500, 1800, 2100, 2700], 60)
    plan.walls = walls.difference(shapely.union_all([o.box(1) for o in plan.openings]))
    return plan
