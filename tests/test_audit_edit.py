"""Independent checks for editing by words, marks and alternatives."""

import json
import math
import random
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import HTTPException
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon, box

from plan2cad.edit import api, change, doubt, elements, marked, mean, options, say, things
from plan2cad.marks import mean as marks
from plan2cad.marks import place as align
from plan2cad.model import DIMS, TEXT, WINDOW, DrawingError, Item
from plan2cad.options import evolve, place, propose, search
from plan2cad.options.brief import Brief, Need
from plan2cad.options.plan import Changes, Flat
from plan2cad.site import comply
from plan2cad.site.rooms import Opening, Plan, Room
from tests.test_edit import make, two_rooms


@pytest.mark.parametrize("size, mm", [
    ("two and a half ft", 762),  # 30 inches
    ("half a metre", 500),
    ("half an inch", 13),
    ("thirty two cm", 320),
    ("twenty five cm", 250),
    ("3 and a half m", 3500),
    ("three and a half feet", 1067),  # 42 x 25.4 = 1066.8
    ("twenty one cm", 210),
    ("1/2 inch", 13),  # 12.7 mm
    ("3 1/2 feet", 1067),
    ("3'-6 1/2\"", 1080),  # 42.5 inches
    ("३.५ m", 3500),
    ("૩.૫ m", 3500),
])
def test_whole_measure(size, mm):
    orders, doubts = say.read(f"move the kitchen door left {size}", ["Kitchen"])
    assert orders[0].get("by") == mm and not doubts


@pytest.mark.parametrize("size", ["-3 m", "−3 m", "3-6", "3 ft 6 1/0 in", "3" * 400 + " mm",
                                  "three quarters of a metre", "three hundred and twenty cm"])
def test_unclear_length_stops_the_sentence(size):
    # Dropping a sign, or taking only the last digit, asks for another drawing.
    orders = say.parse(f"make the kitchen {size} wide", ["Kitchen"])
    assert [o["do"] for o in orders] == ["ask"]


def test_comma_in_bare_room_dimensions():
    # The default for bare small room dimensions is metres.
    assert say.parse("make the kitchen 3,5 wide", ["Kitchen"])[0]["wide"] == 3500
    assert say.parse("make the kitchen 3,5 x 4,2 m", ["Kitchen"]) == [
        {"do": "size", "room": "Kitchen", "wide": 3500, "deep": 4200}]


def kitchen(m, text):
    item = Item(1, "text", [(1000, 1000)], layer=TEXT, text="Kitchen", w=400, h=100)
    return mean.understand(text, m, change.rooms_of(m), {1: item})


def test_room_and_wall_filters_both_apply():
    # W5 separates the rooms. W1, W2 and W3 face the open air.
    got = kitchen(two_rooms(), "make all internal walls of the kitchen 150 thick")
    assert got.steps == [{"op": "thick", "id": "W5", "thick": 0.15}]


def test_empty_selection_is_not_a_change():
    got = kitchen(two_rooms(), "make all external doors 900 wide")
    assert got.refused and not got.steps


def test_locked_wall_does_not_silently_drop_out_of_all():
    m = two_rooms()
    m.elements["W5"] = replace(m.elements["W5"], locked=True)
    got = kitchen(m, "make all internal walls 150 thick")
    assert got.refused and "locked" in got.refused and not got.steps


def test_refused_cut_never_deletes_the_rest_of_the_wall():
    m = two_rooms()
    # This opening straddles the right edge of the kitchen at x=4.15.
    m = change.apply(m, [{"op": "slide", "id": "N7", "to": [4.1, 0.1]}]).model
    got = kitchen(m, "delete the bottom wall of the kitchen")
    assert got.refused and not got.steps


def test_no_partial_steps_while_asking_for_the_rest():
    got = kitchen(two_rooms(), "delete the kitchen door and move the kitchen window")
    assert got.ask and not got.steps


def test_chosen_wall_without_room_names():
    m = make([((0, 0), (5, 0), 0.2)])
    got = mean.understand("add a door to the wall", m, [], {}, chosen=["W1"])
    assert got.steps[0]["wall"] == "W1" and got.steps[0]["at"] == [2.5, 0.0]


def test_no_internal_door_for_external_request():
    got = kitchen(two_rooms(), "delete all external doors of the kitchen")
    assert got.refused and not got.steps


def test_overlap_of_another_wall_cannot_hide_a_new_collision():
    # W1 already overlaps W2 at its west end. The new overlap at the east end
    # is 2 x 0.2 = 0.4 m², all of it new.
    m = make([((0, 0), (10, 0), 0.2), ((0, 0), (3, 0), 0.2), ((7, 1), (9, 1), 0.2)])
    done = change.apply(m, [{"op": "move", "id": "W3", "by": -1}])
    assert not done.ok


def test_door_already_overhanging_does_not_excuse_losing_it():
    # An existing 10 mm overhang grows to 1 m.
    m = make([((0, 0), (4, 0), 0.2)], [("door", 0, 3.01, 4.01)])
    done = change.apply(m, [{"op": "end", "id": "W1", "end": "b", "to": [3, 0]}])
    assert not done.ok


def test_reversed_door_still_hinges_at_the_same_end_after_slide():
    # W2 runs west. Merging into the longer eastbound wall must not
    # reverse the hinge or the side to which the door opens.
    m = make([((0, 0), (5, 0), 0.2), ((9, 0), (5, 0), 0.2)], [("door", 1, 1, 2)])
    m.elements["D3"] = replace(m.elements["D3"], swing="a+")
    done = change.apply(m, [{"op": "merge", "ids": ["W1", "W2"]},
                            {"op": "slide", "id": "D3", "by": 0.2}])
    door = done.model.elements["D3"]
    assert getattr(door, door.swing[0]) == pytest.approx((8.2, 0))
    assert (door.b[0] > door.a[0]) == (door.swing[1] == "-")


def test_locked_way_cannot_be_silently_filled():
    m = make([((0, 0), (2, 0), 0.2), ((3, 0), (5, 0), 0.2)])
    m = change.apply(m, [{"op": "open", "a": [2, 0], "b": [3, 0], "thick": 0.2}]).model
    m = change.apply(m, [{"op": "lock", "id": m.of("way")[0].id}]).model
    with pytest.raises(DrawingError, match="locked"):
        change.apply(m, [{"op": "add_wall", "a": [2, 0], "b": [3, 0], "thick": 0.2}])


def test_clear_in_a_courtyard():
    # The same solid block surrounds the point on both sides of a 4 m hole.
    shape = box(0, 0, 6, 6).difference(box(1, 1, 5, 5))
    block = elements.Element("C1", "block", shape)
    m = elements.Model({"C1": block}, (0, 0), 1, count=1)
    assert change.clear(m, [2, 3], [1, 0]) == (1, block, 3, block)


def test_undo_restores_order_and_counter():
    m = two_rooms()
    after = change.apply(m, [{"op": "delete", "id": "N7"}]).model
    assert change.patch(after.to_dict(), change.difference(after, m)) == m.to_dict()


def test_damaged_counter_cannot_overwrite_a_wall():
    data = two_rooms().to_dict()
    data["count"] = 0
    with pytest.raises(DrawingError):
        elements.with_model([], data)


@pytest.mark.parametrize("step", [
    {"op": "end", "id": "W1", "end": "typo", "to": [2, 0]},
    {"op": "thick", "id": "W1", "thick": 0.3, "keep": "typo"},
    {"op": "lock", "id": "W1", "on": "false"},
    {"op": "move", "id": "W1", "by": True},
    {"op": "move", "id": "W1", "by": 10**400},
    {"op": "add_wall", "a": "12", "b": [3, 4], "thick": 0.1},
    {"op": "merge", "ids": ["W1", "W1"]},
])
def test_bad_step_cannot_change_a_different_thing(step):
    with pytest.raises(DrawingError):
        change.apply(two_rooms(), [step])


@pytest.mark.parametrize("ids", [[], "12", [True], [1.9], [[1]]])
def test_bad_line_ids_never_move_a_real_line(ids):
    line = Item(1, "poly", [(0, 0), (2, 0)])
    with pytest.raises(DrawingError):
        things.apply({1: line, 2: replace(line, id=2)},
                     [{"op": "carry", "by": [1, 1], "items": ids}], two_rooms())


def test_server_undo_restores_drawing_order():
    m = two_rooms()
    items = {i: Item(i, "text", [(i, 1)], layer=TEXT, text=str(i)) for i in (3, 1, 2)}
    plan = api.Plan(m, change.rooms_of(m), dict(items))
    token = api._keep(plan)
    done = api.apply(token, 0, json.dumps([{"op": "erase", "items": [1]}]), False)
    api.restore(token, 1, json.dumps(done["undo"]))
    assert list(plan.items.items()) == list(items.items())


@pytest.mark.parametrize("damage", ["counter", "way", "confidence", "host"])
def test_bad_restore_is_atomic(damage):
    m = two_rooms()
    plan = api.Plan(m, change.rooms_of(m), {})
    token = api._keep(plan)
    step = change.difference(m, m)
    if damage == "counter":
        step["count"] = 0
    elif damage == "way":
        step["set"] = [m.elements["W1"].to_dict() | {"id": "P1", "kind": "way", "b": [0, 0.1]}]
    elif damage == "confidence":
        step["set"] = [m.elements["W1"].to_dict() | {"sure": "NaN"}]
    else:
        step["gone"] = ["W5"]  # D6 would have no host
    with pytest.raises(HTTPException) as exc:
        api.restore(token, 0, json.dumps({"model": step, "items": {"set": [], "gone": []}}))
    assert exc.value.status_code == 422 and plan.version == 0 and plan.model is m


def test_join_may_not_collapse_a_line():
    line = Item(1, "poly", [(0, 0), (2000, 0)])
    with pytest.raises(DrawingError):
        things.apply({1: line}, [{"op": "join", "item": 1, "end": 0, "to": [2, 0]}], two_rooms())


def door_note(text):
    m = two_rooms()
    ring = list(box(3.8, 1.05, 4.6, 1.85).exterior.coords)
    group = {"text": text, "read": 1, "box": ring, "parts": [{"kind": "loop", "box": ring}]}
    return marks.every([group], m, change.rooms_of(m), {}, False)[0]


@pytest.mark.parametrize("size, width", [
    ("3'6", 1.067), ("3′6″", 1.067), ("3'6½\"", 1.080), ("3 ft 6 1/2 in", 1.080),
    ("3.5 ft", 1.067), ("3-6\"", 1.067), ("36 in", 0.914), ("૧,૨ m", 1.2),
    ("१०० cm", 1), ("1,200 mm", 1.2), (".95 m", 0.95),
])
def test_marked_width_keeps_the_entire_dimension(size, width):
    got = door_note(f"make {size} wide")
    assert got.ops == [{"op": "width", "id": "D6", "width": width}], got


@pytest.mark.parametrize("text", ["slide 200 up and make 1200 wide", "slide -200 up",
                                  "make -1200 mm wide", "change from 800 to 1100 wide",
                                  "slide 200 up and 100 down", "slide 200 up & make 1200 wide",
                                  "make 1000 high", "move up 100 or 200", "move up 100%",
                                  "at least 1000 wide", "move up 100 if possible",
                                  "delete door and move window 200",
                                  "slide 100 up and delete the door"])
def test_mark_does_not_act_on_only_the_first_number(text):
    got = door_note(text)
    if text.startswith("change from") and got.state == "ready":
        assert got.ops == [{"op": "width", "id": "D6", "width": 1.1}]
    else:
        assert got.state != "ready" or got.sure < marks.SURE and got.why, got


def test_marked_room_pair_keeps_leading_digits():
    m = two_rooms()
    item = Item(1, "text", [(1000, 1000)], layer=TEXT, text="Kitchen", w=400, h=100)
    look = marks._Look(m, change.rooms_of(m), {1: item}, False, 0)
    got = look.in_room(look.r.rooms[0], "3600 x 4000", marks.Fix())
    assert got.state == "ask" and got.choices
    assert all(c["ops"][0]["size"] == 3.6 for c in got.choices)


@pytest.mark.parametrize("corners", [[[1, 2, 3]], [[0, 0], [float("nan"), 4]]])
def test_invalid_control_points(corners):
    with pytest.raises(DrawingError):
        align.by_points(np.zeros((40, 40), np.uint8), [], corners, [(0, 0), (4, 4)])

def test_mark_with_no_area_is_rejected_before_interpretation():
    group = {"text": "delete", "parts": [{"kind": "loop", "box": [[0, 0], [1, 0], [2, 0]]}]}
    with pytest.raises(HTTPException):
        marked._groups(json.dumps([group]))


@pytest.mark.parametrize("offset", [0, 999_990])
def test_dimension_uses_intersections_on_its_own_line(offset):
    # The two centre lines cross y=offset at x=offset and x=offset+4.
    # A new horizontal dimension of 8 m must separate those crossings by 8.
    m = make([((offset + x - .08, offset - 2), (offset + x + .08, offset + 2), .2)
              for x in (0, 4)])
    item = Item(1, "text", [m.to_drawing((offset + 2, offset))], text="4000", layer=DIMS)
    got = marks._Look(m, [], {}, False, 0).dimension(item, "8000", marks.Fix())
    assert len(got.choices) == 2, got
    for choice in got.choices:
        walls = change.apply(m, choice["ops"]).model.of("wall")
        axis = LineString([(offset - 10, offset), (offset + 10, offset)])
        p, q = (LineString([w.a, w.b]).intersection(axis) for w in walls)
        assert p.distance(q) == pytest.approx(8, abs=1e-6)


def test_room_resize_keeps_requested_clear_distance_at_a_small_angle():
    m = make([((x - .038, -2), (x + .038, 2), .2) for x in (0, 4)])
    done = change.apply(m, [{"op": "room", "at": [2, 0], "way": [1, 0], "size": 20}])
    # Measure the empty part of the horizontal line directly.
    p, q = (w.shape.intersection(LineString([(-5, 0), (25, 0)])) for w in done.model.of("wall"))
    assert p.distance(q) == pytest.approx(20, abs=1e-6)


def test_relocated_window_does_not_cover_the_front_door():
    # A 1 m window crosses the end of the available run, so it must move.
    # The first metre of this very wall contains a door.
    b = Brief(box(0, 0, 4, 4), .1, [], LineString([(0, 0), (1, 0)]),
              sky=[LineString([(0, 0), (4, 0)])], windows=[LineString([(-.2, 0), (.8, 0)])])
    glass, _ = place._windows(search.Search(b), {"A": b.outline}, {"A": "bed"})
    assert glass and not LineString([glass[0].a, glass[0].b]).intersects(b.entrance)


def test_leaf_opens_into_its_local_arm_of_an_l():
    room = box(0, 0, 2, 10).union(box(0, 0, 7, 2))
    hinge, swept = place.leaf(place.Gate((4, 2), (5, 2), "A", "B"), room)
    assert hinge.equals(Point(4, 2)) and room.covers(swept)


def test_overlapping_rooms_are_not_a_sound_layout():
    brief = Brief(box(0, 0, 6, 4), .1, [Need("A", "living", 12), Need("B", "bed", 12)],
                  LineString([(0, 0), (1, 0)]))
    layout = search.Layout([(0, 0, 4, 4), (2, 0, 6, 4)], [0, 1], 0, 0)
    assert not search.sound(search.Search(brief), layout)


def read_back(want, drawn, gates=(), load=(), glass=(), solid=None):
    front = Opening("door", box(1, -.1, 2, .1), 1)
    room = Room("A", "living", drawn, [front])
    flat = Flat([room], want, front, kinds={"A": "living"})
    plan = Plan([room], Polygon(), solid if solid is not None else Polygon(), [front], [])
    sheet = SimpleNamespace(plan=plan, items=[], to_edit=tuple, from_edit=tuple)
    made = place.Made({"A": want}, flat.kinds, [], list(gates), list(glass))
    return propose._read_back(sheet, sheet, flat, flat, made, Changes([], 0, 0, list(load)),
                              comply.Wish(place="auda"), [])


def test_read_back_checks_location_not_just_equal_area():
    assert read_back(box(0, 0, 4, 4), box(10, 0, 14, 4)) is None


def test_read_back_preserves_a_hole():
    room = box(0, 0, 4, 4).difference(box(1, 1, 2, 2))
    got = read_back(room, room)
    assert got and got.figures.usable == 15
    assert Polygon(got.rooms[0]["ring"], got.rooms[0]["holes"]).area == 15


def test_read_back_requires_the_new_door():
    room = box(0, 0, 4, 4)
    assert read_back(room, room, [place.Gate((4, 1), (4, 2), "A", "B")]) is None


def test_wall_thickness_cannot_establish_capacity():
    room = box(0, 0, 4, 4)
    got = read_back(room, room, load=["W1"])
    assert "thick enough to carry" not in got.notes[0] and "engineer" in got.notes[0]


def test_random_wall_geometry_against_flat_buffer_and_point_distance():
    rng = random.Random(109)
    for offset in (0, 1e6):
        walls, points = [], []
        for k in range(60):
            theta = rng.uniform(-math.pi, math.pi)
            length, thick = 10 ** rng.uniform(-.4, 4.5), rng.uniform(.02, 2)
            a = (offset + rng.uniform(-10, 10), -offset + rng.uniform(-10, 10))
            b = (a[0] + length * math.cos(theta), a[1] + length * math.sin(theta))
            if k % 2:
                a, b = b, a
            shape = LineString([a, b]).buffer(thick / 2, cap_style="flat")
            wall = elements.Element(f"W{k}", "wall", elements.bar(a, b, thick), a, b, thick)
            assert wall.shape.hausdorff_distance(shape) < 1e-8
            assert wall.shape.area == pytest.approx(thick * length, rel=1e-7, abs=1e-8)
            walls.append(wall)
            points.append((a[0] + rng.uniform(-2, 2), a[1] + rng.uniform(-2, 2)))
        rows = change._Rows(walls)
        for i, p in enumerate(points):
            expected = [w.shape.distance(Point(p)) for w in walls]
            assert rows.far(p) == pytest.approx(expected, abs=1e-8)
            assert change._apart(walls[i], np.array(points)) == pytest.approx(
                [walls[i].shape.distance(Point(q)) for q in points], abs=1e-8)


def test_random_floor_area_and_integrals_against_intersections():
    rng = random.Random(611)
    for x in (0, 1e6):
        outline = box(x, 0, x + 40, 26).difference(box(x + 5, 3, x + 8, 8))
        shell = search.Shell(Brief(outline, .2, [], LineString([(x, 0), (x + 1, 0)])))
        gx, gy = np.linspace(x - 1, x + 42, 81), np.linspace(-2, 27, 71)
        table = evolve._integral(shell, gx, gy)
        for _ in range(150):
            i, k = sorted(rng.sample(range(len(gx)), 2))
            j, h = sorted(rng.sample(range(len(gy)), 2))
            rect = gx[i], gy[j], gx[k], gy[h]
            want = box(*rect).intersection(shell.whole).area
            assert shell.area(*rect) == pytest.approx(want, abs=1e-8)
            assert evolve._rect(table, i, j, k, h) == pytest.approx(want, abs=1e-8)


def test_random_turned_and_mirrored_picture_coordinates():
    rng = random.Random(204)
    for mirror in (-1, 1):
        for _ in range(30):
            a = rng.uniform(-math.pi, math.pi)
            scale = rng.uniform(.01, 100)
            dx, dy = rng.choice((0, 1e6)), rng.choice((0, -1e6))
            c, s = math.cos(a), math.sin(a)
            m = np.array([[scale*c, -mirror*scale*s, dx], [scale*s, mirror*scale*c, dy], [0, 0, 1]])
            placed = align._placed(np.zeros((24, 32)), np.linalg.inv(m), 1, True, 0)
            points = np.array([[rng.uniform(0, 1000), rng.uniform(0, 1000)] for _ in range(8)])
            world = align.to_drawing(points, placed)
            assert placed.size == pytest.approx(scale, abs=1e-8)
            assert np.linalg.norm(world[0] - world[1]) == pytest.approx(
                scale * math.dist(points[0], points[1]))
            assert align.to_picture(world, placed) == pytest.approx(points, abs=1e-6)


def test_random_word_directions_on_turned_and_mirrored_walls():
    rng = random.Random(18)
    for sign in (-1, 1):
        for _ in range(12):
            a = rng.uniform(-.72, .72)
            end = (sign * 6 * math.cos(a), 6 * math.sin(a))
            m = make([((0, 0), end, .15)], [("door", 0, 2, 3)])
            got = mean.understand("move this door left 200 mm", m, [], {}, chosen=["D2"])
            done = change.apply(m, got.steps)
            old, new = m.elements["D2"], done.model.elements["D2"]
            assert new.a[0] < old.a[0] and math.dist(old.a, new.a) == pytest.approx(.2)
            assert new.long == pytest.approx(old.long)

@pytest.mark.parametrize("digit", ["2", "૨", "२"])
def test_no_fallback_from_numbered_room_to_different_room(digit):
    text = f"delete bedroom {digit} door"
    assert say.parse(text, ["Bedroom 1"])[0]["do"] == "ask"
    assert say.parse(text, ["Bedroom ૧", "Bedroom ૨"])[0]["where"]["rooms"] == ["Bedroom ૨"]


def test_non_latin_and_empty_room_names():
    assert say.parse("delete रसोई door", ["रसोई"])[0]["where"] == {"rooms": ["रसोई"]}
    assert say.parse("delete kitchen door", [""])[0]["do"] in ("ask", "unknown")


def test_do_not_keep_just_the_exponent_or_decimal_tail():
    assert say.parse("move the kitchen door left 1e2 cm", ["Kitchen"])[0]["do"] == "ask"
    assert say.parse("make the kitchen 3,2x4,5 m", ["Kitchen"])[0]["wide"] == 3200


@pytest.mark.parametrize("text", ["make -3ft 6in wide", "make 1/2 inch wide", "make 2-3 m wide"])
def test_marked_length_cannot_be_truncated(text):
    assert door_note(text).state != "ready"


@pytest.mark.parametrize("asked", [
    {"keep": "Kitchen"}, {"fixed": "true"}, {"wheel": 1}, {"flat": -1}, {"flat": 1.9},
    {"front": "12"}, {"areas": {"Kitchen": True}}, {"goals": {"ligth": 3}},
])
def test_invalid_wishes_do_not_relax_constraints(asked):
    with pytest.raises(HTTPException):
        options._asked(json.dumps(asked))


def test_do_not_truncate_a_correction():
    ring = list(box(0, 0, 1, 1).exterior.coords)
    text = "delete" + " " * 300 + "nothing"
    with pytest.raises(HTTPException):
        marked._groups(json.dumps([{"text": text, "box": ring}]))


def test_a_window_symbol_cannot_confirm_a_door():
    m = make([((0, 0), (4, 0), .1)], [("door", 0, 1, 2)])
    doubt.weigh(m, [Item(1, "poly", [(1000, 0), (2000, 0)], layer=WINDOW)])
    assert m.elements["D2"].sure < 1 and m.elements["D2"].why


def test_a_crossing_line_is_not_drawn_along_a_wall():
    # Both ends are 25 mm away but on opposite sides, a slope of 1 in 10.
    ends = np.array([[[0, .025], [.5, -.025]]])
    tree = STRtree([LineString(ends[0])])
    assert doubt._share(np.array([0, 0]), np.array([.5, 0]), [], tree, ends) == (0, .5)


def test_bad_items_through_api_never_leak_a_type_error():
    plan = api.Plan(two_rooms(), [], {})
    token = api._keep(plan)
    steps = [{"op": "lock", "id": "W1"}, {"op": "carry", "items": 1, "by": [1, 1]}]
    try:
        answer = api.apply(token, 0, json.dumps(steps), False)
    except HTTPException as exc:
        assert exc.status_code == 422
    else:
        assert not answer["ok"]
    assert plan.version == 0



def test_restore_keeps_exact_geometry_and_confidence():
    m = make([((.123456789, 0), (3, 4), .123456789)])
    m.elements["W1"] = replace(m.elements["W1"], sure=.7499)
    plan = api.Plan(m, [], {})
    token = api._keep(plan)
    done = api.apply(token, 0, json.dumps([{"op": "lock", "id": "W1"}]), False)
    api.restore(token, 1, json.dumps(done["undo"]))
    # Toggling a lock cannot change any coordinates or cross a confidence threshold.
    assert plan.model.elements == m.elements


@pytest.mark.parametrize("field, value", [
    ("thick", -1), ("thick", 0), ("locked", "false"), ("b", [0, .1]),
    ("a", "12"), ("shape", [[[0, 0], [1, 0]]]), ("shape", [[[0, 0, 0], [1, 0], [0, 1]]]),
])
def test_damaged_wall_data_is_refused(field, value):
    data = two_rooms().to_dict()
    data["elements"][0][field] = value
    with pytest.raises(DrawingError):
        elements.with_model([], data)


def test_unknown_room_type_cannot_match_every_door():
    got = kitchen(two_rooms(), "delete all bedroom doors")
    assert not got.steps and (got.refused or got.ask), got


def test_nested_intervals_do_not_make_a_gap_in_one_wall():
    # The union of [0,6], [1,2], [6,9] is [0,9].
    m = make([((x, 0), (y, 0), .2) for x, y in [(0, 6), (1, 2), (6, 9)]])
    done = change.apply(m, [{"op": "merge", "ids": list(m.elements)}])
    wall, = done.model.of("wall")
    assert wall.shape.equals(box(0, -.1, 9, .1))


def test_open_way_must_not_be_walled_up_on_read_back():
    room = box(0, 0, 4, 4)
    gate = place.Gate((4, 1), (4, 2), "A", "B", open=True)
    assert read_back(room, room, [gate], solid=box(4, 0, 4.1, 4)) is None


@pytest.mark.parametrize("size, mm", [
    ("3 ft 6 in", 1067), ("3ft6in", 1067), ("3 feet six inches", 1067),
    ("3 ½ ft", 1067), ("3¼ ft", 991), ("3' 6 ½\"", 1080), ("3 feet and 6 inches", 1067),
    ("3,5 feet", 1067), ("two point five metres", 2500),
    ("2.5.1 m", None), ("1/0 m", None), ("- 1 m", None), ("1,250 m", None),
])
def test_dimension_is_read_whole_or_queried(size, mm):
    got = say.parse(f"move the kitchen door left {size}", ["Kitchen"])
    assert got[0]["do"] == "ask" or mm is not None and got[0].get("by") == mm, got


@pytest.mark.parametrize("size, width", [
    ("3ft6in", 1.067), ("3 feet and 6 inches", 1.067), ("3 ½ ft", 1.067),
    ("3¼ ft", .991), ("3' 6 ½\"", 1.080), ("3 feet six inches", 1.067),
    ("one and a half m", 1.5), ("3 ft 6.5", 1.08), ("2.5.1 m", None),
])
def test_marked_dimension_is_read_whole_or_queried(size, width):
    got = door_note(f"make {size} wide")
    assert got.state != "ready" or width and got.ops[0].get("width") == width, got


def test_no_window_can_be_lost_on_read_back():
    room = box(0, 0, 4, 4)
    assert read_back(room, room, glass=[place.Glass((1, 4), (2, 4), "A")]) is None


@pytest.mark.parametrize("size", ["-200 mm", "- 200 mm"])
def test_left_is_not_a_foot_unit(size):
    assert say.parse(f"move kitchen door left {size}", ["Kitchen"])[0]["do"] == "ask"
    assert door_note(f"slide left {size}").state != "ready"


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), -1, 2, True])
def test_mark_read_confidence_cannot_be_clamped_to_certainty(bad):
    ring = list(box(0, 0, 1, 1).exterior.coords)
    with pytest.raises(HTTPException):
        marked._groups(json.dumps([{"text": "delete", "box": ring, "read": bad}]))


def test_one_millimetre_is_a_real_change():
    got = kitchen(two_rooms(), "make all internal walls 101 mm thick")
    assert got.steps == [{"op": "thick", "id": "W5", "thick": .101}], got


def test_a_room_can_be_resized_by_one_millimetre():
    got = kitchen(two_rooms(), "make the kitchen 3951 mm wide")
    # Clear width is 4.15 - 0.2 = 3.95 m, so a wall must move.
    assert got.ask or got.steps, got


def test_room_area_does_not_depend_on_submillimetre_grid_origin():
    b = Brief(box(.000049, 0, 8.000051, 7), .1, [], LineString([(1, 0), (2, 0)]))
    shell = search.Shell(b)
    # Expanding each edge by 50 mm gives 8.100002 by 7.1 m.
    assert shell.area(-1, -1, 10, 10) == pytest.approx(8.100002 * 7.1, abs=1e-9)


def test_empty_shell_is_refused():
    with pytest.raises(DrawingError):
        search.Shell(Brief(Polygon(), .1, [], LineString([(1, 0), (2, 0)])))


@pytest.mark.parametrize("bad", [0, -1, math.nan, math.inf, "bad"])
def test_wall_thickness_must_be_positive_in_a_brief(bad):
    with pytest.raises(DrawingError):
        search.Shell(Brief(box(0, 0, 2, 2), bad, [], LineString([(1, 0), (2, 0)])))


@pytest.mark.parametrize("a,b", [(3, 1), (-1, 2), (2, 6)])
def test_open_gate_cuts_only_the_wall_it_meets(a, b):
    # The pieces must be exactly the line difference, whatever the order of endpoints.
    wall = LineString([(0, 0), (5, 0)])
    gate = place.Gate((a, 0), (b, 0), "A", "B", open=True)
    want = wall.difference(LineString([gate.a, gate.b]))
    got = place._without(0, 0, 0, 5, [gate])
    assert sum(math.dist(p, q) for p, q in got) == pytest.approx(want.length)
    assert all(want.covers(LineString(piece)) for piece in got)


def test_open_way_measured_between_clear_faces():
    room = box(0, 0, 4, 4)
    ends = box(3.9, .95, 4.1, 1.05).union(box(3.9, 1.95, 4.1, 2.05))
    gate = place.Gate((4, 1), (4, 2), "A", "B", open=True, inset=.05)
    # The 100 mm perpendicular walls at each end leave a 900 mm clear way.
    assert read_back(room, room, [gate], solid=ends)
    assert read_back(room, room, [gate], solid=ends.union(box(3.9, 1.4, 4.1, 1.6))) is None


def test_random_dimensions_have_true_offset_and_length():
    rng = random.Random(231)
    m = elements.Model({}, (1e6, -1e6), 1000)
    for _ in range(40):
        a, b = [tuple(rng.uniform(-100, 100) for _ in "xy") for _ in "ab"]
        off = rng.choice((-1, 1)) * rng.uniform(.01, 3)
        page = things.apply({}, [{"op": "size", "a": a, "b": b, "off": off}], m)
        line = next(iter(page.new.values()))
        got = LineString([m.to_plan(p) for p in line.pts])
        want = LineString([a, b]).offset_curve(off)
        assert got.hausdorff_distance(want) < 1e-8
        label, = [i.text for i in page.new.values() if i.kind == "text"]
        assert abs(int(label) - 1000 * math.dist(a, b)) <= .5001


def test_random_spans_match_subtracted_openings():
    rng = random.Random(2027)
    for offset in (0, 1e6):
        for axis in (0, 1):
            for _ in range(20):
                p = offset + 5

                def at(t, offset=offset, axis=axis, p=p):
                    return (offset + t, p) if axis == 0 else (p, offset + t)

                wall = LineString([at(0), at(20)])
                gates = []
                for _ in range(6):
                    a, b = rng.sample(range(-2, 23), 2)
                    gates.append(place.Gate(at(a), at(b), "A", "B", open=True))
                    wall = wall.difference(LineString([at(a), at(b)]))
                got = place._without(axis, p, offset, offset + 20, gates)
                assert sum(math.dist(a, b) for a, b in got) == pytest.approx(wall.length)
                assert all(wall.covers(LineString(piece)) for piece in got)


def test_a_missing_selection_cannot_leave_half_the_edit():
    m = two_rooms()
    token = api._keep(api.Plan(m, change.rooms_of(m), {}))
    result = api.said(token, 0, "delete these windows", "[]", '["N7", "N99"]', False)
    assert not result["steps"] and (result["ask"] or result["refused"]), result


def test_restore_cannot_delete_line_one_using_true():
    m = two_rooms()
    plan = api.Plan(m, change.rooms_of(m), {1: Item(1, "poly", [(0, 1), (1, 1)])})
    token = api._keep(plan)
    step = {"items": {"gone": [True], "set": []}, "model": change.difference(m, m)}
    with pytest.raises(HTTPException):
        api.restore(token, 0, json.dumps(step))
    assert 1 in plan.items and plan.version == 0


def test_cost_of_reused_wall_is_counted_only_once():
    # Two overlapping old walls cover [0,3] union [2,4]. They cannot cover [4,5].
    b = Brief(box(0, 0, 5, 5), .1, [], LineString([(0, 0), (1, 0)]))
    def cost(runs):
        b.walls = [LineString([(x, 5), (y, 5)]) for x, y in runs]
        return search.Search(b)._cost([(0, 0, 5, 5)], [0], ["living"])
    assert cost([(0, 3), (2, 4)]) == pytest.approx(cost([(0, 4)]))


@pytest.mark.parametrize("text", [123, "X" * 201, ["a"]])
def test_custom_dimension_requires_a_short_text(text):
    with pytest.raises(DrawingError):
        things.apply({}, [{"op": "size", "a": [0, 0], "b": [1, 0], "text": text}], two_rooms())


def test_one_millimetre_door_change():
    m = make([((0, 0), (4, 0), .15)], [("door", 0, 1, 2)])
    got = mean.understand("make this door 1001 mm wide", m, [], {}, chosen=["D2"])
    assert got.steps == [{"op": "width", "id": "D2", "width": 1.001}], got


@pytest.mark.parametrize("area", [0, -1, math.inf, math.nan, "twelve"])
def test_bad_requested_area_cannot_reach_scoring(area):
    b = Brief(box(0, 0, 5, 5), .1, [Need("A", "living", area)], LineString([(0, 0), (1, 0)]))
    with pytest.raises(DrawingError):
        search.Search(b).judge([(0, 0, 5, 5)], [0])


def test_random_wall_faces_and_openings_move_rigidly():
    from shapely.affinity import translate

    rng = random.Random(18)
    for x in (0, 999990):
        for _ in range(8):
            turn = rng.uniform(-math.pi, math.pi)
            dx, dy = 4 * math.cos(turn), 4 * math.sin(turn)
            m = make([((x, 0), (x + dx, dy), .15)], [("door", 0, .5, 1.5)])
            by = rng.choice((-1, 1)) * rng.uniform(.01, .6)
            got = change.apply(m, [{"op": "move", "id": "W1", "by": by}]).model
            for i, e in m.elements.items():
                expected = translate(e.shape, -dy * by / 4, dx * by / 4)
                assert expected.hausdorff_distance(got.elements[i].shape) < 1e-8
            for keep, side in (("low", "right"), ("high", "left")):
                wall = m.elements["W1"]
                before = LineString([wall.a, wall.b]).parallel_offset(.075, side)
                op = {"op": "thick", "id": "W1", "thick": .3, "keep": keep}
                after = change.apply(m, [op]).model.elements["W1"]
                assert before.difference(after.shape.boundary.buffer(1e-7)).is_empty


def test_door_walks_against_hand_distances():
    from plan2cad.options.measure import Place, _walks

    def door(x, y):
        return Opening("door", box(x - .5, y - .05, x + .5, y + .05), 1)

    # The first two doors are a 3-4-5 triangle apart. The third is 2 m farther.
    front, middle, end = door(1, 0), door(4, 4), door(4, 6)
    rooms = [Room("A", "living", box(0, 0, 5, 4), [front, middle]),
             Room("B", "bed", box(0, 4, 5, 6), [middle, end]),
             Room("C", "toilet", box(0, 6, 5, 8), [end])]
    plan = Plan(rooms, Polygon(), Polygon(), [front, middle, end], [])
    places = [Place(r.name, r.kind, r) for r in rooms]
    assert _walks(plan, places, front) == pytest.approx([0, 5, 7])
    assert _walks(plan, places[::-1], front) == pytest.approx([7, 5, 0])


def test_random_homogeneous_coordinates_by_scalar_projection():
    rng = random.Random(72)
    for _ in range(35):
        a, b = rng.uniform(-.0002, .0002), rng.uniform(-.0002, .0002)
        matrix = np.array([[1, .4, 6], [.1, -2, 80], [a, b, 1]])
        x, y = rng.uniform(-500, 500), rng.uniform(-500, 500)
        # Project from the origin to the plane z=1.
        z = a*x + b*y + 1
        want = ((x + .4*y + 6) / z, (.1*x - 2*y + 80) / z)
        assert align._bend(np.array([[x, y]]), matrix)[0] == pytest.approx(want)


def test_random_dimension_text_against_eighth_inches():
    from plan2cad.edit import lines

    rng = random.Random(92)
    for _ in range(80):
        eighths = rng.randrange(96, 96 * 100)
        feet, remainder = divmod(eighths, 96)
        inch, part = divmod(remainder, 8)
        suffix = ""
        if part:
            common = math.gcd(part, 8)
            suffix = f" {part // common}/{8 // common}"
        assert lines.like("2'-3 1/2\"", eighths * 3.175) == f"{feet}'-{inch}{suffix}\""
