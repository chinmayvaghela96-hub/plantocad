"""Counts the vehicles in a video of a junction, by kind, by road and by turn.

Somebody draws a line across every road on the first picture. A detector finds the vehicles in
some pictures of every second, the follower ties them together into the way of each vehicle, and a
vehicle counts when its way crosses a line. The video never leaves the computer.
"""

import math
import time
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import cv2
import numpy as np

from ..model import DrawingError
from .traffic import KINDS

MODEL = Path(__file__).with_name("vehicles.onnx")
# The detector knows fourteen kinds of Indian vehicles; the simulation knows five.
GROUP = np.array([2, 2, 2, 2, 3, 4, 1, 0, 4, 3, 3, 0, 2, 4])
RATE = 5.0  # pictures looked at in one second of video
SURE, MAYBE = 0.40, 0.12  # score that starts a way, score that may only continue one
# People on foot look a little like two-wheelers: with a score below this, and slow, in their own
# sizes a second.
WALKER, STROLL = 0.32, 0.8
LOST = 2.0  # seconds a vehicle may be hidden behind another
INPUT = 800  # the detector looks at a square of this size
NEARER = (1 / 3, 1 / 2)  # of the picture, for the second look at a road far away
WIDE = 960  # width of the picture that is shown


@dataclass
class Gate:
    """A line across a road, in parts of the picture; ``into`` points into the junction."""

    a: tuple[float, float]
    b: tuple[float, float]
    into: tuple[float, float]

    def check(self) -> None:
        dx, dy = self.b[0] - self.a[0], self.b[1] - self.a[1]
        cross = dx * self.into[1] - dy * self.into[0]
        if not math.isfinite(cross) or not cross:
            raise DrawingError("Draw a line across the road with its arrow pointing across it.")


@dataclass
class Way:
    """One vehicle: its box and speed now, and where it has been."""

    box: np.ndarray  # middle x, middle y, width, height
    time: float
    speed: np.ndarray = field(default_factory=lambda: np.zeros(4))
    spread: np.ndarray = field(default_factory=lambda: np.diag([0.02, 1.0]))
    votes: np.ndarray = field(default_factory=lambda: np.zeros(len(KINDS)))
    # Time, x, y of the wheels, size, score, and y, width and height of the box.
    path: list = field(default_factory=list)
    hits: int = 0
    seen: float = 0.0
    down: bool = False  # filmed straight from above: the middle of the box stands on the road

    def __post_init__(self) -> None:
        self.seen = self.time

    @property
    def size(self) -> float:
        return math.sqrt(self.box[2] * self.box[3])

    @property
    def kind(self) -> int:
        return int(self.votes.argmax())

    def predict(self, now: float) -> None:
        dt = now - self.time
        if dt <= 0:
            return
        fade = 0.5 ** (dt / 1.0) if now - self.seen > 0.5 else 1.0  # a hidden one may brake
        self.box = self.box + self.speed * dt
        self.box[2:] = np.maximum(self.box[2:], 1.0)
        self.speed = self.speed * fade
        step = np.array([[1, dt], [0, 1]])
        push = 1.2 ** 2 * np.array([[dt ** 4 / 4, dt ** 3 / 2], [dt ** 3 / 2, dt ** 2]])
        self.spread = step @ self.spread @ step.T + push
        self.time = now

    def correct(self, box: np.ndarray, scores: np.ndarray) -> None:
        sure = float(scores.max())
        noise = (0.06 + 0.12 * (1 - sure)) ** 2
        gain = self.spread[:, 0] / (self.spread[0, 0] + noise)
        off = box - self.box
        self.box = self.box + gain[0] * off
        self.speed = self.speed + gain[1] * off
        self.speed[2:] *= 0.5  # sizes change slowly
        self.spread = self.spread - np.outer(gain, self.spread[0])
        self.votes += scores * sure
        self.hits += 1
        self.seen = self.time
        x, y, w, h = self.box
        foot = y if self.down else y + 0.3 * h
        self.path.append((self.time, x, foot, self.size, sure, y, w, h))


def pair(cost: np.ndarray, most: float) -> list[tuple[int, int]]:
    """Cheapest pairs of rows and columns, leaving out those above ``most``."""
    n, m = cost.shape
    if not n or not m:
        return []
    if n > m:
        return [(i, j) for j, i in pair(cost.T, most)]
    if not math.isfinite(most) or not np.isfinite(cost).all():
        raise DrawingError("Give finite costs and a finite matching limit.")
    full = np.hstack([np.where(cost <= most, cost, np.inf), np.full((n, n), most)])
    m = full.shape[1]
    u, v = np.zeros(n + 1), np.zeros(m + 1)
    owner, before = np.zeros(m + 1, int), np.zeros(m + 1, int)
    for i in range(1, n + 1):  # shortest paths, as in Jonker and Volgenant
        owner[0], j0 = i, 0
        least, done = np.full(m + 1, np.inf), np.zeros(m + 1, bool)
        while True:
            done[j0] = True
            i0 = owner[j0]
            now = full[i0 - 1] - u[i0] - v[1:]
            better = ~done[1:] & (now < least[1:])
            least[1:][better] = now[better]
            before[1:][better] = j0
            j1 = int(np.where(done, np.inf, least).argmin())
            delta = least[j1]
            u[owner[done]] += delta
            v[done] -= delta
            least[~done] -= delta
            j0 = j1
            if not owner[j0]:
                break
        while j0:
            j1 = before[j0]
            owner[j0], j0 = owner[j1], j1
    return [(int(owner[j]) - 1, j - 1) for j in range(1, cost.shape[1] + 1)
            if owner[j] and cost[owner[j] - 1, j - 1] <= most]


def overlap(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Shared part of every box of ``a`` with every box of ``b``; boxes by middle and size."""
    low = np.maximum(a[:, None, :2] - a[:, None, 2:] / 2, b[None, :, :2] - b[None, :, 2:] / 2)
    high = np.minimum(a[:, None, :2] + a[:, None, 2:] / 2, b[None, :, :2] + b[None, :, 2:] / 2)
    both = np.clip(high - low, 0, None).prod(2)
    return both / (a[:, 2:].prod(1)[:, None] + b[:, 2:].prod(1)[None] - both + 1e-9)


class Follower:
    """Ties the vehicles of one picture to those of the pictures before."""

    def __init__(self, down: bool = False, rate: float = RATE) -> None:
        self.down = down
        self.initial_gap = max(0.4, 1 / rate)
        self.live: list[Way] = []
        self.done: list[Way] = []

    def _cost(self, ways: list[Way], boxes: np.ndarray, scores: np.ndarray) -> np.ndarray:
        if not ways or not len(boxes):
            return np.zeros((len(ways), len(boxes)))
        mine = np.array([w.box for w in ways])
        size = np.sqrt(mine[:, 2:].prod(1))[:, None]
        other = np.sqrt(boxes[:, 2:].prod(1))[None]
        far = np.hypot(mine[:, 0, None] - boxes[None, :, 0], mine[:, 1, None] - boxes[None, :, 1])
        far = far / np.minimum(size, other)
        cost = 0.5 * (1 - overlap(mine, boxes)) + 0.5 * np.minimum(far, 2)
        ratio = np.maximum(size / other, other / size)
        cost += 0.3 * np.clip(ratio - 1.2, 0, None)
        votes = np.array([w.votes / (w.votes.sum() + 1e-9) for w in ways])
        cost += 0.35 * (1 - votes @ (scores / scores.sum(1, keepdims=True)).T)
        return cost

    def add(self, now: float, boxes: np.ndarray, scores: np.ndarray) -> None:
        """``boxes`` by middle and size, ``scores`` for each of the five kinds."""
        keep = []
        for way in self.live:
            if now - way.seen > (LOST if way.hits >= 5 else self.initial_gap) + 1e-9:
                self.done.append(way)
                continue
            way.predict(now)
            keep.append(way)
        self.live = keep
        best = scores.max(1) if len(scores) else np.zeros(0)
        strong, weak = np.flatnonzero(best >= SURE), np.flatnonzero(best < SURE)
        free = list(range(len(self.live)))
        taken = set()
        for these, most in ((strong, 1.1), (weak, 0.75)):
            some = [i for i in free if these is strong or now - self.live[i].seen < 0.6]
            for i, j in pair(self._cost([self.live[i] for i in some], boxes[these],
                                        scores[these]), most):
                self.live[some[i]].correct(boxes[these[j]], scores[these[j]])
                free.remove(some[i])
                taken.add(int(these[j]))
        for j in strong:
            if int(j) not in taken:
                way = Way(boxes[j].astype(float), now, down=self.down)
                way.correct(boxes[j], scores[j])
                self.live.append(way)

    def ways(self) -> list[Way]:
        return [w for w in self.done + self.live if w.hits >= 4]


def certainty(way: Way, when: float) -> float:
    """How sure the detector was of this vehicle around the time it crossed the line."""
    near = [p[4] for p in way.path if abs(p[0] - when) < 1.5]
    return float(np.percentile(near, 75)) if near else 0.0


def walks(way: Way, when: float) -> bool:
    """Whether this two-wheeler is more likely somebody on foot."""
    if way.kind or certainty(way, when) >= WALKER:
        return False
    near = [p for p in way.path if abs(p[0] - when) < 0.8] or way.path
    a, b = near[0], near[-1]
    return math.hypot(b[1] - a[1], b[2] - a[2]) < STROLL * (b[0] - a[0]) * (a[3] + b[3]) / 2


def same(a: Way, b: Way, when: float) -> bool:
    """Whether two ways are one vehicle that was seen as two: they fill the same place."""
    mine = {p[0]: p for p in a.path if abs(p[0] - when) < 1.5}
    both = [(mine[p[0]], p) for p in b.path if p[0] in mine]
    if len(both) < 4:
        return False
    p, q = (np.array([[r[1], r[5], r[6], r[7]] for r in side]) for side in zip(*both))
    low = np.maximum(p[:, :2] - p[:, 2:] / 2, q[:, :2] - q[:, 2:] / 2)
    high = np.minimum(p[:, :2] + p[:, 2:] / 2, q[:, :2] + q[:, 2:] / 2)
    shared = np.clip(high - low, 0, None).prod(1)
    one, two = p[:, 2:].prod(1), q[:, 2:].prod(1)
    small = np.minimum(one, two)
    if np.median(shared / (one + two - shared)) > 0.5:
        return True
    # A cab found next to its whole truck; a two-wheeler in front of a car is another vehicle.
    return bool(a.kind and b.kind and np.median(shared / small) > 0.8
                and np.median(small / np.maximum(one, two)) > 0.3)


def crossings(path: list, gates: list[Gate], reach: float = 0.6) -> list[tuple]:
    """When a way crossed which line, 1 into the junction or -1 out of it, and where along the line.
    Standing on a line and shaking does not count as crossing it."""
    if len(path) < 2:
        return []
    p = np.array(path, float)[:, :4]
    out = []
    if len(p) > 4:  # it was there a little before it was first seen, and after it was last seen
        for end, step in ((0, 1), (-1, -1)):
            k = min(len(p) - 1, 4) * step
            dt = p[end + k, 0] - p[end, 0]
            if dt:
                v = (p[end + k, 1:3] - p[end, 1:3]) / dt
                more = p[end].copy()
                far = min(reach, 0.6 * p[end, 3] / (np.hypot(*v) + 1e-9))
                more[0] -= step * far
                more[1:3] -= step * far * v
                p = np.vstack([more, p] if end == 0 else [p, more])
    for n, gate in enumerate(gates):
        a, b = np.array(gate.a), np.array(gate.b)
        along = b - a
        length = np.hypot(*along)
        gate.check()
        normal = np.array([-along[1], along[0]]) / length
        if normal @ np.array(gate.into) < 0:
            normal = -normal
        off = (p[:, 1:3] - a) @ normal
        at = (p[:, 1:3] - a) @ along / length ** 2
        side, mine = 0, []
        for k in range(len(p)):
            clear = 0.15 * p[k, 3]
            now = 1 if off[k] > clear else -1 if off[k] < -clear else 0
            if not now:
                continue
            if side and now != side:
                j = k
                while j > 0 and off[j - 1] * now > 0:
                    j -= 1
                spot, when = at[j], p[j, 0]
                if j:
                    t = off[j - 1] / (off[j - 1] - off[j])
                    spot = at[j - 1] + t * (at[j] - at[j - 1])
                    when = p[j - 1, 0] + t * (p[j, 0] - p[j - 1, 0])
                if -0.03 <= spot <= 1.03:
                    if mine and np.abs(off[mine[-1][0]:k]).max() < 1.5 * p[k, 3]:
                        mine.pop()  # it only rolled over the line and back
                    else:
                        mine.append((k, (float(when), n, now, float(spot))))
            side = now
        out += [m[1] for m in mine]
    return sorted(out)


def events(ways: list[Way], gates: list[Gate]) -> list[tuple]:
    """Every crossing that counts: time, gate, direction, place along the line and vehicle."""
    found = []
    for way in ways:
        mine = crossings(way.path, gates)
        if not all(walks(way, c[0]) for c in mine):  # one that rode in may crawl out
            found += [(*c, way) for c in mine]
    found.sort(key=lambda e: -len(e[4].path))  # of a pair, the one that was seen longer stays
    kept: list = []
    for when, gate, sign, spot, way in found:
        if not any(e[1] == gate and e[2] == sign and abs(e[0] - when) < 1.5 and e[4] is not way
                   and same(e[4], way, when) for e in kept):
            kept.append((when, gate, sign, spot, way))
    return sorted(kept, key=lambda e: e[0])


def tally(found: list[tuple], turns: list[list[str]]) -> dict:
    """Vehicles into and out of the junction by road and kind, and which way they turned.

    ``found`` comes from ``events``; ``turns[i][j]`` names the turn from road ``i`` to ``j``."""
    n = len(turns)
    if any(len(row) != n or any(t not in ("left", "straight", "right") for t in row)
           for row in turns):
        raise DrawingError("Give a turn from each filmed road to each other filmed road.")
    came = np.zeros((n, len(KINDS)), int)
    went = np.zeros((n, len(KINDS)), int)
    pairs = np.zeros((n, n), int)
    inside: dict[int, int] = {}
    for _, gate, sign, _, way in found:
        if gate not in range(n) or way.kind not in range(len(KINDS)) or sign not in (-1, 1):
            raise DrawingError("Check the road, direction and vehicle kind of each crossing.")
        if sign > 0:
            came[gate, way.kind] += 1
            inside[id(way)] = gate
        else:
            went[gate, way.kind] += 1
            if id(way) in inside:
                pairs[inside.pop(id(way)), gate] += 1
    roads = []
    for i in range(n):
        shares = dict.fromkeys(("left", "straight", "right"), 0)
        for j in range(n):
            shares[turns[i][j]] += int(pairs[i, j])
        roads.append({"in": dict(zip(KINDS, map(int, came[i]))),
                      "out": dict(zip(KINDS, map(int, went[i]))),
                      "turns": shares, "followed": int(pairs[i].sum())})
    return {"roads": roads, "in": int(came.sum()), "out": int(went.sum())}


# --------------------------------------------------------------------------- #
# The video
# --------------------------------------------------------------------------- #

COLOURS = ((12, 65, 194), (4, 154, 202), (195, 89, 18), (146, 45, 124), (105, 85, 71))
SLIT = 25.0  # columns in one second of the check picture
ROW = 20.0  # seconds in one row of it


@cache
def _model():
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 4
    return onnxruntime.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])


def detect(picture: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Vehicles in one picture: boxes by middle and size in pixels, and a score for each kind."""
    high, wide = picture.shape[:2]
    small = cv2.resize(picture, (INPUT, INPUT),
                       interpolation=cv2.INTER_AREA if wide > INPUT else cv2.INTER_LINEAR)
    ready = np.ascontiguousarray(small[:, :, ::-1].astype(np.float32).transpose(2, 0, 1)[None])
    found, boxes = (part[0] for part in _model().run(None, {"x": ready}))
    good = found.max(1) > MAYBE
    found, boxes = found[good], boxes[good] / INPUT * [wide, high, wide, high]
    scores = np.zeros((len(found), len(KINDS)), np.float32)
    for kind, group in enumerate(GROUP):
        scores[:, group] = np.maximum(scores[:, group], found[:, kind])
    corner = np.hstack([boxes[:, :2], boxes[:, 2:] - boxes[:, :2]])
    keep = np.array(cv2.dnn.NMSBoxes(corner.tolist(), scores.max(1).tolist(), MAYBE, 0.65),
                    int).ravel() if len(boxes) else np.zeros(0, int)
    middle = np.hstack([(boxes[:, :2] + boxes[:, 2:]) / 2, boxes[:, 2:] - boxes[:, :2]])
    return middle[keep], scores[keep]


def closer(gates: list[Gate], size) -> list[tuple[int, int, int, int]]:
    """Parts of the picture (x, y, width, height) worth a second look, from nearer.

    A short line lies across a road far away, where the vehicles are too small for one look at the
    whole picture. The part has the shape of the picture, as the detector learned that.
    """
    wide, high = (int(v) for v in size)
    out: list[tuple[int, int, int, int]] = []
    for gate in sorted(gates, key=lambda g: math.dist(g.a, g.b)):
        x0, x1 = sorted((gate.a[0], gate.b[0]))
        y0, y1 = sorted((gate.a[1], gate.b[1]))
        if any(x + 0.1 * w <= x0 and x1 <= x + 0.9 * w and y + 0.1 * h <= y0
               and y1 <= y + 0.9 * h for x, y, w, h in out):
            continue
        for part in NEARER:
            w, h = round(part * wide), round(part * high)
            if x1 - x0 <= 0.7 * w and y1 - y0 <= 0.7 * h:
                x = min(max((x0 + x1 - w) / 2, 0), wide - w)
                y = min(max((y0 + y1 - h) / 2, 0), high - h)
                out.append((int(x), int(y), w, h))
                break
    return out


def vehicles(picture: np.ndarray, parts: list[tuple]) -> tuple[np.ndarray, np.ndarray]:
    """The vehicles of the whole picture, and those that are only seen from nearer."""
    return nearer(detect, picture, parts)


def nearer(detect, picture: np.ndarray, parts: list[tuple]) -> tuple[np.ndarray, np.ndarray]:
    """What ``detect`` finds in the whole picture and in parts of it, everything once."""
    high, wide = picture.shape[:2]
    found = [detect(picture)]
    for x, y, w, h in parts:
        boxes, scores = detect(picture[y:y + h, x:x + w])
        low, top = boxes[:, :2] - boxes[:, 2:] / 2, boxes[:, :2] + boxes[:, 2:] / 2
        # What the edge of the part cuts through is whole in the first look.
        cut = ((low[:, 0] < 3) & (x > 0) | (low[:, 1] < 3) & (y > 0)
               | (top[:, 0] > w - 3) & (x + w < wide) | (top[:, 1] > h - 3) & (y + h < high))
        found.append((boxes[~cut] + [x, y, 0, 0], scores[~cut]))
    boxes, scores = (np.concatenate(part) for part in zip(*found))
    if len(found) == 1:
        return boxes, scores
    return once(boxes, scores)


def once(boxes: np.ndarray, scores: np.ndarray, most: float = 0.55) -> tuple:
    """Every vehicle once, where several looks at a picture found it: the surest box stays."""
    if not len(boxes):
        return boxes, scores
    area = boxes[:, 2:].prod(1)
    same_ = overlap(boxes, boxes)
    both = same_ * (area[:, None] + area[None]) / (1 + same_)
    inside = both / np.minimum(area[:, None], area[None])
    keep: list[int] = []
    for n in np.argsort(-(scores if scores.ndim == 1 else scores.max(1)), kind="stable"):
        if not (same_[n, keep] >= most).any() and not (inside[n, keep] >= 0.8).any():
            keep.append(int(n))
    return boxes[keep], scores[keep]


class Film:
    """A video file, read from its start."""

    def __init__(self, file: Path) -> None:
        self.film = cv2.VideoCapture(str(file), cv2.CAP_FFMPEG)
        ok, self.first = self.film.read() if self.film.isOpened() else (False, None)
        if not ok:
            raise DrawingError("This file could not be read as a video. Use MP4, MOV, AVI or WebM.")
        self.high, self.wide = self.first.shape[:2]
        if min(self.high, self.wide) < 200:
            raise DrawingError("The picture of this video is too small to see the vehicles.")
        rate = self.film.get(cv2.CAP_PROP_FPS)
        self.rate = rate if 1 <= rate <= 240 else 25.0
        frames = self.film.get(cv2.CAP_PROP_FRAME_COUNT)
        self.seconds = frames / self.rate if 0 < frames < 1e8 else 0.0

    def pictures(self):
        """Time and a function that gives the picture, for every picture after the first."""
        now, n = 0.0, 0
        while self.film.grab():
            n += 1
            told = self.film.get(cv2.CAP_PROP_POS_MSEC) / 1000
            now = told if now < told < now + 5 else now + 1 / self.rate
            yield now, self.film.retrieve

    def close(self) -> None:
        self.film.release()


class Shake:
    """How far the camera has moved since the first picture, for a video from the hand. It follows
    corners of the first picture; what drives through is outvoted by houses and road."""

    def __init__(self, first: np.ndarray) -> None:
        self.scale = first.shape[1] / 480
        self.first = self._small(first)
        self.points = cv2.goodFeaturesToTrack(self.first, 300, 0.01, 7)
        self.now = np.zeros(2)
        self.most = 0.0

    def _small(self, picture: np.ndarray) -> np.ndarray:
        size = (480, max(48, round(picture.shape[0] / self.scale)))
        gray = cv2.cvtColor(cv2.resize(picture, size, interpolation=cv2.INTER_AREA),
                            cv2.COLOR_BGR2GRAY)
        return cv2.equalizeHist(gray)  # the light changes in an hour

    def look(self, picture: np.ndarray) -> np.ndarray:
        if self.points is None or len(self.points) < 12:
            return self.now
        guess = self.points + np.float32(self.now / self.scale)
        there, found, _ = cv2.calcOpticalFlowPyrLK(
            self.first, self._small(picture), self.points, guess, winSize=(21, 21), maxLevel=3,
            flags=cv2.OPTFLOW_USE_INITIAL_FLOW)
        moves = (there - self.points)[found.ravel() == 1].reshape(-1, 2)
        if len(moves) < 12:
            return self.now
        near = np.hypot(*(moves - np.median(moves, axis=0)).T) < 1.5
        if near.sum() >= 0.4 * len(self.points):
            self.now = moves[near].mean(axis=0) * self.scale
            self.most = max(self.most, float(np.hypot(*self.now)))
        return self.now


class Slit:
    """The pixels under a line, picture after picture: every vehicle that crossed is in it."""

    def __init__(self, gate: Gate) -> None:
        a, b = np.array(gate.a, np.float32), np.array(gate.b, np.float32)
        tall = int(np.clip(np.hypot(*(b - a)), 60, 220))
        at = np.linspace(0, 1, tall, dtype=np.float32)[:, None]
        self.x, self.y = a[0] + (b[0] - a[0]) * at, a[1] + (b[1] - a[1]) * at
        self.columns: list[np.ndarray] = []

    def add(self, picture: np.ndarray, move: np.ndarray) -> None:
        self.columns.append(cv2.remap(picture, self.x + np.float32(move[0]),
                                      self.y + np.float32(move[1]), cv2.INTER_LINEAR))

    def page(self, number: int, marks: list[tuple]) -> np.ndarray:
        """Three rows of twenty seconds, with a ring for each vehicle that was counted."""
        width, rows = 1200, []
        n = int(ROW * SLIT)
        for r in range(3 * number, 3 * number + 3):
            some = self.columns[r * n:(r + 1) * n]
            if not some:
                break
            row = np.zeros((len(self.x), n, 3), np.uint8)
            row[:, :len(some)] = np.hstack(some)
            k = 200 / len(self.x)
            row = cv2.resize(row, (width, 200), interpolation=cv2.INTER_CUBIC)
            for s in range(0, int(ROW), 5):
                t = int(r * ROW) + s
                x = round(s / ROW * width)
                cv2.line(row, (x, 0), (x, 8), (255, 255, 255), 1)
                cv2.putText(row, f"{t // 60}:{t % 60:02d}", (x + 4, 14), 0, 0.42, (255, 255, 255),
                            1, cv2.LINE_AA)
            for when, sign, spot, kind in marks:
                if r * ROW <= when < (r + 1) * ROW:
                    x = round((when / ROW - r) * width)
                    y = round(float(np.clip(spot * len(self.x) * k - 14, 24, 190)))
                    cv2.circle(row, (x, y), 9, (255, 255, 255), -1, cv2.LINE_AA)
                    cv2.circle(row, (x, y), 7, COLOURS[kind], -1, cv2.LINE_AA)
                    if sign < 0:  # driving away: a ring in place of a dot
                        cv2.circle(row, (x, y), 3, (255, 255, 255), -1, cv2.LINE_AA)
            rows += [row, np.full((6, width, 3), 255, np.uint8)]
        return np.vstack(rows[:-1]) if rows else np.zeros((200, width, 3), np.uint8)

    @property
    def pages(self) -> int:
        return max(1, math.ceil(len(self.columns) / (3 * ROW * SLIT)))


def jpeg(picture: np.ndarray, quality: int) -> bytes:
    return cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


def shown(picture: np.ndarray, gates: list[Gate], ways: list[Way], move: np.ndarray,
          now: float) -> bytes:
    """The picture with what was found in it, as a small JPEG."""
    k = min(1.0, WIDE / picture.shape[1])
    small = cv2.resize(picture, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)

    def at(x, y):
        return round((x + move[0]) * k), round((y + move[1]) * k)

    for way in ways:
        if way.hits >= 3 and now - way.seen < 0.4:
            x, y, w, h = way.box
            cv2.rectangle(small, at(x - w / 2, y - h / 2), at(x + w / 2, y + h / 2),
                          COLOURS[way.kind], 2, cv2.LINE_AA)
    for gate in gates:
        cv2.line(small, at(*gate.a), at(*gate.b), (255, 255, 255), 4, cv2.LINE_AA)
        cv2.line(small, at(*gate.a), at(*gate.b), (30, 30, 220), 2, cv2.LINE_AA)
    return jpeg(small, 75)


def watch(film: Film, gates: list[Gate], tell, show=lambda picture: None,
          stopped=lambda: False, walkers=None, view: str = "auto") -> dict:
    """Look through the whole video. ``gates`` in parts of the picture; ``tell`` gets the part that
    is done and the seconds of video behind it, ``show`` a picture now and then. ``walkers`` also
    follows the people on foot. ``view``: "side", "above" or "auto" for the way the camera looks."""
    from . import above

    size = np.array([film.wide, film.high])
    gates = [Gate(tuple(np.array(g.a) * size), tuple(np.array(g.b) * size),
                  tuple(np.array(g.into) * size)) for g in gates]
    for gate in gates:
        gate.check()
    long = above.car(film.first) if view != "side" else None
    if view == "above" and long is None:
        raise DrawingError("The first picture shows no cars that can be known from straight above, "
                           "so their size is not known. Let the video begin with some cars in it.")
    down = view == "above" or long is not None and above.looks_down(film.first, long)
    follower = Follower(down, getattr(film, "rate", RATE))
    shake, slits = Shake(film.first), [Slit(g) for g in gates]
    parts = [] if down else closer(gates, size)
    if down:
        walkers = None  # nobody can be told from a post by the top of the head
    if walkers:
        walkers.gates = gates
    due = column = pause = now = 0.0
    looks = read = bad = 0
    move = np.zeros(2)
    for now, take in film.pictures():
        if stopped():
            raise DrawingError("Stopped.")
        look, slice_ = now >= due, now >= column
        if not (look or slice_):
            continue
        ok, picture = take()
        read += 1
        if not ok:
            # One bad picture in a long film does no harm; many would count as an empty road.
            bad += 1
            if bad > max(1, 0.01 * read):
                raise DrawingError("Too many pictures of this video could not be read. Export the "
                                   "film again.")
            continue
        if look:
            due = max(due + 1 / RATE, now)
            move = shake.look(picture)
            # The far roads take turns, so that it takes twice as long at most.
            boxes, scores = above.detect(picture, long) if down else vehicles(
                picture, parts[looks % len(parts):][:1] if parts else [])
            if walkers:  # in half as many pictures only half of them can be followed
                walkers.add(now, picture, boxes, move)
            looks += 1
            boxes[:, :2] -= move
            follower.add(now, boxes, scores)
            if time.monotonic() > pause:
                pause = time.monotonic() + 0.8
                show(shown(picture, gates, follower.live, move, now))
                tell(min(0.99, now / film.seconds) if film.seconds else 0.0, now)
        while column <= now:  # a slow camera gives fewer pictures than columns
            for slit in slits:
                slit.add(picture, move)
            column += 1 / SLIT
    # A frame timestamp marks its start. Some timed sources supply only the full duration.
    seconds = now + 1 / film.rate if hasattr(film, "rate") else film.seconds
    if seconds < 5:
        raise DrawingError("This video is shorter than 5 seconds. Film at least 15 minutes.")
    ways = follower.ways()
    found = [e for e in events(ways, gates) if 0 <= e[0] < seconds]
    return {"seconds": seconds, "found": found, "slits": slits, "ways": ways,
            "gates": gates, "view": "above" if down else "side",
            "moved": shake.most / math.hypot(*size)}


def hourly(got: dict, arms: list[int], turns: list[list[str]], roads: int) -> dict:
    """What was counted, as the traffic of an hour for the simulation, and what to be careful of.
    ``arms`` says which road each line lies on; a road without a line gets no numbers."""
    seconds = got["seconds"]
    if not isinstance(seconds, (float, int)) or not math.isfinite(seconds) or seconds <= 0:
        raise DrawingError("Give the filmed time in seconds as a positive number.")
    if (not arms or len(arms) != len(turns) or len(set(arms)) != len(arms)
            or any(a not in range(roads) for a in arms) or not got["slits"]):
        raise DrawingError("Give one counting line per filmed road and check the road numbers.")
    seen = tally(got["found"], turns)
    minutes = got["seconds"] / 60
    counts, notes, few = [None] * roads, [], []
    for arm, road in zip(arms, seen["roads"]):
        counts[arm] = {}
        # Round the total once, then give spare vehicles to the largest remainders.
        rates = {k: v * 3600 / seconds for k, v in road["in"].items()}
        rounded = {k: math.floor(v) for k, v in rates.items()}
        spare = round(sum(road["in"].values()) * 3600 / seconds) - sum(rounded.values())
        for k in sorted(rates, key=lambda k: rounded[k] - rates[k])[:spare]:
            rounded[k] += 1
        for k, rate in rounded.items():
            counts[arm][k] = min(6000, rate)
            if rate > 6000:
                notes.append(f"Road {chr(65 + arm)} ({k.replace('_', ' ')}) measured {rate} "
                             "an hour. The simulation input is limited to 6000.")
        ways, all_ = road["turns"], road["followed"]
        if all_ >= 10:
            shares = {k: 100 * v // all_ for k, v in ways.items()}
            order = sorted(ways, key=lambda k: 100 * ways[k] % all_, reverse=True)
            for k in order[:100 - sum(shares.values())]:
                shares[k] += 1
            counts[arm].update(shares)
        elif len(arms) > 1 and sum(road["in"].values()):
            few.append(chr(65 + arm))
    if few:
        names = few[0] if len(few) == 1 else ", ".join(few[:-1]) + " and " + few[-1]
        notes.append(f"Too few vehicles from road{'s' * (len(few) > 1)} {names} were seen all the "
                     "way out. The shares for left, ahead and right were left as they were.")
    if minutes < 14.5:
        notes.insert(0, f"The video is only {minutes:.0f} minutes long. Traffic comes in waves: "
                     "film at least 15 minutes, better an hour." if minutes >= 1.5 else
                     "The video is very short. Use it to try the tool, not for a design.")
    if len(arms) == roads and seen["in"] > 30:
        gap = abs(seen["in"] - seen["out"]) / max(seen["in"], seen["out"])
        if gap > 0.15:
            notes.append(f"{seen['in']} vehicles drove in but {seen['out']} drove out. Check the "
                         "lines, or film from higher up.")
    if got["moved"] > 0.04:
        notes.append("The camera moved while filming. Put it on a stand for a better count.")
    return {"minutes": round(minutes, 2), "counts": counts, "seen": seen, "arms": arms,
            "pages": got["slits"][0].pages, "notes": notes}
