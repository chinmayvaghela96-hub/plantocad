"""Sizes measured from wall to wall in the finished model, and what must not pass as right."""

import pytest
from shapely.geometry import box
from shapely.ops import unary_union

from plan2cad import fittings, measure

HOUSE = box(0, 0, 10, 8).difference(box(0.2, 0.2, 9.8, 7.8))


def free(solid, lines=()):
    return measure.Free(fittings._edges(solid), lines)


def test_a_room_that_is_no_rectangle_is_measured_where_it_is_widest():
    # 9.6 x 7.6 with a store of 3 x 2 in one corner.
    solid = unary_union([HOUSE, box(6.7, 5.7, 9.8, 5.8), box(6.7, 5.7, 6.8, 7.8)])
    room = free(solid)
    assert room.fits((3.0, 3.0), (9.6, 7.6)) == pytest.approx(0, abs=1e-6)
    assert room.fits((3.0, 3.0), (6.5, 7.6)) == pytest.approx(0, abs=1e-6)
    assert room.fits((8.0, 6.8), (3.0, 2.0)) == pytest.approx(0, abs=1e-6)


@pytest.mark.parametrize("size", [(9.5, 7.6), (9.6, 7.5), (6.6, 7.6), (9.6, 2.0), (3.0, 2.0)])
def test_a_wrong_size_does_not_pass(size):
    solid = unary_union([HOUSE, box(6.7, 5.7, 9.8, 5.8), box(6.7, 5.7, 6.8, 7.8)])
    assert free(solid).fits((3.0, 3.0), size) is None


def test_a_room_open_to_the_next_ends_where_the_wall_ends():
    solid = unary_union([HOUSE, box(4.0, 0.2, 4.1, 2.0)])  # a short wall between the two
    room = free(solid)
    assert room.fits((2.0, 1.0), (3.8, 7.6)) is not None
    assert room.fits((2.0, 5.0), (3.8, 7.6)) is not None
    assert room.fits((2.0, 5.0), (4.5, 7.6)) is None


def test_the_edge_of_the_floor_ends_a_room_but_a_missing_wall_does_not():
    wall = box(0, 0, 0.2, 4).union(box(0, 0, 5.0, 0.2)).union(box(0, 3.8, 5.0, 4.0))
    around = box(-1, -1, 9, 5).difference(box(-0.9, -0.9, 8.9, 4.9))
    solid = wall.union(around)
    edge = [((3.7, 0.2), (3.7, 3.8))]
    assert free(solid).fits((2.0, 2.0), (3.5, 3.6)) is None
    assert free(solid, edge).fits((2.0, 2.0), (3.5, 3.6)) is not None
    # A second line close behind it: here stands a wall that the model lacks.
    assert free(solid, [*edge, ((3.85, 0.2), (3.85, 3.8))]).fits((2.0, 2.0), (3.5, 3.6)) is None


@pytest.mark.parametrize("text, sure", [
    ("1.3X0.9", 0.05), ("6.0 x 4.5 m", 0.05), ("1.30X0.90", 0.02), ("3.05x4", 0.02),
    ("1300x900", 0.02), ("10'0\"x12'6\"", 0.02)])
def test_what_is_written_with_one_decimal_is_known_to_5_cm(text, sure):
    assert measure.tolerance(text) == sure


def test_between_slanting_walls_the_middle_is_measured():
    from shapely.geometry import Point, Polygon

    room = Polygon([(0, 0), (4, 0), (4, 1.5), (0, 1.1)])
    closed = fittings._Closed(box(-1, -1, 5, 3).difference(room))
    assert closed.find(Point(2, 0.6), (4.0, 1.3)) is not None
    assert closed.find(Point(2, 0.6), (4.0, 1.2)) is None
