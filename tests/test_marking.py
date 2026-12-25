"""Marking checked against houses whose rooms, doors and windows are known."""

import io
import math
import re
from collections import Counter, defaultdict

import ezdxf
import pytest

from plan2cad.convert import build_dxf, mark, read, relayer_dxf
from plan2cad.marking import MARK_LAYERS, format_length
from plan2cad.model import item_from_dict
from plan2cad.scale import parse_length, parse_room_size
from tests.plans import Truth, house, to_pdf


def marked(truth, units="mm", **options):
    pdf, _, _ = to_pdf(truth, **options)
    result = read(pdf, "plan.pdf")
    items = [item_from_dict(i) for i in result["items"]]
    scale = result["scale"]["mm_per_unit"]
    return mark(items, scale, units=units), items, scale


def without_room_sizes(truth):
    kept = [i for i in truth.items if not (i[1] == "text" and parse_room_size(i[2][2]))]
    return Truth(kept, truth.doors, truth.windows, truth.size)


def true_rooms(truth):
    return sorted(
        tuple(sorted(parse_room_size(i[2][2]))) for i in truth.items
        if i[1] == "text" and parse_room_size(i[2][2])
    )


def true_widths(truth):
    doors = [round(d[1]) for layer, kind, d in truth.items if layer == "A-DOOR" and kind == "arc"]
    windows = []
    for layer, _, data in truth.items:
        if layer == "A-GLAZ" and data[1]:
            xs, ys = zip(*data[0])
            windows.append(round(max(max(xs) - min(xs), max(ys) - min(ys))))
    return Counter(doors), Counter(windows)


def value(text):
    return parse_length(text, 1.0)


def rows(marks):
    """Dimension rows outside the building: {(direction, line position): [dims]}."""
    found = defaultdict(list)
    for d in marks["dims"]:
        if d["group"] != "room":
            a = math.radians(d["angle"])
            level = -d["line"][0] * math.sin(a) + d["line"][1] * math.cos(a)
            found[round(d["angle"]), round(level, 1)].append(d)
    return found


@pytest.mark.parametrize("units", ["mm", "ft"])
@pytest.mark.parametrize("seed", range(3000, 3006))
def test_marks_match_the_real_house(seed, units):
    truth = house(seed, imperial=units == "ft")
    plain = without_room_sizes(truth)
    marks, _, scale = marked(plain, units, one_pen=True)
    tolerance = 25.4 / 16 + 0.6 if units == "ft" else 1.1

    # Every size measures the two points it is drawn between.
    for d in marks["dims"]:
        a = math.radians(d["angle"])
        run = (d["b"][0] - d["a"][0]) * math.cos(a) + (d["b"][1] - d["a"][1]) * math.sin(a)
        assert abs(run) * scale == pytest.approx(d["mm"], abs=0.01)
        assert value(d["text"]) == pytest.approx(d["mm"], abs=2 * tolerance)

    # Each outside row adds up to the size of the house, exactly as written.
    across, up = truth.size
    overall = {round(d["angle"]): value(d["text"])
               for d in marks["dims"] if d["group"] == "overall"}
    assert overall == {0: pytest.approx(across, abs=tolerance),
                       90: pytest.approx(up, abs=tolerance)}
    assert len(rows(marks)) >= 4
    for (angle, _), dims in rows(marks).items():
        assert sum(value(d["text"]) for d in dims) == pytest.approx(overall[angle], abs=0.01)

    # Both sides of every room, and its area.
    rooms = true_rooms(truth)
    assert len(marks["rooms"]) == len(rooms)
    inside = [d["mm"] for d in marks["dims"] if d["group"] == "room"]
    pairs = sorted(tuple(sorted(p)) for p in zip(inside[::2], inside[1::2]))
    for got, want in zip(pairs, rooms):
        assert got == pytest.approx(want, abs=1)
    areas = sorted(r["area"] for r in marks["rooms"])
    assert areas == pytest.approx(sorted(a * b / 1e6 for a, b in rooms), abs=0.02)

    # The schedule lists every door and window with its width.
    doors, windows = true_widths(truth)
    listed = {"door": Counter(), "window": Counter()}
    for row in marks["schedule"]:
        nearest = min([*doors, *windows], key=lambda w: abs(w - row["width"]))
        assert row["width"] == pytest.approx(nearest, abs=1)
        listed["door" if row["kind"] == "door" else "window"][nearest] += row["count"]
    assert (listed["door"], listed["window"]) == (doors, windows)
    assert len(marks["tags"]) == truth.doors + truth.windows
    heights = {row[3] for row in marks["table"][1:] if row[1] == "DOOR"}
    assert heights == {"7'-0\"" if units == "ft" else "2100"}
    assert len({r["tag"] for r in marks["schedule"]}) == len(marks["schedule"])


def test_written_room_sizes_are_not_repeated():
    marks, _, _ = marked(house(3000))
    assert not [d for d in marks["dims"] if d["group"] == "room"]
    assert all(r["name"] for r in marks["rooms"])


def test_own_tags_are_kept():
    truth = house(3000)
    doors = [d for layer, kind, d in truth.items if layer == "A-DOOR" and kind == "arc"]
    for (x, y), r, *_ in doors:
        truth.text("A-ANNO-TEXT", (x + r / 2, y + 250), 120, "D9")
    marks, _, _ = marked(truth)
    rows_ = [r for r in marks["schedule"] if r["kind"] == "door"]
    assert [(r["tag"], r["count"]) for r in rows_] == [("D9", truth.doors)]
    assert all(t["own"] for t in marks["tags"] if t["kind"] == "door")


def cad_sizes(content):
    doc = ezdxf.read(io.StringIO(content.decode("utf-8", "surrogateescape")))
    assert not doc.audit().errors
    return doc, [
        e for e in doc.modelspace().query("DIMENSION") if e.dxf.layer == "A-MARK-DIMS"
    ]


def test_cad_file_has_real_dimensions():
    truth = house(3001)
    marks, items, scale = marked(without_room_sizes(truth))
    doc, dims = cad_sizes(build_dxf(items, scale, marks=marks))
    assert len(dims) == len(marks["dims"])
    for entity in dims:  # AutoCAD would measure what is written
        assert entity.get_measurement() == pytest.approx(value(entity.dxf.text), abs=1.1)
        # The number sits above its line, on the left of a line that runs upwards.
        t = math.radians(entity.dxf.angle)
        number = next(e for e in entity.virtual_entities() if e.dxftype() == "MTEXT")
        away = number.dxf.insert - entity.dxf.defpoint
        if len(entity.dxf.text) > 3:
            assert -away.x * math.sin(t) + away.y * math.cos(t) > 0
    texts = {e.dxf.text for e in doc.modelspace().query("TEXT")}
    assert {r["text"] for r in marks["rooms"]} | {"DOOR AND WINDOW SCHEDULE"} <= texts
    assert set(MARK_LAYERS) <= {layer.dxf.name for layer in doc.layers}
    plain, _ = cad_sizes(build_dxf(items, scale))
    assert not any(layer.dxf.name in MARK_LAYERS for layer in plain.layers)


@pytest.mark.parametrize("angle,unit,code", [(17, 1, 4), (0, 0.001, 6), (-33, 0.1, 5)])
def test_own_dxf_turned_or_in_other_units(angle, unit, code):
    """Someone's own file: far from the origin, at an angle, in millimetres, metres or cm."""
    truth = without_room_sizes(house(3002))
    straight, items, scale = marked(truth)
    doc = ezdxf.read(io.StringIO(build_dxf(items, scale).decode()))
    turn = ezdxf.math.Matrix44.chain(
        ezdxf.math.Matrix44.scale(unit), ezdxf.math.Matrix44.z_rotate(math.radians(angle)),
        ezdxf.math.Matrix44.translate(5000 * unit, 90000 * unit, 0))
    for entity in doc.modelspace():
        entity.transform(turn)
    doc.header["$INSUNITS"] = code
    stream = io.StringIO()
    doc.write(stream)
    content = stream.getvalue().encode()
    result = read(content, "own.dxf")
    items = [item_from_dict(i) for i in result["items"]]
    marks = mark(items, result["scale"]["mm_per_unit"])
    assert sorted(r["area"] for r in marks["rooms"]) == pytest.approx(
        sorted(r["area"] for r in straight["rooms"]), abs=0.01)
    assert sorted(d["mm"] for d in marks["dims"] if d["group"] == "overall") == pytest.approx(
        sorted(truth.size), abs=1)
    assert sorted((r["kind"], r["count"]) for r in marks["schedule"]) == sorted(
        (r["kind"], r["count"]) for r in straight["schedule"])
    _, dims = cad_sizes(relayer_dxf(content, items, marks))
    assert len(dims) == len(marks["dims"])
    for entity in dims:
        assert entity.get_measurement() / unit == pytest.approx(value(entity.dxf.text), abs=1.2)


@pytest.mark.parametrize("mm,units,text", [
    (3000.4, "mm", "3000"), (3810, "ft", "12'-6\""), (304.8 - 0.1, "ft", "1'-0\""),
    (889, "ft", "2'-11\""), (901.7, "ft", "2'-11 1/2\""), (66.675, "ft", "0'-2 5/8\""),
])
def test_format_length(mm, units, text):
    assert format_length(mm, units) == text
    assert not re.search(r"\s{2}", text)
