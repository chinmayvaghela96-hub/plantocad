"""Storm drainage checked by geometry, continuity and independent stepping."""

import math
import random
from dataclasses import replace
from time import perf_counter

import numpy as np
import pytest

from plan2cad.model import DrawingError
from plan2cad.water import storm as s
from plan2cad.water import terrain as t

RAIN = s.IDF(1800, 0, 10, 1)
SITE = [s.Surface("roof", 2000, 0.9), s.Surface("garden", 3000, 0.2)]
PIPE = s.Section("circular", 1)
LIMITS = s.Limits(0.3, 3, 0.4, 0.0003, 0.2)


def test_rain_and_times():
    # A 180 minute storm is one eighth of a day, hence half the daily depth.
    rain = s.Daily(120, 5)
    assert s.intensity(rain, 180, 5) == pytest.approx(20)
    assert s.intensity(rain, 1440, 5) == 5
    table = s.Table([5, 15], [2, 10], [[100, 60], [140, 80]])
    assert s.intensity(table, 15, 10) == 80
    assert s.intensity(table, 10, 6) == 95
    assert s.intensity(s.IDF(100, 0.5, 5, 1), 5, 4) == 20
    assert s.concentration(4, 180, 1.5) == 6
    # Original US units: 1000 ft, 1% grade -> 0.0078 x 10^(2.31 + 0.77) = 9.378 min.
    assert s.kirpich(304.8, 3.048) == pytest.approx(9.378, abs=0.005)


def test_runoff_conserves_rain_for_long_and_short_storms():
    # 2400 effective m2, 90 mm/h for 10 min -> 36 m3 in a triangle 1200 s wide.
    r = s.runoff(SITE, RAIN, 5, 10)
    assert r.graph.minutes == (0, 10, 20)
    assert r.coefficient == 0.48
    assert r.peak == pytest.approx(0.06)
    assert r.graph.volume == pytest.approx(36)
    for d, times, volume in [(5, (0, 5, 10, 15), 24), (20, (0, 10, 20, 30), 48)]:
        event = s.runoff(SITE, RAIN, 5, 10, d)
        assert event.graph.minutes == times
        assert event.graph.volume == pytest.approx(volume)
        assert event.peak == pytest.approx(0.04)
    change = s.compare([s.Surface("field", 5000, 0.2)], SITE, RAIN, 5, 20, 10, 10)
    assert change.extra_volume == pytest.approx(21)
    assert change.extra_peak == pytest.approx(0.0475)


def test_full_pipe_and_half_pipe_by_hand():
    # D=1 m. Full area pi/4, perimeter pi. Both halve so R=0.25 at both depths.
    # n=0.01, slope=1/100, speed=10 / cube root of 16.
    full = s.manning(PIPE, 0.01, 0.01)
    half = s.manning(PIPE, 0.01, 0.01, 0.5)
    assert full.perimeter == pytest.approx(math.pi)
    assert half.area == pytest.approx(math.pi / 8)
    assert full.speed == pytest.approx(3.96850263)
    assert half.speed == pytest.approx(full.speed)
    assert full.discharge == pytest.approx(3.11685468)
    assert half.discharge == pytest.approx(full.discharge / 2)
    assert s.manning(PIPE, 0.01, 0.01, 0).discharge == 0
    trap = s.manning(s.Section("trapezium", 2, 2, 1), 0.001, 0.016, 1)
    assert trap.area == 3
    assert trap.perimeter == pytest.approx(2 + 2 * math.sqrt(2))


def example():
    # Two 72000 m2 effective areas with 100 mm/h each give 2 m3/s.
    # Bed 2 m, depth 1 m, R=1/2, slope 1/2500. Choose n to give 1 m/s.
    # A takes 60 s, B 30 s. Control at J is A, 11 min and 4 m3/s.
    local = [s.Surface("paving", 90000, 0.8)]
    nodes = [s.Node("A", 0, 0, 102, 100, local, 10),
             s.Node("B", 60, 30, 102, 100, local, 10),
             s.Node("J", 60, 0, 102), s.Node("Out", 160, 0, 101.8, 99.8)]
    sizes = [s.Section("rectangular", 0.2, 0.5), s.Section("rectangular", 2, 1.2)]
    n = 0.02 * 0.5**(2 / 3)
    drains = [s.Drain("J", "Out", 0.0004, n, [s.Section("rectangular", 4, 1.5)]),
              s.Drain("B", "J", 0.0004, n, sizes), s.Drain("A", "J", 0.0004, n, sizes)]
    rain = s.Table([5, 20], [5], [[100, 100]])
    return nodes, drains, rain


def test_two_branches_by_hand_and_time_changes_the_rain():
    nodes, drains, rain = example()
    net = s.design(nodes, drains, rain, 5, LIMITS)
    a, b, trunk = net.reaches
    assert not any(r.failures for r in net.reaches)
    assert a.depth == pytest.approx(1)
    assert a.freeboard == pytest.approx(0.2)
    assert a.travel == pytest.approx(1)
    assert b.travel == pytest.approx(0.5)
    assert trunk.tc == pytest.approx(11)
    assert trunk.peak == pytest.approx(4)
    assert net.inverts["J"] == pytest.approx(99.976)
    assert trunk.downstream == pytest.approx(99.936)
    varied = s.design(nodes, drains, s.IDF(2000, 0, 10, 1), 5, LIMITS)
    assert varied.reaches[-1].rate == pytest.approx(2000 / 21)
    assert varied.reaches[-1].peak < 4


def test_failures_and_the_pipe_chosen():
    nodes = [s.Node("A", 0, 0, 10, 8, SITE, 10), s.Node("Z", 50, 0, 10, 7)]
    d = s.Drain("A", "Z", 0.01, 0.013, [s.Section("circular", 0.1), PIPE], wall=0.1)
    reach = s.design(nodes, [d], RAIN, 5, LIMITS).reaches[0]
    assert reach.section == PIPE and not reach.failures
    assert reach.cover == pytest.approx(0.9)
    assert s.manning(PIPE, d.slope, d.roughness, reach.depth).discharge == pytest.approx(0.06)
    limits = s.Limits(0.01, 0.02, 2, 0.02, 0.5)
    nodes[1] = replace(nodes[1], invert=7.9)
    bad = s.design(nodes, [replace(d, sizes=d.sizes[:1])], RAIN, 5, limits)
    reasons = " ".join(bad.reaches[0].failures)
    for word in ("Cover", "Speed", "Fall", "capacity", "higher"):
        assert word in reasons
    assert not s.plan(bad).checks[0]["ok"]
    open_drain = replace(d, sizes=[s.Section("trapezium", 0.1, 0.2, 2)], wall=0)
    failed = s.design(nodes, [open_drain], RAIN, 5, limits)
    assert any("Freeboard" in msg for msg in failed.reaches[0].failures)


def test_zero_runoff_branch_cannot_reduce_the_wet_peak():
    nodes, drains, _ = example()
    nodes[0] = replace(nodes[0], surfaces=[s.Surface("dry", 1000, 0)], tc=80)
    net = s.design(nodes, drains, s.IDF(2000, 0, 10, 1), 5, LIMITS)
    dry, wet, trunk = net.reaches
    assert dry.peak == dry.depth == dry.speed == 0
    assert wet.peak == pytest.approx(2)
    assert trunk.tc == pytest.approx(10.5)
    assert trunk.effective == 72000


def test_network_refuses_splits_loops_and_bad_nodes():
    nodes, drains, rain = example()
    for extra, reason in [(s.Drain("A", "Out", 0.01, 0.01, [PIPE]), "split"),
                          (s.Drain("Out", "J", 0.01, 0.01, [PIPE]), "loop")]:
        with pytest.raises(DrawingError, match=reason):
            s.design(nodes, [*drains, extra], rain, 5, LIMITS)
    for bad in [nodes[:-1], nodes + nodes[:1], [replace(nodes[0], invert=None), *nodes[1:]]]:
        with pytest.raises(DrawingError):
            s.design(bad, drains, rain, 5, LIMITS)
    for bad in [dict(slope=0), dict(roughness=-1), dict(sizes=[]), dict(wall=math.nan)]:
        with pytest.raises(DrawingError):
            s.design(nodes, [replace(drains[0], **bad), *drains[1:]], rain, 5, LIMITS)


def slow_pool(graph, area, diameter, cd):
    """Explicit small steps. Release using the old head, then add new water."""
    level = high = 0.0
    opening = math.pi * (diameter / 2)**2
    for a, b, x, y in graph.segments():
        count = math.ceil((b - a) * 60 / 0.02)
        dt = (b - a) * 60 / count
        for i in range(count):
            q = cd * opening * math.sqrt(2 * 9.80665 * level)
            level = max(0, level - dt * q / area) + dt * (x + (y - x) * i / count) / area
            high = max(high, level)
    return high * area, level * area


def test_random_routing_against_an_explicit_small_step_and_continuity():
    rng = random.Random(123)
    for _ in range(8):
        area, diameter = rng.uniform(10, 90), rng.uniform(0.05, 0.15)
        event = s.runoff(SITE, RAIN, 5, rng.uniform(2, 10), rng.uniform(3, 14))
        run = s.route(event.graph, area, diameter, 0.6, 0.5)
        high, left = slow_pool(event.graph, area, diameter, 0.6)
        assert run.volume == pytest.approx(high, rel=0.002)
        assert run.storage[-1] == pytest.approx(left, abs=0.02)
        assert run.released + run.storage[-1] == pytest.approx(event.graph.volume)
        assert min(run.storage) >= 0
    tail = s.route(s.Hydrograph((0, 1, 2, 500), (0, 1, 0, 0)), 1, 0.5, 0.6, 60)
    assert tail.released == pytest.approx(60)
    assert tail.storage[-1] < 1e-9


def test_exact_rising_inflow():
    # Choose area and opening so Q=sqrt(S). Inflow 3t then gives S=t² and Q=t.
    # At 10 s the pool holds 100 m3 and has released 50. Check each output interval.
    diameter = math.sqrt(4 / (math.pi * math.sqrt(2 * 9.80665)))
    run = s.route(s.Hydrograph((0, 1 / 6), (0, 30)), 1, diameter, 1, 1)
    np.testing.assert_allclose(run.storage, np.square(run.seconds))
    np.testing.assert_allclose(run.outflow, run.seconds)
    assert run.released == pytest.approx(50)
    assert run.volume == pytest.approx(100)
    assert np.trapezoid(run.outflow, run.seconds) == pytest.approx(50)


def test_storage_envelope_and_recharge():
    # Half the peak of the triangle leaves a triangle half as tall and half as wide.
    assert s.storage(SITE, RAIN, 5, 10, [10], 0.03).volume == pytest.approx(9)
    assert s.storage(SITE, RAIN, 5, 10, [10, 20], 0).volume == pytest.approx(48)
    assert s.storage(SITE, RAIN, 5, 10, [10], 0.1).volume == 0
    periods = [5, 10, 15, 30, 60]
    result = s.storage(SITE, RAIN, 5, 10, periods, 0.02, depth=1.2, cd=0.62, step_seconds=1)
    assert result.routing.peak == pytest.approx(0.02)
    assert result.volume == pytest.approx(result.routing.volume)
    assert result.volume > s.storage(SITE, RAIN, 5, 10, periods, 0.02).volume
    for d in periods:
        r = s.runoff(SITE, RAIN, 5, 10, d)
        trial = s.route(r.graph, result.routing.area, result.diameter, 0.62, 1)
        assert trial.peak <= 0.020000001
    critical = s.runoff(SITE, RAIN, 5, 10, result.duration)
    high, _ = slow_pool(critical.graph, result.routing.area, result.diameter, 0.62)
    assert high == pytest.approx(result.volume, rel=0.0001)
    # 10 m3 in 50% voids needs 20 m3 excavation. At 10 mm/h for 20 h need 50 m2.
    pit = s.recharge(10, 2, 2, 0.5, 10, 20)
    assert (pit.area, pit.length, pit.volume, pit.drain_hours) == (50, 25, 100, 20)
    assert s.recharge(10, 2, 2, 0.5, 100, 20).length == 5


def test_sheets_and_exports():
    start = perf_counter()
    nodes, drains, rain = example()
    net = s.design(nodes, drains, rain, 5, LIMITS)
    sheet = s.plan(net)
    change = s.compare([s.Surface("field", 5000, 0.2)], SITE, RAIN, 5, 20, 10)
    tank = s.storage(SITE, RAIN, 5, 10, [10, 20], 0.03, depth=1, cd=0.6)
    sheet.pages = [s.long_section(net, "A"), s.hydrograph(change, tank)]
    for drawing in [sheet, *sheet.pages]:
        assert drawing.outline()["art"] and drawing.tables and drawing.notes and drawing.signs
    print(f"Branched network, storage and three drawings {perf_counter()-start:.4f} s")
    assert sheet.to_pdf().startswith(b"%PDF")
    assert sheet.to_dxf().startswith(b"  0")
    assert sheet.to_xlsx().startswith(b"PK")


def ring_area(ring):
    return sum(a * d - b * c for (a, b), (c, d) in zip(ring, ring[1:])) / 2


def test_inclined_plane_from_grid_and_points():
    y, x = np.indices((9, 11))
    z = 100 - 2 * x
    grid = t.analyse(z, 2, (20, 30))
    assert np.all(grid.d8.degrees[:, :-1] == 0)
    assert np.all(grid.dinf.area[:, -1] == 44)
    assert t.path(grid, (3, 7)) == [(3, 7), (3, 8), (3, 9), (3, 10)]
    basin = t.catchment(grid, (3, 7))
    assert basin.area == 32
    assert sum(map(ring_area, basin.rings)) == 32
    assert min(basin.rings[0]) == (19, 35)
    survey = np.column_stack((20 + x.ravel() * 2, 30 + y.ravel() * 2, z.ravel()))
    points = t.from_points(survey[::-1], 2)
    np.testing.assert_equal(points.levels, z)
    sparse = t.from_points(survey[[0, 10, -1, -11, 38]], 2)
    np.testing.assert_allclose(sparse.levels, z)


@pytest.mark.parametrize("angle", [12, 29, 59, 97, 160, 201, 265, 312, 340])
def test_d_infinity_on_oblique_planes(angle):
    y, x = np.indices((13, 13))
    theta = math.radians(angle)
    grid = t.analyse(-x * math.cos(theta) - y * math.sin(theta), 1)
    assert grid.dinf.degrees[5, 5] == pytest.approx(angle)
    assert grid.d8.degrees[5, 5] == (round(angle / 45) * 45) % 360
    for f in (grid.d8, grid.dinf):
        assert f.area[f.first < 0].sum() == pytest.approx(169)
    basin = t.catchment(grid, (6, 6), dinf=True)
    assert basin.area == pytest.approx(grid.dinf.area[6, 6])
    assert np.any((basin.fraction > 0) & (basin.fraction < 1))
    assert sum(map(ring_area, basin.rings)) == np.count_nonzero(basin.fraction)


def test_cone_and_a_bowl_with_a_low_spill():
    y, x = np.indices((31, 31))
    r = np.hypot(x - 15, y - 15)
    cone = t.analyse(-r, 1)
    np.testing.assert_equal(cone.filled, -r)
    assert cone.d8.degrees[15, 20] == 0
    assert cone.d8.degrees[15, 10] == 180
    assert cone.d8.degrees[10, 10] == 225
    # On the east ray one step drops 1 m. Either adjacent facet drops a further
    # sqrt(37)-6 across its far edge, tilting the direction slightly north or south.
    tilt = math.degrees(math.atan(math.sqrt(37) - 6))
    angle = cone.dinf.degrees[15, 20]
    assert min(angle, 360 - angle) == pytest.approx(tilt)
    for f in [cone.d8, cone.dinf]:
        theta = np.radians(f.degrees)
        outward = (x - 15) * np.cos(theta) + (y - 15) * np.sin(theta)
        assert np.all(outward[(r > 0) & (r < 15)] > 0)
        assert f.area[f.first < 0].sum() == pytest.approx(r.size)
    bowl = t.analyse(r, 1)
    assert bowl.filled[15, 15] == 15
    walk = t.path(bowl, (15, 15), dinf=True)
    assert len(set(walk)) == len(walk) and r[walk[-1]] == 15
    z = np.full((5, 5), 6)
    z[1:4, 1:4] = 1
    z[2, 2], z[0, 2] = 0, 3
    grid = t.analyse(z, 2)
    # First 4 m3 in the centre, then 18 m3 over nine cells raises them 0.5 m.
    wet = t.standing_water(grid, 22)
    assert wet.depth[2, 2] == pytest.approx(1.5)
    assert wet.depth[1, 1] == pytest.approx(0.5)
    assert wet.stored == pytest.approx(22)
    full = t.standing_water(grid, 100)
    assert full.stored == 76 and full.overflow == 24
    assert t.standing_water(grid, 0).stored == 0


def test_random_flood_against_relaxation_and_paths_against_accumulation():
    rng = np.random.default_rng(6)
    for _ in range(12):
        z = rng.integers(0, 12, size=(10, 12))
        grid = t.analyse(z, 1)
        # Start submerged, repeatedly drain to the lowest neighbour down to the bed.
        level = z.copy()
        level[1:-1, 1:-1] = z.max()
        while True:
            previous = level.copy()
            for i in range(1, 9):
                for j in range(1, 11):
                    level[i, j] = max(z[i, j], level[i-1:i+2, j-1:j+2].min())
            if np.array_equal(level, previous):
                break
        np.testing.assert_equal(grid.filled, level)
        counts = np.zeros_like(z)
        for point in np.ndindex(z.shape):
            for cell in t.path(grid, point):
                counts[cell] += 1
        np.testing.assert_equal(counts, grid.d8.area)
        for f in (grid.d8, grid.dinf):
            assert f.area[f.first < 0].sum() == pytest.approx(z.size)
        outlet = np.unravel_index(counts.argmax(), counts.shape)
        catch = t.catchment(grid, outlet)
        assert sum(map(ring_area, catch.rings)) == counts.max()


def test_terrain_speed():
    z = np.random.default_rng(123).normal(size=(250, 250))
    start = perf_counter()
    grid = t.analyse(z, 2)
    flow = perf_counter()
    point = np.unravel_index(grid.d8.area.argmax(), z.shape)
    basin = t.catchment(grid, point)
    t.path(grid, (122, 122))
    t.standing_water(grid, 1000)
    elapsed = perf_counter() - start
    print(f"250 x 250 flow {flow-start:.3f} s, with catchment, path and water {elapsed:.3f} s")
    assert basin.area == grid.d8.area[point]
    assert elapsed < 2


def test_flat_grid_drains_without_cycles_or_storage():
    grid = t.analyse(np.zeros((12, 15)), 3)
    for flow in (grid.d8, grid.dinf):
        assert flow.area[flow.first < 0].sum() == 1620
    for point in np.ndindex(grid.levels.shape):
        walk = t.path(grid, point)
        assert len(set(walk)) == len(walk)
        assert walk[-1][0] in (0, 11) or walk[-1][1] in (0, 14)
    assert t.standing_water(grid, 500).overflow == 500


@pytest.mark.parametrize("bad", [math.nan, math.inf, -1, 0, 10**500, None, True, "1"])
def test_wrong_numbers(bad):
    for calc in (lambda: s.intensity(RAIN, bad, 5),
                 lambda: s.manning(PIPE, 0.01, bad),
                 lambda: s.runoff([s.Surface("roof", bad, 0.9)], RAIN, 5, 10),
                 lambda: s.recharge(2, 1, 1, 0.4, bad, 1),
                 lambda: s.route(s.Hydrograph((0, 1), (0, 1)), 10, bad, 0.6),
                 lambda: t.analyse(np.ones((3, 3)), bad)):
        with pytest.raises(DrawingError):
            calc()


@pytest.mark.parametrize("calc", [
    lambda: s.Table([], [10], [[]]),
    lambda: s.Table([10, 5], [10], [[100, 90]]),
    lambda: s.Table([5, 10], [10], [[90]]),
    lambda: s.Table([5], [5, 10], [[90], [80]]),
    lambda: s.intensity(s.Table([10], [5], [[90]]), 20, 5),
    lambda: s.intensity(s.Daily(100, 5), 10, 10),
    lambda: s.intensity(s.Daily(100, 5), 1441, 5),
    lambda: s.intensity(s.IDF(10, 1, -1, 1), 10, 5),
    lambda: s.runoff([], RAIN, 5, 10),
    lambda: s.runoff([s.Surface("roof", 2, 1.1)], RAIN, 5, 10),
    lambda: s.compare(SITE, SITE[:1], RAIN, 5, 10, 10),
    lambda: s.manning(PIPE, 0.01, 0.01, 2),
    lambda: s.manning(s.Section("trapezium", 1, 1), 0.01, 0.01),
    lambda: s.route(s.Hydrograph((0, 1, 1), (0, 1, 0)), 10, 1, 0.6),
    lambda: s.route(s.Hydrograph((0, 20000), (0, 1)), 10, 1, 0.6, 0.01),
    lambda: s.storage(SITE, RAIN, 5, 10, [], 0.01),
    lambda: s.storage(SITE, RAIN, 5, 10, [10], 0.01, depth=1),
    lambda: t.analyse([], 1),
    lambda: t.analyse([[0], [1, 2]], 1),
    lambda: t.analyse(np.full((4, 4), np.nan), 1),
    lambda: t.analyse(np.zeros((501, 500)), 1),
    lambda: t.from_points([[0, 0, 1], [2, 2, 3], [3, 3, 3]], 1),
    lambda: t.from_points([[0, 0, 1], [0, 0, 3], [3, 3, 3]], 1),
    lambda: t.path(t.analyse(np.ones((4, 4)), 1), (-1, 3)),
    lambda: t.standing_water(t.analyse(np.ones((4, 4)), 1), -1),
])
def test_damaged_inputs(calc):
    with pytest.raises(DrawingError):
        calc()
