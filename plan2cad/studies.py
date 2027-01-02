"""Web addresses of the studies: people, swept paths, storm water, daylight, noise, sun, schedule.

Here words and files become the inputs of a method. The methods stand in their own packages.
"""

import datetime as dt
import hashlib
import json
import math
import re
import threading
from dataclasses import replace
from importlib import resources
from pathlib import PurePath

import shapely
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from shapely.geometry import LineString, Polygon, box

from .cost import book as rate_book
from .cost import infra, infra_sheet
from .energy import cooling, envelope
from .light import air, day
from .model import DrawingError
from .noise import road as noise
from .roads import accidents, corner, lines, signals, swept, town, transit
from .site import complete, demand, land, lists, rooms, street
from .site.api import _File, _kept, _pick, _read, answer, once
from .site.drawing import Drawing
from .structure import design as frames
from .structure import layout as framing
from .structure import sheet as frame_sheets
from .sun import solar
from .urban import needs, people, region, spread
from .water import storm
from .works import cash, schedule

router = APIRouter(prefix="/api")
PLACES = json.loads(resources.files("plan2cad.sun").joinpath("places.json").read_text("utf-8"))
_WORDS = {"title": Form("", max_length=80), "date": Form("", max_length=20)}


def _flat(*made: Drawing) -> list[Drawing]:
    """A drawing and its further sheets, one after the other."""
    return [d for m in made for d in (m, *m.pages)]


# -- people -- #

@router.post("/people")
@router.post("/people/export")
def people_tool(
    file: UploadFile | None = File(None), counts: str = Form("", max_length=4000),
    area: float = Form(10, gt=0, le=1e5), net: float = Form(60, gt=0, le=100),
    years: str = Form("2031, 2041", max_length=200), today: int = Form(0, ge=0, le=9999),
    family: float = Form(0, ge=0, le=20), homes: int = Form(0, ge=0, le=10**9),
    most: float = Form(0, ge=0, le=1e12), wards: str = Form("", max_length=20000),
    method: str = Form("auto"), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    def make() -> Drawing:
        rows = once(file, people.read) if file else [
            (_whole(y, "the census year"), _whole(p, "the people")) for y, p in
            lists.typed(counts, ("Census year", "People"), 2, 20)]
        parts = [people.Ward(name, _whole(p, "the people"), a * 1e4, a * 1e4 * net / 100)
                 for name, p, a in lists.typed(wards, ("=Name", "People", "Hectares"), 1, 500)
                 ] if wards.strip() else []
        square = area * 1e6
        if parts:
            square = sum(w.area_m2 for w in parts)
            if sum(w.people for w in parts) != rows[-1][1]:
                raise DrawingError(f"The wards have {sum(w.people for w in parts):,} people "
                                   f"together, the last census has {rows[-1][1]:,}. They must be "
                                   "the same.")
        ahead = [int(y) for y in re.findall(r"\d{4}", years)]
        found = people.forecast(
            rows, square, ahead, net_m2=None if parts else square * net / 100, wards=parts,
            today=today or None, household_size=family or None,
            occupied_homes=homes or None if family else None,
            saturation=round(most) or None, method=method)
        out = people.draw(found)
        last = max(found.ranges)
        out.more["facts"] = {"people.forecast": round(found.curves[found.method].values[last]),
                             "people.year": last}
        return out

    return answer(make, kind, title, date)


@router.get("/people/choices")
def people_choices() -> dict:
    plain = {k: n for k, n in people._NAMES.items() if k not in ("ratio", "cohort")}
    return {"method": [["auto", "The best on past counts"], *plain.items()]}


@router.post("/growth")
@router.post("/growth/export")
def growth_tool(
    lat: float = Form(..., ge=-55, le=66), lon: float = Form(..., ge=-179, le=179),
    reach: float = Form(10, ge=2, le=15), until: int = Form(2035, ge=2021, le=spread.LAST),
    way: str = Form("before"), land: float = Form(0, ge=0, le=1e5),
    more: float = Form(0, ge=0, le=1e8), density: float = Form(150, ge=1, le=5000),
    share: float = Form(20, ge=1, le=90), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    def wish() -> spread.Wish:
        if way not in ("before", "land", "people"):
            raise DrawingError("Choose how much is built: as before, by land or by people.")
        if way == "land" and not land:
            raise DrawingError("Type the new built land of a year in hectares.")
        if way == "people" and not more:
            raise DrawingError("Type how many more people will live here.")
        return spread.Wish(round(reach * 10) * 100.0, until, land if way == "land" else None,
                           more if way == "people" else None, density, share / 100)

    try:  # outside the lock: the free servers can take a while
        own = wish()
        place = spread.town(lat, lon, own.reach, own.share)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    return answer(lambda: _kept(("growth", lat, lon, repr(own)), lambda: spread.draw(
        place, spread.solve(place, own), own)), kind, title, date)


_TOWN = threading.Lock()


@router.post("/demand")
@router.post("/demand/export")
def demand_tool(
    counts: UploadFile | None = File(None),
    lat: float = Form(..., ge=-55, le=66), lon: float = Form(..., ge=-179, le=179),
    reach: float = Form(3, ge=2, le=7), year: int = Form(2027, ge=2020, le=2045),
    growth: float = Form(1.5, ge=-5, le=10), speed: float = Form(0, ge=0, le=60),
    people: float = Form(0, ge=0, le=5e7), peak: float = Form(9, ge=5, le=20),
    spots: str = Form("", max_length=2000), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    content = counts.file.read(200_001) if counts else b""
    try:  # outside the lock: the free servers can take a while
        if len(content) > 200_000:
            raise DrawingError("The list of counts is too long.")
        edits = []
        for part in filter(None, spots.split(";")):
            x, y, what = part.split(",")
            edits.append((float(x), float(y), what))
            if len(edits) > 20 or not max(abs(edits[-1][0]), abs(edits[-1][1])) < 1e5:
                raise DrawingError("Change up to 20 roads on this map.")
        wish = town.Wish(round(reach * 10) * 100.0, year, growth, people, speed,
                         peak=peak / 100, counts=town.counts(content, lat, lon) if content else ())
        key = ("demand", lat, lon, repr(wish))
        with _TOWN:  # minutes of work, in which the other tools go on
            base = _kept(key, lambda: town.solve(region.survey(lat, lon, 2 * wish.reach), wish))
            made = _kept((*key, spots), lambda: town.altered(base, tuple(edits)))
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "The changed roads could not be read.") from exc
    return answer(lambda: town.draw(made), kind, title, date)


@router.post("/transit")
@router.post("/transit/export")
def transit_tool(
    file: UploadFile | None = File(None),
    lat: float = Form(..., ge=-55, le=66), lon: float = Form(..., ge=-179, le=179),
    reach: float = Form(5, ge=2, le=10), start: str = Form("08:00", max_length=5),
    end: str = Form("09:00", max_length=5), day: str = Form("", max_length=10),
    spot: str = Form("0,0", max_length=40), fresh: str = Form("", max_length=4000),
    fresh_gap: float = Form(10, ge=2, le=120), fresh_kind: str = Form("bus"),
    gap: float = Form(15, ge=2, le=120), speed: float = Form(15, ge=5, le=60),
    walk: float = Form(800, ge=200, le=2000), room: int = Form(60, ge=5, le=400),
    train: int = Form(800, ge=50, le=5000), year: int = Form(2027, ge=2020, le=2045),
    growth: float = Form(1.5, ge=-5, le=10), people: float = Form(0, ge=0, le=5e7),
    counted: float = Form(0, ge=0, le=5e6),
    sheet: int = Form(1, ge=1, le=2), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    try:
        at, *new = [[tuple(map(float, p.split(","))) for p in part.split(";") if p]
                    for part in (spot, *fresh.split("|"))]
        new = tuple(tuple(v) for v in new if v)
        places = [*at, *(p for v in new for p in v)]
        if len(at) != 1 or any(len(p) != 2 or not max(map(abs, p)) <= 1000 * reach
                               for p in places):
            raise ValueError
        when = dt.date.fromisoformat(day) if day else None
    except ValueError as exc:
        raise HTTPException(422, "The places on the map or the date could not be read.") from exc
    if len(new) > 8 or len(places) > 160 or fresh_kind not in ("bus", "metro"):
        raise HTTPException(422, "Draw up to 8 new bus or metro lines with 160 stops.")
    new = tuple(v for v in new if len(v) > 1)  # the first click of a line changes nothing yet
    content = file.file.read(transit.MAX_BYTES + 1) if file else b""
    try:
        wish = lines.Wish(1000 * reach, start, end, at[0], walk, gap, speed, room, train, new,
                          fresh_gap, fresh_kind, year, growth, people, counted)
        survey = region.survey(lat, lon, wish.reach)
        key = ("transit", lat, lon, repr(wish), day, hashlib.sha256(content).hexdigest())
        with _TOWN:
            made = _kept(key, lambda: lines.solve(
                survey, wish, None if content else lines.fetch(lat, lon, wish.reach), content,
                when))
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc

    def draw():
        first = lines.draw(made)
        return _pick(_flat(first), sheet, kind)

    return answer(draw, kind, title, date)


def _whole(value: float, name: str) -> int:
    if value != int(value):
        raise DrawingError(f"Type a whole number for {name}.")
    return int(value)


# -- what the people need -- #

def _ha(value: float) -> float:
    return round(value, 2)


@router.get("/needs/choices")
def needs_choices() -> dict:
    return {"town": [[k, f"{name}, {litres} litres"] for k, (name, litres) in needs.WATER.items()],
            "group": [["all", "All kinds"], *([g, g] for g in needs.GROUPS)]}


@router.post("/needs")
@router.post("/needs/export")
def needs_tool(
    number: float = Form(150_000, alias="people", ge=1, le=needs.MOST),
    today: float = Form(0, ge=0, le=needs.MOST), area: float = Form(0, ge=0, le=1e7),
    have: str = Form("", max_length=6000), own: str = Form("", max_length=6000),
    group: str = Form("all"), started: float = Form(50, ge=0, le=100),
    spare: float = Form(0, ge=0, le=100), town: str = Form("town"),
    lost: float = Form(needs.LOST, ge=0, le=60), sewage: float = Form(needs.SEWAGE, ge=0, le=100),
    each: float = Form(needs.UNITS, ge=0, le=20_000), kind: str = Form(""),
    title: str = _WORDS["title"], date: str = _WORDS["date"],
):
    if group not in ("all", *needs.GROUPS) or town not in needs.WATER:
        raise HTTPException(422, "Choose from the lists.")

    def make() -> Drawing:
        norms = needs.change(lists.typed(own, ("=Name", "People", "Hectares"), 1, 80)
                             ) if own.strip() else needs.NORMS
        stand: dict[str, int] = {}
        for name, n in lists.typed(have, ("=Name", "Number"), 1, 120) if have.strip() else []:
            if name in stand:
                raise DrawingError(f"“{name}” stands twice in what is there.")
            stand[name] = _whole(n, name)
        found = needs.solve(
            number, today=today or None, area=area or None, have=stand, norms=norms,
            groups=None if group == "all" else [group], started=started / 100, spare=spare,
            town=town, lost=lost, sewage=sewage, each=each)
        out = needs.draw(found)
        s = found.services
        out.more["facts"] = {"town.water": _ha(s.made), "town.sewage": _ha(s.sewage),
                             "town.waste": _ha(s.waste[1]), "town.beds": math.ceil(s.beds)}
        if group == "all":
            out.more["facts"]["town.services"] = _ha(found.land()[1])
        return out

    return answer(make, kind, title, date)


# -- parking of several uses together -- #

def _uses(text: str) -> list[demand.Use]:
    """Lines of name, floor and, for a use without a rate of its own, spaces for 100 sq m."""
    out = []
    for line in filter(None, (t.strip() for t in re.split(r"[\n;]", text))):
        try:
            (name, floor, rate), = lists.typed(line, ("=Name", "Floor", "Spaces for 100 sq m"))
        except DrawingError:
            (name, floor), = lists.typed(line, ("=Name", "Floor"))
            rate = demand.rate(name)
        out.append(demand.Use(" ".join(name.split()), floor, rate))
    return out


@router.get("/spaces/choices")
def spaces_choices() -> dict:
    return {"where": [[k, name] for k, (name, _) in demand.SPACES.items()]}


@router.post("/spaces")
@router.post("/spaces/export")
def spaces_tool(
    uses: str = Form("", max_length=4000), hours: str = Form("", max_length=8000),
    weekend: str = Form("", max_length=8000), free: float = Form(10, ge=0, le=50),
    bikes: float = Form(0, ge=0, le=100), where: str = Form("open"),
    there: int = Form(-1, ge=-1, le=10**6), kind: str = Form(""),
    title: str = _WORDS["title"], date: str = _WORDS["date"],
):
    if where not in demand.SPACES:
        raise HTTPException(422, "Choose from the lists.")

    def times(text: str) -> list[demand.Hours]:
        columns = ("=Name", "From hour", "To hour", "Filled, %")
        return [demand.Hours(*v) for v in lists.typed(text, columns)] if text.strip() else []

    def make() -> Drawing:
        found = demand.solve(_uses(uses), times(hours), times(weekend), free=free, bikes=bikes,
                             where=where, there=None if there < 0 else there)
        return demand.draw(found)

    return answer(make, kind, title, date)


# -- is a set of drawings complete -- #

def _sheets(content: bytes, name: str) -> list[complete.Sheet]:
    return complete.read([(content, name)])


@router.post("/complete")
@router.post("/complete/export")
def complete_tool(
    files: list[UploadFile] = File(...), hectares: float = Form(0, ge=0, le=10_000),
    kind: str = Form(""), title: str = _WORDS["title"], date: str = _WORDS["date"],
):
    if len(files) > 12:
        raise HTTPException(422, "Give up to 12 files.")

    def make() -> Drawing:
        sheets = [s for f in files for s in once(f, _sheets)]
        return complete.draw(complete.check(sheets, hectares))

    return answer(make, kind, title, date)


# -- wind through the rooms -- #

@router.get("/air/choices")
def air_choices() -> dict:
    return {"terrain": [[k, v[0]] for k, v in air.TERRAIN.items()],
            "around": [[k, v[0]] for k, v in air.AROUND.items()],
            "main": [[k, v.capitalize()] for k, v in air.FULL.items()]}


@router.post("/air")
@router.post("/air/export")
def air_tool(
    file: UploadFile | None = File(None), page: int = Form(0, ge=0, le=2000),
    width: float = Form(3.6, ge=1, le=60), depth: float = Form(4.5, ge=1, le=60),
    front: float = Form(1.8, gt=0, le=300), back: float = Form(0, ge=0, le=300),
    tall: float = Form(3, ge=2, le=12), opens: float = Form(50, ge=5, le=100),
    doors: bool = Form(True), north: float = Form(0, ge=-360, le=360), main: str = Form("SW"),
    met: float = Form(2, ge=0.1, le=30), height: float = Form(4.5, ge=0.5, le=30),
    terrain: str = Form("city"), around: str = Form("some"), kind: str = Form(""),
    title: str = _WORDS["title"], date: str = _WORDS["date"],
):
    if terrain not in air.TERRAIN or around not in air.AROUND or main not in air.WINDS:
        raise HTTPException(422, "Choose from the lists.")
    set_ = {"met": met, "main": main, "height": height, "terrain": terrain, "around": around}

    def make() -> Drawing:
        if not file:
            room = air.one_room(width, depth, tall, front * opens / 100, back * opens / 100)
            return air.draw(air.solve(*room, north=north, **set_), size=(width, depth))
        plan = once(file, rooms.read, page)
        spaces, holes, size, notes = air.of_plan(plan, tall, opens / 100, doors)
        # North is typed for the drawing as it was opened; the plan was turned upright.
        turned = north + math.degrees(math.atan2(plan.turn[1], plan.turn[0]))
        out = air.draw(air.solve(spaces, holes, size, north=turned, **set_), plan)
        out.notes[:0] = [*notes, "Heights of windows are the usual ones, not read from the plan.",
                         *plan.notes[:3]]
        return out

    return answer(make, kind, title, date)


# -- swept paths -- #

def _vehicle(which: str, length: float, width: float, base: float, front: float, track: float,
             lock: float, radius: float) -> swept.Vehicle:
    if which != "own":
        known = swept.presets()
        if which not in known:
            raise HTTPException(422, "Choose a vehicle from the list.")
        return known[which]
    unit = swept.Unit(length, width, front, base, -min(front, length - base - front), track,
                      None if radius else lock, radius or None)
    return swept.Vehicle((unit,), "Own vehicle")


@router.post("/swept")
@router.post("/swept/export")
def swept_tool(
    file: UploadFile | None = File(None), vehicle: str = Form("fire"),
    length: float = Form(8.5, ge=1, le=30), width: float = Form(2.5, ge=0.5, le=5),
    base: float = Form(4.5, ge=0.5, le=20), front: float = Form(1.5, ge=0, le=6),
    track: float = Form(2.0, ge=0.3, le=4), lock: float = Form(40, ge=5, le=70),
    radius: float = Form(0, ge=0, le=100), clear: float = Form(0.3, ge=0, le=5),
    wide_in: float = Form(9, ge=2, le=60), wide_out: float = Form(9, ge=2, le=60),
    angle: float = Form(90, ge=20, le=135), side: str = Form("left"),
    kerb: float = Form(3, ge=0, le=30), crossing: bool = Form(False), whole: bool = Form(False),
    ease: float = Form(4, ge=0.5, le=30), layer: str = Form("path", max_length=60),
    axle: str = Form("front"), back: bool = Form(False), kind: str = Form(""),
    title: str = _WORDS["title"], date: str = _WORDS["date"],
):
    if side not in ("left", "right") or axle not in ("front", "rear"):
        raise HTTPException(422, "Choose from the lists.")

    def on_corner() -> Drawing:
        it = _vehicle(vehicle, length, width, base, front, track, lock, radius)
        wish = corner.Corner(wide_in, wide_out, angle if side == "left" else -angle, kerb,
                             crossing, whole)
        found = corner.solve(it, wish, clear, ease)
        out = swept.draw(found.sweep, found.blocks, clear)
        ok = found.gap >= clear
        out.checks.insert(0, {"ok": ok, "text": f"The {it.name} gets round with "
                              f"{found.gap:.2f} m to the kerb" if ok else
                              f"The {it.name} passes the kerb by {-found.gap:.2f} m"
                              if found.gap < 0 else f"Only {found.gap:.2f} m is left to the kerb",
                              "why": f"Best of {found.tried} lines, {clear:g} m wished"})
        need = found.kerb_needed
        out.checks.insert(1, {"ok": None if need is None else need <= kerb, "text":
                              "No kerb radius up to 25 m makes it fit. Widen the street" if
                              need is None else f"Needs a kerb radius of {need:g} m",
                              "why": f"The corner has {kerb:g} m"})
        out.notes.insert(0, "The rear axle goes straight, turns the wheel over "
                         f"{ease:g} m, holds it and turns it back. The driver is taken to follow "
                         "the best line found, so leave room beyond this for a real one.")
        return out

    def on_drawing() -> Drawing:
        it = _vehicle(vehicle, length, width, base, front, track, lock, radius)
        closed, lines, notes = once(file, lists.drawn)
        mine = [g for k, g in lines if layer.lower() in k.lower()] if layer.strip() else []
        if not mine:
            names = sorted({k for k, _ in lines})[:12]
            raise DrawingError(f"No open line lies on a layer with “{layer}” in its name. Draw "
                               "the way of the vehicle as one line and type its layer. Layers "
                               f"with lines here: {', '.join(names) or 'none'}.")
        way = max(mine, key=lambda g: g.length)
        near = way.buffer(sum(u.length for u in it.units) + 5)
        things = {}
        for k, g in (*closed, *lines):
            if layer.lower() in k.lower() or not g.intersects(near):
                continue
            if isinstance(g, Polygon) and g.contains(way.interpolate(0)):
                g = LineString(g.exterior.coords)  # a boundary round the vehicle
            things[f"{k} {len(things) + 1}"] = g
            if len(things) > 3000:
                raise DrawingError("Too much lies near the way. Leave only kerbs, walls and "
                                   "columns in the drawing.")
        run = swept.drive(it, list(way.coords), reference=axle, reverse=back,
                          step=max(0.12, way.length / 2000))
        out = swept.draw(run, things, clear)
        out.notes = notes + out.notes
        return out

    return answer(on_drawing if file else on_corner, kind, title, date)


# -- storm water -- #

_PLACE = {"name": r"place|name|manhole|pit|node", "x": r"x$|east", "y": r"y$|north",
          "ground": r"ground|level|gl", "invert": r"invert|bed|il", "area": r"area",
          "coefficient": r"coeff|c$|runoff", "minutes": r"minut|tc|inlet"}
_DRAIN = {"start": r"from|start|up", "end": r"to$|end|down", "fall": r"fall|slope|1 in"}
PIPES = (0.15, 0.2, 0.25, 0.3, 0.4, 0.45, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0)


def network(content: bytes, name: str) -> tuple[list[dict], list[dict]]:
    """Places and drains out of an Excel file with two lists."""
    places = drains = None
    for cells in lists.sheets(content, name).values():
        drains = drains or lists.rows(cells, _DRAIN, ("start", "end", "fall"))
        places = places or lists.rows(cells, _PLACE, ("name", "x", "y", "ground"))
    if not places or not drains:
        raise DrawingError("The file needs two sheets: one with Place, X, Y, Ground, Area, "
                           "Coefficient, Minutes and Invert, one with From, To and Fall (the "
                           "80 of 1 in 80).")
    return places, drains


def _net(file, rain, years: float, rough: float, slow: float, fast: float, cover: float,
         tc: float) -> storm.Network:
    places, drains = once(file, network)
    nodes = []
    for p in places:
        n, who = lists.number, p["name"]
        area = n(p.get("area") or 0, f"the area at {who}")
        surfaces = [storm.Surface(who, area, n(p.get("coefficient") or 0,
                                               f"the runoff coefficient at {who}"))] if area else []
        nodes.append(storm.Node(
            who, n(p["x"], f"X of {who}"), n(p["y"], f"Y of {who}"),
            n(p["ground"], f"the ground level at {who}"),
            n(p["invert"], f"the invert at {who}") if p.get("invert") else None, surfaces,
            (n(p["minutes"], f"the minutes at {who}") if p.get("minutes") else tc)
            if surfaces else None))
    pipes = [storm.Section("circular", d) for d in PIPES]
    links = []
    for d in drains:
        fall = lists.number(d["fall"], f"the fall from {d['start']} to {d['end']}")
        if fall <= 0:
            raise DrawingError(f"The fall from {d['start']} to {d['end']} must be above 0.")
        links.append(storm.Drain(d["start"], d["end"], 1 / fall if fall >= 1 else fall, rough,
                                 pipes))
    return storm.design(nodes, links, rain, years, storm.Limits(slow, fast, cover, 1e-5, 0))


@router.post("/storm")
@router.post("/storm/export")
def storm_tool(
    file: UploadFile | None = File(None), roof: float = Form(600, ge=0, le=1e8),
    paved: float = Form(500, ge=0, le=1e8), loose: float = Form(0, ge=0, le=1e8),
    green: float = Form(900, ge=0, le=1e8), c_roof: float = Form(0.9, gt=0, le=1),
    c_paved: float = Form(0.8, gt=0, le=1), c_loose: float = Form(0.5, gt=0, le=1),
    c_green: float = Form(0.25, gt=0, le=1), c_before: float = Form(0.3, gt=0, le=1),
    rain: str = Form("daily"), mm: float = Form(150, gt=0, le=2000),
    a: float = Form(1000, gt=0, le=1e6), m: float = Form(0.2, ge=0, le=2),
    b: float = Form(10, ge=0, le=500), n: float = Form(0.8, gt=0, le=3),
    years: float = Form(5, ge=1, le=1000), tc: float = Form(10, ge=5, le=600),
    tc_before: float = Form(15, ge=5, le=600), allowed: str = Form("", max_length=20),
    deep: float = Form(1.5, ge=0.2, le=10), soil: float = Form(25, gt=0, le=5000),
    pit_wide: float = Form(2, gt=0, le=100), pit_deep: float = Form(3, gt=0, le=30),
    voids: float = Form(40, gt=0, le=100), hours: float = Form(48, gt=0, le=1000),
    rough: float = Form(0.013, ge=0.005, le=0.1), slow: float = Form(0.6, gt=0, le=5),
    fast: float = Form(3, gt=0, le=20), cover: float = Form(0.9, ge=0, le=10),
    sheet: int = Form(1, ge=1, le=40), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    if rain not in ("daily", "idf"):
        raise HTTPException(422, "Choose how the rain is given.")

    def make() -> list[Drawing]:
        fall = storm.Daily(mm, years) if rain == "daily" else storm.IDF(a, m, b, n)
        out = []
        if file:
            net = _net(file, fall, years, rough, slow, fast, cover, tc)
            heads = {r.drain.start for r in net.reaches} - {r.drain.end for r in net.reaches}
            out = [storm.plan(net)]
            for head in sorted(heads)[:20]:
                out.append(replace(storm.long_section(net, head), name=f"Long section from {head}"))
        after = [storm.Surface(k, area, c) for k, area, c in (
            ("Roofs", roof, c_roof), ("Paving", paved, c_paved), ("Loose stone", loose, c_loose),
            ("Green", green, c_green)) if area]
        if not after:
            if out:
                return out
            raise DrawingError("Type the area of the roofs, the paving or the green.")
        whole = sum(s.area for s in after)
        change = storm.compare([storm.Surface("Before", whole, c_before)], after, fall, years,
                               tc_before, tc)
        limit = lists.number(allowed, "the flow that may leave") / 1000 if allowed.strip() \
            else change.before.peak
        storms = [t for t in (5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 360, 540, 720, 1080,
                              1440) if rain == "idf" or t <= 1440]
        tank = storm.storage(after, fall, years, tc, storms, limit, step_seconds=20,
                             **({"depth": deep, "cd": 0.6} if limit > 0 else {}))
        d = storm.hydrograph(change, tank)
        d.name = "Rain that runs off"
        if tank.volume > 0:
            d.check(None, f"Hold back {tank.volume:,.0f} m³", f"So that not more than "
                    f"{limit * 1000:,.1f} litres a second leave, as " + (
                        "typed" if allowed.strip() else "before building"))
            pit = storm.recharge(tank.volume, pit_wide, pit_deep, voids / 100, soil, hours)
            d.table("If all of it soaks away", None, [
                ["Trench", f"{pit.length:,.1f} x {pit_wide:g} x {pit_deep:g} m"],
                ["Digging", f"{pit.volume:,.0f} m³"], ["Empty after", f"{pit.drain_hours:,.0f} h"],
                ["Soil takes in, as typed", f"{soil:g} mm/h"]])
        d.notes += ["The shares that run off, the times to the drain and what the soil takes in "
                    "are assumptions. Change them, and measure the soil on the site.",
                    "The hole of the tank is worked out with a flow coefficient of 0.6, the usual "
                    "one for a sharp round hole."]
        d.more["facts"] = {"storm.peak": round(change.after.peak * 1000, 1),
                           "storm.tank": round(tank.volume, 1)}
        return [d, *out]

    key = ("storm", hash(file.file.read()) if file else 0, roof, paved, loose, green, c_roof,
           c_paved, c_loose, c_green, c_before, rain, mm, a, m, b, n, years, tc, tc_before,
           allowed, deep, soil, pit_wide, pit_deep, voids, hours, rough, slow, fast, cover)
    if file:
        file.file.seek(0)
    return answer(lambda: _pick(_kept(key, make), sheet, kind), kind, title, date)


# -- daylight -- #

@router.post("/daylight")
@router.post("/daylight/export")
def daylight_tool(
    file: UploadFile | None = File(None), page: int = Form(0, ge=0, le=2000),
    width: float = Form(4, ge=1, le=60), depth: float = Form(5, ge=1, le=60),
    tall: float = Form(3, ge=2, le=12), windows: int = Form(1, ge=1, le=12),
    wide: float = Form(1.8, ge=0.2, le=30), sill: float = Form(0.9, ge=0, le=8),
    head: float = Form(2.1, ge=0.3, le=12), chajja: float = Form(0.6, ge=0, le=6),
    away: float = Form(9, ge=0, le=500), block: float = Form(0, ge=0, le=500),
    plane: float = Form(0.8, ge=0, le=3), target: float = Form(2, ge=0, le=50),
    lux: float = Form(8000, ge=100, le=100000), glass: float = Form(75, ge=1, le=100),
    sheet: int = Form(1, ge=1, le=200), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    if head <= sill or head > tall:
        raise HTTPException(422, "The top of the window must be above its sill and below the "
                            "ceiling.")
    pane = day.Glass(transmission=glass / 100)

    def one(name: str, shape, holes, notes: list[str]) -> Drawing:
        # Blocks and sunshades stand before the wall of the windows.
        shades = [day.Shade(w.side, w.a, w.b, chajja, w.head) for w in holes] if chajja else []
        boxes = [day.Box(-60, -away - 12, shape.bounds[2] + 60, -away, block)] \
            if block and not file else []
        found = day.solve(day.Wish(shape, tall, plane, target, lux, holes, shades, boxes,
                                   plan_glass=pane, step=0.5 if shape.area < 150 else 1.0))
        out = day.draw(found)
        out.name = name
        out.notes += notes
        out.more["facts"] = {"daylight.average": round(found.average, 2)}
        return out

    def typed() -> Drawing:
        if windows * wide > width - 0.1 * (windows + 1):
            raise DrawingError(f"{windows} windows of {wide:g} m do not fit in a wall of "
                               f"{width:g} m.")
        gap = (width - windows * wide) / (windows + 1)
        holes = [day.Window(0, gap + i * (gap + wide), gap + i * (gap + wide) + wide, sill, head,
                            pane) for i in range(windows)]
        return one("Room", box(0, 0, width, depth), holes, [])

    def on_plan() -> Drawing:
        source, plan = _read(file, rooms.read, page)
        lit = [r for r in plan.rooms if any(o.kind == "window" for o in r.openings)]
        if not lit:
            raise DrawingError("No room with a window was found in this plan.")
        names = [f"{i}. {r.name or 'Room'}" for i, r in enumerate(lit, 1)]
        notes = ["Heights of the windows are typed for all of them, not read from the plan.",
                 "Windows to a shaft, a balcony or a neighbour get less light than shown: only a "
                 "sunshade over each window is counted here.", *plan.notes[:3]]

        def draw(i: int) -> Drawing:
            r = lit[i]
            scene = day._scene(day.Wish(r, max(tall, 2.2), plane, target, lux, plan_glass=pane))
            holes = [replace(w, sill=sill, head=head) for w in scene.windows]
            return one(names[i], scene.shape, holes, notes)

        wish = (tall, wide, sill, head, chajja, plane, target, lux, glass)
        if not kind:
            at = min(sheet, len(lit)) - 1
            out = _kept(("light", source, at, wish), lambda: draw(at))
            return replace(out, more=out.more | {"sheets": names, "sheet": at + 1})
        made, left = [], []
        for i in range(min(len(lit), 40)):
            try:
                made.append(draw(i))
            except DrawingError as exc:
                left.append(f"{names[i]} is left out: {exc}")
        if not made:
            raise DrawingError(left[0])
        made[0].notes += left
        return replace(made[0], pages=made[1:])

    return answer(on_plan if file else typed, kind, title, date)


# -- heat through walls and windows -- #

@router.get("/energy/choices")
def energy_choices() -> dict:
    return {"place": [*([t, t] for t in sorted(envelope.TOWNS)),
                      *([k, "Elsewhere: " + v[0].lower()] for k, v in envelope.CLIMATES.items())],
            "wall": [*([k, v[0]] for k, v in envelope.WALLS.items()), ["own", "Type the U value"]],
            "roof": [*([k, v[0]] for k, v in envelope.ROOFS.items()), ["own", "Type the U value"]]}


@router.post("/energy")
@router.post("/energy/export")
def energy_tool(
    file: UploadFile | None = File(None), page: int = Form(0, ge=0, le=2000),
    place: str = Form("Ahmedabad"), lat: float = Form(23, ge=0, le=40),
    wall: str = Form("brick230"), u_wall: float = Form(2, ge=0.05, le=10),
    roof: str = Form("lime"), u_roof: float = Form(1.2, ge=0.05, le=10),
    shgc: float = Form(0.8, ge=0.01, le=1), u_glass: float = Form(5.8, ge=0.2, le=10),
    light: float = Form(85, ge=1, le=100), u_door: float = Form(2.4, ge=0.05, le=10),
    north: float = Form(0, ge=-360, le=360), floors: int = Form(1, ge=1, le=100),
    tall: float = Form(3, ge=2, le=8), sill: float = Form(0.9, ge=0, le=5),
    head: float = Form(2.1, ge=0.3, le=8), chajja: float = Form(0.6, ge=0, le=5),
    opens: str = Form("sliding2"), doors: str = Form("auto"),
    width: float = Form(15, ge=2, le=500), depth: float = Form(10, ge=2, le=500),
    front: float = Form(20, ge=0, le=95), right: float = Form(10, ge=0, le=95),
    back: float = Form(20, ge=0, le=95), left: float = Form(10, ge=0, le=95),
    kind: str = Form(""), title: str = _WORDS["title"], date: str = _WORDS["date"],
):
    if place not in envelope.TOWNS and place not in envelope.CLIMATES \
            or wall not in (*envelope.WALLS, "own") or roof not in (*envelope.ROOFS, "own"):
        raise HTTPException(422, "Choose from the lists.")
    climate, far = envelope.TOWNS.get(place, (place, lat >= 23.5))

    def make() -> Drawing:
        cold = climate == envelope.COLD
        wish = envelope.Wish(
            climate, far, u_wall if wall == "own" else envelope.u_value(envelope.WALLS[wall][1]),
            u_roof if roof == "own" else envelope.u_value(envelope.ROOFS[roof][1], True, cold),
            u_door, envelope.Glass(shgc, u_glass, light / 100))
        set_ = envelope.Build(north, floors, tall, 0.15, sill, head, chajja, opens, doors)
        plan, notes = None, []
        if file:
            source, plan = _read(file, rooms.read, page)
            # North is typed for the drawing as it was opened; the plan was turned upright.
            turned = north + math.degrees(math.atan2(plan.turn[1], plan.turn[0]))
            set_ = replace(set_, north=(turned + 180) % 360 - 180)
            shell = _kept(("energy", source, repr(set_)), lambda: envelope.of_plan(plan, set_))
            notes = plan.notes[:3]
        else:
            shell = envelope.of_block(width, depth, (front / 100, right / 100, back / 100,
                                                     left / 100), set_)
        found = envelope.solve(shell.walls, shell.holes, wish, shell.carpet)
        names = [known[k][0] if k != "own" else "" for known, k in (
            (envelope.WALLS, wall), (envelope.ROOFS, roof))]
        return envelope.draw(found, shell, set_, plan, *names, notes)

    return answer(make, kind, title, date)


# -- cooling -- #

@router.get("/cooling/choices")
def cooling_choices() -> dict:
    return {"city": [[c, c] for c in cooling.CITIES],
            "wall": [[k, v[0]] for k, v in envelope.WALLS.items()],
            "roof": [*([k, v[0]] for k, v in envelope.ROOFS.items()),
                     ["none", "Another floor is above"]]}


@router.post("/cooling")
@router.post("/cooling/export")
def cooling_tool(
    file: UploadFile | None = File(None), page: int = Form(0, ge=0, le=2000),
    city: str = Form("Ahmedabad"), names: str = Form("", max_length=1000),
    use: str = Form("Bedroom"), width: float = Form(3.5, ge=1.5, le=100),
    depth: float = Form(4, ge=1.5, le=100), outer: int = Form(2, ge=1, le=4),
    glass: float = Form(20, ge=0, le=95), wall: str = Form("brick230"), roof: str = Form("lime"),
    shgc: float = Form(0.8, ge=0.01, le=1), u_glass: float = Form(5.8, ge=0.5, le=6.5),
    chajja: float = Form(0.6, ge=0, le=5), north: float = Form(0, ge=-360, le=360),
    inside: float = Form(25, ge=18, le=30), damp: float = Form(55, ge=30, le=70),
    hours: str = Form("used"), spare: float = Form(10, ge=0, le=100),
    people: float = Form(0, ge=0, le=500), leak: float = Form(0.5, ge=0, le=20),
    swing: float = Form(0, ge=0, le=25), tall: float = Form(3, ge=2.4, le=8),
    sill: float = Form(0.9, ge=0, le=5), head: float = Form(2.1, ge=0.3, le=8),
    sheet: int = Form(1, ge=1, le=2), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    if city not in cooling.CITIES or wall not in envelope.WALLS \
            or roof not in (*envelope.ROOFS, "none") or hours not in ("used", "all") \
            or use not in ("Bedroom", "Living room", "Office"):
        raise HTTPException(422, "Choose from the lists.")

    def make() -> Drawing:
        wish = cooling.Wish(
            city, north, wall, "lime" if roof == "none" else roof, roof != "none", shgc, u_glass,
            tall, 0.15, sill, head, chajja, inside, damp, leak, swing, people, hours, spare,
            tuple(n.strip() for n in re.split(r"[,;\n]", names) if n.strip()))
        if file:
            source, plan = _read(file, rooms.read, page)
            # North is typed for the drawing as it was opened; the plan was turned upright.
            turned = north + math.degrees(math.atan2(plan.turn[1], plan.turn[0]))
            wish = replace(wish, north=(turned + 180) % 360 - 180)
            made = _kept(("cooling", source, repr(wish)), lambda: cooling.on_plan(plan, wish))
        else:
            made = cooling.one(use, width, depth, outer, glass / 100, wish)
        return _pick(made, sheet, kind)

    return answer(make, kind, title, date)


# -- structure -- #

def _bays(text: str, name: str) -> list:
    try:
        out = [float(v) for v in re.split(r"[,;\s]+", text.strip()) if v]
    except ValueError as exc:
        raise HTTPException(422, f"{name}: type numbers in metres, like 4, 4.5, 3.") from exc
    if not 1 <= len(out) <= 12 or not all(1.5 <= v <= 9 for v in out):
        raise HTTPException(422, f"{name}: 1 to 12 spans of 1.5 to 9 m.")
    return out


@router.post("/structure")
@router.post("/structure/export")
def structure_tool(
    file: UploadFile | None = File(None), page: int = Form(0, ge=0, le=2000),
    across: str = Form("4, 4, 3.5", max_length=100), along: str = Form("4, 4.5", max_length=100),
    live: float = Form(2, ge=1.5, le=5), part: int = Form(1, ge=1, le=50),
    floors: int = Form(4, ge=1, le=15), high: float = Form(3, ge=2.6, le=5),
    deep: float = Form(1.5, ge=1, le=4), zone: str = Form("III"), soil: str = Form("medium"),
    bearing: float = Form(150, ge=40, le=600), importance: float = Form(1.2),
    fck: int = Form(25), fy: int = Form(500), infill: bool = Form(True),
    finish: float = Form(1, ge=0.5, le=4), span: float = Form(5, ge=3, le=7),
    sheet: int = Form(1, ge=1, le=4), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    if zone not in frames.LEAST or soil not in frames.MORE_SOIL or fck not in (25, 30, 35, 40) \
            or fy not in (415, 500, 550) or importance not in (1, 1.2, 1.5):
        raise HTTPException(422, "Choose from the lists.")
    bays = None if file else (_bays(across, "Spans across"), _bays(along, "Spans up the sheet"))
    wish = frames.Wish(floors, high, deep, zone, soil, bearing, importance, infill, finish,
                       fck=float(fck), fy=float(fy))

    def solve(plan, key):
        def make():
            at = framing.of_plan(plan, high, span, part - 1) if plan else frames.grid(
                *bays, live=live)
            wrong = framing.ok(at)
            if wrong:
                raise DrawingError(wrong)
            if len(at.columns) > framing.MOST:
                raise DrawingError(f"{len(at.columns)} columns are too many for one frame, "
                                   f"{framing.MOST} is the most. Give one building or one wing.")
            return frames.design(at, wish)
        with _TOWN:
            return _kept(("structure", key, repr(wish), span, part, live), make)

    try:
        source, plan = _read(file, rooms.read, page) if file else (repr(bays), None)
        made = solve(plan, source)
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc

    return answer(lambda: _pick(frame_sheets.draw(made, plan), sheet, kind), kind, title, date)


# -- accidents -- #

@router.post("/accidents")
@router.post("/accidents/export")
def accidents_tool(
    file: UploadFile = File(...), plan: UploadFile | None = File(None),
    snap: float = Form(30, ge=0, le=1000), piece: float = Form(100, ge=10, le=5000),
    band: float = Form(250, ge=10, le=10000), stretch: float = Form(500, ge=50, le=10000),
    years: int = Form(3, ge=1, le=30), serious: int = Form(5, ge=1, le=1000),
    deaths: int = Form(10, ge=1, le=1000), last: str = Form("", max_length=20),
    traffic: str = Form("", max_length=5000), changed: str = Form("", max_length=20),
    kind: str = Form(""), title: str = _WORDS["title"], date: str = _WORDS["date"],
):
    def make() -> Drawing:
        records = once(file, accidents.read)
        roads = once(plan, accidents.centre_lines) if plan else None
        flows = {name.strip(): v for name, v in lists.typed(
            traffic, ("=Road", "Vehicles a day"), 2, 500)} if traffic.strip() else None
        if flows is not None and roads is None:
            raise DrawingError("Open the drawing of the roads too, or leave the traffic out.")
        if flows is not None and set(flows) != set(roads):
            raise DrawingError("Give the traffic of every road, by the names of their layers: "
                               + ", ".join(sorted(roads)[:12]) + ".")
        wish = accidents.Wish(snap=snap, piece=piece, bandwidth=band, stretch=stretch, years=years,
                              serious_crashes=serious, deaths=deaths,
                              end=_day(last) if last.strip() else None)
        found = accidents.solve(records, roads, flows, wish)
        both = None
        if changed.strip():
            both = _before_after(found, records, _day(changed))
        out = accidents.draw(found, both)
        return replace(out, more=out.more | {"facts": {
            "safety.accidents": len(found.events),
            "safety.killed": sum(e.killed for e in found.events),
            "safety.spots": sum(s.flagged for s in accidents.places(found.stretches))}})

    return answer(make, kind, title, date)


# -- signals -- #

@router.get("/signals/choices")
def signals_choices() -> dict:
    return {"favour": [[k, name] for k, name in signals.WISHES.items()]}


@router.post("/signals")
@router.post("/signals/export")
def signals_tool(
    file: UploadFile = File(...), speed: float = Form(40, ge=5, le=100),
    favour: str = Form("both"), cycle: int = Form(0, ge=0, le=240),
    longest: int = Form(120, ge=30, le=240), amber: int = Form(3, ge=2, le=5),
    red: int = Form(2, ge=0, le=10), lost: float = Form(2, ge=0, le=10),
    minutes: float = Form(15, ge=1, le=120), give: float = Form(10, ge=0, le=100),
    sheet: int = Form(1, ge=1, le=60), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    if favour not in signals.WISHES:
        raise HTTPException(422, "Choose from the lists.")
    wish = signals.Wish(amber=amber, red=red, lost=lost, longest=longest, cycle=cycle, speed=speed,
                        favour=favour, minutes=minutes, give=give)

    def make() -> Drawing:
        found = once(file, _signals, wish)
        most = max(found.periods, key=lambda p: p.wait)
        waves = [p.wave for p in found.periods if p.wave]
        facts = {"signal.junctions": len(found.junctions), "signal.wait": round(most.wait, 1)}
        if waves:
            facts["signal.wave"] = min(min(v.out, v.back) for v in waves)
        out = _pick(_flat(signals.draw(found)), sheet, kind)
        return replace(out, more=out.more | {"facts": facts}) if not kind else out

    return answer(make, kind, title, date)


def _signals(content: bytes, name: str, wish: signals.Wish) -> signals.Found:
    return signals.solve(*signals.read(content, name), wish)


# -- what streets cost -- #

@router.get("/streets/choices")
def streets_choices() -> dict:
    pipes = [["0", "None"], *([str(b), f"{b} mm"] for b in infra.PIPES)]
    return {"books": [[k, v[0]] for k, v in infra.BOOKS.items()], "drain": pipes, "sewer": pipes,
            "paving": [[k, v] for k, v in infra.PAVINGS.items()]}


@router.post("/streets")
@router.post("/streets/export")
def streets_tool(
    file: UploadFile | None = File(None), rows: str = Form("", max_length=20000),
    books: str = Form("ahmedabad"), trucks: float = Form(50, ge=0, le=1e5),
    paving: str = Form("asphalt"), cbr: float = Form(5, ge=1, le=100),
    growth: float = Form(5, ge=0, le=20), years: int = Form(15, ge=5, le=40),
    hills: str = Form("no"), damage: float = Form(0, ge=0, le=20), use: str = Form("homes"),
    drain: int = Form(0), sewer: int = Form(0), deep: float = Form(1.5, ge=0.5, le=1.5),
    apart: float = Form(30, ge=5, le=200), bitumen: float = Form(0, ge=0, le=1e7),
    emulsion: float = Form(0, ge=0, le=1e7), gst: float = Form(18, ge=0, le=50),
    sheet: int = Form(1, ge=1, le=60), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    if books not in infra.BOOKS or paving not in infra.PAVINGS or use not in street.FOOT \
            or hills not in ("yes", "no"):
        raise HTTPException(422, "Choose from the lists.")
    wish = infra.Wish(cbr, growth, years, hills == "yes", damage or None, use, drain, sewer, deep,
                      apart, bitumen or None, emulsion or None, gst)

    def make() -> Drawing:
        streets, notes = once(file, infra_sheet.read, trucks, paving) if file else (
            infra_sheet.typed(rows, trucks, paving), [])
        found = infra.solve(streets, wish, [rate_book.load(b) for b in infra.BOOKS[books][1]])
        out = _pick(_flat(infra_sheet.draw(found, notes)), sheet, kind)
        # A sum that lacks the bitumen is no cost that other tools may use.
        facts = {"streets.long": round(sum(s.long for s in streets), 2)}
        if not found.missing:
            facts["streets.cost"] = found.net
        return replace(out, more=out.more | {"facts": facts}) if not kind else out

    return answer(make, kind, title, date)


def _day(text: str) -> dt.date:
    found = re.fullmatch(r"\s*(\d{1,4})[-/.](\d{1,2})[-/.](\d{1,4})\s*", text)
    try:
        a, b, c = map(int, found.groups())
        return dt.date(a, b, c) if a > 31 else dt.date(c, b, a)
    except (AttributeError, ValueError) as exc:
        raise DrawingError(f"“{text.strip()[:20]}” is no date. Write it like 31.12.2025.") from exc


def _before_after(found, records, day: dt.date):
    """The crashes a day before and after a change of the road, over all that the list covers."""
    left_out = {row for row, why in found.omitted if not why.startswith("Outside ")}
    days = sorted(e.day for e in records.events if e.row not in left_out)
    if not days or not days[0] < day <= days[-1]:
        raise DrawingError("The change must lie between the first and the last accident.")
    return accidents.before_after(sum(d < day for d in days), sum(d >= day for d in days),
                                  (day - days[0]).days, (days[-1] - day).days + 1)


# -- noise -- #

@router.post("/noise")
@router.post("/noise/export")
def noise_tool(
    file: UploadFile | None = File(None), layer: str = Form("road", max_length=60),
    long: float = Form(200, ge=20, le=5000), away: float = Form(15, ge=1, le=1000),
    blocks: int = Form(4, ge=0, le=60), wide: float = Form(20, ge=3, le=300),
    deep: float = Form(12, ge=3, le=300), gap: float = Form(9, ge=0, le=300),
    floors: int = Form(4, ge=1, le=100), storey: float = Form(3, ge=2, le=10),
    homes: int = Form(4, ge=0, le=1000), family: float = Form(4.5, ge=0, le=30),
    day_flow: float = Form(1200, ge=1, le=20000), night_flow: float = Form(250, ge=1, le=20000),
    heavy: float = Form(8, ge=0, le=100), speed: float = Form(50, ge=30, le=130),
    heavy_speed: float = Form(40, ge=30, le=80), met_day: str = Form("", max_length=10),
    met_night: str = Form("", max_length=10), met_at: float = Form(15, ge=1, le=500),
    zone: str = Form("residential"), wall: float = Form(0, ge=0, le=20),
    wall_away: float = Form(6, ge=0.5, le=1000), porous: bool = Form(False),
    metric: str = Form("day"), sheet: int = Form(1, ge=1, le=3), kind: str = Form(""),
    title: str = _WORDS["title"], date: str = _WORDS["date"],
):
    if zone not in noise.ZONES or metric not in noise._NAMES:
        raise HTTPException(422, "Choose from the lists.")

    def make() -> list[Drawing]:
        def lane(p, q):
            return noise.Road(
                p, q, noise.Traffic(day_flow, heavy, speed, heavy_speed),
                noise.Traffic(night_flow, heavy, speed, heavy_speed),
                *(lists.number(v, "the measured level") if v.strip() else None
                  for v in (met_day, met_night)), offset=met_at)

        people_ = round(homes * family)
        notes = []
        if file:
            closed, lines, notes = once(file, lists.drawn)
            mine = [g.simplify(0.5) for k, g in lines if layer.lower() in k.lower()] \
                if layer.strip() else []
            if not mine:
                names = sorted({k for k, _ in lines})[:12]
                raise DrawingError(f"No open line lies on a layer with “{layer}” in its name. "
                                   "Draw the middle of each road as a line and type its layer. "
                                   f"Layers with lines here: {', '.join(names) or 'none'}.")
            roads = [lane(p, q) for g in mine for p, q in zip(g.coords, g.coords[1:])
                     if math.dist(p, q) > 0.5]
            houses, crooked = [], 0
            for k, p in sorted(closed, key=lambda c: -c[1].area):
                if layer.lower() in k.lower() or not 15 <= p.area <= 20000:
                    continue
                b = box(*p.bounds)
                if any(b.intersection(h).area > 1e-9 for h in houses) or any(
                        b.intersects(g) for g in mine):
                    continue
                crooked += p.area < 0.8 * b.area
                houses.append(b)
            if crooked:
                notes.append(f"{crooked} of {len(houses)} buildings are not straight in the "
                             "drawing. The upright rectangle round each was taken, so their "
                             "shadow is a little too large.")
            blocks_ = [noise.Building(h.bounds, floors, storey, people_, homes) for h in houses]
            around = shapely.union_all([*mine, *houses]).bounds
            size = max(around[2] - around[0], around[3] - around[1])
            pad = max(10, 0.05 * size)
            area = (around[0] - pad, around[1] - pad, around[2] + pad, around[3] + pad)
            screen = None
            if wall:
                g = max(mine, key=lambda g: g.length)
                near = [h for h in houses if h.distance(g) < 200]
                side = g.parallel_offset(wall_away, "left"), g.parallel_offset(wall_away, "right")
                pick = min(side, key=lambda s: sum(h.distance(s) for h in near))
                screen = noise.Barrier(pick.coords[0], pick.coords[-1], wall)
                notes.append("The wall is drawn straight between the ends of the longest road, on "
                             "the side of the buildings.")
        else:
            roads = [lane((-3 * long, 0), (4 * long, 0))]
            room = blocks * wide + max(blocks - 1, 0) * gap
            if room > long:
                raise DrawingError(f"{blocks} buildings need {room:g} m, the stretch is "
                                   f"{long:g} m. Take fewer or a longer stretch.")
            x = (long - room) / 2
            blocks_ = [noise.Building((x + i * (wide + gap), away, x + i * (wide + gap) + wide,
                                       away + deep), floors, storey, people_, homes)
                       for i in range(blocks)]
            far = max(away + deep + 40, 0.4 * long)
            area = (0, -max(15, 0.1 * long), long, far)
            if wall and wall_away >= away:
                raise DrawingError("The wall must stand between the road and the buildings.")
            screen = noise.Barrier((0, wall_away), (long, wall_away), wall) if wall else None
        w, h = area[2] - area[0], area[3] - area[1]
        n = 70
        wish = noise.Wish(area, roads, blocks_, proposed=screen,
                          nx=max(12, round(n * w / max(w, h))),
                          ny=max(12, round(n * h / max(w, h))), pieces=24 if len(roads) < 8 else 7,
                          porous=porous, limits=noise.ZONES[zone])
        found = noise.solve(wish)
        out = [noise.draw(found, metric, case) for case in
               (("existing", "proposed", "gain") if screen else ("existing",))]
        for d, name in zip(out, ("Now", "With the wall", "What the wall brings")):
            d.name = name
            d.notes = notes + d.notes
        over = found.existing.above
        if over:
            for d in out[:1]:
                d.check(over["either"].homes == 0, f"{over['either'].homes:,} homes with "
                        f"{over['either'].people:,} people lie above the limits",
                        f"{wish.limits[0]} dB(A) by day and {wish.limits[1]} by night, {zone} "
                        "zone, Noise Rules 2000")
        return out

    where = hash(file.file.read()) if file else 0
    if file:
        file.file.seek(0)
    key = ("noise", where, layer, long, away, blocks, wide, deep, gap, floors, storey, homes,
           family, day_flow, night_flow, heavy, speed, heavy_speed, met_day, met_night, met_at,
           zone, wall, wall_away, porous, metric)
    return answer(lambda: _pick(_kept(key, make), sheet, kind), kind, title, date)


# -- sun -- #

@router.get("/solar/choices")
def solar_choices() -> dict:
    return {"place": [[k, k] for k in PLACES["places"]] + [["own", "Own figures"]]}


@router.post("/solar")
@router.post("/solar/export")
def solar_tool(
    file: UploadFile | None = File(None), which: int = Form(1, ge=1, le=60),
    width: float = Form(12, ge=1, le=1000), depth: float = Form(15, ge=1, le=1000),
    turn: float = Form(0, ge=-360, le=360), place: str = Form("Ahmedabad", max_length=40),
    lat: float = Form(23, ge=-66, le=66), sun: str = Form("", max_length=300),
    air: str = Form("", max_length=300), warmer: float = Form(4, ge=0, le=15),
    watts: float = Form(550, ge=10, le=1000), short: float = Form(1.134, ge=0.2, le=3),
    long: float = Form(2.278, ge=0.2, le=4), tilt: str = Form("", max_length=8),
    faces: float = Form(180, ge=0, le=360), edge: float = Form(0.6, ge=0, le=20),
    things: str = Form("", max_length=4000), tall: float = Form(3, ge=0.1, le=60),
    noct: float = Form(45, ge=25, le=80), heat: float = Form(-0.35, ge=-1, le=0),
    dirt: float = Form(4, ge=0, le=60), cost: float = Form(0, ge=0, le=1e10),
    subsidy: float = Form(0, ge=0, le=1e10), tariff: float = Form(0, ge=0, le=100),
    export: float = Form(0, ge=0, le=100), used: float = Form(70, ge=0, le=100),
    interest: float = Form(8, ge=0, le=50), life: int = Form(25, ge=1, le=40),
    sheet: int = Form(1, ge=1, le=3), kind: str = Form(""), title: str = _WORDS["title"],
    date: str = _WORDS["date"],
):
    if place != "own" and place not in PLACES["places"]:
        raise HTTPException(422, "Choose a town from the list.")
    top = once(file, land.shapes) if file else None

    def make() -> list[Drawing]:
        notes, boxes = [], []
        if top:
            found, whole, notes = top[0], top[1], list(top[2])
            roofs = land.pick(found, whole)
            roof = roofs[min(which, len(roofs)) - 1]
            x, y, *_ = roof.bounds
            inside = [p for _, p in found if p is not roof and roof.contains(p)
                      and 0.04 <= p.area < 0.5 * roof.area]
            if len(inside) > 200:
                raise DrawingError("Too much is drawn on this roof. Leave only its outline and "
                                   "what throws a shadow.")
            boxes = [solar.Box(*(a - o for a, o in zip(p.bounds, (x, y, x, y))), tall)
                     for p in inside]  # what is drawn inside the roof stands on it
            roof = shapely.affinity.translate(roof, -x, -y)
            if boxes:
                notes.append(f"Closed shapes drawn on the roof: {len(boxes)}, taken as {tall:g} m "
                             "high boxes that throw shadows.")
        else:
            roof = box(0, 0, width, depth)
        for x, y, w, d, h in lists.typed(things, ("X", "Y", "Width", "Depth", "Height"), 0, 60) \
                if things.strip() else ():
            x0, y0, *_ = roof.bounds
            boxes.append(solar.Box(x0 + x, y0 + y, x0 + x + w, y0 + y + d, h))
        if turn:
            if boxes:
                raise DrawingError("Shapes on the roof work only with a roof that is not turned.")
            roof = shapely.affinity.rotate(roof, -turn, origin=(0, 0))
        if place == "own":
            at, light, warm = lat, _twelve(sun, "the sun on level ground"), _twelve(air, "the air")
            source = "typed"
        else:
            p = PLACES["places"][place]
            at, light, warm = p["lat"], p["sun"], [t + warmer for t in p["air"]]
            source = f"{PLACES['source']}, {place}, with {warmer:g} °C added for daytime"
        slope = lists.number(tilt, "the tilt") if tilt.strip() else round(abs(at))
        prices = None
        if cost:
            if not tariff:
                raise DrawingError("Type the price of a unit of electricity to see the pay back.")
            prices = solar.Prices(cost, tariff, export, subsidy, interest, used, life)
        found = solar.solve(solar.Wish(
            roof, solar.Panel(min(short, long), max(short, long), watts, slope, faces), at, 355,
            9, edge, light, warm, noct, heat, 0.2, solar.Losses(dirt=dirt), boxes=boxes,
            prices=prices))
        out = solar.draw(found)
        made = _flat(out)
        for d, name in zip(made, ("Roof", "Month by month", "Way of the sun")):
            d.name = name
        out.check(None, f"{found.kwh / found.kwp:,.0f} kWh a year for each kWp",
                  f"Panels of {watts:g} W, {slope:g} degrees steep")
        out.notes += [*notes, f"Sun and air: {source}.",
                      "A typical year. Single years differ by some per cent, and dust, shade of "
                      "trees and neighbours that are not drawn cost more.",
                      "Rows are spaced so that they do not shade each other at 9 in the morning "
                      "on 21 December, sun time."]
        out.more["facts"] = solar.project_values(found)
        return made

    key = ("solar", tuple(p.wkb for _, p in top[0]) if top else 0, which, width, depth, turn, place,
           lat, sun, air, warmer, watts, short, long, tilt, faces, edge, things, tall, noct, heat,
           dirt, cost, subsidy, tariff, export, used, interest, life)
    return answer(lambda: _pick(_kept(key, make), sheet, kind), kind, title, date)


def _twelve(text: str, what: str) -> list[float]:
    got = [lists.number(t, what) for t in re.split(r"[,;\s]+", text.strip()) if t]
    if len(got) != 12:
        raise DrawingError(f"Type twelve monthly values for {what}, January to December.")
    return got


# -- schedule -- #

_WORK = {"code": r"code|no|id|activity$", "name": r"work|name|task|descr", "days": r"days|durat",
         "after": r"after|predec|depends", "cost": r"cost|amount|value|rs|₹",
         "crew": r"crew|gang|res", "earth": r"earth|dig", "low": r"least|low|optim",
         "high": r"most|high|pessim"}
_AFTER = re.compile(r"(.+?)(?:\s+(FS|SS|FF|SF))?(?:\s*([+-]\s*\d+)\s*d?)?$", re.I)


def programme(content: bytes, name: str) -> list[dict]:
    for cells in lists.sheets(content, name).values():
        found = lists.rows(cells, _WORK, ("code", "days"))
        if found:
            return [r for r in found if r["code"]]
    raise DrawingError("The list needs a first row with Code and Days, and can have Work, After, "
                       "Cost, Crew, Earthwork, Least and Most.")


def _after(text: str, codes: set[str], own: str) -> tuple[schedule.Link, ...]:
    out = []
    for part in filter(None, (t.strip() for t in re.split(r"[,;]", text))):
        m = None if part in codes else _AFTER.match(part)
        code, how, lag = (part, "FS", 0) if m is None else (
            m[1].strip(), (m[2] or "FS").upper(), int((m[3] or "0").replace(" ", "")))
        if code not in codes:
            raise DrawingError(f"{own} comes after “{code}”, but no work has this code.")
        out.append(schedule.Link(code, how, lag))
    return tuple(out)


def _days(text: str, name: str) -> list[dt.date]:
    """Dates and stretches: 2027-01-26, 2027-10-20 to 2027-10-25."""
    out = []
    for part in filter(None, (t.strip() for t in re.split(r"[,;\n]", text))):
        ends = re.findall(r"\d{4}-\d{2}-\d{2}", part)
        try:
            a, b = (dt.date.fromisoformat(d) for d in (ends[0], ends[-1]))
        except (IndexError, ValueError) as exc:
            raise DrawingError(f"Write the dates of {name} as 2027-06-15 or as 2027-06-15 to "
                               "2027-09-30.") from exc
        if not 0 <= (b - a).days <= 400 or len(ends) > 2:
            raise DrawingError(f"“{part[:40]}” is no stretch of days for {name}.")
        out += [a + dt.timedelta(n) for n in range((b - a).days + 1)]
    return out


@router.post("/schedule")
@router.post("/schedule/export")
def schedule_tool(
    file: UploadFile = File(...), start: str = Form("", max_length=10),
    week: str = Form("6"), holidays: str = Form("", max_length=2000),
    monsoon: str = Form("", max_length=400), wet: float = Form(40, ge=0, lt=100),
    crews: str = Form("", max_length=1000), runs: int = Form(300, ge=0, le=2000),
    advance: float = Form(10, ge=0, le=100), kept: float = Form(5, ge=0, le=100),
    every: int = Form(30, ge=1, le=365), wait: int = Form(30, ge=0, le=365),
    release: int = Form(180, ge=0, le=2000), sheet: int = Form(1, ge=1, le=200),
    kind: str = Form(""), title: str = _WORDS["title"], date: str = _WORDS["date"],
):
    if week not in ("5", "6", "7"):
        raise HTTPException(422, "Choose the working days from the list.")

    def work() -> tuple:
        rows = once(file, programme)
        codes = {r["code"] for r in rows}
        tasks, costs = [], {}
        for r in rows:
            code = r["code"]
            days = _whole(lists.number(r["days"], f"the days of {code}"), f"the days of {code}")
            ends = [_whole(lists.number(r[k], f"the {k} days of {code}"), f"the days of {code}")
                    if r.get(k) else days for k in ("low", "high")]
            needs = {}
            for part in filter(None, (t.strip() for t in r.get("crew", "").split(","))):
                m = re.fullmatch(r"(.+?)(?:\s*[x:]?\s*(\d+))?", part)
                needs[m[1].strip().lower()] = int(m[2] or 1)
            tasks.append(schedule.Activity(
                code, days, r.get("name") or code, _after(r.get("after", ""), codes, code), needs,
                earthwork=r.get("earth", "").lower() in ("yes", "y", "1", "true", "x"),
                three=(ends[0], days, ends[1]) if ends != [days, days] else None))
            if r.get("cost"):
                costs[code] = cash.Cost(lists.number(r["cost"], f"the cost of {code}"))
        first = _days(start, "the start")[0] if start.strip() else dt.date.today()
        rain = frozenset(_days(monsoon, "the monsoon"))
        there, needed = _crews(crews), {}
        for t in tasks:
            for k, n in t.resources.items():
                needed[k] = needed.get(k, 0) + n
        if unknown := set(there) - set(needed):
            raise DrawingError(f"No work of the list needs {', '.join(sorted(unknown))}. The list "
                               f"names {', '.join(sorted(needed)) or 'no crews'}.")
        level = bool(there)
        there = needed | there  # crews that were not typed are taken as always enough
        project = schedule.Project(first, tuple(tasks), schedule.Calendar(
            tuple(range(int(week))), frozenset(_days(holidays, "the holidays")), rain,
            wet / 100 if rain else None), there)
        return project, schedule.solve(project, level=level), costs, level

    def make() -> list[Drawing]:
        project, plan, costs, level = work()
        unsure = runs and any(a.three for a in project.activities)
        risk = schedule.simulate(project, runs, 1, level=level) if unsure else None
        out = schedule.draw(plan, risk)
        made = _flat(out)
        if costs:
            flow = cash.solve(plan, costs, cash.Terms(advance, kept, every, wait, release))
            money = cash.draw(flow)
            money.name = "Cash flow"
            made.append(money)
            left = [a.id for a in project.activities if a.id not in costs]
            if left:
                money.notes.insert(0, f"{len(left)} works have no cost: {', '.join(left[:12])}.")
        out.more["facts"] = {"schedule.days": (plan.finish - project.start).days + 1}
        return made

    if kind in ("xml", "ics", "csv"):
        def saved():
            project, plan, *_ = work()
            name = PurePath(file.filename or "plan").stem
            return _File(schedule.write_xml(project) if kind == "xml" else schedule.write_csv(
                project) if kind == "csv" else schedule.write_ical(plan, name or "plan"))
        return answer(saved, kind, title, date)
    where = hash(file.file.read())
    file.file.seek(0)
    key = ("schedule", where, start, week, holidays, monsoon, wet, crews, runs, advance, kept,
           every, wait, release)
    return answer(lambda: _pick(_kept(key, make), sheet, kind), kind, title, date)


def _crews(text: str) -> dict[str, int]:
    return {str(k).lower(): _whole(n, f"the crews of {k}") for k, n in
            lists.typed(text, ("=Crew", "How many"), 1, 40)} if text.strip() else {}
