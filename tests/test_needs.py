"""Services for a number of people. The expected figures are worked out by hand from the tables of
the URDPFI Guidelines 2014."""

import io
import math

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from plan2cad.model import DrawingError
from plan2cad.project import facts
from plan2cad.server import app
from plan2cad.urban import needs

client = TestClient(app)


def one(result, name):
    return next(n for n in result.needs if n.norm.name == name)


def test_a_part_of_a_unit_counts_from_the_half():
    assert [needs.units(p, 5000) for p in (0, 2499, 2500, 5000, 7499, 7500, 150_000)] == [
        0, 0, 1, 1, 1, 2, 30]
    assert needs.units(5001, 5000, 0) == 2 and needs.units(9999, 5000, 1) == 1
    assert needs.units(0.3, 0.1) == 3  # no third unit lost to the binary fraction


def test_a_town_of_a_lakh_and_a_half():
    r = needs.solve(150_000)
    for name, few, many, low, high in (
            ("Primary school", 30, 30, 12, 12),            # 5,000 each, 0.40 ha
            ("Senior secondary school", 20, 20, 36, 36),   # 7,500, 1.80 ha
            ("Integrated school", 2, 2, 7, 7),             # 1.5 to 1.67
            ("Dispensary", 10, 10, 0.8, 1.2),              # 15,000, 0.08 to 0.12 ha
            ("Nursing home", 2, 3, 0.4, 0.9),              # 1.5 to 3.33
            ("General hospital of 500 beds", 1, 1, 6, 6),  # 0.6
            ("Housing area park", 30, 30, 15, 15), ("District park", 0, 0, 0, 0),  # 0.3
            ("Police post", 3, 4, 0.48, 0.64), ("Fire station", 1, 1, 1, 1)):
        n = one(r, name)
        assert n.units == (few, many), name
        assert n.land == pytest.approx((low, high)), name


def test_what_is_there_and_what_is_missing():
    r = needs.solve(150_000, have={"primary school": 18, "Dispensary": 12, "nursing home": 2})
    assert one(r, "Primary school").missing == (12, 12)
    assert one(r, "Primary school").new_land == pytest.approx((4.8, 4.8))
    assert one(r, "Dispensary").missing == (0, 0)
    assert one(r, "Nursing home").missing == (0, 1)  # 2 to 3 are asked for
    assert r.land(new=True) == pytest.approx((4.8, 5.1))  # only of those that were counted
    assert one(r, "Fire station").have is None and one(r, "Fire station").missing == (1, 1)


def test_the_names_that_fit_and_those_that_do_not():
    for name, why in (("hospital", "more than one"), ("Prime school", "not in the list"),
                      ("", "not in the list")):
        with pytest.raises(DrawingError, match=why):
            needs.solve(1e5, have={name: 1})
    with pytest.raises(DrawingError, match="twice"):
        needs.solve(1e5, have={"Dispensary": 1, "dispensary ": 2})
    with pytest.raises(DrawingError, match="whole number"):
        needs.solve(1e5, have={"Dispensary": 1.5})


def test_own_norms_replace_add_and_leave_out():
    own = needs.change([("primary school", 4000, 0.5), ("Library", 20_000, 0.1),
                        ("Speciality hospital", 0, 0)])
    r = needs.solve(100_000, norms=own)
    school = one(r, "Primary school")
    assert school.units == (25, 25) and school.norm.table == "own"
    assert one(r, "Library").land == pytest.approx((0.5, 0.5))
    assert "Speciality hospital" not in [n.norm.name for n in r.needs]
    assert "Multi-speciality hospital" in [n.norm.name for n in r.needs]
    assert len(needs.NORMS) == len(own)  # one more, one less; the list itself is unchanged
    for bad, why in (([("Zoo", 0, 0)], "cannot be left out"), ([("A", 5, -1)], "hectares"),
                     ([("A", 5, 1), ("a", 6, 1)], "twice"), ([("A", math.inf, 1)], "serve")):
        with pytest.raises(DrawingError, match=why):
            needs.change(bad)


def test_the_networks_by_hand():
    s = needs.services(1_000_000)
    assert s.water == pytest.approx(135) and s.sewage == pytest.approx(108)
    assert s.made == pytest.approx(135 / 0.85)
    assert s.fire == pytest.approx(100 * math.sqrt(1000))  # P in thousands
    assert s.power == pytest.approx(1e9) and s.load == pytest.approx(114.155, abs=0.001)
    assert s.substations == 67 and s.waste == pytest.approx((500, 1200))
    # 1,000,000 / 50 x 5 days / 365 = 273.97 beds, all filled; the guideline prints 220 for 80%
    assert s.beds == pytest.approx(273.973 / 0.8, abs=0.01) and math.ceil(s.beds) == 343
    assert needs.services(50_000).fire is None
    assert needs.services(100_000, "metro").water == pytest.approx(15)


def test_more_people_never_need_less():
    last = None
    for people in range(1000, 400_000, 7000):
        now = [n.units for n in needs.solve(people).needs]
        assert last is None or all(a[0] <= b[0] and a[1] <= b[1] for a, b in zip(last, now))
        assert all(low <= high for low, high in now)
        last = now


@pytest.mark.parametrize("bad", [
    {"people": 0}, {"people": math.nan}, {"people": 1e12}, {"people": 1e5, "area": 0},
    {"people": 1e5, "town": "village"}, {"people": 1e5, "lost": 100}, {"people": 1e5, "groups": []},
    {"people": 1e5, "started": 2}, {"people": 1e5, "spare": -1}, {"people": True}])
def test_wrong_input_is_told(bad):
    with pytest.raises(DrawingError):
        needs.solve(**bad)


def test_every_norm_is_drawn_and_listed():
    assert len({n.name.lower() for n in needs.NORMS}) == len(needs.NORMS)
    assert not any("," in n.name for n in needs.NORMS)  # the typed list splits at commas
    for people in (1, 3000, 60_000, 2_500_000, 1e9):
        out = needs.draw(needs.solve(people, today=people / 2, area=500, have={"Dispensary": 3}))
        x0, y0, x1, y1 = out.box
        for a in out.art:
            for p in [a["at"]] if a["kind"] == "text" else (
                    a["points"][0] if a["kind"] == "area" else a["points"]):
                assert x0 <= p[0] <= x1 and y0 <= p[1] <= y1
        long = next(t for t in out.tables if t["title"] == "Services one by one")
        assert len(long["rows"]) == len(needs.NORMS)
        assert all(len(r) == len(long["head"]) for r in long["rows"])


def test_the_page_and_its_files():
    ask = {"people": 150_000, "area": 1200, "today": 90_000,
           "have": "Primary school, 18\nDispensary, 4"}
    got = client.post("/api/needs", data=ask).json()
    texts = " ".join(c["text"] for c in got["checks"])
    assert "Land for all services" in texts and "2 of the 2 services you counted are short" in texts
    assert got["facts"]["town.water"] == pytest.approx(150_000 * 135 / 1e6 / 0.85, abs=0.01)
    excel = client.post("/api/needs/export", data=ask | {"kind": "xlsx"}).content
    book = load_workbook(io.BytesIO(excel))
    cells = [c for s in book for row in s.iter_rows(values_only=True) for c in row]
    assert "Primary school" in cells
    for kind, start in (("pdf", b"%PDF"), ("dxf", b"  0")):
        made = client.post("/api/needs/export", data=ask | {"kind": kind}).content
        assert made.startswith(start)
    only = client.post("/api/needs", data=ask | {"group": "Schools", "have": ""}).json()
    assert "town.services" not in only["facts"]
    for bad, why in (({"have": "Primary school"}, "2 values"), ({"group": "Zoos"}, "lists"),
                     ({"have": "Zoo, 1"}, "not in the list"), ({"own": "Zoo, 0, 0"}, "left out")):
        r = client.post("/api/needs", data=ask | bad)
        assert r.status_code == 422 and why in r.json()["detail"], r.text


def test_the_project_follows_the_forecast():
    town = next(m for m in facts.MODULES if m.id == "town")
    got = town.run({"people.forecast": 200_000})
    assert got["town.sewage"][0] == pytest.approx(21.6) and got["town.beds"][0] == 69
