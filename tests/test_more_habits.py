"""Habits met in the second round of real drawings (approval sheets, hospitals, schools)."""

import io
import math

import ezdxf
import pytest
import shapely
from shapely.geometry import Point, box

from plan2cad import cad_export, classify, convert, dxf_reader, fittings, safe, scale, storeys
from plan2cad.model import DOOR, OTHER, WALL, WINDOW, Item
from plan2cad.pdf_reader import _solid_strokes, _swing_and_leaf


def lines(*segments, pen="0.10|0.00|s", start=0, layer=OTHER):
    return [Item(id=start + n, kind="poly", pts=list(s), pen=pen, layer=layer)
            for n, s in enumerate(segments)]


def rect(n, x0, y0, x1, y1, pen="0.10|0.00|s", layer=OTHER):
    return Item(id=n, kind="poly", pts=[(x0, y0), (x1, y0), (x1, y1), (x0, y1)], closed=True,
                pen=pen, layer=layer)


def word(n, text, x, y, h=2.0):
    w = 0.6 * h * len(text)
    return Item(id=n, kind="text", text=text, pts=[(x - w / 2, y - h / 2)], h=h, w=w)


def test_a_union_that_fails_on_one_grid_works_on_another(monkeypatch):
    real = shapely.union_all

    def fussy(shapes, grid_size=None):
        if grid_size == 0.001:
            raise shapely.errors.GEOSException("unable to assign free hole to a shell")
        return real(shapes, grid_size=grid_size)

    monkeypatch.setattr(shapely, "union_all", fussy)
    assert safe.union_all([box(0, 0, 1, 1), box(1, 0, 2, 1)], 0.001).area == pytest.approx(2)


def sheet(*titles):
    return [word(n, t, x, y) for n, (t, x, y) in enumerate(titles)]


def areas(*boxes):
    return [{"box": list(b), "openings": 5} for b in boxes]


def test_titles_under_their_plans_name_those_and_not_the_plans_below():
    plans = areas((0, 200, 100, 280), (0, 60, 100, 170), (200, 200, 300, 280))
    # The first title is nearer to the plan below it than to its own.
    storeys.name_areas(sheet(("THIRD FLOOR PLAN", 50, 178), ("FIRST FLOOR PLAN", 50, 40),
                             ("SECOND FLOOR PLAN", 250, 180)), plans)
    assert [a["name"] for a in plans] == ["Third floor", "First floor", "Second floor"]


def test_a_plan_without_a_storey_does_not_upset_the_others():
    plans = areas((0, 200, 100, 280), (0, 60, 100, 170), (200, 200, 300, 280))
    storeys.name_areas(sheet(("THIRD FLOOR PLAN", 50, 178), ("FIRST FLOOR PLAN", 50, 40)), plans)
    assert [a["name"] for a in plans] == ["Third floor", "First floor", ""]


@pytest.mark.parametrize("text, level", [
    ("FOURTEENTH FLOOR PLAN", 14), ("TWENTY FIRST FLOOR PLAN", 21), ("TWENTIETH FLOOR PLAN", 20),
    ("THIRTY-SECOND FLOOR PLAN", 32)])
def test_storeys_of_a_tower(text, level):
    assert storeys.level_of(text) == level


def rooms(mm, sizes):
    """Rooms with their size in them, side by side with 200 mm walls; mm is one unit."""
    out, x = [], 0.0
    for w, h in sizes:
        out.append(rect(len(out), x, 0, x + w * 1000 / mm, h * 1000 / mm))
        out.append(word(len(out), f"{w:.2f}X{h:.2f}", x + w * 480 / mm, h * 520 / mm, 300 / mm))
        x += (w * 1000 + 200) / mm
    return out


def test_the_sizes_written_in_rooms_give_the_scale():
    sizes = [(3.0, 4.2), (3.6, 4.2), (2.4, 1.8), (5.1, 4.2), (4.07, 3.0), (3.5, 3.15)]
    value, agree, of, sure = scale.from_rooms(rooms(35.2778, sizes))
    assert value == pytest.approx(35.2778, rel=0.001) and (agree, of, sure) == (6, 6, True)
    found = scale.find_scale(rooms(35.2778, sizes), [], None)
    assert found["source"] == "rooms" and found["proven"]


def test_sizes_that_do_not_fit_their_rooms_give_no_scale():
    drawn = rooms(35.0, [(3.0, 4.2), (3.6, 4.2), (2.4, 1.8), (5.1, 4.2)])
    for item, text in zip(drawn[1::2], ("2.10X6.35", "1.95X3.10", "7.25X2.05", "3.33X1.27")):
        item.text = text
    assert scale.from_rooms(drawn) is None


def test_a_door_drawn_in_one_stroke_is_a_swing_and_a_leaf():
    swing = [(12 * math.cos(math.radians(a)), 12 * math.sin(math.radians(a)))
             for a in range(0, 91, 10)]
    arc, leaf = _swing_and_leaf([*swing, (0.0, 0.0)])
    assert arc["kind"] == "arc" and arc["r"] == pytest.approx(12, abs=0.05)
    assert leaf["pts"][-1] == pytest.approx((0, 0))
    assert _swing_and_leaf([*swing, (-20.0, 12.0)]) is None  # a rounded corner


def test_a_wall_blackened_with_strokes_becomes_one_solid_shape():
    strokes = lines(*(((0.0, 0.3 * n), (2.1, 0.3 * n)) for n in range(100)), pen="0.48|0.00|s")
    shape, = _solid_strokes(strokes)
    assert shape.filled and shape.closed
    assert shapely.Polygon(shape.pts).bounds == pytest.approx((0, 0, 2.1, 29.7))
    tiles = lines(*(((0.0, 1.0 * n), (2.1, 1.0 * n)) for n in range(100)), pen="0.48|0.00|s")
    assert _solid_strokes(tiles) == tiles  # white shows between them


def test_floorboards_cut_by_furniture_are_no_walls():
    boards = [((0.0, 0.15 * n), (6.0, 0.15 * n)) if n % 3 else ((0.0, 0.15 * n), (2.0, 0.15 * n))
              for n in range(30)]
    wall = [((0.0, 10.0), (6.0, 10.0)), ((0.0, 10.23), (6.0, 10.23))]
    found = classify._floorboards(lines(*boards, *wall), 1.0)
    assert found == set(range(30))


def test_a_lift_and_a_stair_in_pens_of_their_own_are_walled():
    corridor = rect(0, 0, 0, 10, 2, "a")
    lift, stair, shaft = (rect(1, 0, 2.2, 2.4, 4.6, "b"), rect(2, 2.6, 2.2, 5.6, 6.8, "c"),
                          rect(3, 5.8, 2.2, 7.0, 4.0, "d"))
    hall = rect(4, 0, -5.2, 10, -0.2, "w", WALL)
    car = rect(5, 20, 0, 22.5, 5, "c")
    names = [word(10, "CORRIDOR", 5, 1, .2), word(11, "LIFT1", 1, 3, .2),
             word(12, "STAIRCASE1", 4, 4, .2), word(13, "VSHAFT2", 6.4, 3, .2),
             word(14, "SERVICE", 21, 2, .2)]
    found = classify._core_faces([corridor, lift, stair, shaft, hall, car, *names], {4}, 1.0)
    assert {0, 1, 2, 3} >= found >= {1, 3} and 5 not in found


def test_a_section_with_its_own_title_is_no_plan():
    items = sheet(("FIRST FLOOR PLAN", 50, 190), ("SECTION X-X", 250, 190))
    items += [word(n, "BED", 50, 240, 1.0) for n in range(10, 16)]
    plan, section = areas((0, 200, 100, 280), (200, 200, 300, 280))
    assert classify._without_sections(items, [plan, section]) == [plan]


def test_two_wings_joined_by_an_open_passage_are_one_plan():
    west, east = areas((0, 0, 20, 10), (24, 0, 50, 12))
    edges = lines(((20.0, 0.0), (24.0, 0.0)), ((20.0, 4.0), (24.0, 4.0)),
                  ((20.0, 7.0), (24.0, 7.0)), layer=WALL)
    west["score"] = east["score"] = 1
    whole, = classify._bridged(edges, [west, east], 1.0)
    assert whole["box"] == [0, 0, 50, 12] and whole["openings"] == 10
    assert len(classify._bridged(edges[:2], [west, east], 1.0)) == 2


def test_the_wall_round_the_plot_is_no_part_of_the_building():
    house = box(10, 10, 20, 20).difference(box(10.2, 10.2, 19.8, 19.8))
    plot = box(0, 0, 30, 30).difference(box(0.2, 0.2, 29.8, 29.8)).difference(box(12, -1, 17, 1))
    solid = house.union(plot)
    gate = Item(id=1, kind="poly", pts=[(12.0, 0.1), (12.0, 1.0)], layer=DOOR)
    both = [{"box": [0, 0, 30, 30], "openings": 1}, {"box": [10, 10, 20, 20], "openings": 9}]
    words = [word(5, "GARDEN", 5, 5, 0.3)]
    assert classify._without_compound([gate, *words], both, solid, solid, 1.0) == both[1:]
    assert classify._without_compound([gate], both, solid, solid, 1.0) == both


def test_a_tagged_box_in_an_unbroken_wall_is_a_window():
    wall = [rect(0, 0, 0, 10, 8, "w", WALL), rect(1, 0.23, 0.23, 9.77, 7.77, "w", WALL)]
    panes = [rect(2, 2, 0, 4, 0.23, "g"), rect(3, 0, 3, 0.23, 5, "g"), rect(4, 6, 0, 8, 0.23, "g")]
    glass = lines(((2.0, 0.1), (4.0, 0.1)), ((2.0, 0.13), (4.0, 0.13)), start=5, layer=WALL)
    tags = [word(8, "W1", 3, 0.1, 0.2), word(9, "W1", 0.4, 4, 0.2)]
    items = [*wall, *panes, *glass, *tags]
    _, solid = classify._solid(items, 1.0)
    assert classify._tagged_doors(items, solid, 1.0)
    assert [i.id for i in items if i.layer == WINDOW] == [2, 3, 5, 6]  # 4 has no tag


def test_a_stair_on_the_next_plan_of_the_sheet_is_not_ours():
    def stair(y):
        return [((1.0, y + 0.25 * n), (2.0, y + 0.25 * n)) for n in range(9)]
    walls = box(0, 0, 8, 8).difference(box(0.2, 0.2, 7.8, 7.8))
    ups = [("UP", Point(1.5, 2.9)), ("UP", Point(1.5, -9.1))]
    found, _ = fittings._stairs([*stair(3), *stair(-9)], walls, ups, [])
    assert [round(s.area.bounds[1]) for s in found] == [3]


def test_steps_drawn_across_both_flights():
    treads = [((0.0, 0.255 * n), (3.81, 0.255 * n)) for n in range(12)]
    rail = [((1.83, -0.3), (1.83, 3.1)), ((1.98, -0.3), (1.98, 3.1))]
    found = fittings._flights([*treads, *rail], box(-1, -1, -0.8, 5), [])
    assert sorted((len(f.lines), round(f.width, 2)) for f in found) == [(12, 1.83), (12, 1.83)]
    assert not fittings._flights(treads, box(-1, -1, -0.8, 5), [])  # joists, perhaps


def test_walls_of_18_inches_count_when_the_building_has_many():
    def house(thick):
        t = thick
        return [((0.0, 0.0), (10.0, 0.0)), ((t, t), (10 - t, t)),
                ((0.0, 8.0), (10.0, 8.0)), ((t, 8 - t), (10 - t, 8 - t))]
    assert len(cad_export._pair_walls(house(0.45))) == 2
    shelf = [((3.0, 4.0), (4.0, 4.0)), ((3.0, 4.45), (4.0, 4.45))]
    assert len(cad_export._pair_walls(house(0.2) + shelf)) == 2
    assert not cad_export._pair_walls(house(0.6))


def test_odd_and_even_floors_stand_in_turn():
    plans = [("Stilt floor", 1), ("Floors 1, 3 and 5", 3), ("Floors 2 and 4", 2)]
    order = storeys.stacked([{"name": n, "times": t} for n, t in plans])
    assert [n for n, _ in order] == [0, 1, 2, 1, 2, 1]
    assert [name for _, name in order[:3]] == ["Stilt floor", "First floor", "Second floor"]
    # Names that do not say it keep the order of the list.
    assert [n for n, _ in storeys.stacked([{"name": "Low", "times": 1},
                                           {"name": "Typical", "times": 3}])] == [0, 1, 1, 1]


def test_floors_of_their_own_are_taken_out_of_a_typical_one():
    floors = [{"page": 2, "name": "Floors 2, 3, 4, 5, 7 and 8", "level": 2.0, "times": 6},
              {"page": 2, "name": "Floors 9 to 11", "level": 9.0, "times": 3},
              {"page": 3, "name": "Eleventh floor", "level": 11.0, "times": 1}]
    assert [f["times"] for f in storeys.complete(floors, [], 1)] == [6, 2, 1]


def test_titles_in_the_middle_of_a_line_of_text():
    text = ("DN DN FIRST FLOOR PLAN W1 W1 W1 W1 W2 W2 W1 W1 W1 W1 W1 W1 W1 W1 W1 W1 W1 W1 W1 W1\n"
            "Balcony TYPICAL - 2, 4, 6, 8& 10 FLOOR PLAN A A 2.00x0.30 1.70x0.60 1.70x0.60 D1 D2")
    assert sorted(storeys._titles(text)) == [1.0, 2.0]


@pytest.mark.parametrize("title, name", [
    ("AS PROPOSED GROUND FLOOR PLAN - 1:50", "Ground floor"), ("02 - FF GA", "First floor"),
    ("Balcony SECOND FLOOR PLAN (PART)", "Second floor (part)"),
    ("FIRST FLOOR (PART) PLAN A A", "First floor (part)"),
    ("BASEMENT FLOOR PLAN UP", "Basement floor"),
    ("GROUND FLOOR PLAN (BLOCK-1)", "Ground floor (block-1)")])
def test_names_of_floors(title, name):
    assert storeys.tidy_name(title) == name


def test_a_cut_that_leaves_a_line_behind_can_be_cut_again():
    mix = shapely.GeometryCollection([box(0, 0, 2, 2), shapely.LineString([(3, 0), (3, 1)])])
    assert safe.difference(mix, box(1, 0, 2, 2), 1e-6).area == pytest.approx(2)


def hatching(x0, y0, x1, y1, start, step=0.1, pen="0.01|0.58|s"):
    """Strokes at 45 degrees over a rectangle, in metres."""
    out = []
    for n in range(int((x1 - x0 + y1 - y0) / step)):
        c = y0 - x1 + (n + 0.5) * step
        a, b = max(x0, y0 - c), min(x1, y1 - c)
        if b - a > 0.02:
            out.append(((a, a + c), (b, b + c)))
    return lines(*out, pen=pen, start=start)


def test_slanted_hatching_of_a_thick_wall_is_not_the_wall():
    strokes = hatching(0, 0, 0.7, 1, 100)  # a chimney: nearly 1 m long each
    stair = lines(((2, 0), (4, 2)), pen="0.25|0.00|s")  # another line at 45 degrees
    short = hatching(5, 0, 5.2, 9, 500)
    found = classify._hatching([*strokes, *stair, *short], 1.0)
    assert not found & {stair[0].id}
    assert {i.id for i in short} <= found
    alone = hatching(0, 0, 1.6, 9, 100)  # over 2 m: these may be lines of the building
    assert not classify._hatching([*alone, *short[:20]], 1.0)


def test_a_wall_cut_at_the_neighbours_side_is_closed_where_its_hatching_ends():
    strokes = hatching(0, 0, 0.2, 9, 100)
    walls = lines(((0.2, 0), (0.2, 9)), ((-1, 0), (0.2, 0)), ((-1, 9), (0.2, 9)), layer=WALL)
    own, hatched = {i.id for i in strokes}, shapely.box(0, 0, 0.2, 5)
    made = classify._cut_walls([*walls, *strokes], own, hatched, 1.0)
    assert len(made) == 1 and made[0].layer == WALL
    assert shapely.Polygon(made[0].pts).bounds == pytest.approx((0, 0, 0.2, 9), abs=0.01)
    # With both faces drawn there is nothing to close.
    both = [*walls, *lines(((0, 0), (0, 9)), start=50, layer=WALL)]
    assert not classify._cut_walls([*both, *strokes], own, hatched, 1.0)
    # A ramp or duct may be hatched beside walls that are not.
    assert not classify._cut_walls([*walls, *strokes], own, shapely.box(5, 0, 6, 9), 1.0)


def test_a_curved_bay_is_a_window():
    walls = [rect(0, 0, 0, 3, 0.3, layer=WALL), rect(1, 5.4, 0, 8, 0.3, layer=WALL)]
    bow = [Item(id=10 + n, kind="arc", c=(4.2, 2.0), r=2.1 + n * 0.1,
                a0=235 + n, a1=305 - n) for n in range(3)]
    runs, solid = classify._solid(walls, 1.0)
    gaps = cad_export._find_gaps(runs, solid)
    assert gaps
    classify._bow_windows(bow, gaps, 1.0)
    assert all(i.layer == WINDOW for i in bow)


def test_the_first_step_of_a_stair_is_no_glass():
    steps = lines(*(((x, 0), (x, 1.1)) for x in (0, 0.28, 0.56, 0.84)))
    assert classify._is_tread(steps[:1], steps, 1.0)
    assert not classify._is_tread(steps[:1], steps[:1], 1.0)


def test_height_marks_prove_a_view_from_the_side():
    marks = [word(n, t, 20, 100 + v) for n, (t, v) in enumerate(
        [("+0,000", 0), ("+3,180", 3.18), ("+5,280", 5.28)])]
    views = classify._upright(marks, 1.0)
    assert len(views) == 1
    assert classify._is_upright((0, 100, 18, 106), views, 1.0)
    assert not classify._is_upright((0, 60, 18, 90), views, 1.0)
    # Levels written on a plan stand anywhere.
    levels = [word(n, t, 20 + n, 100 + 5 * n) for n, t in enumerate(["+0.15", "+0.45", "+3.10"])]
    assert not classify._upright(levels, 1.0)


def test_an_elevation_is_not_offered_as_the_plan():
    def house(x, y):
        return [rect(0, x, y, x + 9, y + 0.23, layer=WALL),
                rect(1, x, y + 5.8, x + 9, y + 6, layer=WALL),
                rect(2, x, y + 0.23, x + 0.23, y + 5.8, layer=WALL),
                rect(3, x + 8.77, y + 0.23, x + 9, y + 5.8, layer=WALL)]

    items = [*house(0, 0), *house(0, 20)]
    items += [word(0, "+0.000", 11, 20), word(0, "+3.000", 11, 23), word(0, "+5.500", 11, 25.5)]
    for n, item in enumerate(items):
        item.id = n
    runs, solid = classify._solid(items, 1.0)
    found = classify._areas(items, [items], solid, [], [], 1.0)
    assert [round(a["box"][1]) for a in found] == [0]


def test_a_drawing_with_damaged_solids_still_opens():
    doc = ezdxf.new("R2000")
    doc.modelspace().add_line((0, 0), (5, 0))
    doc.modelspace().add_3dsolid()
    text = io.StringIO()
    doc.write(text)
    broken = text.getvalue().replace("AcDbModelerGeometry\n",
                                     "AcDbModelerGeometry\n  1\n\u00d0\u00ff bad\n")
    space = dxf_reader.load(broken.encode("utf-8")).modelspace()
    assert [e.dxftype() for e in space] == ["LINE"]


def test_a_side_as_long_as_the_note_of_the_land_says_is_no_wall():
    def note(n, text, x, y):
        return Item(n, "text", [(x, y)], text=text, h=0.3, w=0.0)

    sides = lines(((0, 0), (0, 23.66)), ((0, 0), (15.31, 0)), ((3, 3), (3, 20)))
    texts = [note(90, "23.66 M AS PER SITE", -0.5, 12), note(91, "15.31 M AS PER PATTA", 7, -0.4),
             note(92, "18.00 M AS PER FMB", 2.8, 11)]
    assert classify._land_lines(sides, texts, 1.0) == {sides[0].id, sides[1].id}


def test_hatching_in_both_directions_counts_as_one_pen():
    def turned(items, start):  # by a quarter: the other diagonal, on the wall across
        return lines(*(((15 - y, x), (15 - v, u)) for (x, y), (u, v) in (i.pts for i in items)),
                     pen=items[0].pen, start=start)

    left, right = (hatching(x, 0, x + 0.25, 15, n, step=0.2) for x, n in ((0, 100), (14.75, 300)))
    one, both = [*left, *turned(left, 500)][:75], [*left, *right]
    both += [*turned(left, 500), *turned(right, 700)]
    other = lines(((2, 0), (4, 2)), ((2, 2), (4, 0)), pen="0.25|0.00|s")  # a roof above
    assert not classify._hatching([*one, *other], 1.0)
    assert {i.id for i in both} <= classify._hatching([*both, *other], 1.0)


def test_the_edge_of_the_land_is_no_wall():
    edge = lines(((0, 0), (23.66, 0)), ((0, 1), (9, 1)), pen="0.09|0.00|s")
    note = Item(90, "text", [(10, -0.5)], text="23.66 M AS PER SITE", h=0.3)
    assert classify._land_lines(edge, [note], 1.0) == {edge[0].id}


def test_a_gap_beside_a_wall_of_no_thickness_is_no_doorway():
    run = cad_export._WallRun((1.0, 0.0), 0.0, 0.0, 0.0, 4.0)
    assert not cad_export._doorways([cad_export._Gap(run, 4.0, 5.0)], box(0, -1, 9, 1))


def test_a_slanted_line_drawn_twice_is_no_wall():
    def on(x):  # 24 cm up over 36 m
        return x, 0.24 / 36 * x

    long, part = (on(0), on(36)), (on(7), on(10))
    assert not cad_export._pair_walls([long, part])
    face = tuple((x, y + 0.2) for x, y in long)
    runs = cad_export._pair_walls([long, part, face])
    assert max(r.end - r.start for r in runs) > 35
    assert all(r.footprint.area > 0.1 * (r.end - r.start) for r in runs)


def test_a_pool_hatched_on_the_layer_of_the_walls_is_no_wall():
    pool = hatching(0, 0, 12, 12, 1000, step=0.35)  # 0.25 m from line to line
    broken = []
    for n, i in enumerate(pool):  # water is drawn in strokes with gaps
        (x0, y0), (x1, y1) = i.pts
        for m in range(int((x1 - x0) / 0.8)):
            a = x0 + m * 0.8 + (n % 2) * 0.3
            broken += lines(((a, y0 + a - x0), (a + 0.45, y0 + a - x0 + 0.45)),
                            pen="0.04|0.00|s", start=3000 + len(broken), layer=WALL)
    walls = lines(((20, 0), (29, 9)), ((20.2, 0), (29.2, 9)), pen="0.04|0.00|s", start=9000,
                  layer=WALL)
    found = classify._field([*broken, *walls], 1.0)
    assert len(found) >= 0.9 * len(broken) and not found & {i.id for i in walls}
    assert not classify._field(walls, 1.0)


def test_the_title_of_a_whole_site_stands_inside_its_drawing():
    walls = lines(((0, 60), (100, 60)), ((0, 60), (0, 200)), ((100, 60), (100, 200)),
                  ((0, 200), (100, 200)), ((0, 0), (0, 60)))  # the land goes on below
    small = lines(((0, -60), (100, -60)), ((0, -10), (100, -10)), start=50)
    title = Item(90, "text", [(30, 40)], text="COMBINED BASEMENT FLOOR PLAN", h=2.4)
    _, under = classify._captions([*walls, *small, title], [walls, small], 1.0)
    assert list(under) == [0] and under[0][0][1]
    title.h = 0.4  # as large as on any plan: a note inside the drawing
    assert 0 not in classify._captions([*walls, *small, title], [walls, small], 1.0)[1]


def test_a_wall_of_three_lines_between_two_homes_has_both_halves():
    # Two half brick walls back to back; the line in the middle belongs to both.
    faces = [((x, 0), (x, 6)) for x in (0, 0.11, 0.228)]
    room = [((x, y), (4, y)) for x, y in ((0.228, 0), (0.228, -0.115), (0.228, 6), (0.228, 6.115))]
    runs = cad_export._pair_walls([*faces, *room], halves=True)
    solid = shapely.union_all([r.footprint for r in runs])
    assert solid.contains(box(0.01, 0.2, 0.22, 5.8))
    # The line of a dimension ends in the open.
    runs = cad_export._pair_walls([*faces[:2], ((0.228, 0), (0.228, 3)), *room], halves=True)
    assert not shapely.union_all([r.footprint for r in runs]).intersects(Point(0.17, 2))
    # A shelf at another distance from the wall is no half of it.
    runs = cad_export._pair_walls([*faces[:2], ((0.36, 0), (0.36, 6)), *room], halves=True)
    assert not shapely.union_all([r.footprint for r in runs]).intersects(Point(0.25, 3))


def test_thick_columns_and_lift_cores_drawn_solid_are_in_the_3d():
    blue = {"pen": "0.00|0.00,0.00,1.00|s", "fill": "0.00,0.00,1.00", "filled": True,
            "closed": True}
    shell = lines(((0, 0), (20, 0)), ((20, 0), (20, 12)), ((20, 12), (0, 12)), ((0, 12), (0, 0)),
                  ((0.2, 0.2), (19.8, 0.2)), ((19.8, 0.2), (19.8, 11.8)),
                  ((19.8, 11.8), (0.2, 11.8)), ((0.2, 11.8), (0.2, 0.2)), layer=WALL)
    columns = [Item(50 + n, "poly", [(x, y), (x + 0.75, y), (x + 0.75, y + 0.75), (x, y + 0.75)],
                    layer=WALL, **blue) for n, (x, y) in enumerate(
        (x, y) for x in (3, 6, 9, 12) for y in (3, 8))]
    core = Item(70, "poly", [(15, 3), (18, 3), (18, 3.5), (15.5, 3.5), (15.5, 6), (15, 6)],
                layer=OTHER, **blue)
    floor = Item(71, "poly", [(2, 5), (14, 5), (14, 7), (2, 7)], layer=OTHER, **blue)
    items = [*shell, *columns, core, floor]
    _, solid = classify._solid(items, 1.0)
    assert solid.contains(Point(3.4, 3.4))  # wider than any two faces of a wall
    assert classify._concrete(items, solid, 1.0) == [core]  # and not the coloured floor
    core.layer = WALL
    plan, (ox, oy), _ = convert.layout(items, 1000.0)
    assert plan.filled.contains(Point(3.4 - ox, 3.4 - oy))
    assert plan.filled.contains(Point(15.25 - ox, 5 - oy))


def test_a_solid_shape_as_large_as_the_columns_is_one_too():
    blue = {"pen": "0.00|0.00,0.00,1.00|s", "fill": "0.00,0.00,1.00", "filled": True,
            "closed": True}

    def solid(n, x, w, h, layer):
        corners = [(x, 1), (x + w, 1), (x + w, 1 + h), (x, 1 + h)]
        return Item(n, "poly", corners, layer=layer, **blue)

    known = [solid(n, 2 * n, 0.6, 0.6, WALL) for n in range(8)]
    missed = [solid(20 + n, 2 * n, 0.6, 0.6, OTHER) for n in range(9, 13)]
    signs = [solid(40 + n, 2 * n, 0.3, 0.9, OTHER) for n in range(14, 24)]
    found = classify._concrete([*known, *missed, *signs], box(0, 0, 60, 5), 1.0)
    assert found == missed
