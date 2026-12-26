"""Reading a printed schedule of rates. The works and rates here are invented."""

import pytest

from plan2cad.cost import official
from plan2cad.model import DrawingError

HEAD = "Item Code Item No.as \nper NBO\nDescription Unit Rate in Rs.\nfor 2030-31\n"


def read(*pages, first=1):
    return official.read([HEAD + p for p in pages], first)


def rows(found):
    return {x.code: (x.unit, x.rate) for x in found.lines}


def test_items_over_several_lines_with_both_numbers():
    found = read("06001AA 6.12 Wall of invented bricks\nnot less than 35\n"
                 "kg./Sq.Cm. in mortar 1:5\n(A) Small \ncu.m 1,234.50\n"
                 "06002 0 Edge of a wall. Rmt 20.67\n CHAPTER- 6 BRICK WORK\n70\n", first=70)
    assert rows(found) == {"06001AA": ("cu m", 1234.5), "06002": ("m", 20.67)}
    assert found.lines[1].text == "Edge of a wall."
    assert not found.problems and {x.page for x in found.lines} == {70}
    assert found.lines[0].text.startswith("Wall of invented bricks not less than 35 kg./Sq.Cm.")
    assert found.chapters == {6: "BRICK WORK"}


def test_an_excel_that_lost_the_zero():
    found = read("04005A 0 Carrying soil 50 m\ncu.m 17.28\n"
                 "4006 4.12 Filling a hole.\ncu.m 99.10\n")
    assert rows(found) == {"04005A": ("cu m", 17.28), "04006": ("cu m", 99.10)}


@pytest.mark.parametrize("end, unit, rate", [
    ("Sqm 10.00", "sq m", 10), ("cu.m\n10.00", "cu m", 10), ("Each 1,02,345.50", "each", 102345.5),
    ("10\nCu.Dm. 604.19", "10 cu dm", 604.19), ("10 Cu.Dm. 602.04", "10 cu dm", 602.04),
    ("Tonne\nCapacity\n228.58", "tonne capacity", 228.58),
    ("Tonne \nCapacity 357.33", "tonne capacity", 357.33), ("cu.m 31.2", "cu m", 31.2),
    ("per floor per cu.m 42.66", "per floor and cu m", 42.66),
    ("per\nfloor\nper\ncu.m\n36.37", "per floor and cu m", 36.37),
    ("No 14684.86", "each", 14684.86)])
def test_units_and_rates(end, unit, rate):
    found = read(f"11001A 0 Some work in steel\nand paint.\n{end}\n11002A 0 Next\nkg 5.00\n")
    assert rows(found) == {"11001A": (unit, rate), "11002A": ("kg", 5)}
    assert found.lines[0].text == "Some work in steel and paint." and not found.problems


def test_a_number_inside_the_text_is_no_rate():
    """Each of these was once read as a price: "each 13", "0.27", "23"."""
    found = read("13005 13.11\nDeduct for glass as in item No. 13\n(A) with putty\nSqm 471.74\n"
                 "13006 0 A 2cm. carpet surfacing with 0.27\ncu.m. of stone chips\nSqm 80.00\n"
                 "13007 0 A shelf 60 cm. wide and\n70 cm high resting on walls 23\ncm. thick\n"
                 "Rmt 933.98\n13008 0 Wool of IS:\n8183\ncu.m 2710.97\n"
                 "13009 0 Sheet of 63.50 x 38.10 x 1.95\nmm\nkg 7.75\n")
    assert rows(found) == {"13005": ("sq m", 471.74), "13006": ("sq m", 80), "13007": ("m", 933.98),
                           "13008": ("cu m", 2710.97), "13009": ("kg", 7.75)}
    assert not found.problems


def test_what_is_not_understood_is_told():
    found = read("27001 0 Turning a river\nEach LS\n27002 0 A pier\ncu.m 5.00\ncu.m 6.00\n"
                 "27003 0 Letters\nPer Letter Per Cm/Ht. 3.15\n27004 0 Bridge\ncu.m 7.00\n"
                 "27004 0 Bridge again\ncu.m 8.00\n", )
    assert rows(found) == {"27003": ("Per Letter Per Cm/Ht.", 3.15), "27004": ("cu m", 7)}
    assert found.doubtful == ["27003"]
    assert found.problems == ["Page 1: 27001 has no rate", "Page 1: 27002 has two rates",
                              "Page 1: 27004 is there twice"]


def test_sizes_at_the_start_of_a_line_are_no_codes():
    found = read("10054 0 A door\n1220 mm wide and\n2000 mm high\nSqm 900.00\n"
                 " CHAPTER- 10 WOOD\n83")
    assert rows(found) == {"10054": ("sq m", 900)}
    assert "1220 mm wide and 2000 mm high" in found.lines[0].text


def test_other_pages_and_other_files():
    assert not official.read(["", "A letter\nof 20.00", "Sr. No Code\n1 M019 Bricks 5.00"]).lines
    with pytest.raises(DrawingError):
        official.pages_of(b"no pdf")
