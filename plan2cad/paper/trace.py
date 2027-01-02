"""From the model's picture of walls and openings to straight walls with exact positions.

Positions are pixels of the straightened sheet, x to the right and y up. A wall is a band:
``at`` is its centre line across, ``lo`` and ``hi`` its ends along. Averaging over the whole
length of a wall places it far more finely than one pixel.
"""

import math
from dataclasses import dataclass, field

import cv2
import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box

WALL, DOOR, WINDOW, SWING = range(4)
# The practice answers colour the pixels on both edges, so everything looks this much wider.
EDGE = 0.9
DIRECTIONS = 14  # tried for walls that are neither level nor upright
FLAT = 2.5  # degrees; what is turned less is taken for level


@dataclass
class Hole:
    kind: str  # "door" | "double" | "sliding" | "window"
    lo: float
    hi: float
    side: int = 1  # towards larger (+1) or smaller (-1) values across the wall
    hinge: int = -1  # -1: hangs at lo, 1: at hi
    sure: float = 1.0


@dataclass
class Band:
    across: bool  # True for a wall running left to right
    at: float
    thick: float
    lo: float
    hi: float
    ends: list = field(default_factory=lambda: [None, None])  # walls it runs into
    holes: list = field(default_factory=list)
    exact: float | None = None  # centre line in mm, once known
    solid: float | None = None  # thickness in mm

    def rect(self, lo=None, hi=None, extra=0.0):
        lo, hi = self.lo if lo is None else lo, self.hi if hi is None else hi
        a, b = self.at - self.thick / 2 - extra, self.at + self.thick / 2 + extra
        return box(lo, a, hi, b) if self.across else box(a, lo, b, hi)

    def point(self, along: float, over: float = 0.0):
        return (along, self.at + over) if self.across else (self.at + over, along)


@dataclass
class Slant:
    """A wall that is neither level nor upright. Its openings are measured from ``a``."""

    a: tuple
    b: tuple
    thick: float
    holes: list = field(default_factory=list)

    @property
    def long(self) -> float:
        return math.dist(self.a, self.b)

    def point(self, along: float, over: float = 0.0):
        dx, dy = ((q - p) / self.long for p, q in zip(self.a, self.b))
        return self.a[0] + dx * along - dy * over, self.a[1] + dy * along + dx * over

    def rect(self):
        return LineString([self.a, self.b]).buffer(self.thick / 2, cap_style="flat")


def wall_width(solid: np.ndarray) -> float:
    """Usual wall thickness in pixels."""
    far = cv2.distanceTransform(solid, cv2.DIST_L2, 5)
    ridge = (far >= cv2.dilate(far, np.ones((3, 3)))) & (far > 1)
    return float(np.median(far[ridge])) * 2 if ridge.any() else 0.0


def trace(parts: np.ndarray) -> tuple[list[Band], list[Slant]]:
    """``parts`` holds the four probabilities, first row at the top of the sheet."""
    parts = parts[:, ::-1]  # y up from here on
    body = parts[[WALL, DOOR, WINDOW]].max(0)
    every = (body > 0.5).astype(np.uint8)
    solid = _without_specks(every)
    usual = wall_width(solid)
    if usual < 1.5:
        return [], []
    far = cv2.distanceTransform(solid, cv2.DIST_L2, 5)
    thickest = 2 * float(np.percentile(far[far > usual * 0.4], 97)) if (far > 1).any() else usual
    reach = int(max(2.4 * usual, 1.5 * thickest)) | 1

    # In a building that is turned on its sheet the turned walls come first, as short pieces of
    # them look like level walls.
    slants, whole = [], solid
    if _is_turned(solid, reach):
        slants = _slants(solid, [], usual, reach, parts)
        solid = _without(solid, slants, usual)
        body = np.where(_without(np.ones_like(solid), slants, usual) > 0, body, 0)
    bands = []
    for across in (True, False):
        size = (reach, 1) if across else (1, reach)
        long_ = cv2.morphologyEx(solid, cv2.MORPH_OPEN, np.ones(size[::-1], np.uint8))
        bands += _bands(long_ if across else long_.T, body if across else body.T, across, usual)
    bands, doubtful = _true(_merge(bands, usual), solid)
    slants += _slants(solid, bands, usual, reach, parts)
    # Hardly turned at all: better a wall that is a little off than none.
    left = _without(whole, slants, usual)
    bands += [b for b in doubtful if _filled(b, left) >= 0.3]
    _connect(bands, usual)
    bands = [b for b in bands if b.hi - b.lo > 1.2 * usual or any(e is not None for e in b.ends)]
    for band in bands:
        band.holes = _holes(band, parts, usual)
        band.thick -= EDGE
        for hole in band.holes:
            hole.lo, hole.hi = hole.lo + EDGE / 2, hole.hi - EDGE / 2
        for end, sign in ((0, 1), (1, -1)):
            if band.ends[end] is None:
                if end:
                    band.hi += sign * EDGE / 2
                else:
                    band.lo += sign * EDGE / 2
    return bands, slants + _posts(every, parts[WALL], bands, slants, usual)


def _posts(solid, wall, bands, slants, usual: float) -> list[Slant]:
    """Columns that stand free, as under a building on stilts: solid blocks away from walls."""
    count, label, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    walls = [*(b.rect() for b in bands), *(s.rect() for s in slants)]
    if not walls:
        return []
    tree, out = shapely.STRtree(walls), []
    for n in range(1, count):
        x, y, w, h, area = stats[n]
        if min(w, h) < 0.75 * usual or max(w, h) > 9 * usual or area < 1.1 * usual**2:
            continue
        here = label[y:y + h, x:x + w] == n
        if wall[y:y + h, x:x + w][here].mean() < 0.85 or len(
                tree.query(box(x, y, x + w, y + h), predicate="intersects")):
            continue
        ys, xs = np.nonzero(here)
        (cx, cy), (long, wide), turn = cv2.minAreaRect(np.stack([xs, ys], 1).astype(np.float32))
        if long < wide:
            long, wide, turn = wide, long, turn + 90
        if area < 0.85 * (long + 1) * (wide + 1):
            continue  # a letter, a tap or a piece of furniture
        if _off(turn, 0) < FLAT or _off(turn, 90) < FLAT:
            turn = round(turn / 90) * 90
        half = (long + 1 - EDGE) / 2
        dx, dy = math.cos(math.radians(turn)) * half, math.sin(math.radians(turn)) * half
        cx, cy = cx + x + 0.5, cy + y + 0.5
        out.append(Slant((cx - dx, cy - dy), (cx + dx, cy + dy), wide + 1 - EDGE))
    return out


def _without_specks(solid: np.ndarray) -> np.ndarray:
    count, label, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    if count < 2:
        return solid
    size = np.maximum(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT])
    keep = size > 0.06 * size[1:].max()
    keep[0] = False
    return keep[label].astype(np.uint8)


def _bands(mask: np.ndarray, body: np.ndarray, across: bool, usual: float) -> list[Band]:
    """Bands running along the rows of ``mask``."""
    count, label, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=4)
    out = []
    for n in range(1, count):
        x, y, w, h = stats[n, :4]
        part = label[y:y + h, x:x + w] == n
        top = part.argmax(0).astype(float)
        bottom = h - part[::-1].argmax(0).astype(float)
        # Where a wall steps sideways or changes thickness, it becomes another band.
        start = 0
        cuts = []
        for i in range(1, w):
            ref_top = np.median(top[max(start, i - 25):i])
            ref_bottom = np.median(bottom[max(start, i - 25):i])
            ahead = slice(i, min(w, i + 5))
            if (abs(np.median(top[ahead]) - ref_top) > 0.45 * usual
                    or abs(np.median(bottom[ahead]) - ref_bottom) > 0.45 * usual):
                if i - start >= 3:
                    cuts.append((start, i))
                start = i
        cuts.append((start, w))
        for a, b in cuts:
            thick = float(np.median(bottom[a:b] - top[a:b]))
            if b - a < max(1.5 * usual, 1.2 * thick):
                continue
            middle = y + float(np.median((top[a:b] + bottom[a:b]) / 2))
            at, thick = _fine(body, x + a, x + b, middle, thick)
            lo, hi = _tips(body, x + a, x + b, at, thick)
            out.append(Band(across, at, thick, lo, hi))
    return out


def _fine(body, x0, x1, middle, thick) -> tuple[float, float]:
    """Centre and thickness from the average of all columns that show only this wall."""
    pad = 0.9 * thick + 2
    y0, y1 = max(0, int(middle - thick / 2 - pad)), int(middle + thick / 2 + pad) + 1
    strip = body[y0:y1, x0:x1]
    total = strip.sum(0)
    edge = np.maximum(strip[0], strip[-1])
    good = (edge < 0.3) & (total > 0.6 * thick) & (total < 1.4 * thick)
    if good.sum() < 5:
        return middle, thick
    rows = np.arange(y0, y0 + strip.shape[0]) + 0.5
    lines = strip[:, good]
    weight = lines.sum(0)
    return (float(np.median((lines * rows[:, None]).sum(0) / weight)), float(np.median(weight)))


def _tips(body, x0, x1, at, thick) -> tuple[float, float]:
    """Ends along the wall, to a fraction of a pixel."""
    a, b = int(at - thick * 0.3), max(int(at - thick * 0.3) + 1, int(at + thick * 0.3) + 1)
    line = body[a:b].mean(0)
    pad = 4
    left = slice(max(0, x0 - pad), x0 + pad)
    right = slice(x1 - pad, min(len(line), x1 + pad))
    lo = left.stop - float(line[left].sum())
    hi = right.start + float(line[right].sum())
    return lo, hi


def _merge(bands: list[Band], usual: float) -> list[Band]:
    """Join pieces of one wall that lie on one line and touch, or nearly so."""
    done = True
    while done:
        done = False
        for i, a in enumerate(bands):
            for j in range(i + 1, len(bands)):
                b = bands[j]
                if (a.across != b.across or abs(a.at - b.at) > 0.25 * usual
                        or abs(a.thick - b.thick) > 0.3 * usual):
                    continue
                if max(a.lo, b.lo) - min(a.hi, b.hi) > 0.6 * usual:
                    continue
                la, lb = a.hi - a.lo, b.hi - b.lo
                a.at = (a.at * la + b.at * lb) / (la + lb)
                a.thick = (a.thick * la + b.thick * lb) / (la + lb)
                a.lo, a.hi = min(a.lo, b.lo), max(a.hi, b.hi)
                bands.pop(j)
                done = True
                break
            if done:
                break
    return bands


def _connect(bands: list[Band], usual: float) -> None:
    """Let walls end on the centre line of the wall they meet."""
    for band in bands:
        for end in (0, 1):
            tip = band.hi if end else band.lo
            best = None
            for other in bands:
                if other.across == band.across:
                    continue
                gap = abs(other.at - tip)
                room = 0.5 * other.thick + 0.9 * usual
                if gap > room or not (other.lo - room < band.at < other.hi + room):
                    continue
                if best is None or gap < best[0]:
                    best = (gap, other)
            if best:
                band.ends[end] = best[1]
    for band in bands:
        for end, other in enumerate(band.ends):
            if other is not None:
                if end:
                    band.hi = other.at
                else:
                    band.lo = other.at


def _without(solid: np.ndarray, slants: list[Slant], usual: float) -> np.ndarray:
    left = solid.copy()
    for s in slants:
        shape = s.rect().buffer(0.35 * usual).exterior.coords
        cv2.fillPoly(left, [np.rint(np.array(shape) - 0.5).astype(np.int32)], 0)
    return left


def _true(bands: list[Band], solid: np.ndarray) -> tuple[list[Band], list[Band]]:
    """The bands, and apart from them those laid over a wall that runs at an angle to them."""
    out, doubtful = [], []
    for b in bands:
        (out if _filled(b, solid) >= 0.7 else doubtful).append(b)
    return out, doubtful


def _filled(band: Band, solid: np.ndarray) -> float:
    x0, y0, x1, y1 = (round(v) for v in band.rect(extra=-0.1 * band.thick).bounds)
    part = solid[max(0, y0):max(y1, y0 + 1), max(0, x0):max(x1, x0 + 1)]
    return float(part.mean()) if part.size else 0.0


def _slants(solid, bands, usual, reach, parts) -> list[Slant]:
    """Walls in other directions, one direction after the other. A round wall gives short pieces."""
    rest = solid.copy()
    for b in bands:
        x0, y0, x1, y1 = b.rect(extra=0.35 * usual).bounds
        rest[max(0, int(y0)):int(y1) + 1, max(0, int(x0)):int(x1) + 1] = 0
    out: list[Slant] = []
    h, w = rest.shape
    wide = int(math.hypot(h, w)) + 4
    done: list[float] = []
    for _ in range(DIRECTIONS):
        angle = _direction(rest, reach, done)
        if angle is None:
            break
        done.append(angle)
        turn = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
        turn[:, 2] += (wide - w) / 2, (wide - h) / 2
        level = cv2.warpAffine(rest * 255, turn, (wide, wide), flags=cv2.INTER_LINEAR)
        body = level.astype(np.float32) / 255
        long_ = cv2.morphologyEx((level > 127).astype(np.uint8), cv2.MORPH_OPEN,
                                 np.ones((1, reach), np.uint8))
        back = cv2.invertAffineTransform(turn)
        level_parts = None
        for band in _bands(long_, body, True, usual):
            if band.thick > 2.2 * usual or band.hi - band.lo < 2.0 * band.thick:
                continue
            if level_parts is None:
                level_parts = np.stack([cv2.warpAffine(p, turn, (wide, wide)) for p in parts])
            # Pixels are counted from their middle there and from their corner here.
            start, stop = band.lo - 0.35 * usual, band.hi + 0.35 * usual
            a, b = (tuple(float(v) + 0.5 for v in back @ (x - 0.5, band.at - 0.5, 1))
                    for x in (start, stop))
            holes = _holes(band, level_parts, usual)
            for hole in holes:
                hole.lo, hole.hi = hole.lo + EDGE / 2 - start, hole.hi - EDGE / 2 - start
            out.append(Slant(a, b, max(band.thick - EDGE, 1.0), holes))
            shape = LineString([a, b]).buffer(band.thick / 2 + 0.35 * usual, cap_style="flat")
            cv2.fillPoly(rest, [np.rint(np.array(shape.exterior.coords) - 0.5).astype(np.int32)],
                         0)
    return out + _short(rest, usual, reach)


def _short(rest: np.ndarray, usual: float, reach: int) -> list[Slant]:
    """Pieces that stand alone, as the thick corner of a bay."""
    out = []
    count, label, stats, _ = cv2.connectedComponentsWithStats(rest, connectivity=8)
    for n in range(1, count):
        x, y, wide, high, area = stats[n]
        if area < reach * usual * 0.7:
            continue
        ys, xs = np.nonzero(label[y:y + high, x:x + wide] == n)
        (cx, cy), (w, h), turn = cv2.minAreaRect(np.stack([xs, ys], 1).astype(np.float32))
        if w < h:
            w, h, turn = h, w, turn + 90
        if w < 1.6 * h or h > 2.2 * usual or area < 0.6 * w * h:
            continue
        a = math.radians(turn)
        if min(abs(math.sin(a)), abs(math.cos(a))) < 0.12:
            continue
        dx, dy = math.cos(a) * (w / 2 + 0.5 * usual), math.sin(a) * (w / 2 + 0.5 * usual)
        cx, cy = cx + x + 0.5, cy + y + 0.5
        out.append(Slant((cx - dx, cy - dy), (cx + dx, cy + dy), h + 1))
    return out


def _off(a, b):
    """Degrees between two directions."""
    return np.abs((a - b + 90) % 180 - 90)


def _edges(solid: np.ndarray, reach: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Length and direction of the straight edges, and whether they are level or upright."""
    lines = cv2.HoughLinesP(cv2.Canny(solid * 255, 50, 150), 1, math.pi / 360,
                            max(8, reach // 2), minLineLength=reach, maxLineGap=3)
    d = np.zeros((0, 4)) if lines is None else lines.reshape(-1, 4).astype(float)
    dx, dy = d[:, 2] - d[:, 0], d[:, 3] - d[:, 1]
    angle = np.degrees(np.arctan2(dy, dx)) % 180
    return np.hypot(dx, dy), angle, np.minimum(_off(angle, 0), _off(angle, 90)) < FLAT


def _is_turned(solid: np.ndarray, reach: int) -> bool:
    long, _, level = _edges(solid, reach)
    return bool(long[~level].sum() > 1.5 * long[level].sum())


def _direction(rest: np.ndarray, reach: int, done: list[float]) -> float | None:
    """The direction in degrees in which most of what is left runs."""
    long, angle, level = _edges(rest, reach)
    good = ~level
    for one in done:
        good &= _off(angle, one) > 0.7
    if not good.any():
        return None
    long, angle = long[good], angle[good]
    best = angle[np.argmax([(long * (_off(angle, a) <= 1)).sum() for a in angle])]
    near = _off(angle, best) <= 1
    return float(best + np.average((angle[near] - best + 90) % 180 - 90, weights=long[near])) % 180


# --------------------------------------------------------------------------- #
# Doors and windows
# --------------------------------------------------------------------------- #


def _holes(band: Band, parts: np.ndarray, usual: float) -> list[Hole]:
    view = parts if band.across else parts.transpose(0, 2, 1)
    half = max(1.0, band.thick * 0.3)
    a, b = max(0, int(round(band.at - half))), int(round(band.at + half)) + 1
    lo, hi = max(0, int(band.lo)), int(band.hi) + 1
    rows = view[:, a:b, lo:hi].mean(1)
    out = []
    for kind, name in ((DOOR, "door"), (WINDOW, "window")):
        on = np.concatenate([[False], rows[kind] > np.maximum(rows[WALL], 0.4), [False]])
        starts = np.flatnonzero(~on[:-1] & on[1:])
        stops = np.flatnonzero(on[:-1] & ~on[1:])
        runs = []
        for s, e in zip(starts, stops):
            if runs and s - runs[-1][1] < 0.5 * usual:
                runs[-1][1] = e
            else:
                runs.append([s, e])
        for s, e in runs:
            if e - s < 1.6 * usual:
                continue
            row = rows[kind]
            left, right = slice(max(0, s - 3), s + 3), slice(e - 3, min(len(row), e + 3))
            hole = Hole(name, lo + left.stop - float(row[left].sum()),
                        lo + right.start + float(row[right].sum()),
                        sure=float(row[s:e].mean()))
            out.append(hole)
    out = _apart(out)
    for hole in out:
        if hole.kind == "door":
            _swing(hole, band, view[SWING])
    return out


def _apart(holes: list[Hole]) -> list[Hole]:
    """No two openings of a wall in the same place."""
    out: list[Hole] = []
    for hole in sorted(holes, key=lambda h: h.lo):
        if out and hole.lo < out[-1].hi:  # the same place read as both
            last = out[-1]
            if hole.hi <= last.hi:  # one lies within the other: the larger counts
                continue
            last.hi = hole.lo = (last.hi + hole.lo) / 2
        out.append(hole)
    return out


def _swing(hole: Hole, band: Band, swing: np.ndarray) -> None:
    """Which way the door opens: the quarter circle that covers the marked area best."""
    width = hole.hi - hole.lo
    pad = 4
    x0, x1 = int(hole.lo) - pad, int(hole.hi) + pad + 1
    y0, y1 = int(band.at - width * 1.2) - pad, int(band.at + width * 1.2) + pad + 1
    h, w = swing.shape
    area = np.zeros((y1 - y0, x1 - x0), np.float32)
    sx0, sx1, sy0, sy1 = max(0, x0), min(w, x1), max(0, y0), min(h, y1)
    area[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = swing[sy0:sy1, sx0:sx1]
    yy, xx = np.mgrid[y0:y1, x0:x1] + 0.5
    scores = []
    for side in (1, -1):
        over = (yy - band.at) * side
        for start in (band.thick / 2, 0.0, -band.thick / 2):
            v = over - start
            for kind, spots, r in (("door", (-1,), width), ("door", (1,), width),
                                   ("double", (-1, 1), width / 2)):
                shape = np.zeros_like(area, bool)
                for hinge in spots:
                    x = hole.lo if hinge < 0 else hole.hi
                    u = (xx - x) * -hinge
                    shape |= (u >= 0) & (v >= 0) & (u * u + v * v <= r * r)
                both = float(area[shape].sum())
                total = float(shape.sum() + area[~shape & (over > 0)].sum())
                scores.append((both / max(total, 1), kind, side, spots[0]))
    best = max(scores)
    if best[0] < 0.3:
        hole.kind = "sliding"
    else:
        _, hole.kind, hole.side, hole.hinge = best
    hole.sure = min(hole.sure, max(best[0], 0.5))


def only_plans(bands: list[Band], slants: list[Slant]) -> tuple[list[Band], list[Slant]]:
    """The walls of the plans alone, with no wall ending at one that was left out."""
    bands, slants = _chosen(bands, slants)
    left = {id(b) for b in bands}
    for band in bands:
        band.ends = [end if id(end) in left else None for end in band.ends]
    return bands, slants


def _chosen(bands: list[Band], slants: list[Slant]) -> tuple[list[Band], list[Slant]]:
    """Leave out sheet borders, scale bars and underlines that were read as walls.

    Walls that touch form a group. The richest group is a plan. A group around it that hangs
    together with nothing inside is a border; a loose stroke well outside is not a wall.
    """
    bands = [b for b in bands if b.hi - b.lo > 0.5]  # joining may leave one without length
    pieces = [*bands, *slants]
    if len(pieces) < 5:
        return bands, slants
    usual = float(np.median([p.thick for p in pieces]))
    shapes = [p.rect().buffer(0.6 * usual) for p in pieces]
    group = list(range(len(pieces)))

    def head(n):
        while group[n] != n:
            n = group[n]
        return n

    for i, a in enumerate(shapes):
        for j in range(i):
            if head(i) != head(j) and a.intersects(shapes[j]):
                group[head(i)] = head(j)
    groups: dict[int, list[int]] = {}
    for n in range(len(pieces)):
        groups.setdefault(head(n), []).append(n)

    def frame(members):
        edges = np.array([shapes[n].bounds for n in members])
        return box(*edges[:, :2].min(0), *edges[:, 2:].max(0))

    frames = {g: frame(m) for g, m in groups.items()}
    main = max(groups, key=lambda g: (len(groups[g]), frames[g].area))
    plan = frames[main]
    size = max(plan.bounds[2] - plan.bounds[0], plan.bounds[3] - plan.bounds[1])
    inside = {g for g in groups if g == main or not frames[g].buffer(-usual).contains(plan)}

    def another_plan(g):
        """A second plan has a door, a window or a closed room; the corner of the paper has not."""
        members = groups[g]
        if len(members) < 4 or len(members) >= 10:
            return len(members) >= 10
        if any(n < len(bands) and bands[n].holes for n in members):
            return True
        whole = shapely.union_all([shapes[n] for n in members])
        return any(part.interiors for part in getattr(whole, "geoms", [whole]))

    kept = {g for g in inside if g == main or another_plan(g)}
    grown = True
    while grown:  # small groups count when they stand in or right beside a plan
        near = {g for g in inside - kept
                if any(frames[g].distance(frames[k]) < 0.03 * size for k in kept)}
        kept |= near
        grown = bool(near)
    # Columns of an open ground floor stand alone and further off, but never only one or two.
    posts = {g for g in inside if len(groups[g]) == 1 and _stubby(pieces[groups[g][0]], usual)
             and any(frames[g].distance(frames[k]) < 0.35 * size for k in kept)}
    if len(posts) >= 3:
        kept |= posts
    keep = {n for g in kept for n in groups[g]}
    return ([b for n, b in enumerate(bands) if n in keep],
            [s for n, s in enumerate(slants, len(bands)) if n in keep])


def _stubby(piece: Band | Slant, usual: float) -> bool:
    long = piece.hi - piece.lo if isinstance(piece, Band) else piece.long
    return not piece.holes and piece.thick >= 0.8 * usual and long <= 5 * piece.thick


def outline(bands: list[Band], slants: list[Slant]) -> Polygon:
    """All walls as one shape, corners filled, openings not cut."""
    pieces = [s.rect() for s in slants]
    for b in bands:
        lo = b.lo - (b.ends[0].thick / 2 if b.ends[0] else 0)
        hi = b.hi + (b.ends[1].thick / 2 if b.ends[1] else 0)
        pieces.append(b.rect(lo, hi))
    return shapely.union_all(pieces)


def near(p, q) -> float:
    return Point(p).distance(Point(q))
