"""Coloured presentation plans: solid black walls, room sizes, no dimension lines, no scale."""

import pytest

from plan2cad.convert import build_model, mark, read
from plan2cad.model import DOOR, WALL, WINDOW, item_from_dict
from plan2cad.pdf_tokens import tokens
from plan2cad.scale import parse_length, parse_room_size

MM = 7.43  # mm of the real house for each point on the paper: no usual scale
T = 230
# Two rooms above each other on the left, one long room on the right with a glass front.
WALLS = [
    [(0, 0), (T, 0), (T, 8000), (0, 8000)],
    [(T, 7770), (4000, 7770), (4000, 8000), (T, 8000)],
    [(5200, 7770), (8000, 7770), (8000, 8000), (5200, 8000)],
    [(7770, 0), (8000, 0), (8000, 7770), (7770, 7770)],
    [(3287, 0), (3402, 0), (3402, 3000), (3287, 3000)],
    [(3287, 3900), (3402, 3900), (3402, 7770), (3287, 7770)],
    [(T, 3500), (3287, 3500), (3287, 3615), (T, 3615)],
    [(T, 0), (1000, 0), (1000, T), (T, T)],
    [(2200, 0), (3287, 0), (3287, T), (2200, T)],
]
ROOMS = [
    ("BED ROOM", 1700, 2000, 3500 - T, 3057), ("STUDY", 1700, 5700, 7770 - 3615, 3057),
    ("LIVING", 5500, 4000, 7770, 7770 - 3402),
]


def feet(mm):
    half = round(mm / 12.7)
    whole, inches = divmod(half // 2, 12)
    return f"{whole}'-{inches}{chr(189) if half % 2 else ''}\""


def sheet(scale=MM, cover=False, wrong=False, slash=False, floors=()):
    """The plan as PDF, coloured, with furniture, a black frame and a black title block."""
    if floors:  # one page for each, every one at its own place on the paper
        pages = [page(scale, wrong, slash, title, 37.5 * n) for n, title in enumerate(floors)]
    else:
        pages = [page(scale, wrong, slash)]
    return pdf(*(["BT /F1 40 Tf 300 900 Td (THE FIRM) Tj ET 0 0 m 900 900 l S"] * cover), *pages)


def page(scale, wrong, slash, title="", aside=0):
    at = lambda x, y: f"{x / scale + 150 + aside:.3f} {y / scale + 200 + aside:.3f}"  # noqa: E731
    out = []

    def shape(points, fill, stroke="0 0 0"):
        out.append(f"{fill} rg {stroke} RG 0.1 w {at(*points[0])} m "
                   + " ".join(at(*p) + " l" for p in points[1:]) + " h B")

    def line(a, b, pen="0 0 0"):
        out.append(f"{pen} RG 0.1 w {at(*a)} m {at(*b)} l S")

    def box(x, y, w, h, fill):
        shape([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], fill)

    box(-900, -1300, 10000, 10000, "1 1 1")
    box(-900, -1300, 4000, 500, "0 0 0")
    box(T, T, 7540, 7540, "0.82 0.81 0.8")
    for n in range(12):  # a bed, chairs and floor boards
        line((3500, 300 + 90 * n), (7600, 300 + 90 * n), "0.5 0.4 0.3")
        box(400 + 200 * n, 900, 150, 600, "0.36 0.22 0.22")
        box(3700 + 300 * n, 5000, 250, 250, "1 1 1")
    for wall in WALLS:
        shape(wall, "0 0 0")
    for y in (0, 80, T):  # the glass front, from wall to wall
        line((3402, y), (7770, y))
    for y in (0, 80, T):
        line((1000, y), (2200, y))
    for y in (7770, 7850, 8000):
        line((4000, y), (5200, y))
    line((3287, 3000), (3287, 3900))  # a doorway is one line: the edge of the floor
    for name, x, y, high, wide in ROOMS:
        if wrong:
            high, wide = high * (0.7 + x / 9000), wide * 1.3
        name = name.replace(" ", "\\/") if slash else name
        size = f"{feet(wide)} x {feet(high)}"
        out += [f"0 0 0 rg BT /F1 14 Tf {at(x - 400, y + 200)} Td ({name}) Tj ET",
                f"BT /F1 14 Tf {at(x - 600, y)} Td ({size}) Tj ET"]
    if title:
        out.append(f"BT /F1 20 Tf {at(3500, -1000)} Td ({title}) Tj ET")
    return "\n".join(out)


def pdf(*pages):
    kids = " ".join(f"{4 + 2 * n} 0 R" for n in range(len(pages)))
    objects = [
        "<</Type/Catalog/Pages 2 0 R>>",
        f"<</Type/Pages/Kids[{kids}]/Count {len(pages)}>>",
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>",
    ]
    for n, page in enumerate(pages):
        objects += [
            f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 1500 1500]/Contents {5 + 2 * n} 0 R"
            "/Resources<</Font<</F1 3 0 R>>>>>>",
            f"<</Length {len(page)}>>stream\n{page}\nendstream",
        ]
    out, places = b"%PDF-1.4\n", []
    for n, text in enumerate(objects, 1):
        places.append(len(out))
        out += f"{n} 0 obj\n{text}\nendobj\n".encode("latin-1")
    table = "".join(f"{p:010d} 00000 n \n" for p in places)
    return out + (f"xref\n0 {len(places) + 1}\n0000000000 65535 f \n{table}trailer<</Size "
                  f"{len(places) + 1}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF").encode()


@pytest.fixture(scope="module")
def plan():
    result = read(sheet(), "plan.pdf")
    return result, [item_from_dict(i) for i in result["items"]]


def test_room_sizes_alone_give_the_scale(plan):
    scale = plan[0]["scale"]
    assert (scale["source"], scale["proven"], scale["agree"]) == ("rooms", True, 2)
    assert abs(scale["mm_per_unit"] / MM - 1) < 0.002


def test_only_the_black_fill_is_wall(plan):
    result, items = plan
    walls = [i for i in items if i.layer == WALL]
    assert walls and all(i.fill == "0.00,0.00,0.00" for i in walls)
    assert result["areas"][0]["size_m"] == pytest.approx([8, 8], abs=0.03)


def test_openings_and_rooms(plan):
    result, items = plan
    scale, box = result["scale"]["mm_per_unit"], result["areas"][0]["box"]
    model = build_model(items, scale, 3.0, box)
    assert (model.door_count, model.window_count) == (1, 3)
    assert not model.warnings  # with nothing left out and a floor under every room
    assert {i.layer for i in items if i.kind == "poly"} >= {DOOR, WINDOW}
    rooms = {r["name"]: r["area"] for r in mark(items, scale, box)["rooms"]}
    for name, _, _, high, wide in ROOMS[1:2]:
        assert rooms[name] == pytest.approx(high * wide / 1e6, rel=0.01)


def test_sizes_that_do_not_fit_prove_nothing():
    assert read(sheet(wrong=True), "plan.pdf")["scale"]["source"] != "rooms"


def test_opens_at_the_first_plan_after_a_cover():
    content = sheet(cover=True)
    assert read(content, "plan.pdf", 0)["page"] == 2
    assert read(content, "plan.pdf", 1)["page"] == 1


def test_a_backslash_in_a_name():
    texts = [i["text"] for i in read(sheet(slash=True), "plan.pdf")["items"]]
    assert "BED/ROOM" in texts


def test_halves():
    assert parse_length("7'-10\u00bd\"") == pytest.approx(94.5 * 25.4)
    assert parse_room_size("22'-10\u00bd\" x 13'-6\"") == pytest.approx((6972.3, 4114.8))


def test_commands_the_quick_reader_leaves_alone():
    assert tokens(b"1 0 0 -.5 0 0 cm (a\\)b\\101) Tj [(x) -3] TJ <4 1> /N") == [
        1, 0, 0, -0.5, 0, 0, "cm", b"a)bA", "Tj", [b"x", -3], "TJ", b"A"] + tokens(b"/N")
    for hard in (b"BI /W 1 ID x EI", b"(a(b)c) Tj", b"[1 2", b"1-2 0 m", b"/A#20 gs"):
        assert tokens(hard) is None
