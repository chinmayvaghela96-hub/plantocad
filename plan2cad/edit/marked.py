"""The web side of a print that was corrected by hand: read it, propose the changes, report."""

import json
import math
from datetime import date

import cv2
import numpy as np
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from shapely.geometry import Polygon

from ..marks import find, mean, original, place, report, source
from ..model import DrawingError
from ..pages import BROKEN
from . import api

router = APIRouter(prefix="/api/edit/marks")
MOST_BYTES = 60 * 1024 * 1024
MOST_JSON = 4_000_000
MOST_GROUPS = 300
FAR = 1e5  # metres
UNFIT = 0.15  # of the plan found on the picture: below this, corners shown by hand are wrong


@router.post("")
def read(token: str = Form(..., max_length=40), version: int = Form(...),
         file: UploadFile = File(...), page: int = Form(0, ge=0, le=5_000),
         spots: str = Form("[]", max_length=2_000), plan_file: UploadFile | None = File(None),
         plan_page: int = Form(1, ge=1, le=5_000)) -> dict:
    """The corrections on a marked print of the open plan. ``page``: 0 for the first page with
    comments. ``spots``: the same corners on the picture (shares of its size) and on the plan, when
    the user shows where it lies. ``plan_file``: the PDF that the open plan was read from. With it
    the pen is told from the print by comparing the two."""
    plan = api._get(token)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        items, model = list(plan.items.values()), plan.model
    first = plan_file.file.read(MOST_BYTES + 1) if plan_file is not None else b""
    content = file.file.read(MOST_BYTES + 1)
    if len(content) > MOST_BYTES:
        raise HTTPException(413, "This file is too large. Give the marked page alone, up to 60 MB.")
    try:
        got = source.load(content, page - 1 if page else None)
        placed, printed = None, None
        if first and len(first) <= MOST_BYTES and got.only is None:
            printed = original.load(first, plan_page - 1, items)
        pairs = _spots(spots, model)
        if pairs:
            h, w = got.bgr.shape[:2]
            placed = place.by_points(cv2.cvtColor(got.bgr, cv2.COLOR_BGR2GRAY), items,
                                     [(x * w, y * h) for (x, y), _ in pairs],
                                     [q for _, q in pairs])
            if placed.found < UNFIT:
                k = min(1.0, 1600 / max(h, w))
                return {"page": got.page + 1, "pages": got.pages, "placed": None, "picture":
                        find._data(cv2.resize(got.bgr, None, fx=k, fy=k)), "notes": [
                            "With these corners the lines of the picture do not lie on the plan."]}
        found = find.read(got.bgr, items, model.to_plan, placed, got.only, got.texts, printed)
    except BROKEN as exc:
        raise HTTPException(422, "This PDF is damaged or locked.") from exc
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    out = {"page": got.page + 1, "pages": got.pages, "typed": got.only is not None,
           "placed": None, "picture": "", "groups": [], "overlay": "", "lies": [],
           "notes": [*got.notes, *found.notes]}
    if found.placed is not None:
        out["placed"] = {"found": round(found.placed.found, 2), "sure": bool(found.placed.sure)}
        out |= {"overlay": found.overlay, "lies": found.lies,
                "groups": [g.to_dict() for g in found.groups[:MOST_GROUPS]]}
        if len(found.groups) > MOST_GROUPS:
            out["notes"].append(f"Only the first {MOST_GROUPS} marks are listed.")
    if found.placed is None or not found.placed.sure:
        k = min(1.0, 1600 / max(got.bgr.shape[:2]))
        out["picture"] = find._data(cv2.resize(got.bgr, None, fx=k, fy=k,
                                               interpolation=cv2.INTER_AREA))
    return out


def _spots(text: str, model) -> list[tuple[tuple, tuple]]:
    try:
        data = json.loads(text)
        if not isinstance(data, list) or len(data) > 12:
            raise ValueError("list")
        out = []
        for a, b in data:
            (x, y), (u, v) = (map(float, a), map(float, b))
            if not (0 <= x <= 1 and 0 <= y <= 1 and abs(u) < FAR and abs(v) < FAR):
                raise ValueError("place")
            out.append(((x, y), tuple(model.to_drawing((u, v)))))
        return out
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "These corners are not valid.") from exc


def _ring(data) -> list[list[float]]:
    out = [[float(x), float(y)] for x, y in data]
    if not all(math.isfinite(v) and abs(v) < FAR for p in out for v in p) or len(out) > 60:
        raise ValueError("ring")
    return out


def _confidence(value) -> float:
    if isinstance(value, bool) or not 0 <= float(value) <= 1:
        raise ValueError("confidence")
    return float(value)


def _groups(text: str) -> list[dict]:
    if len(text) > MOST_JSON:
        raise HTTPException(413, "These are too many marks.")
    try:
        data = json.loads(text)
        if not isinstance(data, list) or len(data) > MOST_GROUPS:
            raise ValueError("list")
        out = []
        for g in data:
            parts = []
            for p in g.get("parts") or []:
                if p["kind"] not in report.KINDS or len(parts) >= 12:
                    raise ValueError("kind")
                one = {"kind": p["kind"], "sure": _confidence(p.get("sure", 1)),
                       "box": _ring(p["box"])}
                if len(one["box"]) < 3 or not Polygon(one["box"]).area:
                    raise ValueError("box")
                if p.get("ends"):
                    one["ends"] = _ring(p["ends"])
                if one["kind"] in ("arrow", "line", "strike") and len(one.get("ends", ())) != 2:
                    raise ValueError("ends")
                if p.get("ring") and len(p["ring"]) > 2:
                    one["ring"] = _ring(p["ring"])
                parts.append(one)
            box = _ring(g.get("box") or [])
            if not parts and not box or box and (len(box) < 3 or not Polygon(box).area):
                raise ValueError("empty")
            words = str(g.get("text") or "")
            if len(words) > 300:
                raise HTTPException(422, "Shorten each correction to 300 characters or fewer.")
            out.append({"parts": parts, "text": words, "box": box,
                        "read": _confidence(g.get("read", 1)),
                        "high": min(5.0, max(0.0, float(g.get("high") or 0)))})
        return out
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise HTTPException(422, "The marks are not valid.") from exc


@router.post("/hold")
def hold(token: str = Form(..., max_length=40), version: int = Form(...),
         groups: str = Form(...), feet: bool = Form(False)) -> dict:
    """What every mark asks for on the plan as it is now. Nothing is changed."""
    every = _groups(groups)
    plan = api._get(token)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        high = [g["high"] for g in every if g["high"]]
        fixes = mean.every(every, plan.model, plan.rooms, plan.items, feet,
                           float(np.median(high)) if high else 0.0)
    return {"version": version, "fixes": [f.to_dict() for f in fixes]}


@router.post("/report")
def write(token: str = Form(..., max_length=40), version: int = Form(...),
          rows: str = Form(...), title: str = Form("", max_length=200),
          name: str = Form("", max_length=200),
          kind: str = Form("pdf", pattern="^(docx|pdf|xlsx)$")) -> Response:
    """Every mark, how it was read and what was done with it."""
    if len(rows) > 40_000_000:
        raise HTTPException(413, "This report is too large.")
    plan = api._get(token)
    try:
        data = json.loads(rows)
        if not isinstance(data, list) or not data or len(data) > MOST_GROUPS:
            raise ValueError("list")
        every = []
        for n, r in enumerate(data, 1):
            if r["state"] not in report.STATES:
                raise ValueError("state")
            at = _ring([r["at"]])[0] if r.get("at") else None
            every.append(report.Row(
                n, r["state"], str(r.get("text") or "")[:300], str(r.get("read") or "")[:300],
                [str(p)[:20] for p in r.get("parts") or []][:12],
                [str(t)[:300] for t in r.get("changes") or []][:20], str(r.get("why") or "")[:300],
                tuple(at) if at else None,
                report.picture(str(r.get("crop") or "")) if kind == "docx" else b""))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(422, "The marks are not valid.") from exc
    today = f"{date.today():%d %B %Y}".lstrip("0")
    if kind == "docx":
        out = report.word(every, title, name, today)
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        with plan.lock:
            if version != plan.version:
                raise HTTPException(409, "The plan has changed in the meantime.")
            sheet = report.sheet(every, plan.model, list(plan.items.values()), name)
        out = sheet.file(kind, title or "Corrections by hand", today)
        mime = "application/pdf" if kind == "pdf" else \
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(out, media_type=mime, headers={
        "Content-Disposition": f'attachment; filename="corrections.{kind}"'})
