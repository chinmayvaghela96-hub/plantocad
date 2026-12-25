"""The base plan changes: other drawings made on it get the change, and keep their own work."""

import io
import zipfile

import ezdxf
import pytest
from fastapi.testclient import TestClient

from plan2cad import dxf_reader, update
from plan2cad.model import DrawingError
from plan2cad.server import app
from plan2cad.update_api import _safe
from tests.plans import flat

MOVE = 300  # the wall between bed room 1 and the toilets goes to the right


def base(late=False, at=(0, 0), only=None, names=None, extra=None, block=False, unit=1.0):
    doc = ezdxf.new("R2010", units=4, setup=True)
    space = doc.modelspace()
    put = doc.blocks.new("BASEPLAN") if block else space
    ox, oy = (0, 0) if block else at
    if block:
        space.add_blockref("BASEPLAN", at, dxfattribs={"xscale": unit, "yscale": unit})
        unit = 1.0

    def m(p):
        x, y = p
        if late and 4000 <= x <= 4150 and y >= 5000:
            x += MOVE
        return x * unit + ox, y * unit + oy

    for layer, kind, data in flat().items:
        if only and layer not in only:
            continue
        look = {"layer": (names or {}).get(layer, layer)}
        if kind == "poly":
            put.add_lwpolyline([m(p) for p in data[0]], close=data[1], dxfattribs=look)
        elif kind == "arc":
            put.add_arc(m(data[0]), data[1] * unit, *data[2:], dxfattribs=look)
        else:
            put.add_text(data[2], height=data[1] * unit, rotation=data[3],
                         dxfattribs=look).set_placement(m(data[0]))
    if extra:
        extra(doc, space, at)
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode()


def electrical(doc, space, at):
    x, y = at
    switch = doc.blocks.new("SWITCH")
    switch.add_circle((0, 0), 60)
    switch.add_line((0, 0), (90, 90))
    lamp = doc.blocks.new("LAMP")
    lamp.add_circle((0, 0), 150)
    look = {"layer": "E-LIGHT"}
    space.add_blockref("SWITCH", (x + 3950, y + 6500), look)  # on the wall that moves
    space.add_blockref("SWITCH", (x + 330, y + 6500), look)  # on the wall that stays
    space.add_blockref("LAMP", (x + 2100, y + 7000), look)
    space.add_line((x + 2100, y + 7000), (x + 3950, y + 6500), {"layer": "E-WIRE"})
    space.add_linear_dim(base=(x + 2000, y + 7800), p1=(x + 230, y + 7800),
                         p2=(x + 4030, y + 7800), dxfattribs={"layer": "E-DIM"}).render()


WALLS = {"A-WALL": "BASE-W", "A-DOOR": "BASE-D", "A-GLAZ": "BASE-G"}


@pytest.fixture(scope="module")
def change():
    return update.changed(dxf_reader.load(base()), dxf_reader.load(base(True)))


def ends(content, layer):
    space = dxf_reader.load(content).modelspace()
    return {round(p[0]) for e in space.query(f'LWPOLYLINE[layer=="{layer}"]')
            for p in e.get_points("xy")}


@pytest.mark.parametrize("at", [(0, 0), (50000, -20000)])
def test_an_electrical_drawing_follows(change, at):
    before = base(at=at, only=list(WALLS), names=WALLS, extra=electrical)
    out = update.update(change, before, "E-01.dxf")
    assert out.fits and out.content and not out.ask
    x = at[0]
    walls = ends(out.content, "BASE-W")
    assert {4330 + x, 4445 + x} <= walls and not {4030 + x, 4145 + x} & walls
    space = dxf_reader.load(out.content).modelspace()
    switches = sorted(round(e.dxf.insert.x - x) for e in space.query('INSERT[name=="SWITCH"]'))
    assert switches == [330, 3950 + MOVE]
    assert round(space.query('INSERT[name=="LAMP"]').first.dxf.insert.x - x) == 2100
    wire = space.query('LINE[layer=="E-WIRE"]').first
    assert (round(wire.dxf.start.x - x), round(wire.dxf.end.x - x)) == (2100, 3950 + MOVE)
    dim = space.query("DIMENSION").first
    assert round(dim.get_measurement()) == 4100
    assert "4100" in " ".join(e.plain_text() for e in dim.virtual_entities()
                              if e.dxftype() in ("TEXT", "MTEXT"))
    # What the drawing did not show does not come in.
    assert {e.dxf.layer for e in space} == {*WALLS.values(), "E-LIGHT", "E-WIRE", "E-DIM",
                                            "REV-CLOUD"}


def test_the_rest_of_the_drawing_is_as_it_should_be(change):
    out = update.update(change, base(only=list(WALLS), names=WALLS), "F.dxf")
    def walls(content):
        found = dxf_reader.load(content).modelspace().query('LWPOLYLINE[layer=="BASE-W"]')
        return sorted(tuple(sorted((round(x), round(y)) for x, y in e.get_points("xy")))
                      for e in found)

    now, want = walls(out.content), walls(base(True, only=list(WALLS), names=WALLS))
    assert now == want


def test_a_base_that_is_a_block_in_other_units(change):
    out = update.update(change, base(at=(500, 100), block=True, unit=0.1, extra=None), "B.dxf")
    assert out.fits and out.content
    block = dxf_reader.load(out.content).blocks.get("BASEPLAN")
    walls = {round(p[0]) for e in block.query('LWPOLYLINE[layer=="A-WALL"]')
             for p in e.get_points("xy")}
    assert {4330, 4445} <= walls and not {4030, 4145} & walls


def test_lines_that_were_exploded(change):
    doc = dxf_reader.load(base(only=["A-WALL"]))
    space = doc.modelspace()
    for e in list(space.query("LWPOLYLINE")):
        e.explode()
    out = io.StringIO()
    doc.write(out)
    made = update.update(change, out.getvalue().encode(), "X.dxf")
    assert made.fits and made.removed and made.added


def test_something_in_the_way_is_asked(change):
    def table(doc, space, at):
        doc.blocks.new("TABLE").add_lwpolyline([(0, 0), (700, 0), (700, 700), (0, 700)], close=True)
        space.add_blockref("TABLE", (4400, 7300), {"layer": "F-FURN"})

    out = update.update(change, base(only=list(WALLS), extra=table), "F.dxf")
    assert [t for t, _ in out.ask] == ['"TABLE" stands where the new plan has a line']


def test_a_drawing_of_something_else(change):
    doc = ezdxf.new()
    for n in range(30):
        doc.modelspace().add_line((0, n * 37), (900 + n * n, n * 37 + 5))
    out = io.StringIO()
    doc.write(out)
    made = update.update(change, out.getvalue().encode(), "S.dxf")
    assert not made.fits and made.content is None and "does not show the base" in made.note


def test_two_equal_versions():
    with pytest.raises(DrawingError, match="Nothing changed"):
        update.changed(dxf_reader.load(base()), dxf_reader.load(base()))


def test_a_switch_that_lies_over_a_turned_block(change):
    def extra(doc, space, at):
        doc.blocks.new("SWITCH").add_circle((0, 0), 6)
        ref = space.query('INSERT[name=="BASEPLAN"]').first
        ref.dxf.rotation = 90
        space.add_blockref("SWITCH", ref.matrix44().transform((3950, 6500, 0)))

    out = update.update(change, base(at=(500, 100), block=True, unit=0.1, extra=extra), "T.dxf")
    space = dxf_reader.load(out.content).modelspace()
    at = space.query('INSERT[name=="SWITCH"]').first.dxf.insert
    ref = space.query('INSERT[name=="BASEPLAN"]').first
    want = ref.matrix44().transform((3950 + MOVE, 6500, 0))
    assert at.isclose(want, abs_tol=0.5) and out.moved == ['"SWITCH"']


def test_a_size_of_the_base_comes_along():
    def dim(x):
        return lambda doc, space, at: space.add_linear_dim(
            base=(at[0], at[1] + 9900), p1=(at[0], at[1] + 9090),
            p2=(at[0] + x, at[1] + 9090)).render()

    change = update.changed(dxf_reader.load(base(extra=dim(4030))),
                            dxf_reader.load(base(True, extra=dim(4330))))
    out = update.update(change, base(at=(700, 900), extra=dim(4030)), "D.dxf")
    dims = dxf_reader.load(out.content).modelspace().query("DIMENSION")
    assert len(dims) == 1 and round(dims.first.get_measurement()) == 4330
    lines = [e for e in dims.first.virtual_entities() if e.dxftype() == "LINE"]
    assert lines and max(e.dxf.end.x for e in lines) == pytest.approx(700 + 4330, abs=5)


def test_old_files_keep_their_letters(change):
    doc = dxf_reader.load(base(only=list(WALLS)))
    doc.dxfversion, doc.encoding = "R2000", "cp1252"
    doc.modelspace().add_text("Küche 3 × 4 m²", height=100).set_placement((6500, 3000))
    out = update.update(change, dxf_reader.dump(doc), "O.dxf")
    texts = [e.dxf.text for e in dxf_reader.load(out.content).modelspace().query("TEXT")]
    assert "Küche 3 × 4 m²" in texts


def test_every_copy_of_the_plan_on_a_sheet(change):
    """Lights, power and water side by side, one of them as a block."""
    def more(doc, space, at):
        electrical(doc, space, at)
        for layer, kind, data in flat().items:
            if kind == "poly" and layer in WALLS:
                space.add_lwpolyline([(x + 20000, y + 500) for x, y in data[0]], close=data[1],
                                     dxfattribs={"layer": WALLS[layer]})
        space.add_blockref("SWITCH", (23950, 7000), {"layer": "E-LIGHT"})

    out = update.update(change, base(only=list(WALLS), names=WALLS, extra=more), "E.dxf")
    walls = ends(out.content, "BASE-W")
    assert out.fits == 2
    assert {4330, 4445, 24330, 24445} <= walls and not {4030, 4145, 24030, 24145} & walls
    space = dxf_reader.load(out.content).modelspace()
    assert sorted(round(e.dxf.insert.x) for e in space.query('INSERT[name=="SWITCH"]')) == [
        330, 4250, 24250]


def test_two_flats_from_one_block_are_not_both_changed(change):
    """The twin flat is a copy of the block, and only the first one is in the base."""
    def twin(doc, space, at):
        space.add_blockref("BASEPLAN", (30000, 0), {"xscale": -1})

    out = update.update(change, base(block=True, extra=twin), "T.dxf")
    space = dxf_reader.load(out.content).modelspace()
    xs = {round(p[0]) for e in space.query('LWPOLYLINE[layer=="A-WALL"]')
          for p in e.get_points("xy")}
    assert 4330 in xs and 4030 not in xs and 30000 - 4030 in {abs(x) for x in xs}


def test_a_short_wire_stays_at_its_lamp(change):
    def wire(doc, space, at):
        doc.blocks.new("SWITCH").add_circle((0, 0), 60)
        space.add_blockref("SWITCH", (4225, 7300))
        space.add_line((4950, 7600), (4225, 7300), {"layer": "WIRE"})

    out = update.update(change, base(only=list(WALLS), extra=wire), "W.dxf")
    line = dxf_reader.load(out.content).modelspace().query('LINE[layer=="WIRE"]').first
    assert (round(line.dxf.start.x), round(line.dxf.end.x)) == (4950, 4225 + MOVE)


def files(*names):
    out = []
    for field, name in names:
        with open(f"plan2cad/static/examples/{name}", "rb") as f:
            out.append((field, (name, f.read())))
    return out


SET = (("old", "set-old.dxf"), ("new", "set-new.dxf"), ("others", "set-electrical.dxf"),
       ("others", "set-furniture.dxf"))


def test_the_page():
    client = TestClient(app)
    made = client.post("/api/update", files=files(*SET)).json()
    assert made["sheets"] == ["The base", "set-electrical.dxf", "set-furniture.dxf"]
    assert all(c["ok"] for c in made["checks"])
    tables = {t["title"]: t["rows"] for t in made["tables"]}
    assert ["Bed room 1", 15.2, 16.4, 1.2] in tables["Rooms, sq m"]
    assert ["A-01 Floor plan", "Changed"] in tables["Sheets drawn from the plan"]
    assert ["Kitchen", "Unchanged"] in tables["Sheets drawn from the plan"]
    pack = client.post("/api/update/export", files=files(*SET), data={"kind": "zip"})
    names = zipfile.ZipFile(io.BytesIO(pack.content)).namelist()
    for name in ("Updated drawings/set-electrical.dxf", "Marked changes/Base.pdf",
                 "From the new plan/3D model for SketchUp.dae", "What changed.xlsx"):
        assert name in names


def test_names_cannot_leave_the_zip():
    used = set()
    assert _safe("..\\..\\a/b.dxf", used) == "b.dxf"
    assert _safe("B.dxf", used) == "B (2).dxf"


def test_a_pdf_cannot_be_updated():
    got = TestClient(app).post("/api/update", files=[("old", ("a.pdf", b"%PDF")),
                                                     ("new", ("b.pdf", b"%PDF"))])
    assert got.status_code == 422 and "only a DWG or DXF" in got.json()["detail"]
