"""Heat through the outside of homes, against the worked examples of the code itself."""

import math
from dataclasses import replace

import numpy as np
import pytest
from shapely import affinity
from shapely.geometry import Polygon, box

from plan2cad.energy import envelope, tables
from plan2cad.energy.envelope import Build, Glass, Hole, Wall, Wish
from plan2cad.model import DrawingError
from plan2cad.site import rooms

PVC, AAC, GLASS = 5.23, 0.78, 5.80


def rajkot():
    """Example 1 of ENS 2018, annexure 8: 112 flats of 26.6 sq m on 7 floors."""
    walls = [Wall(0, 1086.27), Wall(180, 1086.27), Wall(90, 652.86), Wall(270, 652.86)]
    holes = []
    for bearing in (0, 180):
        # width, height, glass height, overhang, right fin, left fin, number: tables 16 and 23
        for wide, high, pane, over, right, left, count in (
                (1.20, 1.60, 0.53, (0.40, 0.53), (0.40, 1.20), (0.40, 1.20), 56),
                (0.80, 1.30, 0.43, (1.10, 0.43), (1.10, 1.75), (1.10, 0.80), 28),
                (0.80, 1.30, 0.43, (1.10, 0.43), (1.10, 0.80), (1.10, 1.75), 28),
                (0.80, 1.60, 1.60, (0.47, 1.60), (3.10, 0.80), (0.47, 0.80), 28),
                (0.80, 1.60, 1.60, (0.47, 1.60), (0.47, 0.80), (3.10, 0.80), 28)):
            holes.append(Hole(bearing, wide, high, pane / high, 0.9, over, right, left, count))
        holes.append(Hole(bearing, 0.75, 2.50, 0.0, 0.9, count=56, kind="door"))
    holes.append(Hole(0, 0.65, 0.40, 1.0, 0.9, count=224, outer=False))  # to the duct
    return walls, holes


def test_the_worked_example_of_rajkot():
    climate, north = envelope.TOWNS["Rajkot"]
    assert (climate, north) == ("composite", False)
    found = envelope.solve(*rajkot(), Wish(climate, north, AAC, 0.47, PVC, Glass(0.80, GLASS, .85)),
                           112 * 26.6)
    assert found.retv == pytest.approx(9.46, abs=0.02)
    assert found.area == pytest.approx(3478.26)
    assert found.glass == pytest.approx(253.12, abs=0.3)
    assert found.wwr == pytest.approx(0.073, abs=5e-4)
    assert found.wfr == pytest.approx(22.45, abs=0.03)
    # The three sums of table 24, before the coefficients.
    terms = [p * found.area / c for p, c in zip(found.parts, (6.06, 1.85, 68.99))]
    assert terms == pytest.approx([3954.35, 1192.83, 97.74], rel=2e-3)


def test_shading_of_the_worked_example():
    """Equivalent SHGC of table 23: each window by itself."""
    want = [0.523, 0.450, 0.450, 0.527, 0.527, 0.420, 0.363, 0.363, 0.486, 0.486]
    panes = [h for h in rajkot()[1] if h.glass and h.outer]
    assert [0.8 * envelope.shade(h, False) for h in panes] == pytest.approx(want, abs=6e-4)


def test_the_worked_example_of_shimla():
    """Example 2: all glass, sliding windows, a cold place."""
    walls, holes = rajkot()
    holes = [replace(h, glass=1.0 if h.kind == "window" else 0.0,
                     opens=0.5 if h.kind == "window" and h.outer else 0.9) for h in holes]
    wish = Wish("cold", True, AAC, 0.47, PVC, Glass(0.8, GLASS, 0.85))
    found = envelope.solve(walls, holes, wish, 112 * 26.6)
    assert found.retv is None and found.u_mean == pytest.approx(1.73, abs=0.005)
    assert found.wwr == pytest.approx(0.136, abs=1e-3)
    assert found.wfr == pytest.approx(16.1, abs=0.05)


def test_the_roof_of_the_worked_example():
    """Table 21."""
    layers = ((0.007, 1.5), (0.05, 1.74), (0.04, 0.023), (0.02, 0.72), (0.15, 1.58), (0.015, 0.72))
    assert envelope.u_value(layers, roof=True) == pytest.approx(0.47, abs=0.005)
    # 200 mm of AAC and 15 mm of plaster on both sides, as its table 17 has it.
    assert envelope.u_value(((0.015, 0.721), (0.2, 0.184), (0.015, 0.721))) == pytest.approx(
        0.78, abs=0.011)
    assert envelope.u_value(((0.004, 0.19),)) == pytest.approx(PVC, abs=0.01)


@pytest.mark.parametrize("bearing, name", [
    (0, "North"), (22.5, "North"), (22.6, "North-east"), (67.5, "North-east"), (67.6, "East"),
    (180, "South"), (247.6, "West"), (337.5, "North-west"), (337.6, "North"), (-90, "West"),
    (720, "North"), (359.99, "North"),
])
def test_eight_ways(bearing, name):
    assert envelope.WAYS[envelope.way(bearing)] == name


def test_tables_make_sense():
    """More shade never lets in more sun, and a fin left of a window to the east works like one
    right of a window to the west."""
    for pair in (tables.OVERHANG, tables.RIGHT, tables.LEFT):
        for rows in pair:
            a = np.array(rows)
            assert a.shape == (11, 8) and (np.diff(a, axis=0) <= 0).all() and (a[0] == 1).all()
    # Single figures read off the printed tables 12, 15 and 10.
    assert tables.RIGHT[0][1][6] == 0.988 and tables.LEFT[1][10][1] == 0.919
    assert tables.OVERHANG[0][5][4] == 0.626
    mirror = [0, 7, 6, 5, 4, 3, 2, 1]
    for right, left in zip(tables.RIGHT, tables.LEFT):
        assert np.abs(np.array(right)[:, mirror] - np.array(left)).max() < 0.012


@pytest.mark.parametrize("v, want", [(15, 44), (12, 50), (6, 80), (3, 80), (15.4, 44), (15.6, 0)])
def test_points(v, want):
    found = envelope.solve([Wall(0, 100)], [], Wish())
    found.retv = v
    assert envelope.points(found) == pytest.approx(want)


def test_light_needed():
    assert [envelope.least_light(v) for v in (0.1, 0.304, 0.306, 0.5, 0.7, 0.71)] == [
        0.27, 0.27, 0.20, 0.16, 0.11, None]


# -- plans -- #


def house(turn=0.0):
    """8 x 6 m outside, walls of 0.2 m: a hall with a window to the front, a bed room with one to
    the right, a stair in the corner behind."""
    k = 0.2
    hall, bed, stair = box(k, k, 4.9, 6 - k), box(5.1, k, 8 - k, 3.4), box(5.1, 3.6, 8 - k, 6 - k)
    filled = box(0, 0, 8, 6).difference(hall).difference(bed).difference(stair)
    front = rooms.Opening("window", box(1, 0, 2.8, k), 1.8)
    side = rooms.Opening("window", box(8 - k, 1, 8, 2.2), 1.2)
    door = rooms.Opening("door", box(4.9, 1, 5.1, 1.9), 0.9)
    entry = rooms.Opening("door", box(0, 4, k, 5), 1.0)
    lit = rooms.Opening("window", box(6, 6 - k, 7, 6), 1.0)
    made = [rooms.Room("Hall", "living", hall, [front, door, entry]),
            rooms.Room("Bed", "bed", bed, [side, door]), rooms.Room("Stair", "stair", stair, [lit])]
    if turn:
        def t(g):
            return affinity.rotate(g, turn, origin=(0, 0))
        for o in (front, side, door, entry, lit):
            o.shape = t(o.shape)
        for r in made:
            r.shape = t(r.shape)
        filled = t(filled)
    return rooms.Plan(made, filled, filled, [front, side, door, entry, lit], [])


def test_outer_walls_of_a_plan_by_hand():
    shell = envelope.of_plan(house(), Build(tall=3))
    got = {envelope.WAYS[envelope.way(w.bearing)]: w.area / 3 for w in shell.walls}
    # Front 8 m, left 6 m. To the back the hall with half of the wall beside it, 5.0 m; to the right
    # the bed room with half of its wall, 3.5 m. The stair is left out.
    assert got["South"] == pytest.approx(8, abs=0.02) and got["West"] == pytest.approx(6, abs=0.02)
    assert got["North"] == pytest.approx(5.0, abs=0.12)
    assert got["East"] == pytest.approx(3.5, abs=0.12)
    size = sorted((h.name, h.kind, h.wide, round(h.bearing)) for h in shell.holes)
    assert size == [("Bed", "window", 1.2, 90), ("Hall", "door", 1.0, 270),
                    ("Hall", "window", 1.8, 180)]
    assert [h.opens for h in shell.holes if h.kind == "door"] == [0.0]  # to the open, no balcony
    assert shell.carpet == pytest.approx(4.7 * 5.6 + 2.7 * 3.2 + 0.2 * 3.2, abs=0.1)
    assert shell.unread == 0


@pytest.mark.parametrize("turn", [30, 90, 200])
def test_turning_the_plan_and_north_together_changes_nothing(turn):
    wish = Wish("composite")
    a = envelope.of_plan(house(), Build(north=0))
    b = envelope.of_plan(house(turn), Build(north=-turn))
    one, two = (envelope.solve(s.walls, s.holes, wish, s.carpet) for s in (a, b))
    assert two.retv == pytest.approx(one.retv, rel=5e-3)
    assert two.area == pytest.approx(one.area, rel=5e-3)
    assert two.wfr == pytest.approx(one.wfr, rel=5e-3)


def test_balcony_shaft_and_court():
    k = 0.2
    hall = box(k, k, 6 - k, 4 - k)
    duct, balcony = box(2, 4, 3.2, 5), box(k, -1.5, 6 - k, -0.05)
    filled = box(0, 0, 6, 4).union(box(1.8, 3.9, 3.4, 5.2)).difference(hall).difference(duct)
    glass = rooms.Opening("door", box(1, 0, 3, k), 2.0)
    vent = rooms.Opening("window", box(2.3, 4 - k, 2.9, 4), 0.6)
    plan = rooms.Plan([rooms.Room("Living", "living", hall, [glass, vent]),
                       rooms.Room("Duct", "shaft", duct),
                       rooms.Room("Balcony", "outside", balcony)],
                      filled, filled, [glass, vent], [])
    shell = envelope.of_plan(plan, Build(tall=3, slab=0.15))
    door = next(h for h in shell.holes if h.kind == "door")
    assert door.glass == 1 and door.opens == 0.5 and door.outer
    assert door.over[0] == pytest.approx(1.5, abs=0.12) and door.over[1] == pytest.approx(2.85)
    air = next(h for h in shell.holes if h.kind == "window")
    assert not air.outer and air.area == pytest.approx(0.6 * 0.6)
    found = envelope.solve(shell.walls, shell.holes, Wish(), shell.carpet)
    assert found.glass == pytest.approx(2.0 * 2.1)  # the window to the duct counts for air only
    solid = envelope.of_plan(plan, Build(doors="solid"))
    assert next(h for h in solid.holes if h.kind == "door").glass == 0


def test_floors_do_not_change_the_mean():
    one, ten = (envelope.of_plan(house(), Build(floors=n)) for n in (1, 10))
    a, b = (envelope.solve(s.walls, s.holes, Wish(), s.carpet) for s in (one, ten))
    assert b.retv == pytest.approx(a.retv) and b.area == pytest.approx(10 * a.area)
    assert b.wfr == pytest.approx(a.wfr)


def test_a_plain_block():
    shell = envelope.of_block(20, 10, (0.3, 0.1, 0.3, 0.1), Build(floors=4))
    found = envelope.solve(shell.walls, shell.holes, Wish(), shell.carpet)
    assert found.area == pytest.approx(60 * 3 * 4)
    assert found.wwr == pytest.approx((0.3 * 40 + 0.1 * 20) / 60)
    # A second way by hand, straight from equation 4, with sunshades of 0.6 on 1.2 m: PF 0.5.
    w, sun = Wish(), {"N": 0.659, "E": 1.155, "S": 0.966, "W": 1.156}
    esf = {"N": 0.820, "E": 0.705, "S": 0.675, "W": 0.705}  # table 11
    hot = sum(long * (6.06 * (1 - g) * 2.0 + 1.85 * g * 5.8 + 68.99 * g * 0.8 * esf[k]) * sun[k]
              for k, long, g in (("S", 20, 0.3), ("E", 10, 0.1), ("N", 20, 0.3), ("W", 10, 0.1)))
    assert found.retv == pytest.approx(hot / 60, rel=1e-9) and w.u_wall == 2.0


def test_changes_help_and_add_nothing_that_does_not():
    shell = envelope.of_block(20, 10, (0.3, 0.1, 0.3, 0.1), Build(floors=4, chajja=0))
    wish = Wish()
    was = envelope.solve(shell.walls, shell.holes, wish).retv
    better = envelope.changes(shell.walls, shell.holes, wish)
    assert len(better) >= 4 and all(v < was for _, v in better)
    assert [v for _, v in better] == sorted(v for _, v in better)
    best = Wish(u_wall=0.3, glass=Glass(0.2, 1.0, 0.5))
    assert all("SHGC" not in n and "AAC" not in n for n, _ in envelope.changes(
        shell.walls, shell.holes, best))


@pytest.mark.parametrize("bad", [
    lambda: envelope.solve([], [], Wish()),
    lambda: envelope.solve([Wall(0, math.nan)], [], Wish()),
    lambda: envelope.solve([Wall(0, 1)], [Hole(0, 2, 2)], Wish()),
    lambda: envelope.solve([Wall(0, 10)], [Hole(0, 2, 2, over=(1, 0))], Wish()),
    lambda: envelope.solve([Wall(0, 10)], [], Wish(climate="moon")),
    lambda: envelope.solve([Wall(0, 10)], [], Wish(glass=Glass(shgc=2))),
    lambda: envelope.of_block(20, 10, (1.5, 0, 0, 0), Build()),
    lambda: envelope.of_block(20, 10, (0, 0, 0, 0), Build(sill=2.2)),
    lambda: envelope.of_plan(rooms.Plan([], Polygon(), Polygon(), [], []), Build()),
])
def test_wrong_input(bad):
    with pytest.raises(DrawingError):
        bad()


def test_the_sheet():
    plan, b = house(), Build()
    shell = envelope.of_plan(plan, b)
    for climate in ("hot-dry", "cold"):
        found = envelope.solve(shell.walls, shell.holes, Wish(climate), shell.carpet)
        d = envelope.draw(found, shell, b, plan, "Brick", "Concrete")
        assert len(d.checks) >= 4 and len(d.tables) >= 3 and d.more["facts"]
        assert d.to_pdf()[:4] == b"%PDF" and d.to_dxf() and d.to_xlsx()[:2] == b"PK"


def test_windows_that_were_not_read_never_pass_silently():
    """More glass means more heat: with a window missing a pass is no pass, a fail stays one."""
    plan, b = house(), Build(chajja=0)
    plan.openings.append(rooms.Opening("window", box(3, 0, 4, 0.2), 1.0))  # no room knows it
    shell = envelope.of_plan(plan, b)
    assert shell.lost == 1 and shell.windows == 4

    def heat(wish) -> bool | None:
        found = envelope.solve(shell.walls, shell.holes, wish, shell.carpet)
        checks = envelope.draw(found, shell, b, plan).checks
        assert any("windows are left out" in c["text"] and c["ok"] is None for c in checks)
        return next(c["ok"] for c in checks if "RETV" in c["text"])

    assert heat(Wish(u_wall=0.3)) is None
    assert heat(Wish(u_wall=5.0)) is False
    plan.openings = [o for o in plan.openings if o.kind == "door"]
    for r in plan.rooms:
        r.openings = [o for o in r.openings if o.kind == "door"]
    shell = envelope.of_plan(plan, b)
    found = envelope.solve(shell.walls, shell.holes, Wish(u_wall=0.3), shell.carpet)
    checks = envelope.draw(found, shell, b, plan).checks
    assert "No window was found" in checks[0]["text"]
    assert next(c["ok"] for c in checks if "RETV" in c["text"]) is None
