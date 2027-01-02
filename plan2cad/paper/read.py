"""A photo or scan of a paper plan in, clean items out."""

import base64
import math
import threading
from functools import cache
from pathlib import Path

import cv2
import numpy as np
import shapely
from shapely.geometry import LineString

from ..model import DIMS, DOOR, TEXT, WALL, WINDOW, DrawingError, Item
from . import fit as fitting
from . import sheet, words
from .clean import flatten
from .trace import Band, Slant, only_plans, outline, trace, wall_width

MODEL = Path(__file__).with_name("plan.onnx")
WALL_PIXELS = 11.0  # wall thickness the model reads best


@cache
def _model():
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 4
    options.enable_cpu_mem_arena = False
    return onnxruntime.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])


_busy = threading.Lock()


# Each look turns the picture by quarter turns and may flip it. The mean of four is steadier than
# one look: on real plans never trained on, windows right went from 53 to 63 of 100.
LOOKS = ((0, False), (1, False), (2, True), (3, True))


def parts_of(gray: np.ndarray) -> np.ndarray:
    """Probability of wall, door, window and door swing for every pixel."""
    ink = flatten(gray)
    total = 0.0
    for turn, flip in LOOKS:
        seen = np.rot90(ink, turn)
        out = _look(np.ascontiguousarray(seen[:, ::-1] if flip else seen))
        total = total + np.rot90(out[:, :, ::-1] if flip else out, -turn, (1, 2))
    return np.ascontiguousarray(total / len(LOOKS))


def _look(ink: np.ndarray) -> np.ndarray:
    h, w = ink.shape
    room = 32
    padded = cv2.copyMakeBorder(ink, room, room + -h % 32, room, room + -w % 32,
                                cv2.BORDER_CONSTANT, value=255)
    with _busy:
        out = _model().run(None, {"ink": padded[None, None].astype(np.float32) / 255})[0][0]
    return out[:, room:room + h, room:room + w]


def warm_up() -> None:
    """Load the models, which takes some seconds, before the first picture needs them."""
    _model()
    words._engine()


def _join(a, b):
    return np.maximum(a, b)


def _size_for_model(gray: np.ndarray) -> tuple[np.ndarray, float]:
    """The parts, at a size where walls are as thick as the model likes them."""
    longest = max(gray.shape)
    k = min(1.0, 1300 / longest)
    parts = None
    for _ in range(3):
        small = cv2.resize(gray, None, fx=k, fy=k, interpolation=cv2.INTER_AREA
                           ) if k != 1 else gray
        parts = parts_of(small)
        width = wall_width((parts[:3].max(0) > 0.5).astype(np.uint8))
        if not width:
            break
        want = min(max(k * WALL_PIXELS / width, 800 / longest), 2700 / longest, 1.5)
        if 0.72 < want / k < 1.4:
            break
        k = want
    return _thin_walls_too(gray, parts, k)


def _thin_walls_too(gray, parts, k) -> tuple[np.ndarray, float]:
    """Look again closer up: thin inner walls vanish beside very thick outer ones."""
    closer = min(1.7 * k, 2700 / max(gray.shape), 1.5)
    if closer < 1.25 * k:
        return parts, k
    big = parts_of(cv2.resize(gray, None, fx=closer, fy=closer,
                              interpolation=cv2.INTER_AREA if closer < 1 else cv2.INTER_CUBIC))
    h, w = big.shape[1:]
    first = np.stack([cv2.resize(p, (w, h), interpolation=cv2.INTER_LINEAR) for p in parts])
    return _join(first, big), closer


def read_paper(gray: np.ndarray) -> dict:
    flat, found = sheet.flat_sheet(gray)
    flat = sheet.warp(flat, _level(flat))
    places = words.find(flat)  # the slow step, so it is done once
    turn = words.turn_of(flat, places)
    if turn:
        places = None
        flat = np.ascontiguousarray(np.rot90(flat, -turn))
    parts, k = _size_for_model(flat)
    bands, slants = only_plans(*trace(parts))
    if len(bands) + len(slants) < 3:
        raise DrawingError(
            "No walls were found in this picture. Take the photo from straight above, in good "
            "light, with the whole plan in view.")
    _to_sheet(bands, slants, 1 / k)
    high = flat.shape[0]
    written = words.read(flat, places)
    for word in written:
        word.middle = (word.middle[0], high - word.middle[1])
    dark = 1 - flatten(flat, max(64, round(64 / k)))[::-1].astype(np.float32) / 255
    fit = fitting.fit(bands, written, dark)
    items = _items(bands, slants, written, fit)
    return {
        "items": items, "fit": fit, "bands": bands, "slants": slants, "sheet": flat,
        "sheet_found": found, "picture": _picture(flat, fit),
    }


def _level(flat: np.ndarray) -> np.ndarray:
    """Level matrix measured on a smaller copy, for the full size."""
    small = sheet.shrink(flat, 2400)
    k = small.shape[1] / flat.shape[1]
    size = np.diag([k, k, 1.0])
    return np.linalg.inv(size) @ sheet.level_matrix(flatten(small)) @ size


def _to_sheet(bands: list[Band], slants: list[Slant], k: float) -> None:
    for band in bands:
        band.at, band.thick, band.lo, band.hi = (v * k for v in (
            band.at, band.thick, band.lo, band.hi))
        for hole in band.holes:
            hole.lo, hole.hi = hole.lo * k, hole.hi * k
    for slant in slants:
        slant.a, slant.b = ((p[0] * k, p[1] * k) for p in (slant.a, slant.b))
        slant.thick *= k
        for hole in slant.holes:
            hole.lo, hole.hi = hole.lo * k, hole.hi * k


# --------------------------------------------------------------------------- #
# Items
# --------------------------------------------------------------------------- #


class _Pen:
    def __init__(self) -> None:
        self.items: list[Item] = []

    def add(self, kind, layer, **more) -> Item:
        item = Item(id=len(self.items), kind=kind, src=layer, layer=layer, **more)
        self.items.append(item)
        return item

    def line(self, layer, *pts, closed=False, **more) -> None:
        self.add("poly", layer, pts=[tuple(map(float, p)) for p in pts], closed=closed, **more)


def _items(bands, slants, written, fit) -> list[Item]:
    """In mm when the scale is known, else in pixels of the sheet."""
    if fit.scale is None:
        x_of = y_of = float
        for b in bands:
            b.exact, b.solid = b.at, b.thick
        grid = 0.0
    else:
        def x_of(v):
            return fit.mm(0, v)

        def y_of(v):
            return fit.mm(1, v)

        grid = 5.0

    def to(axis, value):
        if (axis, value) in fit.openings:
            return fit.openings[axis, value]
        got = (y_of if axis else x_of)(value)
        return round(got / grid) * grid if grid else got

    solid = []
    for b in bands:
        axis = 0 if b.across else 1
        ends = []
        for end, value in enumerate((b.lo, b.hi)):
            other = b.ends[end]
            ends.append(other.exact if other is not None else to(axis, value))
        solid.append(Band(b.across, b.exact, b.solid, *ends,
                          ends=[o and _Ghost(o.solid) for o in b.ends]))
    leaning = [Slant((x_of(s.a[0]), y_of(s.a[1])), (x_of(s.b[0]), y_of(s.b[1])),
                     s.thick if fit.scale is None else fitting.wall_mm(s.thick * fit.scale[0]))
               for s in slants]
    walls = outline(solid, leaning)
    cuts = []
    pen = _Pen()
    widths = _same_widths(bands, to, fit) if grid else {}
    for b, exact in zip(bands, solid):
        axis = 0 if b.across else 1
        for hole in b.holes:
            lo, hi = to(axis, hole.lo), to(axis, hole.hi)
            if grid and (axis, hole.lo) not in fit.openings and (
                    axis, hole.hi) not in fit.openings:
                wide = widths[id(hole)]
                lo = round(((lo + hi) / 2 - wide / 2) / grid) * grid
                hi = lo + wide
            if hi <= lo:
                continue
            cuts.append(exact.rect(lo, hi, extra=0.01 * exact.thick))
            _symbol(pen, exact, hole, lo, hi)
    for slant, exact in zip(slants, leaning):
        k = exact.long / slant.long
        for hole in slant.holes:
            lo, hi = hole.lo * k, hole.hi * k
            if grid:
                wide = round((hi - lo) / 10) * 10
                lo, hi = (lo + hi - wide) / 2, (lo + hi + wide) / 2
            if hi <= lo:
                continue
            cuts.append(Slant(exact.point(lo), exact.point(hi), 1.02 * exact.thick).rect())
            _symbol(pen, exact, hole, lo, hi)
    if cuts:
        walls = walls.difference(shapely.union_all(cuts))
    tiny = 0.3 * float(np.median([b.thick for b in [*solid, *leaning]]))
    for part in getattr(walls, "geoms", [walls]):
        if part.is_empty or part.geom_type != "Polygon" or part.area < tiny**2:
            continue
        for ring in (part.exterior, *part.interiors):
            pts = list(shapely.simplify(LineString(ring.coords), tiny * 0.02).coords)
            for a, b in zip(pts, pts[1:]):
                pen.line(WALL, a, b)
    _writing(pen, written, fit, x_of, y_of)
    return pen.items


def _same_widths(bands, to, fit) -> dict[int, float]:
    """Width of every opening. A plan uses few sizes, so openings that nearly match are one size.

    A size that is written on the sheet wins. Otherwise it is the middle of the group, moved to
    the size doors and windows are made in when that is within what a picture can show.
    """
    seen = []
    for b in bands:
        axis = 0 if b.across else 1
        for hole in b.holes:
            written = (axis, hole.lo) in fit.openings and (axis, hole.hi) in fit.openings
            wide = to(axis, hole.hi) - to(axis, hole.lo)
            seen.append((hole.kind == "window", wide, written, id(hole)))
    step = 76.2 if fitting.in_feet(fit.sizes) else 50.0
    groups: list[list] = []
    for one in sorted(seen):
        if groups and one[0] == groups[-1][0][0] and one[1] - groups[-1][0][1] <= 32:
            groups[-1].append(one)
        else:
            groups.append([one])
    out = {}
    for group in groups:
        known = [wide for _, wide, written, _ in group if written]
        wide = float(np.median(known or [g[1] for g in group]))
        if not known:
            made = round(wide / step) * step
            wide = made if abs(made - wide) <= 13 else round(wide / 10) * 10
        out |= {hole: wide for *_, hole in group}
    return out


class _Ghost:
    """Only the thickness of a wall another wall runs into."""

    def __init__(self, thick: float) -> None:
        self.thick = thick


def _symbol(pen: _Pen, band: Band | Slant, hole, lo: float, hi: float) -> None:
    t = band.thick / 2
    sure = hole.sure > 0.6
    if hole.kind == "window":
        pen.line(WINDOW, band.point(lo, -t), band.point(hi, -t), band.point(hi, t),
                 band.point(lo, t), closed=True, sure=sure)
        pen.line(WINDOW, band.point(lo), band.point(hi), sure=sure)
        return
    if hole.kind == "sliding":
        middle, d = (lo + hi) / 2, min(t, (hi - lo) / 8) * 0.4
        lap = 0.04 * (hi - lo)
        for a, b, n in ((lo, middle + lap, d), (middle - lap, hi, -d)):
            pen.line(DOOR, band.point(a, n - d * 0.7), band.point(b, n - d * 0.7),
                     band.point(b, n + d * 0.7), band.point(a, n + d * 0.7), closed=True,
                     sure=sure)
        return
    leaves = [(hole.hinge, hi - lo)] if hole.kind == "door" else [
        (-1, (hi - lo) / 2), (1, (hi - lo) / 2)]
    for hinge, r in leaves:
        along = lo if hinge < 0 else hi
        face = hole.side * t
        c, tip = band.point(along, face), band.point(along, face + hole.side * r)
        shut = band.point(along - hinge * r, face)
        pen.line(DOOR, c, tip, sure=sure)
        a, b = (math.degrees(math.atan2(p[1] - c[1], p[0] - c[0])) % 360 for p in (shut, tip))
        if (b - a) % 360 > 180:
            a, b = b, a
        pen.add("arc", DOOR, c=tuple(map(float, c)), r=float(r), a0=round(a, 6),
                a1=round(b, 6), sure=sure)


def _writing(pen: _Pen, written, fit, x_of, y_of) -> None:
    drawn = {}
    for size in fit.sizes:
        if fit.scale and not size.room and size.value and not (
                abs(math.log(size.value / _length(size, fit))) > 0.25):
            drawn[id(size.word)] = size
    height = _usual_height(written)
    for word in written:
        x, y = x_of(word.middle[0]), y_of(word.middle[1])
        k = 1.0 if fit.scale is None else fit.scale[1 if not word.upright else 0]
        h = 0.72 * (height if abs(word.high / height - 1) < 0.3 else word.high) * k
        size = drawn.get(id(word))
        if size:
            _dimension(pen, size, fit, h)
            continue
        text = word.text
        both = words.pair(text)
        if both and fit.scale:
            mine = [s for s in fit.sizes if s.word is word]
            if len(mine) == 2:
                first, second = mine if any(
                    o[0] == mine[0].text for o in both[0]) else mine[::-1]
                text = f"{first.text} x {second.text}"
        wide = word.wide * k
        px, py = (x - wide / 2, y - h / 2) if not word.upright else (x + h / 2, y - wide / 2)
        pen.add("text", TEXT, pts=[(px, py)], text=text, h=h, w=wide,
                rot=90.0 if word.upright else 0.0, sure=word.sure > 0.8)


def _usual_height(written) -> float:
    return float(np.median([w.high for w in written])) if written else 1.0


def _length(size, fit) -> float:
    return fit.scale[0 if size.across else 1] * (size.span[1] - size.span[0])


def _dimension(pen: _Pen, size, fit, h: float) -> None:
    """Redraw a dimension: line, end ticks and the size."""
    axis = 0 if size.across else 1
    a, b = (fit.mm(axis, p) for p in size.span)
    if size.ok and size.exact:
        a, b = size.exact
    level = fit.mm(1 - axis, size.level)
    tick = 0.5 * h

    def at(along, over):
        return (along, level + over) if size.across else (level - over, along)

    pen.line(DIMS, at(a, 0), at(b, 0))
    for s in (a, b):
        pen.line(DIMS, at(s, -tick), at(s, tick))
        pen.line(DIMS, at(s - tick * 0.6, -tick * 0.6), at(s + tick * 0.6, tick * 0.6))
    wide = 0.62 * h * len(size.text) / 0.72
    x, y = at((a + b) / 2 - wide / 2, 0.45 * h)
    pen.add("text", DIMS, pts=[(x, y)], text=size.text, h=h, w=wide,
            rot=0.0 if size.across else 90.0, sure=size.ok)


def _picture(flat: np.ndarray, fit) -> dict:
    """The straightened sheet, to lie under the lines on the page."""
    small = sheet.shrink(flat, 2000)
    data = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 72])[1].tobytes()
    h, w = flat.shape
    box = [0.0, 0.0, float(w), float(h)]
    if fit.scale:
        # One straight stretch for the whole picture, laid through all walls.
        box = []
        for axis, size in ((0, w), (1, h)):
            px, mm = fit.maps[axis]
            k = fit.scale[axis]
            start = float(np.mean(mm - px * k))
            box.append((start, start + size * k))
        box = [box[0][0], box[1][0], box[0][1], box[1][1]]
    return {"data": "data:image/jpeg;base64," + base64.b64encode(data).decode(), "box": box}
