"""Make the traced walls exact with the sizes written on the sheet.

A picture gives every position to about a centimetre or two. The written sizes are exact, so
they are matched to the walls they belong to and the walls are moved to agree with them.
Sizes that cannot be made to agree are left out and reported, never averaged in.
"""

import math
from dataclasses import dataclass, field

import numpy as np

from . import words as writing
from .trace import Band

TRACE = False


@dataclass
class Size:
    """One written size. Positions are along its own axis, in pixels."""

    word: object
    options: list  # (text, mm) readings
    across: bool  # True when it measures left to right
    spans: list  # possible (start, end)
    level: float = 0.0  # position of the dimension line on the other axis
    room: bool = False
    text: str = ""
    value: float = 0.0
    span: tuple = ()
    ends: tuple = ()  # the walls or openings it reaches
    exact: tuple = ()  # the same ends in mm, once settled
    ok: bool = False


@dataclass
class Fit:
    scale: tuple | None  # mm per pixel, left-right and up-down
    agree: int
    of: int
    sizes: list[Size]
    maps: list = field(default_factory=list)  # per axis: (pixels, mm) known pairs
    fixed: int = 0  # wall positions settled by written sizes
    walls: int = 0
    openings: dict = field(default_factory=dict)  # (axis, pixel) of an opening's end: mm

    def mm(self, axis: int, value: float) -> float:
        px, mm = self.maps[axis]
        k = self.scale[axis]
        if value <= px[0]:
            return mm[0] + (value - px[0]) * k
        if value >= px[-1]:
            return mm[-1] + (value - px[-1]) * k
        return float(np.interp(value, px, mm))


# --------------------------------------------------------------------------- #
# Finding the dimension line of a written size
# --------------------------------------------------------------------------- #


def dimension_sizes(words, dark: np.ndarray) -> list[Size]:
    """``dark`` is the ink from 0 to 1, y up. Word positions are y up as well."""
    out = []
    feet = writing.uses_feet([w.text for w in words])
    for word in words:
        options = writing.sizes(word.text, feet)
        if not options:
            continue
        view = dark.T if word.upright else dark
        c, v = word.middle[::-1] if word.upright else word.middle
        for level, stops in _rows(view, c, v, word.wide, word.high):
            spans = _spans(stops, c, word.high)
            if spans:
                out.append(Size(word, options, not word.upright, spans, level))
                break
    return out


def _spans(stops, c, high) -> list[tuple]:
    left = sorted((s for s in stops if s < c), reverse=True)[:5]
    right = sorted(s for s in stops if s > c)[:5]
    return [(a, b) for a in left for b in right
            if abs((a + b) / 2 - c) <= 0.1 * (b - a) + 0.8 * high and b - a > 0.8 * high]


def _rows(view, c, v, wide, high):
    """Long thin lines beside the writing, nearest first, with the places they are crossed."""
    h, w = view.shape
    y0, y1 = max(0, int(v - 2.6 * high)), min(h, int(v + 2.6 * high) + 1)
    x0, x1 = max(0, int(c - 0.5 * w)), min(w, int(c + 0.5 * w) + 1)
    if y1 - y0 < 5 or x1 - x0 < 10:
        return
    strip = view[y0:y1, x0:x1]
    # A line may drift by a pixel over its length.
    thick = np.maximum(strip, np.maximum(np.roll(strip, 1, 0), np.roll(strip, -1, 0))) > 0.35
    middle = int(np.clip(c - x0, 0, x1 - x0 - 1))
    half = int(0.5 * wide + 0.4 * high)
    found = []
    for row in range(1, y1 - y0 - 1):
        off = row + y0 + 0.5 - v
        line = thick[row].copy()
        if abs(off) < 0.75 * high:  # the line stops for the writing in it
            line[max(0, middle - half):middle + half] = True
        run = _run(line, middle, gap=max(2, int(0.12 * high)))
        if run is None or run[1] - run[0] < 1.6 * high:
            continue
        if abs(off) < 0.75 * high and (middle - run[0] < half + 0.5 * high
                                       or run[1] - middle < half + 0.5 * high):
            continue
        found.append((run[1] - run[0], row, run))
    used = []
    for size, row, run in sorted(found, key=lambda f: -f[0]):
        if any(abs(row - r) < 0.35 * high for r, _, _ in used):
            continue
        if used and size < 0.4 * used[0][2]:
            continue
        used.append((row, run, size))
    for row, run, _ in sorted(used, key=lambda u: abs(u[0] + y0 - v))[:3]:
        yield _crossings(view, row + y0, run[0] + x0, run[1] + x0, v, c, wide, high)


def _run(line, middle, gap):
    """The stretch of ink through the middle, small gaps allowed."""
    if not line[max(0, middle - gap):middle + gap + 1].any():
        return None
    on = np.flatnonzero(line)
    breaks = np.flatnonzero(np.diff(on) > gap + 1)
    starts, stops = np.concatenate([[0], breaks + 1]), np.concatenate([breaks, [len(on) - 1]])
    for a, b in zip(starts, stops):
        if on[a] - gap <= middle <= on[b] + gap:
            return int(on[a]), int(on[b]) + 1
    return None


def _crossings(view, row, a, b, v, c, wide, high):
    """(level, positions) where something crosses the dimension line."""
    h, w = view.shape
    near = view[max(0, row - 2):row + 3, a:b].sum(1)
    level = max(0, row - 2) + 0.5 + float((near * np.arange(len(near))).sum() / max(near.sum(), 1))
    pad = int(0.6 * high)
    lo, hi = max(0, a - pad), min(w, b + pad)
    n = np.arange(lo, hi)
    reach = np.arange(max(2, int(0.14 * high)), max(4, int(0.42 * high)) + 1)

    def ray(slope, side):
        ys = np.clip(np.round(level - 0.5 + side * reach).astype(int), 0, h - 1)
        xs = np.clip(n[None] + np.round(slope * side * reach).astype(int)[:, None], 0, w - 1)
        return view[ys[:, None], xs].mean(0)

    up, down = ray(0, 1), ray(0, -1)
    beside = np.abs(n - c) < 0.5 * wide + 0.3 * high
    if v > level:  # letters are not crossings
        up = np.where(beside, 0, up)
    else:
        down = np.where(beside, 0, down)
    score = np.maximum(up, down)
    for slope in (1, -1):
        both = np.minimum(ray(slope, 1), ray(slope, -1))
        score = np.maximum(score, np.where(beside, 0, both))
    stops = []
    on = np.concatenate([[False], score > 0.5, [False]])
    for s, e in zip(np.flatnonzero(~on[:-1] & on[1:]), np.flatnonzero(on[:-1] & ~on[1:])):
        if e - s < 0.8 * high:
            part = score[s:e]
            stops.append(lo + 0.5 + float((part * np.arange(s, e)).sum() / part.sum()))
    merged = []
    for s in sorted(stops):
        if merged and s - merged[-1] < 0.12 * high:
            merged[-1] = (merged[-1] + s) / 2
        else:
            merged.append(s)
    for end in (a, b):
        if all(abs(end - s) > 0.5 * high for s in merged):
            merged.append(float(end))
    return level, merged


def room_sizes(words, bands: list[Band]) -> list[Size]:
    """Labels such as 3250 x 4100 inside a room, against the walls around them."""
    out = []
    feet = writing.uses_feet([w.text for w in words])
    for word in words:
        both = writing.pair(word.text, feet)
        if not both or word.upright:
            continue
        spans = [_around(bands, word.middle, axis) for axis in (0, 1)]
        if not all(spans):
            continue
        # Offices differ in which of the two comes first, so keep both ways open.
        straight = [Size(word, both[0], True, [spans[0]], room=True),
                    Size(word, both[1], False, [spans[1]], room=True)]
        turned = [Size(word, both[1], True, [spans[0]], room=True),
                  Size(word, both[0], False, [spans[1]], room=True)]
        out.append((straight, turned))
    return out


def _around(bands, at, axis) -> tuple | None:
    """Nearest wall faces on both sides of a point."""
    p, other = at[axis], at[1 - axis]
    low = high = None
    for b in bands:
        if b.across == (axis == 0) or not b.lo - 2 <= other <= b.hi + 2:
            continue
        if b.at < p and (low is None or b.at + b.thick / 2 > low):
            low = b.at + b.thick / 2
        if b.at > p and (high is None or b.at - b.thick / 2 < high):
            high = b.at - b.thick / 2
    return (low, high) if low is not None and high is not None and high > low else None


# --------------------------------------------------------------------------- #
# Scale
# --------------------------------------------------------------------------- #


def _votes(sizes: list[Size]):
    return [(math.log(mm / (b - a)), n, b - a) for n, s in enumerate(sizes)
            for _, mm in s.options for a, b in s.spans]


def _peak(votes, window: float, near: float | None = None) -> tuple[float, int, int] | None:
    """(log scale, sizes agreeing, sizes agreeing on the best rival)."""
    votes = sorted(v for v in votes if near is None or abs(v[0] - near) < 0.08)
    if not votes:
        return None
    logs = np.array([v[0] for v in votes])
    groups = []
    end = 0
    for start in range(len(votes)):
        end = max(end, start)
        while end < len(votes) and logs[end] - logs[start] <= window:
            end += 1
        groups.append((len({v[1] for v in votes[start:end]}), start, end))
    count, start, end = max(groups, key=lambda g: (g[0], g[1] - g[2]))
    part = votes[start:end]
    # Long sizes say more about the scale than short ones.
    order = np.cumsum([v[2] for v in part])
    middle = part[int(np.searchsorted(order, order[-1] / 2))][0]
    rival = max((g[0] for g in groups if abs(logs[g[1]] - middle) > 3 * window), default=0)
    return middle, count, rival


def settle(sizes: list[Size], rooms: list, thick: float = 0) -> tuple | None:
    """Scale left-right and up-down, if the written sizes prove one."""
    flat = sizes + [s for straight, turned in rooms for s in (*straight, *turned)]
    owners = {}
    for n, s in enumerate(flat):
        owners[n] = id(s.word), s.across
    votes = [(v, owners[n], size) for v, n, size in _votes(flat)]
    top = _peak(votes, 0.03)
    if top is None:
        return None
    middle, count, rival = top
    if count < 3 or count < 1.35 * rival:
        return None
    if thick and not 40 < math.exp(middle) * thick < 600:  # walls would be absurd
        return None
    out = []
    for across in (True, False):
        mine = _peak([v for v in votes if v[1][1] == across], 0.012, middle)
        out.append(math.exp(mine[0]) if mine and mine[1] >= 2 else None)
    if out[0] is None and out[1] is None:
        out = [math.exp(middle)] * 2
    out = [v or out[1 - n] for n, v in enumerate(out)]
    return tuple(out)


# --------------------------------------------------------------------------- #
# Moving walls to the written sizes
# --------------------------------------------------------------------------- #


def fit(bands: list[Band], words, dark: np.ndarray) -> Fit:
    dims = dimension_sizes(words, dark)
    rooms = room_sizes(words, bands)
    of = len(dims) + 2 * len(rooms)
    usual = float(np.median([b.thick for b in bands])) if bands else 0.0
    scale = settle(dims, rooms, usual)
    if scale is None:
        return Fit(None, 0, of, dims)
    sizes = list(dims)
    for ways in rooms:
        sizes += min(ways, key=lambda way: sum(_miss(s, scale) for s in way))
    for size in sizes:
        k = scale[0 if size.across else 1]
        (size.text, size.value), size.span = min(
            ((option, span) for option in size.options for span in size.spans),
            key=lambda c: abs(math.log(c[0][1] / (k * (c[1][1] - c[1][0])))))
        size.ok = abs(size.value - k * (size.span[1] - size.span[0])) < 35 + 0.012 * size.value
    result = Fit(scale, 0, of, sizes)
    for axis in (0, 1):
        _solve(result, bands, axis)
    result.agree = int(sum(s.ok for s in sizes))
    if result.agree < 0.25 * of:  # a handful of many agree by chance
        return Fit(None, 0, of, dims)
    result.scale = tuple(float(k) for k in scale)
    return result


def in_feet(sizes: list[Size]) -> bool:
    return sum("'" in s.text for s in sizes) > len(sizes) / 2


def _miss(size: Size, scale) -> float:
    k = scale[0 if size.across else 1]
    return min(abs(math.log(mm / (k * (b - a)))) for _, mm in size.options for a, b in size.spans)


def lines_of(bands: list[Band], axis: int, near: float) -> list[list[Band]]:
    """Walls that share one line count as one."""
    groups: list[list[Band]] = []
    for band in sorted((b for b in bands if b.across == (axis == 1)), key=lambda b: b.at):
        if groups and band.at - np.mean([b.at for b in groups[-1]]) < near:
            groups[-1].append(band)
        else:
            groups.append([band])
    return groups


def _solve(result: Fit, bands: list[Band], axis: int) -> None:
    """Place both faces of every wall line, and the ends of openings, along one axis.

    Weighted least squares: what was seen counts a little, what is written counts a lot. Sizes
    that cannot live with the rest are dropped one at a time, the worst first.
    """
    k = result.scale[axis]
    groups = lines_of(bands, axis, 35 / k)
    result.walls += len(groups)
    if not groups:
        result.maps.append((np.array([0.0]), np.array([0.0])))
        return
    seen = np.array([np.average([b.at for b in g], weights=[b.hi - b.lo for b in g])
                     for g in groups])
    thick = np.array([np.average([b.thick for b in g], weights=[b.hi - b.lo for b in g])
                      for g in groups]) * k
    kinds, usual = _kinds(thick)
    count = len(groups)
    holes = [h for b in bands if b.across == (axis == 0) for h in b.holes]
    ends = np.array([e for h in holes for e in (h.lo, h.hi)])
    # Unknowns: low and high face of every line, opening ends, thicknesses, scale correction.
    first_hole = 2 * count
    first_kind = first_hole + len(ends)
    unknown = first_kind + len(usual) + 1

    def row(parts, value=0.0, spread=1.0):
        line = np.zeros(unknown)
        for n, weight in parts:
            line[n] += weight
        return line / spread, value / spread

    def seen_at(parts, px, spread):
        """The place in the picture, allowing for a small error of the scale."""
        line, value = row(parts, px * k, spread)
        line[-1] = -(px - seen[0]) * k / 1000 / spread
        return line, value

    def fixed_rows(sizes_of_walls, spread):
        out = []
        for n in range(count):
            lo, hi = 2 * n, 2 * n + 1
            out.append(seen_at([(lo, 0.5), (hi, 0.5)], seen[n], 14.0))
            out.append(row([(hi, 1), (lo, -1), (first_kind + kinds[n], -1)], 0, 2.0))
        out += [seen_at([(first_hole + n, 1)], p, 20.0) for n, p in enumerate(ends)]
        out += [row([(first_kind + n, 1)], t, spread) for n, t in enumerate(sizes_of_walls)]
        return out

    def solve(sizes_of_walls, spread, rows):
        lines = fixed_rows(sizes_of_walls, spread)
        for size in rows:
            one, two = size.ends
            lines.append(row([*two, *((n, -w) for n, w in one)], size.value,
                             4.0 if size.room else 0.7))
            if not size.room:  # its end marks show the wall faces better than the wall does
                lines += [seen_at(e, p, 9.0) for e, p in zip(size.ends, size.span)]
        a, y = np.array([v[0] for v in lines]), np.array([v[1] for v in lines])
        return np.linalg.lstsq(a, y, rcond=None)[0]

    # Everything a size may reach: both faces and the middle of walls, then openings.
    spots, places, extra = [], [], []
    for n in range(count):
        half = usual[kinds[n]] / 2
        for parts, off, cost in (([(2 * n, 1)], -half, 0), ([(2 * n + 1, 1)], half, 0),
                                 ([(2 * n, 0.5), (2 * n + 1, 0.5)], 0.0, 8)):
            spots.append(parts)
            places.append(seen[n] * k + off)
            extra.append(cost)
    for n, p in enumerate(ends):
        spots.append([(first_hole + n, 1)])
        places.append(p * k)
        extra.append(12)
    places, extra = np.array(places), np.array(extra)

    rows = []
    for size in result.sizes:
        if not size.ok or size.across != (axis == 0):
            continue
        a, b = (np.abs(places - p * k) for p in size.span)
        room = 60 + 0.004 * size.value
        ia, ib = np.flatnonzero(a < room), np.flatnonzero(b < room)
        if not len(ia) or not len(ib):
            continue
        cost = (a[ia] + extra[ia])[:, None] + (b[ib] + extra[ib])[None]
        cost = cost + 0.5 * np.abs(places[ib][None] - places[ia][:, None] - size.value)
        i, j = np.unravel_index(int(np.argmin(cost)), cost.shape)
        if ia[i] != ib[j]:
            size.ends = (spots[ia[i]], spots[ib[j]])
            rows.append(size)

    def drop_misfits(sizes_of_walls, spread):
        while True:
            found = solve(sizes_of_walls, spread, rows)
            if not rows:
                return found
            shift = 1 + found[-1] / 1000
            zero = seen[0] * k

            def value(parts, found=found):
                return sum(found[n] * w for n, w in parts)

            blame = []
            for size in rows:
                got = [value(e) for e in size.ends]
                far = max(abs(v - (zero + (p * k - zero) * shift))
                          for v, p in zip(got, size.span))
                off = abs(got[1] - got[0] - size.value)
                blame.append(off / (15.0 if size.room else 6.0) + far / 70.0)
            worst = int(np.argmax(blame))
            if blame[worst] <= 1:
                return found
            if TRACE:
                print(axis, rows[worst].text, [round(p) for p in rows[worst].span],
                      rows[worst].ends, "blame", round(blame[worst], 1), "of", len(rows))
            rows[worst].ok = False
            rows.pop(worst)

    found = drop_misfits(usual, 12.0)
    feet = in_feet(result.sizes)
    known = [wall_mm(t, feet) for t in found[first_kind:first_kind + len(usual)]]
    found = drop_misfits(known, 1.0)

    settled = {n for s in rows for e in s.ends for n, _ in e}
    result.fixed += sum(bool({2 * n, 2 * n + 1} & settled) for n in range(count))
    solved = np.round(found)
    for size in rows:
        size.exact = tuple(float(sum(solved[n] * w for n, w in e)) for e in size.ends)
    result.scale = tuple(v * (1 + found[-1] / 1000) if n == axis else v
                         for n, v in enumerate(result.scale))
    middles = (solved[0:2 * count:2] + solved[1:2 * count:2]) / 2
    for n, group in enumerate(groups):
        for band in group:
            band.exact = float(middles[n])
            band.solid = float(solved[2 * n + 1] - solved[2 * n])
    for n, end in enumerate(ends):
        if first_hole + n in settled:
            result.openings[axis, float(end)] = float(solved[first_hole + n])
    result.maps.append((seen, middles))


def _kinds(thick: np.ndarray) -> tuple[list[int], list[float]]:
    """Sort walls into thicknesses: (which kind each is, size of each kind)."""
    order = np.argsort(thick)
    kinds, usual, group = [0] * len(thick), [], []
    for n in order:
        if group and thick[n] > 1.3 * np.median(thick[group]) and thick[n] - np.median(
                thick[group]) > 25:
            usual.append(float(np.median(thick[group])))
            group = []
        group.append(n)
        kinds[n] = len(usual)
    usual.append(float(np.median(thick[group])))
    return kinds, usual


_WALLS = {False: (75, 100, 115, 125, 150, 200, 230, 250, 300, 350),
          True: (76.2, 101.6, 114.3, 127, 152.4, 203.2, 228.6, 254, 304.8, 342.9)}


def wall_mm(value: float, feet: bool = False) -> float:
    """Thickness in mm; walls are built in standard sizes, so a near miss is one of those."""
    best = min(_WALLS[feet], key=lambda t: abs(t - value))
    return float(best) if abs(best - value) < 0.07 * best else float(round(value / 5) * 5)
