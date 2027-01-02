"""Small independent timetable searches, passenger accounting and a connected grid."""

import io
import math
import random
import tempfile
import zipfile
from datetime import date
from pathlib import Path
from time import perf_counter

import pytest

from plan2cad.model import DrawingError
from plan2cad.roads import transit as tr
from plan2cad.roads.transit import Demand, Line, Stop, Transfer, Trip


def stops(names):
    return [Stop(s, i * 100, 0) for i, s in enumerate(names)]


def brute(net, origin, start):
    """Try every possible board/alight pair until another pass changes nothing."""
    reached, ready = {origin: start}, {origin: start}
    while True:
        old = reached.copy(), ready.copy()
        for s, edges in net.walks.items():
            for end, walk in edges:
                t = reached.get(s, math.inf) + walk
                if t < math.inf:
                    reached[end] = min(reached.get(end, math.inf), t)
                    ready[end] = min(ready.get(end, math.inf), t)
        for bus in net.trips:
            for i, s in enumerate(bus.stops):
                if i in bus.no_pickup or ready.get(s, math.inf) > bus.departures[i]:
                    continue
                for j in range(i + 1, len(bus.stops)):
                    if j in bus.no_drop:
                        continue
                    end, at = bus.stops[j], bus.arrivals[j]
                    reached[end] = min(reached.get(end, math.inf), at)
                    wait = net.change.get(end, 0)
                    if wait is not None:
                        ready[end] = min(ready.get(end, math.inf), at + wait)
        if old == (reached, ready):
            return reached


def test_raptor_against_every_pair_on_random_timetables():
    rng = random.Random(673)
    for _ in range(45):
        names = "ABCDE"
        trips = []
        for route in range(6):
            path = tuple(rng.choices(names, k=rng.randint(2, 5)))
            pick, drop = frozenset([rng.randrange(len(path))]), frozenset()
            if route % 2:
                pick, drop = drop, pick
            for _ in range(4):
                time = rng.randrange(50)
                arr, dep = [], []
                for _ in path:
                    time += rng.randint(1, 10)
                    arr.append(time)
                    time += rng.randrange(4)
                    dep.append(time)
                trips.append(Trip(str(len(trips)), str(route), path, tuple(arr), tuple(dep),
                                  pick, drop))
        links = [Transfer(a, b, rng.choice([None, 0, 3, 5, 10]))
                 for a in names for b in names if rng.random() < 0.22]
        net = tr.network(stops(names), trips, links)
        for origin in names:
            for time in (0, 18, 43):
                expected = brute(net, origin, time)
                assert tr.earliest(net, origin, time) == expected
                for target in names:
                    j = tr.fastest(net, origin, target, time)
                    if target not in expected:
                        assert j is None
                    else:
                        assert (j.depart, j.arrive) == (time, expected[target])
                        s, t = origin, time
                        for leg in j.legs:
                            assert s == leg.start and t <= leg.depart <= leg.arrive
                            s, t = leg.end, leg.arrive
                        assert (s, t) == (target, j.arrive)


def test_access_two_walks_change_and_overtaking():
    net = tr.typed(stops("ABCDEF"), [
        Line("L", list("BCD"), [10, 20, 45]), Line("L", list("BCD"), [12, 20, 29]),
        Line("M", ["E", "F"], [34, 50])],
        [Transfer("A", "B", 8), Transfer("D", "E", 5)])
    j = tr.fastest(net, "A", "F", 4)
    assert [(leg.line, leg.depart, leg.arrive) for leg in j.legs] == [
        (None, 4, 12), ("L", 12, 29), (None, 29, 34), ("M", 34, 50)]
    assert tr.fastest(net, "A", "F", 5) is None
    assert tr.fastest(net, "F", "A", 0) is None
    assert tr.earliest(net, "C", 20)["D"] == 29


def test_all_nondominated_departures_and_boardings():
    # 5 s walk to B. Leaving at 6 loses to leaving at 7, but the slower direct
    # trip leaving at 5 avoids a change. Transfers can depart after the window.
    net = tr.typed(stops("ABCD"), [
        Line("direct", ["B", "D"], [10, 33]),
        Line("early", ["B", "C"], [11, 18]),
        Line("later", ["B", "C"], [12, 17]),
        Line("link", ["C", "D"], [19, 25]),
        Line("last", ["B", "D"], [15, 41]),
        Line("outside", ["B", "D"], [16, 20])], [Transfer("A", "B", 5)])
    assert [(j.depart, j.arrive, j.rides) for j in tr.journeys(net, "A", "D", 5, 11)] == [
        (5, 33, 1), (7, 25, 2), (10, 41, 1)]
    assert tr.journeys(net, "A", "B", 2, 11)[0].arrive == 7
    assert tr.journeys(net, "D", "A", 0, 10) == []


def test_profile_and_comparison():
    # Trips at 0, 5 and 10. From 0..9, each of 10 to 14 s occurs twice.
    net = tr.typed(stops("ABC"), [Line("L", ["A", "B"], [0, 10], 5, 11),
                                  Line("M", ["A", "C"], [6, 15])])
    before = tr.profile(net, "A", 0, 10, 1)
    assert before.times == {"A": tr.Travel(0, 0, 10), "B": tr.Travel(12, 14, 10),
                            # 9..15 s followed by three misses. Middle pair 13, 14.
                            "C": tr.Travel(13.5, None, 7)}
    after = tr.profile(tr.typed(stops("ABD"), [
        Line("L", ["A", "B"], [0, 6], 5, 11), Line("M", ["A", "D"], [7, 11])]),
        "A", 0, 10, 1)
    assert [(c.stop, c.outcome, c.saved) for c in tr.compare(before, after)] == [
        ("A", "unchanged", 0), ("B", "faster", 4), ("C", "lost access", None),
        ("D", "gained access", None)]
    assert tr.compare(after, before)[1].outcome == "slower"
    with pytest.raises(DrawingError):
        tr.compare(before, tr.profile(net, "A", 0, 10, 2))


def feed():
    return {
        "stops": "stop_id,stop_name,stop_lat,stop_lon\nA,\"Park, East\",23,72\n"
                 "B,B,23,72.01\nC,C,23,72.02\nD,D,23,72.03\n",
        "calendar": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
                    "start_date,end_date\nwork,1,1,1,1,1,0,0,20260101,20261231\n",
        "calendar_dates": "service_id,date,exception_type\nwork,20260105,2\n"
                          "special,20260105,1\n",
        "trips": "route_id,trip_id,service_id\nL,weekday,work\nN,night,special\n"
                 "X,connect,special\n",
        "stop_times": "trip_id,stop_sequence,stop_id,arrival_time,departure_time\n"
                      "weekday,1,A,08:00,08:00\nweekday,2,D,08:20,08:20\n"
                      "night,20,B,25:11,25:11\nnight,10,A,25:00,25:00\n"
                      "connect,1,C,25:25,25:26\nconnect,2,D,25:40,25:40\n",
        "frequencies": "trip_id,start_time,end_time,headway_secs,exact_times\n"
                       "night,25:00,25:30,600,1\n",
        "transfers": "from_stop_id,to_stop_id,transfer_type,min_transfer_time\n"
                     "B,C,2,300\nC,B,3,\n"}


def zipped(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
        for key, contents in files.items():
            z.writestr(key + ".txt", contents)
    return data.getvalue()


def test_read_folder_zip_and_calendar_exceptions():
    files = feed()
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
        folder = Path(tmp)
        for k, value in files.items():
            (folder / f"{k}.txt").write_text(value, encoding="utf-8-sig")
        (folder / "example.zip").write_bytes(zipped(files))
        for source in (folder, folder / "example.zip", zipped(files)):
            net = tr.read(source, date(2026, 1, 5))  # Monday removed, special added
            assert not net.damaged and len(net.trips) == 4
            assert net.stops["A"].name == "Park, East" and net.stops["B"].x > 0
            assert tr.earliest(net, "A", "25:10")["D"] == 25 * 3600 + 40 * 60
            assert "D" not in tr.earliest(net, "A", "25:10:01")
            assert "B" not in tr.earliest(net, "C", 0)
    assert len(tr.read(zipped(files), date(2026, 1, 6)).trips) == 1
    assert not tr.read(zipped(files), date(2026, 1, 4)).trips
    assert not tr.read(zipped(files), date(2027, 1, 6)).trips
    del files["calendar"]
    assert len(tr.read(zipped(files), date(2026, 1, 5)).trips) == 4


def test_bad_records_files_and_resource_limits(monkeypatch):
    files = feed()
    files["stops"] += "short,row\nZ,bad,nan,2\n"
    files["stop_times"] += "connect,4,Q,27:70,27:80\n"
    files["calendar_dates"] += "work,20260230,1\n"
    files["frequencies"] += "night,26:00,26:40,0,1\n"
    files["transfers"] += "A,C,2,-5\n"
    files["../other"] = "ignored"
    day = date(2026, 1, 5)
    net = tr.read(zipped(files), day)
    assert net.damaged == {"stops": 2, "stop_times": 1, "calendar_dates": 1, "frequencies": 1,
                           "transfers": 1}
    assert {t.line for t in net.trips} == {"N"}
    for data in (b"", b"not a zip", zipped(files)[:-50], zipped({"stops": "x"})):
        with pytest.raises(DrawingError):
            tr.read(data, day)
    monkeypatch.setattr(tr, "MAX_CALLS", 8)
    with pytest.raises(DrawingError):
        tr.typed(stops("AB"), [Line("X", ["A", "B"], [0, 10], 1, 100000)])
    monkeypatch.setattr(tr, "MAX_UNPACKED", 2000)
    with pytest.raises(DrawingError):
        tr.read(zipped({**files, "routes": "a" * 3000}), day)
    monkeypatch.setattr(tr, "MAX_BYTES", 100)
    with pytest.raises(DrawingError):
        tr.read(zipped(files), day)



def test_passengers_dwell_and_draw():
    net = tr.typed(stops("ABCD"), [Line("X", ["A", "B", "C"], [0, 60, 120], 100, 200)])
    day = tr.simulate(net, [Demand("A", "C", 0, 3), Demand("A", "B", 0, 2),
                            Demand("B", "C", 10, 5), Demand("C", "D", 10, 2)], 4, boarding=2)
    # First bus leaves with 3 through and 1 short, frees 1 place at B. Second bus
    # takes the remaining short rider and all 4 at B. No trip goes to D.
    assert (day.requested, day.completed, day.left_behind) == (12, 10, 2)
    assert day.waiting == {("C", "D"): 2}
    assert sum(v.refused for v in day.visits) == 5
    assert [v.departure for v in day.visits if v.trip == "0@0"] == [8, 70, 130]
    assert day.peak == {"X": 4}
    sheet = tr.draw(net, tr.profile(net, "A", 0, 100, 10), day, bands=(60, 120))
    assert {"FULL", "NEAR", "NO-MEDIAN"} <= {a["layer"] for a in sheet.art}
    assert sum(a["layer"] == "FULL" for a in sheet.art) == 2
    assert sheet.tables[1]["rows"][0][:5] == ["X", 2, 2, 10, 4]
    assert not sheet.checks[0]["ok"]
    assert sheet.outline()["art"] and sheet.to_pdf().startswith(b"%PDF")
    assert sheet.to_xlsx().startswith(b"PK")


def test_random_days_preserve_people_and_reproduce_bunching():
    net = tr.typed(stops("ABCD"), [Line("R", list("ABCD"), [0, 120, 240, 360], 40, 800)])
    rng = random.Random(976)
    demand = [Demand(*rng.sample("ABCD", 2), rng.randrange(1100), rng.randint(1, 20))
              for _ in range(100)]
    for seed in range(10):
        day = tr.simulate(net, demand, 22, boarding=1.5, variation=0.8, seed=seed)
        assert day.completed + day.left_behind == sum(q.people for q in demand)
        assert day.completed == sum(v.boarded for v in day.visits)
        assert day.completed == sum(v.alighted for v in day.visits)
        assert all(0 <= v.load <= 22 for v in day.visits)
    noisy = tr.simulate(net, [], 22, variation=0.8, seed=42)
    assert noisy == tr.simulate(net, [], 22, variation=0.8, seed=42)
    assert noisy.gaps != tr.simulate(net, [], 22, variation=0.8, seed=43).gaps
    assert noisy.bunched["R"] > 0
    assert tr.simulate(net, [], 22).bunched["R"] == 0


def test_minimum_path_cover_and_headway():
    # X can reuse A-B for B-A then A-C. The overlapping A-B needs another bus.
    # Y cannot use an X vehicle even at the correct stop. No empty repositioning.
    net = tr.typed(stops("ABC"), [Line("X", ["A", "B"], [0, 10]),
                                  Line("X", ["A", "B"], [5, 15]),
                                  Line("X", ["B", "A"], [10, 20]),
                                  Line("X", ["A", "C"], [20, 30]),
                                  Line("Y", ["C", "B"], [30, 40]),
                                  Line("Y", ["C", "B"], [50, 60])])
    assert tr.vehicles(net) == {"X": 2, "Y": 2}
    assert tr.vehicles(net, 1) == {"X": 4, "Y": 2}
    # 600 riders per hour at 50 per bus means 12 buses per hour.
    assert tr.headway(600, 50) == 300
    assert tr.headway(601, 50) == 299


@pytest.mark.parametrize("bad", [math.inf, math.nan, -1, True, 10**500, ""])
def test_invalid_values(bad):
    net = tr.typed(stops("AB"), [Line("L", ["A", "B"], [1, 2])])
    with pytest.raises(DrawingError):
        tr.simulate(net, [], bad)
    with pytest.raises(DrawingError):
        tr.simulate(net, [], 10, boarding=bad)
    with pytest.raises(DrawingError):
        tr.headway(bad, 40)
    with pytest.raises(DrawingError):
        tr.earliest(net, "A", bad)
    with pytest.raises(DrawingError):
        tr.typed(stops("AB"), [Line("L", ["A", "B"], [1, 2], bad, 40)])


def test_missing_zero_and_invalid_times():
    for line in (Line("", ["A", "B"], [0, 1]), Line("L", [], []),
                 Line("L", ["A", "B"], [2, 1]), Line("L", ["A", "B"], [0, 2], 0, 100),
                 Line("L", ["A", "B"], ["12:60", "25:00"]), Line("L", ["A", "Z"], [0, 2])):
        with pytest.raises(DrawingError):
            tr.typed(stops("AB"), [line])
    with pytest.raises(DrawingError):
        tr.headway(0, 20)
    with pytest.raises(DrawingError):
        tr.typed([], [])
    with pytest.raises(DrawingError):
        tr.typed([Stop("A", math.nan, 0)], [])


def test_two_hours_from_one_origin_on_connected_grid():
    # 50 by 100 intersections, both directions of each row and column. Every stop
    # is reachable with at most one change from the corner, including the far corner.
    sites = [Stop(str(i), i % 100 * 200, i // 100 * 200) for i in range(5000)]
    paths = [list(range(i, i + 100)) for i in range(0, 5000, 100)]
    paths.extend(list(range(i, 5000, 100)) for i in range(100))
    lines = []
    for path in paths:
        for order in (path, path[::-1]):
            lines.append(Line(str(len(lines)), list(map(str, order)),
                              [20 * i for i in range(len(order))], 600, 10800))
    t0 = perf_counter()
    net = tr.typed(sites, lines)
    t1 = perf_counter()
    result = tr.profile(net, "0", 0, 7200)
    elapsed = perf_counter() - t1
    print(f"Grid index {t1 - t0:.3f} s, 120 departures {elapsed:.3f} s")
    assert len(net.trips) == 5400 and len(net.stops) == 5000
    assert all(t.reached == 120 for t in result.times.values())
    assert elapsed < 10



def test_grouped_samples_match_independent_departures_with_walks():
    # The same bus can be caught from several departure times. Walking all the
    # way is quicker early in the group, but not near the bus departure.
    net = tr.typed(stops("ABCDE"), [
        Line("R", ["B", "C"], [11, 17], 10, 61),
        Line("S", ["D", "E"], [22, 30], 11, 60)],
        [Transfer("A", "B", 3), Transfer("A", "C", 12), Transfer("C", "D", 1)])
    for step in (1, 3, 9, 18, 100):
        profile = tr.profile(net, "A", 2, 69, step)
        for s in net.stops:
            values = sorted(brute(net, "A", t).get(s, math.inf) - t for t in profile.departures)
            mid = len(values) // 2
            median = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
            p90 = values[math.ceil(0.9 * len(values)) - 1]
            assert profile.times[s] == tr.Travel(
                None if math.isinf(median) else median, None if math.isinf(p90) else p90,
                sum(math.isfinite(v) for v in values))


def test_change_at_a_platform_also_reachable_on_foot():
    net = tr.typed(stops("ABC"), [Line("R", ["A", "B"], [10, 20]),
                                  Line("S", ["B", "C"], [25, 30])], [Transfer("A", "B", 9)])
    assert tr.journeys(net, "A", "C", 10, 11)[0].arrive == 30



def test_change_in_capacity_flows_through_project():
    from plan2cad.project.core import Book, Project

    facts, module = tr.project_module()
    book = Book(facts, [module])
    project = Project("trial", "Trial")
    project.change(book, {
        "transit.stops": [{"id": "A", "x": 0, "y": 0}, {"id": "B", "x": 100, "y": 0}],
        "transit.lines": [{"line": "L", "stops": ["A", "B"], "times": [0, 50]}],
        "transit.capacity": 4,
        "transit.demand": [{"start": "A", "end": "B", "time": 0, "people": 6}]})
    assert project.get("transit.fleet") == 1
    assert project.get("transit.waiting") == 2
    project.change(book, {"transit.capacity": 6})
    assert project.get("transit.completed") == 6 and project.get("transit.waiting") == 0


def test_optional_address_for_uploaded_zip_and_invalid_input():
    import json

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(tr.make_router())
    client = TestClient(app)
    settings = {"day": "2026-01-05", "origin": "A", "start": "25:00", "end": "25:11",
                "capacity": 12}
    response = client.post("/api/transit", data={"settings": json.dumps(settings)},
                           files={"file": ("feed.zip", zipped(feed()))})
    assert response.status_code == 200 and response.json()["art"]
    assert client.post("/api/transit", data={"settings": "[]"}).status_code == 422


def test_progress_and_stop():
    net = tr.typed(stops("AB"), [Line("L", ["A", "B"], [0, 20], 600, 3600)])
    updates = []
    tr.profile(net, "A", 0, 3600, progress=lambda i, n: updates.append((i, n)))
    assert updates[0] == (0, 60) and updates[-1] == (60, 60)
    with pytest.raises(DrawingError, match="stopped"):
        tr.profile(net, "A", 0, 3600, progress=lambda i, n: i == 0)



def test_truncated_rows_do_not_invent_service():
    files = feed()
    files["frequencies"] = "trip_id,start_time,end_time,headway_secs\nnight,25:00,25:30\n"
    files["stop_times"] += "connect,1,B,25:10\n"
    net = tr.read(zipped(files), date(2026, 1, 5))
    assert net.damaged == {"stop_times": 1, "frequencies": 1}
    assert not net.trips


def test_same_stop_minimum_applies_only_on_change():
    lines = [Line("X", ["A", "B", "C"], [0, 50, 100]),
             Line("Y", ["B", "D"], [53, 60]),
             Line("Z", ["B", "D"], [55, 70])]
    net = tr.typed(stops("ABCD"), lines, [Transfer("B", "B", 5)])
    assert tr.earliest(net, "A", 0) == {"A": 0, "B": 50, "C": 100, "D": 70}
    assert tr.earliest(net, "B", 53)["D"] == 60
    blocked = tr.typed(stops("ABCD"), lines, [Transfer("B", "B", None)])
    assert tr.earliest(blocked, "A", 0) == {"A": 0, "B": 50, "C": 100}


def test_window_against_enumeration_of_every_feasible_ride_chain():
    # Positive durations mean a chain cannot reuse the same two-stop trip.
    rng = random.Random(33)
    for _ in range(25):
        lines = []
        for _ in range(18):
            path, start = rng.sample("ABCD", 2), rng.randrange(20)
            lines.append(Line("L", path, [start, start + rng.randint(1, 6)]))
        net = tr.typed(stops("ABCD"), lines)
        for origin in "ABCD":
            possible = set()
            todo = [(origin, 0, None, 0)]
            while todo:
                here, at, first, k = todo.pop()
                for line in lines:
                    a, b = line.stops
                    t, u = line.times
                    if a == here and t >= at and (k or 3 <= t < 16):
                        leave = first if k else t
                        possible.add((b, leave, u, k + 1))
                        todo.append((b, u, leave, k + 1))
            for target in set("ABCD") - {origin}:
                choices = {(t, u, k) for b, t, u, k in possible if b == target}
                expected = {(t, u, k) for t, u, k in choices if not any(
                    x >= t and y <= u and z <= k for x, y, z in choices - {(t, u, k)})}
                assert {(j.depart, j.arrive, j.rides) for j in tr.journeys(
                    net, origin, target, 3, 16)} == expected

