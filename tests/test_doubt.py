"""Where the editor says that a person should look, and the size of a room as one change."""

import pytest

from plan2cad.edit import change
from plan2cad.edit.doubt import doubts, weigh
from plan2cad.model import DOOR, WALL
from tests.test_redraw import drawing, middle, opened


def said(items):
    items, m = opened(items)
    weigh(m, items)
    return [p.text for p in doubts(m, change.rooms_of(m), items)]


def test_a_right_plan_has_no_doubts():
    """Every wall, door and window of this plan is drawn, and each room has a door."""
    assert said(drawing()) == []


def test_a_door_without_a_symbol_is_doubted():
    items = [i for i in drawing() if i.layer != DOOR]
    _, m = opened(items)
    found = said(items)
    assert not m.of("door") or found


def test_a_wall_that_stops_short_is_named_with_its_gap():
    """The middle wall ends 30 mm below the outer one: its two faces and its end are drawn so."""
    items = []
    for i in drawing():
        if i.layer == WALL and any(p[1] == 4200 and p[0] in (4150, 4250) for p in i.pts):
            continue
        items.append(i)
    n = max(i.id for i in items) + 1
    copy = type(items[0])
    for k, pts in enumerate([
            [(1000, 0), (1000, 200), (200, 200), (200, 4200), (8200, 4200), (8200, 2500),
             (8400, 2500)],
            [(4150, 1900), (4150, 4170), (4250, 4170), (4250, 1900)]]):
        items.append(copy(n + k, "poly", pts=[(float(x), float(y)) for x, y in pts], layer=WALL,
                          src=WALL))
    found = said(items)
    assert any("30 mm short" in t for t in found), found


@pytest.mark.parametrize("size, side", [(4.2, "ahead"), (3.7, "ahead"), (4.2, "back")])
def test_a_room_gets_exactly_the_size_that_was_asked(size, side):
    _, m = opened()
    done = change.apply(m, [{"op": "room", "at": [2.0, 1.0], "way": [1, 0], "size": size,
                             "side": side}])
    assert done.ok, done.problems
    left = min(done.rooms, key=lambda r: r.centroid.x)
    x0, y0, x1, y1 = left.bounds
    assert x1 - x0 == pytest.approx(size, abs=1e-3)
    assert y1 - y0 == pytest.approx(4.0, abs=1e-3)
    right = max(done.rooms, key=lambda r: r.centroid.x)
    wide = right.bounds[2] - right.bounds[0]
    assert wide == pytest.approx(3.95 if side == "back" else 7.9 - size, abs=1e-3)
    assert middle(done.model).thick == pytest.approx(0.1, abs=1e-3)


@pytest.mark.parametrize("size", [0, -1, float("nan"), 1e9, 8.0])
def test_a_room_of_an_impossible_size_is_refused(size):
    _, m = opened()
    try:
        done = change.apply(m, [{"op": "room", "at": [2.0, 1.0], "way": [1, 0], "size": size,
                                 "side": "ahead"}])
    except (ValueError, change.DrawingError):
        return
    assert not done.ok
