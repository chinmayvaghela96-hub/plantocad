"""The drawings for the building permission."""

import io
import math

import ezdxf
import numpy as np
import openpyxl
import pypdfium2 as pdfium
import pytest
import shapely
from fastapi.testclient import TestClient
from shapely.geometry import LineString, Polygon

from plan2cad.server import app
from plan2cad.site import around, land, permit, rooms
from tests.plans import bungalow, flat, to_pdf

client = TestClient(app)


@pytest.fixture(scope="module")
def floors():
    return [rooms.read(to_pdf(bungalow(up))[0], "house.pdf") for up in (False, True)]


@pytest.fixture(scope="module")
def one():
    return rooms.read(to_pdf(flat())[0], "flat.pdf")


def cell(sheet, table, number):
    rows = next(t for t in sheet.tables if t["title"].endswith(table))["rows"]
    return [r for r in rows if r[0] == number]


def test_a_house_gets_every_sheet_the_rules_ask_for(floors):
    made = permit.make(floors, permit.Wish(wide=12, deep=20))
    assert [d.name for d in made] == [
        "Site plan", "Floor plans", "Elevations and sections", "Landscape, boundary wall and gate",
        "Area statement, Form 6A"]
    assert all(d.scale == 100 for d in made)
    words = " ".join(a["text"] for d in made for a in d.art if a["kind"] == "text")
    for name in ("SITE PLAN", "GROUND FLOOR PLAN", "FIRST FLOOR PLAN", "TERRACE PLAN", "GATE",
                 "FRONT ELEVATION", "REAR ELEVATION", "LEFT SIDE ELEVATION", "SECTION A-A",
                 "RIGHT SIDE ELEVATION", "SECTION B-B", "LANDSCAPE PLAN", "+6.45  TERRACE"):
        assert name in words
    assert not [c for d in made for c in d.checks if c["ok"] is False]
    assert any("runs through the stair" in c["text"] for c in made[2].checks)


def test_the_areas_are_those_of_the_plan(floors):
    made = permit.make(floors, permit.Wish(wide=12, deep=20))
    form, whole = made[-1], 9.23 * 11.19
    (total,) = cell(form, "floors", "21.6")
    assert total[3] == pytest.approx(2 * whole, abs=0.05)
    assert total[4] == pytest.approx(2 * (whole - 2.4 * 4.715), abs=0.05)  # without the stair
    (used,) = cell(form, "margins and FSI", "18.2")
    assert used[3] == round(total[4] / 240, 2)
    assert cell(form, "margins and FSI", "A.3")[0][3] == 240
    inside = 8.77 * 10.73 - (2.4 + 0.115) * (4.715 + 0.115)  # the stair with its own walls
    assert permit.carpet(floors[0]) == pytest.approx(inside, abs=0.05)


def test_nothing_on_the_plot_lies_on_something_else(floors, one):
    plots = [Polygon([(0, 0), (12, 0), (12, 20), (0, 20)]),
             Polygon([(0, 0), (17, 2), (19, 24), (-1, 22)])]
    for lot in plots:
        for plans in (floors, [one]):
            job = permit.plan_job(plans, permit.Wish(lot=lot))
            g = permit._ground(job)
            assert job.lot.buffer(1e-3).covers(job.foot)
            things = [job.foot, *g.cars, *g.pits, *([g.tank] if g.tank else [])]
            for i, a in enumerate(things):
                assert job.lot.buffer(1e-3).covers(a)
                assert all(a.intersection(b).area < 1e-3 for b in things[:i])
            assert all(v.intersection(job.foot).length < 0.05 for v in g.drain)
            assert all(v.intersection(job.foot).length < 0.05 for v in g.supply)
            assert g.path.intersection(job.foot).area < 0.05
            assert all(shapely.Point(t).distance(job.foot) > 0.3 for t in g.trees)


def test_the_house_moves_back_for_the_car_and_keeps_off_the_neighbour(floors):
    job = permit.plan_job(floors, permit.Wish(wide=12, deep=20))
    assert job.foot.bounds[1] >= 5.5
    assert len(permit._ground(job).cars) == 1
    assert min(job.foot.bounds[0], 12 - job.foot.bounds[2]) > 1


def test_a_typed_place_is_kept_and_checked(floors):
    made = permit.make(floors, permit.Wish(wide=12, deep=20, front=2, left=1))
    wrong = [c["text"] for c in made[0].checks if c["ok"] is False]
    assert any(t.startswith("Road side margin 2.00 m, 2.50 m") for t in wrong)


def test_stilts_hold_cars_and_do_not_count_as_height(one):
    made = permit.make([one], permit.Wish(use="flats", stilt=True, floors=4, road=18, wide=26,
                                          deep=30))
    form = made[-1]
    height, count = cell(form, "height and parking", "24")
    assert height[2] == "12.45 m" and count[2] == "stilts + 4"
    words = {a["text"] for d in made for a in d.art if a["kind"] == "text"}
    assert {"FIRST TO FOURTH FLOOR PLAN", "GROUND LEVEL, PARKING ON STILTS", "P1",
            "+15.45  TERRACE"} <= words
    assert cell(form, "floors", "21.2")[0][4] == 0


def test_the_plot_is_turned_until_its_road_is_in_front(one):
    lot = Polygon([(0, 0), (26, 3), (29, 30), (-2, 27)])
    for road in range(1, 5):
        job = permit.plan_job([one], permit.Wish(lot=lot, roads=(road,), road=12))
        side = land.sides(job.lot)[road - 1]
        assert land.facing(side) == pytest.approx([0, -1], abs=1e-9)
        assert job.lot.area == pytest.approx(lot.area)
        real = np.hypot(*(side[-1] - side[0]))
        old = land.sides(lot)[road - 1]
        assert real == pytest.approx(np.hypot(*(old[-1] - old[0])))


def test_both_roads_of_a_corner_plot_get_the_road_margin(one):
    made = permit.make([one], permit.Wish(wide=24, deep=26, roads=(1, 2), road=12))
    checks = [c for c in made[0].checks if c["text"].startswith("Road side margin")]
    assert len(checks) == 2 and all(c["ok"] for c in checks)
    assert [s["road"] for s in made[0].more["sides"]] == [True, True, False, False]


def test_floors_are_laid_on_each_other_wherever_they_were_drawn(floors):
    ground, upper = floors
    away = permit._moved(upper, lambda g: shapely.affinity.translate(g, 40, -7))
    job = permit.plan_job([ground, away], permit.Wish(wide=12, deep=20))
    a, b = (permit.outline(s.plan) for s in job.storeys)
    assert a.symmetric_difference(b).area < 0.05


def test_marks_and_names_do_not_cover_each_other(floors):
    d = permit._floor(floors[0], "GROUND FLOOR PLAN", permit._tags(floors), 100)
    words = [permit._words(a) for a in d.art if a["kind"] == "text"]
    clash = [(i, j) for i in range(len(words)) for j in range(i)
             if words[i].intersection(words[j]).area > 0.15 * words[i].area]
    assert not clash


def test_the_stair_rises_from_floor_to_floor(floors):
    job = permit.plan_job(floors, permit.Wish(wide=12, deep=20))
    side, y = permit._through_stairs(job)
    d, _, done = permit._section(job, side, y, "A", 100)
    assert done
    steps = [a for a in d.art if a["kind"] == "area" and len(a["points"][0]) > 14]
    # The last riser of a flight is the edge of the landing or floor above it.
    tops = sorted(max(p[1] for p in a["points"][0]) + 3.0 / 18 for a in steps)
    assert tops == pytest.approx([1.95, 3.45, 4.95, 6.45], abs=0.002)


def test_missing_things_are_said(one):
    made = permit.make([one], permit.Wish(wide=16, deep=20))
    texts = [c["text"] for c in made[0].checks if c["ok"] is None]
    assert any("No door to the outside" in t for t in texts)
    assert any("first floor is drawn like the ground floor" in t for t in texts)
    todo = next(t for t in made[0].tables if t["title"].startswith("Still"))["rows"]
    assert todo[0][0].startswith("Key plan")


def test_the_key_plan_comes_from_the_map(floors):
    _, place = around._sample()
    made = permit.make(floors, permit.Wish(wide=12, deep=20), place)
    key = made[-1]
    assert key.name == "Key plan" and key.scale == 8000 and key.paper == "A3"
    todo = next(t for t in made[0].tables if t["title"].startswith("Still"))["rows"]
    assert not any(r[0].startswith("Key plan") for r in todo)
    assert "OpenStreetMap" in " ".join(key.notes)


def send(url, **data):
    files = [("file", ("ground.pdf", to_pdf(bungalow())[0])),
             ("first", ("first.pdf", to_pdf(bungalow(True))[0]))]
    return client.post(url, files=files, data=data)


def test_page_and_files():
    page = send("/api/approval", width=12, depth=20, sheet=3).json()
    assert page["sheets"][2] == "Elevations and sections" and page["sheet"] == 3
    pdf = send("/api/approval/export", kind="pdf", title="House", number="Plot 45", owner="A. Shah")
    pages = pdfium.PdfDocument(pdf.content)
    assert len(pages) == 5
    size = sorted(round(v * 25.4 / 72) for v in pages[0].get_size())
    assert size == [420, 594]
    assert "Plot 45" in pages[1].get_textpage().get_text_range()
    doc = ezdxf.read(io.StringIO(send("/api/approval/export", kind="dxf").content.decode()))
    plot = [e for e in doc.modelspace().query('LWPOLYLINE[layer=="PLOT-LINE"]') if e.closed]
    assert any(math.isclose(LineString([p[:2] for p in e]).convex_hull.area, 240, abs_tol=0.01)
               for e in plot)  # real size in metres
    book = openpyxl.load_workbook(io.BytesIO(send("/api/approval/export", kind="xlsx").content))
    cells = [c for s in book for r in s.iter_rows(values_only=True) for c in r]
    assert "FSI utilised" in cells


def test_wrong_choices_are_refused():
    assert send("/api/approval", place="delhi").status_code == 422
    reply = send("/api/approval", spot="near the lake")
    assert reply.status_code == 422 and "23.0262" in reply.json()["detail"]
    names = [k for k, _ in client.get("/api/approval/choices").json()["place"]]
    assert "auda" in names and "delhi" not in names
