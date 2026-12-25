"""The parking layouts, checked by geometry that knows nothing of how they were found."""

import io
import random

import ezdxf
import numpy as np
import pytest
import shapely
from fastapi.testclient import TestClient
from shapely import affinity
from shapely.geometry import Polygon, box

from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site import land, parking


def proven(outline, solids, wish):
    """A layout that holds on the ground: nothing overlaps and every car can leave."""
    r = parking.solve(outline, solids, wish)
    room = outline.buffer(0.02)
    stands = shapely.union_all([*r["solids"], *([r["ramp"].shape] if r["ramp"] else [])])
    shapes = [s.shape for s in r["spaces"]]
    drive = r["drive"]
    whole = shapely.union_all([drive, r["ramp"].platform]) if r["ramp"] else drive
    assert room.covers(drive), "a lane leaves the level"
    assert drive.intersection(stands).area < 0.05, "a lane runs through a column"
    tree = shapely.STRtree(shapes)
    for i, s in enumerate(r["spaces"]):
        assert room.covers(s.shape), f"{s.kind} leaves the level"
        assert s.shape.intersection(stands).area < 0.02, f"{s.kind} stands in a column"
        assert s.shape.intersection(whole).area < 0.05, f"{s.kind} stands in a lane"
        for j in tree.query(s.shape):
            assert j <= i or shapes[j].intersection(s.shape).area < 0.02, (
                s.kind, r["spaces"][j].kind)
    # A strip of 2.9 m must lead from the gate to the front of every car.
    parts = shapely.get_parts(whole.buffer(-1.45))
    start = r["ramp"].platform.centroid if r["ramp"] else r["gate"].centroid
    home = min(parts, key=lambda p: p.distance(start)).buffer(
        1.5, join_style="mitre")
    for s in r["spaces"]:
        if s.kind in ("car", "wide", "loading"):
            front = s.shape.buffer(0.05).intersection(home).area / 0.05
            assert front > 2.3, f"a {s.kind} has no lane, {front:.2f}"
    cars = [s for s in r["spaces"] if s.kind in ("car", "wide")]
    assert all(s.shape.area >= 2.5 * 5.5 - 0.01 for s in cars)
    return r, len(cars)


def test_the_most_cars_by_hand():
    # Two rows of ten along one lane; a pair of wide spaces takes the room of four, less 1.6 m.
    r, cars = proven(land.typed(16.5, 25), [], parking.Wish())
    assert cars == 18 and r["pairs"] == 1
    assert r["found"].drive.area == pytest.approx(5.5 * 25, abs=0.5)
    # 11 m takes one row beside the lane: eight cars, of which four make a wide pair.
    assert proven(land.typed(11, 20), [], parking.Wish())[1] == 6
    # 6 m wide: a lane of 3 m and cars one behind the other.
    assert proven(land.typed(5.5, 36.2), [], parking.Wish())[1] == 6


@pytest.mark.parametrize(("size", "wish"), [
    ((60, 40), parking.Wish("inside", "shops", 3000, bikes=60, every=8)),
    ((40, 60), parking.Wish("inside", every=8.2)),
    ((22, 30), parking.Wish("inside", rise=3)),
    ((48, 32), parking.Wish("basement", "flats", 3500, every=8.1)),
    ((90, 60), parking.Wish("ground", "shops", 4200, bikes=150)),
])
def test_levels_with_columns_ramps_and_loading(size, wish):
    shape = land.typed(*size)
    r, cars = proven(shape, parking.typed_columns(shape, wish), wish)
    assert cars > 0 and r["area"] / cars < 60
    assert r["bikes"] >= wish.bikes or r["short"]["bikes"]


@pytest.mark.parametrize(("size", "every", "least"), [
    ((60, 45), 8.5, 73), ((45, 60), 8.5, 74), ((60, 40), 0, 82), ((40, 40), 0, 48)])
def test_a_ramp_does_not_leave_half_of_the_level_empty(size, every, least):
    shape, wish = land.typed(*size), parking.Wish("inside", every=every)
    r, cars = proven(shape, parking.typed_columns(shape, wish), wish)
    assert cars >= least


@pytest.mark.parametrize("seed", range(12))
def test_strange_levels_hold(seed):
    rng = random.Random(seed)
    w, d = rng.uniform(18, 60), rng.uniform(18, 60)
    shape = Polygon([(0, 0), (w, rng.uniform(-4, 4)), (w + rng.uniform(-9, 9), d),
                     (rng.uniform(-9, 9), d + rng.uniform(-5, 5))])
    if seed % 3 == 0:  # an L
        shape = shape.difference(box(w * 0.6, d * 0.55, w * 2, d * 2))
    shape = affinity.rotate(shape, rng.uniform(0, 90), origin=(0, 0))
    solids = []
    if seed % 2:
        x0, y0, x1, y1 = shape.bounds
        grid = [box(x, y, x + 0.5, y + 0.5) for x in np.arange(x0, x1, 8.4)
                for y in np.arange(y0, y1, 8.4)]
        core = affinity.translate(box(-3, -4, 3, 4), *shape.centroid.coords[0])
        solids = [g for g in grid if shape.covers(g) and not g.intersects(core)] + [core]
        solids = [s for s in solids if shape.covers(s)]
    sides = len(land.sides(shape))
    wish = parking.Wish(roads=(rng.randint(1, sides),))
    try:
        proven(shape, solids, wish)
    except DrawingError as exc:
        assert "entrance" in str(exc)


def test_columns_and_core_are_read_from_a_drawing():
    doc = ezdxf.new("R2010", units=6)
    space = doc.modelspace()
    space.add_lwpolyline([(100, 100), (140, 100), (140, 133), (100, 133)], close=True,
                         dxfattribs={"layer": "SLAB"})
    for x in range(5):
        for y in range(5):
            a, b = 100.2 + x * 9.7, 100.2 + y * 7.9
            space.add_lwpolyline([(a, b), (a + 0.4, b), (a + 0.4, b + 0.6), (a, b + 0.6)],
                                 close=True, dxfattribs={"layer": "S-COL"})
    space.add_lwpolyline([(118, 112), (124, 112), (124, 118), (118, 118)], close=True,
                         dxfattribs={"layer": "LIFT CORE"})
    space.add_lwpolyline([(130, 101), (132.5, 101), (132.5, 106.5), (130, 106.5)], close=True,
                         dxfattribs={"layer": "PARKING"})
    stream = io.StringIO()
    doc.write(stream)
    content = doc.encode(stream.getvalue())
    levels, _ = parking.read(content, "level.dxf")
    outline, solids = levels[0]
    assert outline.area == pytest.approx(40 * 33)  # one of the 25 columns is in the core
    assert sum(s.area < 1 for s in solids) == 24 and sum(s.area > 30 for s in solids) == 1
    client = TestClient(app)
    reply = client.post("/api/parking", files={"file": ("level.dxf", content)},
                        data={"use": "flats", "built": 4000})
    assert reply.status_code == 200, reply.text
    made = reply.json()
    assert any("car spaces" in c["text"] and c["ok"] for c in made["checks"])
    assert any("core" in c["text"] for c in made["checks"])
    file = client.post("/api/parking/export", files={"file": ("level.dxf", content)},
                       data={"kind": "dxf"})
    assert file.status_code == 200
    layers = {e.dxf.layer for e in ezdxf.read(io.StringIO(file.content.decode())).modelspace()}
    assert {"CAR SPACES", "COLUMNS", "LANE"} <= layers


def test_a_level_drawn_as_walls_with_its_gate_on_another_side():
    doc = ezdxf.new("R2010", units=6)
    space = doc.modelspace()
    # Walls of 300 mm around 24 x 17 m, open for 6 m on the right, drawn with single lines.
    outer = [(24, 5), (24, 0), (0, 0), (0, 17), (24, 17), (24, 11)]
    inner = [(23.7, 5), (23.7, 0.3), (0.3, 0.3), (0.3, 16.7), (23.7, 16.7), (23.7, 11)]
    for line in (outer, inner):
        for a, b in zip(line, line[1:], strict=False):
            space.add_line([v * 1000 for v in a], [v * 1000 for v in b],
                           dxfattribs={"layer": "WALL"})
    for y in (5, 11):
        space.add_line((23700, y * 1000), (24000, y * 1000), dxfattribs={"layer": "WALL"})
    stream = io.StringIO()
    doc.write(stream)
    content = stream.getvalue().encode()
    levels, notes = parking.read(content, "basement.dxf")
    outline, _ = levels[0]
    assert outline.area == pytest.approx(23.4 * 16.4, rel=0.03) and "outer walls" in notes[0]
    reply = TestClient(app).post("/api/parking", files={"file": ("basement.dxf", content)})
    assert reply.status_code == 200, reply.text
    empty = ezdxf.new("R2010", units=6)
    empty.modelspace().add_line((0, 0), (5000, 0))
    stream = io.StringIO()
    empty.write(stream)
    with pytest.raises(DrawingError, match="No parking level"):
        parking.read(stream.getvalue().encode(), "empty.dxf")


def test_the_sheet_says_what_the_rules_ask():
    shape = land.typed(60, 40)
    wish = parking.Wish("ground", "shops", 5000, plot=2400)
    said = {c["text"]: c["ok"] for c in parking.draw(shape, [], wish).checks}
    # 50% of 5,000 and a fifth of that for visitors is 3,000 sq m; one level holds less.
    assert any("ask for 3000 sq m" in t and "2 levels" in t for t in said)
    assert any(t.startswith("5 of 5 loading") and ok for t, ok in said.items())
    small = parking.draw(shape, [], parking.Wish(wide=2.3, lane=5))
    assert [c["ok"] for c in small.checks if "must be" in c["text"]] == [False, False]
