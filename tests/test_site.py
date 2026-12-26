"""Plot, layout, survey and street tools: every number is checked against one known by hand."""

import io
from collections import Counter

import ezdxf
import numpy as np
import pypdfium2 as pdfium
import pytest
import shapely
from fastapi.testclient import TestClient
from shapely.geometry import Polygon

from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site import (
    comply,
    details,
    fitout,
    land,
    layout,
    plot,
    rooms,
    rules,
    scheme,
    street,
    survey,
    wiring,
)
from tests.make_examples import village
from tests.plans import flat, to_pdf

client = TestClient(app)


def closed(solid) -> bool:
    """Every edge of a body belongs to exactly two faces."""
    faces = solid.mesh[1]
    edges = Counter(tuple(sorted(e)) for f in faces for e in zip(f, [*f[1:], f[0]]))
    return set(edges.values()) == {2}


def ways(drawing) -> list[bool | None]:
    return [c["ok"] for c in drawing.checks]


def test_plot_house_by_hand():
    made = plot.solve(land.typed(15, 20), plot.Wish(use=rules.HOUSE, road=12))
    # 3 m at the road, 2 m at the back, 1.5 m on one side
    assert made["pick"].ground.area == pytest.approx(13.5 * 15, abs=0.01)
    assert made["pick"].built <= 2.7 * 300 + 0.01


def test_changes_of_the_gujarat_rules_to_november_2026():
    cities = rules.PLACES
    # Table 6.4: Jamnagar and the new cities may use all floors if the ground is for parking.
    said = {(p, w): rules.use_check(cities[p], rules.SHOPS, w)[0]
            for p in ("auda", "ruda", "jada", "d2a") for w in (8, 10, 12, 15, 18)}
    assert {k for k, ok in said.items() if ok} == {(p, 18) for p in ("auda", "ruda", "jada", "d2a")}
    assert {k for k, ok in said.items() if ok is None} == {
        (p, w) for p in ("ruda", "jada", "d2a") for w in (12, 15)}
    assert "7.5 m" in rules.use_check(cities["jada"], rules.SHOPS, 12)[1]
    assert "7.5 m" not in rules.use_check(cities["jada"], rules.SHOPS, 15)[1]
    # Table 6.2: flats in R3 only beside a transit road, but Vadodara's R3 counts as R2.
    assert rules.use_check(cities["auda"], rules.FLATS, 30, "R3")[0] is None
    assert rules.use_check(cities["vuda"], rules.FLATS, 30, "R3")[0] is True
    assert rules.use_check(cities["auda"], rules.FLATS, 6, "Walled city or gamtal")[0] is True
    assert rules.use_check(cities["auda"], rules.FLATS, 6, "R1")[0] is False
    # Table 6.14A: the new cities have no extra FSI on wide roads.
    assert rules.fsi(cities["d2a"], "R1", 45, 1000)[:2] == (1.8, 2.7)
    assert rules.fsi(cities["jada"], "R1", 45, 1000)[:2] == (1.8, 4.0)
    # Table 20.1: a size between two lines takes the bigger one.
    assert [rules.line_distance(v) for v in (11, 33, 66, 220, 230, 400, 765, 1200)] == [
        2.5, 7.5, 9.0, 17.5, 23.0, 23.0, 33.5, 44.5]
    # Clause 11.3: over 15 m or with shops, a room for each 930 sq m begun.
    assert rules.telecom(cities["auda"], rules.FLATS, 5000, 15) is None
    assert rules.telecom(cities["auda"], rules.SHOPS, 80, 7)[0].startswith("A wall cabinet")
    assert rules.telecom(cities["auda"], rules.FLATS, 930, 16)[0].startswith("1 telecom room of")
    assert rules.telecom(cities["auda"], rules.FLATS, 931, 16)[0].startswith("2 telecom rooms")


def test_paid_fsi_and_the_green_bonus():
    wish = plot.Wish(use=rules.FLATS, road=18, price=10000)
    made = plot.draw(land.typed(30, 40), wish)
    rows = dict(next(t for t in made.tables if t["title"] == "Cost of paid FSI")["rows"])
    assert rows["Rs"] == pytest.approx(0.3 * rows["Paid area, sq m"] * 10000, abs=20)
    five = next(v for k, v in rows.items() if "5 star" in k)
    assert five == pytest.approx(0.12 * rows["Rs"], abs=2)


def test_plot_never_passes_its_limits():
    for place in rules.PLACES:
        for road in (9, 12, 18, 30):
            for size in ((15, 20), (30, 40)):
                wish = plot.Wish(place=place, use=rules.HOUSE, road=road)
                if place == "own":
                    wish.fsi = 1.8
                shape = land.typed(*size)
                try:
                    made = plot.draw(shape, wish)
                except DrawingError:
                    continue
                assert False not in ways(made), (place, road, size, made.checks)


@pytest.mark.parametrize(("size", "wish"), [
    ((100, 120), layout.Wish()),
    ((60, 45), layout.Wish(7.5, 12)),
])
def test_layout_uses_every_metre_once(size, wish):
    shape = land.typed(*size)
    made = layout.solve(shape, wish)["made"]
    parts = [*made.plots, *made.open, made.streets] + ([made.common] if made.common else [])
    joined = shapely.union_all(parts)
    assert joined.area == pytest.approx(shape.area, abs=0.05)
    assert sum(p.area for p in parts) == pytest.approx(shape.area, abs=0.05)
    drawing = layout.draw(shape, wish)
    assert False not in ways(drawing)
    for one in made.plots:  # nobody is locked in
        reach = one.buffer(0.05)
        front = Polygon([(0, 0), (size[0], 0), (size[0], -1), (0, -1)])
        assert reach.intersects(made.streets) or reach.intersects(front)


def test_screened_layout_is_as_good(monkeypatch):
    shape = land.typed(110, 90)
    full = layout.solve(shape, layout.Wish())["made"]
    monkeypatch.setattr(layout, "BIG", 1)
    quick = layout.solve(shape, layout.Wish())["made"]
    assert len(quick.plots) >= 0.97 * len(full.plots)


def test_corner_plot():
    made = plot.draw(land.typed(15, 20), plot.Wish(use=rules.HOUSE, road=12, roads=(1, 2)))
    assert any("second road" in c["text"] for c in made.checks)
    made = plot.draw(land.typed(15, 20), plot.Wish(use=rules.HOUSE, road=12))
    assert not any("second road" in c["text"] for c in made.checks)


def test_a_wrong_unit_is_noticed():
    drawing = plot.draw(land.typed(6000, 4000), plot.Wish(road=18))
    assert any("Check the unit" in c["text"] for c in drawing.checks)


def plane():
    rng = np.random.default_rng(4)
    rim = np.arange(0, 100, 10.0)
    xy = np.r_[rng.uniform(2, 98, (300, 2)), np.c_[rim, rim * 0], np.c_[rim * 0 + 100, rim],
               np.c_[100 - rim, rim * 0 + 100], np.c_[rim * 0, 100 - rim]]
    z = 50 + 0.05 * xy[:, 0] + 0.02 * xy[:, 1]
    names = [""] * len(z)
    return survey.ground(survey.Points(np.c_[xy, z], names, names), [])


def test_survey_of_a_known_plane():
    ground, wrong = plane()
    assert not wrong
    for level, line in survey.contours(ground, 0.5):
        p = np.array(line.coords)
        assert np.abs(50 + 0.05 * p[:, 0] + 0.02 * p[:, 1] - level).max() < 1e-5
    cut, fill = survey.volumes(ground, 53.5)  # the mean level
    assert cut == pytest.approx(fill, rel=1e-6)
    at = (np.arange(1000) + 0.5) / 10
    x, y = np.meshgrid(at, at)
    over = 50 + 0.05 * x + 0.02 * y - 52
    cut, fill = survey.volumes(ground, 52)
    assert cut == pytest.approx(over.clip(0).sum() / 100, rel=1e-3)
    assert fill == pytest.approx((-over).clip(0).sum() / 100, rel=1e-3)
    high, low = survey._parts(ground, 52)
    assert high.area + low.area == pytest.approx(10000, abs=0.5)


def test_survey_finds_the_wrong_level_and_closes_the_ground():
    rows = ["point,northing,easting,level,code"]
    for n in range(121):
        x, y = 10 * (n % 11), 10 * (n // 11)
        rows.append(f"{n},{2546000 + y},{252000 + x},{40 + 0.03 * x + (6 if n == 60 else 0)},GL")
    points = survey.read("\n".join(rows).encode(), "a.csv")
    assert points.xyz[:, 0].max() - points.xyz[:, 0].min() == pytest.approx(100)
    drawing = survey.draw(points)
    assert any("1 level looks wrong" in c["text"] for c in drawing.checks)
    assert all(closed(s) for s in drawing.solids if s.mesh)


def test_streets_of_every_width():
    for wide in np.arange(3, 100, 0.75):
        for use in street.FOOT:
            parts, _ = street.solve(street.Wish(float(wide), use))
            assert sum(p.width for p in parts) == pytest.approx(wide, abs=1e-3)
            assert all(p.width >= p.least - 1e-6 for p in parts)
            assert [p.width for p in parts] == pytest.approx([p.width for p in parts[::-1]])
    for wide in (6, 12, 18, 24, 30, 45, 60):
        assert False not in ways(street.draw(street.Wish(wide)))
    with pytest.raises(DrawingError):
        street.solve(street.Wish(8, lanes=3))


@pytest.mark.parametrize(("tool", "data"), [
    ("plot", {"width": 15, "depth": 20}), ("layout", {"width": 50, "depth": 40}),
    ("street", {"wide": 18}), ("survey", {}),
])
def test_every_tool_on_the_page(tool, data, tmp_path):
    def files():
        if tool != "survey":
            return None
        with open("plan2cad/static/examples/survey.csv", "rb") as f:
            return {"file": ("survey.csv", f.read())}

    shown = client.post(f"/api/{tool}", data=data, files=files())
    assert shown.status_code == 200, shown.text
    begins = {"pdf": b"%PDF", "dwg": b"AC10", "dxf": b"  0", "xlsx": b"PK", "dae": b"<?xml"}
    for kind, start in begins.items():
        got = client.post(f"/api/{tool}/export", data=data | {"kind": kind}, files=files())
        assert got.content.startswith(start), (tool, kind)
        if kind == "dxf":
            path = tmp_path / "a.dxf"
            path.write_bytes(got.content)
            read = ezdxf.readfile(path)
            assert not read.audit().errors and len(read.modelspace()) > 10
    assert client.get(f"/{tool}").status_code == 200


def test_form_f_as_printed():
    """Rows of the printed Form F of draft scheme 26 (Abhava), Surat."""
    for row in (
        (300985, 195670, 3261934, -105315, 3066264, 1533132, 1427817),
        (197795, 128605, 2181746, -69190, 2053141, 1026571, 957381),
        (77435, 50320, 853664, -27115, 803344, 401672, 374557),
        (0, 951663, 14445235, 951663, 13493573, 6746786, 7698449),
    ):
        got = scheme.values(*row[:3])
        assert np.abs(np.array(got) - row).max() <= 1, (row, got)


@pytest.mark.parametrize(("count", "wide", "high", "seed", "turn", "road"), [
    (60, 1000, 760, 2, 0, True), (15, 420, 300, 3, -8, False), (20, 700, 220, 5, 60, False),
    (90, 1500, 1100, 7, 24, True)])
def test_scheme_is_fair_and_closes(count, wide, high, seed, turn, road):
    found = scheme.read(village(count, wide, high, seed, turn, road)[0], "v.dxf")
    made = scheme.solve(found, scheme.Wish())
    shapes = [f.shape for f in made["final"]]
    every = [*shapes, *made["strips"], made["roads"]]
    whole = sum(p.shape.area for p in found.plots)
    assert sum(s.area for s in every) == pytest.approx(whole, rel=1e-4)
    assert shapely.union_all(every, grid_size=1e-4).area == pytest.approx(whole, rel=1e-4)
    share = [sum(f.shape.area for f in made["final"] if f.old is p) / p.shape.area
             for p in found.plots]
    assert max(share) - min(share) < 0.02
    assert made["roads"].area / whole == pytest.approx(0.15, abs=0.025)


def test_scheme_with_its_owner_list():
    plan, people = village()
    found = scheme.join(scheme.read(plan, "v.dxf"), scheme.owners(people, "o.csv"))
    assert all(p.owner == f"Owner {p.no}" and p.record for p in found.plots)
    made = scheme.draw(found, scheme.Wish(before=1000, after=1100, built=3000))
    form = next(t for t in made.tables if t["title"] == "Form F")["rows"]
    for i in (5, 6, 8, 9, 10, 11, 12, 13, 14):
        assert sum(r[i] for r in form[:-1]) == form[-1][i]
    assert False not in ways(made)
    assert made.to_pdf()[:4] == b"%PDF" and all(s.polygon.is_valid for s in made.solids)
    with pytest.raises(DrawingError):
        scheme.owners(b"a,b\n1,2", "o.csv")
    with pytest.raises(DrawingError):
        scheme.solve(found, scheme.Wish(40, 15, 15, 15))


def test_wrong_input_is_explained():
    for tool, data in (("plot", {"width": 3, "depth": 3}), ("street", {"wide": 8, "lanes": 3}),
                       ("layout", {"width": 10, "depth": 10}), ("street", {"use": "x"})):
        got = client.post(f"/api/{tool}", data=data)
        assert got.status_code == 422 and isinstance(got.json()["detail"], str)
    for text in (b"", b"hello", b"1,2\n3,4", b"\x00\x01\x02" * 50):
        got = client.post("/api/survey", files={"file": ("a.csv", text)})
        assert got.status_code == 422 and isinstance(got.json()["detail"], str), text


def test_land_from_a_drawing(tmp_path):
    doc = ezdxf.new(units=6)  # metres
    doc.modelspace().add_lwpolyline([(0, 0), (60, 0), (60, 45), (0, 45)], close=True,
                                    dxfattribs={"layer": "BOUNDARY"})
    path = tmp_path / "land.dxf"
    doc.saveas(path)
    shapes, _ = land.read(path.read_bytes(), "land.dxf")
    assert shapes[0].area == pytest.approx(2700)


# --------------------------------------------------------------------------- #
# Detail sheets
# --------------------------------------------------------------------------- #


def test_detail_sheets_of_a_flat():
    plan = rooms.read(to_pdf(flat())[0], "flat.pdf")
    made = details.make(plan, details.Wish())
    assert [d.name for d in made] == ["Toilet 2", "Toilet 1", "Kitchen", "Stair",
                                      "Electrical layout", "Distribution board",
                                      "Water and drainage layout"]
    assert all(c["ok"] is not False for d in made for c in d.checks)
    stair = dict(made[3].tables[0]["rows"])
    assert (stair["Risers"], stair["Riser, mm"], stair["Tread, mm"]) == (18, 166.7, 270)
    toilet = next(r for r in plan.rooms if r.name == "Toilet 1")
    assert abs(toilet.shape.area - 3.0) < 0.01  # 1.5 x 2.0 m


@pytest.mark.parametrize("size", [(1.2, 2.4), (1.5, 1.9), (1.5, 2.4), (1.8, 2.1), (2.4, 1.5),
                                  (3.0, 3.0)])
def test_fittings_never_touch_each_other_or_the_door(size):
    room = rooms.typed("toilet", *size).rooms[0]
    fits, lost = fitout.toilet(room)
    assert not lost and {f.kind for f in fits} == {"wc", "basin", "shower"}
    for n, f in enumerate(fits):
        assert f.shape.difference(room.shape.buffer(1e-6)).area < 1e-6
        assert f.shape.intersection(fitout.blocked(room, 0.4)).area < 1e-3
        assert all(f.shape.intersection(g.shape).area < 1e-3 for g in fits[n + 1:])


@pytest.mark.parametrize("size", [(1.8, 2.8), (2.4, 3.3), (3.0, 3.0), (3.6, 2.4)])
def test_kitchen_has_sink_hob_and_fridge(size):
    room = rooms.typed("kitchen", *size).rooms[0]
    fits, lost = fitout.kitchen(room)
    assert not lost
    top = shapely.union_all([f.shape for f in fits if f.kind == "counter"])
    for f in fits:
        assert f.shape.intersection(fitout.blocked(room, 0.4)).area < 1e-3
        if f.kind in ("sink", "hob"):
            assert f.shape.difference(top.buffer(1e-6)).area < 1e-3
        elif f.kind == "fridge":
            assert f.shape.intersection(top).area < 1e-3


@pytest.mark.parametrize("size", [(2.4, 4.5, 3.0), (2.2, 4.4, 2.9), (3.0, 5.0, 3.6)])
def test_stair_reaches_the_floor_above(size):
    wide, deep, tall = size
    stair, fits = details.stair_for(wide, deep, tall)
    assert fits and tall / stair.risers <= 0.2
    assert max(q[1] for p in stair.landings for q in p.exterior.coords) <= deep + 1e-6
    assert all(f.width >= 1.0 for f in stair.flights)


def test_circuits_keep_to_the_limits():
    plan = rooms.read(to_pdf(flat())[0], "flat.pdf")
    wired, supply = wiring.wire(plan)
    lines = wiring.circuits(wired)
    lights = [c for c in lines if c["name"][0] == "L"]
    assert all(c["points"] <= 10 and c["watts"] <= 800 for c in lights)
    assert sum(c["points"] for c in lines) == sum(len(w.spots) for w in wired)
    for w in wired:
        room = w.room.shape.buffer(1e-3)
        assert all(room.covers(shapely.Point(s.at)) for s in w.spots)
        if w.room.kind == "toilet":  # its switches are outside
            assert w.room.shape.distance(shapely.Point(w.board.at)) > 0.05
    passage = next(r for r in plan.rooms if r.kind == "passage")
    assert passage.shape.distance(shapely.Point(supply.at)) < 0.01


def test_details_by_the_page():
    form = {"file": ("flat.pdf", to_pdf(flat())[0])}
    made = client.post("/api/details", files=form, data={"sheet": 3}).json()
    assert made["sheets"][2] == "Kitchen" and made["sheet"] == 3
    pdf = client.post("/api/details/export", files=form, data={"kind": "pdf"})
    assert pdf.status_code == 200 and len(pdfium.PdfDocument(pdf.content)) == 7
    for kind in ("dxf", "xlsx"):
        assert client.post("/api/details/export", files=form, data={"kind": kind}).is_success
    typed = client.post("/api/details", data={"room": "stair", "width": 2.4, "depth": 4.5})
    assert typed.json()["sheets"] == ["Stair"]


# --------------------------------------------------------------------------- #
# Rules and corrections
# --------------------------------------------------------------------------- #


def sound(old, new) -> None:
    """A corrected plan has the same outline, no room in a wall and no window beside one."""
    def whole(p):
        return shapely.union_all([p.filled, *(r.shape for r in p.rooms)])

    assert whole(old).symmetric_difference(whole(new)).area < 0.03
    shapes = [r.shape for r in new.rooms]
    assert all(a.intersection(b).area < 1e-3 for i, a in enumerate(shapes) for b in shapes[:i])
    assert all(new.filled.intersection(s).area < 0.02 for s in shapes)
    assert all(o.shape.difference(new.filled.buffer(0.02)).area < 0.01 for o in new.openings)


def test_a_good_flat_only_needs_a_fan():
    plan = rooms.read(to_pdf(flat())[0], "flat.pdf")
    issues, kept, _ = comply.check(plan, comply.Wish())
    assert [(i.key, i.room) for i in issues] == [("vent", "Toilet 1")] and kept > 15


def test_a_wrong_flat_is_found_and_corrected():
    plan = rooms.read(to_pdf(flat(True))[0], "flat.pdf")
    before = plan.filled.wkb
    found = {(i.key, i.room) for i in comply.check(plan, comply.Wish())[0]}
    assert found == {("size", "Toilet 1"), ("vent", "Toilet 1"), ("size", "Toilet 2"),
                     ("vent", "Toilet 2"), ("size", "Kitchen"), ("stairlight", "Stair"),
                     ("stair0", "Stair")}
    new, _, issues, marks = comply.mend(plan, comply.Wish())
    assert plan.filled.wkb == before  # the plan itself stays as it was
    assert all(i.done for i in issues) and len(marks) == 6
    assert {(i.key, i.room) for i in comply.check(new, comply.Wish())[0]} == {("vent", "Toilet 1")}
    sound(plan, new)
    room = {r.name: r.shape for r in new.rooms}
    assert abs(room["Kitchen"].area - 1.8 * 3.6) < 0.02  # was 1.65 x 3.60, wall moved by 0.15
    assert abs(room["Toilet 1"].bounds[0] - room["Toilet 2"].bounds[0]) < 0.01  # one straight wall
    wide, tread, _ = details._measure(new.stairs[0])
    assert wide >= 1.0 and tread >= 0.25 and 3.0 / new.stairs[0].risers <= 0.2


def test_light_is_one_seventh_of_the_floor():
    plan = rooms.typed("bed", 5.0, 5.0)  # a door of 0.9 x 2.1 and a window of 1.2 x 1.2
    issue = comply.check(plan, comply.Wish())[0][0]
    assert issue.key == "light" and "3.33 sq m" in issue.text and "3.57 is" in issue.text
    new, _, issues, _ = comply.mend(plan, comply.Wish())
    assert issues[0].done == "window made 1.45 m wide, it was 1.20"
    sound(plan, new)


def test_too_many_floors_are_taken_off():
    plan = rooms.read(to_pdf(flat())[0], "flat.pdf")
    site = comply.stand(plan, comply.Wish(floors=6, wide=14, deep=15))
    assert site["ok"] and site["floors"] < 6
    assert site["built"] <= 2.7 * 14 * 15 and site["high"] <= site["base"]["limit"]
    assert all(i.done for i in site["issues"])
    small = comply.stand(plan, comply.Wish(floors=2, wide=11, deep=15))
    assert not small["ok"] and "too wide" in small["issues"][0].text


def test_rules_by_the_page():
    form = {"file": ("flat.pdf", to_pdf(flat(True))[0])}
    made = client.post("/api/rules", files=form, data={"width": 16, "depth": 15}).json()
    assert made["sheets"] == ["Corrected plan", "What was wrong", "On the plot"]
    assert len(made["spots"]) == 6 and not [c for c in made["checks"] if c["ok"] is False]
    for kind in ("pdf", "dxf", "xlsx"):
        assert client.post("/api/rules/export", files=form, data={"kind": kind}).is_success
    assert client.post("/api/rules", files=form, data={"place": "own"}).status_code == 422


def test_sheets_lie_beside_a_map_at_its_real_place():
    """In AutoCAD such a file opened empty: the second sheet was 2,500 km below the first."""
    from plan2cad.site.drawing import Drawing

    first, second = (Drawing((x, y, x + 100, y + 80)) for x, y in ((252000, 2546000), (0, 0)))
    for sheet in (first, second):
        x0, y0, x1, y1 = sheet.box
        sheet.line([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], "A", closed=True)
    first.pages.append(second)
    doc = ezdxf.read(io.StringIO(first.to_dxf().decode()))
    assert not doc.modelspace().query("TEXT")  # these sheets have no names
    one, two = (np.array(e.get_points("xy")) for e in doc.modelspace())
    assert one.min(0).tolist() == [252000, 2546000]  # the map keeps its place on the earth
    assert two.min(0)[1] == 2546000 and one.max(0)[0] < two.min(0)[0] < one.max(0)[0] + 50
    view = doc.viewports.get("*Active")[0].dxf
    assert abs(view.center[1] - 2546040) < 1 and 80 < view.height < 400
