"""The letter of the office: objections parted and understood, held against the plan, answered."""

import io
import json
import re
import time
import zipfile

import cv2
import numpy as np
import pytest

from plan2cad import convert
from plan2cad.edit import change
from plan2cad.edit.impact import Site
from plan2cad.model import DrawingError, item_from_dict
from plan2cad.paper import words
from plan2cad.site import audit, letter, objections, reply
from tests.plans import flat, to_pdf
from tests.test_redraw import client, payload, send

LETTER = """NAGAR TOWN PLANNING OFFICE
No. TP/118/2026   Date 12.03.2026
Sub: Flats on Final Plot 118/2, survey no. 47/1

1. Side margin of 2.50 mt is shown against the required 3.00 mt as per clause 6.24 of CGDCR 2017.
2. Width of stair is 1000 mm. Minimum 1.20 m is required
for this building (Table 13.2).
3. Area of kitchen is less than 9.5 sq.m.
4. Main door should be 1.05 m wide.
5. Fire NOC is to be submitted.
Page 1 of 2
NAGAR TOWN PLANNING OFFICE
6. FSI consumed is 1.95 which exceeds permissible 1.80.
You are requested to comply within 30 days.
Sd/- Town Planner"""


def asked(text):
    return [(a.topic, a.have, a.need, a.unit, a.most)
            for o in letter.of_text(text).objections for a in o.asks]


def test_a_letter_is_parted_and_its_head_and_end_are_no_objections():
    got = letter.of_text(LETTER)
    assert [o.number for o in got.objections] == ["1", "2", "3", "4", "5", "6"]
    assert got.objections[1].text.endswith("for this building (Table 13.2).")
    assert "Final Plot" in got.before and "30 days" in got.after
    assert not any("PLANNING OFFICE" in o.text or "Page" in o.text for o in got.objections)
    assert "clause 6.24" in " ".join(got.objections[0].clauses)


def test_subjects_and_figures():
    assert asked(LETTER) == [
        ("margin", 2.5, 3.0, "m", False), ("stair", 1.0, 1.2, "m", False),
        ("room", None, 9.5, "sq m", False), ("entry", None, 1.05, "m", False),
        ("fire", None, None, "", False), ("fsi", 1.95, 1.8, "", True)]


@pytest.mark.parametrize("text, want", [
    ("1. Show 36 car spaces in place of 28.", ("parking", 28, 36)),
    ("1. Door marked 65 cm shall be made 75 cm clear.", ("entry", 0.65, 0.75)),
    ("1. For a building of height 15 m the side margin shall be 4 m. 3.25 m is shown.",
     ("margin", 3.25, 4)),
    ("1. Passage is 5 ft wide, minimum 6 ft is required.", ("passage", 1.524, 1.8288)),
    ("1. Ground coverage prov. 68%, admissible maximum 60%.", ("coverage", 68, 60)),
    ("1. Parking area of 45 sq.mt. is provided instead of 60.5 sq.mt.", ("parking", 45, 60.5)),
    ("1. Widen the passage from 1.10 to 1.50 m.", ("passage", 1.1, 1.5)),
    ("૧. દાદરની પહોળાઈ ૯૦ સે.મી. બતાવેલ છે, ઓછામાં ઓછી ૧૨૦ સે.મી.",
     ("stair", 0.9, 1.2)),
])
def test_what_is_shown_and_what_is_asked_for_are_not_mixed_up(text, want):
    got = [a for o in letter.of_text(text).objections for a in o.asks]
    assert len(got) == 1 and got[0].topic == want[0]
    assert (got[0].have, got[0].need) == pytest.approx(want[1:])


@pytest.mark.parametrize("marks", [
    ("1)", "2)", "3)"), ("(i)", "(ii)", "(iii)"), ("a)", "b)", "c)"), ("-", "-", "-"),
    ("A-1", "A-2", "B-1"), ("૧.", "૨.", "૩."), ("ક)", "ખ)", "ગ)"), ("01/", "02/", "03/"),
    ("Point No. 1:", "Point No. 2:", "Point No. 3:")])
def test_ways_to_number_a_list(marks):
    lines = ("Side margin is 2.5 m, 3 m is required.", "Fire NOC is to be submitted.",
             "Show the north arrow on the plan.")
    got = letter.of_text("Sir,\n" + "\n".join(f"{m} {t}" for m, t in zip(marks, lines)))
    assert [o.asks[0].topic for o in got.objections] == ["margin", "fire", "north"]


def test_parts_of_an_objection_and_two_things_in_one():
    got = letter.of_text("1. Correct the stair as follows:\n1a) Width is 1.0 m, 1.2 m is needed.\n"
                         "1b) Show the section.\n2. Show the north arrow and submit the sale deed.")
    assert [o.number for o in got.objections] == ["1a", "1b", "2"]
    assert [a.topic for a in got.objections[-1].asks] == ["north", "owner"]


def test_a_number_that_is_missing_is_told():
    got = letter.of_text("1. Fire NOC is to be submitted.\n2. Side margin is short, keep 3 m.\n"
                         "4. Show the north arrow.\n5. Pay the scrutiny fee.")
    assert any("Number 3" in n for n in got.notes) and got.objections[1].doubtful


def test_a_letter_that_is_not_understood_says_so():
    got = letter.of_text("1. Kindly see the matter of the elephants.\n2. Fire NOC to be submitted.")
    assert not got.objections[0].asks and any("not understood" in n for n in got.notes)
    with pytest.raises(DrawingError):
        letter.of_text("Dear Sir, thank you for the tea.")
    with pytest.raises(DrawingError):
        letter.of_text("")


def picture(text):
    draw = pytest.importorskip("PIL.ImageDraw")
    from PIL import Image, ImageFont

    page = Image.new("L", (1654, 1500), 255)
    font = ImageFont.load_default(32)
    for n, line in enumerate(text.split("\n")):
        draw.Draw(page).text((110, 80 + 52 * n), line, font=font, fill=15)
    return np.array(page)


def test_a_scan_reads_like_the_text():
    if not hasattr(words, "read"):
        pytest.skip("no reader")
    data = cv2.imencode(".png", picture(LETTER))[1].tobytes()
    got = letter.read(data, "letter.png")
    assert got.read == "scan" and any("picture" in n for n in got.notes)
    pairs = [(a.topic, a.have, a.need) for o in got.objections for a in o.asks]
    assert pairs == [(t, h, n) for t, h, n, _, _ in asked(LETTER)]


def word_file(paragraphs):
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                   f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
    return out.getvalue()


def test_word_files_and_damaged_files():
    got = letter.read(word_file(LETTER.split("\n")), "letter.docx")
    assert len(got.objections) == 6
    for data, name in ((b"PK\x03\x04 broken", "a.docx"), (b"%PDF-1.4 broken", "a.pdf"),
                       (b"\x89PNG broken", "a.png")):
        with pytest.raises(DrawingError):
            letter.read(data, name)


def test_columns_of_a_table_stay_apart():
    rows = letter._lines([("1", 1, 10, 20, 100, 20), ("Parking", 1, 80, 160, 101, 20),
                          ("28 shown,", 1, 300, 400, 103, 20), ("36 needed", 1, 406, 500, 104, 20),
                          ("2", 1, 10, 20, 140, 20), ("Fire", 1, 80, 120, 141, 20)])
    assert [t for t, _ in rows] == ["1 | Parking | 28 shown, 36 needed", "2 | Fire"]


# --------------------------------------------------------------------------- #
# against the plan                                                              #
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def case():
    sheet = audit.look(convert.read(to_pdf(flat())[0], "flat.pdf"))
    return objections.Case(sheet, Site("auda", "R1", "flats", 12, 300, 2, 0, 3.0), sheet.model,
                           change.rooms_of(sheet.model), {i.id: i for i in sheet.items})


def replies(case, text):
    return [r for o in letter.of_text(text).objections for r in objections.answer(o, case)]


def test_the_plan_is_measured_and_not_believed_from_the_letter(case):
    got = {r.topic: r for r in replies(case, LETTER)}
    assert got["stair"].state == "wrong" and "1.15 m" in got["stair"].found[0]
    assert got["room"].state == "wrong" and "9.36 sq m" in got["room"].found[0]
    assert got["entry"].state == "wrong" and got["entry"].agrees is False  # the rule says 0.90
    assert got["fsi"].state == "kept"
    assert got["margin"].state == "told"  # no plot line on a floor plan
    assert got["fire"].state == "paper"
    assert "13.2" in got["stair"].clause


def test_no_rule_is_made_up(case):
    r = replies(case, "1. Width of passage shall be min. 1200 mm.")[0]
    assert "No verified copy" in r.rule and not r.clause
    r = replies(objections.Case(case.sheet, Site(), case.model, case.rooms, case.items),
                "1. Width of passage shall be min. 1200 mm.")[0]
    assert "No building rules are chosen" in r.rule


def test_the_reply_is_a_draft_until_everything_is_answered(case):
    every = letter.of_text(LETTER).objections
    held = [objections.answer(o, case) for o in every]
    head = reply.Head(to="The Town Planner & Co <x>", ref="TP/118", date="1 April 2026")
    none = [reply.Answer() for _ in every]
    done = [reply.Answer("explained", "As drawn.") for _ in every]

    def text(answers):
        z = zipfile.ZipFile(io.BytesIO(reply.word(head, every, held, answers, {})))
        assert z.testzip() is None
        from xml.etree import ElementTree

        return " ".join(ElementTree.fromstring(z.read("word/document.xml")).itertext())
    assert "NOT READY TO SEND" in text(none) and "The Town Planner & Co <x>" in text(none)
    assert "NOT READY TO SEND" not in text(done)
    assert re.search(r"no(t|) .{0,40}(promise|approval)", text(done), re.I)


# --------------------------------------------------------------------------- #
# through the page                                                              #
# --------------------------------------------------------------------------- #
def opened():
    found = convert.read(to_pdf(flat())[0], "flat.pdf")
    return send("/api/edit/start", payload(
        [item_from_dict(i) for i in found["items"]],
        mm_per_unit=found["scale"]["mm_per_unit"], page_size=found["page_size"])).json()


@pytest.mark.parametrize("text", [
    "1. Area of kitchen is less than 9.5 sq.m.", "1. Main door should be 1.05 m wide.",
    "1. Passage width shall be min. 1200 mm.", "1. Width of bed room 2 is 4.0 m against 4.6 m."])
def test_every_offered_change_cures_its_objection(text):
    asks = client.post("/api/edit/letter", data={"text": text}).json()["objections"]
    about = json.dumps({"units": "mm", "type": "pdf", "proven": True})
    state = opened()
    first = held(state["token"], 0, asks, about)
    assert first["state"] == "wrong" and first["fixes"]
    for fix in first["fixes"]:
        token, steps, answers = opened()["token"], fix["ops"], []
        while not steps:
            got = client.post("/api/edit/say", data={
                "token": token, "version": 0, "text": fix["say"], "answers": json.dumps(answers),
                "chosen": "[]"}).json()
            assert not got.get("refused"), got
            steps = [] if got["ask"] else got["steps"]
            answers.append(0)
            assert len(answers) < 4
        done = client.post("/api/edit/apply", data={
            "token": token, "version": 0, "change": json.dumps(steps), "force": True}).json()
        assert held(token, done["version"], asks, about)["state"] in ("kept", "open"), fix


def held(token, version, asks, about):
    r = client.post("/api/edit/objections", data={
        "token": token, "version": version, "asked": json.dumps(asks), "about": about})
    assert r.status_code == 200, r.text
    return r.json()["replies"][0][0]


def test_the_whole_way():
    state = opened()
    got = client.post("/api/edit/letter", data={"text": LETTER})
    assert got.status_code == 200, got.text
    form = {"token": state["token"], "version": 0, "asked": json.dumps(got.json()["objections"]),
            "about": json.dumps({"units": "mm", "type": "pdf", "proven": True}),
            "site": json.dumps({"place": "auda", "use": "flats", "road": 12, "plot": 300,
                                "floors": 2})}
    r = client.post("/api/edit/objections", data=form)
    assert r.status_code == 200, r.text
    assert [len(r) for r in r.json()["replies"]] == [1] * 6
    answers = json.dumps([{"mark": "explained", "words": "=1+1", "first": []}] * 6)
    for kind, start in (("docx", b"PK"), ("pdf", b"%PDF"), ("xlsx", b"PK")):
        r = client.post("/api/edit/objections/report",
                        data={**form, "answers": answers, "kind": kind})
        assert r.status_code == 200 and r.content.startswith(start), r.text[:300]
    from openpyxl import load_workbook

    for sheet in load_workbook(io.BytesIO(r.content)):
        assert not any(c.data_type == "f" for row in sheet.iter_rows() for c in row)
    assert client.post("/api/edit/objections", data={**form, "version": 7}).status_code == 409
    assert client.post("/api/edit/objections", data={**form, "asked": "[{}]"}).status_code == 422
    bad = json.dumps([{"text": "x", "asks": [{"topic": "stair", "need": "nan"}]}])
    assert client.post("/api/edit/objections", data={**form, "asked": bad}).status_code == 422


@pytest.mark.parametrize("text, want", [
    ("Door width is 0.8 m instead of 0.9 m required.", [("entry", 0.8, 0.9)]),
    ("Stair width minimum 1 m and riser maximum 150 mm.",
     [("stair", None, 1), ("stair", None, 0.15)]),
    ("Width of door 3 ft 6 inches required.", [("entry", None, 1.0668)]),
    ("Parapet height 3'-6\" is shown, 1.2 m required.", [("headroom", 1.0668, 1.2)]),
    ("Kitchen area shown 5 sq m. Bedroom area required 9 sq m.",
     [("room", 5, None), ("room", None, 9)]),
    ("Front setback on 18 m road is 5.40 m. Keep minimum 6 m.", [("margin", 5.4, 6)]),
    ("One lift only proposed. Two lifts are required.", [("lift", 1, 2)]),
    ("Clear height below beam is given as 2.25 m whereas minimum clearance of 2.40 m is required.",
     [("headroom", 2.25, 2.4)]),
])
def test_figures_that_are_easy_to_mix_up(text, want):
    asks = [a for o in letter.of_text("1. " + text).objections for a in o.asks]
    assert [(a.topic, *(v and round(v, 4) for v in (a.have, a.need))) for a in asks] == want


def test_no_numbered_objection_is_taken_for_a_page_head():
    got = letter.of_text("1. Door width required 1 m\n2. Door width required 2 m.\n"
                         "3. Fix the door on page 2.\n4. Submit fire NOC\n(a) Add north arrow\n"
                         "(b) Add scale")
    assert [o.number for o in got.objections] == ["1", "2", "3", "4", "4(a)", "4(b)"]


def test_a_row_of_a_word_table_stays_together():
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def cell(text):
        return f"<w:tc><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"

    def file(xml, head='<?xml version="1.0"?>'):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as pack:
            pack.writestr("word/document.xml", head + xml)
        return out.getvalue()

    rows = [("1. Submit NOC.", "", "Attach sale deed."), ("2. Pay fees.", "", "")]
    table = "".join(f"<w:tr>{''.join(map(cell, r))}</w:tr>" for r in rows)
    got = letter.read(file(f"<w:document {ns}><w:body><w:tbl>{table}</w:tbl></w:body>"
                           "</w:document>"), "a.docx")
    assert [[a.topic for a in o.asks] for o in got.objections] == [["noc", "owner"], ["fee"]]
    with pytest.raises(DrawingError):
        letter.read(file("<x/>", '<?xml version="1.0" encoding="no-such"?>'), "a.docx")


def test_long_nonsense_does_not_stall_the_reader():
    start = time.perf_counter()
    letter.of_text("1. " + "rule " * 300 + "missing door width 1 m")
    assert time.perf_counter() - start < 1


def test_what_no_floor_plan_can_prove_is_never_called_kept():
    asks = client.post("/api/edit/letter", data={"text": "1. Clear height of rooms must be 2.9 m.\n"
                       "2. Provide telecom room.\n3. Maintain bed room door width 1.0 m.\n"
                       "4. Maximum door width of bed room 1 is 0.8 m."}).json()["objections"]
    about = json.dumps({"units": "mm", "type": "pdf", "proven": True})
    token = opened()["token"]
    got = [held(token, 0, [a], about) for a in asks]
    assert got[0]["state"] == "open"
    assert "front door" not in " ".join(got[2]["found"]).lower()
    assert "the most" in got[3]["found"][0]
