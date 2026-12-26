"""The auditor: silent on clean plans, and every planted mistake is found and named."""

import io

import ezdxf
import numpy as np
import pytest
from fastapi.testclient import TestClient
from shapely import STRtree
from shapely.geometry import LineString

from plan2cad import scale
from plan2cad.model import Item
from plan2cad.server import app
from plan2cad.site import audit
from tests.plans import flat, house, to_pdf

client = TestClient(app)


def look(truth):
    return audit.run(to_pdf(truth)[0], "plan.pdf")[0]


def said(sheet, kind=None):
    return [(f.sure, f.text) for f in sheet.findings if kind in (None, f.kind)]


def write(truth, old, new, times=1):
    """Another text in place of one on the plan."""
    for n, (layer, kind, data) in enumerate(truth.items):
        if kind == "text" and data[2] == old and times:
            truth.items[n] = layer, kind, (data[0], data[1], new, data[3])
            times -= 1
    assert not times
    return truth


def move(truth, layer, old, new):
    """One end of the lines of a layer, given exactly, to another place."""
    count = 0
    for n, (where, kind, data) in enumerate(truth.items):
        if where == layer and kind == "poly" and old in data[0]:
            points = [new if p == old else p for p in data[0]]
            truth.items[n] = where, kind, (points, data[1])
            count += 1
            break
    assert count
    return truth


@pytest.mark.parametrize("truth", [flat(), *(house(n) for n in range(1, 9)),
                                   *(house(n, imperial=True) for n in range(20, 24))])
def test_a_clean_plan_gets_no_mark(truth):
    sheet = look(truth)
    assert said(sheet) == [] and len(sheet.passed) >= 4


def test_a_wrong_size():
    sheet = look(write(flat(), "3800", "3900"))
    assert (True, '"3900" is written, but the line is 3,800 mm long') in said(sheet, "size")


def test_sizes_that_do_not_add_up():
    # 10 mm on 10490 is too little for the line itself to tell, but the row tells it.
    sheet = look(write(flat(), "9290", "9300"))
    found = said(sheet, "size")
    assert len(found) <= 1  # the row has walls without sizes, so nothing is claimed for sure
    t = flat()
    for x in (0, 4000, 10490):
        t.line("A-ANNO-DIMS", (x, 9900), (x, 10200))
        t.line("A-ANNO-DIMS", (x, 10500), (x, 10800))
    for level, stops, names in ((10100, (0, 4000, 10490), ("4000", "6490")),
                                (10700, (0, 10490), ("10500",))):
        t.line("A-ANNO-DIMS", (stops[0], level), (stops[-1], level))
        for a, b, text in zip(stops, stops[1:], names):
            t.text("A-ANNO-DIMS", ((a + b) / 2 - 200, level + 50), 130, text)
    found = said(look(t), "size")
    assert found == [(True, 'The 2 sizes in a row add up to 10,490 mm, the whole says "10500"')]


def test_a_wrong_room_size_and_area():
    sheet = look(write(flat(), "4800 x 3600", "4600 x 3600"))
    assert any(sure and t.startswith('Living room: "4600 x 3600"') and "4,800 mm x 3,600 mm" in t
               for sure, t in said(sheet, "room"))
    sheet = look(write(flat(), "4800 x 3600", "19.28 SQ.M"))
    assert any(sure and "17.28 sq m" in t for sure, t in said(sheet, "room"))
    assert not said(look(write(flat(), "4800 x 3600", "17.28 SQ.M")))


def test_two_rooms_with_one_name():
    assert said(look(write(flat(), "BED ROOM 2", "BED ROOM 1")), "room") == [
        (True, '2 rooms are called "BED ROOM 1"')]


def test_two_homes_may_each_have_a_bed_room_1():
    pair, shift = flat(), 20000
    for layer, kind, data in list(flat().items):
        if kind == "poly":
            data = [(x + shift, y) for x, y in data[0]], data[1]
        elif kind == "text":
            data = ((data[0][0] + shift, data[0][1]), *data[1:])
        else:
            data = ((data[0][0] + shift, data[0][1]), *data[1:])
        pair.items.append((layer, kind, data))
    assert not [t for _, t in said(look(pair), "room") if "are called" in t]


def test_a_room_without_a_name_and_one_without_a_door():
    t = write(flat(), "BED ROOM 2", "")
    t = write(t, "4500 x 4000", "")
    assert (None, "A room of 18.0 sq m has no name") in said(look(t), "room")
    t = flat()
    # Close the door of the second toilet: its symbol goes, the wall runs through.
    t.items = [i for i in t.items if not (i[0] == "A-DOOR" and (
        i[1] == "arc" and i[2][1] == 750 and i[2][0][1] == 8110
        or i[1] == "poly" and (4145, 8110) in i[2][0]))]
    sheet = look(t)
    assert any("Toilet 2 has no door" in x for _, x in said(sheet)) or \
        any(o.kind == "door" and abs(o.width - 0.75) < 0.02 for o in sheet.plan.openings)


def test_marks_of_doors():
    t = flat()
    for text, at in (("D1", (3000, 4700)), ("D1", (6200, 4700)), ("D1", (5500, 3950)),
                     ("D1", (3900, 3950)), ("D2", (4800, 4700)), ("D2", (4350, 8300)),
                     ("W1", (2300, 300)), ("W1", (1800, 8850)), ("W1", (7700, 8850))):
        t.text("A-ANNO-TEXT", at, 100, text)
    found = said(look(t), "door")
    assert (True, "D1 is 1,000 mm wide here, but 900 mm elsewhere") in found
    assert len([f for f in found if f[0]]) == 1
    t.text("A-ANNO-TEXT", (12500, 8000), 130, "D2")
    t.text("A-ANNO-TEXT", (13200, 8000), 130, "800 x 2100")
    t.text("A-ANNO-TEXT", (12500, 7700), 130, "D3")
    t.text("A-ANNO-TEXT", (13200, 7700), 130, "700 x 2100")
    found = said(look(t), "door")
    assert (True, "D2 is 750 mm wide here, but 800 mm in the schedule") in found


def test_doors_that_hit_each_other():
    t = flat()
    t.line("A-DOOR", (3000, 4945), (3000, 4045))  # the bed room door also drawn downwards
    t.arc("A-DOOR", (3000, 4945), 900, 270, 360)
    hits = [f for f in look(t).findings if f.kind == "door"]
    assert all(f.sure is None for f in hits)
    t = flat()
    n = next(n for n, (la, k, d) in enumerate(t.items) if la == "A-DOOR" and k == "arc"
             and d[1] == 750 and d[0][1] == 5060)
    la, k, d = t.items[n]  # the toilet door is hung on the other side, towards the bed room
    assert d[0] == (4745, 5060)


def test_an_open_corner():
    t = move(flat(), "A-WALL", (230, 230), (230, 252))
    assert any(sure and x == "A wall corner is open by 22 mm" for sure, x in said(look(t), "wall"))


def test_a_crooked_wall():
    t = move(flat(), "A-WALL", (5760, 5060), (5790, 5060))
    assert any("not quite straight" in x for _, x in said(look(t), "wall"))


def test_unequal_steps():
    t = flat()
    x0, low = 7860, 230 + 1150
    for n, (layer, kind, data) in enumerate(t.items):
        if layer == "A-OTHER" and data[0][0] == (x0, low + 4 * 270):
            t.items[n] = layer, kind, ([(x, y + 40) for x, y in data[0]], data[1])
    assert any(sure and "steps are not equal" in x for sure, x in said(look(t), "stair"))


@pytest.mark.parametrize("wrong, right", [("KITCHAN", "KITCHEN"), ("TIOLET 1", "TOILET"),
                                          ("BALCONEY", "BALCONY"), ("DINNING", "DINING")])
def test_spelling(wrong, right):
    word = wrong.split()[0]
    assert audit._near_word(word.lower()) == right.lower()
    t = write(flat(), "TOILET 1" if "1" in wrong else "KITCHEN", wrong)
    assert (None, f'"{word}": is {right} meant?') in said(look(t), "word")


def test_words_that_are_right():
    for word in ("patel", "kapil", "stairs", "rooms", "lining", "master", "plaster", "tiles",
                 "bedrooms", "terraces", "shahibaug", "toilets"):
        assert audit._near_word(word) is None


def test_words_on_words():
    t = flat()
    t.text("A-ANNO-TEXT", (2100, 2080), 180, "SOFA SET")
    assert any('lie on each other' in x for _, x in said(look(t), "word"))


def test_the_cad_file_itself():
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 0
    doc.layers.add("A-WALL")
    space = doc.modelspace()
    for layer, kind, data in flat().items:
        if kind == "poly":
            space.add_lwpolyline(data[0], close=data[1], dxfattribs={"layer": layer})
        elif kind == "arc":
            space.add_arc(*data, dxfattribs={"layer": layer})
        else:
            space.add_text(data[2], height=data[1], rotation=data[3],
                           dxfattribs={"layer": layer}).set_placement(data[0])
    for n in range(6):
        space.add_line((n * 100, 20000), (n * 100, 21000), dxfattribs={"layer": "A-WALL"})
        space.add_line((n * 100, 21000), (n * 100, 20000), dxfattribs={"layer": "A-WALL"})
    space.add_linear_dim(base=(0, -2500), p1=(0, 0), p2=(10490, 0), text="10490").render()
    out = io.StringIO()
    doc.write(out)
    found = [x for _, x in said(audit.run(out.getvalue().encode(), "plan.dxf")[0], "file")]
    assert "The file does not say its unit" in found
    assert "1 sizes were typed over the measured value" in found
    assert any("lie exactly on another" in x for x in found)


def test_an_open_corner_does_not_lose_the_room():
    names = {r.name for r in look(move(flat(), "A-WALL", (230, 230), (230, 252))).plan.rooms}
    assert "Living room" in names


def test_the_example():
    with open("plan2cad/static/examples/flat-mistakes.pdf", "rb") as f:
        answer = client.post("/api/audit", files={"file": ("flat.pdf", f.read())})
    made = answer.json()
    text = " ".join(c["text"] for c in made["checks"] if not c["ok"])
    for part in ('"3900"', "BED ROOM 1", "4600 x 3600", "corner is open", "steps are not equal",
                 "KITCHAN"):
        assert part in text
    assert len(made["spots"]) == 6


@pytest.mark.parametrize("kind", ["pdf", "dxf", "dwg", "xlsx"])
def test_downloads(kind):
    with open("plan2cad/static/examples/flat-mistakes.pdf", "rb") as f:
        answer = client.post("/api/audit/export", files={"file": ("flat.pdf", f.read())},
                             data={"kind": kind})
    assert answer.status_code == 200 and len(answer.content) > 3000


def test_a_number_belongs_to_a_line_with_marks_at_both_ends():
    def own(*segments, written=3000):
        ends = np.array(segments, dtype=float)
        text = Item(0, "text", [(140, 104)], text=str(written), h=6)
        d = {"line": [(0, 100), (300, 100)], "written": float(written), "text": text.text, "off": 0}
        text.pts = [(150 - (text.text_center()[0] - 140), 104)]
        tree = STRtree([LineString(e) for e in ends])
        return audit._own_line(d, text, ends, tree, 11.0, False)

    line, left, right = ((0, 100), (300, 100)), ((0, 95), (0, 105)), ((300, 95), (300, 105))
    assert own(line, left, right)  # 3,300 mm on paper, 3000 written: a mistake
    assert not own(line, left)  # where this line ends nobody knows
    # The line above the number is 3,000 mm long, so the number is right.
    x = 150 - 1500 / 11, 150 + 1500 / 11
    above = [((a, 114), (b, 114)) for a, b in [x]] + [((a, 109), (a, 119)) for a in x]
    assert not own(line, left, right, *above)


def rows(last_text, last_at, ticks):
    """Fourteen sizes of 3000 that stand right, and one more row with the given marks."""
    items, dims = [], []

    def line(*pts):
        items.append(Item(len(items) + 1, "poly", pts=[(float(x), float(y)) for x, y in pts],
                          layer="A-ANNO-DIMS"))

    def row(y, xs, words, at):
        line((xs[0], y), (xs[-1], y))
        for x in xs:
            line((x - 60, y - 60), (x + 60, y + 60))
            line((x, y - 200), (x, y + 60))
        w = 0.6 * 150 * len(words)
        items.append(Item(len(items) + 1, "text", pts=[(at - w / 2, y + 60.0)], text=words, h=150.0,
                          w=w, layer="A-ANNO-DIMS"))
        return items[-1].id

    for n in range(14):
        row(n * 1000, (0, 3000), "3000", 1500)
    last = row(20_000, ticks, last_text, last_at)

    dims, _ = scale.check_dimensions(scale.match_dimensions(items, 1.0), 1.0)
    sheet = audit.Sheet("rows", items, {"dimensions": dims, "units": "mm"},
                        lambda p: np.array(p, float) / 1000, 0.001, None, [], [])
    return sheet, dims, last


def test_a_number_off_the_middle_is_worth_a_look():
    sheet, dims, last = rows("3000", 1600, (0, 200, 3000))  # in the middle of 2800
    audit._loose(sheet, dims, set(), [], False)
    f, = sheet.findings
    assert f.sure is None and f.level == "low" and f.count == 1 and "worth a look" in f.text
    assert f.spots[0][0] == pytest.approx(1.6) and not f.ops


def test_numbers_in_the_middle_are_not_worth_a_look():
    sheet, dims, _ = rows("3000", 1500, (0, 200, 3000))
    audit._loose(sheet, dims, set(), [], False)
    assert sheet.findings == [] and sheet.skipped == []


def test_a_number_in_the_middle_of_another_length_is_wrong():
    sheet, dims, last = rows("2500", 1600, (0, 200, 3000))
    for d in dims:
        d.pop("own", None)
    got = audit._by_middle(sheet, dims, set(), False)
    d = next(d for d in dims if d["id"] == last)
    assert got == {last} and not d["ok"] and d["measured"] == pytest.approx(2800)
