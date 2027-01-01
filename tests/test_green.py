"""Parks within a walk and the best places for new ones."""

from itertools import combinations

import numpy as np
import pytest
from shapely.geometry import LineString, Point, box

from plan2cad.model import DrawingError
from plan2cad.site import around, green

from .test_server import client


def town(parks=(), vacant=()) -> around.Place:
    """One street of 1 km with a house of 100 sq m and 3 floors every 50 m beside it."""
    houses = [around.Building(box(x - 5, 10, x + 5, 20), 9.0, True, "", "residential")
              for x in range(-475, 500, 50)]
    return around.Place(23.0, 72.5, buildings=houses, spots=[("Park or garden", "", p)
                                                             for p in parks],
                        roads=[around.Way(LineString([(-500, 0), (500, 0)]), "residential",
                                          size=6)],
                        land=[("vacant", True, "", v) for v in vacant])


def test_by_hand():
    """20 houses of 300 sq m: 10 people each. A park at 0 to 50 m along the street and 5 m off it,
    the houses 10 m off it on the other side, their doors in the middle."""
    park = box(0, -40, 50, -5)
    got = green.solve(town([park]), green.Wish(new=0))
    assert got.people.tolist() == pytest.approx([10.0] * 20)
    xs = np.arange(-475, 500, 50)
    along = np.maximum(0, np.maximum(0 - xs, xs - 50))
    want = along + 5 + 10
    assert got.far == pytest.approx(want, abs=1.6)  # a gate every 3 m
    assert got.reached(300) == 10 * (want <= 300).sum()
    assert got.area == pytest.approx(50 * 35)


def test_the_new_park_goes_where_people_are():
    """The left end has a park. Two vacant plots: one beside it, one at the far end."""
    near, far = box(-430, -60, -400, -10), box(300, -60, 330, -10)
    got = green.solve(town([box(-490, -60, -450, -10)], [near, far]), green.Wish(new=1, within=300))
    assert len(got.chosen) == 1 and got.exact
    assert got.spots[got.chosen[0]].shape.distance(far) < 5
    assert got.reached(300, 1) > got.reached(300)
    assert all(a >= b for a, b in zip(
        [got.reached(t, 1) for t in (100, 300, 800)], [got.reached(t) for t in (100, 300, 800)]))


@pytest.mark.parametrize("seed", range(12))
def test_the_best_set_by_trying_all(seed):
    rng = np.random.default_rng(seed)
    gains = rng.random((11, 60)) < rng.uniform(0.05, 0.4)
    people = rng.integers(0, 50, 60).astype(float)
    for count in (1, 2, 3, 4):
        chosen, exact = green.cover(gains, people, count)
        best = max(people[gains[list(c)].any(axis=0)].sum() for c in combinations(range(11), count))
        assert exact and len(set(chosen)) == len(chosen) <= count
        assert people[gains[chosen].any(axis=0)].sum() == best


def test_the_best_set_beats_one_after_the_other():
    """Taking the largest first gives 4 + 1; the other two give 6."""
    gains = np.array([[1, 1, 1, 1, 0, 0], [1, 1, 0, 0, 1, 0], [0, 0, 1, 1, 0, 1]], bool)
    chosen, exact = green.cover(gains, np.ones(6), 2)
    assert exact and sorted(chosen) == [1, 2]
    assert green.cover(np.zeros((3, 6), bool), np.ones(6), 2) == ([], True)


def test_small_and_narrow_land_is_left_out():
    small, narrow = box(100, -30, 115, -10), box(200, -16, 300, -10)
    got = green.solve(town([], [small, narrow]), green.Wish(new=2))
    assert not any(s.shape.intersects(small) and s.why == "vacant on the map" for s in got.spots)
    assert all(s.shape.area >= green.LEAST for s in got.spots)


def test_places_of_the_user():
    plot = box(300, -60, 330, -10)
    got = green.solve(town([], [plot]), green.Wish(new=1, spots=((310.0, -30.0),)))
    assert [s.why for s in got.spots] == ["yours"] and got.chosen == [0]
    with pytest.raises(DrawingError, match="on a road"):
        green.solve(town(), green.Wish(new=1, spots=((0.0, 0.0),)))


def test_people_as_typed_and_no_houses():
    got = green.solve(town(), green.Wish(new=0, people=5000))
    assert got.people.sum() == pytest.approx(5000) and got.reached(800) == 0
    assert any("no park" in c["text"] for c in green.draw(got).checks)
    empty = town()
    empty.buildings.clear()
    with pytest.raises(DrawingError, match="no houses"):
        green.solve(empty, green.Wish())


def test_a_garden_in_a_park_counts_once():
    park = box(0, -60, 60, -10)
    got = green.solve(town([park, box(10, -50, 30, -20), Point(5, -12)]), green.Wish(new=0))
    assert len(got.parks) == 1 and got.area == pytest.approx(3000)


def test_the_page_and_its_files():
    form = {"lat": 23.0262, "lon": 72.5535, "new": 2}
    got = client.post("/api/green", data=form)
    assert got.status_code == 200, got.text
    made = got.json()
    table = next(t for t in made["tables"] if t["title"] == "People within a walk of a park")
    assert all(after >= today for _, today, after in table["rows"])
    assert len(made["new"]) == 4
    assert client.post("/api/green", data=form | {"new": 9}).status_code == 422
    for kind in ("pdf", "dxf", "xlsx"):
        assert client.post("/api/green/export", data=form | {"kind": kind}).is_success
    assert client.get("/green").status_code == 200
