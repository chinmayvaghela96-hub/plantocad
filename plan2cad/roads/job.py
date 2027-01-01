"""Lane marking as a job: a road drawing comes in, the marked drawing and its sheets go out."""

import io
import math
import re
import time
from dataclasses import dataclass, field, replace

import ezdxf
import numpy as np
import shapely
from ezdxf import path as ezpath
from ezdxf import recover
from ezdxf.enums import TextEntityAlignment
from shapely.affinity import rotate
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from .. import dwg, dxf_reader, pdf_reader
from ..model import DrawingError
from ..pdf_writer import Page, write
from . import lanes, sections, sheet

_KERB = re.compile(
    r"carriage|kerb|curb|road.?edge|edge.?of|pavement.?edge|\beop\b|c[/_ ]?way", re.I)
_NOT_KERB = re.compile(r"mark|hatch|text|dim|foot|centre|center|block|_kerb$", re.I)
_CENTRE = re.compile(r"cent(er|re).?line|\bcl\b|c[/_]l\b|road.?cent|cntr", re.I)
_MARKS = re.compile(r"mark|cat.?eye|stud|entry.?exit|zebra|crossing|arrow", re.I)
_LIMIT = re.compile(r"\brow\b|_row|right.?of.?way|boundary", re.I)
_PAPER = re.compile(r"note|anno|text|ttbl|title|border|sheet|review|legend|table|sign|dim|hatch|"
                    r"defpoints",
                    re.I)
_CROSSING = re.compile(r"pedestrian|zebra|cross.?walk", re.I)
MOST_LINES = 300_000  # on one PDF sheet; landscape sheets with hatching have 100,000
PATIENCE = 15  # seconds to look for the kerbs when no layer is named after them
UNITS = {"m": 1.0, "mm": 0.001, "cm": 0.01, "ft": 0.3048, "in": 0.0254}
COLORS = {"white": (1, 1, 1), "yellow": (0.95, 0.72, 0.0), "red": (0.85, 0, 0),
          "green": (0, 0.62, 0.24)}


@dataclass
class Source:
    """The lines of a drawing, by layer, in the drawing's own units."""

    lines: dict[str, list[np.ndarray]]
    kind: str
    doc: object = None
    pages: int = 1
    page: int = 1
    scales: list[float] = field(default_factory=list)  # 1:n notes on a PDF page
    marks: dict = field(default_factory=dict)  # places of marking that is already there
    old: list[str] = field(default_factory=list)  # its layers, near the road that was marked
    road: object = None  # the painted road surface, in drawing units
    whole: object = None  # what the sheet shows of the place
    notes: list[str] = field(default_factory=list)
    colors: dict = field(default_factory=dict)  # of the lines on a PDF, by layer
    sections: list = field(default_factory=list)  # a sheet of sections has no road to mark


@dataclass
class Job:
    source: Source
    kerb: list[str]
    centre: list[str]
    unit: float  # metres per drawing unit
    origin: np.ndarray  # drawing units
    marking: lanes.Marking
    kerbs: list[LineString]  # metres from the origin
    rest: list[LineString]
    limits: list[LineString]
    notes: list[str]


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #


def read(content: bytes, name: str, page: int = 1) -> Source:
    ending = name.rpartition(".")[2].lower()
    if ending == "dwg":
        content, ending = dwg.to_dxf(content), "dxf"
    if ending == "pdf":
        return _read_pdf(content, page)
    if ending != "dxf":
        raise DrawingError("Upload the road drawing as DWG, DXF or PDF.")
    try:
        doc = ezdxf.read(io.StringIO(content.decode("utf-8")))
    except Exception:
        try:
            doc, _ = recover.read(io.BytesIO(content))
        except Exception as exc:
            raise DrawingError("This file could not be read as a drawing.") from exc
    lines: dict[str, list] = {}
    marks: dict[str, list] = {}
    hidden = {layer.dxf.name.casefold() for layer in doc.layers
              if layer.is_off() or layer.is_frozen()}
    frozen = {layer.dxf.name.casefold() for layer in doc.layers if layer.is_frozen()}

    def collect(entities, parent, depth):
        for e in entities:
            layer = parent if parent and e.dxf.layer == "0" else e.dxf.layer
            kind = e.dxftype()
            # A frozen layer hides all of a block. One that is only off hides what lies on it.
            if layer.casefold() in (frozen if kind == "INSERT" else hidden):
                continue
            if kind == "INSERT":
                if depth == 0 and (_MARKS.search(layer) or _MARKS.search(e.dxf.name)):
                    marks.setdefault(layer, []).append((e.dxf.insert.x, e.dxf.insert.y))
                if depth < 3 and not _MARKS.search(layer) and not _MARKS.search(e.dxf.name):
                    try:
                        collect(e.virtual_entities(), layer, depth + 1)
                    except Exception:  # noqa: S112 - a damaged block must not stop the job
                        continue
                continue
            if kind not in ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"):
                continue
            pts = _points(e)
            if pts is not None:
                lines.setdefault(layer, []).append(pts)
                if _MARKS.search(layer):
                    marks.setdefault(layer, []).append(tuple(pts[0]))

    collect(doc.modelspace(), None, 0)
    if not lines:
        raise DrawingError("No lines were found in this drawing.")
    return Source(lines, "dxf", doc, marks=marks)


def _arc(cx, cy, r, start, end) -> list[tuple[float, float]]:
    steps = max(2, math.ceil(abs(end - start) / math.radians(5)))
    turns = np.linspace(start, end, steps + 1)
    return [(cx + r * math.cos(a), cy + r * math.sin(a)) for a in turns]


def _points(e) -> np.ndarray | None:
    """The line as points; curves in steps of 5 degrees."""
    kind = e.dxftype()
    try:
        if kind == "LINE":
            pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
        elif kind == "LWPOLYLINE" and abs(e.dxf.extrusion.z - 1) < 1e-6:
            raw = list(e.get_points("xyb"))
            if e.closed and len(raw) > 1:
                raw.append((*raw[0][:2], 0))
            pts = [raw[0][:2]]
            for (x, y, bulge), (x1, y1, _) in zip(raw, raw[1:]):
                size = math.dist((x, y), (x1, y1))
                if abs(bulge) > 1e-6 and size > 0:
                    sweep = 4 * math.atan(bulge)
                    r = size / 2 / math.sin(sweep / 2)
                    h = r * math.cos(sweep / 2)
                    cx = (x + x1) / 2 - (y1 - y) / size * h
                    cy = (y + y1) / 2 + (x1 - x) / size * h
                    a = math.atan2(y - cy, x - cx)
                    pts += _arc(cx, cy, abs(r), a, a + sweep)[1:-1]
                pts.append((x1, y1))
        elif kind in ("ARC", "CIRCLE") and abs(e.dxf.extrusion.z - 1) < 1e-6:
            a, b = (0, 360) if kind == "CIRCLE" else (e.dxf.start_angle, e.dxf.end_angle)
            sweep = (b - a) % 360 or (360 if b != a else 0)
            c = e.dxf.center
            pts = _arc(c.x, c.y, e.dxf.radius, math.radians(a), math.radians(a + sweep))
        else:
            shape = ezpath.make_path(e)
            ends = shape.control_vertices()
            size = max(math.dist((ends[0].x, ends[0].y), (v.x, v.y)) for v in ends)
            pts = [(v.x, v.y) for v in shape.flattening(max(size * 0.0004, 1e-9), segments=8)]
        out = np.array(pts, dtype=float)
    except (ValueError, ZeroDivisionError, TypeError, AttributeError, IndexError):
        return None
    if len(out) < 2 or not np.isfinite(out).all():
        return None
    keep = np.r_[True, np.any(np.diff(out, axis=0) != 0, axis=1)]
    return out[keep] if keep.sum() > 1 else None


def _read_pdf(content: bytes, page: int) -> Source:
    found = pdf_reader.read_pdf(content, page, MOST_LINES, white=True)
    if found["is_scan"]:
        raise DrawingError("This page is a picture. Lane marking needs a PDF saved from CAD, or "
                           "the DWG or DXF itself.")
    lines: dict[str, list] = {}
    texts, colors = [], {}
    named = {item.src for item in found["items"] if item.src}
    for item in found["items"]:
        if item.kind == "text":
            texts.append(item.text)
            continue
        if item.filled:
            continue
        pts = np.array(item.outline_points())
        if item.closed and len(pts) > 2:
            pts = np.vstack([pts, pts[:1]])
        if len(pts) > 1:
            key = item.src if len(named) > 1 else f"colour {item.pen or '#000000'}"
            lines.setdefault(key, []).append(pts)
            colors.setdefault(key, item.pen.split("|")[1] if item.pen.count("|") == 2 else "")
    scales = [float(m) for t in texts for m in re.findall(r"(?<![\d.])1\s*:\s*(\d{2,5})\b", t)
              if float(m) > 0]
    if not lines:
        raise DrawingError("No lines were found on this page. Try another page.")
    out = Source(lines, "pdf", pages=found["pages"], page=found["page"], scales=scales,
                 colors=colors)
    unit, _ = _unit(out, [])
    shapes = sheet.surface(found["items"], unit, _MARKS) if unit else []
    if shapes:
        views = sheet.places(found["items"], sheet.frames(found["clips"], found["size"]))
        if views:
            joined = sheet.Joined(views)
            out.lines = {k: made for k, v in lines.items() if (made := joined.lines(v))}
            out.road, out.whole = joined.area(shapes), joined.whole
            if len(views) > 1:
                out.notes.append(f"The sheet shows the road in {len(views)} pieces. They were "
                                 "joined, and what is drawn twice counts once.")
        else:
            out.road, out.whole = unary_union(shapes), None
        out.notes.append("The road is the surface painted on the sheet.")
        out.marks = {k: [p[0] for p in v] for k, v in out.lines.items() if _MARKS.search(k)}
    else:
        made = sections.find(found["items"])
        # A small section in the corner of a road plan leaves it a road plan.
        if sum(s.share(found["size"], len(found["items"])) for s in made) > 0.12:
            out.sections = made
            out.notes = sections.scale_remark(made, found["items"])
    return out


def sections_of_cad(content: bytes, name: str) -> Source:
    """The sections in a CAD file in which no road was found."""
    if name.lower().endswith(".dwg"):
        content = dwg.to_dxf(content)
    items = dxf_reader.read_dxf(content)["items"]
    return Source({}, "dxf", sections=sections.find(items))


# --------------------------------------------------------------------------- #
# Which lines are kerbs, and how big is a unit
# --------------------------------------------------------------------------- #


def _groups(lines: list[np.ndarray]) -> list[list[np.ndarray]]:
    """Drawings often hold several plans side by side; they are worked on one at a time."""
    boxes = np.array([[*p.min(axis=0), *p.max(axis=0)] for p in lines])
    size = float(np.median(np.sort(np.hypot(*(boxes[:, 2:] - boxes[:, :2]).T))[-20:]))
    grown = shapely.box(*(boxes + np.array([-1, -1, 1, 1]) * size * 0.35).T)
    whole = unary_union(grown)
    parts = list(getattr(whole, "geoms", [whole]))
    tree = shapely.STRtree(parts)
    home = tree.query(grown, predicate="intersects")
    out: dict[int, list] = {}
    for i, k in zip(*home):
        out.setdefault(int(k), []).append(lines[i])
    return sorted(out.values(), key=lambda g: -sum(_length(p) for p in g))


def _length(p: np.ndarray) -> float:
    return float(np.hypot(*np.diff(p, axis=0).T).sum())


def _road_size(lines: list[np.ndarray], unit: float) -> tuple[float, float, float]:
    """Area and usual width of the road these kerbs would make, in metres, and how much of
    the lines really is its edge."""
    corner = np.min([p.min(axis=0) for p in lines], axis=0)
    try:
        made = np.array([LineString((p - corner) * unit) for p in lines if _length(p) > 0])
        road, _ = lanes.road_area(list(made))
    except (DrawingError, shapely.errors.GEOSException):
        return 0.0, 0.0, 0.0
    rim = road.boundary.buffer(0.05)
    used = shapely.length(shapely.intersection(made, rim)).sum() / shapely.length(made).sum()
    return road.area, 2 * road.area / max(road.length, 1e-9), float(used)


def _unit(source: Source, lines: list[np.ndarray]) -> tuple[float, bool]:
    """Metres per unit, from the width of the road itself; file headers are often wrong."""
    if source.kind == "pdf":
        if not source.scales:
            return 0.0, False
        counts = {s: source.scales.count(s) for s in set(source.scales)}
        if list(counts.values()).count(max(counts.values())) != 1:
            return 0.0, False
        ratio = max(counts, key=counts.get)
        return ratio * 0.0254 / 72, True
    said = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}.get(source.doc.header.get("$INSUNITS", 0))
    order = sorted(UNITS, key=lambda u: (u != said, list(UNITS).index(u)))
    span = float(np.ptp(np.vstack(lines), axis=0).max())
    best = None
    for name in order:
        unit = UNITS[name]
        if not 40 < span * unit < 60000:
            continue
        begin = time.monotonic()
        area, width, _ = _road_size(lines, unit)
        slow = time.monotonic() - begin > PATIENCE
        if slow and (area < 200 or not 2.8 < width < 16):
            break  # this is no road, and another unit would take as long
        if area < 200 or not 2.8 < width < 16:
            continue
        good = 3.2 < width < (15.5 if name == said else 12)
        if best is None or good and not best[1]:
            best = (unit, good)
        if good:
            break
    return (best[0], True) if best else (0.0, False)


def guess(source: Source) -> dict:
    """The layers that hold kerbs and centre lines."""
    names = {k: sum(_length(p) for p in v) for k, v in source.lines.items()}
    kerb = [k for k in names if _KERB.search(k) and not _NOT_KERB.search(k)]
    if len(kerb) > 1:
        top = max(names[k] for k in kerb)
        kerb = [k for k in kerb if names[k] > 0.2 * top]
    if not kerb:
        tries = sorted((k for k in names if not any(
            kind.search(k) for kind in (_MARKS, _CENTRE, _PAPER))), key=lambda k: -names[k])[:8]
        scored = []
        begin = time.monotonic()
        for k in tries:
            if time.monotonic() - begin > PATIENCE:
                break
            lines = _groups(source.lines[k])[0]
            if len(lines) > 4000:
                continue
            unit, _ = _unit(source, lines)
            area, width, used = _road_size(lines, unit) if unit else (0, 0, 0)
            if 3 < width < 14:
                scored.append((area * used ** 3, k))
        kerb = [max(scored)[1]] if scored else []
    return {"kerb": kerb, "centre": guess_centre(source)}


def run(source: Source, kerb: list[str] | None = None, centre: list[str] | None = None,
        unit: float = 0.0, arrows: float = lanes.ARROWS, flip: bool = False,
        ways=()) -> Job:
    """Mark the biggest road in the drawing."""
    # The source can be shared by cached jobs with different kerb selections.
    source = replace(source, old=[])
    if source.road is not None and not kerb:  # no side to choose: the surface itself is known
        size = unit or _unit(source, [])[0]
        road, closers = sheet.clean(source.road, size, source.whole)
        if not road.is_empty:
            return _painted(source, road, closers, centre, size, arrows, ways)
    found = guess(source)
    kerb = [k for k in (kerb or found["kerb"]) if k in source.lines]
    centre = [k for k in (found["centre"] if centre is None else centre) if k in source.lines]
    if not kerb:
        raise DrawingError("The kerb lines were not recognised. Choose the layer they are on.")
    groups = _groups([p for k in kerb for p in source.lines[k]])
    notes = []
    chosen = None
    for group in groups[:4]:
        size, sure = (unit, True) if unit else _unit(source, group)
        if size and sum(_length(p) for p in group) * size > 80:
            chosen = (group, size, sure)
            break
    if chosen is None:
        raise DrawingError("The size of this drawing is not clear. Type its scale."
                           if source.kind == "pdf" else
                           "No road of a believable size was found on the chosen layer. "
                           "Choose another kerb layer or set the unit.")
    group, size, sure = chosen
    if not sure:
        notes.append("The unit of this drawing is a guess. Check one known width.")
    if len(groups) > 1:
        notes.append(f"The file holds {len(groups)} separate drawings; the biggest one was marked.")
    box = np.array([np.min([p.min(axis=0) for p in group], axis=0),
                    np.max([p.max(axis=0) for p in group], axis=0)])
    origin = np.floor(box[0] * size) / size

    def near(names) -> list[LineString]:
        out = []
        slack = 30 / size
        for k in names:
            for p in source.lines[k]:
                if (p.max(axis=0) > box[0] - slack).all() and (p.min(axis=0) < box[1] + slack
                                                               ).all():
                    line = LineString((p - origin) * size)
                    if line.length > 0.02:
                        out.append(line)
        return out

    for name, spots in source.marks.items():
        spots = np.array(spots)
        if name not in kerb and ((spots > box[0]) & (spots < box[1])).all(axis=1).sum() > 20:
            source.old.append(name)
    source.old = sorted(set(source.old))
    kerbs = [LineString((p - origin) * size) for p in group if _length(p) > 0]
    free = [k for k in source.lines if k not in kerb and k not in centre and k not in source.old]
    limits = near(k for k in free if _LIMIT.search(k))
    rest = near(k for k in free if not _LIMIT.search(k))
    if len(rest) > 40000:
        rest = sorted(rest, key=lambda g: -g.length)[:40000]
        notes.append("Very small lines were left out of the sheets.")
    made = lanes.mark(kerbs, near(centre), rest, arrows, flip, ways)
    if source.old:
        notes.append("The file already holds marking. Its layers are switched off in the new "
                     "drawing, not deleted: " + ", ".join(source.old) + ".")
    return Job(source, kerb, centre, size, origin, made, kerbs, rest, limits, notes)


def _painted(source: Source, road, closers, centre, size: float, arrows: float, ways) -> Job:
    """Mark a road whose surface is painted on the sheet, so that no kerb has to be guessed."""
    origin = np.floor(np.array(road.bounds[:2]))
    road, *closers = (shapely.transform(g, lambda c: c - origin) for g in (road, *closers))
    centre = [k for k in (guess_centre(source) if centre is None else centre) if k in source.lines]
    old = sorted(k for k, v in source.marks.items() if len(v) > 20)
    reach = road.envelope.buffer(30)

    def near(names, least=0.02) -> list[LineString]:
        made = np.array([LineString(p * size - origin) for k in names for p in source.lines[k]])
        return [g for g in made[shapely.intersects(reach, made)] if g.length > least] if len(
            made) else []

    crossings = near(k for k in source.lines if _CROSSING.search(k))
    free = [k for k in source.lines if k not in centre and k not in old]
    limits = near(k for k in free if _LIMIT.search(k))
    rest = near(k for k in free if not _LIMIT.search(k))
    notes = list(source.notes)
    if len(rest) > 40000:
        rest = sorted(rest, key=lambda g: -g.length)[:40000]
        notes.append("Very small lines were left out of the picture and the sheets.")
    kerbs = [LineString(r) for p in shapely.get_parts(road) for r in (p.exterior, *p.interiors)]
    # Lines of other things that happen to cross the road are no crossing here: the designer has
    # a layer for them, or there are none.
    made = lanes.mark(kerbs, near(centre), rest if not crossings else [], arrows, ways=ways,
                      surface=(road, closers), crossings=crossings)
    if old:
        notes.append("The sheet already shows marking on these layers, which are left out: "
                     + ", ".join(old) + ".")
    source.old = old
    return Job(source, [], centre, size, origin / size, made, kerbs, rest, limits, notes)


def guess_centre(source: Source) -> list[str]:
    return [k for k in source.lines if _CENTRE.search(k)]


def summary(job: Job) -> dict:
    m = job.marking
    count: dict[str, int] = {}
    for _, color in m.studs:
        count[color] = count.get(color, 0) + 1
    kinds: dict[str, int] = {}
    for *_, kind in m.arrows:
        kinds[kind] = kinds.get(kind, 0) + 1
    roads = [s for s in m.strips if not s.link]
    return {
        "road_area_m2": round(m.road.area),
        "edge_m": round(sum(g.length for g in m.solid)),
        "opening_m": round(sum(g.length for g in m.dashed)),
        "lane_m": round(sum(g.length for g in m.lanes)),
        "zebra_bars": len(m.bars), "stop_lines": len(m.stops), "studs": count, "arrows": kinds,
        "yellow_box": bool(m.box),
        "roads": [{"length_m": round(s.length), "width_m": round(s.width, 2), "lanes": s.lanes,
                   "service": bool(s.service)} for s in sorted(roads, key=lambda s: -s.length)],
    }


# --------------------------------------------------------------------------- #
# Symbols, pointing along +x, in metres
# --------------------------------------------------------------------------- #


def _symbol(kind: str) -> Polygon:
    shaft = LineString([(0, 0), (3.1, 0)]).buffer(0.075, cap_style="flat")
    head = Polygon([(3.0, 0.23), (5.0, 0), (3.0, -0.23)])
    if kind == "straight":
        return unary_union([shaft, head])
    side = 1 if "left" in kind else -1
    if kind.endswith("only"):
        stem = LineString([(0, 0), (3.6, 0), (4.0, 0.25 * side)]).buffer(0.075, cap_style="flat",
                                                                     join_style="mitre")
        tip = Polygon([(3.45, 0.2 * side), (4.65, 0.2 * side), (3.9, 0.75 * side)])
        return unary_union([stem, tip])
    stem = LineString([(0.9, 0), (1.5, 0.3 * side), (1.9, 0.42 * side)]).buffer(
        0.075, cap_style="flat", join_style="mitre")
    tip = Polygon([(1.55, 0.72 * side), (1.95, 0.2 * side), (2.8, 0.75 * side)])
    return unary_union([shaft, head, stem, tip])


ARROW = {k: _symbol(k) for k in ("straight", "straight-left", "straight-right", "left-only",
                                 "right-only")}
_LETTERS = {  # strokes in a box 1 wide and 2 high, read by the driver
    "S": [[(1, 1.75), (0.75, 2), (0.25, 2), (0, 1.75), (0, 1.3), (1, 0.7), (1, 0.25), (0.75, 0),
           (0.25, 0), (0, 0.25)]],
    "T": [[(0, 2), (1, 2)], [(0.5, 2), (0.5, 0)]],
    "O": [[(0.25, 0), (0, 0.25), (0, 1.75), (0.25, 2), (0.75, 2), (1, 1.75), (1, 0.25), (0.75, 0),
           (0.25, 0)]],
    "P": [[(0, 0), (0, 2), (0.75, 2), (1, 1.75), (1, 1.25), (0.75, 1), (0, 1)]],
}


def _letter(name: str) -> list[list[tuple[float, float]]]:
    return [[(y * 0.8, (0.5 - x) * 0.7) for x, y in stroke] for stroke in _LETTERS[name]]


# --------------------------------------------------------------------------- #
# CAD
# --------------------------------------------------------------------------- #

LAYERS = {"LM-EDGE LINE": 7, "LM-ENTRY EXIT DASH": 7, "LM-LANE LINE": 7, "LM-CENTRE LINE": 7,
          "LM-ARROW": 7, "LM-ZEBRA": 7, "LM-STOP LINE": 7,
          "LM-YELLOW BOX": 2, "LM-WORD": 7,
          "LM-CAT EYE WHITE": 254, "LM-CAT EYE YELLOW": 2, "LM-CAT EYE RED": 1,
          "LM-CAT EYE GREEN": 3, "LM-LEGEND": 7}


def to_dxf(job: Job, title: str = "") -> bytes:
    """The drawing as it came in, with the marking added on its own layers."""
    m, k = job.marking, 1 / job.unit
    if job.source.doc is not None:
        # Work on a copy: the same job may be exported again.
        stream = io.StringIO()
        job.source.doc.write(stream)
        doc = ezdxf.read(io.StringIO(stream.getvalue()))
        space = doc.modelspace()
        for name in job.source.old:
            if name in doc.layers:
                doc.layers.get(name).off()
    else:
        k = 1.0
        doc = ezdxf.new("R2010", units=6)
        space = doc.modelspace()
        named = _sheet_layers(doc, job) if job.source.road is not None else False
        job = Job(**{**vars(job), "origin": np.zeros(2)})
        for name, color, lines in (("ROAD-KERB", 5, job.kerbs), ("ROAD-BOUNDARY", 32, job.limits),
                                   ("ROAD-OTHER", 8, job.rest))[:1 if named else 3]:
            doc.layers.add(name, color=color)
            for g in lines:
                space.add_lwpolyline([p[:2] for p in g.coords], dxfattribs={"layer": name})
    for name, color in LAYERS.items():
        if name not in doc.layers:
            doc.layers.add(name, color=color)
    if "LM-DASH" not in doc.linetypes:
        doc.linetypes.add("LM-DASH", [1.0 * k, 0.5 * k, -0.5 * k],
                          description="Entry and exit, 0.5 m line 0.5 m gap")
    loose = 1 / (doc.header.get("$LTSCALE", 1.0) or 1.0)

    def at(p):
        return (float(job.origin[0] + p[0] * k), float(job.origin[1] + p[1] * k))

    def line(g, layer, width, **more):
        space.add_lwpolyline([at(p) for p in g.coords],
                             dxfattribs={"layer": layer, "const_width": width * k, **more})

    for g in m.solid:
        line(g, "LM-EDGE LINE", lanes.WIDTH)
    for g in m.dashed:
        line(g, "LM-ENTRY EXIT DASH", 0.2, linetype="LM-DASH", ltscale=loose)
    for g in m.lanes:
        line(g, "LM-LANE LINE", lanes.WIDTH)
    for g in m.middle:
        line(g, "LM-CENTRE LINE", lanes.WIDTH)
    for g in m.bars:
        line(g, "LM-ZEBRA", lanes.BAR)
    for g in m.stops:
        line(g, "LM-STOP LINE", 0.2)
    for g in m.box:
        line(g, "LM-YELLOW BOX", lanes.WIDTH)

    def block(name, draw):
        if name not in doc.blocks:
            draw(doc.blocks.new(name))
        return name

    def solid(where, shape, layer="0"):
        for part in getattr(shape, "geoms", [shape]):
            pts = [(x * k, y * k) for x, y in part.exterior.coords]
            hatch = where.add_hatch(color=256, dxfattribs={"layer": layer})
            hatch.paths.add_polyline_path(pts, is_closed=True)

    for p, turn, kind in m.arrows:
        name = block("LM-" + kind.upper(), lambda b, kind=kind: solid(b, ARROW[kind]))
        space.add_blockref(name, at(p), dxfattribs={"layer": "LM-ARROW", "rotation": turn})
    for p, turn, letter in m.words:
        def write_letter(b, letter=letter):
            for stroke in _letter(letter):
                b.add_lwpolyline([(x * k, y * k) for x, y in stroke],
                                 dxfattribs={"const_width": 0.12 * k})
        space.add_blockref(block("LM-LETTER-" + letter, write_letter), at(p),
                           dxfattribs={"layer": "LM-WORD", "rotation": turn})
    square = Polygon([(-0.075, -0.075), (0.075, -0.075), (0.075, 0.075), (-0.075, 0.075)])
    for p, color in m.studs:
        name = block("LM-CAT EYE", lambda b: solid(b, square))
        space.add_blockref(name, at(p), dxfattribs={"layer": "LM-CAT EYE " + color.upper()})
    for shape in m.humps:
        hatch = space.add_hatch(color=256, dxfattribs={"layer": "LM-ZEBRA"})
        hatch.paths.add_polyline_path([at(p) for p in shape.exterior.coords], is_closed=True)
    _legend(space, job, at, k, title)
    stream = io.StringIO()
    if doc.dxfversion < "AC1015":
        doc.dxfversion = "AC1015"
    doc.write(stream)
    return doc.encode(stream.getvalue())


def _sheet_layers(doc, job: Job) -> bool:
    """The lines of a PDF sheet on the layers they had in CAD, in metres, in their colours."""
    if all(name.startswith("colour ") for name in job.source.lines):
        return False
    reach = shapely.box(*job.marking.road.bounds).buffer(30)
    space = doc.modelspace()
    for name, lines in job.source.lines.items():
        # A layer of an attached drawing is called FILE|LAYER.
        safe = re.sub(r'[<>/\\":;?*|=`,]', "_", name.split("|")[-1]).strip() or "SHEET"
        if safe not in doc.layers:
            layer = doc.layers.add(safe)
            shade = re.fullmatch(r"([\d.]+),([\d.]+),([\d.]+)", job.source.colors.get(name, ""))
            if shade and 0.2 < sum(rgb := [float(v) for v in shade.groups()]) < 2.8:
                layer.rgb = tuple(round(255 * min(v, 1)) for v in rgb)
            if name in job.source.old:
                layer.off()
        made = np.array([LineString((p - job.origin) * job.unit) for p in lines], dtype=object)
        for g in made[shapely.intersects(reach, made)] if len(made) else ():
            space.add_lwpolyline(g.coords, dxfattribs={"layer": safe})
    return True


def _legend(space, job: Job, at, k: float, title: str) -> None:
    x0, y0, _, _ = job.marking.road.bounds
    x, y = x0, y0 - 14
    here = {"layer": "LM-LEGEND"}

    def text(value, px, py, height):
        space.add_text(value, height=height * k, dxfattribs=here).set_placement(
            at((px, py)), align=TextEntityAlignment.LEFT)

    text(title or "LANE MARKING", x, y, 2.0)
    rows = [("LM-EDGE LINE", 0.15, "Edge line, 150 mm"),
            ("LM-ENTRY EXIT DASH", 0.2, "Entry and exit dash, 0.5 m line 0.5 m gap"),
            ("LM-LANE LINE", 0.15, "Lane line, 1.5 m line 3.0 m gap"),
            ("LM-ZEBRA", 0.5, "Zebra bar, 0.5 m at 1.0 m"),
            ("LM-YELLOW BOX", 0.15, "Yellow box, lines 2.0 m apart"),
            ("LM-CAT EYE WHITE", 0, "White cat eye, between lanes at 9 m"),
            ("LM-CAT EYE YELLOW", 0, "Yellow cat eye, left edge at 9 m and zebra edges"),
            ("LM-CAT EYE RED", 0, "Red cat eye, right edge at 9 m and stop lines"),
            ("LM-CAT EYE GREEN", 0, "Green cat eye, across entries, exits and bays")]
    for n, (layer, width, label) in enumerate(rows):
        row = y - 4 - 2.4 * n
        if width:
            space.add_lwpolyline([at((x, row + 0.5)), at((x + 6, row + 0.5))],
                                 dxfattribs={"layer": layer, "const_width": width * k})
        else:
            space.add_blockref("LM-CAT EYE", at((x + 3, row + 0.5)),
                               dxfattribs={"layer": layer, "xscale": 4, "yscale": 4})
        text(label, x + 8, row, 1.0)


# --------------------------------------------------------------------------- #
# Sheets
# --------------------------------------------------------------------------- #

W, H = 420.0, 297.0
FRAME = (10.0, 24.0, 400.0, 268.0)  # x, y, width, height of the picture on a sheet
_SCALES = (200, 250, 500, 750, 1000, 1250, 1500, 2000, 2500, 5000)
BLUE, GREY, BROWN, GOLD = (0.2, 0.42, 0.75), (0.55,) * 3, (0.72, 0.45, 0.2), (0.88, 0.67, 0.0)


def to_pdf(job: Job, title: str = "", date: str = "") -> bytes:
    """An overview and then every part of the road to scale, on A3."""
    title = title or "Lane marking plan"
    m = job.marking
    longest = max((s for s in m.strips if not s.link), key=lambda s: s.length)
    a, b = longest.left.coords[0], longest.left.coords[-1]
    turn = -math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
    turn = (turn + 90) % 180 - 90  # never upside down
    turn = 0.0 if abs(turn) < 0.05 else turn
    art = _Art(job, turn)
    x0, y0, x1, y1 = art.box
    long_, high = x1 - x0 + 16, y1 - y0 + 10
    tiles = []
    for scale in _SCALES:
        w, h = FRAME[2] * scale / 1000, FRAME[3] * scale / 1000
        lap = 0.07 * w
        across = max(1, math.ceil((long_ - lap) / (w - lap) - 1e-9))
        down = max(1, math.ceil((high - lap) / (h - lap) - 1e-9))
        if down == 1 and across <= 12 or across * down <= 6:
            tiles = [(x0 - 8 + i * (w - lap) if across > 1 else (x0 + x1 - w) / 2,
                      (y0 + y1 - h) / 2 if down == 1 else y1 + 5 - h - j * (h - lap), w, h)
                     for j in range(down) for i in range(across)]
            break
    tiles = [t for t in tiles if art.road.intersects(shapely.box(
        t[0], t[1], t[0] + t[2], t[1] + t[3]))]
    total = len(tiles) + 1
    pages = [_overview(art, tiles, title, total, date)]
    for n, (x, y, w, h) in enumerate(tiles, 2):
        page = Page(W, H)
        page.clip(*FRAME)
        art.draw(page, (x, y, x + w, y + h), FRAME, 1000 / scale)
        page.unclip()
        _box(page, FRAME)
        if len({t[1] for t in tiles}) == 1:
            note = (f"Distance from left end: {max(0, x - x0):.0f} m to "
                    f"{min(x + w, x1) - x0:.0f} m")
        else:
            note = f"Part {n - 1} of {len(tiles)}, see the overview"
        _strip_title(page, title, note, f"Scale 1:{scale} at A3", n, total, date)
        if job.source.kind == "dxf":  # up is north in survey drawings
            _north(page, art.turn)
        pages.append(page)
    return write(pages, title)


def _box(page: Page, box, **more) -> None:
    x, y, w, h = box
    page.path([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], closed=True, width=0.35, **more)


class _Art:
    """Everything to draw, turned so the road runs along the paper."""

    def __init__(self, job: Job, turn: float) -> None:
        m, self.turn = job.marking, turn
        centre = (0, 0)

        def spin(shapes):
            return [rotate(g, turn, centre) for g in shapes] if turn else list(shapes)

        c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))

        def move(p):
            return (p[0] * c - p[1] * s, p[0] * s + p[1] * c)

        self.road = rotate(m.road, turn, centre) if turn else m.road
        self.box = self.road.bounds
        layers = [
            (spin(job.rest), 0.09, GREY, None, 0), (spin(job.limits), 0.18, BROWN, None, 0),
            (spin(job.kerbs), 0.18, BLUE, None, 0),
            (spin(m.box), 0.2, GOLD, None, 0.15),
            (spin(m.solid), 0.18, (0, 0, 0), None, 0.15),
            (spin(m.stops), 0.18, (0, 0, 0), None, 0.2),
            (spin([*m.lanes, *m.middle]), 0.18, (0, 0, 0), None, 0.15),
            (spin(m.bars), 0.18, (0, 0, 0), None, lanes.BAR),
            (spin(m.dashed), 0.2, (0, 0, 0), (0.5, 0.5), 0.2),
        ]
        self.lines = [(shapely.STRtree(g), g, *rest) for g, *rest in layers if g]
        shapes = []
        for p, way, kind in m.arrows:
            q, a = move(p), math.radians(way + turn)
            u = np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])
            for part in getattr(ARROW[kind], "geoms", [ARROW[kind]]):
                shapes.append(Polygon(np.array(part.exterior.coords) @ u + q))
        for p, way, letter in m.words:
            q, a = move(p), math.radians(way + turn)
            u = np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])
            for stroke in _letter(letter):
                fat = LineString(np.array(stroke) @ u + q).buffer(0.06, cap_style="square")
                shapes.append(Polygon(fat.exterior))
        shapes += spin(m.humps)
        self.shapes = (shapely.STRtree(shapes), shapes) if shapes else None
        self.studs = [(move(p), color) for p, color in m.studs]

    def draw(self, page: Page, view, frame, k: float, detail: bool = True) -> None:
        """``view`` in metres goes to ``frame`` on paper, ``k`` millimetres to the metre."""
        x0, y0, x1, y1 = view
        fx, fy = frame[0], frame[1]
        window = shapely.box(*view)

        def to(p):
            return (fx + (p[0] - x0) * k, fy + (p[1] - y0) * k)

        for tree, shapes, thin, color, dash, wide in self.lines:
            pen = max(thin if detail else thin * 0.6, wide * k)
            for i in tree.query(window):
                g = shapes[i]
                g = g.intersection(window) if len(g.coords) > 2 or dash else g
                for part in getattr(g, "geoms", [g]):
                    if part.geom_type == "LineString":
                        page.path([to(p) for p in part.coords], width=pen, color=color,
                                  dash=tuple(max(v * k, 0.35) for v in dash) if dash else None)
        if self.shapes:
            tree, shapes = self.shapes
            for i in tree.query(window):
                page.path([to(p) for p in shapes[i].exterior.coords], closed=True, width=0.02,
                          fill=(0, 0, 0))
        half = 0.3 if detail else 0.12
        for p, color in self.studs:
            if x0 < p[0] < x1 and y0 < p[1] < y1:
                x, y = to(p)
                r = min(half, max(0.16 * k, 0.1)) if detail else half
                page.path([(x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r)],
                          closed=True, width=0.05, fill=COLORS[color],
                          color=(0, 0, 0) if color == "white" else COLORS[color])


def _overview(art: _Art, tiles, title: str, total: int, date: str) -> Page:
    page = Page(W, H)
    x0, y0, x1, y1 = art.box
    x0, y0, x1, y1 = x0 - 8, y0 - 6, x1 + 8, y1 + 6
    long_, high = x1 - x0, y1 - y0
    if long_ / high > 4:
        half = (x0 + x1) / 2
        rows = [("Overview (whole length)", (x0, y0, x1, y1)),
                ("Left half", (x0, y0, half + 0.01 * long_, y1)),
                ("Right half", (half - 0.01 * long_, y0, x1, y1))]
    else:
        rows = [("Overview", (x0, y0, x1, y1))]
    free = FRAME[3] - 9 * len(rows)
    sizes = [min(FRAME[2] / (v[2] - v[0]), 1e9) * (v[3] - v[1]) for _, v in rows]
    fit = min(1.0, free / sum(sizes))
    top = FRAME[1] + FRAME[3]
    for n, ((name, view), size) in enumerate(zip(rows, sizes)):
        size *= fit
        k = size / (view[3] - view[1])
        wide = (view[2] - view[0]) * k
        frame = (FRAME[0] + (FRAME[2] - wide) / 2, top - 6 - size, wide, size)
        page.text((frame[0], top - 4.5), name, 2.6)
        page.clip(*frame)
        art.draw(page, view, frame, k, detail=False)
        if n == 0:
            for i, (x, y, w, h) in enumerate(tiles, 2):
                a, b = frame[0] + (x - view[0]) * k, frame[1] + (y - view[1]) * k
                a1, b1 = min(a + w * k, frame[0] + wide - 0.4), min(b + h * k, top - 6.4)
                a, b = max(a, frame[0] + 0.4), max(b, frame[1] + 0.4)
                page.path([(a, b), (a1, b), (a1, b1), (a, b1)], closed=True, width=0.15,
                          color=(0.8, 0.05, 0.3), dash=(0.6, 0.6))
                page.text(((a + a1) / 2, b + 3), f"Sheet {i}", 2.0, align="center",
                          color=(0.8, 0.05, 0.3))
        page.unclip()
        _box(page, frame)
        top -= size + 9
    _strip_title(page, title, "Overview and sheet index", "Not to scale", 1, total, date)
    return page


def _strip_title(page: Page, title, note, scale, number, total, date) -> None:
    box = (10.0, 6.0, 400.0, 15.0)
    _box(page, box)
    page.text((14, 15), title[:60], 3.0)
    page.text((14, 9), note, 2.0)
    x = 150
    for n, (name, color) in enumerate(COLORS.items()):
        px = x + n * 32
        page.path([(px, 15), (px + 2, 15), (px + 2, 17), (px, 17)], closed=True, width=0.15,
                  fill=color)
        page.text((px + 3.2, 15), f"{name.capitalize()} cat eye", 1.8)
    for n, (color, dash, name) in enumerate((((0, 0, 0), None, "Marking line"),
                                             ((0, 0, 0), (0.8, 0.8), "Entry / exit dash"),
                                             (GOLD, None, "Yellow box"),
                                             (BLUE, None, "Kerb / road edge"))):
        px = x + n * 38 - 1
        page.path([(px, 10), (px + 7, 10)], width=0.45, color=color, dash=dash)
        page.text((px + 8.5, 9.1), name, 1.8)
    page.text((345, 15), scale, 2.2)
    page.text((345, 9), f"Sheet {number} of {total}" + (f"  |  {date}" if date else ""), 1.8)
    page.text((345, 12), "Automatic draft: engineer to check", 1.5)


def _north(page: Page, turn: float) -> None:
    x, y, r = 402.0, 284.0, 4.5
    a = math.radians(90 + turn)
    u, v = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
    c = np.array([x, y])
    page.path([tuple(c + u * r), tuple(c - u * r + v * r * 0.45), tuple(c - u * r * 0.5),
               tuple(c - u * r - v * r * 0.45)], closed=True, width=0.15, fill=(0, 0, 0))
    page.text(tuple(c + u * (r + 2.2)), "N", 2.2, align="center")


def outline(job: Job) -> dict:
    """The picture for the page, in metres."""
    m = job.marking

    def flat(lines, step=0.02):
        return [[[round(x, 2), round(y, 2)] for x, y in np.array(g.simplify(step).coords)[:, :2]]
                for g in lines]

    shapes = []
    for p, way, kind in m.arrows:
        for part in getattr(ARROW[kind], "geoms", [ARROW[kind]]):
            g = rotate(part, way, (0, 0))
            shapes.append([[round(x + p[0], 2), round(y + p[1], 2)] for x, y in g.exterior.coords])
    shapes += [[[round(x, 2), round(y, 2)] for x, y in g.exterior.coords] for g in m.humps]
    letters = []
    for p, way, letter in m.words:
        for stroke in _letter(letter):
            g = rotate(LineString(stroke), way, (0, 0))
            letters.append([[round(x + p[0], 2), round(y + p[1], 2)] for x, y in g.coords])
    reach = shapely.box(*m.road.bounds).buffer(20)
    rest = [g for g in job.rest if g.length > 1 and g.intersects(reach)][:6000]
    parts = getattr(m.road, "geoms", [m.road])
    surface = flat([r for p in parts for r in (p.exterior, *p.interiors)])
    return {
        "box": [round(v, 2) for v in m.road.bounds], "surface": surface, "kerbs": flat(job.kerbs),
        "limits": flat(job.limits), "rest": flat(rest), "solid": flat(m.solid),
        "dashed": flat(m.dashed), "lanes": flat([*m.lanes, *m.middle]), "bars": flat(m.bars),
        "stops": flat(m.stops), "yellow": flat(m.box), "shapes": shapes, "letters": letters,
        "studs": [[round(p[0], 2), round(p[1], 2), color[0]] for p, color in m.studs],
        "roads": [{"shape": flat([LineString([*s.left.coords, *reversed(s.right.coords)])])[0],
                   "both": bool(s.two_way), "lanes": s.lanes, "width": round(s.width, 2),
                   "length": round(s.length)} for s in m.strips if not s.link],
    }


__all__ = ["Job", "Source", "guess", "outline", "read", "run", "summary", "to_dxf", "to_pdf"]
