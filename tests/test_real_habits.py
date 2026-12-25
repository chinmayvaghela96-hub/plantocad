"""Habits met on real drawings that tidy sample plans do not have."""

import io
import math

import ezdxf
import pytest

from plan2cad.convert import build_model, mark, read
from plan2cad.model import item_from_dict
from tests import styles
from tests.plans import house, to_pdf

W, H = 8000, 5000


def drawing(draw, insunits=4, layers=("WALLS", "DOORS", "WINDOWS", "OPENINGS", "DIM")):
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = insunits
    for name in layers:
        doc.layers.add(name)
    space = doc.modelspace()

    def line(layer, *points, closed=False):
        points = [*points, points[0]] if closed else points
        for a, b in zip(points, points[1:]):
            space.add_line(a, b, dxfattribs={"layer": layer})

    draw(line, space)
    stream = io.StringIO()
    doc.write(stream)
    result = read(stream.getvalue().encode(), "plan.dxf")
    return result, [item_from_dict(i) for i in result["items"]]


def shell(line, gaps=()):
    """Outer walls 230 thick with a 1200 window in the bottom wall and a partition at x=4000."""
    line("WALLS", (0, 0), (0, H), (W, H), (W, 0))
    line("WALLS", (0, 0), (1000, 0), (1000, 230), (230, 230), (230, H - 230), (4000, H - 230))
    line("WALLS", (2200, 230), (2200, 0), (W, 0))
    line("WALLS", (4115, H - 230), (W - 230, H - 230), (W - 230, 230))
    line("WINDOWS", (1000, 0), (2200, 0), (2200, 230), (1000, 230), closed=True)
    line("WINDOWS", (1000, 115), (2200, 115))


def door(line, space, x=4000, y=2000):
    line("WALLS", (x, 230), (x, y), (x + 115, y), (x + 115, 230))
    line("WALLS", (x, H - 230), (x, y + 900), (x + 115, y + 900), (x + 115, H - 230))
    line("DOORS", (x + 115, y), (x + 1015, y))
    space.add_arc((x + 115, y), 900, 0, 90, dxfattribs={"layer": "DOORS"})


def rooms(items, scale=1.0):
    return sorted(r["area"] for r in mark(items, scale)["rooms"])


AREAS = [3.77 * 4.54, 3.655 * 4.54]


def test_crooked_and_unfinished_walls():
    """The inner bottom face leans a little and stops 100 mm short of the partition."""
    def draw(line, space):
        shell(line)
        line("WALLS", (2200, 230), (3900, 236))
        line("WALLS", (4115, 230), (W - 230, 230))
        door(line, space)

    _, items = drawing(draw)
    assert rooms(items) == pytest.approx(sorted(AREAS), abs=0.03)
    model = build_model(items, 1.0, 3.0)
    assert (model.width_m, model.length_m) == (pytest.approx(8), pytest.approx(5))
    assert (model.door_count, model.window_count) == (1, 1)


def plain(line, space):
    shell(line)
    line("WALLS", (2200, 230), (4000, 230))
    line("WALLS", (4115, 230), (W - 230, 230))


def test_sliding_wardrobe_is_a_door_and_bath_is_not_a_window():
    def draw(line, space):
        plain(line, space)
        x, y = 4000, 1500
        line("WALLS", (x, 230), (x, y), (x + 115, y), (x + 115, 230))
        line("WALLS", (x, H - 230), (x, y + 1800), (x + 115, y + 1800), (x + 115, H - 230))
        for dx, dy in ((20, 0), (60, 840)):
            space.add_lwpolyline(
                [(x + dx, y + dy), (x + dx + 35, y + dy), (x + dx + 35, y + dy + 960),
                 (x + dx, y + dy + 960)], close=True, dxfattribs={"layer": "OPENINGS"})
        for inset in (0, 60):  # a bath against the outside wall
            space.add_lwpolyline(
                [(W - 230 - inset, 600 + inset), (W - 230 - inset, 2200 - inset),
                 (W - 950 + inset, 2200 - inset), (W - 950 + inset, 600 + inset)],
                close=True, dxfattribs={"layer": "OPENINGS"})

    result, items = drawing(draw)
    model = build_model(items, 1.0, 3.0)
    assert (model.door_count, model.window_count) == (1, 1)
    widths = {r["kind"]: r["width"] for r in mark(items, 1.0)["schedule"]}
    assert widths == {"door": pytest.approx(1800, abs=1), "window": pytest.approx(1200, abs=1)}


def test_centimetre_drawing_marked_as_millimetres():
    def draw(line, space):
        def small(layer, *points, closed=False):
            line(layer, *[(x / 10, y / 10) for x, y in points], closed=closed)

        shell(small)
        small("WALLS", (2200, 230), (4000, 230))
        small("WALLS", (4115, 230), (W - 230, 230))
        x, y = 4000, 2000
        small("WALLS", (x, 230), (x, y), (x + 115, y), (x + 115, 230))
        small("WALLS", (x, H - 230), (x, y + 900), (x + 115, y + 900), (x + 115, H - 230))
        small("DOORS", (x + 115, y), (x + 1015, y))
        space.add_arc((411.5, 200), 90, 0, 90, dxfattribs={"layer": "DOORS"})
        for a, b, text in (((0, -60), (800, -60), "800"), ((0, -30), (400, -30), "400"),
                           ((400, -30), (800, -30), "400")):
            space.add_line(a, b, dxfattribs={"layer": "DIM"})
            space.add_text(text, height=12, dxfattribs={"layer": "DIM"}).set_placement(
                ((a[0] + b[0]) / 2 - 15, a[1] + 4))

    result, items = drawing(draw)
    assert result["scale"]["mm_per_unit"] == pytest.approx(10)
    assert rooms(items, 10.0) == pytest.approx(sorted(AREAS), abs=0.02)


def test_wall_layer_that_is_switched_off_is_shown():
    def draw(line, space):
        plain(line, space)
        door(line, space)
        space.doc.layers.get("WALLS").off()

    result, items = drawing(draw)
    assert build_model(items, 1.0, 3.0).door_count == 1
    assert any("switched off" in w for w in result["warnings"])


@pytest.mark.parametrize("seed", [2000, 2003])
@pytest.mark.parametrize("style", [styles.dashed_swings, styles.hatched_walls])
def test_sheet_styles(style, seed):
    truth = style(house(seed))
    pdf, _, _ = to_pdf(truth, one_pen=True)
    result = read(pdf, "plan.pdf")
    model = build_model(
        [item_from_dict(i) for i in result["items"]], result["scale"]["mm_per_unit"], 3.0)
    assert (model.door_count, model.window_count) == (truth.doors, truth.windows)
    assert (model.width_m, model.length_m) == pytest.approx(
        [v / 1000 for v in truth.size], abs=0.001)


def ticked(tags=True, ticks=True, grid=False):
    """An approval drawing: walls drawn through, openings as two ticks across them and a tag."""
    def draw(line, space):
        line("0", (0, 0), (W, 0), (W, H), (0, H), closed=True)
        line("0", (230, 230), (4000, 230), (4000, H - 230), (230, H - 230), closed=True)
        line("0", (4115, 230), (W - 230, 230), (W - 230, H - 230), (4115, H - 230), closed=True)
        if ticks:
            for x in (1000, 2200, 5000, 5600):
                line("0", (x, 0), (x, 230))
            for y in (2000, 2900):
                line("0", (4000, y), (4115, y))
        if grid:  # a section line right through the first window
            for y in range(-900, H + 900, 500):
                line("0", (1700, y), (1700, y + 380))
        words = [("BED ROOM", 1500, 2500), ("LIVING", 5500, 2500)]
        if tags:
            words += [("W1", 1530, 80), ("V", 5270, 80), ("D1", 4000, 2400)]
        for text, x, y in words:
            space.add_text(text, height=120, dxfattribs={"insert": (x, y), "layer": "0"})
    return drawing(draw)


@pytest.mark.parametrize("grid", [False, True])
def test_openings_drawn_as_ticks_across_a_whole_wall(grid):
    result, items = ticked(grid=grid)
    model = build_model(items, 1.0, 3.0)
    assert (model.door_count, model.window_count) == (1, 2)
    boxes = {i.layer: [] for i in items}
    for i in items:
        if i.layer in ("A-DOOR", "A-GLAZ"):
            xs, ys = zip(*i.pts)
            boxes[i.layer].append((min(xs), min(ys), max(xs), max(ys)))
    assert boxes["A-DOOR"] == [pytest.approx((4000, 2000, 4115, 2900), abs=0.5)]
    assert sorted(boxes["A-GLAZ"]) == [pytest.approx(b, abs=0.5) for b in (
        (1000, 0, 2200, 230), (5000, 0, 5600, 230))]
    # The wall is cut there and nowhere else.
    for i in items:
        if i.layer == "A-WALL":
            for (ax, ay), (bx, by) in i.segments():
                if ay == by and ay in (0, 230):
                    low, high = sorted((ax, bx))
                    assert not any(low < e - 1 and high > s + 1
                                   for s, e in ((1000, 2200), (5000, 5600)))
    assert sum(math.dist(a, b) for i in items if i.layer == "A-WALL" for a, b in i.segments()
               if a[1] == b[1] == 0) == pytest.approx(W - 1800, abs=1)
    assert rooms(items) == pytest.approx(sorted(AREAS), abs=0.03)
    assert len(result["areas"]) == 1


def test_a_tag_or_a_tick_alone_opens_no_wall():
    for how in ({"ticks": False}, {"ticks": False, "grid": True}, {"tags": False}):
        _, items = ticked(**how)
        assert not [i for i in items if i.layer in ("A-DOOR", "A-GLAZ")], how


def test_boundary_and_section_lines_drawn_in_strokes_are_no_walls():
    def draw(named, space):
        def line(_, *points, closed=False):
            named("0", *points, closed=closed)

        plain(line, space)
        door(line, space)
        for x in range(-3000, 11000, 1100):  # single strokes, a little off the straight
            line("DIM", (x, -2500), (x + 750, -2496))
        for n, y in enumerate(range(-2000, 7500, 1500)):  # thin boxes; the third is missing
            if n != 2:
                space.add_lwpolyline(
                    [(9500, y), (9550, y), (9550, y + 1000), (9500, y + 1000)], close=True)
    result, items = drawing(draw, layers=())
    assert not [i for i in items if i.layer == "A-WALL"
                and any(x > W + 1 or y < -1 for x, y in i.outline_points())]
    assert rooms(items) == pytest.approx(sorted(AREAS), abs=0.05)
    assert result["areas"][0]["size_m"] == pytest.approx([W / 1000, H / 1000], abs=0.02)


def test_wall_pieces_between_windows_are_not_a_dashed_line():
    from plan2cad.classify import _dashed_rows
    from plan2cad.model import Item

    faces, n = [], 0
    for x in range(0, 24000, 3000):
        for y in (0, 230):
            faces.append(Item(n := n + 1, "poly", [(x, y), (x + 1800, y)]))
        for at in (x, x + 1800):  # the wall ends at the windows
            faces.append(Item(n := n + 1, "poly", [(at, 0), (at, 230)]))
    assert not _dashed_rows(faces, 0.001)
    alone = [i for i in faces if i.pts[0][1] == i.pts[1][1] == 0]
    assert _dashed_rows(alone, 0.001) == {i.id for i in alone}


def test_parking_floor_keeps_its_columns_and_leaves_the_site_plan():
    def draw(line, space):
        def plan(dx):
            for points in (((0, 0), (12000, 0), (12000, 9000), (0, 9000)),
                           ((230, 230), (5000, 230), (5000, 8770), (230, 8770)),
                           ((5230, 230), (11770, 230), (11770, 8770), (5230, 8770))):
                line("0", *((x + dx, y) for x, y in points), closed=True)
            for x in (1500, 2700, 7000, 8200):
                line("0", (x + dx, 0), (x + dx, 230))
            for x in (2100, 7600):
                word("W1", x + dx, 80)

        def word(text, x, y, h=150):
            space.add_text(text, height=h, dxfattribs={"insert": (x, y), "layer": "0"})

        plan(0)
        word("TYPICAL FLOOR PLAN", 4000, -1200, 300)
        # The parking floor: a stair room in the middle, columns far from it.
        o = 20000
        line("0", (o + 4000, 3000), (o + 8000, 3000), (o + 8000, 6000), (o + 4000, 6000),
             closed=True)
        line("0", (o + 4230, 3230), (o + 7770, 3230), (o + 7770, 5770), (o + 4230, 5770),
             closed=True)
        for x in (5000, 6000):
            line("0", (o + x, 3000), (o + x, 3230))
        word("D1", o + 5400, 3080)
        for x in (0, 3900, 7800, 11700):
            for y in (0, 8400):
                line("0", (o + x, y), (o + x + 300, y), (o + x + 300, y + 600), (o + x, y + 600),
                     closed=True)
        for y in (300, 8700):  # what ties the columns into one drawing
            line("0", (o - 200, y), (o + 12200, y))
        line("0", (o + 6000, 100), (o + 6000, 8900))
        word("STILT FLOOR PLAN", o + 4500, -1200, 300)
    result, _ = drawing(draw, layers=())
    sizes = {a["name"]: a["size_m"] for a in result["areas"]}
    assert set(sizes) == {"Typical floor", "Stilt floor"}, sizes
    for size in sizes.values():
        assert size == pytest.approx([12, 9], abs=0.05)
