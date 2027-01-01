"""Walks along the streets, big roads on the way and the level of public transport."""

import math

import networkx as nx
import numpy as np
import pytest
from shapely.geometry import LineString, Point, box

from plan2cad.model import DrawingError
from plan2cad.site import analysis, around, walk

from .test_server import client


def street(*points, kind="residential", walk=True):
    return around.Way(LineString(points), kind, walk=walk)


def town(roads, spots=(), lines=()) -> around.Place:
    return around.Place(23.0, 72.5, roads=list(roads), spots=list(spots), lines=list(lines))


def far(place, start, end):
    return walk.walks(walk.Net(place), start).to(end)[0]


def test_round_the_corner_by_hand():
    """10 m to the street, 90 + 200 m along two streets, 20 m to the door."""
    place = town([street((0, 0), (100, 0)), street((100, 0), (100, 300))])
    assert far(place, Point(10, 10), Point(120, 200)) == pytest.approx(10 + 90 + 200 + 20)


def test_a_place_in_the_same_street():
    place = town([street((0, 0), (500, 0))])
    assert far(place, Point(100, 5), Point(160, -8)) == pytest.approx(5 + 60 + 8)
    # A wide plot has its gate where the way is shorter: 110 to 155.
    assert far(place, box(90, 5, 110, 30), box(155, -40, 170, -8)) == pytest.approx(
        5 + 45 + 8, abs=3)


def test_a_bridge_does_not_meet_the_road_below():
    over = street((0, -100), (0, 100))
    under = street((-100, 0), (100, 0))
    assert far(town([over, under]), Point(0, -90), Point(-90, 0)) is None
    joined = [street((0, -100), (0, 0), (0, 100)), street((-100, 0), (0, 0), (100, 0))]
    assert far(town(joined), Point(0, -90), Point(-90, 0)) == pytest.approx(180)


def test_closed_ways_and_motorways_are_not_walked():
    there = street((0, 0), (0, 10), (200, 10), (200, 0), (400, 0))
    for short in (street((0, 0), (200, 0), walk=False), street((0, 0), (200, 0), kind="motorway")):
        assert far(town([there, short]), Point(0, -1), Point(300, 0)) > 310
    short = street((0, 0), (200, 0))
    assert far(town([there, short]), Point(0, -1), Point(300, 0)) == pytest.approx(301)


def test_nobody_walks_over_the_rails_to_a_door():
    rail = around.Way(LineString([(-500, 12), (500, 12)]), "rail")
    road = street((-200, 0), (200, 0))
    assert far(town([road]), Point(0, -5), Point(50, 20)) is not None
    assert far(town([road], lines=[rail]), Point(0, -5), Point(50, 20)) is None


@pytest.mark.parametrize("bend, want", [(60, 1), (-60, 0)])
def test_a_big_road_is_crossed_once(bend, want):
    """Two carriageways 12 m apart: over both is one crossing, out on the same side is none."""
    roads = [street((-300, y), (0, y), (200, y), (400, y), kind="primary") for y in (0, 12)]
    roads += [street((0, -60), (0, 0), (0, 12), (0, 60)), street((200, 0), (200, 12)),
              street((200, 12), (200, 60), (200, 100)), street((200, 0), (200, -60), (200, -100))]
    made = walk.walks(walk.Net(town(roads)), Point(0, -60))
    metres, path, used = made.to(Point(200, bend))
    assert metres == pytest.approx(60 + 200 + abs(bend))
    assert len(used) == len(path) - 1
    assert walk.crossings(made.net, path, used) == want


def test_a_walk_along_a_highway_is_said():
    place = town([street((0, 0), (400, 0), kind="trunk"), street((400, 0), (400, 200))],
                 [("School", "A", Point(400, 150))])
    made = walk.make(place, walk.Wish(x=100, y=30))[0]
    assert any("m of the walk go along a highway" in c["text"] for c in made.checks)
    net = walk.Net(place)
    _, path, used = walk.walks(net, Point(100, 10)).to(Point(400, 150))
    assert walk.beside_highway(net, path, used) == pytest.approx(300)


def test_every_walk_by_another_calculation():
    """The built-in map: all streets cut into pieces of 3 m and given to another program."""
    (_, _), place = around._sample()
    plot, _ = analysis.stand(place, analysis.Wish())
    made = walk.walks(walk.Net(place), plot)
    net, graph = made.net, nx.Graph()
    for way in place.roads:
        for a, b in zip(way.line.coords, way.line.coords[1:]):
            graph.add_edge(tuple(np.round(a, 3)), tuple(np.round(b, 3)), weight=math.dist(a, b))

    def join(name, shape):
        for n, s, beside in net.doors(shape):
            a, b, long, _ = net.edges[n]
            for node, run in ((a, s), (b, long - s)):
                old = graph.get_edge_data(name, net.at[node], {"weight": math.inf})["weight"]
                graph.add_edge(name, net.at[node], weight=min(old, run + beside))

    join("plot", plot)
    known = nx.single_source_dijkstra_path_length(graph, "plot")
    checked = 0
    for n, (_, _, shape) in enumerate(place.spots):
        join(n, shape)
        want = nx.dijkstra_path_length(graph, "plot", n) if n in graph and nx.has_path(
            graph, "plot", n) else None
        graph.remove_nodes_from([n])
        got, path, _ = made.to(shape)
        if shape.distance(plot) > 100:
            assert got == (want if want is None else pytest.approx(want, abs=0.1))
            if got is not None:
                assert LineString(path).length == pytest.approx(got, abs=0.05)
                checked += 1
    assert len(known) > 3000
    assert checked > 50


def test_the_bands_hold_every_street_once():
    _, place = around._sample()
    plot, _ = analysis.stand(place, analysis.Wish())
    made = walk.walks(walk.Net(place), plot)
    bands = walk._bands(made)
    assert sum(p.length for b in bands for p in b) == pytest.approx(
        sum(e[2] for e in made.net.edges), rel=1e-4)
    for top, low, band in zip(walk.NEAR, (0, *walk.NEAR), bands):
        for part in band[::20]:
            n = int(made.net.tree.nearest(part.interpolate(0.5, normalized=True)))
            edge = made.net.lines[n]
            d = made.along(n, edge.project(part.interpolate(0.5, normalized=True)))[0]
            assert low - 1 <= d <= top + 1


def test_the_level_by_hand():
    """Tables 2.1 and 2.2: 6 buses an hour wait 5 + 2 min, 320 m are 4 min: 30 / 11 = 2.73.
    A second bus counts half, a metro has its own best."""
    got = walk.access(walk.services(
        "Bus, 101, 6, 320 m\nBus, 64, 4, 320 m\nMetro, Blue, 10, 800 m"), {}, 80)
    want = 30 / 11 + 0.5 * 30 / (4 + 7.5 + 2) + 30 / (10 + 3 + 0.75)
    assert got.index == pytest.approx(want) and got.level == "2"
    assert [r.weight for r in got.rides] == [1, 0.5, 1]


def test_too_far_and_the_same_route_twice():
    got = walk.access(walk.services(
        "Bus, 7, 6, 641 m\nMetro, Blue, 6, 961 m\nBus, 8, 6, 500 m\nBus, 8, 6, 200 m"), {}, 80)
    assert [r.counts for r in got.rides] == [False, False, False, True]
    assert got.index == pytest.approx(30 / (2.5 + 7))
    assert walk.access(walk.services("Bus, 7, 6, 700 m"), {}, 80).level == "0"


def test_the_edges_of_the_levels():
    want = {0: "0", 0.01: "1a", 2.5: "1a", 2.51: "1b", 5: "1b", 5.01: "2", 10.01: "3", 15.01: "4",
            20.01: "5", 25: "5", 25.01: "6a", 40: "6a", 40.01: "6b", 90: "6b"}
    assert {v: walk.level(v) for v in want} == want


@pytest.mark.parametrize("text", ["Bus, 101", "Boat, 1, 4", "Bus, 101, many", "Bus, 101, 0",
                                  "Bus, 101, 500", "Bus, , 5"])
def test_services_that_cannot_be_read(text):
    with pytest.raises(DrawingError):
        walk.services(text)


def test_a_stop_that_is_not_there_is_not_guessed():
    place = town([street((0, 0), (300, 0))], [("Bus stop", "Market", Point(200, 5))])
    near = walk.trips(place, walk.walks(walk.Net(place), Point(0, 5)), Point(0, 5))
    assert walk.access(walk.services("Bus, 1, 6, market"), near, 80).rides[0].metres > 190
    with pytest.raises(DrawingError, match="It knows: Market"):
        walk.access(walk.services("Bus, 1, 6, Station"), near, 80)
    assert walk.access(walk.services("Metro, A, 6"), near, 80).rides[0].why == "no stop on the map"


def test_no_street_is_said():
    with pytest.raises(DrawingError, match="No street within"):
        walk.walks(walk.Net(town([street((900, 0), (950, 0))])), box(0, 0, 20, 20))
    with pytest.raises(DrawingError, match="no street"):
        walk.Net(town([]))


@pytest.mark.parametrize("tags, want", [
    ({}, True), ({"foot": "no"}, False), ({"access": "private"}, False),
    ({"access": "no", "foot": "yes"}, True), ({"access": "destination"}, True)])
def test_what_the_map_says_about_walking(tags, want):
    data = {"elements": [{"type": "node", "id": 1, "lat": 23.0, "lon": 72.5},
                         {"type": "node", "id": 2, "lat": 23.001, "lon": 72.5},
                         {"type": "way", "id": 3, "nodes": [1, 2],
                          "tags": {"highway": "residential", **tags}}]}
    assert around.read(data, 23.0, 72.5).roads[0].walk is want


def test_the_page_and_its_files():
    place = {"lat": 23.0262, "lon": 72.5535}
    bus = {"services": "Bus, 101, 6, 320 m"}
    made = client.post("/api/walk", data=place)
    assert made.status_code == 200, made.text
    got = made.json()
    assert got["sheets"] == ["Walking"] and "transit.level" not in got["facts"]
    school = got["facts"]["walk.school"]
    row = next(r for t in got["tables"] for r in t["rows"] if r[0] == "School")
    assert row[2] == round(school, -1) and row[4] <= row[2]
    both = client.post("/api/walk", data=place | bus | dict(sheet=2)).json()
    assert both["sheets"] == ["Walking", "Public transport"]
    assert both["facts"]["transit.index"] == round(30 / 11, 2)
    for kind, start in (("pdf", b"%PDF"), ("dxf", b"  0"), ("xlsx", b"PK")):
        file = client.post("/api/walk/export", data=place | bus | dict(kind=kind))
        assert file.status_code == 200 and file.content.startswith(start)
    assert client.post("/api/walk", data=place | dict(services="Boat, 1, 4")).status_code == 422
    assert client.get("/walk").status_code == 200
