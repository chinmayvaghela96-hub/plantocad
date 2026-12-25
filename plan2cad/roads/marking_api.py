"""Web addresses of the lane marking tool. The last few drawings stay in memory, none on disk."""

import hashlib
import json
import threading
from collections import OrderedDict
from typing import Literal

import numpy as np
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from .. import boq, dwg
from ..model import DrawingError
from . import job, lanes, sections_out

MAX_BYTES = 50 * 1024 * 1024
router = APIRouter(prefix="/api/lanes")
_LOCK = threading.Lock()  # one drawing at a time, as it uses a whole processor
_SOURCES: OrderedDict[tuple, job.Source] = OrderedDict()
_JOBS: OrderedDict[tuple, job.Job] = OrderedDict()
_FILES: OrderedDict[tuple, bytes] = OrderedDict()
_ROADS: OrderedDict[tuple, bool] = OrderedDict()  # sheets known to show no sections
KINDS = {"pdf": "application/pdf", "dxf": "application/dxf", "dwg": "application/acad",
         "dae": "model/vnd.collada+xml", "xlsx": boq.XLSX}


def _keep(store: OrderedDict, key, value, most: int):
    store[key] = value
    store.move_to_end(key)
    while len(store) > most:
        store.popitem(last=False)
    return value


def _names(text: str) -> list[str] | None:
    if not text:
        return None
    try:
        names = json.loads(text)
    except ValueError as exc:
        raise HTTPException(422, "The layer choice is not valid.") from exc
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise HTTPException(422, "The layer choice is not valid.")
    return names


def _ways(text: str) -> list[tuple[float, float, str]]:
    try:
        ways = [(float(x), float(y), way) for x, y, way in json.loads(text or "[]")]
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "The road directions are not valid.") from exc
    if len(ways) > 200 or any(way not in ("two-way", "one-way", "reverse") or not np.isfinite(
            [x, y]).all() for x, y, way in ways):
        raise HTTPException(422, "The road directions are not valid.")
    return ways


def _content(file: UploadFile, page: int) -> tuple[bytes, tuple]:
    file.file.seek(0)
    content = file.file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise HTTPException(413, "The file is larger than 50 MB.")
    return content, (hashlib.sha256(content).hexdigest(), page)


def _sections(file: UploadFile, page: int, fresh: bool = False) -> job.Source | None:
    """The sheet, when it shows sections and no road seen from above.

    ``fresh``: marking a CAD file has failed, so look for sections in it now.
    """
    content, paper = _content(file, page)
    source, name = _SOURCES.get(paper), file.filename or ""
    if source is None and not fresh and paper not in _ROADS and name.lower().endswith(".pdf"):
        source = _keep(_SOURCES, paper, job.read(content, name, page), 2)
        if not source.sections:
            _keep(_ROADS, paper, True, 200)
    if fresh and not (source and source.sections) and not name.lower().endswith(".pdf"):
        source = job.sections_of_cad(content, name)
        if source.sections:
            _keep(_SOURCES, paper, source, 2)
    return source if source and source.sections else None


def _shown(source: job.Source) -> dict:
    found = source.sections
    return {"kind": "sections", "pages": source.pages, "page": source.page,
            "notes": source.notes, "sections": sections_out.outline(found),
            "view": sections_out.view3d(found)}


def _section_file(source: job.Source, kind: str, title: str, date: str) -> bytes:
    found = source.sections
    if kind == "pdf":
        return sections_out.to_pdf(found, title, date)
    if kind == "xlsx":
        return sections_out.to_xlsx(found, title)
    if kind == "dae":
        if not any(s.strips for s in found):
            raise DrawingError("Only a street section with its widths can become a 3D street.")
        return sections_out.to_dae(found).encode()
    content = sections_out.to_dxf(found)
    return dwg.from_dxf(content) if kind == "dwg" else content


def _job(file: UploadFile, page, kerb, centre, unit, arrows, flip, ways, done=""):
    content, paper = _content(file, page)
    key = (*paper, kerb, centre, unit, arrows, flip, ways)
    if done and (key, done) in _FILES:
        return key, None
    if key in _JOBS:
        return key, _JOBS[key]
    picked, middle, turns = _names(kerb), _names(centre), _ways(ways)
    source = _SOURCES.get(paper)
    if source is None:
        source = _keep(_SOURCES, paper, job.read(content, file.filename or "", page), 2)
    if source.kind == "pdf" and unit:
        unit = unit * 0.0254 / 72  # typed as 1:n
    return key, _keep(_JOBS, key, job.run(source, picked, middle, unit, arrows, flip, turns), 3)


@router.post("/mark")
def mark(
    file: UploadFile = File(...), page: int = Form(1, ge=1, le=2000), kerb: str = Form(""),
    centre: str = Form(""), unit: float = Form(0, ge=0, le=100000),
    arrows: float = Form(lanes.ARROWS, ge=10, le=500), flip: bool = Form(False),
    ways: str = Form(""),
) -> dict:
    """The marked road for the page. ``unit``: metres per unit, or n of 1:n for a PDF."""
    with _LOCK:
        try:
            if sheet := _sections(file, page):
                return _shown(sheet)
            _, made = _job(file, page, kerb, centre, unit, arrows, flip, ways)
        except DrawingError as exc:
            if sheet := _again(file, page):
                return _shown(sheet)
            raise HTTPException(422, {"text": str(exc), **_about(file, page)}) from exc
        source = made.source
        return {**_layers(source), "kerb": made.kerb, "centre": made.centre,
                "unit": made.unit * (72 / 0.0254 if source.kind == "pdf" else 1),
                "notes": made.notes, "summary": job.summary(made), "drawing": job.outline(made)}


def _layers(source: job.Source) -> dict:
    size = {k: sum(job._length(p) for p in v) for k, v in source.lines.items()}
    return {"kind": source.kind, "painted": source.road is not None,
            "pages": source.pages, "page": source.page,
            "layers": sorted(size, key=lambda k: -size[k])[:80]}


def _again(file: UploadFile, page: int) -> job.Source | None:
    try:
        return _sections(file, page, fresh=True)
    except DrawingError:
        return None


def _about(file: UploadFile, page: int) -> dict:
    """What is known of a drawing that could not be marked, so that a layer can be chosen."""
    file.file.seek(0)
    source = _SOURCES.get((hashlib.sha256(file.file.read()).hexdigest(), page))
    return _layers(source) if source else {}


@router.post("/export")
def export(
    file: UploadFile = File(...), kind: Literal["pdf", "dxf", "dwg", "xlsx", "dae"] = Form("pdf"),
    page: int = Form(1, ge=1, le=2000), kerb: str = Form(""), centre: str = Form(""),
    unit: float = Form(0, ge=0, le=100000), arrows: float = Form(lanes.ARROWS, ge=10, le=500),
    flip: bool = Form(False), ways: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
) -> Response:
    with _LOCK:
        try:
            if sheet := _sections(file, page):
                return Response(_section_file(sheet, kind, title.strip(), date.strip()),
                                media_type=KINDS[kind])
            if kind == "dae":
                raise DrawingError("A 3D street is made from a street section, not from a plan.")
            wanted = "" if kind in ("pdf", "xlsx") else "drawing " + title
            key, made = _job(file, page, kerb, centre, unit, arrows, flip, ways, wanted)
            if kind == "xlsx":
                return Response(boq.to_xlsx(boq.of_marking(made), title.strip()),
                                media_type=boq.XLSX)
            if kind == "pdf":
                return Response(job.to_pdf(made, title.strip(), date.strip()),
                                media_type=KINDS[kind])
            name = (key, wanted)
            if name not in _FILES:
                # The marking is drawn into the file that was read, so that is used up now.
                _SOURCES.pop(key[:2], None)
                for other in [k for k in _JOBS if k[:2] == key[:2]]:
                    del _JOBS[other]
                _keep(_FILES, name, job.to_dxf(made, title.strip()), 2)
            content = _FILES[name]
            return Response(dwg.from_dxf(content) if kind == "dwg" else content,
                            media_type=KINDS[kind])
        except DrawingError as exc:
            if not (sheet := _again(file, page)):
                raise HTTPException(422, str(exc)) from exc
            return Response(_section_file(sheet, kind, title.strip(), date.strip()),
                            media_type=KINDS[kind])
