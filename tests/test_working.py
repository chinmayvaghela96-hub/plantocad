"""Working drawings checked against houses whose sizes are known."""

import io
import re
import zlib

import ezdxf
import pytest

from plan2cad import working
from plan2cad.convert import read
from plan2cad.model import item_from_dict
from tests.plans import house, to_pdf


def made(seed, **options):
    truth = house(seed)
    plan = read(to_pdf(truth)[0], "plan.pdf")
    items = [item_from_dict(i) for i in plan["items"]]
    scale = plan["scale"]["mm_per_unit"]
    return truth, working.make(items, scale, project="Test (house)", **options), scale


def boxes(view, layer):
    out = []
    for s in view.strokes:
        if s[0] == "path" and s[1] == layer and s[3]:
            xs, ys = zip(*s[2])
            out.append((min(xs), min(ys), max(xs), max(ys)))
    return out


@pytest.mark.parametrize("seed", [2000, 2002, 2005])
def test_elevations_show_the_house(seed):
    truth, sheets, _ = made(seed, wall_height_m=3.2, plinth_m=0.6)
    faces = [p.view for p in sheets["sheets"][1].places]
    width, depth = truth.size
    for n, view in enumerate(faces):
        face = [s[2] for s in view.strokes if s[1] == working.FACE]
        xs, ys = [p[0] for s in face for p in s], [p[1] for s in face for p in s]
        assert max(xs) - min(xs) == pytest.approx((width, depth)[n % 2], abs=2)
        assert (min(ys), max(ys)) == pytest.approx((-600, 3325), abs=1)
    # Every window of these houses is in an outer wall, so each is seen exactly once.
    frames = [b for v in faces for b in boxes(v, working.WINDOW) if b[1] == pytest.approx(900)
              or b[1] == pytest.approx(1500)]
    assert len(frames) == truth.windows


@pytest.mark.parametrize("seed", [2000, 2003])
def test_sections_are_cut_through_rooms(seed):
    truth, sheets, _ = made(seed)
    for n, place in enumerate(sheets["sheets"][2].places):
        cut = boxes(place.view, working.CUT)
        assert max(b[2] for b in cut) - min(b[0] for b in cut) == pytest.approx(
            truth.size[n], abs=2)
        walls = [b for b in cut if b[1] >= 0 and b[3] <= 3000]
        assert len(walls) >= 3 and max(b[2] - b[0] for b in walls) < 400


def test_files_open_and_views_fit_their_window():
    _, sheets, scale = made(2000, paper="A2", by="Me", date="1 Jan 2027")
    for sheet in sheets["sheets"]:
        for p in sheet.places:
            b = p.view.bounds()
            assert (b[2] - b[0]) / p.scale <= p.window[2]
            assert (b[3] - b[1]) / p.scale <= p.window[3]
    doc = ezdxf.read(io.StringIO(working.to_dxf(sheets, scale).decode()))
    assert not doc.audit().errors
    assert doc.layout_names()[1:] == ["A-01 FLOOR PLAN", "A-02 ELEVATIONS", "A-03 SECTIONS",
                                       "A-04 AREA STATEMENT"]
    assert len(doc.paperspace("A-02 ELEVATIONS").query("VIEWPORT")) >= 4
    pdf = working.to_pdf(sheets)
    texts = b"".join(zlib.decompress(s) for s in re.findall(
        rb"stream\n(.*?)\nendstream", pdf, re.S))
    assert rb"Test \(house\)" in texts and b"SECTION B-B" in texts
    import pypdfium2

    assert [round(v) for v in pypdfium2.PdfDocument(pdf)[0].get_size()] == [1684, 1191]
