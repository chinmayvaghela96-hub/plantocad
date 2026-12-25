"""PDFs without any text: CAD programs often plot the letters as tiny lines."""

import pathlib

import pytest
import shapely
from ezdxf.addons import text2path
from ezdxf.fonts.fonts import FontFace

from plan2cad import pdf_reader
from plan2cad.cad_export import _mesh, _Solid
from plan2cad.convert import read
from plan2cad.pdf_reader import first_plan

SAMPLES = pathlib.Path(__file__).parents[1] / "samples"


def _pdf(pages: list[str], size) -> bytes:
    out, places = b"%PDF-1.4\n", []
    kids = " ".join(f"{3 + 2 * n} 0 R" for n in range(len(pages)))
    parts = ["<</Type/Catalog/Pages 2 0 R>>",
             f"<</Type/Pages/Count {len(pages)}/Kids[{kids}]>>"]
    font = "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
    for n, body in enumerate(pages):
        parts += [f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 {size[0]} {size[1]}]"
                  f"/Resources<</Font<</F {font}>>>>/Contents {4 + 2 * n} 0 R>>",
                  f"<</Length {len(body)}>>stream\n{body}\nendstream"]
    for number, part in enumerate(parts, 1):
        places.append(len(out))
        out += f"{number} 0 obj\n{part}\nendobj\n".encode()
    start = len(out)
    out += f"xref\n0 {len(parts) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(b"%010d 00000 n \n" % p for p in places)
    return out + f"trailer<</Size {len(parts) + 1}/Root 1 0 R>>\nstartxref\n{start}\n%%EOF".encode()


def _lettering_as_lines(name: str) -> bytes:
    source = pdf_reader.read_pdf((SAMPLES / name).read_bytes(), 1)
    body = []

    def path(points, closed=False):
        body.append(" ".join(f"{x:.3f} {y:.3f} {'l' if n else 'm'}"
                             for n, (x, y) in enumerate(points)) + (" s" if closed else " S"))

    for item in source["items"]:
        if item.kind != "text":
            path(item.outline_points(), item.closed)
            continue
        turned = round(item.rot) == 90
        for letter in text2path.make_paths_from_str(item.text, FontFace("Arial"), size=item.h):
            for part in letter.sub_paths():
                points = [(p.x, p.y) for p in part.flattening(0.05)]
                path([(item.pts[0][0] - y, item.pts[0][1] + x) if turned else
                      (item.pts[0][0] + x, item.pts[0][1] + y) for x, y in points])
    return _pdf(["0.3 w\n" + "\n".join(body)], source["size"])


@pytest.mark.parametrize("name", ["plan_feet.pdf", "plan_with_mistakes.pdf"])
def test_letters_drawn_as_lines_are_read(name):
    true = read((SAMPLES / name).read_bytes(), name)
    found = read(_lettering_as_lines(name), name)
    assert found["scale"]["proven"]
    assert found["scale"]["mm_per_unit"] == pytest.approx(true["scale"]["mm_per_unit"], rel=0.002)
    assert found["scale"]["agree"] >= 0.6 * true["scale"]["agree"]
    assert len(found["areas"]) == len(true["areas"])
    for a, b in zip(found["areas"], true["areas"]):
        assert a["size_m"] == pytest.approx(b["size_m"], abs=0.03)
    assert [a["openings"] for a in found["areas"]] == [a["openings"] for a in true["areas"]]
    assert len(found["issues"]) == len(true["issues"])
    assert any("drawn as lines" in w for w in found["warnings"])


def test_a_list_of_sheets_is_not_a_floor_plan():
    def page(*lines):
        return " ".join(f"BT /F 10 Tf 40 {300 - 20 * n} Td ({t}) Tj ET"
                        for n, t in enumerate(lines))

    cover = page("SHEET INDEX", "5. A2.1 FLOOR PLAN, DIMENSIONED FLOOR PLAN",
                 "FLOOR PLAN DIMENSIONS SHOWN ARE TO THE FACE OF FRAME UNLESS NOTED OTHERWISE")
    assert first_plan(_pdf([cover, page("ELEVATION"), page("GROUND FLOOR PLAN")], (400, 400))) == 3


def test_a_wall_with_a_corner_on_a_straight_side_is_closed():
    """The end of another wall may touch halfway along a side; SketchUp wants no loose edge."""
    wall = shapely.Polygon([(0, 0), (2, 0), (2.1, 0), (5, 0), (5, 3), (4.8, 3), (4.8, 0.2),
                            (2.1, 0.2), (2, 0.2), (0, 0.2)])
    _, faces = _mesh(_Solid("Wall", "wall", wall, 0.0, 3.0))
    edges = [e for f in faces for e in zip(f, f[1:] + f[:1])]
    assert len(set(edges)) == len(edges)
    assert all((b, a) in edges for a, b in edges)
