"""Lay a marked print, photo or scan over the plan that is open.

The plan is known exactly, so the sheet does not have to be read: its long lines are matched with
the lines of the plan at every size and in all four turns, and then the whole sheet is bent on to
them. What comes out says how far off it still is and how much of the plan was found again.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import cv2
import numpy as np

from ..model import TEXT, WALL, DrawingError, Item
from ..paper import clean, sheet

SIZE = 1500  # pixels of the longer side of the sheet while matching
SMALL = 330  # the same for the first search
LEAST = 0.72  # of the plan has to be found again, more than by chance
NONE = 0.5  # below this it is the wrong place more often than not
APART = 1.12  # the best place has to be this much better than any other


@dataclass
class Placed:
    matrix: np.ndarray  # from pixels of the picture to the units of the drawing (3 x 3)
    found: float  # share of the plan's lines that lie on ink
    sure: bool
    size: float  # units of the drawing for one pixel, in the middle
    other: float = 0.0  # how well the next best place fits against this one


class Drawn:
    """The lines of the plan, ready to be drawn at any size."""

    def __init__(self, items: list[Item]):
        segments, walls = [], []
        for i in items:
            if i.kind == "text" or i.outline and i.layer == TEXT:
                continue
            for a, b in i.segments():
                segments.append((*a, *b))
                walls.append(i.layer == WALL)
        self.lines = np.array(segments, float).reshape(-1, 4)
        self.walls = np.array(walls, bool)
        self.long = np.hypot(self.lines[:, 2] - self.lines[:, 0],
                             self.lines[:, 3] - self.lines[:, 1])
        self.texts = [i for i in items if i.kind == "text" and i.text.strip()]
        use = self.lines[self.walls] if self.walls.sum() > 8 else self.lines
        if not len(use):
            raise ValueError("no lines")
        self.box = np.array([*use.reshape(-1, 2).min(0), *use.reshape(-1, 2).max(0)])

    def points(self, step: float, walls: bool = False) -> tuple[np.ndarray, np.ndarray]:
        """Points along the lines and the direction across each."""
        use = self.lines[self.walls] if walls and self.walls.sum() > 8 else self.lines
        long = np.hypot(use[:, 2] - use[:, 0], use[:, 3] - use[:, 1])
        n = np.maximum(1, np.round(long / step)).astype(int)
        which = np.repeat(np.arange(len(use)), n)
        t = (np.concatenate([np.arange(k) for k in n]) + 0.5) / n[which]
        a, b = use[which, :2], use[which, 2:]
        d = (b - a) / np.maximum(long[which], 1e-9)[:, None]
        return a + (b - a) * t[:, None], np.stack([-d[:, 1], d[:, 0]], 1)


def ink_of(gray: np.ndarray) -> np.ndarray:
    """0 to 255, how dark a pixel is against the paper around it."""
    return 255 - clean.flatten(gray)


def _strokes(ink: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The long upright and the long level strokes, 0 or 1."""
    dark = (ink > 90).astype(np.uint8)
    n = max(15, round(0.02 * max(ink.shape)))
    up = cv2.morphologyEx(cv2.dilate(dark, np.ones((1, 3), np.uint8)), cv2.MORPH_OPEN,
                          np.ones((n, 1), np.uint8))
    flat = cv2.morphologyEx(cv2.dilate(dark, np.ones((3, 1), np.uint8)), cv2.MORPH_OPEN,
                            np.ones((1, n), np.uint8))
    return up, flat


def _coarse(ink: np.ndarray, drawn: Drawn, small_: int) -> list[tuple[float, int, np.ndarray]]:
    """The likely places as (score, quarter turns, matrix from the plan to the turned picture).

    For every size and turn the plan is slid over a small copy of the sheet at once. The score is
    the share of the plan's lines that lie on strokes, less what a busy sheet gives by chance."""
    k = small_ / max(ink.shape)
    size = tuple(max(8, round(v * k)) for v in ink.shape)
    wide = drawn.box[2:] - drawn.box[:2]
    n = cv2.getOptimalDFTSize(round(1.5 * small_))
    turned = []
    for turn in range(4):
        picture = np.rot90(ink, -turn)
        hh, ww = size if turn % 2 == 0 else size[::-1]
        pair = []
        for s in _strokes(picture):
            low = cv2.resize(s.astype(np.float32), (ww, hh), interpolation=cv2.INTER_AREA)
            low = np.minimum(1, 4 * cv2.GaussianBlur(low, (0, 0), 0.9))
            whole = np.zeros((n, n), np.float32)
            whole[:hh, :ww] = low
            total = cv2.integral(whole).astype(np.float32)
            pair.append((cv2.dft(whole), total))
        turned.append((hh, ww, pair))
    way = drawn.lines[:, 2:] - drawn.lines[:, :2]
    use = drawn.long > 0.015 * wide.max()
    ups = drawn.lines[use & (np.abs(way[:, 0]) < 0.02 * drawn.long)]
    flats = drawn.lines[use & (np.abs(way[:, 1]) < 0.02 * drawn.long)]
    top = (1.15 if small_ == SMALL else 0.5) * max(size) / wide.max()

    def at(scale):
        found = []
        w, h = (np.ceil(wide * scale).astype(int) + 1).tolist()
        if max(w, h) >= n or max(w, h) < 40:
            return found
        kernels = []
        for lines in (ups, flats):
            small = np.zeros((n, n), np.float32)
            p = lines.reshape(-1, 2, 2)
            p = np.stack([(p[..., 0] - drawn.box[0]) * scale, (drawn.box[3] - p[..., 1]) * scale],
                         -1)
            for a, b in np.round(np.clip(p, -50, n + 50) * 8).astype(int):
                cv2.line(small, a.tolist(), b.tolist(), 1, 1, cv2.LINE_8, 3)
            small[h + 1:] = 0
            small[:, w + 1:] = 0
            kernels.append((float(small.sum()), cv2.dft(small)))
        both = kernels[0][0] + kernels[1][0]
        if both < 30:
            return found
        y = np.arange(n)
        y0, y1 = np.where(y > n - h, 0, y), np.where(y > n - h, y - n + h, np.minimum(y + h, n))
        x0, x1 = np.where(y > n - w, 0, y), np.where(y > n - w, y - n + w, np.minimum(y + w, n))
        for turn, (hh, ww, pair) in enumerate(turned):
            if min(w, 1.15 * ww) < 0.75 * w or min(h, 1.15 * hh) < 0.75 * h:
                continue
            score, waves = np.zeros((n, n), np.float32), 0
            for (f, total), (much, kernel) in zip(pair, kernels):
                if not much:
                    continue
                waves = waves + cv2.mulSpectrums(f, kernel, 0, conjB=True)
                rows = total[y1] - total[y0]
                score -= (rows[:, x1] - rows[:, x0]) * (much / (w * h))
            score = (score + cv2.idft(waves, flags=cv2.DFT_SCALE | cv2.DFT_REAL_OUTPUT)) / both
            for _ in range(2):
                _, best, _, (x, y) = cv2.minMaxLoc(score)
                found.append((best, turn, scale, x if x < n - w else x - n,
                              y if y < n - h else y - n))
                cv2.circle(score, (x, y), 6, -1, -1)
        return found

    steps = top * 0.985 ** np.arange(125 if small_ == SMALL else 85)
    with ThreadPoolExecutor(4) as pool:
        found = sorted((f for fs in pool.map(at, steps) for f in fs),
                       reverse=True)
    out = []
    for best, turn, scale, x, y in found:
        m = np.array([[scale, 0, x - scale * drawn.box[0]],
                      [0, -scale, y + scale * drawn.box[3]], [0, 0, 1]])
        m[:2] /= k
        ends = _bend(drawn.box.reshape(2, 2), m)
        if all(t != turn or np.abs(ends - e).max() > 0.02 * max(ink.shape) for _, t, _, e in out):
            out.append((best, turn, m, ends))
        if len(out) >= 8:
            break
    return [o[:3] for o in out]


def _bend(points: np.ndarray, m: np.ndarray) -> np.ndarray:
    p = points @ m[:, :2].T + m[:, 2]
    return p[:, :2] / p[:, 2:]


def _patches(ink: np.ndarray, drawn: Drawn, m: np.ndarray, reach: int, cells: int) -> np.ndarray:
    """Moves whole patches of the plan until they fit. A patch with corners fits in one place only,
    where a single line would also fit on the line beside it."""
    ends = np.array([drawn.box[[i, j]] for i in (0, 2) for j in (1, 3)])
    at = _bend(ends, m)
    long = np.ptp(at, axis=0).max()
    if not 60 < long < 20 * max(ink.shape):
        return m
    k = min(1.0, 1100 / long)
    size = [round(v * k) + 1 for v in ink.shape[::-1]]
    small = cv2.resize(ink, size, interpolation=cv2.INTER_AREA) if k < 1 else ink
    small = cv2.GaussianBlur(np.minimum(small, 200).astype(np.float32), (0, 0), 1.0)
    to = np.diag([k, k, 1.0]) @ m
    plan = np.zeros(small.shape, np.uint8)
    p = _bend(drawn.lines.reshape(-1, 2), to).reshape(-1, 2, 2)
    p = p[(np.abs(p) < 1e5).all((1, 2))]
    cv2.polylines(plan, list(np.round(p * 8).astype(np.int32)), False, 200, 1, cv2.LINE_AA, 3)
    plan = cv2.GaussianBlur(plan.astype(np.float32), (0, 0), 1.0)
    low, high = (at * k).min(0), (at * k).max(0)
    step = (high - low).max() / cells
    half, reach = int(0.75 * step), max(4, round(reach * k))
    here, there = [], []
    h, w = small.shape
    for x in np.arange(low[0] + step / 2, high[0], step):
        for y in np.arange(low[1] + step / 2, high[1], step):
            x0, y0 = max(0, int(x) - half), max(0, int(y) - half)
            x1, y1 = min(w, int(x) + half), min(h, int(y) + half)
            if x1 - x0 < half or y1 - y0 < half:
                continue
            part = plan[y0:y1, x0:x1]
            if (part > 40).mean() < 0.01:
                continue
            a0, b0 = max(0, x0 - reach), max(0, y0 - reach)
            look = small[b0:min(h, y1 + reach), a0:min(w, x1 + reach)]
            fit = cv2.matchTemplate(look, part, cv2.TM_CCORR_NORMED)
            _, best, _, (u, v) = cv2.minMaxLoc(fit)
            if best < 0.45:
                continue
            # Nothing as good may lie anywhere else, also not along a line.
            other = fit.copy()
            other[max(0, v - 3):v + 4, max(0, u - 3):u + 4] = 0
            if other.max() > 0.93 * best:
                continue
            here.append(((x0 + x1) / 2, (y0 + y1) / 2))
            there.append((here[-1][0] + a0 + u - x0, here[-1][1] + b0 + v - y0))
    if len(here) < 6:
        return m
    here, there = np.array(here, np.float32), np.array(there, np.float32)
    move, good = cv2.findHomography(here, there, cv2.RANSAC, 2.5)
    if move is None or good.sum() < 6:
        return m
    back = np.linalg.inv(to) @ np.linalg.inv(move)
    spread = np.ptp(_bend(there[good.ravel() > 0], back), axis=0) / np.maximum(
        drawn.box[2:] - drawn.box[:2], 1e-9)
    if spread.min() < 0.35:  # all in one corner: says nothing of the rest
        return m
    return np.diag([1 / k, 1 / k, 1]) @ move @ to


def _settle(ink: np.ndarray, drawn: Drawn, m: np.ndarray, rounds=(14, 9, 6, 4, 3)
            ) -> np.ndarray:
    """Bends the sheet so that the plan's lines come to lie in the middle of its strokes."""
    unit = 1 / np.sqrt(abs(np.linalg.det(m[:2, :2])))
    p, n = drawn.points(6 * unit)
    if len(p) > 9000:
        keep = np.random.default_rng(0).choice(len(p), 9000, replace=False)
        p, n = p[keep], n[keep]
    middle, half = drawn.box.reshape(2, 2).mean(0), np.ptp(drawn.box.reshape(2, 2), 0).max() / 2
    q = (p - middle) / half
    to_unit = np.array([[half, 0, middle[0]], [0, half, middle[1]], [0, 0, 1]])
    m = m @ to_unit
    m = m / m[2, 2]
    smooth = cv2.GaussianBlur(ink, (0, 0), 0.8).astype(np.float32)
    for reach in rounds:
        for _ in range(8):
            at = _bend(q, m)
            ahead = _bend(q + n * 1e-3, m) - at
            across = ahead / np.maximum(np.hypot(*ahead.T), 1e-12)[:, None]
            # Look a few pixels to both sides for the stroke that belongs to this line.
            t = np.arange(-reach, reach + 1)
            x = (at[:, 0, None] + across[:, 0, None] * t).astype(np.float32)
            y = (at[:, 1, None] + across[:, 1, None] * t).astype(np.float32)
            look = cv2.remap(smooth, x, y, cv2.INTER_LINEAR, borderValue=0)
            weight = look * (look > 70) * np.exp(-0.5 * (t / (0.6 * reach)) ** 2)
            total = weight.sum(1)
            use = total > 100
            if use.sum() < 60:
                return m @ np.linalg.inv(to_unit)
            off = (weight * t).sum(1)[use] / total[use]
            a, c, u = q[use], across[use], at[use]
            bottom = a @ m[2, :2] + 1
            # How the place of each point across its line moves with the eight numbers of m.
            side = (c * u).sum(1)
            rows = np.column_stack([c[:, 0] * a[:, 0], c[:, 0] * a[:, 1], c[:, 0],
                                    c[:, 1] * a[:, 0], c[:, 1] * a[:, 1], c[:, 1],
                                    -side * a[:, 0], -side * a[:, 1]]) / bottom[:, None]
            spread = max(0.4, 1.5 * float(np.median(np.abs(off))))
            trust = 1 / (1 + (off / spread) ** 2)
            left = rows.T @ (rows * trust[:, None])
            hold = np.diag([1e-6] * 6 + [1e-6] * 2) * np.trace(left)
            step = np.linalg.solve(left + hold, rows.T @ (trust * off))
            m = m + np.append(step, 0).reshape(3, 3)
            if np.abs(rows @ step).max() < 0.05:
                break
    return m @ np.linalg.inv(to_unit)


def _score(ink: np.ndarray, drawn: Drawn, m: np.ndarray) -> float:
    """The share of the plan's walls that lie on a stroke, less what lies there by chance: what the
    same lines find a little to the side."""
    unit = 1 / np.sqrt(abs(np.linalg.det((m / m[2, 2])[:2, :2])))
    if not np.isfinite(unit):
        return 0.0
    p, n = drawn.points(max(5 * unit, 0.002 * np.ptp(drawn.box)), walls=True)
    wide = cv2.dilate(ink, np.ones((3, 3), np.uint8))

    def on(q):
        q = np.round(_bend(q, m)).astype(int)
        inside = (q >= 0).all(1) & (q < ink.shape[::-1]).all(1)
        out = np.zeros(len(q), bool)
        out[inside] = wide[q[inside, 1], q[inside, 0]] > 90
        return out

    hit = on(p).mean()
    aside = np.mean([on(p + n * v * unit).mean() for v in (-23, -17, 17, 23)])
    return float((hit - aside) / max(1 - aside, 0.2))


def _all(done: list, flat: np.ndarray, drawn: Drawn, small_: int) -> None:
    hh, ww = flat.shape
    for _, turn, m in _coarse(flat, drawn, small_):
        # From the picture as it was to the turned one.
        spin = [np.eye(3), np.array([[0, -1, hh - 1], [1, 0, 0], [0, 0, 1.0]]),
                np.array([[-1, 0, ww - 1], [0, -1, hh - 1], [0, 0, 1.0]]),
                np.array([[0, 1, 0], [-1, 0, ww - 1], [0, 0, 1.0]])][turn]
        m = np.linalg.inv(spin) @ m
        ways = [_settle(flat, drawn, m)]
        for reach, cells in ((30, 4), (16, 6)):
            m = _patches(flat, drawn, m, reach, cells)
        ways.append(_settle(flat, drawn, m, (6, 4, 3)))
        done += [(_score(flat, drawn, w), w) for w in ways]
    done.sort(key=lambda t: -t[0])


def _flattened(ink: np.ndarray, gray: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    """The sheet as seen from straight above, (matrix, ink) for each way to get there: by the
    corners of the paper where they are seen, and by the directions of the lines."""
    out = []
    quad = sheet.find_corners(gray)
    if quad is not None:
        q = np.asarray(quad, np.float32).reshape(4, 2)
        w = (np.hypot(*(q[1] - q[0])) + np.hypot(*(q[2] - q[3]))) / 2
        h = (np.hypot(*(q[3] - q[0])) + np.hypot(*(q[2] - q[1]))) / 2
        if min(w, h) > 0.3 * max(w, h):
            long, short = max(w, h), min(w, h)
            if abs(long / short / 2 ** 0.5 - 1) < 0.12:  # A0 to A4
                short = long / 2 ** 0.5
            fit = SIZE / long
            w, h = (long * fit, short * fit) if w > h else (short * fit, long * fit)
            m = cv2.getPerspectiveTransform(q, np.array([[0, 0], [w, 0], [w, h], [0, h]],
                                                        np.float32))
            flat = cv2.warpPerspective(ink, m, (round(w), round(h)), flags=cv2.INTER_AREA)
            edge = max(3, round(0.006 * long * fit))  # the edge of the paper is no line
            flat[:edge] = flat[-edge:] = flat[:, :edge] = flat[:, -edge:] = 0
            out.append((m, flat))
    level = sheet.level_matrix(ink)
    h, w = ink.shape
    corners = cv2.perspectiveTransform(np.array([[[0, 0], [w, 0], [w, h], [0, h]]], np.float32),
                                       level)[0]
    low, high = corners.min(0), corners.max(0)
    fit = min(1.0, SIZE / float((high - low).max()))
    level = np.array([[fit, 0, -low[0] * fit], [0, fit, -low[1] * fit], [0, 0, 1]]) @ level
    size = np.ceil((high - low) * fit).astype(int)
    out.append((level, cv2.warpPerspective(ink, level, size.tolist(), flags=cv2.INTER_AREA)))
    return out


def place(gray: np.ndarray, items: list[Item]) -> Placed | None:
    """Where this picture lies on the plan. None if nothing of the plan is found in it."""
    drawn = Drawn(items)
    k = min(1.0, 2200 / max(gray.shape))
    small = cv2.resize(gray, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else gray
    ink = ink_of(small)
    done, level, hh, ww = [], np.eye(3), 1, 1
    seen = _flattened(ink, small)
    for small_, (way, flat) in ((s, f) for s in (SMALL, 2 * SMALL) for f in seen):
        # A small plan on a large sheet needs the finer search.
        now: list = []
        _all(now, flat, drawn, small_)
        if now and (not done or now[0][0] > done[0][0]):
            done, level, (hh, ww) = now, way, flat.shape
        if done and done[0][0] >= LEAST:
            break
    if not done or done[0][0] < 0.25:
        return None
    best, m = done[0]
    ends = np.array([drawn.box[[i, j]] for i in (0, 2) for j in (1, 3)])
    here = _bend(ends, m)
    other = max((s for s, o in done[1:] if np.abs(_bend(ends, o) - here).max() > 0.01 * max(
        hh, ww)), default=0.0)
    # On the whole picture once more, at its full size.
    whole = np.linalg.inv(np.diag([k, k, 1.0])) @ np.linalg.inv(level) @ m
    big = min(1.0, 3600 / max(gray.shape))
    fine = gray if big == 1 else cv2.resize(gray, None, fx=big, fy=big,
                                            interpolation=cv2.INTER_AREA)
    dark = ink_of(fine)
    grow = np.diag([big, big, 1.0])
    whole = grow @ whole
    ways = [_settle(dark, drawn, whole, (6, 4, 3)),
            _settle(dark, drawn, _patches(dark, drawn, whole, 12, 7), (6, 4, 3))]
    found, _, m = max((_score(dark, drawn, w), n, w) for n, w in enumerate(ways))
    if found < NONE:
        return None
    return _placed(gray, np.linalg.inv(grow) @ m, found,
                   found >= LEAST and best > APART * other, other / best)


def by_points(gray: np.ndarray, items: list[Item], picture: list, drawing: list) -> Placed:
    """Placed by hand: the same corners shown on the picture and on the plan, two or more. The
    lines round them then bring it to the pixel, if they agree with what was shown."""
    try:
        a, b = np.asarray(drawing, float), np.asarray(picture, float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise DrawingError("Show the same corners on the picture and the plan.") from exc
    if a.ndim != 2 or a.shape[1] != 2 or a.shape != b.shape or len(a) < 2 or not (
            np.isfinite(a).all() and np.isfinite(b).all()):
        raise DrawingError("Show at least two corners on the picture and the same on the plan.")
    apart = min(np.hypot(*(p - q)) for n, p in enumerate(b) for q in b[:n])
    if apart < 0.03 * max(gray.shape) or min(np.hypot(*(p - q)) for n, p in enumerate(a)
                                              for q in a[:n]) < 1e-6:
        raise DrawingError("These corners lie too close together. Take corners far apart.")
    if len(a) >= 4:
        m, _ = cv2.findHomography(a.astype(np.float64), b.astype(np.float64), 0)
    else:  # moved, turned and sized; the picture's y runs down
        right = b.ravel()  # u = p x + q y + c, v = q x - p y + d
        rows = [r for (x, y) in a for r in ([x, y, 1, 0], [-y, x, 0, 1])]
        p, q, c, d = np.linalg.lstsq(np.array(rows), right, rcond=None)[0]
        m = np.array([[p, q, c], [q, -p, d], [0, 0, 1]])
    if m is None or not np.isfinite(m).all() or abs(np.linalg.det(m)) < 1e-12:
        raise DrawingError("These corners do not fit together. Show them once more.")
    m = m / m[2, 2]
    if np.hypot(*(_bend(a, m) - b).T).max() > 0.03 * max(gray.shape):
        raise DrawingError("These corners do not fit together. Show them once more.")
    drawn, big = Drawn(items), min(1.0, 3600 / max(gray.shape))
    fine = gray if big == 1 else cv2.resize(gray, None, fx=big, fy=big,
                                            interpolation=cv2.INTER_AREA)
    dark, grow = ink_of(fine), np.diag([big, big, 1.0])
    start = grow @ m
    ways = [start]
    reach = round(0.02 * max(dark.shape))
    for steps in (((1, 4),), ((2, 4), (1, 5)), ((3, 3), (1.5, 4), (0.7, 6)), ((1, 6), (0.5, 8))):
        one = start
        for r, cells in (*steps, (0, 7)):
            one = _patches(dark, drawn, one, max(14, round(r * reach)), cells)
        ways.append(_settle(dark, drawn, one, (6, 4, 3)))
    near = [w for w in ways if np.hypot(*(_bend(a, w) - _bend(a, start)).T).max()
            < 0.05 * max(dark.shape)]
    found, _, m = max((_score(dark, drawn, w), -n, w) for n, w in enumerate(near))
    return _placed(gray, np.linalg.inv(grow) @ m, found, found >= NONE, 0.0)


def _placed(gray, m, found, sure, other) -> Placed:
    back = np.linalg.inv(m)
    back /= back[2, 2]
    c = np.array([[gray.shape[1] / 2, gray.shape[0] / 2]])
    one = float(np.hypot(*(_bend(c + [1, 0], back) - _bend(c, back))[0]))
    return Placed(back, found, sure, one, other)


def to_drawing(p: np.ndarray, placed: Placed) -> np.ndarray:
    return _bend(np.asarray(p, float).reshape(-1, 2), placed.matrix)


def to_picture(p: np.ndarray, placed: Placed) -> np.ndarray:
    m = np.linalg.inv(placed.matrix)
    return _bend(np.asarray(p, float).reshape(-1, 2), m)


_COLOUR = re.compile(r"\|([\d.]+),([\d.]+),([\d.]+)\|")


def tinted(shape: tuple[int, int], items: list[Item], placed: Placed, wide: float) -> np.ndarray:
    """The hue (0 to 179) of the coloured lines of the print where they lie, 255 elsewhere."""
    out = np.full(shape, 255, np.uint8)
    m = np.linalg.inv(placed.matrix)
    hues: dict[str, int] = {}
    for i in items:
        for pen, fill in ((i.pen, False), (i.fill, True)):
            if not pen or i.kind == "text":
                continue
            if pen not in hues:
                c = _COLOUR.search(pen if "|" in pen else f"|{pen}|")
                rgb = [min(255, round(float(v) * 255)) for v in c.groups()] if c else [0, 0, 0]
                hue = cv2.cvtColor(np.uint8([[rgb]]), cv2.COLOR_RGB2HSV)[0, 0, 0]
                hues[pen] = int(hue) if max(rgb) - min(rgb) > 25 else 255
            if hues[pen] == 255:
                continue
            q = np.round(_bend(np.array(i.outline_points(), float), m) * 8)
            if len(q) and np.abs(q).max() < 2 ** 26:
                q = q.astype(np.int32)
                cv2.polylines(out, [q], i.closed, hues[pen], max(1, round(wide)), cv2.LINE_8, 3)
                if fill or i.filled:
                    cv2.fillPoly(out, [q], hues[pen], cv2.LINE_8, 3)
    return out


def printed(shape: tuple[int, int], items: list[Item], placed: Placed, wide: float) -> np.ndarray:
    """Where the print has its lines and its words, in pixels of the picture."""
    out = np.zeros(shape, np.uint8)
    m = np.linalg.inv(placed.matrix)
    thick = max(1, round(wide))
    for i in items:
        if i.kind == "text":
            if not i.text.strip():
                continue
            a = np.radians(i.rot)
            d, n = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
            o, pad = np.array(i.pts[0]), 0.25 * i.h
            ring = [o - d * pad - n * pad, o + d * (i.w + pad) - n * pad,
                    o + d * (i.w + pad) + n * (i.h + pad), o - d * pad + n * (i.h + pad)]
            if i.layer == TEXT or i.w:
                cv2.fillPoly(out, [np.round(_bend(np.array(ring), m)).astype(np.int32)], 2)
            continue
        q = np.round(_bend(np.array(i.outline_points(), float), m) * 8)
        if np.abs(q).max() < 2 ** 26:
            cv2.polylines(out, [q.astype(np.int32)], i.closed, 1, thick, cv2.LINE_8, 3)
    return out
