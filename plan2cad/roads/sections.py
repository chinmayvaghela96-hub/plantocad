"""Sections: a road or a lake cut open and seen from the side.

Nothing here knows a certain sheet. A section is a long ground line that proves its own size, in
one of two ways: the widths written under it fit the strips drawn below it, or the levels written
beside it fit the heights they are drawn at. A line that proves nothing is not a section.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations

import cv2
import numpy as np
import shapely
from shapely.geometry import LineString, Polygon

from ..model import DrawingError
from ..scale import parse_length

_NUMBER = r"\d{1,9}(?:[.,]\d{1,8})?"
_SIGN = r"[\u00b1+\-−]?"
_UNIT = r"""(?:mm|cm|mts?|mtr|m|(?:ft\b|feet\b|['’′])(?:[\s–-]*[\d./ ½¼¾]+["”″])?|["”″])"""
_MEASURE = rf"({_SIGN})\s*({_NUMBER})\s*({_UNIT})?"
_LEVEL = re.compile(rf"(?<![\d.,]){_MEASURE}\.?\s*"
                    r"(?:lvl|level|lev|r\.?l)\b\.?", re.I)
_LEVEL_AFTER = re.compile(rf"\b(?:lvl|r\.?l)\b\.?\s*[:=]?\s*{_MEASURE}(?![\d.,])",
                          re.I)
_SLOPE = re.compile(rf"(?<![\d.,])({_NUMBER})\s*%")
_NOTE = re.compile(r"\b1\s*:\s*(\d{1,5})\b")
_SCALE = re.compile(r"\bscale\b", re.I)
_TITLE = re.compile(r"\bsection\b", re.I)
CLOSE = 0.03  # metres a drawn level may be off before it counts as a mistake
POINT = 0.0254 / 72  # metres of paper


@dataclass
class Level:
    name: str
    written: float
    y: float  # where the sheet draws it, metres above the lowest ground
    side: int  # -1 left of the section, 1 right of it
    mark: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)  # where the sheet has it
    drawn: float | None = None  # what the drawing says this height is
    moved: bool = False  # the mark stands off its place to be readable


@dataclass
class Strip:
    name: str
    a: float
    b: float
    written: float | None = None
    color: str = ""
    doubt: float | None = None  # a written width that does not fit the drawing

    @property
    def width(self) -> float:
        """The written width counts. The drawn one is only as exact as the paper."""
        return self.written if self.written is not None else round(self.b - self.a, 2)


@dataclass
class Slope:
    at: float
    written: float  # per cent
    drawn: float


@dataclass
class Section:
    title: str
    unit: float  # metres per drawing unit
    corner: tuple[float, float]  # left end and lowest ground, drawing units
    ground: np.ndarray  # metres from the corner
    datum: float | None = None  # the level of height 0
    strips: list[Strip] = field(default_factory=list)
    total: float | None = None  # the written width of all strips
    bottom: float = 0.0  # how far down the strips are drawn
    levels: list[Level] = field(default_factory=list)
    slopes: list[Slope] = field(default_factory=list)
    water: list[tuple[float, float, float]] = field(default_factory=list)  # from, to, height
    items: list = field(default_factory=list)  # everything drawn at this section
    fit: tuple | None = None  # places as drawn and as written, across
    proof: str = ""
    agree: int = 0  # how many written sizes prove it
    notes: list[str] = field(default_factory=list)

    @property
    def wide(self) -> float:
        return float(self.ground[:, 0].max() - self.ground[:, 0].min())

    def at(self, points) -> np.ndarray:
        """Drawing units to metres, with the strips exactly as wide as they are written."""
        p = (np.asarray(points, float).reshape(-1, 2) - self.corner) * self.unit
        if self.fit:
            drawn, right = self.fit
            inside = np.interp(p[:, 0], drawn, right)
            p[:, 0] = np.where(p[:, 0] < drawn[0], p[:, 0] - drawn[0] + right[0], np.where(
                p[:, 0] > drawn[-1], p[:, 0] - drawn[-1] + right[-1], inside))
        return p

    def share(self, size: tuple[float, float], count: int) -> float:
        """How much of the sheet it takes, or of the ``count`` things drawn on it."""
        p = np.array([i.pts[0] for i in self.items if i.pts] or [self.corner])
        return max(float(np.prod(np.ptp(p, axis=0)) / (size[0] * size[1])),
                   0.25 * len(self.items) / max(count, 1))

    def level(self, y: float) -> float:
        return y + (self.datum or 0.0)

    def height(self, x: float) -> float:
        """Of the ground, the highest one where a kerb stands."""
        cut = LineString(self.ground).intersection(
            LineString([(x, -1e4), (x, 1e4)]))
        return cut.bounds[3] if not cut.is_empty else float(
            self.ground[np.abs(self.ground[:, 0] - x).argmin(), 1])

    def wet(self, water) -> Polygon:
        """The water between its surface and the ground."""
        a, b, top = water
        if not np.isfinite([a, b, top]).all() or a >= b:
            raise DrawingError("Give the water limits from left to right and a finite level.")
        line = shapely.clip_by_rect(LineString(self.ground), a, -1e4, b, top + 1e-6)
        parts = [np.array(g.coords) for g in getattr(line, "geoms", [line]) if len(g.coords) > 1]
        shapes = [Polygon([*p, (p[-1][0], top), (p[0][0], top)]).buffer(0) for p in parts]
        return shapely.union_all(shapes) if shapes else Polygon()


def find(items: list) -> list[Section]:
    """All sections on a sheet, from the top down."""
    texts = [i for i in items if i.kind == "text" and i.text.strip() and i.h > 0]
    marks = [m for t in texts if (m := value_of(t.text)) is not None]
    words = " ".join(t.text for t in texts)
    if len(marks) < 2 and not _TITLE.search(words):
        return []
    grounds = _grounds(items, texts)
    if not grounds:
        return []
    boxes = _boxes(items)
    tried = [_section(g, *_owned(items, boxes, g, grounds)) for g in grounds]
    out = [made for made in tried if made]
    # A line that proves nothing, like a dimension line with its ticks, may have taken the sizes
    # of the real ground line. What is left tries again without it.
    right = [g for g, made in zip(grounds, tried) if made]
    again = [(made, g) for g, first in zip(grounds, tried) if not first
             and (made := _section(g, *_owned(items, boxes, g, right)))]
    for made, line in sorted(again, key=lambda a: -a[0].agree):
        if not any(_same_place(line, g) for g in right):
            out.append(made)
            right.append(line)
    _titles(out, texts)
    out.sort(key=lambda s: -s.corner[1])
    for n, made in enumerate(out, 1):
        made.title = made.title or f"Section {n}"
        _remarks(made)
    return out


def value_of(text: str) -> float | None:
    found = _LEVEL.search(text) or _LEVEL_AFTER.search(text)
    if not found:
        return None
    sign, number, unit = found.groups()
    if not unit and number.isdecimal():
        return None  # +450 without a unit: metres or millimetres
    value = _metres(number, unit)
    return -value if value is not None and sign in ("-", "−") else value


def _metres(number: str, unit: str | None) -> float | None:
    unit = (unit or "").lower()
    grouped = unit == "mm" and re.fullmatch(r"\d{1,3},\d{3}", number)
    number = number.replace(",", "" if grouped else ".")
    if unit in ("", "m", "mt", "mts", "mtr", "cm", "mm"):
        return float(number) / {"mm": 1000, "cm": 100}.get(unit, 1)
    mm = parse_length(number + unit)
    return mm / 1000 if mm is not None else None


# --------------------------------------------------------------------------- #
# The ground line, and what belongs to it
# --------------------------------------------------------------------------- #


def _grounds(items: list, texts: list) -> list[np.ndarray]:
    """Long lines from left to right that are neither straight nor closed."""
    usual = float(np.median([t.h for t in texts])) if texts else 1.0
    groups = defaultdict(list)
    for i in items:
        if i.kind == "poly" and not i.closed and not i.filled and not i.dashed and len(i.pts) > 1:
            groups[i.src, i.pen].append(np.array(i.pts))
    found = []
    for lines in groups.values():
        wide = np.array([np.ptp(p[:, 0]) for p in lines])
        if wide.sum() < 60 * usual:
            continue
        keep = np.argsort(-wide)[:500]
        found += [c for c in _chains([lines[n] for n in keep], usual) if _is_ground(c, usual)]
    found.sort(key=lambda c: -np.ptp(c[:, 0]))
    out: list[np.ndarray] = []
    for line in found:  # the same ground drawn twice, or a layer under it
        own = LineString(line)
        if not any(own.distance(LineString(o)) < 2 * usual and _shared(line, o) > 0.5 for o in out):
            out.append(line)
    return out[:12]


def _shared(a: np.ndarray, b: np.ndarray) -> float:
    low, high = max(a[:, 0].min(), b[:, 0].min()), min(a[:, 0].max(), b[:, 0].max())
    return (high - low) / max(np.ptp(a[:, 0]), 1e-9)


def _chains(lines: list[np.ndarray], reach: float) -> list[np.ndarray]:
    """Lines whose ends meet, as one line. The nearest ends are joined first."""
    ends = np.array([[p[0], p[-1]] for p in lines]).reshape(-1, 2)
    tree = shapely.STRtree(shapely.points(ends))
    pairs = tree.query(shapely.points(ends), predicate="dwithin", distance=reach)
    one, two = pairs[:, (pairs[0] < pairs[1]) & (pairs[0] // 2 != pairs[1] // 2)]
    gaps = np.hypot(*(ends[one] - ends[two]).T)
    nearest = np.argsort(gaps, kind="stable")
    mate: dict[int, int] = {}
    root = list(range(len(lines)))

    def top(n):
        while root[n] != n:
            n = root[n]
        return n

    for a, b in zip(one[nearest].tolist(), two[nearest].tolist()):
        if a in mate or b in mate or top(a // 2) == top(b // 2):
            continue
        mate[a], mate[b] = b, a
        root[top(a // 2)] = top(b // 2)
    out, done = [], set()
    for start in (e for e in range(2 * len(lines)) if e not in mate):
        if start // 2 in done:
            continue
        chain, end = [], start
        while True:
            n = end // 2
            done.add(n)
            chain.append(lines[n] if end % 2 == 0 else lines[n][::-1])
            end = mate.get(end ^ 1)
            if end is None:
                break
        out.append(np.vstack(chain))
    return out


def _is_ground(line: np.ndarray, usual: float) -> bool:
    if line[0, 0] > line[-1, 0]:
        line = line[::-1]
    step = np.diff(line[:, 0])
    wide, high = np.ptp(line[:, 0]), np.ptp(line[:, 1])
    return (wide > 60 * usual and 0.3 * usual < high < 0.5 * wide
            and -step[step < 0].sum() < 0.02 * wide)


def _same_place(a: np.ndarray, b: np.ndarray) -> bool:
    gap = max(a[:, 1].min() - b[:, 1].max(), b[:, 1].min() - a[:, 1].max())
    return _shared(a, b) > 0.5 and gap < 0.2 * np.ptp(b[:, 0])


def _boxes(items: list) -> np.ndarray:
    points = [np.array(i.pts if i.kind in ("poly", "text") else i.outline_points())
              for i in items]
    boxes = np.array([[*p.min(0), *p.max(0)] if len(p) else [np.nan] * 4 for p in points])
    for n, i in enumerate(items):
        if i.kind == "text":
            x, y = i.text_center()
            half = np.array([i.w, i.h] if abs(np.cos(np.radians(i.rot))) > 0.7 else [i.h, i.w]) / 2
            boxes[n] = [x - half[0], y - half[1], x + half[0], y + half[1]]
    return boxes


def _owned(items: list, boxes: np.ndarray, line: np.ndarray,
           others: list[np.ndarray]) -> tuple[list, list]:
    """What hangs together with a ground line, and the words near it."""
    (x0, y0), (x1, y1) = line.min(0), line.max(0)
    wide = x1 - x0
    middle = (boxes[:, :2] + boxes[:, 2:]) / 2
    across, high = boxes[:, 2] - boxes[:, 0], boxes[:, 3] - boxes[:, 1]
    around = (boxes[:, 0] < x0) & (boxes[:, 2] > x1) & (high > 0.5 * wide)
    level = (across > 1.6 * wide) & (high < 0.02 * wide)
    near = ((middle[:, 0] > x0 - 0.2 * wide) & (middle[:, 0] < x1 + 0.2 * wide)
            & (middle[:, 1] > y0 - 0.35 * wide) & (middle[:, 1] < y1 + 0.35 * wide)
            & ~around & ~level)
    # Another ground line above or below takes what is nearer to it.
    own = np.maximum(np.maximum(y0 - middle[:, 1], middle[:, 1] - y1), 0)
    for other in others:
        (u0, v0), (u1, v1) = other.min(0), other.max(0)
        if other is not line and min(u1, x1) - max(u0, x0) > 0:
            near &= own <= np.maximum(np.maximum(v0 - middle[:, 1], middle[:, 1] - v1), 0)
    chosen = np.flatnonzero(near)
    if not len(chosen):
        return [], []
    together = _connected(boxes[chosen], line, 0.018 * wide)
    # A note about a slope floats above the road, with its arrow.
    spots = [boxes[n] + np.array([-1, -1, 1, 1]) * 4 * items[n].h for n in chosen
             if items[n].kind == "text" and _SLOPE.search(items[n].text)
             and x0 < middle[n, 0] < x1 and middle[n, 1] > y0]
    for u0, v0, u1, v1 in spots:
        b = boxes[chosen]
        together |= (b[:, 0] > u0) & (b[:, 1] > v0) & (b[:, 2] < u1) & (b[:, 3] < v1)
    return ([items[n] for n in chosen[together]],
            [items[n] for n in chosen if items[n].kind == "text"])


def _connected(boxes: np.ndarray, line: np.ndarray, reach: float) -> np.ndarray:
    """Which boxes hang together with the line, over gaps of up to ``reach``.

    On squared paper: every box colours its squares, and squares that touch are one thing.
    """
    corner = np.minimum(boxes[:, :2].min(0), line.min(0)) - reach
    cells = ((boxes - np.tile(corner, 2)) / reach).astype(int)
    size = np.maximum(cells[:, 2:].max(0), ((line.max(0) - corner) / reach).astype(int)) + 2
    paper = np.zeros((size[0] + 1, size[1] + 1), int)
    for x, y, sign in ((0, 1, 1), (2, 1, -1), (0, 3, -1), (2, 3, 1)):
        np.add.at(paper, (cells[:, x] + (x == 2), cells[:, y] + (y == 3)), sign)
    dark = (paper.cumsum(0).cumsum(1) > 0).astype(np.uint8)
    run = LineString(line).segmentize(reach / 2)
    seat = ((shapely.get_coordinates(run) - corner) / reach).astype(int)
    dark[seat[:, 0], seat[:, 1]] = 1
    _, names = cv2.connectedComponents(dark, connectivity=8)
    mine = np.unique(names[seat[:, 0], seat[:, 1]])
    return np.isin(names[cells[:, 0], cells[:, 1]], mine)


def _titles(sections: list[Section], texts: list) -> None:
    """The nearest words with "section" in them, under the drawing or over it."""
    names = [t for t in texts if _TITLE.search(t.text) and len(t.text) < 80]
    offers = []
    for s, made in enumerate(sections):
        x0, y0 = made.corner
        x1, y1 = x0 + made.wide / made.unit, y0 + np.ptp(made.ground[:, 1]) / made.unit
        for n, t in enumerate(names):
            x, y = t.text_center()
            if x0 - 0.1 * (x1 - x0) < x < x1 + 0.1 * (x1 - x0):
                off = max(y0 - y, 1.5 * (y - y1), 0)  # a title usually stands below
                if off < 0.6 * (x1 - x0):
                    offers.append((off / t.h ** 0.5, s, n))
    used = set()
    for _, s, n in sorted(offers):
        if not sections[s].title and n not in used:
            sections[s].title = " ".join(names[n].text.split())
            used.add(n)


# --------------------------------------------------------------------------- #
# How big it is
# --------------------------------------------------------------------------- #


def _section(line: np.ndarray, items: list, texts: list) -> Section | None:
    if line[0, 0] > line[-1, 0]:
        line = line[::-1]
    corner = (float(line[0, 0]), float(line[:, 1].min()))
    edges = _edges(line, items)
    widths = _widths(edges, texts)
    marks = _marks(line, items, texts)
    fit = _level_fit(marks)
    if widths:
        unit = widths["unit"]
        proof = f"{widths['agree']} written widths fit the drawing"
    elif fit:
        unit = fit["unit"]
        proof = f"{fit['agree']} of {len(marks)} written levels fit the drawing"
    else:
        return None
    made = Section("", unit, corner, (line - corner) * unit, items=items, proof=proof,
                   agree=(widths or fit)["agree"])
    _levels(made, marks, fit, line)
    if widths:
        _strips(made, widths, edges, items, texts)
    else:
        made.notes.append("Widths are not written here. Lengths use the size that the levels "
                          "prove for the heights.")
    _slopes(made, texts)
    _water(made, items)
    _exact(made)
    return made


def _exact(made: Section) -> None:
    """What is written counts, and paper is only exact to a centimetre or two."""
    if made.strips and all(s.written is not None for s in made.strips):
        drawn = [made.strips[0].a, *(s.b for s in made.strips)]
        right = drawn[0] + np.cumsum([0.0, *(s.written for s in made.strips)])
        made.fit = (drawn, right.tolist())
        x = made.ground[:, 0]
        made.ground[:, 0] = x + np.interp(x, drawn, right - drawn)
        for strip, a, b in zip(made.strips, right, right[1:]):
            strip.a, strip.b = float(a), float(b)
    for level in made.levels:
        want = level.written - made.datum
        if abs(level.drawn - level.written) < CLOSE:
            made.ground[np.abs(made.ground[:, 1] - want) < CLOSE / 2, 1] = want
            level.y, level.drawn = want, level.written
    for n, (a, b, top) in enumerate(made.water):
        near = [v.y for v in made.levels if abs(v.y - top) < CLOSE]
        made.water[n] = (a, b, near[0] if near else top)


def _edges(line: np.ndarray, items: list) -> dict:
    """Upright lines that go down from the ground: the sides of the strips."""
    wide, low = np.ptp(line[:, 0]), line[:, 1].min()
    seat, slack = LineString(line), 0.002 * wide
    found = []
    for i in items:
        if i.kind != "poly":
            continue
        for a, b in i.segments():
            if abs(a[0] - b[0]) > 0.1 * slack or abs(a[1] - b[1]) < 0.02 * wide:
                continue
            top, end = max(a[1], b[1]), min(a[1], b[1])
            if end < low and top > low - slack and (
                    seat.distance(shapely.Point(a[0], top)) < 2 * slack or top > low):
                found.append((a[0], end))
    if not found:
        return {}
    found.sort()
    groups = [[found[0]]]
    for x, y in found[1:]:
        if x - groups[-1][-1][0] < slack:
            groups[-1].append((x, y))
        else:
            groups.append([(x, y)])
    places = [float(np.median([x for x, _ in g])) for g in groups]
    return {"x": places, "low": float(np.median([y for _, y in found]))}


def _widths(edges: dict, texts: list) -> dict | None:
    """The size at which most strips have the width that is written near them."""
    if len(edges.get("x", ())) < 4:
        return None
    x = np.array(edges["x"])
    numbers = [(t.text_center(), v, t.h) for t in texts
               if (v := _width(t.text)) and t.text_center()[1] < edges["low"] + 2 * t.h]
    if len(numbers) < 3:
        return None
    steps = np.diff(x)
    best = None
    for unit in {round(v / s, 7) for _, v, _ in numbers for s in steps if s > 0}:
        used, pairs = set(), {}
        fits = sorted((abs(p[0] - (x[n] + x[n + 1]) / 2), n, k)
                      for n, step in enumerate(steps) for k, (p, v, _) in enumerate(numbers)
                      if abs(v - step * unit) < max(0.006 * step * unit, 0.2 * unit)
                      and abs(p[0] - (x[n] + x[n + 1]) / 2) < 1.2 * step + 0.03 * (x[-1] - x[0]))
        for _, n, k in fits:  # the nearest number first
            if n not in pairs and k not in used:
                used.add(k)
                pairs[n] = numbers[k][1]
        share = sum(steps[n] for n in pairs) / (x[-1] - x[0])
        off = sum(abs(steps[n] * unit - v) for n, v in pairs.items()) / max(len(pairs), 1)
        if best is None or (len(pairs), share, -off) > best[0]:
            best = ((len(pairs), share, -off), unit, pairs, used)
    (agree, share, _), _, pairs, used = best
    if agree < 3 or share < 0.6 or len({round(v, 3) for v in pairs.values()}) < 2:
        return None
    # All strips together give a finer size than the one strip that suggested it.
    drawn = np.array([steps[n] for n in pairs])
    unit = float(sum(pairs.values()) / drawn.sum())
    wide = float(x[-1] - x[0])
    whole = [v for _, v, _ in numbers if abs(v - wide * unit) < 0.004 * v
             and v > 1.5 * max(pairs.values())]
    # Numbers that fit nothing but stand where a width stands are mistakes on the sheet.
    row = float(np.median([numbers[k][0][1] for k in used]))
    left = [n for k, n in enumerate(numbers) if k not in used]
    doubt = {n: v for n, step in enumerate(steps) if n not in pairs for p, v, h in left
             if abs(p[1] - row) < h and abs(p[0] - (x[n] + x[n + 1]) / 2) < 0.3 * step}
    if not whole:
        whole = [v for p, v, h in left if abs(p[1] - row) > h
                 and abs(p[0] - (x[0] + x[-1]) / 2) < 0.03 * wide and 0.7 < v / wide / unit < 1.4]
        agree -= bool(whole)
    return {"unit": unit, "agree": agree + bool(whole), "pairs": pairs, "doubt": doubt,
            "total": whole[0] if whole else None}


def _width(text: str) -> float | None:
    """Metres. A bare whole number of three digits or more is in millimetres."""
    found = re.fullmatch(rf"({_NUMBER})\s*({_UNIT})?\.?", text.strip(), re.I)
    if not found:
        return None
    unit = found[2]
    if not unit and found[1].isdecimal() and float(found[1]) >= 100:
        unit = "mm"
    return _metres(found[1], unit) or None


def _marks(line: np.ndarray, items: list, texts: list) -> list[dict]:
    """Written levels with the heights of the lines they may stand at."""
    flat = np.array([[min(a[0], b[0]), max(a[0], b[0]), a[1]] for i in items if i.kind == "poly"
                     for a, b in i.segments() if abs(a[1] - b[1]) < 0.02 * abs(a[0] - b[0])
                     ] or [[0.0, 0.0, 0.0]])
    out = []
    for t in texts:
        value = value_of(t.text)
        if value is None:
            continue
        x, y = t.pts[0]
        name = _LEVEL.sub("", _LEVEL_AFTER.sub("", t.text)).strip(" :=-")
        above = [o for o in texts if o is not t and value_of(o.text) is None
                 and 0.5 * t.h < o.pts[0][1] - y < 3 * t.h and abs(o.pts[0][0] - x) < 3 * t.h]
        if not name and above:
            name = min(above, key=lambda o: o.pts[0][1]).text.strip()
        near = flat[(flat[:, 0] < x + t.w + 2 * t.h) & (flat[:, 1] > x - 4 * t.h)
                    & (flat[:, 2] > y - 2.5 * t.h) & (flat[:, 2] < y + 4.5 * t.h)
                    & (flat[:, 1] - flat[:, 0] > 1.5 * t.h)]
        places = sorted({round(float(v), 2) for v in near[:, 2]})
        if places:
            middle = (line[:, 0].min() + line[:, 0].max()) / 2
            out.append({"name": " ".join(name.split()), "value": value, "places": places,
                        "text": y + t.h / 2, "side": 1 if x > middle else -1, "h": t.h,
                        "box": (x - 6 * t.h, y - 2.5 * t.h, x + max(t.w, 18 * t.h), y + 4.5 * t.h)})
    return out


def _level_fit(marks: list[dict]) -> dict | None:
    """The size and the zero height with which most levels stand where they should."""
    best = None
    for one, two in combinations(marks, 2):
        rise = two["value"] - one["value"]
        if abs(rise) < 0.2:
            continue
        for a in one["places"]:
            for b in two["places"]:
                if (b - a) * rise <= 0:
                    continue
                unit = rise / (b - a)
                zero = one["value"] - a * unit
                got = [(m, p) for m in marks
                       if (p := min(m["places"], key=lambda p: abs(p * unit + zero - m["value"])))
                       is not None and abs(p * unit + zero - m["value"]) < max(0.12 * unit, 0.004)]
                kinds = len({m["value"] for m, _ in got})
                off = sum(abs(p * unit + zero - m["value"]) for m, p in got) / unit
                near = sum(abs(p - m["text"]) / m["h"] for m, p in got)
                rank = (kinds, len(got), -round(near + 5 * off, 3))
                if best is None or rank > best[0]:
                    best = (rank, got)
    if not best or best[0][0] < 3:  # two levels always fit; the third one proves it
        return None
    # All marks of a sheet are made alike, so the text stands equally far from its line.
    usual = float(np.median([(p - m["text"]) / m["h"] for m, p in best[1]]))
    for m in marks:
        m["places"] = [min(m["places"], key=lambda p: abs((p - m["text"]) / m["h"] - usual))]
    good = [(m, p) for m, p in best[1] if abs(m["places"][0] - p) < 0.1 * m["h"]]
    if len({m["value"] for m, _ in good}) < 3:
        return None
    unit, zero = np.polyfit([p for _, p in good], [m["value"] for m, _ in good], 1)
    return {"unit": float(unit), "zero": float(zero), "agree": len(good)}


# --------------------------------------------------------------------------- #
# What is in it
# --------------------------------------------------------------------------- #


def _levels(made: Section, marks: list[dict], fit: dict | None, line: np.ndarray) -> None:
    """Heights on the ground get a level. A mark drawn elsewhere is moved or wrong."""
    if not marks:
        return
    steps = made.ground[:, 1]
    low = made.corner[1]

    def at(place):
        return (place - low) * made.unit

    def on_ground(y):
        return float(np.abs(steps - y).min()) < 0.02

    if fit and abs(fit["unit"] / made.unit - 1) < 0.02:
        made.datum = fit["zero"] + low * fit["unit"]
    else:
        # Too few levels for a proof: the zero that puts most of them on the ground.
        votes = []
        for m in marks:
            for p in m["places"]:
                datum = m["value"] - at(p)
                hits = [on_ground(o["value"] - datum) for o in marks]
                votes.append((on_ground(at(p)) + sum(hits), -abs(p - m["text"]), datum))
        best = max(votes)
        if best[0] < min(3, len(marks) + 1):
            made.notes.append("The written levels do not fit the ground line, so heights are "
                              "counted from its lowest point.")
            return
        made.datum = best[2]
    for m in marks:
        want = m["value"] - made.datum
        y = min((at(p) for p in m["places"]), key=lambda y: abs(y - want))
        if abs(y - want) >= CLOSE:
            y = at(min(m["places"], key=lambda p: abs(p - m["text"] - 0.6 * m["h"])))
        level = Level(m["name"], m["value"], y, m["side"], m["box"], round(y + made.datum, 2))
        if abs(y - want) >= CLOSE and on_ground(want) and not on_ground(y):
            level.moved, level.y, level.drawn = True, want, m["value"]
        made.levels.append(level)


def _strips(made: Section, widths: dict, edges: dict, items: list, texts: list) -> None:
    x = (np.array(edges["x"]) - made.corner[0]) * made.unit
    made.total = widths["total"]
    made.bottom = (edges["low"] - made.corner[1]) * made.unit
    made.strips = [Strip("", float(a), float(b), widths["pairs"].get(n),
                         doubt=widths["doubt"].get(n))
                   for n, (a, b) in enumerate(zip(x, x[1:]))]
    top = made.corner[1] + np.ptp(made.ground[:, 1]) / made.unit
    names: dict[int, list] = defaultdict(list)
    for t in texts:
        if not re.search(r"[A-Za-z]{2}", t.text) or value_of(t.text) is not None or \
                _TITLE.search(t.text) or _SLOPE.search(t.text):
            continue
        cy = t.text_center()[1]
        if not edges["low"] - 14 * t.h < cy < top:
            continue
        for word, px in _words(t):
            place = (px - made.corner[0]) * made.unit
            for n, strip in enumerate(made.strips):
                if strip.a <= place < strip.b:
                    names[n].append((-round(cy / t.h), px, word))
    for n, found in names.items():
        made.strips[n].name = " ".join(word for *_, word in sorted(found))
    for strip in made.strips:
        best = 0.0
        for i in items:
            if not i.filled or i.kind != "poly" or not i.fill and not i.pen:
                continue
            p = (np.array(i.pts) - made.corner) * made.unit
            low, high = p.min(0), p.max(0)
            both = min(high[0], strip.b) - max(low[0], strip.a)
            size = both * (high[1] - low[1])
            if both > 0.8 * (strip.b - strip.a) and high[0] - low[0] < 1.2 * (
                    strip.b - strip.a) and high[1] > made.height((strip.a + strip.b) / 2) - 0.3 \
                    and size > best:
                best, strip.color = size, i.fill or i.pen


def _words(text) -> list[tuple[str, float]]:
    """Each word with the middle of its place. CAD sometimes writes two names as one text."""
    if abs(np.cos(np.radians(text.rot))) < 0.7:
        return [(text.text.strip(), text.text_center()[0])]
    x, whole = text.pts[0][0], max(len(text.text), 1)
    return [(m[0], x + (m.start() + m.end()) / 2 / whole * text.w)
            for m in re.finditer(r"\S+", text.text)]


def _slopes(made: Section, texts: list) -> None:
    for t in texts:
        found = _SLOPE.search(t.text)
        if not found:
            continue
        x = (t.text_center()[0] - made.corner[0]) * made.unit
        run = made.ground
        for p, q in zip(run, run[1:]):
            if p[0] <= x <= q[0] and q[0] - p[0] > 0.5:
                drawn = abs(q[1] - p[1]) / (q[0] - p[0]) * 100
                written = float(found[1].replace(",", "."))
                made.slopes.append(Slope(float(x), written, round(float(drawn), 1)))
                break


def _water(made: Section, items: list) -> None:
    """Wide blue areas that lie on the ground, joined when they touch."""
    found = []
    for i in items:
        shade = re.search(r"([\d.]+),([\d.]+),([\d.]+)", i.fill or i.pen) if i.filled else None
        if not shade or i.kind != "poly" or len(i.pts) < 3:
            continue
        r, g, b = (float(v) for v in shade.groups())
        if b > r + 0.12 and b >= g:
            shape = Polygon((np.array(i.pts) - made.corner) * made.unit).buffer(0.02)
            if shape.bounds[2] - shape.bounds[0] > 0.1 * made.wide:
                found.append(shape)
    for part in shapely.get_parts(shapely.union_all(found)) if found else ():
        top = part.bounds[3] - 0.02
        made.water.append((part.bounds[0], part.bounds[2], float(top)))


def _remarks(made: Section) -> None:
    """What does not add up on the sheet itself."""
    for level in made.levels:
        if not level.moved and level.drawn is not None and abs(
                level.drawn - level.written) >= CLOSE:
            made.notes.append(f"Check the sheet: {level.name.lower() or 'a level'} is written "
                              f"{level.written:.3f} but drawn at {level.drawn:.2f}.")
    for strip in made.strips:
        if strip.doubt:
            made.notes.append(f"Check the sheet: {strip.name or 'a strip'} is written "
                              f"{strip.doubt:.3f} m but drawn {strip.b - strip.a:.2f} m wide.")
        elif strip.written is None:
            made.notes.append(f"{strip.name or 'A strip'} has no written width. It measures "
                              f"{strip.b - strip.a:.2f} m.")
    if made.strips and made.total:
        parts = sum(s.width for s in made.strips)
        sure = all(s.written is not None for s in made.strips)
        if abs(parts - made.total) > (0.0015 if sure else 0.005 * parts):
            made.notes.append(f"Check the sheet: the widths add up to {parts:.3f} m, but "
                              f"{made.total:.3f} m is written.")
    for slope in made.slopes:
        if abs(slope.drawn - slope.written) > 0.35:
            made.notes.append(f"Check the sheet: a slope of {slope.written:g}% is written where "
                              f"{slope.drawn:g}% is drawn.")


def scale_remark(sections: list[Section], items: list) -> list[str]:
    """The printed scale is often left over from another sheet."""
    texts = [i for i in items if i.kind == "text"]
    titles = [i for i in texts if _SCALE.search(i.text)]
    said = set()
    for t in texts:
        for ratio in _NOTE.findall(t.text):
            x, y = t.text_center()
            if any(np.hypot(x - o.text_center()[0], y - o.text_center()[1]) < 6 * max(t.h, o.h)
                   for o in titles):
                said.add(int(ratio))
    real = sorted({round(s.unit / POINT) for s in sections})
    if 0 in said:
        return ["Check the printed scale and replace the zero denominator."]
    if len(said) != 1 or not real or any(abs(r / n - 1) < 0.03 for r in real for n in said):
        return []
    drawn = " and ".join(f"1:{r}" for r in real)
    return [f"Check the sheet: it says 1:{said.pop()}, but at this paper size the sections are "
            f"drawn at about {drawn}. The written numbers were used, not the scale."]
