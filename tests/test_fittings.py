"""Stairs, balconies, open spaces and railings: read from the plan, built at the drawn size."""

import re
from collections import Counter

import numpy as np
import pytest
import shapely
from shapely.geometry import Point, box

from plan2cad import building, fittings
from plan2cad.model import OTHER, PATTERN, TEXT, WALL, WINDOW, Item

STEP = 3.1  # 3 m of wall and the slab
T = 0.23


class Sheet:
    """One storey in metres, drawn in millimetres somewhere on the paper."""

    def __init__(self, at=(0.0, 0.0)):
        self.at, self.items = at, []

    def add(self, kind, points, layer, **more):
        pts = [((x + self.at[0]) * 1000, (y + self.at[1]) * 1000) for x, y in points]
        self.items.append(Item(len(self.items) + 1, kind, pts, layer=layer, **more))

    def line(self, *points, layer=OTHER, dashed=False):
        self.add("poly", points, layer, dashed=dashed)

    def word(self, text, x, y):
        self.add("text", [(x, y)], TEXT, text=text, h=150, w=90 * len(text))

    def walls(self, shape):
        for part in shapely.get_parts(shape):
            for ring in (part.exterior, *part.interiors):
                self.add("poly", list(ring.coords)[:-1], WALL, closed=True)

    def floor(self, name, **more):
        return {"name": name, "items": self.items, "mm_per_unit": 1.0, "box": None, **more}


SHELL = box(0, 0, 9, 12).difference(box(T, T, 9 - T, 12 - T))
# A stair of 8 + 8 risers that turns back on itself, in the corner by the left wall.
NEAR, TREAD, WIDE = 3.0, 0.27, 1.1


def stair(sheet, steps=8, words=("UP",), arrow=False):
    left, right, far = T, T + 2 * WIDE + 0.1, NEAR + (steps - 1) * TREAD
    for n in range(steps):
        y = NEAR + n * TREAD
        sheet.line((left, y), (left + WIDE, y))
        sheet.line((right - WIDE, y), (right, y))
    if "UP" in words:
        sheet.word("UP", left + 0.4, NEAR - 0.35)
    if "DN" in words:
        sheet.word("DN", right - 0.7, NEAR - 0.35)
    if "STAIR" in words:
        sheet.word("STAIR", left + 0.9, NEAR - 0.35)
    if arrow:
        for x, tip, tail in ((left + WIDE / 2, far, NEAR), (right - WIDE / 2, NEAR, far)):
            back = 0.12 if tip < tail else -0.12
            sheet.line((x, tail), (x, tip))
            if tip == NEAR:
                sheet.line((x - 0.05, tip + back), (x, tip), (x + 0.05, tip + back))
    return box(left, NEAR, right, far)


def shell(sheet, extra=None):
    # The stair hall: a wall right behind the landing, one landing deep.
    back = NEAR + 7 * TREAD + 1.2
    wall = box(T, back, T + 2 * WIDE + 0.1, back + T)
    sheet.walls(shapely.union_all([SHELL, wall, *(extra or [])]))
    return back


def parts(made, name):
    return [p for p in made["view"]["parts"] if p["material"] == name]


def solids(made):
    """Name, outline box and height of every solid in the COLLADA file."""
    out = []
    for name, numbers in re.findall(
        r'<geometry id="[^"]*" name="([^"]*)">.*?<float_array[^>]*>([^<]*)<', made["dae"], re.S
    ):
        points = np.array(numbers.split(), float).reshape(-1, 3)
        out.append((name, points.min(0), points.max(0)))
    return out


def closed(made):
    for part in made["view"]["parts"]:
        sides = Counter()
        t = part["triangles"]
        for i in range(0, len(t), 3):
            for a, b in ((t[i], t[i + 1]), (t[i + 1], t[i + 2]), (t[i + 2], t[i])):
                sides[a, b] += 1
        assert all(sides[b, a] == n for (a, b), n in sides.items())


@pytest.fixture(scope="module")
def house():
    ground, first = Sheet((3, 40)), Sheet((-20, 7))
    for sheet, words in ((ground, ("UP",)), (first, ("DN",))):
        shell(sheet)
        stair(sheet, words=words)
    # In front a balcony of 4 x 1.5 m with a railing 8 cm wide, on the right a wide parapet.
    first.line((2, 0), (2, -1.5), (6, -1.5), (6, 0))
    first.line((2.08, 0), (2.08, -1.42), (5.92, -1.42), (5.92, 0))
    for n in range(1, 14):  # floor boards
        first.line((2.08, -0.1 * n), (5.92, -0.1 * n), layer=PATTERN)
    first.word("BALCONY", 3.5, -0.6)
    first.word("4000 x 1500", 3.4, -0.9)
    # The room at the back is open to the one below, behind a wide low wall.
    for x in (6.0, 5.8):
        first.line((x, 8), (x, 12 - T))
    first.line((6, 8), (9 - T, 8))
    first.word("BELOW LOUNGE", 6.6, 10)
    first.word("2770 x 3770", 6.7, 9.6)
    return building.build([ground.floor("Ground"), first.floor("First")])


def test_every_step_is_where_it_is_drawn(house):
    assert house["stairs"] == [{"from": "Ground", "risers": 16, "riser_mm": 194,
                                "tread_mm": 270, "width_m": 1.1}]
    steps = [s for s in solids(house) if ", Step " in s[0]]
    assert len(steps) == 14 and len([s for s in solids(house) if "Landing" in s[0]]) == 1
    for n, (_, low, high) in enumerate(steps[:7]):  # the first flight, going back
        assert high[2] == pytest.approx((n + 1) * STEP / 16, abs=1e-3)
        assert [high[0] - low[0], high[1] - low[1]] == pytest.approx([1.1, 0.27], abs=2e-3)
        assert low[1] == pytest.approx(NEAR + n * TREAD, abs=2e-3)
    for n, (_, _, high) in enumerate(steps[7:]):  # and the second one, coming forward
        assert high[2] == pytest.approx((n + 9) * STEP / 16, abs=1e-3)
        assert high[1] == pytest.approx(NEAR + (7 - n) * TREAD, abs=2e-3)
    landing = next(s for s in solids(house) if "Landing" in s[0])
    assert landing[2][2] == pytest.approx(8 * STEP / 16, abs=1e-3)
    assert landing[2][1] == pytest.approx(NEAR + 7 * TREAD + 1.2, abs=2e-3)  # to the wall
    closed(house)


def _slab(made, group):
    """The floor of a storey as seen from above."""
    top = [p for p in parts(made, "floor") if p["group"] == group]
    faces = []
    for part in top:
        points = np.array(part["points"]).reshape(-1, 3)
        height = points[:, 2].max()
        for a, b, c in np.array(part["triangles"]).reshape(-1, 3):
            if points[[a, b, c], 2].min() == height:
                faces.append(shapely.Polygon(points[[a, b, c], :2]))
    return shapely.union_all(faces, grid_size=0.001)


def test_the_floor_is_open_over_the_stair_and_the_lounge(house):
    ground, first = _slab(house, 0), _slab(house, 1)
    assert ground.contains(Point(1, 4)) and ground.contains(Point(7.5, 10))
    assert not first.intersects(box(T + 0.02, NEAR + 0.02, T + 2.28, NEAR + 7 * TREAD + 1.18))
    assert not first.intersects(box(6.02, 8.02, 8.75, 11.75))
    assert first.contains(Point(5, 10)) and first.contains(Point(4, 5))


def test_the_balcony_has_its_written_size(house):
    place = next(p for p in house["floors"][1]["places"] if p["name"] == "Balcony")
    assert place["off_mm"] <= 1
    low, high = next(s for s in solids(house) if s[0] == "First, Balcony 1")[1:]
    assert (high - low)[:2] == pytest.approx([4, 1.5], abs=2e-3)
    assert high[2] == pytest.approx(STEP)
    sizes = [s for f in house["floors"] for s in f["sizes"]]
    assert [s["off_mm"] is not None and s["off_mm"] <= 1 for s in sizes] == [True, True]


def test_railings_stand_only_at_open_edges(house):
    rails = [s for s in solids(house) if s[0].startswith(("First, Railing", "First, Parapet"))]
    assert rails and all(s[1][2] >= STEP - 1e-3 for s in rails)
    assert max(s[2][2] for s in rails) == pytest.approx(STEP + 1.0)
    # The two lines of the void are 20 cm apart: a low wall as thick as that.
    wall = [s for s in rails if "Parapet" in s[0]]
    assert any(np.allclose((s[2] - s[1])[:1], 0.2, atol=0.01) for s in wall)
    front = [s for s in rails if s[1][1] < -1.4]
    assert front and min(s[1][1] for s in front) == pytest.approx(-1.5, abs=0.03)
    assert not [s for s in rails if s[2][1] - s[1][1] < 0.1 and -0.05 < s[1][1] < 0.3]
    # Nothing blocks the way off the stair.
    top = box(T + WIDE + 0.15, NEAR - 0.2, T + 2 * WIDE, NEAR + 0.05)
    assert not [s for s in rails if box(*s[1][:2], *s[2][:2]).intersection(top).area > 0.01]
    taller = building.build(_plain(("UP",)), rail_height_m=1.2)
    assert max(s[2][2] for s in solids(taller) if "Railing" in s[0]) == pytest.approx(STEP + 1.2)


def _plain(words, upper=("DN",), steps=8, **more):
    out = []
    for name, texts in (("Ground", words), ("First", upper)):
        sheet = Sheet()
        shell(sheet)
        if texts is not None:
            stair(sheet, steps, texts, **more)
        out.append(sheet.floor(name))
    return out


def test_either_floor_can_show_the_stair():
    a, b = building.build(_plain(("UP",), None)), building.build(_plain(None, ("DN",)))
    assert a["stairs"] == b["stairs"] and a["stairs"][0]["risers"] == 16
    assert len(parts(a, "stair")) == len(parts(b, "stair"))


def test_an_arrow_is_enough_and_a_name_alone_is_a_guess():
    made = building.build(_plain((), (), arrow=True))
    assert made["stairs"][0]["risers"] == 16 and not made["warnings"][1:]
    low = next(s for s in solids(made) if s[0].endswith("Stair 1, Step 1"))
    assert low[2][0] < T + WIDE + 0.01  # starts on the left, the arrow ends on the right
    guess = building.build(_plain(("STAIR",), ()))
    assert guess["stairs"] and any("which end" in w for w in guess["warnings"])


def test_a_stair_with_too_few_steps_is_said_and_not_built():
    made = building.build(_plain(("UP",), ("DN",), steps=4))
    assert not made["stairs"] and not parts(made, "stair")
    assert any("drawn with 8 steps" in w for w in made["warnings"])


def test_two_flights_drawn_as_one():
    """Each step is one line over both flights, with a handrail drawn between them."""
    floors = []
    for name, word in (("Ground", "UP"), ("First", "DN")):
        sheet = Sheet()
        shell(sheet)
        for n in range(8):
            y = NEAR + n * TREAD
            sheet.line((T, y), (T + 2.3, y))
        for x in (T + 1.1, T + 1.2):
            sheet.line((x, NEAR - 0.1), (x, NEAR + 7 * TREAD + 0.1))
        sheet.word(word, T + (0.4 if word == "UP" else 1.6), NEAR - 0.35)
        sheet.word("STAIRCASE 17 R", T + 0.7, NEAR - 0.8)
        floors.append(sheet.floor(name))
    made = building.build(floors)
    assert made["stairs"] == [{"from": "Ground", "risers": 16, "riser_mm": 194,
                               "tread_mm": 270, "width_m": 1.1}]
    assert any(w.startswith("Ground: 17 risers are written") for w in made["warnings"])


def _roofed(points, dashes, word=None):
    floors = []
    for name in ("Ground", "First"):
        sheet = Sheet()
        sheet.walls(SHELL)
        for a, b in zip(points, points[1:]) if name == "First" else ():
            if not dashes:
                sheet.line(a, b, dashed=True)
                continue
            a, b = np.array(a), np.array(b)
            size = np.linalg.norm(b - a)
            for t in np.arange(0, size, 0.15):  # each dash is a line of its own
                sheet.line(tuple(a + (b - a) * t / size),
                           tuple(a + (b - a) * min(t + 0.1, size) / size))
        if word:
            sheet.word(word, 4, -1)
        floors.append(sheet.floor(name))
    return floors


@pytest.mark.parametrize("dashes", [False, True])
def test_dashed_outline_is_roof(dashes):
    floors = _roofed([(2, 0), (2, -2), (7, -2), (7, 0)], dashes)
    made = building.build(floors)["dashed_roof"]
    assert made["built"] and made["floor"] == "First"
    assert made["area_m2"] == pytest.approx(10, abs=0.03)
    assert made["size_m"] == pytest.approx([9, 14], abs=0.01)
    assert not building.build(floors, dashed_roof=False)["dashed_roof"]["built"]


def test_other_dashed_lines_are_no_roof():
    shade = _roofed([(2, 0), (2, -0.6), (7, -0.6), (7, 0)], False)
    margin = _roofed([(2, 0), (2, -2), (7, -2), (7, 0)], False, "MARGIN 2.0 M")
    apart = _roofed([(2, -1), (2, -3), (7, -3), (7, -1), (2, -1)], False)
    for floors in (shade, margin, apart):
        assert building.build(floors)["dashed_roof"] is None


def test_tiles_and_boards_are_no_stairs():
    sheet = Sheet()
    shell(sheet)
    for n in range(12):
        sheet.line((5, 3 + 0.3 * n), (8, 3 + 0.3 * n), layer=PATTERN)
        sheet.line((5 + 0.3 * min(n, 10), 3), (5 + 0.3 * min(n, 10), 6.3), layer=PATTERN)
        sheet.line((3, 7 + 0.1 * n), (5, 7 + 0.1 * n), layer=PATTERN)
    sheet.word("UP", 6, 2.7)
    assert not building.build([sheet.floor("Ground")])["stairs"]


def test_a_window_is_not_railed():
    ground, first = Sheet(), Sheet()
    ground.walls(SHELL)
    first.walls(SHELL.difference(box(3, -1, 5, 1)))
    for y in (0, T / 2, T):
        first.line((3, y), (5, y), layer=WINDOW)
    made = building.build([ground.floor("Ground"), first.floor("First")])
    assert made["floors"][1]["windows"] == 1 and not parts(made, "rail")


def _dashes(x0, x1, y):
    """One step of a stair, as four dashes."""
    size = (x1 - x0) / 4.6
    return [((x0 + n * 1.2 * size, y), (x0 + n * 1.2 * size + size, y)) for n in range(4)]


def test_dashed_steps_are_steps():
    pieces = [d for n in range(8) for d in _dashes(1.0, 1.9, 2 + 0.25 * n)]
    beside = [d for n in range(8) for d in _dashes(2.1, 3.0, 2 + 0.25 * n)]
    steps = fittings._dashed_steps([*pieces, *beside])
    assert len(steps) == 16
    assert {round(abs(a[0] - b[0]), 2) for a, b in steps} == {0.9}
    # A single dashed line, as of a beam above, is no stair.
    assert not fittings._dashed_steps(_dashes(1.0, 1.9, 2))


def test_without_a_wall_height_the_stair_decides_it():
    low = building.build(_plain(("UP",), None, steps=7), None)  # 14 risers do not climb 3.1 m
    assert low["wall_height_m"] == 2.6 and low["stairs"][0]["risers"] == 14
    assert any("2.6 m high" in w for w in low["warnings"])
    usual = building.build(_plain(("UP",), None), None)
    assert usual["wall_height_m"] == 3.0 and usual["stairs"]
    # A height that somebody typed stays.
    typed = building.build(_plain(("UP",), None, steps=7), 3.0)
    assert typed["wall_height_m"] == 3.0 and not typed["stairs"]


def test_a_flight_of_13_steps_in_a_large_building_is_no_low_storey():
    class Floor:
        def __init__(self, size, risers):
            self.slab = shapely.box(0, 0, size, size)
            self.found = type("Found", (), {"stairs": [type("Stair", (), {"risers": risers})]})

    assert building._as_drawn([Floor(10, 13)], 3.0) == (2.4, 13)
    assert building._as_drawn([Floor(90, 13)], 3.0) == (3.0, 0)


def test_the_size_of_a_room_in_a_slanted_wing_is_found():
    room = box(0, 0, 4.4, 3.4).difference(box(0.2, 0.2, 4.2, 3.2))
    wing = shapely.affinity.rotate(room, 27, origin=(0, 0))
    at = shapely.affinity.rotate(Point(2.2, 1.7), 27, origin=(0, 0))
    straight = shapely.affinity.translate(room, 20, 0)
    text = [Item(n, "text", [(p.x * 100, p.y * 100)], text=t, h=1.0, layer=TEXT)
            for n, (p, t) in enumerate([(at, "4.00x3.00"), (Point(22.2, 1.7), "4.00x3.00"),
                                        (at, "4.60x3.00")])]
    found = fittings.find(text, (0, 0), 100, wing.union(straight), [])
    assert [s["off_mm"] for s in found.sizes] == [0, 0, None]
