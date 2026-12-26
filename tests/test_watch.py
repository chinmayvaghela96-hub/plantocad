"""From a video to a tested design: scale, queues, signal, people, fit, diagrams, typed changes.

The video is an invented one: a camera above a junction whose vehicles, people and signal are
written down here, so the right answer is known for everything that is read out of it."""

import io
import json
import math

import ezdxf
import numpy as np
import openpyxl
import pytest
from fastapi.testclient import TestClient

from plan2cad.model import DrawingError
from plan2cad.roads import (
    access,
    api,
    count,
    design,
    fit,
    flow,
    ground,
    improve,
    observe,
    people,
    say,
    traffic,
)
from plan2cad.server import app

client = TestClient(app)
WIDE, HIGH = 1280, 720
PLACE = json.loads(api.SAMPLE.read_text("utf-8"))
SIGNAL = {"name": "Today", "control": "signal", "island": 8.0, "ring_lanes": 2, "corner": 9.0,
          "phases": "each", "timing": "equal", "cycle": 88, "greens": None, "walk": 0,
          "arms": [{"extra": 0, "free_left": False} for _ in range(4)]}
COUNTS = [{"two_wheeler": 300, "auto": 60, "car": 200, "bus": 10, "truck": 10,
           "left": 25, "straight": 55, "right": 20} for _ in range(4)]


def camera(points, at=(40.0, -60.0, 45.0), focal=800.0):
    """Where spots on the ground come out in the picture of a camera that looks at the middle."""
    at, points = np.array(at), np.column_stack([np.array(points, float), np.zeros(len(points))])
    ahead = -at / np.linalg.norm(at)
    right = np.cross(ahead, [0, 0, 1])
    right /= np.linalg.norm(right)
    seen = (points - at) @ np.array([right, -np.cross(right, ahead), ahead]).T
    return seen[:, :2] / seen[:, 2:] * focal + [WIDE / 2, HIGH / 2]


@pytest.fixture(scope="module")
def plan():
    return design.layout(PLACE["arms"], SIGNAL)


@pytest.fixture(scope="module")
def gates(plan):
    out = []
    for arm in plan.arms:
        spots = [arm.line.point(arm.stop, -arm.outer_in(arm.stop)),
                 arm.line.point(arm.stop, arm.outer_out(arm.stop)),
                 arm.line.point(arm.stop), arm.line.point(max(arm.stop - 6, 0))]
        a, b, c, d = camera(spots)
        out.append(count.Gate(tuple(a), tuple(b), tuple(d - c)))
    return out


# ---- the scale ----


def test_lengths_come_out_as_they_are(plan, gates):
    scale = ground.from_lines(gates, [0, 1, 2, 3], plan, WIDE)
    assert scale.off < 0.01
    for a, b in (((0, 0), (12, 5)), ((-20, 4), (-8, -9)), ((15, -15), (16, -12))):
        long, off = scale.length(*camera([a, b]))
        assert long == pytest.approx(math.dist(a, b), rel=0.005)
        assert 0 < off < 0.4 * long


def test_a_slip_of_the_hand_stays_within_the_doubt(plan, gates):
    chance = np.random.default_rng(3)
    good = total = 0
    for _ in range(12):
        shaken = [count.Gate(tuple(np.array(g.a) + chance.normal(0, 3, 2)),
                             tuple(np.array(g.b) + chance.normal(0, 3, 2)), g.into) for g in gates]
        scale = ground.from_lines(shaken, [0, 1, 2, 3], plan, WIDE)
        for a, b in (((0, 0), (12, 5)), ((-20, 4), (-8, -9))):
            long, off = scale.length(*camera([a, b]))
            total += 1
            good += abs(long - math.dist(a, b)) <= off
            assert long == pytest.approx(math.dist(a, b), rel=0.15)
    assert good >= 0.8 * total


def test_lines_that_do_not_fit_the_plan_are_refused(plan, gates):
    with pytest.raises(DrawingError, match="two roads"):
        ground.from_lines(gates[:1], [0], plan, WIDE)
    with pytest.raises(DrawingError, match="do not fit"):  # the lines of other roads
        ground.from_lines(gates, [1, 0, 3, 2], plan, WIDE)


# ---- queues, waiting and the signal ----

CYCLE, CARS, SECONDS = 88.0, 6, 1320


@pytest.fixture(scope="module")
def video(plan, gates):
    """In every cycle six cars stand on each road, 7 m apart, and leave 2 s after each other."""
    ways, found = [], []
    for n, arm in enumerate(plan.arms):
        for start in np.arange(0, SECONDS, CYCLE):
            green = start + 22 * n + 30
            for k in range(CARS):
                back, go = 1 + 7 * k, green + 2 * k
                come = green - 28  # all of them stand for 28 s until green
                t = np.arange(come - 6, go + 8, 0.2)
                far = np.where(t < come, back + (come - t) * 9,
                               np.where(t < go, back, back - (t - go) * 8.0))
                good = (t >= 0) & (t < SECONDS)
                t, far = t[good], far[good]
                if len(t) < 5:
                    continue
                spots = camera([arm.line.point(max(arm.stop + d, 0), -4.0) for d in far])
                way = count.Way(np.array([0, 0, 40, 40.0]), t[0])
                way.path = [(when, x, y, 40.0, 0.9, y - 20, 40.0, 40.0)
                            for when, (x, y) in zip(t, spots)]
                way.votes[2] = 1.0
                ways.append(way)
                over = np.flatnonzero(far <= 0)
                if len(over):
                    found.append((float(t[over[0]]), n, 1, 0.3, way))
    found.sort(key=lambda f: f[0])
    return {"seconds": float(SECONDS), "found": found, "ways": ways, "gates": gates}


@pytest.fixture(scope="module")
def seen(video, plan, gates):
    turns = [["right" if i == j else design.turn(plan.arms, i, j) for j in range(4)]
             for i in range(4)]
    return observe.whole(video, turns, ground.from_lines(gates, [0, 1, 2, 3], plan, WIDE))


def test_the_signal_is_read_from_the_traffic(seen):
    assert seen["signal"]["cycle"] == pytest.approx(CYCLE, abs=0.5)
    # Green begins at 30, 52, 74 and 96 s, and 96 is second 8 of the next cycle: road 3 is first.
    starts = [r["start"] for r in seen["signal"]["roads"]]
    assert starts == pytest.approx([22, 44, 66, 0], abs=2.5)
    assert not seen["signal"]["together"]
    today = fit.signal_today(SIGNAL, seen["signal"], [0, 1, 2, 3], 4)
    assert today["greens"] == pytest.approx([17, 17, 17, 17], abs=2.5)


def test_queues_and_waiting(seen, video):
    for n, road in enumerate(seen["roads"]):
        # Six cars for 28 s and then 0, 2, ... 10 s more, in every 88 s.
        standing = sum(28 + 2 * k for k in range(CARS)) / CYCLE
        assert road["standing"] == pytest.approx(standing, rel=0.12)
        assert road["stopped"] == pytest.approx(standing * CYCLE / CARS, rel=0.12)
        assert road["queue"] == pytest.approx(1 + 7 * (CARS - 1), rel=0.12)
        # The video ends before the last queue of some roads has left.
        through = sum(f[1] == n for f in video["found"])
        assert road["vehicles"] == through and through >= CARS * (SECONDS // CYCLE - 1)
        assert road["hour"] == pytest.approx(through * 3600 / SECONDS, abs=1)
    assert len(seen["slots"]) == 4 and len(seen["halves"]) == 2


def test_without_a_scale_there_are_no_lengths(video):
    bare = observe.whole(video, [["left"] * 4] * 4, None)
    assert not bare["scaled"]
    for road in bare["roads"]:
        assert road["queue"] is None and road["speed"] is None and road["standing"] > 1


def test_steady_traffic_shows_no_signal(video):
    chance = np.random.default_rng(1)
    loose = [(float(t), n, 1, 0.3, w) for (_, n, _, _, w), t in zip(
        video["found"], chance.uniform(0, SECONDS, len(video["found"])))]
    groups = [observe.Approach() for _ in range(4)]
    for when, n, _, _, way in sorted(loose, key=lambda f: f[0]):
        groups[n].crossed.append((when, 2, way))
    assert observe.signal(groups, SECONDS) is None


# ---- people ----


def test_riders_are_not_on_foot():
    bike = np.array([[100, 100, 40, 60.0]])
    rider = [100, 85, 25, 60.0]  # sits on it: the feet are above the wheels
    ahead = [105, 118, 25, 60.0]  # stands in front of it, nearer to the camera
    alone = [300, 100, 25, 60.0]
    good = people.afoot(np.array([rider, ahead, alone]), np.ones(3), bike)
    assert good.tolist() == [False, True, True]


def walk(points, start=0.0):
    way = count.Way(np.array([0, 0, 10, 30.0]), start)
    way.path = [(start + n * 0.4, x, y, 17.0, 0.9, y - 15, 10.0, 30.0)
                for n, (x, y) in enumerate(points)]
    return way


def test_who_crosses_the_road_and_who_walks_along_it():
    gate = count.Gate((100.0, 300.0), (400.0, 300.0), (0.0, -1.0))
    over = [(100 + 10 * n, 330) for n in range(30)]
    along = [(120, 200 + 10 * n) for n in range(30)]
    half = [(100 + 10 * n, 320) for n in range(12)]  # turns back before the middle
    far = [(100 + 10 * n, 700) for n in range(30)]
    ways = [walk(over, 5.0), walk(over[::-1], 50.0), walk(along), walk(half + half[::-1]),
            walk(far)]
    got = people.crossed(ways, [gate])
    assert [n for _, n in got] == [0, 0]
    assert got[0][0] == pytest.approx(5 + 15 * 0.4, abs=1.0)


# ---- the simulation is set by the video and tested on other minutes ----


def invented(gap, wild=None):
    """Stands in for the simulator: waiting and draining follow the gap between drivers."""
    def simulate(jobs, seeds, progress=None, film=True, driver=None, views=None):
        out = []
        for job in jobs:
            now = (job[3] if len(job) > 3 else driver)["gap"]
            arms = [{"arm": n, "through": round(sum(job[1][n][k] for k in traffic.KINDS)),
                     "rush": round(14 / now, 2), "stopped": 34 * now, "queue": 38 * now}
                    for n in range(4)]
            if wild is not None:
                arms[wild]["stopped"] = 400.0
            out.append({"arms": arms})
        return out
    return simulate


def told(gap):
    road = {"vehicles": 60, "hour": 480, "kinds": {k: 24 for k in traffic.KINDS}, "speed": None,
            "rush": 14 / gap, "stopped": 34 * gap, "queue": 38 * gap, "view": 80, "beyond": False}
    road["hour"] = round(sum(road["kinds"].values()) * 6)
    return {"seconds": 1200.0, "signal": None, "roads": [road] * 4, "halves": [[road] * 4] * 2}


@pytest.mark.parametrize("gap", [0.85, 1.0, 1.3])
def test_the_drivers_of_the_video_are_found(monkeypatch, gap):
    monkeypatch.setattr(fit.traffic, "simulate", invented(gap))
    got = fit.fit(PLACE, SIGNAL, COUNTS, told(gap), [0, 1, 2, 3])
    assert got["fitted"] and got["tested"] and got["good"]
    assert got["gap"] == pytest.approx(gap, rel=0.08)
    assert {p["what"] for p in got["pairs"]} == {"flow", "rush", "stopped", "queue"}


def test_one_wild_road_is_not_called_good(monkeypatch):
    monkeypatch.setattr(fit.traffic, "simulate", invented(1.0, wild=2))
    got = fit.fit(PLACE, SIGNAL, COUNTS, told(1.0), [0, 1, 2, 3])
    assert not got["good"]
    assert "NOT" in flow.verdict(got)


def test_too_little_traffic_sets_nothing(monkeypatch):
    monkeypatch.setattr(fit.traffic, "simulate", invented(1.0))
    few = told(1.0)
    few["halves"] = None
    few["roads"] = [{**r, "vehicles": 3} for r in few["roads"]]
    got = fit.fit(PLACE, SIGNAL, COUNTS, few, [0, 1, 2, 3])
    assert not got["fitted"] and not got["good"] and got["gap"] == 1.0


# ---- people at the signal ----


def test_time_to_walk_makes_the_cycle_longer_and_the_way_free():
    plan = design.layout(PLACE["arms"], SIGNAL)
    plain = traffic.program(plan, COUNTS, SIGNAL)
    walk_ = traffic.program(plan, COUNTS, {**SIGNAL, "walk": 25})
    assert walk_.walk == 25 and walk_.cycle >= plain.cycle
    rows = access.walking(plan, walk_)
    assert len(rows) == 4
    for row in rows:
        assert row["free"] and row["wait"] is not None
        # 3 s until all have set off, then 1 metre a second.
        assert row["need"] == pytest.approx(3 + row["stretch"], abs=1)
        assert "nobody drives over it" in access.words(row, "signal")
    assert "need a gap" in access.words(rows[0], "none")


# ---- diagrams and figures ----


def test_the_diagram_in_cad_holds_every_stream(plan):
    data = flow.to_dxf(PLACE, plan, COUNTS, "Counted")
    doc = ezdxf.read(io.StringIO(data.decode("utf-8") if isinstance(data, bytes) else data))
    assert not doc.audit().errors
    words = " ".join(e.dxf.text for e in doc.modelspace().query("TEXT"))
    total = sum(COUNTS[0][k] for k in traffic.KINDS)
    for share in (25, 55, 20):
        assert words.count(str(round(total * share / 100))) >= 4


def test_the_workbook_keeps_seen_and_simulated_apart(monkeypatch, seen):
    monkeypatch.setattr(fit.traffic, "simulate", invented(1.0))
    fitted = fit.fit(PLACE, SIGNAL, COUNTS, told(1.0), [0, 1, 2, 3])
    book = flow.workbook(PLACE, [], [], COUNTS, "Counted", seen | {
        "arms": [0, 1, 2, 3], "why": None, "off": 0.1}, fitted, "1 Jan 2027")
    sheets = openpyxl.load_workbook(io.BytesIO(book))
    assert {"Traffic used", "Queues and waiting", "Seen and simulated"} <= set(sheets.sheetnames)
    cells = [str(c.value) for row in sheets["Seen and simulated"] for c in row if c.value]
    assert "Seen" in " ".join(cells) and "imulated" in " ".join(cells)
    evil = {**PLACE, "name": "=HYPERLINK(1)"}
    sheets = openpyxl.load_workbook(io.BytesIO(flow.workbook(evil, [], [], COUNTS, "Counted")))
    assert not any(isinstance(c.value, str) and c.value.startswith("=HYPER")
                   for s in sheets for row in s for c in row)


# ---- changes that are typed ----

START = {**SIGNAL, "phases": "opposite", "timing": "auto", "cycle": 120}
RIGHT = [
    ("make it a roundabout with a 12 m island", {"control": "roundabout", "island": 12}),
    ("roundabout, 24 m diameter island and 2 lanes around it",
     {"control": "roundabout", "island": 12, "ring_lanes": 2}),
    ("replace the signals with a roundabout", {"control": "roundabout"}),
    ("one road at a time and a cycle of two minutes",
     {"phases": "each", "cycle": 120, "timing": "equal"}),
    ("give people 20 seconds to walk", {"walk": 20}),
    ("corner radius 12 m", {"corner": 12}),
    ("add a lane on road B and two on road D", {"1.extra": 1, "3.extra": 2}),
    ("free left on A and C", {"0.free_left": True, "2.free_left": True}),
    ("widen the footpath on the north-west arm by half a metre", {"0.footpath": 2.5}),
    ("footpath 8 ft on road c", {"2.footpath": 2.438}),
    ("3 lanes in and 2 out on B", {"1.lanes_in": 3, "1.lanes_out": 2}),
    ("remove the median on road D", {"3.median": 0}),
    ("B aur D dono se free left chalu karo", {"1.free_left": True, "3.free_left": True}),
    ("C side ka divider poora hata do", {"2.median": 0}),
]
WRONG = [
    "build a flyover on road B", "add a lane on road F", "island 20 m", "signal cycle 600 seconds",
    "add a lane on road B and plant trees", "do not add a lane on road A",
    "make it a signal and a roundabout", "", "hello", "footpath 40 m on road A",
]
ASKED = [
    "add a lane", "free left on 120 Feet Ring Road", "2 lanes on road A", "median on road B",
    "give one of the roads a free left", "at least 2 m footpath on road A",
    "widen the footpath on road A to 1 m",
]


@pytest.mark.parametrize("text, want", RIGHT, ids=[t for t, _ in RIGHT])
def test_a_typed_change_does_exactly_that(text, want):
    before = json.dumps([PLACE, START])
    got = say.understand(text, PLACE, START)
    assert got["option"], got
    plain = json.loads(json.dumps(START))
    for key, value in want.items():
        n, _, name = key.rpartition(".")
        if n:
            plain["arms"][int(n)][name] = value
        else:
            plain[name] = value
    changed = got["option"]
    for n, arm in enumerate(changed["arms"]):
        for name in {*arm, *plain["arms"][n]}:
            now, wanted = arm.get(name), plain["arms"][n].get(name)
            assert now == (pytest.approx(wanted, abs=0.001) if isinstance(wanted, float)
                           else wanted), (n, name)
    assert {k: v for k, v in changed.items() if k != "arms"} == {
        k: v for k, v in plain.items() if k != "arms"}
    assert got["place"] == PLACE and got["said"]
    assert json.dumps([PLACE, START]) == before


@pytest.mark.parametrize("text", WRONG)
def test_what_is_not_possible_is_refused(text):
    got = say.understand(text, PLACE, START)
    assert got["refused"] and not got["option"] and not got["ask"]


@pytest.mark.parametrize("text", ASKED)
def test_what_is_not_clear_is_asked(text):
    got = say.understand(text, PLACE, START)
    assert got["ask"] and not got["option"]


def test_answers_finish_the_sentence():
    got = say.understand("add a lane", PLACE, START, [2])
    assert [a["extra"] for a in got["option"]["arms"]] == [0, 0, 1, 0]
    got = say.understand("median 1.5 m on 120 Feet Ring Road", PLACE, START, [1])
    assert [a.get("median") for a in got["option"]["arms"]] == [None, None, None, 1.5]
    got = say.understand("extra lane on road B and free left on one of the roads", PLACE, START,
                         [2])
    assert [a["free_left"] for a in got["option"]["arms"]] == [False, False, True, False]


def test_today_is_corrected_in_the_place_itself():
    got = say.understand("footpath 3 m on road A", PLACE, START, today=True)
    assert got["place"]["arms"][0]["footpath"] == 3
    assert "footpath" not in got["option"]["arms"][0]
    assert "footpath" not in got["place"]["arms"][0]["assumed"]


def test_typed_changes_through_the_server_and_their_drawing():
    place = {k: v for k, v in client.get("/api/roads/sample").json()["place"].items()}
    option = client.get("/api/roads/sample").json()["options"][1]
    got = client.post("/api/roads/say", json={"place": place, "option": option,
                                              "text": "footpath 3 m on road B"}).json()
    assert got["option"]["arms"][1]["footpath"] == 3
    shape = client.post("/api/roads/layout", json={"place": place, "option": got["option"]})
    assert shape.status_code == 200
    old = client.post("/api/roads/layout", json={"place": place, "option": option}).json()
    assert shape.json()["footpaths"] != old["footpaths"]
    told_ = improve.changes(place, option, {"option": got["option"], "land": 0, "houses": 0})
    assert any("Road B: 3 m wide footpaths in place of 2" in t for t in told_)


def test_downloads_of_the_traffic():
    data = client.get("/api/roads/sample").json()
    body = {"place": data["place"], "option": data["options"][1], "counts": data["counts"],
            "sample": True}
    reply = client.post("/api/roads/movements", json=body)
    assert reply.status_code == 200 and b"SAMPLE TRAFFIC" in reply.content
    reply = client.post("/api/roads/workbook", json={
        "place": data["place"], "options": data["options"], "counts": data["counts"],
        "sample": True})
    text = " ".join(str(c.value) for s in openpyxl.load_workbook(io.BytesIO(reply.content))
                    for row in s for c in row if c.value)
    assert reply.status_code == 200 and "SAMPLE TRAFFIC" in text


def test_a_video_that_is_gone_is_told():
    data = client.get("/api/roads/sample").json()
    reply = client.post("/api/roads/improve", json={
        "place": data["place"], "today": data["options"][0], "counts": data["counts"],
        "video": "nothing"})
    assert reply.status_code == 410 and "gone" in reply.json()["detail"]


@pytest.mark.parametrize("high, small", [(47, True), (120, False), (None, False)])
def test_people_who_are_too_small_to_count_are_told(monkeypatch, high, small):
    frame = np.zeros((people.INPUT, people.INPUT, 3), np.uint8)
    boxes = np.array([[300, 300, 20, high]], float) if high else np.zeros((0, 4))
    monkeypatch.setattr(people, "detect", lambda picture: (boxes.copy(), np.full(len(boxes), 0.9)))
    walkers = people.Walkers()
    for n in range(5):
        walkers.add(n / 5, frame, np.zeros((0, 4)), (0, 0))
    assert walkers.small is small


def test_small_people_are_looked_at_from_nearer():
    size = (1920, 1080)
    far = count.Gate((900.0, 300.0), (1000.0, 310.0), (0.0, 1.0))
    wide = count.Gate((100.0, 900.0), (1700.0, 950.0), (0.0, 1.0))
    edge = count.Gate((1850.0, 5.0), (1915.0, 10.0), (0.0, 1.0))
    parts = people.closer([far, wide, edge], size)
    assert len(parts) == 2  # the wide road is as near as it gets
    for x, y, w, h in parts:
        assert w == h and 0 <= x <= size[0] - w and 0 <= y <= size[1] - h
    x, y, w, h = parts[0]
    assert x < 900 and x + w > 1000 and y < 300 and y + h > 310


def test_who_is_seen_twice_is_one(monkeypatch):
    def seen(picture):
        if picture.shape[1] == 1920:  # the whole picture shows only the near one
            return np.array([[400.0, 800.0, 60.0, 150.0]]), np.array([0.8])
        # The part, which starts at 850 and 185: one far away, and nobody else.
        return np.array([[100.0, 100.0, 10.0, 25.0]]), np.array([0.7])

    monkeypatch.setattr(people, "detect", seen)
    picture = np.zeros((1080, 1920, 3), np.uint8)
    boxes, sure = count.nearer(people.detect, picture, [(850, 185, 200, 200)])
    assert sorted(boxes[:, 0]) == [400, 950] and len(sure) == 2
    # The same person in the whole picture and in the part counts once.
    monkeypatch.setattr(people, "detect", lambda p: (
        np.array([[950.0, 285.0, 10.0, 25.0]] if p.shape[1] == 1920
                 else [[100.0, 100.0, 10.0, 25.0]]), np.array([0.6])))
    boxes, sure = count.nearer(people.detect, picture, [(850, 185, 200, 200)])
    assert len(boxes) == 1
