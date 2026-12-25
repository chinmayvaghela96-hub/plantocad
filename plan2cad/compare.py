"""What changed between two versions of a drawing."""

import io
import re
from collections import Counter
from dataclasses import dataclass, field

import ezdxf
import numpy as np
import shapely
from openpyxl import Workbook
from openpyxl.styles import Font
from shapely.geometry import box

from . import boq, dwg, dxf_reader, pdf_reader
from .model import DrawingError, Item
from .pdf_writer import Page, text_width, write

MOST_LINES = 300_000
SAMPLES = 24  # places looked at on one line
OLD, NEW, SAME, CLOUD = (0.84, 0.30, 0.05), (0.05, 0.37, 0.80), (0.70, 0.73, 0.76), (0.55, 0.0, 0.5)
W, H = 420.0, 297.0  # A3, mm
SIDE = 104.0  # of the list


@dataclass
class Change:
    box: tuple[float, float, float, float]
    near: str = ""
    words: list[tuple[str, str]] = field(default_factory=list)  # old, new
    added: int = 0
    removed: int = 0

    def text(self) -> str:
        parts = [f"{a} is now {b}" if a and b else f"{b} added" if b else f"{a} removed"
                 for a, b in self.words[:6]]
        if len(self.words) > 6:
            parts.append(f"{len(self.words) - 6} more words")
        lines = [f"{n} line{'s' if n > 1 else ''} {what}"
                 for n, what in ((self.added, "added"), (self.removed, "removed")) if n]
        return ", ".join(parts + lines)


@dataclass
class Compared:
    size: float  # usual height of the letters
    box: tuple[float, float, float, float]
    same: list = field(default_factory=list)  # lines, as arrays of points
    added: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    words: list[tuple[str, Item, tuple]] = field(default_factory=list)  # which list, text, place
    changes: list[Change] = field(default_factory=list)
    moved: tuple[float, float, float] = (1.0, 0.0, 0.0)  # old drawing: scale, then shift


def read(content: bytes, name: str, page: int = 1) -> tuple[list[Item], int]:
    ending = name.rpartition(".")[2].lower()
    if ending == "pdf":
        found = pdf_reader.read_pdf(content, page, MOST_LINES, white=True)
        if found["is_scan"]:
            raise DrawingError(f"{name} is a picture. Comparing needs a PDF saved from CAD, "
                               "a DWG or a DXF.")
        return found["items"], found["pages"]
    if ending not in ("dwg", "dxf"):
        raise DrawingError("Open two drawings as PDF, DWG or DXF.")
    content = dwg.to_dxf(content) if ending == "dwg" else content
    return dxf_reader.read_dxf(content, MOST_LINES)["items"], 1


def run(old: list[Item], new: list[Item]) -> Compared:
    """``old`` is laid over ``new``, in the units of ``new``."""
    texts = [i for i in new if i.kind == "text" and i.text.strip() and i.h > 0]
    one, two = _segments(old), _segments(new)
    if not len(one) or not len(two):
        raise DrawingError("One of the drawings has no lines.")
    low = np.minimum(two[:, :2].min(0), two[:, 2:].min(0))
    high = np.maximum(two[:, :2].max(0), two[:, 2:].max(0))
    size = float(np.median([t.h for t in texts])) if texts else float(np.hypot(*(high - low))) / 400
    k, dx, dy = _fit(old, new, one, two, size)
    one = one * k + [dx, dy, dx, dy]
    near = 0.04 * size
    added, same = _missing(two, one, near)
    removed, kept = _missing(one, two, near)
    if len(kept) < 0.1 * len(one) and len(same) < 0.1 * len(two):
        raise DrawingError("These two drawings do not show the same thing, so they cannot be "
                           "compared. Open two versions of one drawing.")
    made = Compared(size, (*low.tolist(), *high.tolist()), same, added, removed,
                    moved=(k, dx, dy))
    pairs = _words(made, old, new, (k, dx, dy))
    _changes(made, pairs, texts)
    made.box = _with_words(made)
    return made


def _with_words(made: Compared) -> tuple[float, float, float, float]:
    """A title often stands outside the lines. It belongs to the drawing too.

    A stray word far away does not: the drawing would shrink to a dot beside it.
    """
    low, high = np.array(made.box[:2]), np.array(made.box[2:])
    reach = 0.15 * (high - low).max()
    ends = [np.array([low, high])]
    for what, item, place in made.words:
        h = item.h * (made.moved[0] if what == "removed" else 1)
        turn = np.radians(item.rot)
        along = np.array([np.cos(turn), np.sin(turn)]) * text_width(item.text, h) / 2
        up = np.array([-np.sin(turn), np.cos(turn)]) * h / 2
        corners = np.array(place) + [along + up, along - up, -along + up, -along - up]
        if (corners > low - reach).all() and (corners < high + reach).all():
            ends.append(corners)
    ends = np.concatenate(ends)
    return *ends.min(0).tolist(), *ends.max(0).tolist()


def _segments(items: list[Item]) -> np.ndarray:
    flat = [(*a, *b) for i in items if i.kind != "text" for a, b in i.segments()]
    return np.array(flat, float).reshape(-1, 4)


# --------------------------------------------------------------------------- #
# Laying one over the other
# --------------------------------------------------------------------------- #


def _fit(old, new, one, two, size) -> tuple[float, float, float]:
    """Scale and shift of the old drawing. Most changes leave most of a drawing in place."""
    def alone(items):
        texts = [i for i in items if i.kind == "text" and i.text.strip()]
        count = Counter(t.text.strip() for t in texts)
        return {t.text.strip(): t.text_center() for t in texts if count[t.text.strip()] == 1}

    offers = [(1.0, 0.0, 0.0)]
    a, b = alone(old), alone(new)
    both = [w for w in a if w in b]
    if len(both) >= 4:
        p, q = np.array([a[w] for w in both]), np.array([b[w] for w in both])
        n, m = np.triu_indices(min(len(p), 150), 1)
        far, now = np.hypot(*(p[n] - p[m]).T), np.hypot(*(q[n] - q[m]).T)
        long = far > 0.3 * far.max()
        k = float(np.median(now[long] / far[long]))
        k = 1.0 if abs(k - 1) < 2e-3 else k
        offers.append((k, *np.median(q - p * k, axis=0)))
    for k in {1.0, offers[-1][0]}:
        if shift := _vote(one * k, two, size):
            offers.append((k, *shift))
    ends = [s.reshape(-1, 2) for s in (one, two)]
    for side in (np.min, np.max):  # sheets of repeated lines only: corner on corner
        offers.append((1.0, *(side(ends[1], axis=0) - side(ends[0], axis=0)).tolist()))
    tree, some = _tree(two), one[np.linspace(0, len(one) - 1, min(len(one), 3000)).astype(int)]

    def agree(offer):
        k, dx, dy = offer
        ends = some * k + [dx, dy, dx, dy]
        return (_near(tree, ends[:, :2], 0.05 * size) & _near(tree, ends[:, 2:], 0.05 * size)
                & _near(tree, (ends[:, :2] + ends[:, 2:]) / 2, 0.05 * size)).mean()

    return max(offers, key=agree)  # the first of equals: drawings that already lie right stay


def _vote(one, two, size):
    """The shift that most pairs of lines with the same length and direction ask for."""
    def keys(s):
        s = np.where((s[:, :1] > s[:, 2:3]) | ((s[:, :1] == s[:, 2:3]) & (s[:, 1:2] > s[:, 3:])),
                     s[:, [2, 3, 0, 1]], s)
        step = s[:, 2:] - s[:, :2]
        long = np.hypot(*step.T) > 3 * size
        return s[long], [tuple(r) for r in np.round(step[long] / (0.05 * size)).astype(int)]

    (p, a), (q, b) = keys(one), keys(two)
    rare, there = Counter(a), {}
    for n, key in enumerate(b):
        there.setdefault(key, []).append(n)
    votes = [q[m, :2] - p[n, :2] for n, key in enumerate(a)
             if rare[key] < 4 and len(there.get(key, ())) < 4 for m in there.get(key, ())]
    if len(votes) < 6:
        return None
    votes = np.array(votes)
    cells = Counter(map(tuple, np.round(votes / (0.2 * size)).astype(int)))
    best = np.array(cells.most_common(1)[0][0]) * 0.2 * size
    close = np.abs(votes - best).max(1) < 0.3 * size
    return tuple(np.median(votes[close], axis=0).tolist()) if close.sum() >= 5 else None


# --------------------------------------------------------------------------- #
# What is only in one of them
# --------------------------------------------------------------------------- #


def _tree(segments):
    return shapely.STRtree(shapely.linestrings(segments.reshape(-1, 2, 2)))


def _near(tree, points, reach) -> np.ndarray:
    out = np.zeros(len(points), bool)
    out[tree.query(shapely.points(points), predicate="dwithin", distance=reach)[0]] = True
    return out


def _twins(segments, others, reach) -> np.ndarray:
    """Lines that are in both drawings from end to end, found without measuring."""
    out = np.zeros(len(segments), bool)
    both = np.concatenate([others, others[:, [2, 3, 0, 1]]])
    row = np.dtype((np.void, 32))
    for shift in (0.0, 0.5):  # ends that fall beside the edge of a cell
        a, b = (np.ascontiguousarray(np.floor(s / reach + shift).astype(np.int64)).view(row).ravel()
                for s in (segments, both))
        out |= np.isin(a, b)
    return out


def _missing(segments, others, reach) -> tuple[list, list]:
    """The parts of ``segments`` with nothing under them, and the lines that are there."""
    twin = _twins(segments, others, reach)
    sure, segments = [s.reshape(2, 2) for s in segments[twin]], segments[~twin]
    if not len(segments):
        return [], sure
    step = segments[:, 2:] - segments[:, :2]
    long = np.hypot(*step.T)
    count = np.clip(np.ceil(long / (6 * reach)).astype(int) + 1, 3, SAMPLES)
    first = np.concatenate([[0], np.cumsum(count)])
    which = np.repeat(np.arange(len(segments)), count)
    place = (np.arange(first[-1]) - first[which]) / (count[which] - 1)
    found = _near(_tree(others), segments[which, :2] + step[which] * place[:, None], reach)
    bad = np.add.reduceat(~found, first[:-1])
    lone, same = [], sure + [s.reshape(2, 2) for s in segments[bad == 0]]
    for n in np.flatnonzero(bad):
        here = found[first[n]:first[n + 1]]
        if bad[n] >= 0.7 * count[n]:
            lone.append(segments[n].reshape(2, 2))
            continue
        # Only a part of a long line is new, such as a wall that grew.
        edges = np.flatnonzero(np.diff(np.concatenate([[1], here.astype(int), [1]])))
        start, end = segments[n, :2], step[n]
        last = 0.0
        for a, b in edges.reshape(-1, 2):
            a, b = max(a - 0.5, 0) / (count[n] - 1), min(b - 0.5, count[n] - 1) / (count[n] - 1)
            if a > last:
                same.append(np.array([start + end * last, start + end * a]))
            lone.append(np.array([start + end * a, start + end * b]))
            last = b
        if last < 1:
            same.append(np.array([start + end * last, start + end]))
    return lone, same


def _words(made: Compared, old, new, move) -> list[tuple]:
    """Texts that changed: (old text, new text, place)."""
    k, dx, dy = move
    a = [(i, (i.text_center()[0] * k + dx, i.text_center()[1] * k + dy)) for i in old
         if i.kind == "text" and i.text.strip()]
    b = [(i, i.text_center()) for i in new if i.kind == "text" and i.text.strip()]
    if not a or not b:
        made.words = [("removed", i, c) for i, c in a] + [("added", i, c) for i, c in b]
        return [(i.text.strip(), "", c) for i, c in a] + [("", i.text.strip(), c) for i, c in b]
    tree = shapely.STRtree(shapely.points([c for _, c in a]))
    starts = [np.array([i.pts[0] for i, _ in side]) for side in (a, b)]
    starts[0] = starts[0] * k + [dx, dy]
    n, m = tree.query(shapely.points([c for _, c in b]), predicate="dwithin",
                      distance=8.0 * made.size)
    # A longer word keeps its middle or its start.
    far = np.minimum(np.hypot(*(np.array([c for _, c in b])[n] - np.array([c for _, c in a])[m]).T),
                     np.hypot(*(starts[1][n] - starts[0][m]).T)).tolist()
    used_a, used_b, pairs = set(), set(), []
    clean = [" ".join(i.text.split()) for i, _ in a], [" ".join(i.text.split()) for i, _ in b]
    # First the same words at the same place, then other words at the same place.
    for equal, reach in ((True, 2.0), (False, 0.7)):
        for d, x, y in sorted(zip(far, n.tolist(), m.tolist())):
            if x in used_b or y in used_a or d > reach * made.size or \
                    (clean[0][y] == clean[1][x]) != equal:
                continue
            used_b.add(x)
            used_a.add(y)
            if equal:
                made.words.append(("same", *b[x]))
            else:
                made.words += [("removed", *a[y]), ("added", *b[x])]
                pairs.append((clean[0][y], clean[1][x], b[x][1]))
    for x, (item, c) in enumerate(b):
        if x not in used_b:
            made.words.append(("added", item, c))
            pairs.append(("", clean[1][x], c))
    for y, (item, c) in enumerate(a):
        if y not in used_a:
            made.words.append(("removed", item, c))
            pairs.append((clean[0][y], "", c))
    return pairs


def _changes(made: Compared, pairs, texts) -> None:
    """What lies together is one change, numbered from the top left like a page is read."""
    h = made.size
    lines = np.array([*made.added, *made.removed], float).reshape(-1, 4)
    places = np.array([c for *_, c in pairs], float).reshape(-1, 2)
    low = np.concatenate([np.minimum(lines[:, :2], lines[:, 2:]), places - h]) - h
    high = np.concatenate([np.maximum(lines[:, :2], lines[:, 2:]), places + h]) + h
    if not len(low):
        return
    bounds = np.concatenate([low, high], axis=1)
    if len(bounds) > 5000:  # hatches: thousands of lines in the same few places
        bounds = np.unique(np.round(bounds / h), axis=0) * h
    islands = shapely.get_parts(shapely.union_all(shapely.box(*bounds.T)))
    islands = shapely.get_parts(shapely.union_all(shapely.box(*shapely.bounds(islands).T)))
    middle = shapely.points((low + high) / 2)
    out = [Change(tuple(b)) for b in shapely.bounds(islands).tolist()]
    goes_on = np.zeros(len(lines), bool)  # pieces of one curve or outline count once
    goes_on[1:] = (np.abs(lines[1:, :2] - lines[:-1, 2:]) < 1e-6 * h + 1e-9).all(1)
    goes_on[[n for n in (0, len(made.added)) if n < len(lines)]] = False
    last = (-1, -1)
    for n, home in sorted(zip(*(a.tolist() for a in shapely.STRtree(islands).query(
            middle, predicate="intersects")))):
        if n < len(lines):
            if not goes_on[n] or last != (n - 1, home):
                if n < len(made.added):
                    out[home].added += 1
                else:
                    out[home].removed += 1
            last = (n, home)
        else:
            out[home].words.append(pairs[n - len(lines)][:2])
    names = [t for t in texts if re.search(r"[A-Za-z]{3}", t.text) and len(t.text) < 30]
    points = shapely.points([t.text_center() for t in names]) if names else []
    for change in out:
        x0, y0, x1, y1 = change.box
        gaps = shapely.distance(box(*change.box), points) if names else np.array([np.inf])
        if gaps.min() < 25 * h + 0.2 * max(x1 - x0, y1 - y0):
            change.near = " ".join(names[int(gaps.argmin())].text.split())
    row = 12 * h
    made.changes = sorted(out, key=lambda c: (-round(c.box[3] / row), c.box[0]))


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #


def cloud(bounds, arc: float) -> list[tuple[float, float]]:
    """Corners of a revision cloud. Every side is a half round outwards."""
    x0, y0, x1, y1 = bounds
    out = []
    for (ax, ay), (bx, by) in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)),
                               ((x0, y1), (x0, y0))):
        n = max(1, round(max(abs(bx - ax), abs(by - ay)) / arc))
        out += [(ax + (bx - ax) * k / n, ay + (by - ay) * k / n) for k in range(n)]
    return out


def _arcs(corners) -> list[tuple[float, float]]:
    out = []
    for (ax, ay), (bx, by) in zip(corners, corners[1:] + corners[:1]):
        mx, my, ux, uy = (ax + bx) / 2, (ay + by) / 2, (ax - bx) / 2, (ay - by) / 2
        for t in np.linspace(0, np.pi, 7)[:-1]:
            c, s = float(np.cos(t)), float(np.sin(t)) * 0.7
            out.append((mx + ux * c - uy * s, my + uy * c + ux * s))
    return out


def outline(made: Compared) -> dict:
    """For the page. Between old and new can be slid, so both hold their own lines."""
    def lines(found, color, group, width=1.0):
        return {"kind": "lines", "points": [round(float(v), 4) for s in found for v in s.ravel()],
                "color": color, "group": group, "width": width}

    art = [lines(made.same, SAME, "same"), lines(made.removed, OLD, "old", 1.8),
           lines(made.added, NEW, "new", 1.8)]
    look = {"same": (SAME, "same"), "removed": (OLD, "old"), "added": (NEW, "new")}
    for what, item, place in made.words:
        art.append({"kind": "text", "text": item.text, "at": [round(v, 4) for v in place],
                    "size": item.h * (made.moved[0] if what == "removed" else 1),
                    "turn": item.rot, "color": look[what][0], "group": look[what][1]})
    x0, y0, x1, y1 = made.box
    for n, c in enumerate(made.changes, 1):
        wide = max(c.box[2] - c.box[0], c.box[3] - c.box[1])
        cloudy = _arcs(cloud(c.box, max(2 * made.size, wide / 14)))
        art += [{"kind": "line", "closed": True, "points": cloudy, "color": CLOUD, "width": 1.5,
                 "group": "cloud"},
                {"kind": "text", "text": str(n), "at": [c.box[2] + made.size, c.box[3] + made.size],
                 "px": 12, "bold": True, "halo": True, "color": CLOUD, "group": "cloud"}]
        x0, y0, x1, y1 = min(x0, c.box[0]), min(y0, c.box[1]), max(x1, c.box[2]), max(y1, c.box[3])
    n = len(made.changes)
    return {"box": [x0, y0, x1, y1], "art": art,
            "checks": [{"ok": None if n else True, "text": f"{n} change{'s' if n > 1 else ''} found"
                        if n else "Nothing changed between the two drawings"}],
            "notes": ["Blue is new, orange was removed, grey stayed the same."] if n else [],
            "spots": [{"title": f"{i}. Near {c.near}" if c.near else f"Change {i}",
                       "text": c.text(), "box": c.box} for i, c in enumerate(made.changes, 1)]}


def _lines(text: str, size: float, wide: float) -> list[str]:
    out = [""]
    for word in text.split():
        longer = f"{out[-1]} {word}".strip()
        if out[-1] and text_width(longer, size) > wide:
            out.append(word)
        else:
            out[-1] = longer
    return out


def to_pdf(made: Compared, title: str = "", date: str = "") -> bytes:
    page = Page(W, H)
    x0, y0, x1, y1 = made.box
    for c in made.changes:
        x0, y0, x1, y1 = min(x0, c.box[0]), min(y0, c.box[1]), max(x1, c.box[2]), max(y1, c.box[3])
    wide, high = W - SIDE - 28, H - 34
    k = min(wide / max(x1 - x0, 1e-9), high / max(y1 - y0, 1e-9))
    ox, oy = 14 + (wide - (x1 - x0) * k) / 2, 20 + (high - (y1 - y0) * k) / 2

    def at(p):
        return ox + (p[0] - x0) * k, oy + (p[1] - y0) * k

    for lines, color, width in ((made.same, SAME, 0.13), (made.removed, OLD, 0.3),
                                (made.added, NEW, 0.3)):
        for s in lines:
            page.path([at(p) for p in s], width=width, color=color)
    colors = {"same": SAME, "removed": OLD, "added": NEW}
    for what, item, place in made.words:
        size = item.h * k * (made.moved[0] if what == "removed" else 1)
        if size > 0.25:
            page.text(at(place), item.text, size, turn=item.rot, align="center",
                      color=colors[what])
    for n, c in enumerate(made.changes, 1):
        a, b = at(c.box[:2]), at(c.box[2:])
        page.path(_arcs(cloud((*a, *b), 4)), closed=True, width=0.35, color=CLOUD)
        page.text((b[0] + 1.5, b[1] + 1.5), str(n), 2.6, color=CLOUD)
    page.path([(8, 14), (W - 8, 14), (W - 8, H - 8), (8, H - 8)], closed=True, width=0.35)
    page.text((12, 7), title or "Changes", 3.2)
    page.text((W - SIDE, 7), f"{date}   Automatic comparison: check before use".strip(), 2)
    pages, x, y = [page], W - SIDE, H - 17
    page.path([(x - 4, 14), (x - 4, H - 8)], width=0.25)
    page.text((x, y), f"{len(made.changes)} change{'' if len(made.changes) == 1 else 's'}", 3.4)
    y -= 7
    for color, text in ((NEW, "New"), (OLD, "Removed"), (SAME, "Same")):
        page.path([(x, y + 0.9), (x + 8, y + 0.9)], width=0.7, color=color)
        page.text((x + 11, y), text, 2)
        y -= 4.5
    y -= 3
    for n, c in enumerate(made.changes, 1):
        rows = _lines(c.text(), 2, SIDE - 24)
        if y - 4 * len(rows) - 5 < 17:
            page = Page(W, H)
            pages.append(page)
            page.path([(8, 14), (W - 8, 14), (W - 8, H - 8), (8, H - 8)], closed=True, width=0.35)
            x, y = 14, H - 17
        page.text((x, y), str(n), 2.4, color=CLOUD)
        if c.near:
            page.text((x + 9, y), f"Near {c.near}"[:48], 2.2)
            y -= 4
        for row in rows:
            page.text((x + 9, y), row, 2, color=(0.3, 0.3, 0.3))
            y -= 3.7
        y -= 2
    return write(pages, title)


def to_dxf(made: Compared, original: bytes | None = None) -> bytes:
    """The new drawing with the changes on layers of their own."""
    doc = None
    if original:
        try:
            doc = dxf_reader.load(original)
        except DrawingError:
            doc = None
    kept = doc is not None
    if doc is None:
        doc = ezdxf.new("R2010", setup=True)
    for name, color in (("REV-NEW", 5), ("REV-REMOVED", 30), ("REV-CLOUD", 6), ("REV-SAME", 8)):
        if name not in doc.layers:
            doc.layers.add(name, color=color)
    space = doc.modelspace()
    for lines, layer in ((made.removed, "REV-REMOVED"), (made.added, "REV-NEW"),
                         *(() if kept else ((made.same, "REV-SAME"),))):
        for s in lines:
            space.add_line(s[0].tolist(), s[1].tolist(), dxfattribs={"layer": layer})
    layers = {"removed": "REV-REMOVED", "added": "REV-NEW", "same": "REV-SAME"}
    for what, item, place in made.words:
        if kept and what == "same":
            continue
        h = item.h * (made.moved[0] if what == "removed" else 1)
        text = space.add_text(item.text, height=h, rotation=item.rot,
                              dxfattribs={"layer": layers[what]})
        text.set_placement(place, align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
    for n, c in enumerate(made.changes, 1):
        wide = max(c.box[2] - c.box[0], c.box[3] - c.box[1])
        corners = cloud(c.box, max(2 * made.size, wide / 14))
        space.add_polyline2d([(x, y, 0.7) for x, y in corners], format="xyb", close=True,
                             dxfattribs={"layer": "REV-CLOUD"})
        space.add_text(str(n), height=1.6 * made.size, dxfattribs={
            "layer": "REV-CLOUD", "insert": (c.box[2] + made.size, c.box[3] + made.size)})
    return dxf_reader.dump(doc)


def to_xlsx(made: Compared, title: str = "") -> bytes:
    book = Workbook()
    page = book.active
    page.title = "Changes"
    page["A1"] = boq._safe(title or "Changes")
    page["A1"].font = Font(bold=True, size=14)
    boq._row(page, 3, ["No.", "Where", "What changed", "Checked by", "Remark"], True)
    for n, c in enumerate(made.changes, 1):
        boq._row(page, 3 + n, [n, boq._safe(f"Near {c.near}" if c.near else ""),
                               boq._safe(c.text()), "", ""])
    boq._widths(page, [6, 28, 70, 16, 30])
    boq._print(page)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()
