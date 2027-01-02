"""Floors of small houses: dotted lines, sizes on other layers, odd stairs and thin walls."""

import math
from types import SimpleNamespace

import pytest
from shapely.geometry import box

from plan2cad import marking, pdf_reader
from plan2cad.classify import classify
from plan2cad.model import DIMS, WINDOW, Item
from tests.test_drawn_letters import _pdf
from tests.test_fittings import NEAR, TREAD, T
from tests.test_winding import WIDE, X, Y, found, rays, up_flight


def _dotted(points):
    """What AutoCAD plots for a dotted line: strokes without any length."""
    return "0.05 w\n" + "\n".join(f"{x:.3f} {y:.3f} m {x:.3f} {y:.3f} l S" for x, y in points)


def _read(points):
    return [i for i in pdf_reader.read_pdf(_pdf([_dotted(points)], (400, 400)))["items"]
            if i.kind != "text"]


def test_an_arc_plotted_as_dots_is_one_arc():
    turn = [math.radians(a / 4) for a in range(361)]
    (arc,) = _read([(200 + 50 * math.cos(a), 200 + 50 * math.sin(a)) for a in turn])
    assert arc.kind == "arc" and arc.r == pytest.approx(50, abs=0.05)
    assert (arc.a1 - arc.a0) % 360 == pytest.approx(90, abs=0.5)


def test_a_line_plotted_as_dots_is_one_line():
    (line,) = _read([(100 + n * 0.2, 150) for n in range(500)])
    assert line.kind == "poly" and len(line.pts) == 2
    assert math.dist(*line.pts) == pytest.approx(99.8, abs=0.05)


def test_dots_far_apart_are_no_line():
    assert not _read([(100 + 40 * (n % 4), 100 + 40 * (n // 4)) for n in range(16)])


def _one(draw):
    (stair,) = found(draw).stairs
    return stair


def test_the_far_face_of_a_wall_is_no_step():
    def draw(sheet):
        for n in range(12):
            sheet.line((X, NEAR + n * TREAD), (X + 1.1, NEAR + n * TREAD))
        top = NEAR + 11 * TREAD
        sheet.walls(box(X - 1, top, X + 2, top + 0.2))
        sheet.line((X, top + TREAD), (X + 1.1, top + TREAD))
        sheet.word("UP", X + 0.4, NEAR - 0.35)

    assert _one(draw).risers == 12


def test_a_row_of_steps_goes_on_past_one_odd_line():
    def draw(sheet):
        for n in range(14):
            short = 0.35 if n == 8 else 0  # cut by the break line
            sheet.line((X + short, NEAR + n * TREAD), (X + 1.1, NEAR + n * TREAD))
        sheet.word("UP", X + 0.4, NEAR - 0.35)

    assert _one(draw).risers == 14


def _pair(arrow):
    def draw(sheet):
        for n in range(8):
            sheet.line((T, NEAR + n * TREAD), (T + 2.0, NEAR + n * TREAD))
        sheet.line((T + 1.0, NEAR), (T + 1.0, NEAR + 7 * TREAD))
        if arrow:
            at, tip = T + 0.5, NEAR + 6.5 * TREAD
            sheet.line((at, NEAR + 0.1), (at, tip))
            sheet.line((at - 0.08, tip - 0.15), (at, tip), (at + 0.08, tip - 0.15))
        sheet.word("UP", T + 0.4, NEAR - 0.35)

    return _one(draw)


def test_one_line_and_one_arrow_part_two_flights():
    stair = _pair(True)
    assert stair.risers == 16 and len(stair.flights) == 2


def test_a_half_turn_with_two_corner_lines():
    """Winders drawn by nothing but the two lines into the corners of the turn."""
    post = 0.1

    def draw(sheet):
        up_flight(sheet, 7)
        rays(sheet, (45,))
        rays(sheet, (135,), hub=(X - post, Y))
        for n in range(7):
            sheet.line((X - post - WIDE, Y - n * 0.25), (X - post, Y - n * 0.25))
        sheet.word("UP", X + 0.3, Y - 6 * 0.25 - 0.35)

    stair = _one(draw)
    assert stair.risers == 16 and not stair.landings


def _strip(x0, y0, x1, y1):
    return SimpleNamespace(run=SimpleNamespace(strip=lambda a, b: box(x0, y0, x1, y1)),
                           start=0.0, end=max(x1 - x0, y1 - y0))


def test_a_thin_wall_in_line_with_a_thick_one_is_not_made_thick():
    """Beyond it a thick wall goes on: that is no gap in the thick wall, and the room is wider."""
    walls = box(0, 0, 4, 5).difference(box(0.23, 0.23, 3.77, 4.77))
    walls = walls.union(box(0.23, 2.0, 1.4, 2.12)).union(box(1.2, 2.0, 1.32, 4.77))
    gap = _strip(1.2, 2.12, 1.43, 4.77)
    rooms, _ = marking._rooms(SimpleNamespace(filled=walls, gaps=[gap], openings=[]))
    assert sum(r.area for r in rooms) == pytest.approx(box(0, 0, 4, 5).area - walls.area, abs=0.01)
    # With nothing in it, the same gap does part the room.
    empty = box(0, 0, 4, 5).difference(box(0.23, 0.23, 3.77, 4.77))
    full = _strip(1.2, 0.23, 1.43, 4.77)
    full.end = 2.4
    assert len(marking._rooms(SimpleNamespace(filled=empty, gaps=[full], openings=[]))[0]) == 2


def test_a_size_line_on_the_layer_of_the_windows_stays_a_size():
    def line(number, *points, layer="WINDOW"):
        return Item(number, "poly", list(points), src=layer)

    walls = [line(1, (0, 0), (6000, 0), layer="WALL"), line(2, (0, 230), (6000, 230), layer="WALL")]
    size = Item(5, "text", [(400, 950)], text="1000", h=150, w=400, src="DIM")
    items = [*walls, size, line(3, (0, 900), (1000, 900)), line(4, (2000, 115), (3200, 115))]
    classify(items, 1.0, {3})
    assert [i.layer for i in items[3:]] == [DIMS, WINDOW]
