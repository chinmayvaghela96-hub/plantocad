"""What a change does, against figures worked out by hand.

The plan of test_redraw: 8.4 x 4.4 m outside, two rooms of 3.95 x 4.0 m = 15.8 sq m, a wall of
100 mm between them with a door of 900, a window of 1200 below and one of 1500 at the right.
"""

import json

import pytest

from plan2cad.edit import api, impact
from tests.test_redraw import client, drawing, payload, send, the_wall

ABOUT = json.dumps({"units": "mm", "type": "dxf", "proven": True})


@pytest.fixture
def plan():
    data = payload(drawing())
    return data, send("/api/edit/start", data).json()


def effect(state, steps, **site):
    r = client.post("/api/edit/impact", data={
        "token": state["token"], "version": 0, "change": json.dumps(steps), "about": ABOUT,
        "site": json.dumps(site)})
    assert r.status_code == 200, r.text
    return r.json()


def by(rows, name):
    return next(r for r in rows if name in r["what"])


def test_moving_a_wall_moves_area_from_room_to_room(plan):
    _, state = plan
    wall = the_wall(state)
    out = effect(state, [{"op": "move", "id": wall["id"], "by": 0.1}])
    assert out["ok"] and len(out["rooms"]) == 2
    was, now = (sorted(r[n]["area"] for r in out["rooms"]) for n in ("was", "now"))
    assert was == [15.8, 15.8] and now == [15.4, 16.2]
    assert sorted(r["now"]["wide"] for r in out["rooms"]) == [3.85, 4.05]
    assert by(out["areas"], "Built-up")["was"] == by(out["areas"], "Built-up")["now"] == 36.96
    assert not [r for r in out["amounts"] if r["what"] in ("Flooring", "Brick or block work")]
    names = {d["name"]: d["by"] for d in out["drawings"]}
    assert names["Floor plan"] == "made" and names["Floors above and below"] == "check"
    assert "Door and window list" in names and "Elevations" not in names
    assert any("sizes are renewed" in d["why"] for d in out["drawings"])


def test_a_thicker_wall_costs_floor_and_brings_brickwork(plan):
    _, state = plan
    wall = the_wall(state)
    out = effect(state, [{"op": "thick", "id": wall["id"], "thick": 0.2}],
                 rates={"floor": 1000, "walls": 5000}, tall=3)
    floor, walls = by(out["amounts"], "Flooring"), by(out["amounts"], "Brick")
    assert floor["now"] - floor["was"] == pytest.approx(-0.4, abs=0.011)
    # 0.1 more over 4.0 m, 3 m high, less a door of 0.9 x 2.1
    assert walls["now"] - walls["was"] == pytest.approx(0.1 * (4 * 3 - 0.9 * 2.1), abs=0.011)
    want = (floor["now"] - floor["was"]) * 1000 + (walls["now"] - walls["was"]) * 5000
    assert out["cost"]["by"] == pytest.approx(want, abs=0.1)
    assert "Flooring" not in out["cost"]["without"] and "Inside plaster" in out["cost"]["without"]


def test_no_rates_no_cost_and_no_plot_no_fsi(plan):
    _, state = plan
    out = effect(state, [{"op": "thick", "id": the_wall(state)["id"], "thick": 0.2}])
    assert out["cost"]["by"] is None and out["cost"]["rows"] == [] and out["site"] == []
    assert any("plot" in m for m in out["missing"])


def test_a_wider_window(plan):
    _, state = plan
    window = next(e for e in state["model"]["elements"] if e["kind"] == "window"
                  and abs(e["b"][0] - e["a"][0]) > 1)
    out = effect(state, [{"op": "width", "id": window["id"], "width": 1.5}])
    (room,) = out["rooms"]
    assert (room["was"]["glass"], room["now"]["glass"]) == (1.2, 1.5)
    assert sum(o["now"] - o["was"] for o in out["openings"]) == 0 and len(out["openings"]) == 2
    assert "Elevations" in {d["name"] for d in out["drawings"]}


def test_fsi_and_parking_of_a_plot(plan):
    _, state = plan
    out = effect(state, [{"op": "move", "id": the_wall(state)["id"], "by": 0.1}],
                 place="auda", zone="R1", use="house", road=9, plot=100, floors=2, others=10)
    fsi = by(out["site"], "FSI")
    assert fsi["was"] == fsi["now"] == pytest.approx((36.96 * 2 + 10) / 100, abs=0.001)
    assert fsi["limit"] > 0 and fsi["clause"] and by(out["site"], "Cars")["now"] == 0
    assert by(out["site"], "Ground")["was"] == pytest.approx(37.0, abs=0.05)


def test_new_trouble_and_trouble_put_right(plan):
    """A window made smaller breaks the rule on light; the other way round mends it."""
    _, state = plan
    window = next(e for e in state["model"]["elements"] if e["kind"] == "window"
                  and abs(e["b"][0] - e["a"][0]) > 1)
    site = {"place": "auda", "use": "house"}
    small = effect(state, [{"op": "width", "id": window["id"], "width": 0.4}], **site)
    big = effect(state, [{"op": "width", "id": window["id"], "width": 1.9}], **site)
    assert len(small["new"]) >= len(big["new"]) and len(big["solved"]) >= len(small["solved"])
    told = [f for f in small["new"] + big["solved"] if f["kind"] == "rule"]
    assert told and all(f["at"] and "CGDCR" in f["why"] or f["why"] for f in told)


def test_nothing_is_kept_and_making_it_gives_the_same(plan):
    _, state = plan
    kept = api._OPEN[state["token"]]
    items, model = dict(kept.items), kept.model
    steps = [{"op": "move", "id": the_wall(state)["id"], "by": 0.1}]
    out = effect(state, steps)
    assert kept.items == items and kept.model is model and kept.version == 0
    got = client.post("/api/edit/apply", data={"token": state["token"], "version": 0,
                                               "change": json.dumps(steps)}).json()
    assert got["step"] == out["step"] and got["drawn"]["gone"] == out["things"]["gone"]
    assert got["drawn"]["set"] == out["things"]["set"]


def test_what_cannot_be_done_says_why(plan):
    _, state = plan
    out = effect(state, [{"op": "move", "id": the_wall(state)["id"], "by": 50}])
    assert out["ok"] is False and out["refused"]
    for bad in ({"place": "moon"}, {"plot": -5}, {"floors": 900}, {"rates": {"floor": "x"}}):
        assert effect(state, [{"op": "move", "id": the_wall(state)["id"], "by": 0.1}],
                      **bad)["ok"] is False


def test_the_figures_of_a_project():
    s = impact.Site.read('{"plot":"120.5","floors":"3","rates":{"floor":"","walls":"5"}}')
    assert s.plot == 120.5 and s.floors == 3 and s.rates == (("walls", 5.0),)


def test_rooms_keep_the_number_that_is_written():
    from plan2cad import convert
    from plan2cad.site import rooms
    from tests.plans import flat, to_pdf
    truth = flat()
    found = convert.read(to_pdf(truth)[0], "p.pdf")
    names = {r.name: r for r in rooms.of(found).rooms}
    assert {"Toilet 1", "Toilet 2", "Bed room 1", "Bed room 2"} <= set(names)
    # In the drawing toilet 2 is the one of 1500 x 1885 at the top.
    assert abs(names["Toilet 2"].shape.area - 1.5 * 1.885) < 0.01
    assert names["Toilet 2"].shape.centroid.y > names["Toilet 1"].shape.centroid.y


def test_numbers_and_sizes_in_a_name():
    from plan2cad.site.rooms import _NUMBER
    told = {"BED ROOM 2": "2", "TOILET-1 (1.5 x 2.4)": "1", "BED ROOM 12": "12",
            "BED 3.0 x 4.0": "",
            "BED 3 x 4": "", "TOILET 5'-0\"": "", "KITCHEN": "", "BED ROOM 1500": ""}
    for text, want in told.items():
        found = _NUMBER.match(text)
        assert (found[1] if found else "") == want, text
