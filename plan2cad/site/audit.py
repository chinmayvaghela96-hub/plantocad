"""Looks a floor plan over the way a careful senior does, by rules. Nothing leaves the computer.

A finding is a mistake (True) when the drawing contradicts itself, and a question (None) when
only a person can say if it was meant.
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import replace

import cv2
import numpy as np
import shapely
from ezdxf.lldxf.const import DXFError
from shapely.geometry import LineString, Point, box

from .. import compare, convert, dwg, dxf_reader, marking, scale
from ..edit.lines import like
from ..model import DIMS, DOOR, TEXT, WALL, WINDOW, DrawingError, Item, item_from_dict
from . import looks, owner, rooms, spans
from .drawing import Drawing
from .findings import KINDS, LEVELS, Finding, Sheet, around, grain, say, texts, word_box

BAD, ASK = "#c8372d", "#b36b00"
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


MOST_SHEETS = 4


def run(content: bytes, name: str, page: int = 0, asked: looks.Rules | None = None
        ) -> list[Sheet]:
    """Every floor plan of a file, or one page of it. With ``asked`` the building rules too."""
    first = convert.read(content, name, page)
    pages = [first]
    if not page and len(first.get("floors") or []) > 1:
        others = dict.fromkeys(f["page"] for f in first["floors"] if f["page"] != first["page"])
        for n in list(others)[:MOST_SHEETS - 1]:
            try:
                pages.append(convert.read(content, name, n))
            except DrawingError:
                continue
    out: list[Sheet] = []
    for found in pages:
        title = f"Page {found['page']}" if found.get("pages", 1) > 1 else "The plan"
        file = None
        if name.lower().endswith((".dxf", ".dwg")):
            file = dwg.to_dxf(content) if name.lower().endswith(".dwg") else content
        out.append(look(found, title, file, asked))
        # Other floors on the same sheet of paper: their rooms, doors and stairs.
        plans = [n for n, a in enumerate(found["areas"]) if n and a["openings"]]
        for n in plans[:MOST_SHEETS - len(out)] if len(pages) == 1 else []:
            try:
                out.append(_other(found, n, asked))
            except DrawingError:
                continue
    _between(out)
    looks.over_each_other(out)
    for s in out:
        _order(s)
    return out


def _order(s: Sheet) -> None:
    s.findings.sort(key=lambda f: (list(LEVELS).index(f.level), list(KINDS).index(f.kind)))


def unchecked(found: dict, title: str = "The plan") -> Sheet:
    """A plan that was read, or edited, before, ready to be checked."""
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
    items = [i if isinstance(i, Item) else item_from_dict(i) for i in found["items"]]
    found = {**found, "dimensions": [dict(d) for d in found["dimensions"]]}
    areas = found["areas"]
    if areas and areas[0].get("name"):
        title = areas[0]["name"]
    found["level"] = areas[0].get("level") if areas else None
    return Sheet(title, items, found, at, mm / 1000, plan, [], [], turn,
                 getattr(found["items"], "model", None))


def look(found: dict, title: str = "The plan", file: bytes | None = None,
         asked: looks.Rules | None = None) -> Sheet:
    """All checks of one plan that was read, or edited, before."""
    s = unchecked(found, title)
    for check in (_sizes, _sums, looks.missing_sizes, *IN_PLAN, _spelling, _words_on_words, _tiny):
        check(s)
    if file is not None:
        _file(s, file)
    if asked:
        looks.by_rules(s, asked)
    _order(s)
    return s


def _other(found: dict, area: int, asked: looks.Rules | None) -> Sheet:
    plan = rooms.of(found, area)
    about = found["areas"][area]
    x0, y0, x1, y1 = about["box"]
    more = 1.0 / (found["scale"]["mm_per_unit"] / 1000)
    frame = box(x0 - more, y0 - more, x1 + more, y1 + more)
    items = [i for i in map(item_from_dict, found["items"]) if frame.intersects(
        Point(i.text_center() if i.kind == "text" else i.outline_points()[0]))]
    s = Sheet(about.get("name") or f"Plan {area + 1}", items,
              {**found, "level": about.get("level"), "tags": {}}, plan.at,
              found["scale"]["mm_per_unit"] / 1000, plan, [], [],
              math.degrees(math.atan2(plan.turn[1], plan.turn[0])))
    for check in IN_PLAN:
        check(s)
    if asked:
        looks.by_rules(s, asked)
    return s


def is_name(text: str) -> bool:
    """The name of a room with walls round it, and not a note about one."""
    return marking.is_room(text) and len(text.split()) <= 4 and not text.strip().endswith(".")


# --------------------------------------------------------------------------- #
# Written sizes
# --------------------------------------------------------------------------- #


def _sizes(s: Sheet) -> None:
    dims = s.found["dimensions"]
    if not dims:
        s.findings.append(Finding("size", None, "No written size could be matched with a line",
                                  "The plan may have none, or they are part of a picture"))
        return
    feet = s.found["units"] == "ft"
    told, doubt = _by_habit(s, dims, feet)
    own = _own_stretch(s, [d for d in dims if d["id"] not in told], feet) | told
    good = sum(d["ok"] for d in dims)
    # Where the numbers always stand in the middle, one that does not has the wrong value.
    centred = sum(d["off"] < 0.15 for d in dims if d["ok"]) >= max(5, 0.85 * good)
    odd = [d for d in dims if d["ok"] and centred and d["id"] not in own and d["off"] > 0.3
           and d["middle"][0] < 0.1 and 0.75 < d["middle"][1] / d["written"] < 1.33
           and abs(d["middle"][1] - d["written"]) > max(20, 0.004 * d["written"])]
    for d in odd:
        d["ok"], d["measured"] = False, d["middle"][1]
    good -= len(odd)
    wrong = [d for d in dims if not d["ok"] and
             abs(d["written"] - d["measured"]) > 2 + grain(d["text"], d["written"], feet) / 2]
    misread = _misread(s, [d for d in wrong if d["id"] not in told], feet, own)
    unsure = [d for d in misread if d["off"] <= 0.5]
    misread = {id(d) for d in misread}
    wrong = [d for d in wrong if id(d) not in misread]
    # Many numbers wrong by the same share: a part drawn at another scale.
    shares = [d["measured"] / d["written"] for d in wrong]
    for share in shares:
        group = [d for d, v in zip(wrong, shares) if abs(v / share - 1) < 0.006
                 and _beside(s, dims, d) < 0.5]
        if len(group) >= 3 and abs(share - 1) > 0.02:
            wrong = [d for d in wrong if d not in group]
            s.findings.append(Finding(
                "size", None, f"{len(group)} sizes fit only if their part of the sheet is drawn "
                f"{share:.2f} times as large", "Is that part at another scale?",
                around([s.at(p) for d in group for p in d["line"]]), len(group)))
            break
    sure = s.found["scale"]["proven"] and good >= 3
    # A sheet often holds details at other scales. There the sizes beside are wrong too.
    parts = _parts(s, dims) if wrong else {}
    apart, alone = defaultdict(list), []
    for d in wrong:
        part, fit = parts.get(d["id"], (0, 1.0))
        share = min(_beside(s, dims, d), fit)
        if share >= 0.5:
            alone.append((d, share))
        else:
            apart[part if fit < 0.5 else 0].append((d, share))
    for group in apart.values():
        if len(group) > 1 + (group is apart.get(0)):
            s.findings.append(Finding(
                "size", None, f"{len(group)} sizes do not fit the scale of the plan",
                "They stand together, so that part may be a detail at another scale",
                around([s.at(p) for d, _ in group for p in d["line"]]), len(group)))
        else:
            alone += group
    for d, share in alone:
        off = d["written"] - d["measured"]
        others = d.get("others") or []
        long = " or ".join(say(v, s) for v in [d["measured"], *others[:2]])
        s.findings.append(Finding(
            "size", True if sure and share >= 0.66 and not others and "half" not in d else None,
            f'"{d["text"]}" is written, but the line is {long} long',
            "It has several ends there, and none is as far as written" if others else
            f"{abs(off):,.0f} mm too {'much' if off > 0 else 'little'}",
            around([s.at(p) for p in d["line"]]), **_rewrite(d, d["measured"])))
    _loose(s, dims, own, unsure + [d for d in doubt if d not in unsure], feet)
    if good:
        s.passed.append(f"{good} written sizes fit their lines")


def _loose(s: Sheet, dims: list[dict], own: set[int], unsure: list[dict], feet: bool) -> None:
    """The sizes that are worth a look, in one line of the list.

    A number stands in the middle of its line. Where one fits only a line beside, and stands in the
    middle of a line of another length, it may be right all the same: people move numbers. On real
    sheets this is so for about 6 of 100 right sizes and for 6 of 10 wrong ones that fit."""
    texts = {i.id: i for i in s.items if i.kind == "text" and i.h > 0}
    good = [d for d in dims if d["ok"] and d["id"] in texts and d["written"] > 300]
    if len(good) < 12:
        return
    lines, unit, found = scale.lines_of([i for i in s.items if not i.outline]), 1000 * s.k, []
    for d in good:
        if d["off"] <= 0.1 or d["id"] in own:
            continue
        t, value = texts[d["id"]], d["written"]
        slack = max(12, 0.006 * value, grain(t.text, value, feet))
        got = scale.stretches(t, value, lines)
        fit = min((g["off"] for g in got if abs(g["size"] * unit - value) <= slack), default=9)
        other = min((g["off"] for g in got if abs(g["size"] * unit - value) > slack), default=9)
        if 0.1 < fit < 9 and other < fit - 0.05:
            found.append(d)
    if len(found) > max(3, 0.15 * len(good)):
        s.skipped.append("whether every number belongs to its line, because many numbers on this "
                         "sheet do not stand in the middle")
        found = []
    found += [d for d in unsure if d["id"] in texts]
    if not found:
        return
    n = len(found)
    some = ", ".join(f'"{d["text"]}"' for d in found[:12]) + (" ..." if n > 12 else "")
    s.findings.append(Finding(
        "size", None, f"{n} size{'s are' if n > 1 else ' is'} worth a look: {some}",
        "The number does not stand in the middle of a line that is as long as it says. It may "
        "belong to another line, or be wrong", None, n,
        spots=[tuple(s.at(texts[d["id"]].text_center())) for d in found]))


def _parts(s: Sheet, dims: list[dict]) -> dict[int, tuple[int, float]]:
    """To which drawing of the sheet every size belongs, and which share of the other sizes of that
    drawing fits. White space parts a plan, a section and the detail of a footing. A detail whose
    sizes do not fit was drawn at another scale, or at none, and no single size in it is wrong."""
    high = float(np.median([i.h for i in s.items if i.kind == "text" and i.h > 0] or [0]))
    lines = [np.array(i.pts, float) for i in s.items
             if i.kind == "poly" and not i.outline and len(i.pts) > 1]
    if not high or not lines:
        return {}
    every = np.vstack(lines)
    low, top = np.quantile(every, 0.001, axis=0), np.quantile(every, 0.999, axis=0)
    step = max(high / 2, float((top - low).max()) / 4000)
    size = np.ceil((top - low) / step).astype(int) + 9
    paper = np.zeros((size[1], size[0]), np.uint8)

    def spot(p) -> np.ndarray:
        return np.clip((np.asarray(p) - low) / step + 4, 0, size - 1).astype(np.int32)

    for pts in lines:
        way = np.ptp(pts, axis=0)
        if (way > 0.6 * (top - low)).any():
            continue  # the frame of the sheet holds everything together
        cv2.polylines(paper, [spot(pts)], False, 255)
    paper = cv2.dilate(paper, np.ones((5, 5), np.uint8))  # a gap of two lines of writing parts
    _, part = cv2.connectedComponents(paper)
    here, count = {}, defaultdict(list)
    for d in dims:
        (x, y), (u, v) = spot(d["line"][0]), spot(d["line"][1])
        seen = [int(part[a, b]) for a, b in zip(np.linspace(y, v, 9).astype(int),
                                                np.linspace(x, u, 9).astype(int))]
        seen = [n for n in seen if n]
        if seen:
            here[d["id"]] = max(set(seen), key=seen.count)
            count[here[d["id"]]].append(bool(d["ok"]))
    out = {}
    for d in dims:
        if (n := here.get(d["id"])) is not None:
            others = len(count[n]) - 1
            fit = (sum(count[n]) - bool(d["ok"])) / others if others else 0.0
            out[d["id"]] = n, fit
    return out


def _beside(s: Sheet, dims: list[dict], d: dict) -> float:
    """The share of the six sizes nearest to this one that fit."""
    here = np.mean([s.at(p) for p in d["line"]], axis=0)
    near = sorted((float(np.hypot(*(np.mean([s.at(p) for p in e["line"]], axis=0) - here))),
                   e["ok"]) for e in dims if e is not d)[:6]
    return sum(ok for _, ok in near) / max(len(near), 1)


def _rewrite(d: dict, mm: float) -> dict:
    """The size written again, in the way of the old one."""
    text = like(d["text"], mm, d["written"])
    if not text or text == d["text"]:
        return {"fix": "Write the true size"}
    return {"fix": f'Write "{text}", or move the wall to where it was meant',
            "ops": [{"op": "write", "item": d["id"], "text": text}]}


# Its own stretch is not as long as written, and another one is likely its own. The first is small
# because on paper not one size in a hundred is wrong: a stretch that fits exactly is no accident.
# Where nothing fits at all, the number may as well be no size of a line here: more must speak for
# the other one then.
WRONG = 0.001, 0.5, 0.85
RIGHT = 0.5


def _by_habit(s: Sheet, dims: list[dict], feet: bool) -> tuple[set[int], list[dict]]:
    """Set every number against the stretch that is most likely its own, by all that is drawn
    around it (see ``owner``). Returns the texts for which that is clear, and the sizes that may
    well belong to a stretch of another length."""
    unit = 1000 * s.k
    asked = [d for d in dims if d["written"] > 300]
    if sum(d["ok"] for d in asked) < 12:
        return set(), []  # too few to show how this sheet is drawn
    lost = _lost(s, dims, asked)
    seen = owner.judge([i for i in s.items if not i.outline],
                       [(d["id"], d["written"]) for d in asked]
                       + [(t.id, value) for t, value in lost], unit)
    told, doubt = set(), []
    far = [(t, value, v) for t, value in lost if (v := seen.get(t.id))
           and v.fits < WRONG[0] and v.other > 0.9 and v.off < 0.3]
    for n, (t, value, v) in enumerate(far):
        # Two that are wrong by the same share belong to a detail at another scale.
        if all(abs(v.size / value / (w.size / u) - 1) > 0.01
               for m, (_, u, w) in enumerate(far) if m != n):
            dims.append({"text": t.text, "id": t.id, "written": round(value, 1), "ok": False,
                         "measured": v.size, "line": v.line, "off": v.off,
                         "middle": [v.off, v.size]})
            told.add(t.id)
    for d in asked:
        v = seen.get(d["id"])
        if v is None:
            continue
        if v.fits >= RIGHT or v.fits + v.other > WRONG[1] and abs(v.size - d["written"]) < 20:
            d["ok"], d["measured"] = True, v.own or v.size
            told.add(d["id"])
        elif v.fits < WRONG[0] and v.other > WRONG[1 if v.own else 2]:
            d["ok"], d["measured"], d["line"], d["off"] = False, v.size, v.line, v.off
            told.add(d["id"])
        elif d["ok"] or v.own and v.fits >= WRONG[0]:
            # A stretch beside is as long as written, though it does not look like the one.
            d["ok"] = True
            told.add(d["id"])
            if v.other > 0.5:  # more likely that one: then the row it stands in can tell
                d["line"], d["doubt"] = v.line, True
            if v.fits < 0.2:
                doubt.append(d)
        else:
            d["half"] = True  # no stretch fits, and none is surely the one
    return told, doubt


def _lost(s: Sheet, dims: list[dict], asked: list[dict]) -> list[tuple[Item, float]]:
    """Numbers that look like the sizes of this sheet but are far from every length beside them,
    so they were taken for something else."""
    texts = {i.id: i for i in s.items if i.kind == "text" and i.h > 0}
    good = [d for d in asked if d["ok"] and d["id"] in texts]
    if not good:
        return []

    def form(text: str) -> str:
        return re.sub(r"\d", "9", re.sub(r"\d+(?=\D*\d)", "9", text.strip(), count=1))

    forms = Counter(form(d["text"]) for d in good)
    usual = {f for f, n in forms.items() if n >= max(3, 0.1 * len(good))}
    high = float(np.median([texts[d["id"]].h for d in good]))
    turns = {round(texts[d["id"]].rot) % 180 for d in good}
    plain = [d["written"] / v for d in good if (v := _number(d["text"]))]
    bare = float(np.median(plain)) if plain else None
    here, out = {d["id"] for d in dims}, []
    for t in texts.values():
        if (t.id in here or abs(t.h / high - 1) > 0.15 or round(t.rot) % 180 not in turns
                or not re.search(r"\d", t.text) or form(t.text) not in usual):
            continue
        value = scale.parse_length(t.text, bare if _number(t.text) else None)
        if value and value > 300:
            out.append((t, value))
    return out


def _own_stretch(s: Sheet, dims: list[dict], feet: bool) -> set[int]:
    """Set every number against the stretch that is surely its own, by the way this sheet draws
    its size lines. Returns the texts for which that is known."""
    unit = 1000 * s.k
    found = {p.text.id: p for p in spans.find(s.items, dims, unit)}
    for d in dims:
        p = found.get(d["id"])
        if p is None:
            continue
        size = p.size * unit
        fits = abs(size - d["written"]) <= max(
            12, 0.006 * d["written"], grain(d["text"], d["written"], feet))
        if fits and d["ok"] or not fits and p.other and not (
                p.sure and not d["ok"] and p.off < 0.08):
            continue
        if d["ok"] and not p.sure:
            continue
        d["ok"], d["measured"], d["line"] = fits, size, p.line
    return set(found) | _by_middle(s, dims, set(found), feet)


def _by_middle(s: Sheet, dims: list[dict], known: set[int], feet: bool) -> set[int]:
    """The numbers that are wrong because they stand exactly in the middle of a stretch of
    another length, and nothing beside them is as long as they say.

    CAD programs set a size in the middle of its stretch and always as far from the line. Where
    nearly all sizes of a sheet that fit do so, a number that stands like them is a size of that
    very stretch, also when its end marks are drawn in a way that is not known."""
    texts = {i.id: i for i in s.items if i.kind == "text" and i.h > 0}

    def stand(d) -> float:
        """How far the line runs from the number, in its height."""
        t = texts[d["id"]]
        a = math.radians(t.rot)
        x, y = np.subtract(d["line"][0], t.text_center())
        return float(-math.sin(a) * x + math.cos(a) * y) / t.h

    good = [d for d in dims if d["ok"] and d["id"] in texts]
    if len(good) < 12:
        return set()
    high = float(np.median([texts[d["id"]].h for d in good]))
    good = [d for d in good if abs(texts[d["id"]].h / high - 1) < 0.15]
    off = np.array([d["off"] for d in good])
    if len(good) < 12 or np.quantile(off, 0.8) > 0.12:
        return set()
    near = float(np.clip(1.3 * np.quantile(off, 0.85), 0.04, 0.12))
    places = np.array([stand(d) for d in good])

    def like_them(d) -> bool:
        t = texts[d["id"]]
        beside = int((np.abs(places - stand(d)) < 0.08).sum())
        return abs(t.h / high - 1) < 0.15 and beside >= max(4, 0.08 * len(good))

    unit = 1000 * s.k
    here = {d["id"] for d in dims}
    seen = [d for d in dims if not d["ok"] and d["id"] in texts and d["id"] not in known
            and d["off"] <= near and like_them(d)]
    # Those that are far from every length beside them were taken for something else.
    plain = [d["written"] / v for d in good if (v := _number(d["text"]))]
    bare = float(np.median(plain)) if plain else None
    turns = {round(texts[d["id"]].rot) % 180 for d in good}
    lost = [t for t in texts.values() if t.id not in here and abs(t.h / high - 1) < 0.15
            and round(t.rot) % 180 in turns and re.search(r"\d", t.text)]
    if not seen and not lost:
        return set()
    lines = scale.lines_of([i for i in s.items if not i.outline])
    out = set()
    for t in lost:
        value = scale.parse_length(t.text, bare if _number(t.text) else None)
        # Below 300 it is mostly the thickness of a wall or a step, set beside its line.
        if value and value >= 300 and (got := scale.stretches(t, value, lines)):
            fit = min(got, key=lambda g: g["off"])
            if fit["off"] <= near / 2 and 0.3 < fit["size"] * unit / value < 3:
                d = {"text": t.text, "id": t.id, "written": round(value, 1), "ok": False,
                     "measured": fit["size"] * unit, "line": fit["line"], "off": fit["off"],
                     "middle": [fit["off"], fit["size"] * unit]}
                if like_them(d):
                    dims.append(d)
                    seen.append(d)
    for d in seen:
        t, value = texts[d["id"]], d["written"]
        slack = max(12, 0.006 * value, grain(t.text, value, feet))
        got = scale.stretches(t, value, lines)
        if any(abs(g["size"] * unit - value) <= slack for g in got):
            continue  # it may belong to one beside
        mid = [g for g in got if g["off"] <= near]
        if not mid:
            continue
        # Clear width, middle of the walls, outside: often several stretches have one middle.
        # Offices draw to whole steps, so the one that is a whole number is most likely meant.
        step = grain(t.text, value, feet)
        mid.sort(key=lambda g: abs(g["size"] * unit - step * round(g["size"] * unit / step)))
        sizes = [g["size"] * unit for g in mid]
        others = sorted({round(v) for v in sizes[1:] if abs(v - sizes[0]) > 12})
        d["measured"], d["line"] = sizes[0], mid[0]["line"]
        if others:
            d["others"] = others
        out.add(d["id"])
    return out


def _number(text: str) -> float | None:
    try:
        return float(text.strip().replace(",", "."))
    except ValueError:
        return None


def _misread(s: Sheet, wrong: list[dict], feet: bool, own=frozenset()) -> list[dict]:
    """Those of ``wrong`` where the number may only have been read with a line that is not its own.

    A size line has a tick, an arrow or an extension line at both ends. And when another line
    at the number has two such marks as far apart as it says, the number is right.
    """
    texts = {i.id: i for i in s.items if i.kind == "text"}
    if not wrong:
        return []
    # All distances below are for paper, where such a number is about 7 points high.
    f = 1.0
    if s.found.get("type") in ("dxf", "dwg"):
        f = 7 / float(np.median([texts[d["id"]].h for d in wrong if d["id"] in texts] or [7]))
    segments = [seg for i in s.items if i.kind == "poly" for seg in i.segments()
                if math.dist(*seg) * f > 0.5]
    if not segments:
        return []
    ends = np.array(segments, dtype=float) * f
    tree = shapely.STRtree(shapely.linestrings(ends))
    # Details beside the plans are often drawn at no scale at all.
    plans = shapely.union_all([box(*a["box"]) for a in s.found["areas"]]).buffer(8 / s.k)
    leaves = shapely.union_all([LineString(seg) for i in s.items if i.layer == DOOR
                                and i.kind == "poly" for seg in i.segments()])

    def leaf(d) -> bool:  # 620 at a door: the width of its leaf
        return d["text"].isdigit() and 500 <= d["written"] <= 1250 and bool(
            leaves.distance(Point(texts[d["id"]].text_center())) * s.k <= 0.5)

    return [d for d in wrong if d["id"] in texts and (
        leaf(d) or d["id"] not in own and (
            not (plans.is_empty or plans.contains(LineString(d["line"])))
            or not _own_line({**d, "line": [np.array(p) * f for p in d["line"]]},
                         _larger(texts[d["id"]], f), ends, tree, 1000 * s.k / f, feet)))]


def _larger(i: Item, f: float) -> Item:
    return replace(i, pts=[(i.pts[0][0] * f, i.pts[0][1] * f)], h=i.h * f, w=i.w * f)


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

    off = max((2 + grain(d["text"], d["written"], feet) / 2) / unit + 0.05,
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
            slack = 1.5 + sum(grain(u["text"], u["written"], feet) for u in (*used, whole)) / 2
            if abs(total - whole["written"]) > slack:
                unsure = [u for u in (*used, whole) if u.get("doubt")]
                one, true = whole, total
                if len(unsure) == 1 and unsure[0] is not whole:
                    one, true = unsure[0], unsure[0]["written"] + whole["written"] - total
                s.findings.append(Finding(
                    "size", True, f"The {len(used)} sizes in a row add up to {say(total, s)}, "
                    f'the whole says "{whole["text"]}"' + (
                        f'. "{one["text"]}" does not fit its line' if one is not whole else ""),
                    f"{abs(total - whole['written']):,.0f} mm apart",
                    around([s.at(p) for p in one["line"]]), **_rewrite(one, true)))
            break
    if count and not any("in a row" in f.text for f in s.findings):
        s.passed.append(f"{count} rows of sizes add up")


# --------------------------------------------------------------------------- #
# Rooms
# --------------------------------------------------------------------------- #


def _inside(s: Sheet, room: rooms.Room) -> list[Item]:
    return s.words_in(room.shape)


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
                                      "A number should be used once", group[1].shape,
                                      **_next_name(s, text, group[1], seen)))
    large = [r for r in bare if r.shape.area > 4 and not r.name.startswith("Stair")]
    if len(named) >= 3 and len(named) >= 2 * len(large):
        for room in large:
            s.findings.append(Finding("room", None, f"A room of {room.shape.area:.1f} sq m has "
                                      "no name", "", room.shape, fix="Write its name in it"))
    if len(named) >= 3 and not large:
        s.passed.append("Every room has its name")
    if len(named) < 3:
        return
    shut = [r for r in named if r.kind not in ("shaft", "outside") and r.shape.area > 1.5
            and not any(o.kind != "window" for o in r.openings) and not _open_side(s.plan, r)]
    for room in shut:
        s.findings.append(Finding("door", None, f"{room.name} has no door", "Every other room "
                                  "can be entered" if len(shut) == 1 else "", room.shape,
                                  **looks.new_door(s, room) or {
                                      "fix": "Put a door in one of its walls"}))
    if not shut:
        s.passed.append("Every room can be entered")


def _next_name(s: Sheet, text: str, room: rooms.Room, seen: dict) -> dict:
    """BED ROOM 3 where BED ROOM 2 stands twice."""
    base = re.sub(r"\d+$", "", text)
    free = next(n for n in range(1, 100) if f"{base}{n}" not in seen)
    item = next(i for i in _inside(s, room) if " ".join(i.text.upper().split()) == text)
    fresh = re.sub(r"\d+(?=\s*$)", str(free), item.text)
    return {"fix": f'Call one of them "{fresh.strip()}"',
            "ops": [{"op": "write", "item": item.id, "text": fresh}]}


def _open_side(plan: rooms.Plan, room: rooms.Room) -> bool:
    """A way in without a door: a stretch of the edge with no wall on it."""
    gone = room.shape.buffer(0.05, join_style="mitre").exterior.difference(plan.filled.buffer(0.02))
    return any(g.length > 0.6 for g in shapely.get_parts(gone))


def _resize(i: Item, size, wide: float, deep: float) -> dict:
    """A room size written again, each number in its own way."""
    parts = re.split(r"(\s*[x×*X]\s*)", i.text.strip(), maxsplit=1)
    if len(parts) != 3:
        return {}
    pair = min(((wide, deep), (deep, wide)), key=lambda p: abs(math.log(
        p[0] / p[1] / (size[0] / max(size[1], 1e-6)))))
    out = [part if abs(new - was) < 1 else like(part, new, was)
           for part, new, was in zip((parts[0], parts[2]), pair, size)]
    if not all(out):
        return {}
    text = out[0] + parts[1] + out[1]
    said = scale.parse_room_size(text)
    if not said or max(abs(a - b) for a, b in zip(said, pair)) > 14:
        return {}
    return {"fix": f'Write "{text}", or move the wall to where it was meant',
            "ops": [{"op": "write", "item": i.id, "text": text}]}


def _rearea(i: Item, net: float) -> dict:
    found = _AREA.search(i.text)
    value = net / 0.09290304 if "f" in found[2].lower() else net
    places = len(re.split("[.,]", found[1])[1]) if re.search("[.,]", found[1]) else 0
    number = f"{value:.{places}f}"
    if "," in found[1]:
        number = number.replace(".", ",")
    text = i.text[:found.start(1)] + number + i.text[found.end(1):]
    return {"fix": f'Write "{text.strip()}"',
            "ops": [{"op": "write", "item": i.id, "text": text}]}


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
                        f"{say((x1 - x0) * 1000, s)} x {say((y1 - y0) * 1000, s)}",
                        f"{off:,.0f} mm off, measured from wall to wall", word_box(s, i),
                        **_resize(i, size, (x1 - x0) * 1000, (y1 - y0) * 1000)))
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
            f"{abs(value / net - 1) * 100:.0f}% off", word_box(s, i), **_rearea(i, net)))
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


def _rehang(s: Sheet, hung: list, *doors) -> dict:
    for o in doors:
        op = looks.other_swing(s, o, [h for h in hung if h is not o])
        if op:
            return {"fix": "Hang the door on the other side, there it opens freely", "ops": [op]}
    return {"fix": "Move one of the doors, or make it a sliding door"}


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
                    f"Doors of {say(a.width * 1000, s)} and {say(b.width * 1000, s)}",
                    both.envelope.buffer(0.15), **_rehang(s, hung, *sorted(
                        (a, b), key=lambda o: o.width))))
    for o in hung:
        into = o.swing.buffer(-0.03).intersection(s.plan.walls)
        if into.area > 0.04:
            hits += 1
            s.findings.append(Finding("door", None, "A door cannot open fully, a wall is in its "
                                      "way", "", into.envelope.buffer(0.15), **_rehang(s, hung, o)))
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
    words = texts(s)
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
                f"{mark} is {say(o.width * 1000, s)} wide here, but "
                f"{say(aim, s)} {'in the schedule' if told else 'elsewhere'}",
                "One mark must mean one size", o.shape.buffer(0.25),
                fix=f"Make it {say(aim, s)} wide, or give it a mark of its own", ops=[
                    {"op": "width", "id": e.id, "width": round(aim / 1000, 4)}]
                if (e := s.element(o.shape, o.kind)) else []))
        good += len(group) - len(odd)
    if good:
        s.passed.append(f"{good} doors and windows fit their marks")
    bare = [o for k, o in enumerate(openings) if k not in taken]
    if len(taken) >= 4 and len(taken) >= 3 * len(bare):
        for o in bare:
            s.findings.append(Finding("door", None, f"A {o.kind} of {say(o.width * 1000, s)} has "
                                      "no mark", "The others have one", o.shape.buffer(0.2),
                                      fix="Write its mark beside it"))


# --------------------------------------------------------------------------- #
# Walls and stairs
# --------------------------------------------------------------------------- #


def _close(s: Sheet, ends) -> dict:
    """Both lines run on, or back, to where they meet."""
    (i, e), (j, f) = ends
    one, two = s.items[i], s.items[j]
    p, q = np.array(one.pts[e], float), np.array(two.pts[f], float)
    d, c = p - one.pts[1 if e == 0 else -2], q - two.pts[1 if f == 0 else -2]
    base = d[0] * c[1] - d[1] * c[0]
    if s.model is None or not base:
        return {"fix": "Join the two lines"}
    v = q - p
    meet = p + (v[0] * c[1] - v[1] * c[0]) / base * d
    to = [round(float(x), 6) for x in s.model.to_plan(meet)]
    return {"fix": "Join the two lines", "ops": [
        {"op": "join", "item": o.id, "end": n, "to": to} for o, n in ((one, e), (two, f))
        if math.dist(o.pts[n], meet) * s.k > 1e-4]}


def _walls(s: Sheet) -> None:
    lines = [(np.array(s.at(a)), np.array(s.at(b))) for i in s.items
             if i.layer == WALL and i.kind == "poly" and not i.filled for a, b in i.segments()]
    lines = [(a, b) for a, b in lines if np.hypot(*(b - a)) > 0.02]
    if len(lines) < 8:
        return
    gaps = [(far * s.k, np.array(s.at(p)), np.array(s.at(q)), ends)
            for far, p, q, *ends in rooms.open_corners(s.items, 1000 * s.k)]
    apart = []  # both lines of a wall end at the same corner
    for g in sorted(gaps, key=lambda g: -g[0]):
        if all(np.hypot(*(g[1] - h[1])) > 0.4 for h in apart):
            apart.append(g)
    gaps = apart
    for far, p, q, ends in gaps[:8]:
        s.findings.append(Finding("wall", True if len(gaps) < 4 else None,
                                  f"A wall corner is open by {far * 1000:.0f} mm",
                                  "Hatches and areas leak through it", around([p, q], 0.25),
                                  **_close(s, ends)))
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
    # Several walls with one and the same turn stand so on purpose, such as along a boundary.
    skew = [(n, a) for n, a in skew if long[np.abs(off - off[n]) < 0.02].sum()
            - long[n] < max(2 * long[n], 8.0)]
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
                    f"over {say(long[n] * 1000, s)}", "All other walls are square",
                    around(lines[n], 0.15), fix="Draw it square to the others"))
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
                    "stair", True, f"The steps are not equal: {say(odd[0], s)} among steps of "
                    f"{say(usual, s)}", "Unequal steps make people fall",
                    around([p for line in f.lines for p in line], 0.1),
                    fix=f"Make every step {say(usual, s)}"))
            elif not odd:
                good += 1
        # One step out of place cuts the flight in two where its line stands.
        for n, f in enumerate(stair.flights):
            for g in stair.flights[:n]:
                gap = _odd_line(s, f, g)
                if gap:
                    good = 0
                    s.findings.append(Finding(
                        "stair", True, f"The steps are not equal: {say(gap[0], s)} among steps "
                        f"of {say(gap[1], s)}", "Unequal steps make people fall",
                        around([p for line in (*f.lines, *g.lines) for p in line], 0.1),
                        fix=f"Make every step {say(gap[1], s)}"))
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


def _cased(word: str, old: str) -> str:
    return word.upper() if old.isupper() else word.capitalize() if old[:1].isupper() else word


def _spelling(s: Sheet) -> None:
    read = s.found.get("type") in ("scan", "picture") or any("drawn as lines" in w for w in
                                                            s.found.get("warnings", []))
    if read:  # letters read from a picture may be wrong themselves
        return
    seen = {}
    for i in texts(s):
        for word in re.findall(r"[A-Za-z]+", i.text):
            meant = _near_word(word.lower())
            if meant:
                seen.setdefault((word.upper(), meant), []).append(i)
    for (word, meant), where in seen.items():
        s.findings.append(Finding(
            "word", None, f'"{word}": is {meant.upper()} meant?',
            f"{len(where)} times" if len(where) > 1 else "", word_box(s, where[0]).buffer(0.1),
            len(where), f"Write {meant.upper()}", [
                {"op": "write", "item": i.id, "text": re.sub(
                    rf"\b{word}\b", lambda m, w=meant: _cased(w, m[0]), i.text, flags=re.I)}
                for i in where]))


def _aside(s: Sheet, words, shapes, n: int, m: int) -> list[dict]:
    """The smaller text beside the other one, where no word stands."""
    if s.model is None:
        return []
    n = min((n, m), key=lambda k: shapes[k].area)
    step = 1.4 * words[n].h * s.k
    tree = shapely.STRtree(shapes)
    for far in (1, 2, 3):
        for way in ((0, -1), (0, 1)):
            by = np.array(way) * far * step
            there = shapely.affinity.translate(shapes[n], *by)
            if all(k == n for k in tree.query(there.buffer(0.2 * step), "intersects")):
                return [{"op": "carry", "items": [words[n].id],
                         "by": [round(float(v), 5) for v in s.way_to_edit(by)]}]
    return []


def _words_on_words(s: Sheet) -> None:
    words = [i for i in texts(s) if i.w > 0 and len(i.text.strip()) > 1]
    if len(words) > 4000:
        return
    shapes = [word_box(s, i, 0.9) for i in words]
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
            "on each other", "Hard to read", shapes[n].union(shapes[m]).envelope.buffer(0.1),
            fix="Move one of them", ops=_aside(s, words, shapes, n, m)))
    if len(hits) > 6:
        s.findings.append(Finding("word", None, f"{len(hits) - 6} more words lie on each other",
                                  "", None, len(hits) - 6))
    if len(words) > 5 and not hits:
        s.passed.append("No words lie on each other")


def _tiny(s: Sheet) -> None:
    """Letters too small on paper. Only a PDF has a paper size."""
    if s.found.get("type") != "pdf" or not s.found.get("page_size"):
        return
    small = [i for i in texts(s) if i.h * scale.MM_PER_POINT < 1.0]
    if len(small) > 3:
        first = min(small, key=lambda i: i.h)
        s.findings.append(Finding(
            "word", None, f"{len(small)} words are under 1 mm high on the paper",
            f"The smallest is {first.h * scale.MM_PER_POINT:.1f} mm. 1.8 mm or more reads well",
            word_box(s, first).buffer(0.15), len(small), "Print on larger paper, or write them "
            "larger"))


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
    _twice(s)


def _twice(s: Sheet) -> None:
    """Lines of one layer that lie on another one, wholly or in part."""
    seen: dict[tuple, int] = {}
    again, first = [], None
    count, lines, owner = 0, [], []
    for i in s.items:
        if i.kind != "poly" or i.outline or i.filled:
            continue
        keys = []
        for a, b in i.segments():
            if math.dist(a, b) * s.k <= 0.05:
                continue
            p, q = sorted(((round(a[0], 4), round(a[1], 4)), (round(b[0], 4), round(b[1], 4))))
            keys.append((p, q, i.src))
            lines.append((*p, *q))
            owner.append(i.src)
        twins = [k for k in keys if k in seen]
        count += len(twins)
        if twins and first is None:
            first = around([s.at(twins[0][0]), s.at(twins[0][1])])
        if keys and len(twins) == len(keys):
            again.append(i.id)
        else:
            for k in keys:
                seen[k] = i.id
    if count > 3:
        s.findings.append(Finding(
            "file", None, f"{count} lines lie exactly on another line of their layer",
            "OVERKILL removes them", first, count, "Take the second ones away",
            [{"op": "erase", "items": again}] if again and s.model is not None else []))
    elif len(lines) > 20:
        s.passed.append("No lines are drawn twice")
    partly = _partly(np.array(lines, float).reshape(-1, 4), np.array(owner), s.k)
    if len(partly) > 3:
        n, m = partly[0]
        s.findings.append(Finding(
            "file", None, f"{len(partly)} lines lie on a part of another line of their layer",
            "OVERKILL joins them", around([s.at(lines[n][:2]), s.at(lines[n][2:])]), len(partly)))


def _partly(lines: np.ndarray, layer: np.ndarray, k: float) -> list[tuple[int, int]]:
    """Pairs of lines on one line that share more than 50 mm, without being the same."""
    if len(lines) < 2:
        return []
    a, b = lines[:, :2], lines[:, 2:]
    long = np.hypot(*(b - a).T)
    d = (b - a) / long[:, None]
    near = 0.0005 / k
    # Lines on one line have the same direction and the same distance from the middle.
    centre = lines.reshape(-1, 2).mean(0)
    turn = np.round(np.arctan2(d[:, 1], d[:, 0]) % math.pi, 4)
    off = (a[:, 0] - centre[0]) * -d[:, 1] + (a[:, 1] - centre[1]) * d[:, 0]
    off = np.where(d[:, 0] < 0, -off, off)
    order = np.lexsort((np.round(off / near), turn, layer))
    out = []
    for u, v in zip(order, order[1:]):
        for w in (v,):
            if layer[u] != layer[w] or abs(turn[u] - turn[w]) > 2e-4 or \
                    abs(off[u] - off[w]) > 2 * near:
                continue
            t = np.sort([(a[w] - a[u]) @ d[u], (b[w] - a[u]) @ d[u]])
            both = min(t[1], long[u]) - max(t[0], 0)
            same = abs(t[0]) < 2 * near and abs(t[1] - long[u]) < 2 * near
            if both * k > 0.05 and not same:
                out.append((int(u), int(w)))
    return out


IN_PLAN = (_names, _room_sizes, _doors, _tags, _walls, looks.loose_walls, looks.doubled,
           looks.lost_names, _steps)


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
                        "door", True, f"{mark} is {say(wide, s)} wide here and {say(aim, s)} on "
                        f"{first.name.lower()}", "One mark must mean one size",
                        fix="Give one of them another mark"))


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
            marks.append({"title": f"{n}. {KINDS[f.kind]}", "text": f.text, "level": f.level,
                          "fix": f.fix,
                          "box": [x0 - grow, y0 - grow, x1 + grow, y1 + grow]})
        for n, f in enumerate(s.findings, 1):
            d.check(False if f.sure else None, f"{n}. {f.text}", ". ".join(filter(None, (
                f.why, f.fix))))
        for text in s.passed:
            d.check(True, text)
        wrong, ask = (sum(f.count for f in s.findings if bool(f.sure) == v) for v in (True, False))
        d.table("Result", None, [["Mistakes", wrong], ["Questions", ask],
                                 ["Checks passed", len(s.passed)]])
        if s.findings:
            d.table("Findings", ["No.", "Weight", "Kind", "Result", "What", "Why", "What to do"], [
                [n, LEVELS[f.level], KINDS[f.kind], "Mistake" if f.sure else "Question", f.text,
                 f.why, f.fix] for n, f in enumerate(s.findings, 1)])
            d.tables[-1]["wide"] = True
        if not s.found["scale"]["proven"]:
            d.notes.append("The size of the plan is not proven by its written sizes, so findings "
                           "about sizes are questions.")
        d.notes += [f"Not checked. {text}." for text in s.skipped]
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


