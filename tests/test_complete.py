"""Is a set of drawings complete? Sheets are made here, with and without what the rules want."""

import io
from pathlib import Path

import ezdxf
import pytest
import shapely
from fastapi.testclient import TestClient

from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site import complete
from plan2cad.site.complete import Sheet, Word
from plan2cad.site.drawing import text_width

client = TestClient(app)
SET = Path("plan2cad/static/examples/approval-set.pdf")


def sheet(*texts, high=5.0, name="a.pdf", size=(420, 594)) -> Sheet:
    """Words one below the other; (text, height) for another height."""
    words = []
    for n, t in enumerate(texts):
        t, h = t if isinstance(t, tuple) else (t, high)
        words.append(Word(t, 0, -100 * n, h, 0.6 * h * len(t)))
    return Sheet(name, 0, words, size)


def kinds(*texts):
    return [(t.kind, t.floors) for t in complete.titles([sheet(*texts)])]


def line(report, want):
    return next(x for x in report.lines if x.want.startswith(want))


@pytest.mark.parametrize("text, floors", [
    ("FIRST FLOOR PLAN", ("1",)), ("TYPICAL - 2, 3& 4 FLOOR PLAN", ("2", "3", "4")),
    ("TYPICAL - 1- 4 FLOOR PLAN", ("1", "2", "3", "4")), ("3RD FLOOR PLAN SCALE 1:100", ("3",)),
    ("TYPICAL FLOOR PLAN (1ST TO 3RD)", ("1", "2", "3")), ("MEZZANINE @ THIRD FLOOR PLAN",
                                                           ("mezzanine", "3")),
    ("SECOND, THIRD AND FOURTH FLOOR PLAN", ("2", "3", "4")), ("TERRACE PLAN", ("terrace",)),
    ("BLOCK 2 FIRST FLOOR PLAN", ("1",)), ("%%uGROUND FLOOR PLAN", ("0",)),
    ("PROPOSED BASEMENT FLOOR PLAN", ("basement",)), ("TWELFTH FLOOR PLAN", ("12",)),
    ("TYPICAL FLOOR PLAN", ())])
def test_which_floors_a_plan_shows(text, floors):
    assert kinds(text) == [("floor", floors)]


@pytest.mark.parametrize("text, kind", [
    ("SITE PLAN", "site"), ("Site Plan (Scale - 1:200)", "site"), ("LAYOUT PLAN", "site"),
    ("KEY PLAN (NTS)", "key"), ("KEYPLAN", "key"), ("SITE LOCATION PLAN", "location"),
    ("FRONT ELEVATION", "elevation"), ("SOUTH EAST ELEVATION", "elevation"),
    ("SECTION A-A", "section"), ("SECTION ON 'BB'", "section"), ("CROSS SECTION X-X", "section"),
    ("A) AREA STATEMENT", "area"), ("COMPOUND WALL DETAIL", "gate"), ("GATE ELEVATION", "gate"),
    ("SCHEDULE OF OPENINGS", "openings"), ("LANDSCAPE PLAN", "landscape")])
def test_titles(text, kind):
    assert [k for k, _ in kinds(text)] == [kind]


@pytest.mark.parametrize("text", [
    "SEEN IN ELEVATION", "TOP OF ELEVATION", "SECTION OF FOOTING", "PLAN OF SUMP", "COLUMN PLAN",
    "SUMP SECTION B-B", "Plan showing the proposed construction of Basement Floor",
    "Refer to the first floor plan for levels", "EARLIER PLAN APPROVED BY THE MUNICIPALITY",
    "AS PER THE SITE PLAN SUBMITTED", "GROUND FLOOR SLAB BEAM PLAN", "ELEVATION SHALL MATCH"])
def test_what_is_no_title(text):
    assert not kinds(text)


def test_a_site_plan_that_is_a_floor_plan_too():
    assert kinds("SITE CUM STILT FLOOR PLAN") == [("floor", ("stilt",)), ("site", ())]


def test_a_title_in_three_lines_and_a_range_below():
    s = Sheet("a", 0, [Word("STILT", 0, 20, 5, 25), Word("FLOOR", 0, 12, 5, 25),
                       Word("PLAN", 0, 4, 5, 20), Word("TYPICAL FLOOR PLAN", 200, 20, 5, 60),
                       Word("( 1st, 2nd & 3rd )", 205, 12, 5, 50)])
    assert {t.floors for t in complete.titles([s])} == {("stilt",), ("1", "2", "3")}


def test_small_letters_count_for_a_key_plan_alone():
    s = sheet(("KEY PLAN", 2.0), ("first floor plan of the neighbour", 2.0), "A", "B", "C", "D")
    assert [t.kind for t in complete.titles([s])] == ["key"]


def test_floors_that_have_no_plan():
    texts = ["STILT + 4 FLOORS RESIDENTIAL BUILDING", "STILT FLOOR PLAN", "FIRST FLOOR PLAN",
             "TYPICAL 3rd & 4th FLOOR PLAN"]
    got = line(complete.check([sheet(*texts)]), "A plan of every floor")
    assert got.ok is False and "4 FLOORS" in got.where
    assert "second floor, terrace or roof" in got.where
    texts += ["SECOND FLOOR PLAN", "TERRACE FLOOR PLAN"]
    assert line(complete.check([sheet(*texts)]), "A plan of every floor").ok is True
    unsaid = ["G+3", "GROUND FLOOR PLAN", "TYPICAL FLOOR PLAN", "TERRACE PLAN"]
    assert line(complete.check([sheet(*unsaid)]), "A plan of every floor").ok is None


@pytest.mark.parametrize("texts, floors", [
    (["STILT + 5 FLOORS", "BLD.(G+2)", "BLD.(G+2)"], 5), (["S+4 Floors+5th Floor (Part)"], 5),
    (["STILT FLOOR + 2 FLOORS + 3RD FLOOR(PART)"], 3), (["G+12"], 12), (["LVL +3.00", "A+B"], 0),
    (["GROUND FLOOR(PT) + 4 FLOORS"], 4)])
def test_how_many_floors_the_name_says(texts, floors):
    assert complete._claimed([sheet(*texts)])[0] == floors


def test_more_floors_drawn_than_named():
    r = complete.check([sheet("S+1", "STILT FLOOR PLAN", "FIRST FLOOR PLAN", "SECOND FLOOR PLAN")])
    assert "second floor" in line(r, "As many floors").where


def test_scales():
    r = complete.check([sheet("SITE PLAN SCALE 1:1000", "KEY PLAN 1:4000", "FIRST FLOOR PLAN 1:200",
                              "SECTION A-A 1:100", "SECTION B-B (NTS)", "PCC 1:4:8", "RAMP 1:12")])
    by = {x.want.split(" at ")[0]: x.ok for x in r.lines if x.part == "Scales"}
    assert by == {"Site plan": False, "Key plan": True, "Floor plans": False, "Sections": True}
    large = complete.check([sheet("SITE PLAN SCALE 1:1000")], hectares=12)
    assert line(large, "Site plan at").ok is True
    # One scale for the whole sheet, and none.
    whole = complete.check([sheet("FIRST FLOOR PLAN", "ALL DRAWINGS 1:100", "MORTAR 1:6")])
    assert line(whole, "Floor plans at").ok is True
    none = complete.check([sheet("FIRST FLOOR PLAN", "1:50", "1:100")])
    assert line(none, "A scale at every drawing").ok is None


def test_a_scale_in_inches_is_no_ratio():
    for text in ('SITE PLAN 1/8" = 1\'-0"', "SITE PLAN 1/8 INCH = 1 FOOT"):
        assert [t.scale for t in complete.titles([sheet(text)])] == [None]
    assert complete.titles([sheet("SITE PLAN 1/200")])[0].scale == 200


def test_a_number_that_differs_and_odd_paper():
    r = complete.check([sheet("PLOT AREA = 450.00 SQ.M", name="a.pdf"),
                        sheet("PLOT AREA : 445.50 SQ.M", name="b.pdf", size=(914, 1219))])
    got = line(r, "One area of the plot")
    assert got.ok is None and "445.5" in got.where and "b.pdf" in got.where
    assert line(r, "Sizes A0").ok is None


def test_the_set_of_this_software_without_one_sheet():
    sheets = complete.read([(SET.read_bytes(), "set.pdf")])
    r = complete.check(sheets)
    assert {x.want for x in r.lines if x.ok is False} == {
        "Key plan", "Landscape plan", "Boundary wall and gate"}
    assert line(r, "A plan of every floor").ok and line(r, "All elevations").ok
    assert line(r, "Floor plans at").ok and line(r, "Site plan at").ok
    d = complete.draw(r)
    assert sum(c["ok"] is False for c in d.checks) == 3
    # Every word inside the sheet, and none on top of another one.
    x0, y0, x1, y1 = d.box
    words = []
    for a in (a for a in d.art if a["kind"] == "text"):
        (x, y), high = a["at"], a["size"]
        words.append(shapely.box(x, y - 0.45 * high, x + 0.98 * text_width(a["text"], high),
                                 y + 0.45 * high))
    assert len(words) > 100
    assert all(shapely.box(x0, y0, x1, y1).covers(w) for w in words)
    tree = shapely.STRtree(words)
    assert len(tree.query(words, predicate="intersects")[0]) == len(words)


def test_every_sheet_of_a_set_has_its_own_name():
    """The PDF called every sheet after the first one, and in CAD they had no name."""
    from plan2cad.site.drawing import Drawing

    made = Drawing((0, 0, 5, 5), "Site plan", pages=[Drawing((0, 0, 5, 5), "Boundary wall")])
    pages = complete.read([(made.to_pdf(), "a.pdf")])
    assert not any("Site plan" in w.text for w in pages[1].words)
    doc = ezdxf.read(io.StringIO(made.to_dxf().decode()))
    assert [t.dxf.text for t in doc.modelspace().query("TEXT")] == ["Site plan", "Boundary wall"]


def test_a_dxf_with_a_layout():
    doc = ezdxf.new()
    doc.modelspace().add_text("GROUND FLOOR PLAN", height=5)
    doc.layout("Layout1").add_text("SECTION A-A", height=5)
    text = io.StringIO()
    doc.write(text)
    sheets = complete.read([(text.getvalue().encode(), "a.dxf")])
    assert [s.name for s in sheets] == ["a.dxf", "a.dxf, Layout1"]
    assert [t.kind for t in complete.titles(sheets)] == ["floor", "section"]


def test_the_page_and_its_files():
    files = {"files": ("set.pdf", SET.read_bytes())}
    got = client.post("/api/complete", files=files).json()
    assert any("Not found: Landscape plan" in c["text"] for c in got["checks"])
    for kind, start in (("pdf", b"%PDF"), ("xlsx", b"PK")):
        made = client.post("/api/complete/export", files=files, data={"kind": kind})
        assert made.content.startswith(start)
    bad = client.post("/api/complete", files={"files": ("a.txt", b"x")})
    assert bad.status_code == 422 and "PDF" in bad.json()["detail"]
    with pytest.raises(DrawingError, match="No words"):
        complete.check([Sheet("a", 0, [])])
