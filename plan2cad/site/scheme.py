"""Town planning scheme: original plots give up the same share for roads and public plots, and get
final plots of regular shape near their old place. Then Form F, the statement of values."""

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box

from .. import dwg, dxf_reader, pdf_reader
from ..cad_export import _Solid
from ..model import DrawingError
from . import survey
from .drawing import Drawing

_ROAD = re.compile(r"road|street|r\.?o\.?w|carriage", re.I)
_PLOT = re.compile(r"plot|survey|parcel|\bop\b|khata|cadast|land|block", re.I)
_NUMBER = re.compile(r"^\D{0,8}?(\d[\w/().\-]{0,11})$")
_SCALE = re.compile(r"\b1\s*:\s*(\d{2,5})\b")
FEW = 100.0  # square metres: a smaller piece of a divided plot goes to its bigger piece
PUBLIC = {"park": ("Garden", "#a9d08e"), "social": ("Public use", "#9dc3e6"),
          "sale": ("Sale by authority", "#d9b3e0")}
COLORS = {"FINAL-PLOT": 7, "ORIGINAL-PLOT": 1, "ROAD": 8, "PUBLIC": 3, "TEXT": 7,
          "DIMENSIONS": 8, "ORIGINAL-TEXT": 1, "BOUNDARY": 5}


@dataclass
class Old:
    """One original plot."""

    no: str
    shape: Polygon
    owner: str = ""
    survey: str = ""
    tenure: str = ""
    record: float = 0.0  # area in the land record
    rates: tuple[float, float, float] = (0.0, 0.0, 0.0)
    words: tuple[str, ...] = ()  # what is written in it


@dataclass
class New:
    """One final plot. ``old`` is empty for land that goes to the authority."""

    no: str
    shape: Polygon
    old: Old | None = None
    use: str = ""


@dataclass
class Land:
    plots: list[Old]
    roads: object = None
    notes: list[str] = field(default_factory=list)


@dataclass
class Wish:
    road: float = 15.0  # shares of the whole land, section 40(3)(jj)
    park: float = 5.0
    social: float = 5.0
    sale: float = 15.0
    main: float = 18.0  # widths in metres
    local: float = 9.0
    before: float = 0.0  # rupees for a square metre: original plot, final plot without and
    after: float = 0.0  # with the works
    built: float = 0.0


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #


def read(content: bytes, name: str, page: int = 1) -> Land:
    ending = name.rpartition(".")[2].lower()
    notes = []
    if ending == "pdf":
        found = pdf_reader.read_pdf(content, page)
        scales = {int(m) for i in found["items"] if i.kind == "text"
                  for m in _SCALE.findall(i.text)}
        if found["is_scan"] or len(scales) != 1:
            raise DrawingError("The size of this PDF is not clear. Open the DWG or DXF of the "
                               "plots instead.")
        unit = scales.pop() * 0.0254 / 72
        notes.append(f"The size comes from the written scale 1:{round(unit * 72 / 0.0254)}.")
    elif ending in ("dwg", "dxf"):
        found = dxf_reader.read_dxf(dwg.to_dxf(content) if ending == "dwg" else content)
        unit = (found["mm_per_unit"] or 0) / 1000
    else:
        raise DrawingError("Open the original plots as DWG, DXF or PDF.")
    lines, texts = defaultdict(list), []
    for i in found["items"]:
        if i.kind == "text":
            texts.append((i.text.strip(), Point(i.text_center())))
        elif i.kind == "poly" and len(i.pts) > 1:
            lines[i.src].append(LineString([*i.pts, i.pts[0]] if i.closed else i.pts))
    layers = {k: _cells(v) for k, v in lines.items() if len(v) < 60000}
    roads = [c for k, v in layers.items() if _ROAD.search(k) for c in v]
    rest = {k: v for k, v in layers.items() if not _ROAD.search(k) and len(v) > 1}
    if not rest:
        raise DrawingError("No plots were found. Every original plot must be closed by lines on "
                           "one layer.")

    def worth(key):
        cells = rest[key]
        named = shapely.STRtree(cells).query([p for t, p in texts if _NUMBER.match(t)],
                                             predicate="within")[1]
        return (1 + len(set(named.tolist())) / len(cells) + bool(_PLOT.search(key))) * sum(
            c.area for c in cells)

    cells = rest[max(rest, key=worth)]
    if not unit:
        unit = 0.001 if math.sqrt(sum(c.area for c in cells)) > 30000 else 1.0
        notes.append(f"The file does not say its unit. {'Millimetres' if unit < 1 else 'Metres'} "
                     "fit the size. Compare one side.")
    cells = [c for c in cells if c.area * unit ** 2 > 20]
    if len(cells) < 2:
        raise DrawingError("These plots are too small. Check the unit of the drawing.")
    if len(cells) > 1500:
        raise DrawingError("More than 1,500 plots were found. Open one scheme at a time.")
    x, y, *_ = shapely.total_bounds(cells)

    def near(g):
        return affinity.scale(affinity.translate(g, -x, -y), unit, unit, origin=(0, 0))

    names: dict[int, list] = defaultdict(list)
    tree = shapely.STRtree(cells)
    for text, at in texts:
        for n in tree.query(at, predicate="within"):
            names[int(n)].append(text)
    plots, used = [], set()
    for n, cell in enumerate(cells):
        own = [m.group(1) for t in names[n] if (m := _NUMBER.match(t))]
        no = next((o for o in own if o not in used), "")
        used.add(no)
        plots.append(Old(no, near(cell), words=tuple(names[n])))
    free = (str(k) for k in range(1, 10 ** 6) if str(k) not in used)
    bare = [p for p in sorted(plots, key=lambda p: (-p.shape.centroid.y, p.shape.centroid.x))
            if not p.no]
    for p in bare:
        p.no = next(free)
    if bare:
        notes.append(f"{len(bare)} plots have no number in the drawing and got one.")
    plots.sort(key=lambda p: [int(t) if t.isdigit() else 0 for t in re.split(r"(\d+)", p.no)])
    whole = shapely.union_all([p.shape for p in plots])
    drawn = shapely.union_all([near(r) for r in roads]).intersection(whole) if roads else None
    return Land(plots, None if drawn is None or drawn.is_empty else drawn, notes)


def _cells(lines: list) -> list[Polygon]:
    """The smallest closed shapes that these lines make."""
    whole = shapely.union_all(lines)
    return [Polygon(p.exterior) for p in shapely.get_parts(shapely.polygonize(
        shapely.get_parts(whole).tolist())) if p.area > 0]


_HEAD = {"no": r"^(o\.?\s*p|plot|original|no|number)", "owner": r"^(owner|name|holder)",
         "survey": r"^(survey|r\.?\s*s|s\.?\s*no|block)", "tenure": r"^tenure",
         "record": r"^(record|area|7/12)", "before": r"^(op rate|original rate|land rate)",
         "after": r"^(fp rate|final rate|undeveloped)", "built": r"^(developed|rate after)"}


def owners(content: bytes, name: str) -> dict[str, dict]:
    """The list of owners: one row for each original plot."""
    rows = survey.rows(content, name)
    first = 0
    for first, row in enumerate(rows[:15]):  # noqa: B007
        where = {}
        for i, cell in enumerate(row):
            for key, how in _HEAD.items():
                if key not in where and i not in where.values() and re.match(
                        how, cell.strip().lower()):
                    where[key] = i
        if "no" in where and len(where) > 1:
            break
    else:
        raise DrawingError("The owner list needs a first row with names such as Plot, Owner, "
                           "Survey, Tenure, Area.")
    out = {}
    for row in rows[first + 1:]:
        got = {k: row[i].strip() for k, i in where.items() if i < len(row)}
        if got.get("no"):
            out[got["no"].removesuffix(".0")] = got
    return out


def join(land: Land, given: dict[str, dict]) -> Land:
    """The same land with what the owner list says about each plot."""
    plots = []
    for p in land.plots:
        g = given.get(p.no, {})
        plots.append(Old(p.no, p.shape, g.get("owner", ""), g.get("survey", ""),
                         g.get("tenure", ""), survey._value(g.get("record", "")) or 0.0,
                         tuple(survey._value(g.get(k, "")) or 0.0
                               for k in ("before", "after", "built"))))
    lost = [k for k in given if k not in {p.no for p in land.plots}]
    notes = [*land.notes]
    if lost:
        notes.append(f"In the owner list but not in the drawing: {', '.join(lost[:12])}"
                     + (f" and {len(lost) - 12} more" if len(lost) > 12 else ""))
    return Land(plots, land.roads, notes)


# --------------------------------------------------------------------------- #
# Roads
# --------------------------------------------------------------------------- #


def _direction(shapes: list[Polygon]) -> float:
    """The direction most sides have, in degrees."""
    p = [np.array(s.exterior.coords) for s in shapes]
    step = np.concatenate([np.diff(q, axis=0) for q in p])
    size, turn = np.hypot(*step.T), np.degrees(np.arctan2(step[:, 1], step[:, 0])) % 90
    grid = np.arange(0, 90, 1.0)
    away = np.abs((turn[None] - grid[:, None] + 45) % 90 - 45)
    return float(grid[np.argmax((size * np.exp(-((away / 4) ** 2))).sum(1))])


def _parts(shape, least=0.0) -> list[Polygon]:
    return [p for p in shapely.get_parts(shape) if p.geom_type == "Polygon" and p.area > least]


def _net(site, given, wish: Wish):
    """Streets in a grid, so that all roads together come nearest to the wanted share."""
    x0, y0, x1, y1 = site.bounds
    want = wish.road / 100 * site.area
    rest = site.difference(given) if given is not None else site
    best = None
    for along in (True, False):
        low, high, a, b = (y0, y1, x0, x1) if along else (x0, x1, y0, y1)
        for deep in (60, 70, 80, 90, 100, 120, 140, 170):
            rows = max(1, round((high - low) / (deep + wish.local)))
            for long in (140, 180, 220, 280, 360):
                cols = max(1, round((b - a) / (long + wish.main)))
                lines = []
                for n in range(1, rows):
                    at = low + (high - low) * n / rows
                    wide = (wish.main if rows > 3 and n == rows // 2 else wish.local) / 2
                    lines.append(box(a, at - wide, b, at + wide) if along
                                 else box(at - wide, a, at + wide, b))
                for n in range(1, cols):
                    at = a + (b - a) * n / cols
                    wide = (wish.main if n % 2 == cols // 2 % 2 else wish.local) / 2
                    lines.append(box(at - wide, low, at + wide, high) if along
                                 else box(low, at - wide, high, at + wide))
                if not lines and given is None:
                    continue
                net = shapely.union_all(lines).intersection(rest) if lines else Polygon()
                roads = shapely.union_all([g for g in (net, given) if g is not None])
                blocks = _parts(site.difference(roads), 1.0)
                if not blocks:
                    continue
                poor = sum(p.area for p in blocks if p.area < 0.25 * deep * long)
                score = abs(roads.area - want) + 0.3 * poor
                if best is None or score < best[0]:
                    best = score, roads
    if best is None:
        raise DrawingError("This land is too small for a scheme with streets.")
    return best[1]


# --------------------------------------------------------------------------- #
# Which plot goes to which block
# --------------------------------------------------------------------------- #


def _transport(cost: np.ndarray, need: np.ndarray, room: np.ndarray) -> np.ndarray:
    """Areas from plots (rows) to blocks (columns), all placed, with the least total way.

    Plots come one after another. Each finds the cheapest way to free room, which may push other
    plots on to a further block (shortest augmenting paths over the blocks).
    """
    many, blocks = cost.shape
    x, room = np.zeros_like(cost), room.astype(float).copy()
    tiny = 1e-7 * need.sum()
    step, who = np.full((blocks, blocks), np.inf), np.zeros((blocks, blocks), int)
    changed: set[int] = set()
    for i in np.argsort(-need):
        left = float(need[i])
        while left > tiny:
            for b in changed:
                here = np.flatnonzero(x[:, b] > tiny)
                step[b] = np.inf
                if len(here):
                    more = cost[here] - cost[here, b][:, None]
                    who[b] = here[more.argmin(0)]
                    step[b] = more.min(0)
            way, back = cost[i].copy(), np.full(blocks, -1)
            for _ in range(blocks):
                through = way[:, None] + step
                near = through.min(0)
                better = near < way - 1e-9
                if not better.any():
                    break
                back[better] = through.argmin(0)[better]
                way = np.where(better, near, way)
            free = np.where(room > tiny, way, np.inf)
            end = int(free.argmin())
            if not np.isfinite(free[end]):
                break
            path = [end]
            while back[path[-1]] >= 0 and len(path) <= blocks:
                path.append(int(back[path[-1]]))
            path.reverse()
            amount = min(left, room[end], *(x[who[a, b], a] for a, b in zip(path, path[1:])))
            for a, b in zip(path, path[1:]):
                x[who[a, b], a] -= amount
                x[who[a, b], b] += amount
            x[i, path[0]] += amount
            room[end] -= amount
            left -= amount
            changed = set(path)
    return np.where(x > tiny, x, 0)


def _whole(cost: np.ndarray, need: np.ndarray, room: np.ndarray) -> np.ndarray:
    """The same, but a plot stays in one piece wherever a block has the room for it."""
    x = _transport(cost, need, room)
    parts = (x > 0).sum(1)
    x[parts > 1] = 0
    free = room - x.sum(0)
    for i in sorted(np.flatnonzero(parts > 1), key=lambda i: -need[i]):
        left = need[i]
        least = max(FEW, 0.2 * need[i])
        while left > 1e-6 * need[i]:
            fits = np.flatnonzero(free >= left * (1 - 1e-9))
            near = np.flatnonzero((free >= least) & (free <= left - least))
            if len(fits):
                b = fits[cost[i, fits].argmin()]
            elif len(near):  # two pieces: the larger one where it is not far
                b = near[(cost[i, near] - 0.02 * np.sqrt(free[near]) * 10).argmin()]
            else:
                b = int(free.argmax())
            some = min(left, max(free[b], 0.0))
            if some <= 1e-6 * need[i]:
                x[i, b if x[i].max() <= 0 else x[i].argmax()] += left
                break
            x[i, b] += some
            free[b] -= some
            left -= some
    _swap(cost, need, room, x)
    return x


def _swap(cost, need, room, x) -> None:
    """Undivided plots move to free room or change places while that brings owners nearer."""
    one = np.flatnonzero((x > 0).sum(1) == 1)
    if len(one) < 2:
        return
    at, size, way = x[one].argmax(1), need[one], cost[one]
    free = room - x.sum(0)
    n = np.arange(len(one))
    for _ in range(4 * len(one)):
        now = way[n, at]
        go = np.where(free[None] >= size[:, None], now[:, None] - way, 0)
        both = now[:, None] + now[None] - way[:, at] - way[:, at].T
        more = size[:, None] - size[None]  # what comes to the place of the second plot
        both = np.where((more <= free[at][None]) & (-more <= free[at][:, None]), both, 0)
        if max(go.max(), both.max()) < 0.5:
            break
        if go.max() >= both.max():
            i, b = np.unravel_index(go.argmax(), go.shape)
            free[at[i]] += size[i]
            free[b] -= size[i]
            at[i] = b
        else:
            i, j = np.unravel_index(both.argmax(), both.shape)
            free[at[j]] -= size[i] - size[j]
            free[at[i]] += size[i] - size[j]
            at[i], at[j] = at[j], at[i]
    x[one] = 0
    x[one, at] = size


def _place(public: list, blocks: list, room: np.ndarray, sale: float):
    """Gardens and public buildings near their place, then whole blocks for the sale plots."""
    x, free, shapes = [], room.copy(), np.array(blocks)
    for _, area, at in public:
        far = shapely.distance(at, shapes) + 0.3 * shapely.distance(at, shapely.centroid(shapes))
        row = np.zeros(len(blocks))
        while area > 1:
            fits = np.where(free >= 0.98 * area, far, np.inf)
            b = int(fits.argmin()) if np.isfinite(fits.min()) else int(free.argmax())
            row[b] = min(area, free[b])
            free[b] -= row[b]
            area -= row[b]
        x.append(row)
    row, left = np.zeros(len(blocks)), 0.75 * sale
    for at in _spread(shapely.union_all(shapes), max(1, round(left / np.median(room)))):
        open_ = np.where((free > 0.99 * room) & (free < 1.15 * left), shapely.distance(at, shapes),
                         np.inf)
        if np.isfinite(open_.min()):
            b = int(open_.argmin())
            row[b], left, free[b] = free[b], left - free[b], 0.0
    return np.array([*x, row]), free


def _spread(site, count: int) -> list[Point]:
    """Places that serve all parts of the land."""
    if count < 1:
        return []
    x0, y0, x1, y1 = site.bounds
    grid = np.stack(np.meshgrid(np.linspace(x0, x1, 40), np.linspace(y0, y1, 40)), -1)
    p = grid.reshape(-1, 2)
    p = p[shapely.contains_xy(site, *p.T)]
    c = p[np.linspace(0, len(p) - 1, 2 * count + 1).astype(int)[1::2]].astype(float)
    for _ in range(25):
        own = np.hypot(*(p[:, None] - c[None]).transpose(2, 0, 1)).argmin(1)
        c = np.array([p[own == n].mean(0) if (own == n).any() else c[n] for n in range(count)])
    return [Point(*q) for q in c]


# --------------------------------------------------------------------------- #
# Cutting a block
# --------------------------------------------------------------------------- #


def _cut(shape, area: float, across: bool):
    """A piece of exactly this area from the left (or from below), and the rest."""
    x0, y0, x1, y1 = shape.bounds
    a, b = (y0, y1) if across else (x0, x1)
    low, size = 0.0, shape.area
    area = min(max(area, 0.0), size)

    def ends(m):
        return (x0 - 1, y0 - 1, x1 + 1, m) if across else (x0 - 1, y0 - 1, m, y1 + 1)

    for n in range(60):
        # the straight guess is nearly right for a plot, halving makes it safe
        m = (a + b) / 2 if n % 3 == 2 else a + (b - a) * (area - low) / max(size - low, 1e-12)
        got = shapely.clip_by_rect(shape, *ends(m)).area
        if got < area:
            a, low = m, got
        else:
            b, size = m, got
        if abs(got - area) < 1e-6 or b - a < 1e-9:
            break
    part = box(*ends(m))
    return shape.intersection(part), shape.difference(part)


def _slices(shape, wants: list[tuple[int, float, float, float]]) -> list[tuple[int, object]]:
    """``wants``: which, area, wished x and y. In order along x."""
    out, rest = [], shape
    wants = sorted(wants, key=lambda w: w[2])
    for w in wants[:-1]:
        part, rest = _cut(rest, w[1], False)
        out.append((w[0], part))
    return [*out, (wants[-1][0], rest)]


def _fill(block: Polygon, wants: list) -> list[tuple[int, object]]:
    """Plots in one block: small ones in two rows back to back, large ones right through."""
    x0, y0, x1, y1 = block.bounds
    deep = block.area / max(x1 - x0, 1e-9)
    if deep < 40 or len(wants) == 1:
        return _slices(block, wants)
    wants = sorted(wants, key=lambda w: w[2])
    groups, small = [], []
    for w in wants:
        if w[1] > 0.45 * deep ** 2:
            if small:
                groups.append(small)
            groups.append([w])
            small = []
        else:
            small.append(w)
    if small:
        groups.append(small)
    out, rest = [], block
    for n, group in enumerate(groups):
        part, rest = _cut(rest, sum(w[1] for w in group), False) if n < len(groups) - 1 \
            else (rest, None)
        out += _rows(part, group)
    return out


def _rows(part, group: list) -> list[tuple[int, object]]:
    if len(group) == 1:
        return [(group[0][0], part)]
    total, rows = sum(w[1] for w in group), ([], [])
    for w in sorted(group, key=lambda w: -w[1]):  # both rows hold about the same
        full = [sum(v[1] for v in r) for r in rows]
        rows[int(full[1] < full[0])].append(w)
    share = sum(w[1] for w in rows[0]) / total
    if not 0.36 < share < 0.64:
        return _slices(part, group)
    low, high = sorted(rows, key=lambda r: sum(w[1] * w[3] for w in r) / sum(w[1] for w in r))
    below, above = _cut(part, sum(w[1] for w in low), True)
    return _slices(below, low) + _slices(above, high)


# --------------------------------------------------------------------------- #
# The scheme
# --------------------------------------------------------------------------- #


def solve(land: Land, wish: Wish) -> dict:
    if wish.road + wish.park + wish.social + wish.sale > 70:
        raise DrawingError("Roads and public land together take more than 70%. Lower one of them.")
    drawn = _parts(land.roads) if land.roads is not None else []  # new streets follow drawn roads
    turn = _direction(drawn or [p.shape for p in land.plots])

    def flat(g, back=False):
        return affinity.rotate(g, turn if back else -turn, origin=(0, 0))

    shapes = [flat(p.shape) for p in land.plots]
    site = shapely.union_all(shapely.set_precision(shapes, 1e-4)).buffer(0.02).buffer(-0.02)
    total = sum(p.shape.area for p in land.plots)
    given = flat(land.roads) if land.roads is not None else None
    roads = _net(site, given, wish)
    blocks = _parts(site.difference(roads), 1.0)
    strips = [b for b in blocks if b.area < 250 or shapely.maximum_inscribed_circle(b).length < 6]
    blocks = [b for b in blocks if b not in strips]
    net = sum(b.area for b in blocks)
    wants, public = [], []
    for use in ("park", "social"):
        area = getattr(wish, use) / 100 * site.area
        if use == "park":
            area = max(0.0, area - sum(s.area for s in strips))
        count = max(1, round(site.area / 100_000)) if area > 1 else 0
        public += [(use, area / count, at) for at in _spread(site, count)]
    sale = wish.sale / 100 * site.area
    left = net - sum(a for _, a, _ in public) - sale
    if left < 0.2 * site.area:
        raise DrawingError("Too little land is left for the owners. Lower the shares.")
    for p, s in zip(land.plots, shapes):
        wants.append((p, "", p.shape.area / total * left, s.centroid))
    room = np.array([b.area for b in blocks])
    fixed, free = _place(public, blocks, room, sale)
    centre = shapely.points([w[3].coords[0] for w in wants])
    cost = shapely.distance(centre[:, None], np.array(blocks)[None]) + 0.3 * shapely.distance(
        centre[:, None], shapely.centroid(np.array(blocks))[None])
    x = _whole(cost, np.array([w[2] for w in wants]), free)
    over = free - x.sum(0)  # what the owners leave is sold
    x = np.vstack([x, fixed])
    small = (over < FEW) & (x[:-1].sum(0) > 0)
    x[-1] += np.where(small, 0, np.maximum(over, 0))
    wants += [(None, use, area, at) for use, area, at in public]
    wants.append((None, "sale", sale, site.centroid))
    x *= room / np.maximum(x.sum(0), 1e-9)
    made: list[tuple[int, Polygon]] = []
    for n, block in enumerate(blocks):
        here = np.flatnonzero(x[:, n])
        if not len(here):
            strips.append(block)
            continue
        frame = np.array(shapely.oriented_envelope(block).exterior.coords)
        d = max((frame[1] - frame[0], frame[2] - frame[1]), key=lambda v: np.hypot(*v))
        lean = math.degrees(math.atan2(d[1], d[0]))
        own = affinity.rotate(block, -lean, origin=(0, 0))
        at = [affinity.rotate(wants[i][3], -lean, origin=(0, 0)) for i in here]
        for i, part in _fill(own, [(int(i), float(x[i, n]), a.x, a.y)
                                   for i, a in zip(here, at)]):
            made += [(i, affinity.rotate(p, lean, origin=(0, 0))) for p in _parts(part, 0.5)]
    pieces = defaultdict(list)
    for i, p in made:
        pieces[i].append(p)
    final, number = [], len(land.plots) + 1
    for i, (old, use, *_) in enumerate(wants):
        for n, p in enumerate(pieces[i]):
            if old:
                no = old.no if len(pieces[i]) == 1 else f"{old.no}/{n + 1}"
            else:
                no, number = str(number), number + 1
            final.append(New(no, flat(p, True), old, use))
    return {"land": land, "wish": wish, "site": flat(site, True), "roads": flat(roads, True),
            "final": final, "strips": [flat(s, True) for s in strips], "turn": turn,
            "given": land.roads is not None}


def money(old_area: float, new_area: float, before: float, after: float, built: float) -> list:
    """Columns 6, 9, 10, 11, 12, 13 and 15 of Form F, in whole rupees."""
    def whole(v):  # half a rupee goes up, as in the printed forms
        return math.floor(v + 0.5)

    a, b, c = whole(old_area * before), whole(new_area * after), whole(new_area * built)
    return values(a, b, c)


def values(original: int, final: int, developed: int) -> list[int]:
    gives, gain = final - original, developed - final
    half = math.floor(gain / 2 + 0.5)
    return [original, final, developed, gives, gain, half, gives + half]


# --------------------------------------------------------------------------- #
# The drawing
# --------------------------------------------------------------------------- #


def draw(land: Land, wish: Wish) -> Drawing:
    r = solve(land, wish)
    x0, y0, x1, y1 = r["site"].bounds
    pad = 0.05 * max(x1 - x0, y1 - y0)
    around = (x0 - pad, y0 - pad, x1 + pad, y1 + pad)
    out = Drawing(around, "Final plots", colors=COLORS)
    out.area(r["roads"], "ROAD", "#cfd5dc", "#8b95a1", 0.13)
    for s in r["strips"]:
        out.area(s, "PUBLIC", "#c6dfb2", "#7da56f", 0.1)
    for f in r["final"]:
        color = PUBLIC[f.use][1] if f.use else "#fdf6e6"
        out.area(f.shape, "PUBLIC" if f.use else "FINAL-PLOT", color, "#1d2733", 0.25)
    for p in land.plots:
        out.line(p.shape.exterior.coords[:-1], "ORIGINAL-PLOT", "#c0392b", 0.15, closed=True,
                 dash=True)
    for f in r["final"]:
        rows = [(f.no, 2.6, True), (f"{f.shape.area:,.0f}", 1.6, False)]
        if f.use:
            rows.insert(0, (PUBLIC[f.use][0].upper(), 1.6, False))
        out.label(f.shape, rows, "TEXT")
    out.line(shapely.get_exterior_ring(max(shapely.get_parts(r["site"]), key=lambda g: g.area)
                                       ).coords, "BOUNDARY", "#1f4fa3", 0.5)
    _judge(out, r)
    _tables(out, r)
    out.pages.append(_before(land, around))
    out.solids = _model(r)
    out.materials = {"plot": (0.96, 0.91, 0.80, 1), "road": (0.55, 0.58, 0.62, 1),
                     **{k: (*(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)), 1)
                        for k, (_, c) in PUBLIC.items()}}
    out.notes += [*land.notes,
                  "A first proposal. The planner moves plots, sets the rates and hears the owners. "
                  "The Town Planning Officer decides.",
                  "Form F columns follow the printed forms of Surat under the Gujarat Town "
                  "Planning Act 1976. You type the rates. The software does not know land prices."]
    return out


def _before(land: Land, around) -> Drawing:
    out = Drawing(around, "Original plots", colors=COLORS)
    for p in land.plots:
        out.area(p.shape, "ORIGINAL-PLOT", "#fbeae6", "#c0392b", 0.25)
        out.label(p.shape, [(p.no, 2.6, True), (f"{p.shape.area:,.0f}", 1.6, False)],
                  "ORIGINAL-TEXT")
    return out


def _judge(out: Drawing, r: dict) -> None:
    land, wish, final = r["land"], r["wish"], r["final"]
    site = r["site"].area
    own = [f for f in final if f.old]
    used = sum(f.shape.area for f in final) + r["roads"].area + sum(s.area for s in r["strips"])
    out.check(abs(used - site) < max(1, 1e-4 * site),
              f"Plots and roads fill the land exactly, {site:,.0f} sq m")
    cut = {}
    for p in land.plots:
        cut[p.no] = 1 - sum(f.shape.area for f in own if f.old is p) / p.shape.area
    share = list(cut.values())
    low, high = 100 * min(share), 100 * max(share)
    mean = 100 * (1 - sum(f.shape.area for f in own) / sum(p.shape.area for p in land.plots))
    out.check(high - low < 4 or None, f"Every owner gives {mean:.1f}% of the land"
              if high - low < 0.1 else
              f"Owners give {mean:.1f}% on average, from {low:.1f}% to {high:.1f}%",
              "Small differences are settled in money by column 11 of Form F")
    reach = r["roads"].buffer(0.05)
    outer = r["site"].exterior if r["site"].geom_type == "Polygon" else MultiPolygon(
        _parts(r["site"])).boundary
    locked = [f.no for f in own if f.shape.intersection(reach).length < 6]
    edge = [n for n in locked if next(f for f in own if f.no == n).shape.distance(outer) < 0.1]
    if locked:
        out.check(None if len(edge) == len(locked) else False,
                  f"No inner road at final plot {', '.join(locked[:8])}",
                  "Give them a road, or check that a road runs outside the boundary")
    else:
        out.check(True, "Every final plot lies at a road")
    share = 100 * r["roads"].area / site
    out.check(True if abs(share - wish.road) < 2.5 else None,
              f"Roads take {share:.1f}%. {wish.road:g}% was asked for", "section 40(3)(jj)")
    thin = []
    for f in own:
        c = shapely.get_coordinates(shapely.oriented_envelope(f.shape))
        a, b = sorted((np.hypot(*(c[1] - c[0])), np.hypot(*(c[2] - c[1]))))
        if b > 4 * a or f.shape.area < 0.6 * a * b:
            thin.append(f.no)
    if thin:
        out.check(None, f"{len(thin)} final plots have an awkward shape: {', '.join(thin[:8])}",
                  "Long and thin, or cut by a slanted boundary")
    stay = sum(f.shape.intersects(f.old.shape) for f in own)
    way = float(np.mean([f.shape.centroid.distance(f.old.shape.centroid) for f in own]))
    out.check(True if stay > 0.6 * len(own) else None,
              f"{stay} of {len(own)} final plots touch their old place. They move {way:,.0f} m "
              "on average")
    split = {f.old.no for f in own if f.no != f.old.no}
    if split:
        out.check(None, f"{len(split)} owners get their land in more than one piece: "
                  + ", ".join(sorted(split)[:8]))
    odd = [p.no for p in land.plots if p.record and abs(p.shape.area / p.record - 1) > 0.05]
    if odd:
        out.check(None, f"The land record and the drawing differ by more than 5%: "
                  f"{', '.join(odd[:8])}", "Settle the area before you go on")


def _tables(out: Drawing, r: dict) -> None:
    wish, site = r["wish"], r["site"].area
    rows = [["Final plots of owners", sum(f.shape.area for f in r["final"] if f.old)],
            ["Roads", r["roads"].area]]
    for use, (name, _) in PUBLIC.items():
        more = sum(s.area for s in r["strips"]) if use == "park" else 0
        rows.append([name, sum(f.shape.area for f in r["final"] if f.use == use) + more])
    out.table("Use of the land, sq m", ["", "Area", "Share"], [
        [n, round(a, 2), f"{100 * a / site:.1f}%"] for n, a in rows if a] + [
            ["Whole scheme", round(site, 2), "100%"]])
    form, sums = [], np.zeros(9)
    pieces = defaultdict(list)
    for f in r["final"]:
        pieces[id(f.old) if f.old else f.no].append(f)
    for n, group in enumerate(pieces.values(), 1):
        old, area = group[0].old, sum(f.shape.area for f in group)
        rate = [a or b for a, b in zip(old.rates if old else (0, 0, 0),
                                       (wish.before, wish.after or wish.before, wish.built))]
        size, area = round(old.shape.area) if old else 0, round(area)
        v = money(size, area, *rate)
        sums += [size, v[0], area, *v[1:]]
        form.append([n, old.owner if old else PUBLIC[group[0].use][0],
                     old.tenure if old else "", old.survey if old else "",
                     old.no if old else "", size, v[0], ", ".join(f.no for f in group), area,
                     *v[1:]])
    total = [int(s) for s in sums]
    form.append(["", "Total", "", "", "", total[0], total[1], "", *total[2:]])
    out.table("Form F", ["Sr.", "Owner", "Tenure", "Survey no.", "Original plot",
                         "Area, sq m", "Value, Rs (6b)", "Final plot", "Area, sq m",
                         "Undeveloped value, Rs (9b)", "Developed value, Rs (10a)",
                         "Contribution + or compensation -, Rs (11)", "Increment, Rs (12)",
                         "50% of increment, Rs (13)", "Net demand + or -, Rs (15)"], form)
    out.tables[-1]["wide"] = True
    out.tables[-1]["sums"] = [5, 6, *range(8, 15)]
    out.tables[-1]["formulas"] = {11: "=J{r}-G{r}", 12: "=K{r}-J{r}", 13: "=ROUND(L{r}/2,0)",
                                  14: "=L{r}+N{r}"}
    if not (wish.before and wish.built):
        out.check(None, "Form F has no values yet",
                  "Type the three land rates, or give them in the owner list")


def _model(r: dict) -> list:
    out = [_Solid("Road", "road", p, 0.0, 0.1, "Model") for p in _parts(r["roads"])]
    out += [_Solid("Garden", "park", p, 0.0, 0.25, "Model") for p in r["strips"]]
    return out + [_Solid(f"Plot {f.no}", f.use or "plot", p, 0.0, 0.3, "Model")
                  for f in r["final"] for p in _parts(f.shape.buffer(-0.15))]
