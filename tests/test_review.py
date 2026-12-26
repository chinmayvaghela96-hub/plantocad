"""Faults that an independent review found, each with the case that shows it."""

import base64
import json
import math
from dataclasses import replace

import cv2
import numpy as np
import pytest
from shapely.geometry import box

from plan2cad.edit import change, elements
from plan2cad.marks import mean, place, report
from plan2cad.model import WALL, DrawingError
from plan2cad.options import measure
from plan2cad.options.search import Shell
from plan2cad.roads import fit, say, traffic
from plan2cad.site import comply, letter, rooms
from tests.test_edit import make, two_rooms
from tests.test_options import simple
from tests.test_redraw import client, drawing, payload, send, the_wall
from tests.test_watch import COUNTS, PLACE, SIGNAL, invented, told


def looked(m):
    return mean._Look(m, change.rooms_of(m), {}, False, 0.3)


def arrow(at, text):
    return {"parts": [{"kind": "arrow", "sure": 1.0, "box": [[0, 0], [1, 0], [1, 1]],
                       "ends": [[at[0] + 0.1, at[1] - 1], list(at)]}], "text": text, "read": 1.0,
            "box": []}


@pytest.mark.parametrize("words", [
    "Do not delete the door", "don't remove", "door not to be removed", "Retain door",
    "never shift this door 200 left", "door to remain"])
def test_what_shall_stay_is_never_taken_out(words):
    m = two_rooms()
    door = next(e for e in m.of("door"))
    at = [(door.a[0] + door.b[0]) / 2, (door.a[1] + door.b[1]) / 2]
    got = mean.mean_of(arrow(at, words), looked(m))
    assert got.state == "note" and not got.ops and "nothing is changed" in got.why


@pytest.mark.parametrize("words", ["remove door", "door not required", "door to be removed"])
def test_what_shall_go_still_goes(words):
    m = two_rooms()
    door = next(e for e in m.of("door"))
    at = [(door.a[0] + door.b[0]) / 2, (door.a[1] + door.b[1]) / 2]
    assert mean.mean_of(arrow(at, words), looked(m)).ops == [{"op": "delete", "id": door.id}]


def test_a_part_that_cannot_go_never_takes_the_whole_wall(monkeypatch):
    m = make([((0, 0.1), (12, 0.1), 0.2), ((0, 4.3), (12, 4.3), 0.2), ((0.1, 0), (0.1, 4.4), 0.2),
              ((11.9, 0), (11.9, 4.4), 0.2), ((0, 2.2), (12, 2.2), 0.1), ((6, 0), (6, 2.2), 0.1)])
    wall = m.elements["W5"]
    look, real = looked(m), change.apply
    whole = look.delete(wall, [3, 2.2])
    assert whole.state == "ready" and whole.ops[0]["op"] == "cut"

    def refuse(model, steps, *rest):
        if steps[0]["op"] == "cut":
            raise change.Refused("A door stands in the way.")
        return real(model, steps, *rest)
    monkeypatch.setattr(mean.changes, "apply", refuse)
    got = look.delete(wall, [3, 2.2])
    assert got.state == "stuck" and not got.ops and "stands in the way" in got.why


@pytest.mark.parametrize("words, size", [
    ("3 ft 6 in wide", "3'6\""), ("3'-6\"", "3'6\""), ("3 feet 6 1/2 inches", "3'6 1/2\""),
    ("3 ft", "3 ft"), ("900", "900"), ("2.5 m", "2.5 m")])
def test_feet_keep_their_inches(words, size):
    assert mean._size_words(words) == size


@pytest.mark.parametrize("text, need, most", [
    ("1. The main door width shall be more than 900 mm.", 0.9, False),
    ("1. The width of the passage should exceed 1.2 m.", 1.2, False),
    ("1. The height of the building shall not be more than 15 m.", 15, True),
    ("1. The building height shall not exceed 15 m.", 15, True),
    ("1. Maximum permissible height is 15 m.", 15, True)])
def test_more_than_is_a_least_and_not_more_than_a_most(text, need, most):
    ask = letter.of_text(text).objections[0].asks[0]
    assert ask.need == pytest.approx(need) and ask.most is most


def test_two_sides_are_two_demands():
    got = letter.of_text("1. Provide 4.5 m front setback and 3 m rear setback.").objections[0].asks
    assert sorted((a.side, a.need, a.have) for a in got) == [("front", 4.5, None),
                                                              ("rear", 3.0, None)]


def test_a_locked_wall_also_keeps_its_lines():
    state = send("/api/edit/start", payload(drawing())).json()
    wall = the_wall(state)

    def run(steps, version):
        return client.post("/api/edit/apply", data={
            "token": state["token"], "version": version, "change": json.dumps(steps),
            "force": True}).json()
    assert run([{"op": "lock", "id": wall["id"], "on": True}], 0)["ok"]
    lines = [i.id for i in drawing() if i.layer == WALL and all(4100 < x < 4300 for x, _ in i.pts)]
    lines += [i.id for i in drawing() if i.layer == WALL and i.id not in lines and any(
        4100 < x < 4300 for x, _ in i.pts)]
    got = run([{"op": "erase", "items": lines}], 1)
    assert not got["ok"] and "locked" in got["refused"]


def test_making_a_thick_wall_thin_asks_the_structural_engineer():
    state = send("/api/edit/start", payload(drawing())).json()
    about = json.dumps({"units": "mm", "type": "dxf", "proven": True})
    outer = max((e for e in state["model"]["elements"] if e["kind"] == "wall"),
                key=lambda e: e["thick"])
    got = client.post("/api/edit/impact", data={
        "token": state["token"], "version": 0, "about": about, "site": "{}",
        "change": json.dumps([{"op": "thick", "id": outer["id"], "thick": 0.115}])}).json()
    assert outer["thick"] >= 0.2
    assert "Structure" in [d["name"] for d in got["drawings"]]


@pytest.mark.parametrize("per", [1000.0, 1.0, 28.35])
def test_the_height_of_the_hand_is_in_metres(per):
    """20 pixels of writing, one pixel being 10 mm: 0.2 m, whatever the unit of the drawing."""
    m = elements.Model({}, (0.0, 0.0), per)
    placed = place.Placed(np.array([[0.01 * per, 0, 0], [0, -0.01 * per, 0], [0, 0, 1.0]]), 1.0,
                          True, 0.01 * per)
    a, b = (m.to_plan(tuple(place.to_drawing((0, y), placed)[0])) for y in (0, 20))
    assert math.dist(a, b) == pytest.approx(0.2)


def test_an_old_overlap_may_not_grow():
    m = two_rooms()
    wall = next(e for e in m.elements.values() if e.kind == "wall" and e.id == "W1")
    for name, t in (("D8", 4.0), ("D9", 4.995)):
        m.elements[name] = elements.Element(name, "door", elements.bar(
            (t, 0.1), (t + 1, 0.1), 0.2), (t, 0.1), (t + 1, 0.1), 0.2, wall.id)
    small = change.apply(m, [{"op": "slide", "id": "D9", "by": 0.001}])
    assert not [p for p in small.problems if "overlap" in p.text]
    worse = change.apply(m, [{"op": "slide", "id": "D9", "to": [4.6, 0.1]}])
    assert [p for p in worse.problems if "overlap" in p.text and p.level == "stop"]


def test_a_flat_of_a_kilometre_is_refused_before_it_takes_the_memory():
    with pytest.raises(DrawingError, match="size of the plan right"):
        Shell(replace(simple(), outline=box(0, 0, 1000, 10)))


def test_a_small_file_with_a_huge_picture_is_not_opened(monkeypatch):
    def data(n):
        raw = cv2.imencode(".jpg", np.zeros((n, n, 3), np.uint8))[1].tobytes()
        return "data:image/jpeg;base64," + base64.b64encode(raw).decode()
    assert report.picture(data(60))
    big = data(2400)
    monkeypatch.setattr(report.cv2, "imdecode", lambda *a: pytest.fail("the picture was opened"))
    assert report.picture(big) == b""


def test_a_room_is_judged_by_its_use_today():
    store = rooms.Room("STORE", "store", box(0, 0, 3, 3))
    plan = rooms.Plan([store], box(0, 0, 0, 0), box(0, 0, 3, 3), [], [])
    wish = comply.Wish()
    kept = measure.figures(plan, [measure.Place("STORE", "store", store)], None, wish)
    slept = measure.figures(plan, [measure.Place("STORE", "bed", store)], None, wish)
    assert len(slept.breaks) > len(kept.breaks) and store.kind == "store"


def test_both_ways_repeats_only_the_lanes():
    option = {**SIGNAL, "arms": [{**a} for a in SIGNAL["arms"]]}
    text = "increase the median by 0.5 m on road A and set 3 lanes on road B"
    first = say.understand(text, PLACE, option, today=True)
    assert first["ask"] and "Both ways" in first["ask"]["choices"]
    got = say.understand(text, PLACE, option, [first["ask"]["choices"].index("Both ways")],
                         today=True)
    assert got["place"], got
    was, now = PLACE["arms"], got["place"]["arms"]
    assert now[0]["median"] == pytest.approx(was[0]["median"] + 0.5)
    assert (now[1]["lanes_in"], now[1]["lanes_out"]) == (3, 3)


def test_time_for_people_is_not_counted_twice():
    seen = {"cycle": 120.0, "roads": [{"start": s, "green": g} for s, g in (
        (0, 24), (30, 24), (60, 24), (90, 1))]}
    seen["roads"] = [{"start": 0, "green": 20}, {"start": 25, "green": 20},
                     {"start": 50, "green": 20}, {"start": 75, "green": 18}]
    own = fit.signal_today({**SIGNAL, "walk": 20}, seen, [0, 1, 2, 3], 4)
    assert own["walk"] == 20
    full = sum(own["greens"]) + 4 * (traffic.YELLOW + traffic.ALL_RED) + 20 + traffic.ALL_RED
    assert full == pytest.approx(120, abs=0.5)
    even = {"cycle": 120.0, "roads": [{"start": s, "green": 24} for s in (0, 30, 60, 90)]}
    own = fit.signal_today({**SIGNAL, "walk": 20}, even, [0, 1, 2, 3], 4)
    assert own["walk"] == 0
    assert sum(own["greens"]) + 4 * (traffic.YELLOW + traffic.ALL_RED) == pytest.approx(120, abs=1)


def test_the_second_half_of_a_film_sets_nothing(monkeypatch):
    monkeypatch.setattr(fit.traffic, "simulate", invented(1.0))
    film = told(1.0)
    slow = {**film["roads"][0], "speed": 36.0}
    fast = {**film["roads"][0], "speed": 90.0}
    film |= {"halves": [[slow] * 4, [fast] * 4], "roads": [{**slow, "speed": 72.0}] * 4}
    assert fit.fit(PLACE, SIGNAL, COUNTS, film, [0, 1, 2, 3])["speed"] == 10.0


