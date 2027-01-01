"""Whole buildings: line the floors up and stack them in one 3D model."""

import math
import operator
import re
from collections import Counter, defaultdict
from dataclasses import replace
from itertools import product

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon

from . import cad_export as cad
from . import fittings, grade, ifc, marking, railings, safe, storeys
from .convert import layout
from .model import DrawingError

MOST_FLOORS = 60
_HOME = 400.0  # square metres, the largest floor of a house
USUAL_WALL = 3.0  # metres
_BOUNDARY = 1.5  # metres, the usual height of a compound wall


_HANGS = re.compile(r"balcon|\bbal\b|loggia|verand|sit.?out|terrace", re.I)


class _Floor:
    """One storey in metres, with what helps to place it over the one below."""

    def __init__(self, name, items, mm_per_unit, box, times, shift, height):
        self.name, self.times, self.shift = name, times, shift
        try:
            plan, origin, _ = layout(items, mm_per_unit, box)
        except DrawingError as exc:
            raise DrawingError(f"{name}: {exc}") from exc
        try:
            self.solids, self.warnings, self.counts = cad.solids_of(plan, height)
        except cad.CadConversionError as exc:
            raise DrawingError(f"{name}: {exc}") from exc
        self.walls = plan.filled
        self.drawn = plan.drawn if plan.drawn is not None else plan.filled  # stacked by these
        self.strips = [r.footprint for r in plan.runs]
        self.slab = shapely.union_all([s.polygon for s in self.solids if s.material == "floor"])
        self.openings = shapely.union_all([o.footprint for o in plan.openings])
        k = 1000 / mm_per_unit
        self.origin, self.per = origin, k
        self.marks = defaultdict(list)
        reach = self.walls.envelope.buffer(1)
        for item in items:
            word = item.kind == "text" and re.fullmatch(
                r"\W*(lift|elevator|stairs?|staircase)\W*(?:\d+)?\W*", item.text, re.I)
            if word:
                x, y = item.text_center()
                at = Point((x - origin[0]) / k, (y - origin[1]) / k)
                if reach.contains(at):
                    self.marks[word[1][:4].lower().replace("elev", "lift")].append(at)
        self.found = fittings.find(items, origin, k, plan.filled,
                                   [o.footprint for o in plan.openings])
        self._lay_floor([o.footprint for o in plan.openings])
        # An open space without a written size must at least be a part of this floor.
        self.found.places = [
            p for p in self.found.places if p.kind != "void" or p.size
            or p.shape.intersection(self.slab).area >= 0.8 * p.shape.area <= 0.4 * self.slab.area]
        # On a full sheet the balcony of the next plan can be nearer than one would think.
        own = shapely.union_all([self.walls, self.slab])
        waiting = [p for p in self.found.places if _HANGS.search(p.name)]
        while near := [p for p in waiting if p.shape.distance(own) <= 0.35]:
            own = shapely.union_all([own, *(p.shape for p in near)])
            waiting = [p for p in waiting if not any(p is n for n in near)]
        self.found.places = [p for p in self.found.places if not any(p is w for w in waiting)]
        self.warnings += self.found.warnings
        self.check = grade.check(items, origin, k, self.solids, plan.filled,
                                 [o.footprint for o in plan.openings], self.found, plan.left)
        self.overhang = fittings.overhang(self.found.dashes, self.slab, self.found.texts)

    def _lay_floor(self, openings: list) -> None:
        """A named room has a floor, also where a wall is open and the room does not close."""
        names = [at for text, at in self.found.texts if marking.is_room(text)
                 and self.walls.envelope.contains(at)]
        names = [at for at in names if not self.slab.contains(at)]
        whole = safe.union_all([self.walls, *openings, self.slab], grid_size=0.0005)
        more = []
        for gap in (0.15, 0.4, 0.8, 1.2, 1.8, 2.5, 3.2):
            if not names:
                break
            for room in cad.rooms_within(whole, gap):
                inside = [at for at in names if room.contains(at)]
                if inside and room.area >= 1.0:
                    names = [at for at in names if at not in inside]
                    more.append(room)
        if not more:
            return
        floor = safe.union_all([self.slab, self.walls, *more], grid_size=0.0005)
        floor = floor.buffer(0.02, join_style="mitre").buffer(-0.02, join_style="mitre")
        parts = [Polygon(p.exterior) for p in cad._polygons(floor)]
        parts = [p for p in parts if p.area >= 2.0]
        self.slab = shapely.union_all(parts)
        self.solids = [s for s in self.solids if s.material != "floor"]
        self.solids += [cad._Solid(f"Floor {n}", "floor", p, -cad.SLAB_THICKNESS, 0.0)
                        for n, p in enumerate(parts, 1)]
        self.warnings = [w for w in self.warnings if not w.startswith("The outer walls do not")]

    def lower_boundary(self) -> None:
        """The wall round the plot is no storey high. Only the lowest floor has one."""
        # The slab also lies under the walls; without those the rooms are left.
        rooms = shapely.union_all([p for p in cad._polygons(
            self.slab.difference(self.walls).buffer(-0.2).buffer(0.2, join_style="mitre"))
            if p.area >= 1.5])
        if rooms.is_empty:
            return
        # Rooms that did not close, and stairs: walls near them belong to the house.
        over = self.slab.buffer(0.3)
        shapely.prepare(over)
        inside = [at for text, at in self.found.texts if len(text) <= 30 and (
            marking.is_room(text) or fittings._STAIR.search(text)
            or fittings._LIFT.match(text)) and not over.contains(at)]
        inside += [s.area.centroid for s in self.found.stairs]
        apart, beside = [], rooms.buffer(0.4, join_style="mitre")
        for part in cad._polygons(self.walls.buffer(0.02, join_style="mitre")):
            along = part.difference(beside).area / part.area
            round_it = rooms.intersection(part.convex_hull).area >= 0.5 * rooms.area
            if along >= 0.6 and round_it and not any(part.distance(at) <= 2 for at in inside):
                apart.append(part)
        # A garden wall that is joined to the house: the long thin end of it outside.
        whole = shapely.union_all([rooms, *(p.shape for p in self.found.places)])
        for part in cad._polygons(self.walls.difference(whole.buffer(0.45, join_style="mitre"))):
            x0, y0, x1, y1 = part.bounds
            thin = part.area / max(part.length / 2, 0.01) <= 0.3
            if (thin and np.hypot(x1 - x0, y1 - y0) >= 3
                    and not any(part.distance(at) <= 3 for at in inside)):
                apart.append(part)
        if not apart:
            return
        zone = shapely.union_all(apart).buffer(0.03, join_style="mitre")
        out = []
        for solid in self.solids:
            if solid.material == "floor" or not solid.polygon.intersects(zone):
                out.append(solid)
                continue
            for shape, top in ((safe.difference(solid.polygon, zone, 0.0005), solid.top),
                               (safe.intersection(solid.polygon, zone, 0.0005),
                                min(solid.top, _BOUNDARY))):
                out += [replace(solid, name=f"{solid.name}{'' if top == solid.top else ' low'}",
                                polygon=p, top=top)
                        for p in cad._polygons(shape) if top > solid.bottom + 0.01]
        self.solids = out
        self.warnings.append(f"The boundary wall outside the house is made {_BOUNDARY} m high.")

    def move(self, dx: float, dy: float) -> None:
        def go(shape):
            return affinity.translate(shape, dx, dy)

        self.solids = [replace(s, polygon=go(s.polygon)) for s in self.solids]
        self.walls, self.slab, self.openings = map(go, (self.walls, self.slab, self.openings))
        self.drawn = go(self.drawn)
        self.overhang = go(self.overhang)
        self.strips = [go(s) for s in self.strips]
        self.found.move(dx, dy)
        for doubt in self.check["doubts"]:
            doubt["at"] = [round(doubt["at"][0] + dx, 2), round(doubt["at"][1] + dy, 2)]
        self.marks = {k: [go(p) for p in v] for k, v in self.marks.items()}

    def rooms(self) -> list[tuple[str, Polygon]]:
        """Every closed room with the names written in it."""
        out = []
        named = [(" ".join(text.split()), at) for text, at in self.found.texts
                 if marking.is_room(text)]
        inner = safe.difference(self.slab, self.walls, 0.0005)
        for p in cad._polygons(inner.buffer(-0.05).buffer(0.05, join_style="mitre")):
            if p.area >= 0.5:
                p = safe.intersection(p, inner, 0.0005)
                names = [text for text, at in named if p.contains(at)]
                out += [(", ".join(dict.fromkeys(names)) or "Room", g)
                        for g in cad._polygons(p) if g.area >= 0.5]
        return out


def _faces(floor: _Floor) -> tuple[list, list]:
    """Middle, thickness and length of the walls that run along y, and along x."""
    out: tuple[list, list] = ([], [])
    for polygon in cad._polygons(floor.drawn, 0):
        for ring in (polygon.exterior, *polygon.interiors):
            points = list(ring.coords)
            for (x0, y0), (x1, y1) in zip(points, points[1:]):
                long = float(np.hypot(x1 - x0, y1 - y0))
                if long >= 0.3:
                    if abs(x1 - x0) < 0.01 * long:
                        out[0].append((x0, long, y1 > y0))
                    elif abs(y1 - y0) < 0.01 * long:
                        out[1].append((y0, long, x1 > x0))
    return out


def _moves(below: list, above: list, near: float | None = None, most: int = 10) -> list[float]:
    """Shifts along one axis that lay many wall faces of one floor on those of the other."""
    if not below or not above:
        return [0.0]
    a, la, wa = np.array(below, dtype=float).T[:, :, None]
    b, lb, wb = np.array(above, dtype=float).T[:, None, :]
    values = a - b
    fits = (wa == wb) & (True if near is None else np.abs(values - near) <= 1)
    if not fits.any():
        return [0.0]
    values, weights = values[fits], np.minimum(la, lb)[fits]
    order = np.argsort(values)
    values, weights = values[order], weights[order]
    total = np.r_[0, np.cumsum(weights)]
    ends = np.searchsorted(values, values + 0.01, side="right")
    votes = total[ends] - total[np.arange(len(values))]
    out: list[float] = []
    for n in np.argsort(-votes):
        part = slice(n, ends[n])
        middle = float(np.average(values[part], weights=weights[part]))
        if all(abs(middle - o) > 0.03 for o in out):
            out.append(middle)
        if len(out) == most:
            break
    return out


def _shafts(floor: _Floor) -> list[Polygon]:
    """Small closed rooms. Lifts, ducts and toilets mostly stand over each other."""
    rooms = [Polygon(r) for p in cad._polygons(floor.drawn, 0) for r in p.interiors]
    return [r for r in rooms if 0.8 <= r.area <= 9 and r.area >= 0.9 * r.envelope.area]


def _spots(shape, number: int) -> np.ndarray:
    """Points spread evenly over an area."""
    if shape.is_empty:
        return np.empty((0, 2))
    x0, y0, x1, y1 = shape.bounds
    step = math.sqrt(shape.area / number)
    x, y = np.arange(x0 + step / 2, x1, step), np.arange(y0 + step / 2, y1, step)
    if len(x) * len(y) > 200_000:
        x, y = np.linspace(x0, x1, 450), np.linspace(y0, y1, 450)
    all_ = np.column_stack([g.ravel() for g in np.meshgrid(x, y)])
    shapely.prepare(shape)
    return all_[shapely.contains_xy(shape, all_)]


def _place(below: _Floor, floor: _Floor) -> tuple[float, float, bool]:
    """How far to move ``floor`` to stand on ``below``, and whether that is certain."""
    (bx, by), (fx, fy) = _faces(below), _faces(floor)
    moves = list(product(_moves(bx, fx), _moves(by, fy)))
    for kind in ("lift", "stai"):  # the word is only near the same place, the walls are exact
        for a, b in product(below.marks.get(kind, []), floor.marks.get(kind, [])):
            moves += product(_moves(bx, fx, a.x - b.x, 4), _moves(by, fy, a.y - b.y, 4))
    twins = []
    for a, b in product(_shafts(below), _shafts(floor)):
        (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = a.bounds, b.bounds
        if abs(ax1 - ax0 - bx1 + bx0) <= 0.03 and abs(ay1 - ay0 - by1 + by0) <= 0.03:
            twins.append(((ax0 + ax1 - bx0 - bx1) / 2, (ay0 + ay1 - by0 - by1) / 2))
    moves = list({(round(x, 4), round(y, 4)): (x, y) for x, y in moves + twins}.values())
    fat, small = below.drawn.buffer(0.01), min(below.drawn.area, floor.drawn.area)
    shapely.prepare(fat)
    shapely.prepare(below.slab)
    on, over = _spots(floor.drawn, 600), _spots(floor.slab, 300)

    def guess(dx: float, dy: float) -> tuple[float, float]:
        same = shapely.contains_xy(fat, on + (dx, dy)).mean() * floor.drawn.area / small
        return same, (1 - shapely.contains_xy(below.slab, over + (dx, dy)).mean()) \
            * floor.slab.area

    def exact(dx: float, dy: float) -> tuple[float, float]:
        walls = affinity.translate(floor.drawn, dx, dy)
        slab = affinity.translate(floor.slab, dx, dy)
        return fat.intersection(walls).area / small, slab.difference(below.slab).area

    def scores(dx: float, dy: float, measure) -> tuple:
        same, out = measure(dx, dy)
        score = same - 0.3 * out / max(floor.slab.area, 1)
        shaft = any(abs(x - dx) <= 0.03 and abs(y - dy) <= 0.03 for x, y in twins)
        score += 0.4 * shaft
        for kind, near, bonus in (("lift", 0.6, 0.4), ("stai", 1.0, 0.2)):
            if any(a.distance(affinity.translate(b, dx, dy)) <= near
                   for a in below.marks.get(kind, []) for b in floor.marks.get(kind, [])):
                score += bonus
                shaft = shaft or kind == "lift"
        return score, same, shaft, dx, dy

    if len(moves) > 60 and len(on) and len(over):  # measure only what may be the best
        rough = sorted((scores(*m, guess) for m in moves), key=lambda s: -s[0])
        far = [s for s in rough if math.hypot(s[3] - rough[0][3], s[4] - rough[0][4]) > 0.1]
        moves = list(dict.fromkeys(s[3:] for s in [*rough[:30], *far[:15]]))
    scored = sorted((scores(*m, exact) for m in moves), key=lambda s: -s[0])
    score, same, shaft, dx, dy = scored[0]
    rival = next((s[0] for s in scored if np.hypot(s[3] - dx, s[4] - dy) > 0.1), -1.0)
    return dx, dy, bool(same >= 0.2 and (same >= 0.35 or shaft) and score - rival >= 0.05)


def _pieces(shape, least=0.5) -> list[Polygon]:
    return [p for p in cad._polygons(shape.buffer(-0.05).buffer(0.05, join_style="mitre"), 0)
            if p.area >= least]


def _climbs(lower: _Floor, upper: _Floor | None, step: float) -> tuple[list, list[str]]:
    """Stairs from one storey to the next. Either plan may show all of a stair, or part of it."""
    seen = [s for s in lower.found.stairs if s.goes != "down"]
    seen += [s for s in (upper.found.stairs if upper else []) if s.goes != "up"]
    low, high = fittings.RISER
    out, notes = [], []

    def known(stair, others):
        return any(o.area.intersection(stair.area).area
                   > 0.3 * min(o.area.area, stair.area.area) for o in others)

    for stair in seen:
        if low <= step / stair.risers <= high and not known(stair, out):
            out.append(stair)
            if stair.written and stair.written != stair.risers:
                notes.append(f"{stair.written} risers are written at the stair, but its lines "
                             f"give {stair.risers}. The 3D follows the lines.")
            if stair.guess:
                notes.append("The plan does not say which end of the stair is the bottom. Check "
                             "that it goes the right way in the 3D.")
    left = []
    for stair in sorted(seen, key=lambda s: -s.risers):
        if not known(stair, [*out, *left]):
            left.append(stair)
            notes.append(f"The stair is drawn with {stair.risers} steps. For {step:.2f} m that is "
                         f"{step / stair.risers * 100:.0f} cm a step, so it is not in the 3D."
                         + _fitting(stair.risers))
    return out, notes


def _wall_for(risers: int) -> float | None:
    """The wall height that a stair with so many steps is drawn for, if it is a usual one."""
    height = round(risers * 0.19 - cad.SLAB_THICKNESS, 1)
    return height if 2.2 <= height <= 5 else None


def _fitting(risers: int) -> str:
    height = _wall_for(risers)
    return f" It fits walls of about {height:.1f} m." if height else ""


def _as_drawn(floors: list[_Floor], usual: float) -> tuple[float, int]:
    """The wall height that the drawn stairs need, and their steps, if the usual one is wrong."""
    low, high = fittings.RISER
    steps = [s.risers for f in floors for s in f.found.stairs]

    def fit(height: float) -> int:
        return sum(low <= (height + cad.SLAB_THICKNESS) / n <= high for n in steps)

    # Few steps are a short flight or a stair cut off by the drawing, not a low storey. Only
    # homes have low storeys: in a hospital 13 steps are one flight of two.
    least = 0 if all(f.slab.area <= _HOME for f in floors) else usual
    asked = Counter((h, n) for n in steps
                    if n >= 12 and (h := _wall_for(n)) and least <= h <= 4)
    if fit(usual) or not asked:
        return usual, 0
    return max(asked, key=lambda a: (fit(a[0]), asked[a]))


def _storey(floor: _Floor, below: _Floor | None, up: list, down: list, rail: float):
    """Slabs with their openings, balconies, terraces and railings of one storey on 0."""
    outside = [p for p in floor.found.places if p.kind == "outside"]
    holes = [p.shape for p in floor.found.places if p.kind in ("void", "lift")]
    # The slab is open over the whole stair, also over the narrow well between two flights.
    wells = [s.area.union(s.area.buffer(0.2, join_style="mitre").buffer(-0.2, join_style="mitre")
                          .difference(floor.walls)) for s in down]
    holes = safe.union_all([*holes, *wells] if below else [], grid_size=0.0005)
    parts = [s for s in floor.solids if s.material != "floor"]
    slabs = []

    def lay(name, shape, least):
        for n, piece in enumerate(_pieces(safe.difference(shape, holes, 0.0005), least), 1):
            slabs.append(piece)
            parts.append(cad._Solid(f"{name} {n}", "floor", piece, -cad.SLAB_THICKNESS, 0.0))

    lay("Floor", floor.slab, 0.5)
    done = [floor.slab]
    for place in outside:
        lay(place.name, safe.difference(place.shape, safe.union_all(done, 0.0005), 0.0005), 0.3)
        done.append(place.shape)
    named = len(slabs)
    if below:  # rooms below that this floor does not cover get a flat roof: a terrace
        lay("Terrace", safe.difference(below.slab, safe.union_all(done, 0.0005), 0.0005), 0.5)
    whole = safe.union_all(slabs, grid_size=0.0005).buffer(0.01, join_style="mitre").buffer(
        -0.01, join_style="mitre")
    # Where a wall or window stands nobody falls; where a stair starts or ends people walk.
    held = [floor.walls.buffer(0.06), floor.openings.buffer(0.06)]
    held += [p.shape.buffer(0.2) for p in floor.found.places if p.kind == "lift"]
    held += [LineString(s.flights[0].lines[0]).buffer(0.08) for s in up]
    held += [LineString(s.flights[-1].lines[-1]).buffer(0.08) for s in down]
    edge = whole.boundary.difference(shapely.union_all(held))
    if not below:
        high = [p.shape for p in outside if re.search(r"balcon|\bbal\b|terrace", p.name, re.I)]
        edge = edge.intersection(shapely.union_all(high).buffer(0.02))
    drawn = floor.found.lines + [e for p in outside for e in fittings._edges(p.inner)]
    rails, length = railings.around(edge, whole, drawn, floor.walls, rail,
                                   shapely.union_all(slabs[named:]))
    return parts + rails, length


def build(floors: list[dict], wall_height_m: float | None = 3.0, rail_height_m: float = 1.0,
          dashed_roof: bool = True) -> dict:
    """``floors``, lowest first: name, items, mm_per_unit, box, times and shift (metres).

    Without a wall height it is 3 m, or what the drawn stairs need.

    A dashed outline on the top floor is the edge of the roof above it, unless told otherwise.
    """
    if not floors:
        raise DrawingError("Add at least one floor first.")
    if any(type(f.get("times", 1)) is not int or f.get("times", 1) < 1 for f in floors):
        raise DrawingError("Enter a positive whole number of repeats for each floor.")
    if wall_height_m is not None and (
            not isinstance(wall_height_m, (int, float)) or not 0 < wall_height_m < math.inf):
        raise DrawingError("Enter a positive, finite wall height in metres.")
    if sum(f.get("times", 1) for f in floors) > MOST_FLOORS:
        raise DrawingError(f"A building can have up to {MOST_FLOORS} floors here.")

    def read(height: float) -> list[_Floor]:
        return [_Floor(f["name"], f["items"], f["mm_per_unit"], f.get("box"), f.get("times", 1),
                       f.get("shift") or (0.0, 0.0), height) for f in floors]

    made, risers = read(wall_height_m or USUAL_WALL), 0
    if wall_height_m is None:
        wall_height_m, risers = _as_drawn(made, USUAL_WALL)
        made = read(wall_height_m) if risers else made
    made[0].lower_boundary()
    step = wall_height_m + cad.SLAB_THICKNESS
    report, warnings, doubts = [], [], []
    if risers:
        doubts.append(f"The stair is drawn with {risers} steps, so the walls were made "
                      f"{wall_height_m:.1f} m high. Type the wall height if you know it.")
    for n, floor in enumerate(made):
        sure, dx, dy = True, -floor.shift[0], -floor.shift[1]
        if n:
            dx, dy, sure = _place(made[n - 1], floor)
            floor.move(dx + floor.shift[0], dy + floor.shift[1])
            if not sure:
                doubts.append(f"{floor.name} may not stand exactly over {made[n - 1].name}. "
                              "Check it and move it if needed.")
        warnings += [(floor.name, w) for w in floor.warnings]
        x0, y0, x1, y1 = floor.walls.bounds
        report.append({"name": floor.name, "sure": sure, "doors": floor.counts["door"],
                       "windows": floor.counts["window"], "times": floor.times,
                       "at": [round(x0, 3), round(y0, 3)],
                       # Where the drawing has the zero of the model, and its units in a metre.
                       "zero": [floor.origin[0] - (dx + floor.shift[0]) * floor.per,
                                floor.origin[1] - (dy + floor.shift[1]) * floor.per],
                       "per": floor.per,
                       "size_m": [round(x1 - x0, 3), round(y1 - y0, 3)],
                       "sizes": [{"text": s["text"], "off_mm": s["off_mm"]}
                                 for s in floor.found.sizes],
                       "check": floor.check,
                       "places": [{"name": p.name, "kind": p.kind,
                                   "off_mm": None if p.off is None else round(p.off * 1000)}
                                  for p in floor.found.places]})
    levels = [(made[n], name) for n, name in storeys.stacked(
        [{"name": f.name, "times": f.times} for f in made])]
    # View and COLLADA group parts by name. Keep each storey independently selectable.
    used = {"Roof"} if len(levels) > 1 else set()
    for i, (floor, name) in enumerate(levels):
        label, number = name, 1
        while label in used:
            number += 1
            label = f"{name} ({number})"
        levels[i] = floor, label
        used.add(label)
    for n, floor in enumerate(made):  # the first storey made from it, in the order of the groups
        report[n]["level"] = min((i for i, (f, _) in enumerate(levels) if f is floor), default=0)
    solids: list = []
    stories: list[ifc.Storey] = []
    groups = [name for _, name in levels]
    stairs, down, length = [], [], 0.0
    for level, (floor, name) in enumerate(levels):
        above = levels[level + 1][0] if level + 1 < len(levels) else None
        up = []
        if above or len(levels) == 1:
            up, notes = _climbs(floor, above, step)
            warnings += [(floor.name, note) for note in notes]
        parts, more = _storey(floor, levels[level - 1][0] if level else None, up, down,
                              rail_height_m)
        length += more
        for n, stair in enumerate(up, 1):
            rise = step / stair.risers
            pieces = railings.steps(stair, rise) + railings.beside_stairs(stair, rise, floor.walls)
            parts += [replace(s, name=f"Stair {n}, {s.name}") for s in pieces]
            first = stair.flights[0]
            stairs.append({
                "from": name, "risers": stair.risers, "riser_mm": round(rise * 1000),
                "tread_mm": round(1000 * first.tread),
                "width_m": round(first.width, 3),
                **({"winding": True} if any(f.treads for f in stair.flights) else {})})
        z = level * step
        stories.append(ifc.Storey(name, z, parts, floor.strips, floor.rooms(), wall_height_m))
        solids += [replace(s, name=f"{name}, {s.name}", group=name, bottom=s.bottom + z,
                           top=s.top + z) for s in parts]
        down = up
    top = len(levels) * step
    last, dashed = levels[-1][0], None
    if len(groups) > 1:
        groups.append("Roof")
        roof = last.slab
        if not last.overhang.is_empty:
            x0, y0, x1, y1 = last.slab.union(last.overhang).bounds
            dashed = {"floor": last.name, "area_m2": round(last.overhang.area, 2),
                      "size_m": [round(x1 - x0, 3), round(y1 - y0, 3)], "built": dashed_roof}
            if dashed_roof:
                roof = safe.union_all([roof, last.overhang], 0.0005)
        flat = [cad._Solid(f"Roof {n}", "floor", p, -cad.SLAB_THICKNESS, 0.0, "Roof")
                for n, p in enumerate(_pieces(roof), 1)]
        stories.append(ifc.Storey("Roof", top, flat))
        solids += [replace(s, bottom=s.bottom + top, top=s.top + top) for s in flat]
    named: dict = {}  # the same note for several floors is said once
    for name, text in warnings:
        named.setdefault(text, []).append(name)
    warnings = [f"{', '.join(dict.fromkeys(names))}: {text}" for text, names in named.items()]
    return {"dae": cad._write_dae(solids), "ifc": ifc.write(stories), "floors": report,
            "warnings": doubts + warnings,
            "view": view(solids, groups), "height_m": round(top, 2),
            "wall_height_m": wall_height_m,
            "stairs": stairs, "railing_m": round(length, 2), "dashed_roof": dashed}


def view(solids: list, groups: list[str]) -> dict:
    """Triangles and edges for the page, in metres."""
    parts = []
    for solid in solids:
        points, faces = cad._mesh(solid)
        triangles, edges = [], defaultdict(list)
        for face in faces:
            (ax, ay, az), (bx, by, bz), (cx, cy, cz) = (points[i] for i in face[:3])
            ux, uy, uz, vx, vy, vz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
            across = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            size = math.hypot(*across) or 1
            normal = [v / size for v in across]
            for i in range(1, len(face) - 1):
                triangles += [face[0], face[i], face[i + 1]]
            for p, q in zip(face, face[1:] + face[:1]):
                edges[min(p, q), max(p, q)].append(normal)
        parts.append({
            "group": groups.index(solid.group) if solid.group in groups else 0,
            "material": solid.material,
            "points": [round(v, 3) for p in points for v in p],
            "triangles": triangles,
            "edges": [i for pair, sides in edges.items()
                      if len(sides) != 2 or sum(map(operator.mul, *sides)) < 0.99 for i in pair],
        })
    return {"groups": groups, "parts": parts,
            "colors": {name: color for name, color in cad._MATERIALS.items()}}
