"""The drawn lines after an edit, on a plan whose every number is worked out by hand.

8.4 x 4.4 m outside in millimetres, walls 200, a wall of 100 in the middle at 4150-4250. Rooms of
3950 x 4000 each. Every size, symbol and text of the drawing is written below.
"""

import io
import json
import math

import ezdxf
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from plan2cad import convert, server
from plan2cad.edit import change, elements, lines
from plan2cad.model import DIMS, DOOR, TEXT, WALL, WINDOW, DrawingError, Item, item_from_dict


def drawing(sizes=("3950", "3950"), room="3950 x 4000", area="15.80 sq.m"):
    items = []

    def line(*pts, layer=WALL, closed=False):
        items.append(Item(len(items) + 1, "poly", pts=[(float(x), float(y)) for x, y in pts],
                          closed=closed, layer=layer, src=layer))

    def text(words, x, y, layer=TEXT, h=150):
        items.append(Item(len(items) + 1, "text", pts=[(float(x), float(y))], text=words, h=h,
                          w=0.6 * h * len(words), layer=layer, src=layer))

    # Outside: a window of 1200 at the bottom from 1000, one of 1500 at the right from 1000.
    line((1000, 0), (0, 0), (0, 4400), (8400, 4400), (8400, 2500))
    line((8400, 1000), (8400, 0), (2200, 0))
    line((1000, 0), (1000, 200), (200, 200), (200, 4200), (4150, 4200), (4150, 1900))
    line((4150, 1000), (4150, 200), (2200, 200), (2200, 0))
    line((4250, 1900), (4250, 4200), (8200, 4200), (8200, 2500), (8400, 2500))
    line((8400, 1000), (8200, 1000), (8200, 200), (4250, 200), (4250, 1000))
    line((4150, 1000), (4250, 1000))
    line((4150, 1900), (4250, 1900))
    for y in (0, 100, 200):
        line((1000, y), (2200, y), layer=WINDOW)
    for x in (8200, 8300, 8400):
        line((x, 1000), (x, 2500), layer=WINDOW)
    # Door of 900 in the middle wall, hinge below, opening to the right.
    line((4250, 1000), (5150, 1000), layer=DOOR)
    items.append(Item(len(items) + 1, "arc", c=(4250.0, 1000.0), r=900.0, a0=0.0, a1=90.0,
                      layer=DOOR, src=DOOR))
    for x0, x1, words in ((200, 4150, sizes[0]), (4250, 8200, sizes[1])):
        line((x0, 3600), (x1, 3600), layer=DIMS)
        for x in (x0, x1):
            line((x - 60, 3540), (x + 60, 3660), layer=DIMS)
        text(words, (x0 + x1) / 2 - 180, 3640, DIMS)
    for x in (1500, 5600):
        text("BEDROOM", x, 2600)
        text(room, x, 2300)
        text(area, x, 2000)
    return items


def opened(items=None):
    items = items or drawing()
    plan, origin, _ = convert.layout(items, 1.0, None)
    m = elements.take_apart(plan, origin, 1000.0)
    return items, m


def wall_at(m, x, y):
    return elements.at_point(m, *m.to_plan((x, y)))


def edited(changes, items=None):
    items, m = opened(items)
    changes = changes(m) if callable(changes) else changes
    done = change.apply(m, changes)
    assert done.ok, done.problems
    drawn = lines.redraw(items, m, done.model, done.before, done.after)
    now = [i for i in items if i.id not in set(drawn.gone)] + drawn.items
    return items, m, done, drawn, now


def texts(items):
    return sorted(i.text for i in items if i.kind == "text")


def drawn_walls(items):
    return unary_union([LineString(i.outline_points() + ([i.pts[0]] if i.closed else []))
                        for i in items if i.layer == WALL])


def middle(m):
    return next(w for w in m.of("wall") if abs(w.thick - 0.1) < 0.001)


def right(m, by):
    """A move of the middle wall to the right by so many metres, whichever way it points."""
    w = middle(m)
    n = change._normal(w)
    return [{"op": "move", "id": w.id, "by": by * (1 if n[0] > 0 else -1)}]


def test_the_plan_is_taken_apart_as_drawn():
    _, m = opened()
    assert sorted((e.kind, round(e.long, 3)) for e in m.of("door", "window")) == [
        ("door", 0.9), ("window", 1.2), ("window", 1.5)]
    assert sorted(round(r.area, 3) for r in change.rooms_of(m)) == [15.8, 15.8]


def test_a_moved_wall_takes_its_door_sizes_and_texts_along():
    items, m, done, drawn, now = edited(lambda m: right(m, 0.3))
    faces = drawn_walls(now)
    for x in (4450, 4550):
        for y in (500, 3000):
            assert faces.distance(Point(x, y)) < 0.6  # both new faces are there
    for x in (4150, 4250):
        assert faces.distance(Point(x, 3000)) > 100  # and the old ones are gone
    # The outer walls are closed again where the wall stood.
    assert faces.distance(Point(4200, 200)) < 0.6 and faces.distance(Point(4200, 4200)) < 0.6
    assert faces.distance(Point(4500, 200)) > 40
    arc = next(i for i in now if i.kind == "arc")
    assert arc.c == pytest.approx((4550, 1000), abs=0.5) and arc.r == pytest.approx(900)
    assert texts(now).count("4250") == 1 and texts(now).count("3650") == 1
    assert "4250 x 4000" in texts(now) and "3650 x 4000" in texts(now)
    assert "17.00 sq.m" in texts(now) and "14.60 sq.m" in texts(now)
    assert not drawn.notes


def test_the_dimension_lines_end_on_the_new_faces():
    *_, now = edited(lambda m: right(m, 0.3))
    long = sorted(sorted((p[0] for p in i.pts)) for i in now
                  if i.layer == DIMS and i.kind == "poly" and abs(i.pts[0][1] - 3600) < 1)
    assert long[0] == pytest.approx([200, 4450], abs=1)
    assert long[1] == pytest.approx([4550, 8200], abs=1)
    ticks = sorted(round(sum(p[0] for p in i.pts) / 2) for i in now
                   if i.layer == DIMS and i.kind == "poly" and abs(i.pts[0][1] - 3600) > 1)
    assert ticks == pytest.approx([200, 4450, 4550, 8200], abs=1)


@pytest.mark.parametrize("sizes, room, want, want_room", [
    (("3.95", "3.95"), "3.95 x 4.00", ("4.25", "3.65"), "4.25 x 4.00"),
    (("395", "395"), "395 X 400", ("425", "365"), "425 X 400"),
    # 3950 mm is 12'-11 1/2", 4250 is 13'-11.3" and 3650 is 11'-11.7".
    (("12'-11 1/2\"", "12'-11 1/2\""), "13'-0\" x 13'-1\"", ("13'-11 3/8\"", "11'-11 3/4\""),
     "13'-11\" x 13'-1\""),
])
def test_sizes_keep_the_way_they_were_written(sizes, room, want, want_room):
    *_, now = edited(lambda m: right(m, 0.3), drawing(sizes, room))
    assert all(w in texts(now) for w in want), texts(now)
    assert want_room in texts(now), texts(now)


def test_a_size_that_does_not_fit_is_named_and_left():
    """The left size says 3900 but measures 3950: nobody knows what was meant."""
    *_, drawn, now = edited(lambda m: right(m, 0.3), drawing(("3200", "3950")))
    assert "3200" in texts(now)
    assert "3650" in texts(now)
    assert any("3200" in n.text for n in drawn.notes)


def test_a_room_that_turns_into_an_l_is_named():
    """Half of the middle wall goes 600 to the right: 3950 still holds in the lower half only."""
    def changes(m):
        w = middle(m)
        return [{"op": "cut", "id": w.id, "a": list(m.to_plan((4200, 2600))),
                 "b": list(m.to_plan((4200, 4200)))},
                {"op": "add_wall", "a": list(m.to_plan((4800, 2600))),
                 "b": list(m.to_plan((4800, 4200))), "thick": 0.1},
                {"op": "add_wall", "a": list(m.to_plan((4200, 2550))),
                 "b": list(m.to_plan((4850, 2550))), "thick": 0.1}]
    *_, done, drawn, now = edited(changes)
    assert len(done.after) == 2
    assert any("3950 x 4000" in n.text for n in drawn.notes), drawn.notes


def test_a_deleted_door_is_wall_again():
    items, m, done, drawn, now = edited(
        lambda m: [{"op": "delete", "id": m.of("door")[0].id}])
    assert not [i for i in now if i.layer == DOOR]
    faces = drawn_walls(now)
    assert faces.distance(Point(4150, 1450)) < 0.6 and faces.distance(Point(4250, 1450)) < 0.6
    # The lines that closed the wall at the door are inside it now and must be gone.
    assert faces.distance(Point(4200, 1000)) > 40


def test_a_wider_door_gets_a_new_leaf_on_the_same_side():
    items, m, done, drawn, now = edited(
        lambda m: [{"op": "width", "id": m.of("door")[0].id, "width": 1.0}])
    arc = next(i for i in now if i.kind == "arc")
    assert arc.r == pytest.approx(1000, abs=1) and arc.c[0] == pytest.approx(4250, abs=1)
    assert (arc.a1 - arc.a0) % 360 == pytest.approx(90, abs=0.1)
    leaf = [i for i in now if i.layer == DOOR and i.kind == "poly"]
    assert len(leaf) == 1 and math.dist(*leaf[0].pts) == pytest.approx(1000, abs=1)
    assert max(p[0] for p in leaf[0].pts) == pytest.approx(5250, abs=2)


def test_a_slid_window_moves_with_its_lines():
    items, m, done, drawn, now = edited(lambda m: [
        {"op": "slide", "id": next(o for o in m.of("window") if abs(o.long - 1.2) < .01).id,
         "by": 0.4}])
    xs = sorted({round(p[0]) for i in now if i.layer == WINDOW and i.kind == "poly"
                 for p in i.pts if p[1] < 300})
    assert xs in ([1400, 2600], [600, 1800])
    faces, x = drawn_walls(now), xs[0]
    assert faces.distance(Point(x, 100)) < 0.6 and faces.distance(Point(x + 1200, 100)) < 0.6
    assert faces.distance(Point(x + 600, 0)) > 100


def test_an_added_window_and_wall_are_drawn():
    def changes(m):
        top = wall_at(m, 2000, 4300)
        return [{"op": "add_opening", "wall": top.id, "kind": "window", "width": 1.5,
                 "at": list(m.to_plan((2000, 4300)))},
                {"op": "add_wall", "a": list(m.to_plan((6200, 200))),
                 "b": list(m.to_plan((6200, 4200))), "thick": 0.1}]
    items, m, done, drawn, now = edited(changes)
    assert len([w for w in done.model.of("window")]) == 3
    xs = [p[0] for i in now if i.layer == WINDOW and i.kind == "poly" for p in i.pts
          if p[1] > 4100]
    assert (min(xs), max(xs)) == pytest.approx((1250, 2750), abs=1)
    faces = drawn_walls(now)
    assert faces.distance(Point(6150, 1000)) < 0.6 and faces.distance(Point(6250, 1000)) < 0.6
    assert faces.distance(Point(2000, 4400)) > 100


def test_a_fill_that_covers_the_floor_stays():
    items = drawing()
    items.append(Item(99, "poly", pts=[(0., 0.), (8400., 0.), (8400., 4400.), (0., 4400.)],
                      closed=True, filled=True, layer=WALL))
    *_, drawn, now = edited(lambda m: right(m, 0.3), items)
    assert drawn_walls(now).distance(Point(4200, 3000)) > 200


def test_filled_walls_are_cut_and_filled_again():
    items = drawing()
    items.append(Item(99, "poly", pts=[(4150., 1900.), (4250., 1900.), (4250., 4200.),
                                       (4150., 4200.)], closed=True, filled=True, layer=WALL))
    *_, drawn, now = edited(lambda m: right(m, 0.3), items)
    full = unary_union([Polygon(i.pts) for i in now if i.filled])
    assert not full.contains(Point(4200, 3000))
    assert full.contains(Point(4500, 3000))


# ---- through the server ------------------------------------------------------------------ #

client = TestClient(server.app)


def payload(items, **more):
    return {"items": [i.to_dict() for i in items], "mm_per_unit": 1.0, "page_size": None,
            "box": None, **more}


def send(url, data, **form):
    return client.post(url, files={"drawing": ("d.json", json.dumps(data))}, data=form)


@pytest.fixture
def plan():
    data = payload(drawing())
    r = send("/api/edit/start", data)
    assert r.status_code == 200, r.text
    return data, r.json()


def the_wall(state):
    return next(e for e in state["model"]["elements"] if e["kind"] == "wall"
                and abs(e["thick"] - 0.1) < 0.001)


def ask(url, state, steps, **more):
    return client.post(url, data={"token": state["token"], "version": state.get("version", 0),
                                  "change": json.dumps(steps), **more})


def after(data, state, got):
    """What the page holds after a step."""
    gone = set(got["drawn"]["gone"])
    items = [i for i in data["items"] if i["id"] not in gone] + got["drawn"]["set"]
    return {**data, "items": items, "model": change.patch(state["model"], got["step"]),
            "cut": got["drawn"]["cut"]}


def test_start_names_the_rooms(plan):
    _, state = plan
    assert [r["names"][0] for r in state["rooms"]] == ["BEDROOM", "BEDROOM"]
    assert [r["area"] for r in state["rooms"]] == pytest.approx([15.8, 15.8], abs=0.01)
    assert not state["doubts"]


def test_a_preview_keeps_nothing(plan):
    _, state = plan
    step = [{"op": "move", "id": the_wall(state)["id"], "by": 0.3}]
    one, two = (ask("/api/edit/try", state, step).json() for _ in range(2))
    assert one == two and one["ok"] and one["step"]["set"]
    assert sorted(r["area"] for r in one["rooms"]) == pytest.approx([14.6, 17.0], abs=0.01)


def test_every_output_follows_the_edit(plan):
    data, state = plan
    # Both ways round are tried, as the wall may have been read from either end.
    got = ask("/api/edit/apply", state,
              [{"op": "move", "id": the_wall(state)["id"], "by": 0.3}]).json()
    assert got["ok"]
    new = after(data, state, got)
    big, small = 17.0, 14.6
    marks = send("/api/marks", new).json()
    said = json.dumps(marks)
    assert f"{big:.2f}" in said or f"{big:.1f}" in said, said[:600]
    assert f"{small:.2f}" in said or f"{small:.1f}" in said
    model = send("/api/export/model", new).json()
    assert (model["width_m"], model["length_m"]) == pytest.approx((8.4, 4.4), abs=0.002)
    assert (model["door_count"], model["window_count"]) == (1, 2)
    book = send("/api/export/boq", new)
    assert book.status_code == 200
    import openpyxl
    cells = [c.value for sheet in openpyxl.load_workbook(io.BytesIO(book.content))
             for row in sheet.iter_rows() for c in row]
    assert any(isinstance(c, (int, float)) and abs(c - big) < 0.02 for c in cells), cells[:200]
    sheets = send("/api/export/sheets", new, kind="dxf")
    assert sheets.status_code == 200
    doc = ezdxf.read(io.StringIO(send("/api/export/dxf", new).content.decode()))
    lines_ = unary_union([LineString([p[:2] for p in e.get_points()] if e.dxftype() == "LWPOLYLINE"
                                     else [tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2]])
                          for e in doc.modelspace() if e.dxftype() in ("LINE", "LWPOLYLINE")
                          and e.dxf.layer == WALL])
    xs = {x for x in (3850, 3950, 4150, 4250, 4450, 4550) if lines_.distance(Point(x, 3000)) < 1}
    assert xs in ({4450, 4550}, {3850, 3950})


def test_edited_lines_are_never_read_again_without_their_walls(plan):
    data, state = plan
    got = ask("/api/edit/apply", state,
              [{"op": "move", "id": the_wall(state)["id"], "by": 0.3}]).json()
    new = after(data, state, got)
    del new["model"]
    r = send("/api/export/model", new)
    assert r.status_code == 422 and "edited" in r.json()["detail"]


def test_undo_brings_back_every_digit(plan):
    data, state = plan
    got = ask("/api/edit/apply", state,
              [{"op": "move", "id": the_wall(state)["id"], "by": 0.3}]).json()
    back = client.post("/api/edit/restore", data={
        "token": state["token"], "version": got["version"], "step": json.dumps(got["undo"])})
    assert back.status_code == 200, back.text
    again = ask("/api/edit/try", {**state, "version": back.json()["version"]},
                [{"op": "confirm", "id": the_wall(state)["id"]}])
    assert again.status_code == 200
    items = [i for i in after(data, state, got)["items"]
             if i["id"] not in set(got["undo"]["items"]["gone"])] + got["undo"]["items"]["set"]
    key = lambda i: i["id"]  # noqa: E731
    assert [item_from_dict(i) for i in sorted(items, key=key)] == [
        item_from_dict(i) for i in sorted(data["items"], key=key)]
    model = change.patch(change.patch(state["model"], got["step"]), got["undo"]["model"])
    assert sorted(model["elements"], key=key) == sorted(state["model"]["elements"], key=key)


def test_an_unknown_or_old_plan_is_refused(plan):
    _, state = plan
    step = [{"op": "delete", "id": the_wall(state)["id"]}]
    assert ask("/api/edit/try", {"token": "nope"}, step).status_code == 410
    assert ask("/api/edit/try", {**state, "version": 7}, step).status_code == 409
    for bad in ("x", "{}", "[]", '[{"op":"boom"}]', '[{"op":"move","id":"W1","by":"NaN"}]'):
        r = client.post("/api/edit/try", data={"token": state["token"], "version": 0,
                                               "change": bad})
        assert r.status_code == 422 or r.json()["ok"] is False, bad


def test_the_users_file_keeps_everything_the_edit_did_not_touch():
    doc = ezdxf.new()
    doc.units = ezdxf.units.MM
    space = doc.modelspace()
    for i in drawing():
        style = {"layer": i.layer}
        if i.kind == "text":
            space.add_text(i.text, height=i.h, dxfattribs=style).set_placement(i.pts[0])
        elif i.kind == "arc":
            space.add_arc(i.c, i.r, i.a0, i.a1, dxfattribs=style)
        else:
            space.add_lwpolyline(i.pts, close=i.closed, dxfattribs=style)
    space.add_text("BY THE OFFICE", height=300, dxfattribs={"layer": "TITLE", "color": 3}) \
        .set_placement((0, -2000))
    out = io.StringIO()
    doc.write(out)
    original = out.getvalue().encode()
    read = client.post("/api/read", files={"file": ("a.dxf", original)}).json()
    data = {"items": read["items"], "mm_per_unit": read["scale"]["mm_per_unit"],
            "page_size": read.get("page_size"), "box": None}
    state = send("/api/edit/start", data).json()
    got = ask("/api/edit/apply", state,
              [{"op": "move", "id": the_wall(state)["id"], "by": 0.3}]).json()
    new = after(data, state, got)
    r = client.post("/api/export/dxf", files={"drawing": ("d.json", json.dumps(new)),
                                              "original": ("a.dxf", original)})
    assert r.status_code == 200, r.text
    made = ezdxf.read(io.StringIO(r.content.decode()))
    said = [e.dxf.text for e in made.modelspace() if e.dxftype() == "TEXT"]
    title = [e for e in made.modelspace() if e.dxftype() == "TEXT"
             and e.dxf.text == "BY THE OFFICE"]
    assert len(title) == 1 and title[0].dxf.color == 3
    assert sorted(t for t in said if t in ("4250", "3650", "3950")) == ["3650", "4250"]
    assert len([e for e in made.modelspace() if e.dxftype() == "ARC"]) == 1


def test_a_changed_scale_is_refused():
    items, m = opened()
    with pytest.raises(DrawingError, match="scale"):
        convert.layout(elements.with_model(items, m.to_dict()), 2.0, None)


@pytest.mark.parametrize("text, mm, was, want", [
    ("3950", 4250, 3950, "4250"), ("395", 4250, 3950, "425"),
    ("90", 1200, 900, "120"), ("3.95", 4250, 3950, "4.25"), ("3,95 m", 4250, 3950, "4,25 m"),
    ("4 m", 4400, 4000, "4.4 m"), ("12'", 3657.6, None, "12'"), ("12'", 3759.2, None, "12'4\""),
    ("12'-0\"", 3759.2, None, "12'-4\""), ("12'-06\"", 3759.2, None, "12'-04\""),
    ("12'-11½\"", 4250, None, "13'-11 3/8\""), ("12' 6 1/2\"", 3657.6, None, "12' 0\""),
    ("13.5'", 4267.2, None, "14.0'"), ("3950 MM CLR.", 4250, 3950, "4250 MM CLR."),
    ("3.95 [12'-11 1/2\"]", 4250, None, "4.25 [13'-11 3/8\"]"),
    ("3.95 or 12'-11 1/2\"", 4250, None, "4.25 or 13'-11 3/8\""),
    ("6'-0\" [1.83]", 2133.6, None, "7'-0\" [2.13]"),
])
def test_a_length_is_written_like_the_old_one(text, mm, was, want):
    assert lines.like(text, mm, was) == want


def test_cutting_a_wall_keeps_the_size_over_its_whole_length():
    """The top wall is cut open: the size from end to end still holds."""
    items = drawing()
    for x0, x1, y in ((0., 8400., 5000.),):
        items.append(Item(200, "poly", pts=[(x0, y), (x1, y)], layer=DIMS, src=DIMS))
        for n, x in enumerate((x0, x1)):
            items.append(Item(201 + n, "poly", pts=[(x - 60, y - 60), (x + 60, y + 60)],
                              layer=DIMS, src=DIMS))
        items.append(Item(203, "text", pts=[(4000., y + 40)], text="8400", h=150, w=360,
                          layer=DIMS, src=DIMS))
    *_, now = edited(lambda m: [{"op": "cut", "id": wall_at(m, 2000, 4300).id,
                                 "a": list(m.to_plan((1500, 4300))),
                                 "b": list(m.to_plan((2500, 4300)))}], items)
    assert "8400" in texts(now)


def test_the_size_of_a_thin_wall_stretches():
    items = drawing()
    items += [Item(200, "poly", pts=[(4150., 3000.), (4250., 3000.)], layer=DIMS, src=DIMS),
              Item(203, "text", pts=[(4270., 3020.)], text="100", h=150, w=270, layer=DIMS,
                   src=DIMS)]
    items += [Item(201 + n, "poly", pts=[(x - 60, 2940.), (x + 60, 3060.)], layer=DIMS, src=DIMS)
              for n, x in enumerate((4150., 4250.))]
    *_, done, drawn, now = edited(lambda m: [{"op": "thick", "id": middle(m).id, "thick": 0.2}],
                                  items)
    line = [i for i in now if i.layer == DIMS and i.kind == "poly"
            and all(abs(p[1] - 3000) < 1 for p in i.pts)]
    assert "200" in texts(now), (texts(now), drawn.notes)
    assert sorted(p[0] for p in line[0].pts) == pytest.approx([4100, 4300], abs=1)


def test_new_faces_meet_the_old_ones_without_a_gap():
    items, m, done, drawn, now = edited(lambda m: [
        {"op": "add_opening", "wall": wall_at(m, 2000, 4300).id, "kind": "window", "width": 1.0,
         "at": list(m.to_plan((2000, 4300)))}])
    faces = drawn_walls(now)
    for x in (1500, 2500):
        for y in (4200, 4400):
            ends = [p for i in now if i.layer == WALL for p in (i.pts[0], i.pts[-1])
                    if math.dist(p, (x, y)) < 5]
            assert len(ends) >= 2 and all(math.dist(p, (x, y)) < 0.6 for p in ends), ends
    assert not faces.is_empty


def test_a_broken_step_changes_nothing(plan):
    data, state = plan
    bad = {"model": {"set": [], "gone": [], "count": 9}, "items": {"gone": [], "set": [
        {**data["items"][-1], "w": "bad"}]}}
    for step in (bad, {"model": {"set": [], "gone": [e["id"] for e in state["model"]["elements"]],
                                 "count": 9}, "items": {"set": [], "gone": []}}, {}, []):
        r = client.post("/api/edit/restore", data={"token": state["token"], "version": 0,
                                                   "step": json.dumps(step)})
        assert r.status_code == 422, step
    assert client.post("/api/edit/look", data={"token": state["token"], "version": 0}
                       ).status_code == 200


def test_a_half_millimetre_goes_up_everywhere():
    """A dimension line said 4732 and the name of the room 4733, both for 4732.5."""
    for mm in (4732.5, 4732.4999999, 5057.5, 5057.4999999, 2806.5):
        want = str(int(mm + 0.51))
        assert lines.near(mm) == lines.like("4750", mm) == want
    assert lines.near(18.965499, 2) == "18.97" and lines.near(18.9649, 2) == "18.96"
    assert lines.near(4732.49) == "4732" and lines.near(0.0) == "0"
