"""Finds vehicles in pictures taken straight down, as a drone films a junction.

The detector for cameras at the roadside learned vehicles seen from the side and misses most of
those seen from above. This one learned from Songdo Vision (Fonod et al., CC BY 4.0) with invented
auto rickshaws and two-wheelers between the real cars.
"""

from functools import cache
from pathlib import Path

import cv2
import numpy as np

from . import count
from .traffic import KINDS

MODEL = Path(__file__).with_name("above.onnx")
STEP = 4  # pixels of the picture for one of the answer
NEAR, FAR = 84.0, 42.0  # pixels: length of a car in the two looks
SIZES = (22.0, 130.0)  # of cars it learned
LOOKS = (640, 1280, 2560)  # longest side of the picture, to find out how large the cars are
BLOCK = 32
CLEAR = 30.0  # pixels: length of a car below which the view is not told by itself
LEVEL = 0.9  # growth of cars (in powers of e) down the picture that can still be chance
MOST = 3200  # pixels on the longest side


@cache
def _model():
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 4
    return onnxruntime.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])


def _look(picture: np.ndarray, scale: float, least: float,
          kinds: slice = slice(len(KINDS))) -> tuple[np.ndarray, np.ndarray]:
    """Boxes by middle and size in pixels of ``picture``, and a score for each kind."""
    high, wide = picture.shape[:2]
    w, h = (max(BLOCK, round(v * scale)) for v in (wide, high))
    small = picture if (w, h) == (wide, high) else cv2.resize(
        picture, (w, h), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    small = cv2.copyMakeBorder(small, 0, -h % BLOCK, 0, -w % BLOCK, cv2.BORDER_REPLICATE)
    ready = np.ascontiguousarray(small.transpose(2, 0, 1)[None].astype(np.float32) / 255)
    heat, size = (part[0] for part in _model().run(None, {"picture": ready}))
    heat = heat[kinds]  # people come after the vehicles
    top = heat.max(0)
    y, x = np.nonzero((top >= least) & (top >= cv2.dilate(top, np.ones((3, 3), np.uint8))))
    scores = heat[:, y, x].T
    long, tall, dx, dy = size[:, y, x]
    boxes = np.stack([(x + dx) * STEP, (y + dy) * STEP,
                      np.exp(np.clip(long, -3, 4)) * 16, np.exp(np.clip(tall, -3, 4)) * 16], 1)
    inside = (boxes[:, 0] < w) & (boxes[:, 1] < h)
    boxes, scores = boxes[inside] * np.array([wide / w, high / h] * 2), scores[inside]
    corner = np.hstack([boxes[:, :2] - boxes[:, 2:] / 2, boxes[:, 2:]])
    keep = np.array(cv2.dnn.NMSBoxes(corner.tolist(), scores.max(1).tolist(), least, 0.5),
                    int).ravel() if len(boxes) else np.zeros(0, int)
    return boxes[keep], scores[keep]


def car(picture: np.ndarray, sure: float = 0.4) -> float | None:
    """How long a car is in this picture, in pixels; None where no size gives clear cars."""
    longest, best = max(picture.shape[:2]), None
    for side in LOOKS:
        if side > 1.6 * longest and best:
            break
        scale = side / longest
        boxes, scores = _look(picture, scale, sure)
        cars = scores.argmax(1) == KINDS.index("car") if len(scores) else np.zeros(0, bool)
        if cars.sum() < 3:
            continue
        # The long side of an upright box round a car that stands askew is a little shorter.
        long = float(np.median(boxes[cars, 2:].max(1)))
        worth = float(scores[cars].max(1).sum())
        if SIZES[0] <= long * scale <= SIZES[1] and (best is None or worth > best[0]):
            best = worth, long
    return best and best[1]


def looks_down(picture: np.ndarray, long: float) -> bool:
    """Whether this picture is one from straight above. There this detector sees far more than the
    other one, and a car is as long at the top of the picture as at the bottom. From a bridge or a
    roof the far cars are smaller. In doubt the answer is no: signs and windows in a street
    photo can look like small cars from above, but seldom clearly."""
    if long < CLEAR:
        return False
    boxes, scores = detect(picture, long)
    sure = scores.max(1) >= count.SURE
    if (scores.max(1) >= 0.5).sum() < 0.5 * sure.sum():
        return False
    other = count.detect(picture)[1]
    if sure.sum() < max(4, 2 * (other.max(1) >= count.SURE).sum()):
        return False
    cars = boxes[sure & (scores.argmax(1) == KINDS.index("car"))]
    if len(cars) < 6 or np.ptp(cars[:, 1]) < 0.2 * picture.shape[0]:
        return True
    grows = np.polyfit(cars[:, 1] / picture.shape[0], np.log(cars[:, 2:].max(1)), 1)[0]
    return bool(abs(grows) < LEVEL)


def detect(picture: np.ndarray, long: float, least: float = 0.12) -> tuple[np.ndarray, np.ndarray]:
    """Vehicles in one picture where a car is ``long`` pixels long, as ``count.detect`` gives.

    Two looks: a near one, where two-wheelers are large enough, and a far one, where a bus or a
    truck fits into what the net sees at once.
    """
    longest = max(picture.shape[:2])
    looks = [_look(picture, min(size / long, MOST / longest), least) for size in (NEAR, FAR)]
    boxes, scores = (np.concatenate(part) for part in zip(*looks))
    return count.once(boxes, scores, 0.5)


def people(picture: np.ndarray, long: float, least: float = 0.12) -> tuple[np.ndarray, np.ndarray]:
    """People on foot in a picture where a car is ``long`` pixels long: boxes by middle and size,
    and how sure each is. Only the near look: in the far one somebody is two or three pixels."""
    boxes, scores = _look(picture, min(NEAR / long, MOST / max(picture.shape[:2])), least,
                          slice(len(KINDS), None))
    return boxes, scores[:, 0]
