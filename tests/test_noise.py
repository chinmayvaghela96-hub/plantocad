"""Road noise checks in dB(A). No network or site server needed."""

import math
import time
from dataclasses import replace

import numpy as np
import pytest
from shapely.geometry import LineString, box

from plan2cad.model import DrawingError
from plan2cad.noise.road import (
    ZONES,
    Barrier,
    Building,
    Exposed,
    Road,
    Traffic,
    Wish,
    draw,
    emission,
    solve,
)


def test_city():
    traffic = Traffic(600, 10, 60, 40)
    blocks = [Building((i*50+10, j*50+10, i*50+30, j*50+30), 2)
              for i in range(20) for j in range(10)]
    roads = [Road((0, j*50), (1000, j*50), traffic, traffic) for j in range(10)]
    roads += [Road((i*50, 0), (i*50, 500), traffic, traffic) for i in range(20)]
    w = Wish((0, 0, 1000, 500), roads, blocks)
    start = time.perf_counter()
    f = solve(w)
    print(f"Town in {time.perf_counter()-start:.3f} s")
    assert f.existing.grid.day.shape == (100, 100)
    assert len(f.points) == 1600
    assert np.isfinite(f.existing.facades.day).all()


def measured(a=(-10, 0), b=(10, 0), **kwargs):
    return Road(a, b, measured_day=70, measured_night=60, **kwargs)


def small(road, bounds=(-1, 10, 1, 20), **kwargs):
    return Wish(bounds, [road], nx=3, ny=2, air_db_km=0, **kwargs)


def test_rls_reference_and_meter_override():
    # 100 km/h cars alone give 27.7 + 10 log10(9) = 37.2424 dB per vehicle/h.
    cars = Traffic(1000, 0, 100, 80)
    assert emission(cars) == pytest.approx(67.242425, abs=1e-6)
    assert emission(replace(cars, hourly=2000))-emission(cars) == pytest.approx(3.0103, abs=1e-4)
    road = replace(measured(offset=10), day=cars, night=cars)
    w = replace(small(road, porous=True), air_db_km=10)
    f = solve(w).existing.grid
    assert f.day[0, 1] == pytest.approx(70)
    assert f.night[0, 1] == pytest.approx(60)
    # Sixteen hours at unit power, eight at a tenth. Ldn penalises one day hour too.
    assert f.leq[0, 1] == pytest.approx(68.45098, abs=1e-5)
    assert f.ldn[0, 1] == pytest.approx(71.38303, abs=1e-5)
    night = replace(road, measured_night=None)
    assert solve(replace(w, roads=[night])).existing.grid.night[0, 1] != pytest.approx(60)


def test_spreading_and_identical_sources():
    for half, change in ((49000, 3.01), (0.01, 6.02)):
        road = measured((-half, 0), (half, 0), height=1.5)
        w = small(road)
        f = solve(w).existing.grid
        assert f.day[0, 1]-f.day[1, 1] == pytest.approx(change, abs=0.002)
        doubled = solve(replace(w, roads=[road, road])).existing.grid
        np.testing.assert_allclose(doubled.day-f.day, 3.0103, atol=1e-5)
        np.testing.assert_allclose(f.day[:, 0], f.day[:, -1])


def test_line_seen_end_on_and_side_on():
    # At 10 m the 20 m road subtends 90 degrees. A point 10 m beyond its end
    # sees integral 1/10 - 1/30 instead of pi/20.
    r = measured(height=1.5, offset=10)
    f = solve(small(r, bounds=(20, 0, 30, 10))).existing.grid
    assert f.day[0, 0] == pytest.approx(70+10*math.log10(4/(3*math.pi)))


def test_barrier_top_and_each_end():
    # Mid-ray has two 5 m legs. With 1 m clearance the broken path is 2 sqrt(26).
    # Wavelength 1 m gives N = 0.396078, loss 10 log10(10.92156).
    road = measured(height=1.5)
    for span, height in (((-10, 10), 2.5), ((-1, 10), 10), ((-10, 1), 10)):
        wall = Barrier((span[0], 5), (span[1], 5), height)
        w = small(road, pieces=1, wavelength=1, proposed=wall)
        f = solve(w)
        assert f.grid_gain.day[0, 1] == pytest.approx(10.3829, abs=0.001)
        np.testing.assert_allclose(f.proposed.grid.day,
                                   solve(replace(w, barriers=[wall], proposed=None))
                                   .existing.grid.day)
        np.testing.assert_allclose(solve(replace(w, proposed=replace(wall, height=1)))
                                   .grid_gain.day, 0)


def test_building_roof_and_corners():
    # Two 4 m approaches with 3 m rise each plus 2 m across = 12 m.
    # A narrow tall block also has two 3-4-5 legs around its side.
    w = small(measured(height=1.5), pieces=1, wavelength=1)
    free = solve(w).existing.grid.day[0, 1]
    for half, height in ((6, 4.5), (3, 10)):
        block = Building((-half, 4, half, 6), 1, height)
        f = solve(replace(w, buildings=[block]))
        assert free-f.existing.grid.day[0, 1] == pytest.approx(10*math.log10(83))
        assert f.existing.facades.day[2] > f.existing.facades.day[3]


def test_facades_exposure_and_gain():
    block = Building((-2, 10, 2, 15), 2, 3, 8, 2)
    wall = Barrier((-50, 5), (50, 5), 3)
    w = small(measured(offset=10), (-5, 10, 5, 20), buildings=[block], limits=(69, 65),
              proposed=wall)
    f = solve(w)
    assert np.isnan(f.existing.grid.day[0, 1])
    assert [p.z for p in f.points] == [1.5]*4 + [4.5]*4
    assert f.existing.above["either"] == Exposed(16, 4)
    assert f.existing.above["night"] == Exposed(0, 0)
    assert f.proposed.above["day"] == Exposed(0, 0)
    assert f.facade_gain.day[2] > f.facade_gain.day[6] > 0
    assert solve(replace(w, limits=(70, 60))).existing.above["either"] == Exposed(0, 0)


def test_one_image_in_a_finite_wall():
    # At y=10, the image in y=15 is 20 m from the receiver.
    block = Building((-10, 15, 10, 17), 2)
    w = small(measured(height=1.5), (-1, 9, 1, 10), buildings=[block])
    direct = solve(w).existing.grid.day
    reflected = solve(replace(w, reflection=0.8)).existing.grid.day
    image = solve(small(measured((-10, 30), (10, 30), height=1.5), w.bounds)).existing.grid.day
    np.testing.assert_allclose(10**(reflected/10), 10**(direct/10)+0.8*10**(image/10))
    far = replace(w, buildings=[Building((25, 15, 30, 17), 1)], reflection=1)
    np.testing.assert_allclose(solve(far).existing.grid.day, direct)


def test_random_roads_against_many_small_point_sources():
    rng = np.random.default_rng(37)
    for _ in range(15):
        a, b = rng.uniform(-100, 100, (2, 2))
        road = measured(tuple(a), tuple(b))
        w = small(road, bounds=(0, 0, 6, 8))
        f = solve(w)
        # Sum 20,000 equal point powers per segment, including the meter reference.
        points = a+(b-a)*(np.arange(20000)[:, None]+0.5)/20000
        meter = (a+b)/2 + 25*np.array([b[1]-a[1], a[0]-b[0]])/math.dist(a, b)

        def power(x, y, samples=points):
            return np.sum(1/(1+(samples[:, 0]-x)**2+(samples[:, 1]-y)**2))

        expected = [[70+10*math.log10(power(x, y)/power(*meter)) for x in f.x] for y in f.y]
        np.testing.assert_allclose(f.existing.grid.day, expected, atol=1e-5)


def test_random_shadow_against_plan_intersections():
    # The middle ray of a very short road effectively starts at its centre.
    rng = np.random.default_rng(8)
    shape = box(-2, -3, 2, 3)
    block = Building(shape.bounds, 2)
    for theta in rng.uniform(-math.pi, math.pi, 10):
        x, y = 12*math.cos(theta), 12*math.sin(theta)
        r = measured((x-0.001, y), (x+0.001, y))
        w = Wish((-10, -10, 10, 10), [r], nx=12, ny=12, pieces=1)
        f = solve(replace(w, buildings=[block]))
        shadow = solve(w).existing.grid.day-f.existing.grid.day
        for j, q in enumerate(f.y):
            for i, p in enumerate(f.x):
                sight = LineString([(p, q), (x, y)])
                if np.isfinite(shadow[j, i]):
                    assert (shadow[j, i] > 0.1) == sight.crosses(shape)


def test_air_ground_and_zones():
    w = small(measured(offset=10), (-1, 10, 1, 300))
    free = solve(w).existing.grid
    assert solve(replace(w, air_db_km=20)).existing.grid.day[1, 1] < free.day[1, 1]-5
    assert solve(replace(w, porous=True)).existing.grid.day[1, 1] < free.day[1, 1]-4
    assert ZONES == {"industrial": (75, 70), "commercial": (65, 55),
                     "residential": (55, 45), "silence": (50, 40)}


@pytest.mark.parametrize("change", [
    {"roads": []}, {"nx": 1000000}, {"ny": True}, {"height": float("nan")},
    {"air_db_km": float("inf")}, {"height": 10**500}, {"wavelength": 0},
    {"pieces": 1.5}, {"reflection": -1}, {"limits": [50]}, {"limits": (55, -8)},
    {"bounds": [1, 2, 0, 1]}, {"bounds": [0, 0, 1, "x"]}, {"roads": None},
    {"proposed": Barrier((1, 0), (2, 1), -1)}, {"barriers": [None]},
    {"buildings": [Building((0, 0, 3, 4), -3)]}, {"roads": [Road((0, 0), (1, 1))]},
    {"roads": [measured((0, 0), (0, 0))]}, {"roads": [measured(offset=0)]},
    {"buildings": [Building((-1, -1, 1, 1), 2)]}, {"buildings": [Building((0, 3, 1, 4), 2)]*2},
    {"roads": [replace(measured(), measured_day=float("nan"))]},
    {"roads": [replace(measured(), day=Traffic(0, 0, 50, 40), measured_day=None)]},
    {"roads": [measured(height=1.5)], "bounds": (-1, 0, 1, 1)},
])
def test_bad_inputs(change):
    with pytest.raises(DrawingError):
        solve(replace(small(measured()), **change))


def test_drawing_and_files():
    w = Wish((-30, -10, 30, 50), [measured()], [Building((-4, 10, 4, 18), 2)],
             proposed=Barrier((-10, 5), (10, 5), 3), limits=(60, 50), nx=20, ny=20)
    found = solve(w)
    out = draw(found, "night", "proposed")
    layers = {a["layer"] for a in out.art}
    assert {"ROADS", "BUILDINGS", "LEGEND", "PROPOSED"} <= layers
    assert sum(layer.startswith("BAND-") for layer in layers) >= 3
    assert len(out.tables[1]["rows"]) == 8
    assert out.to_pdf().startswith(b"%PDF")
    assert out.to_dxf().startswith(b"  0")
    assert out.to_xlsx().startswith(b"PK")
    assert draw(found, "ldn", "gain").outline()["art"]
    with pytest.raises(DrawingError):
        draw(solve(small(measured())), case="gain")
    with pytest.raises(DrawingError):
        draw(found, "bad")


def test_backwards_road_and_mirrored_city():
    road = measured((-35, -3), (35, -3))
    blocks = [Building((3, 0, 9, 4), 1), Building((-9, 0, -3, 4), 1)]
    w = Wish((-12, -6, 12, 10), [road], blocks, nx=17, ny=17, pieces=7,
             proposed=Barrier((-6, -1), (6, -1), 2.5))
    start = time.perf_counter()
    f = solve(w)
    print(f"Small study in {time.perf_counter()-start:.3f} s")
    reverse = solve(replace(w, roads=[replace(road, a=road.b, b=road.a)]))
    np.testing.assert_allclose(f.proposed.grid.day, reverse.proposed.grid.day, atol=1e-8)
    np.testing.assert_allclose(f.grid_gain.day, f.grid_gain.day[:, ::-1], atol=1e-8)


def test_progress_and_very_long_paths():
    w = small(measured())
    updates = []
    solve(w, updates.append)
    assert updates[0] == 0 and updates[-1] == 1
    with pytest.raises(DrawingError, match="stopped"):
        solve(w, lambda fraction: False)
    with pytest.raises(DrawingError, match="air loss"):
        solve(replace(w, bounds=(60000, 0, 61000, 100), air_db_km=100))


def test_heavy_traffic_reference():
    # All trucks at 50 km/h give 44.3371 dB each. Five hundred add 26.9897 dB.
    # The rounded RLS base and speed terms leave 920/923 in energy (-0.0141 dB).
    assert emission(Traffic(500, 100, 50, 50)) == pytest.approx(71.3127, abs=0.0001)


def test_screen_covers_only_part_of_the_road():
    road = measured(height=1.5)
    left = Barrier((-25, 5), (0, 5), 8)
    w = small(road, pieces=20, proposed=left)
    f = solve(w)
    # At least half the energy arrives directly, even with a very tall half-screen.
    assert 0 < f.grid_gain.day[0, 1] < 3.011
    full = solve(replace(w, proposed=replace(left, b=(25, 5))))
    assert full.grid_gain.day[0, 1] > 10
