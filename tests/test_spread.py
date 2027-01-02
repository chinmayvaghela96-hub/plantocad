"""Free maps of a town: reading them, the road network, and growth on top of them."""

import struct
import zlib

import numpy as np
import pytest
import shapely

from plan2cad.model import DrawingError
from plan2cad.urban import grids, growth, region, spread
from tests.test_redraw import client


def _tiff(a, corner, step, big=False, tile=16):
    """A tiled TIFF of one band as the maps come, made by hand from TIFF 6.0."""
    rows, cols = a.shape
    parts = [zlib.compress(a[r:r + tile, c:c + tile].tobytes())
             for r in range(0, rows, tile) for c in range(0, cols, tile)]
    code, head = (16, "<HHQ") if big else (4, "<HHI")
    word = "<Q" if big else "<I"
    size = struct.calcsize(word)
    kind = {"u": 1, "i": 2, "f": 3}[a.dtype.kind]
    tags = {256: (4, [cols]), 257: (4, [rows]), 258: (3, [a.itemsize * 8]), 259: (3, [8]),
            277: (3, [1]), 322: (3, [tile]), 323: (3, [tile]), 324: (code, [0] * len(parts)),
            325: (4, [len(p) for p in parts]), 339: (3, [kind]),
            33550: (12, [step[0], step[1], 0.0]),
            33922: (12, [0.0, 0.0, 0.0, corner[0], corner[1], 0.0])}
    sizes = {3: ("H", 2), 4: ("I", 4), 12: ("d", 8), 16: ("Q", 8)}
    start = 16 if big else 8
    table = start + (8 if big else 2) + len(tags) * (20 if big else 12) + size
    place, extra = {}, table
    for t, (k, v) in tags.items():
        if sizes[k][1] * len(v) > size:
            place[t], extra = extra, extra + sizes[k][1] * len(v)
    at, offsets = extra, []
    for p in parts:
        offsets.append(at)
        at += len(p)
    tags[324] = code, offsets
    out = struct.pack("<2sHHHQ", b"II", 43, 8, 0, 16) if big else struct.pack("<2sHI", b"II", 42, 8)
    out += struct.pack("<Q" if big else "<H", len(tags))
    later = b""
    for t, (k, v) in tags.items():
        raw = struct.pack(f"<{len(v)}{sizes[k][0]}", *v)
        out += struct.pack(head, t, k, len(v)) + (
            struct.pack(word, place[t]) if t in place else raw.ljust(size, b"\0"))
        later += raw if t in place else b""
    return out + struct.pack(word, 0) + later + b"".join(parts)


@pytest.fixture
def world(monkeypatch):
    """The servers give these files and nothing else."""
    files = {}
    monkeypatch.setattr(grids, "_bytes", lambda url, first, count: files[url][first:first + count])
    monkeypatch.setattr(grids, "_KEPT", type(grids._KEPT)())
    return files


@pytest.mark.parametrize("big, kind", [(False, "<u2"), (True, "<f8")])
def test_a_window_is_read_from_the_tiles(world, big, kind):
    step = (1 / 1200, 1 / 1200)
    a = np.random.default_rng(1).integers(0, 5000, (64, 64)).astype(kind)
    world[grids._address("people", 2020)] = _tiff(a, (72.0, 23.0), step, big)
    f = grids.header("x", world[grids._address("people", 2020)])
    assert (f.wide, f.high, f.tile) == (64, 64, (16, 16)) and f.corner == (72.0, 23.0)
    lat, lon = 23.0 - 32 / 1200, 72.0 + 32 / 1200
    got = grids.window("people", 2020, lat, lon, 1000, 100)
    assert got.shape == (20, 20)
    # People of the same rectangle, counted in the source: its cells are 92.7 x 85.3 m.
    up, side = grids._metres(lat)
    rows, cols = 1000 / up * 1200, 1000 / side * 1200
    weight = np.outer(*(np.clip(np.minimum(np.arange(64) + 1, 32 + n)
                                - np.maximum(np.arange(64), 32 - n), 0, 1) for n in (rows, cols)))
    assert got.sum() == pytest.approx((a * weight).sum(), rel=0.02)


def test_covered_land_is_a_part_and_north_is_on_top(world):
    step = (1 / 1200, 1 / 1200)
    cell = np.prod([d * v for d, v in zip(step, grids._metres(23.0 - 32 / 1200))])
    a = np.zeros((64, 64), "<u2")
    a[:32] = round(cell / 2)  # half of the northern half is under buildings
    world[grids._address("built", 2010)] = _tiff(a, (72.0, 23.0), step)
    got = grids.window("built", 2010, 23.0 - 32 / 1200, 72.0 + 32 / 1200, 1000, 100)
    assert got[:9].mean() == pytest.approx(0.5, abs=0.01) and got[11:].max() == 0


def test_wrong_wishes_and_broken_files_are_refused(world):
    with pytest.raises(DrawingError, match="years"):
        grids.window("built", 2025, 23, 72, 1000)  # a forecast of the source, no observation
    with pytest.raises(DrawingError, match="latitude|degrees"):
        grids.window("built", 2020, 80, 72, 1000)
    world[grids._address("built", 2020)] = b"<html>busy</html>" * 20
    with pytest.raises(DrawingError, match="did not answer"):
        grids.window("built", 2020, 23, 72, 1000)


def _map(ways, extra=()):
    """Nodes at a hundred metres, ways by their letters."""
    up, side = grids._metres(23.0)
    spots = {"a": (-9, 0), "b": (0, 0), "c": (5, 0), "d": (9, 0), "e": (0, 9), "f": (0, -9),
             "g": (9, 9)}
    nodes = [{"type": "node", "id": ord(k), "lat": 23 + y * 100 / up, "lon": 72 + x * 100 / side}
             for k, (x, y) in spots.items()]
    return {"elements": nodes + [
        {"type": "way", "id": n, "nodes": [ord(c) for c in s], "tags": {"highway": k, **t}}
        for n, (s, k, t) in enumerate(ways, 1)] + list(extra)}


def test_roads_become_a_network():
    place = region.read(_map([("ab", "primary", {"lanes": "4"}), ("bcd", "primary", {"lanes": "4"}),
                              ("eb", "secondary", {}), ("bf", "secondary", {}),
                              ("dg", "tertiary", {}), ("ge", "tertiary", {"maxspeed": "40"}),
                              ("fa", "residential", {})]), 23, 72, 1000)
    assert len(place.streets) == 6  # the lane is no main road
    assert [(s.lanes, s.known) for s in place.streets[:3]] == [(4, True), (4, True), (2, False)]
    spots, pieces = region.network(place)
    assert len(spots) == 6 and len(pieces) == 6  # c is only a bend
    assert sorted(round(p.long) for p in pieces) == pytest.approx([900] * 6, abs=5)


def test_a_road_that_cannot_be_left_is_no_part_of_the_network():
    ways = [("ab", "primary", {}), ("be", "primary", {}), ("bd", "primary", {"oneway": "yes"})]
    spots, pieces = region.network(region.read(_map(ways), 23, 72, 1000))
    assert len(spots) == 3 and len(pieces) == 2
    back = region.read(_map([("bd", "primary", {"oneway": "-1"})]), 23, 72, 1000).streets[0]
    assert back.one_way and back.points[0][0] > back.points[-1][0]
    with pytest.raises(DrawingError, match="no main roads"):
        region.read(_map([("ab", "service", {})]), 23, 72, 1000)


def test_lakes_with_islands_and_protected_land():
    up, side = grids._metres(23.0)
    extra, number = [], 1000
    for n, r in enumerate((500, 100)):
        ring = []
        for x, y in ((-r, -r), (r, -r), (r, r), (-r, r)):
            number += 1
            ring.append(number)
            extra.append({"type": "node", "id": number, "lat": 23 + y / up, "lon": 72 + x / side})
        extra.append({"type": "way", "id": 90 + n, "nodes": ring + ring[:1]})
    extra.append({"type": "relation", "id": 1, "tags": {"natural": "water"}, "members": [
        {"type": "way", "ref": 90, "role": "outer"}, {"type": "way", "ref": 91, "role": "inner"}]})
    place = region.read(_map([("ab", "primary", {})], extra), 23, 72, 1000)
    assert place.water.area == pytest.approx(1e6 - 4e4, rel=1e-3) and place.kept.is_empty
    grid = region.painted(place.water, 1000, 100)
    assert grid.sum() == 100 - 4 and not grid[9:11, 9:11].any()


def test_distance_and_slope_by_hand():
    far = region.distance([np.array([[-1000.0, 50], [1000, 50]])], 1000, 100)
    assert far[:, 5] == pytest.approx(np.abs(np.arange(950, -1000, -100) - 50), abs=34)
    plane = np.add.outer(np.arange(6) * 10.0, np.zeros(6))  # 10 m down for each 100 m
    assert region.slopes(plane, 100) == pytest.approx(np.degrees(np.arctan(0.1)))


def test_the_town_that_is_always_there():
    s = region.sample()
    small = region.survey(s.place.lat, s.place.lon, 5000)  # no internet is asked
    assert small.ground.shape == (100, 100) and small.place.reach == 5000
    assert small.people[2020].sum() == pytest.approx(s.people[2020][50:150, 50:150].sum())
    assert 6.0e6 < s.people[2010].sum() < 6.5e6  # the census of 2011 has 6.36 million in the town
    assert (s.trade <= s.cover[2020] + 0.006).all()
    again = region.unpack(region.pack(s))
    assert np.array_equal(again.people[2010], s.people[2010])
    assert shapely.equals(again.place.water, s.place.water)


def test_growth_learns_from_the_past_and_beats_the_edge():
    t = spread.town(*(region.sample().place.lat, region.sample().place.lon), 5000)
    f = spread.solve(t, spread.Wish(5000, runs=10))
    assert f.test.years == (2010, 2020) and f.test.finds_places
    assert f.test.model.merit > 1.3 * f.test.edge.merit
    assert sum(f.annual_cells) == pytest.approx(
        1.5 * (t.maps[2].built.sum() - t.maps[1].built.sum()), abs=1)
    assert not (f.probability[t.drivers.protected & ~t.maps[2].built] > 0).any()
    more = spread.solve(t, spread.Wish(5000, 2030, people=90_000, density=150, runs=3))
    assert sum(more.annual_cells) == 600  # 90,000 people at 150 on a hectare
    with pytest.raises(DrawingError, match="2021"):
        spread.solve(t, spread.Wish(5000, 2020))


def test_what_stands_in_a_cell_helps_to_say_where_building_goes_on():
    """Half built cells fill up first. Without the cover the method cannot know which."""
    rng = np.random.default_rng(4)
    cover = rng.random((60, 60)) * 0.5
    old = cover > 0.45
    new = old | (cover > 0.35)
    zero = np.zeros((60, 60))
    d = growth.Drivers(zero, zero, zero, np.zeros((60, 60), bool))
    last = new | (cover > 0.3)
    s = growth.Settings(runs=5, temperature=None)
    got = growth.solve([growth.Map(2000, 100, old, cover), growth.Map(2010, 100, new, cover),
                        growth.Map(2020, 100, last, cover)], d, land_m2=[0.0], settings=s)
    plain = growth.solve([growth.Map(2000, 100, old), growth.Map(2010, 100, new),
                          growth.Map(2020, 100, last)], d, land_m2=[0.0], settings=s)
    assert got.test.model.merit > 0.45 and got.test.model.allocation < 0.03
    assert got.test.model.merit > 3 * plain.test.model.merit
    with pytest.raises(DrawingError, match="cover"):
        growth.solve([growth.Map(2000, 100, old, cover), growth.Map(2010, 100, new)], d,
                     land_m2=[0.0])


def test_the_tool_and_its_files():
    form = {"lat": 23.03, "lon": 72.58, "reach": 3, "until": 2030}
    got = client.post("/api/growth", data=form)
    assert got.status_code == 200, got.text
    d = got.json()
    assert d["facts"]["growth.land"] >= 0 and d["checks"]
    assert any("Human Settlement" in n for n in d["notes"])
    for kind in ("pdf", "dxf", "xlsx"):
        assert client.post("/api/growth/export", data=form | {"kind": kind}).is_success
    for wrong in ({"way": "land"}, {"way": "people"}, {"way": "up"}, {"until": 1999}):
        assert client.post("/api/growth", data=form | wrong).status_code == 422
