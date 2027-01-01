"""Changes to a plan, against answers worked out by hand."""

import json
import math
import random

import pytest
import shapely
from shapely.geometry import box

from plan2cad.edit import change, elements
from plan2cad.edit.elements import Element, Model, bar
from plan2cad.model import DrawingError


def make(walls, openings=()):
    """A plan from middle lines: walls [(a, b, thick)], openings [(kind, wall, from, to)]."""
    m = Model({}, (0.0, 0.0), 1000.0)
    ids = []
    for a, b, thick in walls:
        i = m.fresh("wall")
        m.elements[i] = Element(i, "wall", bar(a, b, thick), a, b, thick)
        ids.append(i)
    for kind, wall, t0, t1 in openings:
        w = m.elements[ids[wall]]
        a, b = (tuple(w.a[k] + w.way[k] * t for k in (0, 1)) for t in (t0, t1))
        i = m.fresh(kind)
        m.elements[i] = Element(i, kind, bar(a, b, w.thick), a, b, w.thick, w.id)
    return m


def two_rooms():
    """8.4 x 4.4 m outside, walls 200: 8.0 x 4.0 inside. A 100 wall in the middle leaves two rooms
    of 3.95 x 4.0 = 15.8 m2."""
    return make([((0, 0.1), (8.4, 0.1), 0.2), ((0, 4.3), (8.4, 4.3), 0.2),
                 ((0.1, 0), (0.1, 4.4), 0.2), ((8.3, 0), (8.3, 4.4), 0.2),
                 ((4.2, 0), (4.2, 4.4), 0.1)],
                [("door", 4, 1.0, 1.9), ("window", 0, 1.0, 2.2), ("window", 3, 1.0, 2.5)])


def areas(rooms):
    return sorted(round(r.area, 4) for r in rooms)


def side(m, wall, x, y):
    """The sign of `by` that moves a wall towards (x, y)."""
    e = m.elements[wall]
    n = (-e.way[1], e.way[0])
    return math.copysign(1, n[0] * (x - e.a[0]) + n[1] * (y - e.a[1]))


def test_two_rooms_as_drawn():
    assert areas(change.rooms_of(two_rooms())) == [15.8, 15.8]


def test_moving_a_wall_changes_both_rooms_and_takes_its_door():
    m = two_rooms()
    got = change.apply(m, [{"op": "move", "id": "W5", "by": 0.5 * side(m, "W5", 8, 2)}])
    assert got.ok and not got.problems
    assert areas(got.rooms) == [13.8, 17.8]  # 3.45 x 4 and 4.45 x 4
    assert got.model.elements["D6"].a[0] == pytest.approx(4.7)
    assert areas(change.rooms_of(m)) == [15.8, 15.8]  # the first plan is as it was


def test_an_outer_wall_pulls_the_walls_that_end_on_it():
    m = two_rooms()
    got = change.apply(m, [{"op": "move", "id": "W2", "by": side(m, "W2", 4, 9)}])
    assert got.ok, got.problems
    assert areas(got.rooms) == [19.75, 19.75]  # 3.95 x 5
    x0, y0, x1, y1 = got.model.filled().bounds
    assert (x0, y0, x1, y1) == pytest.approx((0, 0, 8.4, 5.4))
    # and nothing sticks out at the corners: outline less rooms is walls alone
    assert got.model.filled().area == pytest.approx(8.4 * 5.4 - 39.5, abs=1e-4)


def test_there_and_back_is_the_same_plan():
    m = two_rooms()
    for wall in ("W1", "W2", "W3", "W4", "W5"):
        there = change.apply(m, [{"op": "move", "id": wall, "by": 0.35}]).model
        back = change.apply(there, [{"op": "move", "id": wall, "by": -0.35}]).model
        assert back.filled().symmetric_difference(m.filled()).area < 1e-6
        for i, e in m.elements.items():
            assert back.elements[i].a == pytest.approx(e.a, abs=1e-9)


@pytest.mark.parametrize("keep, rooms", [("middle", [15.6, 15.6]), ("low", [15.4, 15.8]),
                                         ("high", [15.4, 15.8])])
def test_thickness(keep, rooms):
    got = change.apply(two_rooms(), [{"op": "thick", "id": "W5", "thick": 0.2, "keep": keep}])
    assert got.ok and areas(got.rooms) == rooms
    assert got.model.elements["D6"].thick == pytest.approx(0.2)


def test_thicker_outer_wall_keeps_the_corners_whole():
    m = two_rooms()
    got = change.apply(m, [{"op": "thick", "id": "W2", "thick": 0.4}])
    x0, y0, x1, y1 = got.model.filled().bounds
    assert (y0, y1) == pytest.approx((0, 4.5))
    assert got.model.filled().area == pytest.approx(8.4 * 4.5 - 2 * 3.95 * 3.9, abs=1e-4)


def test_doors_slide_widen_and_go():
    m = two_rooms()
    got = change.apply(m, [{"op": "slide", "id": "D6", "by": 0.5},
                           {"op": "width", "id": "D6", "width": 1.0, "keep": "low"}])
    d = got.model.elements["D6"]
    assert got.ok and (d.a[1], d.b[1]) == pytest.approx((1.5, 2.5))
    layout = got.model.layout()
    assert layout.solid.area == pytest.approx(layout.filled.area - 0.1 - 0.2 * 1.2 - 0.2 * 1.5,
                                              abs=1e-5)
    gone = change.apply(m, [{"op": "delete", "id": "D6"}])
    assert gone.gone == ["D6"] and areas(gone.rooms) == [15.8, 15.8]
    assert gone.model.layout().solid.area == pytest.approx(m.layout().solid.area + 0.09, abs=1e-5)


def test_what_cannot_be_is_refused():
    m = two_rooms()
    for bad in ({"op": "slide", "id": "D6", "by": 5}, {"op": "move", "id": "D6", "by": 1},
                {"op": "move", "id": "W5", "by": float("nan")}, {"op": "move", "id": "W99"},
                {"op": "fly"}, {"op": "width", "id": "D6", "width": 9}, "x",
                {"op": "delete", "id": ["W1"]}):
        with pytest.raises(change.Refused):
            change.apply(m, [bad])
    # a wall pushed right over the outer one, and a door on a door
    far = 4.0 * side(m, "W5", 8, 2)
    assert not change.apply(m, [{"op": "move", "id": "W5", "by": far}]).ok
    two = change.apply(m, [{"op": "add_opening", "wall": "W5", "kind": "door", "at": [4.2, 1.6],
                            "width": 0.9}])
    assert not two.ok and "overlap" in two.problems[0].text


def test_a_wall_may_not_be_put_into_a_window():
    got = change.apply(two_rooms(), [{"op": "add_wall", "a": [1.6, 0.2], "b": [1.6, 4],
                                      "thick": 0.1}])
    assert not got.ok and "N7" in got.problems[0].text


def test_a_new_wall_makes_two_rooms():
    got = change.apply(two_rooms(), [{"op": "add_wall", "a": [0.25, 2.95], "b": [4.0, 2.95],
                                      "thick": 0.1}])
    assert got.ok, got.problems
    assert areas(got.rooms) == [round(3.95 * 1.2, 4), round(3.95 * 2.7, 4), 15.8]
    assert any("becomes 2" in p.text for p in got.problems)


def test_deleting_a_wall_joins_the_rooms_and_says_so():
    got = change.apply(two_rooms(), [{"op": "delete", "id": "W5"}])
    assert got.ok and sorted(got.gone) == ["D6", "W5"]
    assert areas(got.rooms) == [32.0]
    assert any("become one" in p.text for p in got.problems)


def test_a_piece_cut_out_is_an_open_way():
    got = change.apply(two_rooms(), [{"op": "cut", "id": "W5", "a": [4.2, 2.5], "b": [4.2, 3.7]}])
    assert got.ok, got.problems
    assert areas(got.rooms) == [15.8, 15.8]  # still two rooms, joined by a way of 1.2 m
    assert [round(e.long, 6) for e in got.model.of("way")] == [1.2]
    assert got.model.elements["D6"].host == "W5"


def test_locked_walls_hold():
    m = change.apply(two_rooms(), [{"op": "lock", "id": "W5"}]).model
    with pytest.raises(change.Refused, match="locked"):
        change.apply(m, [{"op": "move", "id": "W5", "by": 0.1}])
    with pytest.raises(change.Refused, match="locked"):  # it would have to grow
        change.apply(m, [{"op": "move", "id": "W2", "by": 0.1}])
    with pytest.raises(change.Refused, match="locked"):
        change.apply(change.apply(two_rooms(), [{"op": "lock", "id": "D6"}]).model,
                     [{"op": "delete", "id": "W5"}])


def test_all_or_nothing():
    m = two_rooms()
    with pytest.raises(change.Refused):
        change.apply(m, [{"op": "move", "id": "W5", "by": 0.2}, {"op": "delete", "id": "W77"}])
    assert change.same(m, two_rooms())


def test_a_slanted_wall_keeps_its_ends_on_the_walls():
    m = make([((0, 0), (8, 0), 0.2), ((0, 4), (8, 4), 0.2), ((0, -0.1), (0, 4.1), 0.2),
              ((8, -0.1), (8, 4.1), 0.2), ((3, 0), (5, 4), 0.1)])
    got = change.apply(m, [{"op": "move", "id": "W5", "by": 0.3}])
    e = got.model.elements["W5"]
    assert got.ok and (e.a[1], e.b[1]) == pytest.approx((0, 4))
    assert abs(e.a[0] - 3) == pytest.approx(0.3 * math.hypot(2, 4) / 4)
    assert sum(areas(got.rooms)) == pytest.approx(sum(areas(change.rooms_of(m))), abs=1e-3)


def test_through_json_and_back():
    m = change.apply(two_rooms(), [{"op": "move", "id": "W5", "by": 0.123}]).model
    again = elements.model(json.loads(json.dumps(m.to_dict())))
    assert list(again.elements) == list(m.elements) and again.count == m.count
    assert again.filled().symmetric_difference(m.filled()).area < 1e-5
    twice = elements.model(json.loads(json.dumps(again.to_dict())))
    assert change.same(again, twice)
    for spoil in ({"per": 0}, {"elements": []}, {"origin": [float("nan"), 0]}):
        with pytest.raises((ValueError, KeyError)):
            elements.model({**m.to_dict(), **spoil})


def test_undo_gives_back_exactly_the_plan():
    """As the page does it: all goes through JSON, and undo puts the old elements back."""
    page = json.loads(json.dumps(two_rooms().to_dict()))
    rng = random.Random(7)
    done = []
    for _ in range(30):
        m = elements.model(page)
        i = rng.choice([e.id for e in m.of("wall")])
        got = change.apply(m, [{"op": "move", "id": i, "by": rng.uniform(-0.3, 0.3)}])
        if got.ok:
            done.append(json.dumps(elements.model(page).to_dict()))
            page = json.loads(json.dumps(change.patch(page, change.difference(m, got.model))))
    assert len(done) > 10
    first = elements.model(json.loads(done[0]))
    back = change.difference(elements.model(page), first)
    assert elements.model(change.patch(page, back)).to_dict() == json.loads(done[0])


# ---- found by an independent review: each was once wrong ----


def test_a_wall_that_would_get_no_length_is_refused():
    m = make([((0, 0), (0.5, 0), 0.2), ((-1, -1), (1, 1), 0.2), ((-0.5, 1), (1.5, -1), 0.2)])
    with pytest.raises(change.Refused, match="no length"):
        change.apply(m, [{"op": "thick", "id": "W1", "thick": 0.7, "keep": "low"}])


def test_a_cut_does_not_take_a_locked_door():
    m = make([((0, 0), (4, 0), 0.2)], [("door", 0, 1.5, 2.5)])
    m = change.apply(m, [{"op": "lock", "id": "D2"}]).model
    with pytest.raises(change.Refused, match="locked"):
        change.apply(m, [{"op": "cut", "id": "W1", "a": [1, 0], "b": [3, 0]}])


def test_walls_in_line_keep_their_own_thickness():
    m = make([((0, 0), (4, 0), 0.2), ((4, 0), (7, 0), 0.4)], [("door", 1, 1, 2)])
    got = change.apply(m, [{"op": "move", "id": "W1", "by": 1}]).model.elements
    assert (got["W1"].thick, got["W2"].thick, got["D3"].thick) == (0.2, 0.4, 0.4)
    assert got["W2"].a[1] == pytest.approx(1)
    # but a wall with a gap before it is another wall
    m = make([((0, 0), (4, 0), 0.4), ((4.08, 0.1), (7, 0.1), 0.2)])
    assert change.apply(m, [{"op": "move", "id": "W1", "by": 1}]).changed == ["W1"]


def test_the_last_wall_round_a_yard_makes_a_room():
    m = make([((0, 0), (4, 0), 0.2), ((0, -0.1), (0, 4.1), 0.2), ((4, -0.1), (4, 4.1), 0.2)])
    got = change.apply(m, [{"op": "add_wall", "a": [0, 4], "b": [4, 4], "thick": 0.2}])
    assert areas(got.rooms) == [14.44]


def test_one_end_shorter_leaves_the_other_as_drawn():
    m = make([((0, 0), (4, 0), 0.2)])
    m.elements["W1"] = Element("W1", "wall", bar((-0.05, 0), (4, 0), 0.2), (0, 0), (4, 0), 0.2)
    got = change.apply(m, [{"op": "end", "id": "W1", "end": "b", "to": [3, 0]}])
    assert got.model.elements["W1"].shape.bounds == pytest.approx((-0.05, -0.1, 3, 0.1))


@pytest.mark.parametrize("have, new", [([(1.5, 2.5)], (1.5, 2.5)),
                                       ([(0.5, 3), (1, 1.5)], (1.75, 2.75))])
def test_openings_over_each_other_are_stopped(have, new):
    m = make([((0, 0), (4, 0), 0.2)], [("door", 0, *t) for t in have])
    got = change.apply(m, [{"op": "add_opening", "wall": "W1", "kind": "door",
                            "at": [sum(new) / 2, 0], "width": new[1] - new[0]}])
    assert not got.ok


def test_a_wall_in_line_may_not_cover_a_door():
    m = make([((-10, 0), (0, 0), 0.2), ((0, 0), (10, 0), 0.2)], [("door", 0, 9, 10)])
    assert not change.apply(m, [{"op": "end", "id": "W2", "end": "a", "to": [-0.4, 0]}]).ok


def test_walls_may_cross_at_a_small_angle():
    m = make([((0, 0), (4, 0), 0.2)])
    got = change.apply(m, [{"op": "add_wall", "a": [0, -0.5], "b": [4, 0.5], "thick": 0.2}])
    assert got.ok


def test_an_end_exactly_at_the_reach_follows():
    for y in (0.12, 0.12000000000000001, 0.1199999999):
        m = make([((0, 0), (4, 0), 0.2), ((2, y), (2, 3), 0.1)])
        got = change.apply(m, [{"op": "move", "id": "W1", "by": -0.5}]).model.elements["W2"]
        assert got.long == pytest.approx(3 - y + 0.5)


def test_a_long_chain_of_walls_is_quick():
    import time
    m = make([((k, 0), (k + 1, 0), 0.2) for k in range(50)]
             + [((k * 0.5, 50), (k * 0.5, 53), 0.1) for k in range(1950)])
    rooms = []
    start = time.process_time()  # the work itself: other programs may be busy
    got = change.apply(m, [{"op": "move", "id": "W1", "by": 1}], rooms)
    assert len([i for i in got.changed if i.startswith("W")]) == 50
    assert time.process_time() - start < 5


def test_all_pieces_of_a_split_room_are_found():
    """Two spaces joined by a gap count as one; when the gap is closed both must be there, also the
    one that lies away from the change."""
    m = make([((0, 0.1), (6.2, 0.1), 0.2), ((0, 3.1), (6.2, 3.1), 0.2), ((0.1, 0), (0.1, 3.2), 0.2),
              ((6.1, 0), (6.1, 3.2), 0.2), ((3.1, 0.2), (3.1, 2.0), 0.2)])
    rooms = change.rooms_of(m)
    got = change.apply(m, [{"op": "add_wall", "a": [3.1, 2.0], "b": [3.1, 3.0], "thick": 0.2}],
                       rooms)
    full = change.rooms_of(got.model)
    assert sorted(round(r.area, 2) for r in got.rooms) == sorted(round(r.area, 2) for r in full)
    assert len(got.rooms) == 2


@pytest.mark.parametrize("seed", range(6))
def test_rooms_found_near_a_change_are_those_of_a_full_count(seed):
    rng = random.Random(seed)
    m = make([((0, y), (12, y), 0.2) for y in (0, 3, 6, 9)]
             + [((x, 0), (x, 9), 0.15) for x in (0, 4, 8, 12)])
    rooms = change.rooms_of(m)
    for _ in range(12):
        w = rng.choice(m.of("wall"))
        x, y = rng.uniform(0, 12), rng.uniform(0, 9)
        step = rng.choice([
            {"op": "move", "id": w.id, "by": rng.uniform(-1, 1)},
            {"op": "delete", "id": w.id},
            {"op": "add_wall", "a": [x, y], "b": [x + rng.uniform(1, 9), y], "thick": 0.1},
            {"op": "add_wall", "a": [x, y], "b": [x, y + rng.uniform(1, 9)], "thick": 0.1}])
        try:
            got = change.apply(m, [step], rooms)
        except DrawingError:
            continue
        full = change.rooms_of(got.model)
        assert sorted(round(r.area, 2) for r in got.rooms) == pytest.approx(
            sorted(round(r.area, 2) for r in full), abs=0.02), step
        m, rooms = got.model, got.rooms


def test_messages_name_things_as_people_see_them():
    assert change.plain("N14 and N33 would overlap by 850 mm.") == (
        "This window and another window would overlap by 850 mm.")
    assert change.plain("The door D7 would reach past the end of its wall by 20 mm.") == (
        "This door would reach past the end of its wall by 20 mm.")
    assert change.plain("One end of W30 stands free.") == "One end of this wall stands free."


@pytest.mark.parametrize("seed", range(5))
def test_the_quick_join_gives_the_same_shapes(seed):
    from plan2cad import safe
    r = random.Random(seed)
    walls = []
    for _ in range(r.choice((30, 150))):
        x, y, long = r.uniform(0, 40), r.uniform(0, 40), r.uniform(0.5, 6)
        walls.append(box(x, y, x + long, y + 0.115) if r.random() < 0.5
                     else box(x, y, x + 0.23, y + long))
    slow, quick = safe.union_all(walls, 0.001), safe.union_apart(walls, 0.001)
    assert quick.is_valid and len(quick.geoms) == len(shapely.get_parts(slow))
    assert quick.hausdorff_distance(slow) < 0.0015


def corner_door(beyond=False):
    """The two rooms, with the door of the middle wall right at the outer wall: the reader ends the
    middle wall at the door, which then stands in no wall."""
    m = make([((0, 0.1), (8.4, 0.1), 0.2), ((0, 4.3), (8.4, 4.3), 0.2),
              ((0.1, 0), (0.1, 4.4), 0.2), ((8.3, 0), (8.3, 4.4), 0.2),
              ((4.2, 0 if beyond else 1.1), (4.2, 0.2 if beyond else 4.4), 0.1)])
    if beyond:
        i = m.fresh("wall")
        m.elements[i] = Element(i, "wall", bar((4.2, 1.1), (4.2, 4.4), 0.1), (4.2, 1.1),
                                (4.2, 4.4), 0.1)
    door = Element(m.fresh("door"), "door", bar((4.2, 0.2), (4.2, 1.1), 0.1), (4.2, 0.2),
                   (4.2, 1.1), 0.1)
    walls = list(m.elements.values())
    whole = shapely.union_all([e.shape for e in (*walls, door)])
    walls, openings = elements._house(m, walls, [door], whole)
    m.elements = {e.id: e for e in (*walls, *openings)}
    return m, door.id, whole


@pytest.mark.parametrize("beyond", [False, True])
def test_a_door_in_a_corner_stands_in_the_wall_that_runs_on(beyond):
    m, door, whole = corner_door(beyond)
    host = m.elements[m.elements[door].host]
    assert host.long == pytest.approx(4.4) and len(m.of("wall")) == 5  # one wall, not two pieces
    assert shapely.union_all([e.shape for e in m.elements.values()]).symmetric_difference(
        whole).area < 1e-6
    # Wider away from the corner, never into the outer wall.
    got = change.apply(m, [{"op": "width", "id": door, "width": 1.0}])
    assert got.ok
    ys = sorted((got.model.elements[door].a[1], got.model.elements[door].b[1]))
    assert ys == pytest.approx([0.2, 1.2])
    assert change.apply(m, [{"op": "slide", "id": door, "to": [4.2, 2.0]}]).ok
    moved = change.apply(m, [{"op": "move", "id": host.id, "by": 0.5}])  # takes its door along
    assert abs(moved.model.elements[door].a[0] - 4.2) == pytest.approx(0.5)


def test_a_window_that_fills_the_way_between_two_walls_gets_a_wall_of_its_own():
    m = make([((0, 0), (0, 3), 0.2), ((1.6, 0), (1.6, 3), 0.2)])
    o = Element(m.fresh("window"), "window", bar((0.1, 1), (1.5, 1), 0.2), (0.1, 1), (1.5, 1), 0.2)
    whole = shapely.union_all([e.shape for e in (*m.elements.values(), o)])
    walls, openings = elements._house(m, list(m.elements.values()), [o], whole)
    m.elements = {e.id: e for e in (*walls, *openings)}
    assert len(walls) == 3 and openings[0].host == walls[2].id
    got = change.apply(m, [{"op": "width", "id": o.id, "width": 1.0}])
    assert got.ok and got.model.elements[o.id].long == pytest.approx(1.0)
