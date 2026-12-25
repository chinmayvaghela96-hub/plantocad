"""Typed sentences on a plan, measured against sizes that are known.

The flat of tests/plans.py: kitchen 2600 x 3600 between the living room and the stair, passage of
1000 above it, bed room 2 of 4500 x 4000 in the top right corner.
"""

import json
import random

import pytest
from shapely.geometry import Point

from plan2cad import convert
from plan2cad.edit import change, elements, mean
from plan2cad.model import item_from_dict
from tests.plans import flat, to_pdf
from tests.test_redraw import client, payload, send


@pytest.fixture(scope="module")
def plan():
    found = convert.read(to_pdf(flat())[0], "p.pdf")
    items = [item_from_dict(i) for i in found["items"]]
    mm, box = found["scale"]["mm_per_unit"], found["areas"][0]["box"]
    lines, origin, _ = convert.layout(items, mm, box)
    m = elements.take_apart(lines, origin, 1000 / mm, box)
    return m, change.rooms_of(m), {i.id: i for i in items}, (items, mm, box)


def say(plan, text, answers=(), chosen=()):
    return mean.understand(text, *plan[:3], answers, chosen)


def after(plan, got):
    """The plan with the changes, as the button would make them."""
    m, rooms, _, _ = plan
    assert not got.ask and not got.refused, (got.ask, got.refused)
    return change.apply(m, [s for s in got.steps if s["op"] in change.KINDS], rooms)


def size(plan, model, name):
    """Clear width and depth in mm of the room with this name."""
    m, _, items, _ = plan
    at = next(Point(m.to_plan(i.text_center())) for i in items.values()
              if i.kind == "text" and i.text.startswith(name))
    room = next(r for r in change.rooms_of(model) if r.contains(at))
    x0, y0, x1, y1 = room.bounds
    return round((x1 - x0) * 1000), round((y1 - y0) * 1000)


def near(got, want, off=1):
    return all(abs(a - b) <= off for a, b in zip(got, want, strict=True))


def test_a_room_gets_its_size_and_the_next_one_gives_it(plan):
    done = after(plan, say(plan, "make the kitchen 300 wider on the right"))
    assert done.ok
    assert near(size(plan, done.model, "KITCHEN"), (2900, 3600))
    assert near(size(plan, done.model, "STAIR"), (2100, 4715))
    assert near(size(plan, done.model, "LIVING"), (4800, 3600))


def test_several_changes_in_one_sentence(plan):
    done = after(plan, say(plan, "make the kitchen 3 m wide on the right and 4 m deep, "
                                 "widen its door to 1 m"))
    assert near(size(plan, done.model, "KITCHEN"), (3000, 4000))
    before = {e.id: e.long for e in plan[0].of("door")}
    grown = [e for e in done.model.of("door") if abs(e.long - before[e.id]) > 0.01]
    assert len(grown) == 1 and abs(grown[0].long - 1.0) < 0.001


def test_a_wall_moves_towards_the_room_that_is_named(plan):
    done = after(plan, say(plan, "move the wall between toilet 1 and toilet 2 200 into toilet 2"))
    assert near(size(plan, done.model, "TOILET 2"), (1500, 1685))
    assert near(size(plan, done.model, "TOILET 1"), (1500, 2200))


def test_only_the_wall_between_two_rooms_goes(plan):
    done = after(plan, say(plan, "remove the wall between the kitchen and the living room"))
    assert len(done.rooms) == len(plan[1]) - 1
    assert near(size(plan, done.model, "KITCHEN"), (7515, 3600))
    assert [p.text for p in done.problems] == ["2 rooms become one."]


def test_a_window_where_it_was_said(plan):
    done = after(plan, say(plan, "add a 700 window in the right wall of bed room 2, "
                                 "300 from the bottom"))
    new = next(e for e in done.model.of("window") if e.id not in plan[0].elements)
    low = min(new.a[1], new.b[1]) * 1000
    assert abs(new.long - 0.7) < 0.001
    x0, y0, x1, _ = next(r for r in plan[1] if r.distance(Point(*new.a)) < 0.3).bounds
    assert abs(low - y0 * 1000 - 300) <= 1 and new.a[0] > x1


def test_the_second_change_builds_on_the_first(plan):
    got = say(plan, "split bed room 2 with a horizontal wall 1.5 m from the top, "
                    "and put a door 800 in it")
    done = after(plan, got)
    wall = next(e for e in done.model.of("wall") if e.id not in plan[0].elements)
    door = next(e for e in done.model.of("door") if e.id not in plan[0].elements)
    assert door.host == wall.id and abs(door.long - 0.8) < 0.001
    assert len(done.rooms) == len(plan[1]) + 1


def test_two_walls_that_fit_are_asked_and_the_answer_counts(plan):
    got = say(plan, "add a window 900 wide in bed room 2")
    assert len(got.ask["choices"]) == 2 and not got.steps
    texts = [c["text"] for c in got.ask["choices"]]
    assert len(set(texts)) == 2
    for n, c in enumerate(got.ask["choices"]):
        done = after(plan, say(plan, "add a window 900 wide in bed room 2", [n]))
        new = next(e for e in done.model.of("window") if e.id not in plan[0].elements)
        assert done.model.elements[new.host].shape.distance(Point(*c["at"])) < 0.01


def test_what_cannot_be_is_said_and_nothing_is_changed(plan):
    got = say(plan, "add a door 9 m wide between kitchen and passage")
    assert got.refused and not got.steps
    got = say(plan, "delete the window between kitchen and passage")
    assert got.refused and not got.steps
    assert say(plan, "tell me a joke").refused


def test_names(plan):
    got = say(plan, "rename kitchen to Pantry & Store and make it 100 deeper at the bottom")
    assert got.steps[0]["op"] == "write" and got.steps[0]["text"].startswith("PANTRY & STORE")
    assert near(size(plan, after(plan, got).model, "KITCHEN"), (2600, 3700))


def test_undo_counts(plan):
    got = say(plan, "undo the last two changes")
    assert (got.call, got.times) == ("undo", 2)


SENTENCES = [
    "make the kitchen {n} wider on the right", "make the living room {n} deeper at the bottom",
    "move the wall between toilet 1 and toilet 2 up by {n}", "move the kitchen door {n} right",
    "make the wall between kitchen and stair 200 thick", "widen the passage door of toilet 1 by 50",
    "delete the window of toilet 2", "add a window 600 wide in the left wall of bed room 1",
    "swap the hinge of the bed room 1 door", "make the bed room 2 door 1 m wide",
]


@pytest.mark.parametrize("seed", range(6))
def test_one_sentence_of_many_is_the_same_as_many_sentences(plan, seed):
    """Said together or one by one, the plan ends the same."""
    m, rooms, items, _ = plan
    rng = random.Random(seed)
    parts = [t.format(n=rng.randrange(50, 300, 25)) for t in rng.sample(SENTENCES, 3)]
    whole = say(plan, ", then ".join(parts))
    here, shapes, alone = m, rooms, []
    for part in parts:
        got = mean.understand(part, here, shapes, items)
        if got.ask or got.refused:
            assert whole.ask or whole.refused, (parts, got)
            return
        done = change.apply(here, got.steps, shapes)
        here, shapes = done.model, done.rooms
        alone += got.steps
    assert not whole.ask and not whole.refused, (parts, whole)
    both = after(plan, whole)
    areas = [sorted(round(r.area, 4) for r in rs) for rs in (shapes, both.rooms)]
    assert areas[0] == areas[1], parts


def test_over_the_page(plan):
    items, mm, box = plan[3]
    state = send("/api/edit/start", payload(items, mm_per_unit=mm, box=box)).json()
    ask = {"token": state["token"], "version": 0}
    got = client.post("/api/edit/say", data=ask | {
        "text": "move the wall between toilet 1 and toilet 2 up by 200"}).json()
    assert got["ok"] and got["said"] and got["step"]["set"]
    made = client.post("/api/edit/apply", data=ask | {"change": json.dumps(got["steps"])}).json()
    assert made["ok"] and made["step"] == got["step"] | {"count": made["step"]["count"]}
    assert client.post("/api/edit/say", data=ask | {"text": "undo"}).status_code == 409
    ask["version"] = made["version"]
    assert client.post("/api/edit/say", data=ask | {"text": "undo"}).json()["call"] == "undo"
    for bad in ({"answers": "{}"}, {"answers": "[true]"}, {"chosen": "[1]"}, {"answers": "x"}):
        assert client.post("/api/edit/say", data=ask | {"text": "undo"} | bad).status_code == 422
    assert client.post("/api/edit/say", data=ask | {"text": "x" * 2000}).status_code == 422
