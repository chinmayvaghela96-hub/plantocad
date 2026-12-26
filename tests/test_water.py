"""Water of a building, against the worked example of SP 35:1987 and figures worked out by hand."""

import io
import random
import re

import openpyxl
import pytest
from fastapi.testclient import TestClient

from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site import water
from plan2cad.site.water import Wish, solve

client = TestClient(app)


def test_the_example_of_the_handbook():
    """SP 35, D-6: 8 flats of 5 people at 135 litres, one toilet each, pumping 6-10 and 14-18."""
    f = solve(Wish(homes=8, people=5, town="ews", toilets=1))
    assert f.total == 5400
    assert f.pump == 675
    above, below = dict(f.why_above), dict(f.why_below)
    assert above["Balance of pumping and use, hour by hour"] == pytest.approx(1721.25)
    assert above["Storage by the number of people"] == 2800
    assert above["Half a day's water"] == 2700
    assert above["Storage for flushing the toilets of the homes"] == 2160
    assert below["Balance of town water and pumping, hour by hour"] == pytest.approx(2700)
    assert below["Half of the upper tank"] == 1400
    assert (f.above, f.below) == (2800, 5400)
    # Table 60: the lower tank is full when pumping starts and empty when it ends.
    f = solve(Wish(homes=8, people=5, town="ews", days=0))
    level = dict(f.level_below)
    assert level[6] == pytest.approx(2700) and level[18] == pytest.approx(0, abs=1e-6)
    assert level[10] == pytest.approx(4 * 225) and level[14] == pytest.approx(8 * 225)
    # D-6.3: 2800 litres, 0.85 m deep, need 3.2941 sq m.
    long, wide = water.size(2800, 0.85)
    assert 3.2941 <= long * wide < 3.2941 + 0.05 * (long + wide)


def test_the_day_of_the_handbook_adds_up():
    assert len(water.DAY) == 24 and sum(water.DAY) == pytest.approx(24)


def test_each_use_by_hand():
    f = solve(Wish(homes=20, people=4.5, others=[("office", 100), ("hospital", 100)]))
    assert f.total == 90 * 150 + 100 * 45 + 100 * 340
    assert f.range == (90 * 150 + 38500, 90 * 200 + 38500)
    assert f.flushing == 90 * 45
    assert solve(Wish(others=[("hospital", 101)])).total == 101 * 450
    assert solve(Wish(homes=1, town="small")).flushing == 0
    f = solve(Wish(homes=10, reuse=True))
    assert f.fresh == 50 * (150 - 45) and f.sewage == 50 * 150 * 0.8
    # Little sewage: no more can be used again than there is.
    f = solve(Wish(homes=10, reuse=True, sewage=10))
    assert f.reused == 750


def slow(come, go, total, step=1):
    """Fill a very large tank minute by minute and see how far the water moves."""
    level = low = high = 0.0
    per = {k: sum(b - a for a, b in v) * 60 for k, v in (("c", come), ("g", go or [])) if v}
    for m in range(0, 1440, step):
        t = (m + 0.5 * step) / 60
        level += total * step / per["c"] if any(a <= t < b for a, b in come) else 0
        if go:
            level -= total * step / per["g"] if any(a <= t < b for a, b in go) else 0
        else:
            level -= total * step / 60 * water.DAY[int(t)] / 24
        low, high = min(low, level), max(high, level)
    return high - low


def test_the_balance_against_a_tank_filled_minute_by_minute():
    rng = random.Random(5)
    for _ in range(40):
        def spans():
            cuts = sorted(rng.sample(range(0, 49), 2 * rng.randint(1, 3)))
            return [(a / 2, b / 2) for a, b in zip(cuts[::2], cuts[1::2])]

        def said(v):
            return ", ".join(f"{int(a)}:{int(a % 1 * 60):02d}-{int(b)}:{int(b % 1 * 60):02d}"
                             for a, b in v)

        town, pump = spans(), spans()
        f = solve(Wish(homes=rng.randint(1, 300), supply=said(town), pumping=said(pump)))
        assert f.why_above[0][1] == pytest.approx(slow(pump, None, f.total), rel=1e-6,
                                                     abs=1e-3)
        assert f.why_below[0][1] == pytest.approx(slow(town, pump, f.total), rel=1e-6, abs=1e-3)
        for line, full in ((f.level_above, f.above), (f.level_below, f.below)):
            assert all(-1e-6 <= v <= full + 1e-6 for _, v in line)
            assert line[0][1] == pytest.approx(line[-1][1], abs=1e-3)  # and again


def test_hours():
    assert water.hours("6-10, 14:30 to 18", "x") == [(6, 10), (14.5, 18)]
    assert water.hours("22-2", "x") == [(0, 2), (22, 24)]
    for bad in ("", "6", "6-6", "5-25", "6-10, 9-12", "a-b", "6:70-8", "22-2, 1-3"):
        with pytest.raises(DrawingError):
            water.hours(bad, "x")


@pytest.mark.parametrize("wish", [
    {}, {"homes": -1}, {"homes": float("nan")}, {"homes": 5, "people": 0},
    {"homes": 5, "town": "x"},
    {"others": [("moon", 5)]}, {"others": [("office", float("inf"))]}, {"homes": 5, "sewage": 0},
    {"homes": 5, "depth_above": 0}, {"homes": True}, {"homes": 5, "days": 99}])
def test_wrong_input_is_refused(wish):
    with pytest.raises(DrawingError):
        solve(Wish(**wish))


def test_the_tool_and_its_files():
    form = {"homes": 8, "town": "ews", "toilets": 1}
    page = client.post("/api/water", data=form).json()
    assert page["sheets"] == ["Water tanks", "Through the day"]
    assert all(c["ok"] is not False for c in page["checks"])
    rows = {r[0]: r for t in page["tables"] if t["title"] == "Tanks" for r in t["rows"]}
    assert rows["Upper tank"][1] == "2,800" and rows["Lower tank"][1] == "5,400"
    second = client.post("/api/water", data=form | {"sheet": 2}).json()
    assert second["art"] and second["tables"][0]["rows"][1][1] == "6-10, 14-18"
    for kind, start in (("pdf", b"%PDF"), ("dxf", b"  0"), ("xlsx", b"PK")):
        got = client.post("/api/water/export", data=form | {"kind": kind})
        assert got.status_code == 200 and got.content.startswith(start), kind
    book = openpyxl.load_workbook(io.BytesIO(got.content))
    assert any("5,400" in str(c.value) or c.value == 5400
               for s in book for r in s.iter_rows() for c in r)
    for bad in ({}, {"homes": 5, "supply": "noon"}, {"homes": 5, "other": "moon"},
                {"homes": 1_000_000, "people": 50}):
        got = client.post("/api/water", data=bad)
        assert got.status_code == 422 and isinstance(got.json()["detail"], str), bad


def test_the_page_offers_the_uses_that_the_method_knows():
    script = client.get("/static/tools.js").text
    line = next(x for x in script.splitlines() if x.startswith("const USES_OF_WATER"))
    shown = dict(re.findall(r'\["(\w+)", "([^"]+)"\]', line))
    assert shown == {k: u.name for k, u in water.USES.items()}
