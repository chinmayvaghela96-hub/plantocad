"""The studies as the page uses them: words and files in, checked drawings out."""

import io
import math
from pathlib import Path

import ezdxf
import pytest
import shapely
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from plan2cad.model import DrawingError
from plan2cad.roads import corner, swept
from plan2cad.server import app
from plan2cad.site import lists

client = TestClient(app)
EXAMPLES = Path(__file__).parents[1] / "plan2cad" / "static" / "examples"


def ask(tool, name=None, content=None, **values):
    files = {"file": (name, content or (EXAMPLES / name).read_bytes())} if name else None
    end = "/export" if "kind" in values else ""
    return client.post(f"/api/{tool}{end}", data=values, files=files)


def good(tool, name=None, content=None, **values):
    reply = ask(tool, name, content, **values)
    assert reply.status_code == 200, reply.text
    return reply.json()


def bad(tool, name=None, content=None, **values):
    reply = ask(tool, name, content, **values)
    assert reply.status_code == 422, reply.text[:300]
    return reply.json()["detail"]


def table(made, title):
    return next(t for t in made["tables"] if t["title"] == title)["rows"]


# -- lists -- #

def test_numbers_as_people_write_them():
    assert lists.typed("1991: 58,200\n2001, 1,02,345; 2011 : 7", ("Year", "People")) == [
        (1991, 58200), (2001, 102345), (2011, 7)]
    assert lists.typed("West, 48200, 1100.5", ("=Name", "People", "Hectares")) == [
        ("West", 48200, 1100.5)]
    for wrong in ("1,5", "12,34", "abc", "nan", "inf", "1e999x", "--4"):
        with pytest.raises(DrawingError):
            lists.number(wrong, "a test")
    with pytest.raises(DrawingError, match="Line 2"):
        lists.typed("1991, 5\n2001", ("Year", "People"))


def test_damaged_lists():
    for name, content in (("a.xlsx", b"PK\x03\x04junk"), ("a.xlsx", b""), ("a.csv", b"\0\0\0")):
        with pytest.raises(DrawingError):
            lists.sheets(content, name)


# -- a corner -- #

def turning(vehicle, radius):
    """Outer and inner radius of the ring that a body sweeps on a steady circle, by Pythagoras."""
    u = vehicle.units[0]
    ahead = u.wheelbase + u.front_overhang
    return math.hypot(radius + u.width / 2, ahead), radius - u.width / 2


@pytest.mark.parametrize("name", ["car", "fire", "refuse"])
def test_the_sweep_is_the_ring_of_a_steady_turn(name):
    """In the middle of the arc the swept ring is as wide as geometry says."""
    v = swept.presets()[name]
    r = v.units[0].radius * 1.4
    turn = corner.Corner(30, 30, 120)
    way = corner.route(turn, 0, 0, r, 3, 15)
    s = swept.drive(v, way, reference="rear", step=0.1)
    mid = min(s.stations, key=lambda x: abs(x.distance - way.length / 2))
    pose = mid.axles[0]
    side = math.radians(pose.heading + 90)
    c = (pose.x + r * math.cos(side), pose.y + r * math.sin(side))
    ray = shapely.LineString([c, (c[0] - 60 * math.cos(side), c[1] - 60 * math.sin(side))])
    cut = ray.intersection(s.body)
    far = [math.dist(c, p) for p in cut.coords]
    outer, inner = turning(v, r)
    assert min(far) == pytest.approx(inner, abs=0.03)
    assert max(far) == pytest.approx(outer, abs=0.05)


@pytest.mark.parametrize("angle", [90, -90, 45, -120, 130])
@pytest.mark.parametrize("crossing", [False, True])
def test_the_line_begins_and_ends_in_its_street(angle, crossing):
    turn = corner.Corner(12, 9, angle, 3, crossing)
    s = swept.drive(swept.presets()["car"], corner.route(turn, 3, 2, 8, 4, 10), reference="rear")
    first, last = s.stations[0].reference, s.stations[-1].reference
    assert first[1] == pytest.approx(3, abs=1e-6)
    t = math.radians(angle)
    assert -last[0] * math.sin(t) + last[1] * math.cos(t) == pytest.approx(2, abs=0.01)


def test_kerbs_of_a_bend_and_a_crossing():
    bend = corner.blocks(corner.Corner(8, 6, 90, 0), 0, 30)
    assert len(bend) == 2
    land = shapely.union_all(list(bend.values()))
    # Window 60 x 60 less the two streets: 34 long and 33 long from the outer corner, less overlap.
    street = (30 + 3) * 8 + (30 + 4) * 6 - 8 * 6
    assert land.area == pytest.approx(3600 - street, abs=0.01)
    cross = corner.blocks(corner.Corner(8, 6, 90, 0, True), 0, 30)
    assert len(cross) == 4
    assert sum(p.area for p in cross.values()) == pytest.approx(52 * 54, abs=0.01)
    round_ = corner.blocks(corner.Corner(8, 6, 90, 3, True), 3, 30)
    gone = 52 * 54 - sum(p.area for p in round_.values())
    assert gone == pytest.approx(4 * (9 - math.pi * 9 / 4), rel=0.01)


def test_what_the_corner_needs():
    fire = swept.presets()["fire"]
    wide = corner.solve(fire, corner.Corner(12, 12, 90, 0))
    assert wide.gap > 0.3 and wide.kerb_needed == 0
    tight = corner.solve(fire, corner.Corner(4.5, 4.5, 90, 0, True, True))
    assert tight.gap < 0 and tight.kerb_needed > 2
    enough = corner.solve(fire, corner.Corner(4.5, 4.5, 90, tight.kerb_needed, True, True))
    assert enough.gap >= 0.3 - 0.02  # the radius that was asked for is enough
    less = corner.solve(fire, corner.Corner(4.5, 4.5, 90, tight.kerb_needed - 0.5, True, True))
    assert less.gap < 0.3
    with pytest.raises(DrawingError, match="does not fit"):
        corner.solve(fire, corner.Corner(2.6, 9, 90))
    for wrong in (corner.Corner(9, 9, 5), corner.Corner(9, 9, 170), corner.Corner(9, 9, 90, -1),
                  corner.Corner(float("nan"), 9, 90)):
        with pytest.raises(DrawingError):
            corner.solve(fire, wrong)


def test_left_and_right_are_mirrored():
    v = swept.presets()["refuse"]
    a = corner.solve(v, corner.Corner(7, 7, 70, 2, whole=True))
    b = corner.solve(v, corner.Corner(7, 7, -70, 2, whole=True))
    assert a.gap == pytest.approx(b.gap, abs=0.02)


def test_swept_page():
    made = good("swept")
    assert made["checks"][0]["ok"] and "Indian fire engine" in made["checks"][0]["text"]
    made = good("swept", "yard.dxf", vehicle="refuse")
    assert all(c["ok"] for c in made["checks"])
    assert not all(c["ok"] for c in good("swept", "yard.dxf", vehicle="own", length=14, base=8,
                                         front=2.5, width=3, track=2.4, lock=30)["checks"])
    assert "Layers with lines here: PATH, PLOT" in bad("swept", "yard.dxf", layer="kerb")
    assert "wheelbase" in bad("swept", vehicle="own", length=3, base=4)


# -- the others -- #

def test_people_page():
    made = good("people", "census.csv", area=25, family=4, years="2031")
    assert made["facts"]["people.year"] == 2031
    typed = good("people", counts="1981, 41800\n1991, 58200\n2001, 79400\n2011, 104900", area=25,
                 family=4, years="2031")
    assert typed["facts"] == made["facts"]
    plain = good("people", counts="2001: 1000\n2011: 1500", method="arithmetic", years="2031",
                 area=1)
    assert plain["facts"]["people.forecast"] == 2500
    assert "must be the same" in bad("people", counts="2001: 10\n2011: 15", wards="A, 14, 3")
    assert good("people", counts="2001: 10\n2011: 15", wards="A, 10, 3\nB, 5, 2")
    assert "Line" in bad("people", counts="2001 10")
    assert client.get("/api/people/choices").json()["method"][0][0] == "auto"


def test_storm_page():
    # Rational method by hand: 24 h of 150 mm, 10 min: 150 (10/1440)^(1/3) / (1/6) = 171.7 mm/h;
    # 600*0.9 + 500*0.8 + 900*0.25 = 1165 sq m; 1165 * 0.1717 / 3600 = 55.6 litres a second.
    depth = 150 * (10 / 1440) ** (1 / 3)
    hand = 1165 * depth / 1000 / 600 * 1000
    made = good("storm")
    assert made["facts"]["storm.peak"] == pytest.approx(hand, abs=0.06)
    none = good("storm", allowed="0")  # nothing may leave: the tank holds the whole longest storm
    assert none["facts"]["storm.tank"] == pytest.approx(1.165 * 150, rel=0.001)
    drains = good("storm", "drains.xlsx", sheet=2)
    assert [c["ok"] for c in drains["checks"]] == [True] * 7
    assert drains["sheets"][1:] == ["Storm drains", "Long section from P1", "Long section from P4"]
    assert "area of the roofs" in bad("storm", roof=0, paved=0, loose=0, green=0)
    assert "two sheets" in bad("storm", "programme.xlsx")


def test_daylight_page():
    bright = good("daylight")["facts"] if "facts" in good("daylight") else {}
    open_, shut = bright["daylight.average"], good("daylight", block=30, away=4)["facts"][
        "daylight.average"]
    assert 0 < shut < open_
    more = good("daylight", windows=2, wide=1.5)["facts"]["daylight.average"]
    assert more > open_
    rooms = good("daylight", "flat.pdf", sheet=4)
    assert rooms["sheet"] == 4 and len(rooms["sheets"]) == 6
    assert "do not fit" in bad("daylight", windows=5)
    assert "sill" in bad("daylight", sill=2.5)


def test_energy_page():
    block = good("energy")
    assert 5 < block["facts"]["energy.retv"] < 40
    less = good("energy", wall="aac200", shgc=0.4)["facts"]["energy.retv"]
    assert less < block["facts"]["energy.retv"]
    assert good("energy", floors=5)["facts"]["energy.retv"] == block["facts"]["energy.retv"]
    flat = good("energy", "flat.pdf", north=30)
    assert flat["facts"]["energy.retv"] > 0 and len(flat["checks"]) >= 5
    again = good("energy", "flat.pdf", north=30, wall="own", u_wall=5)
    assert again["facts"]["energy.retv"] > flat["facts"]["energy.retv"]
    hills = good("energy", place="cold", lat=31)
    assert "energy.wall_u" in hills["facts"] and "energy.retv" not in hills["facts"]
    assert "lists" in bad("energy", place="Atlantis")
    assert "sill" in bad("energy", sill=2.3)
    lists = client.get("/api/energy/choices").json()
    assert ["Ahmedabad", "Ahmedabad"] in lists["place"] and len(lists["wall"]) > 5


def test_accidents_page():
    roads = {"plan": ("roads.dxf", (EXAMPLES / "accident-roads.dxf").read_bytes())}
    text = (EXAMPLES / "accidents.csv").read_bytes()

    def ask_(status=200, content=text, files=roads, **values):
        got = client.post("/api/accidents", files={"file": ("a.csv", content), **files},
                          data=values)
        assert got.status_code == status, got.text[:300]
        return got.json()

    made = ask_()
    rows = text.decode().splitlines()[1:]
    assert made["facts"]["safety.accidents"] == len(rows)
    assert made["facts"]["safety.killed"] == sum(int(r.split(",")[2]) for r in rows)
    worst = table(made, "Ranked stretches")
    assert worst[0][1] == "RING-ROAD" and worst[0][-1] == "Yes"  # where the example puts them
    assert float(worst[0][2]) < 1900 < float(worst[0][3])
    ring = sorted((float(r[2]), float(r[3])) for r in worst if r[1] == "RING-ROAD")
    assert all(a[1] <= b[0] for a, b in zip(ring, ring[1:]))  # every bad place one time
    assert ask_(last="31.12.2025")["facts"] == made["facts"]
    assert table(ask_(changed="01.07.2024"), "Before and after")
    assert "Type at least" in ask_(422, traffic="RING-ROAD, 20000")["detail"]
    assert "is no date" in ask_(422, last="soon")["detail"]
    assert "Open the drawing" in ask_(422, files={}, traffic="A, 1\nB, 2")["detail"]
    dotted = b"Date,Time,Killed,Grievous,Minor,Vehicles,Kind,X,Y\n"
    for day in ("09.01.2023", "09/01/2023", "09-01-2023", "2023-01-09", "9 Jan 2023"):
        got = ask_(content=dotted + f"{day},12:47,1,0,0,Car,Head on,64.9,-0.5".encode())
        assert got["facts"]["safety.accidents"] == 1 and "09.01.2023" in str(got["checks"]), day


def test_signals_page():
    made = good("signals", "signals.csv")
    assert made["sheet"] == 1 and made["facts"]["signal.junctions"] == 3
    assert made["facts"]["signal.wave"] > 20
    assert made["sheets"][1:] == [f"Green wave, {p}" for p in ("Morning", "Midday", "Evening")]
    one_way = good("signals", "signals.csv", favour="out", sheet=2)
    assert one_way["sheet"] == 2 and table(one_way, "Offsets")
    assert "steps of 5" in bad("signals", "signals.csv", cycle=33)
    assert "headings" in bad("signals", "accidents.csv")


def test_noise_page():
    now = good("noise")
    assert now["sheets"] == ["Now"]
    wall = good("noise", wall=4, sheet=3)
    assert wall["sheets"] == ["Now", "With the wall", "What the wall brings"]
    twice = good("noise", blocks=0, day_flow=2400)["checks"][0]["text"]
    once = good("noise", blocks=0)["checks"][0]["text"]
    top = [float(t.split(" to ")[1].split()[0]) for t in (once, twice)]
    assert top[1] - top[0] == pytest.approx(3.0, abs=0.11)  # double traffic is 3 dB
    assert "Layers with lines here: ROAD, ROAD-SIDE" in bad("noise", "street-noise.dxf", layer="x")
    assert "between the road and the buildings" in bad("noise", wall=3, wall_away=20)
    assert "need" in bad("noise", blocks=20)


def test_solar_page():
    towns = {k for k, _ in client.get("/api/solar/choices").json()["place"]}
    assert {"Ahmedabad", "Surat", "own"} <= towns
    made = good("solar")
    f = made["facts"]
    assert 1500 < f["solar.yield"] < 1850  # Global Solar Atlas has about 1,700 for Ahmedabad
    tank = good("solar", things="4, 5, 4, 3, 3")["facts"]
    assert tank["solar.panels"] < f["solar.panels"] and tank["solar.yield"] < f["solar.yield"]
    assert good("solar", faces=0)["facts"]["solar.yield"] < f["solar.yield"]  # to the north
    own = good("solar", place="own", lat=23, sun=" ".join(["5"] * 12), air=",".join(["30"] * 12))
    assert own["facts"]["solar.panels"] == f["solar.panels"]
    assert "twelve" in bad("solar", place="own", sun="5 5", air="30")
    assert "price of a unit" in bad("solar", cost=100000)


def test_a_roof_out_of_cad():
    doc = ezdxf.new()
    doc.units = ezdxf.units.M
    for x, y, w, d in ((0, 0, 14, 10), (5, 4, 3, 2)):
        doc.modelspace().add_lwpolyline([(x, y), (x + w, y), (x + w, y + d), (x, y + d)],
                                        close=True, dxfattribs={"layer": "ROOF-PLOT"})
    text = io.StringIO()
    doc.write(text)
    found = good("solar", "roof.dxf", text.getvalue().encode())
    assert any("on the roof: 1," in n for n in found["notes"])
    assert found["facts"]["solar.panels"] < good("solar", width=14, depth=10)["facts"][
        "solar.panels"]


def test_schedule_page():
    made = good("schedule", "programme.xlsx", start="2026-01-05")
    assert "Cash flow" in made["sheets"]
    rain = good("schedule", "programme.xlsx", start="2026-01-05", wet=25,
                monsoon="2026-01-05 to 2026-01-31")
    assert rain["facts"]["schedule.days"] > made["facts"]["schedule.days"]
    few = good("schedule", "programme.xlsx", start="2026-01-05", crews="Masons, 2")
    assert few["facts"]["schedule.days"] >= made["facts"]["schedule.days"]
    assert "No work of the list needs welders" in bad("schedule", "programme.xlsx",
                                                      crews="Welders, 2")
    assert "2027-06-15" in bad("schedule", "programme.xlsx", monsoon="June")


def test_a_schedule_by_hand():
    """Two chains to one end: 3 + 4 days against 5. Monday to Saturday from a Friday."""
    csv = b"Code,Work,Days,After\nA,Dig,3,\nB,Walls,4,A\nC,Order,5,\nD,Roof,2,\"B, C FS+1\"\n"
    made = good("schedule", "w.csv", csv, start="2026-01-02")
    # Friday 2, Saturday 3, Monday 5 / 6-9 / 10 and 12 January: 11 days by the calendar.
    assert made["facts"]["schedule.days"] == 11
    for wrong, said in ((b"Code,Days,After\nA,3,Z\n", "no work has this code"),
                        (b"Code,Days,After\nA,3,B\nB,2,A\n", "break the loop"),
                        (b"Code,Days\nA,2.5\n", "whole number"), (b"x,y\n1,2\n", "first row")):
        assert said in bad("schedule", "w.csv", wrong).lower()


@pytest.mark.parametrize("tool, name, kinds", [
    ("people", "census.csv", "pdf dxf xlsx"), ("swept", "yard.dxf", "pdf dxf xlsx"),
    ("storm", "drains.xlsx", "pdf dxf xlsx"), ("daylight", None, "pdf dxf xlsx"),
    ("noise", None, "pdf dxf xlsx"), ("solar", None, "pdf dxf xlsx"),
    ("schedule", "programme.xlsx", "pdf dxf xlsx xml ics csv")])
def test_files_open_again(tool, name, kinds):
    for kind in kinds.split():
        reply = ask(tool, name, kind=kind)
        assert reply.status_code == 200, (kind, reply.text[:200])
        if kind == "pdf":
            assert reply.content.startswith(b"%PDF")
        elif kind == "xlsx":
            assert load_workbook(io.BytesIO(reply.content)).worksheets
        elif kind == "dxf":
            doc = ezdxf.read(io.StringIO(reply.content.decode()))
            assert not doc.audit().errors and len(doc.modelspace())
        elif kind == "ics":
            assert reply.content.startswith(b"BEGIN:VCALENDAR")
        elif kind == "xml":
            assert b"schemas.microsoft.com/project" in reply.content


def test_streets_page():
    made = good("streets", "streets.csv", bitumen=50000, emulsion=45000, drain=450)
    assert made["checks"][0]["ok"] and made["facts"]["streets.long"] == 3195
    assert made["facts"]["streets.cost"] == table(made, "What it costs")[-3][1]
    assert len(made["sheets"]) == 5  # the sum, and a section for each of the four kinds
    short = good("streets", rows="Main road, 18, 640")
    assert not short["checks"][0]["ok"] and "streets.cost" not in short["facts"]
    north = good("streets", rows="Main road, 18, 640", books="mahesana", paving="concrete")
    assert "Mahesana" in str(table(north, "Where the rates come from"))
    assert "at least one" in bad("streets", rows="")
    assert "headings" in bad("streets", "accidents.csv")
    assert ask("streets", rows="A, 9, 10", books="paris").status_code == 422


def test_numbers_of_a_narrow_table_do_not_run_into_each_other():
    from plan2cad.pdf_writer import text_width
    from plan2cad.site import drawing

    rows = [["A long name of an item that has to break into lines " * 2, "cu m", 123456789.12,
             12345.67, 987654321.5, "where it comes from, in many words, page after page"]]
    t = {"head": ["Item", "Unit", "Amount", "Rate", "Cost", "From"], "rows": rows}
    wide = drawing._columns(t, 110)
    assert sum(wide) == pytest.approx(110)
    for i in (2, 3, 4):
        assert wide[i] >= text_width(drawing._cell(rows[0][i], t), 1.9) + 2
