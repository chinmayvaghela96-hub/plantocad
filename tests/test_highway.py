"""Road design: every rule against the printed codes, every volume against one worked by hand."""

import io
import math
from pathlib import Path

import ezdxf
import numpy as np
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site import curves, highway, survey
from plan2cad.site.curves import KINDS, Rules
from plan2cad.site.highway import Wish

client = TestClient(app)
EXAMPLES = Path(survey.__file__).parents[1] / "static" / "examples"
TOWN = Rules(KINDS["main"], "plain", 60)


def field(level, long=400.0, half=30.0, every=8.0) -> survey.Points:
    x, y = np.meshgrid(np.arange(-20, long + 21, every), np.arange(-half, half + 1, every / 2))
    xyz = np.c_[x.ravel(), y.ravel(), level(x.ravel(), y.ravel())].astype(float)
    return survey.Points(xyz, ["GL"] * len(xyz), [""] * len(xyz))


def straight(long=400.0):
    return np.array([(0.0, 0.0), (long, 0.0)]), np.zeros(2)


def test_transitions_are_those_of_the_printed_table():
    # IRC 86 (2018) table 8.3, plain and rolling.
    table = {30: {50: 50, 100: 25, 150: 20}, 40: {100: 45, 150: 30, 200: 25, 250: 20},
             50: {150: 45, 200: 35, 250: 30, 300: 25, 400: 20},
             60: {150: 65, 200: 50, 250: 40, 300: 35, 400: 25, 500: 20, 600: 20}}
    for speed, row in table.items():
        for radius, length in row.items():
            assert TOWN.ease(radius, speed) == length, (speed, radius)
    # The worked example of IRC 73 (2023), 6.7.4: 0.07 x 150 x 10.6 = 111 m.
    road = Rules(KINDS["highway"], "plain", 80, wide=7.0, apart=True)
    assert road.lift(250, 80) == 0.07 and road.wider(250) == pytest.approx(0.6)
    assert road.ease(250, 80) == 90  # comfort: 0.0215 x 80^3 / (0.516 x 250) = 85.3
    assert Rules(KINDS["highway"], "plain", 80, wide=10.0, apart=True).ease(250, 80) == 115


def test_radii_and_the_speed_they_allow():
    # IRC 86 table 8.2 and IRC 73 tables 6.1 and 6.2.
    assert [TOWN.tight(v) for v in (20, 30, 40, 50, 60)] == [20, 40, 70, 105, 150]
    assert TOWN.speed_for(149) == 50 and TOWN.speed_for(150) == 60
    high = Rules(KINDS["highway"], "plain", 100)
    assert high.tight(100) == 400 and high.tight(80) == 250 and high.speed_for(300) == 80
    assert Rules(KINDS["district"], "hilly", 40).tight(40) == 50
    # No slope needed beyond these, IRC 86 table 8.1 for a camber of 2.5 percent.
    for speed, radius in ((30, 160), (40, 285), (50, 445), (60, 640)):
        assert TOWN.lift(radius * 1.01, speed) == 0 and TOWN.lift(radius * 0.98, speed) > 0


def test_length_of_level_curves():
    # IRC 73 table 7.3 (N in percent), rounded up to 5 m, and table 7.5.
    for speed, top, dip in ((40, 4.6, 6.6), (60, 14.5, 14.9), (80, 38.4, 27.9), (100, 73.6, 41.5)):
        see = curves.STOP[speed]
        n = 1.2 * see / min(top, dip) / 1  # steep enough that the curve is longer than the view
        for k, summit in ((top, True), (dip, False)):
            made = curves.bend_length(n / 100, summit, see, speed)
            assert k * n * 0.985 <= made <= k * n * 1.015 + 5
    assert curves.bend_length(0.0079, True, 80, 60) == 0
    assert curves.bend_length(0.0081, True, 80, 60) == 40


def test_the_line_closes_and_is_smooth():
    way = np.array([(0, 0), (400, 0), (700, 300), (1200, 250), (1500, 600)], float)
    road, _ = curves.plan(way, TOWN)
    assert np.hypot(*(road.at(road.length)[0][0] - way[-1])) < 1e-6
    assert all(c.radius >= 150 and c.speed == 60 for c in road.curves)
    s = np.arange(0, road.length, 0.5)
    p, turn, bend = road.at(s)
    step = np.diff(p, axis=0)
    assert np.hypot(*step.T) == pytest.approx(0.5, abs=1e-4)
    # The curvature seen in the points is the one that was asked for.
    seen = np.diff(np.unwrap(np.arctan2(step[:, 1], step[:, 0]))) / 0.5
    assert np.abs(seen - bend[1:-1]).max() < 1e-4
    assert np.abs(np.diff(bend)).max() < 1.01 * 0.5 / (150 * 65)  # no jump: transitions
    # The bend passes the corner as far away as the text books say.
    c = road.curves[0]
    shift = c.ease ** 2 / (24 * c.radius)
    away = (c.radius + shift) / math.cos(c.angle / 2) - c.radius
    middle = road.at((c.points[0] + c.points[3]) / 2)[0][0]
    assert np.hypot(*(middle - c.at)) == pytest.approx(away, abs=0.01)


@pytest.mark.parametrize("way, kind, land, speed, step", [
    ([(0, 0), (400, 0), (700, 300), (1200, 250), (1500, 600)], "main", "plain", 60, 15),
    ([(0, 0), (80, 0), (150, 60), (260, 60), (300, 150)], "local", "plain", 30, 5),
    ([(0, 0), (100, 20), (130, 120), (250, 140), (270, 250), (400, 260)], "village", "hilly", 30,
     6)])
def test_a_measured_line_gives_its_bends_back(way, kind, land, speed, step):
    rules = Rules(KINDS[kind], land, speed)
    road, _ = curves.plan(np.array(way, float), rules)
    s = np.arange(0, road.length, step)
    seen = road.at(s)[0] + np.random.default_rng(5).normal(0, 0.03, (len(s), 2))
    got, gap = curves.follow(seen, rules)
    assert gap < 0.4 and len(got.curves) == len(road.curves)
    for a, b in zip(got.curves, road.curves):
        assert a.radius == pytest.approx(b.radius, rel=0.08)
        assert math.degrees(abs(a.angle - b.angle)) < 0.6


def test_the_road_leans_into_the_bend():
    way = np.array([(0, 0), (400, 0), (700, 300)], float)  # to the left
    road, _ = curves.plan(way, TOWN)
    a, b, d, e = road.curves[0].points
    left, right, wider = curves.falls(road, np.array([0, a, (b + d) / 2, e, road.length]), 0.025)
    assert left[0] == right[0] == -0.025 and left[-1] == right[-1] == -0.025
    assert right[1] == pytest.approx(0) and right[3] == pytest.approx(0)  # camber gone, IRC 6.4.5
    assert left[2] == pytest.approx(-0.04) and right[2] == pytest.approx(0.04)
    assert wider[2] == pytest.approx(0.6) and wider[0] == 0
    s = np.linspace(0, road.length, 4000)
    rise = np.abs(np.diff(curves.falls(road, s, 0.025)[1])).max() / np.diff(s)[0]
    assert rise * 3.8 <= 1 / 150 + 1e-6  # the edge climbs no faster than 1 in 150


def test_view_inside_a_bend():
    # The worked example of IRC 73, 6.6: R 400, S 90, lane 1.9 m from the middle.
    assert curves.setback(400, 200, 90, 1.9) == pytest.approx(4.44, abs=0.02)
    more = curves.setback(400, 200, 300, 1.9)  # case b, the view is longer than the curve
    assert more == pytest.approx(400 - 398.1 * math.cos(200 / 796.2)
                                 + 50 * math.sin(200 / 796.2))


def test_fill_of_a_dam_known_by_hand():
    """One lane 1 m over flat land: a bank whose area is worked out on paper."""
    wish = Wish(kind="village", lift=1.0, crust=0.5)
    road = highway.design(field(lambda x, y: 0 * x + 100, 1500), wish, straight(1500))
    mid = min(road.sections, key=lambda x: abs(x.s - 740))
    high = float(road.levels(mid.s)) - 100
    lane = 3.75 / 2
    edge = high - 0.025 * lane
    side = edge - 0.035 * 2
    area = 2 * ((high + edge) / 2 * lane - 0.5 * lane + (edge + side) / 2 * 2 - 0.2 * 2
                + side * side * 2 / 2)
    assert high == pytest.approx(1.0, abs=0.02)
    assert mid.fill - mid.cut == pytest.approx(area, abs=1e-6) and mid.cut < 1e-9
    assert mid.toes[0][0] == pytest.approx(lane + 2 + 2 * side)
    assert road.levels([0, road.line.length]) == pytest.approx([100, 100])  # joins what is there


def test_cut_into_a_hill_side():
    """Across a slope of 1 in 5 both halves are known triangles and strips."""
    road = highway.design(field(lambda x, y: 100 + 0.2 * y, 400), Wish(
        kind="village", lift=0.0, crust=0.5), straight())
    x = min(road.sections, key=lambda x: abs(x.s - 200))
    assert x.toes[0][1] == pytest.approx(100 + 0.2 * x.toes[0][0], abs=1e-6)
    assert x.toes[1][1] == pytest.approx(100 + 0.2 * x.toes[1][0], abs=1e-6)
    assert x.toes[0][0] > 0 > x.toes[1][0] and x.cut > 0 and x.fill > 0
    # Against a sum over thin strips of the same shapes.
    y = np.linspace(x.toes[1][0], x.toes[0][0], 400001)[1:-1]
    edge = 3.75 / 2
    surface = np.where(np.abs(y) < edge, 100 - 0.025 * np.abs(y) - 0.5, np.where(
        np.abs(y) < edge + 2, 100 - 0.025 * edge - 0.035 * (np.abs(y) - edge) - 0.2, 0))
    top = 100 - 0.025 * edge - 0.07
    out = np.abs(y) - edge - 2
    surface = np.where(out >= 0, np.where(y > 0, top + out, top - out / 2), surface)
    gap = 100 + 0.2 * y - surface
    wide = y[1] - y[0]
    assert x.cut == pytest.approx(np.clip(gap, 0, None).sum() * wide, abs=1e-3)
    assert x.fill == pytest.approx(np.clip(-gap, 0, None).sum() * wide, abs=1e-3)


@pytest.mark.parametrize("kind", list(KINDS))
def test_every_kind_keeps_its_rules_on_rolling_land(kind):
    points = survey.read((EXAMPLES / "new-road.csv").read_bytes(), "new-road.csv")
    line = highway.read_line((EXAMPLES / "new-road-line.csv").read_bytes(), "new-road-line.csv")
    road = highway.design(points, Wish(kind=kind), line)
    k, levels = KINDS[kind], road.levels
    slopes = np.abs(np.diff(levels.level) / np.diff(levels.at)) * 100
    assert slopes.max() <= k.grade[road.rules.land][1] + 1e-6
    if k.town:
        assert slopes.min() >= 0.3 - 1e-6
    ends = [0.0]
    for b in levels.bends:
        v = road.arrives(b.at)
        need = curves.bend_length(b.after - b.before, b.summit, road.rules.stop(v), v)
        assert b.length >= need or b.lamps
        assert b.at - b.length / 2 >= ends[-1] - 1e-6  # curves do not run into each other
        ends.append(b.at + b.length / 2)
    # Drive it: from an eye at 1.2 m everything 0.15 m high is seen in time to stop.
    s = np.arange(0, road.line.length, 2.0)
    z = levels(s)
    for i in range(0, len(s), 7):
        see = road.rules.stop(road.speed(s[i]))
        j = min(len(s) - 1, i + int(see / 2))
        if j > i + 1:
            ray = np.interp(s[i:j + 1], [s[i], s[j]], [z[i] + 1.2, z[j] + 0.15])
            assert (ray - z[i:j + 1]).min() > -0.02
    assert road.sections[0].s == 0 and road.sections[-1].s == pytest.approx(
        road.line.length, abs=0.001)
    assert max(np.diff([x.s for x in road.sections])) <= road.every * 1.3 + 0.001  # rest joined
    for x in road.sections:
        for at, level in x.toes:
            if x.known:
                assert np.interp(at, x.off, x.ground) == pytest.approx(level, abs=0.02)


def test_what_stands_in_the_way_is_named():
    points = field(lambda x, y: 100 + 0.004 * x, 400)
    more = [(200, 1, 100.8), (208, 1, 100.8), (208, 7, 100.8), (200, 7, 100.8), (120, 2, 100.5),
            (300, 25, 101)]
    codes = ["BLD1"] * 4 + ["TREE", "TREE"]
    points = survey.Points(np.vstack([points.xyz, more]), points.codes + codes,
                           points.names + [""] * 6)
    made = highway.draw(points, Wish(kind="local"), straight())[0]
    text = [c["text"] for c in made.checks if c["ok"] is None]
    assert "In the way of the road: building 1, tree 1" in text


def test_lines_from_lists_and_drawings():
    way, radii = highway.read_line(b"Point,Easting,Northing,Radius\n1,10,20,\n2,300,40,120\n"
                                   b"3,400,300,\n", "a.csv")
    assert way.tolist() == [[10, 20], [300, 40], [400, 300]] and radii.tolist() == [0, 120, 0]
    way, _ = highway.read_line(b"1 10 20\n2 300 40\n3 400 300\n", "a.txt")
    assert way.tolist() == [[10, 20], [300, 40], [400, 300]]
    doc = ezdxf.new()
    doc.modelspace().add_lwpolyline([(0, 0), (900, 0)], dxfattribs={"layer": "FENCE"})
    doc.modelspace().add_line((0, 0), (50, 0), dxfattribs={"layer": "ROAD-CL"})
    doc.modelspace().add_line((50, 0), (90, 30), dxfattribs={"layer": "ROAD-CL"})
    stream = io.StringIO()
    doc.write(stream)
    way, _ = highway.read_line(stream.getvalue().encode(), "a.dxf")
    assert sorted(map(tuple, way.tolist())) == [(0, 0), (50, 0), (90, 30)]


@pytest.mark.parametrize("given, words", [
    (None, "Where shall the road run"),
    ((np.array([(5000.0, 0.0), (5400.0, 0.0)]), np.zeros(2)), "does not lie on the survey"),
    ((np.array([(0.0, 0.0), (12.0, 0.0)]), np.zeros(2)), "at least 30 m")])
def test_clear_words_when_it_cannot_be_done(given, words):
    with pytest.raises(DrawingError, match=words):
        highway.design(field(lambda x, y: 100 + 0.01 * x), Wish(), given)


def test_too_steep_ground_is_refused_with_numbers():
    with pytest.raises(DrawingError, match=r"15\.\d%.*4% is allowed"):
        highway.design(field(lambda x, y: 100 + 0.15 * x), Wish(land="plain"), straight())


def test_page_and_every_file():
    def files():
        return {"file": ("new-road.csv", (EXAMPLES / "new-road.csv").read_bytes()),
                "line": ("new-road-line.csv", (EXAMPLES / "new-road-line.csv").read_bytes())}

    assert client.get("/highway").status_code == 200
    first = client.post("/api/highway", files=files(), data={"road": "local"}).json()
    assert first["sheets"][0].startswith("Road plan") and "view" in first
    second = client.post("/api/highway", files=files(), data={"road": "local", "sheet": 2}).json()
    assert second["sheet"] == 2 and any("LONG SECTION" in a["text"] for a in second["art"])
    got = {k: client.post("/api/highway/export", files=files(), data={"road": "local", "kind": k})
           for k in ("pdf", "dxf", "xlsx", "dae")}
    assert all(r.status_code == 200 for r in got.values())
    book = load_workbook(io.BytesIO(got["xlsx"].content))
    out = {s.title: list(s.values) for s in book}
    rows = [r for r in out["Setting out"][3:] if isinstance(r[1], (int, float))]
    doc = ezdxf.read(io.StringIO(got["dxf"].text))
    middle = [e for e in doc.modelspace().query('LWPOLYLINE[layer=="CENTRE-LINE"]')]
    way = max(middle, key=len)
    ends = np.array([p[:2] for p in way.get_points()])
    assert np.hypot(*(ends[0] - rows[0][1:3])) < 0.001  # the drawing lies at true coordinates
    assert np.hypot(*(ends[-1] - rows[-1][1:3])) < 0.001
    table = [r for r in out["Earthwork by section"][3:] if isinstance(r[1], (int, float))]
    assert table[-1][5] == pytest.approx(sum(r[3] for r in table), abs=0.05)
    for data in ({"road": "x"}, {"road": "main", "speed": 100}, {"every": 2}, {"wide": 1}):
        assert client.post("/api/highway", files=files(), data=data).status_code == 422
