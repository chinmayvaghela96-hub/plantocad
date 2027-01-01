"""One change on a project reaches the rules, the parking, the water and the cost."""

import pytest
from fastapi.testclient import TestClient

from plan2cad.model import DrawingError
from plan2cad.project.core import Project
from plan2cad.project.facts import BOOK
from plan2cad.server import app

START = {"plot.place": "auda", "plot.zone": "R1", "plot.area": 1000, "plot.road": 12,
         "building.use": "flats", "building.floor_area": 400, "building.floors": 5,
         "building.homes": 20, "cost.floor": 1_000_000}


def made(**more):
    p = Project("a", "Test")
    p.change(BOOK, START | {k.replace("_", ".", 1): v for k, v in more.items()})
    return p


def test_figures_by_hand():
    p = made()
    # CGDCR: base FSI 1.8, with payment 2.7; 1000 sq m of plot.
    assert (p.get("rules.fsi"), p.get("rules.fsi_most")) == (1.8, 2.7)
    assert p.get("rules.floor_area") == 2700
    assert p.get("building.built") == 2000 and p.get("building.fsi") == 2
    assert p.get("rules.left") == 700
    assert p.get("building.height") == pytest.approx(15.45)
    # Flats: 20% of the built area for cars, and a tenth of that more for visitors.
    assert p.get("parking.area") == pytest.approx(2000 * 0.2 * 1.1)
    # 20 homes of 5 people at 150 litres.
    assert p.get("people.residents") == 100 and p.get("water.day") == 15000
    assert p.get("cost.building") == 5 * 1_000_000 * 1.18
    assert not p.stopped


def test_one_change_moves_all_that_hangs_on_it_and_goes_back():
    p = made()
    before = {k: v.value for k, v in p.values.items()}
    told = p.change(BOOK, {"building.floors": 7})["changed"]
    assert {t["key"] for t in told} == {
        "building.floors", "building.built", "building.height", "building.fsi", "rules.left",
        "parking.area", "cost.building", "cost.project"}
    assert p.get("rules.left") == 2700 - 2800
    assert "More is planned" in p.values["rules.left"].note
    assert p.back() and {k: v.value for k, v in p.values.items()} == before


def test_what_is_assumed_is_said_and_a_typed_figure_ends_it():
    p = made()
    assert "assumed" in p.values["water.day"].note
    p.change(BOOK, {"people.home": 4, "people.town": "ews", "building.toilets": 2})
    assert p.get("water.day") == 20 * 4 * 135 and "a home, assumed" not in p.values[
        "water.day"].note


def test_a_place_without_parking_rules_says_so():
    p = made()
    p.change(BOOK, {"plot.place": "delhi", "building.use": "house"})
    assert p.get("parking.area") is None and "parking rules" in p.stopped["parking"]
    p.change(BOOK, {"building.use": "factory"})
    assert p.get("rules.fsi") is None and "not known" in p.stopped["rules"]


def test_every_place_and_use_gives_figures_or_a_reason():
    from plan2cad.site import rules
    for place in (k for k in rules.PLACES if k != "own"):
        for use in rules.USES:
            p = made(plot_place=place, building_use=use)
            assert p.get("rules.fsi") is not None or "rules" in p.stopped, (place, use)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAN2CAD_PROJECTS", str(tmp_path))
    return TestClient(app)


def test_the_addresses(client):
    assert client.get("/api/project").json() == []
    p = client.post("/api/project", json={"name": " Flats  at Paldi "}).json()
    assert p["name"] == "Flats at Paldi"
    here = f"/api/project/{p['id']}"
    got = client.post(f"{here}/change", json={"typed": START, "revision": 0}).json()
    value = {f["key"]: f for f in got["figures"]}
    assert value["water.day"]["value"] == 15000 and value["water.day"]["by"] == "Water and tanks"
    # A tool measures another floor area: the word of the person stands, both are shown.
    got = client.post(f"{here}/change", json={"measured": {"building.floor_area": 410},
                                              "source": "Floor plan"}).json()
    f = next(f for f in got["figures"] if f["key"] == "building.floor_area")
    assert (f["value"], f["other"], f["other_source"]) == (400, 410, "Floor plan")
    assert client.post(f"{here}/change", json={"typed": {"building.floors": 9},
                                               "revision": 0}).status_code == 409
    got = client.post(f"{here}/back", json={}).json()
    assert got["again"] and client.post(f"{here}/again", json={}).json()["back"]
    assert client.post(f"{here}/name", json={"name": "New"}).json()["name"] == "New"
    assert [x["name"] for x in client.get("/api/project").json()] == ["New"]


@pytest.mark.parametrize("bad", [
    {"typed": {"no.such": 1}}, {"typed": {"building.floors": "many"}},
    {"typed": {"building.floors": -1}}, {"typed": {"plot.place": "moon"}},
    {"measured": {"plot.area": float("1e300")}}])
def test_wrong_figures_change_nothing(client, bad):
    p = client.post("/api/project", json={"name": "x"}).json()
    got = client.post(f"/api/project/{p['id']}/change", json=bad)
    assert got.status_code == 422 and isinstance(got.json()["detail"], str)
    assert client.get(f"/api/project/{p['id']}").json()["revision"] == 0


def test_no_way_out_of_the_folder(client):
    for name in ("..%2f..%2fx", "zzz", "0" * 12):
        assert client.get(f"/api/project/{name}").status_code in (404, 422)
    assert client.post("/api/project", json={"name": "  "}).status_code == 422


def test_homes_must_be_a_number_of_the_water_tool():
    with pytest.raises(DrawingError):
        made(building_homes=-3)
