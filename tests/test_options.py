"""Other layouts for a flat, checked against its own drawing and not against what the search says.

The flat of tests/plans.py: two bed rooms, two toilets, a kitchen, a living room and a passage
beside a stair, 10.49 x 9.29 m outside.
"""

import json
import math
import random
import re

import pytest
import shapely
from shapely.geometry import LineString, Point, Polygon, box

from plan2cad import convert
from plan2cad.edit import change
from plan2cad.model import DOOR, DrawingError, Items, item_from_dict
from plan2cad.options import place, propose
from plan2cad.options import plan as flats
from plan2cad.options.brief import Brief, Need, needs_of
from plan2cad.options.search import Search, Shell, choose, clear, differ, parted, sound, today
from plan2cad.site import audit, comply, land, layout, rules, shapes
from plan2cad.site import plot as plots
from tests.plans import flat, to_pdf
from tests.test_edit import make, two_rooms
from tests.test_redraw import client, send

ABOUT = json.dumps({"units": "mm", "type": "pdf", "proven": True})
FREE = ["BED ROOM 1", "BED ROOM 2", "KITCHEN", "LIVING ROOM", "PASSAGE", "TOILET 1", "TOILET 2"]


@pytest.fixture(scope="module")
def drawn():
    pdf = to_pdf(flat())[0]
    found = convert.read(pdf, "flat.pdf", 0)
    sheet = audit.unchecked(found)
    return found, sheet, change.rooms_of(sheet.model)


def start(found):
    r = send("/api/edit/start", found | {"mm_per_unit": found["scale"]["mm_per_unit"]})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture(scope="module")
def web(drawn):
    return start(drawn[0])


def simple(**more) -> Brief:
    """8 x 7 m, the front door below, windows all round but below."""
    whole = box(0, 0, 8, 7)
    needs = [Need("Living", "living", 18, *needs_of("living")),
             Need("Bed", "bed", 13, *needs_of("bed")),
             Need("Kitchen", "kitchen", 8, *needs_of("kitchen")),
             Need("Bath", "toilet", 4, *needs_of("toilet"))]
    sky = [LineString([(0, 7), (8, 7)]), LineString([(0, 0), (0, 7)]), LineString([(8, 0), (8, 7)])]
    now = {"Living": box(0, 0, 4, 4.5), "Bed": box(4.1, 0, 8, 3.4), "Kitchen": box(0, 4.6, 4, 7),
           "Bath": box(4.1, 3.5, 6, 7)}
    return Brief(whole, 0.115, needs, LineString([(2, 0), (3, 0)]), sky, now=now,
                 kinds={n.name: n.kind for n in needs}, **more)


# ------------------------------------------------------------------ #
# The arithmetic
# ------------------------------------------------------------------ #


@pytest.mark.parametrize("ring", [
    [(0, 0), (9, 0), (9, 4), (6, 4), (6, 8), (0, 8)],
    [(0, 0), (9, 0), (9, 7), (5, 7), (5, 5), (3, 5), (3, 7), (0, 7)]])
def test_areas_of_the_shell_are_exact(ring):
    b = simple()
    b.outline = Polygon(ring)
    shell, rng = Shell(b), random.Random(4)
    for _ in range(300):
        (x0, x1), (y0, y1) = (sorted(rng.uniform(-1, 10) for _ in "ab") for _ in "xy")
        want = shell.whole.intersection(box(x0, y0, x1, y1)).area
        assert shell.area(x0, y0, x1, y1) == pytest.approx(want, abs=1e-9)


def test_the_same_seed_gives_the_same_layouts():
    one, two = ([f.boxes for f in Search(simple(), seed=3).run(1e9, rounds=2)] for _ in "ab")
    assert one and one == two


def test_every_layout_found_keeps_what_was_asked():
    s = Search(simple(), seed=1)
    found = choose(s, s.run(1e9, rounds=4))
    assert len(found) >= 3
    maps = [today(s), *(parted(s, f) for f in found)]
    assert all(differ(a, b) >= 0.3 for n, a in enumerate(maps) for b in maps[:n])
    for f in found:
        assert sound(s, f)
        rooms = clear(s, f)
        assert {n.name for n in s.b.needs} <= rooms.keys()
        for n in s.b.needs:
            assert rooms[n.name].area >= n.least - 1e-6
            assert comply._wide(rooms[n.name]) >= n.wide - 0.02
        shapes = list(rooms.values())
        assert all(a.intersection(b).area < 1e-6 for i, a in enumerate(shapes) for b in shapes[:i])
        made = place.make(s, f)
        for g in made.glass:  # a window lies in the edge of its own room, clear of the others
            line = LineString([g.a, g.b])
            assert line.length >= 0.45 and rooms[g.room].exterior.distance(line) < 1e-6
        gone = shapely.union_all([LineString([g.a, g.b]) for g in made.gates])
        reached = {k for k, r in rooms.items() if r.distance(s.b.entrance) < 0.2}
        while more := {q for g in made.gates for p, q in ((g.out, g.into), (g.into, g.out))
                       if p in reached} - reached:
            reached |= more
        assert reached == set(rooms) and not gone.is_empty


def test_a_wheelchair_gets_wider_doors_and_passages():
    b = simple(wheel=True)
    s = Search(b, seed=2)
    found = choose(s, s.run(1e9, rounds=4))
    assert found
    for f in found:
        for g in place.make(s, f).gates:
            assert math.dist(g.a, g.b) >= 0.9 - 1e-6
        for (x0, y0, x1, y1), r in zip(f.boxes, f.rooms):
            if r < 0:
                assert min(x1 - x0, y1 - y0) - b.wall >= 0.98


def test_rooms_that_cannot_fit_give_nothing():
    b = simple()
    for n in b.needs:
        n.area, n.least = n.area * 2, n.area * 1.9
    s = Search(b, seed=1)
    assert choose(s, s.run(1e9, rounds=1)) == []


# ------------------------------------------------------------------ #
# New changes of the editor
# ------------------------------------------------------------------ #


def test_pieces_of_one_wall_become_one():
    m = make([((0, 0), (3, 0), 0.2), ((3.1, 0), (6, 0), 0.2), ((6, 0), (9, 0), 0.2)],
             [("window", 0, 1, 2), ("door", 2, 1, 2)])
    r = change.apply(m, [{"op": "merge", "ids": ["W1", "W2", "W3"]}])
    walls = r.model.of("wall")
    assert r.ok and len(walls) == 1 and walls[0].long == pytest.approx(9)
    assert walls[0].shape.area == pytest.approx(9 * 0.2, abs=1e-6)
    assert {o.host for o in r.model.of("door", "window")} == {walls[0].id}


@pytest.mark.parametrize("second, thick", [(((3, 1), (6, 1)), 0.2), (((4, 0), (6, 0)), 0.2),
                                           (((3, 0), (3, 4)), 0.2), (((3, 0), (6, 0)), 0.4)])
def test_other_walls_are_not_joined(second, thick):
    m = make([((0, 0), (3, 0), 0.2), (*second, thick)])
    with pytest.raises(change.Refused):
        change.apply(m, [{"op": "merge", "ids": ["W1", "W2"]}])


def test_an_open_way_parts_two_rooms():
    m = two_rooms()
    wall = next(e for e in m.of("wall") if abs(e.thick - 0.1) < 1e-6)
    both = change.apply(m, [{"op": "delete", "id": wall.id}])
    assert len(both.rooms) == 1
    parted_ = change.apply(m, [
        {"op": "delete", "id": wall.id},
        {"op": "add_wall", "a": [4.2, 0.1], "b": [4.2, 3.0], "thick": 0.1},
        {"op": "open", "a": [4.2, 3.0], "b": [4.2, 4.2], "thick": 0.1}])
    assert parted_.ok and sorted(round(r.area, 2) for r in parted_.rooms) == [15.8, 15.8]
    with pytest.raises(change.Refused):
        change.apply(m, [{"op": "open", "a": [4.2, 3.0], "b": [4.2, 3.1], "thick": 0.1}])


# ------------------------------------------------------------------ #
# A real drawing, from the plan to the plan
# ------------------------------------------------------------------ #


def test_the_flat_is_found_with_its_front_door(drawn):
    _, sheet, rooms = drawn
    f, = flats.flats(sheet, rooms)
    assert sorted(r.name.upper() for r in f.rooms) == FREE
    c = f.door.shape.centroid
    assert (c.x, c.y) == pytest.approx((7.8, 4.445), abs=0.02)
    assert f.kinds[next(r.name for r in f.rooms if r.name.upper() == "TOILET 1")] == "toilet"


def test_layouts_are_what_their_drawing_shows(drawn, web):
    out = ask(web, seed=1)
    assert len(out["options"]) >= 3 and not out["why"]
    outer = Polygon([(230, 230), (10260, 230), (10260, 9060), (230, 9060)])
    for option in out["options"]:
        r = apply(drawn[0], option["ops"])
        got = {q["names"][0].upper(): q for q in r["rooms"] if q["names"]}
        assert set(FREE) - {"PASSAGE"} <= got.keys() and "STAIR" in got
        assert got["STAIR"]["area"] == pytest.approx(2.4 * 4.715, abs=0.03)
        for room in option["rooms"]:
            if room["words"].upper() in FREE and room["kind"] != "passage":
                assert got[room["words"].upper()]["area"] == pytest.approx(room["area"], abs=0.06)
        assert sum(q["area"] for q in got.values()) < outer.area / 1e6
        figures = option["figures"]
        assert figures["lit"] == figures["need_light"] == 4
        assert figures["door"] >= 0.745 and figures["way"] >= 0.99


def ask(state, status=200, **asked):
    r = client.post("/api/edit/options/find", data={
        "token": state["token"], "version": state["version"], "about": ABOUT, "seconds": 3,
        "asked": json.dumps(asked)})
    assert r.status_code == status, r.text
    return r.json()


def apply(found, ops):
    """Makes the change on a fresh copy and gives the plan as it is then."""
    state = start(found)
    r = client.post("/api/edit/apply", data={
        "token": state["token"], "version": state["version"], "change": json.dumps(ops)})
    assert r.status_code == 200 and r.json()["ok"], r.text
    # No size of an old room is written into the new ones.
    assert not [i for i in r.json()["drawn"]["set"] if re.search(r"\d x \d", i.get("text", ""))]
    r = client.post("/api/edit/look", data={"token": state["token"],
                                            "version": r.json()["version"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_kept_room_and_a_wish_are_kept(web):
    look = client.post("/api/edit/options/flats", data={
        "token": web["token"], "version": web["version"], "about": ABOUT}).json()
    rooms = {r["words"].upper(): r for r in look["flats"][0]["rooms"]}
    stays, wish = rooms["BED ROOM 2"], rooms["KITCHEN"]
    out = ask(web, keep=[stays["name"]], areas={wish["name"]: 11.5}, seed=2)
    assert out["options"]
    for option in out["options"]:
        now = {r["name"]: r for r in option["rooms"]}
        assert now[stays["name"]]["area"] == pytest.approx(stays["area"], abs=0.03)
        assert now[stays["name"]]["at"] == pytest.approx(stays["at"], abs=0.05)
        assert now[wish["name"]]["area"] > wish["area"]


def test_windows_stay_when_they_have_to(drawn):
    _, sheet, rooms = drawn
    f, = flats.flats(sheet, rooms)
    b, free = flats.brief(sheet, f, fixed=True)
    s = Search(b, seed=1)
    found = choose(s, s.run(1e9, rounds=5))
    assert found
    for q in found:
        try:
            made = place.make(s, q)
        except place.Misfit:
            continue
        assert not made.gone and len(made.glass) == len(b.windows)
        for g in made.glass:
            old = b.windows[g.old]
            middle = Point((g.a[0] + g.b[0]) / 2, (g.a[1] + g.b[1]) / 2)
            assert old.centroid.distance(middle) < 1e-6
            assert math.dist(g.a, g.b) == pytest.approx(old.length, abs=1e-6)


def test_a_locked_wall_is_not_touched(drawn):
    found, sheet, rooms = drawn
    inner = next(e for e in sheet.model.of("wall") if e.thick < 0.13 and e.long > 3)
    locked = audit.unchecked(found)
    locked.model = change.apply(sheet.model, [{"op": "lock", "id": inner.id}]).model
    f, = flats.flats(locked, rooms)
    b, free = flats.brief(locked, f)
    s = Search(b, seed=1)
    for q in choose(s, s.run(1e9, rounds=3)):
        try:
            ops = flats.changes(locked, b, free, place.make(s, q)).ops
        except (place.Misfit, DrawingError):
            continue
        assert not [o for o in ops if o.get("id") == inner.id or inner.id in o.get("ids", [])]


@pytest.mark.parametrize("asked, status", [
    ({"flat": 9}, 422), ({"areas": {"KITCHEN": -4}}, 422), ({"goals": {"light": 99}}, 422),
    ({"kinds": {"KITCHEN": "castle"}}, 422), ({"front": [1]}, 422), ({"keep": FREE}, 422)])
def test_wishes_that_make_no_sense_are_refused(web, asked, status):
    if "keep" in asked:
        asked = {"keep": [n.capitalize() for n in FREE]}
    assert ask(web, status, **asked)["detail"]


def test_an_old_version_is_refused(web):
    ask(web | {"version": 7}, 409)


def test_nothing_is_offered_that_reads_back_differently(drawn):
    """A drawing that does not show what was meant is dropped, whatever the search said."""
    _, sheet, rooms = drawn
    f, = flats.flats(sheet, rooms)
    offer = propose.find(sheet, f, rooms, lambda ops: sheet, comply.Wish(place="auda"), rounds=2)
    assert not offer.options and offer.why and offer.dropped.get("read back differently")


# ------------------------------------------------------------------ #
# Buildings on a plot, and ways to divide land
# ------------------------------------------------------------------ #


@pytest.mark.parametrize("size, use, road", [
    ((15, 20), rules.HOUSE, 12), ((30, 40), rules.FLATS, 18), ((60, 70), rules.FLATS, 30),
    ((40, 50, 55, 60), rules.FLATS, 18)])
@pytest.mark.parametrize("place_", ["auda", "delhi"])
def test_every_building_keeps_the_limits_of_the_plot(size, use, road, place_):
    if use not in rules.PLACES[place_].uses:
        pytest.skip("not a use there")
    ground = land.typed(*size)
    wish = plots.Wish(place=place_, use=use, road=road)
    wish.zone = next(iter(rules.PLACES[place_].fsi), "")
    r = plots.solve(ground, wish)
    forms = shapes.find(r)
    assert forms and "full" in {f.key for f in forms}
    assert len({f.kind for f in forms}) == len(forms)
    for f in forms:
        c = f.band
        assert c.ground.buffer(1e-3).covers(f.body)
        assert f.plate <= c.plate + 0.05
        assert f.built <= r["allowed"] * r["area"] + 0.01
        assert f.built <= f.floors * f.plate + 0.01
        assert plots.PLINTH + f.floors * wish.floor <= r["limit"] + 1e-6
        assert f.open == pytest.approx(ground.area - f.body.area - (
            c.common.area if c.common is not None else 0))
        assert f.gap == 0 or f.gap >= shapes.GAP - 1e-6
        again = shapes.pick(r, f.key)  # a download makes the same building once more
        assert again.key == f.key and again.body.symmetric_difference(f.body).area < 1e-3


def test_a_bar_by_hand():
    """A 40 x 30 m ground with 14 m deep blocks: a bar of 40 m, and two with 2 m between them do
    not fit, as 6 m have to stay open."""
    found = {(k, d): (b.area, g) for k, d, b, g in shapes._in_frame(box(0, 0, 40, 30))}
    assert found["bar", 14.0] == pytest.approx((40 * 14, 0))
    assert ("two", 14.0) not in found
    assert found["two", 11.0] == pytest.approx((2 * 40 * 11, 8))
    assert found["l", 11.0] == pytest.approx((40 * 11 + 19 * 11, 0))
    assert found["u", 11.0] == pytest.approx((40 * 11 + 2 * 19 * 11, 18))
    yard = {d: (b.area, g) for _, d, b, g in shapes._around(box(0, 0, 40, 30))}
    assert yard[11.0] == pytest.approx((1200 - 18 * 8, 8))


def test_what_matters_changes_the_order():
    r = plots.solve(land.typed(60, 70), plots.Wish(use=rules.FLATS, road=30))
    low, light = (shapes.find(r, m)[0] for m in ("low", "light"))
    assert low.floors <= light.floors and light.light >= low.light


def test_plot_page_offers_buildings_and_draws_the_chosen_one():
    form = {"width": 60, "depth": 70, "use": "flats", "road": 30}
    first = client.post("/api/plot", data=form).json()
    cards = first["options"]["list"]
    assert first["options"]["chosen"] == "full" and len(cards) >= 4
    two = next(c for c in cards if c["name"] == "Two bars")
    out = client.post("/api/plot", data=form | {"shape": two["key"]}).json()
    assert out["options"]["chosen"] == two["key"] and out["options"]["list"] == cards
    assert any("open between the blocks" in c["text"] and c["ok"] is None for c in out["checks"])
    assert [c for c in out["checks"] if c["ok"] is False] == []
    area = dict((row[0], row[2]) for t in out["tables"] if t["title"] == "Area statement, sq m"
                for row in t["rows"])
    assert f"{area['Built area']:,.0f} sq m" in two["rows"][0][1]
    file = client.post("/api/plot/export", data=form | {"shape": two["key"], "kind": "dxf"})
    assert file.status_code == 200 and b"BUILDING" in file.content
    assert client.post("/api/plot", data=form | {"shape": "two-9-x"}).status_code == 200
    assert client.post("/api/plot", data=form | {"matters": "luck"}).status_code == 422


@pytest.mark.parametrize("size, wish", [((100, 120), {}), ((150, 90, 130, 100), {
    "wide": 12, "deep": 18, "roads": (1, 2)}), ((60, 45), {"wide": 7.5, "deep": 12})])
def test_other_ways_to_divide_land_are_whole_layouts(size, wish):
    ground = land.typed(*size)
    r = layout.solve(ground, layout.Wish(**wish))
    ways = dict(r["others"])
    assert "most" in ways and len(ways) >= 2
    assert max(len(m.plots) for m in ways.values()) == len(ways["most"].plots)
    for key, m in ways.items():
        parts = [*m.plots, *m.open, m.streets] + ([m.common] if m.common is not None else [])
        assert sum(p.area for p in parts) == pytest.approx(ground.area, abs=0.05)
        assert shapely.union_all(parts).area == pytest.approx(ground.area, abs=0.05)
        one = layout.draw(ground, layout.Wish(**wish, choice=key))
        assert [c for c in one.checks if c["ok"] is False] == []
        assert one.more["options"]["chosen"] == key
        assert f"{len(m.plots)} plots" in one.checks[0]["text"]
    if "through" in ways:
        assert not ways["through"].ends and ways["most"].ends


def without_front_leaf(drawn):
    """The same flat, its front door drawn as a gap in the wall only."""
    found, sheet, rooms = drawn
    door = flats.flats(sheet, rooms)[0].door
    near = Polygon([sheet.to_edit(p) for p in door.shape.exterior.coords]).buffer(0.15)
    m = sheet.model

    def leaf(i):
        ends = [i.c] if i.kind == "arc" else i.pts
        return i.layer == DOOR and any(near.contains(Point(m.to_plan(p))) for p in ends)

    items = Items(i for i in map(item_from_dict, found["items"]) if not leaf(i))
    assert 1 <= len(found["items"]) - len(items) <= 4
    sheet = audit.unchecked({**found, "items": [i.to_dict() for i in items]})
    return sheet, change.rooms_of(sheet.model)


def test_a_front_door_drawn_as_a_gap_is_found(drawn):
    _, before, rooms = drawn
    was = flats.flats(before, rooms)[0]
    sheet, now = without_front_leaf(drawn)
    flat = flats.flats(sheet, now)[0]
    assert flat.door is not None and flat.door.kind == "way"
    assert flat.door.shape.centroid.distance(was.door.shape.centroid) < 0.1
    brief, _ = flats.brief(sheet, flat)
    first, _ = flats.brief(before, was)
    assert brief.entrance.centroid.distance(first.entrance.centroid) < 0.1
