"""Work out real size from the sizes written on the drawing, and check them.

Every written dimension is matched to the line it belongs to. If enough of them agree on
one scale, that scale is proven by the drawing itself; anything that disagrees is
reported instead of being averaged in.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.strtree import STRtree

from .cad_export import _WALL_NAME
from .model import DIMS, Item, Pt

_FEET = r"(?P<ft>\d+(?:[.,]\d+)?)\s*(?:'|’|′|ft\b|feet\b)"
_INCH = r"(?:(?P<in>\d+(?:\.\d+)?)(?!\d))?(?:[\s-]*(?P<num>\d+)\s*/\s*(?P<den>\d+))?"
_MARK = r"""(?:"|”|″|''|in\b)"""
_FEET_INCHES = re.compile(rf"^{_FEET}[\s–-]*{_INCH}\s*{_MARK}?$", re.I)
_INCHES = re.compile(rf"^(?=\d){_INCH}\s*{_MARK}$", re.I)
_IMPERIAL_UNIT = re.compile(r"""['’′"”″]|(?:ft|feet|in)\b""", re.I)
_METRIC = re.compile(r"^(?P<value>\d+(?:[.,]\d+)?)\s*(?P<unit>mm|cm|m|mtr?s?\.?)?$", re.I)
_SUFFIX = re.compile(r"\s*(clr|clear|typ|min|max)\b\.?$", re.I)
_BOTH = re.compile(r"^([^\[\]()]+?)\s*[\[(]([^\[\]()]+)[\])]\s*(?:[a-z][a-z\s./]{0,24})?$", re.I)
_OR = re.compile(r"^([^\[\]()]+?)\s+or\s+([^\[\]()]+)$", re.I)
_PARTS = {"½": "1/2", "¼": "1/4", "¾": "3/4", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8"}
_HALVES = re.compile(f"[{''.join(_PARTS)}]")
_BY = re.compile(r"\s*[x×*]\s*", re.I)
_NOTE_RATIO = re.compile(r"(?<![\d.])1\s*:\s*(\d{1,5})(?!\d)")
_NOTE_IMPERIAL = re.compile(
    rf"(?<![\d.,])((?:\d+[\s-]+)?\d+\s*/\s*\d+|\d+(?:[.,]\d+)?)\s*{_MARK}\s*=\s*"
    rf"({_FEET}(?:[\s–-]*+(?=\d){_INCH}\s*{_MARK})?)",
    re.I,
)
FLOOR_TITLE = re.compile(
    r"\b(?:floor|level|storey|house|unit|stilt|basement|typical|flat|apartment|lvl)\b"
    r"[\w\s.,&()/-]*\b(?:plan|layout)\b|^\W*(?:floor\s*)?plan\W*$", re.I)
SIDE_TITLE = re.compile(
    r"\b(?:section|elevation|fa[cç]ade|detail|x-?section)s?\b|\b(?:site|key|roof|terrace|location|block)"
    r"[\w\s.-]*\b(?:plan|layout)\b", re.I)
_PAPER = {"A0": (1189, 841), "A1": (841, 594), "A2": (594, 420), "A3": (420, 297), "A4": (297, 210)}
_PAPER_NAME = re.compile(r"\b(A[0-4])\b")
MM_PER_POINT = 25.4 / 72
_COMMON_RATIOS = (5, 10, 20, 25, 48, 50, 64, 75, 96, 100, 125, 150, 192, 200, 250, 400, 500, 1000)


def both_ways(text: str):
    """The match of a length that is written twice, such as 5.05 [16'-7"] or 5.05 or 16'-7"."""
    return _BOTH.match(text.strip()) or _OR.match(text.strip())


def plain_fractions(text: str) -> str:
    return _HALVES.sub(lambda m: " " + _PARTS[m[0]], text)


def parse_length(text: str, bare: float | None = None) -> float | None:
    """A written length in millimetres, or None if the text is not one.

    ``bare`` is the size in mm of a number written without a unit, once that is known.
    """
    if len(text) > 256:  # bound numeric conversions and matching on damaged labels
        return None
    if both := both_ways(text):  # 5.05 [16'-7"]: metres and feet must say the same
        one, two = (parse_length(part) for part in both.groups())
        first, second = (bool(_IMPERIAL_UNIT.search(part)) for part in both.groups())
        if not one or not two or first == second or abs(one - two) > max(16, 0.012 * one):
            return None
        return one if second else two
    text = plain_fractions(text.replace("\u00a0", " ").replace(",", ".")).strip()
    text = _SUFFIX.sub("", text)
    match = _FEET_INCHES.match(text) or _INCHES.match(text)
    if match:
        inches = float(match["in"] or 0)
        if match["num"]:
            if int(match["den"]) == 0:
                return None
            inches += int(match["num"]) / int(match["den"])
        return (float(match.groupdict().get("ft", 0)) * 12 + inches) * 25.4 or None
    match = _METRIC.match(text)
    if match:
        raw, unit = match["value"].replace(",", "."), (match["unit"] or "").lower()
        value = float(raw)
        if unit == "mm":
            return value or None
        if unit == "cm":
            return value * 10 or None
        if unit:
            return value * 1000 or None
        if bare:
            return value * bare if 50 <= value * bare <= 200_000 else None
        if "." in raw and value <= 200:
            return value * 1000 if value >= 0.3 else None
        return value if 100 <= value <= 200_000 else None
    return None


def parse_room_size(text: str, bare: float | None = None) -> tuple[float, float] | None:
    parts = _BY.split(text.strip().strip("()[]").strip())
    if len(parts) != 2:
        return None
    a, b = (parse_length(part, bare) for part in parts)
    return (a, b) if a and b else None


def _notes(items: list[Item]) -> Counter:
    """Every scale written on the sheet, as mm of real size per PDF point, with its count."""
    found = Counter()
    for item in items:
        if item.kind != "text":
            continue
        for match in _NOTE_RATIO.finditer(item.text):
            if int(match[1]) in _COMMON_RATIOS:
                found[float(match[1]) * MM_PER_POINT] += 1
        for match in _NOTE_IMPERIAL.finditer(plain_fractions(item.text)):
            paper = parse_length(match[1] + '"')
            real = parse_length(match[2])
            if paper and real and math.isfinite(ratio := real / paper):
                found[ratio * MM_PER_POINT] += 1
    return found


def scale_note(items: list[Item], page: tuple[float, float] | None = None) -> float | None:
    """mm of real size per PDF point from a note such as "SCALE 1:100".

    With several on the sheet the one written far more often counts: 1:50 under every
    drawing, and a single 1:5 for the mortar.
    """
    most = _notes(items).most_common(2)
    if not most:
        return None
    if len(most) > 1 and (paper := _paper_note(items, page)):
        return paper
    if len(most) > 1 and most[0][1] < 3 * most[1][1]:
        titled = _title_notes(items)
        return next(iter(titled)) if len(titled) == 1 else None
    return most[0][0]


def _paper_note(items: list[Item], page: tuple[float, float] | None) -> float | None:
    """From "1:50 at A1, 1:100 at A3" the scale that belongs to the size of this page."""
    sheet = _sheet(page)
    if not sheet:
        return None
    texts = [i for i in items if i.kind == "text"]
    found: dict[str, set[float]] = {}
    for item in texts:
        notes = _notes([item])
        names = _PAPER_NAME.findall(item.text)
        ratios = [float(r) * MM_PER_POINT for r in _NOTE_RATIO.findall(item.text)]
        if not names and len(notes) == 1:  # the paper is a word of its own, just to the right
            right = item.pts[0][0] + item.w
            beside = [
                (other.pts[0][0] - right, other.text) for other in texts
                if len(other.text) < 12 and abs(other.pts[0][1] - item.pts[0][1]) < 0.5 * item.h
                and -item.h <= other.pts[0][0] - right <= 8 * item.h
            ]
            names = _PAPER_NAME.findall(min(beside)[1]) if beside else []
        if len(names) == len(ratios):
            for name, ratio in zip(names, ratios):
                found.setdefault(name, set()).add(ratio)
    # One paper size alone says nothing new: only a choice between several does.
    if len(found) < 2 or sheet not in found or len(found[sheet]) != 1:
        return None
    return next(iter(found[sheet]))


def _sheet(page: tuple[float, float] | None) -> str | None:
    """The name of the paper size of this page."""
    if not page:
        return None
    long, short = max(page) * MM_PER_POINT, min(page) * MM_PER_POINT
    return next((name for name, (a, b) in _PAPER.items()
                 if abs(long - a) <= 12 and abs(short - b) <= 12), None)


def _resized(items: list[Item], page: tuple[float, float] | None) -> float:
    """"1:100 @ A3" on a page of A1: the sheet was enlarged, so everything is twice as big."""
    names = {name for i in items if i.kind == "text" and _NOTE_RATIO.search(i.text)
             for name in _PAPER_NAME.findall(i.text)}
    sheet = _sheet(page)
    if len(names) != 1 or not sheet:
        return 1.0
    return _PAPER[names.pop()][0] / _PAPER[sheet][0]


def scale_bar(items: list[Item]) -> float | None:
    """mm of real size per unit from the numbers of a scale bar: 0 1 2 3 4 5, evenly spaced."""
    numbers = []
    for item in items:
        if item.kind == "text" and not item.rot and (
            found := re.fullmatch(r"(\d{1,3})\s*(m|metres?|meters?)?\.?", item.text.strip(), re.I)
        ):
            wide = item.w * len(found[1]) / max(len(item.text.strip()), 1)
            numbers.append((item.pts[0][1], item.pts[0][0] + wide / 2, int(found[1]), item.h))
    fits = []
    for y, x, value, high in numbers:
        if value:
            continue
        row = sorted((n[1], n[2]) for n in numbers
                     if abs(n[0] - y) <= 0.3 * high and abs(n[3] - high) <= 0.2 * high and n[1] > x)
        bar = [(x, 0)]
        for at, number in row:
            if number <= bar[-1][1]:
                break
            bar.append((at, number))
        if len(bar) < 4:
            continue
        step = (bar[-1][0] - x) / bar[-1][1]
        if all(abs(at - x - number * step) <= 0.6 * high for at, number in bar):
            fits.append(1000 / step)
    return fits[0] if fits and max(fits) <= 1.02 * min(fits) else None


def _title_notes(items: list[Item]) -> Counter:
    """The scales written in, or right beside, the titles of the floor plans."""
    texts = [i for i in items if i.kind == "text"]
    noted = [i for i in texts if len(i.text) < 40 and len(_notes([i])) == 1]
    found = Counter()
    for title in texts:
        if len(title.text) > 60 or not FLOOR_TITLE.search(title.text):
            continue
        if SIDE_TITLE.search(title.text):
            continue
        own = _notes([title])
        x, y = title.text_center()
        for note in () if own else noted:
            at = note.text_center()
            near = 0.5 * (title.w + note.w) + title.h
            if abs(at[1] - y) <= 4 * title.h and abs(at[0] - x) <= near:
                own += _notes([note])
        found += own
    return found


@dataclass
class _Row:
    """A straight line, with collinear pieces joined across the dimension text."""

    d: Pt
    offset: float
    start: float
    end: float
    ids: list[int]


@dataclass
class Match:
    text: Item
    value: float  # mm as written
    lengths: list[tuple[float, float, float, list[int]]]  # (length, start, end, line ids)
    d: Pt
    offset: float
    rows: list[float] = field(default_factory=list)  # one offset per candidate span


def _distinct(values: list[float], gap: float, most: int = 6) -> list[float]:
    """Nearest few positions; a tick and an extension line at one spot count once."""
    out: list[float] = []
    for value in sorted(values):
        if not out or value - out[-1] > gap:
            out.append(value)
        if len(out) == most:
            break
    return out


class _Lines:
    def __init__(self, items: list[Item]) -> None:
        rows = [
            (a[0], a[1], b[0], b[1], item.id)
            for item in items
            if item.kind == "poly"
            for a, b in item.segments()
        ]
        data = np.array(rows, dtype=float).reshape(-1, 5)
        self.a, self.b, self.ids = data[:, :2], data[:, 2:4], data[:, 4].astype(int)
        delta = self.b - self.a
        self.angle = np.arctan2(delta[:, 1], delta[:, 0]) % math.pi
        self.low, self.high = np.minimum(self.a, self.b), np.maximum(self.a, self.b)
        self.tree = STRtree(shapely.box(*self.low.T, *self.high.T))

    def near(self, low, high) -> "_Lines":
        """Only the lines whose box touches this one."""
        out = object.__new__(_Lines)
        keep = np.sort(self.tree.query(shapely.box(*low, *high)))
        for name in ("a", "b", "ids", "angle", "low", "high"):
            setattr(out, name, getattr(self, name)[keep])
        return out


def _match(text: Item, value: float, lines: _Lines) -> Match | None:
    if not len(lines.ids):
        return None
    angle = math.radians(text.rot) % math.pi
    d = (math.cos(angle), math.sin(angle))
    n = (-d[1], d[0])
    center = text.text_center()
    height = text.h
    # First the lines at the text, then all that meet those: a big sheet has 100 000 others.
    room = 0.75 * text.w + 2.3 * height
    at_text = lines.near(np.subtract(center, room), np.add(center, room))
    lean = np.abs((at_text.angle - angle + math.pi / 2) % math.pi - math.pi / 2)
    level_ones = lean < math.radians(0.5)
    if not level_ones.any():
        return None
    lines = lines.near(at_text.low[level_ones].min(0) - 2 * height,
                       at_text.high[level_ones].max(0) + 2 * height)
    turn = np.abs((lines.angle - angle + math.pi / 2) % math.pi - math.pi / 2)

    def project(points, axis):
        return (points[:, 0] - center[0]) * axis[0] + (points[:, 1] - center[1]) * axis[1]

    ta, tb = project(lines.a, d), project(lines.b, d)
    oa, ob = project(lines.a, n), project(lines.b, n)
    low, high = np.minimum(ta, tb), np.maximum(ta, tb)
    offset = (oa + ob) / 2

    along = (turn < math.radians(0.5)) & (np.abs(offset) < 2.2 * height)
    reach = 0.75 * text.w + 2 * height
    along &= (low < reach) & (high > -reach)
    lengths = []
    rows = []
    best_row = 0.0
    for row in np.unique(np.round(offset[along] / (0.05 * height))) * (0.05 * height):
        on_row = along & (np.abs(offset - row) < 0.06 * height)
        if not on_row.any():
            continue
        ids = sorted(set(lines.ids[on_row].tolist()))
        level = float(offset[on_row].mean())
        start, end = float(low[on_row].min()), float(high[on_row].max())
        # Where other lines (extension lines, ticks) meet this line.
        crossing = (turn > math.radians(20)) & (np.minimum(oa, ob) <= level + 0.35 * height) & (
            np.maximum(oa, ob) >= level - 0.35 * height
        )
        ca, cb = oa[crossing], ob[crossing]
        with np.errstate(divide="ignore", invalid="ignore"):
            k = np.where(ca != cb, (level - ca) / (cb - ca), 0.5)
        k = np.clip(k, 0, 1)
        at = ta[crossing] + (tb[crossing] - ta[crossing]) * k
        slack = 1.5 * height
        # Many offices draw the line a little past its end marks. The mark counts, not the stub.
        across = at[turn[crossing] > math.radians(80)]
        ends = [
            e for e in (start, end)
            if not len(across) or (gap := np.abs(across - e).min()) <= 0.08 * height
            or gap > 0.8 * height
        ]
        stops = [*ends, *at[(at >= start - slack) & (at <= end + slack)].tolist()]
        left = _distinct([-s for s in stops if s < -0.1 * height], 0.05 * height)
        right = _distinct([s for s in stops if s > 0.1 * height], 0.05 * height)
        for s in (-v for v in left):
            for e in right:
                length = e - s
                # Text sits near the middle, but drafters do nudge it.
                if abs(s + e) / 2 <= 0.1 * length + height:
                    lengths.append((length, s, e, ids))
                    rows.append(level)
                    best_row = level
    if not lengths:
        return None
    return Match(text, value, lengths, d, best_row, rows)


def lines_of(items: list[Item]) -> "_Lines":
    """All lines of a sheet, ready for ``stretches``."""
    return _Lines(items)


def stretches(text: Item, value: float, lines: "_Lines") -> list[dict]:
    """Every stretch between two marks of a line that this number could belong to: its length and
    place in units of the drawing, and how far the number is from its middle, in its height."""
    m = _match(text, value, lines)
    if m is None:
        return []
    c, n = text.text_center(), (-m.d[1], m.d[0])
    return [{"size": size, "off": abs(a + b) / 2 / text.h, "line": [
        (c[0] + t * m.d[0] + offset * n[0], c[1] + t * m.d[1] + offset * n[1])
        for t in (a, b)]}
        for (size, a, b, _), offset in zip(m.lengths, m.rows)]


def _has_unit(text: str) -> bool:
    return not re.fullmatch(r"\d+(?:[.,]\d+)?", text.strip())


def imperial(matches: list[Match]) -> bool:
    feet = sum(bool(_IMPERIAL_UNIT.search(m.text.text)) for m in matches)
    return feet > len(matches) / 2


def uses_units(matches: list[Match]) -> bool:
    return any(_has_unit(m.text.text) for m in matches)


def match_dimensions(items: list[Item], bare: float | None = None) -> list[Match]:
    lines = _Lines(items)
    out = []
    for item in items:
        if item.kind != "text":
            continue
        value = parse_length(item.text, bare)
        if value:
            match = _match(item, value, lines)
            if match:
                out.append(match)
    # On a feet-and-inches plan a bare 3068 is a door mark, not a length.
    united = [m for m in out if _has_unit(m.text.text)]
    return united if len(united) >= 0.5 * len(out) else out


def _swings(items: list[Item], mm_per_unit: float) -> int:
    """How many arcs would be the size of a door at this scale."""
    return sum(
        500 <= i.r * mm_per_unit <= 1300 for i in items
        if i.kind == "arc" and 60 <= (i.a1 - i.a0) % 360 <= 120
    )


def bare_unit(
    items: list[Item], matches: list[Match], declared: float | None
) -> tuple[float | None, bool]:
    """Are plain numbers such as 591 millimetres or centimetres? Returns (mm, certain).

    The numbers fit their lines either way, so something else has to decide: the
    printed scale, how large the numbers are, the size of the doors, then the file's own unit.
    """
    proven = consensus(matches)
    plain = [m for m in matches if not _has_unit(m.text.text) and m.value >= 100]
    whole = [m for m in plain if abs(m.value - float(m.text.text.replace(",", "."))) < 1e-6]
    if not proven or len(whole) < 0.5 * len(matches):
        return None, True
    mm, cm = proven[0], proven[0] * 10
    noted = [any(abs(n / size - 1) < 0.01 for n in _notes(items)) for size in (mm, cm)]
    if noted[0] != noted[1]:
        return (None if noted[0] else 10.0), True
    if sorted(m.value for m in whole)[len(whole) // 2] >= 2000:
        return None, True  # as centimetres the usual room would be 20 m long
    swings = _swings(items, mm), _swings(items, cm)
    if swings[0] != swings[1]:
        return (10.0, True) if swings[1] > swings[0] else (None, True)
    if declared:
        for unit, size in ((None, mm), (10.0, cm)):
            if abs(declared / size - 1) < 0.01:
                return unit, True
    if max(m.value for m in whole) < 2000:
        return 10.0, False
    return None, True


def consensus(matches: list[Match]) -> tuple[float, int] | None:
    """(mm per unit, dimensions agreeing) if the written sizes prove one scale."""
    # Wall thicknesses and other tiny sizes fit almost anything nearby, so they say little.
    long = [m for m in matches if m.value >= 300]
    if len(long) >= 4:
        matches = long
    votes = sorted(
        (math.log(m.value / length), i, length)
        for i, m in enumerate(matches)
        for length, *_ in m.lengths
    )
    if not votes:
        return None
    window = 0.004
    clusters = []
    end = 0
    for start in range(len(votes)):
        while end < len(votes) and votes[end][0] - votes[start][0] <= window:
            end += 1
        clusters.append((len({v[1] for v in votes[start:end]}), start, end))
    count, start, end = max(clusters, key=lambda c: c[0])
    middle = (votes[start][0] + votes[end - 1][0]) / 2
    rival = max(
        (c[0] for c in clusters if abs(votes[c[1]][0] - middle) > 3 * window), default=0
    )
    if count < 3 or count < 0.4 * len(matches):
        return None
    if count < 1.4 * rival:
        return _exact(matches)
    # Longer dimensions pin the scale down better, so they carry more weight.
    chosen = sorted(votes[start:end])
    total = sum(v[2] for v in chosen)
    running = 0.0
    for ratio, _, length in chosen:
        running += length
        if running >= total / 2:
            rough = math.exp(ratio)
            sharp = _exact(matches, rough)
            return (sharp[0] if sharp else rough), count
    return None


def _exact(matches: list[Match], near: float | None = None) -> tuple[float, int] | None:
    """The scale at which the sizes fit their lines best, to a millimetre.

    Ticks that stick out offer many wrong lengths, so many scales come close to many sizes. Only
    the true one meets most of them exactly. Every pair of a size and a length is tried,
    or with ``near`` only what is within half a percent of that scale.
    """
    if len(matches) < 6:
        return None
    most = max(len(m.lengths) for m in matches)
    lengths = np.full((len(matches), most), np.inf)
    for row, m in zip(lengths, matches):
        row[:len(m.lengths)] = [v[0] for v in m.lengths]
    values = np.array([m.value for m in matches])

    def off(size: float) -> np.ndarray:
        return np.abs(lengths * size - values[:, None]).min(axis=1)

    def worth(size: float) -> float:
        return float((1 / (1 + off(size) ** 2)).sum())

    long = np.argsort(-values)[:12]
    tries = np.unique((values[long, None] / lengths[long]).round(6))
    tries = tries[tries > 0]
    if near:
        tries = tries[np.abs(tries / near - 1) < 0.005]
        if not len(tries):
            return None
    marks = np.array([worth(t) for t in tries])
    best = float(tries[marks.argmax()])
    rival = marks[np.abs(tries / best - 1) > 0.002].max(initial=0)
    # Fit all the sizes that agree together; a long one says more than a short one.
    apart = np.abs(lengths * best - values[:, None])
    pick = lengths[np.arange(len(values)), apart.argmin(axis=1)]
    fits = apart.min(axis=1) <= 6
    count = int((apart.min(axis=1) <= 3).sum())
    if count < 5 or count < 0.5 * len(matches):
        return None
    if marks.max() < (1.1 * worth(near) if near else 1.6 * rival):
        return None
    return float((pick[fits] * values[fits]).sum() / (pick[fits] ** 2).sum()), count


def from_rooms(items: list[Item]) -> tuple[float, int, int, bool] | None:
    """(mm per unit, rooms agreeing, rooms with a size, no doubt) from sizes such as 3.50X3.00.

    Both sizes of a room must fit the lines round the text at one and the same scale, so each
    room is a proof by itself; several rooms together leave no doubt.
    """
    texts = [(i, size) for i in items if i.kind == "text" and (size := parse_room_size(i.text))
             and min(size) >= 800]
    if len(texts) < 4:
        return None
    lines = _Lines(items)
    ends = np.stack([lines.low, lines.high], axis=1)  # line, low or high, x or y
    size = ends[:, 1] - ends[:, 0]
    votes = []
    for n, (text, (one, two)) in enumerate(texts):
        center = np.array(text.text_center())
        spans = []
        for axis in (0, 1):  # upright lines left and right, then level lines below and above
            other = 1 - axis
            keep = (size[:, axis] < 0.01 * size[:, other]) & (size[:, other] >= 4 * text.h) & (
                ends[:, 0, other] <= center[other] + 3 * text.h) & (
                ends[:, 1, other] >= center[other] - 3 * text.h)
            at = ends[keep, 0, axis] - center[axis]
            sides = [_distinct(sorted((at[at > text.h] if side > 0 else -at[at < -text.h])
                                      .tolist()), 0.02 * text.h) for side in (-1, 1)]
            spans.append(np.array([a + b for a in sides[0][:6] for b in sides[1][:6]]))
        if text.rot % 180 > 45:
            spans.reverse()
        if not all(len(s) for s in spans):
            continue
        for wide, high in ((one, two), (two, one)) if abs(one - two) > 1 else ((one, two),):
            across, up = np.log(wide / spans[0]), np.log(high / spans[1])
            a, b = np.nonzero(np.abs(across[:, None] - up[None]) <= 0.008)
            votes += [((across[i] + up[j]) / 2, n, wide, high, spans[0][i], spans[1][j])
                      for i, j in zip(a, b)]
    if not votes:
        return None
    votes.sort()
    at, rooms = np.array([v[0] for v in votes]), [v[1] for v in votes]
    counts = [(len(set(rooms[i:np.searchsorted(at, v + 0.012)])), i) for i, v in enumerate(at)]
    most, first = max(counts, key=lambda c: c[0])
    last = np.searchsorted(at, at[first] + 0.012)
    middle = float(np.median(at[first:last]))
    rival = max((c for c, i in counts if abs(at[i] + 0.006 - middle) > 0.03), default=0)
    sure = most >= 4 and most >= 0.35 * len(texts) and most >= 1.6 * rival
    if not sure and (most < 8 or most < 0.45 * len(texts) or most < 1.35 * rival):
        return None
    # Every length in millimetres has the same small error, so long ones say more.
    value = math.exp(middle)
    for _ in range(3):
        best: dict[int, tuple] = {}
        for vote in votes[first:last]:
            wide, high, across, up = vote[2:]
            off = abs(across * value - wide) + abs(up * value - high)
            if vote[1] not in best or off < best[vote[1]][0]:
                best[vote[1]] = (off, wide, high, across, up)
        close = np.array(sorted(best.values())[:max(4, len(best) * 2 // 3)])
        value = float((close[:, 1:3] * close[:, 3:]).sum() / (close[:, 3:] ** 2).sum())
    return value, most, len(texts), sure


def snap_to_standard(mm_per_point: float) -> float:
    """A sheet at 1:99.98 was plotted at 1:100; use the exact figure."""
    ratio = mm_per_point / MM_PER_POINT
    for standard in _COMMON_RATIOS:
        if abs(ratio / standard - 1) < 0.0015:
            return standard * MM_PER_POINT
    return mm_per_point


_DXF_UNITS = {"millimetres": 1.0, "centimetres": 10.0, "metres": 1000.0, "inches": 25.4,
              "feet": 304.8}


def _likely_unit(items: list[Item], declared: float | None) -> str | None:
    """The unit that gives a normal building, when the file has none or an impossible one.

    Impossible means walls smaller than a hut or as long as a town.
    """
    ends = [p for i in items if i.kind == "poly" and _WALL_NAME.search(i.src) for p in i.pts]
    if not ends:
        return None
    xs, ys = zip(*ends)
    size = max(max(xs) - min(xs), max(ys) - min(ys))
    if not size or (declared and 1000 <= size * declared <= 1_000_000):
        return None
    fits = {u: abs(math.log(size * mm / 14_000)) for u, mm in _DXF_UNITS.items()
            if 2000 <= size * mm <= 300_000}
    return min(fits, key=lambda u: (-_swings(items, _DXF_UNITS[u]), fits[u]), default=None)


def find_scale(
    items: list[Item], matches: list[Match], declared: float | None, cad: bool = False,
    page: tuple[float, float] | None = None,
) -> dict:
    """Decide the scale. ``declared`` is a DXF's own unit; ``cad`` tells a DXF without one."""
    proven = consensus(matches)
    if declared:
        if proven and abs(proven[0] / declared - 1) > 0.01:
            return {
                "mm_per_unit": proven[0], "source": "dimensions", "agree": proven[1],
                "of": len(matches), "proven": True,
                "note": "The file's unit setting did not match its written sizes, "
                "so the written sizes were used.",
            }
        if not proven and _swings(items, declared) == 0:
            name, best = max(_DXF_UNITS.items(), key=lambda u: _swings(items, u[1]))
            if _swings(items, best) >= 2:
                return {
                    "mm_per_unit": best, "source": "note", "agree": 0, "of": len(matches),
                    "proven": False,
                    "note": f"The file's unit setting would make the doors the wrong size, so "
                    f"{name} were assumed. Check one known size.",
                }
        if not proven and not _swings(items, declared):
            better = _likely_unit(items, declared)
            if better:
                return {
                    "mm_per_unit": _DXF_UNITS[better], "source": "note", "agree": 0,
                    "of": len(matches), "proven": False,
                    "note": f"The file's unit setting would make the building an impossible size, "
                    f"so {better} were assumed. Check one known size.",
                }
        return {
            "mm_per_unit": declared, "source": "file", "agree": proven[1] if proven else 0,
            "of": len(matches), "proven": True, "note": "",
        }
    noted = None if cad else scale_note(items, page)
    if proven:
        value = proven[0] if cad else snap_to_standard(proven[0])
        note = ""
        if noted and abs(noted / value - 1) > 0.01:
            note = "The scale note on the sheet does not match the written sizes. " \
                "The PDF was probably resized, so the written sizes were used."
        return {
            "mm_per_unit": value, "source": "dimensions", "agree": proven[1],
            "of": len(matches), "proven": True, "note": note,
        }
    rooms = from_rooms(items)
    if rooms:
        value = rooms[0] if cad else snap_to_standard(rooms[0])
        ratios = [r * MM_PER_POINT for r in _COMMON_RATIOS]
        close = min([*ratios, *([noted] if noted else [])], key=lambda r: abs(value / r - 1))
        if not cad and abs(value / close - 1) <= 0.004:
            value = close
        return {
            "mm_per_unit": value, "source": "rooms", "agree": rooms[1], "of": rooms[2],
            # A few rounded sizes can be half a percent off; a usual scale or many rooms not.
            "proven": rooms[3] and (rooms[1] >= 12 or value in ratios) or value == noted,
            "note": "Taken from the sizes written in the rooms. Check one known size."
            + (" The scale note on the sheet does not match them, so the PDF was probably resized."
               if noted and abs(noted / value - 1) > 0.01 else ""),
        }
    bar = scale_bar(items)
    if noted:
        fitted = noted * _resized(items, page)
        if bar:  # printed with the drawing, so it grew with it
            near = [v for v in (fitted, noted) if abs(bar / v - 1) <= 0.03]
            changed = "The page was resized after the scale was written. " * (
                not near or near[0] != noted)
            return {
                "mm_per_unit": near[0] if near else bar, "source": "bar", "agree": 0,
                "of": len(matches), "proven": bool(near),
                "note": changed + ("" if near else "Taken from the scale bar. Check one size."),
            }
        if fitted != noted:
            return {
                "mm_per_unit": fitted, "source": "note", "agree": 0, "of": len(matches),
                "proven": False,
                "note": "The scale was written for another paper size than this page has, so it "
                "was corrected. Check one known size.",
            }
        return {
            "mm_per_unit": noted, "source": "note", "agree": 0, "of": len(matches),
            "proven": False,
            "note": "Taken from the scale note only. PDFs are often resized when saved, "
            "so check one known size.",
        }
    if bar and not cad:
        ratios = [r * MM_PER_POINT for r in _COMMON_RATIOS]
        close = min(ratios, key=lambda r: abs(bar / r - 1))
        return {
            "mm_per_unit": close if abs(bar / close - 1) <= 0.015 else bar, "source": "bar",
            "agree": 0, "of": len(matches), "proven": False,
            "note": "Taken from the scale bar. Check one known size.",
        }
    unit = _likely_unit(items, None) if cad else None
    if unit:
        return {
            "mm_per_unit": _DXF_UNITS[unit], "source": "note", "agree": 0, "of": len(matches),
            "proven": False,
            "note": f"The file does not say its unit. From the size of the building, {unit} were "
            "assumed. Check one known size.",
        }
    return {"mm_per_unit": None, "source": "", "agree": 0, "of": len(matches), "proven": False,
            "note": "No scale could be proven from this drawing. Set one known size."}


def check_dimensions(matches: list[Match], mm_per_unit: float) -> tuple[list[dict], set[int]]:
    """Compare each written size with its measured line; also return dimension line ids."""
    results, used = [], set()
    for match in matches:
        length, start, end, ids = min(
            match.lengths, key=lambda c: abs(math.log(c[0] * mm_per_unit / match.value))
        )
        ok = abs(length * mm_per_unit - match.value) <= max(5.0, 0.004 * match.value)
        if not ok:  # report the span the text is centred on, not the nearest-looking number
            about = [c for c in match.lengths if abs(c[1] + c[2]) / 2 < 0.15 * match.text.h
                     and abs(c[0] * mm_per_unit / match.value - 1) <= 0.25]
            # Several rows share a middle: of those the one whose length is nearest was meant.
            length, start, end, ids = min(
                about, key=lambda c: abs(math.log(c[0] * mm_per_unit / match.value))
            ) if about else min(
                match.lengths, key=lambda c: (abs(c[1] + c[2]) / 2 + 0.05 * c[0])
            )
        measured = length * mm_per_unit
        # The span the words stand exactly in the middle of. It tells a wrong number that by
        # chance fits another span of the same row.
        middle = min(match.lengths, key=lambda c: (round(abs(c[1] + c[2]) / match.text.h, 1), c[0]))
        # A number far from any nearby line is a level or a door tag, not a bad dimension.
        if not ok and abs(measured / match.value - 1) > 0.25:
            continue
        if ok:
            used.update(ids)
        c, n = match.text.text_center(), (-match.d[1], match.d[0])
        offset = (match.rows[match.lengths.index((length, start, end, ids))]
                  if match.rows else match.offset)
        ends = [
            (
                c[0] + t * match.d[0] + offset * n[0],
                c[1] + t * match.d[1] + offset * n[1],
            )
            for t in (start, end)
        ]
        results.append(
            {"text": match.text.text, "id": match.text.id, "written": round(match.value, 1),
             "measured": round(measured, 1), "ok": ok, "line": ends,
             "off": round(abs(start + end) / 2 / match.text.h, 2),
             "middle": [round(abs(middle[1] + middle[2]) / 2 / match.text.h, 2),
                        round(middle[0] * mm_per_unit, 1)]}
        )
        match.text.layer = DIMS
    return results, used
