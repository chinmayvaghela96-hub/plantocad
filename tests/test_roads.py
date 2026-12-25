"""The road tool on the bundled Panjrapole junction and on invented ones. No network needed."""

import io
import json
import math
import shutil
import time
import urllib.error
import urllib.parse

import ezdxf
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import LineString, Point

from plan2cad.roads import api, design, drawing, improve, live, osm, streets, traffic
from plan2cad.server import app

client = TestClient(app)
PLACE = json.loads(api.SAMPLE.read_text("utf-8"))
OPTIONS = api.starting_options(PLACE)
needs_sumo = pytest.mark.skipif(not shutil.which("sumo"), reason="SUMO is not installed")


def cross(count=4, turn=0.0, **sizes):
    """Straight roads at equal angles, listed clockwise."""
    arms = []
    for n in range(count):
        a = math.radians(90 + turn) - 2 * math.pi * n / count
        arms.append({"name": f"Road {n}", "side": "North", "kind": "primary",
                     "path": [(d * math.cos(a), d * math.sin(a)) for d in range(15, 190, 10)],
                     "lanes_in": 2, "lanes_out": 2, "lane_width": 3.5, "median": 1.2,
                     "footpath": 2.0, "assumed": []} | sizes)
    return arms


def width(plan, arm, d):
    """Carriageway width of the finished road shape, measured across the arm."""
    line = arm.line
    cut = LineString([line.point(d, 40), line.point(d, -40)]).intersection(plan.road)
    return cut.length


@pytest.mark.parametrize("option", OPTIONS, ids=lambda o: o["name"])
def test_road_is_as_wide_as_typed(option):
    plan = design.layout(PLACE["arms"], option)
    for arm, given in zip(plan.arms, PLACE["arms"]):
        lanes = (given["lanes_in"] + given["lanes_out"]) * given["lane_width"] + given["median"]
        assert width(plan, arm, arm.line.drawn - 5) == pytest.approx(lanes, abs=0.02)
        wide = lanes + arm.extra * given["lane_width"]
        assert width(plan, arm, arm.stop + 1) == pytest.approx(wide, abs=0.05)


def test_corners_have_the_typed_radius():
    plan = design.layout(cross(), {"control": "signal", "corner": 12.0})
    arcs = []
    for ring in design.rings(plan.road):
        path = drawing.with_arcs(ring)
        for a, b in zip(path, path[1:] + path[:1]):
            if abs(a[2]) > 0.05:
                arcs.append(math.dist(a[:2], b[:2]) / 2 / math.sin(2 * math.atan(abs(a[2]))))
    assert len(arcs) == 4 and arcs == pytest.approx([12] * 4, abs=0.02)


@pytest.mark.parametrize("count", [3, 4, 5])
def test_stop_lines_are_right_behind_the_corners(count):
    for turn in range(0, 90, 7):
        plan = design.layout(cross(count, turn), {"control": "signal", "corner": 9.0})
        # Where the rounded corner ends, for roads of this width meeting at this angle.
        end = (7.6 + 9.0) / math.tan(math.pi / count)
        assert [a.mouth for a in plan.arms] == pytest.approx([end] * count, abs=0.15)


@pytest.mark.parametrize("option", OPTIONS, ids=lambda o: o["name"])
def test_stop_lines_on_real_bending_roads(option):
    plan = design.layout(PLACE["arms"], option)
    assert all(18 < a.stop < 40 for a in plan.arms), [a.stop for a in plan.arms]


def test_traffic_keeps_left():
    plan = design.layout(cross(), {"control": "signal"})
    north = plan.arms[0]  # traffic from the north drives south and turns left to the east
    assert design.movements(plan)[0] == [(1, "left"), (2, "straight"), (3, "right")]
    assert plan.arms[1].line.point(50)[0] > 40
    assert north.line.point(50, -3)[0] > 0  # incoming half lies on the east side


def test_right_turns_get_a_lane_when_they_have_their_own_green():
    plan = design.layout(cross(lanes_in=2), {"control": "signal", "phases": "opposite"})
    assert design.lane_turns(plan, 0) == [{"left", "straight"}, {"right"}]


def test_road_through_a_building_is_reported():
    plan = design.layout(cross(), {"control": "signal"})
    on_road = [(0, 60), (4, 60), (4, 64), (0, 64), (0, 60)]
    away = [(60, 60), (70, 60), (70, 70), (60, 70), (60, 60)]
    assert [c["outline"] for c in design.conflicts(plan, [on_road, away])] == [on_road]


def test_signal_time_follows_the_traffic():
    plan = design.layout(cross(), {"control": "signal"})
    counts = [{"car": n, "left": 20, "straight": 60, "right": 20} for n in (900, 200, 900, 200)]
    signal = traffic.program(plan, counts, {"phases": "each", "timing": "auto"})
    assert signal.greens[0] > 1.5 * signal.greens[1] and 60 <= signal.cycle <= 185
    equal = traffic.program(plan, counts, {"phases": "each", "timing": "equal", "cycle": 120})
    assert equal.cycle == 120 and len(set(equal.greens)) == 1
    flows = traffic.flows(plan, counts)
    assert sum(sum(v.values()) for v in flows.values()) == pytest.approx(2200)


@pytest.mark.parametrize("option", OPTIONS, ids=lambda o: o["name"])
def test_cad_drawing_sizes(option):
    plan = design.layout(PLACE["arms"], option)
    content = drawing.build(PLACE, option, plan, None, api.sample_traffic(PLACE), True)
    doc = ezdxf.read(io.StringIO(content.decode("utf-8")))
    assert doc.header["$INSUNITS"] == 6 and not doc.audit().errors
    dims = [d for d in doc.modelspace().query("DIMENSION") if d.dxf.text in ("", "<>")]
    sizes = [round(d.get_measurement(), 2) for d in dims if d.dimtype == 0]
    for arm in PLACE["arms"]:
        assert round(arm["lanes_out"] * arm["lane_width"], 2) in sizes
        assert arm["median"] in sizes
    assert sizes.count(design.ZEBRA) == len(PLACE["arms"])
    radii = [round(d.get_measurement(), 2) for d in dims if d.dimtype == 4]
    assert radii.count(option["corner"]) == 4
    text = " ".join(t.dxf.text for t in doc.modelspace().query("TEXT"))
    assert "NOT FOR CONSTRUCTION" in text and "INVENTED SAMPLE" in text
    notes = " ".join(t.text for t in doc.modelspace().query("MTEXT"))
    assert "OpenStreetMap" in notes and "not from a survey" in notes


def test_utm():
    # Greenwich equator corner of zone 31 and a point on the zone's middle line.
    zone, east, north = drawing.utm(0.0, 3.0)
    assert (zone, round(east), round(north)) == ("31N", 500000, 0)
    assert drawing.utm(23.02717, 72.5447)[0] == "43N"


def osm_data(ways, spots):
    """Raw map data from {node: (x, y) in metres} around 23 N, 72 E."""
    nodes = [{"type": "node", "id": n, "lat": 23 + y / 110750, "lon": 72 + x / 102530}
             for n, (x, y) in spots.items()]
    return {"elements": nodes + [
        {"type": "way", "id": i, "nodes": w, "tags": t} for i, (w, t) in enumerate(ways, 100)]}


def test_junction_from_the_map():
    spots = {1: (0, 0), 2: (0, 250), 3: (250, 0), 4: (0, -250), 5: (-250, 0)}
    main = {"highway": "primary", "name": "Main", "lanes": "4"}
    side = {"highway": "tertiary", "name": "Side"}
    place = osm.junction(23, 72, osm_data([([2, 1, 4], main), ([5, 1, 3], side)], spots))
    assert [a["side"] for a in place["arms"]].count("North") == 1 and len(place["arms"]) == 4
    assert {a["name"]: a["lanes_in"] for a in place["arms"]} == {"Main": 2, "Side": 1}
    known = next(a for a in place["arms"] if a["name"] == "Main")
    assert "lanes" not in known["assumed"] and "lane width" in known["assumed"]


def test_place_beside_a_junction_leads_to_it():
    spots = {1: (150, 0), 2: (150, 250), 3: (300, 0), 4: (150, -250), 5: (-100, 0)}
    data = osm_data([([2, 1, 4], {"highway": "primary"}), ([5, 1, 3], {"highway": "tertiary"})],
                    spots)
    place = osm.junction(23, 72, data)
    assert len(place["arms"]) == 4 and "150 m away" in place["warnings"][0]


def test_one_way_road_has_no_incoming_lanes():
    spots = {1: (0, 0), 2: (0, 250), 3: (250, 0), 4: (0, -250)}
    road = {"highway": "primary", "name": "Main"}
    out = {"highway": "primary", "name": "Exit", "oneway": "yes"}
    place = osm.junction(23, 72, osm_data([([2, 1, 4], road), ([1, 3], out)], spots))
    leaving = next(a for a in place["arms"] if a["name"] == "Exit")
    assert (leaving["lanes_in"], leaving["lanes_out"]) == (0, 3)
    assert "one-way: the east road" in place["warnings"][0]


def test_page_and_bad_requests():
    assert "Pick on the map" in client.get("/roads").text
    assert client.get("/api/roads/search", params={"q": "23.0271, 72.5447"}).json()[0]["lat"]
    data = client.get("/api/roads/sample").json()
    assert data["place"]["name"] == "Panjarapole Cross Roads" and len(data["options"]) == 3
    body = {"place": data["place"], "option": data["options"][2]}
    shown = client.post("/api/roads/layout", json=body)
    assert shown.status_code == 200 and shown.json()["conflicts"] == []
    body["option"]["corner"] = 900
    assert client.post("/api/roads/layout", json=body).status_code == 422
    empty = [dict.fromkeys(traffic.KINDS, 0)] * 4
    body = {"place": data["place"], "options": data["options"], "counts": empty}
    assert client.post("/api/roads/compare", json=body).status_code == 422
    assert client.get("/api/roads/compare/nothing").status_code == 404


def test_verdict_needs_a_clear_lead():
    def result(*runs, overloaded=False):
        return {"runs": list(runs), "delay": sum(runs) / len(runs), "overloaded": overloaded}

    assert traffic.verdict([result(60, 62, 61), result(30, 31, 29)]) == {"best": 1, "clear": True}
    assert not traffic.verdict([result(30, 33, 31), result(31, 30, 32)])["clear"]
    assert traffic.verdict([result(900, overloaded=True)])["best"] is None


@needs_sumo
def test_simulated_junctions(monkeypatch):
    monkeypatch.setattr(traffic, "COUNTED", 300)
    monkeypatch.setattr(traffic, "CLEAR", 200)
    monkeypatch.setattr(traffic, "FILM", 20)
    counts = [{"two_wheeler": 150, "car": 150, "left": 25, "straight": 50, "right": 25}] * 4
    jobs = []
    for arms, control in ((cross(), "signal"), (cross(3, 20), "none"), (cross(), "roundabout")):
        option = {"control": control, "phases": "opposite", "timing": "auto", "island": 10.0}
        jobs.append((design.layout(arms, option), counts[:len(arms)], option))
    for (plan, *_), result in zip(jobs, traffic.simulate(jobs, seeds=1)):
        assert not result["overloaded"] and 0 < result["delay"] < 80
        assert result["through"] == pytest.approx(result["wanted"], rel=0.25)
        # Every vehicle in the film drives on the road that is drawn.
        road = plan.road.buffer(1.0)
        seen = [v for f in result["film"]["frames"] for v in zip(f[2::5], f[3::5])]
        inside = [v for v in seen if Point(v).within(Point(0, 0).buffer(120))]
        assert len(inside) > 50 and all(road.contains(Point(v)) for v in inside)


@needs_sumo
def test_compare_through_the_server(monkeypatch):
    monkeypatch.setattr(traffic, "COUNTED", 120)
    monkeypatch.setattr(traffic, "CLEAR", 200)
    data = client.get("/api/roads/sample").json()
    counts = [{"car": 200}] * 4
    body = {"place": data["place"], "options": data["options"][1:2], "counts": counts}
    job = client.post("/api/roads/compare", json=body).json()["job"]
    assert client.post("/api/roads/compare", json=body).status_code == 409
    for _ in range(300):
        state = client.get(f"/api/roads/compare/{job}").json()
        if state["results"] or state["error"]:
            break
        time.sleep(0.2)
    assert state["error"] is None and state["verdict"] == {"best": 0, "clear": False}
    sheet = client.post("/api/roads/export", json={
        "place": data["place"], "option": data["options"][1], "counts": counts, "job": job})
    assert b"SIGNAL, " in sheet.content and b"SIMULATED" in sheet.content


def option_with(wide, **more):
    arms = [{"extra": 0, "free_left": False, "street": {"wide": wide, **more}}
            for _ in PLACE["arms"]]
    return api.Option(**{**OPTIONS[1], "arms": arms}).model_dump()


@pytest.mark.parametrize("wide", [6, 9, 12, 18, 24, 30, 45, 50])
def test_new_streets_keep_their_width(wide):
    option = streets.filled(cross(), option_with(wide))
    plan = design.layout(cross(), option)
    for arm in plan.arms:
        whole = arm.median + arm.lane_width * (arm.lanes_in + arm.lanes_out) + 2 * arm.footpath
        assert whole == pytest.approx(wide, abs=0.01)
        assert 2.5 <= arm.lane_width <= 3.75
    assert width(plan, plan.arms[0], 100) == pytest.approx(
        wide - 2 * plan.arms[0].footpath, abs=0.05)


def test_new_streets_on_one_way_roads_and_in_words():
    arm = cross(lanes_out=0)[0]
    wish = {"wide": 24, "use": "homes", "lanes": 0, "cycle": "auto", "parking": "auto"}
    got = streets.solve(arm, wish)
    assert (got["lanes_in"], got["lanes_out"], got["median"]) == (4, 0, 0)
    assert "4 lanes, one way" in streets.words({**got, "street": wish}, arm)


def test_new_streets_through_the_server():
    body = {"place": PLACE, "option": option_with(30)}
    shown = client.post("/api/roads/layout", json=body).json()
    assert all("2 lanes each way" in t for t in shown["streets"])
    assert ["1 lane less than today" in t for t in shown["streets"]] == [False, True] * 2
    for url in ("quantities", "model", "export"):
        assert client.post(f"/api/roads/{url}", json=body).status_code == 200
    body["option"] = option_with(9, lanes=3)
    got = client.post("/api/roads/layout", json=body)
    assert got.status_code == 422 and "does not fit" in got.json()["detail"]
    text = improve.changes(PLACE, OPTIONS[0], {
        "option": streets.filled(PLACE["arms"], option_with(30)), "land": 0, "houses": 0})
    assert any("Road A becomes a street 30 m wide" in t for t in text)


KEY = "test-key-123"


def tomtom(monkeypatch, code=None, shift=0.0):
    def reply(request, timeout):
        if code:
            raise urllib.error.HTTPError(request.full_url, code, "no", {}, None)
        lat, lon = map(float, urllib.parse.parse_qs(
            urllib.parse.urlsplit(request.full_url).query)["point"][0].split(","))
        shape = [{"latitude": lat + shift + d, "longitude": lon} for d in (-0.0002, 0.0002)]
        return io.BytesIO(json.dumps({"flowSegmentData": {
            "currentSpeed": 14, "freeFlowSpeed": 38, "currentTravelTime": 90,
            "freeFlowTravelTime": 33, "confidence": 0.9, "roadClosure": False,
            "coordinates": {"coordinate": shape}}}).encode())
    monkeypatch.setattr(live.urllib.request, "urlopen", reply)
    monkeypatch.setattr(live, "KEY", KEY)
    assert client.get("/api/roads/live").json() == {"ready": True}
    return client.post("/api/roads/live", json={"place": PLACE})


def test_without_a_key_the_speeds_are_not_offered(monkeypatch):
    monkeypatch.setattr(live, "KEY", "")
    assert client.get("/api/roads/live").json() == {"ready": False}
    got = client.post("/api/roads/live", json={"place": PLACE})
    assert got.status_code == 502 and "not switched on" in got.json()["detail"]


def test_live_speeds(monkeypatch):
    roads = tomtom(monkeypatch).json()["roads"]
    assert len(roads) == 4 and roads[0] == {
        "speed": 14, "free": 38, "lost": 162, "sure": 0.9, "closed": False}
    assert tomtom(monkeypatch, shift=0.01).json()["roads"] == [None] * 4  # another road
    assert tomtom(monkeypatch, 400).json()["roads"] == [None] * 4


def test_live_errors_never_show_the_key(monkeypatch):
    for code, text in ((403, "does not accept"), (429, "used up"), (500, "did not answer")):
        got = tomtom(monkeypatch, code)
        assert got.status_code == 502 and text in got.json()["detail"] and KEY not in got.text


def test_todays_junction_is_not_offered_as_a_new_design():
    today = {"control": "roundabout", "island": 8, "ring_lanes": 2, "greens": None,
             "arms": [{"extra": 0, "free_left": False}] * 4}
    assert improve._same({**today, "timing": "auto"}, today)
    assert not improve._same({**today, "ring_lanes": 3}, today)
    assert not improve._same({**today, "arms": [{"extra": 1, "free_left": False}] * 4}, today)
    signal = {**today, "control": "signal"}
    assert not improve._same(signal, signal)  # other green times are a design of their own
    assert improve._name(today, today) == "Roundabout"
    assert improve._name(signal, today) == "New signal"
