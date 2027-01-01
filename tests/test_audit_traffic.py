"""Hand examples and independent checks for the junction audit."""

import io
import json
import math
import random
import xml.etree.ElementTree as ET
from itertools import permutations
from types import SimpleNamespace

import numpy as np
import pytest
from openpyxl import load_workbook

from plan2cad.model import DrawingError
from plan2cad.roads import count, design, drawing, flow, improve, observe, osm, report, say, traffic


def cross(angle=0, n=4):
    roads = []
    for i in range(n):
        a = math.radians(angle + 90 - i * 360 / n)
        roads.append({"name": chr(65 + i), "side": "North", "lanes_in": 2, "lanes_out": 2,
                      "lane_width": 3.5, "median": 1.2, "footpath": 2,
                      "path": [(r * math.cos(a), r * math.sin(a)) for r in (15, 190)]})
    return roads


def test_duration_and_extrapolated_crossings(monkeypatch):
    # 25 frames at 5 Hz cover [0,5), even though the last frame starts at 4.8 s.
    picture = np.zeros((200, 200, 3), np.uint8)
    film = SimpleNamespace(first=picture, wide=200, high=200, rate=5, seconds=5,
                           pictures=lambda: ((i / 5, lambda: (True, picture))
                                             for i in range(1, 25)))
    monkeypatch.setattr(count, "vehicles", lambda *_: (np.empty((0, 4)), np.empty((0, 5))))
    monkeypatch.setattr(count, "events", lambda *_: [(t, 0, 1, 0.5, SimpleNamespace(kind=2))
                                                    for t in (-0.1, 0, 4.9, 5.1)])
    got = count.watch(film, [count.Gate((0, 0.5), (1, 0.5), (0, 1))], lambda *_: None,
                      view="side")
    assert got["seconds"] == 5
    assert [e[0] for e in got["found"]] == [0, 4.9]
    assert count.hourly(got, [0], [["right"]], 1)["counts"][0]["car"] == 1440


def test_short_film_cannot_silently_clip_the_rate():
    # 10 cars in 5 seconds is 7200/h, above the API's 6000 per class.
    got = {"seconds": 5, "found": [(0, 0, 1, 0.5, SimpleNamespace(kind=2))] * 10,
           "slits": [SimpleNamespace(pages=1)], "moved": 0}
    result = count.hourly(got, [0], [["right"]], 1)
    assert any("7200" in note and "6000" in note for note in result["notes"])


@pytest.mark.parametrize("seconds", [0, -1, math.nan, math.inf, "bad"])
def test_bad_span(seconds):
    with pytest.raises(DrawingError):
        count.hourly({"seconds": seconds, "found": [], "slits": [], "moved": 0}, [], [], 1)


def test_expired_tracks_are_not_reused_after_a_gap():
    follower = count.Follower()
    for t in (0, 0.2, 0.4, 0.6, 0.8, 4):
        follower.add(t, np.array([[10, 10, 5, 5]]), np.array([[0, 0, 1, 0, 0]]))
    assert follower.live[0].hits == 1 and follower.done[0].hits == 5


def test_pair_large_cost():
    # Only the first column is allowed, regardless of the units of cost.
    assert count.pair(np.array([[1.5e6, 3e6]]), 2e6) == [(0, 0)]


def test_no_samples_no_crossings():
    assert count.crossings([], []) == []


@pytest.mark.parametrize("gate", [count.Gate((0, 0), (0, 0), (0, 1)),
                                  count.Gate((0, 0), (1, 0), (1, 0))])
def test_direction_must_define_an_inside(gate):
    with pytest.raises(DrawingError):
        count.crossings([(0, 0, -1, 1), (1, 0, 1, 1)], [gate])


def test_slow_camera_sees_motion():
    # 5 m in half a second is 10 m/s even if no second frame fits inside 0.45 s.
    p = np.array([[0, 0, 0, 2], [0.5, 3, 4, 2], [1, 6, 8, 2]])
    assert observe._speeds(p, p[:, 1:3]) == pytest.approx([10, 10, 10])


def test_hidden_wait_needs_stationary_samples_on_both_sides():
    group = observe.Approach()
    group.paths = [np.array([[0, 10, 5, 0], [4, 1, 0, 1]])]
    assert list(observe.looks(group, 0, 4)[0]) == [0, 0]


def test_complete_time_bins_only():
    group = observe.Approach()
    group.crossed = [(10, 2, None)]
    # At 10 s the second bucket begins. It has only one second of exposure.
    assert observe.period([group], 0, 11)[0]["rush"] == 0


def test_partial_five_minutes():
    assert observe.slots([observe.Approach()], 299.5) == []


def test_no_lost_movement_when_shares_are_small(tmp_path):
    plan = design.layout(cross(), {"control": "none"})
    traffic._demand(plan, [{"car": 1}, {}, {}, {}], tmp_path)
    flows = ET.parse(tmp_path / "demand.rou.xml").findall("flow")
    # One car per hour across three valid choices must still total one per hour.
    rates = [float(f.get("period")[4:-1]) for f in flows]
    assert len(rates) == 3 and sum(rates) * 3600 == pytest.approx(1)


@pytest.mark.parametrize("value", [-1, math.inf, math.nan, "bad", 1e308])
def test_invalid_demand(value):
    plan = design.layout(cross(), {"control": "signal"})
    with pytest.raises(DrawingError):
        traffic.flows(plan, [{"car": value}, {}, {}, {}])


def test_closed_arm_does_not_make_traffic_disappear():
    plan = design.layout(cross(), {"control": "none", "arms": [{"lanes_in": 0}, {}, {}, {}]})
    with pytest.raises(DrawingError):
        traffic.flows(plan, [{"car": 10}, {}, {}, {}])


def test_wrong_number_of_greens():
    plan = design.layout(cross(), {"control": "signal"})
    with pytest.raises(DrawingError):
        traffic.program(plan, [{}] * 4, {"greens": [29]})


def test_webster_minimums_fit_feasible_budget():
    plan = design.layout(cross(), {"control": "signal"})
    # One saturated movement sets the 180 s ceiling. Four clearances cost 20 s.
    signal = traffic.program(plan, [{"car": 5000, "right": 1}, {}, {}, {}], {"timing": "auto"})
    assert signal.cycle == 180 and signal.greens == [115, 15, 15, 15]


def test_five_arm_opposites_must_not_cross():
    option = {"control": "signal", "phases": "opposite"}
    plan = design.layout(cross(n=5), option)
    signal = traffic.program(plan, [{"car": 50}] * 5, option)
    # On a pentagon, A->D and C->E have alternating endpoints. Their chords intersect.
    assert not any((0, "straight") in g and (2, "straight") in g for g in signal.groups)


def test_walk_controls_left_turns_too(tmp_path, monkeypatch):
    option = {"control": "signal", "walk": 20, "arms": [{"free_left": True}, {}, {}, {}]}
    plan = design.layout(cross(), option)
    signal = traffic.program(plan, [{"car": 50}] * 4, option)
    monkeypatch.setattr(traffic, "tool", lambda name: name)
    monkeypatch.setattr(traffic, "_run", lambda *_: None)
    traffic._network(plan, signal, tmp_path)
    links = ET.parse(tmp_path / "c.con.xml").findall("connection")
    phases = ET.parse(tmp_path / "t.tll.xml").findall("tlLogic/phase")
    assert len(phases[-1].get("state")) == len(links)
    assert set(phases[-1].get("state")) == {"r"}


def test_summary_totals_and_percentiles():
    plan = design.layout(cross(), {"control": "signal"})
    # One pass on each of four roads in three quarter-hour runs = 16/3 per hour.
    # Of 10 readings, 9 zero and 1 at 100, linear p95 is halfway from 0 to 100
    # less 5% of that interval, i.e. 55, as in the video.
    runs = [{"delays": {i: [10] for i in range(4)}, "through": dict.fromkeys(range(4), int(n == 0)),
             "queues": {i: [0] * 9 + [100] for i in range(4)}, "stuck": 0, "rush": {},
             "standing": {i: [0] for i in range(4)}, "crashes": 0, "teleports": 0}
            for n in range(3)]
    r = traffic._summary(plan, None, runs)
    assert (r["through"], r["queue"]) == (5, 55)


def test_zero_metre_view_is_not_unlimited(tmp_path):
    (tmp_path / "net.xml").write_text('<net><lane id="i0_0" length="100"/></net>')
    (tmp_path / "seen.xml").write_text(
        '<fcd><timestep time="240"><vehicle lane="i0_0" pos="90" speed="0"/></timestep></fcd>')
    assert traffic._queues(tmp_path, [0])[1][0] == [0]


def test_stream_rounding_conserves_vehicles():
    plan = design.layout(cross(), {"control": "none"})
    streams = flow.bands(plan, [{"car": 2}, {}, {}, {}])
    assert sum(b["vehicles"] for b in streams) == 2


def test_designs_differ_by_number_of_lanes():
    one = {"control": "none", "arms": [{"extra": 1}]}
    assert not improve._same(one, {**one, "arms": [{"extra": 2}]})


def test_land_and_overload_claims():
    option = {"control": "none", "arms": [{"extra": 0, "free_left": False}] * 4}
    place = {"arms": cross()}
    changed = improve.changes(place, option, {"option": option, "land": 10, "houses": 0})
    assert "10 m²" in " ".join(changed)


def test_overload_does_not_prove_net_growth():
    # A backlog left after clearance can flag overload despite equal flow in the count window.
    result = {"overloaded": True, "through": 40, "wanted": 40, "arms": []}
    plan = design.layout(cross(), {"control": "none"})
    notes = improve.flaws({"arms": cross()}, {"control": "none"}, plan, [{}] * 4, result)
    assert notes and "keep growing" not in notes[0]


def test_circular_kerb_survives_as_a_circle():
    points = [(5 * math.cos(i * math.pi / 8), 5 * math.sin(i * math.pi / 8)) for i in range(17)]
    arcs = drawing.with_arcs(points)
    assert len(arcs) >= 2
    assert sum(4 * math.atan(p[2]) for p in arcs) == pytest.approx(2 * math.pi)


def test_zone_at_date_line():
    assert drawing.utm(0, 180)[0] == "60N"


def test_map_cache_key(monkeypatch):
    # Two centres about 4.4 m apart have distinct six-place request coordinates.
    monkeypatch.setattr(osm, "_CACHE", osm.OrderedDict())
    monkeypatch.setattr(osm, "_request", lambda url, data, timeout:
                        {"elements": [{"type": "way", "tags": {"highway": "primary"}}],
                         "request": data})
    assert osm.fetch(23, 72)["request"] != osm.fetch(23.00004, 72)["request"]


@pytest.mark.parametrize("text,want", [("6'6\"", 1.98), ("૬,૫ m", 6.5), ("२.५ m", 2.5),
                                       (".5 m", 0.5), ("-2 m", None)])
def test_road_size_spellings(text, want):
    result = say.understand(f"footpath {text} on road B", {"arms": cross()}, {"control": "none"})
    if want is None:
        assert result["option"] is None
    else:
        assert result["option"] and result["option"]["arms"][1]["footpath"] == pytest.approx(
            want, abs=0.005)


def test_translated_arc():
    # A quarter circle at survey coordinates has exactly the same bulge as at the origin.
    p = [(1e6 + math.cos(n * math.pi / 32), 1e6 + math.sin(n * math.pi / 32)) for n in range(17)]
    arc = drawing.with_arcs(p)
    assert len(arc) == 2 and arc[0][2] == pytest.approx(math.sqrt(2) - 1, abs=1e-6)


def test_resample_fractional_step():
    assert osm._resample([(0, 0), (10, 0)], (0, 0), 1, 2.5)[-1] == pytest.approx((8.5, 0))


def test_asymmetric_lane_directions():
    nodes = [{"type": "node", "id": i, "lat": y, "lon": x}
             for i, (x, y) in enumerate([(0, 0), (0, .002), (0, -.002), (.002, 0)])]
    main = {"highway": "primary", "lanes": "3", "lanes:forward": "2", "lanes:backward": "1"}
    nodes += [{"type": "way", "id": 10, "nodes": [1, 0, 2], "tags": main},
              {"type": "way", "id": 11, "nodes": [0, 3], "tags": {"highway": "primary"}}]
    place = osm.junction(0, 0, {"elements": nodes})
    lanes = {a["side"]: (a["lanes_in"], a["lanes_out"]) for a in place["arms"]}
    assert lanes["North"] == (2, 1) and lanes["South"] == (1, 2)


def test_explicit_empty_map_stays_offline(monkeypatch):
    monkeypatch.setattr(osm, "fetch", lambda *_: pytest.fail("tried network"))
    with pytest.raises(DrawingError):
        osm.junction(0, 0, {})


def test_workbook_measured_throughput_and_labels():
    result = {"signal": None, "delay": 10, "runs": [10], "overloaded": False,
              "through": 104, "wanted": 100, "arms": [], "queue": 10}
    wb = load_workbook(io.BytesIO(flow.workbook({"arms": [], "name": "Test"},
                       [{"control": "none"}], [result], [], "Entered")))
    rows = dict(wb["Designs compared"].values)
    assert rows["Vehicles that get through, an hour"] == 104
    assert any("95" in str(k) for k in rows)


def test_through_is_not_capped_in_report():
    # Four extra vehicles in the exit rate can come from the warm-up.
    assert report._through({"through": 104, "wanted": 100}) == "104"


def test_pdf_table_and_walk(monkeypatch):
    # Old conflict A disappears, new conflict B appears. The new count is one, not zero.
    place = {"arms": cross(), "buildings": [], "name": "Cross"}
    base = {"control": "signal", "name": "Signal", "corner": 9}
    signal = {"groups": [[{"arm": 0, "turn": "straight"}]], "greens": [15.5], "walk": 20}
    r = {"arms": [], "signal": signal, "queue": 10, "through": 104, "wanted": 100, "delay": 10,
         "overloaded": False, "runs": [10]}
    tables = []
    monkeypatch.setattr(report, "_table", lambda page, x, y, widths, rows, *args:
                        tables.extend(rows) or y)
    monkeypatch.setattr(report, "_drawing", lambda *_: None)
    monkeypatch.setattr(design, "conflicts", lambda plan, _: [{"outline": [(0, plan.corner)]}])
    monkeypatch.setattr(report.boq, "of_junction", lambda *_: {"parts": [], "not_in": ""})
    report.build(place, [base, {**base, "corner": 10}], [r, r], [], [[], []],
                 [dict.fromkeys(traffic.KINDS, 10)] * 4, 1, False)
    assert ["New buildings touched on the map", "0", "1"] in tables
    assert any("walk" in row[0].lower() and row[1] == "20" for row in tables)
    assert any(row[1] == "15.5" for row in tables)


def test_dxf_signal_table(monkeypatch):
    place = {"arms": cross(), "name": "Cross", "lat": 23, "lon": 72}
    option = {"control": "signal"}
    signal = {"groups": [[{"arm": 0, "turn": "straight"}]], "greens": [15.5], "walk": 20,
              "cycle": 42.5}
    tables = []
    monkeypatch.setattr(drawing, "_table", lambda pen, title, rows, x, y: tables.extend(rows) or y)
    drawing.build(place | {"buildings": []}, option, design.layout(place["arms"], option),
                  {"signal": signal, "arms": []}, None)
    assert any("WALK" in row[1] and row[-1] == "20" for row in tables)
    assert any(row[-1] == "15.5" for row in tables)


def test_open_building_has_four_corners():
    import ezdxf

    house = [(20, 50), (30, 50), (30, 60), (20, 60)]
    place = {"arms": cross(), "name": "Cross", "lat": 23, "lon": 72, "buildings": [house]}
    option = {"control": "none"}
    doc = ezdxf.read(io.StringIO(drawing.build(
        place, option, design.layout(place["arms"], option), None, None).decode()))
    assert len(doc.modelspace().query('LWPOLYLINE[layer=="R-BUILDING"]')[0]) == 4


def test_time_claim_in_workbook():
    g = observe.Approach()
    seen = {"arms": [0], "seconds": 5, "roads": observe.period([g], 0, 5), "scaled": False,
            "slots": [], "pairs": []}
    wb = load_workbook(io.BytesIO(flow.workbook({"name": "A", "arms": cross()}, [], [], [],
                                               "Seen", seen)))
    assert "19 times out of 20" not in wb["Counted"]["A4"].value
    assert "5 km/h" not in wb["Queues and waiting"]["A4"].value


def test_undetected_slip_in_pedestrian_check():
    from plan2cad.roads import access

    option = {"control": "signal", "arms": [{"free_left": True}, {}, {}, {}]}
    plan = design.layout(cross(), option)
    row = access.walking(plan, traffic.program(plan, [{}] * 4, option))[0]
    assert not row["slip"] or "nobody drives" not in access.words(row, "signal")


def test_summary_cycle_retains_fractional_seconds():
    plan = design.layout(cross(), {"control": "signal"})
    signal = traffic.program(plan, [{}] * 4, {"greens": [15.5, 15, 15, 15]})
    run = {"delays": dict.fromkeys(range(4), []), "through": dict.fromkeys(range(4), 0),
           "queues": dict.fromkeys(range(4), [0]), "standing": dict.fromkeys(range(4), [0]),
           "stuck": 0, "rush": {}, "crashes": 0, "teleports": 0}
    assert traffic._summary(plan, signal, [run])["signal"]["cycle"] == 80.5


def test_repeated_map_nodes_terminate(monkeypatch):
    # Two coincident points connected by a zero-length segment cannot add distance.
    # Bound the old walk so that a loop fails promptly.
    original = math.dist
    calls = 0

    def finite_walk(a, b):
        nonlocal calls
        calls += 1
        assert calls < 100
        return original(a, b)

    monkeypatch.setattr(osm.math, "dist", finite_walk)
    w = {"kind": "primary"}
    graph = SimpleNamespace(roads=[], at={0: (0, 0), 1: (2, 0), 2: (2, 0), 3: (0, 50), 4: (50, 0)},
                            links={0: [(1, w, ""), (3, w, ""), (4, w, "")],
                                   1: [(2, w, ""), (0, w, "")], 2: [(1, w, "")]})
    assert osm._centre(graph)[1] == {0}


def test_roundabout_always_runs_clockwise(tmp_path, monkeypatch):
    roads = cross(17)
    for road in roads:
        road["path"] = [(-x, y) for x, y in road["path"]]
    plan = design.layout(roads, {"control": "roundabout"})
    monkeypatch.setattr(traffic, "tool", lambda name: name)
    monkeypatch.setattr(traffic, "_run", lambda *_: None)
    traffic._network(plan, None, tmp_path)
    ring = ET.parse(tmp_path / "e.edg.xml").find("roundabout")
    # Reflection reverses the arm order, not the side of the road we drive on.
    edges = ET.parse(tmp_path / "e.edg.xml").findall("edge")
    arcs = {e.get("from"): e.get("to") for e in edges if e.get("id") in ring.get("edges").split()}
    assert arcs == {f"J{i}": f"J{(i - 1) % 4}" for i in range(4)}


def test_prewarm_is_excluded(tmp_path):
    (tmp_path / "net.xml").write_text('<net><lane id="i0_0" length="100"/></net>')
    (tmp_path / "seen.xml").write_text(
        '<fcd><timestep time="239"/><timestep time="240"/><timestep time="1140"/></fcd>')
    assert traffic._queues(tmp_path)[0][0] == [0]


def test_incidents_are_visible_even_in_one_seed():
    plan = design.layout(cross(), {"control": "none"})
    run = {"delays": dict.fromkeys(range(4), []), "through": dict.fromkeys(range(4), 0),
           "queues": dict.fromkeys(range(4), [0]), "standing": dict.fromkeys(range(4), [0]),
           "stuck": 0, "rush": {}, "crashes": 0, "teleports": 0}
    runs = [run, run, run | {"crashes": 1, "teleports": 1}]
    assert all(v > 0 for v in traffic._summary(plan, None, runs)["problems"].values())


def test_signal_typing_cannot_promise_a_shorter_cycle():
    plan = design.layout(cross(), {"control": "signal"})
    # 4 phases of at least 15 s each, plus 5 s clearance each, cannot fit in 40 s.
    with pytest.raises(DrawingError):
        traffic.program(plan, [{}] * 4, {"cycle": 40})


def test_integer_cycle_with_three_equal_greens():
    plan = design.layout(cross(n=3), {"control": "signal"})
    result = traffic.program(plan, [{}] * 3, {"cycle": 100})
    assert result.cycle == pytest.approx(100)


def test_no_lost_observation_precision():
    # One recorded car in 5.04 seconds is 714.2857/h, not 720/h.
    way = SimpleNamespace(kind=2)
    got = dict(seconds=5.04, found=[(2, 0, 1, 0.5, way)], ways=[], gates=[None])
    seen = observe.whole(got, [["right"]], None)
    wb = load_workbook(io.BytesIO(flow.workbook({"name": "A", "arms": cross()}, [], [], [],
                                               "Seen", seen | {"arms": [0]})))
    assert wb["Counted"]["J6"].value == seen["roads"][0]["hour"] == 714


def test_hourly_classes_match_the_observed_total():
    # Three different kinds in 40 minutes give 4.5/h, rounded once to 4.
    found = [(0, 0, 1, 0.5, SimpleNamespace(kind=k)) for k in range(3)]
    got = dict(seconds=2400, found=found, slits=[SimpleNamespace(pages=1)], moved=0)
    one = count.hourly(got, [0], [["right"]], 1)["counts"][0]
    assert sum(one[k] for k in traffic.KINDS) == 4


def test_zero_duration_cannot_be_measured():
    with pytest.raises(DrawingError):
        observe.period([observe.Approach()], 0, 0)


def test_malformed_offline_map():
    with pytest.raises(DrawingError):
        osm.junction(0, 0, {"elements": [{"type": "node", "id": 1}]})


def test_missing_lane_direction_is_the_balance():
    nodes = [{"type": "node", "id": i, "lat": y, "lon": x}
             for i, (x, y) in enumerate([(0, 0), (0, .002), (0, -.002), (.002, 0)])]
    main = {"highway": "primary", "lanes": "3", "lanes:forward": "1"}
    nodes += [{"type": "way", "id": 10, "nodes": [1, 0, 2], "tags": main},
              {"type": "way", "id": 11, "nodes": [0, 3], "tags": {"highway": "primary"}}]
    place = osm.junction(0, 0, {"elements": nodes})
    north = next(a for a in place["arms"] if a["side"] == "North")
    assert (north["lanes_in"], north["lanes_out"]) == (1, 2)


def test_resample_keeps_exact_last_station():
    points = osm._resample([(0, 0), (44, 0)], (0, 0), 14)
    assert len(points) == 4 and points[-1] == pytest.approx((44, 0))


def test_short_walking_phase_is_not_a_guarantee():
    option = {"control": "signal", "walk": 1.5, "phases": "each",
              "arms": [{"extra": 0, "free_left": True}] * 4}
    notes = improve.changes({"arms": cross()}, option, {"option": option, "land": 0, "houses": 0})
    text = " ".join(notes)
    assert "1.5" in text and "can walk over every road" not in text
    assert "without waiting" not in text


def test_slip_conflict_at_destination():
    from plan2cad.roads import access

    option = {"control": "signal", "arms": [{"free_left": True}, {}, {}, {}]}
    plan = design.layout(cross(), option)
    row = access.walking(plan, traffic.program(plan, [{}] * 4, option))[1]
    assert row["slip"]
    assert "nobody drives" not in access.words(row, "signal")


def test_video_source_in_api():
    from plan2cad.roads import api

    assert "0 minutes" not in api._source(False, {"seconds": 5}, 0, 0)


def test_foot_inch_hyphen():
    got = say.understand("footpath 6'-6\" on road B", {"arms": cross()}, {"control": "none"})
    assert got["option"] and got["option"]["arms"][1]["footpath"] == pytest.approx(1.98, abs=.005)



def test_watch_already_timed_frames_without_fps(monkeypatch):
    # Like the existing Drone fixture, the source gives a duration and timestamps.
    picture = np.zeros((200, 200, 3), np.uint8)
    film = SimpleNamespace(first=picture, wide=200, high=200, seconds=8,
                           pictures=lambda: ((i / 10, lambda: (True, picture))
                                             for i in range(80)))
    monkeypatch.setattr(count, "vehicles", lambda *_: (np.empty((0, 4)), np.empty((0, 5))))
    got = count.watch(film, [count.Gate((0, 0.5), (1, 0.5), (0, 1))], lambda *_: None,
                      view="side")
    assert got["seconds"] == 8


def test_incoming_gate_without_direction_on_empty_video(monkeypatch):
    picture = np.zeros((200, 200, 3), np.uint8)
    film = SimpleNamespace(first=picture, wide=200, high=200, rate=5, seconds=5,
                           pictures=lambda: ((i / 5, lambda: (True, picture))
                                             for i in range(1, 25)))
    monkeypatch.setattr(count, "vehicles", lambda *_: (np.empty((0, 4)), np.empty((0, 5))))
    with pytest.raises(DrawingError):
        count.watch(film, [count.Gate((0, 0.5), (1, 0.5), (1, 0))], lambda *_: None,
                    view="side")


def test_invalid_turn_table():
    got = dict(seconds=10, found=[], slits=[SimpleNamespace(pages=1)], moved=0)
    with pytest.raises(DrawingError):
        count.hourly(got, [0], [[]], 1)



def test_turn_pcu_total():
    plan = design.layout(cross(), {"control": "none"})
    # 4 cars in three equal streams still represent 4 PCU/h.
    bands = flow.bands(plan, [{"car": 4}, {}, {}, {}])
    assert sum(b["pcu"] for b in bands) == pytest.approx(4)


def test_mirrored_bands_keep_left_near_kerb():
    roads = cross()
    for road in roads:
        road["path"] = [(-x, y) for x, y in road["path"]]
    plan = design.layout(roads, {"control": "none"})
    streams = flow.bands(plan, [{"car": 300}] * 4)
    # From north, driving south, the outside (left turn) lane is furthest east.
    east = {s["turn"]: s["path"][0][0] for s in streams if s["from"] == 0}
    assert east["left"] > east["straight"] > east["right"] > 0


def test_signal_without_pedestrian_observations_is_unknown():
    assert "never" not in report._on_foot({"signal": {"cycle": 120}})


def test_workbook_does_not_drop_fractional_demand():
    inputs = [dict.fromkeys(traffic.KINDS, .4) | {"left": 20, "straight": 60, "right": 20}]
    wb = load_workbook(io.BytesIO(flow.workbook({"name": "A", "arms": cross()[:1]}, [], [],
                                               inputs, "Entered")))
    assert sum(c.value for c in wb["Traffic used"][5][1:6]) == pytest.approx(2)


def test_one_left_turn_is_not_an_exclusive_green():
    # With both lanes reserved for different turns, all left-turn demand can bypass
    # its signal. A mixed single lane cannot bypass the waiting car at its head.
    option = {"control": "signal", "timing": "auto",
              "arms": [{"lanes_in": 1, "free_left": True}, {}, {}, {}]}
    plan = design.layout(cross(), option)
    counts = [{"car": 1800, "left": 99, "straight": 1}, {}, {}, {}]
    signal = traffic.program(plan, counts, option)
    assert signal.load >= 1800 / (525 * 3.5)


def test_damage_to_film_is_not_zero_traffic(monkeypatch):
    picture = np.zeros((200, 200, 3), np.uint8)
    film = SimpleNamespace(first=picture, wide=200, high=200, rate=5, seconds=5,
                           pictures=lambda: ((i / 5, lambda: (False, None)) for i in range(1, 25)))
    monkeypatch.setattr(count, "vehicles", lambda *_: (np.empty((0, 4)), np.empty((0, 5))))
    with pytest.raises(DrawingError):
        count.watch(film, [count.Gate((0, 0.5), (1, 0.5), (0, 1))], lambda *_: None,
                    view="side")


def test_no_confident_comparison_without_runs():
    missing = {"overloaded": False, "delay": 10, "runs": []}
    assert not traffic.verdict([missing, missing | {"delay": 50}])["clear"]


def test_bad_coordinates_stay_offline(monkeypatch):
    monkeypatch.setattr(osm, "_request", lambda *_args, **_kwargs: pytest.fail("tried network"))
    with pytest.raises(DrawingError):
        osm.search("91.0, 72.0")


def test_invalid_lanes_are_not_certified_as_one_lane():
    assert osm._lanes({"tags": {"lanes": "-1"}}, False) is None


def test_mutating_returned_map_does_not_alter_cache(monkeypatch):
    monkeypatch.setattr(osm, "_CACHE", osm.OrderedDict())
    monkeypatch.setattr(osm, "_request", lambda *_args, **_kwargs:
                        {"elements": [{"type": "way", "tags": {"highway": "primary"}}]})
    osm.fetch(23, 72)["elements"].clear()
    assert osm.fetch(23, 72)["elements"]



def test_random_pair_and_overlap_against_enumeration():
    rng = random.Random(271)
    for _ in range(45):
        n, m = rng.randint(1, 4), rng.randint(1, 4)
        scale = rng.choice([1.0, 1e7])
        cost = np.array([[scale * rng.random() for _ in range(m)] for _ in range(n)])
        limit = 0.7 * scale
        # Every unmatched row pays the threshold, including surplus rows.
        best = min(sum(cost[i, j] if j < m else limit for i, j in enumerate(p))
                   for p in permutations(range(m + n), n))
        got = count.pair(cost, limit)
        assert sum(cost[i, j] for i, j in got) + limit * (n - len(got)) == pytest.approx(best)
        boxes = np.array([[rng.randrange(-3, 4), rng.randrange(-3, 4), 2 * rng.randint(1, 6),
                           2 * rng.randint(1, 6)] for _ in range(2)])
        cells = [{(i, j) for i in range(x - w // 2, x + w // 2)
                  for j in range(y - h // 2, y + h // 2)} for x, y, w, h in boxes]
        assert count.overlap(boxes[:1], boxes[1:])[0, 0] == pytest.approx(
            len(cells[0] & cells[1]) / len(cells[0] | cells[1]))


def test_random_gate_crossings_and_reversals():
    rng = random.Random(601)
    for _ in range(80):
        t, u = rng.uniform(.2, .8), rng.uniform(.05, .95)
        angle = rng.random() * math.tau
        scale = rng.choice([2, 100, 10000])
        origin = rng.choice([0, 1e6])
        dx = np.array([math.cos(angle), math.sin(angle)]) * scale
        dy = np.array([-dx[1], dx[0]]) * rng.choice([-1, 1])
        start = np.array([origin, origin])
        hit = start + u * dx
        path = [(0, *(hit - t * dy), scale / 10), (1, *(hit + (1 - t) * dy), scale / 10)]
        for a, b, part in [(start, start + dx, u), (start + dx, start, 1 - u)]:
            event, = count.crossings(path, [count.Gate(a, b, dy)])
            assert event == pytest.approx((t, 0, 1, part), abs=1e-8)


def test_random_counts_turns_and_pairs():
    rng = random.Random(42)
    turns = [["right", "left", "straight", "right"][i:] +
             ["right", "left", "straight", "right"][:i] for i in range(4)]
    found, trips = [], []
    for i in range(150):
        a, b = rng.sample(range(4), 2)
        way = SimpleNamespace(kind=rng.randrange(5))
        trips.append((a, b, way.kind))
        found.extend([(i, a, 1, .5, way), (i + .5, b, -1, .5, way)])
    seen = count.tally(found, turns)
    assert seen["in"] == seen["out"] == len(trips)
    paired = observe.pairs(found, 4)
    for i, road in enumerate(seen["roads"]):
        assert road["followed"] == sum(a == i for a, _, _ in trips)
        for name, total in road["turns"].items():
            assert total == sum(a == i and turns[a][b] == name for a, b, _ in trips)
        for j in range(4):
            for k in range(5):
                assert paired[i][j][k] == trips.count((i, j, k))


def test_random_signal_overlap_by_seconds():
    rng = random.Random(43)
    for _ in range(60):
        cycle = rng.randint(60, 180)
        roads = [{"start": rng.randrange(cycle), "green": rng.randrange(1, cycle)}
                 for _ in range(4)]
        slots = [{(r["start"] + t) % cycle for t in range(r["green"])} for r in roads]
        common = [(i, j) for i in range(4) for j in range(i + 1, 4)
                  if 2 * len(slots[i] & slots[j]) > min(len(slots[i]), len(slots[j]))]
        assert observe.together({"cycle": cycle, "roads": roads}) == common


def test_random_demand_pcu_and_left_paths():
    rng = random.Random(93)
    # Fixed weights to check unit conversions, not a validation of local vehicle factors.
    weights = [.5, .9, 1, 2.5, 2.5]
    for angle in [0, 37, 177]:
        plan = design.layout(cross(angle), {"control": "signal"})
        for _ in range(9):
            inputs = [dict(zip(traffic.KINDS, rng.choices(range(6001), k=5))) |
                      {"left": rng.randint(1, 100), "straight": 54, "right": 24} for _ in range(4)]
            streams = flow.bands(plan, inputs)
            demand = traffic.flows(plan, inputs)
            for i, row in enumerate(inputs):
                for k in traffic.KINDS:
                    assert sum(v[k] for (a, _), v in demand.items() if a == i) == pytest.approx(
                        row[k])
                mine = [b for b in streams if b["from"] == i]
                assert sum(b["vehicles"] for b in mine) == sum(row[k] for k in traffic.KINDS)
                assert sum(b["pcu"] for b in mine) == pytest.approx(
                    sum(w * row[k] for k, w in zip(traffic.KINDS, weights)))
                assert all(0 < b["width"] <= 12.000001 for b in mine)
        path = traffic._left_path(plan, 0, 1, 0, 0)
        points = [tuple(map(float, p.split(","))) for p in path.split('"')[1].split()]
        # Equal chords and a 90 degree left sweep about the intersection of the normals.
        chords = [math.dist(a, b) for a, b in zip(points[1:-2], points[2:-1])]
        assert max(chords) - min(chords) < .003
        a, b = np.subtract(points[1], points[0]), np.subtract(points[-1], points[-2])
        assert a[0] * b[1] > a[1] * b[0]


def test_signal_load_by_explicit_lane_splits():
    rng = random.Random(117)
    plan = design.layout(cross(), {"control": "signal"})
    # Lane 1 takes all left turns, lane 2 all right turns. Try each possible
    # half-car share of the through traffic in lane 1 to minimise peak demand.
    for _ in range(30):
        left, s, r = rng.choices(range(20, 100), k=3)
        row = dict(car=left + s + r, left=left, straight=s, right=r)
        signal = traffic.program(plan, [row] * 4, {"timing": "auto"})
        peak = min(max(left + i / 2, r + s - i / 2) for i in range(2 * s + 1))
        assert signal.load == pytest.approx(4 * peak / (525 * 3.5))
        assert signal.cycle == 80  # minimum greens bind on all four approaches


def test_trip_delay_and_detector_bins(tmp_path):
    # Drivers requested at 239, 240 and 1139 s. Two exit in [240,1140),
    # one is still on the road. Only the latter two delays are in the cohort.
    (tmp_path / "trips.xml").write_text(
        '<trips><tripinfo id="0-a" depart="240" departDelay="1" timeLoss="3" arrival="270"/>'
        '<tripinfo id="0-b" depart="242" departDelay="2" timeLoss="7" arrival="300"/>'
        '<tripinfo id="0-c" depart="1141" departDelay="2" timeLoss="30" arrival="-1"/></trips>')
    (tmp_path / "stat.xml").write_text('<s><teleports total="0"/></s>')
    (tmp_path / "lines.xml").write_text(
        '<d><interval id="i0n_0" begin="240" nVehContrib="1"/>'
        '<interval id="i0n_1" begin="240" nVehContrib="2"/>'
        '<interval id="i0n_0" begin="1140" nVehContrib="99"/></d>')
    (tmp_path / "net.xml").write_text(
        '<net><lane id="i0_0" length="80"/><lane id="i0n_0" length="20"/></net>')
    (tmp_path / "seen.xml").write_text(
        '<fcd><timestep time="240"><vehicle lane="i0n_0" pos="12" speed="0"/>'
        '<vehicle lane="i0_0" pos="78" speed="1"/><vehicle lane="i0_0" pos="40" speed="0"/>'
        '<vehicle lane="i0_0" pos="66" speed="1.4"/></timestep></fcd>')
    result = traffic._measure(tmp_path)
    assert result["delays"][0] == [9, 32] and result["stuck"] == 1 and result["through"][0] == 2
    assert result["rush"][0] == 3 and result["standing"][0] == [3]
    assert result["queues"][0] == [22]  # 8, 22, gap of 38 m to the isolated vehicle
    assert 'lane="i0_0"' not in traffic._lines(tmp_path)


def test_utm_meridian_by_numerical_integration():
    # Integrate the WGS84 north-south radius of curvature in short latitude strips.
    for lat in [-74, -23, 0, 37, 79]:
        zone, x, y = drawing.utm(lat, 75)
        angles = np.linspace(0, math.radians(lat), 20001)
        mid = (angles[1:] + angles[:-1]) / 2
        a, b = 6378137, 6356752.314245
        lengths = (a * b) ** 2 / ((a * np.cos(mid)) ** 2 + (b * np.sin(mid)) ** 2) ** 1.5
        north = lengths.sum() * angles[1] * .9996 + (1e7 if lat < 0 else 0)
        assert x == 500000 and y == pytest.approx(north, abs=.002)
        assert zone == ("43S" if lat < 0 else "43N")



def test_one_way_opposites_do_not_merge_on_green():
    roads = cross()
    # North is entry only. The southbound entry can turn left into the single
    # north-east exit, where traffic from the south would otherwise go straight.
    roads[0]["lanes_out"] = 0
    roads[1]["lanes_in"], roads[1]["lanes_out"] = 0, 1
    roads[1]["path"] = [(r * .5, r * math.sqrt(.75)) for r in (15, 190)]
    option = {"control": "signal", "phases": "opposite"}
    plan = design.layout(roads, option)
    result = traffic.program(plan, [{}] * 4, option)
    assert not any((0, "left") in g and (2, "straight") in g for g in result.groups)


def test_signal_must_not_guess_which_control_was_typed():
    plan = design.layout(cross(), {"control": "signal"})
    with pytest.raises(DrawingError):
        traffic.program(plan, [{}] * 4, {"timing": "typo"})


def test_counts_cannot_be_discarded_before_simulation():
    from fastapi import HTTPException

    from plan2cad.roads import api

    place = SimpleNamespace(arms=[SimpleNamespace(lanes_in=n) for n in [0, 1, 1]])
    counts = [api.Traffic(car=n) for n in [100, 10, 0]]
    with pytest.raises(HTTPException):
        api._counts(place, counts)


def test_zero_throughput_cannot_give_a_per_driver_wait():
    plan = design.layout(cross(), {"control": "none"})
    run = {"delays": dict.fromkeys(range(4), [900]), "through": dict.fromkeys(range(4), 0),
           "queues": dict.fromkeys(range(4), [1]), "standing": dict.fromkeys(range(4), [2]),
           "stuck": 4, "rush": {}, "crashes": 0, "teleports": 0}
    assert traffic._summary(plan, None, [run])["arms"][0]["stopped"] is None


def test_bad_gate_index_cannot_wrap_to_another_road():
    with pytest.raises(DrawingError):
        count.tally([(1, -1, 1, .5, SimpleNamespace(kind=2))], [["right"]])


def test_short_track_cannot_bridge_long_absence():
    follower = count.Follower()
    for t in (0, 1.8):
        follower.add(t, np.array([[10, 10, 5, 5]]), np.array([[0, 0, 1, 0, 0]]))
    assert follower.live[0].hits == 1


def test_zero_duration_cannot_be_hidden_by_empty_roads():
    with pytest.raises(DrawingError):
        count.hourly(dict(seconds=0, found=[], slits=[SimpleNamespace(pages=1)], moved=0),
                     [0], [["right"]], 1)


def test_invalid_resample_step():
    with pytest.raises(DrawingError):
        osm._resample([], (0, 0), 10, -1)  # safe even if validation regresses


def test_utm_nonfinite_is_explained():
    with pytest.raises(DrawingError):
        drawing.utm(math.nan, 0)


def test_turn_balance_after_rounding():
    # 1 left, 1 right and 16 straight gives 5.56%, 5.56%, 88.89%. The straight
    # share should round up first, not lose almost a full percentage point.
    ways = [SimpleNamespace(kind=2) for _ in range(18)]
    found = [event for i, way in enumerate(ways) for event in
             [(i, 0, 1, .5, way), (i + .5, min(i + 1, 3), -1, .5, way)]]
    got = dict(seconds=900, found=found, slits=[SimpleNamespace(pages=1)] * 4, moved=0)
    c = count.hourly(got, list(range(4)), [["right", "left", "right", "straight"]] * 4, 4)
    turns = c["counts"][0]
    assert turns["straight"] == 89 and turns["left"] + turns["right"] == 11



def test_pdf_reports_actual_runs_and_mean_wait(monkeypatch):
    place = {"arms": cross(), "buildings": [], "name": "Cross"}
    option = {"control": "none", "name": "Base"}
    run = {"arms": [], "signal": None, "queue": 0, "through": 80, "wanted": 80, "delay": 5,
           "overloaded": False, "runs": [4, 6]}
    words, rows = [], []
    monkeypatch.setattr(report, "_paragraph", lambda page, x, y, s, *a, **k: words.append(s) or y)
    monkeypatch.setattr(report, "_table", lambda page, x, y, widths, data, *a:
                        rows.extend(data) or y)
    monkeypatch.setattr(report, "_drawing", lambda *_: None)
    monkeypatch.setattr(report.boq, "of_junction", lambda *_: {"parts": [], "not_in": ""})
    report.build(place, [option], [run], [], [[]], [dict.fromkeys(traffic.KINDS, 1)] * 4, 0, False)
    assert "three times" not in " ".join(words)
    assert any("runs" in r[0].lower() and r[1] == "2" for r in rows)
    assert any("mean wait" in r[0].lower() for r in rows)


def test_signal_flaw_checks_actual_green_times():
    # Manual greens override the equal timing setting.
    option = {"control": "signal", "timing": "equal", "greens": [60, 15, 15, 15]}
    counts = [{"car": k} for k in [800, 200, 200, 200]]
    notes = improve.flaws({"arms": cross()}, option, design.layout(cross(), option), counts,
                          {"overloaded": False, "arms": []})
    assert "same green" not in " ".join(notes)


def test_reserve_thresholds_match_full_scan(monkeypatch):
    limits = [1, 1.09, 1.10, 1.34, 1.75, 2, 3]
    jobs = [(i, [dict.fromkeys(traffic.KINDS, 100)], {}) for i in range(len(limits))]
    results = [{"overloaded": i == 6} for i in range(len(limits))]

    def runs(more, *args, **kwargs):
        return [{"overloaded": counts[0]["car"] > limits[i] * 100} for i, counts, _ in more]

    monkeypatch.setattr(traffic, "simulate", runs)
    improve.reserves(jobs, results, None, lambda *_: None)
    assert [r["reserve"] for r in results] == [0, .05, .1, .3, .75, 1, None]


def test_random_queue_by_direct_snapshots():
    rng = random.Random(805)
    group = observe.Approach()
    group.view = 100
    at = [dict() for _ in range(60)]
    for car in range(12):
        start = rng.randint(0, 40)
        end = rng.randint(start + 1, 59)
        distance = rng.randint(1, 90)
        group.paths.append(np.array([[2 * start, distance, 0, 1],
                                     [2 * end, distance, 0, 1]]))
        for n in range(start, end):
            at[n][car] = distance
    number, length = observe.looks(group, 0, 120)
    for n, snap in enumerate(at):
        reachable = {0}
        for _ in snap:
            reachable |= {d for d in snap.values() if any(abs(d - b) <= 18 for b in reachable)}
        assert (number[n], length[n]) == (len(snap), max(reachable))


def test_automatic_signal_does_not_exceed_feasible_ceiling():
    plan = design.layout(cross(n=6), {"control": "signal"})
    # 6 x (15 + 5) + 90 + 2 = 212. Even minimum greens cannot work in 180.
    with pytest.raises(DrawingError):
        traffic.program(plan, [{}] * 6, {"timing": "auto", "walk": 90})


def test_forecast_does_not_call_two_different_widths_the_same():
    one = {"control": "none", "arms": [{"lane_width": 3.0}]}
    assert not improve._same(one, {**one, "arms": [{"lane_width": 4.0}]})



def test_api_does_not_mix_signal_job_and_unsignalled_option(monkeypatch):
    from fastapi import HTTPException

    from plan2cad.roads import api

    run = {"signal": {"cycle": 80, "greens": [15], "groups": [[]]}, "delay": 4,
           "arms": [], "runs": [4], "queue": 0, "through": 20, "wanted": 20, "overloaded": False}
    monkeypatch.setattr(api, "_JOBS", {"old": {"results": [run]}})
    old = SimpleNamespace(arms=[SimpleNamespace(lanes_in=1) for _ in range(4)],
                          model_dump=lambda: {"name": "New", "arms": cross()})
    body = SimpleNamespace(job="old", video=None, options=[{"control": "none"}], place=old,
                           counts=[api.Traffic(car=20)] * 4, sample=False, years=0,
                           growth=0, date="")
    monkeypatch.setattr(api, "_option", lambda place, opt: opt)
    try:
        book = load_workbook(io.BytesIO(api.workbook(body).body))
    except HTTPException as e:
        assert e.status_code in (409, 422)
    else:
        assert "Signal times" not in book.sheetnames or book["Signal times"].max_row == 4


def test_fit_can_skip_an_undefined_wait():
    from plan2cad.roads import fit

    # Before changing zero-throughput waits to None, the consumer has to handle it.
    seen = [{"vehicles": 10, "hour": 40, "rush": 1, "stopped": 30, "queue": None}]
    result = {"arms": [{"arm": 0, "through": 0, "rush": 0, "stopped": None}]}
    assert all(p["what"] != "stopped" for p in fit._pairs([0], seen, result))



def test_extrapolation_cannot_add_trips_outside_the_film(monkeypatch):
    image = np.zeros((200, 200, 3), np.uint8)
    film = SimpleNamespace(first=image, wide=200, high=200, rate=5, seconds=6,
                           pictures=lambda: ((i / 5, lambda: (True, image))
                                             for i in range(1, 30)))
    monkeypatch.setattr(count, "vehicles", lambda *_: (np.empty((0, 4)), np.empty((0, 5))))
    monkeypatch.setattr(count, "events", lambda *_: [(t, 0, 1, .5, SimpleNamespace(kind=2))
                                                    for t in (-.1, 0, 5.9, 6)])
    result = count.watch(film, [count.Gate((0, .5), (1, .5), (0, 1))], lambda *_: None,
                         view="side")
    assert [e[0] for e in result["found"]] == [0, 5.9]


def test_slow_camera_keeps_consecutive_detections():
    follower = count.Follower(rate=1)
    for t in range(6):
        follower.add(t, np.array([[t, 10, 5, 5]]), np.array([[0, 0, 1, 0, 0]]))
    assert [w.hits for w in follower.ways()] == [6]


def test_a_comma_between_thousands_is_not_a_decimal_comma():
    assert say._norm("3,5 m") == say._norm("3.5 m")
    assert say._norm("1,200 cars") == say._norm("1200 cars")


def test_a_dash_between_words_is_not_a_minus():
    place = {"arms": cross()}
    got = say.understand("road B - 3 lanes in", place, {"control": "none"})
    assert "positive" not in (got["refused"] or "")
    assert "positive" in say.understand("footpath -3 m on road B", place,
                                        {"control": "none"})["refused"]


@pytest.mark.parametrize("broken, fine", [(1, True), (20, False)])
def test_one_bad_picture_does_not_spoil_a_film(monkeypatch, broken, fine):
    image = np.zeros((200, 200, 3), np.uint8)
    film = SimpleNamespace(first=image, wide=200, high=200, rate=5, seconds=20, pictures=lambda: (
        (i / 5, lambda i=i: (not 30 <= i < 30 + broken, image)) for i in range(1, 100)))
    monkeypatch.setattr(count, "vehicles", lambda *_: (np.empty((0, 4)), np.empty((0, 5))))
    gates = [count.Gate((0, .5), (1, .5), (0, 1))]
    if fine:
        assert count.watch(film, gates, lambda *_: None, view="side")["seconds"] == 20
    else:
        with pytest.raises(DrawingError, match="could not be read"):
            count.watch(film, gates, lambda *_: None, view="side")


def test_results_are_only_used_for_what_was_tested(monkeypatch):
    from fastapi import HTTPException

    from plan2cad.roads import api

    place = api.Place(**json.loads(api.SAMPLE.read_text("utf-8")))
    option, counts = api.Option(control="signal"), [api.Traffic(car=100) for _ in place.arms]
    for arm, one in zip(place.arms, counts):
        one.car = 100 if arm.lanes_in else 0
    given = [c.model_dump() for c in counts]
    monkeypatch.setattr(api, "_JOBS", {"a": {"results": [{}], "asked": api._asked(
        place, [option], given)}})
    renamed = api.Option(**json.loads(option.model_copy(update={"name": "X"}).model_dump_json()))
    assert api._results("a", place, [renamed], given)["results"] == [{}]
    assert api._results("a", place, [renamed], given, 0)
    assert api._results(None, place, [option], given) == {}
    for other in (option.model_copy(update={"walk": 20.0}),
                  option.model_copy(update={"control": "none"})):
        with pytest.raises(HTTPException, match="changed"):
            api._results("a", place, [other], given)
    more = [g | {"bus": 1} for g in given]
    with pytest.raises(HTTPException, match="changed"):
        api._results("a", place, [option], more)
    with pytest.raises(HTTPException, match="not here"):
        api._results("gone", place, [option], given)
