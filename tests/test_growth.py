"""Artificial towns, hand counts and independent, cell-by-cell growth checks."""

import os
import time
import tracemalloc
from dataclasses import replace

import numpy as np
import pytest

from plan2cad.model import DrawingError
from plan2cad.urban import growth
from plan2cad.urban.growth import Drivers, Map, Settings, compare, fit, solve


def city(n=35, seed=7):
    rng = np.random.default_rng(seed)
    shape = (n, n)
    old = rng.random(shape) < 0.23
    roads = rng.uniform(0, 500, shape)
    centre = rng.uniform(0, 2000, shape)
    slope = rng.uniform(0, 20, shape)
    park = rng.random(shape) < 0.1
    # Generate observations by comparing a logistic error to a known linear rule.
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(old, 1), (3, 3))
    neighbours = windows.sum(axis=(2, 3)) - old
    index = -0.8 - 0.004 * roads + 0.0008 * centre - 0.09 * slope + 0.32 * neighbours
    new = old | ((rng.logistic(size=shape) < index) & ~park)
    return [Map(2000, 10, old), Map(2005, 10, new)], Drivers(roads, centre, slope, park)


@pytest.mark.parametrize("seed", [13, 72])
def test_known_conversion_odds_and_spatial_holdouts(seed):
    maps, d = city(360, seed)
    s = Settings(penalty=0.0001, blocks=4)
    result = fit(*maps, d, s)
    assert result.coefficients == pytest.approx((-0.8, -0.004, 0.0008, -0.09, 0.32), rel=0.09)
    for value, (lo, hi) in zip(result.coefficients, result.intervals):
        assert lo < value < hi
    assert [(f.axis, f.first, f.last) for f in result.folds] == [
        ("row", 0, 89), ("row", 90, 179), ("row", 180, 269), ("row", 270, 359)]
    assert sum(f.cells for f in result.folds) == result.eligible
    assert all(0 < f.log_loss < np.log(2) for f in result.folds)
    # Refitting after excluding the first strip must give its reported held-out loss.
    mask = d.protected.copy()
    mask[:90] = True
    a, b = maps
    built = b.built.copy()
    built[:90] = a.built[:90]
    sub = fit(a, replace(b, built=built), replace(d, protected=mask), s)
    i, r, c, t, h = sub.coefficients
    valid = ~(a.built | d.protected)
    valid[90:] = False
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(a.built, 1), (3, 3))
    z = i + r*d.road_m + c*d.centre_m + t*d.slope_deg + h*windows.sum(axis=(2, 3))
    p = 1 / (1 + np.exp(-z[valid]))
    assert -np.log(np.where(b.built[valid], p, 1 - p)).mean() == pytest.approx(
        result.folds[0].log_loss)


def test_penalty_zeroes_weak_effects_and_constants_have_no_interval():
    maps, d = city()
    result = fit(*maps, replace(d, road_m=np.ones_like(d.road_m)), Settings(penalty=5))
    assert result.coefficients[1:] == (0, 0, 0, 0)
    assert result.intervals[1] is None
    assert result.coefficients[0] == pytest.approx(
        np.log(result.gains / (result.eligible - result.gains)))


def test_three_by_three_by_hand():
    a = np.array([[1, 0, 0], [0, 0, 0], [0, 0, 1]])
    b = np.array([[1, 1, 1], [0, 1, 1], [0, 0, 1]])
    c = np.array([[1, 1, 0], [1, 1, 0], [0, 0, 1]])
    # Two hits, two misses, one false alarm. One extra missed, one pair misplaced.
    assert compare(a, b, c) == growth.Scores(2/5, 1/9, 2/9)
    assert compare(a, b, a) == growth.Scores(0, 4/9, 0)
    assert compare(a, b, b) == growth.Scores(1, 0, 0)
    assert compare(a, a, a) == growth.Scores(None, 0, 0)


def test_exact_demand_and_protection_in_every_run():
    maps, d = city()
    start = maps[-1].built
    s = Settings(seed=4, runs=17)
    out = solve(maps, d, land_m2=[0, 325, 75, 700], settings=s)
    assert out.annual_cells == (0, 4, 0, 7)
    assert [(out.first_run == y).sum() for y in range(2006, 2010)] == [0, 4, 0, 7]
    assert np.all(out.probability[start] == 1)
    assert not out.probability[d.protected & ~start].any()
    assert out.probability[~start].sum() == pytest.approx(11)
    assert np.any((out.probability > 0) & (out.probability < 1))
    # 100 people/ha gives 100 m2 for each extra person.
    other = solve(maps, d, population=[70, 70, 74, 74, 81], density_per_ha=100, settings=s)
    np.testing.assert_array_equal(out.probability, other.probability)
    capacity = int((~(start | d.protected)).sum())
    full = solve(maps, d, land_m2=[100 * capacity], settings=Settings(runs=2))
    np.testing.assert_array_equal(full.probability, start | ~d.protected)
    with pytest.raises(DrawingError, match="Reduce demand"):
        solve(maps, d, land_m2=[100 * capacity + 1])


def test_random_towns_against_slow_synchronous_reverse_scan():
    for seed in range(5):
        maps, d = city(14, seed)
        settings = Settings(seed=seed, runs=3, temperature=0.7)
        out = solve(maps, d, land_m2=[400, 600, 300], settings=settings)
        _, r, c, s, h = out.fit.coefficients
        runs = []
        for run in range(3):
            rng = np.random.default_rng([seed, run, 2])
            built = maps[-1].built.copy()
            sites = ~(built | d.protected)
            for demand in (4, 6, 3):
                errors = np.zeros(built.shape)
                errors[sites] = -np.log(rng.standard_exponential(sites.sum()))
                choices = []
                for i, j in reversed(list(np.ndindex(built.shape))):
                    if built[i, j] or d.protected[i, j]:
                        continue
                    around = built[max(i-1, 0):i+2, max(j-1, 0):j+2].sum()
                    value = r*d.road_m[i, j] + c*d.centre_m[i, j] + s*d.slope_deg[i, j]
                    choices.append(((value + h*around)/0.7 + errors[i, j], i, j))
                for _, i, j in sorted(choices, reverse=True)[:demand]:
                    built[i, j] = True
            runs.append(built)
        np.testing.assert_array_equal(out.probability, np.mean(runs, axis=0))
        np.testing.assert_array_equal(out.first_run > 0, runs[0])
        # The physical layout of the arrays cannot decide which site wins.
        other = solve([replace(m, built=np.asfortranarray(m.built)) for m in maps],
                      Drivers(*(np.asfortranarray(v) for v in vars(d).values())),
                      land_m2=[400, 600, 300], settings=settings)
        np.testing.assert_array_equal(out.probability, other.probability)


def test_edge_wins_and_first_line_warns_even_in_the_exports():
    a = np.zeros((5, 5), bool)
    a[0, 0] = True
    b = a.copy()
    b[0, 1] = True
    c = b.copy()
    c[1, 1] = True  # only unprotected site touching both buildings
    park = np.zeros_like(a)
    park[1, 0] = True
    zero = np.zeros_like(a, float)
    drivers = Drivers(zero, zero, zero, park)
    maps = [Map(2010, 10, a), Map(2011, 10, b), Map(2012, 10, c)]
    result = solve(maps, drivers, land_m2=[100, 200])
    test = result.test
    assert test.unchanged == growth.Scores(0, 1/25, 0)
    assert test.edge == growth.Scores(1, 0, 0)
    assert not test.beats_both
    assert any(b.log_loss is None for b in result.fit.folds)
    drawing = growth.draw(result)
    assert "did not beat" in drawing.name
    assert drawing.checks[0]["ok"] is False
    assert drawing.notes[0] == drawing.checks[0]["text"] == drawing.name
    assert drawing.to_pdf().startswith(b"%PDF")
    assert drawing.to_xlsx().startswith(b"PK")
    cad = drawing.to_dxf()
    assert b"PROTECTED" in cad and b"did not beat" in cad


def test_later_observation_cannot_choose_the_amount_or_fit():
    maps, d = city()
    a, b = maps
    # Two years at the earlier five-year rate, regardless of what later happened.
    blank = Map(2007, 10, b.built)
    all_open = Map(2007, 10, b.built | ~d.protected)
    first = solve([a, b, blank], d, land_m2=[200])
    last = solve([a, b, all_open], d, land_m2=[0])
    assert first.fit == last.fit == fit(a, b, d)
    n = round(2 * (b.built.sum() - a.built.sum()) / 5)
    assert first.test.allocated == last.test.allocated == n
    assert first.test.observed == 0 and last.test.observed > n
    assert first.test.unchanged == growth.Scores(None, 0, 0)
    assert not first.test.beats_both
    assert first.test.model.quantity == first.test.edge.quantity == n / b.built.size
    assert last.test.model.allocation == last.test.edge.allocation == 0
    assert first.first_run.max() == 2008


def test_extrapolation_reports_exhausted_land_without_using_protected_sites():
    # The first year added three. Two more years would require six of four open cells.
    old = np.zeros((2, 4), int)
    middle = np.array([[1, 1, 1, 0], [0, 0, 0, 0]])
    park = np.array([[0, 0, 0, 1], [0, 0, 0, 0]])
    maps = [Map(2000, 1, old), Map(2001, 1, middle), Map(2003, 1, 1 - park)]
    out = solve(maps, Drivers(old, old, old, park), land_m2=[0], settings=Settings(runs=2))
    assert (out.test.requested, out.test.allocated, out.test.observed) == (6, 4, 4)
    assert out.test.model == out.test.edge == growth.Scores(1, 0, 0)
    assert not out.test.beats_both
    np.testing.assert_array_equal(out.probability, 1 - park)


def test_ordinary_forecast():
    maps, d = city(100)
    events = []
    start = time.perf_counter()
    out = solve(maps, d, land_m2=[10_000] * 10, progress=lambda i, n: events.append((i, n)))
    print(f"100 by 100, ten years, 30 runs in {time.perf_counter() - start:.3f} s")
    assert events == [(i, 306) for i in range(307)]
    assert np.bincount(out.first_run.ravel())[2006:].tolist() == [100] * 10
    assert out.probability[~maps[-1].built].sum() == pytest.approx(1000)


def test_road_corridor_beats_edge_and_persistence():
    # Every year, one more column beside the road. No building in the initial map.
    _, x = np.indices((20, 20))
    d = Drivers(x*10, x*0, x*0, x == 19)
    maps = [Map(2000 + i, 10, x < i) for i in range(3)]
    out = solve(maps, d, land_m2=[2000], settings=Settings(temperature=0.01))
    assert out.test.model == growth.Scores(1, 0, 0)
    assert not out.test.beats_both  # the edge rule is just as good
    # Put the next strip of low road distances away from the edge.
    road = x.copy()
    road[:, [1, 10]] = road[:, [10, 1]]
    maps[-1] = replace(maps[-1], built=road < 2)
    out = solve(maps, replace(d, road_m=road*10), land_m2=[2000],
                settings=Settings(temperature=0.01))
    assert out.test.model == growth.Scores(1, 0, 0)
    assert out.test.edge.merit == 0 and out.test.beats_both
    assert growth.draw(out).checks[0]["ok"] is True


def test_two_maps_zero_demand_decimal_boundaries_and_tiled_map():
    maps, d = city(127)
    out = solve([replace(m, cell_m=0.3) for m in maps], d,
                land_m2=[0, 0.01, 0.08, 0.09], settings=Settings(runs=2))
    assert out.annual_cells == (0, 1, 0, 1)
    assert out.test is None
    drawing = growth.draw(out)
    assert drawing.checks[0]["ok"] is None and "third map" in drawing.checks[0]["text"]
    assert any("tiles" in note for note in drawing.notes)
    for item in drawing.art:
        if item["kind"] == "area":
            for x, y in item["points"][0]:
                assert drawing.box[0] <= x <= drawing.box[2]
                assert drawing.box[1] <= y <= drawing.box[3]


def test_progress_and_stop():
    maps, d = city()
    done = []
    with pytest.raises(DrawingError, match="stopped"):
        solve(maps, d, land_m2=[400] * 3, settings=Settings(runs=4),
              progress=lambda i, n: done.append((i, n)), stop=lambda: len(done) > 8)
    assert done == [(i, 18) for i in range(9)]
    with pytest.raises(DrawingError, match="stopped"):
        fit(*maps, d, stop=lambda: True)


@pytest.mark.parametrize("args", [
    {}, {"land_m2": []}, {"land_m2": [[1], [2, 3]]}, {"land_m2": [True]},
    {"land_m2": [-1]}, {"land_m2": [np.nan]}, {"land_m2": np.array(1)},
    {"land_m2": [np.inf]}, {"land_m2": [10**500]}, {"population": [2, 1], "density_per_ha": 1},
    {"population": [10]}, {"population": [10, 11], "density_per_ha": 0},
    {"population": [10, 11], "density_per_ha": 10, "land_m2": [1]},
    {"land_m2": [1], "settings": Settings(runs=0)},
    {"land_m2": [1], "settings": Settings(seed=-1)},
    {"land_m2": [1], "settings": Settings(temperature=0)},
    {"land_m2": [1], "settings": Settings(l1_share=np.nan)},
    {"land_m2": [1], "settings": Settings(penalty=-1)},
    {"land_m2": [1], "settings": Settings(blocks=1)},
])
def test_bad_requests(args):
    maps, d = city()
    with pytest.raises(DrawingError):
        solve(maps, d, **args)


def test_invalid_grids_and_dates():
    (a, b), d = city()
    shape = a.built.shape
    for m in (replace(b, year=a.year), replace(b, cell_m=11), replace(b, cell_m=np.inf),
              replace(b, built=a.built), replace(b, built=np.zeros(shape)),
              replace(b, built=np.ones(shape)), replace(b, built=b.built[:-1]),
              replace(b, built=np.full(shape, 2)), replace(b, built=np.empty((0, 1)))):
        with pytest.raises(DrawingError):
            fit(a, m, d)
    for wrong in (replace(d, slope_deg=np.full(shape, 91)), replace(d, protected=b.built),
                  replace(d, road_m=np.full(shape, -1)), replace(d, road_m=np.full(shape, np.nan)),
                  replace(d, centre_m=np.full(shape, np.inf)), replace(d, protected=None)):
        with pytest.raises(DrawingError):
            fit(a, b, wrong)
    with pytest.raises(DrawingError):
        compare(a.built, b.built, ~a.built)
    with pytest.raises(DrawingError):
        compare(np.broadcast_to(0, (1001, 1000)), a.built, b.built)


@pytest.mark.skipif(not os.getenv("PLAN2CAD_GROWTH_BENCHMARK"), reason="opt-in timing run")
@pytest.mark.parametrize("history", [2, 3])
def test_million_cells(history):
    tracemalloc.start()
    maps, d = city(1000)
    if history == 3:
        # Ten independent test years in addition to the ten future years.
        added = (d.road_m < 120) & ~d.protected
        maps.append(Map(2015, 10, maps[-1].built | added))
    events = []
    start = time.perf_counter()
    out = solve(maps, d, land_m2=[500_000] * 10, settings=Settings(runs=30),
                progress=lambda i, n: events.append((i, n, time.perf_counter() - start)),
                stop=lambda: time.perf_counter() - start > 52)
    elapsed = time.perf_counter() - start
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"{history} maps, million cells in {elapsed:.2f} s, {events[6][2]:.2f} s fit and CV, "
          f"peak traced memory {peak/2**20:.1f} MiB")
    total = 306 if history == 2 else 906
    assert events[-1][:2] == (total, total)
    assert out.probability[~maps[-1].built].sum() == pytest.approx(50_000)
    assert elapsed < 60 and peak < 900 * 2**20
