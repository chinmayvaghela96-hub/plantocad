"""The finder of vehicles from straight above, on pictures drawn for the test."""

import cv2
import numpy as np
import pytest

from plan2cad.model import DrawingError
from plan2cad.roads import above, count, observe
from tests.test_count import GATES, TURNS, score

CAR = count.KINDS.index("car")


def road(scale=1.0, cars=((200, 330), (420, 330), (650, 330), (300, 470), (560, 470), (800, 470)),
         shrink=0.0):
    """Grey road and cars of 90 pixels, seen from the top; ``shrink`` makes the upper ones small."""
    rng = np.random.default_rng(5)
    picture = np.full((800, 1000, 3), (92, 96, 98), np.uint8)
    picture = np.clip(picture + rng.normal(0, 5, picture.shape), 0, 255).astype(np.uint8)
    picture[:240], picture[560:] = (70, 110, 80), (70, 110, 80)
    true = []
    for n, (x, y) in enumerate(cars):
        k = 1 - shrink * (1 - y / 800)
        w, h = round(90 * k), round(38 * k)
        colour = [(235, 235, 235), (40, 40, 190), (60, 60, 60), (190, 120, 40)][n % 4]
        x0, y0 = x - w // 2, y - h // 2
        cv2.rectangle(picture, (x0 + 5, y0 + 6), (x0 + w + 5, y0 + h + 6), (45, 47, 48), -1)
        cv2.rectangle(picture, (x0, y0), (x0 + w, y0 + h), colour, -1)
        for a, b in ((0.22, 0.34), (0.72, 0.82)):  # the two screens
            cv2.rectangle(picture, (x0 + round(a * w), y0 + 4), (x0 + round(b * w), y0 + h - 4),
                          (25, 25, 25), -1)
        true.append((x, y, w, h))
    if scale != 1:
        picture = cv2.resize(picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(picture, (0, 0), 0.8), np.array(true, float) * scale


@pytest.mark.parametrize("scale", [0.6, 1.0, 2.0])
def test_drawn_cars_are_found_at_any_size(scale):
    picture, true = road(scale)
    long = above.car(picture)
    assert long == pytest.approx(90 * scale, rel=0.2)
    boxes, scores = above.detect(picture, long)
    sure = scores.max(1) >= 0.3
    best = count.overlap(true, boxes[sure]).max(1)
    assert (best > 0.6).sum() >= 5 and sure.sum() <= 8


def test_no_cars_no_size():
    assert above.car(np.full((600, 800, 3), 90, np.uint8)) is None


def test_a_slanting_view_is_not_taken_for_one_from_above(monkeypatch):
    """Two dozen boxes of one length down the picture, then growing towards the camera."""
    y = np.linspace(100, 900, 24)
    scores = np.tile(score("car"), (24, 1))
    picture = np.zeros((1000, 1000, 3), np.uint8)
    for growth, expected in ((0.0, True), (0.4, True), (1.3, False), (2.5, False)):
        long = 40 * np.exp(growth * y / 1000)
        boxes = np.column_stack([np.linspace(50, 950, 24), y, long, 0.45 * long])
        monkeypatch.setattr(above, "detect", lambda p, n, b=boxes: (b, scores))
        monkeypatch.setattr(count, "detect", lambda p: (np.zeros((0, 4)), np.zeros((0, 5))))
        assert above.looks_down(picture, 40) is expected
        assert above.looks_down(picture, 20) is False  # cars too small to be sure
        weak = np.tile(score("car", 0.45), (24, 1))
        monkeypatch.setattr(above, "detect", lambda p, n, b=boxes, w=weak: (b, w))
        assert above.looks_down(picture, 40) is False  # seen, but never clearly
        monkeypatch.setattr(above, "detect", lambda p, n, b=boxes: (b, scores))
        monkeypatch.setattr(count, "detect", lambda p, b=boxes: (b, scores))  # it sees as much
        assert above.looks_down(picture, 40) is False


def test_the_middle_of_the_box_stands_on_the_road():
    for down, part in ((False, 0.3), (True, 0.0)):
        follower = count.Follower(down)
        for n in range(10):
            follower.add(n / 5, np.array([[100.0 + 8 * n, 200, 60, 40]]), score("car")[None])
        way, = follower.ways()
        assert way.path[-1][2] == pytest.approx(200 + part * 40, abs=0.5)
        assert observe._feet(way)[-1, 2] == pytest.approx(200 if down else 220, abs=0.5)


class Drone:
    """A film of one car that drives over the junction from left to right."""

    wide = high = 1000
    seconds = 8.0

    def __init__(self, cars=1):
        self.cars = cars
        self.first = self._at(0)

    def _at(self, t):
        some = [(40 + 120 * t, 500)] * self.cars + [(200 + 130 * n, 300) for n in range(6)][
            : 6 * self.cars]
        return cv2.copyMakeBorder(road(cars=[(round(x), y) for x, y in some])[0], 0, 200, 0, 0,
                                  cv2.BORDER_REPLICATE)

    def pictures(self):
        for n in range(80):
            yield n / 10, lambda n=n: (True, self._at(n / 10))


def test_a_drone_film_is_counted(monkeypatch):
    film = Drone()
    gates = [count.Gate((g.a[0] / 1000, g.a[1] / 1000), (g.b[0] / 1000, g.b[1] / 1000), g.into)
             for g in GATES]
    gates[1] = count.Gate((0.3, 0.1), (0.7, 0.1), (0, 1))  # above the cars that are parked
    got = count.watch(film, gates, lambda *a: None, view="above")
    assert got["view"] == "above"
    told = count.tally(got["found"], TURNS)
    assert sum(sum(r["in"].values()) for r in told["roads"]) == 1
    assert sum(sum(r["out"].values()) for r in told["roads"]) == 1
    empty = Drone(0)
    empty.first = np.full((1000, 1000, 3), 90, np.uint8)
    with pytest.raises(DrawingError, match="begin with some cars"):
        count.watch(empty, gates, lambda *a: None, view="above")
