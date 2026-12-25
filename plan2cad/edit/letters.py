"""The web side of the objection letter: read it, hold it against the plan, write the answer."""

import json
import math
from datetime import date

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from ..model import DrawingError, Items
from ..site import audit, letter, objections, reply
from . import api, impact

router = APIRouter(prefix="/api/edit")
MOST_BYTES = 25 * 1024 * 1024
MOST_JSON = 600_000


@router.post("/letter")
def read(file: UploadFile | None = File(None), text: str = Form("", max_length=200_000)) -> dict:
    """The objections of a letter, from a file or from pasted text."""
    try:
        if file is None:
            return letter.of_text(text).to_dict()
        content = file.file.read(MOST_BYTES + 1)
        if len(content) > MOST_BYTES:
            raise HTTPException(413, "This file is too large. Give the letter alone, up to 25 MB.")
        if not content:
            raise HTTPException(422, "This file is empty.")
        return letter.read(content, file.filename or "").to_dict()
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/letter/topics")
def topics() -> dict:
    return {"topics": [[k, t[0], t[1]] for k, t in letter.TOPICS.items()],
            "states": objections.STATES, "marks": reply.MARKS}


def _objections(text: str) -> list[letter.Objection]:
    if len(text) > MOST_JSON:
        raise HTTPException(413, "This letter is too long.")
    try:
        data = json.loads(text)
        if not isinstance(data, list) or not data or len(data) > letter.MOST:
            raise ValueError("list")
        out = []
        for o in data:
            asks = []
            for a in o.get("asks") or []:
                if a["topic"] == "none":
                    continue
                unit = a.get("unit", "")
                if a["topic"] not in letter.TOPICS or unit not in ("m", "sq m", "%", ""):
                    raise ValueError("topic")
                need, have = (None if a.get(k) in (None, "") else float(a[k])
                              for k in ("need", "have"))
                if not all(v is None or math.isfinite(v) and 0 <= v < 1e7 for v in (need, have)):
                    raise ValueError("number")
                if len(asks) >= 60:
                    raise ValueError("too many")
                asks.append(letter.Asked(
                    a["topic"], str(a.get("words") or o["text"])[:4000], need, have,
                    unit, a.get("most") is True,
                    [str(r)[:60] for r in a.get("rooms") or []][:12], str(a.get("side") or "")[:10],
                    str(a.get("floor") or "")[:30], str(a.get("axis") or "")[:10]))
            clauses = [str(c)[:80] for c in o.get("clauses") or []][:12]
            out.append(letter.Objection(str(o.get("number") or "")[:12], str(o["text"])[:8000],
                                        asks, clauses, o.get("doubtful") is True))
        return out
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise HTTPException(422, "The objections are not valid.") from exc


def _case(token: str, version: int, about: str, site: str) -> tuple[objections.Case, int]:
    plan = api._get(token)
    with plan.lock:
        if version != plan.version:
            raise HTTPException(409, "The plan has changed in the meantime.")
        items, model, rooms = Items(plan.items.values()), plan.model, plan.rooms
        known = plan.sheet if plan.sheet and plan.sheet[0] == (version, about) else None
    try:
        told = impact.Site.read(site)
        if known:
            sheet = known[1]
        else:
            items.model = model
            sheet = audit.unchecked(api._as_read(items, model, about))
            plan.sheet = (version, about), sheet
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    feet = sheet.found["units"] == "ft"
    return objections.Case(sheet, told, model, rooms, {i.id: i for i in items}, feet), version


@router.post("/objections")
def hold(token: str = Form(..., max_length=40), version: int = Form(...),
         about: str = Form(..., max_length=20_000), site: str = Form("{}", max_length=5_000),
         asked: str = Form(...)) -> dict:
    """Every objection held against the plan as it is now. Nothing is changed."""
    every = _objections(asked)
    case, version = _case(token, version, about, site)
    return {"version": version,
            "replies": [[r.to_dict() for r in objections.answer(o, case)] for o in every]}


@router.post("/objections/report")
def report(token: str = Form(..., max_length=40), version: int = Form(...),
           about: str = Form(..., max_length=20_000), site: str = Form("{}", max_length=5_000),
           asked: str = Form(...), answers: str = Form("[]", max_length=MOST_JSON),
           head: str = Form("{}", max_length=8_000), made: str = Form("{}", max_length=100_000),
           kind: str = Form("docx", pattern="^(docx|pdf|xlsx)$")) -> Response:
    """The answer as a Word letter, or the measurements as PDF or Excel. ``made``: the changes that
    were made for each objection, by its number."""
    every = _objections(asked)
    try:
        said = [reply.Answer(str(a.get("mark") or ""), a.get("words") or "", a.get("first") or [])
                for a in json.loads(answers)]
        top = reply.Head(**{k: str(v)[:600] for k, v in json.loads(head).items()
                            if k in reply.Head.__dataclass_fields__})
        done = {str(k): [str(t)[:300] for t in v][:50] for k, v in json.loads(made).items()}
        if len(said) != len(every):
            raise ValueError("answers")
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(422, "The answers are not valid.") from exc
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    top.date = top.date or f"{date.today():%d %B %Y}".lstrip("0")
    case, _ = _case(token, version, about, site)
    replies = [objections.answer(o, case) for o in every]
    if kind == "docx":
        data = reply.word(top, every, replies, said, done)
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        sheet = reply.evidence(case, every, replies, said, done)
        data = sheet.file(kind, "Answer to the objections", top.date)
        mime = "application/pdf" if kind == "pdf" else \
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(data, media_type=mime, headers={
        "Content-Disposition": f'attachment; filename="objections.{kind}"'})
