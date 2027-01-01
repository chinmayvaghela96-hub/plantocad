"""Web addresses for money. The rates of the office are kept on this computer, nothing else is."""

import datetime as dt
import json
import os
import tempfile
import threading
from pathlib import Path

from fastapi import APIRouter, Body, File, Form, HTTPException, Query, Response, UploadFile

from .. import boq
from ..model import DrawingError
from ..project import store
from ..safe import check_workbook
from . import book as books
from . import estimate, materials, options, sheet

router = APIRouter(prefix="/api/cost")
_LOCK = threading.Lock()
MOST = 2_000_000


def _file() -> Path:
    return store.folder() / "own-rates.json"


def own() -> dict[str, dict]:
    """Rates of the office by rate book: item number, rate and the day it was put in."""
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return {b: {c: (float(r), str(day)) for c, (r, day) in rows.items()}
                for b, rows in data.items() if b in books.BOOKS}
    except FileNotFoundError:
        return {}
    except (ValueError, TypeError, AttributeError, RecursionError, OverflowError) as exc:
        raise DrawingError("The saved office rates are damaged. Restore a backup.") from exc
    except OSError as exc:
        raise DrawingError("Check that you can read the saved office rates.") from exc


def _keep(data: dict) -> None:
    target = _file()
    name = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent,
                                        suffix=".part", delete=False) as f:
            name = Path(f.name)
            json.dump(data, f, indent=1)
        os.replace(name, target)
        name = None
    except OSError as exc:
        raise DrawingError("Check the free space and permission to save office rates.") from exc
    finally:
        if name is not None:
            name.unlink(missing_ok=True)


def current(name: str = "ahmedabad-2023-24") -> books.Book:
    """The rate book with the rates of the office over it."""
    book = books.load(name)
    for code, (rate, day) in own().get(name, {}).items():
        if code in book.rates:
            book = book.with_own({code: rate}, day)
    return book


def _shown(name: str, words: str | None = None, codes: str = "") -> dict:
    """The book for the page. With words or item numbers only what fits them."""
    book, plain = current(name), books.load(name)
    wanted = [c for c in codes.upper().split(",") if c in book.rates][:400]
    if words is None and not codes:
        rows, count = list(book.rates.values()), len(book.rates)
    elif words or not codes:
        rows, count = book.find(words or "")
    else:
        rows, count = [book.get(c) for c in wanted], len(wanted)
    return {"id": book.id, "name": book.name, "tax": book.tax, "publisher": book.publisher,
            "url": book.url, "choices": estimate.CHOICES, "gst": estimate.GST,
            "count": count, "all": len(book.rates),
            # Only a book with the building items can price a floor plan.
            "books": [{"id": b, "name": n,
                       "floors": estimate.WALL["clay"][0] in books.load(b).rates}
                      for b, n in books.BOOKS.items()],
            "items": [{"code": r.code, "text": r.text, "unit": r.unit, "rate": r.rate,
                       "source": r.source, "own": r.own, "printed": plain.get(r.code).rate,
                       "part": r.part, "doubt": r.doubt} for r in rows]}


@router.get("/rates")
def rates(book: str = "ahmedabad-2023-24", words: str | None = Query(None, max_length=200),
          codes: str = Query("", max_length=4000)) -> dict:
    try:
        return _shown(book, words, codes)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/rates")
def set_rates(book: str = Body("ahmedabad-2023-24"), items: dict = Body(...)) -> dict:
    """``items``: rate by item number; null goes back to the rate of the book."""
    try:
        books.load(book).with_own({c: r for c, r in items.items() if r is not None})
        with _LOCK:
            data = own()
            kept, today = data.setdefault(book, {}), f"{dt.date.today():%d %b %Y}"
            for code, rate in items.items():
                if rate is None:
                    kept.pop(code, None)
                else:
                    kept[code] = (float(rate), today)
            _keep(data)
        return _shown(book)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/rates/file")
def rates_file(file: UploadFile = File(...), book: str = Form("ahmedabad-2023-24")) -> dict:
    content = file.file.read(MOST + 1)
    if len(content) > MOST:
        raise HTTPException(413, "This list is too large.")
    try:
        check_workbook(content)
        found, notes = books.read_own(content, books.load(book))
        printed = books.load(book)
        # The list that the program wrote holds all rates; only what differs is the office's own.
        found = {c: r for c, r in found.items() if abs(r - printed.get(c).rate) > 0.004}
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    return set_rates(book, found) | {"taken": len(found), "notes": notes}


def asked(wish: dict) -> tuple[books.Book, estimate.Choice, float, bool]:
    """Rate book, materials, tax and whether the floor lies on the ground."""
    choice = estimate.Choice(**{k: str(wish[k]) for k in estimate.CHOICES if wish.get(k)})
    try:
        gst = float(wish.get("gst", estimate.GST))
    except (TypeError, ValueError) as exc:
        raise DrawingError("The tax is no number.") from exc
    name = wish.get("book") or "ahmedabad-2023-24"
    if not isinstance(name, str):
        raise DrawingError("There is no such rate book.")
    return current(name), choice, gst, bool(wish.get("ground", True))


def price(made: dict, wish: dict) -> estimate.Estimate:
    """Only what the floor costs, quick enough to follow every change."""
    book, choice, gst, ground = asked(wish)
    return estimate.of_floor(made, book, choice, gst, ground)


def floor(items, scale: float, box, height: float, plinth: float, wish: dict) -> tuple:
    """The amounts of a floor and their price. ``wish``: choices, tax, floor on the ground."""
    made = boq.of_plan(items, scale, box, height, plinth)
    book, choice, gst, ground = asked(wish)
    free = wish.get("free", ["brick", "plaster"])
    if not isinstance(free, list) or not all(isinstance(f, str) for f in free):
        raise DrawingError("What may change is not valid.")
    ways = options.find(made, book, choice, gst, ground, tuple(free), bool(wish.get("frame")),
                        bool(wish.get("cool", True)))
    found = ways.now
    loss = wish.get("loss")
    if loss is not None and not isinstance(loss, dict):
        raise DrawingError("The losses are not valid.")
    return made, found, materials.of(found, made["floors"], loss), ways


def reply(made: dict, found: estimate.Estimate, needs: dict, ways: options.Found,
          kind: str, title: str):
    if kind == "xlsx":
        return Response(sheet.to_xlsx(made, found, title, needs, ways), media_type=boq.XLSX)
    return found.outline() | {"materials": materials.outline(needs),
                              "ways": options.outline(ways)}
