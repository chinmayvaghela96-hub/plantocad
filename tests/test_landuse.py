"""The land use map: areas that add up, uses that are right, and a list that can be read back."""

import io

import ezdxf
import pytest
import shapely
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from shapely.geometry import Point

from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.site import around, landuse, uses

LAT, LON = 23.0, 72.5


def town(*things) -> around.Place:
    """A map made by hand: (tags, ring in metres) or (tags, point) or (tags, line)."""
    ky, kx = around._metres(LAT)
    elements, count = [], 0
    for tags, points in things:
        one = isinstance(points, tuple)
        ids = []
        for x, y in [points] if one else points:
            count += 1
            ids.append(count)
            elements.append({"type": "node", "id": count, "lat": LAT + y / ky,
                             "lon": LON + x / kx, **({"tags": tags} if one else {})})
        if not one:
            closed = "highway" not in tags
            count += 1
            elements.append({"type": "way", "id": count, "tags": tags,
                             "nodes": ids + ids[:1] * closed})
    return around.read({"elements": elements}, LAT, LON)


def ring(x, y, w, d):
    return [(x, y), (x + w, y), (x + w, y + d), (x, y + d)]


def at(ground, x, y) -> landuse.Piece:
    return next(p for p in ground.pieces if p.shape.contains(Point(x, y)))


def adds_up(ground):
    area = sum(p.shape.area for p in ground.pieces)
    assert area == pytest.approx(ground.frame.area, rel=2e-4)
    whole = shapely.union_all([p.shape for p in ground.pieces])
    assert whole.area == pytest.approx(area, rel=2e-4), "pieces lie on each other"


def test_a_town_drawn_by_hand():
    place = town(
        ({"highway": "residential"}, [(0, -300), (0, 300)]),  # 6 m and 1.5 m to each side
        ({"landuse": "residential"}, ring(10, -90, 85, 180)),
        ({"amenity": "school", "name": "City School"}, ring(-80, 20, 60, 60)),
        ({"building": "yes"}, ring(-60, 30, 20, 20)),  # in the school
        ({"building": "yes"}, ring(20, 20, 12, 12)),  # a house of the residential land
        ({"building": "apartments"}, ring(20, -60, 12, 12)), ({"shop": "bakery"}, (25, -55)),
        ({"building": "office"}, ring(60, 60, 14, 14)),
        ({"building": "yes"}, ring(-60, -60, 12, 12)),  # nobody knows
        ({"building": "yes"}, ring(-30, -90, 10, 10)), ({"amenity": "clinic"}, (-25, -85)),
        ({"natural": "water"}, ring(-95, -30, 20, 20)))
    ground = landuse.around_place(place, landuse.Wish(100))
    adds_up(ground)
    assert at(ground, 0, 0).use == "transport"
    roads = next(p for p in ground.pieces if p.use == "transport")
    assert roads.shape.area == pytest.approx(9 * 200, rel=0.01)
    school = at(ground, -50, 40)
    assert school.use == "public" and school.name == "City School"
    assert school.shape.area == pytest.approx(3600, rel=0.01)  # its building belongs to it
    assert at(ground, 25, 25).use == "residential"
    assert at(ground, 25, -55).use == "mixed"  # flats with a shop in them
    assert at(ground, 65, 65).use == "commercial"
    assert at(ground, -25, -85).use == "public"
    assert at(ground, -55, -55).use == "" and at(ground, -85, -20).use == "water"
    sheet = landuse.draw(ground, landuse.Wish(100))
    assert any(c["ok"] is None and "looked up" in c["text"] for c in sheet.checks)
    assert all(p.no == "" for p in ground.pieces)  # the kept map is not changed


def test_a_real_place_adds_up_and_survives_the_list():
    place = around._sample()[1]
    wish = landuse.Wish(250)
    ground = landuse.around_place(place, wish)
    adds_up(ground)
    sheet = landuse.draw(ground, wish)
    total = sheet.tables[0]["rows"][-1]
    assert total[2] == pytest.approx(25.0) and total[3] == 100
    # The Excel file goes out, a surveyor writes into it, and it comes back.
    book = load_workbook(io.BytesIO(sheet.to_xlsx("Town")))
    page = book[next(n for n in book.sheetnames if n.startswith("List for"))]
    changed = 0
    for row in page.iter_rows(min_row=4):
        if row[1].value == "Not known":
            row[1].value, changed = "Primary school", changed + 1
    assert changed
    stream = io.BytesIO()
    book.save(stream)
    rows = landuse.listed(stream.getvalue(), "survey.xlsx")
    again = landuse.draw(ground, wish, rows)
    assert any(c["ok"] and "Every piece" in c["text"] for c in again.checks)
    before = {r[0]: r[2] for r in sheet.tables[0]["rows"]}
    after = {r[0]: r[2] for r in again.tables[0]["rows"]}
    assert "Not known" not in after
    assert after["Residential"] == before["Residential"]  # the others stay as they were
    x, y = next(p.at.coords[0] for p in ground.pieces if p.use == "")
    painted = landuse.draw(ground, landuse.Wish(250, paint=((x, y, "industrial"),)))
    assert any(r[0] == "Industrial" for r in painted.tables[0]["rows"])


@pytest.mark.parametrize(("words", "use"), [
    ("Residential", "residential"), ("Row house", "residential"), ("R1", "residential"),
    ("Shop + Residence", "mixed"), ("Residential cum commercial", "mixed"), ("R+C", "mixed"),
    ("House with shop", "mixed"), ("Shops", "commercial"), ("Petrol pump", "commercial"),
    ("Shopping complex", "commercial"), ("Bank", "commercial"), ("Bus station", "transport"),
    ("Police station", "public"), ("Primary School", "public"), ("Hanuman mandir", "public"),
    ("School playground", "public"), ("Warehouse", "industrial"), ("GIDC shed", "industrial"),
    ("Industrial park", "industrial"), ("Garden", "recreation"), ("Playground", "recreation"),
    ("Open plot", "vacant"), ("Vacant", "vacant"), ("Farm", "agriculture"),
    ("Farm house", "residential"), ("Talav", "water"), ("Water tank", "public"),
    ("Post office", "public"), ("Community hall", "public"), ("Parking", "transport"),
    ("xyz", ""), ("12.5", "")])
def test_words_of_a_survey(words, use):
    assert uses.of_words(words) == use


def test_plots_of_a_drawing_with_their_list():
    doc = ezdxf.new("R2010", units=6)
    space = doc.modelspace()
    words = {1: "HOUSE", 2: "SHOP", 3: "", 4: "GARDEN", 5: "", 6: ""}
    for n, word in words.items():
        x, y = (n - 1) % 3 * 20, (n - 1) // 3 * 39  # a street of 9 m between two rows
        space.add_lwpolyline([(x, y), (x + 20, y), (x + 20, y + 30), (x, y + 30)], close=True,
                             dxfattribs={"layer": "PLOTS"})
        space.add_text(str(n), height=2, dxfattribs={"layer": "NO"}).set_placement((x + 9, y + 20))
        if word:
            space.add_text(word, height=2, dxfattribs={"layer": "USE"}).set_placement(
                (x + 5, y + 10))
    stream = io.StringIO()
    doc.write(stream)
    content = stream.getvalue().encode()
    survey = b"Plot,Existing use,Remarks\n3,Temple,Shiva\n5,Gibberish,\n9,House,\n6,Shop+House,\n"
    client = TestClient(app)
    reply = client.post("/api/landuse", files={"file": ("plots.dxf", content),
                                               "list": ("s.csv", survey)}, data={"size": "small"})
    assert reply.status_code == 200, reply.text
    made = reply.json()
    table = {r[0]: r[1:] for r in made["tables"][0]["rows"]}
    assert table["Residential"][:2] == [1, 0.06] and table["Mixed, homes and shops"][0] == 1
    assert table["Public and semi-public"][0] == 1 and table["Recreation"][0] == 1
    assert table["Not known"][0] == 1 and table["Transport"][1] == pytest.approx(0.05)
    said = " ".join(c["text"] for c in made["checks"] if c["ok"] is False)
    assert "Gibberish (No. 5)" in said and "not on the map: 9" in said
    for kind in ("dxf", "xlsx", "pdf", "dae"):
        got = client.post("/api/landuse/export", files={"file": ("plots.dxf", content)},
                          data={"kind": kind, "paint": "50,54,industrial"})
        assert got.status_code == 200 and len(got.content) > 500
    with pytest.raises(DrawingError):
        landuse.listed(b"a,b\n1,2\n", "x.csv")
    assert client.post("/api/landuse", data={}).status_code == 422
