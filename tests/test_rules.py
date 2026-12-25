"""Building rules against the printed tables of the states."""

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import Polygon

from plan2cad.server import app
from plan2cad.site import plot, rules
from plan2cad.site.rules import (
    FACTORY,
    FLATS,
    FREE,
    HOTEL,
    HOUSE,
    OFFICE,
    PARK,
    PLACES,
    SHOPS,
)

client = TestClient(app)
AUDA, RUDA = PLACES["auda"], PLACES["ruda"]
CITY, TOWN = PLACES["maharashtra"], PLACES["maharashtra-town"]


def gaps(m):
    return m.front, m.rear, m.side, m.sides


@pytest.mark.parametrize("road, city, town", [
    (8.9, 1.1, 1.1), (9, 2.0, 1.7), (12, 2.25, 2.0), (15, 2.5, 2.1), (23.9, 2.5, 2.1),
    (24, 2.75, 2.3), (30, 3.0, 2.5), (60, 3.0, 2.5)])
def test_maharashtra_fsi_is_table_6g(road, city, town):
    assert rules.fsi(CITY, "", road, 1000)[:2] == (1.1, city)
    assert rules.fsi(TOWN, "", road, 1000)[:2] == (1.1, town)


def test_maharashtra_margins_are_table_6d_and_a_fifth_of_the_height():
    def m(road, height, use=FLATS, place=CITY, area=1000.0, floor=0.0):
        return gaps(rules.margins(place, use, road, area, height, floor))

    assert m(9, 10) == (3.0, 1.5, 1.5, 2) == m(15, 10)
    assert m(18, 10) == (4.5, 2.0, 2.0, 2) == m(29.9, 10)
    assert m(30, 15) == (6.0, 3.0, 3.0, 2) and m(30, 15, place=TOWN) == (4.5, 3.0, 3.0, 2)
    # Above 10 m, on wide roads above 15 m, the sides follow the height. The front does not.
    assert m(12, 15) == (3.0, 3.0, 3.0, 2) and m(18, 21) == (4.5, 4.2, 4.2, 2)
    # Over 24 m from the ground with 3 m of parking: a special building, 6 m on every side.
    assert m(12, 24) == (6.0, 6.0, 6.0, 2) and m(18, 45) == (6.0, 9.0, 9.0, 2)
    assert m(30, 70) == (6.0, 12.0, 12.0, 2)  # never more than 12 m
    assert m(12, 10, SHOPS, floor=500) == (6.0, 6.0, 6.0, 2)
    assert m(12, 10, SHOPS, floor=499) == (3.0, 1.5, 1.5, 2)
    assert m(9, 9, HOUSE, area=60) == (2.25, 1.5, 0, 0)  # row house


def test_maharashtra_height_parking_open_space_and_stairs():
    limit = [rules.most_height(*a)[0] for a in ((CITY, HOUSE, 9), (CITY, FLATS, 9),
                                                (CITY, FLATS, 12), (TOWN, FLATS, 12))]
    assert limit == [24, 21, 70, 50]
    # Table 8-B: 100 flats, 5% for visitors.
    for flat, cars, scooters in ((150, 210, 105), (80, 105, 105), (60, 53, 105), (35, 53, 105),
                                 (28, 0, 105)):
        got = rules.parking(CITY, FLATS, 5000, 100 * flat / 0.75, 0, flat)
        assert (got["cars"], got["scooters"]) == (cars, scooters), flat
    got = rules.parking(CITY, SHOPS, 1000, 1000, 0)
    assert (got["cars"], got["scooters"]) == (16, 48)  # 750 sq m of carpet
    assert rules.parking(CITY, HOUSE, 300, 400, 100)["cars"] == 0
    assert rules.common_plot(CITY, 3999, 10)[0] == 0
    assert rules.common_plot(CITY, 4000, 10)[0] == 400
    assert [rules.stairs(CITY, FLATS, h)[:3] for h in (15, 21, 24)] == ["1 m", "1.2", "1.5"]
    assert rules.use_check(CITY, SHOPS, 11, "")[0] is False
    assert rules.use_check(TOWN, SHOPS, 9, "")[0] is True


def test_gujarat_factories():
    assert rules.fsi(AUDA, "R1", 18, 2000, FACTORY)[:2] == (1.0, 1.0)
    assert rules.fsi(RUDA, "R1", 18, 2000, FACTORY)[:2] == (1.2, 1.5)  # table 6.10
    assert rules.fsi(AUDA, "R1", 18, 2000, PARK)[:2] == (1.0, 1.6)  # order of 20 Sep 2025
    small, middle, large = (rules.margins(AUDA, FACTORY, 9, a, 10) for a in (500, 1000, 1001))
    assert small.any_side and gaps(small)[1:] == (3, 3, 1)
    assert not middle.any_side and gaps(middle)[1:] == (3, 3, 1)  # two sides, one is the rear
    assert gaps(large) == (6, 6, 6, 2)
    assert [rules.common_plot(AUDA, a, 10, FACTORY)[0] for a in (5000, 10000, 30000)] == \
        [0, 800, 2100]
    assert rules.parking(AUDA, FACTORY, 2000, 1000, 500)["area"] == 100


def test_gujarat_hotels_and_head_offices():
    assert rules.fsi(AUDA, "R1", 30, 4000, HOTEL)[:2] == (0.6, FREE)
    assert rules.fsi(AUDA, "R3", 30, 4000, OFFICE)[:2] == (0.3, 1.0)
    assert rules.fsi(AUDA, "R1", 30, 4000, OFFICE)[1] == pytest.approx(1.3)
    assert gaps(rules.margins(AUDA, HOTEL, 30, 4000, 10)) == (9, 9, 9, 2)
    assert gaps(rules.margins(AUDA, OFFICE, 30, 4000, 16.5)) == \
        gaps(rules.margins(AUDA, SHOPS, 30, 4000, 16.5))
    assert rules.price_share(AUDA, HOTEL) == 0.4 and rules.price_share(AUDA, FLATS) == 0.3
    assert rules.parking(AUDA, HOTEL, 4000, 1000, 500)["area"] == 500
    text = [c for c in rules.conditions(AUDA, HOTEL, 30, 3000) if c[0] is False]
    assert len(text) == 1 and "3,500" in text[0][1]


@pytest.mark.parametrize("place", ["maharashtra", "maharashtra-town", "auda", "ruda"])
@pytest.mark.parametrize("road", [9, 12, 18, 30, 45])
def test_the_shape_keeps_every_rule(place, road):
    """Whatever is drawn is measured again: distance to each side, area, height."""
    for use in PLACES[place].uses:
        for wide, deep in ((12, 18), (24, 40), (70, 80)):
            wish = plot.Wish(place, "R1", use, road)
            r = plot.solve(Polygon([(0, 0), (wide, 0), (wide, deep), (0, deep)]), wish)
            c = r["pick"]
            if c.plate <= 1:
                continue
            m, high = c.margin, plot._height(c, wish)
            assert high <= r["limit"] + 1e-6 and c.built <= r["allowed"] * wide * deep + 1e-6
            assert c.ground.bounds[1] >= m.front - 1e-6
            if m.sides == 2:
                x0, _, x1, y1 = c.ground.bounds
                assert min(x0, wide - x1) >= m.side - 1e-6 and deep - y1 >= m.rear - 1e-6
            if PLACES[place].kind == "maharashtra":
                if rules.special(PLACES[place], use, high, c.plate):
                    assert road >= 12 and min(m.front, m.side, m.rear) >= 6
                if high > 15:
                    assert min(m.side, m.rear) >= min(high / 5, 12) - 1e-6


def test_page_offers_only_the_uses_of_the_place():
    lists = client.get("/api/plot/choices").json()
    assert set(lists["use"]) == set(PLACES)
    assert [u for u, _ in lists["use"]["delhi"]] == [HOUSE, FLATS, SHOPS]
    assert len(lists["use"]["auda"]) == 7
    ask = {"width": 70, "depth": 80, "road": 30, "price": 10000}
    for place, use, code in (("auda", "hotel", 200), ("auda", "park", 200), ("delhi", "hotel", 422),
                             ("maharashtra", "flats", 200), ("maharashtra", "factory", 422)):
        got = client.post("/api/plot", data=ask | {"place": place, "use": use})
        assert got.status_code == code, (place, use, got.text[:200])
    text = str(client.post("/api/plot", data=ask | {"place": "auda", "use": "hotel"}).json())
    assert "no upper limit" in text and "40%" in text and "99" not in text.split("FSI")[1][:40]


def test_every_place_offered_for_a_rule_check_is_accepted():
    from fastapi.testclient import TestClient

    from plan2cad.server import STATIC, app

    client = TestClient(app)
    plan = (STATIC / "examples" / "flat-wrong.pdf").read_bytes()
    offered = client.get("/api/rules/choices").json()
    assert "use" not in offered  # the page has its own short list
    places = dict(offered["place"])
    assert "own" not in places and "delhi" in places
    for place in ("delhi", "maharashtra", "auda"):
        reply = client.post("/api/rules", files={"file": ("a.pdf", plan)}, data={
            "place": place, "use": "flats", "zone": offered["zone"][place][0][0], "road": 12})
        assert reply.status_code == 200, reply.text
