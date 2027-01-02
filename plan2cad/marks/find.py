"""From a marked picture to corrections: strokes and words that belong together, on the plan."""

import base64
import math
import re
import unicodedata
from dataclasses import dataclass, field

import cv2
import numpy as np

from .. import marking
from ..edit.say import apart
from ..model import Item
from ..paper import words
from . import ink, order, original, place
from .ink import Mark

LONGEST = 3400  # pixels; larger pictures are made smaller
SURE = 0.75  # reading below this has to be confirmed
_REMARK_ = re.compile(r"^(ok|okay|yes|no|good|fine|approved|noted|see|\?+|"
                       r"(pls |please )?check)\W*$", re.I)
_OUT = re.compile(r"delet|remov|omit|cancel|not req|no need|demol", re.I)
_SINGLE = set("xXoO0+-/\\|lI1CcQ()<>vV~_.,'\"")


@dataclass
class Note:
    """Words written close together."""

    lines: list
    box: tuple
    high: float  # of one line
    sure: float
    other: str = ""  # what it might say instead

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.lines)


@dataclass
class Group:
    """One correction: what was drawn and what was written with it. Places in metres."""

    parts: list[dict] = field(default_factory=list)
    text: str = ""
    read: float = 1.0
    box: list = field(default_factory=list)
    crop: str = ""
    high: float = 0.0  # of the writing
    other: str = ""  # the next best reading, if it is a possible one

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class Found:
    groups: list[Group]
    placed: place.Placed | None
    notes: list[str]
    overlay: str = ""
    lies: list = field(default_factory=list)  # the box of the overlay on the plan


def _far(box, p) -> float:
    dx = max(box[0] - p[0], 0, p[0] - box[2])
    dy = max(box[1] - p[1], 0, p[1] - box[3])
    return float(np.hypot(dx, dy))


def _between(a, b) -> float:
    dx = max(a[0] - b[2], b[0] - a[2], 0)
    dy = max(a[1] - b[3], b[1] - a[3], 0)
    return float(np.hypot(dx, dy))


def _around(boxes) -> tuple:
    b = np.array(boxes, float)
    return (*b[:, :2].min(0).tolist(), *b[:, 2:].max(0).tolist())


def _word_box(w) -> tuple:
    a, b = (w.wide, w.high) if not w.upright else (w.high, w.wide)
    return w.middle[0] - a / 2, w.middle[1] - b / 2, w.middle[0] + a / 2, w.middle[1] + b / 2


def _writing(soft: np.ndarray, shapes: list[Mark], names: tuple[str, ...] = (),
             over=lambda s: False) -> tuple[list[Note], list[Mark]]:
    """The words of the pen, and the shapes that are none. ``over``: whether a line runs over a
    printed word."""
    def picture(without):
        clean = soft.copy()
        for s in without:
            x0, y0, x1, y1 = s.box
            wide = cv2.dilate(np.pad(s.ink.astype(np.uint8), 3), np.ones((5, 5), np.uint8))
            a, b = max(0, 3 - y0), max(0, 3 - x0)
            part = clean[max(0, y0 - 3):y1 + 3, max(0, x0 - 3):x1 + 3]
            part[wide[a:a + part.shape[0], b:b + part.shape[1]] > 0] = 0
        return 255 - clean

    def read(gray):
        ys, xs = np.nonzero(gray < 128)
        if not len(xs):
            return []
        x0, y0 = max(0, xs.min() - 30), max(0, ys.min() - 30)
        part = gray[y0:ys.max() + 30, x0:xs.max() + 30]
        found = words.read(np.ascontiguousarray(part))
        for w in found:
            w.middle = (w.middle[0] + x0, w.middle[1] + y0)
        return found

    whole = picture([])
    first = [w for w in read(whole) if _meaning(w) and not _a_cross(w, shapes)]
    shapes = ink.crossed(_joined(_cut_free(_apart(shapes, first), first), first))
    big = [s for s in shapes if s.kind != "other" and s.size > 0.02 * max(soft.shape)]
    # Joined letters look like a stroke. Each one is read alone as well.
    doubt = [s for s in big if s.kind != "loop" and s.box[3] - s.box[1] < 0.06 * max(soft.shape)]
    alone = {id(s) for s, (text, sure) in zip(doubt, words.recognise(
        [_alone(soft, s) for s in doubt])) if sure > (0.75 if s.kind != "line" else 0.95)
        and sum(c.isalnum() for c in text) > 2}
    high = float(np.median([w.high for w in first])) if first else 0.0
    drawn, letters = [], []
    short = _pointers(shapes, first, high)
    for s in shapes:
        w = min(first, key=lambda w: _far(_word_box(w), s.middle), default=None)
        real = w is not None and sum(c.isalnum() for c in w.text) > 2 and w.sure > 0.7
        inside = w is not None and _inside(s.box, _word_box(w)) > (0.45 if real else 0.7)
        tall = s.box[3] - s.box[1]
        if w is not None and _no_letter(s, w) or s.kind == "line" and over(s):
            drawn.append(s)
            continue
        if id(s) in short:
            drawn.append(s)
        elif id(s) in alone or inside and tall < 1.5 * w.high and (
                s.kind != "cross" or len(w.text) > 2):
            letters.append(s)
        elif s in big or s.kind != "other" and (not high or s.size > 1.6 * high) or \
                s.kind == "cross" and s.sure > 0.85 and not real and not any(
                    o is not s and _between(s.box, o.box) < 0.8 * tall for o in shapes):
            drawn.append(s)
        else:
            letters.append(s)
    second = read(picture(drawn)) if drawn else first
    good = [w for w in second if _meaning(w) and not _a_cross(w, shapes)]
    _forgotten(picture(drawn), [s for s in letters if not high or
                                   s.box[3] - s.box[1] < 1.8 * high], good)
    _numbers(picture(drawn), good)
    lost = [s for s in letters if not any(_inside(s.box, _word_box(w)) > 0.5 for w in good)]
    drawn += [s for s in lost if s.kind in ("cross", "arrow", "loop")
              and s.size > (0.006 if s.kind == "cross" else 0.012) * max(soft.shape)
              or s.kind == "line" and s.size > max(0.8 * high, 0.006 * max(soft.shape))
              and s.sure > 0.6 and (s.size > 1.1 * high or not any(
                  _between(s.box, _word_box(w)) < 0.15 * w.high for w in good))]
    notes = _notes(good)
    notes = _again(picture(drawn), notes, names)
    unit = float(np.median([n.high for n in notes])) if notes else 0.012 * max(soft.shape)
    # What is neither a word nor a whole shape is still a mark of the pen, such as a cross of
    # which the print hides an arm. It is shown, not dropped.
    drawn += [_piece(s) for s in lost if not any(o is s for o in drawn)
              and _told_apart(s, notes, drawn, unit)]
    return notes, drawn


def _pointers(shapes: list[Mark], found: list, high: float) -> set[int]:
    """Short strokes that are no letters: they begin beside a word, outside of its line, and look
    like an arrow or a line to the network as well."""
    near = []
    for s in shapes if high else ():
        if s.kind not in ("arrow", "line") or not 0.6 * high < s.size <= 2.5 * high:
            continue
        w = min(found, key=lambda w: _between(s.box, _word_box(w)))
        b, x = _word_box(w), s.box
        row = min(b[3], x[3]) - max(b[1], x[1]) > 0.5 * (x[3] - x[1])
        stands = x[3] - x[1] > 1.2 * (x[2] - x[0])
        if w.sure > 0.5 and _between(x, b) < w.high and not (row and stands) and not any(
                _inside(x, _word_box(o)) > 0.3 for o in found):
            near.append(s)
    at = [ink.KINDS.index(k) for k in ("arrow", "line")]
    return {id(s) for s, p in zip(near, ink.looks([s.ink for s in near])) if p[at].sum() > 0.85}


def _piece(s: Mark) -> Mark:
    return Mark("other", s.box, s.ink, min(s.sure, 0.5), list(s.ends) if s.kind == "line" else [])


def _told_apart(s: Mark, notes: list[Note], drawn: list[Mark], unit: float) -> bool:
    """Whether a small piece is a mark of its own and not a dot of a letter, the end of another
    stroke or dirt."""
    return 0.35 * unit < s.size < 4 * unit and s.ink.sum() > 0.02 * unit * unit and not any(
        _between(s.box, n.box) < 0.4 * n.high for n in notes) and not any(
        _between(s.box, o.box) < 0.3 * unit for o in drawn)


def _apart(shapes: list[Mark], found: list) -> list[Mark]:
    """Gaps in a stroke are closed before this, and that also ties two arrows together whose tips
    come close. Strokes that are whole by themselves are taken apart again."""
    high = float(np.median([w.high for w in found])) if found else 0.0
    out = []
    for s in shapes:
        if not high or s.size < 2 * high:
            out.append(s)
            continue
        parts = [p for p in _pieces_of(s, s.ink) if p.ends and p.kind in ("arrow", "line")
                 and p.sure > 0.45 and p.size > 0.4 * high and not any(
                     _inside(p.box, _word_box(w)) > 0.5 for w in found)]
        # A shape that is nothing as a whole may be two short arrows just as well as two long ones.
        none = s.kind == "other"
        big = [p for p in _strokes(parts, high) if p.size > (0.9 if none else 1.5) * high]
        arrows = [p for p in big if p.kind == "arrow" and p.sure > (0.6 if none else 0.8)]
        # What looks like one good arrow is two only when both have a head of their own.
        whole = s.kind != "other" and s.sure >= 0.7
        if len(big) < 2 or len(arrows) < 1 + whole or len(arrows) == 1 and all(
                _goes_on(arrows[0], q) for q in big if q is not arrows[0]):
            out.append(s)
            continue
        rest = s.ink.copy()
        for p in big:
            x, y = p.box[0] - s.box[0], p.box[1] - s.box[1]
            rest[y:y + p.ink.shape[0], x:x + p.ink.shape[1]] &= ~p.ink.astype(bool)
        out += big + _pieces_of(s, rest)
    return out


def _joined(shapes: list[Mark], found: list) -> list[Mark]:
    """A pointer that a printed line cut in two is one pointer again. Letters stay as they are."""
    high = float(np.median([w.high for w in found])) if found else 0.0
    parts = [s for s in shapes if high and s.kind in ("arrow", "line") and s.ends and s.sure > 0.6
             and s.size > 0.3 * high and not any(
                 _inside(s.box, _word_box(w)) > 0.3 for w in found)]
    long = [s for s in parts if s.size > 1.5 * high]
    near = [s for s in parts if any(s is o or _between(s.box, o.box) < high for o in long)]
    if len(near) < 2:
        return shapes
    whole = _strokes(near, 0.5 * high)  # a printed line is no wide gap
    return [s for s in shapes if not any(s is o for o in near)] + whole


def _strokes(parts: list[Mark], high: float) -> list[Mark]:
    """Pieces that lie behind each other on one line, with a gap where a printed line ran, as one
    stroke again."""
    parts = list(parts)
    while True:
        for n, p in enumerate(parts):
            q = next((q for q in parts[n + 1:] if _in_line(p, q, 0.8 * high)), None)
            if q is None:
                continue
            a, b = min(((a, b) for a in p.ends for b in q.ends),
                       key=lambda e: math.dist(*e))
            x0, y0, x1, y1 = (round(v) for v in _around([p.box, q.box]))
            both = np.zeros((y1 - y0, x1 - x0), np.uint8)
            wide = max(2, round(min(float(o.ink.sum()) / max(o.size, 1) for o in (p, q))))
            cv2.line(both, *((round(e[0]) - x0, round(e[1]) - y0) for e in (a, b)), 1, wide)
            for o in (p, q):
                u, v = o.box[0] - x0, o.box[1] - y0
                both[v:v + o.ink.shape[0], u:u + o.ink.shape[1]] |= o.ink.astype(bool)
            one = ink.shape_of((x0, y0, x1, y1), both > 0)
            head = p if p.kind == "arrow" else q if q.kind == "arrow" else None
            if head and math.dist(head.ends[1], a if head is p else b) > 0.5 * head.size:
                line = q if head is p else p  # the rest of the shaft, behind the gap
                tail = max(line.ends, key=lambda e: math.dist(e, head.ends[1]))
                one = Mark("arrow", (x0, y0, x1, y1), both > 0, head.sure, [tail, head.ends[1]])
            if one.kind != ("arrow" if head else "line") or head and _far(
                    head.box, one.ends[1]) > 0.2 * high:  # the head stays where it was
                continue
            parts = [o for o in parts if o is not p and o is not q] + [one]
            break
        else:
            return parts


def _in_line(p: Mark, q: Mark, gap: float) -> bool:
    if p.kind == q.kind == "arrow":
        return False
    a, b = np.array(p.ends, float), np.array(q.ends, float)
    far = np.hypot(*(a[:, None] - b[None]).transpose(2, 0, 1))
    i, j = np.unravel_index(far.argmin(), far.shape)
    if far[i, j] > gap:
        return False
    one, two = a[i] - a[1 - i], b[1 - j] - b[j]
    one, two = one / max(np.hypot(*one), 1e-9), two / max(np.hypot(*two), 1e-9)
    return bool(one @ two > 0.94)


def _goes_on(arrow: Mark, line: Mark) -> bool:
    """Whether a line is the far end of this arrow, behind a gap in its shaft."""
    tail, tip = np.array(arrow.ends)
    ends = np.array(line.ends)
    return float(np.hypot(*(ends - tail).T).min()) < float(np.hypot(*(ends - tip).T).min())


def _cut_free(shapes: list[Mark], found: list) -> list[Mark]:
    """An arrow or a ring that touches its words is one piece of ink with them. What lies well
    outside of the words is a shape of its own again."""
    out = []
    for s in shapes:
        near = [w for w in found if not w.upright and w.sure > 0.7 and _between(
            s.box, _word_box(w)) == 0 and sum(c.isalnum() for c in w.text) > 1]
        w = max(near, key=lambda w: _shared(s.box, _word_box(w)), default=None)
        if w is None or s.kind != "other" and s.sure > 0.9 and _inside(
                s.box, _word_box(w)) < 0.4 and not _swallowed(s, w):
            out.append(s)
            continue
        x0, y0, x1, y1 = s.box
        more = 0.25 * w.high
        rows, cols = np.arange(y0, y1), np.arange(x0, x1)
        word = np.zeros(s.ink.shape, bool)
        for q in found:  # the words beside it may hang together with it as well
            if not q.upright and q.sure > 0.4 and any(ch.isalnum() for ch in q.text):
                a, b, c, d = _word_box(q)
                word |= ((rows >= b - more) & (rows <= d + more))[:, None] & (
                    (cols >= a - more) & (cols <= c + more))[None]
        # A straight stroke that is longer than a letter, above or below the word.
        long = [p for p in _pieces_of(s, s.ink) if p.kind == "line" and p.sure > 0.7
                and p.size > 1.3 * w.high and p.ink.sum() < 0.3 * w.high * p.size
                and p.box[2] - p.box[0] > 2.5 * (p.box[3] - p.box[1])
                and _far(_word_box(w), p.middle) < 0.8 * w.high]
        free = s.ink.copy()
        for p in long:
            u, v = p.box[0] - x0, p.box[1] - y0
            free[v:v + p.ink.shape[0], u:u + p.ink.shape[1]] &= ~p.ink.astype(bool)
        beyond = _pieces_of(s, free & ~word, round(0.15 * w.high))
        if not long and not any(p.size > 0.6 * w.high for p in beyond):
            out.append(s)
            continue
        out += long
        within = free & word
        for p in beyond:
            if p.size > 0.6 * w.high:
                out.append(p if p.kind in ("arrow", "line") else ink.ring_of(p) or p)
            else:  # the tail of a letter
                u, v = p.box[0] - x0, p.box[1] - y0
                within[v:v + p.ink.shape[0], u:u + p.ink.shape[1]] |= p.ink
        out += _pieces_of(s, within)
    return out


def _swallowed(s: Mark, w) -> bool:
    """Whether the letters of a word are part of this stroke, and not only crossed by it."""
    a, b, c, d = (round(v) for v in _word_box(w))
    x0, y0 = s.box[:2]
    part = s.ink[max(0, b - y0):max(0, d - y0), max(0, a - x0):max(0, c - x0)]
    if not part.size:
        return False
    wide, tall, much = (float(v) for v in (part.any(0).sum(), part.any(1).sum(), part.sum()))
    # Often it is only the last word or figure: as high as letters, and fuller than a stroke.
    return wide > 0.6 * (c - a) and much > 0.15 * (c - a) * (d - b) or \
        wide > 0.8 * (d - b) and tall > 0.45 * (d - b) and much > 0.3 * wide * tall


def _pieces_of(s: Mark, part: np.ndarray, over: int = 0) -> list[Mark]:
    """The pieces of this ink. ``over``: so many pixels on both sides of a gap, where a printed line
    ran through the stroke, still make one piece."""
    big = part.astype(np.uint8)
    if over:
        big = cv2.dilate(big, np.ones((2 * over + 1, 2 * over + 1), np.uint8))
    n, label, _, _ = cv2.connectedComponentsWithStats(big, connectivity=8)
    label = np.where(part, label, 0)
    out = []
    for i in range(1, n):
        ys, xs = np.nonzero(label == i)
        much = len(xs)
        if much >= 12:
            u, v = int(xs.min()), int(ys.min())
            wide, high = int(xs.max()) - u + 1, int(ys.max()) - v + 1
            x, y = s.box[0] + u, s.box[1] + v
            out.append(ink.shape_of((x, y, x + wide, y + high),
                                    label[v:v + high, u:u + wide] == i))
    return out


def _shared(a, b) -> float:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _alone(soft: np.ndarray, s: Mark) -> np.ndarray:
    """One stroke as a picture to be read, without its neighbours."""
    x0, y0, x1, y1 = s.box
    pad = max(3, round(0.18 * (y1 - y0)))
    part = np.where(s.ink, soft[y0:y1, x0:x1], 0)
    return 255 - np.pad(part, pad).astype(np.uint8)


def _no_letter(s: Mark, w) -> bool:
    """A straight stroke that is longer than any letter of the word beside it, or that lies flat:
    a pointer, or the line through a printed word."""
    if s.kind != "line" or s.sure < 0.75 or not s.ends or w.upright:
        return False
    (ax, ay), (bx, by) = s.ends
    long, flat = float(np.hypot(ax - bx, ay - by)), abs(ax - bx) > 3 * abs(ay - by)
    return long > 1.5 * w.high or flat and long > 0.8 * w.high


_WHOLE = re.compile(
    r"(?:delete|remove|omit|cancel|take out|not (?:needed|required)|no (?=door|window|wall))"
    r"(?: ?(?:door|window|wall))?|"
    r"(?:(?:move|shift|slide|push|pull) )?(?:(?:door|window|wall) )?\d+(?: mm)? "
    r"(?:left|right|up|down)|"
    r"(?:width|make|change to|(?:(?:add|new|provide|give) )?(?:door|window)) \d+(?: mm)?(?: wide)?|"
    r"(?:make |wall )?\d+(?: mm)? (?:wide|thk|thick|wall)|"
    r"(?:(?:add|new|provide|give) )?\d+(?: mm)? (?:door|window)")


def _whole(text: str) -> bool:
    """Whether these words are one whole order, with nothing left out and nothing over."""
    return bool(_WHOLE.fullmatch(" ".join(text.lower().split())))


def _pieces(line: list, high: float) -> list[list]:
    """The words of one line between the gaps that are wider than a space, six pieces at most."""
    row = sorted(line, key=lambda w: w.middle[0])
    gaps = [(_word_box(b)[0] - _word_box(a)[2], n) for n, (a, b) in enumerate(zip(row, row[1:]), 1)]
    cuts = sorted(n for _, n in sorted((g for g in gaps if g[0] >= 0.4 * high), reverse=True)[:5])
    return [row[i:j] for i, j in zip([0, *cuts], [*cuts, len(row)])] if cuts else []


def _note_of(parts: list, high: float, other: str = "") -> Note:
    box = _around([_word_box(w) for w in parts])
    return Note(list(parts), box, high, min(w.sure for w in parts), other)


def _split(pieces: list[list], said: dict[tuple[int, int], tuple]) -> list[tuple[int, int]]:
    """Which pieces of a line are notes of their own: as few as possible, each a whole order or the
    name of a room. Between two whole orders one piece may be anything. Nothing if it is one."""
    def order_(text):  # its first word may be misread
        return _whole(text) or len(text.split()) > 2 and _whole(text.split(None, 1)[1])

    best, ways = None, []
    count = len(pieces)
    for cut in range(1, 2 ** (count - 1)):
        at = [0, *(n + 1 for n in range(count - 1) if cut >> n & 1), count]
        runs = list(zip(at, at[1:]))
        whole = sum(order_(said[r][0]) for r in runs)
        odd = sum(not order_(said[r][0]) and not _a_name(said[r][0]) for r in runs)
        if whole and not odd or whole > 1 and odd == 1:
            key = (odd, len(runs), -min(said[r][1] for r in runs))
            if best is None or key < best:
                best, ways = key, runs
    return ways


def _cut_line(gray: np.ndarray, w, text: str) -> list[list]:
    """Words that were found as one long line and say several orders, cut at the gaps of the ink
    that lie nearest to where one order ends."""
    said = text.split()
    ends = [n for n in range(1, len(said)) if _whole(" ".join(said[n:])) or any(
        _whole(" ".join(said[m:n])) for m in range(n))]
    a, b, c, d = (int(v) for v in _word_box(w))
    dark = (gray[max(0, b):d, max(0, a):c] < 150).any(0)
    x = np.flatnonzero(dark)
    if not ends or len(x) < 2:
        return []
    gaps = [(int(p), int(q)) for p, q in zip(x, x[1:]) if q - p > 0.4 * w.high]
    cuts = set()
    for n in ends:
        at = len(" ".join(said[:n])) / len(text) * len(dark)
        near = [g for g in gaps if abs(sum(g) / 2 - at) < 1.5 * w.high]
        if near:
            cuts.add(max(near, key=lambda g: g[1] - g[0] - 0.3 * abs(sum(g) / 2 - at)))
    sides = [0, *(v for g in sorted(cuts)[:5] for v in g), len(dark)]
    return [[words.Word("", w.sure, (a + (p + q) / 2, w.middle[1]), q - p, w.high)]
            for p, q in zip(sides[::2], sides[1::2])] if cuts else []


def _separate(note: Note) -> list[Note]:
    """Two people, or one in a hurry, wrote two notes close together. They are two where each part
    is a whole order by itself."""
    lines = note.lines
    for n in range(1, len(lines)):
        if _whole(" ".join(w.text for w in lines[:n])):
            rest = _separate(_note_of(lines[n:], note.high))
            # The second may be read badly and is a note of its own all the same.
            if all(_whole(r.text) or len(r.text.split()) > 2 and re.search(r"\d", r.text)
                   for r in rest):
                return [_note_of(lines[:n], note.high), *rest]
    return [note]


def _again(gray: np.ndarray, notes: list[Note], names: tuple[str, ...]) -> list[Note]:
    """Every line of a note once more as a whole, as the order that it most likely is."""
    rows, home = [], []
    for note in notes:
        lines: list[list] = []
        for w in note.lines:
            if lines and abs(lines[-1][0].middle[1] - w.middle[1]) < 0.6 * note.high:
                lines[-1].append(w)
            else:
                lines.append([w])
        if any(w.upright for w in note.lines):
            continue
        for line in lines:
            rows.append(_cut(gray, _around([_word_box(w) for w in line])))
            home.append((note, line))
    beside = []  # lines that may be several notes side by side
    for (note, line), (text, sure, other) in zip(home, order.read(rows, names)):
        if not text.strip():
            continue
        if len(line) == len(note.lines):
            note.other = other
        first, n = line[0], next(i for i, w in enumerate(note.lines) if w is line[0])
        box = _around([_word_box(w) for w in line])
        now = words.Word(text, sure, ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2),
                         box[2] - box[0], first.high)
        note.lines[n:n + len(line)] = [now]
        note.sure = min(w.sure for w in note.lines)
        pieces = [] if _whole(text) else _pieces(line, note.high) or _cut_line(gray, now, text)
        if pieces:
            runs = [(i, j) for i in range(len(pieces)) for j in range(i + 1, len(pieces) + 1)
                    if j - i < len(pieces)]
            beside.append((now, pieces, runs))
    boxes = [_around([_word_box(w) for q in pieces[i:j] for w in q])
             for _, pieces, runs in beside for i, j in runs]
    said = iter(list(zip(boxes, order.read([_cut(gray, b) for b in boxes], names)))
                if boxes else [])
    apart: dict[int, list[Note]] = {}
    for now, pieces, runs in beside:
        got = {r: next(said) for r in runs}
        for r in _split(pieces, {r: q[1] for r, q in got.items()}):
            b, (text, sure, other) = got[r]
            apart.setdefault(id(now), []).append(_note_of([words.Word(
                text, sure, ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), b[2] - b[0], now.high)],
                now.high, other))
    out = []
    for note in notes:
        if not any(id(w) in apart for w in note.lines):
            out += _separate(note)
            continue
        left: list = []
        for w in [*note.lines, None]:
            if w is not None and id(w) not in apart:
                left.append(w)
                continue
            if left:
                out += _separate(_note_of(left, note.high))
            left = []
            out += apart[id(w)] if w is not None else []
    return out


def _forgotten(gray: np.ndarray, letters: list[Mark], good: list) -> None:
    """Letters that no word was found for are read once more, where they stand."""
    lost = [s.box for s in letters if not any(_inside(s.box, _word_box(w)) > 0.5 for w in good)]
    lost = sorted(b for b in lost if b[3] - b[1] > 6)
    rows: list[list] = []
    for b in lost:
        for r in rows:
            a = _around(r)
            high = max(a[3] - a[1], b[3] - b[1])
            if b[0] - a[2] < 0.7 * high and abs(a[1] + a[3] - b[1] - b[3]) < high:
                r.append(b)
                break
        else:
            rows.append([b])
    tries = []
    for r in rows:
        a = _around(r)
        high, own = a[3] - a[1], []
        for w in good:
            b = _word_box(w)
            if not w.upright and high < 1.4 * w.high and \
                    abs(a[1] + a[3] - b[1] - b[3]) < 0.8 * max(high, w.high) and \
                    max(a[0] - b[2], b[0] - a[2]) < 0.3 * max(high, w.high):
                own.append(w)
        tries.append((_around([a, *(_word_box(w) for w in own)]), own))
    read = words.recognise([_cut(gray, box) for box, _ in tries])
    for (box, own), (text, sure) in zip(tries, read):
        text = words.tidy_text(text)
        signs = sum(c.isalnum() for c in text)
        if sure < 0.75 or signs < 2 and text != "?" or not text.isascii() or \
                signs < max((sum(c.isalnum() for c in w.text) for w in own), default=0):
            continue
        for w in own:
            if w in good:
                good.remove(w)
        centre = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        good.append(words.Word(text, min(sure, 0.99), centre, box[2] - box[0], box[3] - box[1]))


def _cut(gray: np.ndarray, box, pad: float = 0.18) -> np.ndarray:
    more = max(2.0, pad * (box[3] - box[1]))
    x0, y0 = (max(0, int(v - more)) for v in box[:2])
    return np.ascontiguousarray(gray[y0:int(box[3] + more) + 1, x0:int(box[2] + more) + 1])


def _numbers(gray: np.ndarray, found: list) -> None:
    """A number is read in several ways. Where these do not agree it has to be confirmed."""
    some = [w for w in found if any(c.isdigit() for c in w.text) and not w.upright]
    cut = []
    for w in some:
        part = _cut(gray, _word_box(w), 0.1)
        hard = np.where(part < 150, 0, 255).astype(np.uint8)
        wide = cv2.resize(part, None, fx=1.25, fy=0.9, interpolation=cv2.INTER_AREA)
        thick = cv2.erode(_cut(gray, _word_box(w), 0.3), np.ones((3, 3), np.uint8))
        cut += [hard, wide, thick]
    again = words.recognise(cut)
    for n, w in enumerate(some):
        said = [w.text, *(t for t, _ in again[3 * n:3 * n + 3])]
        digits = ["".join(c for c in tidy(t) if c.isdigit() or c in ".'\"")
                  for t in said]
        best = max(digits, key=lambda d: (digits.count(d), d == digits[0]))
        if digits.count(best) < 4:
            w.sure = min(w.sure, 0.72 if digits.count(best) == 3 else 0.5)
        if digits[0] != best and digits.count(best) > 1:
            w.text = words.tidy_text(said[digits.index(best)])


def _meaning(w) -> bool:
    text = w.text.strip()
    return text == "?" or bool(text) and not (len(text) == 1 and (
        text in _SINGLE or not text.isascii())) and any(c.isalnum() for c in text)


def _a_cross(w, shapes: list[Mark]) -> bool:
    """Whether a "word" such as x1 is a cross with a stroke beside it."""
    return all(c in _SINGLE for c in w.text if c != " ") and "x" in w.text.lower() and any(
        s.kind == "cross" and s.sure > 0.9 and _inside(s.box, _word_box(w)) > 0.5 for s in shapes)


def _inside(a, b) -> float:
    """The share of box a that lies in box b."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h) / max((a[2] - a[0]) * (a[3] - a[1]), 1)


def _notes(found: list) -> list[Note]:
    left = sorted(found, key=lambda w: (w.middle[1], w.middle[0]))
    out = []
    while left:
        group = [left.pop(0)]
        more = True
        while more:
            more = False
            for w in left:
                b = _word_box(w)
                for g in group:
                    c, high = _word_box(g), max(g.high, w.high)
                    if min(g.high, w.high) < 0.45 * high or g.upright != w.upright:
                        continue
                    level = abs(b[1] + b[3] - c[1] - c[3]) / 2 < 0.6 * high
                    beside = level and max(b[0] - c[2], c[0] - b[2]) < 0.8 * high
                    under = min(b[2], c[2]) - max(b[0], c[0]) > 0.3 * min(
                        b[2] - b[0], c[2] - c[0]) and max(b[1] - c[3], c[1] - b[3]) < 0.4 * high
                    if beside or under:
                        group.append(w)
                        left.remove(w)
                        more = True
                        break
                if more:
                    break
        high = float(np.median([w.high for w in group]))
        rows: list[list] = []
        for w in sorted(group, key=lambda w: w.middle[1]):
            if rows and abs(rows[-1][0].middle[1] - w.middle[1]) < 0.6 * high:
                rows[-1].append(w)
            else:
                rows.append([w])
        lines = [w for r in rows for w in sorted(r, key=lambda w: w.middle[0])]
        out.append(Note(lines, _around([_word_box(w) for w in lines]), high,
                        min(w.sure for w in lines)))
    return out


def _a_name(text: str) -> bool:
    """Whether a note gives a room its name, which says nothing about a door or a wall."""
    said = re.sub(r"^(?:make|call(?: it)?|rename|this is|change to)\s+", "", tidy(text).lower())
    own = [w for w in said.split() if w != "room" and not w.isdigit()]
    return bool(own) and all(w in order.ROOMS for w in own)


def _two(s: Mark, unit: float) -> list[Mark]:
    """Two pointers that meet with their tips look like one long stroke between two notes. They
    are parted where the heads are."""
    ys, xs = np.nonzero(s.ink)
    p = np.column_stack([xs + s.box[0], ys + s.box[1]]).astype(float)
    far = p[np.hypot(*(p - p.mean(0)).T).argmax()]
    other = p[np.hypot(*(p - far).T).argmax()]
    way = (other - far) / max(np.hypot(*(other - far)), 1e-9)
    u, v = (p - far) @ way, (p - far) @ np.array([-way[1], way[0]])
    long = float(u.max())
    if long < 3 * unit:
        return [s]
    step = max(3.0, 0.15 * unit)
    at = (u / step).astype(int)
    spread = np.array([np.ptp(v[at == n]) if (at == n).any() else 0.0
                       for n in range(at.max() + 1)])
    low, high = int(0.2 * len(spread)), int(np.ceil(0.8 * len(spread)))
    n = low + int(spread[low:high].argmax())
    if spread[n] < max(2.5 * float(np.median(spread)), 0.3 * unit) or \
            (spread > 0.5 * spread[n]).sum() * step > 2 * unit:  # no heads, or words
        return [s]
    out = []
    for side, tail in ((at <= n, far), (at > n, other)):
        q = p[side]
        x0, y0 = q.min(0).astype(int)
        part = np.zeros((int(np.ptp(q[:, 1])) + 1, int(np.ptp(q[:, 0])) + 1), bool)
        part[q[:, 1].astype(int) - y0, q[:, 0].astype(int) - x0] = True
        tip = q[np.abs(u[side] - (n + 0.5) * step).argmin()]
        out.append(Mark("arrow", (int(x0), int(y0), int(x0) + part.shape[1],
                                  int(y0) + part.shape[0]), part, min(s.sure, 0.7),
                        [tuple(map(float, tail)), tuple(map(float, tip))]))
    return out


def _together(notes: list[Note], shapes: list[Mark], unit: float, strike, level=lambda s: False
              ) -> list[tuple[list[Mark], Note | None]]:
    """Which strokes and words make one correction. ``level``: whether a line runs along the walls
    of the plan, as a new wall does and a pointer seldom."""
    free_notes, out = list(notes), []
    pieces = [s for s in shapes if s.kind == "other"]
    shapes = [s for s in shapes if s.kind != "other"]
    left = []
    for s in shapes:
        inside = [n for n in notes if s.kind == "loop" and _inside(n.box, s.box) > 0.8
                  and s.size < 2.2 * np.hypot(n.box[2] - n.box[0], n.box[3] - n.box[1])]
        if not inside:  # a ring round one's own words says nothing more
            left.append(s)
    for s in left:
        if s.kind == "line" and s.size > 0.6 * unit and strike(s):
            s.kind = "strike"
    # The same line may have been found as a stroke and again over the printed word.
    strikes = sorted((s for s in left if s.kind == "strike"), key=lambda s: -s.sure)
    for n, s in enumerate(strikes):
        if any(max(_inside(s.box, o.box), _inside(o.box, s.box)) > 0.5 for o in strikes[:n]):
            left = [o for o in left if o is not s]
    def between_notes(s):
        """A stroke with a note at both of its ends."""
        ends = [min(notes, key=lambda n: _far(n.box, p), default=None) for p in s.ends]
        return None not in ends and ends[0] is not ends[1] and all(
            not _REMARK_.match(n.text) and _far(n.box, p) < 1.5 * max(n.high, unit)
            for n, p in zip(ends, s.ends))

    left = [q for s in left for q in (
        _two(s, unit) if s.kind in ("arrow", "line") and between_notes(s) else [s])]
    groups: list[list] = []
    pointers = [s for s in left if s.kind in ("arrow", "line")]
    things = [s for s in left if s not in pointers]
    taken: set[int] = set()

    def note_at(p, reach):
        near = [(d, n) for n in free_notes if (d := _far(n.box, p) + (
            0.7 * unit if _REMARK_.match(n.text) else 0)) < reach * max(n.high, unit)]
        return min(near, key=lambda q: q[0])[1] if near else None

    def nearest(s):
        """How far a pointer begins from words, in heights of the writing."""
        return min((_far(n.box, p) / max(n.high, unit) + (0.7 if _REMARK_.match(n.text) else 0)
                    for n in notes for p in s.ends), default=9.0) + (
                        0.0 if s.kind == "arrow" else 0.4)

    for s in sorted(pointers, key=nearest):  # who stands nearest has the first claim
        a, b = s.ends
        long = float(np.hypot(a[0] - b[0], a[1] - b[1]))
        # A new wall may be drawn near a note about something else.
        reach = 1.8 if s.kind == "arrow" else 0.5 if level(s) else 1.4
        at_a, at_b = note_at(a, reach), note_at(b, reach)
        note = at_a or at_b
        if at_a is not None and at_b is not None:
            note = at_a if _far(at_a.box, a) <= _far(at_b.box, b) else at_b
        if note is not None:
            if note is at_b and (at_a is None or note is not at_a):
                s.ends = [b, a]  # from the words to what they are about
            # A cross at the tip of an arrow goes with it only where something is to go.
            thing = min((t for t in things if id(t) not in taken and _far(t.box, s.ends[1])
                         < 0.7 * unit and (t.kind != "cross" or _OUT.search(note.text))),
                        key=lambda t: _far(t.box, s.ends[1]), default=None)
            groups.append([[s] + ([thing] if thing else []), note])
            taken.update({id(s)} | ({id(thing)} if thing else set()))
            free_notes.remove(note)
            continue
        m = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        beside = [n for n in free_notes if min(
            _far(n.box, (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            for t in (0.3, 0.4, 0.5, 0.6, 0.7)) < 1.3 * max(n.high, unit)]
        if s.kind == "arrow" and beside:
            note = min(beside, key=lambda n: _far(n.box, m))
            groups.append([[s], note])
            taken.add(id(s))
            free_notes.remove(note)
        elif long < (0.45 if s.kind == "line" and level(s) else 1.2) * unit:
            taken.add(id(s))  # too short to say what it is: a slip of the pen, or half a cross
            if _told_apart(s, notes, [o for o in left if o is not s], unit) or \
                    s.sure > 0.8 and s.size > 0.7 * unit and not any(
                        _between(s.box, n.box) < 0.15 * n.high for n in notes):
                pieces.append(_piece(s))
    pairs = sorted(((_between(s.box, n.box) / max(n.high, unit), i, j)
                    for i, s in enumerate(things) if id(s) not in taken
                    for j, n in enumerate(free_notes)), key=lambda q: q[0])
    used_s, used_n = set(), set()
    for d, i, j in pairs:
        # A cross says enough by itself. Only words right beside it are about it.
        text = free_notes[j].text
        if things[i].kind == "cross" and not _OUT.search(text) and (
                d > 1.0 or _a_name(text) and not strike(things[i])):
            continue
        if things[i].kind == "strike" and _REMARK_.match(text):
            continue
        if d < 3 and i not in used_s and j not in used_n:
            used_s.add(i)
            used_n.add(j)
            groups.append([[things[i]], free_notes[j]])
            taken.add(id(things[i]))
    free_notes = [n for j, n in enumerate(free_notes) if j not in used_n]
    groups += [[[s], None] for s in left if id(s) not in taken]
    groups += [[[], n] for n in free_notes]
    groups += [[[s], None] for s in pieces]
    for parts, note in groups:
        out.append((parts, note))
    return out


def _struck(mask: np.ndarray, items: list[Item], placed: place.Placed) -> list[Mark]:
    """Printed words with a pen line through them. The letters under it hide most of the line, so
    it is looked for word by word."""
    out = []
    h, w = mask.shape
    m = np.linalg.inv(placed.matrix)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    amount = stats[:, cv2.CC_STAT_AREA]
    for i in items:
        if i.kind != "text" or not i.text.strip() or not i.w or not i.h:
            continue
        a = np.radians(i.rot)
        d, n = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
        o = np.array(i.pts[0])
        ring = place._bend(np.array([o, o + d * i.w, o + d * i.w + n * i.h, o + n * i.h]), m)
        long = float(np.hypot(*(ring[1] - ring[0])))
        high = float(np.hypot(*(ring[3] - ring[0])))
        if not 6 < high < 0.1 * max(h, w) or long < 1.2 * high:
            continue
        x0, y0 = np.floor(ring.min(0) - 2.7 * high).astype(int).clip(0)
        x1, y1 = np.ceil(ring.max(0) + 2.7 * high).astype(int)
        part = mask[y0:y1, x0:x1]
        ys, xs = np.nonzero(part)
        if len(xs) < 8:
            continue
        way, side = (ring[1] - ring[0]) / long, (ring[3] - ring[0]) / high
        p = np.column_stack([xs + x0, ys + y0]) - ring[0]
        u, v = p @ way, p @ side
        inside = (v > 0.12 * high) & (v < 0.88 * high) & (u > -0.05 * long) & (u < 1.05 * long)
        if inside.sum() < 8:
            continue
        # One line through it: little spread across, and seen all along the word.
        fit = np.polyfit(u[inside], v[inside], 1)
        off = np.abs(v - np.polyval(fit, u))
        thick = max(3.0, 0.16 * high)
        on = off < thick
        seen = len(np.unique((u[inside & on] / long * 11.99).astype(int).clip(0, 11)))
        # A line that runs on is a line of its own, such as a new wall across the words.
        if any((off[(u > a * high) & (u < b * high)] < thick).sum() > 1.2 * high
               for a, b in ((-2.6, -0.9), (long / high + 0.9, long / high + 2.6))):
            continue
        if abs(fit[0]) > 0.35 or (on & inside).sum() < 0.72 * inside.sum() or \
                seen < (6 if high > 20 else 9) or on.sum() < 1.8 * long or \
                np.ptp(u[inside & on]) < 0.6 * long:
            continue
        on = (off < max(4.0, 0.3 * high)) & (u > -0.6 * high) & (u < long + 0.6 * high)
        xs, ys = xs[on], ys[on]
        x0, y0 = x0 + xs.min(), y0 + ys.min()
        xs, ys = xs - xs.min(), ys - ys.min()
        ink_ = np.zeros((ys.max() + 1, xs.max() + 1), bool)
        ink_[ys, xs] = True
        # A piece of a pointer or of a letter that runs over the print is no line through it.
        own = labels[y0:y0 + ink_.shape[0], x0:x0 + ink_.shape[1]][ink_]
        if amount[np.bincount(own).argmax()] > 2.5 * ink_.sum():
            continue
        ends = [ring[0] + way * t + side * np.polyval(fit, t) for t in (0.0, long)]
        box = (int(x0), int(y0), int(x0 + ink_.shape[1]), int(y0 + ink_.shape[0]))
        out.append(Mark("strike", box, ink_, 0.95, [tuple(map(float, e)) for e in ends]))
    return out


def _data(bgr: np.ndarray, kind=".jpg") -> str:
    ok, code = cv2.imencode(kind, bgr, [cv2.IMWRITE_JPEG_QUALITY, 80] if kind == ".jpg" else [])
    mime = "jpeg" if kind == ".jpg" else "png"
    return f"data:image/{mime};base64,{base64.b64encode(code).decode()}" if ok else ""


def tidy(text: str) -> str:
    """Letters among digits are digits that the hand made round or slanted."""
    def number(found):
        word = found.group()
        digits = sum(c.isdigit() for c in word)
        if digits and digits >= len(word) / 2 or re.fullmatch(r"[1-9sSzZ][oO0]{2,3}", word):
            return word.translate(str.maketrans("oOsSqlIBzZ", "0055911822"))
        return word

    # The reader knows letters of other languages. In a note on a plan they are look-alikes.
    text = unicodedata.normalize("NFKD", words.tidy_text(text).replace("ß", "f"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"(?<![A-Za-z])[\doOsSqlIBzZ]{2,6}(?![A-Za-z])", number, text)
    text = re.sub(r"(?<!\S)[/|\\](?=\d{2,4}\b)", "1", text)
    text = re.sub(r"\b(this|it) [1Il|][5sS]\b", r"\1 is", text, flags=re.I)  # "this 15 Store"
    text = re.sub(r"^\s*(take|knock)\W*$", r"\1 out", text, flags=re.I)  # nothing else goes on so
    text = re.sub(r"(?<!\S)(?=\S*[A-Za-z]\S*[A-Za-z])(?=\S*\d)[A-Za-z\d]{4,}(?!\S)", _letters, text)
    text = re.sub(r"[A-Za-z]{4,}", lambda f: _known(f.group()), text)
    text = _order(text)
    return re.sub(r"\s+", " ", text).strip()


_USED = set("""delete remove omit cancel demolish door window wall move shift slide wider narrower
    deeper bigger smaller larger increase reduce decrease extend make change convert left right down
    thick wide deep width depth length required needed needs provide relocate here opening
    swing flip other side kitchen toilet bath bathroom bedroom living dining store study
    office passage lobby pooja puja balcony utility wash guest master dressing drawing hall
    terrace verandah parking stair lift shaft duct room please check okay instead between from
    open close closed keep only new with and the this that for not sill lintel height level
    floor above below same size reverse""".split()) | {
        w for o in (*order.VERBS, *order.ORDERS, *order.ROOMS, *order.THINGS, *order.HOW)
        for w in o.split()}


def _letters(found) -> str:
    """Digits among letters are letters, if that makes a usual word."""
    word = found.group()
    new = _known(word.translate(str.maketrans("019568", "oigsbB")))
    return new if new.lower() in _USED else word


def usual(text: str) -> bool:
    """Whether every word is one that is usual on plans."""
    return all(w.lower() in _USED for w in re.findall(r"[A-Za-z]+", text))


def _order(text: str) -> str:
    """``word size word`` is nearly always an order such as move 300 left: when one of the words
    says so, the other is the nearest one that fits."""
    found = re.fullmatch(r"([A-Za-z]{2,7})((?: [A-Za-z]+)? \d[\d.'\" mcft]*?) ?([A-Za-z]{2,6})\W*",
                         text)
    if not found:
        return text
    first, size, last = found.groups()
    verbs, ways = ("move", "shift", "slide"), ("left", "right", "up", "down")

    def nearest(word, among):
        far = sorted((apart(word.lower(), w, 3), w) for w in among)
        return far[0][1] if far[0][0] <= max(1, len(far[0][1]) // 2) and far[0][0] < far[1][0] \
            else word

    if last.lower() in ways and first.lower() not in _USED:
        first = nearest(first, verbs)
    elif first.lower() in verbs and last.lower() not in ways:
        last = nearest(last, ways)
    return f"{first}{size} {last}"


_DO = {"delete", "remove", "move", "shift", "wider", "deeper", "left", "right", "down", "thick",
       "wide", "make", "change", "window", "door", "wall"}
_ALIKE = (("n", "ri"), ("n", "r"), ("m", "rn"), ("rn", "m"), ("cl", "d"), ("u", "v"), ("v", "u"),
          ("ri", "n"), ("o", "a"), ("a", "o"), ("e", "c"), ("c", "e"), ("l", "t"), ("t", "l"))


def _known(word: str) -> str:
    """A word that is one or two letters off a usual one is that one, if no other is as near."""
    low = word.lower()
    if low in _USED or low.rstrip("s") in _USED:
        return word
    for a, b in _ALIKE:  # strokes that run into each other
        for n in range(len(low)):
            if low.startswith(a, n) and low[:n] + b + low[n + len(a):] in _USED:
                return _cased(word, low[:n] + b + low[n + len(a):])
    most = 1 if len(low) < 6 else 2
    near = sorted((apart(low, w, most), w) for w in _USED
                  if abs(len(w) - len(low)) <= most and len(w) > 3)
    if not near or near[0][0] > most:
        return word
    best = [w for far, w in near if far == near[0][0]]
    if len(best) > 1:  # a word that says what to do is far more common in a correction
        best = [w for w in best if w in _DO]
    return _cased(word, best[0]) if len(best) == 1 else word


def _cased(word: str, new: str) -> str:
    return new.title() if word[0].isupper() and word[1:].islower() else new


def read(bgr: np.ndarray, items: list[Item], to_plan, placed: place.Placed | None = None,
         only: np.ndarray | None = None, texts: list[tuple[tuple, str]] = (),
         sheet: original.Original | None = None) -> Found:
    """``to_plan`` turns places of the drawing into metres of the plan. ``only``: the pixels of the
    pen where they are known, as in a PDF with comments. ``texts``: notes that were typed there,
    (box, words), and need no reading. ``sheet``: the page as it was printed, if it is known."""
    k = min(1.0, LONGEST / max(bgr.shape[:2]))
    if k < 1:
        bgr = cv2.resize(bgr, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        if only is not None:
            only = cv2.resize(only, bgr.shape[1::-1], interpolation=cv2.INTER_NEAREST)
        texts = [(tuple(v * k for v in box), t) for box, t in texts]
        if placed is not None:
            placed = place.Placed(placed.matrix @ np.diag([1 / k, 1 / k, 1]), placed.found,
                                  placed.sure, placed.size / k, placed.other)
    seen = None
    if sheet is not None and only is None:
        got = original.match(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), sheet, items)
        if got is not None:
            placed, seen = got
    if placed is None:
        placed = place.place(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), items)
    if placed is None:
        return Found([], None, ["The plan was not found on this picture."])
    # Turned so that the plan stands upright: the hand wrote along the plan or along the sheet.
    spin = _upright(placed, bgr.shape)
    if spin:
        bgr = np.ascontiguousarray(np.rot90(bgr, spin))
        only = np.ascontiguousarray(np.rot90(only, spin)) if only is not None else None
        seen = np.ascontiguousarray(np.rot90(seen, spin)) if seen is not None else None
        h, w = bgr.shape[:2]
        for wide in ((h, w, h) if spin % 2 else (w, h))[:spin]:
            # A quarter turn against the clock: (x, y) to (y, wide - x).
            texts = [((b[1], wide - b[2], b[3], wide - b[0]), t) for b, t in texts]
        back = {1: [[0, -1, h - 1], [1, 0, 0], [0, 0, 1]], 2: [[-1, 0, w - 1], [0, -1, h - 1],
                [0, 0, 1]], 3: [[0, 1, 0], [-1, 0, w - 1], [0, 0, 1]]}[spin]
        placed = place.Placed(placed.matrix @ np.array(back, float), placed.found, placed.sure,
                              placed.size, placed.other)
    printed = place.printed(bgr.shape[:2], items, placed, 3)
    under = (printed == 1).astype(np.uint8)
    if seen is not None:
        (mask, soft, under), notes = original.pen(bgr, seen), []
    elif only is None:
        mask, soft, notes = ink.pen(bgr, printed, place.tinted(bgr.shape[:2], items, placed, 9))
    else:
        mask, soft, notes = only, only * 255, []
    if not placed.sure:
        notes.insert(0, "The picture may lie in the wrong place on the plan. Compare the marks "
                        "with it before you take one over.")
    notes = list(dict.fromkeys(notes))
    gap = max(3, round(0.0022 * max(mask.shape))) | 1
    struck = _struck(mask, items, placed)
    rest = mask.copy()
    for s in struck:
        x0, y0, x1, y1 = s.box
        rest[y0:y1, x0:x1][s.ink] = 0
        soft[y0:y1, x0:x1][s.ink] = 0
    reach = max(9, round((0.007 if seen is None else 0.005) * max(mask.shape))) | 1
    shapes = ink.lengthened([ink.shape_of(*p) for p in ink.pieces(rest, gap, under, reach)],
                            under, 0.03 * max(mask.shape))
    names = order.words_of(i.text for i in items if i.kind == "text" and marking.is_room(i.text))

    def strike(s):
        a, b = np.array(s.ends or [s.box[:2], s.box[2:]], float)
        p = a + (b - a) * np.linspace(0, 1, 40)[:, None]
        p = np.round(p).astype(int)
        inside = (p >= 0).all(1) & (p < printed.shape[::-1]).all(1)
        return (printed[p[inside, 1], p[inside, 0]] == 2).mean() > 0.45 if inside.any() else False

    written, drawn = _writing(soft, shapes, names, strike)
    for box, said in texts:
        high = max(8.0, min(box[3] - box[1], 0.02 * max(mask.shape)))
        word = words.Word(said, 1.0, ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2),
                          box[2] - box[0], box[3] - box[1])
        written.append(Note([word], tuple(map(float, box)), high, 1.0))
    drawn += struck
    unit = float(np.median([n.high for n in written])) if written else 0.012 * max(mask.shape)

    def at(p):
        q = place.to_drawing(p, placed)
        return [[round(v, 4) for v in to_plan(tuple(x))] for x in q.tolist()]

    def box_at(b):
        return at([(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])])

    groups = []

    def level(s):
        a, b = np.array(at(s.ends))
        way = abs(b - a) / max(np.hypot(*(b - a)), 1e-9)
        return way.min() < 0.05

    for parts, note in _together(written, drawn, unit, strike, level):
        g = Group()
        for s in parts:
            one = {"kind": s.kind, "sure": round(s.sure, 2), "box": box_at(s.box)}
            if s.ends:
                one["ends"] = at(s.ends)
            if s.ring is not None:
                one["ring"] = at(s.ring[:: max(1, len(s.ring) // 24)])
            g.parts.append(one)
        boxes = [s.box for s in parts]
        if note is not None:
            g.text, g.read = tidy(note.text), round(note.sure, 2)
            g.other = tidy(note.other)
            foot = at([(note.box[0], note.box[1]), (note.box[0], note.box[1] + note.high)])
            g.high = round(math.dist(*foot), 4)  # metres of the plan, like all that is sent on
            g.box = box_at(note.box)
            boxes.append(note.box)
        x0, y0, x1, y1 = _around(boxes)
        pad = 0.6 * unit + 6
        part = bgr[max(0, int(y0 - pad)):int(y1 + pad), max(0, int(x0 - pad)):int(x1 + pad)]
        small = min(1.0, 420 / max(part.shape[:2]))
        g.crop = _data(cv2.resize(part, None, fx=small, fy=small, interpolation=cv2.INTER_AREA)
                       if small < 1 else part)
        groups.append((y0, x0, g))
    groups.sort(key=lambda q: (round(q[0] / (6 * unit)), q[1]))
    found = Found([g for _, _, g in groups], placed, notes)
    found.overlay, found.lies = _overlay(bgr, mask, placed, to_plan)
    return found


def _upright(placed: place.Placed, shape) -> int:
    """Quarter turns against the clock that bring the plan upright."""
    c = np.array([[shape[1] / 2, shape[0] / 2]])
    way = place.to_drawing(c + [10, 0], placed) - place.to_drawing(c, placed)
    angle = np.degrees(np.arctan2(way[0, 1], way[0, 0]))  # of the picture's x, y up
    # The picture's right points to ``angle`` on the plan; the plan must turn back by it.
    return int(round(angle / 90)) % 4


def _overlay(bgr, mask, placed: place.Placed, to_plan) -> tuple[str, list]:
    """The pen alone, laid flat on the plan: a picture and its box in metres."""
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return "", []
    o, a, b = (np.array(to_plan(p)) for p in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)))
    move = np.array([[*(a - o)[:1], (b - o)[0], o[0]], [(a - o)[1], (b - o)[1], o[1]], [0, 0, 1]])
    m = move @ placed.matrix
    ring = np.array([[x, y] for x in (xs.min(), xs.max()) for y in (ys.min(), ys.max())], float)
    ends = place._bend(ring, m)
    low, high = ends.min(0) - 0.05, ends.max(0) + 0.05
    k = 1800 / max(high - low)
    wide, tall = (max(1, round(v)) for v in (high - low) * k)
    flat = np.array([[k, 0, -low[0] * k], [0, -k, high[1] * k], [0, 0, 1]]) @ m
    alpha = cv2.warpPerspective(mask * 255, flat, (wide, tall), flags=cv2.INTER_LINEAR)
    tone = np.median(bgr[ys, xs], 0).astype(np.uint8)
    out = cv2.warpPerspective(bgr, flat, (wide, tall), flags=cv2.INTER_LINEAR,
                              borderValue=tuple(map(int, tone)))
    return _data(cv2.merge([*cv2.split(out), alpha]), ".png"), [
        round(float(v), 4) for v in (*low, *high)]
