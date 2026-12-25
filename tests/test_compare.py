"""Two versions of one drawing: what changed is known, and nothing else may be reported."""

import io

import ezdxf
from fastapi.testclient import TestClient

from plan2cad import compare, kind
from plan2cad.server import app

client = TestClient(app)


def drawing(extra: bool = False, label: str = "KITCHEN", shift: float = 0.0) -> bytes:
    doc = ezdxf.new(units=4)
    space = doc.modelspace()
    for n in range(12):
        x = 1000 * n + shift
        space.add_line((x, shift), (x, 8000 + shift))
        space.add_line((shift, 700 * n + shift), (11000 + shift, 700 * n + shift))
    space.add_text("BEDROOM", height=200, dxfattribs={"insert": (1200 + shift, 1500 + shift)})
    space.add_text(label, height=200, dxfattribs={"insert": (6200 + shift, 5200 + shift)})
    if extra:
        space.add_line((3300 + shift, 300 + shift), (3900 + shift, 650 + shift))
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode()


def run(a: bytes, b: bytes):
    return compare.run(compare.read(a, "a.dxf")[0], compare.read(b, "b.dxf")[0])


def test_same_drawing_has_no_changes():
    made = run(drawing(), drawing())
    assert not made.changes and not made.added and not made.removed


def test_a_new_line_and_a_new_word_are_found():
    made = run(drawing(), drawing(extra=True, label="STORE"))
    assert len(made.added) == 1 and not made.removed
    assert len(made.changes) == 2
    assert ("KITCHEN", "STORE") in [w for c in made.changes for w in c.words]


def test_moving_the_whole_sheet_is_no_change():
    made = run(drawing(), drawing(shift=5000))
    assert not made.changes, made.changes


def test_compare_on_the_page():
    files = {"old": ("a.dxf", drawing()), "new": ("b.dxf", drawing(extra=True))}
    assert client.post("/api/compare", files=files).status_code == 200
    for what, start in {"pdf": b"%PDF", "dwg": b"AC10", "dxf": b"  0", "xlsx": b"PK"}.items():
        got = client.post("/api/compare/export", files=files, data={"kind": what})
        assert got.content.startswith(start), what


def test_kind_of_a_file():
    assert kind.find(drawing(), "a.dxf")["kind"] == "plan"
    assert kind.find(b"", "photo.jpg")["kind"] == "plan"
    assert kind.judge(["CARRIAGEWAY", "FOOTPATH", "MEDIAN", "KERB", "LANE", "ZEBRA"]) == "road"


def test_a_title_below_the_lines_is_on_the_sheet_and_a_stray_word_is_not():
    def titled(place):
        doc = ezdxf.read(io.StringIO(drawing().decode()))
        doc.modelspace().add_text("ELECTRICAL LAYOUT", height=300, dxfattribs={"insert": place})
        out = io.StringIO()
        doc.write(out)
        return out.getvalue().encode()

    lines = run(drawing(), drawing()).box
    below = run(titled((0, -900)), titled((0, -900))).box
    assert below[1] <= -900 and below[2:] == lines[2:]
    far = run(titled((0, -90000)), titled((0, -90000))).box
    assert far == lines
