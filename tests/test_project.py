"""Quantities, the search for a better junction and the client report."""

import io
import re
import time
import zlib

import ezdxf
import openpyxl
import pytest
import shapely
from fastapi.testclient import TestClient

from plan2cad import boq
from plan2cad.convert import read
from plan2cad.model import item_from_dict
from plan2cad.roads import api, design, improve, traffic
from plan2cad.server import app
from tests.plans import house, to_pdf

client = TestClient(app)
PLACE = client.get("/api/roads/sample").json()
TODAY = PLACE["options"][0]


def rows(made):
    return {r.text: r for _, lines in made["parts"] for r in lines}


def items_of(plan):
    return [item_from_dict(i) for i in plan["items"]], plan["scale"]["mm_per_unit"]


def test_one_room_is_measured_exactly():
    doc = ezdxf.new("R2010", units=4)
    doc.layers.add("WALL")
    for x, y, w, h in ((0, 0, 4460, 3460), (230, 230, 4000, 3000)):
        doc.modelspace().add_lwpolyline([(x, y), (x + w, y), (x + w, y + h), (x, y + h)],
                                        close=True, dxfattribs={"layer": "WALL"})
    text = io.StringIO()
    doc.write(text)
    made = boq.of_plan(*items_of(read(text.getvalue().encode(), "room.dxf")), height=3.0)
    got = rows(made)
    assert dict(made["areas"])["Built-up area"] == pytest.approx(4.46 * 3.46, abs=0.01)
    assert got["Flooring"].amount == pytest.approx(12, abs=0.01)
    assert got["Skirting"].amount == pytest.approx(14, abs=0.02)
    assert got["Inside plaster on walls"].amount == pytest.approx(42, abs=0.06)
    assert got["Outside plaster"].amount == pytest.approx(2 * (4.46 + 3.46) * 3, abs=0.06)
    assert got["Brick or block work in walls"].amount == pytest.approx(
        (4.46 * 3.46 - 12) * 3, abs=0.03)


@pytest.mark.parametrize("seed", [2000, 2003])
def test_openings_are_taken_off(seed):
    truth = house(seed)
    items, scale = items_of(read(to_pdf(truth)[0], "plan.pdf"))
    made = boq.of_plan(items, scale)
    count = {k: 0 for k in ("Doors", "Windows", "Ventilators")}
    hole = 0.0
    for name, lines in made["parts"]:
        for r in lines if name in count else []:
            count[name] += r.amount
            w, h = map(float, re.search(r"(\d+) x (\d+) mm", r.text).groups())
            hole += r.amount * w * h / 1e6 * (name != "Doors")
    assert count["Doors"] == truth.doors
    assert count["Windows"] + count["Ventilators"] == truth.windows
    width, depth = (s / 1000 for s in truth.size)
    # Every window is in an outer wall; the outside may have doors too.
    outside = rows(made)["Outside plaster"].amount
    assert dict(made["areas"])["Built-up area"] == pytest.approx(width * depth, abs=0.05)
    assert outside <= 2 * (width + depth) * 3 - hole + 0.2
    assert outside >= 2 * (width + depth) * 3 - hole - 2 * 1.2 * 2.1


def test_excel_adds_up_and_names_are_no_formulas():
    made = {"parts": [("Walls", [boq.Row("=1+1", "cu m", 2.5), boq.Row("told", "m", 3,
                                                                       priced=False)])],
            "areas": [], "rooms": [], "not_in": "Nothing."}
    page = openpyxl.load_workbook(io.BytesIO(boq.to_xlsx(made, "=HYPERLINK(1)"))).active
    assert page["A1"].data_type == "s" and page["B6"].data_type == "s"
    assert page["D6"].value == 2.5 and page["F6"].value == '=IF(E6="","",D6*E6)'
    assert page["F7"].value is None and page["F8"].value == "=SUM(F6:F7)"


def test_junction_quantities_against_today():
    place = PLACE["place"]
    wide = {**TODAY, "arms": [{"extra": int(i == 0), "free_left": False}
                              for i in range(len(place["arms"]))]}
    old, new = design.layout(place["arms"], TODAY), design.layout(place["arms"], wide)
    got = rows(boq.of_junction(new, old))
    added = new.road.difference(old.road).area
    assert got["New road surface where there is none today"].amount == pytest.approx(added, abs=1)
    lane = place["arms"][0]["lane_width"]
    assert lane * design.EXTRA_LENGTH < added < lane * (design.EXTRA_LENGTH + 60)
    same = boq.of_junction(old, old)
    assert not any("changes" in name for name, _ in same["parts"])


def fake(jobs, seeds=3, progress=None, film=True, driver=None, **_):
    """Signals beat everything; more green time on the road is not looked at."""
    out = []
    for plan, counts, option in jobs:
        slow = {"signal": 40, "roundabout": 150, "none": 90}[option["control"]]
        slow -= 3 * sum(a["extra"] for a in option["arms"] or [])
        late = option["control"] == "roundabout"
        arms = [{"arm": i, "name": a.name, "side": a.side, "delay": slow, "queue": 100 if late
                 else 30, "beyond": late, "through": 500}
                for i, a in enumerate(plan.arms) if a.lanes_in]
        signal = None
        if option["control"] == "signal":
            made = traffic.program(plan, counts, option)
            signal = {"cycle": 90, "greens": made.greens, "groups": [
                [{"arm": a, "turn": k} for a, k in g] for g in made.groups]}
        out.append({"delay": slow, "runs": [slow] * seeds, "through": 2000, "wanted": 3000 if late
                    else 2000, "queue": 100 if late else 30, "arms": arms, "overloaded": late,
                    "signal": signal, "film": None})
    if progress:
        progress(1.0)
    return out


def test_search_finds_the_better_design_and_says_why(monkeypatch):
    monkeypatch.setattr(traffic, "simulate", fake)
    place = PLACE["place"]
    today = {**TODAY, "arms": [{"extra": 0, "free_left": False} for _ in place["arms"]]}
    seen = []
    found = improve.find(place, today, PLACE["counts"], seen.append)
    assert today["control"] == "roundabout" and found["options"][0]["control"] == "roundabout"
    best = found["options"][found["verdict"]["best"]]
    assert best["control"] == "signal"
    assert any("3000 vehicles an hour arrive and 2000 get" in f for f in found["flaws"])
    assert any("in place of the roundabout" in c for c in found["changes"][1])
    assert seen == sorted(seen) and seen[-1] == pytest.approx(1)
    assert len(found["options"]) == len(found["results"]) == len(found["changes"])
    assert len({o["name"] for o in found["options"]}) == len(found["options"])
    for option in found["options"]:
        api.Option(**option)  # the page sends these back
    # No design may take a building when others do not.
    houses = [shapely.Polygon(b) for b in place["buildings"]]
    before = design.layout(place["arms"], today)
    for tried in improve.designs(place, today, PLACE["counts"]):
        new = [h for h in houses if tried["plan"].road.intersection(h).area > 1
               and before.road.intersection(h).area < 1]
        assert not new


def test_a_design_that_needs_less_land_wins_when_nearly_as_good():
    def tried(delay, land, houses=0):
        return {"land": land, "houses": houses, "result": {
            "delay": delay, "overloaded": False, "through": 1}}
    a, b, c = tried(40, 900), tried(43, 0), tried(60, 0)
    assert improve._choose([a, b, c]) is b
    assert improve._choose([a, c]) is a


def test_report_and_quantities_through_the_server(monkeypatch):
    monkeypatch.setattr(traffic, "simulate", fake)
    counts = PLACE["counts"]
    name = client.post("/api/roads/improve", json={
        "place": PLACE["place"], "today": TODAY, "counts": counts}).json()["job"]
    until = time.monotonic() + 90
    while time.monotonic() < until:
        state = client.get(f"/api/roads/compare/{name}").json()
        if state.get("results") or state.get("error"):
            break
        time.sleep(0.05)
    assert state["flaws"] and state["tried"] > 5
    body = {"place": PLACE["place"], "options": state["options"], "counts": counts, "job": name,
            "chosen": state["verdict"]["best"], "sample": True}
    answer = client.post("/api/roads/report", json=body)
    assert answer.status_code == 200
    text = b"".join(zlib.decompress(s) for s in re.findall(
        rb"stream\n(.*?)\nendstream", answer.content, re.S))
    for words in (b"The junction today", b"The proposed design", b"SAMPLE TRAFFIC",
                  b"Quantities of the proposed design"):
        assert words in text
    assert client.post("/api/roads/report", json=body | {"job": "x"}).status_code == 409
    sheet = client.post("/api/roads/quantities", json={
        "place": PLACE["place"], "option": state["options"][1], "today": state["options"][0]})
    assert openpyxl.load_workbook(io.BytesIO(sheet.content)).active["A1"].value


def test_3d_of_a_junction_and_dwg_of_a_plan():
    body = {"place": PLACE["place"], "option": TODAY}
    dae = client.post("/api/roads/model?kind=dae", json=body)
    kmz = client.post("/api/roads/model?kind=kmz", json=body)
    assert dae.status_code == 200 and b"COLLADA" in dae.content and kmz.content[:2] == b"PK"
    for page in ("/", "/plan", "/marking", "/roads"):
        assert client.get(page).status_code == 200
