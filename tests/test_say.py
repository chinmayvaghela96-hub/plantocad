"""Typed sentences as exact instructions, without a plan.

The sentences here were written for these tests. How often fresh sentences by somebody else are
understood is measured apart from them, see README.
"""

import pytest

from plan2cad.edit.say import parse

ROOMS = ["Living room", "Kitchen", "Bed room 1", "Bed room 2", "Toilet 1", "Toilet 2", "Passage"]


def one(text, **more):
    got = parse(text, ROOMS, **more)
    assert len(got) == 1, got
    return got[0]


def wall(*rooms):
    return {"rooms": list(rooms)}


@pytest.mark.parametrize("text, want", [
    ("make the kitchen 500 wider", {"do": "grow", "room": "Kitchen", "axis": "wide", "by": 500}),
    ("make the kitchen 3.2 m wide", {"do": "size", "room": "Kitchen", "wide": 3200}),
    ("Kitchen 10' x 12'6\"", {"do": "size", "room": "Kitchen", "wide": 3048, "deep": 3810}),
    ("reduce the depth of bedroom 2 by 1 ft",
     {"do": "grow", "room": "Bed room 2", "axis": "deep", "by": -305}),
    ("delete the wall between the kitchen and the living room",
     {"do": "delete", "what": "wall", "where": wall("Kitchen", "Living room")}),
    ("move the wall between kitchen and passage 15 cm into the passage",
     {"do": "move", "where": wall("Kitchen", "Passage"), "by": 150, "to": "Passage"}),
    ("make the right wall of toilet 1 200 thick",
     {"do": "thick", "where": wall("Toilet 1") | {"side": "right"}, "thick": 200}),
    ("widen the kitchen door to 1 m",
     {"do": "width", "what": "door", "where": wall("Kitchen"), "width": 1000}),
    ("add a 1200 window in the top wall of the kitchen, 600 from the left",
     {"do": "add", "what": "window", "where": wall("Kitchen") | {"side": "top"}, "width": 1200,
      "from": {"side": "left", "mm": 600}}),
    ("turn the toilet 2 window into a door",
     {"do": "kind", "what": "window", "where": wall("Toilet 2"), "into": "door"}),
    ("rename Kitchen to Pantry & Store", {"do": "rename", "room": "Kitchen",
                                          "name": "Pantry & Store"}),
    ("split the living room with a vertical wall 2 m from the left",
     {"do": "split", "room": "Living room", "wall": "upright",
      "from": {"side": "left", "mm": 2000}}),
    ("undo", {"do": "undo"}),
    ("redo that", {"do": "redo"}),
])
def test_one_instruction(text, want):
    assert one(text) == want


def test_a_new_room_in_a_corner():
    got = one("put a Store of 1.2 x 1.5 m in the top left corner of the kitchen")
    assert got["do"] == "room" and got["in"] == "Kitchen" and got["name"].lower() == "store"
    assert (got["wide"], got["deep"], got["corner"]) == (1200, 1500, "top left")


def test_instructions_follow_each_other():
    text = "make the kitchen 300 wider, then delete its door and lock the toilet 1 door"
    got = parse(text, ROOMS)
    assert [g["do"] for g in got] == ["grow", "delete", "lock"]
    assert got[1]["where"] == wall("Kitchen")
    got = parse("move the top wall of the kitchen up by 200 and make it 150 thick", ROOMS)
    assert [g["do"] for g in got] == ["move", "thick"]
    assert got[0]["where"] == got[1]["where"] == wall("Kitchen") | {"side": "top"}


def test_a_later_word_corrects_an_earlier_one():
    got = one("make the kitchen door 900 wide, sorry, 950")
    assert got["width"] == 950


@pytest.mark.parametrize("text", [
    "make the bedroom 300 wider",  # which one
    "make the kitchen bigger",  # how much
    "make the kitchen 300 bigger",  # which way
    "move the kitchen wall by 200",  # which wall
    "widen the door by 100",  # which door
])
def test_unclear_is_asked(text):
    got = parse(text, ROOMS)
    assert got[-1]["do"] == "ask" and got[-1]["why"]


@pytest.mark.parametrize("text", ["what is the weather today", "print two copies", "thanks a lot",
                                  "", "???", "é" * 300])
def test_what_is_no_instruction_changes_nothing(text):
    assert {g["do"] for g in parse(text, ROOMS)} <= {"unknown", "ask"}


def test_no_length_and_no_room_is_dropped_silently():
    """A number that no instruction holds must end in a question."""
    for text in ("make the kitchen 300 wider 777", "delete the kitchen door 450 toilet 1"):
        got = parse(text, ROOMS)
        told = repr(got)
        assert "'ask'" in told or all(n in told for n in text.split() if n.isdigit()), got


def test_bare_small_numbers_follow_the_units_of_the_page():
    assert one("make the kitchen 3 wide")["wide"] == 3000
    assert one("make the kitchen 10 wide", feet=True)["wide"] == 3048


def test_misspelt_words():
    assert one("delte the kichen windwo") == {"do": "delete", "what": "window",
                                              "where": wall("Kitchen")}


def test_strange_text_never_breaks_the_reader():
    import random

    rng = random.Random(4)
    words = ("make kitchen wall door 300 <l0> <r9> <q1> . , \" ' ( and then between the wide it "
             "3' 0 -5 1e9 by to from left split add undo 2 x bed room \\ [ * + ? toilet").split()
    for _ in range(400):
        assert parse(" ".join(rng.choices(words, k=rng.randint(1, 14))), ROOMS)


def test_no_part_of_a_sentence_disappears():
    """What is not clear in one part is asked, also when the other parts are clear."""
    got = parse("Kitchen, reduce the window on the top wall and lock the passage door", ROOMS)
    assert [g["do"] for g in got] == ["ask", "lock"]
    got = parse("Kitchen, shrink the window. Rename Passage to Lobby.", ROOMS)
    assert [g["do"] for g in got] == ["ask", "rename"]
    got = parse("Kitchen, lose the window on the top wall and put a 900 door in the right wall",
                ROOMS)
    assert [(g["do"], g["what"], g["where"]["side"]) for g in got] == [
        ("delete", "window", "top"), ("add", "door", "right")]


def test_the_other_kind_of_wall_is_not_the_one_before():
    got = parse("make all external walls 230 and set all the internal ones to 115", ROOMS)
    assert [(g["thick"], g["where"]) for g in got] == [
        (230, {"outer": True}), (115, {"inner": True})]


def test_the_new_name_is_only_the_name():
    got = parse("increase the depth of the kitchen by 450 mm and change its name to Pantry", ROOMS)
    assert got[0]["by"] == 450 and got[1] == {"do": "rename", "room": "Kitchen", "name": "Pantry"}
    assert one("change the Passage label to Foyer too")["name"] == "Foyer"


def test_a_door_moves_along_the_wall_and_the_wall_stays():
    got = parse("widen the kitchen door by 100 and move it 200 down the left wall", ROOMS)
    assert [got[1][k] for k in ("do", "what", "by", "to")] == ["shift", "door", 200, "down"]


def test_a_window_becomes_a_door():
    got = one("kitchen window on the bottom wall becomes a door")
    assert (got["do"], got["into"], got["where"]["side"]) == ("kind", "door", "bottom")


def test_rm_in_a_name_is_part_of_the_name():
    """With a room that is only called ROOM on the same plan, "Room to gym" became the name."""
    for rooms in (["DRESSING RM", "ROOM"], ["ROOM", "STORE RM.", "DRESSING RM"]):
        assert parse("rename DRESSING RM to Gym", rooms, False) == [
            {"do": "rename", "room": "DRESSING RM", "name": "Gym"}]
