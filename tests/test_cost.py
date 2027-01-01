"""Money: every rate comes from the book or the office, and the sums are those of the plan."""

import datetime as dt
import io
import json
import re
from pathlib import Path

import openpyxl
import pytest

from plan2cad import boq
from plan2cad.convert import read
from plan2cad.cost import book as books
from plan2cad.cost import estimate
from plan2cad.model import DrawingError
from tests.plans import flat, to_pdf
from tests.test_project import items_of

SOURCE = Path("build/dl/sor/amc-ahmedabad-building-2023-24.txt")  # the text of the printed book
TODAY = dt.date(2026, 12, 26)


@pytest.fixture(scope="module")
def made():
    return boq.of_plan(*items_of(read(to_pdf(flat())[0], "flat.pdf")), height=3.0)


def test_thin_and_thick_walls_are_told_apart(made):
    """Worked out by hand from the sizes the flat is made with."""
    rooms = [(230, 230, 5030, 3830), (5145, 230, 7745, 3830), (230, 3945, 7745, 4945),
             (7860, 230, 10260, 4945), (230, 5060, 4030, 9060), (4145, 5060, 5645, 7060),
             (4145, 7175, 5645, 9060), (5760, 5060, 10260, 9060)]
    clear = sum((c - a) * (d - b) for a, b, c, d in rooms) / 1e6
    thin = 10.03 * 8.83 - clear  # all walls inside the outer ones are 115 mm
    outer = 10.49 * 9.29 - 10.03 * 8.83
    high = {(o["kind"], o["width"]): o["height"] / 1000 for o in made["openings"]}
    doors = [1.0, 0.9, 0.9, 0.75, 0.9, 0.75, 0.9]
    windows = [1.8, 1.2, 1.2, 1.8, 0.6, 1.8, 1.2, 1.5]

    def tall(kind, wide):
        return next(h for (k, w), h in high.items() if abs(w - wide * 1000) < 6 and (
            (k == "door") == (kind == "door")))
    face = thin / 0.115 * 3 - sum(w * tall("door", w) for w in doors)
    solid = outer * 3 - sum(w * 0.23 * tall("window", w) for w in windows)
    assert made["walls"]["thin_m2"] == pytest.approx(face, rel=0.02)
    assert made["walls"]["thick_m3"] == pytest.approx(solid, rel=0.01)
    whole = next(r.amount for _, rows in made["parts"] for r in rows if r.unit == "cu m")
    assert whole == pytest.approx(solid + face * 0.115, rel=0.01)


def test_the_estimate_adds_up_and_names_every_source(made):
    book = books.load()
    got = estimate.of_floor(made, book, today=TODAY)
    assert got.net == pytest.approx(sum(x.amount * sum(r.rate for r in x.rates)
                                        for x in got.lines), abs=0.2)
    assert got.total == pytest.approx(got.net * 1.18, abs=0.02)
    assert got.net == pytest.approx(sum(v for _, v in got.parts()), abs=0.05)
    assert not got.without
    for x in got.lines:
        for r in x.rates:
            assert re.search(r"2023-24, item \w+, page \d+", r.source) and r.unit == x.unit, x.text
    assert any("2023-24. Prices of today" in n for n in got.notes)
    assert not any("Prices of today" in n for n in estimate.of_floor(
        made, book, today=dt.date(2024, 6, 1)).notes)
    json.dumps(got.outline(), allow_nan=False)
    # A choice changes only what it is about.
    kota = {x.text: x.cost for x in estimate.of_floor(
        made, book, estimate.Choice(floor="kota"), today=TODAY).lines}
    before = {x.text: x.cost for x in got.lines}
    assert {t for t in before if kota.get(t) != before[t]} == {
        t for t in before if "Vitrified" in t}
    upper = estimate.of_floor(made, book, ground=False)
    assert {x.text for x in got.lines} - {x.text for x in upper.lines} == {
        "Murrum filling under the floor"}


def test_own_rates_stand_over_the_book(made):
    book = books.load()
    own = book.with_own({"14008CA": 1450.0}, "26 Dec 2026")
    floor = next(x for x in estimate.of_floor(made, own).lines if x.text.startswith("Floor:"))
    assert floor.rate == 1450 and floor.rates[0].own and floor.rates[0].source == (
        "Own rate, 26 Dec 2026")
    assert book.get("14008CA").rate == 1062.5  # the book itself is never changed
    for wrong in ({"nothing": 1}, {"14008CA": -1}, {"14008CA": float("nan")}, {"14008CA": True}):
        with pytest.raises(DrawingError):
            book.with_own(wrong)
    for wrong in ({"floor": "gold"}, {"brick": ""}):
        with pytest.raises(DrawingError):
            estimate.Choice(**wrong)
    with pytest.raises(DrawingError):
        estimate.of_floor(made, book, gst=80)


def test_own_rates_come_from_excel():
    page = openpyxl.Workbook()
    for row in (["Our rates"], ["Item no.", "What", "Rate"], ["14008CA", "tiles", 1500],
                ["17002c", "plaster", 180.5], ["99999", "other", 5], ["17009", "outside", "ask"],
                ["19031", "paint", None]):
        page.active.append(row)
    stream = io.BytesIO()
    page.save(stream)
    own, notes = books.read_own(stream.getvalue(), books.load())
    assert own == {"14008CA": 1500, "17002C": 180.5}
    assert len(notes) == 2 and "99999" in notes[0] and "17009" in notes[1]
    with pytest.raises(DrawingError):
        books.read_own(b"no excel", books.load())


PRINTED = {"ahmedabad-2023-24": SOURCE,
           "ahmedabad-roads-2024-25": Path("build/dl/sor2425/ahm/roads.txt"),
           "mahesana-2024-25": Path("build/dl/sor2425/new.txt")}


@pytest.mark.parametrize("name", books.BOOKS)
def test_every_rate_is_printed_in_the_book(name):
    """Each rate stands behind its item number, before the next one, in the official text."""
    if not PRINTED[name].exists():
        pytest.skip("the printed book is not kept with the program")
    pages = re.split(r"(?:^|\n)=== (\d+)\n", PRINTED[name].read_text(encoding="utf-8"))
    pages = {int(n): " ".join(t.split()) for n, t in zip(pages[1::2], pages[2::2])}
    data = json.loads((books.HERE / f"{name}.json").read_text(encoding="utf-8"))["items"]
    away = []
    for code, r in data.items():
        near = pages[r["page"]] + " " + pages.get(r["page"] + 1, "")
        printed = r["rate"] / 100 if code == "10001A" else r["rate"]  # for 10 cu dm in the book
        # Some pages print the chapter without its nought: 4006 for 04006.
        at = re.search(rf"(?<!\w)0?{code.lstrip('0')}(?!\w)", near)
        if not at or not re.search(rf"(?<![\d.,]){printed:,.2f}|(?<![\d.,]){printed:.2f}",
                                   near[at.start():]):
            away.append(code)
    assert not away


def test_the_three_books():
    sizes = {name: len(books.load(name).rates) for name in books.BOOKS}
    assert sizes == {"ahmedabad-2023-24": 800, "mahesana-2024-25": 1294,
                     "ahmedabad-roads-2024-25": 484}
    for name in books.BOOKS:
        for r in books.load(name).rates.values():
            assert r.rate > 0 and r.unit and r.part and 3 < len(r.text) <= 110, r.code
    assert "two mortars" in books.load().get("07017").doubt
    with pytest.raises(DrawingError):
        books.load("../secrets")


def test_the_newer_book_prices_the_same_floor(made):
    """Same items, same units; only the rates are of another year and place."""
    a, b = (estimate.of_floor(made, books.load(n), today=TODAY)
            for n in ("ahmedabad-2023-24", "mahesana-2024-25"))
    assert [(x.text, x.unit, x.amount) for x in a.lines] == [
        (x.text, x.unit, x.amount) for x in b.lines]
    assert all(r.unit == x.unit for x in b.lines for r in x.rates)
    assert 0.9 < b.net / a.net < 1.15 and b.net != a.net
    for brick in estimate.CHOICES["brick"]:
        for floor in estimate.CHOICES["floor"]:
            for paint in estimate.CHOICES["paint"]:
                assert not estimate.of_floor(made, books.load("mahesana-2024-25"),
                                             estimate.Choice(brick, floor, paint)).without
    with pytest.raises(DrawingError, match="Choose another"):
        estimate.of_floor(made, books.load("ahmedabad-roads-2024-25"))


def test_search_finds_items_by_words_and_sizes():
    book = books.load()
    got, count = book.find("rcc m20 column")
    assert [r.code for r in got] == ["05024DA"] and count == 1
    assert book.find("05024da")[0][0].code == "05024DA"
    assert all("230" in r.text for r in book.find("230 brick", 900)[0])
    assert not any(re.search("1150|2115", r.text) and " 115" not in r.text
                   for r in book.find("115", 900)[0])
    assert len(book.find("")[0]) == 50 and book.find("")[1] == 800
    assert book.find("unobtainium") == ([], 0) and book.find("((")[1] == 800


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from plan2cad.server import app
    monkeypatch.setenv("PLAN2CAD_PROJECTS", str(tmp_path / "ખાતું"))
    return TestClient(app)


def sent(plan):
    return {"drawing": ("d.json", json.dumps({
        "items": plan["items"], "mm_per_unit": plan["scale"]["mm_per_unit"], "box": None}))}


def worked_out(page, cell, book):
    """The few kinds of formula the sheet uses, worked out as Excel does."""
    v = page[cell].value
    if not isinstance(v, str) or not v.startswith("="):
        return v or 0
    v = v[1:]
    v = re.sub(r"Rates!\$D\$(\d+)", lambda m: repr(book["Rates"][f"D{m[1]}"].value), v)
    if m := re.fullmatch(r'IF\((E\d+)="","",ROUND\((D\d+)\*E\d+,2\)\)', v):
        return round(worked_out(page, m[1], book) * page[m[2]].value + 1e-9, 2)
    if m := re.fullmatch(r"SUM\(F(\d+):F(\d+)\)", v):
        return sum(worked_out(page, f"F{n}", book) for n in range(int(m[1]), int(m[2]) + 1))
    if m := re.fullmatch(r"ROUND\((F\d+)\*\(1\+N\((F\d+)\)/100\),2\)", v):
        return round(worked_out(page, m[1], book) * (1 + page[m[2]].value / 100), 2)
    return sum(worked_out(page, t, book) if t[0] == "F" else float(t) for t in v.split("+"))


def test_the_page_and_the_excel_say_the_same(client):
    plan = read(to_pdf(flat())[0], "flat.pdf")
    form = {"wish": json.dumps({"floor": "kota", "gst": 12})}
    shown = client.post("/api/cost/floor", files=sent(plan), data=form).json()
    assert shown["gst"] == 12 and any("Kota" in x["text"] for x in shown["lines"])
    file = client.post("/api/cost/floor", files=sent(plan), data=form | {"kind": "xlsx"})
    book = openpyxl.load_workbook(io.BytesIO(file.content))
    assert book.sheetnames == ["Estimate", "Rates", "Materials", "Alternatives", "Quantities",
                               "Areas"]
    page = book["Estimate"]
    last = next(r for r in range(1, 200) if page[f"B{r}"].value == "Total with GST")
    assert worked_out(page, f"F{last}", book) == pytest.approx(shown["total"], abs=0.5)
    # The sheet with the rates, changed in Excel, comes back as the rates of the office.
    rates = book["Rates"]
    row = next(r for r in range(2, 60) if rates[f"A{r}"].value == "14012AA")
    rates[f"D{row}"] = 1300
    book.active = book.sheetnames.index("Rates")
    book.move_sheet("Rates", -1)
    stream = io.BytesIO()
    book.save(stream)
    got = client.post("/api/cost/rates/file", files={"file": ("r.xlsx", stream.getvalue())}).json()
    assert got["taken"] == 1
    again = client.post("/api/cost/floor", files=sent(plan), data=form).json()
    area = next(x["amount"] for x in shown["lines"] if x["text"].startswith("Floor:"))
    assert again["net"] - shown["net"] == pytest.approx(area * (1300 - 982.83), abs=0.1)
    # And back to the printed rate.
    client.post("/api/cost/rates", json={"items": {"14012AA": None}})
    assert client.post("/api/cost/floor", files=sent(plan), data=form).json()["net"] == shown["net"]


def test_wrong_wishes_and_rates_are_refused(client):
    plan = read(to_pdf(flat())[0], "flat.pdf")
    for wish in ("[]", "no", '{"floor": "gold"}', '{"gst": "x"}', '{"gst": -1}', '{"gst": 1e9}'):
        got = client.post("/api/cost/floor", files=sent(plan), data={"wish": wish})
        assert got.status_code == 422 and isinstance(got.json()["detail"], str)
    for items in ({"x": 1}, {"14012AA": "1"}, {"14012AA": -5}):
        assert client.post("/api/cost/rates", json={"items": items}).status_code == 422
    assert not any(r["own"] for r in client.get("/api/cost/rates").json()["items"])


def test_the_page_can_look_in_every_book(client):
    got = client.get("/api/cost/rates", params={"words": "culvert"}).json()
    assert got["all"] == 800 and [b["floors"] for b in got["books"]] == [True, True, False]
    roads = client.get("/api/cost/rates", params={
        "book": "ahmedabad-roads-2024-25", "words": "earthwork"}).json()
    assert 0 < roads["count"] < 100 and len(roads["items"]) <= 50
    two = client.get("/api/cost/rates", params={"codes": "14012AA,nothing,05024DA"}).json()
    assert [r["code"] for r in two["items"]] == ["14012AA", "05024DA"]
    # An own rate belongs to its book only.
    client.post("/api/cost/rates", json={"book": "mahesana-2024-25", "items": {"14012AA": 999}})
    plan = read(to_pdf(flat())[0], "flat.pdf")
    net = {}
    for book in ("ahmedabad-2023-24", "mahesana-2024-25"):
        reply = client.post("/api/cost/floor", files=sent(plan), data={
            "wish": json.dumps({"floor": "kota", "book": book})}).json()
        net[book] = next(x for x in reply["lines"] if x["text"].startswith("Floor:"))["rate"]
    assert net == {"ahmedabad-2023-24": 982.83, "mahesana-2024-25": 999}
    for wrong in ("nothing", 5, ["x"]):
        assert client.post("/api/cost/floor", files=sent(plan), data={
            "wish": json.dumps({"book": wrong})}).status_code == 422
