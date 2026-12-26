"""What a typed sentence says besides its instructions: nothing that turns it is passed over."""

import json

import pytest

from plan2cad.edit.say import read
from tests.test_redraw import client, drawing, payload, send

ROOMS = ["Living room", "Kitchen", "Passage", "Bed room 1", "Bed room 2", "Toilet 1", "Toilet 2",
         "Stair", "Balcony"]


@pytest.mark.parametrize("text", [
    "delete all doors except the kitchen door", "lock all walls but not the kitchen ones",
    "make all windows 1200 except in the toilets", "dont delete the kitchen door",
    "never remove the kitchen window", "kitchen door should not be 750",
    "widen the kitchen by 10%",
    "make the kitchen door 900 unless it hits the counter", "rotate the kitchen door by 90 degrees",
    "make the kitchen 3 or 3.2 m wide", "kitchen door 9 mm", "make the kitchen 80 m wide",
    "move the left wall of the kitchen up by 200", "swap kitchen and toilet 1",
    "raise the sill of the kitchen window by 300", "make the kitchen window 1500 high",
    "make the kitchen at least 3 m wide", "make the kitchen 12 sqm by moving the top wall 300",
    "make the wall between kitchen and passage 2 mm thick",
    "delete the kitchen door to the passage and make the passage door to the kitchen 1050",
    "kitchen door to passage 900, passage door into kitchen 825",
    "move the wall between kitchen and passage 100 into the kitchen, "
    "passage kitchen wall to move 100 into the passage",
    "undo that one change, not the last edit", "not sure whether to undo or redo",
    "kitchen bottom window over by 300"])
def test_nothing_is_built_from_these(text):
    orders, _ = read(text, ROOMS)
    assert [o["do"] for o in orders] in (["ask"], ["unknown"])


@pytest.mark.parametrize("text", [
    "maybe make the kitchen 300 wider", "make the kitchen 300 wider if possible",
    "should we make the kitchen 300 wider?", "kitchen door is 750 now",
    "the kitchen door is locked",
    "the client wants the kitchen 300 wider but i am not sure", "make the kitchen about 3 m wide",
    "make the kitchen door 900 like in the blorp",
    "unlock the doors of bed room 1 and bed room 2, then widen it by 75",
    "remove the wall between kitchen and passage. same wall to stay as is",
    "add a door between kitchen and passage, no openings allowed in that wall",
    "make the kitchen 3.2 x 36 m", "remove the wall between the foyer and the living room",
    "that 900 door into the kitchen looks a bit mean",
    "make the living room 600 deeper, extend down by moving the top wall",
    "lock the left wall of the kitchen and leave that same wall unlocked"])
def test_these_have_to_be_confirmed(text):
    orders, doubts = read(text, ROOMS)
    assert orders[0]["do"] in ("ask", "unknown") or doubts


@pytest.mark.parametrize("text", [
    "make the kitchen 300 wider", "please lock all outer walls", "kitchen door 900",
    "delete the wall between kitchen and passage", "add a second window in the kitchen",
    "could you widen bed room 1 by 200 on the left", "rename kitchen to Pantry",
    "run a wall across the living room, 2.4 m up from the bottom", "undo",
    "unlock the kitchen door and make it 900, then lock it",
    "make the kitchen left window a door, widen it by 100 and lock it",
    "move the kitchen left wall 200 left and then another 100 left",
    "bring the kitchen window down to 900 wide", "dont let anyone move the kitchen door"])
def test_plain_orders_are_not_questioned(text):
    orders, doubts = read(text, ROOMS)
    assert orders[0]["do"] not in ("ask", "unknown") and not doubts


def test_a_remark_before_the_order_is_no_order():
    got, _ = read("The kitchen door is locked. Unlock it and make it 900", ROOMS)
    assert [o["do"] for o in got] == ["unlock", "width"]


def test_a_side_said_late_holds_for_the_whole():
    got, _ = read("unlock the kitchen door then move it up 300 on the right wall", ROOMS)
    assert [o["where"].get("side") for o in got] == ["right", "right"]


def test_long_is_the_longer_way():
    got, _ = read("make the passage 1.2 m wide by 5 m long", ROOMS)
    assert got == [{"do": "size", "room": "Passage", "wide": 1200, "long": 5000}]


def test_the_page_gets_the_doubts():
    state = send("/api/edit/start", payload(drawing())).json()

    def ask(text):
        return client.post("/api/edit/say", data={
            "token": state["token"], "version": 0, "text": text}).json()
    plain = ask("move the wall between bedroom 1 and bedroom 2 left by 200")
    assert plain["steps"] and not plain["doubts"]
    unsure = ask("maybe move the wall between bedroom 1 and bedroom 2 left by 200")
    assert unsure["steps"] == plain["steps"] and "decided" in unsure["doubts"][0]
    far = ask("move the wall between bedroom 1 and bedroom 2 left by 2.6 m")
    assert any("Is that meant?" in d for d in far["doubts"]), far
    assert json.dumps(far)


@pytest.mark.parametrize("text", [
    "don't undo the last step yet, my partner wants to see it",
    "no change to the kitchen, increase its depth by 200",
    "make the kitchen a bit wider and lock its door",
    "reduce the length of bed room 1 slightly",
    "remove that door near the bed rooms",
    "put a window in the kitchen on the left wall 600 from the end",
    "increase the kitchen depth by 300, move the bottom wall 300 up",
    "narrow the kitchen by 250 by pushing the left wall left 250",
    "shrink the kitchen depth by 100, take the bottom wall down 100",
])
def test_parts_that_do_not_go_together_are_asked(text):
    got, _ = read(text, ROOMS)
    assert any(o["do"] in ("ask", "unknown") for o in got), got


@pytest.mark.parametrize("text", [
    "keep the window in the kitchen but change it to a door",
    "swap the hinge end on the kitchen door, leave the swing side alone",
    "lock all inner walls, i dont want to nudge anything",
    "make it 1 metre wide, the opening in the kitchen",
])
def test_what_was_not_understood_is_never_built_silently(text):
    got, doubts = read(text, ROOMS)
    assert doubts or any(o["do"] in ("ask", "unknown") for o in got), got


@pytest.mark.parametrize("text, want", [
    ("the wall between the kitchen and the passage is showing 150. need 100 mm there.",
     [{"do": "thick", "thick": 100, "where": {"rooms": ["Kitchen", "Passage"]}}]),
    ("kitchen door opening is marked 900. knock 75mm off its width",
     [{"do": "width", "what": "door", "by": -75, "where": {"rooms": ["Kitchen"]}}]),
    ("kitchen window on the left wall, make that one a door",
     [{"do": "kind", "what": "window", "into": "door",
       "where": {"rooms": ["Kitchen"], "side": "left"}}]),
    ("split the kitchen vertically. 125 thick wall, 1.2 m in from the right",
     [{"do": "split", "room": "Kitchen", "wall": "upright", "thick": 125,
       "from": {"side": "right", "mm": 1200}}]),
    ("extend the kitchen by 0.6 m to the right, sofa finally picked",
     [{"do": "grow", "axis": "wide", "by": 600, "side": "right", "room": "Kitchen"}]),
    ("kitchen wall left side, shift 0.5m right",
     [{"do": "move", "by": 500, "to": "right", "where": {"rooms": ["Kitchen"], "side": "left"}}]),
])
def test_what_is_there_now_is_not_what_is_wanted(text, want):
    assert read(text, ROOMS)[0] == want


@pytest.mark.parametrize("text, want", [
    ("kitchen clear width 3,20 m, as per the furniture layout",
     [{"do": "size", "wide": 3200, "room": "Kitchen"}]),
    ("free up all the doors. i seem to have locked the lot",
     [{"do": "unlock", "what": "door", "where": {"all": True}}]),
    ("it was better before i hit undo. redo please", [{"do": "redo"}]),
    ("repeat the change just undone", [{"do": "redo"}]),
    ("make the kitchen door 900 not 800",
     [{"do": "width", "what": "door", "width": 900, "where": {"rooms": ["Kitchen"]}}]),
    ("remove the door between kitchen and passage and add a 1 m window between them",
     [{"do": "delete", "what": "door", "where": {"rooms": ["Kitchen", "Passage"]}},
      {"do": "add", "what": "window", "width": 1000, "where": {"rooms": ["Kitchen", "Passage"]}}]),
    ("new window for the kitchen please, in the north wall 0.4 m from its west end",
     [{"do": "add", "what": "window", "from": {"side": "left", "mm": 400},
       "where": {"rooms": ["Kitchen"], "side": "top"}}]),
    ("lock the wall between kitchen and passage, the beam bears on that one",
     [{"do": "lock", "what": "wall", "where": {"rooms": ["Kitchen", "Passage"]}}]),
])
def test_talk_around_an_instruction_changes_nothing(text, want):
    assert read(text, ROOMS) == (want, [])


@pytest.mark.parametrize("text", [
    "add a window in the kitchen, aligned with the beam",
    "move the right wall of the kitchen 200 left, but only if the beam allows",
    "make the kitchen door 900, everything else is staying",
])
def test_a_reason_that_may_be_a_condition_is_told(text):
    got, doubts = read(text, ROOMS)
    assert doubts or got[0]["do"] in ("ask", "unknown"), got


def test_ordinary_words_are_no_slips_of_commands():
    from plan2cad.edit.say import _REAL, _Parser

    parser = _Parser(ROOMS, False, False)
    assert {"small", "main", "walk", "clean", "line"} <= _REAL
    assert all(parser.tidy(w) == w for w in _REAL)
    assert parser.tidy("kitchn dor widht").split()[0] == "kitchen"
