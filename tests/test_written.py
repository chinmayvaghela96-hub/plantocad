"""What a written size says about the walls: railings of balconies, walls that reach into a room."""

import shapely
from shapely.geometry import Point, box

from plan2cad import balconies, building
from plan2cad.model import DOOR, WINDOW
from tests.test_fittings import SHELL, Sheet, T
from tests.test_winding import ring, walls_of

RIGHT, TOP = SHELL.bounds[2:]


def sizes(draw):
    sheet = Sheet()
    sheet.walls(SHELL)
    draw(sheet)
    floor = building._Floor("Ground", sheet.items, 1.0, None, 1, (0.0, 0.0), 3.0)
    return {s["text"]: s["off_mm"] for s in floor.found.sizes}


def balcony(sheet, out: float, words="", name="Balcony 3.00x1.20"):
    """In front of the house, its edge drawn as two lines in the pen of the walls."""
    whole = box(2.0, TOP, 5.0, TOP + 1.2)
    inner = box(2.0 + out, TOP, 5.0 - out, TOP + 1.2 - out)
    sheet.walls(whole.difference(inner))
    sheet.word(name, 3.0, TOP + 0.6)
    if words:
        sheet.word(words, 3.0, TOP + 0.3)
    return whole


def test_the_thin_edge_of_a_balcony_is_no_wall():
    plan = walls_of(lambda sheet: balcony(sheet, 0.08))
    assert plan.filled.symmetric_difference(SHELL).area < 0.01


def test_a_thick_edge_is_a_railing_only_if_the_plan_says_so():
    told = walls_of(lambda sheet: balcony(sheet, 0.16, "1.2M HIGH HANDRAIL"))
    assert told.filled.symmetric_difference(SHELL).area < 0.02
    silent = walls_of(lambda sheet: balcony(sheet, 0.16))
    assert silent.filled.difference(SHELL).area > 0.6


def test_the_size_of_the_room_beside_it_is_not_that_of_the_balcony():
    plan = walls_of(lambda sheet: balcony(sheet, 0.08, name="Store 3.00x1.20"))
    assert plan.filled.difference(SHELL).area > 0.3


def lift(sheet, words, gap=0.15):
    """A room in the corner whose two inner walls are drawn as lines in another pen."""
    room = box(T, T, T + 2.0, T + 1.8)
    ring(sheet, room)
    sheet.line((T, T + 1.8 + gap), (T + 2.0 + gap, T + 1.8 + gap), (T + 2.0 + gap, T))
    sheet.word(words, T + 0.6, T + 0.9)
    return room


def test_a_lift_has_walls_where_both_faces_are_drawn():
    plan = walls_of(lambda sheet: lift(sheet, "LIFT 2.00x1.80"))
    want = box(T, T, T + 2.15, T + 1.95).difference(box(T, T, T + 2.0, T + 1.8))
    assert plan.filled.difference(SHELL).symmetric_difference(want).area < 0.01


def test_a_living_room_may_be_open():
    plan = walls_of(lambda sheet: lift(sheet, "LIVING 2.00x1.80"))
    assert plan.filled.difference(SHELL).area < 0.01


def test_no_wall_is_guessed_behind_a_single_line():
    def draw(sheet):
        ring(sheet, box(T, T, T + 2.0, T + 1.8))
        sheet.word("TOILET 2.00x1.80", T + 0.4, T + 0.9)

    assert walls_of(draw).filled.difference(SHELL).area < 0.01


def test_the_door_of_a_cubicle_stays_open():
    def draw(sheet):
        lift(sheet, "WC 2.00x1.80", 0.05)
        ring(sheet, box(T + 2.0, T + 0.5, T + 2.05, T + 1.3), layer=DOOR)

    plan = walls_of(draw)
    made = plan.solid.difference(SHELL)
    assert made.intersection(box(T + 1.9, T + 0.55, T + 2.2, T + 1.25)).area < 1e-3
    assert made.area > 0.1
    assert [(o.kind, round(o.width, 1)) for o in plan.openings] == [("door", 0.8)]


def test_a_wall_does_not_reach_into_a_written_size():
    room = box(T, T, T + 2.0, T + 1.8)

    def draw(sheet):
        # Three lines: the wall is between the outer two of them, the first is a stray one.
        sheet.walls(box(T + 1.92, T, T + 2.0, T + 1.8).union(box(T + 2.0, T, T + 2.2, T + 1.8)))
        sheet.walls(box(T, T + 1.8, T + 2.2, T + 2.0))
        ring(sheet, room)
        sheet.word("STORE 2.00x1.80", T + 0.4, T + 0.9)

    plan = walls_of(draw)
    assert plan.filled.intersection(room.buffer(-0.002)).area < 1e-3
    assert shapely.covers(plan.filled.buffer(0.01), box(T + 2.0, T, T + 2.2, T + 1.8))


def test_a_size_beside_its_shaft_and_a_room_with_a_corner_cut_off():
    def draw(sheet):
        shaft = box(T, 4.0, T + 0.4, 5.5)
        sheet.walls(box(T, 3.85, T + 0.55, 5.65).difference(shaft))
        sheet.word("VS1", T + 0.1, 4.7)
        sheet.word("0.40x1.50", T + 0.65, 4.7)
        room = box(RIGHT - T - 3.0, T, RIGHT - T, T + 2.5)
        cut = box(RIGHT - T - 3.0, T + 0.9, RIGHT - T - 2.0, T + 2.5)
        sheet.walls(room.buffer(0.15, join_style="mitre").difference(room).union(cut).difference(
            SHELL))
        sheet.word("BED 3.00x2.50", RIGHT - T - 1.5, T + 1.0)

    got = sizes(draw)
    assert got["0.40x1.50"] is not None and got["BED 3.00x2.50"] is not None


def test_a_wrong_size_stays_wrong():
    got = sizes(lambda sheet: lift(sheet, "LIFT 2.00x1.90"))
    assert got["LIFT 2.00x1.90"] is None


def test_lines_in_a_railing_are_no_window():
    def draw(sheet):
        balcony(sheet, 0.16, "1.2M HIGH HANDRAIL")
        ring(sheet, box(2.0, TOP + 1.04, 5.0, TOP + 1.2), layer=WINDOW)
        sheet.line((2.0, TOP + 1.12), (5.0, TOP + 1.12), layer=WINDOW)

    plan = walls_of(draw)
    assert plan.openings == [] and plan.filled.symmetric_difference(SHELL).area < 0.02


def test_a_small_shaft_and_a_door_tag_do_not_give_a_balcony_their_name():
    def draw(sheet):
        balcony(sheet, 0.08, "1.2M HIGH HANDRAIL", name="Balcony")
        sheet.word("3.00x1.20", 3.9, TOP + 0.6)
        sheet.word("FD", 4.2, TOP + 0.45)
        sheet.word("VSHAFT2", 4.45, TOP + 0.8)
        sheet.word("0.20x0.20", 4.45, TOP + 0.95)

    assert walls_of(draw).filled.symmetric_difference(SHELL).area < 0.01


def test_a_labelled_railing_may_stand_outside_the_written_size():
    def draw(sheet, words="1.2M HIGH HANDRAIL"):
        whole = box(1.92, TOP, 5.08, TOP + 1.28)
        sheet.walls(whole.difference(box(2.0, TOP, 5.0, TOP + 1.2)))
        sheet.word("Balcony 3.00x1.20", 3.0, TOP + 0.6)
        sheet.word(words, 3.0, TOP + 0.9)

    assert walls_of(draw).filled.symmetric_difference(SHELL).area < 0.02
    silent = walls_of(lambda sheet: draw(sheet, "SLOPE"))
    assert silent.filled.difference(SHELL).area > 0.3


def test_a_thin_wall_with_a_door_is_no_railing():
    words = [("Balcony 3.00x1.20", Point(3.5, 1.0)), ("1.2M HIGH HANDRAIL", Point(3.5, 0.6))]
    room = box(2.0, 0.4, 5.0, 1.6)
    edge = box(2.0, 1.6, 5.0, 1.7)
    lines = [(a, b) for a, b in zip(room.exterior.coords, room.exterior.coords[1:])]
    assert balconies.edges(words, lines, edge)[0]
    assert not balconies.edges(words, lines, edge, [box(3.0, 1.6, 4.0, 1.7)])[0]


def recess(sheet, words, tag="", thick=0.15, layer="0"):
    """A room between two walls; its front is drawn as two lines from the one to the other."""
    room = box(3.0, T, 6.0, T + 2.0)
    sheet.walls(box(3.0 - 0.15, T, 3.0, T + 2.0 + thick))
    sheet.walls(box(6.0, T, 6.15, T + 2.0 + thick))
    for y in (T + 2.0, T + 2.0 + thick):
        sheet.line((3.0, y), (6.0, y), layer=layer)
    sheet.word(words, 4.0, T + 1.0)
    if tag:
        sheet.word(tag, 4.5, T + 2.0 + thick / 2)
    return room, box(3.0, T + 2.0, 6.0, T + 2.0 + thick)


def test_a_sliding_door_as_wide_as_the_room_is_a_door():
    plan = walls_of(lambda sheet: recess(sheet, "LIVING 3.00x2.00", "SD1"))
    front = box(3.0, T + 2.0, 6.0, T + 2.15)
    doors = [o for o in plan.openings if o.footprint.intersection(front).area > 0.9 * front.area]
    assert [d.kind for d in doors] == ["door"] and abs(doors[0].width - 3.0) < 0.05
    assert plan.filled.intersection(front).area > 0.98 * front.area
    assert plan.solid.intersection(front).area < 0.05 * front.area


def test_an_open_front_stays_open():
    for words, tag in (("LIVING 3.00x2.00", ""), ("STORE 3.00x2.00", "O1")):
        plan = walls_of(lambda sheet, w=words, t=tag: recess(sheet, w, t))
        front = box(3.1, T + 2.0, 5.9, T + 2.15)
        assert not [o for o in plan.openings if o.footprint.intersects(front.buffer(-0.02))] or (
            words.startswith("STORE")), words


def test_the_boards_between_cubicles_are_walls():
    def draw(sheet):
        for n in range(3):
            x = T + n * 1.215
            ring(sheet, box(x, T, x + 1.2, T + 1.5))
            sheet.word("WC 1.20x1.50", x + 0.4, T + 0.7)

    made = walls_of(draw).filled.difference(SHELL)
    board = box(T + 1.2, T + 0.05, T + 1.215, T + 1.45)
    assert made.intersection(board).area > 0.95 * board.area


def test_the_car_of_a_lift_is_no_wall():
    room = box(T, T, T + 1.8, T + 1.9)

    def draw(sheet):
        sheet.walls(box(T, T, T + 2.0, T + 2.1).difference(room))
        ring(sheet, room)
        car = room.buffer(-0.1, join_style="mitre")
        sheet.walls(room.difference(car))
        sheet.word("LIFT 1.80x1.90", T + 0.6, T + 0.9)

    plan = walls_of(draw)
    assert plan.filled.intersection(room.buffer(-0.002)).area < 1e-3
    assert plan.filled.intersection(box(T + 1.8, T, T + 2.0, T + 2.1)).area > 0.4


def test_a_wall_that_nothing_replaces_is_put_back():
    room = box(3.0, T, 6.0, T + 2.0)
    band = box(3.0, T + 1.9, 6.0, T + 2.0)

    def draw(sheet):  # a line runs behind it, but no wall can be made there: it is open
        for wall in (box(2.85, T, 3.0, T + 2.0), box(6.0, T, 6.15, T + 2.0), band):
            sheet.walls(wall)
        ring(sheet, room)
        sheet.line((3.0, T + 2.1), (6.0, T + 2.1))
        sheet.word("HALL 3.00x2.00", 4.0, T + 1.0)
        sheet.word("O2", 4.5, T + 2.05)

    assert walls_of(draw).filled.intersection(band).area > 0.95 * band.area


def test_a_narrow_shaft_of_a_written_size_is_boxed_in_and_that_is_told():
    def draw(sheet, words="VS SHAFT 0.30x0.55"):
        ring(sheet, box(T, 4.0, T + 0.3, 4.55))
        sheet.word(words, T + 0.05, 4.2)

    plan = walls_of(draw)
    assert plan.filled.intersection(box(T + 0.3, 4.0, T + 0.35, 4.55)).area > 0.02
    assert any("Check them" in w for w in plan.warnings)
    assert walls_of(lambda sheet: draw(sheet, "VS SHAFT")).filled.difference(SHELL).area < 0.01


def test_what_is_no_room_is_not_measured():
    def draw(sheet):
        sheet.word("MANHOLE 0.60x0.60", 3.0, 3.0)
        sheet.word("BED 3.00x2.50", 5.0, 3.0)

    assert list(sizes(draw)) == ["BED 3.00x2.50"]


def test_the_corner_beside_a_new_door_is_closed():
    room = box(3.0, T, 5.0, T + 2.0)

    def draw(sheet):  # sliding doors on two sides, the corner between them only as lines
        sheet.walls(box(2.85, T, 3.0, T + 2.15))
        for d in (0.0, 0.15):
            sheet.line((3.0, T + 2.0 + d), (5.0 + d, T + 2.0 + d))
            sheet.line((5.0 + d, T), (5.0 + d, T + 2.0 + d))
        sheet.word("LIVING 2.00x2.00", 3.6, T + 1.0)
        sheet.word("SD1", 3.9, T + 2.07)
        sheet.word("SD2", 5.05, T + 1.0)

    plan = walls_of(draw)
    corner = box(5.0, T + 2.0, 5.15, T + 2.15)
    assert len(plan.openings) == 2 and room.intersection(plan.filled).area < 0.01
    assert plan.solid.intersection(corner).area > 0.95 * corner.area
