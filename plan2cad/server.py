"""Local web server. Large uploads may use temporary files."""

import hashlib
import json
import math
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import boq, building, convert, dwg, kind, licence, studies, working
from .compare_api import router as comparing
from .cost import api as cost
from .edit import elements
from .edit.api import router as editing
from .edit.letters import router as answering
from .edit.marked import router as marking_up
from .edit.options import router as laying
from .model import LAYERS, DrawingError, Items, item_from_dict
from .project.api import router as projects
from .roads import api as road_api
from .roads.marking_api import router as lane_marking
from .site.api import router as land_tools
from .update_api import router as updating

MAX_BYTES = 50 * 1024 * 1024
# A set of floors, a plot and a template go up together. Parts above 1 MB wait on the disk.
MAX_FORM = 6 * MAX_BYTES + 1024 * 1024
_HOST = re.compile(r"(localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?")
_LARGE = "The request is too large. Choose smaller files or send fewer together."
PARTS = ("dims", "tags", "rooms", "schedule")
Units = Literal["mm", "ft"]
Paper = Literal["A3", "A2", "A1"]
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def _start(_: FastAPI):
    """Load the picture models while the first person is still choosing a file."""
    from .paper.read import warm_up

    threading.Thread(target=warm_up, daemon=True).start()
    yield


def _local(scope: Scope, headers: Headers) -> bool:
    hosts = headers.getlist("host")
    if len(hosts) != 1:
        return False
    host = hosts[0].lower()
    match = _HOST.fullmatch(host)
    if not match:
        # Only the in-process Starlette transport uses this peer name.
        return host == "testserver" and (scope.get("client") or ("",))[0] == "testclient"
    return not match[2] or 0 < int(match[2]) <= 65535


def _same_origin(scope: Scope, headers: Headers) -> bool:
    origins = headers.getlist("origin")
    if origins and origins != [f"{scope['scheme']}://{headers['host'].lower()}"]:
        return False
    if scope["method"] in ("GET", "HEAD") and not scope["path"].startswith("/api/"):
        return True
    # Native clients may send neither header. Browsers report cross-site form posts
    # even when the page has no permission to read the response.
    # "none": the user typed the address, which no page can imitate.
    sites = headers.getlist("sec-fetch-site")
    reads = scope["method"] in ("GET", "HEAD")
    return (not sites or sites == ["same-origin"] or reads and sites == ["none"]) and (
        reads or headers.get("sec-fetch-mode") != "no-cors")


class _LocalRequests:
    """Check the request before parsing forms, including bodies with no declared size."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        if not _local(scope, headers):
            return await JSONResponse({"detail": "Open the local server."}, 400)(
                scope, receive, send)
        if not _same_origin(scope, headers):
            return await JSONResponse({"detail": "Use the local plan2cad page."}, 403)(
                scope, receive, send)

        video = scope["method"] == "POST" and scope["path"] == "/api/roads/video"
        multipart = headers.get("content-type", "").lower().startswith("multipart/form-data")
        limit = road_api.MOST if video else MAX_FORM if multipart else MAX_BYTES
        lengths = headers.getlist("content-length")
        if lengths:
            if len(lengths) != 1 or not re.fullmatch("[0-9]{1,20}", lengths[0]):
                return await JSONResponse({"detail": "Send a valid file size."}, 400)(
                    scope, receive, send)
            if int(lengths[0]) > limit:
                return await JSONResponse({"detail": _LARGE}, 413)(scope, receive, send)

        async def counted() -> Message:
            nonlocal limit
            message = await receive()
            limit -= len(message.get("body", b""))
            if limit < 0:
                if multipart and not video:
                    # Starlette closes partially spooled files on this exception.
                    scope.setdefault("state", {})["too_large"] = True
                    raise MultiPartException(_LARGE)
                raise HTTPException(413, _LARGE)
            return message

        await self.app(scope, counted, send)


app = FastAPI(title="plan2cad", lifespan=_start, dependencies=[Depends(licence.guard)])
app.add_middleware(_LocalRequests)


@app.exception_handler(400)
async def _bad_request(request: Request, exc: StarletteHTTPException) -> Response:
    if getattr(request.state, "too_large", False):
        return JSONResponse({"detail": _LARGE}, 413)
    return await http_exception_handler(request, exc)


def _bytes(file: UploadFile) -> bytes:
    content = file.file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise HTTPException(413, "The file is larger than 50 MB.")
    return content


def _drawing(drawing: UploadFile):
    """The drawing as the page holds it, including the user's layer corrections."""
    try:
        content = _bytes(drawing)
        items, *rest = _parsed(json.loads(content))
        if not isinstance(items, Items):
            items = Items(items)
            items.key = hashlib.sha256(content).hexdigest()
        return items, *rest
    except (ValueError, RecursionError, OverflowError) as exc:
        raise HTTPException(422, "The drawing data is not valid.") from exc


def _parsed(data: dict):
    try:
        items = [item_from_dict(item) for item in data["items"]]
        scale = float(data.get("mm_per_unit") or 0)
        box, page = _numbers(data.get("box"), 4), _numbers(data.get("page_size"), 2)
        if data.get("model"):
            items = elements.with_model(items, data["model"], data.get("cut") or ())
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise HTTPException(422, "The drawing data is not valid.") from exc
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not items or not 0 < scale < 1e7 or any(item.layer not in LAYERS for item in items):
        raise HTTPException(422, "Set the scale first.")
    return items, scale, box, page


def _numbers(values, count: int) -> list[float] | None:
    if values is None:
        return None
    if not isinstance(values, (list, tuple)) or len(values) != count:
        raise ValueError("bad shape")
    numbers = [float(v) for v in values]
    if not all(map(math.isfinite, numbers)):
        raise ValueError("bad numbers")
    return numbers


# Plain functions on purpose: conversion is CPU work, so FastAPI runs it in a thread.
@app.post("/api/kind")
def what_is_it(file: UploadFile = File(...)) -> dict:
    try:
        return kind.find(_bytes(file), file.filename or "")
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/read")
def read(file: UploadFile = File(...), page: int = Form(1)) -> dict:
    try:
        return convert.read(_bytes(file), file.filename or "", page)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/scale")
def rescale(drawing: UploadFile = File(...)) -> dict:
    items, scale, _, page = _drawing(drawing)
    return convert.analyse(items, chosen=scale, page=tuple(page) if page else None)


@app.post("/api/marks")
def marks(drawing: UploadFile = File(...), units: Units = Form("mm")) -> dict:
    items, scale, box, _ = _drawing(drawing)
    try:
        return convert.mark(items, scale, box, units)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/export/dxf")
def export_dxf(
    drawing: UploadFile = File(...), original: UploadFile | None = File(None),
    parts: str = Form(""), units: Units = Form("mm"), kind: Literal["dxf", "dwg"] = Form("dxf"),
) -> Response:
    """``parts``: which marking to add, any of dims, tags, rooms, schedule."""
    items, scale, box, _ = _drawing(drawing)
    wanted = {p for p in parts.split(",") if p}
    if wanted - set(PARTS):
        raise HTTPException(422, "Unknown marking part.")
    try:
        found = None
        if wanted:
            found = convert.mark(items, scale, box, units)
            found |= {part: [] for part in PARTS if part not in wanted}
        if original:
            content = convert.relayer_dxf(_bytes(original), items, found)
        else:
            content = convert.build_dxf(items, scale, marks=found)
        if kind == "dwg":
            return Response(dwg.from_dxf(content), media_type="application/acad")
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(content, media_type="application/dxf")


@app.post("/api/export/model")
def export_model(
    drawing: UploadFile = File(...), wall_height_m: float = Form(3.0, ge=2.2, le=10)
) -> dict:
    items, scale, box, _ = _drawing(drawing)
    try:
        return vars(convert.build_model(items, scale, wall_height_m, box))
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/building")
def whole_building(
    floors: UploadFile = File(...), wall_height_m: float = Form(3.0, ge=2.2, le=10),
    rail_height_m: float = Form(1.0, ge=0.6, le=2), dashed_roof: bool = Form(True),
    find_height: bool = Form(False),
) -> dict:
    """``floors``, lowest first: drawings as for the other calls, with name, times and shift."""
    try:
        data = json.loads(_bytes(floors))
        found = []
        for n, floor in enumerate(data, 1):
            name = " ".join(str(floor.get("name") or f"Floor {n}").split())[:40]
            times, shift = int(floor.get("times") or 1), _numbers(floor.get("shift"), 2)
            if not 1 <= times <= building.MOST_FLOORS or max(map(abs, shift or [0])) > 1000:
                raise ValueError("bad floor")
            items, scale, box, _ = _parsed(floor)
            found.append({"name": name, "items": items, "mm_per_unit": scale, "box": box,
                          "times": times, "shift": shift})
    except (ValueError, TypeError, AttributeError, RecursionError, OverflowError) as exc:
        raise HTTPException(422, "The drawing data is not valid.") from exc
    try:
        return building.build(found, None if find_height else wall_height_m, rail_height_m,
                              dashed_roof)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/export/sheets")
def export_sheets(
    drawing: UploadFile = File(...), kind: Literal["pdf", "dxf"] = Form("pdf"),
    units: Units = Form("mm"), paper: Paper = Form("A3"),
    wall_height_m: float = Form(3.0, ge=2.2, le=10), plinth_m: float = Form(0.45, ge=0, le=3),
    project: str = Form("", max_length=80), by: str = Form("", max_length=40),
    date: str = Form("", max_length=20),
) -> Response:
    """Working drawings: plan, elevations and sections on sheets with a title block."""
    items, scale, box, _ = _drawing(drawing)
    try:
        made = working.make(items, scale, box, units=units, paper=paper,
                            wall_height_m=wall_height_m, plinth_m=plinth_m,
                            project=project.strip(), by=by.strip(), date=date.strip())
        if kind == "pdf":
            return Response(working.to_pdf(made), media_type="application/pdf")
        return Response(working.to_dxf(made, scale), media_type="application/dxf")
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/export/boq")
def export_boq(
    drawing: UploadFile = File(...), wall_height_m: float = Form(3.0, ge=2.2, le=10),
    plinth_m: float = Form(0.45, ge=0, le=3), project: str = Form("", max_length=80),
) -> Response:
    """Quantities and areas in Excel, ready for the office's own rates."""
    items, scale, box, _ = _drawing(drawing)
    try:
        made = boq.of_plan(items, scale, box, wall_height_m, plinth_m)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(boq.to_xlsx(made, project.strip()), media_type=boq.XLSX)


@app.post("/api/cost/floor")
def cost_floor(
    drawing: UploadFile = File(...), wall_height_m: float = Form(3.0, ge=2.2, le=10),
    plinth_m: float = Form(0.45, ge=0, le=3), project: str = Form("", max_length=80),
    wish: str = Form("{}", max_length=2000), kind: Literal["", "xlsx", "sum"] = Form(""),
):
    """What the walls, finishes and openings of this floor cost, by the rate book."""
    items, scale, box, _ = _drawing(drawing)
    try:
        asked = json.loads(wish)
        if not isinstance(asked, dict):
            raise ValueError("no choices")
    except ValueError as exc:
        raise HTTPException(422, "The choices are not valid.") from exc
    try:
        if kind == "sum":  # the figure that stands in the bar while the plan is edited
            made = cost.price(boq.of_plan(items, scale, box, wall_height_m, plinth_m), asked)
            return {"total": made.total, "gst": made.gst, "floor_area": made.floor_area,
                    "book": made.book.name}
        return cost.reply(*cost.floor(items, scale, box, wall_height_m, plinth_m, asked), kind,
                          project.strip())
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/")
def home() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/plan")
def plan_page() -> FileResponse:
    return FileResponse(STATIC / "plan.html", headers={"Cache-Control": "no-cache"})


@app.get("/roads")
def roads_page() -> FileResponse:
    return FileResponse(STATIC / "roads.html", headers={"Cache-Control": "no-cache"})


@app.get("/compare")
@app.get("/plot")
@app.get("/worth")
@app.get("/layout")
@app.get("/parking")
@app.get("/landuse")
@app.get("/survey")
@app.get("/gis")
@app.get("/street")
@app.get("/water")
@app.get("/people")
@app.get("/needs")
@app.get("/walk")
@app.get("/green")
@app.get("/growth")
@app.get("/demand")
@app.get("/transit")
@app.get("/spaces")
@app.get("/complete")
@app.get("/air")
@app.get("/swept")
@app.get("/storm")
@app.get("/vastu")
@app.get("/daylight")
@app.get("/energy")
@app.get("/cooling")
@app.get("/structure")
@app.get("/noise")
@app.get("/accidents")
@app.get("/signals")
@app.get("/streets")
@app.get("/solar")
@app.get("/schedule")
@app.get("/highway")
@app.get("/scheme")
@app.get("/details")
@app.get("/audit")
@app.get("/update")
@app.get("/approval")
@app.get("/rules")
@app.get("/site")
def tool_page() -> FileResponse:
    """These tools share one page, which looks at its own address."""
    return FileResponse(STATIC / "tool.html", headers={"Cache-Control": "no-cache"})


@app.get("/marking")
def marking_page() -> FileResponse:
    return FileResponse(STATIC / "marking.html", headers={"Cache-Control": "no-cache"})


app.include_router(licence.router)
app.include_router(editing)
app.include_router(answering)
app.include_router(marking_up)
app.include_router(laying)
app.include_router(road_api.router)
app.include_router(comparing)
app.include_router(projects)
app.include_router(cost.router)
app.include_router(updating)
app.include_router(land_tools)
app.include_router(studies.router)
app.include_router(lane_marking)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
