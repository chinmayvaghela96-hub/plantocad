"""Every objection of a letter held against the plan and the rules, with what would answer it.

Three things are kept apart: what the letter says, what is measured on the plan, and what the
verified rules in ``rules.py`` say. Where there is no verified copy of a rule, that is said. Nothing
here decides for the office, and no answer promises an approval.
"""

import copy
import math
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace

from shapely.geometry import Point, Polygon

from .. import marking
from ..edit import change as changes
from ..edit import mean
from ..edit.impact import Site
from ..model import TEXT, DrawingError
from . import comply, details, looks, permit, rules
from . import plot as plots
from .findings import Finding, Sheet
from .letter import PAPER, PLAN, SHEET, TOPICS, Asked, Objection
from .rooms import Opening, Room, kind_of

WRONG, KEPT, TOLD, OPEN, HAND = "wrong", "kept", "told", "open", "paper"
STATES = {
    WRONG: "The plan has to change",
    KEPT: "The plan has it",
    TOLD: "Taken from the letter, not measured",
    OPEN: "Somebody has to look",
    HAND: "A paper to hand in",
}
NEAR, NEAR_AREA = 0.004, 0.01  # metres and square metres that measuring may be off
NO_RULES = "No building rules are chosen for this project. The figure is from the letter alone"
NO_COPY = "No verified copy of this rule is in the software. The figure is from the letter alone"
MOST_ROOMS = 12


@dataclass
class Fix:
    """``say``: a sentence for the editor, which shows its effect first. Or exact changes."""

    text: str
    say: str = ""
    ops: list[dict] = field(default_factory=list)


@dataclass
class Reply:
    topic: str
    title: str
    state: str = OPEN
    found: list[str] = field(default_factory=list)  # what was measured
    rule: str = ""  # what the verified rules say
    clause: str = ""
    agrees: bool | None = None  # the letter and the rules
    fixes: list[Fix] = field(default_factory=list)
    todo: list[str] = field(default_factory=list)  # what a person has to do or check
    rooms: list[str] = field(default_factory=list)
    at: list[float] | None = None  # in metres, as the editor counts
    reach: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Case:
    """The plan as it is now, and what is known about the project."""

    sheet: Sheet
    site: Site
    model: object = None
    rooms: list[Polygon] = field(default_factory=list)  # as the editor has them
    items: dict = field(default_factory=dict)
    feet: bool = False

    def __post_init__(self) -> None:
        self.model = self.model or self.sheet.model
        self.wish = comply.Wish(
            place=self.site.place or "auda",
            use=self.site.use,
            tall=self.site.tall,
            floors=self.site.floors,
        )
        self.book = rules.PLACES[self.site.place] if self.site.place else None
        self._names: list | None = None

    @property
    def plan(self):
        return self.sheet.plan

    def say_name(self, room: Room) -> str:
        """What the editor calls this room."""
        if self._names is None:
            texts = [
                i
                for i in self.items.values()
                if i.kind == "text" and i.layer == TEXT and marking.is_room(i.text)
            ]
            self._names = mean.named(
                self.rooms,
                [(mean._Reader._name(i.text), self.model.to_plan(i.text_center())) for i in texts],
            )
        at = Point(self.sheet.to_edit(room.shape.representative_point().coords[0]))
        return next((r.name for r in self._names if r.shape.contains(at)), "")

    def try_say(self, text: str) -> str:
        """Why the editor would refuse a sentence, or nothing."""
        got = mean.understand(text, self.model, self.rooms, self.items, (), (), False)
        if got.refused or got.ask and not got.ask["choices"]:
            return got.refused or got.ask["text"]
        if got.ask:
            return ""  # the editor asks which wall it should be
        return self.try_ops(got.steps) if got.steps else "Nothing would change"

    def try_ops(self, ops: list[dict]) -> str:
        try:
            done = changes.apply(self.model, ops, self.rooms)
        except DrawingError as exc:
            return changes.plain(str(exc))
        return next((changes.plain(p.text) for p in done.problems if p.level == "stop"), "")


def answer(objection: Objection, case: Case) -> list[Reply]:
    """One reply for each thing that an objection asks for."""
    return [_one(a, objection, case) for a in objection.asks] or [
        Reply(
            "none",
            "Not understood",
            todo=["Read this objection yourself and choose what it is about"],
        )
    ]


def _one(a: Asked, o: Objection, case: Case) -> Reply:
    title, how, _ = TOPICS[a.topic]
    out = Reply(a.topic, title)
    if how == PAPER:
        out.state = HAND
        out.todo.append(f"Get and attach: {_paper(a)}")
        return out
    if how == SHEET:
        _SHEETS.get(a.topic, _by_hand)(a, case, out)
    elif how == PLAN:
        if case.plan is None or not case.plan.rooms or case.model is None:
            out.todo.append("No closed rooms were found on this plan, so nothing can be measured")
            _letter_only(a, out)
        else:
            _PLANS[a.topic](a, case, out)
    else:
        _PLOTS.get(a.topic, _no_copy)(a, case, out)
    if len(out.found) > MOST_ROOMS:  # all were measured, and those that are wrong are told first
        wrong = [f for f in out.found if any(f.startswith(f"{r}:") for r in out.rooms)]
        rest = [f for f in out.found if f not in wrong] if out.state != WRONG else []
        told = (wrong + rest)[:MOST_ROOMS]
        out.found = [*told, f"and {len(out.found) - len(told)} more that were measured"]
    if out.rule == NO_COPY and case.book is None:
        out.rule = NO_RULES
    if a.floor and how == PLAN:
        out.todo.append(f"The letter speaks of the {a.floor}. Check that this plan shows it")
    if o.doubtful:
        out.todo.append("The scan was hard to read here. Compare the words with the paper")
    return out


# --------------------------------------------------------------------------- #
# Words
# --------------------------------------------------------------------------- #


def figure(v: float, unit: str) -> str:
    if unit == "m":
        return (
            f"{v:.3f}".rstrip("0").ljust(len(str(int(v))) + 3, "0") + " m"
            if v >= 0.5
            else f"{v * 1000:.0f} mm"
        )
    text = (
        f"{v:,.2f}"
        if unit in ("sq m", "") and v != int(v)
        else f"{v:,.0f}"
        if v == int(v)
        else f"{v:,.1f}"
    )
    return f"{text}{'%' if unit == '%' else f' {unit}' if unit else ''}"


def _asks(a: Asked) -> str:
    if a.need is None:
        return ""
    return f"The letter asks for {'at most' if a.most else 'at least'} {figure(a.need, a.unit)}"


def _letter_only(a: Asked, out: Reply) -> None:
    if a.have is not None and a.need is not None:
        gap = abs(a.need - a.have)
        out.found.append(
            f"By the letter the drawing shows {figure(a.have, a.unit)} and "
            f"{figure(a.need, a.unit)} is {'the most' if a.most else 'needed'}: "
            f"{figure(gap, a.unit)} {'too much' if a.most else 'short'}"
            if (a.have > a.need) == a.most and gap > 1e-9
            else f"By its own figures the letter has nothing to object: "
            f"{figure(a.have, a.unit)} shown, {figure(a.need, a.unit)} "
            f"{'the most' if a.most else 'needed'}. Ask the office"
        )
    elif a.need is not None:
        out.found.append(_asks(a))
    elif a.have is not None:
        out.found.append(f"The letter reads {figure(a.have, a.unit)} on the drawing")


def _rule(
    out: Reply,
    text: str,
    clause: str,
    case: Case,
    value: float | None = None,
    a: Asked | None = None,
) -> None:
    """What the verified rule says, and whether the letter says the same."""
    out.rule, out.clause = text, f"{clause} ({case.book.code})" if case.book else clause
    if value is None or a is None or a.need is None:
        return
    out.agrees = abs(value - a.need) <= max(0.006, 0.005 * abs(value))
    if not out.agrees:
        out.todo.append(
            f"The letter asks for {figure(a.need, a.unit)}, the rule kept here says "
            f"{figure(value, a.unit)}. Ask the office which clause it uses"
        )


def _show(out: Reply, case: Case, shapes: list) -> None:
    if not shapes:
        return
    at = [case.sheet.to_edit(s.centroid.coords[0]) for s in shapes]
    out.at = [round(sum(p[k] for p in at) / len(at), 3) for k in (0, 1)]
    out.reach = round(max(math.dist(p, out.at) + math.sqrt(s.area) for p, s in zip(at, shapes)), 2)


def _paper(a: Asked) -> str:
    words = " ".join(a.words.split()).rstrip(".;, ")
    return words if len(words) <= 220 else words[:217] + "..."


def _by_hand(a: Asked, case: Case, out: Reply) -> None:
    _letter_only(a, out)
    out.todo.append("This cannot be measured here. Check it on the drawing")


# --------------------------------------------------------------------------- #
# On the plan
# --------------------------------------------------------------------------- #


def _plain(name: str) -> str:
    name = re.sub(r"\bw\W?\s?c\b\W?", "wc", name.lower())
    name = re.sub(r"\b(?:no|nos|room|rooms)\b\.?", "", re.sub(r"bed ?room", "bed", name))
    name = re.sub(r"bath ?room", "bath", name)
    return re.sub(r"[^a-z0-9]", "", re.sub(r"s\b", "", name))


def rooms_for(a: Asked, case: Case, kinds: tuple) -> tuple[list[Room], str]:
    """The rooms an objection means, and a word when that is not certain."""
    of_kind = [r for r in case.plan.rooms if r.kind in kinds]
    if not a.rooms:
        return of_kind, ""
    found, missing = [], []
    for name in a.rooms:
        plain, number = _plain(name), re.search(r"\d+", name)
        kind = kind_of(name)
        every = plain in ("", "habitable") or kind not in kinds and kind == "room"
        same = [r for r in case.plan.rooms if _plain(r.name) == plain] if plain else []
        if not same and plain and not number:
            same = [r for r in case.plan.rooms if _plain(r.name).startswith(plain)]
        if not same and not number:
            same = of_kind if every else [r for r in case.plan.rooms if r.kind == kind]
        if same:
            found += [r for r in same if not any(r is f for f in found)]
        else:
            missing.append(name)
    more = f"{', '.join(missing)} was not found on this plan by its name" if missing else ""
    return found, more


def _few(rooms: list) -> list:
    return rooms[:MOST_ROOMS]


def _mm_up(v: float) -> int:
    return int(math.ceil(v * 100 - 1e-6)) * 10


def _stair(a: Asked, case: Case, out: Reply) -> None:
    least, tread, riser = comply.stair_rule(case.wish)
    words = a.words.lower()
    want = [
        k
        for k, p in (
            ("riser", r"riser"),
            ("tread", r"tread|going"),
            ("width", r"width|wide|narrow"),
        )
        if re.search(p, words)
    ]
    if not want:
        want = ["width"] if a.unit == "m" and (a.need or 0) > 0.6 else ["width", "tread", "riser"]
    if len(want) > 1 and a.need is not None:  # which of them the figure belongs to
        want = ["width"] if a.need > 0.6 else [w for w in want if w != "width"][:1]
    own = {"width": least, "tread": tread, "riser": riser}
    gujarat = case.book is not None and case.book.kind == "gujarat"
    if gujarat:
        text = ", ".join(
            f"{w} {'at most' if w == 'riser' else 'at least'} {figure(own[w], 'm')}" for w in want
        )
        _rule(
            out,
            f"For this use and a height of {case.wish.height:.2f} m: {text}",
            "table 13.2",
            case,
            own[want[0]] if len(want) == 1 else None,
            a,
        )
    elif a.need is None:
        out.rule = NO_COPY
        return _by_hand(a, case, out)
    else:
        out.rule = NO_COPY
    if not case.plan.stairs:
        out.todo.append("No stair was recognised on this plan. Measure it yourself")
        return _letter_only(a, out)
    bad, checked = [], 0
    for n, stair in enumerate(case.plan.stairs):
        wide, low, _ = details._measure(stair)
        name = "The stair" if len(case.plan.stairs) == 1 else f"Stair {n + 1}"
        got = {"width": wide, "tread": low, "riser": case.site.tall / max(stair.risers, 1)}
        for w in want:
            need = a.need if len(want) == 1 and a.need else own[w]
            v = got[w]
            if not v or w == "riser" and v > 0.25:
                out.todo.append(f"{name}: the {w} cannot be measured on this plan")
                continue
            checked += 1
            out.found.append(
                f"{name}: {w} {figure(v, 'm')}, {figure(need, 'm')} is "
                f"{'the most' if w == 'riser' else 'needed'}"
            )
            if v > need + 5e-4 if w == "riser" else v < need - NEAR:
                bad.append(stair)
                out.todo.append(
                    {
                        "width": f"{name}: draw every flight {(need - v) * 1000:.0f} mm wider. "
                        f"With two flights the stair room needs {2 * (need - v) * 1000:.0f} "
                        "mm more",
                        "tread": f"{name}: draw the steps {(need - v) * 1000:.0f} mm deeper",
                        "riser": f"{name}: {math.ceil(case.site.tall / need - 1e-6)} risers are "
                        f"needed for {case.site.tall:.2f} m, {stair.risers} are drawn",
                    }[w]
                )
    if "riser" in want:
        out.todo.append(
            f"Counted with {case.site.tall:.2f} m from floor to floor. Check that figure"
        )
    out.state = WRONG if bad else KEPT if checked else OPEN
    if bad:
        out.todo.append(
            "The editor moves walls but does not draw steps anew. Draw the stair in "
            "CAD or with the stair sheet"
        )
    _show(out, case, [s.area for s in bad or case.plan.stairs])


def _open(case: Case, room: Room) -> tuple[list[Opening], float, float]:
    """Openings to the open air, their glass, and the glass of all openings."""
    behind = comply.Behind(case.plan)
    sky = [
        o
        for n in range(len(room.sides))
        for a, b, o in room.cuts(n)
        if behind.at(room, n, a, b) != "r"
    ]
    sky = [o for n, o in enumerate(sky) if not any(o is s for s in sky[:n])]
    return (
        sky,
        sum(comply._glass(o, case.wish) for o in sky if o.kind == "window"),
        sum(comply._glass(o, case.wish) for o in room.openings),
    )


def _glass_fix(case: Case, room: Room, want: float, vent: bool, have: float
               ) -> tuple[str, list[dict]]:
    """Wider or new windows until ``want`` square metres are reached; ``have`` are there."""
    new = copy.deepcopy(case.plan)
    spot = next(n for n, r in enumerate(case.plan.rooms) if r is room)
    mine = new.rooms[spot]
    if vent:
        got = comply._vent(new, mine, want)
        now = sum(comply._glass(o, case.wish) for o in mine.openings if o.kind == "window")
    else:
        old = sum(comply._glass(o, case.wish) for o in mine.openings)
        got = comply._more_light(new, mine, want - have, case.wish)
        now = have + sum(comply._glass(o, case.wish) for o in mine.openings) - old
    if not got or now < want - 0.01:
        return "", []
    ops = [
        op
        for old, o in looks._new_openings(case.plan, new).get(room.name, ())
        for op in looks._opening_ops(case.sheet, old, o)
    ]
    return got[0], ops


def _light(a: Asked, case: Case, out: Reply) -> None:
    vent = a.topic == "vent"
    shown, lost = rooms_for(a, case, ("toilet",) if vent else (*comply.LIVED, "kitchen"))
    if vent:
        shown = [r for r in shown if r.kind == "toilet"]
    if lost:
        out.todo.append(lost)
    gujarat = case.book is not None and case.book.kind == "gujarat"
    clause = ("13.4.4" if vent else "13.4.1") if gujarat else ""
    share = None
    if vent and gujarat:
        _rule(
            out,
            "A window or ventilator of at least 0.25 sq m to the open air or a shaft",
            clause,
            case,
            0.25 if a.unit == "sq m" else None,
            a,
        )
    elif gujarat:
        _rule(
            out,
            "Doors, windows and ventilators together at least one seventh of the floor, with a "
            "window to the open air. A fan or air conditioning may make up what is missing",
            clause,
            case,
            100 / 7 if a.unit == "%" else None,
            a,
        )
    elif a.need is None or a.unit == "m":
        out.rule = NO_COPY
    else:
        out.rule = NO_COPY
    if a.need is not None and a.unit == "%":
        share = a.need / 100
    if re.search(r"shaft|duct|o\.?t\.?s", a.words, re.I) and a.unit == "m":
        out.todo.append("The size of a shaft cannot be judged here. Measure it on the drawing")
        return _letter_only(a, out)
    if not shown:
        out.todo.append("The room was not found on this plan. Choose it yourself")
        return _letter_only(a, out)
    if not gujarat and a.need is None:
        out.todo.append(
            "Choose the building rules in the figures of the project, so that the "
            "windows can be measured against them"
        )
    bad = []
    for room in shown:
        sky, glass, whole = _open(case, room)
        # The Gujarat rule counts every door and window of a room, all others only those to the
        # open air, and so does an office that asks for a window of some size.
        own = a.unit == "sq m" and a.need or not gujarat
        have = glass if vent else sum(comply._glass(o, case.wish) for o in sky) if own else whole
        need = (
            a.need
            if a.unit == "sq m" and a.need
            else room.shape.area * share
            if share
            else (0.25 if vent else room.shape.area / 7)
            if gujarat
            else None
        )
        words = (
            f"{room.name}: {figure(have, 'sq m')} of {'window' if vent else 'doors and windows'}"
        )
        if not sky:
            words += ", none to the open air"
        if need is None:
            out.found.append(words)
            continue
        out.found.append(f"{words}, {figure(need, 'sq m')} is needed")
        if sky and have >= need - NEAR_AREA:
            continue
        bad.append(room)
        if len(bad) > MOST_ROOMS:
            continue
        text, ops = _glass_fix(case, room, need + 0.002, vent, have)
        why = case.try_ops(ops) if ops else "no outer wall has room for it"
        if ops and not why:
            out.fixes.append(Fix(f"{room.name}: {text}", ops=ops))
        else:
            out.todo.append(
                f"{room.name}: a window could not be placed ({why.rstrip('.')}). Ask the "
                "office whether a shaft or a fan is accepted"
            )
    judged = any("is needed" in f for f in out.found)
    out.state = WRONG if bad else KEPT if judged else OPEN
    if judged:
        out.todo.append(f"Windows are counted {case.wish.glass:g} m high. Check that figure")
    if judged and not bad:
        out.todo.append("As it is measured here, the plan has this. Show the office where")
    out.rooms = [r.name for r in bad or _few(shown)]
    _show(out, case, [r.shape for r in bad or shown][: 1 if a.rooms else MOST_ROOMS])


def _axes(case: Case, room: Room) -> tuple[Polygon | None, float, float]:
    at = Point(case.sheet.to_edit(room.shape.representative_point().coords[0]))
    shape = next((r for r in case.rooms if r.contains(at)), None)
    if shape is None:
        return None, 0, 0
    x0, y0, x1, y1 = shape.bounds
    return shape, x1 - x0, y1 - y0


def _larger(case: Case, room: Room, area: float, wide: float) -> tuple[list[Fix], str]:
    """Sentences for the editor that bring a room to an area and a width."""
    name = case.say_name(room)
    shape, w, d = _axes(case, room)
    if shape is None or not name:
        return [], "the editor does not know this room by a name"
    out, why = [], ""
    short = "wide" if w <= d else "deep"
    now, other = min(w, d), max(w, d)
    base = max(now, wide)
    grown = shape.area + (base - now) * other
    options = []
    if grown >= area - 1e-6:
        options.append({short: base} if base > now + 1e-6 else {})
    else:
        options.append({short: base + (area - grown) / other})
        far = "deep" if short == "wide" else "wide"
        options.append(
            ({short: base} if base > now + 1e-6 else {}) | {far: other + (area - grown) / base}
        )
    for sizes in options:
        if other < wide - 1e-6:  # the long side is too short as well
            far = "deep" if short == "wide" else "wide"
            sizes = {short: base, far: wide} | sizes
            sizes[far] = max(sizes[far], wide)
        if not sizes:
            continue
        text = f"make {name} " + " and ".join(f"{_mm_up(v)} mm {k}" for k, v in sizes.items())
        bad = case.try_say(text)
        if bad:
            why = bad
        else:
            out.append(
                Fix(
                    f"{room.name}: "
                    + " and ".join(
                        f"{_mm_up(v):,} mm {k}, now {(w if k == 'wide' else d) * 1000:,.0f}"
                        for k, v in sizes.items()
                    ),
                    say=text,
                )
            )
    return out, why.rstrip(".")


def _room(a: Asked, case: Case, out: Reply) -> None:
    shown, lost = rooms_for(a, case, ("bed", "living", "work", "kitchen", "toilet", "store"))
    if lost:
        out.todo.append(lost)
    gujarat = case.book is not None and case.book.kind == "gujarat"
    if a.need is None:
        out.rule = "Least sizes of the National Building Code 2016, Part 3, as advice"
        out.todo.append("The letter gives no size. Ask the office which one it wants")
    elif gujarat and shown and all(r.kind == "toilet" for r in shown) and a.unit == "sq m":
        _rule(out, "A toilet of at least 0.9 sq m", "clause 13.9.1", case, 0.9, a)
    else:
        out.rule = NO_COPY
    if not shown:
        out.todo.append("The room was not found on this plan. Choose it yourself")
        return _letter_only(a, out)
    bad, judged = [], 0
    for room in shown:
        area, wide = room.shape.area, comply._wide(room.shape)
        nbc = comply._needs(case.plan, room)
        need = (
            (0.0, a.need)
            if a.unit == "m" and a.need
            else (a.need, 0.0)
            if a.need
            else (nbc[:2] if nbc else (0.0, 0.0))
        )
        words = f"{room.name}: {figure(area, 'sq m')}, {figure(wide, 'm')} at its narrow side"
        if not any(need):
            out.found.append(words)
            continue
        judged += 1
        asked = " and ".join(figure(v, u) for v, u in zip(need, ("sq m", "m")) if v)
        if a.most and a.need:
            out.found.append(f"{words}. {asked} is the most")
            if (area if a.unit == "sq m" else wide) > a.need + NEAR_AREA:
                bad.append(room)
                out.todo.append(f"{room.name}: make it smaller")
            continue
        out.found.append(f"{words}. {asked} is {'needed' if a.need else 'advised'}")
        if area >= need[0] - NEAR_AREA and wide >= need[1] - NEAR:
            continue
        bad.append(room)
        if len(bad) > MOST_ROOMS:
            continue
        fixes, why = _larger(case, room, *need)
        out.fixes += fixes
        if not fixes:
            out.todo.append(
                f"{room.name}: no single wall can move for this ({why}). Change the plan by hand"
            )
    out.state = WRONG if bad and a.need else KEPT if judged and not bad else OPEN
    if out.state == KEPT:
        out.todo.append("As it is measured here, the plan has this. Show the office where")
    out.rooms = [r.name for r in bad or _few(shown)]
    _show(out, case, [r.shape for r in bad or shown][: 1 if a.rooms else MOST_ROOMS])


def _passage(a: Asked, case: Case, out: Reply) -> None:
    ask = replace(a, rooms=[n for n in a.rooms if kind_of(n) == "passage"])
    shown, lost = rooms_for(ask, case, ("passage",))
    if lost:
        out.todo.append(lost)
    out.rule = NO_COPY
    if not shown:
        out.todo.append("No passage was found on this plan by its name. Measure it yourself")
        return _letter_only(a, out)
    bad = []
    for room in shown:
        wide = comply._wide(room.shape)
        out.found.append(
            f"{room.name}: {figure(wide, 'm')} at its widest free part"
            + (f", {figure(a.need, 'm')} is needed" if a.need else "")
        )
        if a.need and wide < a.need - NEAR:
            bad.append(room)
            if len(bad) > MOST_ROOMS:
                continue
            fixes, why = _larger(case, room, 0.0, a.need)
            out.fixes += fixes
            if not fixes:
                out.todo.append(
                    f"{room.name}: no single wall can move for this ({why}). Change the "
                    "plan by hand"
                )
    out.state = WRONG if bad else OPEN
    if not bad:
        out.todo.append("A passage can be narrower at one place. Look along its whole length")
    out.rooms = [r.name for r in bad or _few(shown)]
    _show(out, case, [r.shape for r in bad or shown])


def _entry(a: Asked, case: Case, out: Reply) -> None:
    words = a.words.lower()
    main = re.search(r"\b(?:main|entrance|front|entry|flat) ", words + " ")
    doors: list[tuple[str, Opening]] = []
    if main:
        found = comply.entrance(case.plan)
        doors = [("The front door", found[1])] if found else []
    else:
        shown, lost = rooms_for(a, case, ("toilet", "bed", "kitchen", "living", "work", "room"))
        if lost:
            out.todo.append(lost)
        seen = []
        for room in shown:
            for o in room.openings:
                if o.kind == "door" and not any(o is s for s in seen):
                    seen.append(o)
                    doors.append((f"A door of {room.name}", o))
    if case.book and case.book.kind == "gujarat" and main and case.site.use != rules.HOUSE:
        _rule(out, "A front door of at least 0.90 m", "clause 13.1.6", case, 0.9, a)
        need = a.need or 0.9
    else:
        out.rule, need = NO_COPY, a.need
    if not doors or not need:
        out.todo.append(
            "The door was not found on this plan. Measure it yourself"
            if not doors
            else "The letter gives no width. Ask the office which one it wants"
        )
        out.found += [f"{n}: {figure(o.width, 'm')}" for n, o in doors[:MOST_ROOMS]]
        return _letter_only(a, out)
    bad = []
    most = a.most and a.need is not None
    for name, o in doors:
        ok = o.width <= need + NEAR if most else o.width >= need - NEAR
        if ok and len(doors) > 4:
            continue
        out.found.append(f"{name}: {figure(o.width, 'm')}, {figure(need, 'm')} is "
                         f"{'the most' if most else 'needed'}")
        if ok:
            continue
        bad.append(o)
        e = case.sheet.element(o.shape, "door")
        ops = [{"op": "width", "id": e.id, "width": round(need, 4)}] if e else []
        why = case.try_ops(ops) if ops else "the editor does not know this door"
        if why:
            out.todo.append(f"{name}: it cannot simply be made {'narrower' if most else 'wider'} "
                            f"({why.rstrip('.')})")
        else:
            out.fixes.append(
                Fix(f"{name}: {figure(need, 'm')} wide, now {figure(o.width, 'm')}", ops=ops)
            )
    if not out.found:
        out.found.append(f"All {len(doors)} doors are at {'most' if most else 'least'} "
                         f"{figure(need, 'm')} wide")
    out.state = WRONG if bad else KEPT
    out.todo.append("Measured is the opening in the wall. The frame makes the free width smaller")
    _show(out, case, [o.shape.buffer(0.3) for o in bad or [d for _, d in doors[:1]]])


# --------------------------------------------------------------------------- #
# On the plot
# --------------------------------------------------------------------------- #

ASK_BOOK = (
    "Choose the building rules in the figures of the project, so that the letter can be "
    "compared with them"
)
ASK_PLOT = "Type the plot area in the figures of the project"


def _judge(a: Asked, out: Reply) -> None:
    """Only the letter's own figures are there."""
    _letter_only(a, out)
    if (
        a.have is not None
        and a.need is not None
        and (a.have > a.need) == a.most
        and abs(a.have - a.need) > 1e-9
    ):
        out.state = TOLD
        out.todo.append("The figure on the drawing is taken from the letter. Measure it yourself")


def _margin(a: Asked, case: Case, out: Reply) -> None:
    site = case.site
    if case.book is None or not site.plot:
        out.rule = NO_COPY if case.book is None else ""
        out.todo.append(ASK_BOOK if case.book is None else ASK_PLOT)
    else:
        m = rules.margins(case.book, site.use, site.road, site.plot, case.wish.height)
        side = {
            "front": m.front,
            "rear": m.rear,
            "side": m.side,
            "left": m.side,
            "right": m.side,
        }.get(a.side)
        _rule(
            out,
            f"For {site.road:g} m of road, {site.plot:,.0f} sq m of plot and a height of "
            f"{case.wish.height:.2f} m: front {m.front:g} m, rear {m.rear:g} m, side {m.side:g} m"
            + (f" on {m.sides} side{'s' if m.sides != 1 else ''}" if m.side else ""),
            m.clause,
            case,
            side,
            a,
        )
        if side is None and a.need is not None:
            out.todo.append(
                "The letter does not say which margin it means in words that are "
                "understood. Compare its figure with the three above"
            )
    _judge(a, out)
    short = a.need - a.have if a.need is not None and a.have is not None and not a.most else 0
    if short > 1e-6:
        for word, way in (("left", "to the right"), ("right", "to the left"), ("top", "down"),
                          ("bottom", "up")):
            text = f"move all outer walls on the {word} {_mm_up(short)} mm {way}"
            if case.rooms and not case.try_say(text):
                out.fixes.append(
                    Fix(
                        f"If this is the {word} side of the plan: outer walls "
                        f"{_mm_up(short):,} mm in",
                        say=text,
                    )
                )
        out.todo.append(
            f"Or move the whole building by {figure(short, 'm')}, if the other side has "
            "that much to spare"
        )
    out.todo.append(
        "This floor plan does not show the plot line, so the margin is not measured "
        "here. The approval drawings place the building on the plot"
    )


def _height(a: Asked, case: Case, out: Reply) -> None:
    if case.book is None:
        out.rule = NO_COPY
        out.todo.append(ASK_BOOK)
        return _judge(a, out)
    limit, clause = rules.most_height(case.book, case.site.use, case.site.road)
    _rule(out, f"At most {limit:g} m on a road of {case.site.road:g} m", clause, case, limit, a)
    _judge(a, out)
    high = case.wish.height
    out.found.append(
        f"{case.site.floors} floor{'s' if case.site.floors > 1 else ''} of "
        f"{case.site.tall:.2f} m make {high:.2f} m with a plinth of "
        f"{plots.PLINTH:g} m"
    )
    most = a.need if a.need is not None and a.most else limit
    top = max(high, a.have or 0)
    if top > most + 1e-6:
        out.state = WRONG
        out.todo.append(f"Take {figure(top - most, 'm')} off the height: fewer or lower floors")
    out.todo.append("Check the number of floors in the figures of the project")


def _fsi(a: Asked, case: Case, out: Reply) -> None:
    site = case.site
    if case.book is None:
        out.rule = NO_COPY
        out.todo.append(ASK_BOOK)
    else:
        base, most, clause = rules.fsi(case.book, site.zone, site.road, site.plot or 500, site.use)
        _rule(
            out,
            f"FSI {base:g} comes with the plot"
            + (f", up to {most:g} against payment" if base < most < rules.FREE else ""),
            clause,
            case,
            None if a.unit != "" or a.need in (base, most) else base,
            a,
        )
        if a.need in (base, most) and a.unit == "":
            out.agrees = True
    if not site.plot or case.plan is None or not case.plan.rooms:
        out.todo.append(ASK_PLOT)
        return _judge(a, out)
    counted = permit.counted(case.plan) * site.floors + site.others
    used = counted / site.plot
    out.found.append(
        f"{counted:,.2f} sq m are counted on {site.plot:,.2f} sq m of plot: FSI {used:.3f}"
    )
    limit = (
        a.need
        if a.need is not None and a.unit == ""
        else a.need / site.plot
        if a.need and a.unit == "sq m" and a.most
        else rules.fsi(case.book, site.zone, site.road, site.plot, site.use)[0]
        if case.book
        else None
    )
    if limit is None:
        return _letter_only(a, out)
    if used > limit + 0.0005:
        out.state = WRONG
        out.todo.append(
            f"Take {(used - limit) * site.plot:,.2f} sq m off, or pay for more FSI where "
            "the rules sell it"
        )
    else:
        out.state = KEPT
        out.todo.append(
            f"By this measuring {(limit - used) * site.plot:,.2f} sq m are left. Lay the "
            "area calculation beside the one of the office"
        )
    out.todo.append(
        "Counted are this plan, the number of floors and the other floors as typed in "
        "the figures of the project. Check them"
    )


def _coverage(a: Asked, case: Case, out: Reply) -> None:
    site = case.site
    limit = rules.coverage(case.book, site.plot) if case.book and site.plot else None
    if limit:
        _rule(
            out,
            f"At most {limit[0] * 100:g}% of the plot",
            limit[1],
            case,
            limit[0] * 100 if a.unit == "%" else None,
            a,
        )
    else:
        out.rule = NO_COPY
    if not site.plot or case.plan is None or not case.plan.rooms:
        out.todo.append(ASK_PLOT)
        return _judge(a, out)
    ground = permit.outline(case.plan).area
    out.found.append(
        f"The plan covers {ground:,.2f} sq m, {ground / site.plot * 100:.1f}% of the plot"
    )
    most = (
        a.need / 100 * site.plot
        if a.need and a.unit == "%"
        else a.need
        if a.need and a.unit == "sq m"
        else limit[0] * site.plot
        if limit
        else None
    )
    if most is None:
        return _letter_only(a, out)
    out.state = WRONG if ground > most + 0.05 else KEPT
    out.todo.append(
        f"Take {ground - most:,.2f} sq m off the ground floor"
        if out.state == WRONG
        else "As it is measured here, the plan has this. Show the office where"
    )


def _parking(a: Asked, case: Case, out: Reply) -> None:
    site = case.site
    got = None
    if case.book is None:
        out.rule = NO_COPY
        out.todo.append(ASK_BOOK)
    elif not site.plot or case.plan is None or not case.plan.rooms:
        out.todo.append(ASK_PLOT)
    else:
        built = permit.counted(case.plan) * site.floors + site.others
        got = rules.parking(case.book, site.use, site.plot, built, permit.outline(case.plan).area)
        if got is None:
            out.rule = NO_COPY
        else:
            parts = [
                f"{got[k]:,.{d}f} {n}"
                for k, n, d in (
                    ("cars", "cars", 0),
                    ("scooters", "scooters", 0),
                    ("area", "sq m", 1),
                )
                if k in got
            ]
            value = (
                got.get("area") if a.unit == "sq m" else got.get("cars") if a.unit == "" else None
            )
            _rule(
                out,
                f"For {built:,.1f} sq m of counted area: {' and '.join(parts)}",
                got["clause"],
                case,
                value,
                a,
            )
    _judge(a, out)
    out.todo.append(
        "Parking is not on a floor plan. Lay it out with the parking tool and attach that sheet"
    )


def _common(a: Asked, case: Case, out: Reply) -> None:
    site = case.site
    if case.book is None or not site.plot:
        out.rule = NO_COPY if case.book is None else ""
        out.todo.append(ASK_BOOK if case.book is None else ASK_PLOT)
    else:
        need, clause = rules.common_plot(case.book, site.plot, case.wish.height, site.use)
        if clause:
            _rule(
                out,
                f"A common plot of {need:,.1f} sq m",
                clause,
                case,
                need if a.unit == "sq m" else None,
                a,
            )
        else:
            out.rule = "By the rule kept here this plot needs no common plot"
            out.clause = case.book.code
            out.agrees = False if a.need else None
    _judge(a, out)
    out.todo.append("The common plot is not on a floor plan. Check it on the site plan")


def _road(a: Asked, case: Case, out: Reply) -> None:
    got = (
        rules.use_check(case.book, case.site.use, case.site.road, case.site.zone)
        if case.book
        else None
    )
    if got:
        _rule(out, got[1], got[2], case)
    else:
        out.rule = NO_COPY
    _letter_only(a, out)
    out.found.append(f"The project is set to a road of {case.site.road:g} m")
    out.todo.append("Compare the road and the zone with the zoning certificate")


def _headroom(a: Asked, case: Case, out: Reply) -> None:
    if (
        case.book
        and case.book.kind == "gujarat"
        and re.search(r"floor|storey|room|ceiling|clear", a.words, re.I)
        and not re.search(
            r"plinth|parapet|basement|stilt|cabin|stair|toilet|bath|passage", a.words, re.I
        )
    ):
        _rule(out, "Floors at least 2.90 m from floor to floor", "clause 13.1.7", case, 2.9, a)
        need = a.need or 2.9
        out.found.append(f"The project is set to {case.site.tall:.2f} m from floor to floor")
        # The clear height is less than this by the slab, which no plan shows.
        out.state = OPEN if case.site.tall >= need - 1e-6 else WRONG
        out.todo.append(
            "Heights are not on a floor plan. Check the section, and whether the letter "
            "means the clear height under the slab"
        )
        if out.state == WRONG:
            out.todo.append(
                f"Raise the floor by {figure(need - case.site.tall, 'm')} on the section"
            )
        return
    out.rule = NO_COPY
    _judge(a, out)
    out.todo.append("Heights are not on a floor plan. Check the section")


def _telecom(a: Asked, case: Case, out: Reply) -> None:
    site = case.site
    got, known = None, False
    if case.book and case.plan is not None and case.plan.rooms:
        known = True
        built = permit.built(case.plan) * site.floors + site.others
        got = rules.telecom(case.book, site.use, built, case.wish.height)
    if got:
        _rule(out, got[0], got[1], case)
    else:
        out.rule = (
            "By the rule kept here this building needs no telecom room"
            if known and case.book.kind == "gujarat"
            else NO_COPY
        )
    _letter_only(a, out)
    out.todo.append("Show the room or the cabinet on the ground floor plan")


def _line(a: Asked, case: Case, out: Reply) -> None:
    volts = re.search(r"(\d+) ?k\.? ?v", a.words, re.I)
    if volts and case.book and case.book.kind == "gujarat" and float(volts[1]) <= 1200:
        far = rules.line_distance(float(volts[1]))
        _rule(
            out,
            f"{far:g} m to each side of the middle of a line of {volts[1]} kV",
            "table 20.1",
            case,
            far,
            a,
        )
    else:
        out.rule = NO_COPY
        out.todo.append("Ask the electricity company for the voltage and the distance")
    _judge(a, out)
    out.todo.append("Show the line and the distance on the site plan")


def _no_copy(a: Asked, case: Case, out: Reply) -> None:
    out.rule = NO_COPY
    _judge(a, out)
    out.todo.append(
        {
            "projection": "Shorten the balcony or the projection, or show the clause that "
            "allows it",
            "ramp": "Show the ramp with its slope, width and rails on the ground floor plan",
            "lift": "Show the lift with its size and lobby on every floor plan",
            "water": "Show the percolation well and its section on the site plan",
            "tank": "Show the tanks and the drains with sizes on the site plan",
            "solar": "Show the place for solar panels on the terrace plan",
            "tree": "Show the trees with their number on the site plan",
        }.get(a.topic, "Check it on the drawing")
    )


# --------------------------------------------------------------------------- #
# On the sheet
# --------------------------------------------------------------------------- #


def _only(case: Case, *tests: Callable) -> list[Finding]:
    s = copy.copy(case.sheet)
    s.findings, s.passed, s.skipped = [], [], []
    for test in tests:
        test(s)
    return s.findings


def _sizes(a: Asked, case: Case, out: Reply) -> None:
    got = sum(bool(d["ok"]) for d in case.sheet.found["dimensions"])
    out.found.append(f"{got} written sizes were read on this plan")
    if case.plan is None or not case.plan.rooms:
        return _by_hand(a, case, out)
    if got < 4:
        out.state = WRONG
        out.todo.append(
            "Write the sizes on the plan. The working drawings of this software have them all"
        )
        return
    found = _only(case, looks.missing_sizes)
    named = [_plain(n) for n in a.rooms if _plain(n)]
    if named and any(f.at is not None for f in found):
        mine = [f for f in found if f.at is None or any(n in _plain(f.text) for n in named)]
        found = mine or found
    for f in found:
        out.found.append(f.text)
        if f.ops and not case_ops(case, f.ops):
            out.fixes.append(Fix(f"{f.text}: add the size", ops=f.ops))
        elif f.fix:
            out.todo.append(f.fix)
    out.state = WRONG if found else KEPT
    if not found:
        out.todo.append(
            "Every named room can be measured by its written sizes. Ask the office which "
            "size it misses"
        )
    _show(out, case, [f.at for f in found if f.at is not None])


def case_ops(case: Case, ops: list[dict]) -> str:
    """Sizes and words are no walls, so only walls need the trial."""
    walls = [o for o in ops if o["op"] in changes.KINDS]
    return case.try_ops(walls) if walls else ""


def _names(a: Asked, case: Case, out: Reply) -> None:
    if case.plan is None or not case.plan.rooms:
        return _by_hand(a, case, out)
    bare = [r for r in case.plan.rooms if r.name.startswith("Room")]
    out.found.append(
        f"{len(case.plan.rooms) - len(bare)} of {len(case.plan.rooms)} rooms have a name"
    )
    out.found += [f"No name in a room of {figure(r.shape.area, 'sq m')}" for r in bare[:MOST_ROOMS]]
    out.state = WRONG if bare else KEPT
    out.todo.append(
        "Write the use into every room: click the room in the editor"
        if bare
        else "Every closed room has its name. Ask the office which one it misses"
    )
    _show(out, case, [r.shape for r in bare])


def _match(a: Asked, case: Case, out: Reply) -> None:
    from . import audit

    _letter_only(a, out)
    if case.plan is not None and case.plan.rooms:
        found = [
            f
            for f in _only(case, audit._sizes, audit._sums, *audit.IN_PLAN)
            if f.kind in ("size", "room")
        ]
        out.found += [f.text for f in found[:8]]
        out.state = WRONG if any(f.sure for f in found) else OPEN
        _show(out, case, [f.at for f in found[:8] if f.at is not None])
        if not found:
            out.found.append("On this plan no written size contradicts what is drawn")
    out.todo.append(
        "Lay plan, section, elevation and area table beside each other. Only this plan is "
        "compared here"
    )


def _made(what: str) -> Callable:
    def reply(a: Asked, case: Case, out: Reply) -> None:
        _letter_only(a, out)
        out.todo.append(
            f"{what}. The approval drawings of this software have it: make them from this "
            "plan and attach that sheet"
        )

    return reply


_SHEETS = {
    "size": _sizes,
    "name": _names,
    "match": _match,
    "north": _made("Add a north arrow"),
    "scale": _made("Write the scale under the drawing"),
    "view": _made("Add the section or the elevation"),
    "site": _made("Add the site plan"),
    "table": _made("Add the area table"),
}
_PLANS = {
    "stair": _stair,
    "vent": _light,
    "light": _light,
    "room": _room,
    "entry": _entry,
    "passage": _passage,
}
_PLOTS = {
    "margin": _margin,
    "height": _height,
    "fsi": _fsi,
    "coverage": _coverage,
    "parking": _parking,
    "common": _common,
    "road": _road,
    "headroom": _headroom,
    "telecom": _telecom,
    "line": _line,
}
