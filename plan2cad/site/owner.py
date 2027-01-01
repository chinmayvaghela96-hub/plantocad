"""Which stretch a number on a drawing belongs to, from everything that is drawn around it.

For every number all stretches between two marks are listed, each with what can be seen of it: the
marks at its ends, how the number stands, what lies between, how the sizes beside are drawn. A
small network, trained on sizes of real plans that are right, says how likely each one is. What is
written never enters, so a wrong number shows by not being as long as its own stretch."""

import functools
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import shapely

from ..model import WALL, Item
from . import spans

KIND = ("tick", "arrow", "outside", "foot", "cross", "dot", "end", "wall")
K = len(KIND)
SIDE = 7  # marks looked at on either side of the number, and as many clear ones further on
OFF, COVERED = 3 * K + 1, 3 * K + 5  # where these stand in ``Number.own``
WAYS = [tuple(KIND.index(k) for k in way) for way in spans.WAYS]


@dataclass
class Number:
    text: Item
    value: float  # mm as written
    good: bool = True  # one of the stretches is as long as written
    size: np.ndarray = None  # mm
    ends: np.ndarray = None  # (n, 2) along the number, in its height
    row: np.ndarray = None  # (n,) offset of the line, in its height
    own: np.ndarray = None  # (n, k) what is seen of the stretch itself
    near: list = field(default_factory=list)  # which ways find it as their nearest pair
    seen: dict = field(default_factory=dict)  # (way, offset) that find anything at the number
    loose: float = 0.006  # how far lines of this sheet are from what is written, as a share

    @property
    def slack(self) -> float:
        return max(12.0, self.loose * self.value)


def fine(text: str, value: float) -> float:
    """The step of the numbers as they are written, in mm."""
    if re.search(r"['\"′″]|ft|in\b", text):
        return 25.4 / 2 if "/" in text or re.search("[⅛⅜⅝⅞¼½¾]", text) else 25.4
    after = re.search(r"\d[.,](\d+)", text)
    if after:
        plain = float(re.search(r"\d+[.,]\d+", text)[0].replace(",", "."))
        return max(1.0, value / max(plain, 1e-9) * 10 ** -len(after[1]))
    return 5.0


def _rows(sheet, text: Item, reach: float):
    """Lines along the number: (offset, marks (x, kinds.., past, long), pieces of the line)."""
    a, h = math.radians(text.rot), text.h
    d, n = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
    c = np.array(text.text_center())
    frame = np.array([d, n]).T
    probe = shapely.linestrings([c - d * reach, c + d * reach])
    near = sheet.tree.query(probe, "dwithin", distance=2.4 * h)
    s = (sheet.seg[near] - c) @ frame / h
    long, fill = sheet.long[near] / h, sheet.fill[near]
    lean = np.abs(s[:, 1, 1] - s[:, 0, 1]) / np.maximum(long, 1e-9)
    heads = [(sheet.heads[k] - c) @ frame / h for k in sheet.head_tree.query(
        probe, "dwithin", distance=2.4 * h)] if sheet.head_tree else []
    mid = s[:, :, 1].mean(1)
    walls = sheet.walls
    if walls is not None:
        k = sheet.wall_tree.query(probe, "dwithin", distance=2.4 * h)
        walls = (sheet.walls[k] - c) @ frame / h
    level = (lean < 0.01) & ~fill & (np.abs(mid) < 2.2)
    low, high = s[:, :, 0].min(1), s[:, :, 0].max(1)
    wide = 0.75 * text.w / h + 2
    beside = level & (low < wide) & (high > -wide)
    for row in np.unique((mid[beside] / 0.1).round()) * 0.1:
        own = level & (np.abs(mid - row) < 0.09)
        if not own.any():
            continue
        at = float(np.average(mid[own], weights=long[own]))
        y0, y1 = s[:, 0, 1], s[:, 1, 1]
        meets = ~level & ~fill & (np.minimum(y0, y1) < at + 0.3) & (
            np.maximum(y0, y1) > at - 0.3) & (lean > 0.3)
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.clip(np.where(y0 != y1, (at - y0) / (y1 - y0), 0.5), 0, 1)
        x = s[:, 0, 0] + t * (s[:, 1, 0] - s[:, 0, 0])
        past = np.minimum(np.abs(y0 - at), np.abs(y1 - at))
        half = np.abs(mid - at) < 0.3 * long
        marks = []
        for k in np.flatnonzero(meets):
            kinds = [0.0] * K
            kinds[0] = float(lean[k] < 0.95 and long[k] < 4 and half[k])
            kinds[3] = float(lean[k] > 0.995 and past[k] < 1.2)
            kinds[4] = float(lean[k] > 0.995)
            if any(kinds):
                marks.append([x[k], *kinds, past[k], long[k]])
        # An open arrow: thin strokes that run slanted from one point of the line.
        for e, f in ((0, 1), (1, 0)):
            tip = (np.abs(s[:, e, 1] - at) < 0.06) & ~fill & (long < 3) & (long > 0.15) & (
                lean > 0.08) & (lean < 0.95) & ~half
            for k in np.flatnonzero(tip):
                x_ = s[k, e, 0]
                kinds = [0.0] * K
                kinds[1 if abs(s[k, f, 0]) < abs(x_) else 2] = 1.0
                marks.append([x_, *kinds, 0, 0])
        for one in heads:
            if abs(one[:, 1].mean() - at) < 0.15 and np.ptp(one, axis=0).max() < 3:
                for x_, way in spans._tips(one - [0, at]):
                    kinds = [0.0] * K
                    kinds[0 if not way else 1 if way * x_ > 0 else 2] = 1.0
                    marks.append([x_, *kinds, 0, 0])
        if sheet.dot_tree is not None:
            for k in sheet.dot_tree.query(probe, "dwithin", distance=2.4 * h):
                u, v = (sheet.dots[k] - c) @ frame / h
                if abs(v - at) < 0.15:
                    marks.append([float(u), 0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0])
        if walls is not None:
            y0, y1 = walls[:, 0, 1], walls[:, 1, 1]
            hit = (np.minimum(y0, y1) < at + 0.1) & (np.maximum(y0, y1) > at - 0.1) & (
                np.abs(y1 - y0) > 0.3 * np.abs(walls[:, 1, 0] - walls[:, 0, 0])) & (y0 != y1)
            t = np.clip((at - y0[hit]) / (y1[hit] - y0[hit]), 0, 1)
            for v in walls[hit, 0, 0] + t * (walls[hit, 1, 0] - walls[hit, 0, 0]):
                marks.append([float(v), 0, 0, 0, 0, 0, 0, 0, 1.0, 0, 0])
        for v in np.unique(np.r_[low[own], high[own]].round(2)):
            marks.append([float(v), 0, 0, 0, 0, 0, 0, 1.0, 0, 0, 0])
        if marks:
            yield at, np.array(marks), np.c_[low[own], high[own]]


def _merge(m: np.ndarray, gap: float = 0.05) -> np.ndarray:
    """One mark for all that is drawn at one place."""
    m = m[np.argsort(m[:, 0], kind="stable")]
    cut = np.r_[0, np.flatnonzero(np.diff(m[:, 0]) > gap) + 1]
    top = np.maximum.reduceat(m, cut, axis=0)
    # The place of a line across is sharper than the tip of an arrow.
    sharp = (m[:, 5] > 0).astype(float)
    many = np.add.reduceat(sharp, cut)
    every = np.diff(np.r_[cut, len(m)])
    place = np.where(many > 0, np.add.reduceat(m[:, 0] * sharp, cut) / np.maximum(many, 1),
                     np.add.reduceat(m[:, 0], cut) / every)
    return np.c_[place, top[:, 1:]]


def _covered(pieces: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The share of every stretch along which the line itself is drawn."""
    p = pieces[np.argsort(pieces[:, 0])]
    joined = [list(p[0])]
    for u, v in p[1:]:
        if u <= joined[-1][1] + 0.02:
            joined[-1][1] = max(joined[-1][1], v)
        else:
            joined.append([u, v])
    j = np.array(joined)
    part = np.clip(np.minimum(b[:, None], j[None, :, 1]) - np.maximum(a[:, None], j[None, :, 0]),
                   0, None).sum(1)
    return part / np.maximum(b - a, 1e-9)


def look(sheet, number: Number, unit: float, longest: float, others: np.ndarray) -> None:
    """Fill in every stretch that the number could belong to. ``others``: middles of the other
    numbers of the sheet."""
    t = number.text
    h = t.h
    reach = min(longest, 0.75 * number.value / unit + 6 * h)
    a = math.radians(t.rot)
    frame = np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]]).T
    beside = (others - t.text_center()) @ frame / h if len(others) else np.zeros((0, 2))
    beside = beside[(np.abs(beside[:, 1]) < 0.5) & (np.abs(beside[:, 0]) > 0.5)][:, 0]
    grain = fine(t.text, number.value)
    size, ends, row, own, near = [], [], [], [], []
    for at, raw, pieces in _rows(sheet, t, reach):
        m = _merge(raw)
        x = m[:, 0]
        clear = (m[:, [1, 2, 4, 6, 7]] > 0).any(1)
        left, right = np.flatnonzero(x < -0.15)[::-1], np.flatnonzero(x > 0.15)
        left, right = (np.r_[g[:SIDE], g[SIDE:][clear[g[SIDE:]]][:SIDE]] for g in (left, right))
        if not len(left) or not len(right):
            continue
        i, j = (g.ravel() for g in np.meshgrid(left, right, indexing="ij"))
        p, q = x[i], x[j]
        keep = np.abs(p + q) / 2 <= 0.12 * (q - p) + 1.0
        i, j, p, q = i[keep], j[keep], p[keep], q[keep]
        if not len(i):
            continue
        kl, kr = m[i, 1:K + 1], m[j, 1:K + 1]
        total = np.vstack([np.zeros(K), np.cumsum(m[:, 1:K + 1], axis=0)])
        between = np.minimum(total[j] - total[i + 1], 3)
        inside = ((beside[None] > p[:, None] + 0.3) & (beside[None] < q[:, None] - 0.3)).sum(1)
        mm = (q - p) * h * unit
        off = np.abs(p + q) / 2
        rest = np.abs(mm - np.round(mm / grain) * grain) / grain
        ways = []
        for w, kinds in enumerate(WAYS):
            got = spans._nearest([v for k in kinds for v in x[m[:, 1 + k] > 0]])
            if got:
                number.seen[w, round(at, 1)] = got
                ways.append((w, got))
        for c_, d_ in zip(p, q):
            near.append([(w, round(at, 1)) for w, g in ways
                         if abs(g[0] - c_) < 0.06 and abs(g[1] - d_) < 0.06])
        size.append(mm)
        ends.append(np.c_[p, q])
        row.append(np.full(len(p), at))
        own.append(np.c_[
            kl * kr, np.maximum(kl, kr), between, np.minimum(inside, 3), np.minimum(off, 4),
            np.minimum(off / (q - p), 0.5) * 4, np.log(q - p), np.full(len(p), min(abs(at), 2.5)),
            _covered(pieces, p, q), rest, np.full(len(p), float(grain <= 10)),
            np.log1p(np.minimum(m[i, K + 1], m[j, K + 1])),
            np.log1p(np.maximum(m[i, K + 1], m[j, K + 1])),
            np.log1p(np.minimum(m[i, K + 2], m[j, K + 2])),
            np.log1p(np.maximum(m[i, K + 2], m[j, K + 2])),
            np.minimum(np.abs(p), q) / np.maximum(0.5 * t.w / h, 0.5) < 1,
        ])
    if size:
        number.size, number.ends = np.concatenate(size), np.vstack(ends)
        number.row, number.own, number.near = np.concatenate(row), np.vstack(own), near


def gather(items: list[Item], given: list[tuple[int, float]], unit: float) -> list[Number]:
    """The numbers of a sheet with their stretches. ``given``: (id of the text, mm)."""
    texts = {i.id: i for i in items if i.kind == "text" and i.h > 0}
    sheet = spans._Sheet([i for i in items if i.layer != WALL])
    walls = np.array([seg for i in items if i.layer == WALL and i.kind == "poly"
                      for seg in i.segments() if seg[0] != seg[1]], float).reshape(-1, 2, 2)
    sheet.walls = walls if len(walls) else None
    sheet.wall_tree = shapely.STRtree(shapely.linestrings(walls)) if len(walls) else None
    out = [Number(texts[k], v) for k, v in given if k in texts and v > 0]
    if sheet.tree is None or not out:
        return []
    longest = max(n.value for n in out) / unit * 0.6
    at = np.array([n.text.text_center() for n in out])
    for n in out:
        look(sheet, n, unit, longest, at)
    out = [n for n in out if n.size is not None]
    # CAD drawings are exact, also over 20 m; what was scanned or traced is not.
    off = [float(np.abs(n.size - n.value).min()) / n.value for n in out if n.value > 3000]
    off = [v for v in off if v < 0.006]
    if len(off) >= 8:
        loose = float(np.clip(2 * np.quantile(off, 0.9), 0.0015, 0.006))
        for n in out:
            n.loose = loose
    return out


def fits(n: Number) -> np.ndarray:
    return np.abs(n.size - n.value) <= max(n.slack, fine(n.text.text, n.value))


LEVELS = 3


def _habits(numbers: list[Number]) -> list[np.ndarray]:
    """How often what is drawn at the ends of a stretch is what ends the right ones of this
    sheet, looked at from exact to rough. A number does not count for itself."""
    own = np.concatenate([n.own[:, :3 * K] for n in numbers]) > 0
    row = np.concatenate([n.row for n in numbers]).round(1)
    row = ((row - row.min()) * 10).round().astype(np.int64)
    whose = np.repeat(np.arange(len(numbers)), [len(n.size) for n in numbers])
    ok = np.concatenate([fits(n) for n in numbers])
    good = np.array([n.good for n in numbers])

    def bits(columns) -> np.ndarray:
        return own[:, columns] @ (1 << np.arange(len(columns), dtype=np.int64))

    codes = (row << 3 * K | bits(range(3 * K)), bits(range(2 * K)),
             row << 8 | bits([0, 1, 2, 2 * K, 2 * K + 1, 2 * K + 2, 6, 7]))
    out = np.zeros((len(whose), 2 * LEVELS))
    for k, code in enumerate(codes):
        _, code = np.unique(code, return_inverse=True)
        pairs, at = np.unique(code * len(numbers) + whose, return_inverse=True)
        every = np.minimum(np.bincount(at), 3) * good[pairs % len(numbers)]
        right = np.minimum(np.bincount(at, weights=ok), 1) * good[pairs % len(numbers)]
        all_every = np.bincount(pairs // len(numbers), weights=every)
        all_right = np.bincount(pairs // len(numbers), weights=right)
        r, e = all_right[code] - right[at], all_every[code] - every[at]
        out[:, 2 * k], out[:, 2 * k + 1] = (r + 0.3) / (e + 1), np.log1p(r)
    return np.split(out, np.cumsum([len(n.size) for n in numbers])[:-1])


def context(numbers: list[Number], unit: float) -> list[np.ndarray]:
    """What the other numbers of the sheet that fit tell about every stretch. A number never
    speaks for itself."""
    right = []  # for every number that fits: its most likely stretch
    for n in numbers:
        ok = fits(n)
        n.good = bool(ok.any())
        k = None
        if n.good:
            w = np.flatnonzero(ok)
            k = int(w[np.argmin(n.own[w, OFF] - 0.5 * n.own[w, COVERED])])
        right.append(k)
    votes: dict = {}
    for n, k in zip(numbers, right):
        if k is None:
            continue
        for key, got in n.seen.items():
            good, every = votes.get(key, (0, 0))
            right_ = abs((got[1] - got[0]) * n.text.h * unit - n.value) <= n.slack
            votes[key] = good + right_, every + 1
    habits = _habits(numbers)
    rows = np.array([n.row[k] if k is not None else np.nan for n, k in zip(numbers, right)])
    offs = np.array([n.own[k, OFF] if k is not None else np.nan for n, k in zip(numbers, right)])
    # The stretches that are known, on the sheet: middle line and both ends.
    turn = np.array([math.radians(n.text.rot) for n in numbers])
    way = np.c_[np.cos(turn), np.sin(turn)]
    up = np.c_[-way[:, 1], way[:, 0]]
    mid = np.array([n.text.text_center() for n in numbers])
    high = np.array([n.text.h for n in numbers])
    known = np.array([k is not None for k in right])
    e = np.array([n.ends[k] if k is not None else (np.nan, np.nan)
                  for n, k in zip(numbers, right)])
    out = []
    for m, n in enumerate(numbers):
        others = known.copy()
        others[m] = False
        others &= np.abs(way @ way[m]) > 0.9999
        everyone = known.copy()
        everyone[m] = False
        count = max(int(everyone.sum()), 1)
        share = (np.abs(rows[everyone][None] - n.row[:, None]) < 0.11).sum(1) / count
        usual = np.nanquantile(offs[everyone], (0.5, 0.85)) if everyone.any() else (1.0, 2.0)
        best, second, many = np.zeros(len(n.size)), np.zeros(len(n.size)), np.zeros(len(n.size))
        mine = {}
        for key, got in n.seen.items():
            good, every = votes.get(key, (0, 0))
            if n.good:  # its own vote taken out again
                good -= abs((got[1] - got[0]) * n.text.h * unit - n.value) <= n.slack
                every -= 1
            mine[key] = (good + 0.5) / (every + 2), every
        for c, keys in enumerate(n.near):
            got = sorted((mine[k] for k in keys), reverse=True)
            if got:
                best[c], many[c] = got[0][0], math.log1p(got[0][1])
            if len(got) > 1:
                second[c] = got[1][0]
        top = max((v for v, _ in mine.values()), default=0.0)
        # Ends of the sizes beside, in this number's frame.
        sign = np.sign(way[others] @ way[m])[:, None]
        rel = mid[others] - mid[m]
        x = rel @ way[m] / n.text.h
        y = (rel @ up[m] + (rows[others] * high[others]) * sign[:, 0]) / n.text.h
        ends = np.sort(x[:, None] + sign * e[others] * high[others][:, None] / n.text.h, axis=1)
        a, b = n.ends[:, :1], n.ends[:, 1:]
        here = (np.abs(y) < 15) & (ends[:, 1] > a.min() - 1) & (ends[:, 0] < b.max() + 1)
        y, ends = y[here], ends[here]
        same = np.abs(y[None] - n.row[:, None]) < 0.15
        stack = ~same & (np.abs(y[None] - n.row[:, None]) < 12)
        met, held = np.zeros(len(a)), np.zeros(len(a))
        for end in (a, b):
            hit = np.minimum(np.abs(ends[None, :, 0] - end), np.abs(ends[None, :, 1] - end)) < 0.12
            met += (hit & same).any(1)
            held += (hit & stack).any(1)
        over = np.where(same, np.clip(np.minimum(b, ends[None, :, 1]) - np.maximum(
            a, ends[None, :, 0]), 0, None), 0).sum(1) / (b - a)[:, 0] if len(ends) else met * 0
        out.append(np.c_[share, best, second, many, np.full(len(a), top), best - top,
                         np.minimum(np.abs(n.ends.sum(1)) / 2 - usual[1], 3),
                         np.full(len(a), min(usual[0], 3)), met, held, np.minimum(over, 2),
                         habits[m], np.full(len(a), math.log1p(count))])
    return out


def features(numbers: list[Number], unit: float) -> list[np.ndarray]:
    return [np.hstack([n.own, c]) for n, c in zip(numbers, context(numbers, unit))]


FILE = Path(__file__).with_name("owner.npz")


@functools.lru_cache(2)
def _net(file: Path) -> list[tuple]:
    """Several small networks that learnt from different buildings: what one of them is wrongly
    sure of, the others are not."""
    with np.load(file) as z:
        every = range(len([n for n in z.files if n[0] == "W"]))
        return [(z["mu"][j], z["sd"][j], float(z["none"][j]),
                 [(z[f"W{k}"][j], z[f"b{k}"][j]) for k in every]) for j in range(len(z["none"]))]


def _gelu(x: np.ndarray) -> np.ndarray:
    return 0.5 * x * (1 + _erf(x / math.sqrt(2)))


def _erf(x: np.ndarray) -> np.ndarray:
    """Abramowitz and Stegun 7.1.26, right to 1.5e-7."""
    t = 1 / (1 + 0.3275911 * np.abs(x))
    y = 1 - ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t
             + 0.254829592) * t * np.exp(-x * x)
    return np.sign(x) * y


def chances(x: np.ndarray, file: Path | None = None) -> np.ndarray:
    """How likely each stretch is the number's own; the last is for none of them."""
    shares = []
    for mu, sd, none, layers in _net(file or FILE):
        z = np.clip((x - mu) / sd, -6, 6)
        for k, (w, b) in enumerate(layers):
            z = z @ w.T + b
            if k < len(layers) - 1:
                z = _gelu(z)
        z = np.r_[z[:, 0], none]
        e = np.exp(z - z.max())
        shares.append(e / e.sum())
    return np.mean(shares, axis=0)


@dataclass
class Verdict:
    fits: float  # how likely the number's own stretch is as long as written
    other: float  # how likely it is the best one of another length
    size: float  # mm, of that one
    line: list  # its two ends on the sheet
    off: float  # how far the number stands from its middle, as a share of it
    own: float  # mm, of the best one that is as long as written; 0 where none is


def judge(items: list[Item], given: list[tuple[int, float]], unit: float,
          file: Path | None = None) -> dict[int, Verdict]:
    """For every number whose own stretch can be told: does it say how long that is?"""
    numbers = gather(items, given, unit)
    out = {}
    for n, x in zip(numbers, features(numbers, unit) if numbers else []):
        p = chances(x, file)[:-1]
        ok = fits(n)
        rest = np.where(ok, 0, p)
        k = int(np.argmax(rest))
        gap = n.slack
        close = ~ok & (np.abs(n.size - n.size[k]) <= gap)
        t = n.text
        a = math.radians(t.rot)
        axis, up = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
        at = np.array(t.text_center()) + up * n.row[k] * t.h
        best = float(n.size[int(np.argmax(np.where(ok, p, 0)))]) if ok.any() else 0.0
        out[t.id] = Verdict(float(p[ok].sum()), float(p[close].sum()), float(n.size[k]), [
            tuple(map(float, at + axis * v * t.h)) for v in n.ends[k]],
            float(abs(n.ends[k].sum()) / 2 / (n.ends[k, 1] - n.ends[k, 0])), best)
    return out
