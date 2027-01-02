"""Automatic marking: sizes, door and window tags, room areas and a schedule.

Every number is measured from the wall faces the plan was read with, never typed in or
estimated. Along one row the stops are rounded, not the lengths, so the parts of a row
always add up to its overall size.
"""

import math
import re
from collections import defaultdict
from dataclasses import asdict, dataclass

import numpy as np
import shapely
from ezdxf.enums import MTextEntityAlignment, TextEntityAlignment
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.strtree import STRtree

from . import cad_export as cad
from . import safe
from .model import DIMS, DOOR, TEXT, Item, Pt
from .scale import parse_room_size

L_DIMS, L_TAGS, L_ROOMS, L_TABLE = "A-MARK-DIMS", "A-MARK-TAGS", "A-MARK-ROOM", "A-MARK-SCHD"
MARK_LAYERS = {L_DIMS: 1, L_TAGS: 30, L_ROOMS: 3, L_TABLE: 7}
_TAG = re.compile(r"^(?:[DWV]|SD|FD|KW|MD|SW)[\s-]?\d{1,2}[A-Z]?$", re.I)
_CODE = re.compile(r"^(?=.{1,4}$)[A-Z]{0,2}-?\d{0,3}[A-Z]?$", re.I)
_ROOM_WORDS = re.compile(
    r"\b(?:room|bed(?:room)?|m\.? ?bed|bath(?:room)?|toilet|w\.?c|powder|kitchen|living|"
    r"dining|drawing|hall|lobby|passage|corridor|foyer|entry|entrance|store|storage|pantry|"
    r"closet|wardrobe|dress(?:ing)?|wash|utility|laundry|office|cabin|meeting|conference|"
    r"reception|waiting|lounge|sitting|family|den|study|library|pooja|puja|mandir|balcony|"
    r"veranda?h?|terrace|porch|otta|chowk|courtyard|sitout|sit-out|garage|parking|lift|stairs?|"
    r"staircase|shaft|duct|shop|showroom|server|electrical|gym|guest|master|studio)\b", re.I)
_OUTDOORS = re.compile(
    r"balcon|terrace|verand|porch|otta|sit.?out|parking|garage|duct|shaft|garden|court|chowk|"
    r"plan|level|schedule|area|open to|void|door|window|[:=]", re.I)
# Usual door height, window sill, window head and ventilator sill.
_HEIGHTS = {"mm": (2100, 900, 2100, 1500), "ft": (7 * 304.8, 3 * 304.8, 7 * 304.8, 5 * 304.8)}
_VENT_WIDTH = 610


def is_room(text: str) -> bool:
    """The name of a room with walls round it and a floor in it."""
    return len(text) <= 30 and bool(_ROOM_WORDS.search(text)) and not _OUTDOORS.search(text)


@dataclass
class Dim:
    a: Pt  # measured points
    b: Pt
    line: Pt  # a point the dimension line passes through
    text: str
    mm: float  # exact measured length
    group: str  # "opening" | "wall" | "overall" | "room"
    angle: float  # direction measured along, degrees
    at: Pt | None = None  # middle of the text when it does not fit on the line


def format_length(mm: float, units: str) -> str:
    if units != "ft":
        return f"{mm:.0f}"
    eighths = round(mm / 25.4 * 8)
    feet, rest = divmod(eighths, 96)
    inch, part = divmod(rest, 8)
    fraction = ""
    if part:
        g = math.gcd(part, 8)
        fraction = f" {part // g}/{8 // g}"
    return f"{feet}'-{inch}{fraction}\""


def _step(units: str) -> float:
    return 25.4 / 8 if units == "ft" else 1.0


def _main_angle(runs) -> float:
    """Direction most of the walls run in, 0 to 90 degrees."""
    weight: dict[float, float] = defaultdict(float)
    for run in runs:
        angle = math.degrees(math.atan2(run.direction[1], run.direction[0])) % 90
        weight[round(angle, 1) % 90] += run.end - run.start
    best = max(weight, key=weight.get)
    exact = [
        (math.degrees(math.atan2(r.direction[1], r.direction[0])) + 45) % 90 - 45
        for r in runs
    ]
    near = [(a - best + 45) % 90 - 45 for a in exact if abs((a - best + 45) % 90 - 45) < 0.2]
    return (best + sum(near) / len(near) + 45) % 90 - 45 if near else best


def _rooms(plan: cad.Layout) -> tuple[list[Polygon], int]:
    """Spaces closed off by walls, doors, windows and plain openings.

    Also returns how many only close across a small break in a wall line.
    """
    open_gaps = [
        g.run.strip(g.start, g.end) for g in plan.gaps if g.end - g.start <= 2.5
    ]
    taken = shapely.union_all([o.footprint for o in plan.openings])
    plain = [s for s in open_gaps if s.intersection(taken).area < 0.3 * s.area
             and not _shut(s, plan.filled, taken)]
    closed = safe.union_all([plan.filled, *plain], grid_size=0.001)
    closed = closed.buffer(0.002, join_style="mitre").buffer(-0.002, join_style="mitre")
    rooms = _holes(closed)
    # Drafters leave short breaks in wall lines; do not lose a whole room to one.
    mended = _holes(
        closed.buffer(0.076, join_style="mitre").buffer(-0.076, join_style="mitre")
    )
    # A break between two rooms makes them one hole; when the mended pieces fill that hole,
    # they are the rooms. Walls that stand free inside a room keep it whole.
    kept, split = [], 0
    tree = shapely.STRtree(mended)
    for room in rooms:
        whole = room.buffer(0.01)
        pieces = [mended[i] for i in sorted(tree.query(whole, predicate="contains"))]
        if len(pieces) > 1 and sum(m.area for m in pieces) >= 0.8 * room.area:
            kept += pieces
            split += len(pieces) - 1
        else:
            kept.append(room)
    tree = shapely.STRtree(kept)
    extra = [
        m for m in mended
        if not any(m.intersection(kept[i]).area > 0.2 * min(kept[i].area, m.area)
                   for i in tree.query(m, predicate="intersects"))
    ]
    # A room inside another one is counted once, and its floor is not the outer room's.
    found: dict[int, Polygon] = {}
    order = sorted(kept + extra, key=lambda r: r.area)
    tree, parts = shapely.STRtree(order), None
    for n, room in enumerate(order):
        inner = [found[i] for i in sorted(tree.query(room, predicate="intersects"))
                 if i in found and room.intersection(found[i]).area > 0.9 * found[i].area]
        if any(r.area > 0.9 * room.area for r in inner):
            continue
        if parts is None:
            parts = cad._polygons(closed, 0)
            walls = shapely.STRtree(parts)
        built = [Polygon(parts[i].exterior)
                 for i in sorted(walls.query(room, predicate="contains"))]
        if inner or built:
            left = cad._polygons(room.difference(shapely.union_all([*inner, *built])), 0.8)
            if not left:
                continue
            room = max(left, key=lambda r: r.area)
        found[n] = room
    rooms = list(found.values())
    return rooms, len(extra) + split


def _shut(gap, filled, taken) -> bool:
    """A thinner wall, with its doors, already runs from end to end of this gap in a thick one."""
    x0, y0, x1, y1 = gap.minimum_rotated_rectangle.bounds
    if gap.area < 0.9 * (x1 - x0) * (y1 - y0) or max(x1 - x0, y1 - y0) < 1.0:
        return False  # slanted, or too short to hold a wall of its own
    there = shapely.union_all([filled.intersection(gap), taken.intersection(gap)], grid_size=0.001)
    along = 0 if x1 - x0 > y1 - y0 else 1
    length, wide = (x1 - x0, y1 - y0) if along == 0 else (y1 - y0, x1 - x0)
    for part in shapely.get_parts(there):
        low, high = part.bounds[along], part.bounds[along + 2]
        if high - low >= length - 0.02 and 0.3 * wide <= part.area / length <= 0.8 * wide:
            return True
    return False


def _holes(shape) -> list[Polygon]:
    found = [
        Polygon(ring).simplify(0.002)
        for part in cad._polygons(shape, 0) for ring in part.interiors
    ]
    return [room for room in found if room.area >= 0.8 and room.buffer(-0.3).area > 0]


def _profile(shape, x: float) -> float | None:
    """Lowest point of the building straight above ``x``."""
    x0, y0, x1, y1 = shape.bounds
    hit = shape.intersection(LineString([(x, y0 - 1), (x, y1 + 1)]))
    return None if hit.is_empty else hit.bounds[1]


def _facade(shape) -> list[tuple[float, float]]:
    """Corners seen from below: (x, y) wherever the outer wall steps or ends."""
    corners = sorted({
        round(p[0], 4) for part in cad._polygons(shape, 0) for p in part.exterior.coords
    })
    merged: list[float] = []
    for x in corners:
        if not merged or x - merged[-1] > 0.004:
            merged.append(x)
    merged[-1] = corners[-1]  # the overall size runs to the very last corner
    levels = [_profile(shape, (a + b) / 2) for a, b in zip(merged, merged[1:])]
    out = []
    for i, x in enumerate(merged):
        left = levels[i - 1] if i else None
        right = levels[i] if i < len(levels) else None
        if left is None and right is None:
            continue
        if left is None or right is None or abs(left - right) > 0.004:
            out.append((x, min(v for v in (left, right) if v is not None)))
    return out


def _stops(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for x, y in sorted(points):
        if out and x - out[-1][0] < 0.004:
            out[-1] = (out[-1][0], min(y, out[-1][1]))
        else:
            out.append((x, y))
    return out


def _outside_rows(plan, rooms, turn, floor, height, units, base_angle) -> list[Dim]:
    """Up to three rows of sizes on each side of the building, nearest first."""
    rows: list[Dim] = []
    step = _step(units)
    done: dict[int, list[float]] = {}
    for side in range(4):  # bottom, left, top, right: each turned to face down
        angle = 90 * side

        def view(shape, angle=angle):
            return affinity.rotate(shape, angle, origin=(0, 0))

        cos, sin = round(math.cos(math.radians(angle))), round(math.sin(math.radians(angle)))

        def back(x, y, cos=cos, sin=sin):
            return turn(x * cos + y * sin, -x * sin + y * cos)

        building = view(plan["filled"])
        corners = _facade(building)
        if len(corners) < 2:
            continue
        low, high = corners[0], corners[-1]
        openings = []
        for shape in plan["openings"]:
            x0, y0, x1, _ = view(shape).bounds
            level = _profile(building, (x0 + x1) / 2)
            if level is not None and abs(y0 - level) < 0.03 and x1 - x0 >= cad.MIN_OPENING:
                openings += [(x0, y0), (x1, y0)]
        walls = []
        for room in rooms:
            ring = shapely.geometry.polygon.orient(view(room)).exterior.coords
            for a, b in zip(ring, ring[1:]):
                if b[0] - a[0] > 0.3 and abs(a[1] - b[1]) < 0.004:  # an edge facing down
                    level = _profile(building, (a[0] + b[0]) / 2)
                    if level is not None and a[1] - level <= cad.MAX_WALL_THICKNESS + 0.02:
                        walls += [(a[0], level), (b[0], level)]
        chains = []
        if openings:
            chains.append(("opening", _stops([*corners, *openings])))
        wall_row = _stops([low, high, *corners, *walls])
        mirrored = done.get(side - 2)
        same = mirrored is not None and len(mirrored) == len(wall_row) and all(
            abs(a + b[0]) < 0.004 for a, b in zip(sorted(mirrored, reverse=True), wall_row)
        )
        if len(wall_row) > 2 and not same:
            chains.append(("wall", wall_row))
        done[side] = [x for x, _ in wall_row]
        if side < 2:
            chains.append(("overall", [low, high]))
        base = floor(view, building)
        reach = 5.5
        for group, stops in chains:
            y = base - reach * height
            crowd = fullest = 0
            reach += 3.4
            marks = [round(x * 1000 / step) * step for x, _ in stops]
            for (a, b), (ma, mb) in zip(zip(stops, stops[1:]), zip(marks, marks[1:])):
                text = format_length(mb - ma, units)
                tight = b[0] - a[0] < (0.8 * len(text) + 1) * height
                crowd = crowd + 1 if tight else 0
                fullest = max(fullest, crowd)
                drop = 1.0 if crowd % 2 else 2.1  # neighbours take turns
                rows.append(Dim(
                    back(*a), back(*b), back((a[0] + b[0]) / 2, y),
                    text, round((b[0] - a[0]) * 1000, 3), group,
                    base_angle + 90 * (side % 2),
                    back((a[0] + b[0]) / 2, y - drop * height) if tight else None,
                ))
            reach += (0, 0.8, 1.9)[min(fullest, 2)]  # room for numbers below the line
    return rows


def _dim_words(part: LineString, across: bool, height: float, units: str) -> Polygon:
    """Where the number of a size will be written: centred, just above its line."""
    c = part.centroid
    half = 0.45 * height * len(format_length(part.length * 1000, units))
    if across:
        return box(c.x - half, c.y, c.x + half, c.y + 1.7 * height)
    return box(c.x - 1.7 * height, c.y - half, c.x, c.y + half)


def _room_dims(rooms, busy: STRtree, boxes, turn, units, base_angle, height) -> list[Dim]:
    """One clear size each way in every room, placed where it covers the least."""
    out: list[Dim] = []
    taken: list[Polygon] = []
    step = _step(units)
    for room in rooms:
        x0, y0, x1, y1 = room.bounds
        for across in (True, False):
            low, high = (y0, y1) if across else (x0, x1)
            options = []
            for i in range(1, 20):
                t = low + (high - low) * i / 20
                line = (
                    LineString([(x0 - 1, t), (x1 + 1, t)]) if across
                    else LineString([(t, y0 - 1), (t, y1 + 1)])
                )
                cut = room.intersection(line)
                for part in getattr(cut, "geoms", [cut]):
                    if part.length > 0.5:
                        zone = part.buffer(0.08, cap_style="flat")
                        words = _dim_words(part, across, height, units)
                        clash = _clash(zone, boxes, busy) + 2 * _clash(words, boxes, busy)
                        clash += sum(
                            60 * (words.intersection(t).area + 0.3 * zone.intersection(t).area)
                            for t in taken
                        )
                        options.append((part, clash, abs(i - 6) / 100))
            if not options:
                continue
            longest = max(p.length for p, *_ in options)
            part, *_ = min(
                (o for o in options if o[0].length > longest - 0.01), key=lambda o: o[1] + o[2]
            )
            taken += [_dim_words(part, across, height, units),
                      part.buffer(0.05, cap_style="flat")]
            a, b = part.coords[0], part.coords[-1]
            length = part.length * 1000
            out.append(Dim(turn(*a), turn(*b), turn((a[0] + b[0]) / 2, (a[1] + b[1]) / 2),
                           format_length(round(length / step) * step, units),
                           round(length, 3), "room",
                           base_angle + (0 if across else 90)))
    return out


def _own_codes(plan, texts, kind: str, known: dict[int, str]) -> dict[int, str]:
    """Marks such as A, B or 1, 2 beside the openings, if they clearly are the tags.

    That is when nearly every opening of the kind has one and equal marks mean equal widths.
    """
    wanted = [n for n, o in enumerate(plan.openings) if o.kind == kind and n not in known]
    codes = [
        (i.text.strip().upper(), p) for i, p in texts
        if i.layer == TEXT and i.text.strip() and _CODE.match(i.text.strip())
    ]
    pairs = sorted(
        (plan.openings[n].footprint.distance(p), n, c)
        for n in wanted for c, (_, p) in enumerate(codes)
    )
    found: dict[int, str] = {}
    used: set[int] = set()
    for distance, n, c in pairs:
        if distance < 1.0 and n not in found and c not in used:
            found[n] = codes[c][0]
            used.add(c)
    if len(wanted) < 2 or len(found) < 0.8 * len(wanted):
        return {}
    widths: dict[str, list[float]] = defaultdict(list)
    for n, code in found.items():
        widths[code].append(plan.openings[n].width)
    if any(max(w) - min(w) > 0.03 for w in widths.values()):
        return {}
    return found


def _numbered(plan, texts: list[tuple[Item, Point]]) -> list[tuple[cad.Opening, str, str]]:
    """(opening, tag, kind): the drawing's own tags where it has them, else D1, W1, V1."""
    own: dict[int, str] = {}
    pairs = sorted(
        (o.footprint.distance(p), n, i)
        for n, o in enumerate(plan.openings)
        for i, (item, p) in enumerate(texts)
        if _TAG.match(item.text.strip())
        and bool(re.match(r"(?:D|SD|FD|MD)", item.text.strip(), re.I)) == (o.kind == "door")
    )
    used: set[int] = set()
    for distance, n, i in pairs:
        if distance < 1.2 and n not in own and i not in used:
            own[n] = texts[i][0].text.strip().upper().replace(" ", "")
            used.add(i)
    for kind in ("door", "window"):
        own.update(_own_codes(plan, texts, kind, own))
    kinds = [
        "door" if o.kind == "door" else
        "ventilator" if round(o.width * 1000) <= _VENT_WIDTH else "window"
        for o in plan.openings
    ]
    sizes: dict[str, list[float]] = {}
    for letter, kind in (("D", "door"), ("W", "window"), ("V", "ventilator")):
        widths = sorted(
            (o.width * 1000 for n, o in enumerate(plan.openings)
             if kinds[n] == kind and n not in own), reverse=True
        )
        groups: list[float] = []
        for width in widths:
            if not groups or groups[-1] - width > 12:
                groups.append(width)
        sizes[letter] = groups
    taken = set(own.values())
    names: dict[tuple[str, int], str] = {}
    for letter, groups in sizes.items():
        number = 0
        for index in range(len(groups)):
            number += 1
            while f"{letter}{number}" in taken:
                number += 1
            names[letter, index] = f"{letter}{number}"
    out = []
    for n, opening in enumerate(plan.openings):
        if n in own:
            out.append((opening, own[n], kinds[n]))
            continue
        letter = {"door": "D", "window": "W", "ventilator": "V"}[kinds[n]]
        width = opening.width * 1000
        index = next(i for i, g in enumerate(sizes[letter]) if g - width <= 12)
        out.append((opening, names[letter, index], kinds[n]))
    return out


def _schedule(tagged, units: str) -> tuple[list[dict], list[str]]:
    groups: dict[tuple[str, str], list] = defaultdict(list)
    kinds = defaultdict(set)
    for opening, tag, kind in tagged:
        groups[tag, kind].append(opening.width * 1000)
        kinds[tag].add(kind)
    rows = []
    doubts = [f"Tag {tag} is used for different kinds of openings."
              for tag, found in kinds.items() if len(found) > 1]
    door_height, window_sill, window_head, vent_sill = _HEIGHTS[units]
    order = {"door": 0, "window": 1, "ventilator": 2}
    for (tag, kind), widths in groups.items():
        if max(widths) - min(widths) > 25:
            doubts.append(f"Tag {tag} is used for openings of different widths "
                          f"({min(widths):.0f} to {max(widths):.0f} mm).")
        sill = {"door": 0, "window": window_sill, "ventilator": vent_sill}[kind]
        head = door_height if kind == "door" else window_head
        rows.append({
            "tag": tag, "kind": kind, "width": round(sum(widths) / len(widths), 1),
            "height": head - sill, "sill": sill, "count": len(widths),
        })
    rows.sort(key=lambda r: (order[r["kind"]], len(r["tag"]), r["tag"]))
    return rows, doubts


def _area_text(area: float, units: str) -> str:
    return f"{area / 0.09290304:.1f} sq ft" if units == "ft" else f"{area:.2f} sq m"


def mark_plan(plan: cad.Layout, items: list[Item], k: float, origin: Pt, units: str) -> dict:
    """``k`` is drawing units per metre and ``origin`` where the plan's 0,0 lies in them."""
    if not plan.runs:
        return _empty()
    angle = _main_angle(plan.runs)
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def level(shape):
        return affinity.rotate(shape, -angle, origin=(0, 0))

    def to_plan(p: Pt) -> Pt:  # drawing units -> metres, turned so walls run along x and y
        x, y = (p[0] - origin[0]) / k, (p[1] - origin[1]) / k
        return x * cos + y * sin, -x * sin + y * cos

    def turn(x: float, y: float) -> Pt:  # and back
        return (x * cos - y * sin) * k + origin[0], (x * sin + y * cos) * k + origin[1]

    filled = level(plan.filled)
    found, broken = _rooms(plan)
    rooms = [level(r) for r in found]
    x0, y0, x1, y1 = filled.bounds
    height = min(0.25, max(0.09, 0.0125 * max(x1 - x0, y1 - y0)))

    texts = [(i, Point(to_plan(i.text_center()))) for i in items if i.kind == "text" and i.h > 0]
    shapes, sizes, weights = [], [], []  # what new marks should avoid, how much it matters
    old: list = []
    reach = (x0 - 12, y0 - 12, x1 + 12, y1 + 12)
    for item in items:
        points = [to_plan(p) for p in _corners(item)]
        if all(x < reach[0] or y < reach[1] or x > reach[2] or y > reach[3] for x, y in points):
            continue  # no mark goes that far from the building
        drawn = LineString(points) if len(points) > 1 else Point(points[0])
        if item.layer == DIMS:
            old.append(drawn.envelope)
        size, weight = (0.03, 30) if item.kind == "text" else (
            0.01, 6 if item.layer == DOOR else 5)
        flat = item.kind == "text" or item.layer == DOOR
        shapes.append(drawn.envelope if flat else drawn)
        sizes.append(size)
        weights.append(weight)
    # All at once: a coloured plan has 40,000 lines of furniture.
    boxes = list(zip(shapely.buffer(np.array(shapes, dtype=object), np.array(sizes)), weights))
    busy = STRtree([b for b, _ in boxes])
    around = filled.envelope.buffer(4)
    old_marks = [s for s in old if around.contains(s)]

    close = filled.envelope.buffer(1.2)
    inner = filled.envelope
    notes = [
        LineString([to_plan(p) for p in _corners(i)]).envelope for i, p in texts
        if i.layer != DIMS and close.contains(p) and not inner.contains(p)
    ]

    def floor(view, building) -> float:
        """Rows start clear of the building and of the sizes and notes already there."""
        bottom = building.bounds[1]
        left, right = building.bounds[0], building.bounds[2]
        below = [
            b[1] for b in (view(s).bounds for s in old_marks + notes)
            if b[1] < bottom and b[2] > left and b[0] < right
        ]
        return min([bottom, *below])

    shapes = {"filled": filled, "openings": [level(o.footprint) for o in plan.openings]}
    dims = _outside_rows(shapes, rooms, turn, floor, height, units, angle)

    labels, plain, written_zones = [], [], []
    for room in rooms:
        inside = [i for i, p in texts if room.contains(p)]
        sized = any(parse_room_size(i.text) for i in inside)
        if not sized:
            plain.append(room)
        names = [
            i for i in inside if i.layer == TEXT and _ROOM_WORDS.search(i.text)
            and len(i.text) <= 40 and not re.search(r"\d\s*[\"'’”]|\d\s*mm", i.text)
        ]
        big = max((i.h for i in names), default=0)
        names = [i for i in names if i.h > 0.75 * big]
        label, spot = _room_label(room, names, boxes, busy, height, units, turn, to_plan)
        labels.append(label)
        written_zones.append((spot, 30))
    boxes += written_zones  # later marks keep clear of the areas
    busy = STRtree([b for b, _ in boxes])
    dims += _room_dims(plain, busy, boxes, turn, units, angle, height)

    raw_texts = [
        (i, Point((c[0] - origin[0]) / k, (c[1] - origin[1]) / k))
        for i, _ in texts for c in [i.text_center()]
    ]
    tagged = _numbered(plan, raw_texts)
    tags = []
    placed: list = []
    written = {
        n for n, (o, tag, _) in enumerate(tagged)
        for i, p in raw_texts
        if i.text.strip().upper().replace(" ", "") == tag and o.footprint.distance(p) < 1.2
    }
    for n, (opening, tag, kind) in enumerate(tagged):
        at, normal = _tag_place(level(opening.footprint), kind, filled, rooms, boxes, busy,
                                height, placed)
        placed.append(Point(at).buffer(1.6 * height))
        tags.append({
            "at": turn(*at), "text": tag, "kind": kind, "own": n in written,
            "opening": next(i for i, o in enumerate(plan.openings) if o is opening),
            "width": round(opening.width * 1000, 1),
        })
    schedule, doubts = _schedule(tagged, units)
    if broken:
        doubts.append(f"{broken} room(s) have a small break in a wall line. The break was closed "
                      "to measure the room.")
    right = max([x1, *(b.bounds[2] for b in old_marks)]) + 16 * height
    out = {
        "units": units, "h": height * k, "angle": angle,
        "dims": [asdict(d) for d in dims], "tags": tags, "rooms": labels,
        "schedule": schedule, "schedule_at": turn(right, y1), "warnings": doubts,
        "total_area": round(sum(r.area for r in rooms), 3),
        "size": [round((x1 - x0) * 1000, 1), round((y1 - y0) * 1000, 1)],
    }
    return out | {"table": table_rows(out)}


def _empty() -> dict:
    return {"units": "mm", "h": 0, "angle": 0, "dims": [], "tags": [],
            "rooms": [], "schedule": [], "schedule_at": [0, 0], "table": [], "warnings": [],
            "total_area": 0, "size": [0, 0]}


def _corners(item: Item) -> list[Pt]:
    if item.kind != "text":
        return item.outline_points()
    a = math.radians(item.rot)
    (x, y), c, s = item.pts[0], math.cos(a), math.sin(a)
    return [
        (x + u * c - v * s, y + u * s + v * c)
        for u, v in ((0, 0), (item.w, 0), (item.w, item.h), (0, item.h))
    ]


def _clash(zone, boxes, busy) -> float:
    return sum(
        boxes[j][1] * zone.intersection(boxes[j][0]).area
        for j in busy.query(zone, predicate="intersects")
    )


def _room_label(room, names, boxes, busy, height, units, turn, to_plan) -> tuple[dict, Polygon]:
    """Area written under the room's own name, or in a clear spot if it has none."""
    text = _area_text(room.area, units)
    title = " + ".join(dict.fromkeys(i.text.strip() for i in names))
    if len(names) > 1:  # one open space: the area belongs to all of the names in it
        text = f"{title}: {text}"
    name = names[0] if len(names) == 1 else None
    w, h = len(text) * 0.62 * height / 2, 0.75 * height
    if name:
        cx = to_plan(name.text_center())[0]
        _, top = to_plan(name.text_center())
        spots = [(cx, top - n * 0.9 * height) for n in range(2, 14)]
        spots += [(cx, top + n * 0.9 * height) for n in range(2, 8)]
    else:
        c = room.representative_point()
        spots = [(c.x, c.y)]
    x0, y0, x1, y1 = room.bounds
    spots += [
        (x0 + (x1 - x0) * i / 8, y0 + (y1 - y0) * j / 8) for i in range(1, 8) for j in range(1, 8)
    ]
    best = None
    for n, (x, y) in enumerate(spots):
        zone = box(x - w, y - h, x + w, y + h)
        if not room.contains(zone):
            continue
        score = _clash(zone, boxes, busy) + 0.004 * n
        if best is None or score < best[0]:
            best = (score, x, y)
    if best is None:
        c = room.representative_point()
        best = (0, c.x, c.y)
    return {
        "at": turn(best[1], best[2]), "text": text, "area": round(room.area, 4),
        "name": title,
        "outline": [turn(*p) for p in room.exterior.coords],
    }, box(best[1] - w, best[2] - h, best[1] + w, best[2] + h)


def _tag_place(shape, kind, filled, rooms, boxes, busy, height, placed):
    """Windows are tagged outside the wall, doors beside the opening."""
    x0, y0, x1, y1 = shape.bounds
    c = shape.centroid
    normal = (0, 1) if x1 - x0 > y1 - y0 else (1, 0)
    half = min(x1 - x0, y1 - y0) / 2
    building = Polygon(filled.exterior) if isinstance(filled, Polygon) else filled.convex_hull
    best = None
    for sign in (1, -1):
        for reach in (1.9, 2.6, 3.6):
            for shift in (0, 0.25, -0.25):
                gap = half + reach * height
                along = shift * max(x1 - x0, y1 - y0)
                x = c.x + sign * normal[0] * gap + normal[1] * along
                y = c.y + sign * normal[1] * gap + normal[0] * along
                zone = Point(x, y).buffer(1.25 * height)
                score = _clash(zone, boxes, busy) + 0.02 * reach + 0.05 * abs(shift)
                score += 50 * zone.intersection(filled).area
                score += 60 * sum(zone.intersection(p).area for p in placed)
                if kind != "door" and building.contains(Point(x, y)):
                    score += 0.5
                if best is None or score < best[0]:
                    best = (score, (x, y))
    return best[1], normal


# --------------------------------------------------------------------------- #
# Writing the marks into a DXF
# --------------------------------------------------------------------------- #


def table_rows(marks: dict) -> list[list[str]]:
    units = marks["units"]

    def size(mm):
        return format_length(mm, units)

    rows = [["TAG", "TYPE", "WIDTH", "HEIGHT*", "SILL*", "NOS"]]
    for r in marks["schedule"]:
        rows.append([r["tag"], r["kind"].upper(), size(r["width"]), size(r["height"]),
                     size(r["sill"]) if r["sill"] else "-", str(r["count"])])
    return rows


def draw(doc, marks: dict, at, k: float) -> None:
    """Add the marks as real dimensions and text. ``at`` maps drawing points into the file."""
    space = doc.modelspace()
    h = marks["h"] * k
    for name, color in MARK_LAYERS.items():
        if name not in doc.layers:
            doc.layers.add(name, color=color)
    if "MARK" not in doc.dimstyles:
        style = doc.dimstyles.new("MARK")
        style.dxf.dimtxt, style.dxf.dimasz, style.dxf.dimtsz = h, 0.7 * h, 0.6 * h
        style.dxf.dimexo, style.dxf.dimexe, style.dxf.dimgap = 0.8 * h, 0.8 * h, 0.4 * h
        style.dxf.dimtad, style.dxf.dimtih, style.dxf.dimtoh = 1, 0, 0
        style.dxf.dimscale, style.dxf.dimdec, style.dxf.dimzin = 1, 0, 8
        style.dxf.dimclrd = style.dxf.dimclre = style.dxf.dimclrt = 0  # colour of the layer
    for dim in marks["dims"]:
        a, b, line = at(dim["a"]), at(dim["b"]), at(dim["line"])
        turned = math.radians(dim["angle"])
        if (b[0] - a[0]) * math.cos(turned) + (b[1] - a[1]) * math.sin(turned) < 0:
            a, b = b, a  # keeps the number above its line, read from the bottom or the right
        space.add_linear_dim(
            base=line, p1=a, p2=b,
            location=at(dim["at"]) if dim.get("at") else None,
            angle=dim["angle"], text=dim["text"], dimstyle="MARK",
            dxfattribs={"layer": L_DIMS},
        ).render()
    for tag in marks["tags"]:
        if tag.get("own"):
            continue
        p = at(tag["at"])
        style = {"layer": L_TAGS}
        space.add_circle(p, 1.25 * h, dxfattribs=style)
        space.add_text(tag["text"], height=0.9 * h, dxfattribs=style).set_placement(
            p, align=TextEntityAlignment.MIDDLE_CENTER)
    for room in marks["rooms"]:
        space.add_text(room["text"], height=0.9 * h, dxfattribs={"layer": L_ROOMS}) \
            .set_placement(at(room["at"]), align=TextEntityAlignment.MIDDLE_CENTER)
    if marks["schedule"]:
        _draw_table(space, marks, at(marks["schedule_at"]), h)


def _draw_table(space, marks: dict, corner: Pt, h: float) -> None:
    rows = table_rows(marks)
    widths = [max(len(row[i]) for row in rows) * 0.95 * h + 1.6 * h for i in range(6)]
    tall, (x, y) = 2.2 * h, corner
    style = {"layer": L_TABLE}
    space.add_text("DOOR AND WINDOW SCHEDULE", height=1.2 * h, dxfattribs=style) \
        .set_placement((x, y + 0.8 * h), align=TextEntityAlignment.LEFT)
    for n in range(len(rows) + 1):
        space.add_line((x, y - n * tall), (x + sum(widths), y - n * tall), dxfattribs=style)
    edge = x
    for i, width in enumerate([*widths, 0]):
        space.add_line((edge, y), (edge, y - len(rows) * tall), dxfattribs=style)
        if i < 6:
            for n, row in enumerate(rows):
                space.add_text(row[i], height=h, dxfattribs=style).set_placement(
                    (edge + width / 2, y - (n + 0.5) * tall),
                    align=TextEntityAlignment.MIDDLE_CENTER)
        edge += width
    note = space.add_mtext(
        "* Heights and sills are standard sizes. A floor plan does not show them, so confirm.",
        dxfattribs=style | {"char_height": 0.8 * h, "width": sum(widths)})
    note.set_location((x, y - len(rows) * tall - 0.8 * h),
                      attachment_point=MTextEntityAlignment.TOP_LEFT)
