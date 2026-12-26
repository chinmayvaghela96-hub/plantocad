"""Finding the storeys in a file and stacking them into one building."""

import json
import random
import xml.etree.ElementTree as ET

import pytest
import shapely
from fastapi.testclient import TestClient
from shapely.geometry import box

from plan2cad import building, storeys
from plan2cad.convert import read
from plan2cad.model import TEXT, WALL, DrawingError, Item
from plan2cad.server import app

from .test_poured import sheet

N = "{http://www.collada.org/2005/11/COLLADASchema}"
TITLES = ("GROUND FLOOR PLAN", "FIRST FLOOR PLAN", "SECOND FLOOR PLAN")


@pytest.mark.parametrize("text, level, name", [
    ("PROPOSED GROUND FLOOR PLAN", 0, "Ground floor"), ("1st. FLOOR", 1, "1st floor"),
    ("LEVEL 02 PLAN", 2, "Level 02"), ("BASEMENT 2 PLAN", -2, "Basement 2"),
    ("STILT FLOOR PLAN", -0.5, "Stilt floor"), ("12TH FLOOR LAYOUT", 12, "12th floor"),
    ("G.F. PLAN", 0, "Ground floor"), ("FLOOR PLAN", None, "Floor"), ("BED ROOM 1", None, None),
])
def test_names_of_storeys(text, level, name):
    assert storeys.level_of(text) == level
    if name:
        assert storeys.tidy_name(text) == name


def test_every_storey_of_a_set_is_found():
    content = sheet(cover=True, floors=(TITLES[1], TITLES[0], "ROOF PLAN", TITLES[2]))
    assert [(f["page"], f["name"]) for f in storeys.floor_pages(content)] == [
        (3, "Ground floor"), (2, "First floor"), (5, "Second floor")]


def _storey(seed, core, front=0.0, lift=True, width=10.0, deep=15.0):
    """A house with random rooms, somewhere on the sheet, and where its 0,0 lies."""
    r, t = random.Random(seed), 0.23
    x, y = core
    walls = [box(0, front, width, front + t), box(0, deep - t, width, deep),
             box(0, front, t, deep), box(width - t, front, width, deep),
             box(x, y, x + 2.1, y + 1.9)]
    walls += [box(0, at, width * r.choice((0.5, 1)), at + 0.115)
              for at in (r.uniform(front + 2, deep - 2) for _ in range(3))]
    walls += [box(at, y, at + 0.115, y + r.uniform(2, 5))
              for at in (r.uniform(2, width - 2) for _ in range(2))]
    solid = shapely.union_all(walls, grid_size=0.001).difference(
        box(x + t, y + t, x + 2.1 - t, y + 1.9 - t))
    ox, oy = r.uniform(-50, 50), r.uniform(-50, 50)

    def at(p):
        return (p[0] + ox) * 1000, (p[1] + oy) * 1000

    items = [Item(n, "poly", [at(p) for p in ring.coords[:-1]], closed=True, layer=WALL)
             for n, ring in enumerate(
                 (r for g in getattr(solid, "geoms", [solid]) for r in (g.exterior, *g.interiors)),
                 1)]
    if lift:
        items.append(Item(len(items) + 1, "text", [at((x + 0.5 + r.random() / 5, y + 0.8))],
                          text="LIFT", h=200, w=800, layer=TEXT))
    return items


def _floors(*storeys_, times=1):
    return [{"name": f"Floor {n}", "items": items, "mm_per_unit": 1.0, "box": None,
             "times": times} for n, items in enumerate(storeys_)]


@pytest.mark.parametrize("seed", range(6))
def test_floors_stand_over_each_other(seed):
    core = (1.0 + seed / 2, 6.0)
    made = building.build(_floors(
        _storey(seed, core), _storey(seed + 50, core, 1.5), _storey(seed + 90, core, 3.0)))
    assert [f["at"] for f in made["floors"]] == [
        pytest.approx([0, y], abs=0.003) for y in (0, 1.5, 3.0)]
    assert all(f["sure"] for f in made["floors"])
    # What a floor leaves uncovered is a terrace, and the last one gets a roof.
    root = ET.fromstring(made["dae"])
    names = [g.get("name") for g in root.iter(N + "geometry")]
    assert "Floor 1, Terrace 1" in names and "Roof 1" in names
    assert [n.get("name") for n in root.find(f".//{N}visual_scene").findall(N + "node")] == [
        "Floor 0", "Floor 1", "Floor 2", "Roof"]
    assert made["height_m"] == pytest.approx(9.3)


def test_nothing_in_common_is_said():
    other = _storey(3, (5, 9), lift=False, width=17, deep=9.4)
    made = building.build(_floors(_storey(1, (1, 6), lift=False), other))
    assert not made["floors"][1]["sure"] and "may not stand" in made["warnings"][0]
    assert made["warnings"][1].startswith("Floor 0, Floor 1: No door")  # one note for both


def test_a_floor_can_repeat_and_be_moved():
    floors = _floors(_storey(1, (1, 6)), _storey(2, (1, 6)))
    floors[1] |= {"times": 4, "shift": (0.5, -0.25)}
    made = building.build(floors)
    assert made["view"]["groups"] == ["Floor 0", *(f"Floor 1 {n}" for n in range(1, 5)), "Roof"]
    assert made["floors"][1]["at"] == pytest.approx([0.5, -0.25], abs=0.003)
    tops = [p["points"][2::3] for p in made["view"]["parts"] if p["group"] == 4]
    assert max(map(max, tops)) == pytest.approx(5 * 3.1 - 0.1)
    with pytest.raises(DrawingError):
        building.build(_floors(floors[0]["items"], times=100))


@pytest.mark.parametrize("shift", ((0.0, 0.0), (0.5, -0.25)))
def test_every_floor_knows_where_its_drawing_lies_in_the_building(shift):
    """The page lays the drawing of a floor under its 3D: the two must be at one place."""
    floors = _floors(_storey(4, (1, 6)), _storey(54, (1, 6), 1.5), times=2)
    floors[1] |= {"shift": shift}
    made = building.build(floors)
    assert [f["level"] for f in made["floors"]] == [0, 2]
    for floor, said in zip(floors, made["floors"], strict=True):
        points = [p for i in floor["items"] if i.kind == "poly" for p in i.pts]
        low = [min(p[k] for p in points) for k in (0, 1)]
        assert said["per"] == 1000
        assert [(low[k] - said["zero"][k]) / said["per"] for k in (0, 1)] == pytest.approx(
            said["at"], abs=0.0015)


def test_from_a_set_to_a_building_through_the_server():
    content, client = sheet(cover=True, floors=TITLES), TestClient(app)
    first = client.post("/api/read", files={"file": ("set.pdf", content)}, data={"page": 0}).json()
    assert [f["page"] for f in first["floors"]] == [2, 3, 4]
    parts = []
    for floor in first["floors"]:
        plan = read(content, "set.pdf", floor["page"])
        assert plan["areas"][0]["level"] == floor["level"]
        parts.append({"name": floor["name"], "items": plan["items"],
                      "mm_per_unit": plan["scale"]["mm_per_unit"], "box": plan["areas"][0]["box"]})

    def ask(value):
        return client.post("/api/building", files={"floors": ("f.json", json.dumps(value))})

    made = ask(parts).json()
    assert [f["name"] for f in made["floors"]] == ["Ground floor", "First floor", "Second floor"]
    assert all(f["at"] == pytest.approx([0, 0], abs=0.02) and f["sure"] for f in made["floors"])
    assert [(f["doors"], f["windows"]) for f in made["floors"]] == [(1, 3)] * 3
    for bad in ([], [{"name": "x"}], {"a": 1}, [parts[0] | {"times": 0.5}],
                [parts[0] | {"shift": [1]}], [parts[0] | {"times": 999}]):
        assert ask(bad).status_code == 422
