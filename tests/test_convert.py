"""End-to-end checks against drawings whose true sizes and contents are known."""

import io
import math

import ezdxf
import pytest

from plan2cad.convert import analyse, build_dxf, build_model, read, relayer_dxf
from plan2cad.dxf_reader import read_dxf
from plan2cad.model import DrawingError, Item, item_from_dict
from plan2cad.scale import MM_PER_POINT, parse_length, parse_room_size
from tests import styles
from tests.plans import house, to_pdf
from tests.score import evaluate


def convert(truth, ratio=100, **options):
    pdf, k, origin = to_pdf(truth, ratio, **options)
    result = read(pdf, "plan.pdf")
    return result, k, origin, [item_from_dict(i) for i in result["items"]]


def check_exact(truth, ratio=100, **options):
    result, k, origin, items = convert(truth, ratio, **options)
    assert result["scale"]["proven"]
    score = evaluate(truth, result, k, origin)
    assert score["scale"] == pytest.approx(1, abs=1e-4)
    assert score["worst_mm"] < 0.5
    for layer in ("A-WALL", "A-DOOR", "A-GLAZ"):
        assert score["recall"][layer] > 0.99
        assert score["precision"][layer] > 0.99
    model = build_model(items, result["scale"]["mm_per_unit"], 3.0)
    assert (model.door_count, model.window_count) == (truth.doors, truth.windows)
    assert model.width_m * 1000 == pytest.approx(truth.size[0], abs=1)
    assert model.length_m * 1000 == pytest.approx(truth.size[1], abs=1)
    return result


@pytest.mark.parametrize("seed", [2000, 2001, 2002])
@pytest.mark.parametrize("options", [
    {}, {"one_pen": True}, {"one_pen": True, "chords": True}, {"one_pen": True, "digits": 2},
    {"layers": {"A-WALL": "WALLS"}}, {"rotate": 90, "one_pen": True},
], ids=str)
def test_plans_come_back_exact(seed, options):
    truth = house(seed)
    if options.get("rotate"):  # position differs on a turned sheet; counts and size must not
        result, _, _, items = convert(truth, **options)
        model = build_model(items, result["scale"]["mm_per_unit"], 3.0)
        assert (model.door_count, model.window_count) == (truth.doors, truth.windows)
        assert sorted((model.width_m, model.length_m)) == pytest.approx(
            sorted(v / 1000 for v in truth.size), abs=0.001)
        assert result["issues"] == []
    else:
        assert check_exact(truth, **options)["issues"] == []


@pytest.mark.parametrize("style", [
    styles.open_ends, styles.three_line_windows, styles.thick_leaves])
def test_other_drafting_styles(style):
    for seed in (2003, 2004):
        check_exact(style(house(seed)), one_pen=True)


def test_feet_and_inches():
    check_exact(house(2005, imperial=True), ratio=48)


def test_resized_sheet_ignores_the_printed_scale():
    result = check_exact(house(2006), resize=0.93, note="SCALE 1:100")
    assert "does not match" in result["scale"]["note"]


def test_every_wrong_dimension_is_reported():
    for seed in range(2000, 2008):
        truth, changed = styles.wrong_dimension(house(seed))
        result, *_ = convert(truth)
        wrong = [i for i in result["issues"] if i["kind"] == "dimension"]
        assert len(wrong) == 1 and changed in wrong[0]["message"]
        assert result["scale"]["mm_per_unit"] == pytest.approx(100 * MM_PER_POINT)


def test_scale_is_never_guessed():
    truth = styles.no_dimensions(house(2000))
    result, *_ = convert(truth)
    assert result["scale"]["mm_per_unit"] is None
    result, *_ = convert(truth, note="SCALE 1:100")
    assert result["scale"]["mm_per_unit"] == pytest.approx(100 * MM_PER_POINT)
    assert result["scale"]["proven"] is False


def test_user_scale_wins():
    result, k, _, items = convert(styles.no_dimensions(house(2000)))
    again = analyse(items, chosen=k)
    assert again["scale"]["source"] == "user"
    assert any(i["layer"] == "A-WALL" for i in again["items"])


def test_unexplained_gap_is_reported():
    result, *_ = convert(styles.missing_door(house(2001)))
    assert [i["kind"] for i in result["issues"]].count("opening") == 1


def test_hidden_pdf_layers_are_left_out():
    truth = house(2000)
    result, *_ = convert(truth, layers={}, hide=())
    layers = {"A-WALL": "A-WALL"}
    shown, *_ = convert(truth, layers=layers)
    hidden, *_ = convert(truth, layers=layers, hide=("A-ANNO-TEXT",))
    assert any(i["text"] == "LIVING ROOM" for i in shown["items"])
    assert not any(i["text"] == "LIVING ROOM" for i in hidden["items"])


def test_dxf_export_is_true_size_and_layered():
    truth = house(2000)
    result, _, _, items = convert(truth)
    doc = ezdxf.read(io.StringIO(build_dxf(items, result["scale"]["mm_per_unit"]).decode()))
    assert doc.header["$INSUNITS"] == 4
    walls = [e for e in doc.modelspace().query("LINE") if e.dxf.layer == "A-WALL"]
    longest = max(e.dxf.start.distance(e.dxf.end) for e in walls)
    known = max(math.dist(*d[0]) for la, kind, d in truth.items if la == "A-WALL")
    assert longest == pytest.approx(known, abs=0.2)
    assert not doc.audit().has_errors
    words = {e.dxf.text for e in doc.modelspace().query("TEXT")}
    assert "LIVING ROOM" in words


def sample_dxf(insunits=4):
    truth = house(2002)
    result, _, _, items = convert(truth)
    doc = ezdxf.read(io.StringIO(build_dxf(items, result["scale"]["mm_per_unit"]).decode()))
    doc.header["$INSUNITS"] = insunits
    for entity in doc.modelspace():
        if entity.dxf.layer == "A-WALL":
            entity.dxf.layer = "Brickwork"
    stream = io.StringIO()
    doc.write(stream)
    return truth, stream.getvalue().encode()


def test_dxf_input_keeps_geometry_untouched():
    truth, content = sample_dxf()
    result = read(content, "plan.DXF")
    items = [item_from_dict(i) for i in result["items"]]
    model = build_model(items, result["scale"]["mm_per_unit"], 3.0)
    assert (model.door_count, model.window_count) == (truth.doors, truth.windows)

    def lines(data):
        doc = ezdxf.read(io.StringIO(data.decode()))
        return [(tuple(e.dxf.start), tuple(e.dxf.end), e.dxf.layer)
                for e in doc.modelspace().query("LINE")]

    before, after = lines(content), lines(relayer_dxf(content, items))
    assert [x[:2] for x in before] == [x[:2] for x in after]
    assert {b[2] for a, b in zip(before, after) if a[2] == "Brickwork"} == {"A-WALL"}


def test_dxf_with_wrong_unit_setting_is_corrected():
    truth, content = sample_dxf(insunits=1)  # says inches, is millimetres
    result = read(content, "plan.dxf")
    assert result["scale"]["mm_per_unit"] == pytest.approx(1, abs=1e-3)
    assert "unit setting" in result["scale"]["note"]


@pytest.mark.parametrize(("text", "mm"), [
    ("12'-6\"", 3810), ("12' 6 1/2\"", 3822.7), ("12’-0”", 3657.6), ("9'", 2743.2), ("9\"", 228.6),
    ("4 1/2\"", 114.3), ("3600", 3600), ("3.60 M", 3600), ("360 cm", 3600), ("2.4", 2400),
    ("BED ROOM", None), ("D1", None), ("12", None), ("0'-0\"", None), ("1/0\"", None),
])
def test_parse_length(text, mm):
    assert parse_length(text) == (pytest.approx(mm) if mm else None)


def test_parse_room_size():
    assert parse_room_size("12'0\" X 10'6\"") == pytest.approx((3657.6, 3200.4))
    assert parse_room_size("3600 x 3000") == (3600, 3000)
    assert parse_room_size("BOX ROOM") is None


@pytest.mark.parametrize(("name", "content", "message"), [
    ("a.dwg", b"x", "not a DWG"), ("a.jpg", b"x", "Save it as JPG or PNG"),
    ("a.txt", b"x", "DWG, DXF, IFC or PDF"), ("a.pdf", b"x", "read as a PDF"),
    ("a.dxf", b"x", "read as a DXF"),
])
def test_bad_files(name, content, message):
    with pytest.raises(DrawingError, match=message):
        read(content, name)


def _dxf(draw, unit: int) -> bytes:
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = unit
    draw(doc, doc.modelspace())
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode()


def _box(page, layer, x0, y0, x1, y1):
    page.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True,
                        dxfattribs={"layer": layer})


@pytest.mark.parametrize("unit", [0, 6])
def test_missing_or_impossible_unit_is_guessed_and_said(unit):
    def draw(doc, page):
        _box(page, "WALLS", 0, 0, 9000, 7000)
        _box(page, "WALLS", 230, 230, 8770, 6770)

    scale = read(_dxf(draw, unit), "a.dxf")["scale"]
    assert scale["mm_per_unit"] == 1 and not scale["proven"] and "millimetres" in scale["note"]


def test_block_with_zero_scale_is_read():
    def draw(doc, page):
        inner = doc.blocks.new("INNER")
        inner.add_line((0, 0), (900, 0))
        outer = doc.blocks.new("OUTER")
        outer.add_blockref("INNER", (0, 0), dxfattribs={"zscale": 0})
        page.add_blockref("OUTER", (100, 100), dxfattribs={"zscale": 0})
        _box(page, "WALLS", 0, 0, 9000, 7000)

    items = read(_dxf(draw, 4), "a.dxf")["items"]
    assert any(i["pts"] == [[100, 100], [1000, 100]] or i["pts"] == [(100, 100), (1000, 100)]
               for i in items)


def test_room_outlines_with_openings_are_the_walls():
    def draw(doc, page):
        _box(page, "ROOMS-DAY", 0, 0, 5000, 4000)
        _box(page, "ROOMS-NIGHT", 5000, 0, 9000, 4000)
        for x in (1000, 6000):
            for y in (0, 4000):
                page.add_line((x, y), (x + 1200, y), dxfattribs={"layer": "WINDOWS"})

    items = read(_dxf(draw, 4), "a.dxf")["items"]
    assert sum(i["layer"] == "A-WALL" for i in items) == 2


@pytest.mark.parametrize("header", ["", "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n6\n0\nENDSEC\n",
                                    "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1021\n0\nENDSEC\n"])
def test_file_of_a_small_program_without_markers_is_read(header):
    shape = "0\nLWPOLYLINE\n8\nWALLS\n90\n4\n70\n1\n"
    for x, y in ((0, 0), (8, 0), (8, 6), (0, 6)):
        shape += f"10\n{x}\n20\n{y}\n"
    text = f"{header}0\nSECTION\n2\nENTITIES\n{shape}0\nENDSEC\n0\nEOF\n"
    result = read(text.encode(), "a.dxf")
    assert len(result["items"][0]["pts"]) == 4 and result["scale"]["mm_per_unit"] == 1000


def _sized(sizes, scale_note=None, small_arcs=0, per_point=17.638888888888889):
    """Dimension lines with their numbers, and arcs of 5 points such as chair backs."""
    items, y = [], 0.0
    for size in sizes:
        length = size / per_point
        items.append(Item(len(items), "poly", [(0.0, y), (length, y)]))
        items.append(Item(len(items), "text", [(length / 2 - 8, y + 1)], text=str(size), h=5, w=16))
        y += 40
    if scale_note:
        items.append(Item(len(items), "text", [(0.0, -90.0)], text=scale_note, h=5, w=60))
    for n in range(small_arcs):
        items.append(Item(len(items), "arc", c=(900.0 + 20 * n, 900.0), r=5.0, a0=0, a1=90))
    return items


def test_small_arcs_do_not_turn_millimetres_into_centimetres():
    sizes = [4800, 3000, 3600, 7145, 1500, 1200, 4600]
    for note in (None, "Scale 1:50 @ A1"):
        scale = analyse(_sized(sizes, note, small_arcs=60))["scale"]
        assert scale["proven"] and scale["mm_per_unit"] == pytest.approx(17.6389, rel=1e-4)


def test_printed_scale_decides_for_centimetres():
    items = _sized([480, 300, 360, 715, 150], "Scale 1:50", per_point=1.7638888889)
    scale = analyse(items)["scale"]
    assert scale["proven"] and scale["mm_per_unit"] == pytest.approx(17.6389, rel=1e-4)


def test_wall_thicknesses_do_not_outvote_the_long_sizes():
    items = _sized([7493, 7379, 4988, 4185, 3308])
    for n, size in enumerate([127, 146, 121, 86, 133, 70, 117, 102]):  # fit no line nearby
        x = 1000.0 + 60 * n
        items.append(Item(len(items), "poly", [(x, 0.0), (x + 23 + 3 * n, 0.0)]))
        items.append(Item(len(items), "text", [(x + 6, 1.0)], text=str(size), h=5, w=10))
    scale = analyse(items)["scale"]
    assert scale["proven"] and scale["mm_per_unit"] == pytest.approx(17.6389, rel=1e-4)


@pytest.mark.parametrize("wrong", [
    {"kind": "circle", "c": [0, 0], "r": -5}, {"kind": "circle", "c": [0, 0], "r": 0},
    {"kind": "circle", "r": 5}, {"kind": "arc", "c": [0, 0], "r": -1, "a0": 0, "a1": 90},
    {"kind": "arc", "c": [0, 0], "r": 0, "a0": 0, "a1": 90},
    {"kind": "poly", "pts": [[1, 1]], "closed": True}, {"kind": "poly", "pts": [[1, 1]]},
    {"kind": "poly", "pts": [[1, 1], [1, 1], [1, 1]], "closed": True},
    {"kind": "poly", "pts": [[0, 0], [5, 0], [0, 0]], "closed": True},
    {"kind": "poly", "pts": []}, {"kind": "text", "text": "a"}, {"kind": "star", "pts": [[0, 0]]},
    {"kind": "circle", "c": [0, 0], "r": float("nan")},
    {"kind": "poly", "pts": [[0, 0], [1e13, 0]]},
    {"kind": "circle", "c": [0, float("inf")], "r": 1}])
def test_impossible_shapes_are_refused(wrong):
    """Found by an independent check of version 0.2.0: a circle of negative size came through."""
    with pytest.raises(DrawingError, match="not valid"):
        item_from_dict({"id": 1, **wrong})


def test_possible_shapes_are_kept():
    for good in ({"kind": "circle", "c": [0, 0], "r": 1e-3}, {"kind": "text", "pts": [[0, 0]]},
                 {"kind": "poly", "pts": [[0, 0], [5, 0]]},
                 {"kind": "poly", "pts": [[0, 0], [5, 0], [5, 5]], "closed": True},
                 {"kind": "arc", "c": [0, 0], "r": 2, "a0": 350, "a1": 10}):
        assert item_from_dict({"id": 1, **good}).kind == good["kind"]


def test_damaged_shapes_in_a_file_are_left_out_and_counted():
    """One of them must not stop the whole drawing, and nothing of it may be drawn."""
    doc = ezdxf.new("R2010", units=6)
    space = doc.modelspace()
    space.add_line((0, 0), (5, 0))
    space.add_circle((1, 1), 2)
    for radius in (0, -3):
        space.add_circle((1, 1), radius)
        space.add_arc((1, 1), radius, 0, 90)
    space.add_lwpolyline([(1, 1)], close=True)
    out = io.StringIO()
    doc.write(out)
    found = read_dxf(out.getvalue().encode())
    assert [i.kind for i in found["items"]] == ["poly", "circle"]
    assert [i.id for i in found["items"]] == [0, 1] and found["skipped"]["damaged shape"] == 4
