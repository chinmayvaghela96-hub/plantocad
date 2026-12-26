"""Web addresses of the shared project."""

from fastapi import APIRouter, Body, HTTPException

from ..model import DrawingError
from .core import Project
from .facts import BOOK, NAMES
from .store import Moved, Store

router = APIRouter(prefix="/api/project")


def _shown(p: Project, changed: list | None = None) -> dict:
    """The whole project for a page."""
    figures = []
    for key, fact in BOOK.facts.items():
        v, giver = p.values.get(key), BOOK.giver.get(key)
        figures.append({
            "key": key, "label": fact.label, "unit": fact.unit, "kind": fact.kind,
            "scale": fact.scale, "digits": fact.digits, "low": fact.low, "high": fact.high,
            "choices": [[c, NAMES.get(key, {}).get(c, c)] for c in fact.choices],
            "by": giver.name if giver else "", "review": giver.review if giver else "",
            "value": v.value if v else None, "how": v.how if v else "",
            "source": _name(v.source) if v else "", "note": v.note if v else "",
            "other": v.other if v else None, "other_source": _name(v.other_source) if v else ""})
    names = {m.id: m.name for m in BOOK.modules}
    steps = [{"revision": s.revision, "when": s.when, "who": s.who, "what": s.what,
              "changed": _told(Project.told(s))} for s in reversed(p.steps[-30:])]
    return {"id": p.id, "name": p.name, "revision": p.revision, "figures": figures,
            "stopped": {names.get(k, k): why for k, why in p.stopped.items()}, "steps": steps,
            "back": bool(p.steps), "again": bool(p.undone), "changed": _told(changed or [])}


def _name(source: str) -> str:
    return next((m.name for m in BOOK.modules if m.id == source), source)


def _told(rows: list[dict]) -> list[dict]:
    return [r | {"label": BOOK.facts[r["key"]].label, "unit": BOOK.facts[r["key"]].unit}
            for r in rows if r["key"] in BOOK.facts]


def _try(how):
    try:
        return how()
    except Moved as exc:
        raise HTTPException(409, "This project was changed elsewhere. It has been read again: "
                            "look at it and try once more.") from exc
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("")
def projects() -> list[dict]:
    return Store().all()


@router.post("")
def new(name: str = Body(..., embed=True, max_length=200)) -> dict:
    return _try(lambda: _shown(Store().new(name)))


@router.get("/{id_}")
def one(id_: str) -> dict:
    return _try(lambda: _shown(Store().read(id_)))


@router.post("/{id_}/change")
def change(id_: str, typed: dict = Body(default={}), measured: dict = Body(default={}),
           notes: dict = Body(default={}), source: str = Body("", max_length=200),
           revision: int | None = Body(None)) -> dict:
    """``typed``: figures of a person. ``measured``: what a tool found on a drawing."""
    def work(p: Project):
        told = []
        if typed:
            told += p.change(BOOK, typed, source=source, notes=notes)["changed"]
        if measured:
            told += p.change(BOOK, measured, how="measured", source=source, notes=notes)["changed"]
        return told

    return _try(lambda: _shown(*Store().work(id_, revision, work)))


@router.post("/{id_}/name")
def rename(id_: str, name: str = Body(..., embed=True, max_length=200)) -> dict:
    def work(p: Project):
        said = " ".join(name.split())[:120]
        if not said:
            raise DrawingError("Give the project a name.")
        p.name = said

    return _try(lambda: _shown(Store().work(id_, None, work)[0]))


@router.post("/{id_}/{way}")
def turn(id_: str, way: str, revision: int | None = Body(None, embed=True)) -> dict:
    ways = {"back": lambda p: p.back(), "again": lambda p: p.again(),
            "refresh": lambda p: p.refresh(BOOK)}
    if way not in ways:
        raise HTTPException(404, "There is no such address.")
    return _try(lambda: _shown(Store().work(id_, revision, ways[way])[0]))
