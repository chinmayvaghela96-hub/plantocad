"""Counting vehicles in a video: following, crossing lines, turns and the web addresses."""

import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from plan2cad.model import DrawingError
from plan2cad.roads import api, count
from plan2cad.server import app

KIND = {k: n for n, k in enumerate(count.KINDS)}
# Lines around a square junction in a picture of 1000 x 1000: left, top, right, bottom.
GATES = [count.Gate((300, 300), (300, 700), (1, 0)), count.Gate((300, 300), (700, 300), (0, 1)),
         count.Gate((700, 300), (700, 700), (-1, 0)), count.Gate((300, 700), (700, 700), (0, -1))]
TURNS = [["right", "left", "straight", "right"], ["right", "right", "left", "straight"],
         ["straight", "right", "right", "left"], ["left", "straight", "right", "right"]]


def score(kind: str, sure: float = 0.8) -> np.ndarray:
    out = np.full(5, 0.02, np.float32)
    out[KIND[kind]] = sure
    return out


def drive(vehicles: list, seconds: float = 12, rate: float = 5, hidden=lambda t, n: False):
    """``vehicles``: kind, start, points, speed in pixels a second, size, score."""
    follower = count.Follower()
    chance = np.random.default_rng(3)
    for t in np.arange(0, seconds, 1 / rate):
        boxes, scores = [], []
        for n, (kind, start, points, speed, size, sure) in enumerate(vehicles):
            p = np.array(points, float)
            legs = np.hypot(*np.diff(p, axis=0).T)
            far = (t - start) * speed
            if not 0 <= far <= legs.sum() or hidden(t, n):
                continue
            at = np.concatenate([[0], np.cumsum(legs)])
            x, y = np.interp(far, at, p[:, 0]), np.interp(far, at, p[:, 1])
            w, h = (size, size * 1.3) if kind == "two_wheeler" else (size * 1.4, size)
            boxes.append([x, y - 0.3 * h, w, h] + chance.normal(0, 0.03 * size, 4))
            scores.append(score(kind, sure))
        follower.add(t, np.array(boxes).reshape(-1, 4), np.array(scores).reshape(-1, 5))
    return follower.ways()


def seen(ways) -> dict:
    return count.tally(count.events(ways, GATES), TURNS)


def test_pairs_are_the_cheapest_together():
    # Taking the cheapest one first would leave the second row without a partner.
    cost = np.array([[1.0, 2.0], [1.2, 9.0]])
    assert sorted(count.pair(cost, 5)) == [(0, 1), (1, 0)]
    assert count.pair(np.array([[9.0]]), 5) == []
    assert count.pair(np.zeros((0, 3)), 5) == [] == count.pair(np.zeros((3, 0)), 5)
    rng = np.random.default_rng(1)
    from itertools import permutations
    for _ in range(30):
        c = rng.random((3, 5))
        best = min(sum(c[i, j] for i, j in enumerate(p)) for p in permutations(range(5), 3))
        found = count.pair(c, 10)
        assert len(found) == 3 and sum(c[i, j] for i, j in found) == pytest.approx(best)
        assert len(count.pair(c.T, 10)) == 3


def test_every_turn_and_kind():
    got = seen(drive([
        ("car", 0, [(50, 500), (950, 500)], 120, 60, 0.8),
        ("two_wheeler", 1, [(50, 450), (340, 450), (385, 430), (400, 385), (400, 50)], 150, 30,
         0.7),
        ("bus", 0, [(950, 600), (50, 600)], 100, 130, 0.9),
        ("auto", 2, [(500, 950), (500, 570), (515, 535), (550, 520), (950, 520)], 130, 45, 0.7),
        ("truck", 0, [(600, 50), (600, 950)], 110, 110, 0.8)]))
    left, top, right, bottom = got["roads"]
    assert left["in"] == {"two_wheeler": 1, "auto": 0, "car": 1, "bus": 0, "truck": 0}
    assert left["turns"] == {"left": 1, "straight": 1, "right": 0}
    assert right["in"]["bus"] == 1 and right["turns"]["straight"] == 1
    assert right["out"]["auto"] == 1 and bottom["turns"]["right"] == 1
    assert top["in"]["truck"] == 1 and top["out"]["two_wheeler"] == 1
    assert got["in"] == got["out"] == 5


def test_a_hidden_vehicle_is_counted_once():
    ways = drive([("car", 0, [(50, 500), (950, 500)], 120, 60, 0.8)],
                 hidden=lambda t, n: 3.4 < t < 4.8)
    assert seen(ways)["in"] == seen(ways)["out"] == 1


def test_two_side_by_side_are_two():
    ways = drive([("two_wheeler", 0, [(50, 500), (950, 500)], 120, 40, 0.8),
                  ("two_wheeler", 0, [(50, 535), (950, 535)], 120, 40, 0.8)])
    assert seen(ways)["roads"][0]["in"]["two_wheeler"] == 2


def test_waiting_on_the_line_counts_once():
    path = [(t, 300 + 2 * np.sin(5 * t) + (0 if t < 8 else 60 * (t - 8)) - (0 if t > 2 else
            60 * (2 - t)), 500.0, 50.0, 0.8) for t in np.arange(0, 12, 0.2)]
    assert [c[1:3] for c in count.crossings(path, GATES)] == [(0, 1)]


def test_rolling_back_over_the_line_is_no_trip():
    path = [(t, 300 + 30 * np.sin(t), 500.0, 50.0, 0.8) for t in np.arange(-1.5, 4.5, 0.2)]
    assert len(count.crossings(path, GATES)) % 2 == 1 or not count.crossings(path, GATES)
    assert len(count.crossings(path, GATES)) <= 1


def test_people_on_foot_are_left_out():
    walker = ("two_wheeler", 0, [(250, 500), (420, 500)], 15, 40, 0.28)
    rider = ("two_wheeler", 0, [(50, 400), (950, 400)], 120, 40, 0.28)
    before = count.SURE
    try:
        count.SURE = 0.25
        assert seen(drive([walker]))["in"] == 0
        assert seen(drive([rider]))["in"] == 1
    finally:
        count.SURE = before


def test_one_vehicle_seen_as_two_kinds():
    way = [("car", 0, [(50, 500), (950, 500)], 120, 60, 0.8),
           ("auto", 0, [(52, 503), (952, 503)], 120, 60, 0.6)]
    assert seen(drive(way))["in"] == 1


def test_an_hour_from_the_minutes_that_were_filmed():
    ways = drive([("car", n, [(50, 500), (950, 500)], 300, 60, 0.8) for n in range(12)], 16)
    got = {"seconds": 900.0, "found": count.events(ways, GATES), "moved": 0.0,
           "slits": [count.Slit(g) for g in GATES]}
    out = count.hourly(got, [2, 0, 1, 3], TURNS, 5)
    assert out["counts"][2]["car"] == 48 and out["counts"][2]["straight"] == 100
    assert out["counts"][4] is None and out["counts"][0]["car"] == 0
    assert not out["notes"]
    assert any("minutes" in n for n in count.hourly(got | {"seconds": 300.0}, [0, 1, 2, 3],
                                                    TURNS, 4)["notes"])


def test_the_detector_loads_and_sees_nothing_on_an_empty_road():
    boxes, scores = count.detect(np.full((720, 1280, 3), 120, np.uint8))
    assert boxes.shape == (0, 4) and scores.shape == (0, 5)


def film(file, seconds=8, shift=0, size=(640, 480), rate=10):
    """A white block that drives through a grey picture with some marks to hold on to."""
    out = cv2.VideoWriter(str(file), cv2.VideoWriter_fourcc(*"MJPG"), rate, size)
    ground = np.random.default_rng(2).integers(60, 140, (size[1] // 20, size[0] // 20, 3), np.uint8)
    ground = cv2.resize(ground, size, interpolation=cv2.INTER_CUBIC)
    for n in range(int(seconds * rate)):
        picture = ground.copy()
        x = int(20 + n * (size[0] - 40) / (seconds * rate))
        cv2.rectangle(picture, (x - 30, 220), (x + 30, 260), (255, 255, 255), -1)
        move = np.float32([[1, 0, shift * n / (seconds * rate)], [0, 1, 0]])
        out.write(cv2.warpAffine(picture, move, size, borderMode=cv2.BORDER_REPLICATE))
    out.release()


def white(picture):
    """In place of the detector: finds the white block."""
    ys, xs = np.nonzero(picture.min(2) > 235)
    if len(xs) < 200:
        return np.zeros((0, 4)), np.zeros((0, 5), np.float32)
    box = [(xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2, np.ptp(xs) + 1, np.ptp(ys) + 1]
    return np.array([box], float), score("car")[None]


def test_a_shaking_camera_is_followed(tmp_path, monkeypatch):
    film(tmp_path / "a.avi", shift=60)
    monkeypatch.setattr(count, "detect", white)
    movie = count.Film(tmp_path / "a.avi")
    got = count.watch(movie, [count.Gate((0.5, 0.3), (0.5, 0.7), (1, 0))], lambda *a: None)
    movie.close()
    assert 0.05 < got["moved"] < 0.1
    # The block is over the line of the first picture after half the time.
    assert [round(e[0]) for e in got["found"]] == [4]
    assert got["slits"][0].page(0, [(4.0, 1, 0.5, 2)]).shape[1] == 1200


def test_a_file_that_is_no_video(tmp_path):
    (tmp_path / "a.mp4").write_bytes(b"this is no video" * 100)
    with pytest.raises(DrawingError):
        count.Film(tmp_path / "a.mp4")


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(count, "detect", white)
    with TestClient(app) as client:
        yield client
    for name in list(api._FILMS):
        api._forget(name)


def finish(web, job):
    for _ in range(2400):  # up to two minutes, for a computer that is busy
        state = web.get(f"/api/roads/compare/{job}").json()
        if state["results"] or state["error"]:
            return state
        time.sleep(0.05)
    raise AssertionError("The count did not finish.")


def test_from_the_file_to_the_numbers(web, tmp_path):
    film(tmp_path / "a.avi")
    place = web.get("/api/roads/sample").json()["place"]
    sent = web.post("/api/roads/video", content=(tmp_path / "a.avi").read_bytes()).json()
    assert (sent["wide"], sent["high"]) == (640, 480) and 7 < sent["seconds"] < 9
    url = f"/api/roads/video/{sent['video']}"
    assert web.get(url + "/picture").content[:2] == b"\xff\xd8"
    assert web.get(url + "/check").status_code == 404  # nothing counted yet
    lines = [{"arm": 1, "a": [0.3, 0.2], "b": [0.3, 0.8], "into": [1, 0]},
             {"arm": 3, "a": [0.7, 0.2], "b": [0.7, 0.8], "into": [-1, 0]}]
    job = web.post(url + "/count", json={"place": place, "lines": lines}).json()["job"]
    state = finish(web, job)
    assert not state["error"], state["error"]
    got = state["results"]
    assert got["arms"] == [1, 3] and got["counts"][0] is None
    assert got["seen"]["roads"][0]["in"]["car"] == 1 == got["seen"]["roads"][1]["out"]["car"]
    assert got["counts"][1]["car"] > 300  # one in eight seconds
    assert web.get(url + "/check?line=1").content[:2] == b"\xff\xd8"
    assert web.get(url + "/check?line=2").status_code == 404
    folder = api._FILMS[sent["video"]]["folder"].name
    assert web.delete(url).json() == {"gone": True}
    assert not count.Path(folder).exists() and web.get(url + "/picture").status_code == 404


def test_bad_lines_and_files_are_refused(web, tmp_path):
    assert web.post("/api/roads/video", content=b"nothing here").status_code == 422
    assert not api._FILMS
    film(tmp_path / "a.avi", seconds=2)
    place = web.get("/api/roads/sample").json()["place"]
    sent = web.post("/api/roads/video", content=(tmp_path / "a.avi").read_bytes()).json()
    url = f"/api/roads/video/{sent['video']}/count"
    good = {"arm": 0, "a": [0.3, 0.2], "b": [0.3, 0.8], "into": [1, 0]}
    for lines in ([good, good], [good | {"arm": 5}], [good | {"b": [0.3, 0.21]}],
                  [good | {"a": [2, 0]}], []):
        assert web.post(url, json={"place": place, "lines": lines}).status_code == 422
    state = finish(web, web.post(url, json={"place": place, "lines": [good]}).json()["job"])
    assert "shorter than 5 seconds" in state["error"]


def test_stopping_frees_the_computer(web, tmp_path):
    film(tmp_path / "a.avi", seconds=60, size=(320, 240))
    place = web.get("/api/roads/sample").json()["place"]
    sent = web.post("/api/roads/video", content=(tmp_path / "a.avi").read_bytes()).json()
    url = f"/api/roads/video/{sent['video']}"
    folder = count.Path(api._FILMS[sent["video"]]["folder"].name)
    line = {"arm": 0, "a": [0.3, 0.2], "b": [0.3, 0.8], "into": [1, 0]}
    job = web.post(url + "/count", json={"place": place, "lines": [line]}).json()["job"]
    web.delete(url)
    finish(web, job)
    time.sleep(0.2)
    assert not folder.exists() and api._BUSY.acquire(timeout=2)
    api._BUSY.release()


def test_a_short_line_is_a_road_far_away_and_gets_a_closer_look():
    size = (1920, 1080)
    far = count.Gate((900, 300), (1100, 310), (0, 1))
    near = count.Gate((200, 900), (1700, 950), (0, -1))
    parts = count.closer([near, far], size)
    assert len(parts) == 1
    x, y, w, h = parts[0]
    assert (w, h) == (640, 360) and x < 900 and x + w > 1100 and y < 300 < y + h
    beside = count.Gate((1060, 300), (1110, 340), (0, 1))
    assert len(count.closer([far, beside], size)) == 1  # one look does for both
    corner = count.closer([count.Gate((5, 5), (60, 40), (1, 0))], size)
    assert corner == [(0, 0, 640, 360)]


def test_what_both_looks_see_counts_once(monkeypatch):
    whole = (np.array([[1000., 300, 40, 30], [300, 800, 200, 150]]),
             np.array([[0, 0, .5, 0, 0], [0, 0, .9, 0, 0]]))
    # In the part at 680, 120: the same car, one more behind it, and one cut off by the edge.
    part = (np.array([[320., 180, 42, 31], [420, 150, 20, 16], [636, 100, 20, 16]]),
            np.array([[0, 0, .8, 0, 0], [.6, 0, 0, 0, 0], [.7, 0, 0, 0, 0]]))
    monkeypatch.setattr(count, "detect", lambda p: whole if p.shape[1] == 1920 else part)
    boxes, scores = count.vehicles(np.zeros((1080, 1920, 3), np.uint8), [(680, 120, 640, 360)])
    assert sorted(boxes[:, 0].tolist()) == [300, 1000, 1100]
    assert scores.max(1).max() == 0.9 and len(scores) == 3
    alone = count.vehicles(np.zeros((1080, 1920, 3), np.uint8), [])
    assert len(alone[0]) == 2
