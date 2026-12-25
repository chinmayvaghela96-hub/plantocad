"""The file for the online permission system, read back the way such a system reads it."""

import io
import re
import zipfile

import ezdxf
import openpyxl
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import LineString, Point, Polygon

from plan2cad import dwg
from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site import permit, portal, rooms, rules
from tests.plans import bungalow, flat, to_pdf

client = TestClient(app)
FREE = {"_NetPlot", "_ResiFSI", "_CommFSI", "_Tree"}  # the guides ask for no name on these
OPEN = {"_SewageLine", "_WaterLine", "_GroundLevel"}


@pytest.fixture(scope="module")
def floors():
    return [rooms.read(to_pdf(bungalow(up))[0], "house.pdf") for up in (False, True)]


@pytest.fixture(scope="module")
def one():
    return rooms.read(to_pdf(flat())[0], "flat.pdf")


def read(content: bytes) -> dict:
    """Closed outlines, open lines and words of every layer that starts with a line."""
    doc = ezdxf.read(io.StringIO(content.decode("utf-8")))
    assert not doc.audit().errors
    assert doc.units == 6
    out = {}
    for e in doc.modelspace():
        layer = e.dxf.layer
        if not layer.startswith("_"):
            continue
        assert e.dxftype() in ("LWPOLYLINE", "TEXT", "INSERT")
        here = out.setdefault(layer, {"closed": [], "open": [], "words": []})
        if e.dxftype() == "TEXT":
            here["words"].append((e.dxf.text, Point(e.dxf.insert.x, e.dxf.insert.y)))
        elif e.dxftype() == "LWPOLYLINE":
            assert e.dxf.const_width == 0 and e.dxf.elevation == 0
            points = [p[:2] for p in e.get_points()]
            here["closed" if e.closed else "open"].append(
                Polygon(points) if e.closed else LineString(points))
    return out


def proven(found: dict) -> None:
    def inside(inner, *outer):
        homes = [g.buffer(1e-3) for o in outer for g in found.get(o, {"closed": []})["closed"]]
        for g in found.get(inner, {"closed": []})["closed"]:
            assert any(h.contains(g) for h in homes), (inner, outer, g.bounds)

    for layer, v in found.items():
        assert all(g.is_valid and g.area > 1e-3 for g in v["closed"]), layer
        for g in v["closed"]:  # exactly one name inside each, where the guides want one
            names = [t for t, p in v["words"] if g.contains(p)]
            if layer in FREE:
                assert not names
            elif layer == "_Parking":
                assert names
            else:
                assert len(names) == 1, (layer, names)
        if layer in OPEN:
            assert v["open"] and not v["closed"]
            for _, p in v["words"]:
                assert min(g.distance(p) for g in v["open"]) < 1e-3
    inside("_PropWork", "_Plot")
    inside("_NetPlot", "_Plot")
    inside("_Floor", "_Building")
    inside("_Section", "_Building")
    inside("_FloorInSection", "_Section")
    for layer in ("_ResiFSI", "_CommFSI", "_Balcony", "_Terrace"):
        inside(layer, "_Floor")
    for layer in ("_Room", "_Door", "_Window", "_Lift", "_StairCase", "_CarpetArea", "_Passage",
                  "_Chowk", "_VentilationShaft"):
        inside(layer, "_ResiFSI", "_CommFSI", "_Balcony")
    (lot,) = found["_Plot"]["closed"]
    for road in found["_MainRoad"]["closed"]:
        assert road.intersection(lot).area < 1e-3 and road.distance(lot) < 1e-3
    kinds = [*found["_Floor"]["closed"], *found["_Section"]["closed"]]
    for i, a in enumerate(kinds):
        assert all(a.disjoint(b) for b in kinds[:i])


def test_a_house_is_drawn_as_the_system_reads_it(floors):
    made = portal.make(floors, permit.Wish(wide=12, deep=20))
    found = read(made.dxf)
    proven(found)
    assert not made.asks
    assert found["_Plot"]["closed"][0].area == pytest.approx(240)
    whole = 9.23 * 11.19
    assert [g.area for g in found["_ResiFSI"]["closed"]] == pytest.approx([whole] * 2, abs=0.05)
    assert found["_PropWork"]["closed"][0].area == pytest.approx(whole, abs=0.03)
    names = {t for t, _ in found["_Floor"]["words"]}
    assert names == {"GROUND FLOOR PLAN", "FIRST FLOOR PLAN", "TERRACE FLOOR PLAN"}
    # Every floor has the name it has in the section.
    levels = {t for t, _ in found["_FloorInSection"]["words"]}
    assert {n.removesuffix(" PLAN") for n in names} == levels
    assert len(found["_Door"]["closed"]) + len(found["_Window"]["closed"]) == sum(
        len(p.openings) for p in floors)
    assert sum(g.area for g in found["_CarpetArea"]["closed"]) == pytest.approx(
        sum(permit.carpet(p) for p in floors), abs=0.1)
    steps = sum(len(f.lines) for p in floors for s in p.stairs for f in s.flights)
    assert len(found["_StairCase"]["open"]) >= steps
    assert any(re.fullmatch(r"9\.00 M WIDE MAIN ROAD", t) for t, _ in found["_MainRoad"]["words"])


@pytest.mark.parametrize("wish", [
    permit.Wish(wide=30, deep=40, use=rules.FLATS, floors=4, stilt=True, road=18),
    permit.Wish(wide=30, deep=40, use=rules.SHOPS, floors=3, road=18),
    permit.Wish(lot=Polygon([(0, 0), (17, 2), (19, 24), (-1, 22)]), floors=1),
])
def test_other_buildings_and_plots(one, wish):
    found = read(portal.make([one], wish).dxf)
    proven(found)
    names = {t for t, _ in found["_Floor"]["words"]}
    if wish.stilt:
        assert "TYPICAL-1-4 FLOOR PLAN" in names and "GROUND FLOOR PLAN" in names
        assert any(t == "CP" for t, _ in found["_Parking"]["words"])
    assert ("_CommFSI" in found) == (wish.use == rules.SHOPS)


def test_a_shape_with_holes_becomes_whole_outlines():
    ring = Polygon([(0, 0), (9, 0), (9, 6), (0, 6)], [[(2, 2), (3, 2), (3, 3), (2, 3)],
                                                     [(6, 3), (7, 3), (7, 5), (6, 5)]])
    parts = portal.whole(ring)
    assert not any(p.interiors for p in parts)
    assert sum(p.area for p in parts) == pytest.approx(ring.area)


def template(*names) -> bytes:
    doc = ezdxf.new("R2010")
    for n, name in enumerate(names):
        doc.layers.add(name, color=n + 1)
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode()


def test_the_names_of_the_authority_win(floors):
    own = ["_PLOT", "_Net Plot", "_PropWork", "_Main Road", "_CompoundWall", "_Building", "_Floor",
           "_ResiFSI", "_CarpetFSI", "_Room", "_Door", "_Window", "_StairCase", "_LiftWell",
           "_SectionFloor", "_Section", "_GroundLevel", "_Terrace", "_Tank", "_Parking"]
    names = portal.names_of(template(*own), "blank.dxf")
    made = portal.make(floors, permit.Wish(wide=12, deep=20), names)
    found = read(made.dxf)
    assert {"_PLOT", "_Net Plot", "_Main Road", "_CarpetFSI", "_SectionFloor"} <= set(found)
    assert "_CarpetArea" not in found
    assert any("no layer for: trees" in a for a in made.asks)
    with pytest.raises(DrawingError, match="no layers of an online"):
        portal.layers(portal.names_of(template("WALLS", "DOORS"), "x.dxf"))
    with pytest.raises(DrawingError):
        portal.names_of(b"nothing", "x.dxf")


def test_it_can_be_downloaded(floors):
    files = {"file": ("g.pdf", to_pdf(bungalow(False))[0]),
             "first": ("f.pdf", to_pdf(bungalow(True))[0])}
    got = client.post("/api/approval/export", files=files, data={"kind": "portal"})
    assert got.status_code == 200, got.text
    z = zipfile.ZipFile(io.BytesIO(got.content))
    assert {"portal.dxf", "layers.xlsx"} <= set(z.namelist())
    proven(read(z.read("portal.dxf")))
    if dwg.available():
        assert z.read("portal.dwg")[:2] == b"AC"
    page = openpyxl.load_workbook(io.BytesIO(z.read("layers.xlsx"))).active
    said = [str(c.value) for c in page["A"]]
    assert "_PropWork" in said and any("is not published" in s for s in said)
    files["template"] = ("blank.dxf", template("_Plot", "_Floor", "_Room", "_Door", "_Window",
                                               "_PropWork"))
    seen = client.post("/api/approval", files=files).json()
    assert any("portal template: 6 of" in c["text"] for c in seen["checks"])
