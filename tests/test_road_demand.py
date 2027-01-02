"""City demand, with invented examples, hand solutions and exhaustive route checks."""

import math
import random
from itertools import permutations
from time import perf_counter

import numpy as np
import pytest

from plan2cad.model import DrawingError
from plan2cad.roads import demand as d
from plan2cad.roads.demand import BPR, Count, Curve, Link, Mode, Network, Node, Peak, Zone

NODES = [Node(0, 0), Node(1000, 0)]
ONE = Network(NODES, [Link(0, 1, 1000, 60, 100, False)], [0, 1])
PARALLEL = Network(NODES, [Link(0, 1, 1000, 60, 100, True, BPR(1, 1)),
                           Link(0, 1, 1500, 60, 100, True, BPR(0, 1))], [0, 1])
OD = [[0, 100], [0, 0]]


def test_morning_and_evening_end_to_end():
    # 100 trips per row, three times as many stay as leave, mean 250 m.
    # Every bus utility is log(3) above car. Each car holds two people.
    minutes = [[5, 10], [10, 5]]
    fare = [[0, 5], [5, 0]]
    modes = [Mode("car", minutes, fare, 0, -0.1, -0.2, 2, 1),
             Mode("bus", minutes, fare, math.log(3), -0.1, -0.2, 30, 3)]
    distances = [[0, 1000], [1000, 0]]
    morning = Peak([Zone(200, 0.5, 50, 1)] * 2, distances, 250, modes, True)
    evening = Peak([Zone(50, 1, 100, 0.5)] * 2, distances, 500, modes)
    am_pm = d.peaks(ONE, morning, evening)
    am = am_pm.morning
    assert am.ends.attraction_factor == 2
    assert am.distribution.beta_per_km == pytest.approx(math.log(3))
    assert am.distribution.mean_m == pytest.approx(250)
    q = am.distribution.trips
    np.testing.assert_allclose(q, [[75, 25], [25, 75]])
    np.testing.assert_allclose(q.sum(axis=1), am.ends.made)
    np.testing.assert_allclose(q.sum(axis=0), am.ends.drawn)
    np.testing.assert_allclose(sum(am.modes.people.values()), q)
    assert am.modes.people["car"].sum() == pytest.approx(50)
    # 25 cars and five buses in all. Each direction gets 1/8 of those PCU.
    assert am.roads.trips.sum() == pytest.approx(40)
    assert am.roads.flow == pytest.approx([5, 5])
    assert am_pm.evening.distribution.beta_per_km == 0
    assert am_pm.evening.roads.trips.sum() == pytest.approx(20)
    page = d.draw(am, "Morning", [Count(1, 5, 1, True)])
    assert "Person trips/h" in page.tables[-1]["title"]
    worst = next(t for t in page.tables if "Highest" in t["title"])
    assert worst["rows"][0][3] == pytest.approx(5)
    assert page.to_pdf().startswith(b"%PDF") and page.to_xlsx().startswith(b"PK")
    assert page.to_dxf()
    assert {a["layer"] for a in page.art} == {"FLOW", "ZONES"}
    assert {a["layer"] for a in page.pages[0].art} == {"RATIO", "ZONES"}


def test_gravity_asymmetric_with_empty_margin_and_calibration():
    p, a = [0, 30, 70], [60, 40, 0]
    distances = [[0, 500, 700], [500, 0, 100], [700, 100, 0]]
    flat = d.gravity(p, a, distances, beta_per_km=0)
    np.testing.assert_allclose(flat.trips, [[0, 0, 0], [18, 12, 0], [42, 28, 0]])
    # Cost difference on exchanging a pair is 100 m. At beta=10 ln(2)
    # cross product ratio = 2, so x(x+10)=2(30-x)(60-x).
    x = (190 - math.sqrt(190**2 - 4 * 3600)) / 2
    expected = [[0, 0, 0], [x, 30-x, 0], [60-x, 10+x, 0]]
    fitted = d.gravity(p, a, distances, target_m=(43000 - 100*x) / 100)
    np.testing.assert_allclose(fitted.trips, expected, rtol=1e-6)
    assert fitted.beta_per_km == pytest.approx(10 * math.log(2), rel=1e-5)


def test_cost_sensitive_logit_and_growth():
    free = np.zeros((2, 2))
    modes = [Mode("walk", free, free, 1000, 0, 0, 1, 0),
             Mode("car", free, [[0, 1], [0, 0]], 1000, 0, -math.log(4), 1, 1)]
    result = d.split(OD, modes)
    assert result.people["walk"].sum() == pytest.approx(80)
    assert result.car_units.sum() == pytest.approx(20)
    cases = d.forecast(result.car_units, 0.5, 1, [[1, 1.5], [1, 1]])
    assert [q.sum() for q in (cases.low, cases.middle, cases.high)] == pytest.approx([10, 20, 30])
    assert d.assign(ONE, cases.high).flow == pytest.approx([30, 0])


def test_gap_at_reported_flow_and_equal_times_on_parallel_roads():
    # One minute plus x/100 versus constant 1.5. First load costs 200
    # PCU-minutes, with 150 on the now shortest path.
    first = d.assign(PARALLEL, OD, "all_or_nothing")
    assert first.flow == pytest.approx([100, 0])
    assert first.relative_gap == pytest.approx(0.25)
    partial = d.assign(PARALLEL, OD, "incremental", fractions=[0.6, 0.4])
    assert partial.flow == pytest.approx([60, 40])
    assert partial.relative_gap == pytest.approx(6 / 156)
    limited = d.assign(PARALLEL, OD, max_iterations=1)
    assert not limited.converged and limited.relative_gap == first.relative_gap
    history = []
    final = d.assign(PARALLEL, OD, progress=lambda i, gap: history.append((i, gap)))
    assert final.flow == pytest.approx([50, 50])
    assert final.minutes == pytest.approx([1.5, 1.5])
    assert final.relative_gap < 1e-10
    assert history[0] == (1, 0.25) and history[-1] == (2, final.relative_gap)
    with pytest.raises(DrawingError, match="stopped"):
        d.assign(PARALLEL, OD, progress=lambda i, gap: False)
    with pytest.raises(DrawingError, match="direction"):
        d.assign(PARALLEL, np.transpose(OD))


@pytest.mark.parametrize("method", ["equilibrium", "frank_wolfe"])
def test_three_used_roads_and_one_unused(method):
    # At 2 min the three faster roads carry 100, 50 and 25 PCU/h.
    # Their slopes are 1/100, 1/50 and 1/25. The fourth starts at 3 min.
    links = [Link(0, 1, 1000, 60, cap, True, BPR(1, 1)) for cap in (100, 50, 25)]
    net = Network(NODES, [*links, Link(0, 1, 3000, 60, 100, True)], [0, 1])
    found = d.assign(net, [[0, 175], [0, 0]], method, tolerance=1e-8)
    assert found.converged and found.iterations >= 3
    assert found.flow == pytest.approx([100, 50, 25, 0])
    assert found.minutes == pytest.approx([2, 2, 2, 3])
    assert found.flow.sum() == pytest.approx(175)


def test_braess_hand_example():
    # Synthetic diamond. Two links cost 1+x/100 minutes, two cost 45.
    # Without the shortcut each route takes 21+45 at the equal split.
    # The one-minute shortcut attracts all 4000. 41+1+41 < 41+45.
    nodes = [Node(0, 0), Node(1, 1), Node(1, -1), Node(2, 0)]
    fixed = BPR(0, 1)
    links = [Link(0, 1, 1000, 60, 100, True, BPR(1, 1)),
             Link(1, 3, 45000, 60, 10000, True, fixed),
             Link(0, 2, 45000, 60, 10000, True, fixed),
             Link(2, 3, 1000, 60, 100, True, Curve([(0, 1), (1, 2)]))]
    od = [[0, 4000], [0, 0]]
    before = d.assign(Network(nodes, links, [0, 3]), od)
    assert before.flow == pytest.approx([2000] * 4)
    assert sum(before.minutes[:2]) == pytest.approx(66)
    assert sum(before.minutes[2:]) == pytest.approx(66)
    after = d.assign(Network(nodes, [*links, Link(1, 2, 1000, 60, 5000, True, fixed)], [0, 3]), od)
    assert after.flow == pytest.approx([4000, 0, 0, 4000, 4000])
    assert after.minutes @ after.flow / 4000 == pytest.approx(83)
    assert before.converged and after.converged


def test_random_shortest_paths_against_enumeration():
    rng = random.Random(25)
    n = 5
    nodes = [Node(i, 0) for i in range(n)]
    for _ in range(12):
        links = [Link(i, j, rng.uniform(100, 3000), 60, 100, True)
                 for i, j in permutations(range(n), 2)]
        graph = Network(nodes, links, list(range(n)))
        lengths = {(link.start, link.end): link.length_m for link in links}
        trips = np.array([[rng.randrange(50) for _ in nodes] for _ in nodes])
        found = d.assign(graph, trips, "all_or_nothing")
        expected = dict.fromkeys(lengths, 0)
        for i, j in lengths:
            others = set(range(n)) - {i, j}
            paths = [(i, *p, j) for k in range(n-1) for p in permutations(others, k)]
            best = min(paths, key=lambda p: sum(lengths[e] for e in zip(p, p[1:])))
            for edge in zip(best, best[1:]):
                expected[edge] += trips[i, j]
        assert found.flow == pytest.approx(list(expected.values()))
        for i in range(n):
            net = sum(q * ((e.start == i) - (e.end == i)) for q, e in zip(found.flow, links))
            assert net == pytest.approx(trips[i].sum() - trips[:, i].sum())


def test_estimate_shared_link_and_validate_without_leakage():
    # 10 from 0 to 1 and 20 from 0 to 2 use the first arc, observed 60.
    # Equal variances split the missing 30 three ways (two OD changes and
    # one measurement residual). The independent downstream count is 50.
    net = Network([*NODES, Node(2000, 0)], [Link(0, 1, 1000, 60, 100, True),
                                           Link(1, 2, 1000, 60, 100, True)], [0, 1, 2])
    base = d.assign(net, [[0, 10, 20], [0, 0, 0], [0, 0, 0]])
    counts = [Count(0, 60, 5), Count(1, 50, 1, True)]
    fit = d.estimate(base, counts, prior_sd=5)
    assert fit.converged and "Many matrices" in fit.warning
    np.testing.assert_allclose(fit.trips, [[0, 20, 30], [0, 0, 0], [0, 0, 0]])
    another = d.estimate(base, [counts[0], Count(1, 999, 1, True)], 5)
    np.testing.assert_array_equal(another.trips, fit.trips)
    assert fit.fit[0].modelled == pytest.approx(50)
    check = d.validate(d.assign(net, fit.trips), [counts[1]])[0]
    assert check.geh == pytest.approx(math.sqrt(10))
    assert check == fit.fit[1]
    assert d.validate(base, [Count(0, 30, 1)])[0].geh == 0
    # A zero count pushes the smaller flow to its non-negativity bound.
    zero = d.estimate(base, [Count(0, 0, 1)], 5)
    assert zero.trips[0, 1] == 0
    assert zero.trips[0, 2] == pytest.approx(20 / 26, abs=1e-5)


def test_zero_and_diagonal_stay_off_the_roads():
    found = d.assign(ONE, [[10, 0], [0, 20]])
    assert found.flow.sum() == found.relative_gap == 0
    assert d.validate(found, [Count(1, 0, 1)])[0].geh == 0
    assert d.draw(found).checks[0]["ok"]
    assert d.assign(ONE, OD).minutes == pytest.approx([1.15, 1])


def test_table_interpolation_and_map_of_separate_directions():
    curve = Curve([(0, 1), (1, 1.5), (2, 3)])
    net = Network(NODES, [Link(0, 1, 2000, 60, 100, False, curve)], [0, 1])
    found = d.assign(net, [[0, 50], [150, 0]])
    assert found.minutes == pytest.approx([2.5, 4.5])
    page = d.draw(found)
    assert page.tables[0]["rows"][0][:3] == [1, 1, 0]
    forward, _, reverse, _ = [a for a in page.pages[0].art if a["kind"] == "line"]
    assert forward["color"] != reverse["color"]
    assert forward["points"][0][1] != reverse["points"][0][1]


@pytest.mark.parametrize("bad", [-1, math.nan, math.inf, 10**400, None, "bad"])
def test_bad_numbers(bad):
    with pytest.raises(DrawingError):
        d.generate([Zone(bad, 1, 1, 1)])
    with pytest.raises(DrawingError):
        d.assign(ONE, [[0, bad], [0, 0]])
    with pytest.raises(DrawingError):
        d.assign(Network(NODES, [Link(0, 1, 1, 1, bad, True)], [0, 1]), OD)
    with pytest.raises(DrawingError):
        d.validate(d.assign(ONE, OD), [Count(0, bad, 1)])


@pytest.mark.parametrize("call", [
    lambda: d.generate([]),
    lambda: d.generate([Zone(10, 1, 20, 1)]),
    lambda: d.gravity([1], [2], [[1]], target_m=1),
    lambda: d.gravity([1], [1], [[1]], target_m=2),
    lambda: d.gravity([1], [1], [[1]]),
    lambda: d.split(OD, []),
    lambda: d.split(OD, [Mode("car", OD, OD, 0, 1, 1, 0, 1)]),
    lambda: d.forecast(OD, 1, 3, 2),
    lambda: d.assign(ONE, []),
    lambda: d.assign(ONE, [[0, True], [1, 0]]),
    lambda: d.assign(ONE, [[0, 1e12], [1, 0]]),
    lambda: d.assign(ONE, [[1], []]),
    lambda: d.assign(ONE, OD, "incremental", fractions=[0.1, 0.3]),
    lambda: d.assign(ONE, OD, "other"),
    lambda: d.assign(Network(NODES, ONE.links, [0, 0]), OD),
    lambda: d.assign(Network(NODES, [Link(0, 2, 1, 1, 1, True)], [0, 1]), OD),
    lambda: d.assign(Network(NODES, [Link(0, 1, 0, 1, 1, True)], [0, 1]), OD),
    lambda: d.assign(Network(NODES, [Link(0, 1, 1, 1, 0, True)], [0, 1]), OD),
    lambda: d.estimate(d.assign(ONE, OD), [Count(0, 2, 1, True)], 1),
    lambda: d.estimate(d.assign(ONE, OD), [Count(0, 2, 1), Count(0, 3, 1, True)], 1),
])
def test_bad_input(call):
    with pytest.raises(DrawingError):
        call()


@pytest.mark.parametrize("points", [[], [(0, 1)], [(0, 1), (1, 0)], [(0, 1), (0, 2)]])
def test_bad_curve(points):
    with pytest.raises(DrawingError):
        d.assign(Network(NODES, [Link(0, 1, 1, 1, 1, True, Curve(points))], [0, 1]), OD)


def test_city_size():
    # Synthetic 500-node ring with local, intermediate and long connections.
    rng = random.Random(25)
    net = Network([Node(i % 25, i // 25) for i in range(500)],
                  [Link(i, (i + step) % 500, rng.uniform(800, 1800), 45, 450, True)
                   for i in range(500) for step in (-25, -5, -1, 1, 5, 25)], list(range(0, 500, 5)))
    trips = [[rng.uniform(5, 20) if i != j else 0 for i in net.zones] for j in net.zones]
    start = perf_counter()
    log = []

    def watch(i, gap):
        log.append(gap)
        return perf_counter() - start < 48

    result = d.assign(net, trips, progress=watch)
    seconds = perf_counter() - start
    print(f"City: {seconds:.3f} s, {len(log)} iterations, gap {log[0]:.6g} to {log[-1]:.6g}")
    assert len(net.links) == 3000 and len(net.zones) == 100
    assert log[0] > 0.001 and result.relative_gap <= 0.001
    assert seconds < 60


@pytest.mark.parametrize("through, flow", [(True, 0.0), (False, 100.0)])
def test_nobody_drives_through_the_middle_of_an_area(through, flow):
    """0 to 1 is shorter by way of zone 2, but that is no road."""
    nodes = [d.Node(0, 0), d.Node(2000, 0), d.Node(1000, 0), d.Node(1000, 900)]
    links = [d.Link(a, b, m, 40.0, 1e6, False) for a, b, m in (
        (0, 2, 1000), (2, 1, 1000), (0, 3, 1400), (3, 1, 1400))]
    got = d.assign(d.Network(nodes, links, [0, 1, 2], through=through),
                   np.array([[0, 100.0, 10], [0, 0, 0], [0, 0, 0]]))
    by = {(a.start, a.end): f for a, f in zip(got.arcs, got.flow)}
    assert by[0, 3] == pytest.approx(flow) and by[0, 2] == pytest.approx(110 - flow)


def test_an_answer_goes_on_from_another_one():
    """Same equilibrium, fewer rounds, and only where it makes sense."""
    links = [Link(a, b, m, 40.0, 300.0, False) for a, b, m in (
        (0, 1, 1000), (1, 3, 1200), (0, 2, 1100), (2, 3, 1000), (1, 2, 500))]
    net = Network([Node(0, 0), Node(1, 0), Node(0, 1), Node(1, 1)], links, [0, 3])
    trips = np.array([[0, 700.0], [500.0, 0]])
    cold = d.assign(net, trips, tolerance=1e-6)
    more = d.assign(net, 1.1 * trips, tolerance=1e-6)
    warm = d.assign(net, 1.1 * trips, tolerance=1e-6, start=1.1 * cold.flow)
    assert warm.flow == pytest.approx(more.flow, rel=2e-2)
    assert warm.relative_gap <= 1e-6 and warm.iterations <= more.iterations
    with pytest.raises(DrawingError):
        d.assign(net, trips, "incremental", start=cold.flow)
    with pytest.raises(DrawingError):
        d.assign(net, trips, start=[1.0, 2.0])
