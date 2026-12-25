"""Habits of published house plans: neighbours, plot walls, odd paper sizes, several storeys."""

import math
from types import SimpleNamespace

import pytest
import shapely
from shapely.geometry import Polygon, box

from plan2cad import building, classify, storeys
from plan2cad import cad_export as cad
from plan2cad.marking import is_room
from plan2cad.model import DOOR, OTHER, WALL, WINDOW, Item
from plan2cad.scale import _resized, parse_length, scale_bar
from tests.test_fittings import Sheet, T

A1, A3 = (2384, 1684), (1191, 842)


def words(*texts):
    return [Item(n, "text", [(x, y)], text=t, h=10, w=5 * len(t))
            for n, (t, x, y) in enumerate(texts)]


# --- sizes and scale ---------------------------------------------------------


@pytest.mark.parametrize("text, mm", [
    ("5.05 [16'-7\"]", 5050), ("16'-7\" [5.05]", 5050), ("5.05 [12'-0\"]", None),
])
def test_a_size_in_two_systems_must_say_the_same_twice(text, mm):
    found = parse_length(text)
    assert found is None if mm is None else found == pytest.approx(mm, abs=20)


def test_a_scale_bar_gives_the_scale():
    # 0 to 5 metres, 40 units apart: one unit is 25 mm.
    bar = words(*[(str(n), 100 + 40 * n - 2.5, 50) for n in range(6)])
    assert scale_bar(bar) == pytest.approx(25, rel=0.01)


def test_uneven_numbers_are_no_scale_bar():
    assert scale_bar(words(*[(str(n), 100 + 40 * n * n, 50) for n in range(6)])) is None


def test_a_sheet_printed_on_larger_paper():
    note = words(("Scale 1:100 @ A3", 10, 10))
    assert _resized(note, A1) == pytest.approx(0.5, abs=0.01)
    assert _resized(note, A3) == 1
    assert _resized(words(("1:100", 10, 10)), A1) == 1


# --- storeys -----------------------------------------------------------------


@pytest.mark.parametrize("text, levels", [
    ("TYPICAL - 1, 2 & 3 FLOOR PLAN", [1, 2, 3]),
    ("1st to 4th floor plan", [1, 2, 3, 4]),
    ("SECOND AND THIRD FLOOR PLAN", [2, 3]),
    ("GROUND FLOOR PLAN", []),
    ("34/1, 4th Floor, M G Road", []),
])
def test_one_plan_for_several_storeys(text, levels):
    assert storeys.levels_of(text) == levels


@pytest.mark.parametrize("text, name, level", [
    ("PROPOSED STILT FLOOR PLAN", "Stilt floor", -0.5),
    ("TYPICAL 1st to 3rd FLOOR PLAN", "Floors 1 to 3", 1),
    ("LGF PLAN", None, -0.7),
])
def test_names_and_levels(text, name, level):
    assert storeys.level_of(text) == level
    assert name is None or storeys.tidy_name(text) == name


def test_a_typical_floor_stops_below_a_floor_with_its_own_plan():
    floors = [{"page": 1, "name": "Floors 1 to 4", "level": 1.0, "times": 4},
              {"page": 2, "name": "Fourth floor", "level": 4.0, "times": 1}]
    whole = storeys.complete(floors, [], 3)
    assert [(f["name"], f["times"]) for f in whole] == [("Floors 1 to 4", 3), ("Fourth floor", 1)]


def test_titles_between_rows_of_plans_belong_to_the_plans_on_one_side():
    names = ["SECOND FLOOR PLAN", "THIRD FLOOR PLAN", "FOURTH FLOOR PLAN", "FIFTH FLOOR PLAN"]
    areas, notes = [], []
    for n, name in enumerate(names):
        x, y = 500 * (n % 2), 600 * (1 - n // 2)
        areas.append({"box": [x, y, x + 400, y + 440]})
        notes.append((name, x + 150, y - 100))  # nearer to the plan below it
    storeys.name_areas(words(*notes), areas)
    assert [a["level"] for a in areas] == [2, 3, 4, 5]


# --- walls -------------------------------------------------------------------


def test_an_arrowhead_is_no_wall():
    assert classify._arrowhead(Polygon([(0, 0), (0.6, 0.08), (0.6, -0.08)]))
    assert not classify._arrowhead(box(0, 0, 0.6, 0.15))
    assert not classify._arrowhead(Polygon([(0, 0), (3, 0.2), (3, -0.2)]))


def test_rooms_are_found_behind_open_doors():
    walls = box(0, 0, 8, 5).difference(box(T, T, 8 - T, 5 - T)).difference(box(3, -1, 3.9, 1))
    assert not cad.rooms_within(walls, 0.5)
    room, = cad.rooms_within(walls, 1.0)
    assert room.symmetric_difference(box(T, T, 8 - T, 5 - T)).area < 0.3


def test_room_names():
    assert is_room("LIVING ROOM") and is_room("Bedroom 2")
    assert not is_room("101") and not is_room("BALCONY") and not is_room("SCALE 1:100")


def terrace(names=("LIVING", "BEDROOM")):
    """A house between two neighbours: only the inner face of its side walls is drawn."""
    sheet = Sheet()
    sheet.walls(box(0, 0, 5, T))
    sheet.walls(box(0, 6, 5, 6 + T))
    sheet.walls(box(0, 12, 5, 12 + T))
    for x in (0, 5):
        sheet.line((x, 0), (x, 12 + T), layer=OTHER)
    for name, y in zip(names, (3, 9)):
        sheet.word(name, 1.5, y)
    return sheet


def run(length):
    return SimpleNamespace(start=0, end=length, thickness=T)


def party(sheet):
    solid = shapely.union_all([box(0, y, 5, y + T) for y in (0, 6, 12)])
    runs = [run(5) for _ in range(3)]
    return classify._party_walls(sheet.items, runs, solid, 0.001)


def built(items):
    return shapely.union_all([Polygon([(x / 1000, y / 1000) for x, y in i.pts]) for i in items])


def test_a_shared_wall_gets_its_thickness_on_the_neighbours_side():
    found = built(party(terrace()))
    assert found.intersection(box(0, T, 5, 6)).area < 0.05  # nothing inside the rooms
    assert found.intersection(box(-T, 1, 0, 5)).area == pytest.approx(4 * T, rel=0.1)
    assert found.intersection(box(5, 7, 5 + T, 11)).area == pytest.approx(4 * T, rel=0.1)


def test_furniture_against_a_wall_gets_no_shared_wall():
    sheet = terrace()
    whole = box(-T, 0, 5 + T, 12 + T).difference(shapely.union_all([box(0, T, 5, 6),
                                                                    box(0, 6 + T, 5, 12)]))
    sheet.items = [i for i in sheet.items if i.kind == "text"]
    gap = box(2, 5.9, 5, 6 + T + 0.1)  # both rooms are open to each other
    sheet.walls(whole.difference(gap))
    sheet.line((2, T), (2, 2), (4, 2), (4, T), layer=OTHER)
    sheet.line((2, 6), (5, 6), layer=OTHER)
    made = classify._party_walls(sheet.items, [run(5)] * 3, whole.difference(gap), 0.001)
    assert not made or built(made).intersection(box(1, 1, 4.5, 3)).area < 0.01


def test_a_garden_gets_no_shared_walls():
    assert not party(terrace(("GARDEN", "TERRACE")))
    half = built(party(terrace(("GARDEN", "BEDROOM"))) or [])
    assert half.intersection(box(-T, 1, 0, 5)).area < 0.1


def test_a_frame_round_the_sheet_is_no_shared_wall():
    sheet = Sheet()
    sheet.walls(box(4, 4, 9, 10).difference(box(4 + T, 4 + T, 9 - T, 7 - T)))
    sheet.line((0, 0), (30, 0), (30, 20), (0, 20), (0, 0), layer=OTHER)
    sheet.word("LIVING", 5, 5)
    sheet.word("KITCHEN", 6, 15)
    solid = box(4, 4, 9, 10).difference(box(4 + T, 4 + T, 9 - T, 7 - T))
    made = classify._party_walls(sheet.items, [run(5)], solid, 0.001)
    assert not made or max(built(made).bounds) < 12


def test_two_storeys_drawn_close_together_come_apart():
    house = [box(0, 0, 8, 6).difference(box(T, T, 8 - T, 6 - T))]
    solid = shapely.union_all([shapely.affinity.translate(house[0], 0, y) for y in (0, 7, 30)])
    both = {"box": [0, 0, 8000, 13000], "openings": 8, "score": 1.0}
    one = {"box": [0, 30000, 8000, 36000], "openings": 4, "score": 0.5}
    parts = classify._apart(both, [both, one], solid, 0.001)
    assert [[round(v) for v in p["box"]] for p in parts] == [[0, 0, 8000, 6000],
                                                             [0, 7000, 8000, 13000]]
    assert classify._apart(one, [both, one], solid, 0.001) == [one]


def test_a_long_house_stays_whole():
    solid = box(0, 0, 8, 13).difference(box(T, T, 8 - T, 13 - T))
    long, one = {"box": [0, 0, 8000, 13000], "openings": 8, "score": 1.0}, {
        "box": [0, 30000, 8000, 36000], "openings": 4, "score": 0.5}
    assert classify._apart(long, [long, one], solid, 0.001) == [long]


# --- doors and windows --------------------------------------------------------


def layout(sheet):
    return building._Floor("x", sheet.items, 1.0, None, 1, (0, 0), 3.0)


def openings(sheet):
    return sorted((s.material, round(s.polygon.centroid.x, 1)) for s in layout(sheet).solids
                  if s.material in ("door", "glass"))


def front(*gaps):
    """One room; ``gaps`` are left open in its front wall."""
    sheet = Sheet()
    whole = box(0, 0, 9, 5).difference(box(T, T, 9 - T, 5 - T))
    for a, b in gaps:
        whole = whole.difference(box(a, -1, b, 1))
    sheet.walls(whole)
    return sheet


def test_a_door_with_a_window_beside_it_in_one_gap():
    sheet = front((3, 4.6))
    for y in (0, T / 2, T):
        sheet.line((3, y), (3.6, y), layer=WINDOW)
    swing = [(3.65 + 0.9 * math.cos(a / 10), T + 0.9 * math.sin(a / 10)) for a in range(16)]
    sheet.line((3.65, T), (3.65, T + 0.9), *reversed(swing), layer=DOOR)
    assert openings(sheet) == [("door", 4.1), ("glass", 3.3)]


def test_the_lintel_over_a_door_is_no_window():
    sheet = front((3, 4))
    for y in (0, T):
        sheet.line((3, y), (4, y), layer=WINDOW)
    swing = [(3 + math.cos(a / 10), T + math.sin(a / 10)) for a in range(16)]
    sheet.line((3, T), (3, T + 1), *reversed(swing), layer=DOOR)
    assert openings(sheet) == [("door", 3.5)]


def test_garden_lines_in_the_pen_of_the_windows():
    sheet = front((3, 4.6))
    for y in (0, 0.1, T):
        sheet.line((3, y), (4.6, y), layer=WINDOW)
    # The edge of a flower bed starts at the window.
    sheet.line((3.8, 0), (3.8, -2), (12, -2), (12, 6), layer=WINDOW)
    assert openings(sheet) == [("glass", 3.8)]


def test_the_balcony_of_the_next_plan_stays_there():
    sheet = two_rooms()
    # One balcony at the wall, one that belongs to a plan two metres further on the sheet.
    for x in (9, 11.5):
        sheet.line((x, 1), (x + 1.2, 1), (x + 1.2, 4), (x, 4), (x, 1))
        sheet.word("BALCONY", x + 0.3, 2.5)
    made = building.build([sheet.floor("Ground")])
    assert [p["name"] for p in made["floors"][0]["places"]] == ["Balcony"]
    assert max(x for p in made["view"]["parts"] for x in p["points"][0::3]) < 11


# --- the self-check ----------------------------------------------------------


def two_rooms():
    sheet = Sheet((4, 9))
    whole = box(0, 0, 9, 5).difference(shapely.union_all([box(T, T, 4, 5 - T),
                                                          box(4 + T, T, 9 - T, 5 - T)]))
    sheet.walls(whole)
    sheet.word("LIVING", 1, 2.5)
    sheet.word("BEDROOM", 5.5, 2.5)
    return sheet


def test_a_plan_built_as_drawn_scores_full():
    check = building.build([two_rooms().floor("Ground")])["floors"][0]["check"]
    assert check["score"] >= 98 and not check["doubts"]


def test_walls_that_were_missed_cost_points_and_are_pointed_out():
    sheet = two_rooms()
    pen = next(i.pen for i in sheet.items if i.layer == WALL)
    for x in (12, 12 + T):  # a double line in the pen of the walls, not taken for a wall
        sheet.line((x - 5, 5.5), (x - 5, 9), layer=OTHER)
        sheet.items[-1].pen = pen
    sheet.walls(box(0, 9, 9, 9 + T))
    check = building.build([sheet.floor("Ground")])["floors"][0]["check"]
    doubt = next(d for d in check["doubts"] if "double line" in d["text"])
    missed = next(c for c in check["checks"] if c["name"] == "missed")
    assert check["score"] < 100 and missed["of"] - missed["ok"] == pytest.approx(3.5, abs=0.1)
    # The place is told on the drawing as well, so that the page can go there.
    assert math.dist(doubt["drawn"], ((7 + T / 2 + 4) * 1000, (7.25 + 9) * 1000)) < 400
