"""Shared parking. Expected figures by hand."""

import math

import pytest
from fastapi.testclient import TestClient

from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site import demand
from plan2cad.site.demand import Hours, Use

client = TestClient(app)
OFFICE, FILM = Use("Offices", 5000, 2.0), Use("Cinema", 2000, 3.0)  # 100 and 60 ECS


def test_two_uses_that_are_busy_at_different_times():
    r = demand.solve([OFFICE, FILM], [
        Hours("offices", 9, 18, 100), Hours("Offices", 18, 9, 5),
        Hours("Cinema", 12, 18, 40), Hours("Cinema", 18, 24, 100), Hours("Cinema", 0, 12, 0)],
        free=0)
    day = r.days[0]
    assert r.apart == pytest.approx(160)
    assert day.total[8] == pytest.approx(5) and day.total[9] == pytest.approx(100)
    assert day.total[12] == pytest.approx(124) and day.total[18] == pytest.approx(65)
    assert day.peak == (12, pytest.approx(124)) and r.needed == 124
    assert r.land == pytest.approx(124 * 23) and not any(day.guessed.values())


def test_hours_that_nobody_typed_count_as_full():
    r = demand.solve([OFFICE, FILM], [Hours("Cinema", 0, 12, 0)], free=0)
    assert r.shared == pytest.approx(160) and r.days[0].guessed == {"Offices": 24, "Cinema": 12}
    assert "count as full" in r.notes[0]


def test_sharing_is_never_more_than_apart_and_never_less_than_the_largest():
    import random
    chance = random.Random(4)
    for _ in range(200):
        uses = [Use(f"U{n}", chance.uniform(100, 9000), chance.uniform(0.5, 4)) for n in range(4)]
        hours = [Hours(u.name, a, a + 6, chance.choice((0, 20, 60, 100)))
                 for u in uses for a in (0, 6, 12, 18)]
        r = demand.solve(uses, hours, free=0)
        own = [max(h.part for h in hours if h.use == u.name) / 100 * u.spaces for u in uses]
        assert max(own) - 1e-9 <= r.shared <= sum(own) + 1e-9 <= r.apart + 2e-9


def test_free_spaces_two_wheelers_and_the_weekend():
    r = demand.solve([OFFICE], [Hours("Offices", 0, 24, 50)], [Hours("Offices", 0, 24, 90)],
                     free=10, bikes=40, where="basement", there=80)
    # weekend 90 ECS, 90 / 0.9 = 100: 60 cars, 40 ECS on two wheels = 160 of them
    assert (r.shared, r.needed, r.cars, r.bikes) == (pytest.approx(90), 100, 60, 160)
    assert r.land == pytest.approx(100 * 32)
    out = demand.draw(r)
    assert any(c["ok"] is False and "20 are missing" in c["text"] for c in out.checks)
    assert len(out.tables[-1]["rows"]) == 24


@pytest.mark.parametrize("hours, why", [
    ([Hours("Shop", 1, 2, 5)], "not among"), ([Hours("Offices", 1, 1, 5)], "different"),
    ([Hours("Offices", 1.5, 3, 5)], "whole hours"), ([Hours("Offices", 0, 25, 5)], "whole hours"),
    ([Hours("Offices", 1, 5, 5), Hours("Offices", 4, 6, 5)], "twice"),
    ([Hours("Offices", 1, 5, 101)], "0 to 100"), ([Hours("Offices", 1, 5, math.nan)], "0 to 100")])
def test_wrong_hours_are_told(hours, why):
    with pytest.raises(DrawingError, match=why):
        demand.solve([OFFICE], hours)


@pytest.mark.parametrize("uses, more", [
    ([], {}), ([OFFICE, Use("offices", 1, 1)], {}), ([Use("A", 0, 1)], {}),
    ([Use("A", 1, math.inf)], {}), ([OFFICE], {"free": 60}), ([OFFICE], {"where": "roof"})])
def test_wrong_uses_are_told(uses, more):
    with pytest.raises(DrawingError):
        demand.solve(uses, **more)


def test_the_rates_of_the_guideline():
    assert demand.rate(" Homes") == 2 and demand.rate("government") == 1.8
    with pytest.raises(DrawingError, match="third value"):
        demand.rate("Zoo")


def test_all_is_drawn_inside_the_sheet():
    uses = [Use(f"A use with quite a long name {n}", 1000 * (n + 1), 2) for n in range(8)]
    out = demand.draw(demand.solve(uses, weekend=[Hours(uses[0].name, 0, 24, 10)], there=5000))
    x0, y0, x1, y1 = out.box
    for a in out.art:
        for p in [a["at"]] if a["kind"] == "text" else (
                a["points"][0] if a["kind"] == "area" else a["points"]):
            assert x0 <= p[0] <= x1 and y0 <= p[1] <= y1, a


def test_the_page_and_its_files():
    ask = {"uses": "Offices, 5000, 2\nCinema, 2000, 3", "free": 0,
           "hours": "Offices, 9, 18, 100\nOffices, 18, 9, 5\nCinema, 0, 12, 0\n"
                    "Cinema, 12, 18, 40\nCinema, 18, 24, 100"}
    got = client.post("/api/spaces", data=ask)
    assert got.status_code == 200 and "124" in " ".join(c["text"] for c in got.json()["checks"])
    for kind, start in (("pdf", b"%PDF"), ("dxf", b"  0"), ("xlsx", b"PK")):
        assert client.post("/api/spaces/export", data=ask | {"kind": kind}).content[:4].startswith(
            start)
    for bad in ({"uses": ""}, {"uses": "Zoo, 100"}, {"uses": "Offices"}, {"where": "moon"},
                {"hours": "Offices, 9, 30, 100"}, {"hours": "Bank, 9, 18, 100"}):
        r = client.post("/api/spaces", data=ask | bad)
        assert r.status_code == 422 and r.json()["detail"], bad
    assert client.get("/api/spaces/choices").json()["where"]
