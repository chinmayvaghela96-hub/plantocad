"""The figures of a project: every change flows on, nothing typed is lost, every step goes back."""

import json
import random
import threading

import pytest

from plan2cad.model import DrawingError
from plan2cad.project.core import Book, Fact, Module, Project
from plan2cad.project.store import Moved, Store


def book(log=None):
    facts = [Fact("homes", "Homes", high=1e6),
             Fact("size", "People in a home", high=20, digits=1),
             Fact("people", "People"), Fact("each", "Water for one", "l"),
             Fact("water", "Water", "l"),
             Fact("tank", "Tank", "l"), Fact("rows", "Rows", kind="table"),
             Fact("place", "Place", kind="choice", choices=("auda", "suda"))]

    def seen(name, how):
        def run(v):
            if log is not None:
                log.append(name)
            return how(v)
        return run

    def tank(v):
        if v["water"] > 1e6:
            raise DrawingError("One tank cannot hold so much.")
        return {"tank": (v["water"] / 2, "half a day")}

    # Given in the wrong order on purpose: the book has to find the right one.
    return Book(facts, [
        Module("tank", "Tank", ("water",), ("tank",), seen("tank", tank)),
        Module("water", "Water", ("people",), ("water",),
               seen("water", lambda v: {"water": v["people"] * v.get("each", 135)}), ("each",)),
        Module("people", "People", ("homes", "size"), ("people",),
               seen("people", lambda v: {"people": v["homes"] * v["size"]}))])


def values(p):
    return {k: v.value for k, v in p.values.items()}


def test_a_change_reaches_everything_that_needs_it_once():
    log = []
    b, p = book(log), Project("0" * 12, "Test")
    out = p.change(b, {"homes": 10, "size": 4.5})
    assert values(p) == {"homes": 10, "size": 4.5, "people": 45, "water": 6075, "tank": 3037.5}
    assert log == ["people", "water", "tank"]
    assert {c["key"] for c in out["changed"]} == set(values(p))
    log.clear()
    out = p.change(b, {"each": 100})
    assert log == ["water", "tank"] and values(p)["tank"] == 2250
    assert [(c["key"], c["before"], c["after"]) for c in out["changed"]] == [
        ("water", 6075, 4500), ("tank", 3037.5, 2250), ("each", None, 100)]
    log.clear()
    assert p.change(b, {"each": 100}, now=p.values["each"].when)["changed"] == []
    assert p.values["tank"].note == "half a day" and p.values["tank"].source == "tank"


def test_what_a_person_typed_stands_and_the_difference_is_kept():
    b, p = book(), Project("0" * 12, "Test")
    p.change(b, {"homes": 10, "size": 4})
    p.change(b, {"people": 50}, who="A")
    v = p.values["people"]
    assert (v.value, v.how, v.other, v.other_source) == (50, "typed", 40, "people")
    assert p.get("water") == 50 * 135
    p.change(b, {"homes": 12})
    assert p.get("people") == 50 and p.values["people"].other == 48
    p.change(b, {"size": 50 / 12})
    assert p.values["people"].other is None  # both say the same now
    p.change(b, {"people": None})
    assert p.get("people") == pytest.approx(50) and p.values["people"].how == "worked out"
    # A drawing does not write over a typed figure either.
    p.change(b, {"homes": 9}, how="measured", source="plan.dxf")
    assert p.get("homes") == 12 and p.values["homes"].other == 9


def test_what_cannot_be_worked_out_is_gone_and_says_why():
    b, p = book(), Project("0" * 12, "Test")
    p.change(b, {"homes": 10, "size": 4})
    p.change(b, {"homes": 10000})
    assert "tank" not in p.values and p.stopped == {"tank": "One tank cannot hold so much."}
    p.back()
    assert p.get("tank") == 2700 and p.stopped == {}
    p.again()
    assert "tank" not in p.values and p.stopped["tank"]
    p.change(b, {"homes": None})
    assert set(p.values) == {"size"} and not p.stopped


@pytest.mark.parametrize("bad", (
    {"homes": "ten"}, {"homes": -1}, {"homes": float("nan")}, {"homes": float("inf")},
    {"homes": True},
    {"homes": 1e9}, {"place": "paris"}, {"what": 1}, {"rows": "x"}, {"rows": [1]}))
def test_wrong_figures_are_refused_and_change_nothing(bad):
    b, p = book(), Project("0" * 12, "Test")
    p.change(b, {"homes": 10, "size": 4})
    before = json.dumps(p.to_dict())
    with pytest.raises(DrawingError):
        p.change(b, {"size": 5} | bad)
    assert json.dumps(p.to_dict()) == before


@pytest.mark.parametrize("seed", range(8))
def test_every_step_goes_back_and_forward_exactly(seed):
    r, b, p = random.Random(seed), book(), Project("0" * 12, "Test")

    def now():
        return json.dumps([{k: vars(v) for k, v in sorted(p.values.items())}, p.stopped])
    states = [now()]
    for _ in range(40):
        key = r.choice(("homes", "size", "people", "each", "water"))
        revision = p.revision
        p.change(b, {key: r.choice((None, r.randint(1, 20)))}, how=r.choice(("typed", "measured")))
        if p.revision != revision:
            states.append(now())
    for state in reversed(states[:-1]):
        assert p.back() and now() == state
    assert not p.back()
    for state in states[1:]:
        assert p.again() and now() == state
    # Worked out from nothing, the same figures come out: no order of changes leaves old ones.
    fresh = Project("1" * 12, "Fresh")
    fresh.change(b, {k: v.value for k, v in p.values.items() if v.how == "typed"})
    fresh.change(b, {k: v.value for k, v in p.values.items() if v.how == "measured"},
                 how="measured")
    assert values(fresh) == pytest.approx(values(p)) and fresh.stopped == p.stopped


def test_a_book_with_a_mistake_is_not_taken():
    a, c = Fact("a", "A"), Fact("c", "C")
    one = Module("one", "One", ("a",), ("c",), lambda v: {})
    with pytest.raises(ValueError, match="wait for each other"):
        Book([a, c], [one, Module("two", "Two", ("c",), ("a",), lambda v: {})])
    with pytest.raises(ValueError, match="both work out"):
        Book([a, c], [one, Module("two", "Two", ("a",), ("c",), lambda v: {})])
    with pytest.raises(ValueError, match="no fact"):
        Book([a], [one])
    with pytest.raises(ValueError, match="twice"):
        Book([a, a], [])


def test_projects_are_kept_as_files(tmp_path):
    b, s = book(), Store(tmp_path)
    p = s.new("  Bungalow   at Bopal ")
    assert p.name == "Bungalow at Bopal"
    s.work(p.id, 0, lambda q: q.change(b, {"homes": 10, "size": 4}, who="ખુશી"))
    again = s.read(p.id)
    assert again.get("tank") == 2700 and again.steps[0].who == "ખુશી" and again.revision == 1
    with pytest.raises(Moved) as moved:
        s.work(p.id, 0, lambda q: q.change(b, {"homes": 1}))
    assert moved.value.revision == 1 and s.read(p.id).get("homes") == 10
    assert [r["name"] for r in s.all()] == ["Bungalow at Bopal"]
    for wrong in ("../x", "", "0" * 12, "C:\\a"):
        with pytest.raises(DrawingError):
            s.read(wrong)
    file = next(tmp_path.glob("*.json"))
    file.write_text(file.read_text(encoding="utf-8")[:90], encoding="utf-8")
    with pytest.raises(DrawingError, match="damaged"):
        s.read(p.id)
    assert s.all() == [] and file.exists()


def test_many_hands_lose_nothing(tmp_path):
    b, s = book(), Store(tmp_path)
    p = s.new("Test")

    def add():
        for _ in range(8):
            s.work(p.id, None, lambda q: q.change(b, {"homes": q.get("homes", 0) + 1}))
    hands = [threading.Thread(target=add) for _ in range(5)]
    [h.start() for h in hands]
    [h.join() for h in hands]
    assert s.read(p.id).get("homes") == 40 and s.read(p.id).revision == 40
    assert not list(tmp_path.glob("*.part"))
