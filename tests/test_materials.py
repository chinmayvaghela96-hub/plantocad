"""What has to be bought: against counts done by hand, and what must hold in any room."""

import io
import json
import math
import random

import openpyxl
import pytest
from fastapi.testclient import TestClient
from shapely import affinity
from shapely.geometry import box

from plan2cad import boq
from plan2cad.cost import book, estimate, materials
from plan2cad.cost.materials import BRICK, CEMENT, JOINT, lay
from plan2cad.model import DrawingError
from plan2cad.server import app


def test_the_mortar_of_a_wall_agrees_with_its_cement():
    """The rate book gives 60 kg for a wall in 1:6 and 250 kg for the mortar alone, so 0.24 cu m of
    mortar. Bricks of 230 x 110 x 70 mm with 10 mm joints leave 0.23."""
    count = 1 / math.prod(s + JOINT for s in BRICK)
    assert count == pytest.approx(434, abs=0.5)
    assert 1 - count * math.prod(BRICK) == pytest.approx(CEMENT["06002BA"][0] / 250, abs=0.015)


def test_tiles_counted_by_hand():
    one = [("Room", box(0, 0, 3.0, 2.4))]
    r = lay(one, 0.6, 0)[0]
    assert (r.whole, r.cut) == (20, 0)  # 5 x 4, nothing to cut
    r = lay([("Room", box(0, 0, 3.3, 2.4))], 0.6, 0)[0]
    assert (r.whole, r.cut) == (20, 4)  # a row of 300 mm: the saw leaves less than a second half
    r = lay([("Room", box(0, 0, 3.29, 2.4))], 0.6, 0)[0]
    assert (r.whole, r.cut) == (20, 2)  # 290 mm: two out of every tile
    # The second room takes the offcuts of the first.
    pair = lay([("A", box(0, 0, 0.29, 0.6)), ("B", box(5, 0, 5.29, 0.6))], 0.6, 0)
    assert [p.cut for p in pair] == [1, 0]


def test_any_room_is_covered():
    rng = random.Random(3)
    for _ in range(40):
        w, d = rng.uniform(0.9, 6), rng.uniform(0.9, 6)
        room = box(0, 0, w, d)
        if rng.random() < 0.5:  # an L
            room = room.difference(box(w * rng.uniform(.4, .8), d * rng.uniform(.4, .8), 9, 9))
        size = rng.choice((0.3, 0.6, 0.9))
        r = lay([("Room", room)], size)[0]
        area = (r.whole + r.cut) * (size + 0.003) ** 2
        assert area >= room.area - 1e-6, "less tiles than floor"
        assert r.whole <= room.area / size ** 2 + 1e-9
        assert r.whole + r.cut <= math.ceil(w / size + 1) * math.ceil(d / size + 1)
        turned = lay([("Room", affinity.rotate(room, 31, origin=(2, 7)))], size)[0]
        assert abs(turned.whole + turned.cut - r.whole - r.cut) <= max(1, 0.05 * r.whole)


def made(wish=None, choice=None):
    walls = {"thick_m3": 10.0, "thin_m2": 20.0}
    rows = [boq.Row(t, u, a) for t, u, a in (
        ("Brick or block work in walls", "cu m", 10), ("Inside plaster on walls", "sq m", 100),
        ("Ceiling plaster", "sq m", 7.2), ("Outside plaster", "sq m", 0),
        ("Flooring", "sq m", 7.2), ("Skirting", "m", 0))]
    data = {"parts": [("All", rows)], "walls": walls, "openings": [], "areas": [], "not_in": ""}
    found = estimate.of_floor(data, book.load("ahmedabad-2023-24"), choice)
    return materials.of(found, [("Room", box(0, 0, 3.0, 2.4))], wish)


def test_a_floor_added_up_by_hand():
    got = {n.name.split()[0]: n for n in made({"cement": 0, "sand": 0, "bricks": 0, "tiles": 0})[
        "needs"]}
    kilos = 10 * 60 + 20 * 8.68 + 100 * 4.13 + 7.2 * 2.85 + 7.2 * 10.44
    assert got["Cement"].net * 50 == pytest.approx(kilos)
    assert got["Cement"].buy == math.ceil(kilos / 50)
    assert got["Bricks"].net == pytest.approx(10 / (.24 * .12 * .08) + 20 / (.24 * .08))
    assert got["Floor"].net == pytest.approx(20) and got["Floor"].buy >= 20
    more = {n.name.split()[0]: n for n in made({"bricks": 10})["needs"]}
    assert more["Bricks"].buy == pytest.approx(more["Bricks"].net * 1.1, abs=10)
    stone = made(choice=estimate.Choice(floor="kota"))
    assert not stone["laid"]  # slabs are not tiles


@pytest.mark.parametrize("bad", [{"sand": -1}, {"sand": 51}, {"sand": "x"}, {"sand": math.nan}])
def test_a_wrong_loss_is_told(bad):
    with pytest.raises(DrawingError):
        made(bad)


def test_on_the_page_and_in_excel():
    client = TestClient(app)
    with open("plan2cad/static/examples/house.pdf", "rb") as f:
        read = client.post("/api/read", files={"file": ("house.pdf", f)}).json()
    held = json.dumps({"items": read["items"], "mm_per_unit": read["scale"]["mm_per_unit"]})
    files = {"drawing": ("d.json", held)}
    got = client.post("/api/cost/floor", files=files).json()["materials"]
    assert {n["name"].split()[0] for n in got["needs"]} == {"Cement", "Sand", "Bricks", "Floor"}
    assert all(n["buy"] >= n["net"] for n in got["needs"]) and got["rooms"]
    reply = client.post("/api/cost/floor", files=files, data={"kind": "xlsx"})
    page = openpyxl.load_workbook(io.BytesIO(reply.content))["Materials"]
    assert [page.cell(4 + i, 4).value for i in range(4)] == [n["buy"] for n in got["needs"]]
    wrong = client.post("/api/cost/floor", files=files, data={"wish": '{"loss": 5}'})
    assert wrong.status_code == 422
