"""Tell the pen from the print, and the strokes of the pen from each other."""

import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from ..paper import sheet

DARK = 60  # this much darker than the paper is ink
COLOUR = 38  # between the strongest and the weakest channel: a coloured pen
STRANGE = 0.12  # so much black that the plan does not know is print, not pen


@dataclass
class Mark:
    """One shape of the pen. Places are pixels of the picture."""

    kind: str  # cross, strike, loop, arrow, line, scribble, other
    box: tuple[int, int, int, int]  # x0, y0, x1, y1
    ink: np.ndarray = field(repr=False)  # the pixels inside the box
    sure: float = 1.0
    ends: list = field(default_factory=list)  # of a line; an arrow: tail, then tip
    ring: np.ndarray | None = field(default=None, repr=False)  # of a loop

    @property
    def middle(self) -> tuple[float, float]:
        return (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2

    @property
    def size(self) -> float:
        return float(np.hypot(self.box[2] - self.box[0], self.box[3] - self.box[1]))


def balanced(bgr: np.ndarray) -> np.ndarray:
    """The picture as if the paper were white everywhere, with the colours as they are."""
    h, w = bgr.shape[:2]
    small = cv2.resize(bgr, (max(8, w // 6), max(8, h // 6)), interpolation=cv2.INTER_AREA)
    size = max(9, max(small.shape) // 24) | 1
    paper = cv2.morphologyEx(cv2.medianBlur(small, 3), cv2.MORPH_CLOSE,
                             cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size)))
    paper = cv2.resize(cv2.GaussianBlur(paper, (0, 0), size / 3), (w, h)).astype(np.float32)
    return (bgr / np.maximum(paper, 1) * 255).clip(0, 255).astype(np.uint8)


def _sheet(bgr: np.ndarray) -> np.ndarray:
    """1 on the paper, 0 on the table around it and on anything else that is large and dark."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    out = np.ones((h, w), np.uint8)
    quad = sheet.find_corners(gray)
    if quad is not None:
        out[:] = 0
        cv2.fillPoly(out, [np.round(quad).astype(np.int32)], 1)
    k = 400 / max(h, w)
    small = cv2.resize(bgr, None, fx=k, fy=k, interpolation=cv2.INTER_AREA).astype(np.float32)
    paper = np.percentile(small.reshape(-1, 3), 90, 0)
    x = small / np.maximum(paper, 1)
    other = ((x.min(2) < 0.45) | (x.max(2) - x.min(2) > 0.3)).astype(np.uint8)
    other = cv2.morphologyEx(other, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    other = cv2.dilate(other, np.ones((9, 9), np.uint8))
    out[cv2.resize(other, (w, h), interpolation=cv2.INTER_NEAREST) > 0] = 0
    edge = max(3, round(0.006 * max(h, w)))
    out[:2] = out[-2:] = out[:, :2] = out[:, -2:] = 0
    return cv2.erode(out, np.ones((edge, edge), np.uint8))


def pen(bgr: np.ndarray, printed: np.ndarray, tint: np.ndarray | None = None
        ) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """The pixels of the pen, the same with soft edges to be read (0 to 255), and what the user has
    to know. ``printed``: 1 where the plan has a line, 2 where it has words.
    ``tint``: the hue of its coloured lines, 255 where there is none."""
    on = _sheet(bgr) > 0
    flat = cv2.GaussianBlur(balanced(bgr), (0, 0), 0.6).astype(np.int16)
    low, high = flat.min(2), flat.max(2)
    dark, chroma = 255 - low, high - low
    # The camera colours the edge of black lines a little, and the whole paper as well.
    calm = float(np.percentile(chroma[on][::7], 90)) if on.any() else 0.0
    strong = max(COLOUR, 1.8 * calm)
    coloured = on & (dark > DARK) & (chroma > strong) & (chroma > 0.35 * dark)
    solid = cv2.morphologyEx(coloured.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    near = cv2.dilate((printed > 0).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    broad = cv2.dilate((printed == 1).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    out, soft = np.zeros(dark.shape, np.uint8), np.zeros(dark.shape, np.float32)
    notes = []
    hue = cv2.cvtColor(np.clip(flat, 0, 255).astype(np.uint8), cv2.COLOR_BGR2HSV)[:, :, 0]
    least = max(25, round(1.5e-5 * dark.size))
    n, label = cv2.connectedComponents((printed == 2).astype(np.uint8), connectivity=8)
    boxes = label, np.maximum(np.bincount(label.ravel(), minlength=n), 1)
    for middle in _hues(hue[solid > 0], least):
        off = np.abs((hue.astype(np.int16) - middle + 90) % 180 - 90)
        mine = (solid > 0) & (off <= 16)
        own = _coloured_words(*boxes, mine, on & (dark > 70) & ~(
            cv2.dilate(mine.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0))
        if tint is not None:
            own |= (tint < 180) & (np.abs((tint.astype(np.int16) - middle + 90) % 180 - 90) <= 24)
        rest = mine & ~own
        if (rest & near).sum() > 0.4 * rest.sum() and \
                (rest & near).sum() > 0.04 * max((printed == 1).sum(), 1):
            own |= near
        if (mine & own).sum() > 0.1 * mine.sum():
            notes.append("Lines of the print have a colour of their own here. Marks of the same "
                         "colour may be missed.")
        mine &= ~own
        if mine.sum() < least:
            continue
        # From the clear strokes on to their pale edges and thin ends.
        weak = on & (off <= 24) & (chroma > max(0.45 * strong, 1.1 * calm)) & (dark > 0.5 * DARK)
        weak &= ~own
        n, label = cv2.connectedComponents((weak | mine).astype(np.uint8), connectivity=8)
        full = np.zeros(n, bool)
        full[np.unique(label[mine])] = True
        full[0] = False
        if (own & solid.astype(bool)).sum() > 0.1 * mine.sum():
            # What is left beside the coloured lines of the print is the print, not the pen.
            beside = np.bincount(label[broad & (label > 0)], minlength=n)
            full &= beside < 0.6 * np.maximum(np.bincount(label.ravel(), minlength=n), 1)
        mine = full[label]
        if not mine.any():
            continue
        out |= mine.astype(np.uint8)
        usual = max(float(np.percentile(chroma[mine], 80)), 1.0)
        around = cv2.dilate(mine.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        soft = np.maximum(soft, np.where(around & (off <= 30), chroma / usual, 0))
    black = on & (dark > 110) & (chroma < 0.35 * dark) & (out == 0)
    aside = cv2.dilate(out, np.ones((5, 5), np.uint8)) == 0
    strange = black & ~near & aside
    if strange.sum() < STRANGE * max(black.sum(), 1):
        strange = _long_enough(strange, 0.012 * max(dark.shape))
        if strange.any():
            bridge = cv2.dilate(strange.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
            strange |= bridge & black & (printed != 2)
            out |= strange.astype(np.uint8)
            soft = np.maximum(soft, np.where(strange, dark / 200, 0))
    else:
        notes.append("The print shows lines that the open plan does not have, so marks in black "
                     "cannot be told from the print. Marks in colour are read.")
    out = _long_enough(out > 0, 0.003 * max(dark.shape))
    soft = np.where(cv2.dilate(out.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0, soft, 0)
    return out.astype(np.uint8), (np.clip(soft, 0, 1) * 255).astype(np.uint8), notes


def _coloured_words(label: np.ndarray, size: np.ndarray, solid: np.ndarray, other: np.ndarray
                    ) -> np.ndarray:
    """The places of printed words that show this colour and no other ink: the words have the
    colour themselves and are not marked with it."""
    n = len(size)
    tone = np.bincount(label[solid], minlength=n) / size
    dark = np.bincount(label[other], minlength=n) / size
    own = (tone > 0.05) & (dark < 0.3 * tone)
    own[0] = False
    return cv2.dilate(own[label].astype(np.uint8), np.ones((5, 5), np.uint8)) > 0


def _hues(found: np.ndarray, least: int) -> list[int]:
    """The colours of the pens on this sheet, the commonest first."""
    if len(found) < least:
        return []
    many = np.bincount(found, minlength=180).astype(float)
    out = []
    for _ in range(4):
        wide = sum(np.roll(many, k) for k in range(-8, 9))
        top = int(wide.argmax())
        if wide[top] < max(least, 0.02 * len(found)):
            break
        out.append(top)
        away = np.abs((np.arange(180) - top + 90) % 180 - 90) <= 16
        many[away] = 0
    return out


def _long_enough(mask: np.ndarray, least: float) -> np.ndarray:
    n, label, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    keep = np.hypot(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]) >= least
    keep[0] = False
    return keep[label]


# --------------------------------------------------------------------------- #
# Shapes
# --------------------------------------------------------------------------- #


def pieces(mask: np.ndarray, gap: int, under: np.ndarray | None = None, reach: int = 0
           ) -> list[tuple[tuple[int, int, int, int], np.ndarray]]:
    """The connected pieces; a small gap does not split one, and neither does a black line of the
    print, ``under``, up to ``reach`` wide."""
    wide = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (gap, gap)))
    if under is not None:
        half = reach // 2
        for a in np.arange(0, 180, 22.5):
            # Between two pieces of the pen that face each other across the printed line.
            way = np.cos(np.radians(a)), np.sin(np.radians(a))
            d = np.round(half * np.array(way)).astype(int)
            along = np.zeros((2 * half + 1, 2 * half + 1), np.uint8)
            cv2.line(along, tuple((half - d).tolist()), tuple((half + d).tolist()), 1)
            wide |= cv2.morphologyEx(mask, cv2.MORPH_CLOSE, along) & under
    n, label, stats, _ = cv2.connectedComponentsWithStats(wide, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, w, h = stats[i, :4]
        part = (label[y:y + h, x:x + w] == i) & (mask[y:y + h, x:x + w] > 0)
        ys, xs = np.nonzero(part)
        if len(xs) < 12:
            continue
        x0, y0, x1, y1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
        out.append(((int(x + x0), int(y + y0), int(x + x1), int(y + y1)), part[y0:y1, x0:x1]))
    return out


def thin(mask: np.ndarray) -> np.ndarray:
    """The middle lines of the strokes, one pixel wide (Zhang and Suen)."""
    p = np.pad(mask.astype(np.uint8), 1)
    while True:
        gone = 0
        for step in (0, 1):
            n = [np.roll(p, (-dy, -dx), (0, 1)) for dy, dx in (
                (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1))]
            count = sum(n)
            turns = sum(((a == 0) & (b == 1)).astype(np.uint8) for a, b in zip(n, n[1:] + n[:1]))
            a, b = (n[0] & n[2] & n[4], n[2] & n[4] & n[6]) if step == 0 else (
                n[0] & n[2] & n[6], n[0] & n[4] & n[6])
            out = (p == 1) & (count >= 2) & (count <= 6) & (turns == 1) & (a == 0) & (b == 0)
            gone += int(out.sum())
            p[out] = 0
        if not gone:
            return p[1:-1, 1:-1]


def _tips(bone: np.ndarray) -> np.ndarray:
    around = cv2.filter2D(bone, -1, np.ones((3, 3), np.uint8), borderType=cv2.BORDER_CONSTANT)
    ys, xs = np.nonzero((bone > 0) & (around == 2))
    return np.column_stack([xs, ys]).astype(float)


def _on_line(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The distance of points to a stretch and where along it they lie, 0 to 1."""
    d = b - a
    t = np.clip((p - a) @ d / max(d @ d, 1e-9), 0, 1)
    return np.hypot(*(p - a - t[:, None] * d).T), t


def _filled(p, a, b, near) -> float:
    """The share of a stretch that has ink."""
    off, t = _on_line(p, a, b)
    bins = int(np.clip(np.hypot(*(b - a)) / 2, 5, 25))  # a short slanted stroke has few pixels
    hit = np.unique((t[off < near] * (bins - 0.01)).astype(int))
    return len(hit) / bins


KINDS = ("other", "cross", "arrow", "loop", "line")  # what the small network tells apart


def small(part: np.ndarray, side: int = 40) -> np.ndarray:
    """One piece of ink in a square of a fixed size, 0 to 1."""
    h, w = part.shape
    k = (side - 4) / max(h, w)
    wide, high = max(1, round(w * k)), max(1, round(h * k))
    fit = cv2.resize(part.astype(np.uint8) * 255, (wide, high),
                     interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    out = np.zeros((side, side), np.float32)
    y, x = (side - high) // 2, (side - wide) // 2
    out[y:y + high, x:x + wide] = fit / 255
    return out


@lru_cache(maxsize=1)
def _net():
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 1
    return onnxruntime.InferenceSession(str(Path(__file__).with_name("shapes.onnx")), options,
                                        providers=["CPUExecutionProvider"])


def looks(parts: list[np.ndarray]) -> np.ndarray:
    """How likely each piece of ink is each of KINDS."""
    if not parts:
        return np.zeros((0, len(KINDS)), np.float32)
    return _net().run(None, {"ink": np.stack([small(p) for p in parts])[:, None]})[0]


def _headed(s: Mark, sure: float) -> Mark:
    """A line that the network takes for an arrow: the head is where more ink lies, and its point
    the ink furthest from the tail, not the end of a barb."""
    ys, xs = np.nonzero(s.ink)
    p = np.column_stack([xs + s.box[0], ys + s.box[1]]).astype(float)
    much = [(np.hypot(*(p - e).T) < 0.25 * s.size).sum() for e in np.array(s.ends, float)]
    tail = s.ends[int(np.argmin(much))]
    tip = p[np.hypot(*(p - np.array(tail, float)).T).argmax()]
    return Mark("arrow", s.box, s.ink, min(sure, 0.76), [tail, tuple(map(float, tip))])


def crossed(shapes: list[Mark]) -> list[Mark]:
    """The same shapes, with the crosses that are too small or too thick for ``_cross``, and
    without the letters it takes for one and the lines that are a word that ran together."""
    doubt = [n for n, s in enumerate(shapes) if s.size < 260
             and s.box[2] - s.box[0] > 8 and s.box[3] - s.box[1] > 8]
    out = list(shapes)
    # How wide the pen writes, from the long strokes.
    wide = [s.ink.sum() / s.size for s in shapes if s.kind in ("line", "arrow") and s.size > 60]
    pen = float(np.quantile(wide, 0.3)) if len(wide) > 3 else 0.0
    for n, p in zip(doubt, looks([shapes[n].ink for n in doubt])):
        much = float(p[KINDS.index("cross")])
        s = shapes[n]
        thick = s.ink.sum() / max(s.size, 1)
        if s.kind == "cross":
            # A K has two strokes that meet. A cross deletes, so what looks more like a letter is
            # no cross by itself: it is shown and asked. On strokes of writers that were kept out
            # of the training that is 5% of the crosses and 95% of the letters.
            if p[KINDS.index("other")] > max(much, 0.5):
                out[n] = Mark("other", s.box, s.ink, 0.3)
        elif much > 0.9:
            out[n] = Mark("cross", s.box, s.ink, much)
        elif s.kind == "line" and s.sure <= 0.5 and p[KINDS.index("arrow")] > 0.8:
            out[n] = _headed(s, float(p[KINDS.index("arrow")]))
        elif s.kind in ("line", "arrow"):
            letters = float(p[KINDS.index("other")])
            stroke = max(float(p[KINDS.index(k)]) for k in ("line", "arrow"))
            # A word that ran together is a wide bar. The surer the picture, the less it takes.
            bar = pen and thick > 0.07 * s.size and thick > pen * (
                1.3 if letters > 0.7 else 1.65 if stroke < 0.8 else math.inf)
            if bar or s.kind == "line" and thick > 0.12 * s.size and letters > 0.6:
                out[n] = Mark("other", s.box, s.ink, 0.3)
    return out


def shape_of(box, part: np.ndarray) -> Mark:
    """What one piece of ink is."""
    h, w = part.shape
    k = min(1.0, 150 / max(h, w))
    small = part.astype(np.uint8)
    if k < 1:
        small = (cv2.resize(small * 255, (max(3, round(w * k)), max(3, round(h * k))),
                            interpolation=cv2.INTER_AREA) > 60).astype(np.uint8)
    small = _joined(np.pad(small, 2))
    size = float(np.hypot(*small.shape))
    solid = cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    bone = thin(solid)
    # Thinning can eat a slanted stroke of an even width whole. A pixel more to one side helps.
    lost = cv2.distanceTransform((bone == 0).astype(np.uint8), cv2.DIST_L2, 3)[solid > 0].max()
    if lost > 1.5 + 1.6 * cv2.distanceTransform(solid, cv2.DIST_L2, 3).max():
        bone = thin(cv2.dilate(solid, np.ones((1, 2), np.uint8)))
    ys, xs = np.nonzero(bone)
    p = np.column_stack([xs, ys]).astype(float)
    o = np.array(box[:2], float)

    def back(q):
        return tuple(map(float, (np.asarray(q, float) - 2) / k + o))

    if len(p) < 4:
        return Mark("other", box, part, 0.3)
    middle = p.mean(0)
    _, axes = np.linalg.eigh(np.cov((p - middle).T) + 1e-9 * np.eye(2))
    way = axes[:, 1]
    t, off = (p - middle) @ way, np.abs((p - middle) @ axes[:, 0])
    a, b = p[t.argmin()], p[t.argmax()]
    long = float(np.ptp(t))
    tips = _tips(bone)
    arrow = _arrow(bone, p, tips, size)
    if arrow and not _tail(p, arrow):
        arrow = None
    if arrow and off.max() < 0.12 * long:
        return Mark("arrow", box, part, arrow[2], [back(arrow[0]), back(arrow[1])])
    # Twice as much stroke as length, and room between: a flat ring round a window.
    if off.max() < 0.12 * long and len(p) > 1.6 * long and off.max() > 0.02 * long + 1.5:
        ring = _loop(small, bone, tips, size)
        if ring is not None:
            return Mark("loop", box, part, ring[1], ring=(ring[0] - 2) / k + o)
    # A line drawn over the same way more than once is still a line.
    if off.max() < 0.075 * long and len(p) < 2.6 * long:
        return Mark("line", box, part, 1 - 4 * float(off.max()) / long, [back(a), back(b)])
    ring = None if arrow and len(tips) >= 3 else _loop(small, bone, tips, size)
    if ring is not None:
        return Mark("loop", box, part, ring[1], ring=(ring[0] - 2) / k + o)
    half = float(cv2.distanceTransform(solid, cv2.DIST_L2, 3)[ys, xs].mean())
    cross = _cross(p, tips, size, half)
    if cross:
        return Mark("cross", box, part, cross)
    hull = cv2.convexHull(p.astype(np.float32))
    if len(p) > 2.2 * size and len(p) > 0.06 * cv2.contourArea(hull) and len(p) > 90:
        return Mark("scribble", box, part, 0.8)
    if arrow:
        return Mark("arrow", box, part, arrow[2], [back(arrow[0]), back(arrow[1])])
    if len(tips) == 2 and np.hypot(*(tips[0] - tips[1])) > 0.55 * size:
        return Mark("line", box, part, 0.5, [back(tips[0]), back(tips[1])])
    return Mark("other", box, part, 0.3)


def ring_of(s: Mark) -> Mark | None:
    """A ring of which a part is gone, because it ran through words: the ellipse that the rest
    lies on, if there is one."""
    if s.kind == "loop" or min(s.ink.shape) < 12:
        return s if s.kind == "loop" else None
    ys, xs = np.nonzero(thin(cv2.morphologyEx(np.pad(s.ink.astype(np.uint8), 2),
                                              cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))))
    if len(xs) < 30:
        return None
    p = np.column_stack([xs, ys]).astype(np.float32)
    (cx, cy), (wide, high), turn = cv2.fitEllipse(p)
    if not (min(wide, high) > 0.04 * max(wide, high) > 0 and max(wide, high) < 2.2 * s.size):
        return None
    a = np.radians(turn)
    q = (p - (cx, cy)) @ np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]) / (
        wide / 2, high / 2)
    off = np.abs(np.hypot(*q.T) - 1) * min(wide, high) / 2
    seen = len(np.unique((np.degrees(np.arctan2(*q.T[::-1])) // 15).astype(int)))
    if np.quantile(off, 0.9) > 0.05 * max(wide, high) + 1.5 or seen < 14:  # of 24
        return None
    t = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    ring = np.column_stack([np.cos(t) * wide / 2, np.sin(t) * high / 2]) @ np.array(
        [[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]]) + (cx, cy)
    return Mark("loop", s.box, s.ink, 0.8, ring=ring - 2 + np.array(s.box[:2], float))


def _both(s: Mark, t: Mark) -> tuple[tuple[int, int, int, int], np.ndarray]:
    x0, y0 = min(s.box[0], t.box[0]), min(s.box[1], t.box[1])
    x1, y1 = max(s.box[2], t.box[2]), max(s.box[3], t.box[3])
    both = np.zeros((y1 - y0, x1 - x0), bool)
    for m in (s, t):
        a, b, c, d = m.box
        both[b - y0:d - y0, a - x0:c - x0] |= m.ink > 0
    return (x0, y0, x1, y1), both


def _halves(shapes: list[Mark]) -> list[Mark]:
    """Two long strokes side by side that are the two halves of one flat ring."""
    out = list(shapes)
    lines = sorted((s for s in shapes if s.kind in ("line", "arrow") and s.size > 40),
                   key=lambda s: -s.size)
    for i, s in enumerate(lines):
        for t in lines[i + 1:]:
            if not (any(s is o for o in out) and any(t is o for o in out)) or \
                    t.size < 0.4 * s.size:
                continue
            a, b = np.array(s.ends)
            way = (b - a) / max(np.hypot(*(b - a)), 1e-9)
            c, d = np.array(t.ends) - a
            along = sorted((float(c @ way), float(d @ way)))
            aside = abs(c[0] * way[1] - c[1] * way[0]), abs(d[0] * way[1] - d[1] * way[0])
            if max(aside) > 0.3 * s.size or along[0] < -0.35 * s.size or \
                    along[1] > 1.35 * s.size or along[1] - along[0] < 0.9 * t.size:
                continue
            ring = ring_of(Mark("other", *_both(s, t), 0.5))
            if ring is not None:
                out = [m for m in out if m is not s and m is not t] + [ring]
    return out


def _capped(shapes: list[Mark], under: np.ndarray, most: float) -> list[Mark]:
    """A shaft that runs along a printed wall loses a piece, and its head then lies alone. Ahead of
    the shaft, square across its way and beyond a line of the print, it is the head of it."""
    out = list(shapes)
    for s in [s for s in shapes if s.kind == "line" and len(s.ends) == 2]:
        a, b = np.array(s.ends, float)
        long = float(np.hypot(*(b - a)))
        if long < 20:
            continue
        found = []
        for start, end in ((a, b), (b, a)):
            way = (end - start) / long
            side = np.array([-way[1], way[0]])
            for t in out:
                if t is s or t.kind != "other" and (t.kind != "line" or t.sure > 0.5):
                    continue
                y, x = np.nonzero(t.ink)
                p = np.column_stack([x + t.box[0], y + t.box[1]]) - end
                along, aside = p @ way, p @ side
                gap, wide = float(along.min()), float(np.ptp(aside))
                if not 0 < gap <= min(most, 0.7 * long) or not 0.1 * long < wide < 0.7 * long or \
                        abs(aside.max() + aside.min()) > 0.5 * wide:
                    continue
                q = np.round(end + way * gap * np.linspace(0, 1, 15)[:, None]).astype(int)
                q = q.clip(0, np.array(under.shape[::-1]) - 1)
                if gap > 6 and under[q[:, 1], q[:, 0]].mean() < 0.3:
                    continue  # nothing of the print lies between them
                one = shape_of(*_both(s, t))
                # The tip has to come out at the head's end.
                if one.kind == "arrow" and one.sure > 0.5 and \
                        (np.array(one.ends[1]) - end) @ way > gap:
                    found.append((gap, t, one))
        if found:
            _, t, one = min(found, key=lambda f: f[0])
            out = [m for m in out if m is not s and m is not t] + [one]
    return out


def lengthened(shapes: list[Mark], under: np.ndarray, most: float) -> list[Mark]:
    """Pieces of one straight stroke that the print cut in two are one stroke again. ``under``:
    the lines of the print. ``most``: the widest gap, in pixels."""
    out, apart = _halves(shapes), set()  # strokes that were tried and are two
    while True:
        lines = [s for s in out if s.kind in ("line", "arrow") and len(s.ends) == 2]
        best = None
        for i, s in enumerate(lines):
            a, b = np.array(s.ends)
            long = float(np.hypot(*(b - a)))
            if long < 12:
                continue
            way = (b - a) / long
            for t in lines[:i] + lines[i + 1:]:
                if t.kind == "arrow" and s.kind == "arrow" or (id(s), id(t)) in apart:
                    continue
                c, d = np.array(t.ends)
                other = float(np.hypot(*(d - c)))
                # t goes on where s ends. An arrow goes on from its tail only.
                for near, far in ((c, d), (d, c)) if t.kind == "line" else ((c, d),):
                    for start, end in ((a, b), (b, a)) if s.kind == "line" else ((b, a),):
                        gap = float(np.hypot(*(near - end)))
                        v = (end - start) / long
                        if other < 12 or gap > min(most, 0.7 * (long + other)) or \
                                (near - end) @ v < -3 or (far - near) @ v < 0.975 * other:
                            continue
                        side = np.array([-way[1], way[0]])
                        if max(abs((near - end) @ side), abs((far - end) @ side)) > \
                                3 + 0.05 * (long + other + gap):
                            continue
                        p = np.round(end + (near - end) * np.linspace(0, 1, 15)[:, None]).astype(
                            int)
                        p = p.clip(0, np.array(under.shape[::-1]) - 1)
                        if gap > 6 and under[p[:, 1], p[:, 0]].mean() < 0.3:
                            continue  # nothing of the print lies between them
                        if best is None or gap < best[0]:
                            best = gap, s, t
        if best is None:
            return _capped(out, under, most)
        _, s, t = best
        one = shape_of(*_both(s, t))
        if one.kind not in ("line", "arrow"):
            apart |= {(id(s), id(t)), (id(t), id(s))}
            continue
        out = [m for m in out if m is not s and m is not t] + [one]


def _joined(small: np.ndarray) -> np.ndarray:
    """Bridges the gaps where the pen ran under a printed line."""
    small = small.copy()
    for _ in range(12):
        n, label = cv2.connectedComponents(small, connectivity=8)
        if n <= 2:
            break
        sizes = np.bincount(label.ravel())[1:]
        big = int(sizes.argmax()) + 1
        a = np.argwhere(label == big)
        b = np.argwhere((label != big) & (small > 0))
        a, b = a[:: max(1, len(a) // 1500)], b[:: max(1, len(b) // 1500)]
        far = np.abs(a[:, None] - b[None]).max(2)
        i, j = np.unravel_index(far.argmin(), far.shape)
        cv2.line(small, a[i][::-1].tolist(), b[j][::-1].tolist(), 1, 2)
    return small


def _tail(p, arrow) -> bool:
    """The first half of an arrow is one plain stroke."""
    d = arrow[1] - arrow[0]
    t = (p - arrow[0]) @ d / max(d @ d, 1e-9)
    off = np.abs((p - arrow[0]) @ np.array([-d[1], d[0]])) / max(np.hypot(*d), 1e-9)
    first = t < 0.5
    return bool(first.any() and np.percentile(off[first], 90) < 0.16 * np.hypot(*d))


def _loop(small, bone, tips, size) -> tuple[np.ndarray, float] | None:
    """The outline of a loop, also when its ends do not meet or run past each other."""
    shut = bone.copy()
    if 2 <= len(tips) <= 4:
        far = np.hypot(*(tips[:, None] - tips[None]).transpose(2, 0, 1))
        i, j = np.unravel_index(np.argmax(far), far.shape)
        pairs = [(i, j)] if len(tips) == 2 else [
            (m, n) for m in range(len(tips)) for n in range(m)]
        m, n = min(pairs, key=lambda q: far[q])
        if far[m, n] < 0.33 * size:
            cv2.line(shut, tips[m].astype(int).tolist(), tips[n].astype(int).tolist(), 1, 1)
    shut = cv2.dilate(shut, np.ones((2, 2), np.uint8))
    n, label, stats, _ = cv2.connectedComponentsWithStats(1 - shut, connectivity=4)
    hull = cv2.convexHull(np.argwhere(bone)[:, ::-1].astype(np.int32))
    whole = max(cv2.contourArea(hull), 1)
    holes = [i for i in range(1, n) if stats[i, 0] > 0 and stats[i, 1] > 0]
    if not holes:
        return None
    hole = max(holes, key=lambda i: stats[i, cv2.CC_STAT_AREA])
    best = float(stats[hole, cv2.CC_STAT_AREA])
    if best < 0.55 * whole:
        return None
    inner = (label == hole).astype(np.uint8)
    (ring, *_), _ = cv2.findContours(inner, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return cv2.convexHull(ring)[:, 0].astype(float), min(1.0, best / whole + 0.15)


def _cross(p, tips, size, half) -> float:
    """How sure it is that these are two strokes across each other."""
    if len(tips) < 3:
        return 0.0
    near = 0.055 * size + 1 + 0.5 * half  # thick strokes run together where they meet
    far = tips[np.argsort(-np.hypot(*(tips - p.mean(0)).T))][:7]
    pairs = [(np.hypot(*(a - b)), a, b) for i, a in enumerate(far) for b in far[:i]]
    pairs = [q for q in pairs if q[0] > 0.45 * size and _filled(p, q[1], q[2], near) > 0.85]
    best = 0.0
    for i, (la, a, b) in enumerate(pairs):
        for lc, c, d in pairs[:i]:
            u, v = (b - a) / la, (d - c) / lc
            sine = abs(u[0] * v[1] - u[1] * v[0])
            if sine < 0.5 or min(la, lc) < 0.45 * max(la, lc):
                continue
            t, s = np.linalg.solve(np.column_stack([b - a, c - d]), c - a)
            if not (0.22 < t < 0.78 and 0.22 < s < 0.78):
                continue
            covered = np.minimum(_on_line(p, a, b)[0], _on_line(p, c, d)[0]) < 1.3 * near
            best = max(best, float(covered.mean()))
    return best if best > 0.8 else 0.0


def _arrow(bone, p, tips, size) -> tuple[np.ndarray, np.ndarray, float] | None:
    """Tail, tip and how sure: a shaft with two barbs at one end."""
    if not 2 <= len(tips) <= 7:
        return None
    # The way through the stroke: the two points that lie furthest apart along it.
    start = tips[np.argmax(np.hypot(*(tips - p.mean(0)).T))]
    first = _walk(bone, start)
    if first is None:
        return None
    other = p[np.argmax(first[p[:, 1].astype(int), p[:, 0].astype(int)])]
    best = None
    for tail in (start, other):
        away = _walk(bone, tail)
        run = away[p[:, 1].astype(int), p[:, 0].astype(int)]
        reach = run[np.isfinite(run)].max()
        if reach < 0.5 * size:
            continue
        # At the head several branches lie at the same distance from the tail.
        steps = np.arange(0.3, 1.0, 0.04) * reach
        many = [_groups(p[np.abs(run - s) < 1.2]) for s in steps]
        ahead = [s for s, m in zip(steps, many) if m >= 2]
        body = np.mean([m == 1 for s, m in zip(steps, many) if s < 0.6 * reach])
        if not ahead or ahead[0] < 0.45 * reach or body < 0.8:
            # Barbs that point back: the head ends where the shaft ends.
            ends = tips[np.hypot(*(tips - tail).T) > 0.4 * size]
            if len(ends) < 2:
                continue
        barbs = tips[np.hypot(*(tips - tail).T) > 0.4 * size]
        if len(barbs) < 2:
            continue
        # The tip is where the barbs meet: furthest from the tail in a straight way.
        way = barbs.mean(0) - tail
        way = way / max(np.hypot(*way), 1e-9)
        close = p[np.min(np.hypot(*(p[:, None] - barbs[None]).transpose(2, 0, 1)), 1)
                  < 0.45 * size]
        tip = close[np.argmax((close - tail) @ way)]
        spread = np.hypot(*(barbs[:, None] - barbs[None]).transpose(2, 0, 1)).max()
        straight = np.hypot(*(tip - tail)) / reach
        if not 0.04 * size < spread < 0.75 * size or straight < 0.55:
            continue
        sure = min(1.0, 0.5 + 0.5 * straight - 0.1 * max(0, len(tips) - 4))
        if best is None or sure > best[2]:
            best = tail, tip, sure
    return best


def _groups(points: np.ndarray) -> int:
    """How many separate spots these few points make."""
    left, n = list(points), 0
    while left:
        spot = [left.pop()]
        while spot:
            q = spot.pop()
            close = [r for r in left if np.abs(r - q).max() <= 2]
            left = [r for r in left if np.abs(r - q).max() > 2]
            spot += close
        n += 1
    return n


def _walk(bone: np.ndarray, start: np.ndarray) -> np.ndarray | None:
    """How far every point of the stroke is from this one, along the ink."""
    far = np.full(bone.shape, np.inf)
    edge = np.zeros(bone.shape, bool)
    x, y = start.astype(int)
    if not bone[y, x]:
        return None
    edge[y, x], far[y, x], step = True, 0, 0
    while edge.any():
        step += 1
        ahead = cv2.dilate(edge.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        edge = ahead & (bone > 0) & ~np.isfinite(far)
        far[edge] = step
    return far
