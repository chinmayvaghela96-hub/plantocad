"""Independent checks of plan coordinates and quantities, using small in-memory drawings."""

import io
import math
import random
import re
from collections import Counter

import ezdxf
import pytest
import shapely
from shapely.errors import GEOSException
from shapely.geometry import LineString, Polygon, box

from plan2cad import building, dwg, dxf_reader, ifc, mend, pdf_reader, scale, storeys, tidy, working
from plan2cad import cad_export as cad
from plan2cad.model import HOLE, DrawingError, Item, item_from_dict, usable


@pytest.mark.parametrize("label, inches", [
    ('1/2"', 0.5), ('½″', 0.5), ('६ १ / २″', 6.5), ("૩ ft ૨½ in", 38.5),
    ('2′-11 3/4″', 35.75), ('5\'-11/16"', 60.6875), ('3.5 in', 3.5),
])
def test_fraction(label, inches):
    assert scale.parse_length(label) == pytest.approx(25.4 * inches)


@pytest.mark.parametrize("label", ['2 1/0"', '2 1/00"', '2 १/०″', "9" * 400 + "m"])
def test_bad_dimension(label):
    assert scale.parse_length(label) is None


def test_written_scale():
    # 1.5 inches on paper for a foot on site means eight times real paper size.
    note = Item(0, "text", text='1 1/2" = 1\'')
    assert scale.scale_note([note]) == pytest.approx(8 * 25.4 / 72)


def test_basement():
    assert storeys.level_of("Second basement floor plan") == -2


def test_sloped_circle():
    doc = ezdxf.new()
    # In the YZ plane all points project onto the same vertical line in plan.
    doc.modelspace().add_circle((0, 0), 3, dxfattribs={"extrusion": (1, 0, 0)})
    ring, = dxf_reader.read_doc(doc)["items"]
    assert max(abs(x) for x, _ in ring.outline_points()) == pytest.approx(0)
    assert max(y for _, y in ring.outline_points()) == pytest.approx(3)


def test_full_turn():
    doc = ezdxf.new()
    doc.modelspace().add_arc((0, 0), 3, 0, 360)
    arc, = dxf_reader.read_doc(doc)["items"]
    assert min(x for x, y in arc.outline_points()) == pytest.approx(-3)


def test_block_at_survey_origin():
    doc = ezdxf.new()
    doc.blocks.new("A").add_line((0, 0), (100000, 0))
    for n in range(8):
        doc.modelspace().add_blockref("A", (1e9, n), dxfattribs={"rotation": 60})
    for line in dxf_reader.read_doc(doc)["items"]:
        # 100 m in mm projected at 60 degrees.
        assert line.pts[1][0] - 1e9 == pytest.approx(50000, abs=1e-6)
        assert math.dist(*line.pts) == pytest.approx(100000, abs=1e-6)


def test_nested_block():
    doc = ezdxf.new()
    doc.blocks.new("A", base_point=(2, 3)).add_line((2, 3), (3, 3))
    doc.blocks.new("B").add_blockref("A", (1, 1), dxfattribs={"rotation": 45})
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"xscale": -2, "yscale": 3})
    line, = dxf_reader.read_doc(doc)["items"]
    assert line.pts[0] == pytest.approx((-2, 3))
    assert line.pts[1] == pytest.approx((-2 - math.sqrt(2), 3 + 3 / math.sqrt(2)))
    assert cad._read_linework(doc).by_layer["0"][0][1] == pytest.approx(line.pts[1])


def test_closed_curve():
    doc = ezdxf.new()
    doc.modelspace().add_ellipse((0, 0), (4, 0), 0.5)
    ring, = dxf_reader.read_doc(doc)["items"]
    assert ring.closed
    assert len(cad._read_linework(doc).closed["0"]) == 1


def test_block_limit():
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (1, 0))
    block = doc.blocks.new("R")
    block.add_blockref("R", (1, 0))
    doc.modelspace().add_blockref("R", (0, 0))
    assert dxf_reader.read_doc(doc)["skipped"]


def test_damaged_spline():
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (1, 0))
    doc.modelspace().add_spline()
    assert dxf_reader.read_doc(doc)["skipped"]


def test_damaged_block_copy():
    doc = ezdxf.new()
    doc.blocks.new("A").add_line((0, 0), (1, 1))
    for n in range(8):
        doc.modelspace().add_blockref("A", (1e15 if n == 0 else n, 0))
    result = dxf_reader.read_doc(doc)
    assert len(result["items"]) == 7 and result["skipped"]


def test_duplicate_levels():
    text = ifc.write([ifc.Storey("Flat", z, [], rooms=[("Room", box(0, 0, 3, 2))])
                      for z in (0, 3)])
    ids = re.findall(r"=IFC\w+\('([A-Za-z0-9_$]{22})'", text)
    assert len(ids) > 5 and len(set(ids)) == len(ids)


def test_zero_repeats():
    with pytest.raises(DrawingError):
        building.build([{"name": "Ground", "items": [Item(
            0, "poly", [(0, 0), (4000, 0), (4000, 3000), (0, 3000)], closed=True, layer="A-WALL"
        )], "mm_per_unit": 1, "times": 0}])


def _pdf(commands, attrs="", form=None):
    stream = commands.encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /MediaBox [10 20 210 140] /Parent 2 0 R {attrs} /Contents 4 0 R "
         "/Resources << /Font << /F1 5 0 R >> /XObject << /X 6 0 R >> >> >>").encode(),
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    if form:
        objects.append(b"<< /Type /XObject /Subtype /Form /BBox [0 0 20 10] "
                       b"/Matrix [2 0 0 3 60 50] /Length %d >>\nstream\n%s\nendstream"
                       % (len(form), form))
    else:
        objects[2] = objects[2].replace(b"/XObject << /X 6 0 R >>", b"")
    data, offsets = b"%PDF-1.7\n", []
    for n, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (n, obj)
    start = len(data)
    count = len(objects) + 1
    data += b"xref\n0 %d\n0000000000 65535 f \n" % count
    data += b"".join(b"%010d 00000 n \n" % n for n in offsets)
    return data + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (count, start)


@pytest.mark.parametrize("turn, size, ends", [
    (0, (100, 60), [(0, 10), (60, 10)]),
    (90, (60, 100), [(10, 100), (10, 40)]),
    (180, (100, 60), [(100, 50), (40, 50)]),
    (270, (60, 100), [(50, 0), (50, 60)]),
])
def test_page_window(turn, size, ends):
    # Visible sheet spans (30,40)..(130,100). Turn the paper clockwise about its centre.
    data = _pdf("10 50 m 90 50 l S 12 25 m 16 25 l S",
                f"/CropBox [30 40 130 100] /Rotate {turn}")
    page = pdf_reader.read_pdf(data)
    assert page["size"] == size
    line, = page["items"]
    assert line.pts == ends


def test_page_units():
    page = pdf_reader.read_pdf(_pdf("20 30 m 40 30 l S", "/UserUnit 2"))
    assert page["size"] == (400, 240)
    assert page["items"][0].pts == [(20, 20), (60, 20)]


def test_text_rise():
    data = _pdf("BT /F1 10 Tf 3 Ts 0 1 -1 0 50 50 Tm (A) Tj ET")
    word, = pdf_reader.read_pdf(data)["items"]
    # Local up is left on the page. Subtract the sheet origin after the 3 point rise.
    assert word.pts == [(37, 30)]


@pytest.mark.parametrize("paint, hole", [("f*", True), ("f", False)])
def test_fill_rule(paint, hole):
    rings = pdf_reader.read_pdf(_pdf(f"20 30 80 80 re 30 40 20 20 re {paint}"))["items"]
    assert sum(r.fill.endswith(HOLE) for r in rings) == int(hole)


def test_clipped_fill():
    page = pdf_reader.read_pdf(_pdf("40 50 20 20 re W n 20 30 80 80 re f"))
    fill, = page["items"]
    assert fill.closed and Polygon(fill.pts).area == 400


def test_open_fill():
    fill, = pdf_reader.read_pdf(_pdf("20 30 m 40 30 l 40 40 l f"))["items"]
    assert fill.closed and Polygon(fill.pts).area == 100


def test_distinct_outlines():
    items = pdf_reader.read_pdf(_pdf("20 30 m 40 30 l 40 40 l S 20 30 m 40 30 l 40 40 l s"))
    assert sorted(i.closed for i in items["items"]) == [False, True]


def test_fraction_superscript():
    # A superscript is a digit but cannot be parsed as a decimal integer.
    labels = [("5", 0, 0), ("1", 10, 5), ("²", 10, -5), ('"', 15, 0)]
    words = [Item(i, "text", [(x, y)], text=t, w=10, h=10)
             for i, (t, x, y) in enumerate(labels)]
    assert len(tidy.tidy(words)) == 4


def test_short_dash():
    # A rejected 3-dash arc must leave its neighbouring short stroke intact.
    def at(a):
        return 100 * math.cos(a), 100 * math.sin(a)

    items = [Item(i, "poly", [at(a), at(a + 0.05)]) for i, a in enumerate((0, 0.08, 0.16))]
    items += [Item(3, "poly", [at(0.23), at(0.235)]),
              Item(4, "poly", [(0, 0), (4, 0)])]
    assert len(tidy.tidy(items)) == 5


def test_off_layer():
    data = b"0\nSECTION\n2\nTABLES\n0\nLAYER\n2\nOFF\n420\n16711680\n62\n-7\n0\nENDSEC\n0\nEOF\n"
    assert b"62\n-10\n" in dwg._plain_colors(data)


def test_paper_space():
    doc = ezdxf.new()
    doc.units = 2
    doc.modelspace().add_line((0, 0), (1, 0))
    doc.paperspace().add_line((0, 0), (10, 0))
    result = dxf_reader.read_dxf(dxf_reader.dump(doc))
    assert result["mm_per_unit"] == pytest.approx(304.8)
    line, = result["items"]
    assert line.pts == [(0, 0), (1, 0)]


@pytest.mark.parametrize("height", [0, -1, float("nan"), float("inf"), "three"])
def test_impossible_height(height):
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (5, 0), dxfattribs={"layer": "WALL"})
    with pytest.raises(cad.CadConversionError):
        cad.convert_dxf(dxf_reader.dump(doc), unit="m", wall_height_m=height)


def test_bad_unit():
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (5, 0), dxfattribs={"layer": "WALL"})
    with pytest.raises(cad.CadConversionError):
        cad.convert_dxf(dxf_reader.dump(doc), unit="meters")


def test_nested_export():
    doc = ezdxf.new()
    doc.blocks.new("A").add_line((0, 0), (1, 0))
    doc.blocks.new("B").add_blockref("A", (0, 0), dxfattribs={"rotation": 45})
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"xscale": -2, "yscale": 3})
    assert cad._read_linework(doc).by_layer["0"][0][1] == pytest.approx(
        (-math.sqrt(2), 3 / math.sqrt(2)))


def test_closed_export():
    doc = ezdxf.new()
    doc.modelspace().add_circle((0, 0), 3)
    doc.modelspace().add_ellipse((0, 0), (4, 0), 0.5)
    assert len(cad._read_linework(doc).closed.get("0", [])) == 2


def test_survey_angle():
    doc = ezdxf.new()
    doc.blocks.new("A").add_line((0, 0), (100000, 0))
    for n in range(8):
        doc.modelspace().add_blockref("A", (1e9, n), dxfattribs={"rotation": 45})
    for line in dxf_reader.read_doc(doc)["items"]:
        assert line.pts[1][0] - 1e9 == pytest.approx(100000 / math.sqrt(2), abs=1e-6)


def test_small_sweep():
    def at(a):
        return 50 * math.cos(a), 50 * math.sin(a)

    items = [Item(i, "poly", [at(a), at(a + 0.05)]) for i, a in enumerate((0, 0.08, 0.16))]
    items += [Item(3, "poly", [at(0.23), at(0.24)]), Item(4, "poly", [(0, 0), (4, 0)])]
    assert len(tidy.tidy(items)) == 5


@pytest.mark.parametrize("width_first", [True, False])
def test_panel_axis(width_first):
    coords = [(0, 0), (1, 0), (1, 0.2), (0, 0.2)]
    if not width_first:
        coords = coords[1:] + coords[:1]
    opening = cad.Opening("door", Polygon(coords), 1)
    panel = cad._opening_solids(opening, 1, 3)[-1]
    # The panel is 40 mm thick and runs across the metre-wide opening.
    assert panel.polygon.bounds == pytest.approx((0, 0.08, 1, 0.12))


def test_invalid_ifc_number():
    with pytest.raises(DrawingError):
        ifc.write([ifc.Storey("Ground", float("nan"), [])])


def test_unprinted_viewports():
    from tests.test_working import made

    _, sheets, scale_mm = made(2000)
    sheets["items"].append(Item(99999, "poly", [(0, 0), (3, 0), (0, 4)],
                                closed=True, layer="A-WALL"))
    doc = ezdxf.read(io.StringIO(working.to_dxf(sheets, scale_mm).decode()))
    assert doc.units == 4
    assert not doc.layers.get("A-SHEET-VIEW").dxf.plot
    assert all(e.dxf.layer in doc.layers for e in doc.modelspace())
    assert any(e.closed for e in doc.modelspace().query('LWPOLYLINE[layer=="A-WALL"]'))
    for sheet in sheets["sheets"]:
        layout = doc.paperspace(f"{sheet.number} {sheet.title}")
        ports = [v for v in layout.query("VIEWPORT") if v.dxf.id != 1]
        assert len(ports) == len(sheet.places)
        for port, place in zip(ports, sheet.places):
            assert port.dxf.view_height / port.dxf.height == pytest.approx(place.scale)
            assert port.dxf.layer == "A-SHEET-VIEW"


def test_nonuniform_bulge():
    doc = ezdxf.new()
    block = doc.blocks.new("A")
    block.add_lwpolyline([(0, 0, 1), (2, 0, 0)], format="xyb")
    doc.modelspace().add_blockref("A", (0, 0), dxfattribs={"xscale": -2, "yscale": 3})
    points = [p for i in dxf_reader.read_doc(doc)["items"] for p in i.outline_points()]
    # Unit semicircle below the diameter. Reflect and stretch about (0,0).
    assert min(y for x, y in points) == pytest.approx(-3, abs=0.01)
    for x, y in points:
        assert ((x + 2) / 2) ** 2 + (y / 3) ** 2 == pytest.approx(1)


def test_array_inside_insert():
    doc = ezdxf.new()
    doc.blocks.new("A").add_line((0, 0), (1, 0))
    doc.blocks.new("B").add_blockref("A", (0, 0), dxfattribs={
        "column_count": 2, "column_spacing": 5})
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"xscale": 2, "yscale": 3})
    assert sorted(i.pts[0][0] for i in dxf_reader.read_doc(doc)["items"]) == [0, 10]


def test_flat_spline():
    doc = ezdxf.new()
    # Four Bezier controls, one clamped span. Symmetry puts the apex at (2,3).
    doc.modelspace().add_open_spline([(0, 0), (0, 4), (4, 4), (4, 0)])
    line, = dxf_reader.read_doc(doc)["items"]
    assert line.pts[len(line.pts) // 2] == pytest.approx((2, 3))


def test_rejected_arc_keeps_its_tail():
    def at(a):
        return 50 * math.cos(a), 50 * math.sin(a)

    # Three 8-point chords of a 34 degree arc, followed by a half-point stroke.
    items = [Item(i, "poly", [at(a), at(a + 0.16)]) for i, a in enumerate((0, 0.22, 0.44))]
    items += [Item(3, "poly", [at(0.63), at(0.64)]), Item(4, "poly", [(0, 0), (4, 0)])]
    assert len(tidy.tidy(items)) == 5


def test_shx_crop():
    note = "/Annots [<< /T (AutoCAD SHX Text) /Contents (300) /Rect [45 50 60 54] >> " \
           "<< /T (AutoCAD SHX Text) /Contents (999) /Rect [12 25 22 29] >>]"
    data = _pdf("40 40 m 50 60 l S", f"/CropBox [30 40 130 100] /Rotate 90 {note}")
    labels = [i for i in pdf_reader.read_pdf(data)["items"] if i.kind == "text"]
    assert [i.text for i in labels] == ["300"]
    assert labels[0].text_center() == pytest.approx((12, 77.5))


def test_mirrored_matrix():
    # Scale by (-2,3), then translate by (100,40) and subtract the sheet origin.
    data = _pdf("q -2 0 0 3 100 40 cm 4 5 m 10 12 l S Q 20 25 m 40 25 l S")
    a, b = pdf_reader.read_pdf(data)["items"]
    assert a.pts == [(82, 35), (70, 56)]
    assert b.pts == [(10, 5), (30, 5)]


def test_zero_wall():
    floor = {"name": "Ground", "items": [Item(
        0, "poly", [(0, 0), (4000, 0), (4000, 3000), (0, 3000)], closed=True, layer="A-WALL"
    )], "mm_per_unit": 1}
    with pytest.raises(DrawingError):
        building.build([floor], wall_height_m=0)


def test_zero_wall_sheet():
    from tests.test_working import made

    with pytest.raises(DrawingError):
        made(2000, wall_height_m=0)


def test_dimension_row():
    # Only the lower line is 100 long. Both lines are close enough to be candidates.
    label = Item(2, "text", [(-10, -5)], text="100", w=20, h=10)
    items = [Item(0, "poly", [(-50, -8), (50, -8)]),
             Item(1, "poly", [(-60, 8), (60, 8)]), label]
    matches = scale.match_dimensions(items)
    rows, used = scale.check_dimensions(matches, 1)
    assert used == {0}
    assert rows[0]["line"] == items[0].pts
    spans = scale.stretches(label, 100, scale.lines_of(items))
    assert [s["line"] for s in spans] == [i.pts for i in items[:2]]


def test_cad_scale_is_not_paper():
    items = [Item(0, "text", [(0, 0)], text="Scale 1:100")]
    assert scale.find_scale(items, [], None, cad=True)["mm_per_unit"] is None


def test_cad_exact_scale():
    # Three lines of 100 units, each marked 3530 mm. No PDF points in a DXF.
    matches = [scale.Match(Item(n, "text"), 3530, [(100, -50, 50, [n])], (1, 0), 0)
               for n in range(3)]
    assert scale.find_scale([], matches, None, cad=True)["mm_per_unit"] == pytest.approx(35.3)


@pytest.mark.parametrize("label", ["1.52 [5′]", "5′ [1.52]", "1.52 [5 ft]"])
def test_dual_units(label):
    assert scale.parse_length(label) == 1520


def test_basement_name():
    assert storeys.level_of(storeys.tidy_name("Second basement floor plan")) == -2


def test_clipped_segments_and_beziers():
    rng = random.Random(42)
    for origin in (0, 1e6):
        for _ in range(80):
            controls = [(origin + rng.uniform(-100, 100), rng.uniform(-90, 90)) for _ in range(4)]
            rect = (origin - 40, -30, origin + 20, 50)
            ref = LineString(controls[:2]).intersection(box(*rect))
            actual = pdf_reader._clip_segment(*controls[:2], rect)
            assert (actual is None) == ref.is_empty
            if actual:
                assert LineString(actual).hausdorff_distance(ref) < 1e-8
            for n, point in enumerate(pdf_reader._bezier(controls, 8)):
                # de Casteljau construction by cutting the control polygon three times.
                row = controls
                while len(row) > 1:
                    row = [tuple(a + (b - a) * n / 8 for a, b in zip(p, q))
                           for p, q in zip(row, row[1:])]
                assert math.dist(point, row[0]) < 1e-8


def test_random_block_points():
    rng = random.Random(384)
    doc = ezdxf.new()
    doc.blocks.new("A", base_point=(10, 7)).add_line((10, 7), (13, 11))
    target = []
    for n in range(32):
        block = doc.blocks.new(f"B{n}")
        angle, turn = rng.uniform(-180, 180), rng.uniform(-180, 180)
        block.add_blockref("A", (2, 3), dxfattribs={"rotation": angle})
        sx, sy = rng.choice([-1, 1]) * rng.uniform(1, 5), rng.uniform(-4, -1)
        offset = rng.choice([0, 1e6])
        doc.modelspace().add_blockref(block.name, (offset, -offset), dxfattribs={
            "xscale": sx, "yscale": sy, "rotation": turn, "layer": "Walls"})

        def rotate(z, degrees):
            return z * complex(math.cos(math.radians(degrees)), math.sin(math.radians(degrees)))

        p = rotate(3 + 4j, angle) + (2 + 3j)
        q = rotate(complex(sx * p.real, sy * p.imag), turn) + complex(offset, -offset)
        target.append((q.real, q.imag))
    items = dxf_reader.read_doc(doc)["items"]
    segments = cad._read_linework(doc).by_layer["Walls"]
    for item, segment, expected in zip(items, segments, target, strict=True):
        assert item.src == "Walls"
        assert math.dist(item.pts[-1], expected) < 1e-8
        assert math.dist(segment[1], expected) < 1e-8


def test_random_walls_and_mesh():
    rng = random.Random(85)
    for origin in (0, 1e6):
        for _ in range(30):
            long, wide = rng.uniform(2, 20000), rng.uniform(0.1, 0.35)
            a = rng.uniform(-math.pi, math.pi)
            dx, dy = long * math.cos(a), long * math.sin(a)
            x, y = origin - dy * wide / long, origin + dx * wide / long
            run, = cad._pair_walls([((origin, origin), (origin + dx, origin + dy)),
                                    ((x + dx, y + dy), (x, y))])
            assert run.thickness == pytest.approx(wide, abs=1e-8)
            assert run.footprint.area == pytest.approx(wide * long, rel=1e-7)
            # The inner ring removes 2 square metres. Count every edge in both directions.
            region = box(origin, 0, origin + long, 5).difference(box(origin + 0.2, 1,
                                                                    origin + 1.2, 3))
            solid = cad._Solid("floor", "floor", region, -0.1, 0)
            points, faces = cad._mesh(solid)
            edges = Counter((i, j) for face in faces for i, j in zip(face, face[1:] + face[:1]))
            assert all(edges[j, i] == count == 1 for (i, j), count in edges.items())
            caps = [Polygon([points[i][:2] for i in face]) for face in faces
                    if all(points[i][2] == 0 for i in face)]
            assert sum(p.area for p in caps) == pytest.approx(long * 5 - 2)


def test_array_symbol_limit(monkeypatch):
    monkeypatch.setattr(cad, "_MAX_SEGMENTS", 1)
    doc = ezdxf.new()
    doc.blocks.new("D1").add_line((0, 0), (1, 0))
    doc.modelspace().add_blockref("D1", (0, 0), dxfattribs={
        "column_count": 2, "column_spacing": 5})
    with pytest.raises(cad.CadConversionError):
        cad._read_linework(doc)


@pytest.mark.parametrize("repeat", [1, 8])
def test_reflected_arc(repeat):
    doc = ezdxf.new()
    doc.blocks.new("A").add_arc((1, 2), 3, 0, 90)
    for i in range(repeat):
        doc.modelspace().add_blockref("A", (10, i), dxfattribs={
            "xscale": -2, "yscale": 2, "rotation": 90})
    items = dxf_reader.read_doc(doc)["items"]
    assert len(items) == repeat
    # (x,y) -> (10-2y, i-2x). Mirroring reverses the order of endpoints.
    for i, item in enumerate(items):
        assert item.c == pytest.approx((6, i - 2))
        assert item.outline_points()[0] == pytest.approx((0, i - 2))
        assert item.outline_points()[-1] == pytest.approx((6, i - 8))


def test_nested_bulge():
    doc = ezdxf.new()
    doc.blocks.new("A").add_lwpolyline([(0, 0, 1), (2, 0, 0)], format="xyb")
    doc.blocks.new("B").add_blockref("A", (0, 0), dxfattribs={"rotation": 45})
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"xscale": -2, "yscale": 3})
    curve, = dxf_reader.read_doc(doc)["items"]
    # Undo the stretch. Centre (sqrt(1/2), sqrt(1/2)), unit radius, below the diagonal.
    c = math.sqrt(0.5)
    for x, y in curve.outline_points():
        assert math.dist((-x / 2, y / 3), (c, c)) == pytest.approx(1)
        assert y / 3 <= -x / 2 + 1e-9


def test_tilted_arc():
    doc = ezdxf.new()
    doc.modelspace().add_arc((0, 0), 5, 0, 90, dxfattribs={"extrusion": (0, 3, 4)})
    curve, = dxf_reader.read_doc(doc)["items"]
    # OCS X points west, Y has a horizontal component of -4/5.
    assert curve.pts[0] == pytest.approx((-5, 0))
    assert curve.pts[-1] == pytest.approx((0, -4))


def test_rectangular_clip_is_local():
    data = _pdf("q 20 30 40 30 re W n 10 40 m 90 40 l S Q 10 50 m 90 50 l S")
    one, two = pdf_reader.read_pdf(data)["items"]
    assert one.pts == [(10, 20), (50, 20)]
    assert two.pts == [(0, 30), (80, 30)]


def test_searchable_text_over_drawn_letters():
    # Plotters draw the letters as strokes and put the words over them invisibly. On real plans
    # these are the only names of the rooms.
    data = _pdf("BT /F1 10 Tf 3 Tr 1 0 0 1 50 50 Tm (KITCHEN) Tj ET")
    assert [i.text for i in pdf_reader.read_pdf(data)["items"]] == ["KITCHEN"]


def test_dxf_missing_block():
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (1, 0))
    doc.modelspace().add_blockref("missing", (0, 0))
    assert dxf_reader.read_doc(doc)["skipped"]


def test_recursive_export():
    doc = ezdxf.new()
    block = doc.blocks.new("R")
    block.add_line((0, 0), (1, 0))
    block.add_blockref("R", (1, 0))
    doc.modelspace().add_blockref("R", (0, 0))
    with pytest.raises(cad.CadConversionError):
        cad._read_linework(doc)


def test_layer_zero_nested():
    doc = ezdxf.new()
    doc.layers.add("OUTER", color=2)
    doc.blocks.new("A").add_line((0, 0), (1, 0))
    middle = doc.blocks.new("B")
    for i in range(8):
        middle.add_blockref("A", (0, i))
        doc.modelspace().add_blockref("B", (10 * i, 0), dxfattribs={"layer": "OUTER"})
    lines = dxf_reader.read_doc(doc)["items"]
    assert len(lines) == 64
    assert {(i.src, i.pen) for i in lines} == {("OUTER", "2")}


def test_extruded_text():
    doc = ezdxf.new()
    doc.modelspace().add_text("ABC", height=1, dxfattribs={
        "insert": (100, 20), "extrusion": (0, 0, -1), "rotation": 90})
    word, = dxf_reader.read_doc(doc, bare=True)["items"]
    # Horizontal component of the anchor reflects across the Y axis.
    assert abs(word.text_center()[0] + 100) < 1
    assert word.text_center()[1] > 20


def test_zero_width_arc():
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (1, 0))
    doc.modelspace().add_arc((0, 0), 5, 60, 60)
    assert len(dxf_reader.read_doc(doc)["items"]) == 1
    assert len(cad._read_linework(doc).by_layer["0"]) == 1


def test_hidden_layer_linetype():
    doc = ezdxf.new(setup=True)
    doc.layers.add("WALL", linetype="DASHED")
    doc.modelspace().add_line((0, 0), (1, 0), dxfattribs={"layer": "WALL"})
    assert dxf_reader.read_doc(doc)["items"][0].dashed


def test_form_clip_and_restore():
    # Form spans (50,30)..(90,60) in page coordinates. The next stroke is on the page.
    data = _pdf("/X Do 30 40 m 70 40 l S", form=b"-5 5 m 25 5 l S")
    form, after = pdf_reader.read_pdf(data)["items"]
    assert after.pts == [(20, 20), (60, 20)]
    assert form.pts == [(50, 45), (90, 45)]


def test_form_clip():
    data = _pdf("/X Do", form=b"-5 5 m 25 5 l S")
    form, = pdf_reader.read_pdf(data)["items"]
    assert form.pts == [(50, 45), (90, 45)]


def test_duplicate_groups():
    floor = {"name": "Flat", "items": [Item(
        0, "poly", [(0, 0), (4000, 0), (4000, 3000), (0, 3000)], closed=True, layer="A-WALL"
    )], "mm_per_unit": 1}
    model = building.build([floor, floor])
    assert {p["group"] for p in model["view"]["parts"]} == {0, 1, 2}
    assert model["dae"].count('<node id="s') == 3


@pytest.mark.parametrize("label, mm", [("૧,૫ ft", 457.2), ('३,५"', 88.9), ("2,35 m", 2350)])
def test_decimal_comma(label, mm):
    assert scale.parse_length(label) == pytest.approx(mm)


def test_foot_scale_note():
    note = Item(0, "text", text='1/4" = 1\'-6"')
    # 18 inches to a quarter inch.
    assert scale.scale_note([note]) == pytest.approx(25.4)


def test_zero_note():
    note = Item(0, "text", text='1/4" = 0\'')
    assert scale.scale_note([note]) is None


def test_relative_page_crop():
    page = pdf_reader.read_pdf(_pdf("10 40 m 210 40 l S", "/CropBox [0 0 120 100]"))
    assert page["size"] == (110, 80)
    start, end = page["items"][0].pts
    assert start == pytest.approx((0, 20))
    assert end == pytest.approx((110, 20))


def test_dwg_encoding():
    doc = ezdxf.new("R2000")
    doc.modelspace().add_line((0, 0), (1, 0), dxfattribs={"layer": "Wände"})
    assert dwg._census(dxf_reader.dump(doc)) == {("LINE", "wände"): 1}


def test_rgb_layer_names():
    doc = ezdxf.new("R2000")
    doc.layers.add("Wände")
    doc.modelspace().add_line((0, 0), (1, 0), dxfattribs={"layer": "WÄNDE"})
    data = dxf_reader.dump(doc)
    assert dwg._all_layers(data) is data


def test_bare_metric_text():
    assert scale.parse_length("1,50m x 2m") is None
    assert scale.parse_room_size("૧,૫૦m × २m") == (1500, 2000)


def test_sheet_assumptions():
    from tests.test_working import made

    _, sheets, _ = made(2000, wall_height_m=3.71, plinth_m=0.63)
    notes = [s[3] for s in sheets["sheets"][0].extra.strokes if s[0] == "text"]
    assert all("standard values" not in note for note in notes)
    assert any("confirm" in note.lower() and "engineer" in note.lower() for note in notes)


@pytest.mark.parametrize("kind", ["door", "window"])
def test_low_opening(kind):
    # The wall closes at 1.8 m. The panel must stop there as it does in the section.
    opening = cad.Opening(kind, box(0, 0, 1, 0.2), 1)
    parts = cad._opening_solids(opening, 1, 1.8)
    assert max(p.top for p in parts) == 1.8
    assert all(0 <= p.bottom < p.top for p in parts)


def test_extra_wall_vertices():
    # A midpoint inserted along a lintel should have no effect on the panel.
    poly = Polygon([(0, 0), (0.5, 0), (1, 0), (1, 0.2), (0, 0.2)])
    panel = cad._opening_solids(cad.Opening("door", poly, 1), 1, 3)[-1]
    assert panel.polygon.bounds == pytest.approx((0, 0.08, 1, 0.12))


def test_short_wall_mark():
    marks = working._usual_levels(working.Building(box(0, 0, 3, 0.2), [], [], 1.8, 0, "mm"),
                                  [(box(0, 0, 1, 0.2), "door", 0, 2.1)])
    assert (2100, "LINTEL") not in marks


def test_closed_bulge_both_directions():
    for bulge in (-1, 1):
        doc = ezdxf.new()
        doc.modelspace().add_lwpolyline([(0, 0, bulge), (2, 0, bulge)], format="xyb", close=True)
        arcs = dxf_reader.read_doc(doc)["items"]
        assert len(arcs) == 2
        assert sum((i.a1 - i.a0) % 360 for i in arcs) == pytest.approx(360)
        assert all(i.r == pytest.approx(1) and i.c == pytest.approx((1, 0)) for i in arcs)


def test_ifc_wall_frame_and_sheet_views():
    rng = random.Random(948)
    for _ in range(30):
        long, thick = rng.uniform(2, 1000), rng.uniform(0.1, 0.4)
        x = rng.choice([0, 1e6])
        wall = box(x, x, x + long, x + thick)
        b = working.Building(wall, [], [], 3, 0.5, "mm")
        for side in range(4):
            shape = b.seen_from(side).filled
            start, way, length, width = ifc._straight(shape)
            assert length == pytest.approx(long)
            assert width == pytest.approx(thick)
            assert math.dist(start + way * length / 2, shape.centroid.coords[0]) < 1e-8
            assert shape.area == pytest.approx(wall.area)
            assert b.seen_from(side).seen_from(-side % 4).filled.equals(wall)


def test_random_scales():
    rng = random.Random(928)
    for factor in (1, 10, 25.4, 304.8, 1000):
        matches = []
        for n in range(12):
            units = rng.randrange(3, 20000)
            size = units * factor
            label = Item(n, "text", text=f"{size} mm", pts=[(0, 0)], h=10)
            matches.append(scale.Match(label, size, [(units, -units / 2, units / 2, [n])],
                                       (1, 0), 0))
        assert scale.consensus(matches) == pytest.approx((factor, 12))
        assert all(row["ok"] for row in scale.check_dimensions(matches, factor)[0])


def test_random_foot_lengths():
    rng = random.Random(835)
    for _ in range(150):
        count = rng.randrange(1, 200000)
        feet, rest = divmod(count, 12 * 16)
        inches, num = divmod(rest, 16)
        label = f"{feet}'-{inches} {num}/16\""
        # 16 sixteenths make 25.4 mm, independent of the feet/inches split.
        assert scale.parse_length(label) == pytest.approx(count * 1.5875)


def test_dimension_polyline_rows():
    # Both rows can belong to the same polyline and therefore have the same source ID.
    label = Item(1, "text", [(-10, -5)], text="100", w=20, h=10)
    rows = Item(0, "poly", [(-50, -8), (50, -8), (60, 8), (-60, 8)])
    spans = scale.stretches(label, 100, scale.lines_of([rows, label]))
    assert {s["line"][0][1] for s in spans} == {-8, 8}


def test_inch_note_decimal_comma():
    note = Item(0, "text", text='0,5" = 1,5 ft')
    assert scale.scale_note([note]) == pytest.approx(36 * 25.4 / 72)


def test_parsed_title_inches():
    match = scale.Match(Item(0, "text", text="3 ft 4 in"), 1016, [], (1, 0), 0)
    assert scale.imperial([match])


def test_dxf_array_item_cap():
    doc = ezdxf.new()
    doc.blocks.new("A").add_line((0, 0), (1, 0))
    doc.modelspace().add_blockref("A", (0, 0), dxfattribs={
        "column_count": 3, "column_spacing": 5})
    with pytest.raises(DrawingError):
        dxf_reader.read_doc(doc, most=2)


def test_cad_transform_ellipse():
    doc = ezdxf.new()
    doc.blocks.new("A").add_ellipse((0, 0), (4, 0), 0.5)
    doc.blocks.new("B").add_blockref("A", (0, 0), dxfattribs={"rotation": 45})
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"xscale": 2, "yscale": 3})
    data = dxf_reader.read_doc(doc)["items"]
    assert len(data) == 1 and data[0].closed
    for x, y in data[0].pts:
        u, v = x / 2, y / 3
        assert (u + v) ** 2 / 32 + (v - u) ** 2 / 8 == pytest.approx(1)


def test_what_is_read_is_never_refused_afterwards():
    """A window of no depth came out of a real plan as an outline of two corners: it was shown, and
    then refused when the plan was changed or saved."""
    flat = Item(1, "poly", [(0, 0), (440, 0), (440, 0), (0, 0)], closed=True)
    point = Item(2, "poly", [(5, 5), (5, 5)])
    wall = Item(3, "poly", [(0, 0), (9, 0), (9, 9)], closed=True)
    out = usable([flat, point, wall])
    assert [i.id for i in out] == [1, 3] and out[1].closed
    assert out[0].pts == [(0, 0), (440, 0)] and not out[0].closed
    for item in out:
        assert item_from_dict(item.to_dict()).pts == item.pts


def test_a_damaged_outline_does_not_end_the_work():
    """A room whose outline crosses itself stopped the reading of a whole sheet."""
    bow = Polygon([(0, 0), (4, 4), (4, 0), (0, 4)])
    plain = box(1, 0, 3, 4)
    with pytest.raises(GEOSException):
        mend.RAW["intersection"](bow, plain)
    # Two triangles that meet in the middle: 8 in all, of which 2 lie in the strip.
    assert bow.intersection(plain).area == pytest.approx(2)
    assert plain.difference(bow).area == pytest.approx(8 - 2)
    assert bow.union(plain).area == pytest.approx(8 + 8 - 2)
    several = shapely.intersection([bow, plain], plain)
    assert [round(g.area, 6) for g in several] == [2, 8]
    assert shapely.union_all([bow, plain]).area == pytest.approx(14)


def test_what_works_is_left_as_it_was():
    rng = random.Random(3)
    for _ in range(200):
        one, two = (box(x, y, x + rng.uniform(1, 5), y + rng.uniform(1, 5))
                    for x, y in [(rng.uniform(0, 4), rng.uniform(0, 4)) for _ in range(2)])
        for name in ("intersection", "difference", "union", "symmetric_difference"):
            want = mend.RAW[name](one, two).wkb
            assert getattr(shapely, name)(one, two).wkb == want
            assert getattr(one, name)(two).wkb == want
    with pytest.raises(TypeError):
        shapely.intersection("a", "b")
