"""Editing a plan from the page: start, try a change, apply it.

The page keeps the plan and its history; the server keeps only a copy in memory so that a drag does
not send the whole plan each time. When the copy is gone (restart, too many plans) the answer is 410
and the page sends the plan again.
"""

import json
import math
import secrets
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

import shapely
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from shapely.geometry import Point, Polygon

from .. import convert, marking, scale
from ..model import TEXT, WALL, DrawingError, Item, Items, item_from_dict
from ..site import audit, looks, rules
from ..site.findings import KINDS
from . import change as changes
from . import elements, impact, lines, things
from .doubt import doubts, weigh
from .elements import Model
from .mean import understand
from .reread import reread

router = APIRouter(prefix="/api/edit")
MOST_PLANS = 6
MAX_BYTES = 50 * 1024 * 1024
MAX_CHANGES = 200_000  # characters
MAX_ITEMS = 1_000_000
MAX_WORDS = 1_000  # characters of one typed instruction


@dataclass
class Plan:
    """One plan being edited, as the page last had it."""

    model: Model
    rooms: list
    items: dict[int, Item]
    version: int = 0
    seen: dict = field(default_factory=dict)  # what was measured on the plan as it is
    priced: dict = field(default_factory=dict)  # what it costs
    sheet: tuple | None = None  # the plan as the check sees it, for its version
    next: tuple | None = None  # the same for the last change that was looked at, not yet made
    lock: threading.Lock = field(default_factory=threading.Lock)


_OPEN: OrderedDict[str, Plan] = OrderedDict()
_LOCK = threading.Lock()


def _keep(plan: Plan) -> str:
    token = secrets.token_urlsafe(16)
    with _LOCK:
        _OPEN[token] = plan
        while len(_OPEN) > MOST_PLANS:
            _OPEN.popitem(last=False)
    return token


def _get(token: str) -> Plan:
    with _LOCK:
        plan = _OPEN.get(token)
        if plan is None:
            raise HTTPException(410, "The plan has to be sent again.")
        _OPEN.move_to_end(token)
        return plan


def name_rooms(rooms: list, items, m: Model) -> list[dict]:
    """Every room with its area and the name written in it."""
    texts = [(Point(m.to_plan(i.text_center())), " ".join(i.text.split())) for i in items
             if i.kind == "text" and i.layer == TEXT and marking.is_room(i.text)]
    tree = shapely.STRtree([p for p, _ in texts]) if texts else None
    out = []
    for room in rooms:
        inside = sorted(tree.query(room, "contains")) if tree is not None else []
        at = room.representative_point()
        out.append({"at": [round(at.x, 3), round(at.y, 3)], "area": round(room.area, 3),
                    "names": [texts[i][1][:60] for i in inside][:3],
                    "ring": [[round(x, 3), round(y, 3)] for x, y in room.exterior.coords[:-1]],
                    "holes": [[[round(x, 3), round(y, 3)] for x, y in r.coords[:-1]]
                              for r in room.interiors]})
    return out


def _state(plan: Plan, token: str, items) -> dict:
    return {"token": token, "version": plan.version, "model": plan.model.to_dict(),
            "rooms": name_rooms(plan.rooms, items, plan.model),
            "doubts": [d.to_dict() for d in doubts(plan.model, plan.rooms, list(items))],
            "warnings": plan.model.warnings}


def _exact(model: Model, ids=None) -> Model:
    """The elements with just the digits that the page gets, so both always hold the same."""
    for i in model.elements if ids is None else ids:
        if i in model.elements:
            model.elements[i] = elements.element(model.elements[i].to_dict())
    return model


def _load(drawing: UploadFile) -> Plan:
    from ..server import _drawing

    items, mm, box, _ = _drawing(drawing)
    model = getattr(items, "model", None)
    if model is None:
        plan, origin, _ = convert.layout(items, mm, box)
        model = elements.take_apart(plan, origin, 1000 / mm, box)
        weigh(model, items)
        model = _exact(model)
        if not model.of("wall", "block"):
            raise DrawingError("No walls were found. Set the wall layer first.")
    return Plan(model, changes.rooms_of(model), {i.id: i for i in items})


@router.post("/start")
def start(drawing: UploadFile = File(...)) -> dict:
    """Takes the walls and openings out of a drawing, or takes up an edited one again."""
    try:
        plan = _load(drawing)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _state(plan, _keep(plan), plan.items.values())


def _asked(text: str) -> list[dict]:
    if len(text) > MAX_CHANGES:
        raise HTTPException(413, "Too many changes at once.")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise HTTPException(422, "The change is not valid.") from exc
    if not isinstance(data, list) or not data or not all(isinstance(c, dict) for c in data):
        raise HTTPException(422, "The change is not valid.")
    return data


def _parted(asked: list[dict]) -> tuple[list[dict], list[dict]]:
    """Changes of walls and openings, and changes of single lines and words."""
    return ([c for c in asked if c.get("op") not in things.KINDS],
            [c for c in asked if c.get("op") in things.KINDS])


def _split(plan: Plan, change: str) -> tuple[list[dict], list[dict]]:
    walls, rest = _parted(_asked(change))
    if walls and any(plan.items[n].layer == WALL for n in _taken(rest) if n in plan.items):
        raise HTTPException(422, "Change the wall and its single lines one after the other.")
    return walls, rest


def _taken(rest: list[dict]) -> set[int]:
    """The lines that such changes name."""
    if any("items" in c and not isinstance(c["items"], list) for c in rest):
        raise HTTPException(422, "Choose the lines to change.")
    named = [n for c in rest for n in (c.get("item"), *(c.get("items") or []))]
    return {n for n in named if isinstance(n, int)}


def _done(plan: Plan, asked: list[dict]) -> changes.Result:
    if asked:
        return changes.apply(plan.model, asked, plan.rooms)
    return changes.Result(plan.model, [], [], [], plan.rooms, [], [])


def _about(plan: Plan, done: changes.Result) -> dict:
    """What a change does, for the preview: elements, rooms and problems."""
    was, now = (sum(r.area for r in rooms) for rooms in (done.before, done.after))
    told = list({p.text: p for p in reversed(done.problems)}.values())[::-1]  # each once
    return {"ok": done.ok, "problems": [p.to_dict() for p in told],
            "step": changes.difference(plan.model, done.model),
            "area": [round(was, 3), round(now, 3)],
            "rooms": name_rooms(done.after, plan.items.values(), done.model)
            if done.after else []}


@router.post("/try")
def attempt(token: str = Form(..., max_length=40), version: int = Form(...),
            change: str = Form(...)) -> dict:
    """A preview: nothing is kept."""
    plan = _get(token)
    asked = _asked(change)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        try:
            walls, rest = _parted(asked)
            done = _done(plan, walls)
            if not rest:
                return _about(plan, done)
            page = things.apply(plan.items, rest, done.model)
            if not walls:
                done = _again(plan, done, plan.items, page.gone, list(page.new.values()))
            return _about(plan, done) | {"things": {
                "gone": page.gone, "set": [i.to_dict() for i in page.new.values()]}}
        except DrawingError as exc:
            return {"ok": False, "refused": changes.plain(str(exc)), "problems": [], "step": None}


def _again(plan: Plan, done: changes.Result, items: dict[int, Item], gone, new: list[Item]
           ) -> changes.Result:
    """The walls read again where single lines of them were changed."""
    touched = [items[n] for n in gone if n in items] + new
    if not any(i.layer == WALL for i in touched):
        return done
    out = set(gone)
    model = reread(done.model, [*(i for n, i in items.items() if n not in out), *new], touched)
    if model is done.model:
        return done
    for e in done.model.elements.values():  # a lock also holds for the lines it is drawn with
        now = model.elements.get(e.id)
        if e.locked and (now is None or e.shape.symmetric_difference(now.shape).area > 2e-3
                         or math.dist(e.a, now.a) + math.dist(e.b, now.b) > 0.01):
            raise DrawingError(f"{e.id} is locked, and these lines belong to it. Unlock it first.")
    return replace(done, model=_exact(model, [i for i, e in model.elements.items()
                                              if plan.model.elements.get(i) is not e]),
                   rooms=changes.rooms_of(model))


def _more(plan: Plan, drawn: lines.Redrawn, rest: list[dict], model: Model) -> lines.Redrawn:
    """The changes of lines and words on top of what the walls already changed."""
    gone = set(drawn.gone)
    here = {n: i for n, i in plan.items.items() if n not in gone}
    here |= {i.id: i for i in drawn.items}
    # What the walls took with them does not have to be erased once more.
    rest = [c | {"items": [n for n in c["items"] if n not in gone]}
            if c.get("op") == "erase" and isinstance(c.get("items"), list) else c for c in rest]
    rest = [c for c in rest if c.get("op") != "erase" or c.get("items") or c.get("item")]
    page = things.apply(here, rest, model)
    old = [n for n in page.gone if n in plan.items]
    fresh = [i for i in drawn.items if i.id not in set(page.gone)] + list(page.new.values())
    handles = {plan.items[n].handle for n in old if plan.items[n].handle}
    return lines.Redrawn(sorted(gone | set(old)), fresh, sorted({*drawn.handles, *handles}),
                         drawn.notes)


def _make(plan: Plan, walls: list[dict], rest: list[dict], force: bool
          ) -> tuple[changes.Result, lines.Redrawn | None]:
    """The changed walls and lines. ``plan`` itself stays as it is. Without lines when the check
    found a mistake and ``force`` is not set."""
    done = _done(plan, walls)
    if not done.ok and not force:
        return done, None
    _exact(done.model, done.changed)
    leaving = {n for c in rest if c.get("op") == "erase" and isinstance(c.get("items"), list)
               for n in c["items"] if isinstance(n, int) and n in plan.items
               and plan.items[n].kind == "text"}
    drawn = lines.redraw(list(plan.items.values()), plan.model, done.model, done.before,
                         done.after, frozenset(leaving))
    if rest:
        drawn = _more(plan, drawn, rest, done.model)
        if not walls:
            done = _again(plan, done, plan.items, drawn.gone, drawn.items)
    return done, drawn


def _list(text: str, kind: type) -> list:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise HTTPException(422, "The answer is not valid.") from exc
    if not isinstance(data, list) or not all(type(v) is kind for v in data):
        raise HTTPException(422, "The answer is not valid.")
    return data


def _leaps(plan: Plan, done: changes.Result) -> list[str]:
    """Rooms that become far larger or smaller: often a slip of a unit or a digit."""
    out = []
    for r in name_rooms(done.before, plan.items.values(), plan.model) if done.before else []:
        old = Polygon(r["ring"], r["holes"]).buffer(0)
        now = max(done.after, key=lambda q: q.intersection(old).area / q.area,
                  default=None)
        if now is None or not r["names"] or old.area < 0.5:
            continue
        if not 0.4 < now.area / old.area < 2.5:
            out.append(f"{r['names'][0]} changes from {old.area:.1f} to {now.area:.1f} m². "
                       "Is that meant?")
    return out[:2]


@router.post("/say")
def said(token: str = Form(..., max_length=40), version: int = Form(...),
         text: str = Form(..., max_length=MAX_WORDS), answers: str = Form("[]", max_length=500),
         chosen: str = Form("[]", max_length=500), feet: bool = Form(False)) -> dict:
    """What a typed instruction means on this plan: the changes and a preview of them, or a
    question. Nothing is kept."""
    plan = _get(token)
    picked = _list(chosen, str)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        try:
            if any(i not in plan.model.elements for i in picked):
                raise DrawingError("Part of the selection is missing. Select the elements again.")
            got = understand(text, plan.model, plan.rooms, plan.items, _list(answers, int),
                             picked, feet)
            out = got.to_dict()
            walls, _ = _parted(got.steps)
            if walls and not got.ask and not got.refused:
                done = _done(plan, walls)
                out |= _about(plan, done)
                out["doubts"] = got.doubts + _leaps(plan, done)
        except DrawingError as exc:
            return {"steps": [], "said": [], "ask": None, "call": "", "times": 1,
                    "refused": changes.plain(str(exc))}
        return out


@router.post("/impact")
def effect(token: str = Form(..., max_length=40), version: int = Form(...),
           change: str = Form(...), about: str = Form(..., max_length=20_000),
           site: str = Form("{}", max_length=5_000)) -> dict:
    """What a change does to rooms, areas, FSI, parking, quantities, rules and other drawings.
    Nothing is kept."""
    plan = _get(token)
    walls, rest = _split(plan, change)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        try:
            told = impact.Site.read(site)
            done, drawn = _make(plan, walls, rest, True)
        except DrawingError as exc:
            return {"ok": False, "refused": changes.plain(str(exc)), "problems": [], "step": None}
        old_items, old_model = dict(plan.items), plan.model
        key = (version, about, told)
        was = plan.seen.get(key)
    new_items = {n: i for n, i in old_items.items() if n not in set(drawn.gone)}
    new_items |= {i.id: i for i in drawn.items}
    asked = looks.Rules(told.place, told.use, told.tall, fixes=False) if told.place else None

    def state(items: dict, model: Model) -> impact.State:
        lines_ = Items(items.values())
        lines_.model = model
        found = _as_read(lines_, model, about)
        return impact.measure(audit.look(found, asked=asked), lines_, model.box, told)

    try:
        with ThreadPoolExecutor(2) as pool:
            now = pool.submit(state, new_items, done.model)
            if was is None:
                was = state(old_items, old_model)
                plan.seen.clear()
                plan.seen[key] = was
            now = now.result()
        plan.next = version, change, (about, told), now
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    step = changes.difference(old_model, done.model)
    gone = [old_items[n] for n in drawn.gone]
    out = impact.compare(was, now, done, step, drawn.items, gone, told)
    for p in out["problems"]:
        p["text"] = changes.plain(p["text"])
    return out | {"step": step, "things": {"gone": drawn.gone,
                                           "set": [i.to_dict() for i in drawn.items]}}


@router.post("/price")
def price(token: str = Form(..., max_length=40), version: int = Form(...),
          change: str = Form(...), site: str = Form("{}", max_length=5_000)) -> dict:
    """Only what a change costs, for the first question about it. Nothing is kept."""
    plan = _get(token)
    walls, rest = _split(plan, change)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        try:
            told = impact.Site.read(site)
            done, drawn = _make(plan, walls, rest, True)
        except DrawingError as exc:
            raise HTTPException(422, changes.plain(str(exc))) from exc
        old, old_model, key = dict(plan.items), plan.model, (version, told)
        was = plan.priced.get(key)
    gone = set(drawn.gone)
    new = {n: i for n, i in old.items() if n not in gone} | {i.id: i for i in drawn.items}

    def worth(items: dict, model: Model):
        lines_ = Items(items.values())
        lines_.model = model
        return impact.price(lines_, model.box, told)

    try:
        if was is None:
            was = worth(old, old_model)
            plan.priced.clear()
            plan.priced[key] = was
        return impact.by_book(was, worth(new, done.model), told)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/apply")
def apply(token: str = Form(..., max_length=40), version: int = Form(...),
          change: str = Form(...), force: bool = Form(False)) -> dict:
    """Makes the change. With ``force`` also when the check found a mistake that the user wants."""
    plan = _get(token)
    walls, rest = _split(plan, change)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        try:
            done, drawn = _make(plan, walls, rest, force)
        except DrawingError as exc:
            return {"ok": False, "refused": changes.plain(str(exc)), "problems": [], "step": None}
        if drawn is None:
            return _about(plan, done)
        out = _about(plan, done)
        out["ok"] = True
        old = {"set": [], "gone": []}  # what brings the lines back exactly
        if drawn.gone:
            gone = set(drawn.gone)
            old["positions"] = [[n, i] for n, i in enumerate(plan.items) if i in gone]
        for i in drawn.gone:
            old["set"].append(plan.items[i].to_dict())
            del plan.items[i]
        for item in drawn.items:
            plan.items[item.id] = item
            old["gone"].append(item.id)
        back = changes.difference(done.model, plan.model)
        back["count"] = plan.model.count
        plan.model, plan.rooms = done.model, done.rooms
        if plan.next and plan.next[:2] == (plan.version, change):
            plan.seen = {(plan.version + 1, *plan.next[2]): plan.next[3]}
        plan.next = None
        plan.version += 1
        out |= {"version": plan.version, "drawn": {
            "gone": drawn.gone, "set": [i.to_dict() for i in drawn.items],
            "cut": drawn.handles, "notes": [n.to_dict() for n in drawn.notes]},
            "undo": {"model": back, "items": old}}
        return out


@router.post("/look")
def look(token: str = Form(..., max_length=40), version: int = Form(...)) -> dict:
    """All rooms and doubts as they are now."""
    plan = _get(token)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        items = list(plan.items.values())
        return {"version": plan.version, "rooms": name_rooms(plan.rooms, items, plan.model),
                "doubts": [d.to_dict() for d in doubts(plan.model, plan.rooms, items)]}


@router.post("/audit")
def check(token: str = Form(..., max_length=40), version: int = Form(...),
          about: str = Form(..., max_length=20_000), place: str = Form("", max_length=40),
          use: str = Form(rules.HOUSE, max_length=20), tall: float = Form(3.0, ge=2, le=8),
          glass: float = Form(1.2, ge=0.3, le=3), advice: bool = Form(True)) -> dict:
    """The whole drawing check of the plan as it is now. ``about``: what was read with it."""
    plan = _get(token)
    asked = None
    if place:
        if place not in rules.PLACES or place == "own" or use not in rules.USES:
            raise HTTPException(422, "These building rules are not known.")
        asked = looks.Rules(place, use, tall, glass, advice)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        # Later changes make new models and new items, so the check may go on without the lock.
        items, model = Items(plan.items.values()), plan.model
    items.model = model
    try:
        s = audit.look(_as_read(items, model, about), asked=asked)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"version": version, "passed": s.passed, "skipped": s.skipped,
            "findings": [_told(s, f) for f in s.findings]}


def _as_read(items: Items, model: Model, about: str) -> dict:
    """The plan in the form that a file has after it was read, with the sizes matched anew."""
    try:
        data = json.loads(about)
        feet, kind = data["units"] == "ft", str(data["type"])
        proven, box = data["proven"] is True, data.get("box")
        box = [float(v) for v in box] if box else None
        if box and (len(box) != 4 or not all(map(math.isfinite, box))):
            raise ValueError("bad box")
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, "What is known about the plan is not valid.") from exc
    mm = 1000 / model.per
    drawn = [i for i in items if not i.outline]
    matches = scale.match_dimensions(drawn)
    bare, _ = scale.bare_unit(drawn, matches, None)
    if bare:
        matches = scale.match_dimensions(drawn, bare)
    dims, _ = scale.check_dimensions(matches, mm)
    if box is None:
        x, y = zip(*(p for i in items if i.layer == WALL for p in i.outline_points()))
        box = [min(x), min(y), max(x), max(y)]
    return {"items": items, "units": "ft" if feet else "mm", "type": kind, "dimensions": dims,
            "warnings": [], "scale": {"mm_per_unit": mm, "proven": proven},
            "areas": [{"box": box, "name": "", "openings": len(model.of("door", "window"))}]}


def _told(s, f) -> dict:
    out = {"kind": KINDS[f.kind], "level": f.level, "text": f.text, "why": f.why, "fix": f.fix,
           "ops": f.ops, "count": f.count, "at": None}
    if f.at is not None and not f.at.is_empty:
        c = f.at.centroid
        x0, y0, x1, y1 = f.at.bounds
        out["at"] = [round(v, 3) for v in s.to_edit((c.x, c.y))]
        out["reach"] = round(max(x1 - x0, y1 - y0) / 2, 2)
    if f.spots:
        out["spots"] = [[round(float(v), 3) for v in s.to_edit(p)] for p in f.spots]
    return out


@router.post("/restore")
def restore(token: str = Form(..., max_length=40), version: int = Form(...),
            step: str = Form(...)) -> dict:
    """Undo and redo: puts a kept difference back into the copy on the server."""
    plan = _get(token)
    if len(step) > MAX_BYTES:
        raise HTTPException(413, "This step is too large.")
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        try:
            data = json.loads(step)
            gone, items = data["items"]["gone"], dict(plan.items)
            if not isinstance(gone, list) or not all(type(i) is int for i in gone) or any(
                    type(i["id"]) is not int for i in data["items"]["set"]):
                raise ValueError("bad line number")
            for i in gone:
                items.pop(i, None)
            items |= {i.id: i for i in map(item_from_dict, data["items"]["set"])}
            items = changes.ordered(items, data["items"])
            model = plan.model.copy()
            for i in data["model"]["gone"]:
                model.elements.pop(i, None)
            for e in map(elements.element, data["model"]["set"]):
                model.elements[e.id] = e
            model.count = int(data["model"]["count"])
            model.elements = changes.ordered(model.elements, data["model"])
            elements.check_links(model)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
            raise HTTPException(422, "This step is not valid.") from exc
        except DrawingError as exc:
            raise HTTPException(422, str(exc)) from exc
        if len(items) > MAX_ITEMS or len(model.elements) > MAX_ITEMS // 10 or not model.of(
                "wall", "block"):
            raise HTTPException(422, "This step is not valid.")
        model.shut = None
        rooms = changes.rooms_of(model)
        plan.model, plan.items, plan.rooms = model, items, rooms
        plan.version += 1
        return {"version": plan.version}
