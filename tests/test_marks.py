"""Corrections by hand on a print: the pen is found, laid on the plan, read and understood."""

import base64
import ctypes
import io
import json
import math
import re
import zipfile
from types import SimpleNamespace
from xml.etree import ElementTree

import cv2
import numpy as np
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdfium2 import raw

from plan2cad import convert
from plan2cad.edit import change, elements
from plan2cad.marks import find, ink, mean, original, place, report, source
from plan2cad.model import DrawingError, Items, item_from_dict
from tests.plans import flat, to_pdf
from tests.test_redraw import client

LONG = 2600
RED = (45, 35, 200)


@pytest.fixture(scope="module")
def world():
    data = to_pdf(flat())[0]
    read = convert.read(data, "flat.pdf")
    read["mm_per_unit"] = read["scale"]["mm_per_unit"]
    items = Items(item_from_dict(i) for i in read["items"])
    plan, origin, _ = convert.layout(items, read["mm_per_unit"], None)
    m = elements.take_apart(plan, origin, 1000 / read["mm_per_unit"], None)
    with pdfium.PdfDocument(data) as d:
        k = LONG / max(d[0].get_size())
        page = d[0].render(scale=k).to_numpy()[:, :, :3].copy()
        high = d[0].get_size()[1]
    return {"pdf": data, "read": read, "items": {i.id: i for i in items}, "m": m,
            "rooms": change.rooms_of(m), "page": page, "k": k, "px": lambda p: (
                m.to_drawing(tuple(p))[0] * k, (high - m.to_drawing(tuple(p))[1]) * k)}


def middle(e):
    return (np.add(e.a, e.b) / 2).tolist()


def between(w, kind, *names):
    """The door or window with these rooms on its sides."""
    look = mean._Look(w["m"], w["rooms"], w["items"], False, 0)
    return next(e for e in w["m"].of(kind) if all(n in look.r.about(e) for n in names))


def stroke(im, a, b, wide=6):
    cv2.line(im, tuple(int(v) for v in a), tuple(int(v) for v in b), RED, wide, cv2.LINE_AA)


def cross(im, c, r=45):
    stroke(im, (c[0] - r, c[1] - r * 0.9), (c[0] + r, c[1] + r))
    stroke(im, (c[0] + r, c[1] - r), (c[0] - r * 0.9, c[1] + r))


def write(im, at, text, high=44):
    drawn = Image.fromarray(im[:, :, ::-1].copy())
    ImageDraw.Draw(drawn).text(at, text, fill=RED[::-1], font=ImageFont.load_default(high))
    im[:] = np.asarray(drawn)[:, :, ::-1]


def tilted(im, turn=2.0, shade=0.85):
    """A photo: the sheet on a dark table, a little turned and in perspective."""
    h, w = im.shape[:2]
    goal = np.float32([[150, 120], [w + 90, 160 + w * math.tan(math.radians(turn))],
                       [w + 130, h + 210], [110, h + 140]])
    m = cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]), goal)
    out = cv2.warpPerspective(im, m, (w + 260, h + 330), borderValue=(60, 75, 85))
    return (out * np.linspace(shade, 1, out.shape[1])[None, :, None]).astype(np.uint8)


def marked(w):
    im = w["page"].copy()
    toilet = between(w, "window", "TOILET 2")
    cross(im, w["px"](middle(toilet)))
    bed = between(w, "window", "BED ROOM 1")
    x, y = w["px"](middle(bed))
    cv2.ellipse(im, (int(x), int(y)), (110, 45), 0, 0, 360, RED, 6, cv2.LINE_AA)
    write(im, (x - 100, y - 110), "1500 wide")
    return im, toilet, bed


def asked(w, bgr, **more):
    found = find.read(bgr, list(w["items"].values()), w["m"].to_plan, **more)
    fixes = mean.every([g.to_dict() for g in found.groups], w["m"], w["rooms"], w["items"], False,
                       0.3)
    return found, fixes


@pytest.mark.parametrize("wide", [3, 4, 7, 9, 12, 16, 20])
@pytest.mark.parametrize("angle", [30, 45, 60])
def test_a_cross_is_a_cross_at_every_width(wide, angle):
    m = np.zeros((280, 280), np.uint8)
    d = 120 * np.array([math.cos(math.radians(angle)), math.sin(math.radians(angle))])
    for q in (d, d * [1, -1]):
        cv2.line(m, tuple((140 - q).astype(int).tolist()), tuple((140 + q).astype(int).tolist()),
                 1, wide)
    assert ink.shape_of((0, 0, 280, 280), m > 0).kind == "cross"


@pytest.mark.parametrize("size, wide", [(26, 5), (30, 6), (40, 7), (22, 3)])
def test_a_small_thick_cross(size, wide):
    m = np.zeros((size + 8, size + 8), np.uint8)
    cv2.line(m, (4, 6), (size, size + 2), 1, wide)
    cv2.line(m, (size + 2, 4), (6, size), 1, wide)
    assert ink.shape_of((0, 0, size + 8, size + 8), m > 0).kind == "cross"


def _drawn(size, draw):
    m = np.zeros((size, size), np.uint8)
    draw(m)
    ys, xs = np.nonzero(m)
    box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    part = m[box[1]:box[3], box[0]:box[2]] > 0
    return ink.shape_of(box, part)


@pytest.mark.parametrize("size", [24, 32, 44, 70])
@pytest.mark.parametrize("turn", [0, 20, 45, 70])
def test_a_cross_of_a_thick_pen_is_told_from_an_arrow_and_letters(size, turn):
    def cross(m):
        for a in (turn, turn + 80):
            d = np.array([math.cos(math.radians(a)), math.sin(math.radians(a))]) * size / 2
            cv2.line(m, tuple(np.round(60 - d).astype(int).tolist()),
                     tuple(np.round(60 + d).astype(int).tolist()), 1, max(4, size // 6))

    def letter(sign):
        return lambda m: cv2.putText(m, sign, (30, 90), 0, size / 24, 1, max(3, size // 9))

    assert ink.crossed([_drawn(120, cross)])[0].kind == "cross"
    for sign in "KYTL47":
        assert ink.crossed([_drawn(150, letter(sign))])[0].kind != "cross", sign


def test_a_word_that_ran_together_is_no_line():
    pen = [_drawn(300, lambda m, y=y: cv2.line(m, (20, y), (260, y + 60), 1, 3))
           for y in (20, 60, 100, 140)]
    assert {s.kind for s in ink.crossed(pen)} == {"line"}
    word = _drawn(300, lambda m: cv2.putText(m, "remove", (20, 150), 0, 0.9, 1, 9))
    word.kind = "line"  # what the thinned middle of such a word looks like
    said = ink.crossed([*pen, word])
    assert [s.kind for s in said] == ["line"] * 4 + ["other"]


def _arrow(m, tail, tip, gap=None):
    d = np.subtract(tip, tail) / math.dist(tail, tip)
    cv2.line(m, tail, tip, 1, 5)
    for turn in (150, 210):
        c, t = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        barb = np.add(tip, 26 * np.array([c * d[0] - t * d[1], t * d[0] + c * d[1]]))
        cv2.line(m, tip, tuple(np.round(barb).astype(int).tolist()), 1, 5)
    if gap:  # a printed line ran through the shaft
        at = np.add(tail, np.subtract(tip, tail) * gap)
        cv2.circle(m, tuple(np.round(at).astype(int).tolist()), 7, 0, -1)


@pytest.mark.parametrize("other", [((560, 260), (316, 168)), ((330, 420), (306, 170))])
@pytest.mark.parametrize("gap", [None, 0.5])
def test_two_arrows_whose_tips_come_close_are_two(other, gap):
    def both(m):
        _arrow(m, (40, 40), (300, 150), gap)
        _arrow(m, *other, gap)

    word = find.words.Word("move", 1.0, (900, 900), 100, 40)
    got = [s for s in find._apart([_drawn(600, both)], [word]) if s.size > 60]
    assert [s.kind for s in got] == ["arrow", "arrow"]
    for tail, tip in (((40, 40), (300, 150)), other):
        assert any(math.dist(s.ends[0], tail) < 12 and math.dist(s.ends[1], tip) < 12 for s in got)


def test_one_arrow_with_a_gap_stays_one():
    word = find.words.Word("move", 1.0, (900, 900), 100, 40)
    one = _drawn(600, lambda m: _arrow(m, (40, 40), (420, 200), 0.5))
    assert len(find._apart([one], [word])) == 1


def test_the_other_strokes():
    def kind(*lines):
        m = np.zeros((280, 280), np.uint8)
        for a, b in lines:
            cv2.line(m, a, b, 1, 6)
        ys, xs = np.nonzero(m)
        box = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)
        return ink.shape_of(box, m[box[1]:box[3], box[0]:box[2]] > 0).kind

    assert kind(((20, 200), (250, 60))) == "line"
    assert kind(((20, 200), (250, 60)), ((250, 60), (205, 62)), ((250, 60), (222, 100))) == "arrow"


def test_words_of_a_hand_become_usual_words():
    for said, want in {"shft 450 nght": "shift 450 right", "suft 150 right": "shift 150 right",
                       "chißt 600 right": "shift 600 right", "delato": "delete",
                       "wall /50 thick": "wall 150 thick", "9OO wide": "900 wide",
                       "move 300 up": "move 300 up", "Off1ce": "Office",
                       "make zoo wider": "make 200 wider"}.items():
        assert find.tidy(said) == want
    assert find.tidy("Suryaben") == "Suryaben"  # a name nobody knows is left alone


def test_a_photo_is_laid_on_the_plan_and_read(world):
    im, toilet, bed = marked(world)
    found, fixes = asked(world, tilted(im))
    assert found.placed is not None and found.placed.sure
    ops = [f.ops for f in fixes if f.state == "ready"]
    assert [{"op": "delete", "id": toilet.id}] in ops
    widths = [o[0] for o in ops if o[0]["op"] == "width"]
    assert len(widths) == 1 and widths[0]["id"] == bed.id
    assert widths[0]["width"] == pytest.approx(1.5)
    assert len(found.groups) == 2 and found.overlay.startswith("data:image/png")
    x0, y0, x1, y1 = found.lies  # the pen lies where it was drawn
    for e in (toilet, bed):
        x, y = middle(e)
        assert x0 < x < x1 and y0 < y < y1


def test_the_original_print_tells_the_pen_from_coloured_print(world):
    """The same red as the pen all over the print, and a printer without colour."""
    items = list(world["items"].values())
    sheet = original.load(world["pdf"], 0, items)
    assert sheet is not None
    for grey in (False, True):
        busy = cv2.resize(sheet.bgr, world["page"].shape[1::-1], interpolation=cv2.INTER_AREA)
        for n in range(-2000, 3000, 60):
            cv2.line(busy, (n, 0), (n + 1700, 1700), (60, 50, 210), 2, cv2.LINE_AA)
        big = cv2.resize(busy, sheet.bgr.shape[1::-1], interpolation=cv2.INTER_LINEAR)
        known = original.Original(big, sheet.matrix)
        im = np.repeat(cv2.cvtColor(busy, cv2.COLOR_BGR2GRAY)[:, :, None], 3, 2) if grey else busy
        toilet, bed = between(world, "window", "TOILET 2"), between(world, "window", "BED ROOM 1")
        cross(im, world["px"](middle(toilet)))
        x, y = world["px"](middle(bed))
        write(im, (x - 100, y - 170), "1500 wide")
        cv2.ellipse(im, (int(x), int(y)), (110, 45), 0, 0, 360, RED, 6, cv2.LINE_AA)
        found, fixes = asked(world, tilted(im), sheet=known)
        assert found.placed.sure
        ops = [f.ops for f in fixes]
        assert [{"op": "delete", "id": toilet.id}] in ops, grey
        assert len(found.groups) <= 3, grey


def test_the_original_has_to_be_that_of_the_plan(world):
    items = list(world["items"].values())
    assert original.load(b"no pdf", 0, items) is None
    assert original.load(world["pdf"], 3, items) is None
    assert original.load(to_pdf(flat(), ratio=50)[0], 0, items) is None
    assert original.load(b"%PDF-1.4 broken", 0, items) is None


def test_a_clean_print_has_no_marks(world):
    found, _ = asked(world, tilted(world["page"].copy()))
    assert found.placed is not None and not found.groups


def test_another_drawing_is_refused(world):
    rng = np.random.default_rng(4)
    im = np.full((1700, 2400, 3), 250, np.uint8)
    for _ in range(60):
        a, b = rng.integers(60, 1600, 2), rng.integers(60, 1600, 2)
        cv2.line(im, tuple(a.tolist()), tuple(b.tolist()), (20, 20, 20), 3)
    found = find.read(im, list(world["items"].values()), world["m"].to_plan)
    assert (found.placed is None or not found.placed.sure) and found.notes


def test_corners_shown_by_hand(world):
    im, toilet, _ = marked(world)
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    box = np.array([e.shape.bounds for e in world["m"].of("wall")])
    x0, y0, x1, y1 = *box[:, :2].min(0), *box[:, 2:].max(0)
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    rng = np.random.default_rng(1)
    shown = [np.add(world["px"](c), rng.normal(0, 7, 2)).tolist() for c in corners]
    items = list(world["items"].values())
    got = place.by_points(gray, items, shown, [world["m"].to_drawing(c) for c in corners])
    assert got.sure
    _, fixes = asked(world, im, placed=got)
    assert [{"op": "delete", "id": toilet.id}] in [f.ops for f in fixes]
    with pytest.raises(DrawingError):
        place.by_points(gray, items, shown[:1], [corners[0]])


def group(at, text="", kind=None, ends=None, r=0.4, read=1.0):
    x, y = at
    ring = [[x - r, y - r], [x + r, y - r], [x + r, y + r], [x - r, y + r]]
    part = [{"kind": kind, "sure": 1.0, "box": ring, **({"ends": ends} if ends else {})}] \
        if kind else []
    return {"parts": part, "text": text, "read": read, "box": ring if text else [], "high": 0.2}


def meant(w, *a, **k):
    return mean.every([group(*a, **k)], w["m"], w["rooms"], w["items"], False, 0.3)[0]


def test_what_is_not_clear_is_asked_or_left(world):
    wall = max((e for e in world["m"].of("wall") if abs(e.way[1]) > 0.9 and e.thick < 0.2),
               key=lambda e: e.long)
    at = middle(wall)
    arrow = {"kind": "arrow", "ends": [[at[0] - 1.2, at[1] + 0.3], at]}
    assert meant(world, at, "150 thick", **arrow).state == "ready"
    assert meant(world, at, "700 thick", **arrow).state == "stuck"  # no usual wall
    assert meant(world, at, "700 wide", **arrow).state == "stuck"
    assert meant(world, at, "2", **arrow).state == "stuck"
    assert meant(world, at, "?", **arrow).state == "note"
    odd = meant(world, at, "blurb 300 right", **arrow)
    assert odd.ops[0]["op"] == "move" and odd.sure < mean.SURE
    door = between(world, "door", "KITCHEN")
    assert meant(world, middle(door), "delete", "loop").ops == [{"op": "delete", "id": door.id}]


def test_what_the_words_name_counts(world):
    """An arrow that ends on the wall beside a door, with words about the door."""
    door = between(world, "door", "KITCHEN")
    wall = world["m"].elements[door.host]
    tip = np.add(middle(door), door.way * (door.long / 2 + 0.2))
    arrow = {"kind": "arrow", "ends": [(tip + [0.3, -1.2]).tolist(), tip.tolist()]}
    assert meant(world, tip, "remove door", **arrow).ops == [{"op": "delete", "id": door.id}]
    thick = meant(world, middle(door), "wall 200 thick", "arrow",
                  [[middle(door)[0], middle(door)[1] - 1], middle(door)])
    assert thick.ops[0]["op"] == "thick" and thick.ops[0]["id"] == wall.id
    far = np.add(middle(wall), wall.way * 0.0)
    if min(np.hypot(*(middle(e) - far)) for e in world["m"].of("door", "window")) > 1.2:
        none = meant(world, far, "remove door", "arrow", [(far + [0, 1]).tolist(), far.tolist()])
        assert none.state == "stuck"  # and never the wall
    new = meant(world, tip, "new window", "arrow", [(tip + [0.3, -1.2]).tolist(), tip.tolist()])
    assert new.state != "ready" or new.sure <= 0.6 and "usual width" in new.why
    bare = meant(world, tip, "remove", **arrow)
    assert bare.state == "ask" or bare.ops == [{"op": "delete", "id": door.id}]


@pytest.mark.parametrize("words", ["take out", "not needed", "no door", "scrap this", "eliminate",
                                   "take it out", "not wanted"])
def test_other_words_for_remove(world, words):
    door = between(world, "door", "KITCHEN")
    got = meant(world, middle(door), words, "loop")
    assert got.ops == [{"op": "delete", "id": door.id}]


def test_a_size_and_a_way_move_a_door(world):
    """No door is made 150 wide to the right."""
    door = between(world, "door", "KITCHEN")
    way = "right" if abs(door.way[0]) > 0.9 else "up"
    got = meant(world, middle(door), f"150 {way}", "loop")
    assert got.ops[0]["op"] == "slide" and got.sure < mean.SURE and "meant" in got.why


def test_a_width_has_no_way(world):
    """Written in haste "slide 100 left" looks like "wide 100 left"."""
    window = max(world["m"].of("window"), key=lambda e: e.long)
    way = "right" if abs(window.way[0]) > 0.9 else "up"
    got = meant(world, middle(window), f"wide 600 {way}", "loop")
    if got.state == "ready":
        assert got.sure < mean.SURE and "width and a way" in got.why
    elif got.state == "ask":
        assert {c["ops"][0]["op"] for c in got.choices} == {"slide", "width"}
    small = meant(world, middle(window), f"wide 100 {way}", "loop")
    assert small.state != "ready" or small.sure < mean.SURE
    # A ring round the middle of a long window means the window, for a wall has no width.
    fine = meant(world, middle(window), "1500 wide", "loop")
    assert fine.ops == [{"op": "width", "id": window.id, "width": 1.5}] 


@pytest.mark.parametrize("text, want", [
    ("slide 200 down 1000 wide", ["slide 200 down", "1000 wide"]),
    ("800 wide push 450 down", ["800 wide", "push 450 down"]),
    ("500 mm wide 200 right slide 300 right", ["500 mm wide", "200 right", "slide 300 right"]),
    ("make the door 900 wide", []), ("window 1200 x 1500", []), ("move 300 left", []),
    ("make 3'6\" wide", []), ("change from 900 to 1000 wide", []), ("1200", []),
    ("move 300 left and make 900 wide", []), ("M20 concrete 150 thk", []), ("bed room 2", []),
])
def test_two_notes_that_ran_together(text, want):
    assert mean._orders(text) == want


def test_two_orders_are_never_half_done(world):
    window = max(world["m"].of("window"), key=lambda e: e.long)
    way = "right" if abs(window.way[0]) > 0.9 else "up"
    got = meant(world, middle(window), f"slide 100 {way} 1200 wide", "loop")
    if got.state == "ready":  # only one of the two can be done here
        assert got.sure < mean.SURE and "more than one order" in got.why
    else:
        assert got.state == "ask" and "run together" in got.why
        assert [c["ops"][0]["op"] for c in got.choices] == ["slide", "width"]


def test_a_very_large_change_of_width_is_asked_about(world):
    window = max(world["m"].of("window"), key=lambda e: e.long)
    got = meant(world, middle(window), "500 wide", "loop")
    assert got.ops[0]["width"] == 0.5 and got.sure < mean.SURE and "large change" in got.why


def test_an_order_for_a_new_window_is_no_new_name(world):
    """A line over a name with "give 750 window": no room is called that."""
    label = next(i for i in world["items"].values() if i.kind == "text" and "KITCHEN" in i.text)
    at = np.array(world["m"].to_plan(label.text_center()))
    ends = [(at - [0.5, 0]).tolist(), (at + [0.5, 0]).tolist()]
    got = meant(world, at, "give 750 window", "strike", ends)
    assert all(o["op"] != "write" for o in got.ops) and "line to the wall" in got.why
    named = meant(world, at, "Store", "strike", ends)
    assert named.ops[0]["op"] == "write" and named.ops[0]["text"] == "STORE"


def test_an_order_and_a_name_over_struck_words_are_asked_about(world):
    """The note of a neighbour and the new name were read as one."""
    label = next(i for i in world["items"].values() if i.kind == "text" and "KITCHEN" in i.text)
    at = np.array(world["m"].to_plan(label.text_center()))
    ends = [(at - [0.5, 0]).tolist(), (at + [0.5, 0]).tolist()]
    got = meant(world, at, "500 deeper Store", "strike", ends)
    assert got.state != "ready" or got.sure < mean.SURE


def test_of_two_walls_the_one_that_can_move_that_way(world):
    """In a corner the hand is near two walls. Only one of them can go up."""
    walls = world["m"].of("wall")
    flat_ = next(e for e in walls if abs(e.way[0]) > 0.9 and e.long > 2)
    side = min((e for e in walls if abs(e.way[1]) > 0.9 and e.long > 1),
               key=lambda e: e.shape.distance(flat_.shape))
    at = np.array(side.shape.intersection(flat_.shape.buffer(0.3)).centroid.coords[0])
    got = meant(world, at, "move wall 100 up", "arrow", [(at + [0.9, 0.9]).tolist(), at.tolist()])
    made = got.ops or [o for c in got.choices for o in c["ops"]]
    assert made and all(o["op"] == "move" and abs(world["m"].elements[o["id"]].way[0]) > 0.9
                        for o in made)


def test_a_mark_that_could_mean_its_neighbour_is_asked(monkeypatch):
    """The same mark a hand's breadth beside would take out another door: never in silence."""
    class Look:
        reach = 0.5
        m = SimpleNamespace(elements={})

    def once(one, look):
        x = np.mean([p[0] for p in one["parts"][0]["box"]])
        name = "D1" if x < 0 else "D2"
        return mean.Fix("ready", f"Delete {name}", [{"op": "delete", "id": name}])

    monkeypatch.setattr(mean, "_once", once)
    clear = mean.mean_of(group((-1.0, 0.0), kind="cross"), Look())
    assert clear.state == "ready" and clear.ops[0]["id"] == "D1"
    near = mean.mean_of(group((-0.04, 0.0), kind="cross"), Look())
    assert near.state == "ask" and [c["ops"][0]["id"] for c in near.choices] == ["D1", "D2"]


def test_a_name_beside_a_printed_one_is_its_new_name(world):
    """The line through the old name is thin and lies on print: it may not be found."""
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 0.3)
    name = next(i for i in world["items"].values() if i.text.strip() == "KITCHEN")
    x, y = world["m"].to_plan(name.text_center())
    got = look.instead("Pantry", mean._of([[x - 0.4, y - 0.7], [x + 0.4, y - 0.7],
                                          [x + 0.4, y - 0.4], [x - 0.4, y - 0.4]]))
    assert got.state == "ready" and got.sure < mean.SURE and "KITCHEN" in got.why
    assert got.ops[0]["item"] == name.id and got.ops[0]["text"] == "PANTRY"  # as the sheet writes
    for words in ("delete", "ok", "900 wide", "move the door to the left"):
        assert look.instead(words, mean._of([[x, y], [x + 1, y], [x + 1, y + 0.1]])) is None


def test_an_order_whose_arrow_was_lost_offers_what_is_near(world):
    door = between(world, "door", "KITCHEN")
    x, y = middle(door)
    close = meant(world, (x + 0.8, y + 0.5), "omit")
    assert close.state == "ask" and len(close.choices) <= 3
    assert [{"op": "delete", "id": door.id}] in [c["ops"] for c in close.choices]
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 0.3)
    far = look.nearest("omit", mean._of([[x + 1.2, y + 1.2], [x + 2, y + 1.2], [x + 2, y + 1.5]]))
    assert far.state == "ask" and 0 < len(far.choices) <= 3
    assert all(c["ops"][0]["op"] == "delete" for c in far.choices)


def test_a_line_that_only_runs_over_a_name_does_not_strike_it_out(world):
    label = next(i for i in world["items"].values() if i.kind == "text" and "KITCHEN" in i.text)
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 0.3)
    at, long = np.array(world["m"].to_plan(label.text_center())), look.long[label.id][0]
    a, b = at - [2.5 * long, 0], at + [1.5 * long, 0]
    part = {"kind": "strike", "sure": 1.0, "ends": [a.tolist(), b.tolist()],
            "box": [[a[0], a[1] - .1], [b[0], b[1] - .1], [b[0], b[1] + .1], [a[0], a[1] + .1]]}
    box = [[a[0] - 1, a[1] - .1], [a[0], a[1] - .1], [a[0], a[1] + .1], [a[0] - 1, a[1] + .1]]

    def read(text, part):
        return mean.mean_of({"parts": [part], "text": text, "read": 1.0, "box": box}, look)

    over = read("omit", part)
    assert over.state != "ready" or over.ops[0]["op"] != "erase"
    half = [(at - [long / 2, 0]).tolist(), (at + [long / 2, 0]).tolist()]
    name = read("Store", part | {"ends": half})
    assert name.ops[0]["op"] == "write" and name.ops[0]["item"] == label.id


def test_a_written_way_says_that_the_wall_moves(world):
    """The first word was not read, but ``up`` was."""
    wall = next(e for e in world["m"].of("wall") if abs(e.way[0]) > 0.9 and e.long > 2)
    at = np.add(middle(wall), 0)
    got = meant(world, at, "Wall 150 up", "arrow", [(at + [0.2, 1]).tolist(), at.tolist()])
    assert got.state != "ready" or got.sure <= 0.6 and got.ops[0]["op"] == "move"
    assert not any(c["ops"][0]["op"] == "thick" for c in got.choices)


def test_words_beside_a_door_are_about_the_door(world):
    door = between(world, "door", "KITCHEN")
    got = meant(world, middle(door), "move this door 200 right")
    assert got.ops[0]["op"] == "slide" and got.ops[0]["id"] == door.id


@pytest.mark.parametrize("words", ["make 200 deeper", "200 longer", "make 200 wider"])
def test_a_size_note_inside_a_room_is_about_that_room(world, words):
    label = next(i for i in world["items"].values() if i.kind == "text" and "PASSAGE" in i.text)
    got = meant(world, world["m"].to_plan(label.text_center()), words)
    assert got.state == "ask" and "PASSAGE" in got.why and len(got.choices) == 2
    assert all(c["ops"][0]["op"] == "room" for c in got.choices)


def test_new_name_typed_or_read(world):
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 0)
    label = next(i for i in world["items"].values() if i.kind == "text" and "KITCHEN" in i.text)
    at = world["m"].to_plan(label.text_center())
    assert look.room(at).name == "KITCHEN"
    ends = [[at[0] - 0.4, at[1]], [at[0] + 0.4, at[1]]]
    typed = meant(world, at, "Suryaben", kind="strike", ends=ends, r=0.2)
    assert typed.ops[0]["text"] == "SURYABEN" and typed.sure == 1  # in the style of the plan
    assert meant(world, at, "Suryaben", kind="strike", ends=ends, r=0.2, read=0.95).sure < mean.SURE
    assert meant(world, at, "Kitchen", kind="strike", ends=ends, r=0.2).state == "note"
    assert meant(world, at, "", kind="strike", ends=ends, r=0.2).sure < mean.SURE


def commented(w, turn=0):
    """The plan with comments as a PDF viewer keeps them."""
    d = pdfium.PdfDocument(w["pdf"])
    page = d[0]
    if turn:
        page.set_rotation(turn)
    per = w["m"].per

    def note(kind, box, words=""):
        a = raw.FPDFPage_CreateAnnot(page, kind)
        raw.FPDFAnnot_SetRect(a, raw.FS_RECTF(box[0], box[3], box[2], box[1]))
        if words:
            text = ctypes.create_string_buffer((words + "\0").encode("utf-16-le"))
            raw.FPDFAnnot_SetStringValue(a, b"Contents",
                                         ctypes.cast(text, ctypes.POINTER(raw.FPDF_WCHAR)))
        return a

    toilet, door = between(w, "window", "TOILET 2"), between(w, "door", "KITCHEN")
    x, y = w["m"].to_drawing(tuple(middle(toilet)))
    r = 0.5 * per
    for up in (1, -1):
        a = note(raw.FPDF_ANNOT_INK, (x - r - 2, y - r - 2, x + r + 2, y + r + 2))
        path = raw.FPDFPageObj_CreateNewPath(x - r, y - up * r)
        raw.FPDFPath_LineTo(path, x + r, y + up * r)
        raw.FPDFPageObj_SetStrokeColor(path, 220, 20, 20, 255)
        raw.FPDFPageObj_SetStrokeWidth(path, 1.6)
        raw.FPDFPath_SetDrawMode(path, 0, True)
        raw.FPDFAnnot_AppendObject(a, path)
        raw.FPDFPage_CloseAnnot(a)
    x, y = w["m"].to_drawing(tuple(middle(door)))
    raw.FPDFPage_CloseAnnot(note(raw.FPDF_ANNOT_TEXT, (x - 9, y - 9, x + 9, y + 9),
                                 "make this door 800 wide"))
    out = io.BytesIO()
    d.save(out)
    return out.getvalue(), toilet, door


@pytest.mark.parametrize("turn", [0, 90])
def test_comments_of_a_pdf_are_read_exactly(world, turn):
    data, toilet, door = commented(world, turn)
    got = source.load(data)
    assert got.only is not None and [t for _, t in got.texts] == ["make this door 800 wide"]
    found, fixes = asked(world, got.bgr, only=got.only, texts=got.texts)
    assert sorted(g.text for g in found.groups) == ["", "make this door 800 wide"]
    ops = [f.ops for f in fixes]
    assert [{"op": "delete", "id": toilet.id}] in ops
    assert any(o and o[0]["op"] == "width" and o[0]["id"] == door.id for o in ops)


def test_broken_files():
    for data in (b"", b"nothing", b"%PDF-1.4 broken"):
        with pytest.raises(Exception) as e:
            source.load(data)
        assert not isinstance(e.value, (IndexError, AttributeError, cv2.error))


# ---- the page's side --------------------------------------------------------


@pytest.fixture(scope="module")
def started(world):
    r = client.post("/api/edit/start", files={"drawing": ("d.json", json.dumps({
        "items": world["read"]["items"], "mm_per_unit": world["read"]["mm_per_unit"],
        "page_size": None, "box": None}))})
    assert r.status_code == 200, r.text
    s = r.json()
    return {"token": s["token"], "version": s["version"]}


def post(url, form, files=None):
    return client.post("/api/edit/marks" + url, data=form, files=files)


def test_from_the_print_to_the_changed_plan_and_the_report(world, started):
    im, toilet, _ = marked(world)
    jpg = cv2.imencode(".jpg", tilted(im))[1].tobytes()
    r = post("", started, {"file": ("print.jpg", jpg)})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["placed"]["sure"] and len(got["groups"]) == 2 and not got["picture"]
    r = post("/hold", started | {"groups": json.dumps(got["groups"])})
    fixes = r.json()["fixes"]
    assert [f["state"] for f in fixes] == ["ready", "ready"]
    steps = [op for f in fixes for op in f["ops"]]
    r = client.post("/api/edit/try", data=started | {"change": json.dumps(steps)})
    assert r.status_code == 200, r.text
    # A word put right by hand counts, not the first reading.
    wide = next(g for g in got["groups"] if g["text"])
    wide["text"] = "1200 wide"
    again = post("/hold", started | {"groups": json.dumps([wide])}).json()["fixes"][0]
    assert again["ops"][0]["width"] == pytest.approx(1.2)

    rows = [{"state": s, "text": g["text"], "read": "1500 wide" if g["text"] else "",
             "parts": [p["kind"] for p in g["parts"]], "changes": ["Delete it"] if s == "made"
             else [], "at": f["at"], "crop": g["crop"]}
            for g, f, s in zip(got["groups"], fixes, ("made", "open"))]
    rows.append({"state": "skipped", "text": "=1+1", "parts": [], "at": None})
    form = started | {"rows": json.dumps(rows), "name": "print.jpg"}
    word = post("/report", form | {"kind": "docx"})
    assert word.status_code == 200, word.text
    pack = zipfile.ZipFile(io.BytesIO(word.content))
    text = pack.read("word/document.xml").decode()
    ElementTree.fromstring(text)
    assert "Delete it" in text and "Still open" in text and "Left as it is" in text
    assert "first read as" in text and pack.testzip() is None
    pictures = [n for n in pack.namelist() if n.startswith("word/media/")]
    assert len(pictures) == 2 and all(cv2.imdecode(np.frombuffer(pack.read(n), np.uint8), 1)
                                      is not None for n in pictures)
    pdf = post("/report", form | {"kind": "pdf"})
    with pdfium.PdfDocument(pdf.content) as d:
        said = " ".join(p.get_textpage().get_text_range() for p in d)
    assert "Delete it" in said and "Still open" in said
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(post("/report", form | {"kind": "xlsx"}).content))
    cells = [c for s in book for row in s.iter_rows() for c in row if c.value is not None]
    assert any(c.value == 3 for c in cells) and not any(c.data_type == "f" for c in cells)


def test_a_picture_of_something_else_asks_for_corners(started):
    noise = np.random.default_rng(0).integers(0, 255, (900, 1200, 3), np.uint8)
    r = post("", started, {"file": ("a.png", cv2.imencode(".png", noise)[1].tobytes())})
    got = r.json()
    assert r.status_code == 200 and not (got["placed"] or {}).get("sure")
    assert got["picture"].startswith("data:image/jpeg") and got["notes"]
    shown = json.dumps([[[0.1, 0.1], [0, 7.5]], [[0.9, 0.1], [10, 7.5]], [[0.9, 0.9], [10, 0]]])
    r = post("", started | {"spots": shown},
             {"file": ("a.png", cv2.imencode(".png", noise)[1].tobytes())})
    assert r.status_code == 200 and r.json()["placed"] is None and r.json()["notes"]


@pytest.mark.parametrize("url, form", [
    ("/hold", {"groups": "[{}]"}), ("/hold", {"groups": "nonsense"}),
    ("/hold", {"groups": '[{"parts": [{"kind": "cross", "box": [[1e99, 0], [1, 1], [2, 2]]}]}]'}),
    ("/hold", {"groups": '[{"parts": [{"kind": "arrow", "box": [[0,0],[1,1],[2,2]]}]}]'}),
    ("/hold", {"groups": '[{"parts": [{"kind": "bomb", "box": [[0,0],[1,1],[2,2]]}]}]'}),
    ("/report", {"rows": "[]"}), ("/report", {"rows": '[{"state": "sure"}]'}),
    ("/report", {"rows": '[{"state": "made", "at": ["a", 1]}]'}),
])
def test_what_makes_no_sense_is_refused(started, url, form):
    assert post(url, started | form).status_code == 422


def test_an_older_state_of_the_plan_is_refused(started):
    old = started | {"version": started["version"] + 5}
    assert post("/hold", old | {"groups": "[]"}).status_code == 409


def test_only_real_pictures_go_into_the_report():
    good = cv2.imencode(".jpg", np.zeros((9, 9, 3), np.uint8))[1].tobytes()
    head = "data:image/jpeg;base64,"
    assert report.picture(head + base64.b64encode(good).decode())
    for bad in ("", "http://x/y.jpg", head + "!!!", head + base64.b64encode(b"<svg/>").decode()):
        assert report.picture(bad) == b""


def test_a_door_that_was_found_twice_is_one_door():
    from shapely.geometry import box

    from plan2cad.cad_export import Opening, _once

    def door(x, y, wide=0.9, kind="door"):
        return Opening(kind, box(x, y, x + wide, y + 0.115), wide)

    # On both faces of one wall, exactly on one another, and a slit beside the jamb.
    assert len(_once([door(0, 0), door(0.01, 0.12, 0.91)])) == 1
    assert len(_once([door(0, 0), door(0, 0)])) == 1
    assert [o.width for o in _once([door(0, 0), door(0.9, 0, 0.02)])] == [0.9]
    # Neighbours, the two sides of a duct, and a door within a glazed front stay.
    assert len(_once([door(0, 0), door(0.95, 0)])) == 2
    assert len(_once([door(0, 0), door(0, 0.6)])) == 2
    assert len(_once([door(0.5, 0, 0.8), door(0, 0, 2.4, "window")])) == 2


def test_an_arrow_that_ends_in_the_open_is_asked(world):
    """Its tip was misread or the hand was quick: the nearest thing is offered, not changed."""
    door = between(world, "door", "KITCHEN")
    x, y = middle(door)
    n = np.array([-door.way[1], door.way[0]])
    shape = max((n, -n), key=lambda v: door.shape.distance(mean.Point(x + v[0], y + v[1])))
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 1.0)
    on = (x, y)
    off = tuple(np.add(on, shape * 0.9))
    far = tuple(np.add(on, shape * 3.0))
    sure = mean.Fix("ready", "Delete the door", [{"op": "delete", "id": door.id}])
    hit = group(far, "delete", "arrow", [list(far), list(on)])
    assert mean._reached(hit, sure, look) is sure
    if look.away(off, door) > mean._FAR:
        got = mean._reached(group(far, "delete", "arrow", [list(far), list(off)]), sure, look)
        assert got.state == "ask" and got.choices[0]["ops"] == sure.ops or \
            got.ops == sure.ops and got.sure < mean.SURE and got.why


def test_what_lies_well_behind_is_no_rival(world):
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 1.0)
    assert not look.rival(0.03, 0.30)  # on the door, the next one three hand widths off
    assert look.rival(0.10, 0.21) and look.rival(0.0, 0.09)


@pytest.mark.parametrize("text, ask", [("900 window", True), ("window 900 wide", False)])
def test_a_size_and_a_window_beside_one_may_mean_a_new_one(world, text, ask):
    window = between(world, "window", "BED ROOM 2")
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 1.0)
    x, y = middle(window)
    tip = np.add((x, y), np.array(window.way) * (window.long / 2 + 0.2))
    n = np.array([-window.way[1], window.way[0]])
    fix = mean.Fix("ready", "Make it 900", [{"op": "width", "id": window.id, "width": 0.9}])
    got = mean._reached(group(tip + 3 * n, text, "arrow", [(tip + 3 * n).tolist(), tip.tolist()]),
                        fix, look)
    kinds = [c["ops"][0]["op"] for c in got.choices]
    assert ("add_opening" in kinds) == ask


def test_a_small_mark_is_shown_and_never_done(world):
    """Half a cross, of which the print hides the rest, was dropped without a word."""
    door = between(world, "door", "KITCHEN")
    got = meant(world, middle(door), kind="other", r=0.3)
    assert got.state == "ask" and not got.ops
    assert any(o["op"] == "delete" and o["id"] == door.id for c in got.choices for o in c["ops"])
    nothing = meant(world, (-40.0, -40.0), kind="other", r=0.3)
    assert nothing.state == "stuck" and "not recognised" in nothing.why


def _stroke_mark(draw, size=400):
    return _drawn(size, draw)


def test_a_short_stroke_without_words_stays_a_mark():
    short = _stroke_mark(lambda m: cv2.line(m, (100, 100), (100, 140), 1, 5))
    assert short.kind == "line"
    got = find._together([], [short], 60.0, lambda s: False)
    assert [(s.kind, note) for parts, note in got for s in parts] == [("other", None)]
    dot = _stroke_mark(lambda m: cv2.line(m, (100, 100), (100, 108), 1, 5))
    assert find._together([], [dot], 60.0, lambda s: False) == []


def _word(text, at, wide, high=44):
    return find.words.Word(text, 0.95, at, wide, high)


def test_a_short_arrow_below_its_word_is_a_pointer_and_a_one_is_not():
    arrow = _stroke_mark(lambda m: _arrow(m, (100, 130), (100, 190)))
    word = _word("move 450 up", (160, 95), 220)
    assert find._pointers([arrow], [word], 44.0) == {id(arrow)}
    one = _stroke_mark(lambda m: cv2.line(m, (290, 75), (290, 115), 1, 5))  # the 1 of "up 1"
    assert find._pointers([one], [word], 44.0) == set()


def test_two_short_arrows_that_touch_are_two():
    def both(m):
        _arrow(m, (60, 60), (130, 130))
        _arrow(m, (60, 214), (130, 144))

    one = ink.Mark("other", *(lambda s: (s.box, s.ink))(_stroke_mark(both)), 0.3)
    got = find._apart([one], [_word("omit", (40, 30), 80), _word("door", (40, 250), 80)])
    assert sorted(s.kind for s in got if s.size > 60) == ["arrow", "arrow"]


def test_the_tip_of_a_headed_line_is_its_point():
    s = _stroke_mark(lambda m: _arrow(m, (200, 300), (200, 100)))
    line = ink.Mark("line", s.box, s.ink, 0.5, [(200.0, 299.0), (188.0, 123.0)])  # a barb
    got = ink._headed(line, 0.9)
    assert got.kind == "arrow" and math.dist(got.ends[1], (200, 100)) < 6
    assert math.dist(got.ends[0], (200, 300)) < 6


@pytest.mark.parametrize("rows, want", [
    (["move wall 450 mm left", "push 600 down"], ["move wall 450 mm left", "push 600 down"]),
    (["1800 wide", "remove", "new door 900"], ["1800 wide", "remove", "new door 900"]),
    (["move wall 450", "mm left"], ["move wall 450 mm left"]),  # one order on two lines
    (["make the kitchen", "300 wide"], ["make the kitchen 300 wide"]),
])
def test_two_whole_orders_below_each_other_are_two_notes(rows, want):
    lines = [_word(t, (200, 50 + 50 * n), 300) for n, t in enumerate(rows)]
    note = find.Note(lines, find._around([find._word_box(w) for w in lines]), 44.0, 0.9)
    got = find._separate(note)
    assert [n.text for n in got] == want
    if len(got) > 1:  # each one keeps to its own place, so that its arrow finds it
        assert got[0].box[3] < got[1].box[3] and got[0].box[1] < got[1].box[1]


def test_whole_orders_on_one_line_are_notes_of_their_own():
    left, right = _word("150 up", (100, 50), 150), _word("200 right", (320, 50), 200)
    assert find._pieces([right, left], 44.0) == [[left], [right]]
    close = _word("200 right", (280, 50), 200)
    assert find._pieces([left, close], 44.0) == []

    def split(*said):  # the words between the gaps; joined ones read as they stand
        n = len(said)
        runs = {(i, j): (" ".join(said[i:j]), 0.9, "") for i in range(n)
                for j in range(i + 1, n + 1) if j - i < n}
        return [" ".join(said[i:j]) for i, j in find._split([[]] * n, runs)]

    assert split("150 up", "200 right") == ["150 up", "200 right"]
    assert split("150", "200 right") == []
    assert split("Den", "150 up", "shift wall", "300 right") == [
        "Den 150 up", "shift wall 300 right"]  # the first word is misread
    assert split("d e", "150 up", "make 1800") == ["d e", "150 up", "make 1800"]
    assert split("make", "Study") == [] and split("new", "door 900") == []


def test_a_long_line_of_two_orders_is_cut_between_them():
    page = np.full((90, 900), 255, np.uint8)
    for x, text in ((20, "150 up"), (230, "shift wall 300 right")):
        cv2.putText(page, text, (x, 60), 0, 1.3, 0, 4)
    line = _word("", (450, 45), 880, 60)
    got = find._cut_line(page, line, "150 up shift wall 300 right")
    assert len(got) == 2
    edge = find._word_box(got[0][0])[2], find._word_box(got[1][0])[0]
    assert 130 < edge[0] < edge[1] < 240
    assert find._cut_line(page, line, "make it nice please") == []


def test_a_gate_has_no_swing_that_claims_half_a_room(world):
    door = between(world, "door", "KITCHEN")
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 1.0)
    x, y = middle(door)
    n = np.array([-door.way[1], door.way[0]]) * 0.3
    assert look._leaves(mean.Point(x + n[0], y + n[1]))[0].id == door.id
    gate = SimpleNamespace(**{k: getattr(door, k) for k in ("a", "b", "way", "id")}, long=2.7)
    look.m = SimpleNamespace(of=lambda *k: [gate])
    assert look._leaves(mean.Point(x + n[0], y + n[1])) == []


def test_this_is_a_store_and_not_fifteen(world):
    assert find.tidy("this 15 Store") == "this is Store"
    assert find.tidy("shift 15 left") == "shift 15 left"
    alone = meant(world, middle(between(world, "door", "KITCHEN")), "2")
    assert alone.state == "stuck"  # a question mark read as a figure offers nothing


def test_a_name_keeps_its_first_letters(world):
    for text, name in (("Toilet", "Toilet"), ("Atrium", "Atrium"), ("make it a Store", "Store"),
                       ("this is Bath", "Bath"), ("call it Theatre", "Theatre"),
                       ("should be Office", "Office"), ("change to Study", "Study")):
        assert mean._TO.match(text)[1] == name


def test_a_figure_that_makes_no_door_is_not_dropped_in_silence(world):
    at = middle(max(world["m"].of("wall"), key=lambda e: e.long))
    lost = meant(world, at, "new door 7", "arrow", [[at[0], at[1] - 1], at])
    assert lost.state == "ready" and lost.sure < mean.SURE and "7" in lost.why, lost
    whole = meant(world, at, "new door 750")
    assert whole.state != "ready" or not whole.why.startswith("“")


def test_a_question_to_somebody_changes_nothing(world):
    at = middle(between(world, "door", "KITCHEN"))
    for text in ("why ?", "see me", "see m e", "pls see me", "discuss"):
        assert meant(world, at, text).state == "note"


def test_twelve_hundred_metres_are_millimetres(world):
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 0.0)
    assert look.small("1200 m wide") == "1200 mm wide"
    assert look.small("1.5 m") == "1.5 m"
    assert look.small("5 m") == "5 m"


def test_a_badly_read_name_is_offered_as_the_name_it_looks_like(world):
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 0.0)
    room = next(r for r in look.r.rooms if "KITCHEN" in r.name.upper())
    got = meant(world, list(room.shape.representative_point().coords[0]), "this is lbravy")
    assert got.state == "ask" and "Library" in got.choices[0]["text"], got


def test_an_order_with_an_arrow_is_no_new_name(world):
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 0.3)
    name, at = next((i, c) for i, c in look.words if "KITCHEN" in i.text.upper())
    wall = min((e for e in world["m"].of("wall") if abs(e.way[1]) > 0.9 and e.long > 2),
               key=lambda e: e.shape.distance(at))
    tip = middle(wall)
    wide, high = look.long[name.id]
    box = [[at.x - wide / 2, at.y - high / 2], [at.x + wide / 2, at.y - high / 2],
           [at.x + wide / 2, at.y + high / 2], [at.x - wide / 2, at.y + high / 2]]
    strike = {"kind": "strike", "sure": 0.9, "box": box,
              "ends": [[at.x - wide / 2, at.y], [at.x + wide / 2, at.y]]}
    arrow = {"kind": "arrow", "sure": 0.9, "box": box, "ends": [[at.x, at.y], tip]}
    for text in ("150 left", "move 150 left"):
        one = {"parts": [arrow, strike], "text": text, "read": 0.9, "box": box, "high": 0.2}
        got = mean.every([one], world["m"], world["rooms"], world["items"], False, 0.3)[0]
        every = [*got.ops, *(o for c in got.choices for o in c["ops"])]
        assert every and all(o["op"] not in ("write", "erase") for o in every), got


def test_an_odd_size_read_by_the_machine_is_asked(world):
    door = between(world, "door", "KITCHEN")
    at = middle(door)
    arrow = {"kind": "arrow", "ends": [[at[0], at[1] - 1.5], at]}
    wide = round(door.long * 1000)
    for text, right in (("make 730 wide", "750"), ("make 810 wide", "800")):
        got = meant(world, at, text, read=0.9, **arrow)
        assert got.state == "ask" and any(right in c["text"] for c in got.choices), (wide, got)
        assert text.split()[1] in got.choices[0]["text"]  # what was read stays the first choice
        typed = meant(world, at, text, read=1, **arrow)
        assert typed.state != "ask"  # typed by hand it is as it is
    plain = meant(world, at, "make 750 wide", read=0.9, **arrow)
    assert plain.state == "ready"


def test_a_wall_that_is_only_pointed_at_does_not_go_by_itself(world):
    wall = max((e for e in world["m"].of("wall") if e.thick < 0.2), key=lambda e: e.long)
    at = middle(wall)
    got = meant(world, at, "omit", "arrow", [[at[0] - 1.2, at[1] + 0.3], at], read=0.95)
    assert got.state != "ready" or got.sure < mean.SURE


def test_take_alone_is_take_out():
    assert find.tidy("take") == "take out"
    assert find.tidy("take out") == "take out"


def test_a_word_in_place_of_a_figure_is_looked_at(world):
    look = mean._Look(world["m"], world["rooms"], world["items"], False, 0.3)
    size, at = next((i, c) for i, c in look.words if re.fullmatch(r"[\d.,]+", i.text.strip()))
    got = look.rewrite(size, "of", (at.x, at.y))
    assert got.state != "ready" or got.sure < mean.SURE


def _note(text, at, wide, high=44):
    w = _word(text, at, wide, high)
    return find.Note([w], find._word_box(w), high, 0.95)


def _a_cross_at(x, y, half=14):
    return _stroke_mark(lambda m: (cv2.line(m, (x - half, y - half), (x + half, y + half), 1, 5),
                                   cv2.line(m, (x + half, y - half), (x - half, y + half), 1, 5)))


@pytest.mark.parametrize("text, joined", [
    ("make Study", False), ("Guest Room", False), ("omit", True), ("900 wide", True)])
def test_a_cross_keeps_to_itself_beside_the_name_of_a_room(text, joined):
    mark, note = _a_cross_at(60, 100), _note(text, (200, 100), 200)
    got = find._together([note], [mark], 44.0, lambda s: False)
    assert sorted(len(parts) * 2 + (said is not None) for parts, said in got) == (
        [3] if joined else [1, 2])
    over_print = find._together([note], [mark], 44.0, lambda s: True)  # a name that is crossed out
    assert len(over_print) == 1


def test_a_remark_is_no_new_name_for_struck_words():
    strike = _stroke_mark(lambda m: cv2.line(m, (40, 100), (140, 100), 1, 5))
    strike.kind = "strike"
    got = find._together([_note("ok", (190, 100), 50)], [strike], 44.0, lambda s: True)
    assert len(got) == 2


def test_two_arrows_tip_to_tip_belong_to_two_notes():
    """One stroke of ink with a note at both of its ends."""
    def both(m):
        _arrow(m, (110, 200), (296, 200))
        _arrow(m, (490, 206), (304, 206))

    one = _stroke_mark(both, 600)
    one.kind, one.ends = "arrow", [(110.0, 200.0), (490.0, 206.0)]
    notes = [_note("omit", (60, 200), 80), _note("shift 150 right", (590, 206), 180)]
    got = find._together(notes, [one], 44.0, lambda s: False)
    assert len(got) == 2 and all(note is not None and len(parts) == 1 for parts, note in got)
    for parts, note in got:
        tail, tip = parts[0].ends
        assert abs(tip[0] - 300) < 30 and find._far(note.box, tail) < 30
    plain = _stroke_mark(lambda m: cv2.line(m, (110, 200), (490, 206), 1, 5), 600)
    got = find._together(notes, [plain], 44.0, lambda s: False)
    assert sum(len(parts) for parts, _ in got) == 1  # no heads: one stroke


def test_a_pointer_cut_by_a_printed_line_is_one():
    word = _word("make 1500", (200, 60), 200)
    a = _stroke_mark(lambda m: cv2.line(m, (200, 90), (225, 115), 1, 5))
    b = _stroke_mark(lambda m: cv2.line(m, (232, 122), (340, 230), 1, 5))
    got = find._joined([a, b], [word])
    assert len(got) == 1 and got[0].size > 190
    far = _stroke_mark(lambda m: cv2.line(m, (270, 160), (378, 268), 1, 5))
    assert len(find._joined([a, far], [word])) == 2


def test_a_word_that_touches_its_arrow_is_cut_free():
    def ink_(m):
        _arrow(m, (230, 92), (330, 330))
        cv2.putText(m, "1000", (160, 80), 0, 1.3, 1, 5)
        cv2.line(m, (222, 76), (230, 92), 1, 5)
    s = _stroke_mark(ink_)
    s.kind, s.sure = "arrow", 0.97
    got = find._cut_free([s], [_word("door 1000", (165, 64), 200, 52)])
    arrows = [p for p in got if p.kind in ("arrow", "line") and p.size > 150]
    assert len(arrows) == 1 and arrows[0].box[1] > 70
    assert sum(p.box[3] <= 100 and p.kind != "arrow" for p in got) >= 3  # the figures
    apart = _stroke_mark(lambda m: _arrow(m, (230, 86), (330, 330)))  # only begins in the word
    assert find._cut_free([apart], [_word("door 1000", (165, 64), 200, 52)]) == [apart]


def test_a_cross_beside_a_stroke_is_not_the_word_x1():
    cross_ = _a_cross_at(60, 100, 20)
    line = _stroke_mark(lambda m: cv2.line(m, (100, 70), (104, 128), 1, 5))
    assert find._a_cross(_word("x1", (72, 100), 75, 60), [cross_, line])
    assert not find._a_cross(_word("x12", (72, 100), 75, 60), [cross_, line])
    assert not find._a_cross(_word("x1", (300, 300), 75, 60), [cross_, line])


def test_a_clear_short_stroke_beside_another_mark_is_not_dropped():
    cross_ = _a_cross_at(60, 100, 20)
    line = _stroke_mark(lambda m: cv2.line(m, (92, 70), (96, 120), 1, 5))
    assert line.kind == "line" and line.sure > 0.8
    got = find._together([], [cross_, line], 60.0, lambda s: False)
    assert sorted(p.kind for parts, _ in got for p in parts) == ["cross", "other"]


def test_a_note_below_another_is_its_own_even_if_badly_read():
    lines = [_word("shift 200 up", (200, 50), 250), _word("more wall 10 mm right", (260, 100), 400)]
    note = find.Note(lines, find._around([find._word_box(w) for w in lines]), 44.0, 0.9)
    assert [n.text for n in find._separate(note)] == ["shift 200 up", "more wall 10 mm right"]


def test_a_move_of_ten_millimetres_is_not_believed(world):
    wall = max((e for e in world["m"].of("wall") if e.thick < 0.2), key=lambda e: e.long)
    at = middle(wall)
    way = "right" if abs(wall.way[1]) > 0.9 else "up"
    arrow = {"kind": "arrow", "ends": [[at[0] - 1.5, at[1] - 1.5], at]}
    got = meant(world, at, f"move wall 10 mm {way}", read=0.9, **arrow)
    assert got.state != "ready" and not got.ops


@pytest.mark.parametrize("print_between", [True, False])
def test_a_head_cut_off_its_shaft_by_a_printed_wall_belongs_to_it(print_between):
    m = np.zeros((600, 400), np.uint8)
    cv2.line(m, (200, 272), (204, 500), 1, 9)
    for x in (160, 240):
        cv2.line(m, (x, 240), (200, 196), 1, 9)
    under = np.zeros_like(m, float)
    if print_between:
        under[100:274, 190:212] = 1
    shapes = [ink.shape_of(*p) for p in ink.pieces(m, 5, np.zeros_like(m), 9)]
    got = ink.lengthened(shapes, under, 90)
    if print_between:
        assert [s.kind for s in got] == ["arrow"]
        assert np.hypot(*(np.array(got[0].ends[1]) - (200, 196))) < 15  # the tip, not the tail
    else:
        assert len(got) == 2  # nothing of the print lies between them


def test_a_move_beside_two_openings_is_not_done_at_once(world):
    """Nothing says which of them is meant, also where one of them could not go that way."""
    from shapely.ops import nearest_points

    openings = world["m"].of("door", "window")
    pairs = sorted(((a.shape.distance(b.shape), a.id, a, b) for a in openings for b in openings
                    if a.id != b.id and a.kind == b.kind and a.shape.distance(b.shape) > 0.3),
                   key=lambda p: p[:2])
    seen = 0
    for d, _, a, b in pairs[:12]:
        look = mean._Look(world["m"], world["rooms"], world["items"], False, 3 * d)
        p, q = (np.array(x.coords[0]) for x in nearest_points(a.shape, b.shape))
        tip = p + 0.3 * (q - p)  # 0.1 of the writing from the one, 0.23 from the other
        for way in ("up", "down", "left", "right"):
            fix = look.about(a, f"move 50 {way}", look._on(a, tip), "")
            if fix.state != "ready":
                continue
            fix.sure, before = 0.95, list(fix.ops)
            g = group(tip + (0, 3), f"move 50 {way}", "arrow", [(tip + (0, 3)).tolist(),
                                                                tip.tolist()])
            got = mean._reached(g, fix, look)
            other = look.about(b, f"move 50 {way}", look._on(b, tip), "")
            near, next_ = look.away(tip, a), look.away(tip, b)
            if other.state not in ("ready", "stuck") or near <= 0.08 * look.reach or \
                    not near < next_ <= near + 0.3 * look.reach:
                continue
            seen += 1
            assert got.state == "ask" or got.ops == before and got.sure < mean.SURE and got.why
    assert seen
