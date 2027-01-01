"""The heat of a room: by hand where that can be done, and the cases of ASHRAE Standard 140."""

import math
from pathlib import Path

import numpy as np
import pytest

from plan2cad.energy import heat
from plan2cad.energy.heat import Face, Layer, Pane, Room, Sky

DAY = np.zeros(24)


def still(t: float, hours: int = 24) -> Sky:
    """No sun, and a sky as warm as the air."""
    z = np.zeros(hours)
    return Sky(z + t, z, z, z, np.tile([0.0, 0.0, -1.0], (hours, 1)), z + t, z + 1)


def test_a_wall_in_steady_heat_by_hand():
    """Nothing changes for days: heat = area x U x difference, and the air that leaks in."""
    wall = Face(60.0, (Layer(0.2, 0.8, 1800, 900),))
    got = heat.run(Room([wall], [], 50.0, leak=1.0, dense=1.2, wind=3.0), still(40.0), DAY, DAY,
                   25.0, before=400)
    # Outside 4 + 4 x 3 and the radiation of the wall to air and sky of one temperature. Inside
    # one wall sees only itself, so all its heat goes to the air.
    outer = 16 + 0.9 * 4 * 5.67e-8 * 290**3
    u = 1 / (1 / outer + 0.2 / 0.8 + 1 / heat.SIDE)
    want = 60 * u * 15 + 50 * 1.2 * 1006 / 3600 * 15
    assert got.cool == pytest.approx(np.full(24, want), rel=1e-3)
    assert not got.warm.any()


def test_what_people_give_must_leave_again():
    """A closed room that loses nothing: the machine takes out what comes in, not more or less."""
    box = Room([Face(80.0, (Layer(0.1, 1.5, 2300, 900),), far="none")], [], 60.0, leak=0.0)
    h = np.where(np.arange(24) < 8, 300.0, 50.0)
    got = heat.run(box, still(30.0), h, 0.5 * h, 24.0, before=2400)
    assert got.cool.sum() == pytest.approx(1.5 * h.sum(), rel=2e-3)
    assert got.air == pytest.approx(np.full(24, 24.0))
    assert got.cool.max() < 1.5 * 300  # the concrete holds some of it back


def test_heavy_walls_bring_the_heat_later():
    t = 32 + 8 * np.cos(2 * np.pi * (np.arange(24) - 15) / 24)
    sky = still(0.0)
    sky.air, sky.sky = t, t
    peaks = [int(np.argmax(heat.run(Room([Face(50.0, (layer,))], [], 40.0, leak=0.0), sky, DAY, DAY,
                                    24.0, before=480).cool))
             for layer in (Layer(0.02, 0.08), Layer(0.23, 0.98, 1920, 800))]
    assert peaks[0] in (14, 15, 16)
    assert 4 <= (peaks[1] - peaks[0]) % 24 <= 9  # a brick wall of 9 inches: 6 to 8 hours


def test_an_overhang_by_hand():
    """The sun at 45 degrees before a window of 1.5 m: 1 m of shade covers 1 m less the gap."""
    sun = np.array([[0.0, -math.sqrt(0.5), math.sqrt(0.5)]])
    assert heat.lit(Pane(1.5, 180, 5.8, 0.8, 1.5, 1.0, 0.25), sun)[0] == pytest.approx(0.5)
    assert heat.lit(Pane(1.5, 180, 5.8, 0.8, 1.5), sun) == 1
    # The sun 45 degrees to the side, a fin of 0.6 m on a window of 1.2 m.
    side = np.array([[math.sqrt(0.5), -math.sqrt(0.5), 0.0]])
    assert heat.lit(Pane(1.5, 180, 5.8, 0.8, 1.5, wide=1.2, fin=0.6), side)[0] == pytest.approx(.5)


def test_glass_at_a_slant():
    cos = np.cos(np.radians([0, 40, 60, 80, 90]))
    one, two = heat.through(cos, 1), heat.through(cos, 2)
    assert one[0] == pytest.approx(1, abs=1e-3)
    assert (np.diff(one) <= 0).all() and (two[1:4] < one[1:4]).all()
    # ASHRAE Fundamentals, clear glass of 3 mm: SHGC 0.86, 0.84 at 40, 0.78 at 60, 0.42 at 80.
    assert one[1:4] == pytest.approx([0.84 / 0.86, 0.78 / 0.86, 0.42 / 0.86], abs=0.05)


# --------------------------------------------------------------------------- #
# ASHRAE Standard 140: one room of 8 x 6 x 2.7 m in Denver
# --------------------------------------------------------------------------- #


def denver() -> Sky:
    a = np.loadtxt(Path(__file__).parent / "denver.csv", delimiter=",")
    day, hour = a[:, 0], a[:, 1] + 0.5
    b = 2 * np.pi * (day - 81) / 364
    clock = 9.87 * np.sin(2 * b) - 7.53 * np.cos(b) - 1.5 * np.sin(b)
    w = np.radians(15 * (hour + (4 * (-104.65 + 105) + clock) / 60 - 12))
    dec = np.radians(23.45 * np.sin(2 * np.pi * (284 + day) / 365))
    lat = math.radians(39.833)
    sun = np.column_stack([
        -np.cos(dec) * np.sin(w),
        np.sin(dec) * math.cos(lat) - np.cos(dec) * math.sin(lat) * np.cos(w),
        math.sin(lat) * np.sin(dec) + math.cos(lat) * np.cos(dec) * np.cos(w)])
    return Sky(a[:, 2], a[:, 5], a[:, 6], a[:, 4], sun, (a[:, 3] / 5.67e-8) ** 0.25 - 273.15, day)


def case(heavy=False, sides=False, shade=False, single=False) -> Room:
    plaster, board = Layer(0.012, 0.16, 950, 840), Layer(0.009, 0.14, 530, 900)
    wall = (board, Layer(0.066, 0.04, 12, 840), plaster)
    floor = Layer(1.003, 0.04), Layer(0.025, 0.14, 650, 1200)
    if heavy:
        wall = board, Layer(0.0615, 0.04, 10, 1400), Layer(0.1, 0.51, 1400, 1000)
        floor = Layer(1.007, 0.04), Layer(0.08, 1.13, 1400, 1000)
    roof = (Layer(0.019, 0.14, 530, 900), Layer(0.1118, 0.04, 12, 840),
            Layer(0.010, 0.16, 950, 840))
    glass = {90: 6.0, 270: 6.0} if sides else {180: 12.0}
    faces = [Face(area - glass.get(way, 0), wall, way)
             for way, area in ((0, 21.6), (90, 16.2), (180, 21.6), (270, 16.2))]
    faces += [Face(48, roof, 0, 0), Face(48, floor, 0, 180)]
    u, g = (5.8, 0.864) if single else (2.8, 0.769)
    over = {"deep": 1.0, "gap": 0.5} if shade else {}
    return Room(faces, [Pane(a, w, u, g, 2.0, **over) for w, a in glass.items()], 129.6, 0.5,
                1.2 * 0.822, 3.133)


@pytest.mark.parametrize(("what", "low", "high"), [
    # Lowest and highest peak of the six programs in the standard, kW.
    ({}, 5.422, 6.481), ({"shade": True}, 5.331, 6.432), ({"sides": True}, 3.955, 4.797),
    ({"single": True}, 5.84, 6.93), ({"heavy": True}, 2.56, 3.38),
    ({"heavy": True, "shade": True}, 2.08, 2.72), ({"heavy": True, "sides": True}, 2.71, 3.48)])
def test_standard_140_peak_cooling(what, low, high):
    sky = denver()
    n = len(sky.air)
    got = heat.run(case(**what), sky, np.full(n, 80.0), np.full(n, 120.0), 27.0, 20.0)
    assert low <= got.cool.max() / 1000 <= high
    day, hour = sky.far[np.argmax(got.cool)], int(np.argmax(got.cool)) % 24 + 1
    if not what:  # all programs say 22 January, and five of six the 14th hour
        assert (day, hour) == (22, 14)
    if what == {"sides": True}:  # 26 June, the 17th hour
        assert (day, hour) == (177, 17)


def test_standard_140_peak_heating():
    sky = denver()
    n = len(sky.air)
    got = heat.run(case(sides=True), sky, np.full(n, 80.0), np.full(n, 120.0), 27.0, 20.0)
    assert 3.038 <= got.warm.max() / 1000 <= 3.385
    assert sky.far[np.argmax(got.warm)] == 365
