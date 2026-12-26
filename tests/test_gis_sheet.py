"""Map files as a tool: CAD in, the place from known points, every kind of file out."""

import io
import json
import math
import zipfile

import ezdxf
import numpy as np
import pytest
import shapely
from fastapi.testclient import TestClient
from shapely.geometry import GeometryCollection, LineString, Point, box

from plan2cad import gis
from plan2cad.gis import cad, sheet
from plan2cad.model import DrawingError
from plan2cad.server import STATIC, app

client = TestClient(app)
PLOTS = (STATIC / "examples" / "plots.geojson").read_bytes()


def drawing(unit=6, factor=1.0) -> bytes:
    doc = ezdxf.new("R2010", units=unit)
    space = doc.modelspace()
    ring = [(x * factor, y * factor) for x, y in ((0, 0), (40, 0), (40, 25), (0, 25))]
    space.add_lwpolyline(ring, close=True, dxfattribs={"layer": "PLOT"})
    space.add_line((0, 30 * factor), (40 * factor, 30 * factor), dxfattribs={"layer": "ROAD"})
    space.add_circle((20 * factor, 10 * factor), 2 * factor, dxfattribs={"layer": "WELL"})
    space.add_text("12", height=factor, dxfattribs={"layer": "NO"}).set_placement(
        (5 * factor, 5 * factor))
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode()


def moved(points, turn, size, east, north):
    c, s = size * math.cos(turn), size * math.sin(turn)
    return [(x, y, c * x - s * y + east, s * x + c * y + north) for x, y in points]


def text(known) -> str:
    return "\n".join(f"{x} {y} = {e:.4f} {n:.4f}" for x, y, e, n in known)


@pytest.mark.parametrize(("unit", "factor"), [(6, 1), (4, 1000), (0, 1000), (0, 1)])
def test_a_drawing_becomes_layers_in_metres(unit, factor):
    areas, lines, words = cad.read(drawing(unit, factor), "a.dxf")
    assert [a.name for a in (areas, lines, words)] == ["areas", "lines", "words"]
    size = {f.values["layer"]: f.geometry.area for f in areas.features}
    assert size["PLOT"] == pytest.approx(1000) and size["WELL"] == pytest.approx(
        4 * math.pi, rel=0.02)
    assert lines.features[0].geometry.length == pytest.approx(40)
    word = words.features[0].values
    assert (word["layer"], word["text"]) == ("NO", "12") and 0.7 < word["size"] < 1.5
    assert bool(areas.notes) == (unit == 0)


def test_known_points_put_a_drawing_in_its_place():
    """Turned by 11°, and out again as a GeoPackage: the corners by plain trigonometry."""
    known = moved([(0, 0), (40, 0), (40, 25)], math.radians(11), 1, 253410.2, 2546120.5)
    wish = sheet.Wish(own="32643", known=text(known))
    layers, made, _ = sheet.prepare(sheet.read(drawing(), "a.dxf"), wish)
    assert made.rms < 1e-3 and not made.outliers
    back = gis.read(sheet.save(layers, "gpkg"), "a.gpkg")
    assert [a.crs for a in back] == [32643] * 3
    plot = next(f.geometry for f in back[0].features if f.values["layer"] == "PLOT")
    corners = moved([(0, 25)], math.radians(11), 1, 253410.2, 2546120.5)[0][2:]
    assert plot.distance(Point(corners)) < 2e-3 and plot.area == pytest.approx(1000, abs=0.05)
    first = sheet.draw(sheet.read(drawing(), "a.dxf"), wish)[0]
    assert all(c["ok"] for c in first.checks), first.checks


def test_a_wrong_known_point_is_named_and_two_leave_doubt():
    points = [(0, 0), (40, 0), (40, 25), (0, 25), (20, 12), (10, 20)]
    known = [list(k) for k in moved(points, 0.3, 1, 5000, 9000)]
    known[3][2] += 7
    layers = sheet.read(drawing(), "a.dxf")
    first = sheet.draw(layers, sheet.Wish(own="32643", known=text(known)))[0]
    rows = next(t["rows"] for t in first.tables if t["title"] == "Known points")
    assert [r[0] for r in rows if r[4]] == ["4"]
    assert any(c["ok"] is False and "known points" in c["text"].lower() for c in first.checks)
    two = sheet.draw(layers, sheet.Wish(own="32643", known=text(known[:2])))[0]
    assert any(c["ok"] is None and "No known point is left" in c["text"] for c in two.checks)


def test_a_wrong_unit_shows_in_the_fit():
    known = moved([(0, 0), (40, 0), (0, 25)], 0, 0.3048, 1000, 2000)
    first = sheet.draw(sheet.read(drawing(), "a.dxf"), sheet.Wish(own="32643",
                                                                  known=text(known)))[0]
    assert any("0.3048 times" in c["text"] for c in first.checks)


@pytest.mark.parametrize("bad", ["1 2 3", "1,234 5 = 6 7 8", "a b = c d", "1 2 = 3 4 5",
                                 "1 2 = 3 4; 1 2 = 3 9; 1 2 = 0 0"])
def test_known_points_that_are_not_clear(bad):
    with pytest.raises(DrawingError):
        sheet.prepare(sheet.read(drawing(), "a.dxf"), sheet.Wish(own="32643", known=bad))


def test_degrees_become_metres_and_the_size_is_right():
    """The example was made from plots of 18 m by 26 m on the UTM grid, turned by 11°."""
    first = sheet.draw(sheet.read(PLOTS, "plots.geojson"), sheet.Wish())[0]
    done = sheet.prepare(sheet.read(PLOTS, "plots.geojson"), sheet.Wish())[0][0]
    assert done.crs == 32643 and not first.graph
    areas = sorted(f.geometry.area for f in done.features if f.values["kind"] == "plot")
    assert areas == pytest.approx([15 * 26] * 2 + [18 * 26] * 10, abs=0.1)
    assert {"1", "12"} <= {a["text"] for a in first.art if a["kind"] == "text"}
    again = gis.to(done, 4326)
    for a, b in zip(sheet.read(PLOTS, "plots.geojson")[0].features, again.features):
        assert np.abs(shapely.get_coordinates(a.geometry)
                      - shapely.get_coordinates(b.geometry)).max() < 1e-10


def test_mixed_shapes_fit_into_shapefiles():
    rows = [gis.Feature(box(0, 0, 1, 1), {"name of the owner": "A"}),
            gis.Feature(LineString([(0, 0), (3, 4)]), {"name of the owner": "B"}),
            gis.Feature(GeometryCollection([Point(1, 1), box(5, 5, 6, 7)]),
                        {"name of the owner": "C"}), gis.Feature(None, {"name of the owner": "D"})]
    layer = gis.Layer("a/b", 32643, ["name of the owner"], rows)
    with pytest.warns(UserWarning, match="10 characters"):
        back = gis.read(sheet.save([layer], "shp"), "a.zip")
    count = {a.name: sum(f.geometry is not None for f in a.features) for a in back}
    assert count == {"a-b areas": 2, "a-b lines": 1, "a-b points": 1}
    assert sum(len(a.features) for a in back) == 5  # the one without a shape is kept too
    first = sheet.draw([layer], sheet.Wish())[0]
    assert any("name of the owner" in n for n in first.notes)
    assert any(c["text"].startswith("1 rows have no shape") for c in first.checks)


def test_a_map_past_the_date_line_by_rounding_is_kept():
    """Published world maps reach 180.00000000000006 degrees."""
    ring = box(170, -10, 180.00000000000006, 10)
    layer = gis.Layer("w", 4326, [], [gis.Feature(ring, {})])
    assert gis.read(gis.write([layer], "geojson"), "w.geojson")[0].features[0].geometry.equals(ring)
    with pytest.raises(DrawingError):
        gis.write([gis.Layer("w", 4326, [], [gis.Feature(box(170, 0, 180.001, 1), {})])], "geojson")


def test_other_zones_of_the_north():
    """Paris, zone 31: the central meridian lies at 500 km."""
    east, _, turn, scale = gis.forward(3, 48.85, 32631)
    assert (east, turn, scale) == pytest.approx((500000, 0, 0.9996), abs=1e-6)


def test_a_wide_map_stays_in_degrees():
    layer = gis.Layer("w", 4326, [], [gis.Feature(box(60, 5, 95, 35), {})])
    first = sheet.draw([layer], sheet.Wish())[0]
    assert first.graph and any("too wide" in n for n in first.notes)
    with pytest.raises(DrawingError, match="too wide"):
        sheet.draw([layer], sheet.Wish(to="utm"))


def ask(path="/api/gis", content=PLOTS, name="plots.geojson", **data):
    return client.post(path, files={"file": (name, content)}, data=data)


def test_a_drawing_in_degrees_keeps_its_shape():
    first = sheet.draw(sheet.read(PLOTS, "plots.geojson"), sheet.Wish(to="4326"))[0]
    source = sheet.read(PLOTS, "plots.geojson")[0].features[0].geometry
    drawn = next(a["points"][0] for a in first.art if a["kind"] == "area")
    assert np.allclose(drawn, source.exterior.coords[:-1], rtol=0, atol=1e-9)
    box = first.outline()["box"]
    assert box[0] < min(p[0] for p in drawn) and box[2] > max(p[0] for p in drawn)


def test_every_file_of_the_tool():
    page = ask().json()
    assert page["kinds"] == sheet.KINDS and len(page["tables"]) == 2
    begin = {"pdf": b"%PDF", "dxf": b"", "xlsx": b"PK", "shp": b"PK", "gpkg": b"SQLite",
             "geojson": b"{"}
    for kind, start in begin.items():
        got = ask("/api/gis/export", kind=kind)
        assert got.status_code == 200 and got.content.startswith(start), kind
    saved = json.loads(ask("/api/gis/export", kind="geojson", to="4326").content)
    assert len(saved["features"]) == len(json.loads(PLOTS)["features"]) and "crs" not in saved
    packed = ask("/api/gis/export", kind="shp").content
    names = zipfile.ZipFile(io.BytesIO(packed)).namelist()
    assert {n.rpartition(".")[2] for n in names} == {"shp", "shx", "dbf", "prj", "cpg"}


def test_one_layer_on_its_own():
    everything = ask(content=drawing(), name="a.dxf", own="32643").json()
    assert everything["sheets"][0] == "All layers" and len(everything["sheets"]) == 4
    saved = json.loads(ask("/api/gis/export", drawing(), "a.dxf", own="32643", kind="geojson",
                           sheet=3).content)
    assert [f["geometry"]["type"] for f in saved["features"]] == ["LineString"]


@pytest.mark.parametrize("data", [{"own": "9999"}, {"to": "moon"}, {"way": "x"}, {"kind": "exe"},
                                  {"known": "1 2 3"}, {"known": "1 1 = 5 5"}])
def test_wrong_wishes_are_refused(data):
    path = "/api/gis/export" if "kind" in data else "/api/gis"
    assert ask(path, **data).status_code == 422


@pytest.mark.parametrize(("name", "content"), [("a.zip", b"PK\x03\x04junk"), ("a.gpkg", b"x" * 99),
                                               ("a.geojson", b"{}"), ("a.dxf", b"junk"),
                                               ("a.exe", b"MZ")])
def test_damaged_files_are_refused(name, content):
    got = ask(content=content, name=name)
    assert got.status_code == 422 and isinstance(got.json()["detail"], str)
