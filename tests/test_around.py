"""Site analysis, without the internet: a stored real place, and small places with known answers."""

import math

import numpy as np
import pytest
import shapely
from fastapi.testclient import TestClient
from shapely.geometry import Point, box

from plan2cad.server import app
from plan2cad.site import analysis, around, sun

client = TestClient(app)
AHMEDABAD = 23.03, 72.55


def small(*things, lat=AHMEDABAD[0], lon=AHMEDABAD[1], reach=1000):
    """A map of (tags, points in metres, closed)."""
    ky, kx = around._metres(lat)
    out, n = [], 0
    for tags, points in things:
        ids = []
        for x, y in points:
            n += 1
            ids.append(n)
            out.append({"type": "node", "id": n, "lat": lat + y / ky, "lon": lon + x / kx})
        if len(points) > 1:
            if points[0] == points[-1]:
                ids[-1] = ids[0]
            n += 1
            out.append({"type": "way", "id": n, "nodes": ids, "tags": tags})
        else:
            out[-1]["tags"] = tags
    return around.read({"elements": out}, lat, lon, reach)


def ring(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


ROAD = ({"highway": "residential", "name": "A", "width": "9"}, [(-200, 0), (200, 0)])


def minutes(text):
    h, m = text.split(":")
    return int(h) * 60 + int(m)


@pytest.mark.parametrize("day, up, down", [("21 December", "7:16", "17:58"),
                                           ("21 June", "5:54", "19:27")])
def test_sunrise_in_ahmedabad(day, up, down):
    n, lat, lon = sun.DAYS[day], *AHMEDABAD
    first = sun.rise(lat, n)
    assert abs(minutes(sun.clock(first, n, lon)) - minutes(up)) <= 2
    assert abs(minutes(sun.clock(24 - first, n, lon)) - minutes(down)) <= 2


def test_the_sun_at_noon():
    for lat in (0, 23.03, 51.5, -33.9):
        for day, tilt in ((172, 23.44), (355, -23.44)):
            v = sun.to(lat, day, 12)
            assert math.degrees(math.asin(v[2])) == pytest.approx(90 - abs(lat - tilt), abs=0.1)
            assert abs(v[0]) < 1e-9 and np.hypot(*v[:2]) ** 2 + v[2] ** 2 == pytest.approx(1)
    assert sun.to(23, 80, 9)[0] > 0 > sun.to(23, 80, 15)[0]  # east in the morning


def test_a_shadow_has_the_right_length():
    s = sun.to(23.03, 355, 12)
    shape = sun.shadow(box(0, 0, 10, 10), 10, s)
    long = 10 / math.tan(math.asin(s[2]))
    assert shape.bounds == pytest.approx((0, 0, 10, 10 + long), abs=1e-6)
    assert shape.area == pytest.approx(100 + 10 * long)


def test_hours_of_sun_agree_with_drawn_shadows():
    place = small(({"building": "yes", "building:levels": "10"}, ring(-30, -45, 30, -30)),
                  ({"building": "yes", "height": "12 m"}, ring(20, -10, 40, 20)))
    assert [(b.high, b.known) for b in place.buildings] == [(30, True), (12, True)]
    plot, day, step = box(-10, -10, 10, 10), 355, 0.25
    free, lit = analysis.light(place, plot, day)
    side = np.linspace(-10, 10, 9)[1:-1]
    grid = [Point(a, b) for a in side for b in side]
    first, slow = sun.rise(place.lat, day), 0.0
    for hour in np.arange(first + step / 2, 24 - first, step):
        s = sun.to(place.lat, day, hour)
        if s[2] > math.sin(math.radians(5)):
            dark = shapely.union_all([sun.shadow(b.shape, b.high, s) for b in place.buildings])
            slow += step * sum(not dark.covers(p) for p in grid) / len(grid)
    assert lit == pytest.approx(slow, abs=0.02) and lit < 0.7 * free


def test_the_shade_over_a_window():
    deep, lit = analysis.shade(23.03, [3, 4, 5, 6])
    # Noon on 1 April is the worst: the sun must not come under the shade.
    v = sun.to(23.03, 91, 12)
    assert deep >= 1.2 * -v[1] / v[2] > deep - 0.05 and 0.5 < lit < 0.8


def test_distances_of_the_rules():
    place = small(
        ROAD,
        ({"waterway": "canal", "name": "C"}, [(-200, 35), (200, 35)]),
        ({"power": "line", "voltage": "66000"}, [(-200, 40), (200, 40)]),
        ({"railway": "rail"}, [(-200, -30), (200, -30)]),
        ({"historic": "monument", "name": "Old gate"}, [(0, -80)]))
    made = analysis.make(place, analysis.Wish(0, 14.5, 10, 20))
    said = {c["text"]: c["ok"] for c in made[0].checks}
    # The plot lies from y = 4.5 to 24.5: canal 10.5 m, line 15.5 m, rail 34.5 m away.
    assert [ok for t, ok in said.items() if t.startswith("A canal is 10.5 m")] == [True]
    assert any(t.startswith("An electric line (66 kV) is 15.5 m") and ok for t, ok in said.items())
    assert any(t.startswith("A railway is 34.5 m") and ok is None for t, ok in said.items())
    assert any("Old gate is 8" in t and ok is None for t, ok in said.items())
    near = analysis.make(place, analysis.Wish(0, 19.5, 10, 30, turn=0))[0]
    assert any("canal" in c["text"] and c["ok"] is False for c in near.checks)
    assert any("66 kV" in c["text"] and c["ok"] is False for c in near.checks)


def test_the_plot_keeps_off_roads_and_along_them():
    place = small(ROAD, ({"highway": "residential"}, [(6, 0), (6, 200)]))
    plot, road = analysis.stand(place, analysis.Wish(16, 6, 20, 25))
    assert plot.area == pytest.approx(500) and road.name == "A"
    assert all(plot.intersection(w.line.buffer(w.size / 2)).area < 1 for w in place.roads)
    assert plot.distance(Point(16, 6)) < 12


def test_ground_that_falls():
    axis = np.arange(-500, 501, 25.0)
    x, y = np.meshgrid(axis, axis)
    grid = np.stack([x, y, 50 - 0.02 * x], -1)
    down, fits = analysis.slope(grid)
    assert down == pytest.approx([0.02, 0]) and fits == pytest.approx(1)
    assert analysis._level(grid, 110, 30) == pytest.approx(47.8)
    assert analysis._band(grid, 45, 50).area == pytest.approx(250 * 1000)
    place = small(ROAD)
    place.ground = grid
    sheet = next(d for d in analysis.make(place, analysis.Wish()) if d.name == "Ground")
    assert "falls to the east, about 1 in 50" in sheet.checks[0]["text"]


def test_the_wind_is_counted():
    hours = [f"2025{m:02d}{d:02d}{h:02d}" for m in range(1, 13) for d in range(1, 29)
             for h in range(24)]
    names = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
    usual = {k: {m: 20.0 + (10 if m in ("APR", "MAY", "JUN", "MAR") else 0) for m in names}
             for k in ("T2M", "T2M_MAX", "T2M_MIN", "RH2M")}
    usual["PRECTOTCORR"] = {m: 9.0 if m in ("JUL", "AUG", "SEP") else 0.0 for m in names}
    hot = {t: int(t[4:6]) in (3, 4, 5, 6) for t in hours}
    w = around.digest(23, usual, {
        "WS10M": {t: 4.0 for t in hours}, "WD10M": {t: 225.0 if hot[t] else 1.0 for t in hours},
        "ALLSKY_SFC_SW_DNI": {t: 0.0 for t in hours},
        "ALLSKY_SFC_SW_DIFF": {t: 100.0 for t in hours}}, 2025)
    assert w["months"] == {"hot": [2, 3, 4, 5], "wet": [6, 7, 8], "cool": w["months"]["cool"]}
    assert analysis.main_wind(w["roses"]["hot"]) == ("SW", 1.0, True)
    assert analysis.main_wind(w["roses"]["wet"]) == ("N", 1.0, True)
    assert w["walls"]["hot"] == [1.2] * 8  # half the sky: 50 W for 24 hours
    assert w["rain"][6] == 279.0


def test_hills_are_warmer_below():
    place = small(ROAD, lat=32.24, lon=77.19)
    axis = np.arange(-500, 501, 25.0)
    place.ground = np.stack([*np.meshgrid(axis, axis), np.full((41, 41), 1900.0)], -1)
    place.weather = around._sample()[1].weather | {"level": 3900}
    plot, _ = analysis.stand(place, analysis.Wish())
    up = analysis._lifted(place, plot)
    assert up["lifted"] == 13.0 and up["warm"][0] == pytest.approx(place.weather["warm"][0] + 13)


def test_names_that_cannot_be_written():
    assert around._name({"name": "मंदिर"}) == "" and around._name({"name": "Café"}) == "Café"


def test_the_page_makes_every_file():
    form = {"lat": 23.0262, "lon": 72.5535}
    made = client.post("/api/site", data=form).json()
    assert made["sheets"] == ["Surroundings", "Shadows", "Sun", "Wind and rain", "Ground"]
    assert made["view"]["parts"] and any("OpenStreetMap" in n for n in made["notes"])
    for n in (2, 3, 4, 5):
        sheet = client.post("/api/site", data=form | {"sheet": n}).json()
        assert sheet["sheet"] == n and sheet["checks"] and sheet["art"]
    moved = client.post("/api/site", data=form | {"x": 150, "y": -100}).json()
    assert math.dist(moved["plot"], (150, -100)) < 45
    for kind in ("pdf", "dxf", "xlsx", "dae"):
        assert client.post("/api/site/export", data=form | {"kind": kind}).is_success
    assert client.post("/api/site", data={"lat": 95, "lon": 0}).status_code == 422


def test_a_dead_server_is_said_plainly(monkeypatch):
    def dead(*_, **__):
        raise OSError("no network")

    monkeypatch.setattr(around.osm, "_request", dead)
    reply = client.post("/api/site", data={"lat": 10.123, "lon": 76.5})
    assert reply.status_code == 422 and "Try again" in reply.json()["detail"]
