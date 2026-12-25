"""Road sheets plotted to PDF: a painted road, shown in strips that belong together."""

import io
import re

import ezdxf
import numpy as np
import pytest
import shapely
from shapely.geometry import LineString, Polygon, box

from plan2cad.model import Item
from plan2cad.roads import job, sheet

MARKS = re.compile("mark", re.I)
ROAD = Polygon([(0, 0), (120, 0), (120, 9), (0, 9)])


def shape(n, points, layer, fill="0.20,0.20,0.20", closed=True):
    return Item(n, "poly", points, src=layer, fill=fill, filled=bool(fill), closed=closed)


def test_the_road_is_the_painted_surface_and_the_marking_on_it():
    items = [shape(1, list(ROAD.exterior.coords)[:-1], "XX_Asphalt_Road"),
             shape(2, [(10, 4), (12, 4), (12, 4.2), (10, 4.2)], "LANE MARKING", "1.00,1.00,1.00"),
             shape(3, [(0, 20), (120, 20), (120, 40), (0, 40)], "Building Hatch"),
             shape(4, [(0, 9), (120, 9), (120, 12), (0, 12)], "FP_Footpath road")]
    found = shapely.union_all(sheet.surface(items, 1.0, MARKS))
    assert found.symmetric_difference(ROAD).area < 0.01


def test_no_painted_road_on_an_ordinary_sheet():
    assert sheet.surface([shape(1, [(0, 0), (90, 0), (90, 9)], "HATCH")], 1.0, MARKS) == []


def test_seams_and_pinholes_of_the_plot_are_closed():
    seam = shapely.union_all([box(0, 0, 50, 9), box(50.02, 0, 120, 9)]).difference(
        box(20, 4, 20.5, 4.5))
    road, cut = sheet.clean(seam, 1.0, box(0, -20, 200, 30))
    assert road.geom_type == "Polygon" and not road.interiors
    # The sheet ends at x = 0, so the road is cut there and has no kerb.
    assert len(cut) == 1 and cut[0].length == pytest.approx(9, abs=0.3)


def strips():
    """One road in two windows, one above the other, sharing 40 units with a few objects."""
    rng = np.random.default_rng(3)
    things = [(x, y, 1 + 3 * a, 1 + 3 * b)
              for x, y, a, b in rng.uniform((0, 10, 0, 0), (180, 28, 1, 1), (400, 4))]
    items, n = [], 0
    for x0, dx, dy in ((0, 0, 0), (80, -80, -50)):
        for x, y, w, h in things:
            if x0 <= x and x + w <= x0 + 100:
                n += 1
                items.append(shape(n, [(x + dx, y + dy), (x + w + dx, y + dy),
                                       (x + w / 2 + dx, y + h + dy)], "TREE", ""))
    return items, [(0, 0, 100, 32), (0, -50, 100, -18)]


def test_strips_of_one_road_are_joined():
    items, views = strips()
    placed = sheet.places(items, views)
    moves = {view: move for view, move in placed}
    assert moves[views[1]] == pytest.approx((80, 50), abs=0.1)
    joined = sheet.Joined(placed)
    assert joined.whole.bounds == pytest.approx((0, 0, 180, 32), abs=0.2)
    # A line in the shared part is kept once.
    both = [np.array([(85.0, 5), (95, 5)]), np.array([(5.0, -45), (15, -45)])]
    assert sum(LineString(p).length for p in joined.lines(both)) == pytest.approx(10, abs=0.3)


def test_views_of_different_places_stay_apart():
    items, views = strips()
    other = [i for i in items if i.pts[0][1] > 0]
    assert len(sheet.places(other, views)) == 1


@pytest.fixture(scope="module")
def painted():
    source = job.Source(
        {"SITE|TREE": [np.array([(5.0, 15), (6, 16), (7, 15)])],
         "Pedestrian crossing": [np.array([(60.0, y), (63, y)]) for y in np.arange(0.5, 9, 1)]},
        "pdf", scales=[1000.0], road=shapely.union_all([ROAD, box(50, 9, 56, 40)]),
        whole=box(-10, -20, 120, 60), colors={"SITE|TREE": "0.00,0.50,0.00"})
    return job.run(source, unit=1.0)


def test_painted_road_is_marked_without_a_kerb_layer(painted):
    assert painted.kerb == [] and painted.marking.middle
    assert painted.marking.road.area == pytest.approx(120 * 9 + 6 * 31, rel=0.01)
    inside = painted.marking.road.buffer(0.01)
    assert all(inside.covers(g) for g in painted.marking.middle)


def test_pdf_sheet_becomes_a_layered_drawing_in_metres(painted):
    doc = ezdxf.read(io.StringIO(job.to_dxf(painted).decode("utf-8")))
    assert {"TREE", "Pedestrian crossing", "ROAD-KERB", "LM-LANE LINE"} <= {
        layer.dxf.name for layer in doc.layers}
    assert doc.layers.get("TREE").rgb == (0, 128, 0)
    tree, = doc.modelspace().query('LWPOLYLINE[layer=="TREE"]')
    corner = np.array(tree.get_points("xy")[0]) + painted.origin
    assert corner == pytest.approx((5, 15), abs=0.01)
