"""Wind through rooms, against the worked and measured cases of FSEC-CR-163-86, section 2.7."""

import math
import random
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import box

from plan2cad.light import air
from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site.rooms import Opening, Plan, Room

client = TestClient(app)
FOOT = 0.3048


@pytest.mark.parametrize("angle, ratio, printed", [
    (93, 1.56, -0.337), (177, 0.64, -0.337), (42, 0.64, 0.347), (40, 1.56, 0.387),
    (130, 0.64, -0.742), (140, 1.56, -0.376), (50, 0.64, 0.245), (28, 1.56, 0.487),
    (118, 0.64, -0.943), (152, 1.56, -0.312), (62, 0.64, 0.049)])
def test_the_pressures_printed_in_the_report(angle, ratio, printed):
    assert air.pressure(angle, ratio) == pytest.approx(printed, abs=0.0025)
    assert air.pressure(-angle, ratio) == air.pressure(360 - angle, ratio)


@pytest.mark.parametrize("cps, wind, printed, measured", [
    ((-0.337, -0.337, 0.6, 0.347), 396, 22.56, 19.0),
    ((0.387, -0.742, -0.376, 0.245), 686, 39.99, 29.8),
    ((0.487, -0.943, -0.312, 0.049), 502, 30.15, 23.3)])
def test_the_measured_house(cps, wind, printed, measured):
    areas = [a * FOOT ** 2 for a in (16.91, 10.67, 15.3, 2.66)]
    flow = air.balance(1, [(0, -1 - i, a) for i, a in enumerate(areas)], cps)
    assert flow.sum() == pytest.approx(0, abs=1e-9)
    changes = flow[flow > 0].sum() * wind * FOOT * 60 / (9300 * FOOT ** 3)
    assert changes == pytest.approx(printed, rel=0.001)
    assert changes * 0.88 * 0.85 == pytest.approx(measured, rel=0.12)  # neighbours, insect screen


def test_openings_one_behind_the_other_by_hand():
    # Two openings in a row pass as one of A1 A2 / sqrt(A1^2 + A2^2).
    flow = air.balance(1, [(0, -1, 1.0), (0, -2, 2.0)], [0.6, -0.3])
    want = 0.62 * 2 / math.sqrt(5) * math.sqrt(0.9)
    assert flow == pytest.approx([-want, want], rel=1e-6)
    three = air.balance(2, [(0, -1, 1.0), (0, 1, 1.0), (1, -2, 1.0)], [0.6, -0.3])
    assert three == pytest.approx([-0.62 * math.sqrt(0.3)] + [0.62 * math.sqrt(0.3)] * 2, rel=1e-6)


def test_what_comes_in_goes_out_in_any_net():
    chance = random.Random(8)
    for _ in range(400):
        rooms = chance.randint(1, 12)
        links = [(i, chance.randrange(rooms), chance.choice((0.01, 0.8, 2))) for i in range(rooms)
                 for _ in range(2)]
        links = [k for k in links if k[0] != k[1]]
        outside = [chance.uniform(-0.9, 0.6) for _ in range(rooms)]
        links += [(i, -1 - i, chance.choice((0, 0.3, 1.5))) for i in range(rooms)]
        flow = air.balance(rooms, links, outside)
        left = np.zeros(rooms)
        for (a, b, area), f in zip(links, flow):
            left[a] -= f
            if b >= 0:
                left[b] += f
            assert area > 0 or f == 0
        assert np.abs(left).max() < 1e-6


def test_no_wind_goes_through_a_net_without_a_way_out():
    assert not air.balance(2, [(0, 1, 1.0)], [0.0]).any()
    assert air.balance(1, [(0, -1, 1.0)], [0.6]) == pytest.approx([0], abs=1e-6)


def test_a_room_with_one_and_with_two_open_sides():
    one = air.solve(*air.one_room(4, 5, 3, 2, 0), met=3, main="S", terrain="flat", height=10,
                    around="none")
    assert one.near == pytest.approx(3) and one.winds["S"].alone == [True]
    assert one.winds["S"].changes[0] == pytest.approx(0.025 * 2 * 3 * 3600 / 60)  # 9 an hour
    two = air.solve(*air.one_room(4, 4, 3, 2, 2), met=3, main="S", terrain="flat", height=10,
                    around="none")
    k = 0.62 / math.sqrt(2) * math.sqrt(air.pressure(0, 1) - air.pressure(180, 1))
    assert two.winds["S"].changes[0] == pytest.approx(k * 2 * 3 * 3600 / 48, rel=1e-5)
    assert k < air.effective(1) == 0.6  # below the value of IS 3362: on the careful side
    assert two.winds["N"].changes[0] == pytest.approx(two.winds["S"].changes[0])


def test_the_example_of_the_indian_standard():
    # A-3.1.1, note 2: 0.36 m square, 5 km/h at 45 degrees, nearly 194 cu m an hour.
    assert air.effective(1, oblique=True) * 0.36 ** 2 * 5000 == pytest.approx(194, abs=1)


def test_turning_the_plan_turns_the_wind():
    room = air.one_room(6, 3, 3, 2, 1)
    up = air.solve(*room, north=0)
    turned = air.solve(*room, north=90)  # north to the right: what was east is now down... south
    assert turned.winds["E"].changes == pytest.approx(up.winds["S"].changes)
    assert turned.winds["S"].changes == pytest.approx(up.winds["W"].changes)


def flat() -> Plan:
    """Bed room below, hall above, toilet beside the hall, balcony over the hall."""
    bed = Room("Bed", "bed", box(0, 0, 4, 3))
    hall = Room("Living", "living", box(0, 3.2, 4, 7))
    bath = Room("Toilet", "toilet", box(4.2, 3.2, 6, 5))
    out = Room("Balcony", "outside", box(0, 7.2, 4, 8.5))
    window = Opening("window", box(1, -0.2, 3, 0), 2.0)
    door = Opening("door", box(1, 3, 1.9, 3.2), 0.9)
    wet = Opening("door", box(4, 3.5, 4.2, 4.2), 0.7)
    glass = Opening("door", box(1, 7, 3, 7.2), 2.0)
    vent = Opening("window", box(6, 4, 6.2, 4.6), 0.6)
    bed.openings, hall.openings = [window, door], [door, wet, glass]
    bath.openings, out.openings = [wet, vent], [glass]
    filled = box(-0.2, -0.2, 6.2, 7.2)
    walls = filled.difference(box(0, 0, 4, 3).union(box(0, 3.2, 4, 7)).union(box(4.2, 3.2, 6, 5)))
    return Plan([bed, hall, bath, out], walls, filled, [window, door, wet, glass, vent], [])


def test_a_flat():
    plan = flat()
    spaces, holes, size, notes = air.of_plan(plan, 3, 0.5, True)
    assert [s.name for s in spaces] == ["Bed", "Living", "Toilet"] and len(holes) == 5
    front = next(h for h in holes if h.at[1] < 0)
    assert front.to is None and front.normal == pytest.approx((0, -1))
    assert front.area == pytest.approx(2 * 1.2 * 0.5)
    assert next(h for h in holes if h.at[0] > 6).normal == pytest.approx((1, 0))
    r = air.solve(spaces, holes, size, main="S")
    south = r.winds["S"]
    # What enters the bed room leaves it through the door and goes on through the hall.
    assert south.changes[0] * 36 == pytest.approx(south.changes[1] * 45.6, rel=0.03)
    assert south.alone == [False, False, True]
    shut = air.solve(*air.of_plan(plan, 3, 0.5, False)[:3], main="S").winds["S"]
    # With the doors shut the bed room has its window alone: 0.025 of it times the wind.
    alone = 0.025 * front.area * r.near * 3600 * 0.74 / 36
    assert shut.alone[0] and shut.changes[0] == pytest.approx(alone)
    assert shut.changes[0] < south.changes[0] / 5
    d = air.draw(r, plan)
    assert d.checks and len(d.tables[0]["rows"]) == 3
    assert any("Balconies" in n for n in notes)


def test_what_was_not_read_is_not_judged():
    plan = flat()
    plan.rooms.append(Room("Study", "work", box(4.2, 0, 6, 3)))
    r = air.solve(*air.of_plan(plan, 3, 0.5, True)[:3], main="S")
    d = air.draw(r, plan)
    assert any(c["ok"] is None and "Study" in c["why"] for c in d.checks)
    assert "of 3 rooms" in d.checks[0]["text"]
    for room in plan.rooms:
        room.openings = []
    plan.openings = []
    with pytest.raises(DrawingError, match="No window to the outside"):
        air.of_plan(plan, 3, 0.5, True)


def test_more_wind_more_air_and_less_with_neighbours():
    room = air.one_room(4, 5, 3, 1.5, 1.5)
    a = air.solve(*room, met=2, around="none").winds["SW"].changes[0]
    assert air.solve(*room, met=4, around="none").winds["SW"].changes[0] == pytest.approx(2 * a)
    assert air.solve(*room, met=2, around="tight").winds["SW"].changes[0] == pytest.approx(0.31 * a)


@pytest.mark.parametrize("bad", [{"met": 0}, {"met": math.nan}, {"height": 100}, {"main": "X"},
                                 {"terrain": "sea"}, {"around": "x"}, {"north": 1e9}])
def test_wrong_input_is_told(bad):
    with pytest.raises(DrawingError):
        air.solve(*air.one_room(4, 5, 3, 1, 1), **bad)


def test_the_page_and_its_files():
    ask = {"width": 4, "depth": 5, "front": 2, "back": 2, "main": "S"}
    got = client.post("/api/air", data=ask)
    assert got.status_code == 200 and got.json()["checks"]
    for kind, start in (("pdf", b"%PDF"), ("dxf", b"  0"), ("xlsx", b"PK")):
        assert client.post("/api/air/export", data=ask | {"kind": kind}).content[:4].startswith(
            start)
    for bad in ({"main": "up"}, {"terrain": "sea"}, {"met": 0}, {"front": 1000}):
        assert client.post("/api/air", data=ask | bad).status_code == 422
    assert len(client.get("/api/air/choices").json()["main"]) == 8


def test_the_example_plan_and_its_north():
    plan = Path("plan2cad/static/examples/flat.pdf").read_bytes()

    def changes(north):
        got = client.post("/api/air", data={"north": north}, files={"file": ("a.pdf", plan)})
        assert got.status_code == 200, got.text
        rows = next(t for t in got.json()["tables"] if t["title"].startswith("Changes"))["rows"]
        return [[float(v) for v in r[2:]] for r in rows if r[2] != "–"]
    up, turned = changes(0), changes(90)
    assert len(up) >= 4 and max(map(max, up)) > 3
    # North turned a quarter clockwise: what blew from the east now blows from the north.
    assert [r[2:] + r[:2] for r in up] == turned
