"""The compare page: two files in, the changes out."""

import hashlib
import threading
from collections import OrderedDict
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from . import boq, compare, dwg
from .model import DrawingError

MAX_BYTES = 50 * 1024 * 1024
KINDS = {"pdf": "application/pdf", "dxf": "application/dxf", "dwg": "application/acad",
         "xlsx": boq.XLSX}
router = APIRouter(prefix="/api/compare")
_LOCK = threading.Lock()  # big drawings one after the other
_DONE: OrderedDict[tuple, tuple] = OrderedDict()


def _compared(old: UploadFile, new: UploadFile, page_old: int, page_new: int) -> tuple:
    files = []
    for file, page in ((old, page_old), (new, page_new)):
        content = file.file.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES:
            raise HTTPException(413, "The file is larger than 50 MB.")
        files.append((content, file.filename or "", page))
    key = tuple((hashlib.sha256(c).digest(), name, page) for c, name, page in files)
    if key not in _DONE:
        read = [compare.read(*f) for f in files]
        _DONE[key] = (compare.run(read[0][0], read[1][0]), [pages for _, pages in read])
        while len(_DONE) > 2:
            _DONE.popitem(last=False)
    return (*_DONE[key], files[1])


@router.post("")
def run(
    old: UploadFile = File(...), new: UploadFile = File(...),
    page_old: int = Form(1, ge=1, le=2000), page_new: int = Form(1, ge=1, le=2000),
) -> dict:
    with _LOCK:
        try:
            made, pages, _ = _compared(old, new, page_old, page_new)
        except DrawingError as exc:
            raise HTTPException(422, str(exc)) from exc
        seen = compare.outline(made)
        if max(pages) > 1:
            seen["notes"].append(f"Page {page_old} of the old and page {page_new} of the new file "
                                 "are compared.")
        return seen


@router.post("/export")
def export(
    old: UploadFile = File(...), new: UploadFile = File(...),
    kind: Literal["pdf", "dxf", "dwg", "xlsx"] = Form("pdf"),
    page_old: int = Form(1, ge=1, le=2000), page_new: int = Form(1, ge=1, le=2000),
    title: str = Form("", max_length=80), date: str = Form("", max_length=20),
) -> Response:
    with _LOCK:
        try:
            made, _, (content, name, _) = _compared(old, new, page_old, page_new)
            if kind == "pdf":
                out = compare.to_pdf(made, title.strip(), date.strip())
            elif kind == "xlsx":
                out = compare.to_xlsx(made, title.strip())
            else:
                ending = name.rpartition(".")[2].lower()
                base = {"dxf": lambda: content, "dwg": lambda: dwg.to_dxf(content)}.get(ending)
                out = compare.to_dxf(made, base() if base else None)
                out = dwg.from_dxf(out) if kind == "dwg" else out
        except DrawingError as exc:
            raise HTTPException(422, str(exc)) from exc
        return Response(out, media_type=KINDS[kind])
