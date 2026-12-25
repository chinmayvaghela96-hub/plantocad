"""Which stretch of a size line a number belongs to, found without looking at the number.

Every office draws its size lines in one way: the number in the line or above it, with ticks,
arrows or cross lines at the ends. The sheet itself shows which: the way that finds the right
stretch for the numbers that surely fit is used for the others. Where no way does, nothing is said.
"""

import math
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely

from ..model import WALL, Item

LEAST = 8  # numbers that must show the way
TRUST = 0.9  # and how many of them it must find
SURE = 0.97


@dataclass
class Span:
    text: Item
    value: float  # mm as written
    size: float  # units of the drawing between the marks
    off: float  # how far the number stands from the middle, in its own height
    line: list
    sure: bool  # nearly every number of this kind fits
    other: bool  # two other marks beside the number are as far apart as it says


class _Sheet:
    def __init__(self, items: list[Item]):
        rows, fill, heads = [], [], []
        for i in items:
            if i.kind != "poly" or i.outline:
                continue
            if i.filled and 3 <= len(i.pts) <= 40:
                heads.append(np.array(i.pts, float))
            for a, b in i.segments():
                if a != b:
                    rows.append((*a, *b))
                    fill.append(i.filled)
        self.seg = np.array(rows, float).reshape(-1, 2, 2)
        self.long = np.hypot(*(self.seg[:, 1] - self.seg[:, 0]).T)
        self.fill = np.array(fill, bool)
        self.tree = shapely.STRtree(shapely.linestrings(self.seg)) if len(rows) else None
        self.heads = heads
        middle = [h.mean(0) for h in heads]
        self.head_tree = shapely.STRtree(shapely.points(middle)) if heads else None
        round_ = [i.c for i in items if i.kind in ("arc", "circle") and not i.outline]
        self.dots = np.array(round_, float).reshape(-1, 2)
        self.dot_tree = shapely.STRtree(shapely.points(self.dots)) if round_ else None


KINDS = ("tick", "arrow", "outside", "foot", "cross", "dot")


def _tips(p: np.ndarray) -> list[tuple[float, int]]:
    """Where a filled shape points to on the line (y = 0) and which way: 0 for a thick stroke.

    Arrows of two sizes that touch are often one shape, so every pair of slanted sides counts."""
    a, b = p, np.roll(p, -1, axis=0)
    run, rise = b[:, 0] - a[:, 0], b[:, 1] - a[:, 1]
    side = np.sign(a[:, 1] + b[:, 1])
    lean = (np.abs(rise) > 0.08 * np.abs(run)) & (np.abs(rise) < 1.2 * np.abs(run)) & (
        np.abs(run) > 0.1) & (a[:, 1] * b[:, 1] > -1e-3)
    at = a[lean, 0] - a[lean, 1] * run[lean] / rise[lean]
    # The far end of the side, where the arrow is broad, tells which way it points.
    wide = np.where(np.abs(a[lean, 1]) > np.abs(b[lean, 1]), a[lean, 0], b[lean, 0])
    way, side = np.sign(at - wide), side[lean]
    found: list[tuple[float, int]] = []
    for k in np.flatnonzero(side > 0):
        for m in np.flatnonzero((side < 0) & (way == way[k]) & (np.abs(at - at[k]) < 0.1)):
            tip = float(at[k] + at[m]) / 2, int(way[k])
            if all(abs(tip[0] - f[0]) > 0.05 or tip[1] != f[1] for f in found):
                found.append(tip)
    if found:
        return found
    low, high = p.min(0), p.max(0)
    return [(float(low[0] + high[0]) / 2, 0)] if low[1] < -0.05 and high[1] > 0.05 else []


def _marks(sheet: _Sheet, text: Item, reach: float) -> list[tuple[float, dict]]:
    """Rows of a line along the number: (offset, {kind of mark: places along it})."""
    a, h = math.radians(text.rot), text.h
    d, n = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
    c = np.array(text.text_center())
    frame = np.array([d, n]).T
    p, q = c - d * reach, c + d * reach
    near = sheet.tree.query(shapely.linestrings([p, q]), "dwithin", distance=2.4 * h)
    s = (sheet.seg[near] - c) @ frame / h  # in heights of the number
    long, fill = sheet.long[near] / h, sheet.fill[near]
    lean = np.abs(s[:, 1, 1] - s[:, 0, 1]) / np.maximum(long, 1e-9)
    heads = [(sheet.heads[k] - c) @ frame / h for k in sheet.head_tree.query(
        shapely.linestrings([p, q]), "dwithin", distance=2.4 * h)] if sheet.head_tree else []
    level = (lean < 0.01) & ~fill & (np.abs(s[:, :, 1].mean(1)) < 2.2)
    low, high = s[:, :, 0].min(1), s[:, :, 0].max(1)
    beside = level & (low < 0.75 * text.w / h + 2) & (high > -0.75 * text.w / h - 2)
    out = []
    for row in np.unique((s[beside][:, :, 1].mean(1) / 0.1).round()) * 0.1:
        own = level & (np.abs(s[:, :, 1].mean(1) - row) < 0.09)
        if not own.any():
            continue
        at = float(np.average(s[own][:, :, 1].mean(1), weights=long[own]))
        kinds: dict[str, list] = {k: [] for k in KINDS}
        y0, y1 = s[:, 0, 1], s[:, 1, 1]
        meets = ~level & (np.minimum(y0, y1) < at + 0.3) & (np.maximum(y0, y1) > at - 0.3) & (
            lean > 0.3)
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.clip(np.where(y0 != y1, (at - y0) / (y1 - y0), 0.5), 0, 1)
        x = s[:, 0, 0] + t * (s[:, 1, 0] - s[:, 0, 0])
        mid = np.abs(s[:, :, 1].mean(1) - at) < 0.3 * long
        kinds["tick"] = x[meets & ~fill & (lean < 0.95) & (long < 4) & mid].tolist()
        kinds["cross"] = x[meets & ~fill & (lean > 0.995)].tolist()
        # An extension line ends a little past the size line. One that runs on belongs to others.
        past = np.minimum(np.abs(y0 - at), np.abs(y1 - at))
        kinds["foot"] = x[meets & ~fill & (lean > 0.995) & (past < 1.2)].tolist()
        for one in heads:
            if abs(one[:, 1].mean() - at) < 0.15 and np.ptp(one, axis=0).max() < 3:
                for x_, way in _tips(one - [0, at]):
                    kind = "tick" if not way else "arrow" if way * x_ > 0 else "outside"
                    kinds[kind].append(x_)
        if sheet.dot_tree is not None:
            for k in sheet.dot_tree.query(shapely.linestrings([p, q]), "dwithin",
                                          distance=2.4 * h):
                u, v = (sheet.dots[k] - c) @ frame / h
                if abs(v - at) < 0.15:
                    kinds["dot"].append(float(u))
        out.append((at, kinds))
    return out


def _nearest(places: list) -> tuple[float, float] | None:
    """The marks next to the number on both sides."""
    x = np.array(places)
    left, right = x[x < -0.15], x[x > 0.15]
    if not len(left) or not len(right):
        return None
    a, b = float(left.max()), float(right.min())
    # An arrow or a tick has several corners: the outer one is where the size ends.
    a, b = float(left[left > a - 0.12].min()), float(right[right < b + 0.12].max())
    return (a, b) if b - a > 0.2 else None


WAYS = [("tick",), ("arrow",), ("outside",), ("dot",), ("foot",), ("cross",), ("tick", "foot"),
        ("tick", "arrow")]


def _spans(sheet: _Sheet, text: Item, unit: float, most: float) -> dict:
    """{(way, offset): (from, to)} in heights of the number."""
    out = {}
    for at, kinds in _marks(sheet, text, most):
        # An arrow from outside that ends nearer belongs to a small size squeezed in beside.
        closer = np.array(kinds["outside"])
        for way in WAYS:
            got = _nearest([p for k in way for p in kinds[k]])
            if got and "outside" not in way and len(closer) and (
                    (closer > got[0] + 0.15) & (closer < got[1] - 0.15)).any():
                continue
            if got:
                out[way, round(at, 1)] = got
    return out


def find(items: list[Item], dims: list[dict], unit: float) -> list[Span]:
    """The own stretch of every number that stands like the ones that surely fit. ``unit``: mm of
    one unit of the drawing. Empty when the sheet does not show one clear way."""
    sheet = _Sheet([i for i in items if i.layer != WALL])
    texts = {i.id: i for i in items if i.kind == "text" and i.h > 0}
    if sheet.tree is None or len(dims) < LEAST:
        return []
    size = float(np.median([texts[d["id"]].h for d in dims if d["id"] in texts] or [0]))
    if not size:
        return []
    longest = max(d["written"] for d in dims) / unit * 0.6
    known = {}
    for d in dims:
        t = texts.get(d["id"])
        if t is not None and 0.6 * size < t.h < 1.7 * size:
            reach = min(longest, 0.75 * d["written"] / unit + 6 * t.h)
            known[t.id] = d, _spans(sheet, t, unit, reach)
    def fits(d, a, b) -> bool:
        return abs((b - a) * texts[d["id"]].h * unit - d["written"]) <= max(
            12.0, 0.006 * d["written"])

    votes: dict = {}
    middle = defaultdict(list)
    for d, spans in known.values():
        if not d["ok"]:
            continue
        for key, (a, b) in spans.items():
            right = fits(d, a, b)
            good, every = votes.get(key, (0, 0))
            votes[key] = good + right, every + 1
            if right:
                middle[key].append(abs(a + b) / 2)
    out: dict[int, Span] = {}
    used = {"tick", "arrow", "outside", "dot"}
    # The surest way first: 200 of 200 before 230 of 250.
    ways = sorted((k for k, (good, every) in votes.items() if good >= LEAST
                   and good >= TRUST * every),
                  key=lambda k: -(votes[k][0] + 1) / (votes[k][1] + 3))
    used |= {k for way in ways for k in way[0]}
    for way in ways:
        good, every = votes[way]
        # Where the numbers stand in the middle, one that does not belongs to another line.
        most = max(0.35, 1.5 * float(np.quantile(middle[way], 0.9)))
        for number, (d, spans) in known.items():
            if number in out or way not in spans:
                continue
            a, b = spans[way]
            if abs(a + b) / 2 > most:
                continue
            t = texts[number]
            r = math.radians(t.rot)
            axis = np.array([math.cos(r), math.sin(r)])
            up = np.array([-axis[1], axis[0]])
            c = np.array(t.text_center()) + up * way[1] * t.h
            out[number] = Span(t, d["written"], (b - a) * t.h, abs(a + b) / 2, [
                tuple(map(float, c + axis * v * t.h)) for v in (a, b)],
                every - good <= max(1, (1 - SURE) * every), any(
                    fits(d, *ends) for key, ends in spans.items() if used.issuperset(key[0])))
    return list(out.values())
