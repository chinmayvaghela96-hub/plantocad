"""The building model for Revit, read back from its text."""

import math
import re
from collections import Counter

import numpy as np
import pytest
import shapely
from shapely import affinity
from shapely.geometry import Polygon, box

from plan2cad import building, convert, ifc
from plan2cad import cad_export as cad
from plan2cad.model import DrawingError, item_from_dict
from tests.plans import bungalow, to_pdf


def read(text: str) -> dict[int, tuple[str, str]]:
    rows = re.findall(r"^#(\d+)=([A-Z0-9]+)\((.*)\);$", text, re.M)
    assert text.startswith("ISO-10303-21;") and text.endswith("END-ISO-10303-21;\n")
    return {int(n): (kind, rest) for n, kind, rest in rows}


@pytest.fixture(scope="module")
def house():
    floors = []
    for up in (False, True):
        got = convert.read(to_pdf(bungalow(up))[0], "h.pdf", 0)
        items = [item_from_dict(i) if isinstance(i, dict) else i for i in got["items"]]
        floors.append({"name": "First" if up else "Ground", "items": items,
                       "mm_per_unit": got["scale"]["mm_per_unit"]})
    return building.build(floors)


def test_every_part_is_what_it_is(house):
    rows = read(house["ifc"])
    count = Counter(kind for kind, _ in rows.values())
    doors = sum(f["doors"] for f in house["floors"])
    windows = sum(f["windows"] for f in house["floors"])
    assert count["IFCDOOR"] == doors and count["IFCWINDOW"] == windows
    assert count["IFCOPENINGELEMENT"] == count["IFCRELVOIDSELEMENT"] == doors + windows
    assert count["IFCRELFILLSELEMENT"] == doors + windows
    assert count["IFCBUILDINGSTOREY"] == 3 and count["IFCSTAIR"] == 1
    assert count["IFCWALLSTANDARDCASE"] >= 14
    assert count["IFCWALL"] + count["IFCWALLSTANDARDCASE"] < 40  # walls, not crumbs
    names = " ".join(rest for kind, rest in rows.values() if kind == "IFCSPACE")
    for room in ("KITCHEN", "LIVING", "BED ROOM"):
        assert room in names.upper()


def test_nothing_points_into_the_air_and_no_name_comes_twice(house):
    rows = read(house["ifc"])
    for _, rest in rows.values():
        assert all(int(n) in rows for n in re.findall(r"#(\d+)", rest))
    ids = [m for kind, rest in rows.values() for m in re.findall(r"^'([^']{22})',#", rest)]
    assert len(ids) > 100 and len(ids) == len(set(ids))
    assert all(i[0] in "0123" for i in ids)  # 128 bits


def test_a_new_file_of_the_same_plan_keeps_its_numbers():
    s = ifc.Storey("A", 0, [cad._Solid("Wall 1", "wall", box(0, 0, 4, 0.2), 0, 3)],
                   [box(0, 0, 4, 0.2)])
    assert ifc.write([s]) == ifc.write([s])


def frame(turn: float):
    walls = [box(0, 0, 10, 0.23), box(0, 7.77, 10, 8), box(0, 0, 0.23, 8), box(9.77, 0, 10, 8),
             box(4, 0, 4.115, 8), box(4, 3, 10, 3.115)]
    return [affinity.rotate(w, turn, origin=(0, 0)) for w in walls]


@pytest.mark.parametrize("turn", [0, 17.3, 90, 141])
def test_walls_are_cut_into_straight_ones_without_a_gap(turn):
    strips = frame(turn)
    whole = shapely.union_all(strips)
    door = affinity.rotate(box(4, 5, 4.115, 5.9), turn, origin=(0, 0))
    got = ifc.pieces(whole, strips, [door])
    assert sum(p.area for p in got) == pytest.approx(whole.area, abs=1e-4)
    assert shapely.union_all(got).symmetric_difference(whole).area < 1e-3
    assert len(got) == 6 and all(ifc._straight(p) for p in got)
    assert any(door.difference(p.buffer(0.001)).area < 1e-6 for p in got)


def test_a_round_wall_and_a_column_stay_as_drawn():
    ring = shapely.Point(0, 0).buffer(3).difference(shapely.Point(0, 0).buffer(2.8))
    got = ifc.pieces(ring, [], [])
    assert len(got) == 1 and got[0].equals(ring)
    solids = [cad._Solid("Wall 1", "wall", ring, 0, 3)]
    text = ifc.write([ifc.Storey("Tower", 0, solids)])
    assert "IFCARBITRARYPROFILEDEFWITHVOIDS" in text


def test_a_leaning_wall_keeps_its_line():
    bent = Polygon([(0, 0), (6, 0), (6, 0.2), (0, 0.26)])  # not parallel by 6 cm
    assert ifc._straight(bent) is None
    start, way, long, wide = ifc._straight(affinity.rotate(box(0, 0, 5, 0.2), 30, origin=(0, 0)))
    assert (long, wide) == pytest.approx((5, 0.2))
    assert math.degrees(math.atan2(way[1], way[0])) % 180 == pytest.approx(30)
    assert min(np.hypot(*start), np.hypot(*(start + way * long))) == pytest.approx(0.1)


def test_names_with_other_letters_can_be_read():
    assert ifc._text("O'Hara ઓરડો") == ("'O''Hara " + "".join(
        f"\\X2\\{ord(c):04X}\\X0\\" for c in "ઓરડો") + "'")


def test_floors_that_are_alike_are_cut_only_once(monkeypatch):
    calls, cut = [], ifc.pieces
    monkeypatch.setattr(ifc, "pieces", lambda *a: calls.append(1) or cut(*a))
    walls = frame(0)

    def floor(n, shapes):
        solids = [cad._Solid(f"Wall {i}", "wall", w, 0, 3) for i, w in enumerate(shapes)]
        return ifc.Storey(f"Floor {n}", 3.0 * n, solids, shapes)

    rows = read(ifc.write([floor(n, walls) for n in range(6)] + [floor(6, walls[:4])]))
    count = Counter(kind for kind, _ in rows.values())
    assert len(calls) == 2 and count["IFCBUILDINGSTOREY"] == 7
    assert count["IFCWALLSTANDARDCASE"] == 6 * len(cut(shapely.union_all(walls), walls, [])) + 4


def test_parts_tied_by_a_thread_are_walls_of_their_own():
    a, b, thread = box(0, 0, 3, 0.2), box(0, 1, 3, 1.2), box(1, 0.2, 1.0001, 1)
    tied = shapely.union_all([a, b, thread])
    made = ifc.pieces(tied, [], [box(0.5, 0, 1.4, 0.2)])
    assert sorted(p.bounds for p in made) == [pytest.approx(a.bounds), pytest.approx(b.bounds)]


def test_hair_thin_spikes_and_cuts_in_an_outline_are_taken_out():
    wall = box(0, 0, 4, 0.2)
    cut = Polygon([(1, 0.2), (1.0002, 0.2), (1.0001, 0.05)])
    spike = Polygon([(3, 0.2), (3.0002, 0.2), (3.0001, 0.3)])
    whole = ifc._whole(wall.difference(cut).union(spike))
    assert len(whole) == 1 and whole[0].symmetric_difference(wall).area < 1e-3
    points = shapely.get_coordinates(whole[0].exterior)
    assert min(math.dist(a, b) for a, b in zip(points, points[1:])) > 0.05


def test_a_strip_without_any_width_is_no_wall():
    wall = box(0, 0, 4, 0.2)
    flat = Polygon([(0, 0.2), (4, 0.2), (4, 0.2), (0, 0.2)])
    made = ifc.pieces(wall, [wall, flat], [])
    assert len(made) == 1 and made[0].symmetric_difference(wall).area < 1e-6


def test_a_long_slit_and_a_tiny_step_leave_a_plain_wall():
    slit = Polygon([(0.12, 0.23), (0.12, 0), (6.860398, -0.0016), (6.8605, 0.1126),
                    (6.8605, 0), (7.66, 0), (7.66, 0.23)])
    step = Polygon([(-0.004, 0.2), (0, 0.2), (0, 0), (0.2, 0), (0.2, 23), (0, 23), (0, 11)])
    for drawn, plain in ((slit, box(0.12, 0, 7.66, 0.23)), (step, box(0, 0, 0.2, 23))):
        made, = ifc._whole(drawn)
        assert made.symmetric_difference(plain).area < 0.01
        assert not ifc._slit(made) and not ifc._jogs(made, 0.005)
    curved = Polygon([*((np.cos(a) * r, np.sin(a) * r) for r, way in ((3, 1), (2.8, -1))
                        for a in np.linspace(0, 1, 60)[::way])])
    assert ifc._whole(curved)[0].symmetric_difference(curved).area < 1e-6


def test_an_opening_goes_right_through_the_wall_but_not_into_its_wing():
    wall = Polygon([(0, 0), (4, 0), (4, 0.2), (0.2, 0.2), (0.2, 3), (0, 3)])
    along, up = ifc._cuts(wall, [box(1, 0, 2, 0.2), box(0, 1, 0.2, 1.6)])
    assert along.bounds == pytest.approx((1, -0.01, 2, 0.21))
    assert up.bounds == pytest.approx((-0.011, 1, 0.211, 1.6))
    deep, = ifc._cuts(box(0, 0, 4, 0.5), [box(1, 0, 2, 0.2)])  # solid behind it
    assert deep.bounds == pytest.approx((1, -0.01, 2, 0.2))


def test_a_wedge_between_two_walls_is_no_wall():
    wall, other = box(0, 0, 0.2, 2), box(2, 0, 2.2, 2)
    wedge = Polygon([(0.2, 0), (2, 0), (0.2, 0.004)])
    made = ifc._whole(shapely.union_all([wall, other, wedge]))
    assert sorted(round(p.area, 3) for p in made) == [0.4, 0.4]


def test_a_crumb_is_no_wall():
    assert ifc._whole(box(0, 0, 9, 0.004)) == []


@pytest.mark.parametrize("shape", [
    Polygon([(1, 0.1), (1.5, 0), (2, 0.1), (1.5, 0.2)]),  # pointed: it has no side at all
    Polygon([(1, 0), (2, 0), (1.99, 0.2)]), box(1, 0, 1.0001, 0.2),
    Polygon([(1.5 + math.cos(a / 5) / 2, 0.1 + math.sin(a / 5) / 10) for a in range(31)]),
])
def test_an_odd_opening_is_still_written(shape):
    made, = ifc._cuts(box(0, 0, 4, 0.2), [shape])
    assert made.is_valid and made.hausdorff_distance(shape) < 0.03


def test_a_side_of_a_cut_is_never_a_hair_from_a_corner_or_from_another_cut():
    wall = Polygon([(0, 0), (4, 0), (4, 3), (3.8, 3), (3.8, 0.2), (0, 0.2)])
    door, window = ifc._cuts(wall, [box(2.8, 0.001, 3.79993, 0.2), box(1.8, 0, 2.8002, 0.2)])
    assert door.bounds[1] < -0.005 and 3.8015 < door.bounds[2] < 3.804
    assert abs(window.bounds[2] - door.bounds[0]) > 0.0015


def test_noise_in_a_wall_with_a_window_goes():
    wall = Polygon([(0, 0), (4, 0), (4, 0.1), (1, 0.1), (4, 0.104), (4, 0.2), (2, 0.202),
                    (2, 0.2), (0, 0.2)])
    made = ifc._clean(wall)
    assert len(made.exterior.coords) == 5 and made.hausdorff_distance(box(0, 0, 4, 0.2)) < 0.003
    ring = shapely.Point(0, 0).buffer(3, 64).difference(shapely.Point(0, 0).buffer(2.8, 64))
    assert ifc._clean(ring).symmetric_difference(ring).area < 0.01 * ring.area


def solid_of(items, k=1.0):
    walls = [Polygon(i.pts) for i in items if i.layer == "A-WALL" and i.closed and len(i.pts) > 2]
    whole = Polygon()
    for wall in sorted(walls, key=lambda w: -w.area):  # holes are outlines of their own
        whole = whole.symmetric_difference(wall.buffer(0))
    return affinity.scale(whole, k, k, origin=(0, 0))


def test_a_model_opens_again_as_plans(house):
    """Our own model, read by another developer's reader: the same walls, doors and rooms."""
    raw = house["ifc"].encode()
    first = convert.read(raw, "house.ifc", 0)
    assert first["type"] == "ifc" and first["scale"]["mm_per_unit"] == 1
    assert first["pages"] == 2 and first["page"] == 1, "the ground floor opens first"
    assert first["storeys"] == ["Ground", "First"]
    for n, floor in enumerate(house["floors"]):
        got = convert.read(raw, "house.ifc", n + 1)
        items = [item_from_dict(i) for i in got["items"]]
        swings = sum(i.kind == "arc" and i.layer == "A-DOOR" for i in items)
        assert swings == floor["doors"], got["storeys"][n]
        names = " ".join(i.text.upper() for i in items if i.kind == "text")
        assert ("KITCHEN" if n == 0 else "BED ROOM") in names
        assert got["areas"] and got["areas"][0]["name"] == got["storeys"][n]
        assert solid_of(items).area > 5e6


def test_a_model_without_walls_is_refused():
    with pytest.raises(DrawingError):
        convert.read(b"ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n"
                     b"ENDSEC;\nEND-ISO-10303-21;\n", "empty.ifc", 1)
    with pytest.raises(DrawingError):
        convert.read(b"not a model", "bad.ifc", 1)
