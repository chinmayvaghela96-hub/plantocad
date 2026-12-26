"""People who walk across a road in the video.

A second detector (D-FINE, Apache 2.0) finds people. Who sits on or in a vehicle is left out, the
follower of the vehicles ties the others together, and somebody counts when the way leads from one
side of a road to the other near the line that was drawn over it.
"""

import math
from functools import cache
from pathlib import Path

import cv2
import numpy as np

from .count import KINDS, MAYBE, SURE, Follower, Gate, Way, nearer, overlap

MODEL = Path(__file__).with_name("people.onnx")
INPUT = 640
NEAR = 0.9  # how far from the line, in lengths of the line, a crossing still belongs to the road
SMALL = 64  # pixels of the 640 that the model sees; a third was found at 47
ROUND = 1.7  # side of the part that is looked at again, in widths of the road
LOOK = 200  # pixels, its least side
FAR = 0.45  # part of the road's width that somebody must walk to count as crossing it


@cache
def _model():
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 4
    return onnxruntime.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])


def detect(picture: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """People in one picture: boxes by middle and size in pixels, and how sure each is."""
    high, wide = picture.shape[:2]
    small = cv2.resize(picture, (INPUT, INPUT),
                       interpolation=cv2.INTER_AREA if wide > INPUT else cv2.INTER_LINEAR)
    ready = np.ascontiguousarray(
        small[:, :, ::-1].astype(np.float32).transpose(2, 0, 1)[None] / 255)
    found, boxes = (part[0] for part in _model().run(None, {"pixel_values": ready})[:2])
    sure = 1 / (1 + np.exp(-found[:, 0]))
    good = (sure > MAYBE) & (found.argmax(1) == 0)
    return boxes[good] * [wide, high, wide, high], sure[good]


def closer(gates: list[Gate], size) -> list[tuple[int, int, int, int]]:
    """A square of the picture round every road (x, y, width, height). A second look at it alone
    shows people who are too small in the whole picture."""
    wide, high = (int(v) for v in size)
    out = []
    for gate in gates:
        long = math.dist(gate.a, gate.b)
        side = int(min(max(ROUND * long, LOOK), wide, high))
        if side > 0.8 * min(wide, high):
            continue  # hardly nearer than the whole picture
        x = (gate.a[0] + gate.b[0] - side) / 2
        y = (gate.a[1] + gate.b[1] - side) / 2 - 0.1 * side  # people stand above their feet
        out.append((int(min(max(x, 0), wide - side)), int(min(max(y, 0), high - side)), side, side))
    return out


def afoot(boxes: np.ndarray, sure: np.ndarray, vehicles: np.ndarray) -> np.ndarray:
    """Which people are on foot. The feet of a rider are inside the box of the vehicle; somebody
    in front of a vehicle stands lower in the picture than its wheels."""
    good = np.ones(len(boxes), bool)
    if len(boxes) and len(vehicles):
        mine = boxes[:, 2:].prod(1)
        shared = overlap(boxes, vehicles)
        both = shared * (mine[:, None] + vehicles[:, 2:].prod(1)[None]) / (1 + shared)
        feet = boxes[:, 1] + boxes[:, 3] / 2
        wheels = vehicles[:, 1] + vehicles[:, 3] / 2
        inside = both / mine[:, None] > 0.5
        above = feet[:, None] < wheels[None] + 0.04 * boxes[:, 3][:, None]
        good = ~(inside & above).any(1)
    return good


class Walkers:
    """Follows the people through the video."""

    def __init__(self, gates: list[Gate] = ()) -> None:
        self.gates = list(gates)
        self.follower = Follower()
        self.tall: list[float] = []  # of those who were surely seen, as the model gets them

    def add(self, now: float, picture: np.ndarray, vehicles: np.ndarray, move) -> None:
        """``vehicles``: boxes in the same picture; ``move``: how far the camera has moved."""
        parts = closer(self.gates, picture.shape[1::-1])
        boxes, sure = nearer(detect, picture, parts)
        good = afoot(boxes, sure, vehicles)
        boxes, sure = boxes[good], sure[good]
        scale = max([INPUT / picture.shape[0], *(INPUT / p[3] for p in parts)])
        self.tall += list(boxes[sure > SURE, 3] * scale)
        boxes[:, :2] -= move
        scores = np.zeros((len(boxes), len(KINDS)), np.float32)
        scores[:, 0] = sure
        self.follower.add(now, boxes, scores)

    def ways(self) -> list[Way]:
        return self.follower.ways()

    @property
    def small(self) -> bool:
        """Too small or too few pixels to be found in every picture, so many are lost."""
        return bool(self.tall) and float(np.median(self.tall)) < SMALL


def crossed(ways: list[Way], gates: list[Gate]) -> list[tuple[float, int]]:
    """Who walked across which road, and when: the way passes the middle of the road and covers
    a good part of its width."""
    out = []
    for way in ways:
        # Time and the feet: the middle of the box and half of its height below.
        path = np.array([(p[0], p[1], p[5] + p[7] / 2) for p in way.path])
        for n, gate in enumerate(gates):
            a, b = np.array(gate.a, float), np.array(gate.b, float)
            along, size = b - a, math.dist(gate.a, gate.b)
            at = (path[:, 1:] - a) @ along / size ** 2
            off = np.abs((path[:, 1:] - a) @ np.array([-along[1], along[0]])) / size ** 2
            close = off < NEAR
            if close.sum() < 4:
                continue
            where, when = at[close], path[close, 0]
            # Rather than the first and last place alone, a few of them, as boxes shake.
            start, end = np.median(where[:3]), np.median(where[-3:])
            if (start - 0.5) * (end - 0.5) < 0 and abs(end - start) >= FAR:
                side = where > 0.5 if end > start else where < 0.5
                out.append((float(when[int(np.argmax(side))]), n))
                break  # one walk belongs to one road
    return sorted(out)
