"""The web side of the design alternatives: which flats a plan has, and other layouts for one."""

import json
import math
import threading

from fastapi import APIRouter, Form, HTTPException

from ..model import DrawingError, Items
from ..options import plan as flats
from ..options import propose
from ..options.brief import LEAST
from ..options.search import GOALS, KINDS
from ..site import audit, comply
from . import api, impact

router = APIRouter(prefix="/api/edit")
_ONE = threading.Lock()  # a search uses the whole processor


def _sheet(token: str, version: int, about: str) -> tuple:
    """The plan as it is now, for work that goes on without the lock."""
    plan = api._get(token)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        items, model, rooms = dict(plan.items), plan.model, plan.rooms
        known = plan.sheet if plan.sheet and plan.sheet[0] == (version, about) else None
    if known:
        sheet = known[1]
    else:
        lines = Items(items.values())
        lines.model = model
        sheet = audit.unchecked(api._as_read(lines, model, about))
        plan.sheet = (version, about), sheet
    if sheet.model is None or sheet.plan is None or not sheet.plan.rooms:
        raise DrawingError("No closed rooms were found on this plan.")
    return sheet, api.Plan(model, rooms, items, version)


def _asked(text: str) -> dict:
    """What the user has set, checked."""
    try:
        data = json.loads(text or "{}")
        if not isinstance(data.get("keep", []), list) or not all(
                isinstance(k, str) for k in data.get("keep", [])):
            raise ValueError("keep")
        if data.get("front") is not None and not isinstance(data["front"], list):
            raise ValueError("front")
        if any(type(data.get(k, False)) is not bool for k in ("fixed", "wheel")):
            raise ValueError("switch")
        flat = data.get("flat", 0)
        if type(flat) is not int or flat < 0:
            raise ValueError("flat")
        if any(isinstance(v, bool) for k in ("areas", "goals")
               for v in (data.get(k) or {}).values()) or any(
                k not in GOALS for k in (data.get("goals") or {})):
            raise ValueError("number")
        kinds = {str(k): str(v) for k, v in (data.get("kinds") or {}).items()}
        if any(v not in (*KINDS, "shaft", "outside", "stair") for v in kinds.values()):
            raise ValueError("kind")
        keep = {str(k) for k in data.get("keep") or []}
        areas = {str(k): float(v) for k, v in (data.get("areas") or {}).items()
                 if v not in (None, "")}
        goals = {k: float(v) for k, v in (data.get("goals") or {}).items()}
        front = [float(v) for v in data["front"]] if data.get("front") else None
        if front and len(front) != 2 or not all(map(math.isfinite, front or [])) or not all(
                0.5 <= v <= 1000 for v in areas.values()) or not all(
                0 <= v <= 5 for v in goals.values()) or len(kinds) + len(keep) + len(areas) > 600:
            raise ValueError("number")
        return {"kinds": kinds, "keep": keep, "areas": areas, "goals": goals, "front": front,
                "flat": flat, "fixed": data.get("fixed") is True,
                "wheel": data.get("wheel") is True,
                "seed": abs(int(data.get("seed") or 1)) % 10**6}
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise HTTPException(422, "The wishes are not valid.") from exc


@router.post("/options/flats")
def look(token: str = Form(..., max_length=40), version: int = Form(...),
         about: str = Form(..., max_length=20_000), asked: str = Form("{}", max_length=60_000)
         ) -> dict:
    """The flats of the plan with their rooms, and what the search takes each room for."""
    want = _asked(asked)
    try:
        sheet, plan = _sheet(token, version, about)
        found = flats.flats(sheet, plan.rooms, want["kinds"], want["front"])
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    out = []
    for f in found:
        rooms = []
        for r in f.rooms:
            at = r.shape.representative_point()
            rooms.append({"name": r.name, "words": f.names.get(r.name) or r.name,
                          "kind": f.kinds[r.name], "guess": r.name in f.guessed,
                          "area": round(r.shape.area, 2),
                          "at": [round(v, 3) for v in sheet.to_edit((at.x, at.y))]})
        door = None
        if f.door is not None:
            c = f.door.shape.centroid
            door = [round(v, 3) for v in sheet.to_edit((c.x, c.y))]
        out.append({"area": round(f.area, 1), "rooms": rooms, "door": door})
    return {"version": version, "flats": out, "kinds": list(KINDS),
            "least": {k: v for k, v in LEAST.items()}}


@router.post("/options/find")
def find(token: str = Form(..., max_length=40), version: int = Form(...),
         about: str = Form(..., max_length=20_000), site: str = Form("{}", max_length=5_000),
         asked: str = Form("{}", max_length=60_000), seconds: float = Form(8.0, ge=1, le=60)
         ) -> dict:
    """Other layouts for one flat, each drawn, read back and measured. Nothing is kept."""
    want = _asked(asked)
    try:
        told = impact.Site.read(site)
        sheet, plan = _sheet(token, version, about)
        found = flats.flats(sheet, plan.rooms, want["kinds"], want["front"])
        if want["flat"] >= len(found):
            raise DrawingError("No flat was found: at least three rooms with names or doors have "
                               "to hang together.")

        def redo(ops: list[dict]):
            walls, rest = api._parted(ops)
            done, drawn = api._make(plan, walls, rest, True)
            gone = set(drawn.gone)
            items = {n: i for n, i in plan.items.items() if n not in gone}
            items |= {i.id: i for i in drawn.items}
            lines = Items(items.values())
            lines.model = done.model
            return audit.unchecked(api._as_read(lines, done.model, about))

        wish = comply.Wish(place=told.place or "auda", use=told.use, tall=told.tall,
                           floors=told.floors)
        with _ONE:
            offer = propose.find(sheet, found[want["flat"]], plan.rooms, redo, wish, want["keep"],
                                 want["areas"], want["fixed"], want["wheel"], want["goals"],
                                 seconds=seconds, seed=want["seed"])
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"version": version, "rules": bool(told.place), **offer.to_dict()}
