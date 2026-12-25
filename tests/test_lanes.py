"""Lane marking on roads drawn here, so that nothing private is needed to run it."""

import io
import json
import math

import ezdxf
import numpy as np
import pytest
import shapely
from fastapi.testclient import TestClient
from shapely.geometry import LineString, Point, box
from shapely.ops import linemerge, unary_union

from plan2cad import dwg
from plan2cad.model import DrawingError
from plan2cad.roads import job, lanes
from plan2cad.server import app

client = TestClient(app)


def kerbs(area, limit):
    """The outline of a road, without the ends where the drawing stops."""
    line = area.intersection(limit).boundary.difference(limit.boundary.buffer(0.01))
    line = linemerge(line) if line.geom_type != "LineString" else line
    return list(getattr(line, "geoms", [line]))


def straight(width, length=300, y=0.0):
    return [LineString([(0, y - width / 2), (length, y - width / 2)]),
            LineString([(0, y + width / 2), (length, y + width / 2)])]


def crossroads(half=3.5):
    limit = box(-150, -120, 150, 120)
    road = LineString([(-200, 0), (200, 0)]).buffer(half).union(
        LineString([(0, -200), (0, 200)]).buffer(half))
    return kerbs(road.buffer(6).buffer(-6), limit)


def drawing(lines, layer="KERB", unit=1.0, code=6, at=(0.0, 0.0)) -> bytes:
    doc = ezdxf.new("R2010", units=code)
    for g in lines:
        doc.modelspace().add_lwpolyline(
            [((x + at[0]) / unit, (y + at[1]) / unit) for x, y in g.coords],
            dxfattribs={"layer": layer})
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode()


def test_dual_carriageway_keeps_left():
    made = lanes.mark(straight(10.5, y=8) + straight(10.5, y=-8))
    assert {s.lanes for s in made.strips} == {3}
    ways = {round(p[1] / 8): round(math.cos(math.radians(way))) for p, way, _ in made.arrows}
    assert {v for k, v in ways.items() if k > 0} == {1}  # north side drives east
    assert {v for k, v in ways.items() if k < 0} == {-1}


def test_edge_line_runs_just_inside_the_kerb():
    lines = straight(10.5, y=8) + straight(10.5, y=-8)
    made = lanes.mark(lines)
    rim = unary_union(lines)
    far = [rim.distance(Point(p)) for g in made.solid for p in g.coords]
    assert max(abs(f - lanes.EDGE) for f in far) < 0.01
    assert sum(g.length for g in made.solid) == pytest.approx(1200, rel=0.02)


def test_street_without_median_has_both_directions():
    made = lanes.mark(straight(7))
    assert all(s.two_way for s in made.strips) and made.middle
    assert {round(math.cos(math.radians(way))) for _, way, _ in made.arrows} == {1, -1}
    assert max(abs(y) for g in made.middle for _, y in g.coords) < 0.02


def test_direction_can_be_set_by_hand():
    lines = straight(7)
    first, other = (lanes.mark(lines, ways=[(150, 1, way)]) for way in ("one-way", "reverse"))
    one, two = ({round(math.cos(math.radians(a[1]))) for a in m.arrows} for m in (first, other))
    assert len(one) == len(two) == 1 and one != two and not first.middle


def test_road_is_found_between_blocks_and_not_the_blocks():
    made = lanes.mark(crossroads())
    assert made.road.contains(Point(0, 0)) and made.road.contains(Point(100, 0))
    assert not made.road.contains(Point(60, 60))
    assert lanes.road_area(crossroads(), flip=True)[0].contains(Point(60, 60))


def test_kerbs_drawn_twice_or_in_tiny_pieces():
    lines = straight(10.5, y=8) + straight(10.5, y=-8)
    area = lanes.road_area(lines)[0].area
    assert lanes.road_area(lines + lines)[0].area == pytest.approx(area, rel=1e-3)
    pieces = []
    for g in lines:
        cuts = [0, 100, 100.02, 200, 300]
        pieces += [LineString([(a, g.coords[0][1]), (b, g.coords[0][1])])
                   for a, b in zip(cuts, cuts[1:])]
    made = lanes.mark(pieces)
    assert made.road.area == pytest.approx(area, rel=1e-3)
    assert {s.lanes for s in made.strips} == {3}


def test_curved_road_has_lanes_all_along():
    turn = np.linspace(0, math.pi / 2, 60)
    line = LineString([(0, 0), (200, 0), *((200 + 150 * math.sin(a), 150 - 150 * math.cos(a))
                                           for a in turn), (350, 300)])
    sides = [line.offset_curve(d) for d in (11, 1, -1, -11)]
    made = lanes.mark(sides, [line])
    assert sum(s.length for s in made.strips) > 0.95 * 2 * line.length
    assert {s.lanes for s in made.strips} == {3}


def test_nothing_to_mark_is_said_plainly():
    with pytest.raises(DrawingError):
        lanes.mark([])
    with pytest.raises(DrawingError):
        lanes.mark([LineString([(0, 0), (5, 0)])])


@pytest.mark.parametrize("unit, code", [(1.0, 6), (0.001, 4), (0.001, 6)])
def test_unit_comes_from_the_road_itself(unit, code):
    """The last case says metres in its header but is drawn in millimetres."""
    source = job.read(drawing(straight(10.5, y=8) + straight(10.5, y=-8), unit=unit, code=code,
                              at=(264000, 2556000)), "road.dxf")
    made = job.run(source)
    assert made.unit == pytest.approx(unit)
    assert job.summary(made)["edge_m"] == pytest.approx(1200, rel=0.02)


def _send(kind=None, **more):
    lines = straight(10.5, y=8) + straight(10.5, y=-8)
    where = "/api/lanes/export" if kind else "/api/lanes/mark"
    data = {**({"kind": kind} if kind else {}), **more}
    return client.post(where, files={"file": ("road.dxf", drawing(lines))}, data=data)


def test_page_gets_a_picture_and_amounts():
    reply = _send()
    assert reply.status_code == 200
    data = reply.json()
    assert data["kerb"] == ["KERB"] and data["summary"]["arrows"]["straight"] > 20
    assert len(data["drawing"]["roads"]) == 2 and data["drawing"]["studs"]


def test_export_keeps_the_drawing_and_adds_marking():
    assert _send("pdf").content[:5] == b"%PDF-"
    doc = ezdxf.read(io.StringIO(_send("dxf").content.decode()))
    found = {}
    for e in doc.modelspace():
        found[e.dxf.layer] = found.get(e.dxf.layer, 0) + 1
    assert found["KERB"] == 4 and found["LM-EDGE LINE"] >= 4 and found["LM-ARROW"] > 20
    again = ezdxf.read(io.StringIO(_send("dxf", title="Again").content.decode()))
    assert sum(e.dxf.layer == "LM-EDGE LINE" for e in again.modelspace()) == found["LM-EDGE LINE"]


@pytest.mark.skipif(not dwg.available(), reason="needs the LibreDWG tools")
def test_dwg_in_and_out():
    made = _send("dwg")
    assert made.status_code == 200 and made.content[:4] == b"AC10"
    reply = client.post("/api/lanes/mark", files={"file": ("road.dwg", made.content)})
    assert reply.status_code == 200 and reply.json()["kerb"] == ["KERB"]


@pytest.mark.parametrize("data", [
    {"ways": "x"}, {"ways": json.dumps([[0, 0, "up"]])}, {"kerb": "x"}, {"arrows": 1},
    {"kerb": json.dumps(["No such layer"])}, {"page": 0},
])
def test_wrong_values_are_refused(data):
    assert _send(**data).status_code == 422


def test_unreadable_files_are_refused():
    for name in ("a.dwg", "a.dxf", "a.pdf", "a.txt"):
        reply = client.post("/api/lanes/mark", files={"file": (name, b"not a drawing")})
        assert reply.status_code == 422 and reply.json()["detail"]["text"]


def test_shapes_are_valid():
    made = lanes.mark(crossroads())
    assert shapely.is_valid(made.road) and all(g.is_valid for g in made.solid)
