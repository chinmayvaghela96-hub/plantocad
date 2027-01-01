"""Cooling of a floor: air by the tables, a room by hand, machines, pipes and the tool itself."""

import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import shapely
from shapely.geometry import box

from plan2cad.energy import cooling, envelope, heat
from plan2cad.energy.cooling import Wish
from plan2cad.model import DrawingError
from plan2cad.site.rooms import Opening, Plan, Room

from .test_server import client

EXAMPLES = Path(__file__).parents[1] / "plan2cad" / "static" / "examples"


def test_moist_air_by_the_tables():
    """Saturation pressure and moisture as in the tables of the ASHRAE Handbook."""
    assert cooling.vapour(25) == pytest.approx(3.169, abs=0.005)
    assert cooling.vapour(40) == pytest.approx(7.384, abs=0.03)
    assert cooling.moisture(25, 25) == pytest.approx(0.02017, rel=0.01)
    assert cooling.moisture(35, 25) == pytest.approx(0.0159, rel=0.01)
    assert cooling.dew(0.02017) == pytest.approx(25, abs=0.2)


def test_the_cities_of_the_standard():
    assert len(cooling.CITIES) == 145
    assert cooling.CITIES["Ahmedabad"] == [23.0, 0, 41.7, 22.0, 29.3, 34.0]
    for name, (lat, sea, hot, wet, humid, near) in cooling.CITIES.items():
        assert 8 <= lat <= 35 and sea in (0, 1), name
        assert wet < hot and humid <= near <= hot, name
        assert cooling.moisture(near, humid) > cooling.moisture(hot, wet) - 0.002, name


def test_the_day_swings_as_typed():
    sky = cooling.day(23, 141, 42, 12, 0.01)
    assert sky.air.max() == pytest.approx(42, abs=0.1)
    assert sky.air.min() == pytest.approx(30, abs=0.1)
    assert int(np.argmax(sky.air)) in (14, 15)
    assert (sky.sky < sky.air).all()
    assert sky.sun[12] @ sky.sun[12] == pytest.approx(1)


def test_a_room_by_hand():
    """Nothing but one wall, the roof, the glass or the air, always 15 degrees warmer outside."""
    w = Wish(shgc=0.01, hours="all", leak=1.0)
    whole = cooling.room(cooling.typed("Bedroom", 4, 5, 1, 0.3, w), w)
    z = np.zeros(24)
    sky = heat.Sky(z + 40, z, z, z, np.tile([0.0, 0, -1], (24, 1)), z + 40, z + 141)

    def alone(kind):
        faces = [f if f.far == "out" and kind == ("wall" if f.tilt else "roof")
                 else replace(f, far="none") for f in whole.faces]
        panes = whole.panes if kind == "glass" else [replace(p, u=0.01) for p in whole.panes]
        made = replace(whole, faces=faces, panes=panes, leak=1.0 if kind == "air" else 0.0)
        return heat.run(made, sky, z, z, 25.0, before=2000).cool[0]

    high = w.tall - w.slab
    pane = 0.3 * 4 * high
    wall = envelope.u_value(envelope.WALLS[w.wall][1]) * (4 * high - pane)
    # Heat goes down through a roof in summer: 0.17 at its lower face (ISO 6946), not 0.10.
    roof = 20 / (1 / envelope.u_value(envelope.ROOFS[w.roof][1], True) + 0.07)
    assert alone("air") == pytest.approx(15 * 1.14 * 1006 * 20 * high / 3600, rel=0.02)
    # The code counts from the mean of air and walls, this from the air: a little less.
    for kind, want in (("wall", wall), ("roof", roof), ("glass", 5.8 * pane)):
        assert 0.88 * 15 * want < alone(kind) < 1.02 * 15 * want, kind


def test_moisture_by_hand():
    w = Wish(hours="all", leak=1.0)
    s = cooling.typed("Bedroom", 4, 5, 1, 0.3, w)
    z = np.zeros(24)
    sky = heat.Sky(z + 34, z, z, z, np.tile([0.0, 0, -1], (24, 1)), z + 34, z + 200)
    got = cooling.load(s, w, [("humid", sky, 0.0240)])
    # 57 cu m an hour of 1.14 kg, from 24.0 g to the 10.9 g of 25 degrees and 55%.
    assert got.wet == pytest.approx(110 + 57 * 1.14 / 3600 * (0.0240 - 0.01090) * 2.45e6, rel=0.01)


def test_what_makes_it_smaller():
    w = Wish(hours="all")
    s = cooling.typed("Living room", 5, 4, 2, 0.5, w)
    base = cooling.load(s, w).total

    def other(**change):
        x = replace(w, **change)
        return cooling.load(cooling.typed("Living room", 5, 4, 2, 0.5, x), x).total

    assert other(top=False) < base
    assert other(roof="eps75") < base
    assert other(wall="aac200") < base
    assert other(shgc=0.3) < base
    assert other(chajja=1.5) < base
    assert other(inside=27) < base < other(inside=22)
    assert other(leak=2.0) > base
    assert other(city="Bengaluru") < base
    assert other(people=10) > base + 5 * (cooling.DRY + cooling.WET)


def test_the_parts_add_up():
    for hours in ("used", "all"):
        w = Wish(hours=hours)
        got = cooling.load(cooling.typed("Bedroom", 3.5, 4, 2, 0.2, w), w)
        assert sum(got.parts.values()) == pytest.approx(got.total)
        assert all(v > 0 for v in got.parts.values())


def test_seven_days_before_are_enough():
    w = Wish()
    s = cooling.typed("Bedroom", 3.5, 4, 2, 0.2, w)
    made, (dry, glow, _) = cooling.room(s, w), cooling.gains(s, w)
    sky = cooling.days(w)[0][1]
    hold = np.where((np.arange(24) >= 21) | (np.arange(24) < 7), 25.0, np.nan)
    a, b = (heat.run(made, sky, dry, glow, hold, before=n).cool[22] for n in (168, 1200))
    assert a == pytest.approx(b, rel=2e-3)


def test_sizes():
    w = Wish(spare=0, city="Kodaikanal")  # never above 35 degrees: a machine gives what it is rated
    s = cooling.typed("Bedroom", 3, 3, 1, 0.1, w)

    def size(dry, wet):
        got = cooling.sized(cooling.Load(s, dry, wet, 0, "", {}), w)
        return got.count, got.tons

    assert size(2000, 400) == (1, 0.8)
    assert size(2600, 1000) == (1, 1.5)  # 3.6 kW is more than 3.52
    assert size(2600, 850) == (1, 1.0)
    assert size(3000, 0) == (1, 1.5)  # a quarter of its cooling goes into drying the air
    assert size(9000, 1000) == (2, 2.0)
    hot = cooling.sized(cooling.Load(s, 2600, 850, 0, "", {}), replace(w, city="Ahmedabad"))
    assert hot.need == pytest.approx(2600 / 0.75 / (1 - 0.067))
    with pytest.raises(DrawingError, match="20 split"):
        size(2e5, 0)


def test_fresh_air_at_work():
    w = Wish()
    s = cooling.typed("Office", 10, 8, 1, 0.3, w)
    assert cooling.fresh(s, w) == pytest.approx(10 * 2.5 + 80 * 0.3)
    assert cooling.fresh(cooling.typed("Bedroom", 4, 4, 1, 0.3, w), w) == 0
    assert cooling.room(s, w).leak == pytest.approx(0.5 + 49 * 3.6 / (80 * 2.85))


def floor() -> Plan:
    """Three rooms in a row, 4 x 4 m each, the middle one between two halls and a long passage.

    Only the end rooms touch the outside with a wall that is free."""
    def door(x, y):
        return Opening("door", box(x, y, x + 0.9, y + 0.2), 0.9)

    d1, d2 = door(1.5, 3.9), door(5.7, 3.9)
    pane = Opening("window", box(1, -0.2, 2.5, 0), 1.5)
    made = [Room("Bed room", "bed", box(0, 0, 4, 3.9), [d1, pane]),
            Room("Study", "work", box(4.2, 2.0, 8, 3.9), [d2]),
            Room("Store", "store", box(4.2, 0, 8, 1.9), []),
            Room("Passage", "passage", box(0, 4.1, 8, 5.5), [d1, d2]),
            Room("Toilet", "toilet", box(8.2, 0, 10, 5.5), [])]
    outer = box(-0.2, -0.2, 10.2, 5.7)
    solid = outer.difference(shapely.union_all([r.shape for r in made]))
    openings = [d1, d2, pane]
    return Plan(made, solid.difference(shapely.union_all([o.shape for o in openings])), solid,
                openings, [])


def test_what_lies_behind_each_wall():
    plan, w = floor(), Wish()
    found, chosen, _ = cooling.spaces(plan, w)
    assert [s.name for s in found] == ["Bed room", "Study"]
    bed = {(k, way): long for k, way, long in found[0].walls}
    assert bed["out", 180.0] == pytest.approx(4, abs=0.2)
    assert bed["out", 270.0] == pytest.approx(3.9, abs=0.2)
    assert bed["near", 0.0] == pytest.approx(4, abs=0.2)
    # To the east first the store, then the study, which is cooled as well.
    assert bed["near", 90.0] == pytest.approx(1.9, abs=0.25)
    assert bed["none", 90.0] == pytest.approx(1.9, abs=0.25)
    assert not [k for k, *_ in found[1].walls if k == "out"]
    assert [len(s.holes) for s in found] == [1, 0]


def test_pipes_reach_the_outside():
    plan, w = floor(), Wish()
    found, chosen, _ = cooling.spaces(plan, w)
    units, missing = cooling.place(plan, cooling.solve(found, w), chosen)
    assert not missing and len(units) == 2
    body = box(-0.2, -0.2, 10.2, 5.7)
    window = plan.openings[2].shape
    for u, r in zip(units, chosen):
        assert r.shape.boundary.distance(shapely.Point(u.at)) < 0.01
        assert body.exterior.distance(shapely.Point(u.out)) < 0.01
        assert u.pipe.length + 1.5 == pytest.approx(u.length)
        assert window.distance(shapely.Point(u.out)) > 0.44
        assert np.allclose(u.pipe.coords[0], u.at) and np.allclose(u.pipe.coords[-1], u.out)
        assert body.buffer(0.01).covers(u.pipe)
    assert units[0].pipe.length < 0.5  # straight through the wall
    assert 1.7 < units[1].pipe.length < 5  # the study lies inside: through a room beside it
    a, b = (u.out for u in units)
    assert math.dist(a, b) > 1.05


def test_rooms_that_were_typed():
    plan = floor()
    found, *_ = cooling.spaces(plan, Wish(rooms=("store", "Bed Room")))
    assert {s.name for s in found} == {"Store", "Bed room"}
    with pytest.raises(DrawingError, match="no room called Cinema. It has: Bed room"):
        cooling.spaces(plan, Wish(rooms=("Cinema",)))
    bare = replace(plan, rooms=[r for r in plan.rooms if r.kind in ("store", "passage")])
    with pytest.raises(DrawingError, match="Type the names"):
        cooling.spaces(bare, Wish())


@pytest.mark.parametrize("bad", [{"inside": 10}, {"city": "Paris"}, {"wall": "x"}, {"tall": 1},
                                 {"sill": 2.2}, {"shgc": math.nan}, {"hours": "x"}, {"u": 9},
                                 {"people": -1}])
def test_wrong_figures_are_refused(bad):
    w = Wish(**bad)
    with pytest.raises(DrawingError):
        cooling.one("Bedroom", 4, 4, 1, 0.2, w)
    with pytest.raises(DrawingError):
        cooling.one("Bedroom", 400, 4, 1, 0.2, Wish())


def test_the_sheets():
    sheets = cooling.on_plan(floor(), Wish())
    first, second = sheets
    assert first.more["facts"]["cooling.load"] > 1
    assert [t["title"] for t in first.tables][:2] == ["Rooms", "The worst hour"]
    assert any("machines" in c["text"] for c in first.checks)
    assert any("would save" in c["text"] for c in first.checks)
    assert "IS 7896:2023" in " ".join(first.notes)
    rows = second.tables[0]["rows"]
    loads = first.tables[0]["rows"]
    for row, room in zip(rows, loads):
        assert sum(row[1:]) == pytest.approx(1000 * room[2], abs=8)
    assert sum(r[2] for r in loads) == pytest.approx(first.more["facts"]["cooling.load"], abs=0.1)


def test_the_tool():
    got = client.post("/api/cooling", data={"use": "Office", "width": 8, "depth": 6})
    assert got.status_code == 200, got.text
    made = got.json()
    assert len(made["sheets"]) == 2 and made["facts"]["cooling.tons"]
    second = client.post("/api/cooling", data={"use": "Office", "width": 8, "depth": 6, "sheet": 2})
    assert second.json()["sheet"] == 2 and second.json()["facts"] == made["facts"]
    flat = {"file": ("flat.pdf", (EXAMPLES / "flat.pdf").read_bytes())}
    made = client.post("/api/cooling", files=flat).json()
    other = client.post("/api/cooling", files=flat, data={"roof": "none"}).json()
    assert other["facts"]["cooling.load"] < made["facts"]["cooling.load"]
    for kind in ("pdf", "dxf", "xlsx"):
        out = client.post("/api/cooling/export", files=flat, data={"kind": kind})
        assert out.status_code == 200 and len(out.content) > 3000, kind
    assert client.post("/api/cooling", data={"city": "Paris"}).status_code == 422
    assert client.post("/api/cooling", files=flat, data={"names": "Cinema"}).status_code == 422
    lists = client.get("/api/cooling/choices").json()
    assert len(lists["city"]) == 145 and ["none", "Another floor is above"] in lists["roof"]
