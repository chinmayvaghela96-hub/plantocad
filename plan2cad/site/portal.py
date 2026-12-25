"""The approval drawing the way an online permission system reads it.

Gujarat checks drawings with AutoDCR. It finds every thing by its layer: one closed polyline for
the plot, one for every floor, room, door and so on, with its name as a text inside, in metres.

The layer names come from the drawing guides that four authorities with the same system publish:
Rajasthan, Hyderabad (HMDA), Navi Mumbai (CIDCO) and Pune (PMC). ``agree`` says how many of the
four write a name in just this way. Gujarat's own guide is not online any more, so the names can
be taken from a drawing made with the PreDCR program of the authority. They are never guessed: a
thing that has no layer in that drawing is reported.
"""

import io
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field

import ezdxf
import ezdxf.recover
import numpy as np
import openpyxl
import shapely
from openpyxl.styles import Font
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box

from .. import boq, dwg
from ..model import DrawingError
from . import permit, rules
from . import plot as plots
from .drawing import Drawing, text_width


@dataclass(frozen=True)
class Layer:
    name: str
    color: int  # as Rajasthan's guide lists it
    agree: int  # of the four guides
    what: str
    also: tuple[str, ...] = ()  # other ways to write it


LAYERS = {
    "plot": Layer("_Plot", 7, 3, "Plot"),
    "netplot": Layer("_NetPlot", 145, 4, "Plot without reservations"),
    "work": Layer("_PropWork", 1, 4, "Outline of the building on the plot", ("proposedwork",)),
    "road": Layer("_MainRoad", 20, 4, "Road at the plot"),
    "wall": Layer("_CompoundWall", 252, 4, "Boundary wall"),
    "building": Layer("_Building", 52, 4, "Frame around the plans and sections of a building"),
    "floor": Layer("_Floor", 153, 4, "Frame around every floor plan"),
    "homes": Layer("_ResiFSI", 190, 4, "Floor area, homes"),
    "shops": Layer("_CommFSI", 150, 4, "Floor area, shops and offices"),
    "carpet": Layer("_CarpetArea", 191, 3, "Carpet area of a home", ("carpetfsi", "carpet")),
    "room": Layer("_Room", 72, 4, "Rooms"),
    "door": Layer("_Door", 114, 4, "Doors"),
    "window": Layer("_Window", 115, 4, "Windows and ventilators"),
    "stair": Layer("_StairCase", 120, 4, "Stairs with their steps", ("stair",)),
    "lift": Layer("_Lift", 11, 2, "Lifts", ("liftwell",)),
    "passage": Layer("_Passage", 243, 4, "Shared passages"),
    "balcony": Layer("_Balcony", 25, 4, "Balconies"),
    "shaft": Layer("_VentilationShaft", 83, 2, "Ducts",
                   ("vshaft", "ventishaft", "airshaft", "duct")),
    "court": Layer("_Chowk", 180, 3, "Courts open to the sky", ("ots",)),
    "terrace": Layer("_Terrace", 30, 4, "Terrace"),
    "tank": Layer("_Tank", 133, 4, "Water tanks"),
    "parking": Layer("_Parking", 60, 4, "Parking and car spaces"),
    "common": Layer("_RecreationalGround", 3, 2, "Common plot",
                    ("commonplot", "recreationalgnd", "openspace", "organizedopenspace")),
    "tree": Layer("_Tree", 3, 3, "Trees"),
    "drain": Layer("_SewageLine", 10, 3, "Drain", ("drainageline",)),
    "water": Layer("_WaterLine", 131, 4, "Water line"),
    "extra": Layer("_SubStructure", 32, 4, "Percolation well or pit", ("accessoryuse",)),
    "section": Layer("_Section", 75, 4, "Frame around every section"),
    "level": Layer("_FloorInSection", 132, 3, "Every floor in a section", ("sectionfloor",)),
    "ground": Layer("_GroundLevel", 63, 4, "Ground line in a section"),
}
TO_DO = (
    "Open the file in PreDCR and run its drawing check before you upload it.",
    "Set the margins with PreDCR: Mark, Margins. That tool makes them itself.",
    "Draw the site plan or key plan frame and other details for the print, if your authority "
    "wants them.",
    "Rooms named ROOM have no name on the plan. Give each its real name.",
)
PAD = 0.6  # of a frame around its drawing


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def names_of(content: bytes, name: str) -> dict[str, int]:
    """The layers of the authority's own drawing, with their colours."""
    if name.lower().endswith(".dwg") or content[:2] == b"AC":
        content = dwg.to_dxf(content)
    try:
        doc, _ = ezdxf.recover.read(io.BytesIO(content))
    except (ezdxf.DXFError, OSError, ValueError, IndexError, KeyError) as exc:
        raise DrawingError("The template of the authority could not be read. Save it as DXF or "
                           "DWG and open it again.") from exc
    return {v.dxf.name: abs(v.dxf.color) for v in doc.layers}


def layers(template: dict[str, int] | None = None) -> tuple[dict[str, tuple[str, int]], list[str]]:
    """Name and colour for every thing, and the things the template has no layer for."""
    out = {k: (v.name, v.color) for k, v in LAYERS.items()}
    if not template:
        return out, []
    theirs = {_plain(n): n for n in template}
    missing = []
    for key, v in LAYERS.items():
        found = next((theirs[w] for w in (_plain(v.name), *v.also) if w in theirs), None)
        if found:
            out[key] = found, template[found]
        else:
            missing.append(key)
    if len(missing) > len(LAYERS) - 5:
        raise DrawingError("This template has no layers of an online permission system. Make an "
                           "empty drawing with the PreDCR program of your authority, press Create "
                           "Layers, save it and open it here.")
    return out, missing


# --------------------------------------------------------------------------- #
# Writing: closed outlines with their name inside
# --------------------------------------------------------------------------- #


def whole(shape) -> list[Polygon]:
    """Pieces without holes, since a polyline has none: cut through the middle of every hole."""
    out, todo = [], [g for g in shapely.get_parts(shape) if g.geom_type == "Polygon"]
    while todo:
        p = todo.pop()
        if p.area < 1e-4:
            continue
        if not p.interiors:
            out.append(p)
            continue
        x0, y0, x1, y1 = p.bounds
        at = Polygon(p.interiors[0]).centroid.x
        for half in (box(x0 - 1, y0 - 1, at, y1 + 1), box(at, y0 - 1, x1 + 1, y1 + 1)):
            todo += [g for g in shapely.get_parts(p.intersection(half))
                     if g.geom_type == "Polygon"]
    return sorted(out, key=lambda g: -g.area)


@dataclass
class File:
    names: dict[str, tuple[str, int]]
    doc: object = field(default_factory=lambda: ezdxf.new("R2010", units=6))
    count: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    area: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    words: list = field(default_factory=list)  # where text stands already

    def __post_init__(self) -> None:
        self.doc.linetypes.add("P2C-DASH", [1.0, 0.6, -0.4])
        self.doc.styles.add("P2C", font="arial.ttf")
        for name, color in self.names.values():
            if name not in self.doc.layers:
                self.doc.layers.add(name, color=color)

    def closed(self, key: str, shape, name: str = "", tall=0.2, color: int = 256,
               off=None) -> int:
        """Every piece as a closed polyline, the name inside each and not on ``off``."""
        parts = whole(shape)
        for p in parts:
            layer = self.names[key][0]
            self.doc.modelspace().add_lwpolyline(
                [(round(x, 4), round(y, 4)) for x, y in p.exterior.coords[:-1]], close=True,
                dxfattribs={"layer": layer, "color": color})
            self.count[key] += 1
            self.area[key] += p.area
            if name:
                free = p.difference(off) if off is not None else p
                self._inside(layer, max(shapely.get_parts(free), key=lambda g: g.area), name,
                             tall, color)
        return len(parts)

    def _inside(self, layer: str, shape: Polygon, name: str, tall: float, color: int) -> None:
        x0, y0, x1, y1 = shape.bounds
        spots = [shapely.maximum_inscribed_circle(shape, tolerance=0.01).coords[0],
                 shape.representative_point().coords[0],
                 *((x0 + (x1 - x0) * i / 8, y0 + (y1 - y0) * j / 12)
                   for j in range(1, 12) for i in (4, 3, 5, 2, 6))]
        near = [w for w in self.words if w.intersects(shape)]
        busy, best = shapely.union_all(near) if near else None, None
        shapely.prepare(shape)
        for clear in (True, False):  # first a place that is free of other words
            high = tall
            while best is None and high > (0.35 * tall if clear else 0.01):
                wide = text_width(name, high)
                for (x, y), turn in ((s, t) for t in (0, 90) for s in spots):
                    words = affinity.rotate(box(x - wide / 2, y - 0.7 * high, x + wide / 2,
                                                y + 0.6 * high), turn, (x, y))
                    if shape.contains(words) and not (clear and busy and busy.intersects(words)):
                        best = (x, y), turn, high, wide, words
                        break
                high *= 0.85
        if best is None:
            raise DrawingError(f"No room for the name {name} on {layer}.")
        (x, y), turn, high, wide, words = best
        a = affinity.rotate(Point(x - wide / 2, y - high / 2), turn, (x, y))
        self.doc.modelspace().add_text(name, height=high, rotation=turn, dxfattribs={
            "layer": layer, "style": "P2C", "color": color, "insert": (a.x, a.y)})
        self.words.append(words)

    def open(self, key: str, points, name: str = "", tall=0.2, color: int = 256) -> None:
        """An open line. Its name starts on the line itself."""
        points = [(round(float(x), 4), round(float(y), 4)) for x, y in points]
        layer = self.names[key][0]
        self.doc.modelspace().add_lwpolyline(points, dxfattribs={"layer": layer, "color": color})
        if name:
            self.count[key] += 1
            at = LineString(points).interpolate(0.5, normalized=True)
            self.doc.modelspace().add_text(name, height=tall, dxfattribs={
                "layer": layer, "style": "P2C", "color": color, "insert": (at.x, at.y)})

    def under(self, d: Drawing, shift=(0.0, 0.0)) -> None:
        """The drawing as people read it, on its own layers and without its fills."""
        art = [a if a["kind"] != "area" else
               {"kind": "line", "layer": a["layer"], "points": ring, "closed": True, "dash": False}
               for a in d.art for ring in (a["points"] if a["kind"] == "area" else [0])
               if a["kind"] != "area" or a["edge"]]
        Drawing(d.box, d.name, scale=d.scale, art=art, colors=d.colors)._cad(self.doc, shift)
        self.words += [affinity.translate(permit._words(a), *shift) for a in d.art
                       if a["kind"] == "text"]

    def same_point(self, at) -> None:
        """The mark that lets the system lay the floors over each other."""
        layer = self.names["floor"][0]
        if "Direction Ref Point" not in self.doc.blocks:
            self.doc.blocks.new("Direction Ref Point").add_circle(
                (0, 0), 0.1, dxfattribs={"layer": layer})
        self.doc.modelspace().add_blockref("Direction Ref Point", at, dxfattribs={"layer": layer})


# --------------------------------------------------------------------------- #
# The parts of a floor
# --------------------------------------------------------------------------- #

_BALCONY = re.compile(r"balcon|sit.?out|\bdeck\b|verand", re.I)


def _named(room) -> str:
    return "ROOM" if room.name.startswith("Room") else room.name.upper()


def balconies(plan) -> tuple[Polygon, list[Polygon]]:
    """The floor without its balconies, and the balconies up to its edge."""
    edge = permit.outline(plan)
    out = [r for r in plan.rooms if r.kind == "outside" and _BALCONY.search(r.name)]
    if not out:
        return edge, []
    rest = shapely.union_all([plan.filled, *(r.shape for r in plan.rooms if r not in out)])
    rest = rest.buffer(0.2, join_style="mitre").buffer(-0.4, join_style="mitre").buffer(
        0.2, join_style="mitre").intersection(edge)
    main = max(whole(rest), key=lambda g: g.area, default=edge)
    parts = [g for g in whole(edge.difference(main)) if g.area > 0.3]
    kept = [g for g in parts if any(g.intersects(r.shape.representative_point()) for r in out)]
    lost = [g for g in parts if g not in kept]
    whole_ = shapely.union_all([main, *lost]).buffer(0.001, join_style="mitre").buffer(
        -0.001, join_style="mitre") if lost else main
    if whole_.geom_type != "Polygon":
        return edge, []
    return Polygon(whole_.exterior), kept


def homes(plan) -> list[object] | None:
    """The carpet area of every home on a floor. None if they cannot be told apart."""
    if not plan.rooms:
        return []
    count = sum(r.kind == "kitchen" for r in plan.rooms)
    edge = permit.outline(plan)
    core = permit._core(plan)
    sky = permit._open(plan)
    inside = [r for r in plan.rooms if r.kind not in ("outside", "shaft", "stair")]

    def area(rooms):
        own = shapely.union_all([r.shape for r in rooms]).intersection(edge)
        return own.buffer(0.2, join_style="mitre").buffer(-0.2, join_style="mitre").difference(
            shapely.union_all([core, sky, *(r.shape for r in plan.rooms if r.kind == "outside")]))

    if count <= 1:
        return [area(inside)] if inside else []
    near = core.buffer(0.35)
    shared = [r for r in inside if r.kind == "passage" and r.shape.intersects(near)]
    own = [r for r in inside if r not in shared]
    group = list(range(len(own)))
    for i, a in enumerate(own):
        for j, b in enumerate(own[:i]):
            if any(o is p for o in a.openings if o.kind == "door" for p in b.openings):
                old, new = group[i], group[j]
                group = [new if g == old else g for g in group]
    sets = [[r for r, g in zip(own, group) if g == k] for k in dict.fromkeys(group)]
    found = [s for s in sets if sum(r.kind == "kitchen" for r in s) == 1]
    if len(found) != count or sum(len(s) for s in found) != len(own):
        return None
    areas = [area(s) for s in found]
    return [a.difference(shapely.union_all([o for o in areas if o is not a])) for a in areas]


def _floor(f: File, job, s, tags: dict, shift, unit: int, asks: list[str]) -> None:
    plan = s.plan

    def go(g):
        return affinity.translate(g, *shift)

    edge, out = balconies(plan)
    shops = job.wish.use == rules.SHOPS
    f.closed("shops" if shops else "homes", go(edge))
    for b in out:
        f.closed("balcony", go(b), "BALCONY")
    units = homes(plan)
    if units is None:
        asks.append(f"{s.name.capitalize()}: the homes could not be told apart. Draw their carpet "
                    f"areas on {f.names['carpet'][0]}")
    for n, a in enumerate(units or [], unit):
        parts = whole(a.intersection(edge))
        parts = [p for p in parts if p.area > 0.5]
        for k, p in enumerate(parts, 1):
            f.closed("carpet", go(p), str(n) if len(parts) == 1 else f"SPLIT {k:02d}", 0.3)
    flats = job.wish.use != rules.HOUSE
    core = [r for r in plan.rooms if r.kind == "stair"]
    for r in plan.rooms:
        shape = r.shape.intersection(edge)
        word = r.name.lower()
        if r.kind == "outside" and _BALCONY.search(r.name) and out or r.kind == "stair":
            continue
        if r.kind == "shaft":
            f.closed("lift" if "lift" in word else "shaft", go(shape),
                     "LIFT" if "lift" in word else "SHAFT", 0.15)
        elif r.kind == "outside" and permit._SKY.search(r.name):
            f.closed("court", go(shape), "CHOWK")
        elif r.kind == "outside" and re.search(r"parking|garage", word):
            f.closed("parking", go(shape), "PARKING")
        elif r.kind == "outside" and "terrace" in word:
            f.closed("terrace", go(shape), "TERRACE")
        elif r.kind == "passage" and flats:
            f.closed("passage", go(shape), "PASSAGE")
        else:
            f.closed("room", go(shape), _named(r))
    for o in plan.openings:
        f.closed("door" if o.kind == "door" else "window", go(o.shape), tags[permit._size(o)],
                 0.12)
    _stairs(f, plan, core, edge, go)


def _stairs(f: File, plan, core, edge, go) -> None:
    left = list(plan.stairs)
    shapes = []
    for r in core:
        mine = [s for s in left if s.area.representative_point().within(r.shape.buffer(0.05))]
        left = [s for s in left if s not in mine]
        shapes.append((r.shape, mine))
    shapes += [(s.area, [s]) for s in left]
    for shape, stairs in shapes:
        shape = shape.intersection(edge)
        f.closed("stair", go(shape), "STAIR CASE")
        for s in stairs:
            for flight in s.flights:
                for a, b in flight.lines:
                    part = LineString([a, b]).intersection(shape)
                    if part.geom_type == "LineString" and part.length > 0.3:
                        f.open("stair", go(part).coords)
            for p in s.landings:
                ring = p.intersection(shape)
                if ring.geom_type == "Polygon" and ring.area > 0.2:
                    f.open("stair", go(ring).exterior.coords, color=161)


def _title(job, s) -> str:
    """Floors that are alike, written as the systems read them: TYPICAL-1-5 FLOOR PLAN."""
    alike = [n + job.wish.stilt for n, v in enumerate(job.storeys) if v.same == s.same]
    if len(alike) == 1:
        return f"{s.name} PLAN"
    return f"TYPICAL-{alike[0]}{',' if len(alike) == 2 else '-'}{alike[-1]} FLOOR PLAN"


def _frame(shape_box, pad=PAD) -> Polygon:
    x0, y0, x1, y1 = shape_box
    return box(x0 - pad, y0 - pad, x1 + pad, y1 + pad)


# --------------------------------------------------------------------------- #
# The whole file
# --------------------------------------------------------------------------- #


def _site(f: File, job, g) -> None:
    lot, wish = job.lot, job.wish
    f.under(permit._site_plan(job, g))
    f.closed("plot", lot, "PLOT", 0.4, off=job.foot)
    f.closed("netplot", lot)
    f.closed("work", job.foot, "A-1 (BUILDING)", 0.4)
    f.closed("wall", lot, "1.50 M HIGH COMPOUND WALL", 0.15, off=job.foot)
    base, taken = job.site["base"], lot
    for n in base["wish"].roads:
        a, *more = (np.array(p) for p in LineString(base["sides"][n - 1]).coords)
        way = LineString([a, *more]).buffer(-wish.road, single_sided=True, join_style="mitre")
        f.closed("road", way.difference(taken), f"{wish.road:.2f} M WIDE MAIN ROAD", 0.5)
        taken = taken.union(way)
    if job.site["choice"].common is not None:
        f.closed("common", job.site["choice"].common, "COMMON PLOT", 0.3)
    for car in g.cars:
        f.closed("parking", car, "CP", 0.3)
    if g.tank is not None:
        f.closed("tank", g.tank, "(U/G)TANK(1)", 0.15)
    for p in g.pits:
        f.closed("extra", p, "RAIN WATER HARVESTING", 0.1)
    for t in g.trees:
        ring = Point(t).buffer(0.4, quad_segs=4)
        f.closed("tree", ring.intersection(lot.buffer(-0.001)).difference(job.foot))
    for key, lines, name in (("drain", g.drain, "DRAINAGE LINE"), ("water", g.supply,
                                                                 "WATER LINE")):
        for line in lines:
            for part in shapely.get_parts(line.intersection(lot)):
                if part.geom_type == "LineString" and part.length > 0.05:
                    f.open(key, part.coords, name, 0.15)


def _section(f: File, job, side: int, y, letter: str, at) -> Polygon:
    d, y, _ = permit._section(job, side, y, letter, 100)
    x0, _, x1, _ = permit._seen(permit.outline(job.storeys[0].plan), side).bounds
    high = max(d.box[3], job.top + permit.CABIN)
    frame = box(min(d.box[0], x0 - 1.5) - PAD, d.box[1] - PAD, max(d.box[2], x1 + 1.5) + PAD,
                high + PAD)
    shift = at[0] - frame.bounds[0], at[1] - frame.bounds[1]

    def go(g):
        return affinity.translate(g, *shift)

    f.under(d, shift)
    frame = go(frame)
    f.closed("section", frame)
    f._inside(f.names["section"][0], go(box(x0 - 1.4, d.box[1] - PAD + 0.05, x1 + 1.4,
                                            d.box[1])), f"SECTION {letter}-{letter}", 0.3, 256)
    if job.wish.stilt:
        f.closed("level", go(box(x0, plots.PLINTH, x1, job.storeys[0].base)), "GROUND FLOOR", 0.2)
    for s in job.storeys:
        f.closed("level", go(box(x0, s.base, x1, s.base + job.wish.tall)), s.name, 0.2)
    f.closed("level", go(box(x0, job.top, x1, job.top + permit.PARAPET)), "TERRACE FLOOR", 0.2)
    f.open("ground", go(LineString([(x0 - 1.2, 0), (x1 + 1.2, 0)])).coords, "GL", 0.2)
    return frame


@dataclass
class Made:
    dxf: bytes
    rows: list[list]  # layer, what it holds, how many, where its name comes from
    asks: list[str]


def make(plans, wish, template: dict[str, int] | None = None) -> Made:
    """The file for the online system: one drawing in metres, at full size."""
    names, missing = layers(template)
    job = permit.plan_job(plans, wish)
    g = permit._ground(job)
    f, asks = File(names), []
    _site(f, job, g)
    # The building beside the plot: every different floor, the terrace and two sections in a row.
    different = permit._distinct(job)
    tags = permit._tags([s.plan for s in different])
    x = max(job.lot.bounds[2], max(p[0] for r in job.site["base"]["sides"] for p in np.array(
        LineString(r).coords))) + wish.road + 12
    y = job.lot.bounds[1]
    through = permit._through_stairs(job)
    first = job.storeys[0].plan
    core = permit._core(first)
    ref = (core if not core.is_empty else permit.outline(first)).representative_point()
    f.same_point((ref.x + job.move[0], ref.y + job.move[1]))
    frames = []

    def lay(d: Drawing, title: str, draw) -> None:
        nonlocal x
        frame = _frame(d.box)
        shift = x - frame.bounds[0], y - frame.bounds[1]
        f.under(d, shift)
        whole_ = affinity.translate(frame, *shift)
        f.closed("floor", whole_)
        low = d.box[1] + shift[1]
        f._inside(names["floor"][0], box(whole_.bounds[0] + 0.05, low - PAD + 0.05,
                                         whole_.bounds[2] - 0.05, low), title, 0.35, 256)
        f.same_point((ref.x + shift[0], ref.y + shift[1]))
        draw(shift)
        frames.append(whole_)
        x = whole_.bounds[2] + 1.0

    if job.wish.stilt:
        d, _ = permit._parking_plan(job, 100)

        def stilts(shift):
            def go(v):
                return affinity.translate(v, *shift)

            foot = permit.outline(first)
            zone = foot.buffer(-0.3, join_style="mitre").difference(
                core.buffer(0.2, join_style="mitre"))
            part = max(shapely.get_parts(zone), key=lambda v: v.area)
            f.closed("shops" if wish.use == rules.SHOPS else "homes", go(foot))
            f.closed("parking", go(part), "PARKING", 0.3)
            for car in permit._bays(part)[0]:
                f.closed("parking", go(car), "CP", 0.3)
            _stairs(f, first, [r for r in first.rooms if r.kind == "stair"], foot, go)

        lay(d, "GROUND FLOOR PLAN", stilts)
    for s in different:
        level = job.storeys.index(s) + wish.stilt + 1
        # One house over several floors is one home, so its number stays.
        number = 101 if wish.use == rules.HOUSE else 100 * level + 1
        lay(permit._floor(s.plan, permit._named(job, s), tags, 100), _title(job, s),
            lambda shift, s=s, number=number: _floor(f, job, s, tags, shift, number, asks))

    def roof(shift):
        foot, cabin = permit.outline(job.storeys[-1].plan), permit._cabin(job.storeys[-1].plan)
        f.closed("terrace", affinity.translate(foot.difference(cabin), *shift), "TERRACE", 0.3)
        if not cabin.is_empty:
            f.closed("tank", affinity.translate(cabin.buffer(-0.23, join_style="mitre"), *shift),
                     "(O/H)TANK(1)", 0.2)

    lay(permit._terrace(job.storeys[-1].plan, 100), "TERRACE FLOOR PLAN", roof)
    side, cut = through or (0, None)
    for letter, look, at in (("A", side, cut), ("B", 1 - side, None)):
        frames.append(_section(f, job, look, at, letter, (x, y)))
        x = frames[-1].bounds[2] + 1.0
    x0, y0, x1, y1 = shapely.union_all(frames).bounds
    f.closed("building", box(x0 - 1, y0 - 2, x1 + 1, y1 + 1))
    f._inside(names["building"][0], box(x0, y0 - 1.9, x1, y0 - 0.1), "A (BUILDING)", 0.6, 256)
    if any(_named(r) == "ROOM" for s in different for r in s.plan.rooms):
        asks.append("Some rooms have no name on the plan. They are called ROOM")
    rows = []
    for key, v in LAYERS.items():
        if not f.count[key]:
            continue
        where = f"{v.agree} of 4 published guides write it so"
        if template:
            where = "Not in your template" if key in missing else "Your template"
        rows.append([names[key][0], v.what, f.count[key], where])
        if key in missing:
            asks.append(f"Your template has no layer for: {v.what.lower()}. "
                        f"{names[key][0]} is used")
    stream = io.StringIO()
    f.doc.write(stream)
    return Made(f.doc.encode(stream.getvalue()), rows, asks)


def pack(made: Made, from_template: bool) -> bytes:
    """DWG, DXF and the list of layers, in one ZIP."""
    book = openpyxl.Workbook()
    page = book.active
    page.title = "Layers"
    boq._row(page, 1, ["Layer", "What is on it", "Number", "Where the name comes from"], True)
    for n, row in enumerate(made.rows, 2):
        boq._row(page, n, row)
    n = len(made.rows) + 3
    page.cell(n, 1, "Before you upload it").font = Font(bold=True)
    said = [] if from_template else [
        "Gujarat's own list of layers is not published. These are the names other AutoDCR "
        "authorities publish. Open a drawing made with your authority's PreDCR as the template to "
        "get its exact names."]
    for k, text in enumerate([*said, *dict.fromkeys(made.asks), *TO_DO], n + 1):
        page.cell(k, 1, text)
    boq._widths(page, [24, 48, 10, 40])
    book_file, out = io.BytesIO(), io.BytesIO()
    book.save(book_file)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("portal.dxf", made.dxf)
        if dwg.available():
            z.writestr("portal.dwg", dwg.from_dxf(made.dxf))
        z.writestr("layers.xlsx", book_file.getvalue())
    return out.getvalue()


