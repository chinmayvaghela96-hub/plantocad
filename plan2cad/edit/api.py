"""Editing a plan from the page: start, try a change, apply it.

The page keeps the plan and its history; the server keeps only a copy in memory so that a drag does
not send the whole plan each time. When the copy is gone (restart, too many plans) the answer is 410
and the page sends the plan again.
"""

import json
import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass, field

import shapely
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from shapely.geometry import Point

from .. import convert, marking
from ..model import TEXT, DrawingError, Item, item_from_dict
from . import change as changes
from . import elements, lines
from .doubt import doubts, weigh
from .elements import Model

router = APIRouter(prefix="/api/edit")
MOST_PLANS = 6
MAX_BYTES = 50 * 1024 * 1024
MAX_CHANGES = 200_000  # characters
MAX_ITEMS = 1_000_000


@dataclass
class Plan:
    """One plan being edited, as the page last had it."""

    model: Model
    rooms: list
    items: dict[int, Item]
    version: int = 0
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

    items, scale, box, _ = _drawing(drawing)
    model = getattr(items, "model", None)
    if model is None:
        plan, origin, _ = convert.layout(items, scale, box)
        model = elements.take_apart(plan, origin, 1000 / scale, box)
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
    if not isinstance(data, list):
        raise HTTPException(422, "The change is not valid.")
    return data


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
            return _about(plan, changes.apply(plan.model, asked, plan.rooms))
        except DrawingError as exc:
            return {"ok": False, "refused": changes.plain(str(exc)), "problems": [], "step": None}


@router.post("/apply")
def apply(token: str = Form(..., max_length=40), version: int = Form(...),
          change: str = Form(...), force: bool = Form(False)) -> dict:
    """Makes the change. With ``force`` also when the check found a mistake that the user wants."""
    plan = _get(token)
    asked = _asked(change)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        try:
            done = changes.apply(plan.model, asked, plan.rooms)
        except DrawingError as exc:
            return {"ok": False, "refused": changes.plain(str(exc)), "problems": [], "step": None}
        if not done.ok and not force:
            return _about(plan, done)
        _exact(done.model, done.changed)
        items = list(plan.items.values())
        drawn = lines.redraw(items, plan.model, done.model, done.before, done.after)
        out = _about(plan, done)
        out["ok"] = True
        old = {"set": [], "gone": []}  # what brings the lines back exactly
        for i in drawn.gone:
            old["set"].append(plan.items[i].to_dict())
            del plan.items[i]
        for item in drawn.items:
            plan.items[item.id] = item
            old["gone"].append(item.id)
        back = changes.difference(done.model, plan.model)
        back["count"] = plan.model.count
        plan.model, plan.rooms = done.model, done.rooms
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
            gone, items = set(data["items"]["gone"]), dict(plan.items)
            for i in gone:
                items.pop(i, None)
            items |= {i.id: i for i in map(item_from_dict, data["items"]["set"])}
            model = plan.model.copy()
            for i in data["model"]["gone"]:
                model.elements.pop(i, None)
            for e in map(elements.element, data["model"]["set"]):
                model.elements[e.id] = e
            model.count = int(data["model"]["count"])
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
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
