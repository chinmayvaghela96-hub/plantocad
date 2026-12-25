"""Interior layouts: more than walls on the wall layer, columns, thin partitions, doors in a row."""

import math

import pytest
import shapely
from shapely.geometry import LineString, box

from plan2cad import cad_export as cad
from plan2cad import classify
from plan2cad.convert import build_dxf
from plan2cad.model import DOOR, OTHER, WALL, Item

K = 0.005  # metres for one unit of the page: a plan at 1:14
T = 0.13


class Page:
    """Items as they come from a PDF with layers, drawn in metres."""

    def __init__(self):
        self.items = []

    def add(self, points, src="", pen="0.1|0,0,0|s", **more):
        at = [(x / K, y / K) for x, y in points]
        self.items.append(Item(len(self.items), "poly", at, src=src, pen=pen, **more))

    def solid(self, shape, src="HATCH"):
        """A grey wall with its outline on the wall layer."""
        for part in getattr(shape, "geoms", [shape]):
            ring = list(part.exterior.coords)
            assert not part.interiors
            self.add(ring[:-1], src, closed=True, filled=True, fill="0.7,0.7,0.7")
            for a, b in zip(ring, ring[1:]):
                self.add([a, b], "WALLS")

    def read(self):
        classify.classify(self.items, K * 1000, set(), (2400, 2400))
        return classify._solid(self.items, K)[1]


def room(w=6, d=9, column=0.0):
    """Walls round a room with a front door; a column in the far corner."""
    walls = box(0, 0, w, d).difference(box(T, T, w - T, d - T)).difference(box(1, -1, 2, 1))
    if column:
        walls = walls.union(box(w - column, d - column, w, d))
    # Opened at the door, the ring is one outline without a hole.
    return walls


def dashes(page, y, x1):
    x = 0.4
    while x < x1:
        page.add([(x, y), (x + 0.2, y)], "WALLS", "0.1|1,0,1|s")
        x += 0.35


def test_beams_and_sizes_on_the_wall_layer_are_no_walls():
    page, walls = Page(), room()
    page.solid(walls)
    for y in (0.3, 0.42, 8.6, 8.72):  # both edges of a beam above, dashed
        dashes(page, y, 5.5)
    page.add([(3, T), (3, 9 - T)], "WALLS", "0.1|0.4,0.4,0.4|s")
    built = page.read()
    assert built.symmetric_difference(walls).area < 0.01


def test_old_walls_without_a_fill_still_count():
    page = Page()
    page.solid(room())
    old = box(6, 0, 12, 9).difference(box(6, T, 12 - T, 9 - T))
    ring = list(old.exterior.coords)
    for a, b in zip(ring, ring[1:]):
        page.add([a, b], "WALLS")
    assert page.read().area == pytest.approx(room().area + old.area, rel=0.03)


def test_a_column_thicker_than_any_wall():
    page, walls = Page(), room(column=0.7)
    page.solid(walls)
    built = page.read()
    assert built.symmetric_difference(walls).area < 0.01
    # Never larger than drawn.
    assert built.bounds == pytest.approx(walls.bounds, abs=0.0015)


def test_a_duct_is_not_filled():
    inner, outer = box(T, T, 1, 1), box(0, 0, 1 + T, 1 + T)
    lines = [[(a, b) for a, b in zip(r.exterior.coords, list(r.exterior.coords)[1:])]
             for r in (inner, outer)]
    segments = lines[0] + lines[1]
    built = cad._fill_junctions(segments, cad._pair_walls(segments), lines)
    assert not built.contains(shapely.Point(0.5, 0.5))


def cabin(page, thick=0.08, door=True):
    """A partition at y = 4 with the furniture, and a door beside it up to the wall."""
    y = 4
    page.add([(T, y), (4.8, y), (4.8, y + thick), (T, y + thick), (T, y)], "FURNITURE")
    if door:
        for x in (4.8, 5.82):
            page.add([(x, y), (x + 0.05, y), (x + 0.05, y + thick), (x, y + thick), (x, y)],
                     "DOORS")
        page.add([(4.85, y + 0.03), (5.82, y + 0.03)], "DOORS")
        page.add([(5.8, y), (5.8, y - 0.95), (5.76, y - 0.95), (5.76, y)], "DOORS")


@pytest.mark.parametrize("thick, door, found", [
    (0.08, True, True), (0.08, False, False), (0.45, True, False),
])
def test_a_thin_partition_ends_at_a_door(thick, door, found):
    page = Page()
    page.solid(room())
    cabin(page, thick, door)
    built = page.read()
    assert built.buffer(0.01).contains(LineString([(0.2, 4.04), (4.7, 4.04)])) == found
    assert all(i.layer != WALL for i in page.items if i.src == "FURNITURE")


def test_a_partition_with_its_door_makes_a_room():
    page = Page()
    page.solid(room())
    cabin(page)
    page.read()
    plan = cad.layout_dxf(build_dxf(page.items, K * 1000), unit="mm")
    assert [round(o.width, 2) for o in plan.openings] == [1.07]
    assert sorted(round(r.area) for r in cad.rooms_within(plan.filled, 1.1)) == [22, 27]


def test_two_doors_that_touch_stay_two():
    # The open leaf of the front door comes within 5 cm of the frame of another door.
    walls = box(0, 0, 6, 5).difference(box(T, T, 6 - T, 5 - T))
    walls = walls.difference(shapely.union_all([box(2, -1, 3, 1), box(5, 1.2, 7, 2.2)]))
    page = Page()
    for part in walls.geoms:
        ring = list(part.exterior.coords)
        for a, b in zip(ring, ring[1:]):
            page.add([a, b], "WALLS", layer=WALL)
    page.add([(5.9, 1.2), (5.9, 2.2)], "DOORS", layer=DOOR)
    page.add([(5.9, 1.2), (4.95, 1.2), (4.95, 1.16), (5.9, 1.16)], "DOORS", layer=DOOR)
    page.add([(2, 0.06), (3, 0.06)], "DOORS", layer=DOOR)
    page.add([(3, 0.06), (3.6, 0.65), (4.94, 1.12)], "DOORS", layer=DOOR)  # a long swing
    plan = cad.layout_dxf(build_dxf(page.items, K * 1000), unit="mm")
    assert sorted(round(o.width, 2) for o in plan.openings) == [1.0, 1.0]
    assert plan.left == 0 and math.isclose(plan.solid.area, walls.area, rel_tol=0.01)
    assert OTHER not in {i.layer for i in page.items}
