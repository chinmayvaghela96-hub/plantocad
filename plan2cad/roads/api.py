"""Web addresses of the road tool. Nothing is stored; finished comparisons stay in memory."""

import json
import math
import shutil
import tempfile
import threading
import uuid
from collections import OrderedDict
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .. import boq
from ..model import DrawingError
from . import (
    access,
    count,
    design,
    drawing,
    fit,
    flow,
    ground,
    improve,
    live,
    observe,
    osm,
    people,
    report,
    say,
    solid,
    streets,
    traffic,
)

SAMPLE = Path(__file__).parent / "panjrapole.json"
router = APIRouter(prefix="/api/roads")

Metres = Annotated[float, Field(ge=-3000, le=3000, allow_inf_nan=False)]
Spot = tuple[Metres, Metres]
Count = Annotated[float, Field(ge=0, le=6000, allow_inf_nan=False)]
Share = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Arm(Strict):
    name: str = Field(max_length=120)
    side: str = Field(max_length=20)
    path: list[Spot] = Field(min_length=4, max_length=60)
    lanes_in: int = Field(ge=0, le=5)
    lanes_out: int = Field(ge=0, le=5)
    lane_width: float = Field(ge=2.5, le=5)
    median: float = Field(ge=0, le=15)
    footpath: float = Field(ge=0, le=10)
    kind: str = Field("residential", max_length=30)
    assumed: list[Annotated[str, Field(max_length=30)]] = Field([], max_length=10)


class Place(Strict):
    name: str = Field(max_length=200)
    lat: float = Field(ge=-80, le=80)
    lon: float = Field(ge=-180, le=180)
    arms: list[Arm] = Field(min_length=3, max_length=6)
    buildings: list[Annotated[list[Spot], Field(max_length=500)]] = Field([], max_length=1500)


class Street(Strict):
    """A new street in place of the road, designed as on the street page."""

    wide: float = Field(ge=6, le=50, allow_inf_nan=False)
    use: Literal["homes", "shops", "busy"] = "homes"
    lanes: int = Field(0, ge=0, le=4)
    cycle: Literal["auto", "yes", "no"] = "auto"
    parking: Literal["auto", "yes", "no"] = "auto"


class Change(Strict):
    extra: int = Field(0, ge=0, le=2)
    free_left: bool = False
    street: Street | None = None
    # Sizes that this design gives the road in place of today's.
    lanes_in: int | None = Field(None, ge=0, le=5)
    lanes_out: int | None = Field(None, ge=0, le=5)
    lane_width: float | None = Field(None, ge=2.5, le=5)
    median: float | None = Field(None, ge=0, le=15)
    footpath: float | None = Field(None, ge=0, le=10)


class Option(Strict):
    name: str = Field("", max_length=60)
    control: Literal["roundabout", "signal", "none"]
    island: float = Field(8, ge=2, le=40)
    ring_lanes: int = Field(2, ge=1, le=3)
    corner: float = Field(9, ge=3, le=30)
    phases: Literal["each", "opposite"] = "opposite"
    timing: Literal["auto", "equal"] = "auto"
    cycle: float = Field(120, ge=40, le=240)
    arms: list[Change] | None = Field(None, max_length=6)
    greens: list[Annotated[float, Field(ge=5, le=180)]] | None = Field(None, max_length=8)
    walk: float = Field(0, ge=0, le=90, allow_inf_nan=False)  # all stand and people walk


class Traffic(Strict):
    two_wheeler: Count = 0
    auto: Count = 0
    car: Count = 0
    bus: Count = 0
    truck: Count = 0
    left: Share = 25
    straight: Share = 55
    right: Share = 20


class View(Strict):
    place: Place
    option: Option


class Compare(Strict):
    place: Place
    options: list[Option] = Field(min_length=1, max_length=4)
    counts: list[Traffic] = Field(min_length=3, max_length=6)
    video: str | None = None  # a video of this junction whose drivers the simulation copies


class Sheet(View):
    counts: list[Traffic] | None = None
    job: str | None = None
    index: int = Field(0, ge=0, le=3)
    sample: bool = False  # the traffic numbers are invented


def _option(place: Place, option: Option) -> dict:
    """The option with the sizes of its new streets."""
    if option.arms and len(option.arms) != len(place.arms):
        raise HTTPException(422, "The option does not fit these roads.")
    try:
        return streets.filled([a.model_dump() for a in place.arms], option.model_dump())
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


def _layout(place: Place, option: Option) -> design.Layout:
    try:
        return design.layout([a.model_dump() for a in place.arms], _option(place, option))
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


def starting_options(place: dict) -> list[dict]:
    """Three layouts worth comparing at any junction; the first is what the map shows."""
    none = [{"extra": 0, "free_left": False} for _ in place["arms"]]
    more = [{"extra": 1 if a["lanes_in"] else 0, "free_left": bool(a["lanes_in"])}
            for a in place["arms"]]
    base = {"island": place["island"] or 8.0, "ring_lanes": 2, "corner": 9.0, "cycle": 120}
    return [
        {**base, "name": "As on the map", "control": place["today"], "phases": "each",
         "timing": "equal", "arms": none},
        {**base, "name": "Signal", "control": "signal", "phases": "opposite", "timing": "auto",
         "arms": none},
        {**base, "name": "Signal and extra lane", "control": "signal", "phases": "opposite",
         "timing": "auto", "arms": more},
    ]


def sample_traffic(place: dict) -> list[dict]:
    """Invented numbers so that the tool can be tried before anyone has counted."""
    busy = {"motorway": 1500, "trunk": 1500, "primary": 1500, "secondary": 1000, "tertiary": 600}
    out = []
    for arm in place["arms"]:
        n = busy.get(arm["kind"], 250) if arm["lanes_in"] else 0
        out.append({"two_wheeler": round(0.55 * n), "auto": round(0.12 * n),
                    "car": round(0.29 * n), "bus": round(0.02 * n), "truck": round(0.02 * n),
                    "left": 25, "straight": 55, "right": 20})
    return out


def _ready(place: dict) -> dict:
    return {"place": place, "options": starting_options(place), "counts": sample_traffic(place)}


@router.get("/sample")
def sample() -> dict:
    return _ready(json.loads(SAMPLE.read_text("utf-8")))


@router.get("/search")
def search(q: str) -> list[dict]:
    if not 2 <= len(q.strip()) <= 200:
        raise HTTPException(422, "Type the name of a place.")
    try:
        return osm.search(q)
    except DrawingError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.get("/junction")
def junction(lat: float, lon: float) -> dict:
    if not (-80 <= lat <= 80 and -180 <= lon <= 180):
        raise HTTPException(422, "This is not a place on the map.")
    try:
        return _ready(osm.junction(lat, lon))
    except DrawingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/layout")
def view(body: View) -> dict:
    """Everything the page draws for one option."""
    plan = _layout(body.place, body.option)
    moves = design.movements(plan)
    changes = _option(body.place, body.option)["arms"] or []
    return {
        "streets": [streets.words(c, a.model_dump()) if c.get("street") else ""
                    for c, a in zip(changes, body.place.arms)],
        "road": design.rings(plan.road),
        "footpaths": design.rings(plan.footpaths),
        "medians": [list(m.exterior.coords) for m in plan.medians],
        "marks": design.markings(plan),
        "island": plan.island if plan.control == "roundabout" else 0,
        "ring": [plan.island + n * design.RING_WIDTH for n in range(1, plan.ring_lanes)]
        if plan.control == "roundabout" else [],
        "conflicts": design.conflicts(plan, body.place.buildings),
        "labels": [arm.line.point(arm.stop + 30, arm.outer_out(arm.stop) + arm.footpath + 6)
                   for arm in plan.arms],
        "turns": [sorted({kind for _, kind in moves.get(i, [])}) for i in range(len(plan.arms))],
    }


# --------------------------------------------------------------------------- #
# Comparing: one at a time, as it uses most of the computer
# --------------------------------------------------------------------------- #

_JOBS: OrderedDict[str, dict] = OrderedDict()
_BUSY = threading.Lock()


def _counts(place: Place, given: list[Traffic]) -> list[dict]:
    if len(given) != len(place.arms):
        raise HTTPException(422, "Give the traffic of every road.")
    counts = [c.model_dump() for c in given]
    for n, (arm, one) in enumerate(zip(place.arms, counts)):
        if not arm.lanes_in and any(one[k] for k in traffic.KINDS):
            raise HTTPException(422, f"Road {chr(65 + n)} has no lane coming in, so no traffic can "
                                     "come from it. Set its traffic to 0 or give it a lane.")
    if not any(c[k] for c in counts for k in traffic.KINDS):
        raise HTTPException(422, "Enter some traffic first.")
    return counts


@router.post("/compare")
def compare(body: Compare) -> dict:
    counts = _counts(body.place, body.counts)
    work = [(_layout(body.place, o), counts, _option(body.place, o)) for o in body.options]

    seen = _watched(body.video, body.place)
    known = seen and seen.get("fit")

    def run(tell) -> dict:
        results = traffic.simulate(work, progress=tell, driver=_driver(known))
        _worded(results)
        return {"asked": _asked(body.place, body.options, counts),
                "results": results, "verdict": traffic.verdict(results), "fit": known,
                "watched": seen and seen["watched"]}

    return _start(run)


class Improve(Strict):
    place: Place
    today: Option
    counts: list[Traffic] = Field(min_length=3, max_length=6)
    video: str | None = None
    counted: list[Traffic] | None = None  # the traffic of today, when ``counts`` is grown


@router.post("/improve")
def better(body: Improve) -> dict:
    """Say what is wrong with the junction of today and look for the best new design."""
    counts = _counts(body.place, body.counts)
    _layout(body.place, body.today)
    place, today = body.place.model_dump(), _option(body.place, body.today)
    today["arms"] = today["arms"] or [{"extra": 0, "free_left": False} for _ in place["arms"]]
    seen = _watched(body.video, body.place)
    if not seen:
        def plain(tell) -> dict:
            found = improve.find(place, today, counts, tell)
            _worded(found["results"])
            return found | {"asked": _asked(body.place, found["options"], counts)}

        return _start(plain)
    now = _counts(body.place, body.counted or body.counts)
    watched = seen["watched"]
    walking: list[int | None] = [None] * len(place["arms"])
    for arm, some in zip(watched["arms"], watched.get("people") or []):
        walking[arm] = some["hour"]

    def run(tell) -> dict:
        got = fit.fit(place, today, now, watched, watched["arms"],
                                    lambda p: tell(0.25 * p))
        got["text"] = flow.verdict(got)
        seen["fit"] = got
        found = improve.find(place, got["option"], counts, lambda p: tell(0.25 + 0.75 * p),
                             _driver(got), walking)
        _worded(found["results"])
        return found | {"fit": got, "watched": watched,
                        "asked": _asked(body.place, found["options"], counts)}

    return _start(run)


def _worded(results: list[dict]) -> None:
    """Put every way over the road for people on foot in words."""
    for result in results:
        for row in result.get("walking") or []:
            row["words"] = access.words(row, "signal" if result["signal"] else "none")


def _asked(place: Place, options: list, counts: list[dict]) -> dict:
    """What a simulation was run for, to know its results again. Names do not count."""
    shown = []
    for option in options:
        one = (option if isinstance(option, Option) else Option(**option)).model_dump()
        one["arms"] = one["arms"] or [Change().model_dump() for _ in place.arms]
        shown.append({k: v for k, v in one.items() if k != "name"})
    return {"arms": [a.model_dump() for a in place.arms], "options": shown,
            "counts": [{k: float(v) for k, v in c.items()} for c in counts]}


def _results(name: str | None, place: Place, options: list, counts: list[dict],
             only: int | None = None) -> dict:
    """A finished simulation of exactly these designs with this traffic; empty without a name.
    ``only``: the one design that ``options`` holds."""
    if not name:
        return {}
    done = _JOBS.get(name) or {}
    if not done.get("results"):
        raise HTTPException(409, "Run the test first. These results are not here any more.")
    known = done.get("asked")
    if known and only is not None:
        known = known | {"options": known["options"][only:only + 1]}
    if not known or known != _asked(place, options, counts):
        raise HTTPException(409, "The junction or the traffic changed after the test. Run the test "
                                 "again.")
    return done


def _watched(name: str | None, place: Place) -> dict | None:
    """What a video of this junction showed, for the simulation."""
    if not name:
        return None
    film = _FILMS.get(name)
    if film is None or not film.get("watched"):
        raise HTTPException(410, "The video is gone. Count it again, or go on without it.")
    if len(place.arms) != film["roads"]:
        raise HTTPException(422, "The video was counted for another junction.")
    return film


def _driver(got: dict | None) -> dict | None:
    """The drivers of the video, if the simulation with them behaves like the road."""
    return {"gap": got["gap"], "speed": got["speed"]} if got and got["good"] else None


def _start(work) -> dict:
    """Run ``work`` beside the page; it is given a function to tell how far it is."""
    if not _BUSY.acquire(blocking=False):
        raise HTTPException(409, "Another comparison is still running. Wait for it to finish.")
    name = uuid.uuid4().hex
    job = _JOBS[name] = {"done": 0.0, "results": None, "error": None}
    while len(_JOBS) > 5:
        _JOBS.popitem(last=False)

    def run() -> None:
        try:
            job.update(work(lambda part: job.update(done=part)), done=1.0)
        except DrawingError as exc:
            job["error"] = str(exc)
        except Exception:
            job["error"] = "The simulation failed. Change the layout or the traffic and try again."
            raise
        finally:
            _BUSY.release()

    threading.Thread(target=run, daemon=True).start()
    return {"job": name}


@router.get("/compare/{name}")
def progress(name: str) -> dict:
    job = _JOBS.get(name)
    if job is None:
        raise HTTPException(404, "This comparison is gone. Run it again.")
    return {k: v for k, v in job.items() if k != "asked"}


# --------------------------------------------------------------------------- #
# Counting in a video. The file stays on this computer and goes when the next one comes.
# --------------------------------------------------------------------------- #

MOST = 12 * 1024 ** 3
RESERVE = 500 * 1024 ** 2  # keep this much free on the video drive
_UPLOADING = threading.Lock()
_FILMS: dict[str, dict] = {}


def _film(name: str) -> dict:
    film = _FILMS.get(name)
    if film is None:
        raise HTTPException(404, "This video is gone. Choose it again.")
    return film


def _forget(name: str) -> None:
    film = _FILMS.pop(name, None)
    if film:
        film["stop"] = True
        if not film["busy"]:  # else the count that is running clears up after itself
            film["folder"].cleanup()


def _preview(file: Path) -> tuple[dict, bytes]:
    with closing(count.Film(file)) as film:
        info = {"wide": film.wide, "high": film.high, "seconds": film.seconds}
        return info, count.shown(film.first, [], [], [0, 0], 0)


@router.post("/video")
async def take_video(request: Request) -> dict:
    """The bytes of the file, as they come: a video can be larger than the memory."""
    if not _UPLOADING.acquire(blocking=False):
        raise HTTPException(409, "Wait for the other video to finish uploading.")
    try:
        return await _upload(request)
    except OSError as exc:
        raise HTTPException(507, "Check the free space and try the video again.") from exc
    finally:
        _UPLOADING.release()


async def _upload(request: Request) -> dict:
    size = int(request.headers.get("content-length") or 0)
    if size > MOST:
        raise HTTPException(413, "This video is larger than 12 GB. Film in Full HD, not in 4K.")
    folder = tempfile.TemporaryDirectory(prefix="plan2cad-video-", ignore_cleanup_errors=True)
    file = Path(folder.name) / "film.mp4"  # the reader looks at the content, not at the name
    try:
        available = shutil.disk_usage(folder.name).free - RESERVE
        if size > available:
            raise HTTPException(507, "There is not enough free space on this computer for a copy "
                                     "of the video. Free some space and try again.")
        got = 0
        with open(file, "wb") as out:
            async for part in request.stream():
                got += len(part)
                if got > MOST:
                    raise HTTPException(413, "This video is larger than 12 GB.")
                if got > available:
                    raise HTTPException(507, "Free some space and try the video again.")
                await run_in_threadpool(out.write, part)
        info, picture = await run_in_threadpool(_preview, file)
        for name in list(_FILMS):
            _forget(name)
    except DrawingError as exc:
        folder.cleanup()
        raise HTTPException(422, str(exc)) from exc
    except BaseException:
        folder.cleanup()
        raise
    name = uuid.uuid4().hex
    _FILMS[name] = {"folder": folder, "file": file, "stop": False, "busy": False, "found": None,
                    "high": info["high"], "picture": picture}
    return {"video": name, **info}


Part = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Line(Strict):
    """Drawn across a road in the picture, in parts of its width and height."""

    arm: int = Field(ge=0, le=5)
    a: tuple[Part, Part]
    b: tuple[Part, Part]
    into: tuple[Annotated[float, Field(ge=-2, le=2, allow_inf_nan=False)],
                Annotated[float, Field(ge=-2, le=2, allow_inf_nan=False)]]


class Watch(Strict):
    place: Place
    today: Option | None = None  # the junction as it is, for the scale of the picture
    people: bool = True  # also count who walks over the roads
    view: Literal["auto", "side", "above"] = "auto"  # where the camera is
    lines: list[Line] = Field(min_length=1, max_length=6)


@router.post("/video/{name}/count")
def count_video(name: str, body: Watch) -> dict:
    film, lines = _film(name), body.lines
    arms = [line.arm for line in lines]
    if len(set(arms)) < len(arms) or max(arms) >= len(body.place.arms):
        raise HTTPException(422, "Draw one line for each road.")
    if any(abs(n.a[0] - n.b[0]) + abs(n.a[1] - n.b[1]) < 0.02 for n in lines):
        raise HTTPException(422, "One of the lines is too short. Draw it across the whole road.")
    layout = _layout(body.place, body.today or Option(control="none"))
    plan = layout.arms
    turns = [["right" if i == j else design.turn(plan, i, j) for j in arms] for i in arms]
    gates = [count.Gate(n.a, n.b, n.into) for n in lines]

    def run(tell) -> dict:
        try:
            with closing(count.Film(film["file"])) as seen:
                walkers = people.Walkers() if body.people else None
                got = count.watch(
                    seen, gates, lambda part, now: (tell(part), film.update(now=now)),
                    lambda picture: film.update(picture=picture), lambda: film["stop"], walkers,
                    body.view)
        finally:
            film["busy"] = False
            if film["stop"]:
                film["folder"].cleanup()
        walkers = None if got["view"] == "above" else walkers
        got["people"] = people.crossed(walkers.ways(), got["gates"]) if walkers else None
        got["small"] = bool(walkers and walkers.small)
        film.update(found=got, turns=turns, roads=len(body.place.arms), arms=arms, fit=None)
        film["ground"], film["why"] = None, None
        try:
            film["ground"] = ground.from_lines(got["gates"], arms, layout, seen.wide)
        except DrawingError as exc:
            film["why"] = str(exc)
        return {"results": count.hourly(got, arms, turns, len(body.place.arms))
                | {"watched": _look(film)}}

    film["busy"] = True
    try:
        return _start(run)
    except HTTPException:
        film["busy"] = False
        raise


def _look(film: dict) -> dict:
    """What the video shows beyond the count, with the scale it has now."""
    scale = film["ground"]
    film["watched"] = observe.whole(film["found"], film["turns"], scale) | {
        "arms": film["arms"], "why": film["why"], "small": film["found"].get("small", False),
        "view": film["found"].get("view", "side"),
        # Two lines always fit, so only a third one tests the plan.
        "off": None if scale is None or len(film["arms"]) < 3 else round(scale.off, 1)}
    film["fit"] = None
    return film["watched"]


class Length(Strict):
    """Two spots of the picture, in parts of its width and height."""

    a: tuple[Part, Part]
    b: tuple[Part, Part]
    real: float | None = Field(None, gt=0.5, le=300, allow_inf_nan=False)


@router.post("/video/{name}/length")
def video_length(name: str, body: Length) -> dict:
    """How long something in the picture is; with its real length the scale is set right."""
    film = _film(name)
    scale = film.get("ground")
    if scale is None:
        raise HTTPException(409, film.get("why") or "Count the video first.")
    size = (scale.wide, film["high"])
    a, b = ([v * s for v, s in zip(p, size)] for p in (body.a, body.b))
    metres, off = scale.length(a, b)
    if not (math.isfinite(metres) and math.isfinite(off)) or metres < 0.3:
        raise HTTPException(422, "This line is too short, or it is above the road.")
    if body.real is None:
        return {"metres": round(metres, 1), "off": round(off, 1), "watched": None}
    if not 0.4 < body.real / metres < 2.5:
        raise HTTPException(422, f"The picture says {metres:.1f} m. That is too far from "
                                 f"{body.real:g} m: check the lines and the road sizes.")
    scale.stretch *= body.real / metres
    return {"metres": round(body.real, 1), "off": round(off * body.real / metres, 1),
            "watched": _look(film)}


@router.get("/video/{name}/picture")
def video_picture(name: str) -> Response:
    return Response(_film(name)["picture"], media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})


@router.get("/video/{name}/check")
def video_check(name: str, line: int = 0, page: int = 0) -> Response:
    """All that crossed one line, minute by minute, with a mark on what was counted."""
    got = _film(name)["found"]
    if not got or not 0 <= line < len(got["slits"]) or not 0 <= page < got["slits"][line].pages:
        raise HTTPException(404, "There is no such picture.")
    marks = [(t, sign, spot, way.kind) for t, gate, sign, spot, way in got["found"]
             if gate == line]
    return Response(count.jpeg(got["slits"][line].page(page, marks), 85), media_type="image/jpeg")


@router.delete("/video/{name}")
def drop_video(name: str) -> dict:
    _forget(name)
    return {"gone": True}


class Live(Strict):
    place: Place


@router.get("/live")
def live_ready() -> dict:
    """Whether the page can offer the speeds of this moment."""
    return {"ready": bool(live.KEY)}


@router.post("/live")
def live_speeds(body: Live) -> dict:
    """Speeds of this moment, with the user's own key."""
    try:
        return {"roads": live.speeds(body.place.model_dump())}
    except DrawingError as exc:
        raise HTTPException(502, str(exc)) from exc


class Amounts(View):
    today: Option | None = None


@router.post("/quantities")
def quantities(body: Amounts) -> Response:
    """Quantities of a design in Excel, with what changes against today."""
    today = _layout(body.place, body.today) if body.today else None
    made = boq.of_junction(_layout(body.place, body.option), today)
    note = f"Design: {body.option.name}."
    return Response(boq.to_xlsx(made, body.place.name, note), media_type=boq.XLSX)


class Report(Strict):
    place: Place
    options: list[Option] = Field(min_length=1, max_length=4)
    counts: list[Traffic] = Field(min_length=3, max_length=6)
    job: str
    chosen: int = Field(ge=0, le=3)
    sample: bool = False
    title: str = Field("", max_length=60)
    date: str = Field("", max_length=20)
    years: int = Field(0, ge=0, le=30)  # the counts are already grown by this much
    growth: float = Field(0, ge=0, le=15)


@router.post("/report")
def client_report(body: Report) -> Response:
    """A PDF for the client: today, what is wrong, the new design, the proof, the amounts."""
    counts = _counts(body.place, body.counts)
    done = _results(body.job, body.place, body.options, counts)
    results = done.get("results")
    if not results or body.chosen >= len(results):
        raise HTTPException(409, "Run the test first. The report needs its results.")
    for option in body.options:
        _layout(body.place, option)
    place = body.place.model_dump()
    options = [_option(body.place, o) for o in body.options]
    empty = [{"extra": 0, "free_left": False} for _ in place["arms"]]
    for option in options:
        option["arms"] = option["arms"] or empty
    before = design.layout(place["arms"], options[0])
    ground = [improve._ready(place, o, before) for o in options]
    changes = [improve.changes(place, options[0], g)
               + improve.losers(place, results[0], results[n]) if n and g else []
               for n, g in enumerate(ground)]
    flaws = improve.flaws(place, options[0], before, counts, results[0])
    content = report.build(place, options, results, flaws, changes, counts, body.chosen,
                           body.sample, body.title.strip(), body.date.strip(),
                           body.years, body.growth, done.get("watched"), done.get("fit"))
    return Response(content, media_type="application/pdf")


def _source(sample: bool, watched: dict | None, years: int, growth: float) -> str:
    """Where the traffic comes from, in a sentence that goes on every sheet."""
    if sample:
        return "SAMPLE TRAFFIC: invented, not counted on site."
    text = (f"Traffic counted in {observe.length(watched['seconds'])} of video."
            if watched else "Traffic typed in by hand.")
    return text + (f" Grown {growth:g}% a year for {years} years." if years else "")


class Flow(View):
    counts: list[Traffic] = Field(min_length=3, max_length=6)
    sample: bool = False
    video: str | None = None
    years: int = Field(0, ge=0, le=30)
    growth: float = Field(0, ge=0, le=15)


@router.post("/movements")
def movement_diagram(body: Flow) -> Response:
    """The movement diagram in CAD."""
    seen = (_FILMS.get(body.video or "") or {}).get("watched")
    content = flow.to_dxf(body.place.model_dump(), _layout(body.place, body.option),
                          _counts(body.place, body.counts),
                          _source(body.sample, seen, body.years, body.growth))
    return Response(content, media_type="application/dxf")


class Figures(Strict):
    place: Place
    options: list[Option] = Field([], max_length=4)
    counts: list[Traffic] = Field(min_length=3, max_length=6)
    job: str | None = None
    video: str | None = None
    sample: bool = False
    date: str = Field("", max_length=20)
    years: int = Field(0, ge=0, le=30)
    growth: float = Field(0, ge=0, le=15)


@router.post("/workbook")
def workbook(body: Figures) -> Response:
    """Every figure in Excel: what was seen, what was simulated, and how close they are."""
    counts = _counts(body.place, body.counts)
    done = _results(body.job, body.place, body.options, counts)
    results = done.get("results") or []
    watched = done.get("watched") if results else None
    watched = watched or (_FILMS.get(body.video or "") or {}).get("watched")
    if watched and max(watched["arms"]) >= len(body.place.arms):
        raise HTTPException(422, "The video was counted for another junction.")
    content = flow.workbook(
        body.place.model_dump(), [_option(body.place, o) for o in body.options], results,
        counts, _source(body.sample, watched, body.years, body.growth), watched,
        done.get("fit") if results else None, body.date.strip())
    return Response(content, media_type=boq.XLSX)


class Said(View):
    text: str = Field(max_length=500)
    answers: list[Annotated[int, Field(ge=0, le=20)]] = Field([], max_length=8)
    road: int | None = Field(None, ge=0, le=5)
    today: bool = False


@router.post("/say")
def typed(body: Said) -> dict:
    """A typed change to the junction: the new state for the page to show, a question or a no."""
    place = body.place.model_dump()
    reply = say.understand(body.text, place, body.option.model_dump(), body.answers,
                           body.road if body.road is None or body.road < len(place["arms"])
                           else None, body.today)
    if reply["option"]:  # it must also be possible to lay it out
        try:
            _layout(Place(**reply["place"]), Option(**reply["option"]))
        except (HTTPException, ValueError) as exc:
            why = exc.detail if isinstance(exc, HTTPException) else "These sizes do not fit."
            return reply | {"place": None, "option": None, "said": [], "refused": str(why)}
    return reply


@router.post("/model")
def model(body: View, kind: Literal["dae", "kmz"] = "dae") -> Response:
    """3D model: plain for SketchUp, or placed on the globe."""
    plan, place = _layout(body.place, body.option), body.place.model_dump()
    if kind == "kmz":
        return Response(solid.kmz(place, plan, body.option.name),
                        media_type="application/vnd.google-earth.kmz")
    return Response(solid.dae(place, plan), media_type="model/vnd.collada+xml")


@router.post("/export")
def export(body: Sheet) -> Response:
    plan = _layout(body.place, body.option)
    counts = _counts(body.place, body.counts) if body.counts else None
    result = None
    if body.job and counts:
        result = _results(body.job, body.place, [body.option], counts,
                          body.index)["results"][body.index]
    content = drawing.build(body.place.model_dump(), _option(body.place, body.option), plan,
                            result, counts, body.sample)
    return Response(content, media_type="application/dxf")
