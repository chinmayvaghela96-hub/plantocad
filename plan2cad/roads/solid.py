"""3D model of one junction option, for SketchUp and at its real place on the globe."""

import io
import math
import zipfile
from xml.sax.saxutils import escape

import shapely
from shapely.geometry import LineString, Point, Polygon

from .. import cad_export as cad
from . import design
from .design import RING_WIDTH, Layout

KERB = 0.15  # height of a kerb
PAINT = 0.01
BUILDING = 9.0  # the map gives no heights here, so every building gets this one
MATERIALS = {
    "road": (0.27, 0.28, 0.30, 1), "footpath": (0.74, 0.71, 0.66, 1),
    "median": (0.45, 0.60, 0.38, 1), "paint": (0.96, 0.96, 0.94, 1),
    "building": (0.88, 0.86, 0.82, 1),
}


def _dashes(line: LineString, dash: float = 3.0, gap: float = 4.5):
    at = 0.0
    while at < line.length - 0.3:
        yield shapely.ops.substring(line, at, min(at + dash, line.length))
        at += dash + gap


def _arrow(arrow: dict) -> list[LineString]:
    (x, y), (ux, uy) = arrow["at"], arrow["way"]

    def at(f, s):
        return x + ux * f - uy * s, y + uy * f + ux * s

    out = [LineString([at(-2, 0), at(0.6, 0)])]
    for turn in arrow["turns"]:
        if turn == "straight":
            out += [LineString([at(0, 0), at(2, 0)]),
                    LineString([at(1.3, 0.35), at(2, 0), at(1.3, -0.35)])]
        else:
            s = 1 if turn == "left" else -1
            out += [LineString([at(0, 0), at(0.6, 0), at(0.6, s * 1.1)]),
                    LineString([at(0.95, s * 0.55), at(0.6, s * 1.1), at(0.25, s * 0.55)])]
    return out


def solids(place: dict, plan: Layout) -> list:
    out = []

    def add(name, material, shape, bottom, top, smallest=0.02):
        shape = shapely.set_precision(shape.buffer(0), 0.001)
        for n, part in enumerate(cad._polygons(shape, smallest), 1):
            out.append(cad._Solid(f"{name} {n}", material, part, bottom, top))

    island = Point(0, 0).buffer(plan.island, 24) if plan.control == "roundabout" else Polygon()
    raised = shapely.union_all([*plan.medians, island])
    add("Road", "road", plan.road, -0.2, 0.0)
    add("Footpath", "footpath", plan.footpaths, -0.2, KERB)
    add("Median", "median", raised, 0.0, KERB)
    marks = design.markings(plan)
    paint = [Polygon(bar) for bar in marks["zebra"]]
    paint += [LineString(s).buffer(0.15, cap_style="flat") for s in marks["stops"]]
    lanes = [LineString(p) for p in marks["lanes"]]
    if plan.control == "roundabout":
        lanes += [LineString(Point(0, 0).buffer(plan.island + n * RING_WIDTH, 24).exterior.coords)
                  for n in range(1, plan.ring_lanes)]
    paint += [d.buffer(0.06, cap_style="flat") for line in lanes for d in _dashes(line)]
    paint += [s.buffer(0.08, cap_style="flat") for a in marks["arrows"] for s in _arrow(a)]
    add("Marking", "paint", shapely.union_all(paint).intersection(plan.road).difference(raised),
        0.0, PAINT)
    ground = plan.road.union(plan.footpaths)
    for ring in place["buildings"]:
        shape = Polygon(ring).buffer(0) if len(ring) > 3 else Polygon()
        if shape.area > 4 and shape.distance(ground) < 60:
            add("Building", "building", shape, 0.0, BUILDING, 4)
    return out


def dae(place: dict, plan: Layout) -> str:
    return cad._write_dae(solids(place, plan), MATERIALS)


def kmz(place: dict, plan: Layout, name: str) -> bytes:
    """The same model with its latitude and longitude, north up."""
    lat, lon = place["lat"], place["lon"]
    title = escape(f"{place['name']} - {name}")
    away = max(150, 1.6 * math.hypot(*(b - a for a, b in zip(plan.road.bounds[:2],
                                                            plan.road.bounds[2:]))))
    kml = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>{title}</name><Placemark>
<name>{title}</name>
<description>Concept only. Map data (c) OpenStreetMap contributors, ODbL.</description>
<LookAt><longitude>{lon:.7f}</longitude><latitude>{lat:.7f}</latitude><altitude>0</altitude>
<heading>0</heading><tilt>45</tilt><range>{away:.0f}</range></LookAt>
<Model id="model"><altitudeMode>relativeToGround</altitudeMode>
<Location><longitude>{lon:.7f}</longitude><latitude>{lat:.7f}</latitude><altitude>0.2</altitude>
</Location><Orientation><heading>0</heading><tilt>0</tilt><roll>0</roll></Orientation>
<Scale><x>1</x><y>1</y><z>1</z></Scale><Link><href>models/road.dae</href></Link></Model>
</Placemark></Document></kml>"""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as file:
        file.writestr("doc.kml", kml)
        file.writestr("models/road.dae", dae(place, plan))
    return stream.getvalue()
