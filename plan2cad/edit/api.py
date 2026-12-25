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

import numpy as np
import shapely
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from shapely.geometry import Point

from .. import convert, marking
from ..model import TEXT, DrawingError, Item, item_from_dict
from . import change as changes
from . import elements, lines
from .change import Problem
from .elements import Model

router = APIRouter(prefix="/api/edit")
MOST_PLANS = 6
MAX_BYTES = 50 * 1024 * 1024
MAX_CHANGES = 200_000  # characters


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


def doubts(m: Model, rooms: list, items: list[Item]) -> list[Problem]:
    """Places a person should look at before the plan is used, with the reason. Nothing here is
    guessed to be right or wrong: each one is a thing that the lines leave open."""
    out = []
    walls = m.of("wall")
    for e in m.elements.values():
        if e.locked or e.state in ("confirmed", "changed"):
            continue
        if e.kind in ("door", "window") and not e.host:
            out.append(Problem("warn", f"This {e.kind} stands in no straight wall.",
                               changes._spot(e), [e.id]))
        elif e.sure < 0.75:
            out.append(Problem("warn", e.why or f"This {e.kind} was not read with certainty.",
                               changes._spot(e), [e.id]))
    if walls:
        shapes = [e.shape for e in m.elements.values() if e.kind != "way"]
        ids = [e.id for e in m.elements.values() if e.kind != "way"]
        tree = shapely.STRtree(shapes)
        for w in walls:
            if w.long < 0.4 or w.state != "read":
                continue
            for name, sign in (("a", -1), ("b", 1)):
                p = np.array(getattr(w, name))
                near = [ids[i] for i in tree.query(Point(p).buffer(0.03), "intersects")
                        if ids[i] != w.id]
                if near:
                    continue
                # A gap too small to be a passage, straight ahead: probably a corner left open.
                ahead = elements.bar(p, p + w.way * sign * 0.35, max(w.thick * 0.6, 0.03))
                hit = [ids[i] for i in tree.query(ahead, "intersects") if ids[i] != w.id]
                if hit:
                    gap = min(m.elements[i].shape.distance(w.shape) for i in hit)
                    out.append(Problem("warn", f"The wall stops {gap * 1000:.0f} mm short of the "
                                       "next one.", (float(p[0]), float(p[1])), [w.id, hit[0]]))
    open_names = [(i, Point(m.to_plan(i.text_center()))) for i in items if i.kind == "text"
                  and i.layer == TEXT and marking.is_room(i.text)]
    if rooms and open_names:
        tree = shapely.STRtree(rooms)
        hull = shapely.union_all([e.shape for e in m.elements.values()]).envelope
        for item, at in open_names:
            if hull.contains(at) and not len(tree.query(at, "within")):
                out.append(Problem("info", f'"{item.text.strip()[:40]}" stands in no closed room. '
                                   "A wall may be missing.", (at.x, at.y)))
    return out


def _state(plan: Plan, token: str, items) -> dict:
    return {"token": token, "version": plan.version, "model": plan.model.to_dict(),
            "rooms": name_rooms(plan.rooms, items, plan.model),
            "doubts": [d.to_dict() for d in doubts(plan.model, plan.rooms, list(items))],
            "warnings": plan.model.warnings}


def _load(drawing: UploadFile) -> Plan:
    from ..server import _drawing

    items, scale, box, _ = _drawing(drawing)
    model = getattr(items, "model", None)
    if model is None:
        plan, origin, _ = convert.layout(items, scale, box)
        model = elements.take_apart(plan, origin, 1000 / scale, box)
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
    return {"ok": done.ok, "problems": [p.to_dict() for p in done.problems],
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
            return {"ok": False, "refused": str(exc), "problems": [], "step": None}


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
            return {"ok": False, "refused": str(exc), "problems": [], "step": None}
        if not done.ok and not force:
            return _about(plan, done)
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
            model = elements.model(changes.patch(plan.model.to_dict(), data["model"]))
            fresh = [item_from_dict(i) for i in data["items"]["set"]]
            items = {i: item for i, item in plan.items.items()
                     if i not in set(data["items"]["gone"])}
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            raise HTTPException(422, "This step is not valid.") from exc
        except DrawingError as exc:
            raise HTTPException(422, str(exc)) from exc
        items |= {i.id: i for i in fresh}
        model.box, model.warnings = plan.model.box, plan.model.warnings
        plan.model, plan.items = model, items
        plan.rooms = changes.rooms_of(model)
        plan.version += 1
        return {"version": plan.version,
                "rooms": name_rooms(plan.rooms, items.values(), plan.model),
                "doubts": [d.to_dict() for d in
                           doubts(plan.model, plan.rooms, list(items.values()))]}

