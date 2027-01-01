"""The cost that follows every change: the same sum as the panel, and right before it is made."""

import json

import pytest

from plan2cad.cost import book, estimate
from plan2cad.edit import api, impact
from plan2cad.project.core import Project
from plan2cad.project.facts import BOOK
from tests.test_impact import effect, plan, the_wall  # noqa: F401  plan is a fixture
from tests.test_redraw import client

RATES = book.load()
OUTSIDE = {"height": 3, "plinth": 0.45}


def rate(codes):
    return sum(RATES.get(c).rate for c in codes)


def total(state, per, wish, **form):
    """What the bar shows for the plan as it is now."""
    now = api._get(state["token"])
    sent = {"drawing": ("d.json", json.dumps({
        "items": [i.to_dict() for i in now.items.values()], "mm_per_unit": per, "box": None,
        "model": now.model.to_dict()}))}
    r = client.post("/api/cost/floor", files=sent,
                    data={"kind": "sum", "wish": json.dumps(wish)} | form)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_thicker_wall_by_hand(plan):  # noqa: F811
    """A wall of 100 mm, 4.0 x 3 m less a door of 0.9 x 2.1, becomes 200 mm thick."""
    _, state = plan
    out = effect(state, [{"op": "thick", "id": the_wall(state)["id"], "thick": 0.2}],
                 cost={"gst": 0}, floors=3)["cost"]
    face = 4 * 3 - 0.9 * 2.1
    rows = {r["what"]: r["by"] for r in out["rows"]}
    assert rows["Walls"] == pytest.approx(
        face * 0.2 * rate(estimate.WALL["clay"]) - face * rate(estimate.THIN["clay"]), abs=1)
    # Two rooms lose 50 mm each: 0.4 sq m of ceiling, and 0.1 m of wall at the top and the bottom.
    assert rows["Plaster"] == pytest.approx(
        -0.4 * rate([estimate.PLASTER["site"][1], "17006"])
        - 4 * 0.05 * 3 * rate([estimate.PLASTER["site"][0]]), abs=1)
    assert out["by"] == pytest.approx(sum(rows.values()), abs=0.05)
    assert out["floors"] == 3 and out["all"] == pytest.approx(3 * out["by"], abs=0.02)
    assert out["book"] == RATES.name and out["gst"] == 0


@pytest.mark.parametrize("wish", [{}, {"brick": "flyash", "floor": "kota", "gst": 12},
                                  {"book": "mahesana-2024-25", "paint": "lime"}])
@pytest.mark.parametrize("heights", [OUTSIDE, {"height": 3.3, "plinth": 0.6}])
def test_before_and_after_are_the_sums_of_the_bar(plan, wish, heights):  # noqa: F811
    data, state = plan
    steps = [{"op": "thick", "id": the_wall(state)["id"], "thick": 0.2}]
    form = {"wall_height_m": heights["height"], "plinth_m": heights["plinth"]}
    per = data["mm_per_unit"]
    was = total(state, per, wish, **form)
    out = effect(state, steps, cost=wish | heights)["cost"]
    quick = client.post("/api/edit/price", data={
        "token": state["token"], "version": 0, "change": json.dumps(steps),
        "site": json.dumps({"cost": wish | heights})})
    assert quick.status_code == 200 and quick.json() == out
    assert out["total"] - out["by"] == pytest.approx(was["total"], abs=0.01)
    done = client.post("/api/edit/apply", data={"token": state["token"], "version": 0,
                                                "change": json.dumps(steps)})
    assert done.status_code == 200, done.text
    now = total(state, per, wish, **form)
    assert now["total"] == pytest.approx(out["total"], abs=0.01)
    assert now["book"] == out["book"] and now["gst"] == out["gst"]


def test_typed_rates_stand_in_place_of_the_book(plan):  # noqa: F811
    _, state = plan
    steps = [{"op": "thick", "id": the_wall(state)["id"], "thick": 0.2}]
    out = effect(state, steps, cost={}, rates={"walls": 5000})["cost"]
    assert "book" not in out and [r["what"] for r in out["rows"]] == ["Brick or block work"]


def test_a_cost_that_cannot_be_worked_out_says_why(plan):  # noqa: F811
    _, state = plan
    steps = [{"op": "thick", "id": the_wall(state)["id"], "thick": 0.2}]
    for wish, words in (({"book": "moon"}, "no such rate book"), ({"brick": "gold"}, "gold"),
                        ({"gst": "x"}, "tax"), ({"height": 40}, "height")):
        out = effect(state, steps, cost=wish)
        assert out["ok"] and out["cost"]["by"] is None
        assert any(m.startswith("Cost:") and words in m for m in out["missing"]), out["missing"]
    with pytest.raises(impact.DrawingError):
        impact.Site.read('{"cost": [1]}')


def test_the_whole_project():
    """One floor of ₹1,000,000 five times, streets of ₹2,000,000, and ₹300,000 more."""
    p = Project("a", "Test")
    p.change(BOOK, {"cost.floor": 1_000_000, "building.floors": 5, "cost.gst": 18})
    assert p.get("cost.project") == 5 * 1_000_000 * 1.18
    p.change(BOOK, {"streets.cost": 2_000_000, "cost.other": 300_000})
    assert p.get("cost.project") == (5_000_000 + 2_000_000) * 1.18 + 300_000
    assert "the streets" in p.values["cost.project"].note
