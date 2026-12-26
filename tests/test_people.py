"""Independent hand examples, not attributed to an unverified manual or edition."""

import io
import json
import math
import random
import zipfile

import pytest
from openpyxl import Workbook, load_workbook

from plan2cad.model import DrawingError
from plan2cad.urban import people
from plan2cad.urban.people import Ages, Components, Scenario, Ward, advance, forecast

COUNTS = [(2000, 100), (2010, 120), (2020, 132)]
ZERO = Ages((0, 0, 0), (0, 0, 0))


def test_hand_increases():
    r = forecast(COUNTS, 10000, [2030, 2040])
    # Gains 20 and 12 average 16. Change in gain -8. Next gains 8 and 0.
    assert r.curves["arithmetic"].values == {2030: 148, 2040: 164}
    assert r.curves["incremental"].values == {2030: 140, 2040: 140}
    # 20%, 10%, then 0% and -10%.
    assert r.curves["decreasing"].values == pytest.approx({2030: 132, 2040: 118.8})
    # Over two more decades the same compounded factor 1.32 gives 174.24.
    assert r.curves["geometric"].values[2040] == pytest.approx(174.24)
    assert any("unreliable" in note for note in r.notes)


def test_hand_log_fit_and_ratio():
    # In units of 100, log base 2 observations are 0, 0, 3. The fitted line
    # through (1,1) has slope 1.5, reaching 4 at t=3. Last share 800/4000.
    r = forecast([(2000, 100), (2010, 100), (2020, 800)], 20000, [2030],
                 region={2010: 1000, 2020: 4000, 2030: 5000}, method="ratio")
    assert r.curves["graph"].values[2030] == pytest.approx(1600)
    assert r.curves["ratio"].values[2030] == 1000
    assert r.curves["ratio"].checks[0].predicted == 400
    assert r.method == "ratio" and "user" in r.why
    assert not r.curves["decreasing"].values


def test_exact_arithmetic_and_uneven_spacing():
    counts = [(1990, 50), (1995, 55), (2008, 68), (2020, 80)]
    r = forecast(counts, 20000, [2021, 2040])
    assert r.curves["arithmetic"].values == {2021: 81, 2040: 100}
    assert r.method == "arithmetic"
    assert not r.curves["incremental"].values
    assert not r.curves["decreasing"].values
    assert r.curves["arithmetic"].mape == 0


def test_exact_geometric_and_graph():
    # Doubling every five years, including a missing census.
    r = forecast([(1990, 10), (2000, 40), (2005, 80), (2010, 160)], 5000, [2015, 2025])
    for key in ("graph", "geometric"):
        assert r.curves[key].values == pytest.approx({2015: 320, 2025: 1280})
        assert r.curves[key].mape == pytest.approx(0, abs=1e-10)
    assert not r.curves["logistic"].values
    assert r.method == "geometric"


def test_logistic_exact_and_irregular():
    # With capacity 900 the odds are 1/8, 1/2, 2, 8. Multiplying by four
    # gives 32, i.e. 32 parts occupied out of 33. Half a step gives odds 16.
    counts = [(1990, 100), (2000, 300), (2010, 600), (2020, 800)]
    r = forecast(counts, 10000, [2025, 2030])
    for key in ("logistic3", "logistic"):
        assert r.curves[key].values == pytest.approx({2025: 14400 / 17, 2030: 28800 / 33})
        assert r.curves[key].checks[0].predicted == pytest.approx(800)
    # Drop 2010 to leave no equidistant triple.
    r = forecast([(1990, 100), (2000, 300), (2020, 800)], 10000, [2030])
    assert not r.curves["logistic3"].values
    assert r.curves["logistic"].values[2030] == pytest.approx(28800 / 33, abs=1e-5)


def test_logistic_least_squares_uses_early_counts():
    rows = [(1980, 10), (1990, 100), (2000, 300), (2010, 600), (2020, 800)]
    first = forecast(rows, 10000, [2030])
    second = forecast([(1980, 80), *rows[1:]], 10000, [2030])
    assert first.curves["logistic3"].values == second.curves["logistic3"].values
    assert first.curves["logistic"].values != second.curves["logistic"].values


def test_rolling_origin_no_future_counts_used():
    # The first forecast repeats +20 and misses 132 by +8. The next one
    # predicts 148, missing the deliberately unusual last count by -52.
    r = forecast([*COUNTS, (2030, 200)], 10000, [2040])
    a = r.curves["arithmetic"]
    assert [(h.origin, h.year, h.predicted) for h in a.checks] == [
        (2010, 2020, 140), (2020, 2030, 148)]
    assert a.checks[-1].error_pct == -26
    assert a.mape == pytest.approx((800 / 132 + 26) / 2)
    assert a.common_mape == 26
    assert len(r.curves["incremental"].checks) == 1
    assert "2030" in r.why


def test_short_series_fallback_and_limits():
    r = forecast([(2000, 90), (2010, 10)], 1000, [2015, 2020])
    assert r.method == "arithmetic" and "baseline" in r.why
    assert r.ranges[2020][0] == 0
    assert all(c.mape is None for c in r.curves.values())
    r = forecast(COUNTS, 10000, [2040], saturation=135)
    assert r.ranges[2040] == pytest.approx((118.8, 135))
    assert r.curves["arithmetic"].checks[0].predicted == 135
    assert r.curves["arithmetic"].limited == [2040]
    assert all(0 <= v <= 135 for c in r.curves.values() for v in c.points.values())


def test_wards_and_homes():
    wards = [Ward("West", 30, 5000, 2500), Ward("East", 90, 15000, 7500)]
    r = forecast(COUNTS[:2], 20000, [2030], today=2020, household_size=4,
                 wards=wards, replacing={2030: 3}, sharing={2030: 2})
    # 120 in 2010, then 140 today and 160 in 2030.
    assert [(d.year, d.people) for d in r.density if d.ward is None] == [
        (2010, 120), (2020, 140), (2030, 160)]
    total, west, east = r.density[-3:]
    assert total.people == west.people + east.people
    assert (west.people, west.gross_ha, west.net_ha, west.households) == (40, 80, 160, 10)
    assert (total.gross_ha, total.net_ha, total.households) == (80, 160, 40)
    assert r.homes[-1] == people.Homes(2030, 5, 3, 2)
    assert r.homes[-1].total == 10
    assert r.homes[0].total is None
    assert not forecast(COUNTS, 10000, [2030]).homes


def test_cohort_bookkeeping_and_historical_scenario():
    start = Ages((10, 20, 30), (15, 20, 25))
    step = Components(6, 8, Ages((1, 0, 2), (0, 1, 1)), Ages((2, -2, 0), (0, 3, -1)))
    later = advance(start, step)
    assert later == Ages((7, 8, 48), (8, 17, 43))
    assert later.total == 120 + 14 - 5 + 2
    old = Ages((0, 0, 50), (0, 0, 50))
    births = Components(9, 11, ZERO, ZERO)
    r = forecast([(2000, 80), (2005, 100), (2010, 120)], 1000, [2015, 2020],
                 cohorts={2005: Scenario(old, [births]), 2010: Scenario(start, [step, births])},
                 method="cohort")
    assert r.curves["cohort"].mape == 0
    assert r.ages[2015] == later
    assert r.ages[2020].total == 151
    assert r.curves["cohort"].values == {2015: 131, 2020: 151}


def test_first_origin_checks_and_housing_backlog():
    initial = Ages([20, 30, 10], [25, 10, 5])
    step = Components(8, 12, ZERO, ZERO)
    later = advance(initial, step)
    r = forecast([(2015, 100), (2020, 120)], 10000, [2025], method="cohort",
                 cohorts={2015: Scenario(initial, [step]), 2020: Scenario(later, [step])},
                 region={2015: 500, 2020: 600, 2025: 750}, household_size=4,
                 occupied_homes=27, replacing={2025: 2})
    assert r.curves["ratio"].checks == [people.Holdout(2015, 2020, 120, 120)]
    assert r.curves["cohort"].checks == r.curves["ratio"].checks
    assert r.homes == [people.Homes(2025, 5, 2, 3)]  # 30 households in 27 homes
    assert r.homes[0].total == 10
    assert r.ranges[2025] == (140, 150)
    assert any(t["title"] == "Cohorts before limits" for t in people.draw(r).tables)


def test_extreme_growth_stays_finite_and_decline_needs_no_growth_homes():
    r = forecast([(2000, 1), (2001, 10000)], 10000, [2201], saturation=50000)
    assert r.ranges[2201] == (50000, 50000)
    assert json.dumps(people.draw(r).outline(), allow_nan=False)
    r = forecast([(2000, 100), (2010, 20)], 10000, [2020], household_size=4)
    assert r.homes[0].growth == 0
    assert r.density[-1].households == 0


def test_random_ageing_against_individuals():
    rng = random.Random(4147)
    for _ in range(40):
        n = rng.randrange(2, 20)
        ages = [[rng.randrange(n * 5 + 20) for _ in range(150)] for _ in range(2)]

        def grouped(values, n=n):
            return tuple(sum(min(age // 5, n - 1) == i for age in values) for i in range(n))

        start = Ages(*(grouped(v) for v in ages))
        zero = Ages((0,) * n, (0,) * n)
        observed = advance(start, Components(3, 5, zero, zero))
        expected = Ages(*(grouped([a + 5 for a in v] + [0] * births)
                          for v, births in zip(ages, [3, 5])))
        assert observed == expected


def _book(rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_csv_excel_and_exports():
    assert people.read(b"\xef\xbb\xbfYear,People\n2000,100\n2010,120", "a.csv") == COUNTS[:2]
    assert people.read(_book([("year", "population"), *COUNTS]), "a.XLSX") == COUNTS
    d = people.draw(forecast(COUNTS, 10000, [2030, 2040], household_size=4))
    assert d.graph
    assert {"CENSUS", "RANGE", "ARITHMETIC", "GRAPH"} <= {a["layer"] for a in d.art}
    assert json.dumps(d.outline(), allow_nan=False)
    assert d.to_pdf().startswith(b"%PDF")
    assert b"ARITHMETIC" in d.to_dxf()
    book = load_workbook(io.BytesIO(d.to_xlsx()))
    assert book["Census"]["B4"].value == 100
    assert book["Census"]["A4"].value == "2000"
    assert "Homes needed" in book.sheetnames


@pytest.mark.parametrize("rows", [
    [], [(2000, 100)], [(y, 100) for y in range(1, 22)], [(2000, 2), (2000, 3)],
    COUNTS[::-1], [(2000, 1), (2001,)], [(2000, 0), (2001, 1)],
    *[[(2000, 100), (2010, v)] for v in (-1, 2.3, True, math.inf, math.nan, 10**1000, None)],
])
def test_bad_counts(rows):
    with pytest.raises(DrawingError):
        forecast(rows, 1000, [2030])


@pytest.mark.parametrize("inputs", [
    {"years": []}, {"years": [2020]}, {"years": [2030] * 2}, {"years": [9999]},
    {"years": [math.nan]}, {"area_m2": -1}, {"area_m2": 0}, {"area_m2": math.inf},
    {"net_m2": 12000}, {"household_size": 0}, {"household_size": math.nan},
    {"region": {2030: 143}}, {"region": {2020: 1, 2030: 200}}, {"method": "unknown"},
    {"method": "cohort"}, {"saturation": 100}, {"saturation": math.inf},
    {"wards": [Ward("A", 132, 9000, 8000)]}, {"wards": [Ward("A", 100, 10000, 9000)]},
    {"wards": [Ward("A", 66, 5000, 100), Ward("a", 66, 5000, 200)]},
    {"replacing": {2030: -2}, "household_size": 4}, {"sharing": {2030: 2}},
    {"occupied_homes": 999, "household_size": 4},
    {"occupied_homes": 20, "sharing": {2030: 1}, "household_size": 4},
    {"cohorts": {2020: Scenario(ZERO, [Components(1, 2, ZERO, ZERO)])}},
])
def test_invalid_options(inputs):
    with pytest.raises(DrawingError):
        forecast(COUNTS, **({"area_m2": 10000, "years": [2030]} | inputs))


@pytest.mark.parametrize("bad", [Ages([1], [1]), Ages([0, 0, 1], [0, 0, 0]),
                                 Ages([0, 0, -1], [0, 0, 0]), Ages([0, 0, 0], [0, 0])])
def test_invalid_cohort(bad):
    with pytest.raises(DrawingError):
        advance(ZERO, Components(0, 0, bad, ZERO))


@pytest.mark.parametrize(("data", "name"), [
    (b"", "a.csv"), (b"1,2\n3,nan", "a.csv"), (b"1,2\n3,4,5", "a.csv"),
    (b"1,2\n3,4", "a.xls"), (b"bad", "a.xlsx"), (b"x" * 1_000_001, "a.csv"),
    (b"\xff", "a.csv"), (_book([(1, 2), (3, "=1+2")]), "a.xlsx"),
    (_book([(1, 2), (3, 4, 5)]), "a.xlsx"),
    (_book([(1, 2), (3, 4, None, None, 5)]), "a.xlsx"),
])
def test_damaged_and_huge_files(data, name):
    with pytest.raises(DrawingError):
        people.read(data, name)


def test_unpacked_limit():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("sheet.xml", b" " * 4_000_001)
    with pytest.raises(DrawingError, match="smaller"):
        people.read(stream.getvalue(), "a.xlsx")
