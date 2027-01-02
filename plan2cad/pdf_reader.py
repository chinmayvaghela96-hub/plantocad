"""Read a PDF page's real vector geometry (not a picture of it)."""

import io
import math
import re
from collections import Counter, defaultdict

from pdfminer import utils
from pdfminer.pdfdevice import PDFTextDevice
from pdfminer.pdfdocument import PDFDocument, PDFPasswordIncorrect, PDFTextExtractionNotAllowed
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser
from pdfminer.pdftypes import PDFObjRef, resolve1, stream_value
from pdfminer.psparser import PSLiteral, literal_name
from shapely.geometry import LineString, Polygon, box

from . import pages
from .model import HOLE, DrawingError, Item, Pt, arc_angles, fit_circle
from .pdf_tokens import Word, tokens
from .scale import FLOOR_TITLE, SIDE_TITLE, parse_room_size
from .tidy import tidy

# Plotters round coordinates, so a "horizontal" line can be out by a hundredth of a
# point. Only differences this small (0.007 mm on paper) are straightened.
_ORTHO_SNAP = 0.02
_MAX_ITEMS = 250_000


def _string(value) -> str:
    value = resolve1(value)
    return utils.decode_text(value) if isinstance(value, bytes) else str(value or "")


class _Interpreter(PDFPageInterpreter):
    """Adds what pdfminer skips: optional-content layers and rectangular clipping."""

    def init_state(self, ctm) -> None:
        super().init_state(ctm)
        self._clips = []
        self._pending = False
        if not hasattr(self.device, "clip"):
            self.device.clip = None

    def execute(self, streams) -> None:
        found = [stream_value(s) for s in streams]
        if any(s.objid is None or s.objid in self.parent_stream_ids for s in found):
            return super().execute(streams)
        read = tokens(b"\n".join(s.get_data() for s in found))
        if read is None:
            return super().execute(streams)
        self.stream_ids.clear()
        self.stream_ids.update(s.objid for s in found)
        known: dict[str, tuple | None] = {}
        for value in read:
            if type(value) is not Word:
                self.push(value)
                continue
            if value not in known:
                name = value.replace("*", "_a").replace('"', "_w").replace("'", "_q")
                method = getattr(self, f"do_{name}", None)
                known[value] = method and (method, method.__code__.co_argcount - 1)
            if known[value]:
                method, count = known[value]
                values = self.pop(count) if count else []
                if len(values) == count:
                    method(*values)
        return None

    def do_BDC(self, tag, props) -> None:
        name = None
        if isinstance(tag, PSLiteral) and tag.name == "OC" and isinstance(props, PSLiteral):
            table = resolve1((self.resources or {}).get("Properties")) or {}
            name = self.device.layer_name(table.get(literal_name(props)))
        self.device.push_layer(name)

    def do_BMC(self, tag) -> None:
        self.device.push_layer(None)

    def do_EMC(self) -> None:
        self.device.pop_layer()

    def do_Do(self, xobjid) -> None:
        xobj = None
        try:
            xobj = resolve1(self.xobjmap[literal_name(xobjid)])
            content = xobj.get("OC")
        except (KeyError, AttributeError):
            content = None
        saved = self.device.clip
        self.device.push_layer(self.device.layer_name(content) if content else None)
        try:
            if xobj is not None and (bounds := resolve1(xobj.get("BBox"))):
                x0, y0, x1, y1 = map(resolve1, bounds)
                local = resolve1(xobj.get("Matrix")) or (1, 0, 0, 1, 0, 0)
                matrix = utils.mult_matrix(tuple(map(resolve1, local)), self.ctm)
                self._intersect([utils.apply_matrix_pt(matrix, (x, y))
                                 for x in (x0, x1) for y in (y0, y1)])
            super().do_Do(xobjid)
        finally:
            self.device.pop_layer()
            self.device.clip = saved
            self.device.set_ctm(self.ctm)

    def do_q(self) -> None:
        super().do_q()
        self._clips.append(self.device.clip)

    def do_Q(self) -> None:
        super().do_Q()
        if self._clips:
            self.device.clip = self._clips.pop()

    def do_W(self) -> None:
        self._pending = True

    do_W_a = do_W

    def _apply_clip(self, path) -> None:
        if not self._pending:
            return
        self._pending = False
        points = [
            utils.apply_matrix_pt(self.ctm, op[i : i + 2])
            for op in path
            for i in range(1, len(op), 2)
        ]
        if not points:
            return
        self._intersect(points)

    def _intersect(self, points) -> None:
        xs, ys = zip(*points)
        new = (min(xs), min(ys), max(xs), max(ys))
        old = self.device.clip
        if old:
            new = (*map(max, new[:2], old[:2]), *map(min, new[2:], old[2:]))
        self.device.clip = new

    def _paint(name):  # noqa: N805
        def method(self, *args):
            path = list(self.curpath)
            getattr(PDFPageInterpreter, name)(self, *args)
            self._apply_clip(path)

        return method

    for _name in ("do_n", "do_S", "do_f", "do_f_a", "do_B", "do_B_a"):
        locals()[_name] = _paint(_name)
    del _name, _paint


class _Device(PDFTextDevice):
    def __init__(self, manager, hidden: set[int], most: int = _MAX_ITEMS,
                 white: bool = False) -> None:
        super().__init__(manager)
        self.most, self.white = most, white
        self.clips: Counter = Counter()  # windows on the page, and how much is drawn in each
        self.items: list[Item] = []
        self.hidden = hidden
        self.stack: list[str | None] = []
        self.image_area = 0.0
        self.clip = None
        self.sheet = None
        self._last = None  # text run being assembled
        self._dots: list[Pt] = []  # a line plotted as dots, being assembled
        self._dot_style: dict = {}

    # -- layers ---------------------------------------------------------------
    def layer_name(self, ref) -> str | None:
        """Layer name, or "" when the layer is switched off in the PDF."""
        if isinstance(ref, PDFObjRef) and ref.objid in self.hidden:
            return ""
        group = resolve1(ref)
        if not isinstance(group, dict):
            return None
        members = resolve1(group.get("OCGs"))
        if members:  # membership dictionary: visible if any member is
            members = members if isinstance(members, list) else [group["OCGs"]]
            names = [self.layer_name(member) for member in members]
            return next((n for n in names if n), "" if "" in names else None)
        return _string(group.get("Name")) or None

    def push_layer(self, name: str | None) -> None:
        self.stack.append(name)

    def pop_layer(self) -> None:
        if self.stack:
            self.stack.pop()

    @property
    def _visible(self) -> bool:
        return "" not in self.stack

    @property
    def _layer(self) -> str:
        return next((name for name in reversed(self.stack) if name), "")

    # -- output ---------------------------------------------------------------
    def _add(self, kind: str, **values) -> Item:
        if len(self.items) >= self.most:
            raise DrawingError("This page has too many lines for a floor plan. If it shows a road, "
                               "open it in Lane marking. Otherwise export the plan alone.")
        item = Item(id=len(self.items), kind=kind, src=self._layer, **values)
        self.items.append(item)
        return item

    def render_image(self, name, stream) -> None:
        a, b, c, d, _, _ = self.ctm
        if self._visible:
            self.image_area += abs(a * d - b * c)

    def render_char(self, matrix, font, fontsize, scaling, rise, cid, ncs, state) -> float:
        advance = font.char_width(cid) * fontsize * scaling
        try:
            char = font.to_unichr(cid)
        except Exception:
            char = ""
        a, b, c, d, x, y = matrix
        x, y = x + c * rise, y + d * rise
        size = fontsize * math.hypot(c, d)
        if not char or not self._visible or size <= 0:
            return advance
        if self.clip and not self._inside((x, y)):
            return advance
        along = math.hypot(a, b) or 1.0
        ux, uy = a / along, b / along
        width = advance * along
        run = self._last
        if run and run["layer"] == self._layer and abs(run["size"] - size) < 0.05 * size:
            dx, dy = x - run["x"], y - run["y"]
            gap = dx * ux + dy * uy
            drift = abs(-dx * uy + dy * ux)
            if run["u"][0] * ux + run["u"][1] * uy > 0.9999 and drift < 0.1 * size and (
                -0.3 * size < gap < 0.8 * size
            ):
                item = run["item"]
                if gap > 0.2 * size and not item.text.endswith(" ") and char != " ":
                    item.text += " "
                item.text += char
                item.w += gap + width
                run["x"], run["y"] = x + width * ux, y + width * uy
                return advance
        item = self._add(
            "text",
            pts=[(x, y)],
            text=char,
            h=size * 0.7,  # capital-letter height of the font size
            w=width,
            rot=math.degrees(math.atan2(uy, ux)) % 360,
        )
        self._last = {
            "item": item, "size": size, "u": (ux, uy), "layer": self._layer,
            "x": x + width * ux, "y": y + width * uy,
        }
        return advance

    def _inside(self, p: Pt, slack: float = 0.01) -> bool:
        x0, y0, x1, y1 = self.clip
        return x0 - slack <= p[0] <= x1 + slack and y0 - slack <= p[1] <= y1 + slack

    def paint_path(self, state, stroke, fill, evenodd, path) -> None:
        if not self._visible:
            return
        if self.clip and self.clip != self.sheet:
            self.clips[tuple(round(v, 1) for v in self.clip)] += 1
        color = state.scolor if stroke else state.ncolor
        if not stroke and not self.white and _is_white(color):
            return  # a white mask, not linework
        a, b, c, d, _, _ = self.ctm
        width = state.linewidth * math.sqrt(abs(a * d - b * c)) if stroke else 0.0
        style = {
            "pen": f"{width:.2f}|{_color(color)}|{'s' if stroke else 'f'}",
            "dashed": bool(stroke and state.dash and state.dash[0]),
            "filled": bool(fill),
            "fill": _color(state.ncolor) if fill else "",
        }
        paths = list(_subpaths(path, self.ctm))
        if stroke and not fill and not paths:
            self._dot(path, width, style)
            return
        self.end_dots()
        if fill and not stroke:
            for n, (parts, closed) in enumerate(paths):
                if parts and not closed:
                    start, end = parts[0][1][0], parts[-1][1][-1]
                    if end != start:
                        parts.append(("l", [end, start]))
                    paths[n] = parts, True
        holes = _holes(paths, evenodd) if fill and len(paths) > 1 else set()
        for n, (parts, closed) in enumerate(paths):
            style["fill"] = style["fill"].removesuffix(HOLE) + (HOLE if n in holes else "")
            for shape in _shapes(parts, closed, bool(fill and not stroke)):
                for piece in _clipped(shape, self.clip, self._inside, fill):
                    self._add(**piece, **style)


    def _dot(self, path, width: float, style: dict) -> None:
        """AutoCAD plots a dotted line as hundreds of strokes without any length."""
        if not path or path[0][0] != "m":
            return
        at = utils.apply_matrix_pt(self.ctm, path[0][1:3])
        dots, same = self._dots, self._dot_style == {**style, "src": self._layer,
                                                     "clip": self.clip}
        if dots and same:
            step = math.dist(dots[-1], at)
            if step < 1e-9:
                return
            before = math.dist(*dots[-2:]) if len(dots) > 1 else 0
            if step <= max(3 * width, 1.6 * before, 0.6 if not before else 0):
                dots.append(at)
                return
        self.end_dots()
        self._dots = [at]
        self._dot_style = {**style, "src": self._layer, "clip": self.clip}

    def end_dots(self) -> None:
        """Turn the dots seen so far into the line or arc they stand for."""
        dots, self._dots = self._dots, []
        style, self._dot_style = self._dot_style, {}
        if len(dots) < 5:
            return
        layer, clip = style.pop("src"), style.pop("clip")
        steps = sorted(math.dist(a, b) for a, b in zip(dots, dots[1:]))
        width = float(style["pen"].split("|")[0])
        style["dashed"] = steps[len(steps) // 2] > 1.5 * width
        size = max(math.dist(dots[0], p) for p in dots)
        if size < 4 * steps[len(steps) // 2]:
            return  # a blot
        shape = _arc_shape(dots, 0.03 + size * 0.002)
        if not shape:
            line = LineString(dots).simplify(0.03 + size * 0.0005)
            shape = {"kind": "poly", "pts": _straighten(list(line.coords))}
        for piece in _clipped(shape, clip, self._inside_of(clip)):
            self._add(**piece, **style).src = layer

    @staticmethod
    def _inside_of(clip, slack: float = 0.01):
        return lambda p: clip[0] - slack <= p[0] <= clip[2] + slack and (
            clip[1] - slack <= p[1] <= clip[3] + slack)


def _holes(paths, evenodd=False) -> set[int]:
    """Which outlines of one filled shape are cut out of it: rooms in solid walls."""
    if len(paths) > 500:
        return set()
    rings = []
    for parts, _ in paths:
        points = [parts[0][1][0], *(p[-1] for _, p in parts)] if parts else []
        straight = len(points) > 3 and all(kind == "l" for kind, _ in parts)
        ring = Polygon(points) if straight else None
        rings.append(ring if ring is not None and ring.is_valid and ring.area > 0 else None)
    out = set()
    for n, ring in enumerate(rings):
        if ring is None:
            continue
        round_it = [r for m, r in enumerate(rings) if m != n and r is not None
                    and r.area > ring.area and r.contains(ring)]
        winding = sum(1 if r.exterior.is_ccw else -1 for r in round_it)
        if (len(round_it) % 2 if evenodd else winding == (-1 if ring.exterior.is_ccw else 1)):
            out.add(n)
    return out


def _is_white(color) -> bool:
    values = color if isinstance(color, (list, tuple)) else [color]
    if not all(isinstance(v, (int, float)) for v in values):
        return False
    if len(values) == 4:
        return max(values) <= 0.02
    return len(values) in (1, 3) and min(values) >= 0.98


def _color(color) -> str:
    values = color if isinstance(color, (list, tuple)) else [color]
    return ",".join(f"{v:.2f}" if isinstance(v, (int, float)) else str(v) for v in values)


def _subpaths(path, ctm):
    """Yield ([(kind, points)], closed) with every point transformed to page space."""

    def at(x, y) -> Pt:
        return utils.apply_matrix_pt(ctm, (x, y))

    parts, start, current, closed = [], None, None, False
    for op in path:
        kind, values = op[0], op[1:]
        if kind == "m":
            if parts:
                yield parts, closed
            parts, closed = [], False
            start = current = at(*values)
            continue
        if current is None:
            continue
        if closed:  # drawing on after a close starts a new subpath at the same point
            yield parts, True
            parts, closed = [], False
        if kind == "l":
            end = at(*values)
            if end != current:
                parts.append(("l", [current, end]))
            current = end
        elif kind in ("c", "v", "y"):
            p = [at(*values[i : i + 2]) for i in range(0, len(values), 2)]
            if kind == "v":
                p = [current, *p]
            elif kind == "y":
                p = [*p, p[-1]]
            parts.append(("c", [current, *p]))
            current = p[-1]
        elif kind == "h":
            if current != start:
                parts.append(("l", [current, start]))
            current, closed = start, True
    if parts:
        yield parts, closed


def _bezier(p, steps: int) -> list[Pt]:
    out = []
    for i in range(steps + 1):
        t = i / steps
        k = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3)
        out.append(tuple(sum(w * q[axis] for w, q in zip(k, p)) for axis in (0, 1)))
    out[0], out[-1] = tuple(p[0]), tuple(p[-1])
    return out


def _straighten(points: list[Pt]) -> list[Pt]:
    out = [points[0]]
    for x, y in points[1:]:
        px, py = out[-1]
        if abs(y - py) <= _ORTHO_SNAP < abs(x - px):
            y = py
        elif abs(x - px) <= _ORTHO_SNAP < abs(y - py):
            x = px
        out.append((x, y))
    return out


def _arc_shape(points: list[Pt], tolerance: float) -> dict | None:
    fit = fit_circle(points)
    if not fit:
        return None
    center, radius, error = fit
    size = max(math.dist(points[0], p) for p in points)
    if error > tolerance or radius > 50 * size:
        return None
    a0, a1, sweep = arc_angles(center, points)
    if abs(sweep) >= 359:
        return {"kind": "circle", "c": center, "r": radius}
    return {"kind": "arc", "c": center, "r": radius, "a0": a0, "a1": a1}


def _line_run(points: list[Pt], closed: bool, thin_fill: bool) -> dict:
    """A run of straight pieces; recognise circles and arcs plotted as short chords."""
    if len(points) >= 8:
        chords = [math.dist(a, b) for a, b in zip(points, points[1:])]
        typical = sorted(chords)[len(chords) // 2]
        if all(c <= typical * 1.1 for c in chords) and all(
            c >= typical * 0.8 for c in chords[1:-1]
        ):
            arc = _arc_shape(points, 0.02 + typical * 0.01)
            if arc:
                return arc
    if closed and thin_fill and len(points) == 5:  # wide line plotted as a filled sliver
        sides = [math.dist(a, b) for a, b in zip(points, points[1:])]
        i = 0 if sides[0] < sides[1] else 1
        if max(sides[i], sides[i + 2]) < 0.8 and min(sides[1 - i], sides[3 - i]) > 5 * sides[i]:
            quad = points[:4]
            ends = [(quad[i], quad[i + 1]), (quad[(i + 2) % 4], quad[(i + 3) % 4])]
            middle = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in ends]
            return {"kind": "poly", "pts": _straighten(middle)}
    if closed and len(points) > 3 and points[0] == points[-1]:
        straight = _straighten(points)
        # Straightening must not pull the closing corner apart.
        points = straight if math.dist(straight[0], straight[-1]) < 1e-9 else points
        return {"kind": "poly", "pts": points[:-1], "closed": True}
    return {"kind": "poly", "pts": _straighten(points)}


def _swing_and_leaf(points: list[Pt]) -> list[dict] | None:
    """A door drawn in one stroke: the swing as short chords, then the leaf back to the hinge."""
    if not 7 <= len(points) <= 60:
        return None
    chords = [math.dist(a, b) for a, b in zip(points, points[1:])]
    typical = sorted(chords)[len(chords) // 2]
    even = [0.8 * typical <= c <= 1.1 * typical for c in chords]
    first = even.index(True)
    last = first
    while last < len(even) and even[last]:
        last += 1
    run, before, after = points[first:last + 1], points[:first + 1], points[last:]
    if last - first < 5 or not 1 <= len(chords) - (last - first) <= 4:
        return None
    arc = _arc_shape(run, 0.02 + typical * 0.02)
    if not arc or arc["kind"] != "arc" or not 50 <= (arc["a1"] - arc["a0"]) % 360 <= 130:
        return None
    if min(math.dist(arc["c"], p) for p in (*before[:-1], *after[1:])) > 0.06 * arc["r"]:
        return None  # a rounded corner; a leaf ends at the middle of its swing
    return [arc, *({"kind": "poly", "pts": _straighten(p)} for p in (before, after)
                   if len(p) > 1)]


def _shapes(parts, closed: bool, thin_fill: bool):
    if not parts:  # a shape without any line in it
        return
    if all(kind == "l" for kind, _ in parts):
        points = [parts[0][1][0], *(p[-1] for _, p in parts)]
        yield from _swing_and_leaf(points) or [_line_run(points, closed, thin_fill)]
        return
    arcs: list[dict] = []
    line: list[Pt] = []
    for kind, points in parts:
        if kind == "l":
            line = line or [points[0]]
            line.append(points[1])
            continue
        if line:
            yield _line_run(line, False, False)
            line = []
        samples = _bezier(points, 8)
        size = max(math.dist(samples[0], p) for p in samples)
        if size == 0:
            continue
        shape = _arc_shape(samples, 0.01 + size * 0.0015)
        if shape and shape["kind"] == "arc":
            last = arcs[-1] if arcs else None
            limit = 0.02 + shape["r"] * 0.003
            if (
                last
                and last["kind"] == "arc"
                and math.dist(last["c"], shape["c"]) < limit
                and abs(last["r"] - shape["r"]) < limit
                and math.dist(last["points"][-1], samples[0]) < 1e-6
            ):
                last["points"] += samples[1:]
                continue
            arcs.append({**shape, "points": samples})
        else:
            arcs.append({"kind": "poly", "pts": samples, "points": samples})
    if line:
        yield _line_run(line, False, False)
    for arc in arcs:
        points = arc.pop("points")
        if arc["kind"] == "arc":
            # Refit over the whole curve: more exact than any one Bezier piece.
            merged = _arc_shape(points, 0.03 + arc["r"] * 0.004)
            yield merged or {"kind": "poly", "pts": points}
        else:
            yield arc


def _clip_segment(a: Pt, b: Pt, rect) -> tuple[Pt, Pt] | None:
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, a[0] - rect[0]), (dx, rect[2] - a[0]), (-dy, a[1] - rect[1]), (dy, rect[3] - a[1])
    ):
        if p == 0:
            if q < 0:
                return None
        elif p < 0:
            t0 = max(t0, q / p)
        else:
            t1 = min(t1, q / p)
    if t0 >= t1:
        return None
    return (
        (a[0] + dx * t0, a[1] + dy * t0) if t0 else a,
        (a[0] + dx * t1, a[1] + dy * t1) if t1 < 1 else b,
    )


def _clipped(shape: dict, rect, inside, fill=False):
    if not rect:
        yield shape
        return
    probe = Item(id=0, **shape)
    points = probe.outline_points()
    if rect[0] >= rect[2] or rect[1] >= rect[3]:
        return
    if all(inside(p) for p in points):
        yield shape
        return
    if fill and (probe.closed or probe.kind == "circle") and len(points) >= 3:
        polygon = Polygon(points)
        if polygon.is_valid:
            clipped = polygon.intersection(box(*rect))
            for part in getattr(clipped, "geoms", [clipped]):
                if isinstance(part, Polygon) and not part.is_empty:
                    yield {"kind": "poly", "pts": list(part.exterior.coords)[:-1], "closed": True}
            return
    run: list[Pt] = []
    for a, b in probe.segments():
        piece = _clip_segment(a, b, rect)
        if piece and run and run[-1] == piece[0]:
            run.append(piece[1])
            continue
        if len(run) > 1:
            yield {"kind": "poly", "pts": run}
        run = list(piece) if piece else []
    if len(run) > 1:
        yield {"kind": "poly", "pts": run}


def _shx_text(page: PDFPage, ctm, device: _Device) -> None:
    """AutoCAD draws SHX fonts as lines but stores the wording in PDF comments."""
    for ref in resolve1(page.annots) or []:
        note = resolve1(ref)
        if not isinstance(note, dict) or _string(note.get("T")) != "AutoCAD SHX Text":
            continue
        rect = [resolve1(v) for v in resolve1(note.get("Rect")) or []]
        content = _string(note.get("Contents")).strip()
        if len(rect) != 4 or not content:
            continue
        (ax, ay), (bx, by) = (utils.apply_matrix_pt(ctm, rect[i : i + 2]) for i in (0, 2))
        x0, x1, y0, y1 = min(ax, bx), max(ax, bx), min(ay, by), max(ay, by)
        if device.sheet and (x1 < 0 or y1 < 0 or x0 > device.sheet[2] or y0 > device.sheet[3]):
            continue
        upright = len(content) > 1 and y1 - y0 > x1 - x0
        device._add(
            "text",
            pts=[(x1, y0) if upright else (x0, y0)],
            text=content,
            h=(x1 - x0) if upright else (y1 - y0),
            w=(y1 - y0) if upright else (x1 - x0),
            rot=90.0 if upright else 0.0,
            outline=True,
        )


def _dedupe(items: list[Item]) -> list[Item]:
    """Drop exact repeats (plotters often draw shared edges twice)."""
    seen, out = {}, []
    for item in items:
        if item.kind == "text":
            item.text = item.text.strip()
            if not item.text:
                continue
        points = [(round(x, 3), round(y, 3)) for x, y in item.outline_points()]
        key = (item.kind, item.text, item.src, item.closed,
               min(tuple(points), tuple(points[::-1])))
        if key not in seen:
            seen[key] = item
            out.append(item)
        elif item.fill and not seen[key].fill:  # an outline, and its filling after it
            seen[key].fill = item.fill
    for i, item in enumerate(out):
        item.id = i
    return out


def page_picture(content: bytes, page_number: int):
    """A scanned page as a gray picture, at the sharpness it was scanned with or near it."""
    import numpy as np

    try:
        with pages.opened(content) as document:
            page = document[page_number - 1]
            longest = max(page.get_size())
            bitmap = page.render(scale=min(300 / 72, 5000 / longest), grayscale=True)
            return np.array(bitmap.to_pil().convert("L"))
    except Exception as exc:
        raise DrawingError("This PDF page is damaged and could not be read.") from exc


def first_plan(content: bytes) -> int:
    """The first page that has a floor plan's writing on it; many sets open with a cover."""
    try:
        with pages.opened(content) as document:
            for number in range(min(len(document), 40)):
                lines = document[number].get_textpage().get_text_range().splitlines()
                sizes = sum(bool(parse_room_size(line)) for line in lines)
                # A numbered line or a long one is the cover's sheet list or a note, not a title.
                if sizes >= 2 or any(
                    FLOOR_TITLE.search(line) and not SIDE_TITLE.search(line) and len(line) <= 60
                    and not re.match(r"\s*\d+\s*[.)]|.*\bpartial\b", line, re.I) for line in lines
                ):
                    return number + 1
    except Exception:  # the reader itself says what is wrong with a damaged file
        pass
    return 1


def _solid_strokes(items: list[Item]) -> list[Item]:
    """Black walls plotted as many strokes side by side become one filled shape.

    The strokes lie closer together than the pen is wide, so on paper no white is left.
    """
    pens = defaultdict(list)
    for item in items:
        if item.kind == "poly" and len(item.pts) == 2 and not item.dashed:
            (ax, ay), (bx, by) = item.pts
            if (ax, ay) != (bx, by):
                turn = round(math.degrees(math.atan2(by - ay, bx - ax)) % 180) % 180
                pens[item.pen, item.src, turn].append(item)
    gone, filled = set(), []
    for (pen, src, turn), own in pens.items():
        width = float(pen.partition("|")[0])
        if len(own) < 8 or width <= 0:
            continue
        angle = math.radians(turn)
        d, n = (math.cos(angle), math.sin(angle)), (-math.sin(angle), math.cos(angle))
        rows = []
        for item in own:
            along = sorted((p[0] * d[0] + p[1] * d[1], p) for p in item.pts)
            middle = [(a + b) / 2 for a, b in zip(*item.pts)]
            rows.append((middle[0] * n[0] + middle[1] * n[1], *along[0], *along[1], item.id))
        rows.sort()
        bundles: list[list] = []  # those that the next stroke can still join
        done = []
        for row in rows:
            still = []
            for bundle in bundles:
                (still if row[0] - bundle[-1][0] <= 1.02 * width else done).append(bundle)
            bundles = still
            for bundle in bundles:
                low, high = bundle[-1][1], bundle[-1][3]
                shared = min(high, row[3]) - max(low, row[1])
                if row[0] - bundle[-1][0] > 1e-3 and shared >= 0.6 * max(
                        high - low, row[3] - row[1]):
                    bundle.append(row)
                    break
            else:
                bundles.append([row])
        for bundle in done + bundles:
            if len(bundle) < 8 or bundle[-1][0] - bundle[0][0] < 3 * width:
                continue
            ring = [r[2] for r in bundle] + [r[4] for r in reversed(bundle)]
            shape = Polygon(ring).simplify(0.4 * width)
            if not shape.is_valid or shape.area < 1e-6:
                continue
            gone.update(r[5] for r in bundle)
            color = pen.split("|")[1]
            filled.append(Item(id=0, kind="poly", pts=list(shape.exterior.coords)[:-1],
                               closed=True, src=src, pen=f"0.00|{color}|f", filled=True,
                               fill=color))
    if not filled:
        return items
    items = [item for item in items if item.id not in gone] + filled
    for i, item in enumerate(items):
        item.id = i
    return items


def read_pdf(content: bytes, page_number: int = 1, most: int = _MAX_ITEMS,
             white: bool = False) -> dict:
    """``most``: lines to accept. ``white``: keep white shapes, which can be road paint."""
    try:
        document = PDFDocument(PDFParser(io.BytesIO(content)))
        pages = list(PDFPage.create_pages(document))
    except (PDFPasswordIncorrect, PDFTextExtractionNotAllowed) as exc:
        raise DrawingError("This PDF is password protected. Save an unlocked copy.") from exc
    except Exception as exc:
        raise DrawingError("This file could not be read as a PDF.") from exc
    if not 1 <= page_number <= len(pages):
        raise DrawingError(f"This PDF has {len(pages)} page(s).")

    properties = resolve1(document.catalog.get("OCProperties")) or {}
    config = resolve1(properties.get("D")) or {}
    hidden = {ref.objid for ref in resolve1(config.get("OFF")) or [] if isinstance(ref, PDFObjRef)}

    page = pages[page_number - 1]
    manager = PDFResourceManager()
    device = _Device(manager, hidden, most, white)
    interpreter = _Interpreter(manager, device)
    try:
        # Use one transform for paths, glyphs and annotations, in physical PDF points.
        media, crop = page.mediabox, page.cropbox
        x0, y0 = map(max, media[:2], crop[:2])
        x1, y1 = map(min, media[2:], crop[2:])
        unit = float(resolve1(page.attrs.get("UserUnit", 1)))
        width, height = (x1 - x0) * unit, (y1 - y0) * unit
        if not (unit > 0 and 0 < width < math.inf and 0 < height < math.inf):
            raise DrawingError("Save the PDF with a valid page size and crop box.")
        turn = page.rotate % 360
        matrix = {
            0: (1, 0, 0, 1, -x0, -y0),
            90: (0, -1, 1, 0, -y0, x1),
            180: (-1, 0, 0, -1, x1, y1),
            270: (0, 1, -1, 0, y1, -x0),
        }[turn]
        matrix = tuple(v * unit for v in matrix)
        if turn in (90, 270):
            width, height = height, width
        device.sheet = device.clip = (0, 0, width, height)
        device.begin_page(page, matrix)
        interpreter.render_contents(page.resources, page.contents, ctm=matrix)
        device.end_dots()
        device.end_page(page)
        _shx_text(page, matrix, device)
    except DrawingError:
        raise
    except Exception as exc:
        raise DrawingError("This PDF page is damaged and could not be read.") from exc

    items = tidy(_solid_strokes(_dedupe(device.items)))
    lines = sum(item.kind != "text" for item in items)
    return {
        "items": items,
        "pages": len(pages),
        "page": page_number,
        "size": (width, height),
        "clips": device.clips if not turn and not (x0 or y0) else Counter(),
        "is_scan": lines < 30 and device.image_area > 0.3 * width * height,
        "has_image": device.image_area > 0.1 * width * height,
    }
