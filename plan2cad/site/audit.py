"""Looks a floor plan over the way a careful senior does, by rules. Nothing leaves the computer.

A finding is a mistake (True) when the drawing contradicts itself, and a question (None) when
only a person can say if it was meant.
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from ezdxf.lldxf.const import DXFError
from shapely.geometry import LineString, Point, Polygon, box

from .. import compare, convert, dwg, dxf_reader, marking, scale
from ..model import DIMS, DOOR, TEXT, WALL, WINDOW, DrawingError, Item, item_from_dict
from . import rooms
from .drawing import Drawing

BAD, ASK = "#c8372d", "#b36b00"
KINDS = {"size": "Written sizes", "room": "Rooms", "door": "Doors and windows", "wall": "Walls",
         "stair": "Stairs", "word": "Words", "file": "The CAD file"}
_AREA = re.compile(r"(\d{1,4}(?:[.,]\d+)?)\s*"
                   r"(sq\.?\s*m(?:t|tr|ts)?\b|sqm|m2|m²|sq\.?\s*f(?:ee)?t|sft)", re.I)
_TAG = re.compile(r"^(MD|FD|SD|GD|DW|KW|D|W|V)\s?[-.]?\s?(\d{1,2})\s?([A-Z]?)$", re.I)
_WORDS = set("""
living drawing dining bedroom bathroom kitchen toilet balcony terrace verandah veranda passage
lobby corridor foyer entrance entry staircase stairs stair landing store storage pantry utility
wash powder master guest children parents study library office cabin meeting conference reception
waiting lounge family sitting dressing wardrobe closet parking garage porch garden lawn courtyard
chowk shaft duct lift elevator electrical meter pump water tank overhead underground septic
soak pit compound wall gate road common plot margin setback building section elevation ground
first second third fourth fifth floor basement stilt roof slab beam column footing plinth lintel
chajja parapet railing window door ventilator sliding folding schedule legend scale north drawn
checked approved architect architects engineer engineers consultant project client title drawing
sheet number revision date notes general dimensions dimension level levels finished structural
concrete brick masonry plaster flooring marble granite kota stone vitrified ceramic tiles tile
paint glass aluminium aluminum wooden steel plywood laminate typical detail details layout
furniture existing proposed demolished lining stain stained master plaster showroom gallery
service services servant driver security workshop laundry gymnasium swimming temple mandir pooja
puja area total carpet built super height width depth length thick thickness inside outside
centre center clear opening niche counter platform sink refrigerator machine washing shower
basin mirror cupboard loft fixed upper lower landscape planter seating deck exhaust kitchenette
separate dinning_ lining living leaving dinner parting packing marking planner planning planting
stare
""".split())
_WORDS = {w for w in _WORDS if not w.endswith("_")}
# Real words that are one letter away from one above. None of them is a mistake.
_REAL = _WORDS | set("""
build builds built close closes closed closest clean cleaner cleaning stud studs study studio
storey storeys story stories stars start starts state states stage stack stairway stairwell
square squares share shared shade shaded shape shapes sharp shown shows shower showers short
steep steel sheep sheer sheets sleet sweet wells walls walks hall halls water waste wastes
later latest lifts lighting light lights right rights eight height heights weight weights
bride bridge bricks block blocks black blank plane planes plant plants plank planks place places
plate plates point points paint paints print prints pipes piles tiler tiles title titles tilt
sites sited sizes seats seating heating hearing bearing bearings bedding beading reading ending
grade grades trade gated gates grate grates grand ground grounds round rounds around found
sounds bound bounds bounded boundary seven never lever levers cover covers covered lower layer
layers later laser floor flood flooded floods gloss class grass brass glazed glazing gazed
range ranges orange change changes changed channel channels handle handles panel panels
front frond fronts drain drains drained train trains rain draws drawer drawers crown brown
clears cleared opens opened spanning spinning scanning
sinks links drink drinks corner corners counter counters centred centered center centers
entire entry enter enters outer inner timer timber timbers fence fences hedge ledge ledges
ridge ridges bench benches porches batch match patch hatch hatched hatches latch
notes noted voted dated gates gated rated plots plotted slope slopes sloped slots
offer officer officers offset offsets fixed mixed boxed filed filled tiled rolled folded holding
moulding molding welding wielding siding hiding riding sitting fitting fittings setting settings
cutting putting letting getting betting meeting melting heated treated created
passes passed passing parks parked parker partly party parts parties
stoned stones stored stores storage staged tanks thank thanks banks ranks
chart charts chair chairs chains cabins cables cable tables table stable
greens green screed screen screens street streets tree trees three threes
""".split())


@dataclass
class Finding:
    kind: str
    sure: bool | None
    text: str
    why: str
    at: Polygon | None = None  # in metres, on the plan
    count: int = 1


@dataclass
class Sheet:
    name: str
    items: list[Item]
    found: dict
    at: object  # a point of the drawing in metres
    k: float  # metres of one unit
    plan: rooms.Plan | None
    findings: list[Finding]
    passed: list[str]
    turn: float = 0.0


def run(content: bytes, name: str, page: int = 0) -> list[Sheet]:
    """Every floor plan of a file, or one page of it."""
    first = convert.read(content, name, page)
    out = [_sheet(first, name, content)]
    if not page and len(first.get("floors") or []) > 1:
        for f in [f for f in first["floors"] if f["page"] != first["page"]][:3]:
            try:
                out.append(_sheet(convert.read(content, name, f["page"]), name, content))
            except DrawingError:
                continue
    _between(out)
    return out


def _sheet(found: dict, name: str, content: bytes) -> Sheet:
    mm = found["scale"]["mm_per_unit"]
    if not mm:
        raise DrawingError("The size of this plan is not known, so nothing can be measured. Open "
                           "it in Paper or PDF to CAD first and set one size.")
    try:
        plan = rooms.of(found)
        at, turn = plan.at, math.degrees(math.atan2(plan.turn[1], plan.turn[0]))
    except DrawingError:
        plan, turn = None, 0.0

        def at(p):
            return p[0] * mm / 1000, p[1] * mm / 1000
    items = [item_from_dict(i) for i in found["items"]]
    title = f"Page {found['page']}" if found.get("pages", 1) > 1 else "The plan"
    s = Sheet(title, items, found, at, mm / 1000, plan, [], [], turn)
    for look in (_sizes, _sums, _names, _room_sizes, _doors, _tags, _walls, _steps, _spelling,
                 _words_on_words, _tiny):
        look(s)
    if name.lower().endswith((".dxf", ".dwg")):
        _file(s, dwg.to_dxf(content) if name.lower().endswith(".dwg") else content)
    s.findings.sort(key=lambda f: (f.sure is None, list(KINDS).index(f.kind)))
    return s


def _box(points, grow=0.15) -> Polygon:
    p = np.asarray(points, float)
    (x0, y0), (x1, y1) = p.min(0), p.max(0)
    return box(x0 - grow, y0 - grow, x1 + grow, y1 + grow)


def _word_box(s: Sheet, item: Item, share=1.0) -> Polygon:
    a = math.radians(item.rot)
    (x, y), w, h = item.pts[0], item.w * share, item.h
    c, n = math.cos(a), math.sin(a)
    return Polygon([s.at((x + u * c - v * n, y + u * n + v * c))
                    for u, v in ((0, 0), (w, 0), (w, h), (0, h))])


def _texts(s: Sheet) -> list[Item]:
    return [i for i in s.items if i.kind == "text" and i.text.strip() and i.h > 0]


def _say(mm: float, s: Sheet) -> str:
    if s.found["units"] == "ft":
        inch = round(mm / 25.4 * 2) / 2
        ft, rest = divmod(inch, 12)
        return f"{ft:.0f}'-{rest:g}\""
    return f"{mm:,.0f} mm"


# --------------------------------------------------------------------------- #
# Written sizes
# --------------------------------------------------------------------------- #


def _sizes(s: Sheet) -> None:
    dims = s.found["dimensions"]
    if not dims:
        s.findings.append(Finding("size", None, "No written size could be matched with a line",
                                  "The plan may have none, or they are part of a picture"))
        return
    good = sum(d["ok"] for d in dims)
    feet = s.found["units"] == "ft"
    # Where the numbers always stand in the middle, one that does not has the wrong value.
    centred = sum(d["off"] < 0.15 for d in dims if d["ok"]) >= max(5, 0.85 * good)
    odd = [d for d in dims if d["ok"] and centred and d["off"] > 0.3 and d["middle"][0] < 0.1
           and 0.75 < d["middle"][1] / d["written"] < 1.33
           and abs(d["middle"][1] - d["written"]) > max(20, 0.004 * d["written"])]
    for d in odd:
        d["ok"], d["measured"] = False, d["middle"][1]
    good -= len(odd)
    wrong = [d for d in dims if not d["ok"] and
             abs(d["written"] - d["measured"]) > 2 + _grain(d["text"], d["written"], feet) / 2]
    misread = {id(d) for d in _misread(s, wrong, feet)}
    wrong = [d for d in wrong if id(d) not in misread]
    # Many numbers wrong by the same share: a part drawn at another scale.
    shares = [d["measured"] / d["written"] for d in wrong]
    for share in shares:
        group = [d for d, v in zip(wrong, shares) if abs(v / share - 1) < 0.006]
        if len(group) >= 3 and abs(share - 1) > 0.02:
            wrong = [d for d in wrong if d not in group]
            s.findings.append(Finding(
                "size", None, f"{len(group)} sizes fit only if their part of the sheet is drawn "
                f"{share:.2f} times as large", "Is that part at another scale?",
                _box([s.at(p) for d in group for p in d["line"]]), len(group)))
            break
    sure = s.found["scale"]["proven"] and good >= 3
    # A sheet often holds details at other scales. There the sizes beside are wrong too.
    mid = np.array([np.mean([s.at(p) for p in d["line"]], axis=0) for d in dims])
    bad = {id(d) for d in wrong}
    apart, alone = [], []
    for d in wrong:
        n = next(k for k, e in enumerate(dims) if e is d)
        near = np.argsort(np.hypot(*(mid - mid[n]).T))
        beside = [dims[k] for k in near if k != n][:6]
        share = sum(id(e) not in bad and e["ok"] for e in beside) / max(len(beside), 1)
        (alone if share >= 0.5 else apart).append((d, share))
    if len(apart) > 2:
        s.findings.append(Finding(
            "size", None, f"{len(apart)} sizes do not fit the scale of the plan",
            "They stand together, so that part may be a detail at another scale", None, len(apart)))
    else:
        alone += apart
    for d, share in alone:
        off = d["written"] - d["measured"]
        s.findings.append(Finding(
            "size", True if sure and share >= 0.66 else None,
            f'"{d["text"]}" is written, but the line is {_say(d["measured"], s)} long',
            f"{abs(off):,.0f} mm too {'much' if off > 0 else 'little'}",
            _box([s.at(p) for p in d["line"]])))
    if good:
        s.passed.append(f"{good} written sizes fit their lines")


def _misread(s: Sheet, wrong: list[dict], feet: bool) -> list[dict]:
    """Those of ``wrong`` where the number may only have been read with a line that is not its own.

    A size line has a tick, an arrow or an extension line at both ends. And when another line
    at the number has two such marks as far apart as it says, the number is right.
    """
    segments = [seg for i in s.items if i.kind == "poly" for seg in i.segments()
                if math.dist(*seg) > 0.5]
    texts = {i.id: i for i in s.items if i.kind == "text"}
    if not wrong or not segments:
        return []
    ends = np.array(segments, dtype=float)
    tree = shapely.STRtree(shapely.linestrings(ends))
    # Details beside the plans are often drawn at no scale at all.
    plans = shapely.union_all([box(*a["box"]) for a in s.found["areas"]]).buffer(8 / s.k)
    leaves = shapely.union_all([LineString(seg) for i in s.items if i.layer == DOOR
                                and i.kind == "poly" for seg in i.segments()])

    def leaf(d) -> bool:  # 620 at a door: the width of its leaf
        return d["text"].isdigit() and 500 <= d["written"] <= 1250 and bool(
            leaves.distance(Point(texts[d["id"]].text_center())) * s.k <= 0.5)

    return [d for d in wrong if d["id"] in texts and (
        leaf(d) or not (plans.is_empty or plans.contains(LineString(d["line"])))
        or not _own_line(d, texts[d["id"]], ends, tree, 1000 * s.k, feet))]


def _own_line(d: dict, text: Item, ends, tree, unit: float, feet: bool) -> bool:
    """Whether the number stands at this line for sure. ``unit``: mm for one unit of paper."""
    a, b = (np.array(p, dtype=float) for p in d["line"])
    size = float(np.hypot(*(b - a)))
    if not size:
        return False
    way = (b - a) / size
    middle = np.array(text.text_center(), dtype=float)
    real, high = d["written"] / unit, max(text.h, 1.0)
    reach = 0.7 * max(real, size) + high
    near = tree.query(LineString([middle - reach * way, middle + reach * way]).buffer(2 * high))
    # Along the size line and across it, from the middle of the number.
    turn = np.array([way, [-way[1], way[0]]]).T
    p, q = (ends[near, 0] - middle) @ turn, (ends[near, 1] - middle) @ turn
    step = q - p
    level = np.abs(step[:, 1]) <= 0.02 * np.hypot(*step.T)

    def marks(axis: float) -> np.ndarray:
        """Where lines in another direction meet the line at ``axis``."""
        low, high = np.minimum(p[:, 1], q[:, 1]), np.maximum(p[:, 1], q[:, 1])
        met = ~level & (low <= axis + 0.4) & (high >= axis - 0.4)
        t = np.clip((axis - p[met, 1]) / step[met, 1], 0, 1)
        return p[met, 0] + t * step[met, 0]

    off = max((2 + _grain(d["text"], d["written"], feet) / 2) / unit + 0.05,
              min(0.01 * real, 13 / unit))
    least = max(0.6, 0.006 * size)
    line = (np.array([a, b]) - middle) @ turn
    at = marks(float(line[0, 1]))
    if any(not (np.abs(at - end) <= least).any() for end in line[:, 0]):
        return False
    aside = abs(d["off"]) * size + 0.04 * real  # another line needs the number as well centred
    for axis in np.unique(p[level, 1].round(1)):
        at = np.unique(marks(axis).round(2))
        own = level & (np.abs(p[:, 1] - axis) <= 0.1)
        for left in at[at < 0]:
            for right in at[np.abs(at - left - real) <= off]:
                if abs(left + right) / 2 <= aside:
                    ends_of = np.sort(np.c_[p[own, 0], q[own, 0]], axis=1).clip(left, right)
                    if np.ptp(ends_of, axis=1).sum() >= 0.25 * real:
                        return False
    return True


def _grain(text: str, value: float, feet: bool) -> float:
    """How finely a size is written, in mm."""
    if feet:
        return 25.4 / 8 if "/" in text or re.search("[⅛⅜⅝⅞¼½¾]", text) else 25.4
    after = re.search(r"\d[.,](\d+)", text)
    number = re.search(r"\d+(?:[.,]\d+)?", text)
    if not after or not number:
        plain = float(number[0]) if number else value
        return max(1.0, value / plain) if plain else 1.0
    unit = value / max(float(number[0].replace(",", ".")), 1e-9)
    return max(1.0, unit * 10 ** -len(after[1]))


def _sums(s: Sheet) -> None:
    """Sizes in a row against the size of the whole beside them."""
    feet = s.found["units"] == "ft"
    rows = []
    for d in s.found["dimensions"]:
        a, b = (np.array(s.at(p)) * 1000 for p in d["line"])
        v = b - a
        length = float(np.hypot(*v))
        if length < 1:
            continue
        v /= length
        if v[0] < -1e-6 or abs(v[0]) <= 1e-6 and v[1] < 0:
            a, b, v = b, a, -v
        rows.append((v, float(a @ v), float(b @ v), float(a @ (-v[1], v[0])), d))
    count = 0
    for v, a, b, off, whole in rows:
        parts = defaultdict(list)
        for w, c, d, o, one in rows:
            if one is not whole and abs(v @ w) > 0.9999 and c > a - 30 and d < b + 30 \
                    and d - c < b - a - 100 and abs(o - off) < 4000:
                parts[round(o / 100)].append((c, d, one))
        for row in parts.values():
            row.sort(key=lambda r: r[0])
            at, used = a, []
            for c, d, one in row:
                if abs(c - at) < 15:
                    used.append(one)
                    at = d
            if len(used) < 2 or abs(at - b) > 15 or not all(u["ok"] for u in (*used, whole)):
                continue
            count += 1
            total = sum(u["written"] for u in used)
            slack = 1.5 + sum(_grain(u["text"], u["written"], feet) for u in (*used, whole)) / 2
            if abs(total - whole["written"]) > slack:
                s.findings.append(Finding(
                    "size", True, f"The {len(used)} sizes in a row add up to {_say(total, s)}, "
                    f'the whole says "{whole["text"]}"',
                    f"{abs(total - whole['written']):,.0f} mm apart",
                    _box([s.at(p) for p in whole["line"]])))
            break
    if count and not any("in a row" in f.text for f in s.findings):
        s.passed.append(f"{count} rows of sizes add up")


# --------------------------------------------------------------------------- #
# Rooms
# --------------------------------------------------------------------------- #


def _inside(s: Sheet, room: rooms.Room) -> list[Item]:
    return [i for i in _texts(s) if room.shape.contains(Point(s.at(i.text_center())))]


def _names(s: Sheet) -> None:
    if not s.plan or not s.plan.rooms:
        return
    named, bare, seen = [], [], defaultdict(list)
    for room in s.plan.rooms:
        words = [i for i in _inside(s, room) if marking._ROOM_WORDS.search(i.text)
                 or any(_near_word(w) for w in re.findall(r"[a-z]+", i.text.lower()))]
        (named if words else bare).append(room)
        for i in words:
            text = " ".join(i.text.upper().split())
            if re.search(r"[A-Z] ?-?\d{1,2}$", text) and not scale.parse_room_size(text):
                seen[text].append(room)
    twice = {text for text, group in seen.items() if len({id(r) for r in group}) > 1}
    kitchens = [r for r in s.plan.rooms if any(re.search(r"\bkit", i.text, re.I)
                                               for i in _inside(s, r))]
    # Every home of a floor with several has its own bed room 1.
    homes = len(twice) > 1 or len(kitchens) > 1
    for text, group in seen.items():
        if text in twice and not homes:
            s.findings.append(Finding("room", True, f'{len(group)} rooms are called "{text}"',
                                      "A number should be used once", group[1].shape))
    large = [r for r in bare if r.shape.area > 4 and not r.name.startswith("Stair")]
    if len(named) >= 3 and len(named) >= 2 * len(large):
        for room in large:
            s.findings.append(Finding("room", None, f"A room of {room.shape.area:.1f} sq m has "
                                      "no name", "", room.shape))
    if len(named) >= 3 and not large:
        s.passed.append("Every room has its name")
    if len(named) < 3:
        return
    shut = [r for r in named if r.kind not in ("shaft", "outside") and r.shape.area > 1.5
            and not any(o.kind != "window" for o in r.openings) and not _open_side(s.plan, r)]
    for room in shut:
        s.findings.append(Finding("door", None, f"{room.name} has no door", "Every other room "
                                  "can be entered" if len(shut) == 1 else "", room.shape))
    if not shut:
        s.passed.append("Every room can be entered")


def _open_side(plan: rooms.Plan, room: rooms.Room) -> bool:
    """A way in without a door: a stretch of the edge with no wall on it."""
    gone = room.shape.buffer(0.05, join_style="mitre").exterior.difference(plan.filled.buffer(0.02))
    return any(g.length > 0.6 for g in shapely.get_parts(gone))


def _room_sizes(s: Sheet) -> None:
    if not s.plan:
        return
    good, floors = 0, []
    for room in s.plan.rooms:
        x0, y0, x1, y1 = room.shape.bounds
        true = sorted(((x1 - x0) * 1000, (y1 - y0) * 1000))
        square = room.shape.area > 0.93 * room.shape.envelope.area
        for i in _inside(s, room):
            size = scale.parse_room_size(i.text)
            if size and square:
                tries = [sorted(v * f for v in size) for f in (1, 10, 1000)]
                best = min(tries, key=lambda t: sum(abs(math.log(max(a, 1) / b))
                                                    for a, b in zip(t, true)))
                off = max(abs(a - b) for a, b in zip(best, true))
                if off <= max(40.0, 0.012 * true[1]):
                    good += 1
                elif all(abs(math.log(max(a, 1) / b)) < 0.35 for a, b in zip(best, true)):
                    s.findings.append(Finding(
                        "room", True if off > 75 and s.found["scale"]["proven"] else None,
                        f'{room.name}: "{i.text.strip()}" is written, but it is '
                        f"{_say((x1 - x0) * 1000, s)} x {_say((y1 - y0) * 1000, s)}",
                        f"{off:,.0f} mm off, measured from wall to wall", _word_box(s, i)))
            area = _AREA.search(i.text)
            if area:
                value = float(area[1].replace(",", "."))
                if "f" in area[2].lower():
                    value *= 0.09290304
                last = 10 ** -len(re.split("[.,]", area[1])[1]) if re.search("[.,]", area[1]) \
                    else 1.0
                last *= 0.0929 if "f" in area[2].lower() else 1.0
                net = room.shape.area
                slack = 0.03 * net + last / 2
                if 0.6 < value / net < 1.6:
                    floors.append((room, i, value, net, slack, square))
    exact = [f for f in floors if abs(f[2] - f[3]) <= f[4]]
    # Some offices write the floor with half or all of the walls around it.
    walled = [f for f in floors if f not in exact and f[3] < f[2] <= f[4] + f[0].shape.buffer(
        0.24, join_style="mitre").area]
    if len(walled) >= 3 and len(walled) > 1.5 * len(exact):
        more = float(np.median([f[2] / f[3] for f in walled])) * 100 - 100
        s.findings.append(Finding(
            "room", None, f"The floors written in {len(walled)} rooms are about {more:.0f}% larger "
            "than from wall to wall", "Were the walls counted in?", None, 1))
        rest = [f for f in floors if f not in walled and f not in exact]
    else:
        rest = [f for f in floors if f not in exact]
        good += len(exact)
    for room, i, value, net, _, square in rest:
        s.findings.append(Finding(
            "room", True if abs(value / net - 1) > 0.08 and square and good else None,
            f'{room.name}: "{i.text.strip()[:40]}" is written, but its floor is {net:.2f} sq m',
            f"{abs(value / net - 1) * 100:.0f}% off", _word_box(s, i)))
    # One room off among many right ones is a mistake. Half of them off is a habit, or a room
    # that was read wrongly.
    said = [f for f in s.findings if "is written, but it" in f.text]
    if good < 2 * len(said):
        for f in said:
            f.sure = None
    if good:
        s.passed.append(f"{good} written room sizes are right")


# --------------------------------------------------------------------------- #
# Doors and windows
# --------------------------------------------------------------------------- #


def _doors(s: Sheet) -> None:
    if not s.plan:
        return
    hung = [o for o in s.plan.openings if o.swing is not None and o.swing.is_valid]
    hits = 0
    for n, a in enumerate(hung):
        for b in hung[:n]:
            both = a.swing.intersection(b.swing)
            if both.area > 0.08 and a.shape.distance(b.shape) > 0.05:
                hits += 1
                s.findings.append(Finding(
                    "door", None, "Two doors hit each other when both are open",
                    f"Doors of {_say(a.width * 1000, s)} and {_say(b.width * 1000, s)}",
                    both.envelope.buffer(0.15)))
    for o in hung:
        into = o.swing.buffer(-0.03).intersection(s.plan.walls)
        if into.area > 0.04:
            hits += 1
            s.findings.append(Finding("door", None, "A door cannot open fully, a wall is in its "
                                      "way", "", into.envelope.buffer(0.15)))
    if hung and not hits:
        s.passed.append(f"{len(hung)} doors open freely")
    dark = ("outside", "shaft", "room")
    for o in s.plan.openings:
        if o.kind != "window":
            continue
        beside = [r for r in s.plan.rooms if any(p is o for p in r.openings)]
        if len(beside) > 1 and not any(r.kind in dark for r in beside):
            s.findings.append(Finding(
                "door", None, f"A window lies between {beside[0].name} and {beside[1].name}",
                "Not to the open air", o.shape.buffer(0.2)))


def _tags(s: Sheet) -> None:
    """D1 must be the same door everywhere, also in the schedule."""
    s.found["tags"] = {}
    if not s.plan:
        return
    openings, tags, rows = s.plan.openings, [], []
    words = _texts(s)
    whole = s.plan.filled.envelope.buffer(0.6)
    for i in words:
        m = _TAG.match(i.text.strip())
        if not m:
            continue
        mark = f"{m[1]}{m[2]}{m[3]}".upper()
        spot = Point(s.at(i.text_center()))
        if whole.contains(spot):
            tags.append((mark, spot, i))
        else:  # a line of the schedule: its size stands beside it
            for j in words:
                far = (np.array(j.text_center()) - i.text_center()) / i.h
                size = scale.parse_room_size(j.text)
                if size and 0 < far[0] < 60 and abs(far[1]) < 0.7:
                    rows.append((mark, size[0], i))
                    break
    # Marks under each other are a schedule; a mark with a room size beside it is not.
    table = {}
    for mark, wide, i in rows:
        if any(other != mark and abs(j.pts[0][0] - i.pts[0][0]) < i.h
               and abs(j.pts[0][1] - i.pts[0][1]) < 8 * i.h for other, _, j in rows):
            table.setdefault(mark, wide)
    want = {"D": "door", "W": "window", "V": "window", "K": "window"}
    pairs = []
    for n, (mark, spot, _) in enumerate(tags):
        kind = "door" if mark[:2] in ("MD", "FD", "SD", "GD", "DW") else want.get(mark[0])
        for k, o in enumerate(openings):
            far = o.shape.distance(spot)
            if o.kind == kind and far < 1.0:
                pairs.append((far, n, k))
    taken_tags, taken, sizes = set(), set(), defaultdict(list)
    for _, n, k in sorted(pairs):
        if n not in taken_tags and k not in taken:
            taken_tags.add(n)
            taken.add(k)
            sizes[tags[n][0]].append(openings[k])
    s.found["tags"] = {m: [o.width for o in g] for m, g in sizes.items()}
    good = 0
    for mark, group in sorted(sizes.items()):
        wide = [o.width * 1000 for o in group]
        usual = float(np.median(wide))
        told = table.get(mark)
        if told and not abs(math.log(told / usual)) < 0.7:
            told = None
        aim = told or usual
        odd = [o for o, w in zip(group, wide) if abs(w - aim) > 40]
        clear = told or len(odd) == 1 and len(group) > 3
        for o in odd[:4]:
            s.findings.append(Finding(
                "door", True if clear else None,
                f"{mark} is {_say(o.width * 1000, s)} wide here, but "
                f"{_say(aim, s)} {'in the schedule' if told else 'elsewhere'}",
                "One mark must mean one size", o.shape.buffer(0.25)))
        good += len(group) - len(odd)
    if good:
        s.passed.append(f"{good} doors and windows fit their marks")
    bare = [o for k, o in enumerate(openings) if k not in taken]
    if len(taken) >= 4 and len(taken) >= 3 * len(bare):
        for o in bare:
            s.findings.append(Finding("door", None, f"A {o.kind} of {_say(o.width * 1000, s)} has "
                                      "no mark", "The others have one", o.shape.buffer(0.2)))


# --------------------------------------------------------------------------- #
# Walls and stairs
# --------------------------------------------------------------------------- #


def _walls(s: Sheet) -> None:
    lines = [(np.array(s.at(a)), np.array(s.at(b))) for i in s.items
             if i.layer == WALL and i.kind == "poly" and not i.filled for a, b in i.segments()]
    lines = [(a, b) for a, b in lines if np.hypot(*(b - a)) > 0.02]
    if len(lines) < 8:
        return
    gaps = [(far * s.k, np.array(s.at(p)), np.array(s.at(q)))
            for far, p, q, *_ in rooms.open_corners(s.items, 1000 * s.k)]
    apart = []  # both lines of a wall end at the same corner
    for g in sorted(gaps, key=lambda g: -g[0]):
        if all(np.hypot(*(g[1] - h[1])) > 0.4 for h in apart):
            apart.append(g)
    gaps = apart
    for far, p, q in gaps[:8]:
        s.findings.append(Finding("wall", True if len(gaps) < 4 else None,
                                  f"A wall corner is open by {far * 1000:.0f} mm",
                                  "Hatches and areas leak through it", _box([p, q], 0.25)))
    if len(gaps) > 8:
        s.findings.append(Finding("wall", None, f"{len(gaps) - 8} more wall corners are open", "",
                                  None, len(gaps) - 8))
    if not gaps:
        s.passed.append("Wall corners are closed")
    long = np.array([np.hypot(*(b - a)) for a, b in lines])
    turn = np.array([math.degrees(math.atan2(*(b - a)[::-1])) for a, b in lines])
    off = (turn + 45) % 90 - 45
    straight = long[np.abs(off) < 0.03].sum() / long.sum()
    skew = [(n, abs(off[n])) for n in range(len(lines))
            if 0.08 < abs(off[n]) < 1.5 and long[n] > 0.4
            and long[n] * math.sin(math.radians(abs(off[n]))) > 0.004]
    if straight > 0.85:
        seen: list[Point] = []
        for n, angle in sorted(skew, key=lambda v: -v[1]):
            mid = Point((lines[n][0] + lines[n][1]) / 2)
            if any(mid.distance(p) < 0.4 for p in seen):
                continue
            seen.append(mid)
            if len(seen) <= 6:
                by = long[n] * math.sin(math.radians(angle)) * 1000
                s.findings.append(Finding(
                    "wall", None, f"A wall is not quite straight: {angle:.1f}° off, {by:.0f} mm "
                    f"over {_say(long[n] * 1000, s)}", "All other walls are square",
                    _box(lines[n], 0.15)))
        if not seen:
            s.passed.append("Walls are square")


def _steps(s: Sheet) -> None:
    if not s.plan:
        return
    good = 0
    for stair in s.plan.stairs:
        for f in stair.flights:
            if len(f.lines) < 4:
                continue
            a, b = np.array(f.lines[0], float)
            d = (b - a) / max(np.hypot(*(b - a)), 1e-9)
            n = np.array([-d[1], d[0]])
            at = np.array([np.mean(np.array(line, float), axis=0) @ n for line in f.lines])
            gaps = np.abs(np.diff(at)) * 1000
            usual = float(np.median(gaps))
            odd = [g for g in gaps if abs(g - usual) > 12 and g < 1.6 * usual]
            if odd and len(odd) <= len(gaps) / 3 and 200 < usual < 400:
                s.findings.append(Finding(
                    "stair", True, f"The steps are not equal: {_say(odd[0], s)} among steps of "
                    f"{_say(usual, s)}", "Unequal steps make people fall",
                    _box([p for line in f.lines for p in line], 0.1)))
            elif not odd:
                good += 1
        # One step out of place cuts the flight in two where its line stands.
        for n, f in enumerate(stair.flights):
            for g in stair.flights[:n]:
                gap = _odd_line(s, f, g)
                if gap:
                    good = 0
                    s.findings.append(Finding(
                        "stair", True, f"The steps are not equal: {_say(gap[0], s)} among steps "
                        f"of {_say(gap[1], s)}", "Unequal steps make people fall",
                        _box([p for line in (*f.lines, *g.lines) for p in line], 0.1)))
    if good:
        s.passed.append("The steps of a flight are equal")


def _odd_line(s: Sheet, f, g) -> tuple[float, float] | None:
    """The odd and the usual step, in mm, where two flights are one with a step out of place."""
    if min(len(f.lines), len(g.lines)) < 3:
        return None
    a, b = np.array(f.lines[0], float)
    d = (b - a) / max(np.hypot(*(b - a)), 1e-9)
    n = np.array([-d[1], d[0]])

    def place(line):
        line = np.array(line, float)
        return float(line.mean(0) @ n) * 1000, *sorted(float(v) * 1000 for v in line @ d)

    one, two = sorted((sorted(place(v) for v in h.lines) for h in (f, g)), key=lambda r: r[0][0])
    step = float(np.median(np.diff([r[0] for r in one])))
    if not 200 < step < 400 or max(abs(one[0][k] - two[0][k]) for k in (1, 2)) > 30 \
            or abs(two[0][0] - one[-1][0] - 2 * step) > 5:
        return None
    for i in s.items:
        if i.kind != "poly":
            continue
        for p, q in i.segments():
            at = place((s.at(p), s.at(q)))
            if max(abs(at[k] - one[0][k]) for k in (1, 2)) < 30 and \
                    0.3 * step < at[0] - one[-1][0] < 1.7 * step and \
                    abs(at[0] - one[-1][0] - step) > 12:
                return at[0] - one[-1][0], step
    return None


# --------------------------------------------------------------------------- #
# Words
# --------------------------------------------------------------------------- #


def _near_word(word: str) -> str | None:
    """The word that was meant, if one letter is wrong, missing, extra or swapped."""
    if len(word) < 5 or word in _REAL or word.rstrip("s") in _WORDS or word + "s" in _WORDS:
        return None
    for tail in ("ed", "er", "ers", "ing", "ings", "ly", "al"):  # scaled, planner, doubling
        stem = word.removesuffix(tail)
        if stem != word and {stem, stem + "e", stem[:-1] if stem[-2:-1] == stem[-1:] else stem} & (
                _WORDS | _REAL):
            return None
    for known in _WORDS:
        if len(known) < 5 or known[0] != word[0] or abs(len(known) - len(word)) > 1:
            continue
        if len(known) == len(word):
            wrong = [n for n in range(len(word)) if word[n] != known[n]]
            if len(wrong) == 1 or len(wrong) == 2 and wrong[1] == wrong[0] + 1 and \
                    word[wrong[0]] == known[wrong[1]] and word[wrong[1]] == known[wrong[0]]:
                return known
        else:
            a, b = sorted((word, known), key=len)
            if any(b[:n] + b[n + 1:] == a for n in range(len(b))):
                return known
    return None


def _spelling(s: Sheet) -> None:
    read = s.found.get("type") in ("scan", "picture") or any("drawn as lines" in w for w in
                                                            s.found.get("warnings", []))
    if read:  # letters read from a picture may be wrong themselves
        return
    seen = {}
    for i in _texts(s):
        for word in re.findall(r"[A-Za-z]+", i.text):
            meant = _near_word(word.lower())
            if meant:
                seen.setdefault((word.upper(), meant), []).append(i)
    for (word, meant), where in seen.items():
        s.findings.append(Finding(
            "word", None, f'"{word}": is {meant.upper()} meant?',
            f"{len(where)} times" if len(where) > 1 else "", _word_box(s, where[0]).buffer(0.1),
            len(where)))


def _words_on_words(s: Sheet) -> None:
    words = [i for i in _texts(s) if i.w > 0 and len(i.text.strip()) > 1]
    if len(words) > 4000:
        return
    shapes = [_word_box(s, i, 0.9) for i in words]
    if not shapes:
        return
    a, b = shapely.STRtree(shapes).query(shapes, predicate="intersects")
    hits = []
    for n, m in zip(a, b):
        if n >= m:
            continue
        both = shapes[n].intersection(shapes[m]).area
        if both > 0.3 * min(shapes[n].area, shapes[m].area):
            same = words[n].text.strip() == words[m].text.strip()
            if not (same and Point(shapes[n].centroid).distance(shapes[m].centroid)
                    < 0.4 * words[n].h * s.k):  # bold letters are often written twice
                hits.append((n, m))
    for n, m in hits[:6]:
        s.findings.append(Finding(
            "word", None, f'"{words[n].text.strip()[:30]}" and "{words[m].text.strip()[:30]}" lie '
            "on each other", "Hard to read", shapes[n].union(shapes[m]).envelope.buffer(0.1)))
    if len(hits) > 6:
        s.findings.append(Finding("word", None, f"{len(hits) - 6} more words lie on each other",
                                  "", None, len(hits) - 6))
    if len(words) > 5 and not hits:
        s.passed.append("No words lie on each other")


def _tiny(s: Sheet) -> None:
    """Letters too small on paper. Only a PDF has a paper size."""
    if s.found.get("type") != "pdf" or not s.found.get("page_size"):
        return
    small = [i for i in _texts(s) if i.h * scale.MM_PER_POINT < 1.0]
    if len(small) > 3:
        first = min(small, key=lambda i: i.h)
        s.findings.append(Finding(
            "word", None, f"{len(small)} words are under 1 mm high on the paper",
            f"The smallest is {first.h * scale.MM_PER_POINT:.1f} mm. 1.8 mm or more reads well",
            _word_box(s, first).buffer(0.15), len(small)))


# --------------------------------------------------------------------------- #
# The CAD file
# --------------------------------------------------------------------------- #


def _file(s: Sheet, content: bytes) -> None:
    try:
        doc = dxf_reader.load(content)
    except (DrawingError, DXFError):
        return
    add = s.findings.append
    if not int(doc.header.get("$INSUNITS", 0) or 0):
        add(Finding("file", None, "The file does not say its unit",
                    "Set it with UNITS, or others open it 25 times too large"))
    space = [e for e in doc.modelspace() if e.dxftype() not in ("VIEWPORT",)]
    drawn = [e for e in space if e.dxftype() != "INSERT"]
    zero = sum(e.dxf.get("layer", "0") == "0" for e in drawn)
    if len(drawn) > 50 and zero > 0.3 * len(drawn):
        add(Finding("file", None, f"{zero} of {len(drawn)} objects are on layer 0",
                    "They cannot be switched off by kind", None, zero))
    typed = 0
    for e in space:
        if e.dxftype() == "DIMENSION":
            text = (e.dxf.get("text", "") or "").strip()
            if text not in ("", "<>", " ") and "<>" not in text and re.search(r"\d", text):
                typed += 1
    if typed:
        add(Finding("file", None, f"{typed} sizes were typed over the measured value",
                    "They do not change when the drawing does", None, typed))
    lost = [b.name for b in doc.blocks if b.block is not None and b.block.is_xref]
    if lost:
        add(Finding("file", None, f"{len(lost)} drawings are only linked: "
                    + ", ".join(lost[:3]), "Send them along, or bind them"))
    keys = Counter()
    for i in s.items:
        if i.kind == "poly":
            for a, b in i.segments():
                p, q = sorted(((round(a[0], 4), round(a[1], 4)), (round(b[0], 4), round(b[1], 4))))
                keys[p, q, i.src] += 1
    twice = [k for k, n in keys.items() if n > 1 and math.dist(k[0], k[1]) * s.k > 0.05]
    if len(twice) > 3:
        p, q, _ = twice[0]
        add(Finding("file", None, f"{len(twice)} lines lie exactly on another line of their layer",
                    "OVERKILL removes them", _box([s.at(p), s.at(q)]), len(twice)))
    elif len(keys) > 20:
        s.passed.append("No lines are drawn twice")


def _between(sheets: list[Sheet]) -> None:
    """The same mark on two floors."""
    if len(sheets) < 2:
        return
    all_sizes = defaultdict(list)
    for s in sheets:
        for mark, wide in s.found.get("tags", {}).items():
            all_sizes[mark].append((float(np.median(wide)) * 1000, s))
    for mark, group in all_sizes.items():
        sizes = [w for w, _ in group]
        if len(group) > 1 and max(sizes) - min(sizes) > 40:
            aim, first = group[0]
            for wide, s in group[1:]:
                if abs(wide - aim) > 40:
                    s.findings.append(Finding(
                        "door", True, f"{mark} is {_say(wide, s)} wide here and {_say(aim, s)} on "
                        f"{first.name.lower()}", "One mark must mean one size"))


# --------------------------------------------------------------------------- #
# The sheets
# --------------------------------------------------------------------------- #

_LOOK = {WALL: ("#39434f", 0.35), DOOR: ("#7d8894", 0.18), WINDOW: ("#5f93b8", 0.18),
         DIMS: ("#9aa5b1", 0.1), TEXT: ("#5a6572", 0.13)}


def draw(sheets: list[Sheet]) -> list[Drawing]:
    out = []
    for s in sheets:
        spots = [f.at for f in s.findings if f.at is not None]
        if s.plan:
            frame = shapely.union_all([s.plan.filled.envelope.buffer(2.5), *spots]).bounds
        else:
            p = np.array([s.at(q) for i in s.items for q in i.outline_points()])
            frame = (*np.percentile(p, 1, axis=0), *np.percentile(p, 99, axis=0))
        d = Drawing(tuple(float(v) for v in frame), s.name if len(sheets) > 1 else "Marked plan",
                    colors={"AUDIT-MISTAKE": 1, "AUDIT-QUESTION": 30, "A-WALL": 7, "A-DOOR": 8,
                            "A-GLAZ": 4, "A-ANNO-DIMS": 8, "A-ANNO-TEXT": 8})
        _original(d, s, box(*frame).buffer(0.5))
        marks = []
        for n, f in enumerate(s.findings, 1):
            if f.at is None:
                continue
            _cloud(d, f, n)
            x0, y0, x1, y1 = f.at.bounds
            grow = 1.2
            marks.append({"title": f"{n}. {KINDS[f.kind]}", "text": f.text,
                          "box": [x0 - grow, y0 - grow, x1 + grow, y1 + grow]})
        for n, f in enumerate(s.findings, 1):
            d.check(False if f.sure else None, f"{n}. {f.text}", f.why)
        for text in s.passed:
            d.check(True, text)
        wrong, ask = (sum(f.count for f in s.findings if bool(f.sure) == v) for v in (True, False))
        d.table("Result", None, [["Mistakes", wrong], ["Questions", ask],
                                 ["Checks passed", len(s.passed)]])
        if s.findings:
            d.table("Findings", ["No.", "Kind", "Result", "What", "Why"], [
                [n, KINDS[f.kind], "Mistake" if f.sure else "Question", f.text, f.why]
                for n, f in enumerate(s.findings, 1)])
            d.tables[-1]["wide"] = True
        if not s.found["scale"]["proven"]:
            d.notes.append("The size of the plan is not proven by its written sizes, so findings "
                           "about sizes are questions.")
        d.notes.append(_how(s))
        d.more = {"spots": marks}
        out.append(d)
    return out


def _how(s: Sheet) -> str:
    return ("Only what can be measured or compared is checked. A design can still be wrong where "
            "nothing is marked." + (" The walls of this plan could not be read, so rooms, doors "
                                    "and stairs were not checked." if s.plan is None else ""))


def _original(d: Drawing, s: Sheet, frame) -> None:
    for i in s.items:
        color, wide = _LOOK.get(i.layer, ("#b4bcc6", 0.1))
        if i.kind == "text":
            if i.text.strip() and frame.contains(Point(s.at(i.text_center()))):
                a = math.radians(i.rot)
                mid = i.pts[0][0] - i.h / 2 * math.sin(a), i.pts[0][1] + i.h / 2 * math.cos(a)
                d.text(s.at(mid), i.text.strip(), i.layer, 2, i.rot - s.turn, color, align="left")
                d.art[-1]["size"] = i.h * s.k
            continue
        points = [s.at(p) for p in (*i.outline_points(), *(i.pts[:1] if i.closed else []))]
        if len(points) < 2:
            continue
        line = LineString(points)
        if frame.contains(line):
            d.line(points, i.layer, color, wide, dash=i.dashed)
        elif frame.intersects(line):
            for part in shapely.get_parts(line.intersection(frame)):
                if part.geom_type == "LineString":
                    d.line(part.coords, i.layer, color, wide, dash=i.dashed)


def _cloud(d: Drawing, f: Finding, n: int) -> None:
    color, layer = (BAD, "AUDIT-MISTAKE") if f.sure else (ASK, "AUDIT-QUESTION")
    x0, y0, x1, y1 = f.at.bounds
    least = d.mm(3)
    grow = max(0.0, (least - min(x1 - x0, y1 - y0)) / 2)
    bounds = x0 - grow, y0 - grow, x1 + grow, y1 + grow
    d.line(compare._arcs(compare.cloud(bounds, d.mm(3))), layer, color, 0.4, closed=True)
    r = d.mm(2.4)
    at = bounds[2] + 0.5 * r, bounds[3] + 0.5 * r
    d.area(Point(at).buffer(r), layer, color, "#ffffff", 0.18)
    d.text(at, str(n), layer, 2.3, color="#ffffff", bold=True)


