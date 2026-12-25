"""Approval sheets: several drawings on a page, a pen per purpose, doors as tagged boxes."""

import pytest
from shapely import STRtree
from shapely.geometry import box

from plan2cad import cad_export
from plan2cad.convert import analyse, mark
from plan2cad.model import DOOR, WALL, WINDOW, Item, item_from_dict
from plan2cad.pdf_reader import _shapes
from plan2cad.tidy import tidy
from plan2cad.working import _around

K = 1000 / 35.27777777777778  # points per metre at 1:100
WIDTHS, DEPTH, OUT, IN = (3.0, 4.0, 3.5), 5.0, 0.2, 0.1


class Page:
    def __init__(self):
        self.items = []

    def line(self, points, pen="thin", closed=False, **more):
        points = [(x * K, y * K) for x, y in points]
        self.items.append(Item(len(self.items), "poly", points, closed, pen=pen, **more))

    def box(self, x0, y0, x1, y1, pen="thin", **more):
        self.line([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], pen, True, **more)

    def text(self, words, x, y, h=0.2):
        w = 0.6 * h * len(words)
        self.items.append(Item(len(self.items), "text", [((x - w / 2) * K, (y - h / 2) * K)],
                               text=words, h=h * K, w=w * K))

    def size(self, x0, x1, y):
        self.line([(x0, y), (x1, y)], "dims")
        self.text(f"{x1 - x0:.2f}", (x0 + x1) / 2, y + 0.15, 0.15)

    def plan(self, x, y, title):
        """Three rooms in a row, outlined in two pens, inside a building outline in a third."""
        far = x + 2 * OUT + sum(WIDTHS) + 2 * IN
        self.box(x, y, far, y + DEPTH + 2 * OUT, "building")
        at = x + OUT
        for n, wide in enumerate(WIDTHS):
            self.box(at, y + OUT, at + wide, y + OUT + DEPTH, "room" if n % 2 else "wet room")
            self.size(at, at + wide, y + 1.5)
            at += wide
            if n < len(WIDTHS) - 1:
                self.box(at, y + 3, at + IN, y + 3.9, "door")
                self.text("D1" if n else "MD", at, y + 3.4)
            at += IN
        self.size(x, far, y - 0.8)
        self.text(title, (x + far) / 2, y - 2, 0.4)

    def section(self, x, y, title):
        """Floors and walls of a tall building in one heavy pen: more "wall" than any plan."""
        for floor in range(5):
            for bay in range(4):
                self.box(x + 4.2 * bay, y + 3.2 * floor, x + 4.2 * bay + 4, y + 3.2 * floor + 3,
                         "heavy")
        self.box(x - 0.2, y - 0.2, x + 16.8, y + 16, "heavy")
        self.text(title, x + 8, y - 2, 0.4)


@pytest.fixture(scope="module")
def sheet():
    page = Page()
    page.plan(5, 5, "FIRST FLOOR PLAN")
    page.section(25, 5, "SECTION A-A")
    page.box(0, 0, 45, 30, "border")
    page.text("SCALE 1:100", 40, 1)
    page.text("1:50 cement mortar", 40, 2)
    return analyse(page.items, page=(45 * K, 30 * K))


def test_only_the_floor_plan_is_taken(sheet):
    assert sheet["scale"]["proven"]
    assert [a["size_m"] for a in sheet["areas"]] == [[11.1, 5.4]]


def test_walls_drawn_with_several_pens_close_the_rooms(sheet):
    items = [item_from_dict(i) for i in sheet["items"]]
    pens = {i.pen for i in items if i.layer == WALL}
    assert {"building", "room", "wet room"} <= pens
    marks = mark(items, sheet["scale"]["mm_per_unit"], sheet["areas"][0]["box"], "mm")
    assert len(marks["rooms"]) == 3
    assert marks["total_area"] == pytest.approx(sum(WIDTHS) * DEPTH, abs=0.05)


def test_tagged_boxes_in_a_wall_are_doors(sheet):
    items = [item_from_dict(i) for i in sheet["items"]]
    assert {i.pen for i in items if i.layer == DOOR} == {"door"}
    marks = mark(items, sheet["scale"]["mm_per_unit"], sheet["areas"][0]["box"], "mm")
    doors = [r for r in marks["schedule"] if r["kind"] == "door"]
    assert sum(r["count"] for r in doors) == 2
    assert all(r["width"] == pytest.approx(900, abs=1) for r in doors)


def test_a_scale_repeated_under_every_drawing_beats_a_single_one():
    page = Page()
    for n in range(4):
        page.text("SCALE 1:100", 5 * n, 0)
    page.text("mortar 1:5 by volume", 0, 9)
    page.box(0, 2, 8, 8)
    assert analyse(page.items)["scale"]["mm_per_unit"] == pytest.approx(35.2778, abs=0.001)


def test_the_floor_plan_title_decides_between_several_scales():
    page = Page()
    for n, words in enumerate(("FRONT ELEVATION - 1:100", "BLOCK PLAN 1:500",
                               "PROPOSED GROUND FLOOR PLAN - 1:50", "SITE PLAN 1:1250")):
        page.text(words, 8 * n, 0)
    page.box(0, 2, 8, 8)
    assert analyse(page.items)["scale"]["mm_per_unit"] == pytest.approx(17.6389, abs=0.001)


@pytest.mark.parametrize("size, scale", [((841, 594), 17.6389), ((420, 297), 35.2778),
                                         ((900, 500), None)])
@pytest.mark.parametrize("words", [("1:50 @ A1, 1:100 @ A3",), ("1:50", "at A1", "1:100", "at A3")])
def test_the_paper_size_decides_between_two_scales(size, scale, words):
    page, x = Page(), 0.0
    for word in words:
        wide = 4.0 * len(word)
        page.items.append(Item(len(page.items), "text", [(x, 0.0)], text=word, h=6, w=wide))
        x += wide + 6
    page.box(0, 2, 8, 8)
    points = tuple(v / 25.4 * 72 for v in size)
    found = analyse(page.items, page=points)["scale"]["mm_per_unit"]
    assert found == (pytest.approx(scale, abs=0.001) if scale else None)


def test_wall_lines_drawn_several_times_are_not_single_line_walls():
    page = Page()
    for _ in range(5):
        page.box(0, 0, 6, 5, src="WALLS")
        page.box(0.3, 0.3, 5.7, 4.7, src="WALLS")
    items = [item_from_dict(i) for i in analyse(page.items, chosen=1000 / K)["items"]]
    marks = mark(items, 1000 / K, None, "mm")
    assert marks["total_area"] == pytest.approx(5.4 * 4.4, abs=0.02)


def test_a_door_swing_in_four_pieces_becomes_one_arc():
    ends = [(90, 112), (112, 135), (135, 157), (157, 180)]
    arcs = [Item(n, "arc", c=(100.0, 50.0), r=40.0, a0=a, a1=b, pen="p")
            for n, (a, b) in enumerate(ends)]
    other = Item(4, "arc", c=(100.0, 50.0), r=40.0, a0=180, a1=200, pen="another pen")
    joined = tidy([*arcs, other])
    assert len(joined) == 2
    swing = next(i for i in joined if i.pen == "p")
    assert (swing.a1 - swing.a0) % 360 == pytest.approx(90, abs=0.1)
    assert swing.r == pytest.approx(40, abs=0.05) and swing.c == pytest.approx((100, 50), abs=0.05)


def test_an_empty_shape_in_a_pdf_is_passed_over():
    assert list(_shapes([], True, False)) == []


def test_appliances_in_a_niche_are_not_doors():
    """A washing machine and a boiler between a wall and a duct, with solid wall behind them."""
    page = Page()
    page.box(0, 0, 8, 6, "wall")
    page.line([(0.3, 0.3), (7.7, 0.3), (7.7, 5.7), (5.45, 5.7), (5.45, 4.7), (5.3, 4.7),
               (5.3, 5.44), (5.0, 5.44), (5.0, 5.7), (3.4, 5.7), (3.4, 4.7), (3.25, 4.7),
               (3.25, 5.7), (0.3, 5.7)], "wall", True)
    page.line([(3.4, 5.7), (5.45, 5.7)], "wall")  # the wall goes on behind the duct
    page.line([(3.45, 5.68), (4.0, 5.68)], "fine")
    page.line([(4.42, 5.69), (4.42, 5.42)], "fine")
    page.line([(4.98, 5.69), (4.98, 5.42)], "fine")
    page.line([(4.42, 5.68), (4.98, 5.68)], "fine")
    page.size(0, 8, -1)
    page.size(0.3, 7.7, 1.5)
    page.size(0.3, 3.25, 5.0)
    made = analyse(page.items)
    assert made["scale"]["mm_per_unit"] == pytest.approx(1000 / K, rel=0.01)
    assert not [i for i in made["items"] if i["layer"] in (DOOR, WINDOW)]


@pytest.mark.parametrize("behind, niche", [(0.075, False), (0.115, True), (0.3, True)])
def test_a_handrail_behind_a_door_is_no_wall(behind, niche):
    parts = [box(0, 0, 1, 0.23), box(2.2, 0, 4, 0.23), box(0, 0.23, 4, 0.23 + behind)]
    run = cad_export._WallRun((1, 0), 0, 0.23, 0, 1)
    gap = cad_export._Gap(run, 1, 2.2)
    assert cad_export._is_niche(gap, parts, STRtree(parts)) is niche


def test_a_sheet_stops_halfway_to_the_next_plan():
    page = Page()
    page.box(4.5, 0, 10, 6, "wall")
    page.items[-1].layer = WALL
    page.box(-0.001, 0, 0, 3, "wall")  # its own wall, a hair outside the rounded outline
    page.items[-1].layer = WALL
    left, low, right, top = (v / K for v in _around(
        [0, 0, 2 * K, 6 * K], page.items, 3.5 * K, K).bounds)
    assert (left, low, right, top) == pytest.approx((-3.5, -3.5, 3.25, 9.5))


def test_a_land_layout_is_not_taken_for_a_floor_plan():
    page = Page()
    page.plan(5, 5, "PLOTS 1 TO 3")
    page.text("SCALE 1:800", 5, 0)
    made = analyse(page.items, page=(45 * K, 30 * K), chosen=800 * 25.4 / 72)
    assert not made["areas"]
    assert not [i for i in made["items"] if i["layer"] in (WALL, DOOR)]
    assert ["1:800" in i["message"] for i in made["issues"] if i["kind"] == "no_walls"] == [True]
