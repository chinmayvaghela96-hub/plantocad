"""Buses and trains: the open map, journeys worked by hand in a small town, riders and files."""

import io
import json
import math
import zipfile
from dataclasses import replace
from datetime import date

import ezdxf
import numpy as np
import pytest
import shapely

from plan2cad.model import DrawingError
from plan2cad.roads import lines, transit
from plan2cad.roads.lines import Lines, Route, Wish
from plan2cad.urban import grids, region
from tests.test_redraw import client
from tests.test_town import _town

WISH = Wish(2000.0, growth=0.0, year=2020, walk=500.0)


def _line(*places, kind="bus", gap=10.0, minutes=0.0, name="Bus 1"):
    stops = {f"s{n}": transit.Stop(f"s{n}", x, y, f"Stop {n}") for n, (x, y) in enumerate(places)}
    ways = tuple(stops), tuple(stops)[::-1]
    return Lines(stops, [Route(name, kind, w, gap, minutes) for w in ways])


def _at(result, x, y, service=None):
    """Minutes to the square in which a place lies."""
    m = (service or result.now).minutes
    half = len(m) // 2
    return m[half - 1 - math.floor(y / 100), half + math.floor(x / 100)]


# -- the open map -- #

def _map(*routes, nodes):
    return {"elements": [
        *({"type": "node", "id": i, "lat": 26 + y / 111195.08, "lon": 70.0 + x / 99941.6,
           "tags": {"name": f"N{i}"}} for i, (x, y) in nodes.items()),
        *({"type": "relation", "id": 100 + n, "tags": tags, "members": [
            {"type": "node", "ref": r, "role": role} for r, role in members]}
          for n, (tags, members) in enumerate(routes))]}


NODES = {1: (0, 0), 2: (600, 0), 3: (1200, 0), 11: (0, 12), 12: (600, 12), 13: (1200, 12)}


def test_halts_of_the_map_come_in_order_and_once():
    got = lines.read(_map(
        ({"route": "bus", "ref": "7", "public_transport:version": "2", "interval": "00:12:00"},
         [(1, "stop"), (11, "platform"), (2, "stop_exit_only"), (12, "platform"), (3, "stop"),
          (13, "platform"), (99, "stop")]),
        nodes=NODES), 26.0, 70.0, 5000.0)
    (route,) = got.routes  # since version 2 each direction is a line of its own
    assert route == Route("Bus 7", "bus", ("n1", "n2", "n3"), 12.0, 0.0)
    assert got.stops["n3"].x == pytest.approx(1200, abs=2) and got.stops["n3"].name == "N3"


def test_an_old_line_of_the_map_runs_both_ways_and_trains_to_other_towns_are_left_out():
    far = {**NODES, 4: (40_000, 0), 5: (90_000, 0)}
    got = lines.read(_map(
        ({"route": "bus", "name": "Ring"}, [(1, ""), (2, ""), (3, "")]),
        ({"route": "bus", "name": "No stops"}, [(1, "")]),
        ({"route": "train", "name": "Mail"}, [(1, "stop"), (4, "stop"), (5, "stop")]),
        ({"route": "subway", "ref": "2", "duration": "00:20"}, [(1, "stop"), (3, "stop")]),
        ({"route": "hiking"}, [(1, ""), (2, "")]), nodes=far), 26.0, 70.0, 5000.0)
    assert [(r.name, r.stops[0]) for r in got.routes] == [
        ("Bus Ring", "n1"), ("Bus Ring", "n3"), ("Metro 2", "n1"), ("Metro 2", "n3")]
    assert got.left == 1 and got.routes[2].minutes == 20


@pytest.mark.parametrize("text, minutes", [
    ("10", 10), ("7.5", 7.5), ("00:18:00", 18), ("01:20", 80), ("00:00:45", 0.75), ("often", 0),
    (None, 0), ("8 @ (Mo-Fr)", 8)])
def test_minutes_of_the_map(text, minutes):
    assert lines._minutes(text) == minutes


def test_the_built_in_town_needs_no_internet(monkeypatch):
    monkeypatch.setattr(lines.osm, "_request", lambda *a: pytest.fail("asked the internet"))
    got = lines.fetch(23.03, 72.58, 5000.0)
    assert {r.kind for r in got.routes} == {"metro"} and len(got.routes) >= 4


# -- journeys by hand -- #

def test_a_journey_is_wait_and_ride_and_walk():
    """A bus every 10 minutes, 3 km in 20 minutes. The start is 130 m from the first stop."""
    town = _town()
    got = lines.solve(town, replace(WISH, at=(-1450.0, -150.0)),
                      _line((-1450, -50), (1550, -50), minutes=20))
    foot = 100 * 1.3 / 1.2 / 60
    # The mean of the waits at 12 even moments over 10 minutes lies near 5, the median too.
    assert _at(got, 1550, -50) == pytest.approx(foot + 5 + 20, abs=2.6)
    # Close to the start nobody takes the bus: 300 m on foot.
    assert _at(got, -1150, -150) == pytest.approx(300 * 1.3 / 1.2 / 60, abs=0.05)
    # 300 m from the far stop: the walk comes on top.
    assert _at(got, 1550, -350) - _at(got, 1550, -50) == pytest.approx(300 * 1.3 / 72, abs=0.1)
    # Out of the walk of every stop and too far on foot: more than an hour.
    assert _at(got, 1550, 1850) == pytest.approx(
        math.hypot(3000, 2000) * 1.3 / 72, abs=0.5)


def test_every_square_against_all_departures_tried_by_hand():
    """The median over the window, from the timetable itself, without the search."""
    town, at = _town(), (-1450.0, 50.0)
    line = _line((-1450, 50), (-250, 50), (1050, 50), minutes=18, gap=14)
    got = lines.solve(town, replace(WISH, at=at), line)
    runs = [t for t in got.now.net.trips if t.stops[0] == "s0"]
    spots = lines._squares(len(got.now.minutes), 2000.0)
    hours = range(8 * 3600, 9 * 3600, lines.SAMPLES)
    rng = np.random.default_rng(3)
    for n in rng.choice(len(spots), 150, replace=False):
        found = []
        for t in hours:
            best = math.ceil(math.dist(spots[n], at) * 1.3 / 1.2)
            bus = min((r for r in runs if r.departures[0] >= t), key=lambda r: r.departures[0])
            for k in (1, 2):
                s = line.stops[f"s{k}"]
                far = math.dist(spots[n], (s.x, s.y))
                if far <= 500 / 1.3:
                    best = min(best, bus.arrivals[k] - t + math.ceil(far * 1.3 / 1.2))
            found.append(best)
        assert got.now.minutes.ravel()[n] * 60 == pytest.approx(np.median(found), abs=0.01)


def test_people_cross_a_river_on_its_bridges_only():
    town = _town()
    river = shapely.box(-60, -2100, 60, 2100)  # a road of the town runs along it, in the middle
    town.place.water = river
    ways = lines.Water(town.place)
    town.place.streets = [t for t in town.place.streets if t.name != "N0"]
    ways = lines.Water(town.place)
    assert len(ways.bridges) == 2 and set(np.round(ways.bridges[:, 1]) % 500) == {0}
    along = region.Street(np.array([(40.0, -900.0), (80.0, 0.0), (40.0, 900.0)]), "primary", "Bank")
    town.place.streets.append(along)
    assert len(lines.Water(town.place).bridges) == 2
    a = np.array([-300.0, 250.0])
    spots = np.array([[-300.0, 600.0], [300.0, 250.0]])
    far = ways.far(a, spots)
    assert far[0] == 350  # the same bank
    assert far[1] == pytest.approx(2 * math.hypot(300, 250), abs=1)  # over the bridge at 0 or 500
    town.place.streets.clear()
    assert lines.Water(town.place).far(a, spots)[1] == math.inf
    # A stop on the other bank is not in walking distance either.
    stop = [transit.Stop("x", 100.0, 250.0)]
    assert len(lines._around(stop, np.array([[-100.0, 250.0]]), 500.0, ways)[0]) == 0
    town.place.water = shapely.box(200, 200, 260, 260)  # a pond is no barrier
    assert lines.Water(town.place).shape is None


def test_a_new_line_takes_nothing_away_and_brings_people_nearer():
    town = _town()
    wish = replace(WISH, at=(-1500.0, 0.0), new=(((-1500.0, 0.0), (0.0, 0.0), (1500.0, 0.0)),))
    got = lines.solve(town, wish, _line((-1500, 1500), (1500, 1500)))
    assert got.then and (got.then.minutes <= got.now.minutes + 1e-9).all()
    assert got.then.reached[30] > got.now.reached[30] and got.then.close > got.now.close
    assert _at(got, 1500, 0, got.then) < _at(got, 1500, 0) - 10
    alone = lines.solve(town, wish, Lines({}, []))  # a town without any line
    assert alone.then is None and set(alone.now.kinds) == {"New line 1"}


def test_people_walk_further_to_a_train():
    """12 minutes on foot to a train and 8 to a bus are the limits of the London method."""
    bus = lines.solve(_town(), replace(WISH, at=(-1500.0, 500.0)), _line((-1500, 0), (1500, 0)))
    rail = lines.solve(_town(), replace(WISH, at=(-1500.0, 500.0)),
                       _line((-1500, 0), (1500, 0), kind="metro", name="Metro 1"))
    assert _at(bus, 1500, 0) == pytest.approx(math.hypot(3050, 450) * 1.3 / 72, abs=1)
    assert _at(rail, 1500, 0) < 25  # 650 m on foot, then the train
    assert rail.now.close > 1.5 * bus.now.close


# -- riders and vehicles -- #

def test_vehicles_are_the_round_trip_over_the_gap():
    """25 minutes each way and 5 to turn round: 60 minutes, so 6 buses at 10 minutes. The halts
    of the two directions lie on two sides of a street."""
    stops = {"a": (-1500, 0), "b": (1500, 0), "b2": (1500, 30), "a2": (-1500, 30)}
    one = Lines({k: transit.Stop(k, *v) for k, v in stops.items()},
                [Route("Bus 1", "bus", ("a", "b"), 10, 25),
                 Route("Bus 1", "bus", ("b2", "a2"), 10, 25)])
    got = lines.solve(_town(), WISH, one)
    assert got.now.fleet["Bus 1"] in (6, 7)  # 7 if the two timetables do not fit together


def test_riders_are_those_of_the_survey_and_nobody_is_lost():
    town = _town()
    zones, q, _ = lines._riders(town, WISH)
    people = sum(z.people for z in zones)
    rate, _, share, _ = lines.town.habits(people, 2020)
    assert q.sum() == pytest.approx(people * rate * 0.09 * share["Bus"], rel=1e-3)
    half = lines._riders(town, replace(WISH, end="08:30"))[1]
    assert half.sum() == pytest.approx(q.sum() / 2, rel=1e-3)
    got = lines.solve(town, WISH, _line((-1500, 0), (0, 0), (1500, 0)))
    s = got.now
    assert s.wanted == pytest.approx(q.sum()) and 0 < s.helped < 1
    assert sum(s.rides.values()) + s.full * s.wanted * s.helped == pytest.approx(
        s.wanted * s.helped * s.changes, abs=12)  # whole people
    assert max(s.loads.values()) <= 60


def test_small_buses_fill_up():
    town = _town(people=3000.0)
    line = _line((-1500, 0), (0, 0), (1500, 0), gap=30)
    small = lines.solve(town, replace(WISH, room=5, train=50), line)
    assert max(small.now.loads.values()) == 5 and small.now.full > 0
    d = lines.draw(small)
    assert any(c["ok"] is False and "no room" in c["text"] for c in d.pages[0].checks)


def test_riders_are_fitted_to_a_count():
    line = _line((-1500, 0), (0, 0), (1500, 0), gap=5)
    wish = replace(WISH, counted=400.0, new=(((-1500.0, -900.0), (1500.0, -900.0)),))
    got = lines.solve(_town(), wish, line)
    assert sum(got.now.rides.values()) == pytest.approx(400, rel=0.08)
    assert got.then.factor == got.now.factor > 1  # the same people with the new line
    with pytest.raises(DrawingError, match="Nobody gets on"):
        lines.solve(_town(), replace(wish, new=()), _line((1900, 1900), (1950, 1000)))


# -- timetable files -- #

def _feed(lat=26.0, lon=70.0, **more):
    side = 99941.6
    files = {
        "calendar": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
                    "start_date,end_date\nW,1,1,1,1,1,0,0,20270101,20271231\n",
        "routes": "route_id,route_short_name,route_long_name,route_type\nr1,12,East West,3\n"
                  "r2,12,Other,1\nr3,,Harbour,4\n",
        "stops": "stop_id,stop_name,stop_lat,stop_lon\n" + "".join(
            f"{k},Halt {k},{lat},{lon + x / side}\n"
            for k, x in (("A", -1500), ("B", -500), ("C", 1500))),
        "trips": "route_id,service_id,trip_id\n" + "".join(
            f"{r},W,{r}{h}\n" for r in ("r1", "r2", "r3") for h in range(7, 11)),
        "stop_times": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n" + "".join(
            f"{r}{h},{h}:00:00,{h}:00:00,A,1\n{r}{h},,,B,2\n{r}{h},{h}:24:00,{h}:24:00,C,3\n"
            for r in ("r1", "r2", "r3") for h in range(7, 11)), **more}
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for k, text in files.items():
            z.writestr(k + ".txt", text)
    return data.getvalue()


DAY = date(2027, 1, 12)  # a Tuesday


def test_blank_times_names_and_kinds_of_a_timetable():
    net = transit.read(_feed(), DAY, at=(26.0, 70.0))
    bus = next(t for t in net.trips if t.id == "r18")
    assert bus.line == "12 (r1)" and net.kinds == {"12 (r1)": "bus", "12 (r2)": "metro",
                                                   "Harbour": "ferry"}
    assert bus.arrivals == (8 * 3600, 8 * 3600 + 480, 8 * 3600 + 1440)  # a third of the way
    assert any("12 stops have no times" in n for n in net.notes)
    assert net.stops["A"].x == pytest.approx(-1500, rel=0.001)
    late = transit.read(_feed(), DAY, window=(9 * 3600 + 1800, 10 * 3600))
    assert {t.id for t in late.trips} == {"r110", "r210", "r310"}


def test_a_timetable_stands_in_for_the_map(monkeypatch):
    monkeypatch.setattr(lines, "fetch", lambda *a: pytest.fail("asked the map"))
    got = lines.solve(_town(), replace(WISH, at=(-1500.0, 0.0)), None, _feed(), DAY)
    assert got.source == "the timetable file" and got.now.kinds["Harbour"] == "ferry"
    assert got.now.room["12 (r1)"] == 60 and got.now.room["12 (r2)"] == 800
    for day, place, feed in ((date(2027, 1, 10), _town(), _feed()),  # a Sunday
                             (DAY, _town(), _feed(lat=27.0))):  # another town
        with pytest.raises(DrawingError, match="nothing on this map"):
            lines.solve(place, WISH, None, feed, day)


@pytest.mark.parametrize("change, text", [
    (dict(start="09:00", end="08:00"), "08:00 to 09:00"), (dict(walk=50), "Walk"),
    (dict(at=(9000.0, 0.0)), "this map"), (dict(room=1), "takes"),
    (dict(new=(((0.0, 0.0),),)), "two stops"), (dict(start="8 am"), "time like")])
def test_bad_wishes_are_refused(change, text):
    with pytest.raises(DrawingError, match=text):
        lines.solve(_town(), replace(WISH, **change), _line((-1500, 0), (1500, 0)))


def test_a_town_without_lines_says_so():
    with pytest.raises(DrawingError, match="no lines with stops"):
        lines.solve(_town(), WISH, Lines({}, []))


# -- the page -- #

@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(region, "survey", lambda lat, lon, reach: _town(reach))
    monkeypatch.setattr(lines, "fetch", lambda *a: _line((-1500, 0), (0, 0), (1500, 0), gap=0))
    return {"lat": 26.0, "lon": 70.0, "reach": 2, "spot": "-1500,0", "year": 2020}


def test_the_page_shows_both_sheets_and_makes_files(small):
    first = client.post("/api/transit", data=small).json()
    assert first["sheets"] == ["How far people get", "How full the vehicles are"]
    assert any("without how often" in c["text"] for c in first["checks"])
    assert any("OpenStreetMap" in n for n in first["notes"])
    second = client.post("/api/transit", data={**small, "sheet": 2}).json()
    assert any(t["title"] == "Lines" for t in second["tables"])
    one = client.post("/api/transit", data={**small, "fresh": "-1500,-900"}).json()
    assert one["tables"] == first["tables"]  # one click is no line yet
    more = client.post("/api/transit", data={**small, "fresh": "-1500,-900;1500,-900"}).json()
    assert more["tables"][0]["head"] == ["", "Before", "With the new line"]
    made = client.post("/api/transit/export", data={**small, "kind": "dxf"})
    doc = ezdxf.read(io.StringIO(made.content.decode("utf-8")))
    assert {"WITHIN-30-MIN", "BUS", "STOPS", "START"} <= {x.dxf.name for x in doc.layers}
    for kind, head in (("pdf", b"%PDF"), ("xlsx", b"PK")):
        r = client.post("/api/transit/export", data={**small, "kind": kind})
        assert r.status_code == 200 and r.content[:4].startswith(head)


def test_the_page_takes_a_timetable_and_refuses_rubbish(small):
    def send(content, **more):
        return client.post("/api/transit", data={**small, "day": "2027-01-12", **more},
                           files={"file": ("a.zip", content)})

    assert send(_feed()).status_code == 200
    for r in (send(b"no zip"), send(_feed(), day="12/01/2027"), send(_feed(), spot="x"),
              send(_feed(), fresh="0,0;nan,2"), send(_feed(), fresh="0,0;99999,2"),
              send(_feed(), fresh_kind="plane"),
              send(_feed(), fresh="|".join(["0,0;5,5"] * 9))):
        assert r.status_code == 422 and len(r.json()["detail"]) > 10


def test_the_map_server_is_asked_once_for_a_town(monkeypatch):
    asked = []

    def reply(url, body, wait):
        asked.append(url)
        if len(asked) == 1:
            raise OSError("busy")
        return json.loads(json.dumps(_map(
            ({"route": "bus", "ref": "7"}, [(1, "stop"), (3, "stop")]), nodes=NODES)))

    monkeypatch.setattr(lines.osm, "_request", reply)
    monkeypatch.setattr(lines.time, "sleep", lambda s: None)
    monkeypatch.setattr(grids, "_KEPT", type(grids._KEPT)())
    assert lines.fetch(26.0, 70.0, 3000.0).routes == lines.fetch(26.0, 70.0, 5000.0).routes
    assert len(asked) == 2
