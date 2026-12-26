"""Land cut into plots: streets, plots of one size, a common plot, numbers and areas.

Straight streets run beside each other, two plots deep between them, joined by one or two cross
streets. Many ways to lay them are tried and the one with the most plots is kept.
"""

import math
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box

from ..cad_export import _Solid
from ..model import DrawingError
from . import land, rules, shapes
from .drawing import Drawing
from .plot import _common, _middle

TURN = 13.5  # turning circle at the end of a street, CGDCR 6.17
COLORS = {"BOUNDARY": 7, "PLOT": 7, "ROAD": 8, "ROAD-CENTRE": 1, "COMMON-PLOT": 3,
          "OPEN-LAND": 82, "PLOT-NUMBER": 1, "PLOT-AREA": 7, "DIMENSIONS": 8}


@dataclass
class Wish:
    wide: float = 9.0
    deep: float = 15.0
    roads: tuple[int, ...] = (1,)
    road: float = 12.0  # width of the road outside
    street: float = 0.0  # inside, 0: by its length
    common: float = 10.0  # per cent
    direct: bool = True  # plots may open to the road outside
    choice: str = ""  # which of the ways of _different, the one with the most plots if empty


@dataclass
class Layout:
    plots: list[Polygon] = field(default_factory=list)
    streets: object = None
    lines: list[LineString] = field(default_factory=list)
    common: Polygon | None = None
    open: list[Polygon] = field(default_factory=list)
    width: tuple[float, float] = (0.0, 0.0)
    ends: int = 0
    guess: float = 0.0
    tight: int = 0  # of these, how many have no room for a turning circle


BIG = 250  # plots. From here on only the most promising ways are worked out fully


def _biggest(shape):
    parts = [p for p in shapely.get_parts(shape) if p.geom_type == "Polygon"]
    return max(parts, key=lambda p: p.area) if parts else Polygon()


def _band(x0, x1, y0, y1):
    return box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _street(area: Polygon, at: float, wide: float, along: bool, least: float):
    """A straight street where the land has room for its whole width."""
    x0, y0, x1, y1 = area.bounds
    low, high = (x0, x1) if along else (y0, y1)
    runs = [(low, high)]
    for edge in (at - wide / 2 + 1e-4, at + wide / 2 - 1e-4):
        line = LineString([(low - 1, edge), (high + 1, edge)] if along else
                          [(edge, low - 1), (edge, high + 1)]).intersection(area)
        inside = [(g.bounds[0], g.bounds[2]) if along else (g.bounds[1], g.bounds[3])
                  for g in shapely.get_parts(line) if g.geom_type == "LineString" and g.length > 0]
        runs = [(max(a, c), min(b, d)) for a, b in runs for c, d in inside
                if min(b, d) - max(a, c) > least]
    parts = []
    for a, b in runs:  # past these ends only the slanted corner at the boundary
        a, b = a - 1.5 * wide, b + 1.5 * wide
        parts.append(_band(a, b, at - wide / 2, at + wide / 2) if along else
                     _band(at - wide / 2, at + wide / 2, a, b))
    return shapely.union_all(parts).intersection(area) if parts else None


def _try(area: Polygon, edge, wish: Wish, start: float, crosses: tuple[float, ...],
         street: float, cross: float, rough: bool = False) -> Layout:
    """One way to lay it out. The streets run along x; ``start`` is the first street's middle.

    ``rough`` only counts whole rows, to see which ways are worth the full work.
    """
    x0, y0, x1, y1 = area.bounds
    period = 2 * wish.deep + street
    middles, ways = [], []
    y = start
    while y < y1:
        way = _street(area, y, street, True, 2 * wish.wide)
        if way is not None:
            middles.append(y)
            ways.append(way)
        y += period
    kept = []
    for x in crosses:
        way = _street(area, x, cross, False, wish.deep)
        if way is not None:
            kept.append(x)
            ways.append(way)
    crosses = tuple(kept)
    if not ways:
        return Layout()
    streets = shapely.union_all(ways)
    # Cross streets stop at the last street they serve, unless they reach the road outside.
    if middles and crosses:
        top, low = middles[-1] + street / 2, middles[0] - street / 2
        for x in crosses:
            strip = _band(x - cross / 2, x + cross / 2, top, y1 + 1).intersection(area)
            if not strip.is_empty and strip.intersection(edge.buffer(0.05)).area < 0.04 * cross:
                streets = streets.difference(strip.buffer(1e-6))
            strip = _band(x - cross / 2, x + cross / 2, y0 - 1, low).intersection(area)
            if not strip.is_empty and strip.intersection(edge.buffer(0.05)).area < 0.04 * cross:
                streets = streets.difference(strip.buffer(1e-6))
    # Only streets that can be reached from outside.
    parts = [p for p in shapely.get_parts(streets) if p.geom_type == "Polygon"
             and p.intersection(edge.buffer(0.05)).area > 0.05 * 3.0]
    if not parts:
        return Layout()
    streets = shapely.union_all(parts)
    bend = rules.corner(max(street, cross))
    streets = streets.buffer(bend, quad_segs=12, join_style="mitre").buffer(
        -bend, quad_segs=12).intersection(area) if bend else streets
    out = Layout(streets=streets, width=(street, cross))
    ends = _ends(area, streets, middles, street, edge, crosses)
    room = area.buffer(0.01)
    for x, y, way in ends:
        for step in np.arange(0, 16, 1.0):
            circle = Point(x + way * step, y).buffer(TURN / 2, quad_segs=16)
            if room.contains(circle):
                streets = streets.union(circle)
                break
        else:
            out.tight += 1
    out.ends = len(ends)
    out.streets = streets
    left = area.difference(streets)
    lines = [LineString([(x0 - 1, y), (x1 + 1, y)]).intersection(streets) for y in middles]
    out.lines = [p for g in lines for p in shapely.get_parts(g)
                 if p.geom_type == "LineString" and p.length > cross + 1]
    for x in crosses:
        out.lines += [p for p in shapely.get_parts(
            LineString([(x, y0 - 1), (x, y1 + 1)]).intersection(streets))
            if p.geom_type == "LineString" and p.length > street + 1]
    reach = streets.buffer(0.05)
    outer = edge.buffer(0.05) if wish.direct else Polygon()
    rows = []
    marks = sorted({y0, y1, *(y + s * street / 2 for y in middles for s in (-1, 1)),
                    *(y + street / 2 + wish.deep for y in middles),
                    *(y - street / 2 - wish.deep for y in middles)})
    marks = [m for m in marks if y0 <= m <= y1]
    merged = [marks[0]]
    for m in marks[1:]:
        if m - merged[-1] > 0.01:
            merged.append(m)
    ways = [(y - street / 2, y + street / 2) for y in middles]
    def is_street(a, b):
        return any(p < (a + b) / 2 < q for p, q in ways)

    n = 1
    while n < len(merged) - 1:  # a strip too thin for plots makes the row beside it deeper
        a, m, b = merged[n - 1:n + 2]
        if min(m - a, b - m) < 0.45 * wish.deep and not is_street(a, m) and not is_street(m, b):
            merged.pop(n)
        else:
            n += 1
    for a, b in zip(merged, merged[1:]):
        rows += [p for p in shapely.get_parts(left.intersection(_band(x0 - 1, x1 + 1, a, b)))
                 if p.geom_type == "Polygon" and p.area > 1]
    if rough:
        for row in rows:
            _, c, _, d = row.bounds
            if row.distance(streets) < 0.05 or wish.direct and row.distance(edge) < 0.05:
                out.guess += row.area / (max(d - c, wish.deep) * wish.wide)
        return out
    least = 0.8 * wish.wide * wish.deep
    for row in rows:
        a, _, b, _ = row.bounds
        count = max(1, math.floor((b - a) / wish.wide + 1e-6))
        # What is left over goes to all plots of the row, a little each.
        wide = (b - a) / count if (b - a) / count < 1.2 * wish.wide else wish.wide
        cuts = np.array([a + n * wide for n in range(count)] + [b])
        cells = [g if g.geom_type == "Polygon" else _biggest(g) for g in shapely.intersection(
            row, shapely.box(cuts[:-1], y0 - 1, cuts[1:], y1 + 1))]
        joined: list[Polygon] = []
        for cell in cells:  # a small piece goes to its neighbour
            if joined and (cell.area < least or joined[-1].area < least) and \
                    joined[-1].area + cell.area < 2.2 * least:
                one = joined[-1].union(cell.buffer(1e-7, join_style="mitre"))
                if one.geom_type == "Polygon":
                    joined[-1] = Polygon(one.exterior).simplify(1e-6)
                    continue
            joined.append(cell)
        cells = np.array(joined)
        near = box(*row.buffer(1).bounds)
        rims, areas = shapely.get_exterior_ring(cells), shapely.area(cells)
        fronts = shapely.length(shapely.intersection(rims, reach.intersection(near)))
        if wish.direct:
            fronts = np.maximum(fronts, shapely.length(shapely.intersection(rims, outer)))
        thin = shapely.is_empty(shapely.buffer(cells, -0.35 * wish.wide, join_style="mitre"))
        for cell, front, area_, narrow in zip(joined, fronts, areas, thin):
            need = max(rules.frontage(area_), min(0.6 * wish.wide, 7))
            if area_ >= least and front >= need and not narrow and _usual(cell, wish):
                out.plots.append(cell)
            elif area_ > 0.5:
                out.open.append(cell)
    out.open = [p for p in shapely.get_parts(shapely.union_all(
        shapely.set_precision(out.open, 1e-6))) if p.geom_type == "Polygon"]
    return out


def _ends(area, streets, middles, street, edge, crosses) -> list[tuple[float, float, int]]:
    """Places where a street simply stops, and the way back."""
    out = []
    for y in middles:
        for line in shapely.get_parts(LineString(
                [(area.bounds[0] - 1, y), (area.bounds[2] + 1, y)]).intersection(streets)):
            if line.length < street:
                continue
            for p in (line.coords[0], line.coords[-1]):
                if Point(p).distance(edge) < 0.2 or any(
                        abs(p[0] - x) < 1.2 * street for x in crosses):
                    continue
                other = line.coords[-1] if p == line.coords[0] else line.coords[0]
                way = 1 if other[0] > p[0] else -1
                out.append((p[0] + way * TURN / 2, y, way))
    return out


def _usual(cell: Polygon, wish: Wish) -> bool:
    """No plot may be a long strip."""
    c = shapely.get_coordinates(shapely.oriented_envelope(cell))
    short, long = sorted((np.hypot(*(c[1] - c[0])), np.hypot(*(c[2] - c[1]))))
    return long < max(3.0, 1.5 * wish.deep / wish.wide) * short


def _ways(area: Polygon, wish: Wish, few: bool):
    """Where the first street lies, where the cross streets, and how wide both are."""
    x0, y0, x1, y1 = area.bounds
    street = wish.street or rules.inner_road(x1 - x0)
    cross = wish.street or rules.inner_road(y1 - y0)
    period, w = 2 * wish.deep + street, x1 - x0
    starts = [y0 + street / 2 + wish.deep, y0 + street / 2, y1 - street / 2 - wish.deep]
    starts += [] if few else [y0 + street / 2 + 2 * wish.deep,
                              *(y0 + period * t for t in (0.2, 0.4, 0.6, 0.8))]
    starts = [y0 + (s - y0) % period - (period if (s - y0) % period > period - 1e-6 else 0)
              for s in starts]
    ends = (x0 + cross / 2, x1 - cross / 2)
    crosses = [(x,) for x in (*ends, x0 + w / 2)]
    if w > 8 * wish.wide:
        crosses.append(ends)
    if not few:
        crosses += [(x0 + w * t,) for t in (0.25, 0.4, 0.6, 0.75)]
        crosses += [(x0 + 0.25 * w, x0 + 0.75 * w)] if w > 8 * wish.wide else []
    for start in dict.fromkeys(round(s, 4) for s in starts):
        for c in crosses:
            yield start, c, street, cross


def solve(plot: Polygon, wish: Wish) -> dict:
    if wish.wide * wish.deep * 3 > plot.area:
        raise DrawingError("This land is too small for plots of that size. Use smaller plots.")
    if plot.area / (wish.wide * wish.deep) > 3000:
        raise DrawingError("That would be more than 3,000 plots. Open a smaller piece of land or "
                           "use larger plots.")
    sides = land.sides(plot)
    roads = tuple(r for r in wish.roads if 1 <= r <= len(sides)) or (1,)
    wish.roads = roads
    outside = shapely.union_all([LineString(sides[r - 1]) for r in roads])
    need = wish.common / 100 * plot.area
    spots: list[Polygon | None] = [None]
    if need >= 1:
        spots = sorted(_common(plot, sides, {r - 1 for r in roads}, need),
                       key=lambda p: p.length)[:3] or [None]
    front = sides[roads[0] - 1]
    d = front[-1] - front[0]
    base = math.degrees(math.atan2(d[1], d[0]))
    long = max((s for s in sides), key=lambda s: LineString(s).length)
    e = long[-1] - long[0]
    turns = [base]
    for t in (base + 90, math.degrees(math.atan2(e[1], e[0]))):
        if all(abs((t - u + 90) % 180 - 90) > 3 for u in turns):
            turns.append(t)
    best, look, found = None, None, None
    every: list[tuple] = []
    for few in (True, False):  # a few ways everywhere, then every way in the best frame
        for spot in spots:
            rest = _biggest(plot.difference(spot.buffer(1e-6, join_style="mitre"))) \
                if spot is not None else plot
            for turn in turns:
                if not few and found != (spot, turn):
                    continue
                area = affinity.rotate(rest, -turn, origin=(0, 0))
                edge = affinity.rotate(outside, -turn, origin=(0, 0))
                green = affinity.rotate(spot, -turn, origin=(0, 0)) if spot is not None else None
                ways = list(_ways(area, wish, few))
                if plot.area > BIG * wish.wide * wish.deep:
                    def worth(way, area=area, edge=edge):
                        m = _try(area, edge, wish, *way, rough=True)
                        return m.guess - 0.7 * m.ends - 4 * m.tight

                    ways = sorted(ways, key=worth, reverse=True)[:3 if few else 5]
                for way in ways:
                    made = _try(area, edge, wish, *way)
                    if not made.plots:
                        continue
                    # The common plot must be reached from a street too.
                    reached = green is None or green.exterior.intersection(
                        shapely.union_all([made.streets.buffer(0.1), edge.buffer(0.1)])).length > 3
                    score = (reached, len(made.plots) - 0.7 * made.ends - 4 * made.tight
                             + 0.2 * sum(p.area for p in made.plots) / (wish.wide * wish.deep))
                    if reached:
                        every.append((made, turn, spot, score[1]))
                    if best is None or score > look:
                        best, look = (made, turn, spot), score
        if best is None:
            break
        found = best[2], best[1]
    if best is None:
        raise DrawingError("No plots of this size can be reached from the road. Choose the road "
                           "side, or use smaller plots.")
    others = _different(plot, every, best)
    made, turn, spot = next((o[1] for o in others if o[0] == wish.choice), best)
    others = [(key, _back(*o)) for key, o in others]
    out = _back(made, turn, spot)
    _order(out, turn)
    return {"made": out, "turn": turn, "sides": sides, "plot": plot, "wish": wish,
            "others": others}


def _back(made: Layout, turn: float, spot) -> Layout:
    """From the frame of its streets back to the land."""
    def back(g):
        return affinity.rotate(g, turn, origin=(0, 0))

    return replace(made, plots=[back(p) for p in made.plots], open=[back(p) for p in made.open],
                   streets=back(made.streets), lines=[back(g) for g in made.lines], common=spot)


WAYS = {"most": "Most plots", "land": "Most land to sell", "through": "No dead ends",
        "street": "Least street", "green": "Common plot elsewhere", "turn": "Streets turned"}


def _different(plot: Polygon, every: list[tuple], best: tuple) -> list[tuple[str, tuple]]:
    """Of all the ways that were tried: the best one by other measures, if it really differs."""
    out = [("most", best)]
    grid = shapely.points(*(v.ravel() for v in np.meshgrid(*(np.linspace(
        plot.bounds[k] + 0.5, plot.bounds[k + 2] - 0.5, 48) for k in (0, 1)))))
    grid = grid[shapely.contains(plot, grid)]

    def cover(made, turn, spot):
        streets = affinity.rotate(made.streets, turn, origin=(0, 0))
        shapely.prepare(streets)
        kind = shapely.intersects(streets, grid).astype(int)
        return kind + 2 * shapely.intersects(spot, grid) if spot is not None else kind

    seen = [cover(*best)]

    def sold(e):
        return sum(p.area for p in e[0].plots)

    def figures(e):  # the same way in the mirror is no other way
        return len(e[0].plots), round(sold(e)), round(e[0].streets.area)

    top = len(best[0].plots), sold(best)
    good = [e for e in every if not e[0].tight and len(e[0].plots) >= 0.7 * top[0]
            and sold(e) >= 0.85 * top[1]]
    same = {figures(best)}

    asks = {
        "land": (sold, lambda e: sold(e) > 1.01 * sold(best)),
        "through": (lambda e: e[3], lambda e: not e[0].ends and best[0].ends),
        "street": (lambda e: -e[0].streets.area,
                   lambda e: e[0].streets.area < 0.95 * best[0].streets.area),
        "green": (lambda e: e[3], lambda e: e[2] is not None and best[2] is not None
                  and e[2].intersection(best[2]).area < 0.5 * best[2].area),
        "turn": (lambda e: e[3], lambda e: abs((e[1] - best[1] + 90) % 180 - 90) > 3)}
    for key, (worth, fits) in asks.items():
        for e in sorted((e for e in good if fits(e)), key=worth, reverse=True)[:12]:
            here = cover(*e[:3])
            if figures(e) not in same and all(np.mean(here != s) >= 0.2 for s in seen):
                same.add(figures(e))
                out.append((key, e[:3]))
                seen.append(here)
                break
    return out


def _cards(r: dict) -> dict:
    plot, area = r["plot"], r["plot"].area
    x0, y0, x1, y1 = plot.bounds
    rows = {k: (len(m.plots), sum(p.area for p in m.plots), m.streets.area, m.ends)
            for k, m in r["others"]}
    best = [max(v[0] for v in rows.values()), max(v[1] for v in rows.values()),
            min(v[2] for v in rows.values()), min(v[3] for v in rows.values())]
    out = []
    for key, m in r["others"]:
        n, sold, street, ends = rows[key]
        out.append({"key": key, "name": WAYS[key], "rows": [
            ["Plots", f"{n}", n == best[0]],
            ["Land to sell", f"{sold:,.0f} sq m, {100 * sold / area:.1f}%", sold > best[1] - 0.5],
            ["Average plot", f"{sold / n:.1f} sq m", False],
            ["Streets", f"{street:,.0f} sq m, {100 * street / area:.1f}%", street < best[2] + 0.5],
            ["Streets without a way out", f"{ends}", ends == best[3]]],
            "parts": [[shapes.path(plot), "#eef1f4"],
                      [shapes.path(shapely.multipolygons(m.plots)), "#f7e7c6", "#8a94a1"],
                      [shapes.path(m.streets), "#9aa5b1"],
                      *([[shapes.path(m.common), "#8fce9a"]] if m.common is not None else [])]})
    return {"field": "choice", "chosen": r["wish"].choice or "most",
            "title": "Other ways to divide this land",
            "box": [round(v, 2) for v in (x0, -y1, x1 - x0, y1 - y0)], "list": out}


def _order(made: Layout, turn: float) -> None:
    """Numbers run along one row and back along the next."""
    place = [affinity.rotate(p, -turn, origin=(0, 0)).centroid for p in made.plots]
    rows: list[list[int]] = []
    for i in sorted(range(len(place)), key=lambda i: place[i].y):
        if rows and abs(place[rows[-1][-1]].y - place[i].y) < 3:
            rows[-1].append(i)
        else:
            rows.append([i])
    order = []
    for n, row in enumerate(rows):
        order += sorted(row, key=lambda i: place[i].x, reverse=bool(n % 2))
    made.plots = [made.plots[i] for i in order]


def draw(plot: Polygon, wish: Wish, notes: list[str] | None = None) -> Drawing:
    r = solve(plot, wish)
    made, sides = r["made"], r["sides"]
    order = [i - 1 for i in wish.roads]
    x0, y0, x1, y1 = plot.bounds
    show = max(min(wish.road, 0.2 * max(x1 - x0, y1 - y0)), 0.06 * max(x1 - x0, y1 - y0))
    beside = {i: Polygon([*sides[i], *(sides[i] + land.facing(sides[i]) * show)[::-1]])
              for i in order}
    x0, y0, x1, y1 = shapely.union_all([plot, *beside.values()]).bounds
    pad = 0.06 * max(x1 - x0, y1 - y0)
    out = Drawing((x0 - pad, y0 - pad, x1 + pad, y1 + pad), "Plot layout", colors=COLORS)
    for i, shape in beside.items():
        d = sides[i][-1] - sides[i][0]
        out.area(shape, "ROAD", "#cfd5dc")
        out.text(_middle(sides[i]) + land.facing(sides[i]) * (show + out.mm(7)) / 2,
                 f"ROAD {wish.road:g} m WIDE", "ROAD", 2.6,
                 math.degrees(math.atan2(d[1], d[0])), "#4c5866")
    for p in made.open:
        out.area(p, "OPEN-LAND", "#e4efd9", "#8fae7a")
    out.area(made.streets, "ROAD", "#e3e7ec", "#6b7786", 0.18)
    for line in made.lines:
        out.line(line.coords, "ROAD-CENTRE", "#b3261e", 0.13, dash=True)
    if made.common is not None:
        out.area(made.common, "COMMON-PLOT", "#cfe9cf", "#2f7d3a", 0.3)
        out.label(made.common, [("COMMON PLOT", 2.6, False),
                                (f"{made.common.area:.1f} sq m", 2.6, True)], "COMMON-PLOT",
                  "#22602b")
    for n, p in enumerate(made.plots, 1):
        out.area(p, "PLOT", "#fff8ec", "#1d2733", 0.25)
        out.label(p, [(str(n), 2.8, True), (f"{p.area:.1f}", 1.7, False)], "PLOT-NUMBER",
                  fill=0.62)
    _widths(out, made)
    _sizes(out, made)
    out.line(plot.exterior.coords[:-1], "BOUNDARY", width=0.6, closed=True)
    ends = []
    for i, s in enumerate(sides):
        if len(s) == 2:
            out.dim(s[0], s[1], -out.mm(5))
        ends.append({"n": i + 1, "points": [round(float(v), 3) for v in s.ravel()],
                     "road": i in order})
    out.more["sides"] = ends
    _judge(out, r)
    if len(r["others"]) > 1:
        out.more["options"] = _cards(r)
        out.table("Compare ways to divide", ["", "Plots", "Plots, sq m", "Streets, sq m",
                                             "Dead ends"],
                  [[WAYS[k], len(m.plots), round(sum(p.area for p in m.plots), 1),
                    round(m.streets.area, 1), m.ends] for k, m in r["others"]])
    out.notes += [*(notes or []), f"Street widths and turning circles follow {rules.GUJARAT}. "
                  "Land that the authority takes, such as 40% outside a town planning scheme, is "
                  "not taken off. Confirm with the authority."]
    _model(out, r)
    return out


def _widths(out: Drawing, made: Layout) -> None:
    done = set()
    for line in made.lines:
        a, b = np.array(line.coords[0]), np.array(line.coords[-1])
        d = (b - a) / max(line.length, 1e-9)
        side = np.array([-d[1], d[0]])
        for share in (0.5, 0.35, 0.65, 0.2, 0.8):
            mid = np.array(line.interpolate(share, normalized=True).coords[0])
            across = LineString([mid - side * 40, mid + side * 40]).intersection(made.streets)
            across = min(shapely.get_parts(across), key=lambda g: g.distance(Point(mid)))
            if across.length <= max(made.width) + 0.05:
                break
        out.text(mid + d * out.mm(9) + side * out.mm(2), f"{across.length:.2f} m STREET", "ROAD",
                 1.9, math.degrees(math.atan2(d[1], d[0])), "#4c5866", halo=True)
        key = round(across.length, 2)
        if key not in done and out.mm(4) < across.length:
            done.add(key)
            p, q = np.array(across.coords[0]), np.array(across.coords[-1])
            out.dim(p, q, 0.0, size=1.8)


def _sizes(out: Drawing, made: Layout) -> None:
    """The length of every plot side, once where two plots share it."""
    seen = set()
    for p in made.plots:
        ring = shapely.geometry.polygon.orient(p.simplify(0.01))
        c = np.array(ring.exterior.coords)
        for a, b in zip(c, c[1:]):
            d = b - a
            length = float(np.hypot(*d))
            key = tuple(np.round((a + b) / 2, 1))
            if length < out.mm(6) or key in seen:
                continue
            seen.add(key)
            inside = np.array([-d[1], d[0]]) / length
            out.text((a + b) / 2 + inside * out.mm(1.3), f"{length:.2f}", "DIMENSIONS", 1.35,
                     math.degrees(math.atan2(d[1], d[0])), "#6b7786")


def _judge(out: Drawing, r: dict) -> None:
    made, plot, wish = r["made"], r["plot"], r["wish"]
    area = plot.area
    sizes = [p.area for p in made.plots]
    common = made.common.area if made.common is not None else 0.0
    free = area - sum(sizes) - made.streets.area - common
    out.check(True, f"{len(sizes)} plots, all reached by a street")
    if wish.common:
        if made.common is None:
            out.check(False, f"The common plot of {wish.common:g}% does not fit in one piece")
        else:
            out.check(True, f"Common plot {common:.0f} sq m, {100 * common / area:.1f}% of the "
                      "land", "clause 6.17: at least 10% from 2,000 sq m")
    elif area >= 2000:
        out.check(False, "No common plot. Land from 2,000 sq m needs 10%", "clause 6.17")
    for name, along in (("Streets", True), ("Cross streets", False)):
        width, least = _measured(made, along)
        if least:
            out.check(width >= least - 0.01,
                      f"{name} {width:.2f} m wide. {least:g} m is needed for their length",
                      "table 6.47")
    if made.ends:
        out.check(not made.tight, f"{made.ends} street{'s end' if made.ends > 1 else ' ends'} "
                  "without a way out. " + (
                      f"{made.tight} of them have no room for a turning circle of {TURN:g} m"
                      if made.tight else f"Turning circle of {TURN:g} m drawn at each"),
                  "clause 6.17")
    out.table("Area statement, sq m", ["", "Area", "Share"], [
        ["Plots", round(sum(sizes), 2), f"{100 * sum(sizes) / area:.1f}%"],
        ["Streets", round(made.streets.area, 2), f"{100 * made.streets.area / area:.1f}%"],
        ["Common plot", round(common, 2), f"{100 * common / area:.1f}%"],
        ["Open land", round(free, 2), f"{100 * free / area:.1f}%"],
        ["Total land", round(area, 2), "100%"]])
    out.table("Plot sizes, sq m", None, [
        ["Smallest", round(min(sizes), 2)], ["Average", round(sum(sizes) / len(sizes), 2)],
        ["Largest", round(max(sizes), 2)]])
    rows = []
    for n, p in enumerate(made.plots, 1):
        c = np.array(shapely.oriented_envelope(p).exterior.coords)
        a, b = sorted((np.hypot(*(c[1] - c[0])), np.hypot(*(c[2] - c[1]))))
        rows.append([n, round(float(a), 2), round(float(b), 2), round(p.area, 2),
                     round(p.area * 1.19599, 2)])
    out.table("Plots", ["No.", "Width, m", "Depth, m", "Area, sq m", "Area, sq yd"], rows)


def _measured(made: Layout, along: bool) -> tuple[float, float]:
    """The narrowest place of the drawn streets of one direction, and what they need."""
    if not made.lines:
        return 0.0, 0.0
    d = np.subtract(made.lines[0].coords[-1], made.lines[0].coords[0])

    def same(g):
        e = np.subtract(g.coords[-1], g.coords[0])
        return abs(d[0] * e[1] - d[1] * e[0]) < 0.1 * np.hypot(*d) * g.length

    kind = [g for g in made.lines if same(g) == along]
    if not kind:
        return 0.0, 0.0
    narrow = []
    for g in kind:
        e = np.subtract(g.coords[-1], g.coords[0]) / g.length
        side = np.array([-e[1], e[0]])
        skip = min(12.0, 0.3 * g.length)
        for at in np.linspace(skip, g.length - skip, 15):
            mid = np.array(g.interpolate(at).coords[0])
            across = LineString([mid - side * 60, mid + side * 60]).intersection(made.streets)
            narrow.append(min(shapely.get_parts(across), key=lambda p: p.distance(
                Point(mid))).length)
    return min(narrow), rules.inner_road(max(g.length for g in kind))


def _model(out: Drawing, r: dict) -> None:
    """Plain blocks of two floors inside the margins, to see the place, not to build it."""
    made, wish = r["made"], r["wish"]
    out.materials = {"land": (0.80, 0.84, 0.74, 1.0), "road": (0.42, 0.44, 0.47, 1.0),
                     "green": (0.52, 0.70, 0.45, 1.0), "mass": (0.93, 0.91, 0.87, 1.0),
                     "roof": (0.78, 0.55, 0.42, 1.0)}
    solids = []
    for p in shapely.get_parts(made.streets):
        solids.append(_Solid("Street", "road", p.simplify(0.01), -0.3, 0.0, "Model"))
    for i in wish.roads:
        s = r["sides"][i - 1]
        solids.append(_Solid("Road", "road", Polygon(
            [*s, *(s + land.facing(s) * wish.road)[::-1]]), -0.3, -0.02, "Model"))
    for p in made.open + ([made.common] if made.common is not None else []):
        solids.append(_Solid("Open land", "green", p, -0.3, 0.12, "Model"))
    for n, p in enumerate(made.plots, 1):
        solids.append(_Solid(f"Plot {n}", "land", p, -0.3, 0.15, "Model"))
        if len(made.plots) <= 600:
            body = _biggest(p.simplify(0.05).buffer(-min(1.8, 0.2 * wish.wide),
                                                    join_style="mitre"))
            if body.area > 12:
                solids += [_Solid(f"House {n}", "mass", body, 0.15, 6.6, "Model"),
                           _Solid(f"Roof {n}", "roof", _biggest(body.buffer(
                               0.25, join_style="mitre")), 6.6, 6.8, "Model")]
    out.solids = solids
