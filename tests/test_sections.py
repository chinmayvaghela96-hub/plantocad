"""Sheets of sections: a street or a lake cut open and seen from the side."""

import io

import ezdxf
import numpy as np
import pytest
from fastapi.testclient import TestClient

from plan2cad.model import Item
from plan2cad.pdf_writer import Page, write
from plan2cad.roads import sections, sections_out
from plan2cad.server import app

STRIPS = [("FOOTPATH", 2.0, 0.15), ("CYCLE", 2.5, 0.15), ("ROAD", 7.0, 0.0), ("MEDIAN", 1.5, 0.3),
          ("ROAD", 7.0, 0.0), ("FOOTPATH", 2.0, 0.15)]
SIZE = (842.0, 595.0)


class Paper:
    """Draws in metres on a sheet that is measured in points."""

    def __init__(self, k: float, x: float, y: float):
        self.k, self.x, self.y, self.items = k, x, y, []

    def at(self, p):
        return (self.x + p[0] * self.k, self.y + p[1] * self.k)

    def line(self, points, closed=False, fill="", pen="0,0,0", dashed=False, src="LINES"):
        self.items.append(Item(len(self.items), "poly", [self.at(p) for p in points], src=src,
                               closed=closed, fill=fill, filled=bool(fill), pen=pen,
                               dashed=dashed))

    def words(self, text, x, y, h=5.0):
        """Centred on x."""
        w = 0.6 * h * len(text)
        px, py = self.at((x, y))
        self.items.append(Item(len(self.items), "text", [(px - w / 2, py)], text=text, h=h, w=w,
                               src="TEXT"))


def street(k=28.0, strips=STRIPS, wrong=None, total=None, x=80.0, y=250.0):
    out, at = Paper(k, x, y), 0.0
    ground = []
    for n, (name, wide, up) in enumerate(strips):
        ground += [(at, up), (at + wide, up)]
        out.line([(at, -2.5), (at + wide, -2.5), (at + wide, up), (at, up)], True,
                 f"0.{n + 3}0,0.50,0.40", src="FILL")
        out.words(name, at + wide / 2, -1.5)
        out.line([(at, -2.7), (at, -3.2)], src="DIM")
        out.words(f"{wrong if n == 2 and wrong else wide:.3f}", at + wide / 2, -3.0)
        at += wide
    out.line([(at, -2.7), (at, -3.2)], src="DIM")
    out.line([(0, -3.2), (at, -3.2)], src="DIM")
    out.words(f"{total or at:.3f}", at / 2, -3.9)
    out.line(ground)
    out.words("STREET SECTION AA'", at / 2, -5.2, 9)
    return out.items


def lake(k=7.0, wrong=None, x=130.0, y=250.0):
    out = Paper(k, x, y)
    # The level is the height above the lake bottom, which is at 74.
    ground = [(0, 6.8), (10, 6.8), (12, 6), (20, 6), (29, 0), (55, 0), (62, 4.5), (75, 4.5),
              (78, 6), (90, 6)]
    out.line(ground)
    for side, value, name in ((0, 6.8, "ROAD LEVEL"), (0, 6.0, "PATHWAY LEVEL"),
                              (0, 0.0, "LAKE BOTTOM LEVEL"), (1, 6.0, "PATHWAY LEVEL"),
                              (1, 4.5, "SHELF LEVEL")):
        ends = (-14, -2) if side == 0 else (92, 104)
        out.line([(ends[0], value), (ends[1], value)], src="LEVEL")
        written = wrong if wrong and name == "SHELF LEVEL" else 74 + value
        out.words(f"{name} {written:.3f} LVL", sum(ends) / 2, value + 0.25, 1.6)
    out.words("LAKE SECTION BB'", 45, -4, 9)
    return out.items


def test_a_street_gets_the_written_widths_and_names():
    made, = sections.find(street())
    assert [s.width for s in made.strips] == pytest.approx([w for _, w, _ in STRIPS], abs=1e-6)
    assert [s.name for s in made.strips] == [n for n, *_ in STRIPS]
    assert made.wide == pytest.approx(22.0, abs=1e-6)
    assert made.unit == pytest.approx(1 / 28, rel=1e-3)
    heights = [made.height((s.a + s.b) / 2) for s in made.strips]
    assert np.subtract(heights, heights[2]) == pytest.approx([u for *_, u in STRIPS], abs=0.01)
    assert not made.notes


def test_a_wrong_width_is_reported_and_not_drawn_as_a_fact():
    made, = sections.find(street(wrong=7.6))
    assert made.strips[1].width == pytest.approx(2.5, abs=1e-6)
    assert any("7.6" in n for n in made.notes), made.notes


def test_a_wrong_total_is_reported():
    made, = sections.find(street(total=23.5))
    assert made.wide == pytest.approx(22.0, abs=0.01)
    assert any("23.5" in n for n in made.notes), made.notes


def test_a_lake_is_measured_by_its_levels():
    made, = sections.find(lake())
    assert not made.strips and made.unit == pytest.approx(1 / 7, rel=5e-3)
    assert sorted(v.written for v in made.levels) == [74, 78.5, 80, 80, 80.8]
    assert all(abs(v.drawn - v.written) < sections.CLOSE for v in made.levels)
    assert made.level(made.height(40)) == pytest.approx(74, abs=0.02)
    assert made.wide == pytest.approx(90, rel=5e-3)


def test_a_level_drawn_at_the_wrong_height_is_reported():
    made, = sections.find(lake(wrong=79.5))
    bad = [v for v in made.levels if abs(v.drawn - v.written) >= sections.CLOSE]
    assert [v.written for v in bad] == [79.5] and bad[0].drawn == pytest.approx(78.5, abs=0.03)
    assert any("79.5" in n for n in made.notes), made.notes


def test_two_sections_on_a_sheet_keep_apart():
    both = street(k=14, x=60, y=400) + lake(k=5, x=130, y=120)
    found = sections.find(both)
    assert [bool(m.strips) for m in found] in ([True, False], [False, True])
    assert {m.title for m in found} == {"STREET SECTION AA'", "LAKE SECTION BB'"}


def test_plans_have_no_sections():
    walls = Paper(20, 100, 100)
    for x in range(0, 21, 4):
        walls.line([(x, 0), (x, 12)])
    for y in range(0, 13, 4):
        walls.line([(0, y), (20, y)])
        walls.words("4000", 2, y + 0.2)
    assert sections.find(walls.items) == []
    road = Paper(5, 50, 100)
    bend = [(x, 10 * np.sin(x / 40)) for x in range(0, 130, 2)]
    road.line(bend)
    road.line([(x, y + 9) for x, y in bend])
    road.words("SG HIGHWAY", 60, 5)
    road.words("9.000", 20, 4)
    assert sections.find(road.items) == []
    assert sections.find([]) == []


def test_the_cad_file_is_in_metres_at_the_true_level():
    found = sections.find(lake())
    doc = ezdxf.read(io.StringIO(sections_out.to_dxf(found).decode("utf-8")))
    ground = np.array([p[:2] for e in doc.modelspace().query("LWPOLYLINE[layer=='SEC-GROUND']")
                       for p in e.get_points()])
    assert ground[:, 1].min() == pytest.approx(74, abs=0.02)
    assert ground[:, 1].max() == pytest.approx(80.8, abs=0.02)
    assert doc.units == ezdxf.units.M
    assert not doc.audit().errors


def test_the_widths_in_the_cad_file_are_real_dimensions():
    doc = ezdxf.read(io.StringIO(sections_out.to_dxf(sections.find(street())).decode("utf-8")))
    sizes = [d.get_measurement() for d in doc.modelspace().query("DIMENSION")]
    assert sorted(sizes) == pytest.approx(sorted([w for _, w, _ in STRIPS] + [22.0]), abs=1e-3)


def test_the_street_in_3d_is_closed_and_has_the_right_size():
    found = sections.find(street())
    seen = [p for part in sections_out.view3d(found)["parts"] for p in part["points"]]
    size = np.ptp(np.array(seen).reshape(-1, 3), axis=0)
    assert size[:2] == pytest.approx([22.0, sections_out.PIECE], abs=1e-3)
    assert "<COLLADA" in sections_out.to_dae(found)


def _pdf(items) -> bytes:
    page = Page(297, 210)
    k = 25.4 / 72
    for i in items:
        points = [(x * k, y * k) for x, y in i.pts]
        if i.kind == "text":
            page.text(points[0], i.text, i.h * k)
        elif i.filled:
            page.path(points, closed=True, fill=tuple(float(v) for v in i.fill.split(",")))
        else:
            page.path(points, width=0.3)
    return write([page])


def test_the_page_shows_a_sheet_of_sections_and_makes_every_file():
    client = TestClient(app)
    name = {"file": ("sections.pdf", _pdf(street()), "application/pdf")}
    reply = client.post("/api/lanes/mark", files=name)
    assert reply.status_code == 200, reply.text
    seen = reply.json()
    assert seen["kind"] == "sections" and seen["view"]
    assert seen["sections"][0]["total"] == pytest.approx(22.0)
    for kind, start in (("pdf", b"%PDF"), ("xlsx", b"PK"), ("dae", b"<?xml"), ("dwg", b"AC10")):
        made = client.post("/api/lanes/export", files=name, data={"kind": kind, "title": "Street"})
        assert made.status_code == 200 and made.content.startswith(start), made.content[:200]


def test_sections_in_a_cad_file_are_found_when_there_is_no_road():
    client = TestClient(app)
    drawing = sections_out.to_dxf(sections.find(street()))
    name = {"file": ("sections.dxf", drawing, "application/dxf")}
    reply = client.post("/api/lanes/mark", files=name)
    assert reply.status_code == 200, reply.text
    assert reply.json()["kind"] == "sections"
