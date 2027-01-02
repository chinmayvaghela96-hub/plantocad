"""Sort linework into walls, doors, windows, text and patterns, and list the doubts."""

import itertools
import math
import re
from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import replace

import cv2
import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import polygonize
from shapely.strtree import STRtree

from . import cad_export as cad
from . import poured, safe
from .marking import is_room
from .model import DIMS, DOOR, HOLE, OTHER, PATTERN, TEXT, WALL, WINDOW, Item
from .scale import FLOOR_TITLE, SIDE_TITLE, parse_length, parse_room_size

_PATTERN_NAME = re.compile(r"hatch|patt|tile|floor(ing)?$|finish", re.I)
_DIM_NAME = re.compile(r"dim", re.I)
_OTHER_NAME = re.compile(
    r"label|frame|border|title|tt?(bl|lb)|sheet|viewport|plumb|sanit|elec|light|equip|applian|landscap|"
    r"cent(er|re)[ _-]?line|(?<![a-z])(cl|grid|axis|axes|tags?|marks?|notes?)(?![a-z])", re.I
)
_OPENINGS = "openings"  # a layer holding both doors and windows
_MIN_WALL = 0.07
# D1, D26, MD, SD2. Not DN, which is a stair going down.
_DOOR_TAG = re.compile(r"^(?:D[\s-]?\d{1,2}[A-Z]?|[MLSF]D[\s-]?\d{0,2}[A-Z]?)$", re.I)
_DOOR_WORD = re.compile(r"^(?:D|DO|OD)$", re.I)
_WINDOW_TAG = re.compile(r"^(?:[KSFG]?W|V|KV)[\s-]?\d{0,2}[A-Z]?$", re.I)


def _named_layer(name: str) -> str | None:
    if _DIM_NAME.search(name):
        return DIMS
    if _PATTERN_NAME.search(name):
        return PATTERN
    if cad._IGNORED_LAYER.search(name) or _OTHER_NAME.search(name):
        return OTHER
    if cad._DOOR_NAME.search(name) and cad._WINDOW_NAME.search(name):
        return _OPENINGS
    kind = cad._symbol_kind(name)
    if kind:
        return DOOR if kind == "door" else WINDOW
    if cad._WALL_NAME.search(name):
        return WALL
    return None


def _metres(item: Item, k: float) -> list:
    return [((a[0] * k, a[1] * k), (b[0] * k, b[1] * k)) for a, b in item.segments()]


def _shapes(items: list[Item], k: float) -> dict[int, MultiLineString]:
    """Every item as one line shape in metres; built together because there can be thousands."""
    lines, owners = [], []
    for n, item in enumerate(items):
        parts = _metres(item, k)
        lines += parts
        owners += [n] * len(parts)
    out = np.full(len(items), MultiLineString(), dtype=object)
    if lines:
        shapely.multilinestrings(
            shapely.linestrings(np.array(lines, dtype=float)), indices=np.array(owners), out=out
        )
    return {item.id: shape for item, shape in zip(items, out)}


def _frames(items: list[Item], page: tuple[float, float] | None) -> set[int]:
    """Sheet borders, title blocks and the dividers between drawings on one sheet."""
    lines = [i for i in items if i.kind == "poly" and len(i.pts) <= 12]
    if not lines or not page:
        return set()
    boxes = {}
    for i in lines:
        xs, ys = zip(*i.pts)
        boxes[i.id] = (min(xs), min(ys), max(xs), max(ys))
    slack = 0.004 * max(page)
    waiting = [
        i for i in lines
        if max(boxes[i.id][2] - boxes[i.id][0], boxes[i.id][3] - boxes[i.id][1])
        > 0.05 * max(page)
    ]
    # A frame runs round most of the page and close to its edges, even if in pieces.
    width, height = page
    sides = [[], [], [], []]
    for item in waiting:
        for a, b in item.segments():
            size = math.dist(a, b)
            if abs(a[1] - b[1]) < 0.5 and size > 0.55 * width:
                if not 0.12 * height <= a[1] <= 0.88 * height:
                    sides[0 if a[1] < height / 2 else 1].append((a, b))
            elif abs(a[0] - b[0]) < 0.5 and size > 0.55 * height and (
                a[0] < 0.12 * width or a[0] > 0.6 * width
            ):
                sides[2 if a[0] < 0.12 * width else 3].append((a, b))
    if not all(sides):
        return set()
    found: set[int] = set()
    border = shapely.union_all([LineString(s) for side in sides for s in side])
    for _ in range(6):
        zone = border.buffer(slack)
        shapely.prepare(zone)
        new = [i for i in waiting if all(zone.contains(Point(p)) for p in i.pts)]
        if not new:
            break
        found |= {i.id for i in new}
        waiting = [i for i in waiting if i.id not in found]
        shapes = [LineString([*i.pts, i.pts[0]] if i.closed else i.pts) for i in new]
        border = shapely.union_all([border, *shapes])
    return found


_LAND_SIDE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:m|mt|mts|mtr|mtrs)?\.?\s*(?:as\s+)?per\s+"
    r"(?:the\s+)?(?:site|patta|fmb|document|\w+\s+deed|deed|survey|physical|7/12)", re.I)


def _land_lines(items: list[Item], texts: list[Item], k: float) -> set[int]:
    """The edge of the land: a side is as long as the note at it says, "23.66 M AS PER SITE"."""
    notes = [(float(found[1]), Point(x * k, y * k)) for i in texts
             if (found := _LAND_SIDE.search(i.text)) for x, y in [i.text_center()]]
    if not notes:
        return set()
    sides = [(item.id, LineString(s)) for item in items if item.kind == "poly"
             for s in _metres(item, k) if math.dist(*s) >= 2.5]
    tree = STRtree([line for _, line in sides])
    return {sides[n][0] for size, at in notes if size >= 2.5
            for n in tree.query(at, predicate="dwithin", distance=1.5)
            if abs(sides[n][1].length - size) <= 0.02 + 0.003 * size}


def _hatching(items: list[Item], k: float) -> set[int]:
    """Short parallel strokes in a direction nothing long is drawn in: wall hatching.

    Slanted hatching with a pen of its own may have a few strokes that are not so short. It
    fills the walls of a whole plan, so it is long; a hatched road edge or column is not.
    """
    strokes: dict[int, list[Item]] = defaultdict(list)
    long: set[int] = set()
    longer: dict[int, list[tuple[Item, float]]] = defaultdict(list)
    for item in items:
        for a, b in _metres(item, k) if item.kind == "poly" else ():
            size = math.dist(a, b)
            angle = round(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))) % 180
            if size >= 0.8 and item.dashed:
                continue  # the edges of a roof above
            if size >= 0.8:
                long |= {(angle + d) % 180 for d in (-1, 0, 1)}
                longer[angle].append((item, size))
            elif len(item.pts) == 2 and size >= 0.02:
                strokes[angle].append(item)
    found: set[int] = set()
    slanted: set[int] = set()
    drawn: dict[str, dict[int, tuple]] = defaultdict(dict)  # the strokes of one pen
    for angle, some in strokes.items():
        around = [(angle + d) % 180 for d in (-1, 0, 1)]
        alike = [i for a in around for i in strokes.get(a, ())]
        if len(alike) < 12:
            continue
        if angle not in long:
            found |= {i.id for i in some}
        elif min(angle % 90, 90 - angle % 90) >= 10:
            for pen, number in Counter(i.pen for i in alike).items():
                more = [(i, s) for a in around for i, s in longer.get(a, ()) if i.pen == pen]
                if number < max(60, 5 * len(more)) or any(
                        size > 2 or len(i.pts) > 2 for i, size in more):
                    continue
                drawn[pen] |= {i.id: _metres(i, k)[0] for i in alike if i.pen == pen}
                slanted |= {i.id for i in some if i.pen == pen} | {i.id for i, _ in more}
    # The hatching of one pen, in both directions, is enough for all walls of a plan.
    ends = [np.array(list(d.values())) for d in drawn.values()]
    filled = any(np.hypot(*(e[:, 0] - e[:, 1]).T).sum()
                 >= 2 * np.ptp(e.reshape(-1, 2), axis=0).sum() for e in ends)
    return found | slanted if filled else found


def _dashed_rows(items: list[Item], k: float) -> set[int]:
    """Section and boundary lines drawn stroke by stroke: equal strokes, equal gaps, free ends.

    The strokes are lines or thin boxes. Wall pieces between windows also come in rows, but
    something always stands at their ends.
    """
    strokes, ends = [], []
    for item in items:
        if item.kind != "poly" or item.dashed or len(item.pts) > 5:
            continue
        pts = np.array(item.pts, dtype=float) * k
        if len(pts) >= 4:
            box = Polygon(pts)
            sides = sorted(d for a, b in zip(pts, [*pts[1:], pts[0]]) if (d := math.dist(a, b)))
            if not box.is_valid or not 0 < sides[0] <= 0.12 or sides[-1] < 6 * sides[0] or (
                    box.area < 0.9 * sides[0] * sides[-1]):
                continue
            a, b, c = pts[:3]
            half = (c - b) / 2 if math.dist(a, b) > math.dist(b, c) else (b - a) / 2
            line = (a + half, b + half) if math.dist(a, b) > math.dist(b, c) else (
                b - half, c - half)
        elif len(pts) == 2 and not item.closed:
            line = pts
        else:
            continue
        if 0.3 <= math.dist(*line) <= 4:
            strokes.append(item)
            ends.append(np.array(line))
    if len(strokes) < 5:
        return set()
    at = np.array(ends)
    ways = at[:, 1] - at[:, 0]
    long = np.hypot(*ways.T)
    ways = ways / long[:, None]
    names: dict[str, int] = {}
    pen = np.array([names.setdefault(i.pen, len(names)) for i in strokes])
    tree = STRtree(shapely.points(at.mean(axis=1)))

    def next_to(n: int, far: float, spread: float) -> tuple[int, float] | None:
        """The stroke that carries on from this one about so far ahead."""
        ahead = at[n].mean(axis=0) + ways[n] * far
        best = None
        for m in tree.query(Point(ahead), predicate="dwithin", distance=spread):
            step = at[m].mean(axis=0) - at[n].mean(axis=0)
            along, off = abs(step @ ways[n]), abs(step[0] * ways[n][1] - step[1] * ways[n][0])
            if (m != n and pen[m] == pen[n] and abs(long[m] / long[n] - 1) <= 0.08
                    and off <= 0.02 + 0.02 * along and abs(ways[m] @ ways[n]) >= 0.998
                    and (best is None or along < best[1])):
                best = (int(m), float(along))
        return best if best and best[1] >= 1.1 * long[n] else None

    follows = {n: found for n in range(len(strokes))
               if (found := next_to(n, 1.45 * long[n], 0.4 * long[n]))}
    corners = [(p[0] * k, p[1] * k, i.id) for i in items if i.kind != "text"
               for p in i.outline_points()]
    where = STRtree(shapely.points([c[:2] for c in corners]))
    found: set[int] = set()
    # Strokes may be drawn either way round, so take the links as they lie on the paper.
    near: dict[int, dict[int, float]] = defaultdict(dict)
    for n, (m, step) in follows.items():
        near[n][m] = near[m][n] = step
    for n, links in [(n, [*near[n].values()]) for n in near]:  # one stroke may be cut or missing
        for far in (2 * links[0], -2 * links[0]) if len(links) == 1 else ():
            if (skip := next_to(n, far, 0.12 * links[0])) and skip[0] not in near[n]:
                near[n][skip[0]] = near[skip[0]][n] = links[0]
    seen: set[int] = set()
    for n in range(len(strokes)):
        if n in seen or n not in near:
            continue
        row, todo = [], [n]
        while todo:
            m = todo.pop()
            if m in seen:
                continue
            seen.add(m)
            row.append(m)
            todo += [o for o, step in near[m].items() if o not in seen]
        steps = [s for m in row for s in near[m].values()]
        if len(row) < 5 or max(steps) > 1.12 * min(steps):
            continue
        own = {strokes[m].id for m in row}
        free = [
            not any(corners[c][2] not in own
                    for c in where.query(Point(p), predicate="dwithin", distance=0.03))
            for m in row for p in at[m]
        ]
        if sum(free) >= 0.8 * len(free):
            found |= own
    return found


def _floorboards(items: list[Item], k: float) -> set[int]:
    """A pattern laid over a whole floor: lines of one pen, all on one even row of places.

    Furniture and walls cut such lines into pieces of all lengths, but never move them.
    """
    pens = defaultdict(list)
    for item in items:
        if item.kind == "poly" and len(item.pts) == 2 and not item.filled:
            for a, b in _metres(item, k):
                turn = round(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))) % 180
                away = math.radians(turn)
                place = ((a[1] + b[1]) * math.cos(away) - (a[0] + b[0]) * math.sin(away)) / 2
                pens[item.pen, item.src, turn].append((place, math.dist(a, b), item.id))
    found: set[int] = set()
    slack = 0.006  # a plotter rounds places to a few millimetres
    for rows in pens.values():
        at, long = np.array([r[0] for r in rows]), np.array([r[1] for r in rows])
        places = np.sort(at[long >= 0.4])
        places = places[np.r_[True, np.diff(places) > 0.004]] if len(places) else places
        steps = np.diff(places)
        steps = steps[(steps >= 0.04) & (steps <= 0.35)]
        if len(steps) < 8:
            continue
        near = (np.abs(steps[:, None] - steps[None]) <= slack).sum(axis=1)
        if near.max() < max(8, 0.4 * len(steps)):
            continue
        step = float(np.median(steps[np.abs(steps - steps[near.argmax()]) <= slack]))
        # From the middle of the longest even row outwards, the exact step shows itself.
        even = np.abs(np.diff(places) - step) <= slack
        ends = np.flatnonzero(np.diff(np.r_[0, even, 0]))
        first, last = max(zip(ends[::2], ends[1::2]), key=lambda e: e[1] - e[0])
        start = places[first]
        step = (places[last] - start) / (last - first)
        number = np.round((at - start) / step).astype(int)
        on = np.abs(at - start - number * step) <= 0.03 * step + 0.002
        used = np.unique(number[on & (long >= 0.4)])
        for part in np.split(used, np.flatnonzero(np.diff(used) > 1) + 1):
            if len(part) >= 8:
                found |= {rows[n][2] for n in np.flatnonzero(on & np.isin(number, part))}
    return found


def _field(walls: list[Item], k: float) -> set[int]:
    """A pool or a roof with slanted hatching that was drawn on the layer of the walls."""
    rows = _floorboards(walls, k)
    lines = {}
    for i in walls:
        if i.id in rows:
            (a, b), = _metres(i, k)
            turn = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 90
            if 10 <= turn <= 80:
                lines[i.id] = LineString((a, b))
    if len(lines) < 60:
        return set()
    # A wall that happens to lie on the row has nothing on its other side.
    drawn = np.array(list(lines.values()), dtype=object)
    one, other = STRtree(drawn).query(drawn, predicate="dwithin", distance=0.5)
    full = np.bincount(one[one != other], minlength=len(drawn)) >= 4
    return {i for i, ok in zip(lines, full) if ok} if full.sum() >= 60 else set()


def _repeating(segments: list, owners: list[int]) -> set[int]:
    """Items that belong to evenly spaced parallel lines: tiles, hatching, stair treads."""
    found: set[int] = set()
    ends = np.array(segments, dtype=float).reshape(-1, 2, 2)
    ways = ends[:, 1] - ends[:, 0]
    long = np.hypot(*ways.T)
    for (dx, dy), faces in cad._group_faces(segments):
        members = [f for f in faces if f.end - f.start > 0.05]
        if len(members) < 5:
            continue
        chain_of: list[tuple[int, float, list]] = []
        chains = []
        for i, face in enumerate(members):
            length = face.end - face.start
            best = None
            for j in range(i - 1, max(-1, i - 60), -1):
                other = members[j]
                gap = face.offset - other.offset
                if gap < 0.004:
                    continue
                shared = min(face.end, other.end) - max(face.start, other.start)
                if shared < 0.8 * max(length, other.end - other.start):
                    continue
                best = (j, gap)
                break
            chain = [i]
            if best and best[1] <= 1.3:
                j, gap = best
                _, old_gap, old = chain_of[j]
                chain = [*old, i] if len(old) > 1 and abs(gap / old_gap - 1) < 0.04 else [j, i]
                chain_of.append((i, gap, chain))
            else:
                chain_of.append((i, 0.0, chain))
            chains.append(chain)
        rows = {i for chain in chains if len(chain) >= 5 for i in chain}
        if not rows:
            continue
        keys = sorted((members[i].offset, members[i].start, members[i].end) for i in rows)
        offsets, starts, stops = np.array(keys).T
        same = np.flatnonzero(np.abs(ways[:, 0] * dy - ways[:, 1] * dx) <= 0.02 * long)
        at = ends[same]
        side = -at[:, 0, 0] * dy + at[:, 0, 1] * dx
        along = at.mean(axis=1) @ (dx, dy)
        low = np.searchsorted(offsets, side - 0.006, side="right")
        high = np.searchsorted(offsets, side + 0.006, side="left")
        for n in np.flatnonzero(high > low):
            a, b = low[n], high[n]
            if ((starts[a:b] <= along[n]) & (along[n] <= stops[a:b])).any():
                found.add(owners[same[n]])
    return found


def _outlines(items: list[Item], k: float) -> dict[int, int]:
    """Number the connected outlines: items whose corners meet share a number."""
    points, owner = [], []
    for item in items:
        ends = item.outline_points()
        for x, y in ends if item.kind == "poly" else (ends[0], ends[-1]):
            points.append((x * k, y * k))
            owner.append(item.id)
    parent = {item.id: item.id for item in items}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    if points:
        points = shapely.points(np.array(points, dtype=float))
        for a, b in STRtree(points).query(points, predicate="dwithin", distance=0.002).T:
            parent[root(owner[a])] = root(owner[b])
    return {item.id: root(item.id) for item in items}


def _furniture(items: list[Item], outline: dict[int, int], k: float) -> set[int]:
    """Free-standing closed shapes of furniture size."""
    members: dict[int, list[Item]] = defaultdict(list)
    for item in items:
        members[outline[item.id]].append(item)
    found = set()
    for number, group in members.items():
        points = [(x * k, y * k) for item in group for x, y in item.outline_points()]
        xs, ys = zip(*points)
        sides = sorted((max(xs) - min(xs), max(ys) - min(ys)))
        if sides[0] <= cad.MAX_WALL_THICKNESS or sides[1] > 3.2:
            continue
        lines = [LineString(part) for item in group for part in _metres(item, k)]
        shape = shapely.union_all(list(polygonize(safe.union_all(lines, grid_size=0.001))))
        # Twice the area over the outline is a strip's thickness: a stretch of wall,
        # even an L-shaped corner, comes out thin and a bed or table does not.
        if shape.length and 2 * shape.area / shape.length > cad.MAX_WALL_THICKNESS / 2 + 0.02:
            found.add(number)
    return found


def _coverage(segments: list, owners: list[int], strips: list):
    """For every item: (length lying inside the strips, whole length)."""
    lines = shapely.linestrings(np.array(segments, dtype=float))
    sizes = shapely.length(lines)
    parts = np.array(cad._polygons(shapely.union_all(strips), 0), dtype=object)
    line, part = STRtree(parts).query(lines, predicate="intersects")
    # Most lines lie wholly inside a strip, and a prepared shape sees that at once.
    shapely.prepare(parts)
    got = sizes[line]
    cut = ~shapely.contains(parts[part], lines[line])
    got[cut] = shapely.length(shapely.intersection(lines[line[cut]], parts[part[cut]]))
    inside = np.bincount(line, got, len(lines))
    covered: dict[int, float] = defaultdict(float)
    whole: dict[int, float] = defaultdict(float)
    for owner, size, got in zip(owners, sizes.tolist(), inside.tolist()):
        whole[owner] += size
        covered[owner] += got
    return covered, whole


def _drawings(items: list[Item], k: float) -> list[list[Item]]:
    """The separate drawings on a sheet: linework with half a metre of empty paper around it."""
    items = [i for i in items if i.kind != "text"]
    if not items:
        return []
    paths = [i.outline_points() for i in items]
    ends = np.cumsum([len(q) for q in paths])
    points = np.array(list(itertools.chain.from_iterable(paths)), dtype=float) * k
    low = points.min(axis=0) - 1
    size = points.max(axis=0) + 1 - low
    cell = max(0.1, float(size.max()) / 4000)
    paper = np.zeros((int(size[1] / cell) + 2, int(size[0] / cell) + 2), np.uint8)
    pixels = ((points - low) / cell).astype(np.int32)
    starts = np.r_[0, ends[:-1]]
    for item, start, end in zip(items, starts, ends):
        cv2.polylines(paper, [pixels[start:end]], item.closed, 1)
    reach = max(3, 2 * round(0.25 / cell) + 1)
    count, label, stats, _ = cv2.connectedComponentsWithStats(
        cv2.dilate(paper, np.ones((reach, reach), np.uint8)))
    # Free-standing walls and columns belong to the plan around them. A frame or a plot
    # boundary with whole drawings inside is not such a plan.
    home = list(range(count))
    whole = [0, *(int(w) * int(h) for _, _, w, h, _ in stats[1:].tolist())]
    order = sorted(range(1, count), key=lambda n: -whole[n])
    for place, n in enumerate(order):
        x, y, w, h, _ = stats[n].tolist()
        inside = [
            m for m in order[place + 1:]
            if x <= stats[m][0] and y <= stats[m][1]
            and stats[m][0] + stats[m][2] <= x + w and stats[m][1] + stats[m][3] <= y + h
        ]
        if not inside or max(whole[m] for m in inside) > 0.2 * whole[n]:
            continue
        shape = (label[y:y + h, x:x + w] == n).astype(np.uint8)
        rings, _ = cv2.findContours(shape, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(shape, rings, -1, 1, cv2.FILLED)
        for m in inside:
            mx, my, mw, mh = (int(v) for v in stats[m][:4])
            if shape[my - y + mh // 2, mx - x + mw // 2]:
                home[m] = home[n]
    groups: dict[int, list[Item]] = defaultdict(list)
    for item, (x, y) in zip(items, pixels[starts].tolist()):
        groups[home[label[y, x]]].append(item)
    return list(groups.values())


def _wall_items(
    items: list[Item], k: float, hatch: list[Point] = (), drawings: list[list[Item]] = (),
    titled: Collection[int] = (),
) -> set[int]:
    """The walls of every drawing on the sheet, each judged by its own pens.

    ``titled``: the places of the drawings with the title of a floor. A parking floor has few
    walls, so less is asked of them.
    """
    asked = {i.id for i in items}
    groups = [([i for i in group if i.id in asked], 0.04 if n in titled else 0.1)
              for n, group in enumerate(drawings)]
    found = [(*_walls_of(group, k, hatch), least) for group, least in groups if group]
    best = max((score for score, _, _ in found), default=0)
    return {i for score, walls, least in found if score >= least * best for i in walls}


def _walls_of(
    items: list[Item], k: float, hatch: list[Point] = ()
) -> tuple[float, set[int]]:
    """(score, wall faces) by geometry: long parallel pairs at a thickness the plan repeats.

    ``hatch`` holds the middles of hatching strokes: a strip filled with them is a wall.
    """
    groups: dict[str, list[Item]] = defaultdict(list)
    for item in items:
        if item.kind != "text" and not item.dashed:
            groups[item.pen].append(item)

    def analyse(members: list[Item]):
        outline = _outlines(members, k)
        segments, owners = [], []
        for item in members:
            parts = _metres(item, k)
            segments += parts
            owners += [item.id] * len(parts)
        runs = [
            run
            for run in cad._pair_walls(
                segments, [outline[i] for i in owners], _furniture(members, outline, k)
            )
            if run.thickness >= _MIN_WALL and run.end - run.start >= 0.1
        ]
        if not runs:
            return 0.0, set(), segments, owners
        # Real walls come in one or two thicknesses used all over the plan.
        by_thickness: dict[int, float] = defaultdict(float)
        for run in runs:
            by_thickness[round(run.thickness / 0.01)] += run.end - run.start
        total = sum(by_thickness.values())
        common = {
            t for t in by_thickness
            if sum(by_thickness.get(t + d, 0) for d in (-1, 0, 1)) >= 0.12 * total
        }
        kept = [
            run
            for run in runs
            if round(run.thickness / 0.01) in common
            and (run.end - run.start >= 1.2 * run.thickness)
        ]
        length = sum(run.end - run.start for run in kept)
        paper = sum(math.dist(a, b) for a, b in segments)
        share = min(1.0, 2 * length / paper) if paper else 0
        if not kept:
            return 0.0, set(), segments, owners
        covered, lengths = _coverage(
            segments, owners, [run.footprint.buffer(0.004) for run in kept]
        )
        walls = {i for i, c in covered.items() if c >= 0.55 * lengths[i]}
        # Corners and wall ends: whatever completes an outline that is mostly wall.
        whole: dict[int, float] = defaultdict(float)
        sure: dict[int, float] = defaultdict(float)
        for i, size in lengths.items():
            whole[outline[i]] += size
            sure[outline[i]] += size if i in walls else 0
        walls |= {i for i in lengths if sure[outline[i]] >= 0.6 * whole[outline[i]]}
        return length * share, walls, segments, owners

    results = {pen: analyse(members) for pen, members in groups.items()}
    if not results:
        return 0.0, set()
    solid_walls = {
        item.id for item in items
        if item.filled and item.closed and item.kind == "poly" and _thin_fill(item, k)
    }
    solid_walls |= _pierced(items, k) | _hatched_walls(items, k, hatch)
    best = max(results, key=lambda pen: results[pen][0])
    poured = sum(math.dist(a, b) for i in items if i.id in solid_walls for a, b in _metres(i, k))
    if results[best][0] <= 0:
        return poured / 2, solid_walls
    walls = solid_walls
    for score, found, _, _ in results.values():
        if score >= 0.35 * results[best][0]:
            walls |= found
    # Rooms and building may be outlined with different pens: add a pen to the best one
    # when the two together make clearly more wall than before.
    top, chosen = results[best][0], {best}
    length = {
        pen: sum(d for a, b in r[2] if (d := math.dist(a, b)) >= 0.3) for pen, r in results.items()
    }
    main = sorted(length, key=lambda pen: -length[pen])[:8]
    main = [pen for pen in main if pen == best or length[pen] >= 0.1 * length[best]]
    if best not in main:
        main.append(best)

    # Lettering and symbols of a busy pen only cost time here.
    lines = {
        pen: groups[pen] if len(groups[pen]) < 300 else
        [i for i in groups[pen] if any(math.dist(*s) * k >= 0.1 for s in i.segments())]
        for pen in main
    }

    def joint(pens) -> tuple[float, set[int]]:
        return analyse([i for pen in pens for i in lines[pen]])[:2]

    for pen in main:
        if pen not in chosen:
            score, found = joint(chosen | {pen})
            if score >= 1.15 * top:
                top, chosen = score, chosen | {pen}
                walls |= found
    # Three or more pens may only pair up once all are there: when most of the lines so far
    # have no partner, take all, then drop what does not help.
    drawn = sum(length[pen] for pen in chosen)
    paired = math.sqrt(2 * top / max(drawn, 0.1))  # as the score is paired length times its share
    weak = paired < 0.5 or drawn < 0.25 * length[main[0]]
    if weak and len(main) > 2 and set(main) - chosen:
        pens = set(main)
        score, found = joint(pens)
        for pen in reversed(main):
            if len(pens) > 2:
                less, fewer = joint(pens - {pen})
                if less >= score:
                    score, found, pens = less, fewer, pens - {pen}
        if score >= 1.15 * top:
            top = score
            walls |= found
    return max(top, poured / 2), walls | _other_faces(items, walls, k)


def _other_faces(items: list[Item], walls: set[int], k: float) -> set[int]:
    """Lines of another pen that run along the open side of a wall.

    Approval drawings outline every room with one pen and the building with another, so the
    outer walls have one face of each.
    """
    segments = [s for i in items if i.id in walls for s in _metres(i, k)]
    others = [i for i in items if i.id not in walls and i.kind == "poly" and not i.dashed
              and not i.filled]
    if not segments or not others:
        return set()
    strips = [run.footprint.buffer(0.004) for run in cad._pair_walls(segments)
              if run.thickness >= _MIN_WALL]
    if strips:
        covered, whole = _coverage(segments, list(range(len(segments))), strips)
        segments = [s for n, s in enumerate(segments) if covered[n] < 0.5 * whole[n]]
    free = [s for s in segments if math.dist(*s) >= 0.5]
    if not free:
        return set()
    faces = shapely.linestrings(np.array(free, dtype=float))
    shapes = _shapes(others, k)
    near = STRtree([shapes[i.id] for i in others]).query(
        faces, predicate="dwithin", distance=cad.MAX_WALL_THICKNESS)[1]
    others = [others[n] for n in sorted(set(near.tolist()))]
    parts, owners = [], []
    for item in others:
        found = _metres(item, k)
        parts += found
        owners += [item.id] * len(found)
    if not parts:
        return set()
    tree = STRtree(faces)
    strips = []
    for run in cad._pair_walls(free + [s for s in parts if math.dist(*s) >= 0.5]):
        length = run.end - run.start
        if run.thickness < _MIN_WALL or length < max(0.5, 1.2 * run.thickness):
            continue
        strip = run.footprint.buffer(0.004)
        held = sum(strip.intersection(faces[n]).length for n in tree.query(strip))
        if held >= 0.7 * length:
            strips.append(strip)
    if not strips:
        return set()
    covered, whole = _coverage(parts, owners, strips)
    # A long outline that follows the walls most of the way, not a shelf along one of them.
    return {i for i, size in whole.items() if size >= 2 and covered[i] >= 0.55 * size}


_CORE = re.compile(
    r"lift|elevator|stair|shaft|\bducts?\b|corridor|lobby|passage|foyer|electric|\bmeter\b|"
    r"service|garbage|pump|toilet|\bw\.?c\b|\broom\b|store|pantry", re.I)


def _core_faces(items: list[Item], walls: set[int], k: float) -> set[int]:
    """Lifts, stairs, shafts and corridors outlined in pens of their own.

    On approval drawings every room is a closed outline and a wall is what is left between
    two of them. The core of a tower has another colour for each kind of room.
    """
    names = [Point(x * k, y * k) for i in items if i.kind == "text" and _CORE.search(i.text)
             for x, y in [i.text_center()]]
    if not names or not walls:
        return set()
    tree = STRtree(names)
    rooms: dict[int, list] = {}
    for item in items:
        if (item.kind != "poly" or item.id in walls or item.dashed or item.filled
                or item.layer != OTHER or not 4 <= len(item.pts) <= 60):
            continue
        ring = [(x * k, y * k) for x, y in item.pts]
        if not item.closed and math.dist(ring[0], ring[-1]) > 0.01:
            continue
        shape = Polygon(ring)
        # A rail along the walls of a lift is a closed outline too, but only a strip.
        if shape.is_valid and shape.area >= 0.4 and shape.area >= 0.12 * shape.envelope.area \
                and len(tree.query(shape, predicate="contains")):
            rooms[item.id] = _metres(item, k)
    if len(rooms) < 3:
        return set()
    walled = [s for i in items if i.id in walls for s in _metres(i, k) if math.dist(*s) >= 0.3]
    parts = [s for own in rooms.values() for s in own]
    owners = [n for n, own in rooms.items() for _ in own]
    strips = [run.footprint.buffer(0.004) for run in cad._pair_walls(parts + walled)
              if _MIN_WALL <= run.thickness <= 0.35 and run.end - run.start >= 0.3]
    if not strips:
        return set()
    covered, whole = _coverage(parts, owners, strips)
    return {n for n, size in whole.items() if covered[n] >= 0.4 * size}


def _arrowhead(shape: Polygon) -> bool:
    """A slim triangle with two equal long sides."""
    corners = list(shape.simplify(0.01).exterior.coords)[:-1]
    if len(corners) != 3 or shape.length > 2.2:
        return False
    short, a, b = sorted(math.dist(p, q) for p, q in zip(corners, corners[1:] + corners[:1]))
    return b - a <= 0.005 * b and a >= 2 * short


def _thin_fill(item: Item, k: float) -> bool:
    """A solid-filled strip as thick as a wall and clearly longer than it is thick."""
    shape = Polygon([(x * k, y * k) for x, y in item.pts])
    if not shape.length or _arrowhead(shape):
        return False
    thickness = 2 * shape.area / shape.length
    return _MIN_WALL / 2 < thickness and shape.length / 2 > 0.3 + 3 * thickness and (
        _MIN_WALL * 0.6 < thickness < cad.MAX_WALL_THICKNESS
    )


def _pierced(items: list[Item], k: float) -> set[int]:
    """One solid shape for all the walls, with the rooms cut out of it."""
    fills: dict[str, list] = defaultdict(list)
    cuts: dict[str, list] = defaultdict(list)
    for item in items:
        if item.filled and item.closed and item.kind == "poly" and len(item.pts) >= 4:
            shape = Polygon([(x * k, y * k) for x, y in item.pts])
            if shape.is_valid and shape.area > 0.5:
                hole = item.fill.endswith(HOLE)
                (cuts if hole else fills)[item.fill.removesuffix(HOLE)].append((item.id, shape))
    out: set[int] = set()
    for fill, rooms in cuts.items():
        tree = STRtree([s for _, s in rooms])
        for number, outline in fills[fill]:
            inner = [rooms[n] for n in tree.query(outline, predicate="contains").tolist()]
            if len(inner) < 2:
                continue
            solid = outline.difference(safe.union_all([s for _, s in inner], 0.001))
            if solid.length and _MIN_WALL < 2 * solid.area / solid.length < 0.6:
                out |= {number, *(n for n, _ in inner)}
    return out


def _hatched_walls(items: list[Item], k: float, hatch: list[Point]) -> set[int]:
    if len(hatch) < 12:
        return set()
    faces = [i for i in items if i.kind == "poly" and not i.dashed]
    segments, owners = [], []
    for item in faces:
        parts = _metres(item, k)
        segments += parts
        owners += [item.id] * len(parts)
    if not segments:
        return set()
    tree = STRtree(hatch)
    near = tree.query(shapely.linestrings(np.array(segments, dtype=float)),
                      predicate="dwithin", distance=0.3)[0]
    keep = sorted(set(near.tolist()))
    segments, owners = [segments[i] for i in keep], [owners[i] for i in keep]
    if not segments:
        return set()
    strips = []
    for run in cad._pair_walls(segments):
        length = run.end - run.start
        if run.thickness < _MIN_WALL or length < 0.05:
            continue
        inside = tree.query(run.footprint, predicate="contains")
        along = sorted(run.along(hatch[i].coords[0]) for i in inside)
        if not along:
            continue
        stops = [run.start, *along, run.end]
        if max(b - a for a, b in zip(stops, stops[1:])) <= max(0.35, 2.5 * run.thickness):
            strips.append(run.footprint.buffer(0.006))
    if not strips:
        return set()
    covered, whole = _coverage(segments, owners, strips)
    return {i for i, size in whole.items() if size and covered[i] >= 0.6 * size}


def _solid(items: list[Item], k: float):
    segments = [s for item in items if item.layer == WALL for s in _metres(item, k)]
    if not segments:
        return [], None
    runs = cad._pair_walls(segments, halves=True)
    if not runs:
        return [], None
    solid = cad._fill_junctions(segments, runs, (
        _metres(item, k) for item in items if item.layer == WALL and item.closed))
    return runs, cad.with_cast(solid, [
        Polygon([(x * k, y * k) for x, y in item.pts]) for item in items if is_cast(item)])


def is_cast(item: Item) -> bool:
    """Drawn solid on the layer of the walls: concrete, however thick."""
    return (item.layer == WALL and item.kind == "poly" and item.filled and len(item.pts) >= 4
            and bool(item.fill) and not item.fill.startswith("1.00"))


def _partitions(items: list[Item], solid, k: float) -> list[Item]:
    """Thin partitions: two lines side by side from a wall to the frame of a door.

    They are often drawn with the furniture. The door has to stand in line with them.
    """
    doors = [i for i in items if i.layer == DOOR and i.kind == "poly" and len(i.pts) > 1]
    lines = [i for i in items if i.layer == OTHER and i.kind == "poly" and not i.dashed
             and not i.filled and not i.outline]
    segments = np.array([s for i in lines for s in _metres(i, k)
                         if 0.5 <= math.dist(*s) <= 12], dtype=float)
    if not doors or not len(segments):
        return []
    symbols = [MultiLineString(_metres(i, k)) for i in doors]
    tree = STRtree(symbols)
    ends = [shapely.points(segments[:, n]) for n in (0, 1)]
    at_wall = [shapely.dwithin(solid, p, 0.03) for p in ends]
    at_door = [np.isin(np.arange(len(p)), tree.query(p, predicate="dwithin", distance=0.03)[0])
               for p in ends]
    sides = [(a, b) for (a, b), w0, w1, d0, d1 in zip(segments.tolist(), *at_wall, *at_door)
             if w0 and d1 and not d0]
    sides += [(b, a) for (a, b), w0, w1, d0, d1 in zip(segments.tolist(), *at_wall, *at_door)
              if w1 and d0 and not d1]
    out: list[Item] = []
    built = solid
    for n, (a, b) in enumerate(sides):  # each runs from the wall to the door
        size = math.dist(a, b)
        dx, dy = (b[0] - a[0]) / size, (b[1] - a[1]) / size
        for p, q in sides[n + 1:]:
            low, high = ((r[1] - a[1]) * dx - (r[0] - a[0]) * dy for r in (p, q))
            if abs(low - high) > 0.005 or not 0.05 <= abs(low) <= 0.16 or (
                    math.dist(a, p) > 0.2 or math.dist(b, q) > 0.2):
                continue
            band = Polygon([a, b, q, p])
            far = [(r[0] + 1.6 * dx, r[1] + 1.6 * dy) for r in (b, q)]
            zone = Polygon([b, far[0], far[1], q]).buffer(0.05)
            along = [(x - b[0]) * dx + (y - b[1]) * dy
                     for i in tree.query(zone, predicate="covers")
                     for x, y in shapely.get_coordinates(symbols[i]).tolist()]
            if not along or max(along) < 0.5 or min(along) > 0.1 or (
                    built.intersection(band).area > 0.1 * band.area):
                continue
            built = built.union(band)
            out.append(Item(max(i.id for i in items) + len(out) + 1, "poly",
                            [(x / k, y / k) for x, y in (a, b, q, p)], closed=True,
                            pen=next(i.pen for i in items if i.layer == WALL), layer=WALL,
                            sure=False, src=next(i.src for i in items if i.layer == WALL)))
    return out


_OPEN_AIR = re.compile(r"balcon|terrace|verand|porch|patio|garden|yard|sit.?out|court", re.I)


def _cut_walls(items: list[Item], strokes: set[int], solid, k: float) -> list[Item]:
    """Hatched walls with one side open, as where a drawing stops at the neighbour's half.

    The hatching itself then ends in a straight line, and that is the other side of the wall.
    """
    hatch = [LineString(_metres(i, k)[0]) for i in items if i.id in strokes]
    if len(hatch) < 60:
        return []
    drawn = [LineString(s) for i in items if i.kind == "poly" and i.id not in strokes
             and not i.dashed and i.layer in (WALL, OTHER) for s in _metres(i, k)]
    if not drawn:
        return []
    # Only where the other walls carry this hatching too: a ramp or duct may be hatched as well.
    inside = shapely.dwithin(solid, [line.centroid for line in hatch], 0.02).mean()
    if inside < 0.5:
        return []
    ends = shapely.points([p for line in hatch for p in line.coords])
    met = STRtree(drawn).query(ends, predicate="dwithin", distance=0.02)[0]
    free = shapely.get_coordinates(np.delete(ends, np.unique(met)))
    edges = []
    for axis in (0, 1):
        rows: dict[int, list] = defaultdict(list)
        for point in free:
            rows[round(point[axis] / 0.02)].append(point)
        for place, points in rows.items():
            points = points + rows.get(place + 1, [])
            along = sorted(p[1 - axis] for p in points)
            start = 0
            for n in range(1, len(along) + 1):
                if n < len(along) and along[n] - along[n - 1] <= 0.4:
                    continue
                if n - start >= 12 and along[n - 1] - along[start] >= 1.5:
                    at = float(np.median([p[axis] for p in points]))
                    a, b = along[start] - 0.4, along[n - 1] + 0.4
                    edges.append(LineString([(at, a), (at, b)] if axis == 0
                                            else [(a, at), (b, at)]))
                start = n
    if not edges:
        return []
    ends_of = shapely.union_all(edges).buffer(0.01)
    covered = safe.union_all([line.buffer(0.12) for line in hatch], 0.001)
    out, number = [], max(i.id for i in items)
    pen = Counter(i.pen for i in items if i.layer == WALL).most_common(1)
    for face in polygonize(safe.union_all([*drawn, *edges], grid_size=0.001)):
        if face.area < 0.1 or face.exterior.intersection(ends_of).length < 0.5 or (
                face.intersection(covered).area < 0.85 * face.area):
            continue
        number += 1
        shape = face.simplify(0.002).exterior.coords[:-1]
        out.append(Item(number, "poly", [(x / k, y / k) for x, y in shape], closed=True,
                        pen=pen[0][0] if pen else "", layer=WALL, sure=False))
    return out


def _party_walls(items: list[Item], runs: list, solid, k: float) -> list[Item]:
    """Outer walls of which only the inner face is drawn, because a neighbour owns the rest.

    The lines of such a wall close a named room, are drawn with a pen of the walls, and have
    nothing but empty paper behind them. The wall gets the usual thickness, on the outside.
    """
    pens: dict[str, float] = defaultdict(float)
    thick: dict[int, float] = defaultdict(float)
    for item in items:
        if item.layer == WALL:
            pens[item.pen] += sum(math.dist(a, b) for a, b in _metres(item, k))
    for run in runs:
        if 0.15 <= run.thickness <= 0.45:
            thick[round(run.thickness, 2)] += run.end - run.start
    names = [Point(x * k, y * k) for i in items if i.kind == "text" and is_room(i.text)
             for x, y in [i.text_center()]]
    envelope = solid.envelope
    names = [at for at in names if envelope.contains(at)]
    open_air = [Point(x * k, y * k) for i in items if i.kind == "text" and _OPEN_AIR.search(i.text)
                for x, y in [i.text_center()]]
    if not thick or len(names) < 2:
        return []
    wide = max(thick, key=lambda t: (thick[t], t))
    most = max(pens.values())
    own = {pen for pen, size in pens.items() if size >= 0.2 * most}
    labels = STRtree(names)
    outside = STRtree(open_air)

    def rooms_of(shape):
        found = []
        waiting = np.ones(len(names), dtype=bool)
        for gap in (0.1, 0.5, 1.0, 1.3):
            left = labels.geometries[waiting].tolist()
            for hole in cad.rooms_within(shape, gap, left):
                if not 1.0 <= hole.area <= 200:
                    continue
                here = labels.query(hole, predicate="contains")
                if not waiting[here].any() or len(outside.query(hole, predicate="contains")):
                    continue
                # A frame round the drawing reaches far past the walls; a side wall does not.
                # If all four extremes touch a wall, the envelope already spans the room.
                xy = shapely.get_coordinates(hole.exterior)
                tips = xy[np.r_[xy.argmin(axis=0), xy.argmax(axis=0)]]
                if not shapely.intersects_xy(real, *tips.T).all():
                    near = hole.buffer(0.3).intersection(real).envelope.buffer(0.4)
                    if hole.difference(near).area > 0.1 * hole.area:
                        continue
                waiting[here] = False
                found.append(hole)
        return found, len(names) - int(waiting.sum())

    closers = [MultiLineString(_metres(i, k)).buffer(0.004) for i in items
               if i.kind == "poly" and i.layer in (DOOR, WINDOW)]
    real = solid.buffer(0.05)
    solid_only, solid = solid, shapely.union_all([solid, *closers])
    before = rooms_of(solid)[1]
    if before == len(names):
        return []
    # Only an unclosed room needs a second pass with individual pen strokes.
    single = []
    for item in items:
        if item.kind == "poly" and not item.dashed and item.layer in (WALL, OTHER) and (
                item.pen in own):
            parts = _metres(item, k)
            if sum(math.dist(*s) for s in parts) >= 0.15:
                single.extend(s for s in parts if math.dist(*s) >= 0.05)
    if not single:
        return []
    reach = shapely.box(*solid.bounds).buffer(1)
    single = shapely.linestrings(single)
    single = single[shapely.intersects(reach, single)]
    thin = shapely.union_all(shapely.buffer(single, 0.004, cap_style="square"))
    rooms, closed = rooms_of(shapely.union_all([solid, thin]))
    if closed <= before:
        return []
    inside = shapely.union_all(rooms).buffer(0.01, join_style="mitre")
    # The whole house, without gaps and holes: beside a bed or a cupboard is not outside.
    built = shapely.union_all([inside, solid]).buffer(0.65, join_style="mitre")
    built = shapely.union_all([Polygon(p.exterior) for p in cad._polygons(built)]).buffer(
        -0.65, join_style="mitre")
    solid = solid_only
    # Only the edges without a wall, that follow a drawn line, with nothing built behind them.
    edges = [LineString(pair) for part in cad._polygons(inside)
             for pair in zip(part.exterior.coords, list(part.exterior.coords)[1:])]
    lines = thin.buffer(0.03)
    shapely.prepare([real, lines])
    if edges:  # most lie in a wall, and many are not drawn at all: that is quick to tell
        some = np.array(edges, dtype=object)
        edges = some[~shapely.covers(real, some) & shapely.intersects(lines, some)].tolist()
    pieces, total = [], 0.0
    parts = STRtree(shapely.get_parts(lines))
    for edge in edges:
        free = edge.difference(real)
        if free.length < 0.1 or shapely.length(shapely.intersection(
                free, parts.geometries.take(parts.query(free)))).sum() < 0.8 * free.length:
            continue
        behind = free.buffer(1.0, cap_style="flat").difference(
            free.buffer(0.05, cap_style="flat")).difference(inside)
        if behind.intersection(built).area > 0.25 * behind.area:
            continue
        total += free.length
        pieces.append(free.buffer(wide + 0.01, cap_style="square", join_style="mitre"))
    if total < 2:
        return []
    ring = inside.buffer(wide, join_style="mitre").difference(inside)
    ring = safe.difference(ring.intersection(safe.union_all(pieces, 0.001)), solid, 0.001)
    out = []
    number = max(i.id for i in items)
    for part in cad._polygons(ring.buffer(-0.02).buffer(0.02, join_style="mitre"), 0.05):
        number += 1
        shape = part.simplify(0.002).exterior.coords[:-1]
        out.append(Item(number, "poly", [(x / k, y / k) for x, y in shape], closed=True,
                        pen=max(pens, key=pens.get), layer=WALL, sure=False,
                        src=next(i.src for i in items if i.layer == WALL)))
    return out


def _is_leaf(item: Item, k: float, arc_center, arc_ends, radius: float) -> bool:
    """A door leaf: about as long as the swing, starting at the hinge."""
    if item.kind != "poly" or item.dashed or len(item.pts) > 6:
        return False
    points = [Point(x * k, y * k) for x, y in item.pts]
    size = max((p.distance(q) for p in points for q in points), default=0)
    if not 0.85 * radius <= size <= 1.12 * radius:
        return False
    shape = LineString(points)
    near_hinge = shape.distance(arc_center) < 0.08
    return near_hinge and any(shape.distance(end) < 0.08 for end in arc_ends)


def _door_swings(items: list[Item], k: float) -> None:
    """A quarter arc with a leaf at its hinge is a door whatever pen it is drawn with."""
    lines = [item for item in items if item.kind == "poly" and item.layer == OTHER]
    if not any(i.kind == "arc" and i.layer == OTHER and 0.45 <= i.r * k <= 1.4 for i in items):
        return
    shapes = list(_shapes(lines, k).values())
    tree = STRtree(shapes)
    for item in items:
        if item.kind != "arc" or item.layer != OTHER or not 0.45 <= item.r * k <= 1.4:
            continue
        if not 35 <= (item.a1 - item.a0) % 360 <= 185:
            continue
        points = item.outline_points()
        hinge = Point(item.c[0] * k, item.c[1] * k)
        tips = [Point(p[0] * k, p[1] * k) for p in (points[0], points[-1])]
        leaves = [
            lines[i]
            for i in tree.query(hinge, predicate="dwithin", distance=0.08)
            if _is_leaf(lines[i], k, hinge, tips, item.r * k)
        ]
        # The closed side of the swing can coincide with a wall line, so with several
        # candidates keep only those that do not carry on from other linework.
        if len(leaves) > 1:
            free = [leaf for leaf in leaves if _loose_end(leaf, shapes, tree, lines, hinge, k)]
            leaves = free or leaves[:1]
        if leaves:
            item.layer = DOOR
            for leaf in leaves:
                leaf.layer = DOOR


def _loose_end(leaf: Item, shapes, tree, lines, hinge: Point, k: float) -> bool:
    points = [Point(x * k, y * k) for x, y in leaf.pts]
    far = max(points, key=hinge.distance)
    touching = tree.query(far, predicate="dwithin", distance=0.003)
    return all(lines[i] is leaf for i in touching)


def _between_walls(items: list[Item], solid, gaps, strips, k: float) -> None:
    """Glass as wide as a room: a few lines side by side, from wall to wall.

    No wall ends there, so there is no gap in a wall to find; drawings with solid black
    walls show balcony windows and lift doors this way.
    """
    near = solid.buffer(0.02)
    shapely.prepare(near)
    groups: dict[tuple, list] = defaultdict(list)
    for item in items:
        if item.kind != "poly" or item.layer != OTHER or item.dashed or item.filled or (
            len(item.pts) != 2
        ):
            continue
        a, b = sorted((x * k, y * k) for x, y in item.pts)
        if 0.6 <= math.dist(a, b) <= 8 and near.contains(Point(a)) and near.contains(Point(b)):
            line = LineString([a, b])
            if near.intersection(line).length <= 0.1 + 0.1 * line.length:
                angle = round(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])))
                groups[item.pen, item.src, angle % 180].append((a, b, item))
    found = []
    for (_, _, angle), lines in groups.items():
        dx, dy = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        rows = sorted(lines, key=lambda r: (r[0][1] * dx - r[0][0] * dy))
        chains: list[list] = []
        for row in rows:
            offset = row[0][1] * dx - row[0][0] * dy
            ends = sorted(p[0] * dx + p[1] * dy for p in row[:2])
            home = next((c for c in chains if offset - c[-1][0] <= 0.35 and all(
                abs(e - f) <= 0.05 for e, f in zip(ends, c[-1][1]))), None)
            if home is None:
                chains.append(home := [])
            home.append((offset, ends, row[2]))
        for chain in chains:
            # More lines than a window has, or further apart, are stairs or boards.
            if 2 <= len(chain) <= 5 and 0.05 <= chain[-1][0] - chain[0][0] <= 0.4:
                (o0, (t0, t1), _), o1 = chain[0], chain[-1][0]
                found.append((Polygon([
                    (t * dx - o * dy, t * dy + o * dx)
                    for t, o in ((t0, o0), (t1, o0), (t1, o1), (t0, o1))
                ]), [r[2] for r in chain]))
    if not found:
        return
    lifts = [Point(x * k, y * k) for i in items if i.kind == "text"
             and re.search(r"\b(lift|elevator)\b", i.text, re.I) for x, y in [i.text_center()]]
    closed = safe.union_all(
        [solid, *(s for s, g in zip(strips, gaps) if g.end - g.start <= 4),
         *(f[0] for f in found)], grid_size=0.001).buffer(0.01)
    edge = shapely.union_all([p.exterior for p in cad._polygons(closed, 0)])
    for zone, lines in found:
        lift = any(zone.distance(p) <= 1.5 for p in lifts)
        if lift or edge.intersection(zone.buffer(0.02)).length >= 0.5 * zone.length / 2:
            for item in lines:
                item.layer = DOOR if lift else WINDOW


def _glazing(items: list[Item], k: float) -> None:
    """Find windows inside walls: glass lines between two faces, closed by jambs."""
    pool = [
        item for item in items
        if item.kind == "poly" and item.layer == OTHER and not item.dashed
    ]
    segments = [s for item in pool for s in _metres(item, k)]
    if not segments:
        return
    shapes = [MultiLineString(_metres(item, k)) for item in pool]
    tree = STRtree(shapes)
    ends = np.array(segments, dtype=float)
    piece_tree = STRtree(shapely.linestrings(ends))
    known: dict[tuple, bool] = {}

    def drawn(points) -> bool:
        """Is there linework all along this line?"""
        (ax, ay), (bx, by) = points
        key = tuple(round(v, 4) for v in (*min(points), *max(points)))
        if key not in known:
            size = math.dist(*points)
            near = piece_tree.query(LineString(points), predicate="dwithin", distance=0.004)
            spans = []
            if len(near) and size:
                ux, uy = (bx - ax) / size, (by - ay) / size
                dx, dy = ends[near, :, 0] - ax, ends[near, :, 1] - ay
                for (t0, t1), (o0, o1) in zip(
                    (dx * ux + dy * uy).tolist(), (dy * ux - dx * uy).tolist()
                ):  # only the part of each piece that runs within 6 mm of this line
                    low, high = 0.0, 1.0
                    if o0 != o1:
                        cuts = sorted(((-0.006 - o0) / (o1 - o0), (0.006 - o0) / (o1 - o0)))
                        low, high = max(low, cuts[0]), min(high, cuts[1])
                    if low <= high:
                        part = sorted((t0 + (t1 - t0) * low, t0 + (t1 - t0) * high))
                        spans.append((max(0.0, part[0] - 0.006), min(size, part[1] + 0.006)))
            covered = upto = 0.0
            for low, high in sorted(spans):
                covered += max(0.0, high - max(low, upto))
                upto = max(upto, high)
            known[key] = bool(size) and covered >= 0.9 * size
        return known[key]

    zones = []
    for direction, faces in cad._group_faces(segments):
        for i, glass in enumerate(faces):
            if not 0.35 <= glass.end - glass.start <= 4:
                continue
            around = [
                f for f in faces[max(0, i - 40) : i + 40]
                if f.start <= glass.start + 0.01 and f.end >= glass.end - 0.01
            ]
            below = [f for f in around if 0.015 < glass.offset - f.offset < 0.4]
            above = [f for f in around if 0.015 < f.offset - glass.offset < 0.4]
            best = None
            for a in below:
                for b in above:
                    thick = b.offset - a.offset
                    if not _MIN_WALL <= thick <= cad.THICKEST_WALL:
                        continue
                    if best and thick <= best.thickness:
                        continue
                    zone = cad._WallRun(direction, a.offset, b.offset, glass.start, glass.end)
                    goes_on = (
                        a.start <= glass.start - 0.05 and b.start <= glass.start - 0.05,
                        a.end >= glass.end + 0.05 and b.end >= glass.end + 0.05,
                    )
                    if not any(goes_on):
                        continue
                    corners = list(zone.footprint.exterior.coords)
                    if drawn(corners[1:3]) and drawn(corners[3:5]):
                        best = zone
            if best:
                zones.append(best)
    for zone in zones:
        length = zone.end - zone.start
        for i in tree.query(zone.footprint.buffer(0.006), predicate="contains"):
            t = [zone.along((x * k, y * k)) for x, y in pool[i].pts]
            if max(t) - min(t) >= 0.7 * length:
                pool[i].layer = WINDOW


def _dimension_parts(items: list[Item], used: set[int]) -> None:
    """Extension lines and ticks: free-standing strokes crossing a proven dimension line."""
    lines = [i for i in items if i.kind == "poly" and len(i.pts) == 2]
    chains = [LineString(i.pts) for i in lines if i.id in used]
    if not chains:
        return
    heights = sorted(i.h for i in items if i.kind == "text" and i.layer == DIMS)
    reach = 3.5 * heights[len(heights) // 2]
    tree = STRtree(chains)
    ends: dict[tuple, int] = defaultdict(int)
    for item in items:
        if item.kind == "poly":
            for p in item.pts:
                ends[(round(p[0], 1), round(p[1], 1))] += 1
    parts: dict[str, list[Item]] = defaultdict(list)
    drawn = Counter(i.pen for i in lines if i.layer == OTHER)
    for item in lines:
        if item.layer != OTHER:
            continue
        line = LineString(item.pts)
        if any(ends[(round(p[0], 1), round(p[1], 1))] > 1 for p in item.pts):
            continue
        for i in tree.query(line, predicate="dwithin", distance=0.05 * reach):
            if min(Point(p).distance(chains[i]) for p in item.pts) <= reach:
                parts[item.pen].append(item)
                break
    # A size written on a stair crosses its steps, but those are drawn with another pen.
    pens = Counter(i.pen for i in lines if i.id in used)
    for pen, members in parts.items():
        if pens[pen] >= 0.05 * len(chains) or len(members) >= 0.5 * drawn[pen]:
            for item in members:
                item.layer = DIMS


def _filled_walls(items: list[Item], named: dict, page, k: float) -> set[int]:
    """Solid fills that the lines on the wall layer go round: those are the walls.

    Such a layer often holds more than walls, for example beams above as dashes or sizes.
    Without this they would be built. When much of the other lines make walls too (old walls
    without a fill beside new ones, say) nothing is found, and all of the layer counts.
    """
    lines = [i for i in items if named[i.src] == WALL and i.kind == "poly" and not i.filled]
    if not lines:
        return set()
    groups = [members for members in poured._strips(items, page).values()
              if not poured._columns([s for _, s in members])]
    if not groups:
        return set()
    drawn = [s for i in lines for s in _metres(i, k) if s[0] != s[1]]
    if not drawn:
        return set()
    drawn = MultiLineString(drawn)
    near = None
    corners = [(x / k, y / k) for x, y in drawn.envelope.exterior.coords]
    for members in groups:
        ids = poured._walls(members, 1000 * k, corners)
        shapes = [affinity.scale(s, k, k, origin=(0, 0)) for found, s in members
                  if found[0].id in ids]
        if not shapes:
            continue
        solid = shapely.union_all(shapes)
        edge = solid.boundary
        if edge.length < 10:
            continue
        if near is None:
            near = drawn.buffer(0.005)
        if edge.intersection(near).length < 0.8 * edge.length:
            continue
        rest = shapely.get_parts(drawn.difference(solid.buffer(0.01)))
        others = [tuple(line.coords) for line in rest if line.length >= 0.3]
        beside = sum(r.end - r.start for r in cad._pair_walls(others) if r.thickness >= _MIN_WALL)
        if beside < 0.1 * edge.length:  # a wall has two sides: a fifth of the walls
            return ids
    return set()


def classify(
    items: list[Item], mm_per_unit: float, dimension_ids: set[int],
    page: tuple[float, float] | None = None, bare: float | None = None,
    marks: bool = False, filled: Collection[int] = (),
) -> tuple[list[dict], list[dict]]:
    """Assign ``item.layer`` in place.

    ``marks``: sizes on this plan carry units, so a plain 3068 is a door mark.
    ``filled``: the solid walls, when the room sizes have already proven them.
    Returns the things a person should look at, and the separate plans on the sheet.
    """
    k = mm_per_unit / 1000
    named = {name: _named_layer(name) for name in {item.src for item in items}}
    has_walls = any(
        named[item.src] == WALL and item.kind != "text" for item in items
    )
    if has_walls and not filled:
        filled = _filled_walls(items, named, page, k)
    frames = _frames(items, page)
    both: set[int] = set()
    loose: list[Item] = []
    for item in items:
        item.sure = True
        if item.kind == "text":
            is_size = item.layer == DIMS or named[item.src] == DIMS or (
                parse_length(item.text, bare) and not (marks and item.text.isdigit())
            )
            item.layer = DIMS if is_size else TEXT
            continue
        layer = named[item.src]
        if item.id in filled:
            item.layer = WALL
        elif filled and layer == WALL and (not item.filled or item.fill.startswith("1.00")):
            item.layer = OTHER  # on this drawing a wall is solid; pots and tables are not
            loose.append(item)
        elif item.id in frames:
            item.layer = OTHER
        elif layer == _OPENINGS:
            item.layer = OTHER
            both.add(item.id)
            loose.append(item)
        elif layer and not (layer in (DOOR, WINDOW) and item.id in dimension_ids
                            and item.kind == "poly" and len(item.pts) == 2):
            item.layer = layer  # a proven size line stays one, whatever layer it was drawn on
        elif item.id in dimension_ids and item.kind == "poly" and len(item.pts) == 2:
            item.layer = DIMS
        else:
            item.layer = OTHER
            loose.append(item)
    if not filled:
        field = _field([i for i in items if i.layer == WALL], k)
        for item in items:
            if item.id in field:
                item.layer = PATTERN
    _dimension_parts(items, dimension_ids)
    _door_swings(items, k)
    loose = [item for item in loose if item.layer == OTHER]
    land = _land_lines(loose, [i for i in items if i.kind == "text"], k)
    strokes = _hatching([i for i in loose if i.id not in both], k)
    hatch = []
    for item in loose:
        if item.id in strokes:
            item.layer = PATTERN
            (ax, ay), (bx, by) = item.pts
            hatch.append(Point((ax + bx) / 2 * k, (ay + by) / 2 * k))
    loose = [item for item in loose if item.layer == OTHER]
    if not has_walls:
        rows = _dashed_rows(loose, k) | _floorboards(loose, k)
        for item in loose:
            if item.id in rows:
                item.layer = PATTERN
        loose = [item for item in loose if item.layer == OTHER]
    drawings = _drawings([i for i in items if i.id not in frames], k)
    _, under = _captions(items, drawings, k)
    # Sections and elevations beside a titled floor plan need no search for walls.
    plans = [g for n, g in enumerate(drawings) if not under.get(n) or any(t[1] for t in under[n])]
    if not any(t[1] for found in under.values() for t in found):
        plans = drawings
    floors = {n for n, g in enumerate(plans) if any(
        g is drawings[m] and any(t[1] for t in found) for m, found in under.items())}
    if filled:
        has_walls = True
    elif has_walls:
        # Wall layers may hold only part of the walls (new ones, say) with the rest on 0.
        size = _run_length([i for i in items if i.layer == WALL], k)
        extra = _wall_items([i for i in loose if i.id not in both], k, hatch, plans, floors)
        has_walls = _run_length([i for i in loose if i.id in extra], k) < 0.5 * size
    if not has_walls:
        _glazing([i for group in plans for i in group], k)
    loose = [item for item in loose if item.layer == OTHER]

    segments, owners = [], []
    for item in loose:
        if item.kind == "poly":
            parts = _metres(item, k)
            segments += parts
            owners += [item.id] * len(parts)
    repeating = _repeating(segments, owners)
    for item in loose:
        if item.id in repeating:
            item.layer = PATTERN
    loose = [item for item in loose if item.layer == OTHER]

    if not has_walls:
        lines = [i for i in loose if i.id not in both]
        walls = _wall_items(lines, k, hatch, plans, floors)
        edge = shapely.union_all([LineString(s) for i in items if i.id in land
                                  for s in _metres(i, k)])
        if any(edge.distance(LineString(s)) < 0.5 for i in lines if i.id in walls - land
               for s in _metres(i, k)):
            # A wall beside the edge of the land has two faces of its own.
            alone = _wall_items([i for i in lines if i.id not in land], k, hatch, plans, floors)
            walls = {i.id for i in lines if i.id in walls and (i.id in alone or all(
                edge.distance(LineString(s)) >= 0.5 for s in _metres(i, k)))}
        walls -= land
        walls |= _core_faces(items, walls, k)
        for item in loose:
            if item.id in walls:
                item.layer = WALL

    if not any(i.layer == WALL for i in items):
        for item in _under_openings(items, loose, k):
            item.layer = WALL
    runs, solid = _solid(items, k)
    issues: list[dict] = []
    if solid is None or solid.is_empty:
        return [_issue("no_walls", "No walls were recognised. Select the wall lines and set "
                       "their layer to Walls.", [])], []

    if _tagged_doors(items, solid, k):
        runs, solid = _solid(items, k)

    if not filled and (ticked := _ticked_openings(items, runs, solid, k)):
        items += ticked
        runs, solid = _solid(items, k)

    if not filled and (cast := _concrete(items, solid, k)):
        for item in cast:
            item.layer = WALL
        runs, solid = _solid(items, k)

    if thin := _partitions(items, solid, k):
        items += thin
        runs, solid = _solid(items, k)

    # Wall ends (jambs): short lines lying on the wall outline.
    if not has_walls:
        edge = solid.boundary.buffer(0.006)
        ends = [
            item for item in loose
            if item.layer == OTHER and item.kind == "poly" and not item.closed
            and sum(math.dist(a, b) for a, b in _metres(item, k)) <= 0.45
            and edge.contains(MultiLineString(_metres(item, k)))
        ]
        for item in ends:
            item.layer = WALL
        if ends:
            runs, solid = _solid(items, k)
    if not filled and (cut := _cut_walls(items, strokes, solid, k)):
        items += cut
        runs, solid = _solid(items, k)
    if not filled and (party := _party_walls(items, runs, solid, k)):
        items += party
        runs, solid = _solid(items, k)
        issues.append(_issue(
            "party", "Only the inner face of an outer wall is drawn, as on a wall shared with "
            "a neighbour. It is made as thick as the other outer walls. Check it.",
            [p for i in party for p in i.pts], [i.id for i in party]))

    rest = [item for item in loose if item.layer == OTHER]
    shapes = _shapes(rest, k)
    tree_items = [item for item in rest if not shapes[item.id].is_empty]
    tree = STRtree([shapes[item.id] for item in tree_items])
    near_wall = solid.buffer(0.12)
    shapely.prepare(near_wall)

    for item in rest:
        if item.kind != "arc" or not 0.45 <= item.r * k <= 1.4:
            continue
        if not 35 <= (item.a1 - item.a0) % 360 <= 185:
            continue
        points = item.outline_points()
        hinge = Point(item.c[0] * k, item.c[1] * k)
        tips = [Point(p[0] * k, p[1] * k) for p in (points[0], points[-1])]
        if not near_wall.contains(hinge) or not any(near_wall.contains(p) for p in tips):
            continue
        leaves = [
            tree_items[i]
            for i in tree.query(shapes[item.id].buffer(0.1), predicate="intersects")
            if _is_leaf(tree_items[i], k, hinge, tips, item.r * k)
        ]
        item.layer = DOOR
        item.sure = bool(leaves)
        for leaf in leaves:
            leaf.layer = DOOR

    gaps = cad._find_gaps(runs, solid)
    strips = [gap.run.strip(gap.start, gap.end) for gap in gaps]
    doors = [shapes[item.id] for item in rest if item.layer == DOOR]
    door_tree = STRtree(doors)

    def candidates(zone: Polygon):
        for i in tree.query(zone, predicate="contains"):
            if tree_items[i].layer == OTHER:
                yield tree_items[i]

    if filled:
        _between_walls(items, solid, gaps, strips, k)
    outside = _outside(solid, gaps, strips)
    for gap, strip in zip(gaps, strips):
        width = gap.end - gap.start
        if width > 4 or len(door_tree.query(strip, predicate="dwithin", distance=0.02)):
            # A swing beside a gap means it is that door's opening, unless the swing only
            # touches it from a neighbouring opening.
            touching = door_tree.query(strip.buffer(0.02), predicate="intersects")
            if width > 4 or any(
                doors[i].intersection(strip.buffer(0.05)).length > 0.02 for i in touching
            ):
                continue
        inside = list(candidates(strip.buffer(0.05)))
        spans = [
            max(t) - min(t)
            for item in inside
            if (t := [gap.run.along((x * k, y * k)) for x, y in item.outline_points()])
        ]
        on_edge = outside.distance(strip.centroid) < gap.run.thickness
        if spans and max(spans) >= 0.7 * width:
            sliding = not on_edge and width >= 1.0 and _two_panels(inside, gap, k)
            if not on_edge and _is_tread(inside, tree_items, k):
                continue
            # One line across is the edge of the floor in a doorway; glass has two or more.
            across = [
                sum(gap.run.direction[0] * y - gap.run.direction[1] * x for x, y in item.pts)
                / len(item.pts) * k
                for item, size in zip(inside, spans) if item.kind == "poly" and size >= 0.7 * width
            ]
            doorway = filled and width <= 2.5 and across and max(across) - min(across) < 0.03
            for item in inside:
                item.layer = DOOR if sliding or doorway else WINDOW
        elif len(inside) >= 2 and width >= 0.6:
            # Panels that only cover the opening together slide past each other.
            t = [
                gap.run.along((x * k, y * k)) for item in inside for x, y in item.outline_points()
            ]
            if max(t) - min(t) >= 0.7 * width and max(spans) >= 0.3 * width:
                for item in inside:
                    item.layer = WINDOW if on_edge else DOOR
    _bow_windows(rest, gaps, k)
    # Windows drawn across a wall that was not broken for them.
    for run in runs if not filled else ():  # solid walls are always broken for a window
        spans = []
        for item in candidates(run.footprint.buffer(0.03)):
            points = [(x * k, y * k) for x, y in item.outline_points()]
            t = [run.along(p) for p in points]
            if 0.35 <= max(t) - min(t) <= 4 and not item.dashed and not item.filled:
                (dx, dy) = run.direction
                spans.append((min(t), max(t), item, [y * dx - x * dy for x, y in points]))
        for start, end, item, _ in spans:
            # One stray line along a wall is a grid line; a window has a box or a pair.
            same = [s for s in spans if abs(s[0] - start) < 0.05 and abs(s[1] - end) < 0.05]
            if not item.closed and len(same) < 2:
                continue
            # A bath or counter standing against a wall only touches its face.
            across = [o for s in same for o in s[3]]
            within = any(run.low + 0.015 < o < run.high - 0.015 for o in across)
            if within or max(across) - min(across) >= 0.5 * run.thickness:
                item.layer = WINDOW

    _folding(items, both, gaps, strips, k)
    areas = _areas(items, drawings, solid, gaps, strips, k)
    if areas:  # table borders and legend samples can look like walls
        slack = 0.3 / k
        for item in items:
            if item.layer == WALL and named[item.src] != WALL:
                x, y = item.outline_points()[0]
                if not any(
                    a["box"][0] - slack <= x <= a["box"][2] + slack
                    and a["box"][1] - slack <= y <= a["box"][3] + slack for a in areas
                ):
                    item.layer = OTHER
    issues += _open_gaps(items, gaps, strips, solid, k)
    for item in items:
        if not item.sure and item.layer == DOOR:
            c = item.outline_points()
            issues.append(_issue("door", "This looks like a door swing but has no door leaf. "
                                 "Is it a door?", c, [item.id]))
    issues += _room_sizes(items, solid, strips, gaps, k, bare)
    return [i for i in issues if not areas or not i["at"] or _in_areas(i["at"], areas)], areas


def _concrete(items: list[Item], solid, k: float) -> list[Item]:
    """Shear walls and lift cores, filled like the columns that were found.

    They are too thick, or have too many corners, to be found by their two faces.
    """
    kinds: dict[tuple, list] = defaultdict(list)
    for item in items:
        if item.kind == "poly" and item.filled and len(item.pts) >= 4 and (
                item.layer in (WALL, OTHER)) and not item.fill.startswith("1.00"):
            shape = shapely.make_valid(Polygon([(x * k, y * k) for x, y in item.pts]))
            if shape.area >= 0.05:
                kinds[item.pen, item.fill].append((item, shape))
    around, out = solid.envelope, []
    for group in kinds.values():
        found = [shape for item, shape in group if item.layer == WALL]
        if len(found) < 8:
            continue
        sizes = Counter(_size(shape) for shape in found)
        # Most of them are walls, or at least four just as large as this one are.
        out += [item for item, shape in group if item.layer == OTHER
                and (len(found) >= 0.6 * len(group) or sizes[_size(shape)] >= 4)
                and around.intersects(shape) and shape.buffer(-0.65).is_empty]
    return out


def _size(shape) -> tuple[float, float]:
    x0, y0, x1, y1 = shape.bounds
    return tuple(sorted((round(x1 - x0, 2), round(y1 - y0, 2))))


def _is_tread(inside: list[Item], items: list[Item], k: float) -> bool:
    """A single line across an inner gap that repeats beside it is the first step of a stair."""
    lines = [i for i in inside if i.kind == "poly"]
    if len(lines) != 1 or len(lines[0].pts) != 2:
        return False
    (ax, ay), (bx, by) = lines[0].pts
    size = math.dist((ax, ay), (bx, by))
    beside = set()
    for other in items:
        if other.kind != "poly" or len(other.pts) != 2 or other.id == lines[0].id:
            continue
        for (px, py), (qx, qy) in (other.pts, other.pts[::-1]):
            dx, dy = px - ax, py - ay
            if math.dist((dx, dy), (qx - bx, qy - by)) * k <= 0.02 and (
                    0.2 <= abs(dx * (by - ay) - dy * (bx - ax)) / size * k <= 0.7) and (
                    abs(dx * (bx - ax) + dy * (by - ay)) / size * k <= 0.02):
                beside.add(round(math.hypot(dx, dy) * k, 2))
    return len(beside) >= 2


def _bow_windows(items: list[Item], gaps: list, k: float) -> None:
    """The glass of a curved bay: arcs from one side of an opening to the other."""
    curves = []
    for item in items:
        if item.layer != OTHER or item.kind == "text" or item.dashed or item.closed or (
                item.kind != "arc" and len(item.pts) < 5) or item.kind == "circle":
            continue
        points = [(x * k, y * k) for x, y in item.outline_points()]
        if 1.0 <= math.dist(points[0], points[-1]) <= 4.5:
            curves.append((item, points))
    for gap in gaps:
        if not 1.0 <= gap.end - gap.start <= 4:
            continue
        dx, dy = gap.run.direction
        found = []
        for item, points in curves:
            start, end = sorted(gap.run.along(p) for p in (points[0], points[-1]))
            off = [y * dx - x * dy for x, y in points]
            low, high = gap.run.low - 0.35, gap.run.high + 0.35
            if abs(start - gap.start) <= 0.25 and abs(end - gap.end) <= 0.25 and (
                    low <= off[0] <= high and low <= off[-1] <= high) and (
                    0.1 <= max(off) - min(off) <= 1.3):
                found.append(item)
        if len(found) >= 2:
            for item in found:
                item.layer = WINDOW


def _tagged_doors(items: list[Item], solid, k: float) -> bool:
    """Doors drawn as a plain box in the wall with a tag such as D26 on it; windows with W1."""
    def places(tag) -> STRtree:
        return STRtree([Point(x * k, y * k) for i in items
                        if i.kind == "text" and tag.match(i.text.strip())
                        for x, y in [i.text_center()]])

    tree, windows = places(_DOOR_TAG), places(_WINDOW_TAG)
    if not len(tree) and not len(windows):
        return False
    shapely.prepare(solid)
    found = False
    panes: list[Polygon] = []
    for item in items:
        if item.kind != "poly" or not 4 <= len(item.pts) <= 5 or (
                item.layer not in (OTHER, WALL, WINDOW, PATTERN)) or not (
                item.closed or math.dist(item.pts[0], item.pts[-1]) * k < 0.01):
            continue
        box = Polygon([(x * k, y * k) for x, y in item.pts])
        if not box.is_valid or not 0.03 <= box.area <= 1.5:
            continue
        sides = sorted(math.dist(a, b) * k for a, b in item.segments())
        thick, wide = sides[0], sides[-1]
        if not (0.05 <= thick <= cad.THICKEST_WALL and 0.4 <= wide <= 3.6
                and box.area > 0.95 * thick * wide and wide > 1.5 * thick):
            continue
        if item.layer != WINDOW and thick >= 0.09 and any(
                box.centroid.distance(windows.geometries[n]) <= 0.3 * wide
                for n in windows.query(box, predicate="dwithin", distance=0.25)) and (
                solid.intersection(box).area >= 0.5 * box.area):
            item.layer = WINDOW
            panes.append(box.buffer(0.01, join_style="mitre"))
            found = True
            continue
        if item.layer != PATTERN and 0.5 <= wide <= 3 and len(
                tree.query(box.centroid, predicate="dwithin", distance=0.45)) and (
            solid.intersection(box.buffer(0.03)).length > 0
        ):
            item.layer = DOOR
            found = True
    if panes:  # the glass is drawn inside the box
        inside = STRtree(panes)
        for item in items:
            if item.kind == "poly" and item.layer in (WALL, OTHER, PATTERN) and len(
                    inside.query(LineString([(x * k, y * k) for x, y in item.pts]),
                                 predicate="covered_by")):
                item.layer = WINDOW
    return found


def _ticked_openings(items: list[Item], runs: list, solid, k: float) -> list[Item]:
    """Doors and windows drawn as two ticks across a wall that goes on, with a tag such as W1.

    Many approval drawings do it so. The wall is cut there; the new items are what is left of it
    and a box for each opening. A tag without a tick beside it makes nothing.
    """
    tags = [(x * k, y * k, DOOR if _DOOR_TAG.match(word) or _DOOR_WORD.match(word) else WINDOW)
            for i in items if i.kind == "text" and (word := i.text.strip())
            and (_DOOR_TAG.match(word) or _DOOR_WORD.match(word) or _WINDOW_TAG.match(word))
            for x, y in [i.text_center()]]
    if not tags or not runs:
        return []
    strips = [run.footprint for run in runs]
    tree = STRtree(strips)
    lines = [i for i in items if i.kind == "poly" and i.layer != DIMS and not i.dashed]
    pieces = [(s, i.layer == WALL) for i in lines for s in _metres(i, k)]
    if not pieces:
        return []
    of_wall = np.array([wall for _, wall in pieces])
    ends = np.array([s for s, _ in pieces], dtype=float)
    piece_tree = STRtree(shapely.linestrings(ends))
    ends = ends.reshape(-1, 4)  # x, y, x, y
    placed = [LineString(s) for i in items if i.layer in (DOOR, WINDOW) and i.kind == "poly"
              for s in _metres(i, k)]
    placed_tree = STRtree(placed)
    drawn = [Polygon([(x * k, y * k) for x, y in i.pts]) for i in items
             if i.layer in (DOOR, WINDOW) and i.kind == "poly" and i.closed and len(i.pts) > 3]
    cuts, made = [], []
    for x, y, layer in tags:
        near = tree.query(Point(x, y), predicate="dwithin", distance=0.45)
        for n in sorted(near, key=lambda n: strips[n].distance(Point(x, y))):
            run = runs[n]
            at, (dx, dy) = run.along((x, y)), run.direction
            if not run.start < at < run.end or run.thickness > cad.THICKEST_WALL:
                continue
            here = piece_tree.query(strips[n], predicate="dwithin", distance=0.005)
            mine = ends[here]
            along = mine[:, 0::2] * dx + mine[:, 1::2] * dy
            off = mine[:, 1::2] * dx - mine[:, 0::2] * dy
            over = (np.abs(along[:, 0] - along[:, 1]) < 0.02) & (
                off.min(1) <= run.low + 0.02) & (off.max(1) >= run.high - 0.02)
            # A tick ends at the faces. A longer line is a wall that meets this one, or a grid
            # or section line, which says nothing.
            short = np.ptp(off, axis=1) < run.thickness + 0.08
            over &= short | of_wall[here]
            places, tick = along[over].mean(1), short[over]
            left = max(places[places < at], default=run.start)
            right = min(places[places > at], default=run.end)
            wide = right - left
            most, least = (3.0, 0.55) if layer == DOOR else (3.6, 0.4)
            if not least <= wide <= most or abs(at - (left + right) / 2) > 0.3 * wide + 0.1:
                continue
            if not any(abs(t - e) < 1e-6 for t in places[tick] for e in (left, right)):
                continue
            strip = run.strip(left, right)
            inner = strip.buffer(-0.01, join_style="mitre")
            if solid.intersection(strip).area < 0.9 * strip.area or (
                    len(placed_tree.query(inner, predicate="intersects"))) or any(
                    strip.intersection(s).area > 0.01 for *_, s, _ in cuts) or any(
                    b.is_valid and b.intersection(strip).area > 0.5 * strip.area for b in drawn):
                continue
            cuts.append((run, left, right, strip, layer))
            break
    if not cuts:
        return []
    number = max(i.id for i in items)
    boxes = STRtree([_box(i, k) for i in lines])
    for run, left, right, strip, layer in cuts:
        dx, dy = run.direction
        zone = strip.buffer(0.004)
        here = [lines[n] for n in boxes.query(zone)]
        here_too = [i for i in made if i.layer == WALL and _box(i, k).envelope.intersects(zone)]
        for item in here + here_too:
            chains = _without(item, run, left, right, k) if item.layer == WALL else None
            if chains is None:
                continue
            if not chains:
                item.layer = layer
                continue
            item.pts, item.closed = chains[0], False
            for points in chains[1:]:
                number += 1
                made.append(replace(item, id=number, pts=points))
        number += 1
        corners = [(x / k, y / k) for x, y in strip.exterior.coords[:-1]]
        pen = next((i.pen for i in here if i.layer == WALL), "")
        made.append(Item(number, "poly", corners, closed=True, pen=pen, layer=layer))
        for t in (left, right):  # the ticks end the wall now
            for item in here:
                if item.layer in (OTHER, PATTERN) and all(
                        abs(run.along((x * k, y * k)) - t) < 0.02
                        and run.low - 0.08 < (y * dx - x * dy) * k < run.high + 0.08
                        for x, y in item.pts):
                    item.layer = WALL
    return made


def _box(item: Item, k: float) -> LineString:
    """From one corner of the item's rectangle to the other: enough to find it by."""
    xs, ys = [p[0] * k for p in item.pts], [p[1] * k for p in item.pts]
    return LineString([(min(xs), min(ys)), (max(xs), max(ys))])


def _without(item: Item, run, left: float, right: float, k: float) -> list[list] | None:
    """What is left of an outline when the faces of a wall are cut between two places. None if
    it has no face there."""
    dx, dy = run.direction
    chains, hit = [[]], False
    for a, b in item.segments():
        (ta, oa), (tb, ob) = ((run.along((x * k, y * k)), (y * dx - x * dy) * k) for x, y in (a, b))
        level = all(min(abs(o - run.low), abs(o - run.high)) < 0.012 for o in (oa, ob))
        low, high = max(left, min(ta, tb)), min(right, max(ta, tb))
        if not chains[-1]:
            chains[-1].append(a)
        if not level or abs(ta - tb) < 0.02 or high - low < 0.005:
            chains[-1].append(b)
            continue
        hit = True
        first, last = (low, high) if ta < tb else (high, low)
        points = [tuple(p + (q - p) * (t - ta) / (tb - ta) for p, q in zip(a, b))
                  for t in (first, last)]
        if abs(first - ta) > 0.002:
            chains[-1].append(points[0])
        chains.append([points[1], b] if abs(last - tb) > 0.002 else [])
    if not hit:
        return None
    if item.closed and len(chains) > 1 and chains[0] and chains[-1] and (
            chains[0][0] == chains[-1][-1]):
        chains[0] = chains.pop() + chains[0][1:]
    return [c for c in chains if len(c) > 1]


def _under_openings(items: list[Item], loose: list[Item], k: float) -> list[Item]:
    """Room outlines used as walls: the lines that most of the doors and windows lie on."""
    marks = [LineString(s) for i in items if i.layer in (DOOR, WINDOW) and i.kind == "poly"
             for s in _metres(i, k) if math.dist(*s) >= 0.4]
    lines = [i for i in loose if i.layer == OTHER and i.kind == "poly" and not i.dashed]
    if len(marks) < 4 or not lines:
        return []
    zones = [MultiLineString(_metres(i, k)).buffer(0.05) for i in lines]
    tree = STRtree(zones)
    layers, held = set(), 0
    for mark in marks:
        on = tree.query(mark, predicate="within")
        held += bool(len(on))
        layers |= {lines[i].src for i in on}
    return [i for i in lines if i.src in layers] if held >= 0.5 * len(marks) else []


def _run_length(items: list[Item], k: float) -> float:
    segments = [s for item in items for s in _metres(item, k)]
    return sum(r.end - r.start for r in cad._pair_walls(segments) if r.thickness >= _MIN_WALL)


def _outside(solid, gaps, strips):
    """The outer edge of every building on the sheet."""
    closed = safe.union_all(
        [solid, *(s for s, g in zip(strips, gaps) if g.end - g.start <= 4)], grid_size=0.001
    ).buffer(0.01)
    return shapely.union_all([p.exterior for p in cad._polygons(closed, 0)])


def _two_panels(inside: list[Item], gap, k: float) -> bool:
    """Two halves shifted along the opening: a sliding wardrobe or room door."""
    width = gap.end - gap.start
    panels = []
    for item in inside:
        t = [gap.run.along((x * k, y * k)) for x, y in item.outline_points()]
        if 0.38 * width <= max(t) - min(t) <= 0.68 * width:
            panels.append((min(t), max(t)))
    if len(panels) < 2:
        return False
    first, last = min(panels), max(panels)
    return last[0] - first[0] >= 0.25 * width and last[1] - first[0] >= 0.7 * width


def _folding(items, both: set[int], gaps, strips, k: float) -> None:
    """What is left on a doors-and-windows layer beside an empty gap is a folding door."""
    left = [i for i in items if i.id in both and i.layer == OTHER and i.kind == "poly"]
    if not left:
        return
    shapes = [MultiLineString(_metres(i, k)) for i in left]
    tree = STRtree(shapes)
    taken = STRtree([
        MultiLineString(_metres(i, k)) for i in items
        if i.layer in (DOOR, WINDOW) and i.kind != "text"
    ])
    for gap, strip in zip(gaps, strips):
        if gap.end - gap.start > 2.5 or len(taken.query(strip.buffer(-0.02), "intersects")):
            continue
        for i in tree.query(strip, predicate="dwithin", distance=0.05):
            if shapes[i].length < 4:
                left[i].layer = DOOR


# "Ground Floor" in large letters under a drawing is a title without the word plan.
_STOREY = re.compile(
    r"(?:(?:proposed|existing|typical)\s+)?(?:basement|(?:lower |upper )?ground|stilt|first|second|"
    r"third|fourth|fifth|sixth|\d+\s?(?:st|nd|rd|th)|attic|loft)(?:\s+floor)?\W*", re.I)


_HEIGHT_MARK = re.compile(r"^\D{0,8}([+\-\u2013\u00b1])\s*(\d{1,3})[.,](\d{2,3})(?!\d)")


def _upright(items: list[Item], k: float) -> list[tuple[float, float, float, float]]:
    """Where elevations and sections stand, as (left, low, right, high) of their height marks.

    Marks such as +3.180 stand as far above +0.000 as they say only in a view from the side.
    """
    marks = []
    for item in items:
        if item.kind == "text" and (m := _HEIGHT_MARK.match(item.text.strip())):
            value = float(f"{m[2]}.{m[3]}") * (-1 if m[1] in "-\u2013" else 1)
            x, y = item.pts[0]
            marks.append((x, y, value))
    marks.sort(key=lambda m: m[1] * k - m[2])
    found, start = [], 0
    for n in range(1, len(marks) + 1):
        if n < len(marks) and (marks[n][1] * k - marks[n][2]) - (
                marks[n - 1][1] * k - marks[n - 1][2]) <= 0.04:
            continue
        row = sorted(marks[start:n])
        start = n
        # Views beside each other stand on one line. Each has marks of its own.
        group: list[tuple[float, float, float]] = []
        for mark in [*row, None]:
            if mark and (not group or (mark[0] - group[-1][0]) * k <= 80):
                group.append(mark)
                continue
            values = {round(v, 2) for *_, v in group}
            if len(values) >= 3 and max(values) - min(values) >= 2:
                found.append((group[0][0], min(m[1] for m in group),
                              group[-1][0], max(m[1] for m in group)))
            group = [mark] if mark else []
    return found


def _is_upright(box, views: list, k: float) -> bool:
    """Do height marks beside this drawing prove that it is seen from the side?"""
    x0, y0, x1, y1 = box
    return any(
        left <= x1 + 6 / k and right >= x0 - 6 / k
        and min(y1, high) - max(y0, low) >= 0.6 * min(y1 - y0, high - low)
        and (y1 - y0) <= 2.5 * (high - low) for left, low, right, high in views)


def _captions(items: list[Item], drawings: list[list[Item]], k: float) -> tuple[list, dict]:
    """(rectangle of each drawing, {drawing: its titles as (distance, is a floor plan, x, y)})."""
    titles = []
    heights = sorted(i.h for i in items if i.kind == "text" and i.text.strip())
    tall = 1.4 * heights[len(heights) // 2] if heights else 0
    for item in items:
        words = item.text.strip() if item.kind == "text" else ""
        if 4 <= len(words) <= 60:
            floor, other = FLOOR_TITLE.search(words), SIDE_TITLE.search(words)
            floor = floor or (item.h >= tall and _STOREY.fullmatch(words))
            if floor or other:
                roof = re.search(r"section|elevation|detail|terrace|roof", words, re.I)
                titles.append((item.text_center(), bool(floor and not roof), item.h * k))
    if not any(floor for _, floor, _ in titles):
        return [], {}
    sheets = []
    for group in drawings:
        points = np.array([p for i in group for p in i.outline_points()])
        (x0, y0), (x1, y1) = points.min(axis=0).tolist(), points.max(axis=0).tolist()
        sheets.append((x0, y0, x1, y1))
    views = _upright(items, k)
    side = {n for n, s in enumerate(sheets) if _is_upright(s, views, k)}
    under: dict[int, list[tuple[float, bool, float, float]]] = defaultdict(list)
    for (x, y), floor, high in titles:
        # A title stands just under its drawing, sometimes above it.
        near = []
        for n, (x0, y0, x1, y1) in enumerate(sheets):
            if floor and n in side:
                continue
            if x0 <= x <= x1 and min(x1 - x0, y1 - y0) * k >= 2:
                if floor and high >= 1.5 and y0 <= y <= y0 + 0.25 * (y1 - y0):
                    near.append((0.0, n))  # a whole site: the land goes on below the title
                elif y <= y0 + 0.12 * (y1 - y0):
                    near.append((abs(y0 - y) * k, n))
                elif y >= y1:
                    near.append((2 * (y - y1) * k, n))
        if near and min(near)[0] <= max(6, 8 * high):  # whole estates are drawn very small
            under[min(near)[1]].append((min(near)[0], floor, x, y))
    for n, own in under.items():
        # A floor plan's title is under it; "section" or "detail" inside it is a note.
        outside = [t for t in own if t[3] <= sheets[n][1]]
        if len(outside) == 1 and outside[0][1]:
            under[n] = [t for t in own if t[1] or t[3] * k <= sheets[n][1] * k + 1]
    return sheets, under


def _without_sections(items: list[Item], areas: list[dict]) -> list[dict]:
    """Leave out a drawing with its own title "SECTION X-X" or "TERRACE PLAN" right under it."""
    heights = sorted(i.h for i in items if i.kind == "text" and i.text.strip())
    titles = []
    for item in items:
        words = item.text.strip() if item.kind == "text" else ""
        if 4 <= len(words) <= 60 and item.h >= 1.4 * heights[len(heights) // 2]:
            floor, other = FLOOR_TITLE.search(words), SIDE_TITLE.search(words)
            if floor or other:
                roof = re.search(r"section|elevation|detail|terrace|roof", words, re.I)
                site = re.search(r"\bsite cum\b", words, re.I)
                own_plan = bool(roof and re.search(r"\bplan\b", words, re.I))
                titles.append((*item.text_center(), bool(floor and not roof or site), own_plan))
    kept = []
    for area in areas:
        x0, y0, x1, y1 = area["box"]
        reach = 0.4 * (y1 - y0)
        own = [t for t in titles if x0 <= t[0] <= x1]
        # The name of a roof plan can stand beside its lowest part.
        under = min(((abs(y0 - t[1]), t[2]) for t in own
                     if (-0.5 * reach if t[3] else 0) <= y0 - t[1] <= reach), default=None)
        above = min((t[1] - y1 for t in own if t[2] and 0 <= t[1] - y1 <= reach), default=None)
        if not under or under[1] or (above is not None and above <= under[0]):
            kept.append(area)
    gone = [a["box"] for a in areas if a not in kept]  # and what stands on that roof
    kept = [a for a in kept if a["openings"] or not any(
        b[0] <= a["box"][0] and b[1] <= a["box"][1] and a["box"][2] <= b[2]
        and a["box"][3] <= b[3] for b in gone)]
    return kept if any(a["openings"] for a in kept) else areas


def _titled(
    items: list[Item], drawings: list[list[Item]], areas: list[dict], k: float,
    columns: list[list[float]] = (),
) -> list[dict]:
    """Use the titles under the drawings: floor plans first, no sections or roofs beside them.

    The pieces of one titled floor plan become one plan.
    """
    sheets, under = _captions(items, drawings, k)
    every, areas = areas, _without_sections(items, areas)
    gone = [a["box"] for a in every if a not in areas]
    columns = [c for c in columns if not any(
        b[0] <= c[0] and b[1] <= c[1] and c[2] <= b[2] and c[3] <= b[3] for b in gone)]
    if not under:
        return areas
    titled: dict[int, list[dict]] = defaultdict(list)
    out = []
    for area in areas:
        x, y = (area["box"][0] + area["box"][2]) / 2, (area["box"][1] + area["box"][3]) / 2
        own = [
            ((s[2] - s[0]) * (s[3] - s[1]), n) for n, s in enumerate(sheets)
            if n in under and s[0] <= x <= s[2] and s[1] <= y <= s[3]
        ]
        if not own:
            out.append(area)
            continue
        x0, y0, x1, y1 = area["box"]
        # With several drawings in one lump, the title right under this one counts.
        below = [(y0 - t[3], t[1]) for t in under[min(own)[1]]
                 if x0 <= t[2] <= x1 and t[3] <= y0 + 0.1 * (y1 - y0)]
        if min(below)[1] if below else min(under[min(own)[1]])[1]:
            if len(under[min(own)[1]]) == 1:
                area["sheet"] = list(sheets[min(own)[1]])
            area["titled"] = bool(below)
            titled[min(own)[1]].append(area)
    if not titled:
        return areas
    for n, group in titled.items():
        if len(under[n]) == 1:
            group, others = _one_plan(group, [a for a in areas if a not in group], k)
            out += others
            around = sheets[n]
            if others:
                x0, y0, x1, y1 = group[0]["box"]
                around = (max(around[0], x0 - 3 / k), max(around[1], y0 - 3 / k),
                          min(around[2], x1 + 3 / k), min(around[3], y1 + 3 / k))
            # Columns that stand alone, as on a parking floor, are part of the plan.
            alone = [c for c in columns if around[0] <= c[0] and c[2] <= around[2]
                     and around[1] <= c[1] and c[3] <= around[3]]
            boxes = np.array([a["box"] for a in group] + (alone if len(alone) >= 3 else []))
            group = [{
                "sheet": list(around),
                "box": [*boxes[:, :2].min(axis=0).tolist(), *boxes[:, 2:].max(axis=0).tolist()],
                "openings": sum(a["openings"] for a in group),
                "score": round(sum(a["score"] for a in group), 3),
                "parking": len(alone) >= 20,
            }]
        out += [{**a, "score": 4 * a["score"]} for a in group]
    return out


def _one_plan(group: list[dict], others: list[dict], k: float) -> tuple[list, list]:
    """(pieces of the titled plan, the rest) when a site plan is drawn right beside it.

    A piece as big as another whole plan on the sheet needs nothing from farther away.
    """
    def room(area) -> float:
        return float(np.prod(np.subtract(area["box"][2:], area["box"][:2])))

    whole = 0.5 * max(room(a) for a in (*group, *others))
    for area in sorted(group, key=lambda a: -a["openings"])[:1]:
        size = np.subtract(area["box"][2:], area["box"][:2])
        most = area["openings"] >= max(1, 0.8 * sum(a["openings"] for a in group))
        if size.min() * k < 5 or not most or not any(
                (np.abs(size / np.subtract(o["box"][2:], o["box"][:2]) - 1) <= 0.06).all()
                for o in others if o["openings"] and room(o) >= whole):
            continue
        x0, y0, x1, y1 = area["box"]
        near = [a for a in group if a["box"][0] < x1 + 1 / k and a["box"][2] > x0 - 1 / k
                and a["box"][1] < y1 + 1 / k and a["box"][3] > y0 - 1 / k]
        return near, [a for a in group if a not in near]
    return group, []


def _areas(items, drawings, solid, gaps, strips, k: float) -> list[dict]:
    """The separate plans on a sheet, best first. Legends and details are left out."""
    # Only an opening with something drawn in it ties two walls into one building; the
    # space between a wall and a legend beside the plan does not.
    symbols = [
        MultiLineString(_metres(i, k)) for i in items
        if i.layer in (DOOR, WINDOW) and i.kind != "text"
    ]
    drawn = STRtree(symbols)
    # Open leaves without a swing only touch their opening. Together they are as long.
    leaves = [LineString(s) for i in items if i.layer == DOOR and i.kind == "poly"
              for s in _metres(i, k) if 0.3 <= math.dist(*s) <= 1.6]
    hinged = STRtree(leaves)

    def tied(gap, strip) -> bool:
        width = gap.end - gap.start
        if width > 4:
            return False
        if len(drawn.query(  # inside it, not at the wall it starts from
                gap.run.strip(gap.start + 0.06, gap.end - 0.06).buffer(0.01),
                predicate="intersects")):
            return True
        return False

    def swung(gap, strip) -> bool:
        width = gap.end - gap.start
        own = [leaves[n].length for n in hinged.query(strip, predicate="dwithin", distance=0.08)]
        return width <= 4 and any(0.8 * width <= size <= 1.25 * width for size in [*own, sum(own)])

    links = [s for s, g in zip(strips, gaps) if tied(g, s)]
    # An opening drawn as a box in the wall is part of the wall's line in any case.
    boxes = [Polygon([(x * k, y * k) for x, y in i.pts]) for i in items
             if i.layer in (DOOR, WINDOW) and i.kind == "poly" and i.closed and len(i.pts) == 4]
    built = safe.union_all([solid, *(b for b in boxes if b.is_valid)], grid_size=0.001)
    joined = safe.union_all([built, *links], grid_size=0.001)
    doors = [
        Point(i.c[0] * k, i.c[1] * k) for i in items if i.layer == DOOR and i.kind == "arc"
    ]
    sizes = [
        Point(x * k, y * k) for i in items if i.kind == "text" and i.layer == DIMS
        for x, y in [i.text_center()]
    ]
    out = []
    for part in cad._polygons(joined.buffer(0.6), 0):
        x0, y0, x1, y1 = part.buffer(-0.6).bounds
        if min(x1 - x0, y1 - y0) < 1.5:
            continue
        walls = solid.intersection(part).area
        inside = sum(part.contains(p) for p in doors)
        around = part.envelope.buffer(3)
        dims = sum(around.contains(p) for p in sizes)
        out.append({
            "box": [x0 / k, y0 / k, x1 / k, y1 / k],
            "openings": sum(part.intersects(s) for s in symbols),
            "score": round(walls * (1 + inside) * (1 + 0.05 * min(dims, 20)), 3),
        })
    # Two halves of one building, but not the gate of a compound wall.
    big = [a for a in out if a["openings"] >= 10]
    hinges = [s for s, g in zip(strips, gaps) if swung(g, s)] if len(big) > 1 else []
    for one, two in itertools.combinations(big, 2):
        a, b = (shapely.box(*np.multiply(x["box"], k)).buffer(0.1) for x in (one, two))
        if one in out and two in out and any(
                s.intersects(a) and s.intersects(b) for s in hinges) and (
                max(one["openings"], two["openings"]) <= 5 * min(one["openings"],
                                                                 two["openings"])):
            out = [x for x in out if x is not one and x is not two] + [{
                "box": [*np.minimum(one["box"][:2], two["box"][:2]).tolist(),
                        *np.maximum(one["box"][2:], two["box"][2:]).tolist()],
                "openings": one["openings"] + two["openings"],
                "score": round(one["score"] + two["score"], 3)}]
    out = _bridged(items, _without_compound(items, out, joined, solid, k), k)
    views = _upright(items, k)
    out = [a for a in out if not _is_upright(a["box"], views, k)] or out
    if len(out) > 1:
        columns = [
            [v / k for v in p.bounds] for p in cad._polygons(solid, 0)
            if p.area >= 0.03 and p.area >= 0.6 * p.envelope.area
            and max(p.bounds[2] - p.bounds[0], p.bounds[3] - p.bounds[1]) <= 1.6
        ]
        out = _titled(items, drawings, out, k, columns)
    out.sort(key=lambda a: -a["score"])
    best = out[0]["score"] if out else 0
    most = max((a["openings"] for a in out), default=0)
    kept: list[dict] = []
    low: list[dict] = []
    for area in out:
        x0, y0, x1, y1 = area["box"]
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        home = next((a["box"] for a in kept if a["box"][0] <= x <= a["box"][2]
                     and a["box"][1] <= y <= a["box"][3]), None)
        # A free-standing part inside a plan's own rectangle belongs to that plan.
        if home:
            home[:] = [min(home[0], x0), min(home[1], y0), max(home[2], x1), max(home[3], y1)]
        elif area["openings"] >= min(1, most) and (
                area["score"] >= 0.15 * best
                # It has its own title.
                or ("sheet" in area or area.get("titled")) and area["openings"] >= 0.2 * most
                # A parking floor is all columns and has hardly a door.
                or area.get("parking") and _span(area) >= 0.5 * max(map(_span, out))):
            kept.append(area)
        else:
            low.append(area)
    kept = [part for area in kept for part in _apart(area, kept, built, k)]
    if len(kept) > 1:
        # As big as a plan that was kept, with as many doors and windows: one more storey.
        kept += [area for area in low if any(_alike(area, other) for other in kept)]
    for area in kept:
        x0, y0, x1, y1 = area["box"]
        area["size_m"] = [round((x1 - x0) * k, 2), round((y1 - y0) * k, 2)]
        area.pop("titled", None)
        area.pop("parking", None)
    return kept


def _span(area: dict) -> float:
    x0, y0, x1, y1 = area["box"]
    return (x1 - x0) * (y1 - y0)


def _bridged(items: list[Item], areas: list[dict], k: float) -> list[dict]:
    """Two wings with an open court between them: the edges of the passage run across it."""
    lines = [s for i in items if i.layer == WALL for s in _metres(i, k) if math.dist(*s) >= 1]
    if len(areas) < 2 or not lines:
        return areas
    ends = np.array(lines)
    low, high = ends.min(axis=1), ends.max(axis=1)
    areas = list(areas)
    done = False
    while not done:
        done = True
        for one, two in itertools.permutations(areas, 2):
            a, b = np.multiply(one["box"], k), np.multiply(two["box"], k)
            for axis in (0, 1):
                other = 1 - axis
                gap = b[axis] - a[axis + 2]
                if not (0 < gap <= 8 and one["openings"] and two["openings"]):
                    continue
                across = (low[:, axis] <= a[axis + 2] + 0.05) & (
                    high[:, axis] >= b[axis] - 0.05) & (
                    high[:, other] - low[:, other] <= 0.02) & (
                    low[:, other] >= max(a[other], b[other]) - 0.05) & (
                    high[:, other] <= min(a[other + 2], b[other + 2]) + 0.05)
                if len(np.unique(low[across, other].round(1))) >= 3:
                    areas = [x for x in areas if x is not one and x is not two] + [{
                        "box": [*np.minimum(one["box"][:2], two["box"][:2]).tolist(),
                                *np.maximum(one["box"][2:], two["box"][2:]).tolist()],
                        "openings": one["openings"] + two["openings"],
                        "score": round(one["score"] + two["score"], 3)}]
                    done = False
                    break
            if not done:
                break
    return areas


_YARD = re.compile(r"compound|planter|garden|\blawn|set ?back|plinth protection|(?:entry|main) "
                   r"gate|foot ?path|open space|\bosr\b|drain channel", re.I)


def _without_compound(items: list[Item], areas: list[dict], joined, solid, k: float) -> list[dict]:
    """The wall round the plot, and flower beds in it, are no part of the building."""
    words = [Point(x * k, y * k) for i in items if i.kind == "text" and _YARD.search(i.text)
             for x, y in [i.text_center()]]
    if not words:
        return areas
    parts = [(p.buffer(-0.6), p) for p in cad._polygons(joined.buffer(0.6), 0)]
    if len(parts) < 2:
        return areas

    def of(area) -> int:
        middle = shapely.box(*(v * k for v in area["box"]))
        return min(range(len(parts)), key=lambda n: abs(shapely.hausdorff_distance(
            shapely.box(*parts[n][0].bounds), middle)))

    for area in areas:
        ring = parts[of(area)][1]
        hull = ring.convex_hull  # the gate leaves the wall open
        inside = [a for a in areas if a is not area and a["openings"]
                  and hull.buffer(-1.2).contains(shapely.box(*(v * k for v in a["box"])))]
        yard = hull.difference(shapely.union_all([shapely.box(*(v * k for v in a["box"]))
                                                  for a in inside])) if inside else None
        own = solid.intersection(ring)
        if not inside or not own.area or not any(yard.contains(w) for w in words) or (
                own.intersection(hull.buffer(-2.5)).area > 0.1 * own.area):
            continue
        slack = ring.buffer(0.01)
        for item in items:
            if item.layer in (WALL, DOOR, WINDOW) and slack.contains(
                    MultiLineString(_metres(item, k))):
                item.layer = OTHER
        house = [shapely.box(*(v * k for v in a["box"])).buffer(1) for a in inside]
        return [a for a in areas if a is not area and (a["openings"] or any(
            h.intersects(shapely.box(*(v * k for v in a["box"]))) for h in house))]
    return areas


def _alike(one: dict, two: dict) -> bool:
    a, b = (np.subtract(area["box"][2:], area["box"][:2]) for area in (one, two))
    return bool((np.abs(a / b - 1) <= 0.05).all()) and one["openings"] >= 0.5 * two["openings"] > 0


def _apart(area: dict, others: list[dict], solid, k: float) -> list[dict]:
    """Two storeys drawn close together: twice as long as the plan beside them, with a gap."""
    box = np.array(area["box"]).reshape(2, 2)
    size = box[1] - box[0]
    for other in others:
        own = np.array(other["box"]).reshape(2, 2)
        own = own[1] - own[0]
        for axis in (0, 1):
            count = round(size[axis] / own[axis])
            if not (2 <= count <= 6 and abs(size[1 - axis] / own[1 - axis] - 1) <= 0.15
                    and abs(size[axis] / own[axis] / count - 1) <= 0.2):
                continue
            cuts = [box[0][axis]]
            for n in range(1, count):
                # The emptiest line across near the expected place; walls must not cross it.
                places = box[0][axis] + size[axis] * n / count + own[axis] * np.linspace(
                    -0.2, 0.2, 161)
                lines = []
                for at in places:
                    ends = np.array([[at, at], box[:, 1]] if axis == 0 else [box[:, 0], [at, at]])
                    lines.append(LineString(ends.T * k))
                length = shapely.length(shapely.intersection(lines, solid))
                if length.min() > 0.01:
                    break
                free = np.flatnonzero(length <= 0.01)
                cuts.append(float(places[free[len(free) // 2]]))
            if len(cuts) < count:
                continue
            cuts.append(box[1][axis])
            parts = []
            for low, high in zip(cuts, cuts[1:]):
                part = box.copy()
                part[:, axis] = low, high
                walls = solid.intersection(shapely.box(*(part.ravel() * k)))
                x0, y0, x1, y1 = walls.bounds
                parts.append({**area, "box": [x0 / k, y0 / k, x1 / k, y1 / k],
                              "openings": round(area["openings"] / count),
                              "score": round(area["score"] / count, 3)})
                parts[-1].pop("sheet", None)
            return parts
    return [area]


def _in_areas(points, areas: list[dict]) -> bool:
    x = sum(p[0] for p in points) / len(points)
    y = sum(p[1] for p in points) / len(points)
    return any(a["box"][0] <= x <= a["box"][2] and a["box"][1] <= y <= a["box"][3]
               for a in areas)


def _issue(kind: str, message: str, points, ids=()) -> dict:
    return {"kind": kind, "message": message, "at": [list(p) for p in points], "ids": list(ids)}


def _open_gaps(items, gaps, strips, solid, k) -> list[dict]:
    """Breaks between two aligned walls with nothing drawn in them."""
    symbols = [
        MultiLineString(_metres(item, k))
        for item in items
        if item.layer in (DOOR, WINDOW) and item.kind != "text"
    ]
    tree = STRtree(symbols)
    candidates = [(g, s) for g, s in zip(gaps, strips) if 0.55 <= g.end - g.start <= 2.5]
    marked = [bool(len(tree.query(s, predicate="dwithin", distance=0.06)))
              for _, s in candidates]
    if all(marked):
        return []
    # Even a marked opening can suppress a later, overlapping gap.
    nearby = STRtree([s for _, s in candidates])
    out, seen = [], set()
    for n, (gap, strip) in enumerate(candidates):
        # The far side must be the end of a wall in line, not the side of a room.
        beyond = gap.run.strip(gap.end + 0.01, gap.end + 0.12)
        before = gap.run.strip(gap.start - 0.12, gap.start - 0.01)
        if any(solid.intersection(z).area < 0.8 * z.area or not z.area
               for z in (beyond, before)):
            continue
        around = strip.buffer(0.15).difference(strip.buffer(0.01))
        if solid.intersection(around).area > 0.45 * around.area:
            continue
        if any(strip.intersection(candidates[i][1]).area > 0.5 * strip.area
               for i in nearby.query(strip) if i in seen):
            continue
        seen.add(n)
        if marked[n]:
            continue
        width = gap.end - gap.start
        corners = [(x / k, y / k) for x, y in strip.exterior.coords]
        out.append(_issue("opening", f"A {width:.2f} m gap in the wall has no door or window. "
                          "It will be left as a plain opening.", corners))
    return out


def _room_sizes(items, solid, strips, gaps, k, bare=None) -> list[dict]:
    """Compare room sizes written on the plan with the rooms the walls actually form."""
    labels = [
        (item, size) for item in items
        if item.kind == "text" and (size := parse_room_size(item.text, bare))
    ]
    if not labels:
        return []
    closed = safe.union_all(
        [solid, *(s for s, g in zip(strips, gaps) if g.end - g.start <= 2.5)], grid_size=0.001
    )
    rooms = [
        Polygon(ring) for part in cad._polygons(closed, 0) for ring in part.interiors
    ]
    out = []
    for item, size in labels:
        item.layer = TEXT
        x, y = item.text_center()
        room = next((r for r in rooms if r.contains(Point(x * k, y * k))), None)
        if room is None:
            continue
        corners = list(room.minimum_rotated_rectangle.exterior.coords)
        sides = sorted(math.dist(corners[i], corners[i + 1]) * 1000 for i in (0, 1))
        if room.area * 1e6 < 0.93 * sides[0] * sides[1]:
            continue  # not a plain rectangle, so one pair of numbers cannot describe it
        wanted = sorted(size)
        if wanted[0] * wanted[1] < 0.6 * sides[0] * sides[1]:
            continue  # the size of a shower or hatch in the room, not of the room
        if any(abs(a - b) > max(40, 0.015 * b) for a, b in zip(sides, wanted)):
            out.append(_issue(
                "room", f'Room is marked "{item.text}" but measures '
                f"{sides[0] / 1000:.2f} x {sides[1] / 1000:.2f} m.",
                [(p[0] / k, p[1] / k) for p in room.exterior.coords], [item.id]))
    return out
