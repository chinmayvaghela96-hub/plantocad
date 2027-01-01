"""What streets cost: the layers against the codes, the sums against a calculation by hand."""

import itertools
import math

import ezdxf
import pytest

from plan2cad.cost import book, infra, infra_sheet
from plan2cad.cost.infra import AXLES, PLATES, Street, Wish, axles, pavement, solve
from plan2cad.model import DrawingError

CITY = [book.load(b) for b in infra.BOOKS["ahmedabad"][1]]
NORTH = [book.load(b) for b in infra.BOOKS["mahesana"][1]]


def test_the_axles_of_the_worked_example_in_the_code():
    """IRC 37:2012, annex II, example I: 5000 trucks both ways on a dual two-lane road, 6% a year
    for 20 years, 5.2 axles a truck make 131 million."""
    assert round(axles(5000, 2, Wish(growth=6, years=20, damage=5.2))) == 131


def test_the_axles_by_hand():
    # No growth: days times trucks times the share of the busiest lane times axles of a truck.
    assert axles(100, 0, Wish(growth=0, years=10)) == pytest.approx(3650 * 100 * 1.5 / 1e6)
    assert axles(1500, 1, Wish(growth=0, years=10)) == pytest.approx(3650 * 750 * 3.5 / 1e6)
    assert axles(1501, 3, Wish(growth=0, years=10)) == pytest.approx(
        3650 * 1501 * 0.5 * 0.6 * 4.5 / 1e6)
    assert axles(100, 1, Wish(growth=0, years=10, hills=True)) == pytest.approx(
        3650 * 50 * 0.5 / 1e6)
    grown = sum(1.05 ** n for n in range(15))
    assert axles(100, 1, Wish()) == pytest.approx(365 * grown * 50 * 1.5 / 1e6)


@pytest.mark.parametrize("cbr, whole", [  # the sums drawn in plates 1 to 8 of IRC 37:2012
    (3, [635, 670, 760, 790, 810, 805, 835, 850]), (4, [560, 620, 700, 730, 750, 750, 770, 785]),
    (5, [510, 580, 660, 690, 710, 705, 730, 745]), (7, [445, 505, 580, 610, 630, 620, 650, 670]),
    (15, [400, 465, 530, 550, 555, 555, 580, 600])])
def test_the_layers_add_up_to_the_plates(cbr, whole):
    assert [sum(row) for row in PLATES[cbr]] == whole


def test_between_the_plates_the_safe_side_is_taken():
    def mm(million, cbr):
        return [round(x.thick * 1000) for x in pavement("asphalt", million, 0, cbr)]
    assert mm(10, 5) == [300, 250, 70, 40]
    assert mm(10.01, 5) == [300, 250, 100, 40]
    assert mm(10, 5.9) == [300, 250, 70, 40]  # weaker ground of the two plates
    assert mm(0.1, 50) == [100, 250, 30, 20]
    for cbr in PLATES:
        for a, b in itertools.pairwise(AXLES):
            assert sum(mm(b, cbr)[:2]) >= sum(mm(a, cbr)[:2])
    for a, b in itertools.pairwise(PLATES):
        assert all(sum(mm(n, a)) >= sum(mm(n, b)) for n in AXLES)


def test_one_street_by_hand():
    """18 m, 100 m long, few trucks. Every figure worked out on paper, rates as printed."""
    made = solve([Street("A", 18, 100, 60)], Wish(bitumen=50000, emulsion=40000), CITY)
    s = made.streets[0]
    widths = {}
    for p in s.parts:
        widths[p.name] = widths.get(p.name, 0) + p.width
    assert sum(widths.values()) == pytest.approx(18)
    road = widths["Carriageway"] * 100
    assert [round(x.thick * 1000) for x in s.layers] == [215, 225, 50, 20]
    got = {(x.part, x.text): x for x in s.lines}
    assert got["Ground", "Cutting the road box"].amount == pytest.approx(road * 0.51)
    assert got["Ground", "Rolling the ground below"].cost == pytest.approx(
        road * 0.5 * 32.76, abs=0.02)
    stone = got["Carriageway", "Crushed stone for the sub-base, loose"]
    assert stone.cost == pytest.approx(road * 0.215 * 1.32 * 417.53, abs=0.5)
    # 4.5% bitumen in stone of 2.7: 1 t fills 0.955 / 2.7 + 0.045 cu m, with 4% of air between.
    dense = 0.96 / (0.955 / 2.7 + 0.045)
    assert got["Carriageway", "Bitumen in the dense macadam"].cost == pytest.approx(
        road * 0.05 * dense * 0.045 * 50000, rel=1e-4)
    wear = 0.96 / (0.95 / 2.7 + 0.05)
    assert got["Carriageway", "Mixing, laying and rolling the wearing course"].cost == \
        pytest.approx(road * 0.02 * wear * 650, rel=1e-4)
    assert got["Carriageway", "Bitumen emulsion"].cost == pytest.approx(
        road * 0.85 / 1000 * 40000, abs=40)
    assert got["Footpaths", "Paving blocks of 60 mm on sand"].cost == pytest.approx(
        widths["Footpath"] * 100 * 680.10, abs=0.5)
    assert got["Kerbs", "Kerb stones, M250"].cost == pytest.approx(200 * 358.06)
    assert made.net == pytest.approx(sum(x.cost for x in s.lines), abs=0.01)
    assert made.total == pytest.approx(made.net * 1.18, abs=0.01)


@pytest.mark.parametrize("thick, wearing, share", [
    (0.05, False, 0.045), (0.09, False, 0.04), (0.12, False, 0.045), (0.17, False, 0.04),
    (0.02, True, 0.05), (0.025, True, 0.05), (0.04, True, 0.054), (0.05, True, 0.052)])
def test_bitumen_by_the_layer_that_is_rolled(thick, wearing, share):
    """120 mm of macadam are two layers of 60 mm, and those need more bitumen than one of 90 mm."""
    got, dense = infra._mix(thick, wearing)
    assert got == share and 2.35 < dense < 2.45


def test_stone_and_bitumen_make_the_mix():
    for s in solve([Street("A", 30, 500, 3000)], Wish(bitumen=1, emulsion=1), CITY).streets:
        got = {x.text: x.amount for x in s.lines}
        for name in ("dense macadam", "wearing course"):
            assert got[f"Chips for the {name}"] * infra.CHIPS + got[f"Bitumen in the {name}"] == \
                pytest.approx(got[f"Mixing, laying and rolling the {name}"], abs=0.01)


def test_pipes_and_manholes():
    made = solve([Street("A", 12, 95)], Wish(drain=450, sewer=150, deep=1.2), CITY).streets[0]
    got = {(x.part, x.text): x.amount for x in made.lines}
    assert got["Storm water", "Trench for the pipe of 450 mm"] == pytest.approx(
        95 * 1.2 * 1.05, abs=1e-3)
    assert got["Sewer", "Trench for the pipe of 150 mm"] == pytest.approx(95 * 1.2 * 0.75, abs=1e-3)
    assert got["Sewer", "Manholes, 1.50 m deep"] == 4  # at 0, 30, 60 and 90 m


def test_without_a_price_of_bitumen_the_sum_says_so():
    made = solve([Street("A", 18, 100)], Wish(), CITY)
    assert len(made.missing) == 4
    sheet = infra_sheet.draw(made)
    first = sheet.checks[0]
    assert any(a.get("text", "").endswith("+ bitumen") for a in sheet.art)
    assert first["ok"] is False and "without the price of" in first["text"]
    full = solve([Street("A", 18, 100)], Wish(bitumen=50000, emulsion=45000), CITY)
    assert not full.missing and full.net > made.net
    assert infra_sheet.draw(full).checks[0]["ok"]
    # Concrete needs none.
    assert not solve([Street("A", 18, 100, 50, "concrete")], Wish(), CITY).missing


@pytest.mark.parametrize("books", [CITY, NORTH])
def test_every_width_paving_and_ground_has_a_price(books):
    priced = Wish(bitumen=50000, emulsion=45000)
    for wide, paving, cbr in itertools.product(
            (3, 4.5, 6, 7.5, 9, 12, 15, 18, 24, 30, 36, 45, 60, 80, 150),
            infra.PAVINGS, (5, 8, 12)):
        wish = Wish(cbr, bitumen=priced.bitumen, emulsion=priced.emulsion)
        made = solve([Street("A", wide, 100, 40, paving)], wish, books)
        assert made.net > 0 and not made.missing
        twice = solve([Street("A", wide, 200, 40, paving)], wish, books)
        assert twice.net == pytest.approx(2 * made.net, rel=1e-4)


def test_what_the_codes_do_not_cover_is_refused():
    def no(words, street, **wish):
        with pytest.raises(DrawingError, match=words):
            solve([street], Wish(**wish), CITY)
    no("better first", Street("A", 18, 100), cbr=2)
    no("its own design", Street("A", 18, 100, 20000))
    no("IRC 58", Street("A", 18, 100, 151, "concrete"))
    no("CBR of 5", Street("A", 18, 100, 10, "blocks"), cbr=4)
    no("80 mm", Street("A", 18, 100, 2000, "blocks"))
    no("width", Street("A", 2, 100))
    no("length", Street("A", 18, 0))
    no("between", Street("A", 18, math.nan))
    no("does not fit", Street("A", 18, 100), drain=1200, deep=1)
    no("from the list", Street("A", 18, 100), drain=333)
    with pytest.raises(DrawingError, match="at least one"):
        solve([], Wish(), CITY)


def test_typed_lines():
    got = infra_sheet.typed("Main road, 18, 1,200, 900\nB,9,410\nC,18,640,120,concrete\n"
                            "D, 9, 50, , tar", 50, "blocks")
    assert got == [Street("Main road", 18, 1200, 900, "blocks"), Street("B", 9, 410, 50, "blocks"),
                   Street("C", 18, 640, 120, "concrete"), Street("D", 9, 50, 50, "asphalt")]
    for text, words in (("A, 18", "needs a name"), ("A, wide, 20", "no number"),
                        ("A, 9, 20, 5, gold", "no paving"), ("", "at least one")):
        with pytest.raises(DrawingError, match=words):
            solve(infra_sheet.typed(text, 50, "asphalt"), Wish(), CITY)


def test_a_list_and_a_drawing(tmp_path):
    rows = b"Street,Width m,Length m,Paving\nA,18,\"1,200\",asphalt\nB,9,300,\n"
    got, _ = infra_sheet.read(rows, "a.csv", 70, "blocks")
    assert got == [Street("A", 18, 1200, 70, "asphalt"), Street("B", 9, 300, 70, "blocks")]
    with pytest.raises(DrawingError, match="headings"):
        infra_sheet.read(b"a,b\n1,2\n", "a.csv", 50, "asphalt")
    doc = ezdxf.new(units=6)
    at = doc.modelspace()
    at.add_line((0, 0), (300, 400), dxfattribs={"layer": "ROAD 18 M"})
    at.add_lwpolyline([(0, 0), (100, 0), (100, 50)], dxfattribs={"layer": "ROAD 18 M"})
    at.add_line((0, 0), (0, 80), dxfattribs={"layer": "ROAD_9M"})
    at.add_line((0, 0), (0, 999), dxfattribs={"layer": "PLOT 12"})
    at.add_line((0, 0), (0, 999), dxfattribs={"layer": "ROAD"})
    doc.saveas(tmp_path / "a.dxf")
    got, notes = infra_sheet.read((tmp_path / "a.dxf").read_bytes(), "a.dxf", 50, "asphalt")
    assert {s.name: (s.wide, round(s.long, 6)) for s in got} == {
        "ROAD 18 M": (18, 650), "ROAD_9M": (9, 80)}
    assert any("PLOT 12" in n and "ROAD" in n for n in notes)


def test_the_sheets_hold_the_same_sums():
    made = solve(infra_sheet.typed("A, 30, 1000, 900\nB, 9, 200, 10, blocks\nC, 12, 90, 5, cc",
                                   50, "asphalt"), Wish(bitumen=5e4, emulsion=4e4, drain=300), CITY)
    out = infra_sheet.draw(made)
    assert len(out.pages) == 3
    tables = {t["title"]: t["rows"] for t in out.tables}
    parts = [x.part for x in made.sums()]
    assert sum(tables[p][-1][-1] for p in dict.fromkeys(parts)) == pytest.approx(made.net, abs=0.05)
    assert sum(r[3] for r in tables["Streets"]) == pytest.approx(made.net, abs=0.01)
    assert made.net == pytest.approx(sum(x.cost for x in made.sums()), abs=0.2)
    assert all("page" in r[3] for r in tables["Where the rates come from"])
    for kind in ("pdf", "dxf", "xlsx"):
        assert len(out.file(kind, "T")) > 3000
