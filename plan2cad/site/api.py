"""The land tools: a file or typed sizes in, a checked drawing out."""

import hashlib
import re
import threading
from collections import OrderedDict
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace

import shapely
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from .. import boq
from ..gis import sheet as maps
from ..model import DrawingError
from ..safe import check_workbook
from . import (
    analysis,
    around,
    audit,
    comply,
    details,
    green,
    highway,
    land,
    landuse,
    layout,
    looks,
    parking,
    permit,
    plot,
    portal,
    rooms,
    rules,
    scheme,
    shapes,
    street,
    survey,
    uses,
    vastu,
    walk,
    water,
    worth,
)
from .curves import KINDS as ROADS
from .curves import LAND
from .drawing import Drawing

MAX_BYTES = 50 * 1024 * 1024
KINDS = {"pdf": "application/pdf", "dxf": "application/dxf", "dwg": "application/acad",
         "xlsx": boq.XLSX, "dae": "model/vnd.collada+xml", "portal": "application/zip",
         "xml": "application/xml", "ics": "text/calendar", "csv": "text/csv",
         **maps.SAVED}
router = APIRouter(prefix="/api")
_LOCK = threading.Lock()
_READ: OrderedDict[tuple, object] = OrderedDict()
KEEP = 12  # answers and files
SPEEDS = (20, 30, 40, 50, 60, 65, 80, 100)


def once(file: UploadFile, how: Callable, *more):
    """What a file holds. The page asks again at every choice, so the last files are kept."""
    return _read(file, how, *more)[1]


def _read(file: UploadFile, how: Callable, *more) -> tuple[tuple, object]:
    """Keep the full input identity for answers, even when two plans have the same outline."""
    content = file.file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise HTTPException(413, "The file is larger than 50 MB.")
    name = file.filename or ""
    key = (how, hashlib.sha256(content).digest(), name, *more)

    def parse():
        if name.rpartition(".")[2].lower() in ("xlsx", "xlsm"):
            check_workbook(content)
        return how(content, name, *more)

    return key, _kept(key, parse)


def answer(make: Callable[[], Drawing], kind: str, title: str, date: str):
    with _LOCK:
        try:
            made = make()
            if not kind:
                return made.outline()
            if kind not in KINDS:
                raise HTTPException(422, "This kind of file is not made here.")
            return Response(made.file(kind, title.strip(), date.strip()), media_type=KINDS[kind])
        except DrawingError as exc:
            raise HTTPException(422, str(exc)) from exc


def numbers(text: str, least=1, most=200) -> tuple[int, ...]:
    return tuple(dict.fromkeys(n for n in map(int, re.findall(r"\d{1,3}", text))
                               if least <= n <= most))


def _pick(made: list[Drawing], sheet: int, kind: str) -> Drawing:
    """One sheet for the page, all of them for a file."""
    n = min(sheet, len(made)) - 1
    if kind:
        return replace(made[0], pages=made[1:])
    return replace(made[n], more=made[n].more | {"sheets": [d.name for d in made], "sheet": n + 1})


@router.get("/rules/choices")
def rules_choices() -> dict:
    """A plan is checked against a rule book, so not against sizes of one's own."""
    here = {k: p for k, p in rules.PLACES.items() if k != "own"}
    return {"place": [[k, p.name] for k, p in here.items()],
            "zone": {k: [[z, z] for z in p.fsi] for k, p in here.items()}}


@router.get("/plot/choices")
def plot_choices() -> dict:
    return {"place": [[k, p.name] for k, p in rules.PLACES.items()],
            "use": {k: [[u, rules.USES[u]] for u in p.uses] for k, p in rules.PLACES.items()},
            "zone": {k: [[z, z] for z in p.fsi] for k, p in rules.PLACES.items()}}


@router.get("/approval/choices")
def approval_choices() -> dict:
    """Only places whose list of drawings is known: Gujarat."""
    here = {k: p for k, p in rules.PLACES.items() if p.kind == "gujarat"}
    return {"place": [[k, p.name] for k, p in here.items()],
            "zone": {k: [[z, z] for z in p.fsi] for k, p in here.items()}}


@router.post("/plot")
@router.post("/plot/export")
def plot_tool(
    file: UploadFile | None = File(None), page: int = Form(1, ge=1, le=2000),
    which: int = Form(1, ge=1, le=60),
    width: float = Form(15, ge=2, le=2000), depth: float = Form(20, ge=2, le=2000),
    width2: float = Form(0, ge=0, le=2000), depth2: float = Form(0, ge=0, le=2000),
    place: str = Form("auda"), zone: str = Form("R1", max_length=40), use: str = Form("house"),
    road: float = Form(12, ge=1, le=200), road2: float = Form(0, ge=0, le=200),
    roads: str = Form("", max_length=40), paid: bool = Form(True),
    floor: float = Form(3.0, ge=2.4, le=8), most: int = Form(0, ge=0, le=60),
    price: float = Form(0, ge=0, le=1e7),
    front: float = Form(3, ge=0, le=60), rear: float = Form(3, ge=0, le=60),
    side: float = Form(3, ge=0, le=60), fsi: float = Form(1.8, gt=0, le=20),
    height: float = Form(15, ge=3, le=300), cover: float = Form(100, gt=0, le=100),
    flat: float = Form(60, ge=15, le=1000), shape: str = Form("", max_length=40),
    matters: str = Form("all", max_length=10), kind: str = Form(""),
    title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    if place not in rules.PLACES or use not in rules.PLACES[place].uses:
        raise HTTPException(422, "Choose a place and a use from the list.")
    if matters not in shapes.MATTERS:
        raise HTTPException(422, "Choose what matters from the list.")

    def make() -> Drawing:
        ground, count, picked, notes, check = _shape(file, page, which, width, depth, width2,
                                                     depth2, roads)
        wish = plot.Wish(place, zone, use, road, road2, picked, paid, floor, most, price, front,
                         rear, side, fsi, height, cover, flat, shape, matters, True)
        made = plot.draw(ground, wish, notes)
        if check:
            made.checks.insert(0, check)
        made.more |= {"shapes": count, "roads": list(wish.roads)}
        return made

    return answer(make, kind, title, date)


@router.get("/worth/choices")
def worth_choices() -> dict:
    return {k: v for k, v in plot_choices().items() if k != "use"}


@router.post("/worth")
@router.post("/worth/export")
def worth_tool(
    file: UploadFile | None = File(None), page: int = Form(1, ge=1, le=2000),
    which: int = Form(1, ge=1, le=60), uses: str = Form(..., max_length=2000),
    width: float = Form(30, ge=2, le=2000), depth: float = Form(40, ge=2, le=2000),
    place: str = Form("auda"), zone: str = Form("R1", max_length=40),
    road: float = Form(18, ge=1, le=200), roads: str = Form("", max_length=40),
    price: float = Form(0, ge=0, le=1e7), land_price: float = Form(0, ge=0, le=1e12, alias="land"),
    most: int = Form(0, ge=0, le=60), floor: float = Form(3.0, ge=2.4, le=8),
    fsi: float = Form(1.8, gt=0, le=20), height: float = Form(15, ge=3, le=300),
    margin: float = Form(3, ge=0, le=60), months: int = Form(24, ge=1, le=120),
    start: int = Form(6, ge=0, le=60), sold: float = Form(50, ge=0, le=100),
    fees: float = Form(8, ge=0, le=100), selling: float = Form(3, ge=0, le=90),
    profit: float = Form(15, ge=0, le=90), rate: float = Form(12, ge=0, le=100),
    sheet: int = Form(1, ge=1, le=2), kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    if place not in rules.PLACES:
        raise HTTPException(422, "Choose a place from the list.")

    def make() -> Drawing:
        ground, count, picked, notes, check = _shape(file, page, which, width, depth, 0, 0, roads)
        known = rules.PLACES[place].uses
        wish = plot.Wish(place, zone, known[0], road, 0, picked, True, floor, most, price, margin,
                         margin, margin, fsi, height)
        terms = worth.Terms(months, start, sold / 100, fees / 100, selling / 100, profit / 100,
                            rate / 100, land_price)
        made = worth.draw(worth.solve(ground, wish, worth.uses(uses, known), terms))
        made[0].notes += notes
        if check:
            made[0].checks.append(check)
        for d in made:
            d.more |= {"shapes": count, "facts": made[0].more["facts"]}
        return _pick(made, sheet, kind)

    return answer(make, kind, title, date)


def _shape(file, page: int, which: int, width: float, depth: float, width2: float, depth2: float,
           roads: str):
    """The land of a request, its road sides, and what to say about both."""
    if not file:
        return land.typed(width, depth, width2, depth2), 0, numbers(roads) or (1,), [], None
    shapes, notes = once(file, land.read, page)
    shape = shapes[min(which, len(shapes)) - 1]
    picked, check = numbers(roads), None
    if not picked:
        picked, check = _road_side(shape)
    return shape, len(shapes), picked, notes, check


def _road_side(shape, side: int = 0) -> tuple[tuple[int], dict]:
    """The side that looks down the sheet most, as streets are usually drawn."""
    sides = land.sides(shape)
    side = side or 1 + max(range(len(sides)), key=lambda i: -land.facing(sides[i])[1])
    return (side,), {"ok": None, "text": f"The road was taken on side {side}. Click the right "
                     "side on the drawing if this is wrong", "why": ""}


@router.post("/layout")
@router.post("/layout/export")
def layout_tool(
    file: UploadFile | None = File(None), page: int = Form(1, ge=1, le=2000),
    which: int = Form(1, ge=1, le=60),
    width: float = Form(100, ge=5, le=5000), depth: float = Form(120, ge=5, le=5000),
    width2: float = Form(0, ge=0, le=5000), depth2: float = Form(0, ge=0, le=5000),
    roads: str = Form("", max_length=40), road: float = Form(12, ge=1, le=200),
    wide: float = Form(9, ge=3, le=200), deep: float = Form(15, ge=4, le=300),
    street_width: float = Form(0, ge=0, le=60), common: float = Form(10, ge=0, le=50),
    direct: bool = Form(True), choice: str = Form("", max_length=10), kind: str = Form(""),
    title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    def make() -> Drawing:
        shape, count, picked, notes, check = _shape(file, page, which, width, depth, width2,
                                                    depth2, roads)
        wish = layout.Wish(wide, deep, picked, road, street_width, common, direct, choice)
        made = _kept(("layout", shape.wkb, repr(wish), tuple(notes)),
                     lambda: layout.draw(shape, wish, notes))
        checks = ([check] if check else []) + [c for c in made.checks if c != check]
        more = made.more | {"shapes": count, "roads": list(wish.roads)}
        return replace(made, checks=checks, more=more)

    return answer(make, kind, title, date)


def _kept(key: tuple, make: Callable):
    """The last answers, so a download does not work them out again."""
    found = _READ.get(key)
    if found is None:
        found = _READ[key] = make()
        while len(_READ) > KEEP:
            _READ.popitem(last=False)
    return found


@router.post("/parking")
@router.post("/parking/export")
def parking_tool(
    file: UploadFile | None = File(None), page: int = Form(1, ge=1, le=2000),
    which: int = Form(1, ge=1, le=60),
    width: float = Form(48, ge=5, le=400), depth: float = Form(33, ge=5, le=400),
    roads: str = Form("", max_length=40), level: str = Form("ground"),
    use: str = Form("flats"), built: float = Form(0, ge=0, le=1e6),
    plot_area: float = Form(0, ge=0, le=1e6), bikes: int = Form(0, ge=0, le=5000),
    every: float = Form(0, ge=0, le=30), column: float = Form(0.45, ge=0.2, le=1.5),
    rise: float = Form(3.5, ge=2.6, le=6), car: float = Form(2.5, ge=2, le=4),
    long: float = Form(5.5, ge=4, le=8), lane: float = Form(5.5, ge=3.1, le=10),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    if level not in (parking.GROUND, parking.BASEMENT, parking.INSIDE) or use not in (
            rules.FLATS, rules.SHOPS, "other"):
        raise HTTPException(422, "Choose from the lists.")

    def make() -> Drawing:
        wish = parking.Wish(level, use, built, plot_area, bikes, (), every, column, rise, car,
                            long, lane)
        check = None
        if file:
            levels, notes = once(file, parking.read, page)
            shape, solids = levels[min(which, len(levels)) - 1]
            count, picked = len(levels), numbers(roads)
            if not picked:
                picked, check = _road_side(shape)
        else:
            shape, count, notes = land.typed(width, depth), 0, []
            picked, solids = numbers(roads) or (1,), parking.typed_columns(shape, wish)

        def lay(roads) -> Drawing:
            this = replace(wish, roads=roads)
            return _kept(("parking", shape.wkb, shapely.union_all(solids).wkb, repr(this),
                          tuple(notes)),
                         lambda: parking.draw(shape, solids, this, notes))

        try:
            made = lay(picked)
        except DrawingError:
            if not check:
                raise
            made = None  # nobody has chosen the side, so the long ones are tried
            sides = land.sides(shape)
            size = [shapely.LineString(s).length for s in sides]
            for i in sorted(range(len(sides)), key=lambda i: -size[i])[:8]:
                with suppress(DrawingError):
                    made = lay((i + 1,))
                    check = _road_side(shape, i + 1)[1]
                    break
            if made is None:
                raise
        checks = ([check] if check else []) + [c for c in made.checks if c != check]
        return replace(made, checks=checks, more=made.more | {"shapes": count})

    return answer(make, kind, title, date)


@router.post("/survey")
@router.post("/survey/export")
def survey_tool(
    file: UploadFile = File(...), order: str = Form("auto"),
    step: float = Form(0, ge=0, le=100), level: float | None = Form(None, ge=-500, le=9000),
    earth: bool = Form(True), kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    if order not in ("auto", "north", "east"):
        raise HTTPException(422, "Choose the order of the columns from the list.")

    def make() -> Drawing:
        source, points = _read(file, survey.read, order)
        return _kept(("survey", source, step, level, earth),
                     lambda: survey.draw(points, step, level, earth))

    return answer(make, kind, title, date)


@router.post("/gis")
@router.post("/gis/export")
def gis_tool(
    file: UploadFile = File(...), own: str = Form("auto", max_length=6),
    to: str = Form("auto", max_length=6), known: str = Form("", max_length=20000),
    way: str = Form("auto", max_length=8), words: str = Form("auto", max_length=80),
    sheet: int = Form(1, ge=1, le=2000), kind: str = Form(""),
    title: str = Form("", max_length=80), date: str = Form("", max_length=20),
):
    """Map files and CAD drawings, moved to their place and saved as another kind of file."""
    if own not in ("auto", "local") and not (own.isdigit() and maps._known(int(own))):
        raise HTTPException(422, "Choose the system of the file from the list.")
    if to not in maps.SYSTEMS or way not in ("auto", "shift", "similar", "affine"):
        raise HTTPException(422, "Choose the system and the fit from the list.")
    wish = maps.Wish(own, to, known, way, words)

    def make() -> Drawing:
        source, layers = _read(file, maps.read)
        if kind in maps.SAVED:
            done = maps.prepare(layers, wish)[0]
            return _File(maps.save([done[sheet - 2]] if 1 < sheet <= len(done) + 1 and
                                   kind == "geojson" else done, kind))
        rows = kind == "xlsx"
        made = _kept(("gis", source, repr(wish), bool(kind), rows),
                     lambda: maps.draw(layers, wish, bool(kind), rows))
        return _pick(made, sheet, kind)

    return answer(make, kind, title, date)


@router.post("/highway")
@router.post("/highway/export")
def highway_tool(
    file: UploadFile = File(...), line: UploadFile | None = File(None),
    order: str = Form("auto"), road: str = Form("collector"), land: str = Form("auto"),
    speed: int = Form(0, ge=0, le=100), wide: float = Form(0, ge=0, le=20),
    apart: str = Form("auto"), side: float = Form(0, ge=0, le=15),
    crust: float = Form(0.5, ge=0.1, le=2), lift: float | None = Form(None, ge=-5, le=12),
    every: float = Form(0, ge=0, le=200), cut: float = Form(1, ge=0.1, le=5),
    fill: float = Form(2, ge=0.5, le=6), camber: float = Form(2.5, ge=1.7, le=4),
    sheet: int = Form(1, ge=1, le=2000), kind: str = Form(""),
    title: str = Form("", max_length=80), date: str = Form("", max_length=20),
):
    if road not in ROADS or land not in ("auto", *LAND) or apart not in ("auto", "yes", "no") \
            or order not in ("auto", "north", "east") or speed and speed not in SPEEDS:
        raise HTTPException(422, "Choose from the lists.")
    if 0 < wide < 3 or 0 < every < 5:
        raise HTTPException(422, "The road needs at least 3 m, and 5 m between two sections.")

    def make() -> Drawing:
        source, points = _read(file, survey.read, order)
        road_source, given = _read(line, highway.read_line) if line else (None, None)
        wish = highway.Wish(road, land, speed, wide, apart, side, crust, lift, every, cut, fill,
                            camber / 100)
        made = _kept(("highway", source, road_source, repr(wish)),
                     lambda: highway.draw(points, wish, given))
        return _pick(made, sheet, kind)

    return answer(make, kind, title, date)


@router.post("/scheme")
@router.post("/scheme/export")
def scheme_tool(
    file: UploadFile = File(...), page: int = Form(1, ge=1, le=2000),
    owners: UploadFile | None = File(None),
    road_share: float = Form(15, ge=5, le=40), park: float = Form(5, ge=0, le=30),
    social: float = Form(5, ge=0, le=30), sale: float = Form(15, ge=0, le=30),
    main: float = Form(18, ge=6, le=60), local: float = Form(9, ge=6, le=60),
    before: float = Form(0, ge=0, le=1e7), after: float = Form(0, ge=0, le=1e7),
    built: float = Form(0, ge=0, le=1e7),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    def make() -> Drawing:
        source, site = _read(file, scheme.read, page)
        given = once(owners, scheme.owners) if owners else {}
        if given:
            site = scheme.join(site, given)
        wish = scheme.Wish(road_share, park, social, sale, main, local, before, after, built)
        return _kept(("scheme", source, repr(given), repr(wish)), lambda: scheme.draw(site, wish))

    return answer(make, kind, title, date)


@router.post("/rules")
@router.post("/rules/export")
def rules_tool(
    file: UploadFile = File(...), page: int = Form(0, ge=0, le=2000),
    place: str = Form("auda"), zone: str = Form("R1", max_length=40), use: str = Form("house"),
    road: float = Form(9, ge=1, le=200), floors: int = Form(2, ge=1, le=60),
    tall: float = Form(3.0, ge=2.2, le=6), glass: float = Form(1.2, ge=0.3, le=3),
    advice: bool = Form(True), width: float = Form(0, ge=0, le=2000),
    depth: float = Form(0, ge=0, le=2000), face: str = Form("bottom"),
    sheet: int = Form(1, ge=1, le=9),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    if place not in rules.PLACES or place == "own" or face not in comply.FACES or use not in (
            rules.HOUSE, rules.FLATS, rules.SHOPS):
        raise HTTPException(422, "Choose from the lists.")

    def make() -> Drawing:
        source, plan = _read(file, rooms.read, page)
        wish = comply.Wish(place, zone, use, road, floors, tall, glass, advice, width, depth, face)
        return _pick(_kept(("rules", source, repr(wish)),
                           lambda: comply.make(plan, wish)), sheet, kind)

    return answer(make, kind, title, date)


@router.post("/approval")
@router.post("/approval/export")
def approval_tool(
    file: UploadFile = File(...), first: UploadFile | None = File(None),
    others: list[UploadFile] | None = File(None), land_file: UploadFile | None = File(None),
    template: UploadFile | None = File(None),
    which: int = Form(1, ge=1, le=60), page: int = Form(1, ge=1, le=2000),
    width: float = Form(12, ge=3, le=2000), depth: float = Form(20, ge=3, le=2000),
    roads: str = Form("", max_length=40), road: float = Form(9, ge=1, le=200),
    place: str = Form("auda"), zone: str = Form("R1", max_length=40), use: str = Form("house"),
    floors: int = Form(2, ge=1, le=60), stilt: bool = Form(False),
    tall: float = Form(3.0, ge=2.2, le=6), glass: float = Form(1.2, ge=0.3, le=3),
    face: str = Form("bottom"), look: str = Form("S"), front: float | None = Form(None, ge=0),
    left: float | None = Form(None, ge=0), number: str = Form("", max_length=80),
    owner: str = Form("", max_length=80), by: str = Form("", max_length=80),
    spot: str = Form("", max_length=120), sheet: int = Form(1, ge=1, le=12),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    if place not in rules.PLACES or rules.PLACES[place].kind != "gujarat" or use not in (
            rules.HOUSE, rules.FLATS, rules.SHOPS) or face not in comply.FACES or \
            look not in permit.LOOKS or len(others or []) > 12:
        raise HTTPException(422, "Choose from the lists.")
    around_it = _place(spot) if spot.strip() else None

    def make() -> Drawing:
        inputs = [_read(f, rooms.read, 0) for f in (file, first, *(others or [])) if f]
        sources = tuple(key for key, _ in inputs)
        plans = [plan for _, plan in inputs]
        lot, count, picked, notes, check = _shape(land_file, page, which, width, depth, 0, 0,
                                                  roads)
        wish = permit.Wish(place, zone, use, road, floors, tall, glass, True, width, depth, face,
                           lot, picked, stilt, front, left, look, number, owner, by)
        theirs = once(template, portal.names_of) if template else None
        missing = portal.layers(theirs)[1]
        if kind == "portal":
            return _File(portal.pack(portal.make(plans, wish, theirs), bool(theirs)))
        made = _kept(("approval", sources, lot.wkb, repr(wish),
                      around_it and (around_it.lat, around_it.lon)),
                     lambda: permit.make(plans, wish, around_it))
        out = _pick(made, sheet, kind)
        out.checks = ([check] if check and sheet == 1 else []) + out.checks
        if theirs and sheet == 1:
            out.checks.append({"ok": None if missing else True, "text": "Layers from your portal "
                               f"template: {len(portal.LAYERS) - len(missing)} of "
                               f"{len(portal.LAYERS)} found", "why": "" if not missing else
                               "Missing: " + ", ".join(portal.LAYERS[k].what.lower()
                                                       for k in missing)})
        out.notes = out.notes + (notes if sheet == 1 else [])
        out.more = out.more | {"shapes": count}
        return out

    return answer(make, kind, title, date)


@dataclass
class _File:
    """A finished file, for ``answer``."""

    content: bytes

    def file(self, *_) -> bytes:
        return self.content


def _place(spot: str) -> around.Place:
    """The map around a place, given as numbers or as a name."""
    found = re.fullmatch(r"\s*(-?\d{1,2}\.\d+)\s*[, ]\s*(-?\d{1,3}\.\d+)\s*", spot)
    if not found:
        raise HTTPException(422, "Type the place on the map as two numbers, like 23.0262, 72.5535. "
                            "In Google Maps, press long on the plot to see them.")
    try:
        return around.fetch(float(found[1]), float(found[2]))
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/audit")
@router.post("/audit/export")
def audit_tool(
    file: UploadFile = File(...), page: int = Form(0, ge=0, le=2000),
    sheet: int = Form(1, ge=1, le=9),
    place: str = Form("", max_length=40), use: str = Form("house"),
    tall: float = Form(3, ge=2, le=8), glass: float = Form(1.2, ge=0.3, le=3),
    advice: bool = Form(True),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    asked = None
    if place not in ("", "none"):
        if place not in rules.PLACES or place == "own" or use not in rules.USES:
            raise HTTPException(422, "These building rules are not known.")
        asked = looks.Rules(place, use, tall, glass, advice)
    return answer(lambda: _pick(once(file, _audited, page, asked), sheet, kind), kind, title, date)


def _audited(content: bytes, name: str, page: int, asked: looks.Rules | None) -> list[Drawing]:
    return audit.draw(audit.run(content, name, page, asked))


@router.get("/audit/choices")
def audit_choices() -> dict:
    return {"place": [["none", "Leave out"], *rules_choices()["place"]]}


@router.post("/site")
@router.post("/site/export")
def site_tool(
    lat: float = Form(..., ge=-90, le=90), lon: float = Form(..., ge=-180, le=180),
    x: float = Form(0, ge=-600, le=600), y: float = Form(0, ge=-600, le=600),
    width: float = Form(20, ge=3, le=400), depth: float = Form(25, ge=3, le=400),
    turn: float | None = Form(None, ge=-360, le=360), floors: float = Form(2, ge=1, le=60),
    sheet: int = Form(1, ge=1, le=9),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    try:  # outside the lock: the free servers can take a while
        place = around.fetch(lat, lon)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    wish = analysis.Wish(x, y, width, depth, turn, floors)
    return answer(lambda: _pick(_kept(("site", lat, lon, tuple(place.late), repr(wish)),
                                      lambda: analysis.make(place, wish)), sheet, kind),
                  kind, title, date)


@router.post("/walk")
@router.post("/walk/export")
def walk_tool(
    lat: float = Form(..., ge=-90, le=90), lon: float = Form(..., ge=-180, le=180),
    x: float = Form(0, ge=-600, le=600), y: float = Form(0, ge=-600, le=600),
    width: float = Form(20, ge=3, le=400), depth: float = Form(25, ge=3, le=400),
    speed: float = Form(walk.SPEED, ge=20, le=120), services: str = Form("", max_length=4000),
    sheet: int = Form(1, ge=1, le=2), kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    try:  # outside the lock: the free servers can take a while
        place = around.fetch(lat, lon)
        wish = walk.Wish(x, y, width, depth, None, speed, walk.services(services))
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    return answer(lambda: _pick(_kept(("walk", lat, lon, repr(wish)),
                                      lambda: walk.make(place, wish)), sheet, kind),
                  kind, title, date)


@router.post("/green")
@router.post("/green/export")
def green_tool(
    lat: float = Form(..., ge=-90, le=90), lon: float = Form(..., ge=-180, le=180),
    reach: float = Form(600, ge=200, le=1000), within: float = Form(500, ge=100, le=1000),
    new: int = Form(3, ge=0, le=green.PICKS), people: float = Form(0, ge=0, le=1e6),
    room: float = Form(green.ROOM, ge=5, le=200), spots: str = Form("", max_length=2000),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    try:  # outside the lock: the free servers can take a while
        place = around.fetch(lat, lon)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    own = tuple((float(x), float(y)) for x, y in re.findall(
        r"(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)(?:;|$)", spots))[:20]
    wish = green.Wish(reach, within, new, people, room, own)
    return answer(lambda: _kept(("green", lat, lon, repr(wish)),
                                lambda: green.draw(green.solve(place, wish))), kind, title, date)


@router.post("/landuse")
@router.post("/landuse/export")
def landuse_tool(
    file: UploadFile | None = File(None), page: int = Form(1, ge=1, le=2000),
    survey_list: UploadFile | None = File(None, alias="list"),
    lat: float | None = Form(None, ge=-90, le=90), lon: float | None = Form(
        None, ge=-180, le=180),
    reach: float = Form(500, ge=100, le=1000), size: str = Form("metro"),
    each: bool = Form(False), paint: str = Form("", max_length=60000),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    if size not in uses.SIZES:
        raise HTTPException(422, "Choose from the lists.")
    if file is None and (lat is None or lon is None):
        raise HTTPException(422, "Search a place or open the plots.")
    try:  # outside the lock: the free servers can take a while
        place = around.fetch(lat, lon) if file is None else None
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    marks = tuple((float(x), float(y), use) for x, y, use in re.findall(
        r"(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?),([a-z]+)(?:;|$)", paint) if use in uses.USES)

    def make() -> Drawing:
        wish = landuse.Wish(reach, size, each, marks)
        rows = once(survey_list, landuse.listed) if survey_list else None
        ground = once(file, landuse.plots, page) if file else _kept(
            ("ground", lat, lon, len(place.buildings), reach, each),
            lambda: landuse.around_place(place, wish))
        return landuse.draw(ground, wish, rows)

    return answer(make, kind, title, date)


@router.post("/details")
@router.post("/details/export")
def details_tool(
    file: UploadFile | None = File(None), page: int = Form(0, ge=0, le=2000),
    room: str = Form("toilet"), width: float = Form(1.5, ge=0.8, le=12),
    depth: float = Form(2.4, ge=0.8, le=12), tall: float = Form(3.0, ge=2.4, le=6),
    tile: float = Form(2.1, ge=0, le=4), sunk: float = Form(0.3, ge=0, le=0.6),
    worktop: float = Form(0.8, ge=0.6, le=1.1), fresh: bool = Form(False),
    floors: int = Form(1, ge=1, le=60),
    use: str = Form("house"), sheet: int = Form(1, ge=1, le=500),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    if use not in details.RULES or room not in ("toilet", "kitchen", "stair"):
        raise HTTPException(422, "Choose from the lists.")

    def make() -> Drawing:
        wish = details.Wish(tall, tile=tile, sunk=sunk, worktop=worktop, fresh=fresh, use=use,
                            floors=floors)
        key, plan = _read(file, rooms.read, page) if file else ((room, width, depth), None)
        made = _kept(("details", key, repr(wish)), lambda: details.make(plan, wish) if plan
                     else details.one(room, width, depth, wish))
        return _pick(made, sheet, kind)

    return answer(make, kind, title, date)


@router.post("/vastu")
@router.post("/vastu/export")
def vastu_tool(
    file: UploadFile = File(...), page: int = Form(0, ge=0, le=2000),
    north: float = Form(0, ge=-360, le=360), own: str = Form("", max_length=2000),
    wet: bool = Form(False), sheet: int = Form(1, ge=1, le=100),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    def make() -> Drawing:
        source, plan = _read(file, rooms.read, page)
        wish = vastu.Wish(north, own, wet)
        return _pick(_kept(("vastu", source, repr(wish)),
                           lambda: vastu.make(plan, wish)), sheet, kind)

    return answer(make, kind, title, date)


@router.post("/water")
@router.post("/water/export")
def water_tool(
    homes: int = Form(0, ge=0, le=water.MOST), people: float = Form(5, ge=0.5, le=50),
    town: str = Form("large"), litres: float = Form(0, ge=0, le=1000),
    toilets: int = Form(1, ge=1, le=20), other: str = Form(""),
    count: int = Form(0, ge=0, le=water.MOST), another: str = Form(""),
    more: int = Form(0, ge=0, le=water.MOST), supply: str = Form("0-24", max_length=120),
    pumping: str = Form("6-10, 14-18", max_length=120), days: float = Form(1, ge=0, le=15),
    fire: float = Form(0, ge=0, le=5_000_000), reuse: bool = Form(False),
    sewage: float = Form(80, ge=1, le=100), depth_below: float = Form(2, ge=0.5, le=6),
    depth_above: float = Form(1.2, ge=0.3, le=5), sheet: int = Form(1, ge=1, le=2),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    others = [(k, n) for k, n in ((other, count), (another, more)) if k]
    wish = water.Wish(homes, people, town, litres, toilets, others, supply, pumping, days, fire,
                      reuse, sewage, depth_below, depth_above)
    return answer(lambda: _pick(water.make(wish), sheet, kind), kind, title, date)


@router.post("/street")
@router.post("/street/export")
def street_tool(
    wide: float = Form(30, ge=2, le=150), use: str = Form("homes"),
    lanes: int = Form(0, ge=0, le=4), cycle: str = Form("auto"), parking: str = Form("auto"),
    kind: str = Form(""), title: str = Form("", max_length=80),
    date: str = Form("", max_length=20),
):
    if use not in street.FOOT or {cycle, parking} - {"auto", "yes", "no"}:
        raise HTTPException(422, "Choose from the lists.")
    return answer(lambda: street.draw(street.Wish(wide, use, lanes, cycle, parking)), kind, title,
                  date)
