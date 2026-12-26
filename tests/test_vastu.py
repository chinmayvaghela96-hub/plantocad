"""Vastu: directions by geometry, rules by their source, and exchanges that really fit."""

import itertools
import math
from pathlib import Path

import numpy as np
import pytest
import shapely
from fastapi.testclient import TestClient
from shapely.geometry import Point, box

from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site import rooms, vastu
from plan2cad.site.rooms import Opening, Plan, Room

EXAMPLES = Path(__file__).parents[1] / "plan2cad" / "static" / "examples"
client = TestClient(app)


def door(x, y, wide=0.9, level=True):
    s = box(x, y - 0.06, x + wide, y + 0.06) if level else box(x - 0.06, y, x + 0.06, y + wide)
    return Opening("door", s, wide)


def window(x, y, level=True):
    s = box(x, y - 0.1, x + 1.2, y + 0.1) if level else box(x - 0.1, y, x + 0.1, y + 1.2)
    return Opening("window", s, 1.2)


def grid(names, w=3.6, h=3.6, windows=True):
    """Nine rooms, three by three, the first row at the top; all open to the middle column."""
    made, shared = [], {}
    for n, name in enumerate(names):
        i, j = n % 3, 2 - n // 3
        made.append(Room(name, rooms.kind_of(name), box(i * w, j * h, (i + 1) * w, (j + 1) * h)))
        for side, (x, y, level) in enumerate(((i * w + 1, j * h, True), (i * w + 1, (j + 1) * h,
                                              True), (i * w, j * h + 1, False),
                                              ((i + 1) * w, j * h + 1, False))):
            outer = (j == 0, j == 2, i == 0, i == 2)[side]
            if outer:
                if windows:
                    made[-1].openings.append(window(x, y, level))
            elif not level or i == 1:
                key = round(x, 3), round(y, 3), level
                made[-1].openings.append(shared.setdefault(key, door(x, y, level=level)))
    whole = box(0, 0, 3 * w, 3 * h)
    walls = whole.boundary.buffer(0.1)
    return Plan(made, walls, walls, [o for r in made for o in r.openings], [])


NAMES = ["Toilet", "Dining", "Pooja", "Store", "Passage", "Living", "Bed Room 1", "Study",
         "Kitchen"]


def test_nine_fields_by_hand():
    up = np.array([0.0, 1.0])
    at = {(-1, 1): "NW", (0, 1): "N", (1, 1): "NE", (-1, 0): "W", (0, 0): "C", (1, 0): "E",
          (-1, -1): "SW", (0, -1): "S", (1, -1): "SE"}
    for spot, zone in at.items():
        assert vastu.zone_at(*spot, up) == zone
    right = np.array([1.0, 0.0])  # north to the right: what was east is north
    assert vastu.zone_at(1, 0, right) == "N" and vastu.zone_at(0, 1, right) == "W"
    for turn in range(0, 360, 7):  # the nine names are always nine
        a = math.radians(turn)
        cells = vastu.fields((0, 0, 9, 6), np.array([math.sin(a), math.cos(a)]))
        assert len(cells) == 9
        assert sum(c.area for c in cells.values()) == pytest.approx(54)


def test_a_home_laid_out_by_the_text():
    home, = vastu.study(grid(NAMES), vastu.Wish())
    zone = {p.room.name: (p.zone, p.verdict) for p in home.placed}
    assert zone["Pooja"] == ("NE", True) and zone["Kitchen"] == ("SE", True)
    assert zone["Bed Room 1"] == ("SW", True) and zone["Toilet"] == ("NW", True)
    assert zone["Dining"] == ("N", None)
    assert all(p.share == pytest.approx(1) for p in home.placed)
    south = {p.room.name: p.zone for p in vastu.study(grid(NAMES), vastu.Wish(180))[0].placed}
    assert south["Pooja"] == "SW" and south["Kitchen"] == "NW"


def test_the_turned_sheet_is_seen_from_its_own_north():
    """A plan that was straightened keeps the north of its drawing."""
    plan = grid(NAMES)
    plan.turn = (0.0, 1.0)  # x of the drawing is -y of the plan, y of the drawing is x of the plan
    home, = vastu.study(plan, vastu.Wish())
    up = np.array(plan.at((0, 1000))) - np.array(plan.at((0, 0)))
    assert home.north == pytest.approx(up)


def test_the_best_exchange_against_trying_all():
    names = ["Kitchen", "Living", "Store", "Pooja", "Passage", "Bed Room 1", "Dining", "Bed Room 2",
             "Study"]
    plan = grid(names)
    home, = vastu.study(plan, vastu.Wish(20, wet=True))
    rules, cells = vastu.RULES, vastu.fields(home.frame, home.north)
    uses = vastu._uses(home.rooms)
    links = vastu._links(plan)
    free = [i for i, u in enumerate(uses) if u in vastu.CAN_MOVE and i not in home.kept]

    def worth(way):
        out = 0
        for i, j in zip(free, way):
            if i != j and not vastu._fits(plan, home.rooms[i], uses[i], home.rooms[j], links, j):
                return math.inf
            v = vastu._verdict(rules[uses[i]], vastu._place(home.rooms[j].shape, cells)[0])
            out += {True: 0, None: 100, False: 1000}[v] + 10 * (i != j)
        return out

    best = min(worth(way) for way in itertools.permutations(free))
    assert worth([home.moves.get(i, i) for i in free]) == best
    good, bad, _ = vastu.tally(home.after, home.door)
    assert (good, -bad) >= (home.score[0], -home.score[1]) and home.moves
    assert sorted(home.moves) == sorted(home.moves.values())  # nobody loses its room


def test_what_does_not_fit_stays():
    plan = grid(["Bed Room 1", "Living", "Store"] + ["Passage"] * 6)
    plan.rooms[2].shape = box(9.0, 7.2, 10.0, 8.2)  # a tiny store takes no bedroom
    for north in range(0, 360, 45):
        home, = vastu.study(plan, vastu.Wish(north))
        assert 2 not in home.moves.values()
    dark = grid(["Bed Room 1", "Living", "Study"] + ["Passage"] * 6)
    dark.rooms[2].openings = [o for o in dark.rooms[2].openings if o.kind == "door"]
    for north in range(0, 360, 45):
        assert 2 not in vastu.study(dark, vastu.Wish(north))[0].moves.values()


def test_own_rules():
    rules = vastu.read_rules("kitchen: nw, SE; not NE, C\n\nPooja room: N")
    assert rules["kitchen"].good == ("NW", "SE") and rules["kitchen"].never == ("NE", "C")
    assert rules["shrine"].good == ("N",) and rules["shrine"].source == "Your own rule"
    assert rules["toilet"] is vastu.RULES["toilet"]
    for wrong in ("Kitchen SE", "Garage: N", "Kitchen: up", "Kitchen:", "Kitchen: N; not N"):
        with pytest.raises(DrawingError, match="Line 1"):
            vastu.read_rules(wrong)


def test_turning_and_mirroring():
    home, = vastu.study(grid(NAMES), vastu.Wish())
    rows = vastu.turned(home, vastu.RULES)
    assert len(rows) == 8 and rows[0][1:3] == list(vastu.tally(home.placed, home.door)[:2])
    # Turned half round is the same as the drawing with north pointing down.
    half, = vastu.study(grid(NAMES), vastu.Wish(180))
    row = next(r for r in rows if r[0] == "Turned 180°")
    assert row[1:3] == list(vastu.tally(half.placed, half.door)[:2])
    home.door = None  # its place in the test plan has no mirror image
    rows = vastu.turned(home, vastu.RULES)
    # Mirrored: the first row of rooms is read from right to left.
    flipped = [NAMES[3 * (n // 3) + 2 - n % 3] for n in range(9)]
    other, = vastu.study(grid(flipped), vastu.Wish())
    row = next(r for r in rows if r[0] == "Mirrored")
    assert row[1:3] == list(vastu.tally(other.placed, None)[:2])


def test_beds_and_cooks():
    room = Room("Bed", "bed", box(0, 0, 4, 3.5), [door(1.5, 0)])
    side, bed, pillows = vastu.bed_place(room, np.array([0.0, 1.0]))
    assert side in ("S", "E") and room.shape.buffer(0.03).covers(bed) and bed.covers(pillows)
    assert not bed.intersects(room.openings[0].shape.buffer(0.3))
    clear = Room("Bed", "bed", box(0, 0, 4, 3.5))
    side, bed, _ = vastu.bed_place(clear, np.array([0.0, 1.0]))
    assert side == "S" and bed.bounds[1] == pytest.approx(0)
    assert vastu.bed_place(Room("Bed", "bed", box(0, 0, 1.7, 3)), np.array([0.0, 1.0])) is None
    kitchen = Room("Kitchen", "kitchen", box(0, 0, 2.4, 3))
    hob = vastu.cook_place(kitchen, np.array([0.0, 1.0]))
    assert hob.bounds[2] > 2.3 and hob.centroid.y < 1.0  # at the east wall, near the south-east
    hob = vastu.cook_place(kitchen, np.array([0.0, -1.0]))
    assert hob.bounds[0] < 0.1 and hob.centroid.y > 2.0


def test_a_floor_of_two_flats_is_two_homes():
    a = [Room("Kitchen", "kitchen", box(0, 0, 3, 3)), Room("Living", "living", box(0, 3, 3, 7))]
    b = [Room("Kitchen", "kitchen", box(5, 0, 8, 3)), Room("Living", "living", box(5, 3, 8, 7))]
    lobby = Room("Lobby", "passage", box(3, 3, 5, 7))
    for flat, x in ((a, 3), (b, 5)):
        inner, front = door(flat[0].shape.bounds[0] + 1, 3), door(x, 4, level=False)
        flat[0].openings.append(inner)
        flat[1].openings += [inner, front]
        lobby.openings.append(front)
    walls = box(0, 0, 8, 7).boundary.buffer(0.1)
    plan = Plan([*a, *b, lobby], walls, walls, [], [])
    homes = vastu.study(plan, vastu.Wish())
    assert [sorted(r.name for r in h.rooms) for h in homes] == [["Kitchen", "Living"]] * 2
    assert [h.door[2].x for h in homes] == pytest.approx([3, 5])
    assert homes[0].door[0] in ("NE", "E") and homes[1].door[0] in ("NW", "W")


def test_no_names_no_verdict():
    plan = grid([f"Room {n}" for n in range(1, 10)])
    with pytest.raises(DrawingError, match="write the names"):
        vastu.study(plan, vastu.Wish())
    with pytest.raises(DrawingError):
        vastu.study(Plan([], box(0, 0, 1, 1), box(0, 0, 1, 1), [], []), vastu.Wish())


@pytest.mark.parametrize("name", ["flat.pdf", "house.pdf"])
def test_the_page(name):
    file = {"file": (name, (EXAMPLES / name).read_bytes())}
    for north in (0, 25, 180):
        made = client.post("/api/vastu", files=file, data={"north": north, "wet": "true"})
        assert made.status_code == 200, made.text
        said = made.json()
        assert said["sheets"][0] == "Directions" and len(said["tables"]) >= 2
        assert any("not a building rule" in n for n in said["notes"])
    out = client.post("/api/vastu/export", files=file, data={"kind": "pdf"})
    assert out.content.startswith(b"%PDF")
    bad = client.post("/api/vastu", files=file, data={"own": "Attic: N"})
    assert bad.status_code == 422 and "Line 1" in bad.json()["detail"]
    assert client.post("/api/vastu", files=file, data={"north": "nan"}).status_code == 422


def test_moved_rooms_stay_inside_the_rules_of_size():
    plan = rooms.read((EXAMPLES / "flat.pdf").read_bytes(), "flat.pdf")
    for north in range(0, 360, 30):
        home, = vastu.study(plan, vastu.Wish(north, wet=True))
        for i, j in home.moves.items():
            a, b = home.rooms[i], home.rooms[j]
            assert b.shape.area >= 0.85 * a.shape.area or a.kind == "store"
        if home.door:
            assert isinstance(home.door[2], Point) and shapely.union_all(
                [r.shape for r in home.rooms]).distance(home.door[2]) < 0.5
