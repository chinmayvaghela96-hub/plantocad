"""Stairs that turn, and the walls round pipe shafts."""

import math

import pytest
import shapely
from shapely.geometry import LineString, Point, Polygon, box

from plan2cad import building, convert, fittings
from plan2cad.model import DOOR
from tests.test_fittings import SHELL, Sheet, T, closed, parts, solids

WIDE, TREAD = 0.9, 0.25
X, Y = 3.0, 4.0  # the inner corner of the turn


def rays(sheet, angles, hub=(X, Y), wide=WIDE, start=0.0):
    """Lines from the inner corner to the square round it."""
    for angle in angles:
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        long = wide / max(abs(c), abs(s))
        sheet.line((hub[0] + start * c, hub[1] + start * s), (hub[0] + long * c, hub[1] + long * s))


def up_flight(sheet, count, x=X, y=Y):
    """Steps that climb towards +y and end at the corner; their inner side is on the left."""
    for n in range(count):
        sheet.line((x, y - n * TREAD), (x + WIDE, y - n * TREAD))


def left_flight(sheet, count):
    """Steps that go on from the corner towards -x."""
    for n in range(count):
        sheet.line((X - n * TREAD, Y), (X - n * TREAD, Y + WIDE))


def house(draw):
    sheet = Sheet()
    sheet.walls(SHELL)
    draw(sheet)
    return building.build([sheet.floor("Ground")])


def found(draw, mm=1.0):
    sheet = Sheet()
    sheet.walls(SHELL)
    draw(sheet)
    return building._Floor("Ground", sheet.items, mm, None, 1, (0.0, 0.0), 3.0).found


def test_a_quarter_turn_has_a_step_between_every_two_lines():
    def draw(sheet):
        up_flight(sheet, 6)
        rays(sheet, (30, 60))
        left_flight(sheet, 8)
        sheet.word("UP", X + 0.3, Y - 5 * TREAD - 0.35)

    made = house(draw)
    assert made["stairs"] == [{"from": "Ground", "risers": 16, "riser_mm": 194, "tread_mm": 250,
                               "width_m": 0.9, "winding": True}]
    steps = [s for s in solids(made) if "Step" in s[0]]
    assert len(steps) == 15 and not [s for s in solids(made) if "Landing" in s[0]]
    tops = sorted(round(float(high[2]), 3) for _, _, high in steps)
    assert tops == pytest.approx([3.1 / 16 * n for n in range(1, 16)], abs=0.002)
    closed(made)
    (stair,) = found(draw).stairs
    corner = box(X, Y, X + WIDE, Y + WIDE)
    winders = [t for t in stair.flights[0].treads if corner.contains(t.representative_point())]
    assert len(winders) == 3
    assert shapely.union_all(winders).symmetric_difference(corner).area < 0.002
    # Every step is reached from the one before it.
    for a, b in zip(stair.flights[0].treads, stair.flights[0].treads[1:]):
        assert a.buffer(0.01).intersection(b).area > 0.004


def test_the_way_down_is_the_same_stair():
    def draw(sheet):
        up_flight(sheet, 6)
        rays(sheet, (30, 60))
        left_flight(sheet, 8)
        sheet.word("DN", X - 7 * TREAD - 0.35, Y + 0.4)

    (stair,) = found(draw).stairs
    assert (stair.goes, stair.risers) == ("down", 16)
    assert stair.flights[0].lines[0][0][1] == pytest.approx(stair.flights[0].lines[0][1][1])
    assert stair.flights[0].lines[-1][0][0] == pytest.approx(X - 7 * TREAD, abs=0.005)


def test_a_half_turn_round_two_posts():
    """As in lofts: three winders, two straight steps, three winders."""
    well = 0.5

    def draw(sheet):
        up_flight(sheet, 5)
        rays(sheet, (30, 60, 90))
        sheet.line((X - well / 2, Y), (X - well / 2, Y + WIDE))
        rays(sheet, (90, 120, 150), hub=(X - well, Y))
        for n in range(5):
            sheet.line((X - well - WIDE, Y - n * TREAD), (X - well, Y - n * TREAD))
        sheet.word("UP", X + 0.3, Y - 4 * TREAD - 0.35)

    (stair,) = found(draw).stairs
    assert stair.risers == 5 + 7 + 5 and not stair.landings
    treads = stair.flights[0].treads
    assert len(treads) == 16 and all(t.is_valid and t.area > 0.05 for t in treads)
    turn = box(X - well - WIDE, Y, X + WIDE, Y + WIDE)
    assert shapely.union_all(treads).intersection(turn).area == pytest.approx(turn.area, abs=0.01)


@pytest.mark.parametrize("start", [True, False])
def test_winders_at_the_start_or_the_end(start):
    def draw(sheet):
        up_flight(sheet, 12)
        rays(sheet, (30, 60))
        if start:
            sheet.word("UP", X - 0.35, Y + 0.4)
        else:
            sheet.word("UP", X + 0.3, Y - 11 * TREAD - 0.35)

    (stair,) = found(draw).stairs
    assert (stair.risers, stair.goes) == (15, "up")
    end = LineString(stair.flights[0].lines[0 if start else -1])
    assert end.distance(Point(X, Y + WIDE / 2)) < 0.01  # it leaves through the side


def test_one_straight_step_after_the_winders():
    def draw(sheet):
        up_flight(sheet, 11)
        rays(sheet, (30, 60))
        left_flight(sheet, 3)
        sheet.word("UP", X + 0.3, Y - 10 * TREAD - 0.35)

    (stair,) = found(draw).stairs
    assert stair.risers == 11 + 2 + 3


def test_an_empty_corner_stays_a_landing():
    def draw(sheet):
        up_flight(sheet, 8)
        left_flight(sheet, 8)
        sheet.word("UP", X + 0.3, Y - 7 * TREAD - 0.35)

    (stair,) = found(draw).stairs
    assert stair.risers == 16 and len(stair.landings) == 1 and not stair.flights[0].treads


def test_a_ramp_that_turns_is_no_stair():
    def draw(sheet):
        for n in range(6):
            sheet.line((X, Y - 0.6 * n), (X + 1.8, Y - 0.6 * n))
        rays(sheet, (15, 30, 45, 60, 75), wide=1.8)

    assert not found(draw).stairs


def spiral(sheet, count=16, step=22.5, inner=0.1, outer=0.9, at=(4.5, 6.0)):
    for n in range(count):
        c, s = math.cos(math.radians(n * step)), math.sin(math.radians(n * step))
        sheet.line((at[0] + inner * c, at[1] + inner * s), (at[0] + outer * c, at[1] + outer * s))


def test_a_spiral_stair():
    def draw(sheet):
        spiral(sheet, 15)
        sheet.word("UP", 5.45, 5.75)

    made = house(draw)
    (stair,) = made["stairs"]
    assert (stair["risers"], stair["winding"], stair["width_m"]) == (15, True, 0.8)
    steps = [s for s in solids(made) if "Step" in s[0]]
    assert len(steps) == 14
    assert parts(made, "rail")
    closed(made)


def test_a_round_table_is_no_stair():
    assert not found(lambda sheet: spiral(sheet, 16)).stairs


def test_a_break_line_does_not_cut_a_stair():
    def draw(sheet):
        for n in range(16):
            y = 2.0 + n * TREAD
            if n in (7, 8):  # cut short by the break line
                sheet.line((X, y), (X + 0.35, y))
            else:
                sheet.line((X, y), (X + WIDE, y))
        sheet.word("UP", X + 0.3, 1.65)

    (stair,) = found(draw).stairs
    assert stair.risers == 16 and len(stair.flights) == 1 and not stair.landings


# --------------------------------------------------------------------------- #
# Pipe shafts
# --------------------------------------------------------------------------- #


def walls_of(draw):
    sheet = Sheet()
    sheet.walls(SHELL)
    draw(sheet)
    plan, _, _ = convert.layout(sheet.items, 1.0)
    return plan


def ring(sheet, shape: Polygon, **more):
    sheet.add("poly", list(shape.exterior.coords)[:-1], more.pop("layer", "0"), closed=True)


def test_the_other_face_of_a_shaft_may_be_in_another_pen():
    inner = box(T, 4.0, T + 1.2, 5.5)

    def draw(sheet):
        ring(sheet, inner)
        sheet.line((T, 3.85), (T + 1.35, 3.85), (T + 1.35, 5.65), (T, 5.65))
        sheet.word("VSHAFT 1.20x1.50", T + 0.1, 4.6)

    plan = walls_of(draw)
    want = box(T, 3.85, T + 1.35, 5.65).difference(inner)
    got = plan.filled.difference(SHELL)
    assert got.symmetric_difference(want).area < 0.004
    assert not any("shaft" in w for w in plan.warnings)


def test_a_single_line_gets_a_thin_wall_and_a_note():
    inner = box(T, 4.0, T + 1.2, 5.5)

    def draw(sheet):
        ring(sheet, inner)
        sheet.word("SHAFT", T + 0.4, 4.6)

    plan = walls_of(draw)
    assert plan.filled.intersection(inner).area < 1e-3  # its written size stays free
    want = box(T, 3.9, T + 1.3, 5.6).difference(inner)
    assert plan.filled.difference(SHELL).symmetric_difference(want).area < 0.004
    assert any("3 side(s) of pipe shafts" in w for w in plan.warnings)


def test_a_door_to_the_shaft_stays_open():
    inner = box(T, 4.0, T + 1.2, 5.5)

    def draw(sheet):
        ring(sheet, inner)
        ring(sheet, box(T + 1.2, 4.3, T + 1.3, 5.1), layer=DOOR)
        sheet.word("DUCT", T + 0.4, 4.6)

    assert walls_of(draw).filled.intersection(box(T + 1.2, 4.32, T + 1.3, 5.08)).area < 1e-3


@pytest.mark.parametrize("words", [("SHAFT DETAIL SEE NOTE",), ("SHAFT", "BALCONY"), ("STORE",)])
def test_other_outlines_get_no_walls(words):
    def draw(sheet):
        ring(sheet, box(T, 4.0, T + 2.2, 5.5))
        for n, word in enumerate(words):
            sheet.word(word, T + 0.2, 4.4 + 0.5 * n)

    assert walls_of(draw).filled.difference(SHELL).area < 1e-3


def test_flights_keep_their_steps_when_moved_and_turned():
    lines = [((0, n * 0.25), (1, n * 0.25)) for n in range(4)]
    flight = fittings.Flight(lines, treads=[box(0, n * 0.25, 1, n * 0.25 + 0.25) for n in range(3)])
    far = flight.moved(5, 0).turned()
    assert far.treads[0].bounds == (5, 0.5, 6, 0.75) and far.lines[0][0] == (5, 0.75)


def test_hatching_is_no_outline_of_a_shaft():
    inner = box(T, 4.0, T + 1.2, 5.5)

    def draw(sheet):
        # Four loose lines instead of an outline, and hatching in the same pen.
        corners = list(inner.exterior.coords)
        for a, b in zip(corners, corners[1:]):
            sheet.line(a, b)
        for n in range(-4, 6):
            part = LineString([(T, 4.0 + 0.3 * n), (T + 3, 7.0 + 0.3 * n)]).intersection(inner)
            if part.length > 0.1:
                sheet.line(*part.coords)
        sheet.word("SHAFT", T + 0.4, 4.6)

    want = box(T, 3.9, T + 1.3, 5.6).difference(inner)
    assert walls_of(draw).filled.difference(SHELL).symmetric_difference(want).area < 0.004


def test_a_line_across_a_shaft_puts_no_wall_into_it():
    inner = box(T, 4.0, T + 1.2, 5.5)

    def draw(sheet):
        for a, b in zip(inner.exterior.coords, list(inner.exterior.coords)[1:]):
            sheet.line(a, b)
        sheet.line((T + 0.9, 2.0), (T + 0.9, 8.0))
        sheet.line((T - 1, 5.35), (6, 5.35))
        sheet.word("VSHAFT 1.20x1.50", T + 0.1, 4.6)

    plan = walls_of(draw)
    assert plan.filled.intersection(inner).area < 1e-3
    assert plan.filled.difference(SHELL).intersection(box(T + 1.2, 4, T + 1.3, 5.5)).area > 0.14


def test_walls_added_round_a_shaft_do_not_move_a_floor():
    """The same house twice; the upper plan names the shaft, the lower one does not."""
    inner = box(T, 4.0, T + 1.2, 5.5)
    lower, upper = Sheet((3, 40)), Sheet((-20, 7))
    for sheet in (lower, upper):
        sheet.walls(shapely.union_all([SHELL, box(4, T, 4.1, 7), box(4, 6.9, 9 - T, 7)]))
        ring(sheet, inner)
    upper.word("SHAFT", T + 0.4, 4.6)
    floor = building._Floor("Upper", upper.items, 1.0, None, 1, (0.0, 0.0), 3.0)
    assert floor.walls.area > floor.drawn.area + 0.3
    made = building.build([lower.floor("Ground"), upper.floor("First")])
    assert made["floors"][1]["at"] == pytest.approx(made["floors"][0]["at"], abs=0.002)
    assert made["floors"][1]["sure"]
