"""Public transport on one service date. Times are integer seconds from service midnight.

GTFS Schedule Reference (calendar, calendar_dates, stops, trips, stop_times, frequencies,
transfers). Routing follows Delling, Pajor & Werneck, Round-Based Public Transit Routing
(ALENEX 2012), RAPTOR and range queries. See HANDOVER.md for scope and assumptions.
"""

import csv
import io
import json
import math
import random
import re
import zipfile
import zlib
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from heapq import heappop, heappush
from pathlib import Path

import shapely
from shapely.geometry import Point

from ..model import DrawingError
from ..project.core import Fact, Module
from ..site.drawing import Drawing

# Resource limits for local planning work, not service or design standards.
MAX_BYTES = 64 * 1024**2
MAX_UNPACKED = 300 * 1024**2  # of the tables that are read
MAX_ROWS = 6_000_000
MAX_CALLS = 2_000_000  # halts of one day
MAX_STOPS = 25_000
MAX_TRIPS = 80_000
MAX_TIME = 100 * 3600 - 1
MAX_LINKS = 400_000
EARTH = 6_371_000.0  # m, a sphere
WALK = 1.2  # m/s, assumed for people with bags and children
DETOUR = 1.3  # metres on foot for one metre in a straight line, assumed
MAX_SAMPLES = 3_000_000


def _integer(value: int, label: str, low: int = 0, high: int = MAX_TIME) -> int:
    if type(value) is not int or not low <= value <= high:
        raise DrawingError(f"Give {label} as a whole number from {low} to {high}.")
    return value


def _number(value: float, label: str, low: float, high: float) -> float:
    if type(value) not in (int, float) or not low <= value <= high:
        raise DrawingError(f"Give {label} between {low:g} and {high:g}.")
    return value


def _name(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256 \
            or not value.isprintable():
        raise DrawingError("Use 1 to 256 printable characters for each name or identifier.")
    return value


def seconds(value: str | int) -> int:
    """Read H:MM[:SS] without wrapping at midnight, or check a time in seconds."""
    if isinstance(value, str):
        m = re.fullmatch(r"([0-9]{1,2}):([0-5][0-9])(?::([0-5][0-9]))?", value)
        if not m:
            raise DrawingError("Write a time like 08:45 or 25:10:30.")
        return 3600 * int(m[1]) + 60 * int(m[2]) + int(m[3] or 0)
    return _integer(value, "the service time in seconds")


@dataclass(frozen=True)
class Stop:
    id: str
    x: float  # metres east
    y: float  # metres north
    name: str = ""


@dataclass(frozen=True)
class Line:
    """First trip's clock times at each stop. Repeat strictly before end, if supplied."""

    line: str
    stops: Sequence[str]
    times: Sequence[str | int]
    headway: int | None = None
    end: str | int | None = None


@dataclass(frozen=True)
class Trip:
    id: str
    line: str
    stops: tuple[str, ...]
    arrivals: tuple[int, ...]
    departures: tuple[int, ...]
    # Positions with no ordinary pickup or drop-off.
    no_pickup: frozenset[int] = frozenset()
    no_drop: frozenset[int] = frozenset()


@dataclass(frozen=True)
class Transfer:
    """Directed walk or same-stop change. None forbids this link."""

    start: str
    end: str
    seconds: int | None


@dataclass
class _Pattern:
    trips: list[Trip]
    departures: list[tuple[int, ...]] = field(default_factory=list)


@dataclass
class Network:
    stops: dict[str, Stop]
    trips: tuple[Trip, ...]
    walks: dict[str, list[tuple[str, int]]]
    change: dict[str, int | None]
    damaged: Counter[str] = field(default_factory=Counter)
    notes: list[str] = field(default_factory=list)
    kinds: dict[str, str] = field(default_factory=dict)  # bus, tram, metro, rail, ferry by line
    _patterns: list[_Pattern] = field(default_factory=list, repr=False)
    _at: dict[str, list[tuple[int, int]]] = field(default_factory=dict, repr=False)


def _index(net: Network) -> None:
    # A route scan can keep just one vehicle only if it cannot be overtaken. Split express
    # trips, including ties at the first stop, into separate non-overtaking patterns.
    groups = defaultdict(list)
    for t in net.trips:
        groups[t.line, t.stops, t.no_pickup, t.no_drop].append(t)
    for group in groups.values():
        chains = []
        for t in sorted(group, key=lambda t: (t.departures[0], t.arrivals)):
            # Trying only the most recent chain bounds work even with many overtakes.
            if not chains or any(a > b or c > d for a, b, c, d in zip(
                chains[-1][-1].arrivals, t.arrivals, chains[-1][-1].departures, t.departures
            )):
                chains.append([])
            chains[-1].append(t)
        for chain in chains:
            p = len(net._patterns)
            net._patterns.append(_Pattern(chain, list(zip(*(t.departures for t in chain)))))
            for i, s in enumerate(chain[0].stops[:-1]):
                if i not in chain[0].no_pickup:
                    net._at.setdefault(s, []).append((p, i))


def _valid_trip(t: Trip, stops: dict[str, Stop]) -> None:
    _name(t.id)
    _name(t.line)
    if not 2 <= len(t.stops) == len(t.arrivals) == len(t.departures) <= MAX_STOPS:
        raise DrawingError("Give matching arrival and departure times for at least two stops.")
    last = 0
    for s, a, d in zip(t.stops, t.arrivals, t.departures):
        if _name(s) not in stops or _integer(a, "arrival") < last or _integer(d, "departure") < a:
            raise DrawingError("Check the stop names and put the times in travel order.")
        last = d
    if t.arrivals[-1] <= t.departures[0]:
        raise DrawingError("Allow some travel time between the first and last stops.")
    for i in t.no_pickup | t.no_drop:
        _integer(i, "a stop position", 0, len(t.stops) - 1)


def network(stops: Iterable[Stop], trips: Iterable[Trip],
            transfers: Iterable[Transfer] = ()) -> Network:
    """Build the scan index once. A date without service may still have walks."""
    net = Network({}, (), {}, {})
    for s in stops:
        if not isinstance(s, Stop) or _name(s.id) in net.stops or len(net.stops) >= MAX_STOPS:
            raise DrawingError(f"Give up to {MAX_STOPS} stops with distinct identifiers.")
        _number(s.x, "the easting in metres", -1e8, 1e8)
        _number(s.y, "the northing in metres", -1e8, 1e8)
        if s.name != "":
            _name(s.name)
        net.stops[s.id] = s
    if not net.stops:
        raise DrawingError("Give at least one stop with coordinates.")
    found = {}
    calls = 0
    for t in trips:
        if not isinstance(t, Trip) or len(found) >= MAX_TRIPS:
            raise DrawingError(f"Give up to {MAX_TRIPS} trips for one day.")
        if not all(isinstance(v, (tuple, list)) for v in (t.stops, t.arrivals, t.departures)):
            raise DrawingError("List the stops, arrivals and departures of each trip.")
        calls += len(t.stops)
        if calls > MAX_CALLS:
            raise DrawingError("Shorten the timetable or increase the headway.")
        if not all(isinstance(v, (set, frozenset)) for v in (t.no_pickup, t.no_drop)):
            raise DrawingError("Give the restricted stop positions as sets of indices.")
        t = replace(t, stops=tuple(t.stops), arrivals=tuple(t.arrivals),
                    departures=tuple(t.departures), no_pickup=frozenset(t.no_pickup),
                    no_drop=frozenset(t.no_drop))
        _valid_trip(t, net.stops)
        if t.id in found:
            raise DrawingError("Give each trip a different identifier.")
        found[t.id] = t
    net.trips = tuple(found.values())
    seen = set()
    for link in transfers:
        if not isinstance(link, Transfer) or _name(link.start) not in net.stops \
                or _name(link.end) not in net.stops:
            raise DrawingError("Choose both ends of each walk from the stops.")
        a, b = link.start, link.end
        if (a, b) in seen or len(seen) >= MAX_LINKS:
            raise DrawingError(f"Give up to {MAX_LINKS} distinct directed transfers.")
        seen.add((a, b))
        if link.seconds is not None:
            _integer(link.seconds, "the transfer time")
        if a == b:
            net.change[a] = link.seconds
        elif link.seconds is not None:
            net.walks.setdefault(a, []).append((b, link.seconds))
    _index(net)
    return net


def typed(stops: Iterable[Stop], lines: Iterable[Line],
          transfers: Iterable[Transfer] = ()) -> Network:
    """Enter one or more departure patterns, including both directions of a line."""
    def runs() -> Iterator[Trip]:
        for n, line in enumerate(lines):
            if not isinstance(line, Line) or not isinstance(line.stops, (tuple, list)) \
                    or not isinstance(line.times, (tuple, list)) \
                    or not 2 <= len(line.stops) == len(line.times) <= MAX_STOPS:
                raise DrawingError("List at least two stops and one clock time for each.")
            times = tuple(map(seconds, line.times))
            gap, end = 1, times[0] + 1
            if line.headway is not None or line.end is not None:
                gap = _integer(line.headway, "the headway in seconds", 1)
                end = seconds(line.end)
                if end <= times[0]:
                    raise DrawingError("End the service after its first departure.")
            for start in range(times[0], end, gap):
                when = tuple(v + start - times[0] for v in times)
                yield Trip(f"{n}@{start}", line.line, tuple(line.stops), when, when)
    net = network(stops, runs(), transfers)
    if not net.trips:
        raise DrawingError("Give at least one line with times.")
    return net


# GTFS Schedule Reference, file and field names. Only fixed basenames are ever opened.
_TABLES = ("calendar", "calendar_dates", "stops", "trips", "stop_times", "frequencies",
           "transfers", "routes")
_WEEK = "monday tuesday wednesday thursday friday saturday sunday".split()


def _files(source: str | Path | bytes) -> dict[str, bytes]:
    files = {}
    remaining = MAX_UNPACKED
    if not isinstance(source, bytes):
        path = Path(source)
        if path.is_dir():
            for key in _TABLES:
                f = path / (key + ".txt")
                if f.is_symlink() or (f.exists() and not f.is_file()):
                    raise DrawingError("Use ordinary files in the GTFS folder.")
                if f.exists():
                    if f.stat().st_size > remaining:
                        raise DrawingError("Use a smaller GTFS folder.")
                    with f.open("rb") as stream:
                        files[key] = stream.read(remaining + 1)
                    remaining -= len(files[key])
                    if remaining < 0:
                        raise DrawingError("Use a smaller GTFS folder.")
            return files
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise DrawingError("Choose a GTFS folder or a zip up to 64 MB.")
        with path.open("rb") as stream:
            source = stream.read(MAX_BYTES + 1)
    if len(source) > MAX_BYTES or source.count(b"PK\x01\x02") > 512:
        raise DrawingError("Use a GTFS zip up to 64 MB with at most 512 entries.")
    with zipfile.ZipFile(io.BytesIO(source)) as archive:
        wanted = [f for f in archive.infolist() if f.filename in {k + ".txt" for k in _TABLES}]
        if sum(f.file_size for f in wanted) > remaining:
            raise DrawingError("Use a GTFS zip whose tables have at most 300 MB.")
        for f in wanted:
            key = f.filename[:-4]
            if key in files or f.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise DrawingError("Use one ordinary zip entry per GTFS table.")
            with archive.open(f) as stream:
                files[key] = stream.read(remaining + 1)
            remaining -= len(files[key])
            if remaining < 0 or len(files[key]) != f.file_size:
                raise DrawingError("Check the size of the GTFS zip entries.")
    return files


def _rows(files: dict[str, bytes], bad: Counter[str], key: str, columns: str,
          rejected: set[str] | None = None, skip: set[str] | None = None
          ) -> Iterator[dict[str, str]]:
    """``rejected`` gets the trips of broken rows. Rows of the trips in ``skip`` are passed over."""
    if key not in files:
        return
    trip = None
    stream = io.BytesIO(files[key])
    header = []
    for i in range(MAX_ROWS + 2):
        line = stream.readline(65537)
        if not line:
            if not header:
                raise DrawingError(f"Give {key}.txt a header row.")
            return
        if len(line) > 65536 or i > MAX_ROWS:
            raise DrawingError(f"Shorten the rows or reduce the size of {key}.txt.")
        cells = []
        try:
            text = line.decode("utf-8-sig" if not i else "utf-8")
            if '"' in text:
                inside = text.split('"')[1::2]
                if '""' in text or len(inside) * 2 != text.count('"') or any(
                        "," in v for v in inside):
                    cells = next(csv.reader([text], strict=True))
                else:  # quotes round plain words, which is much quicker without the reader
                    cells = text.replace('"', "").split(",")
            else:
                cells = text.split(",")
                if text.isspace():
                    raise ValueError
            if trip is not None and len(cells) == len(header) and cells[trip].strip() in skip:
                continue
            cells = [c.strip() for c in cells]
            if not i:
                if not set(columns.split()) <= set(cells) or len(set(cells)) != len(cells) \
                        or len(cells) > 128:
                    raise ValueError
                header = cells
                trip = header.index("trip_id") if skip else None
                continue
            if len(cells) != len(header) or any(len(c) > 256 for c in cells):
                raise ValueError
        except (ValueError, csv.Error, StopIteration) as exc:
            if not i:
                raise DrawingError(f"Check the column names in {key}.txt.") from exc
            bad[key] += 1
            if rejected is not None and len(cells) > header.index("trip_id"):
                rejected.add(cells[header.index("trip_id")])
            continue
        yield dict(zip(header, cells))


def _date(value: str) -> date:
    if not re.fullmatch("[0-9]{8}", value):
        raise ValueError
    return date.fromisoformat(value)


def _services(files: dict[str, bytes], bad: Counter[str], day: date) -> set[str]:
    active, known, changed = set(), set(), set()
    for r in _rows(files, bad, "calendar", "service_id start_date end_date " + " ".join(_WEEK)):
        try:
            key = _name(r["service_id"])
            start, end = _date(r["start_date"]), _date(r["end_date"])
            if start > end or key in known or any(r[d] not in ("0", "1") for d in _WEEK):
                raise ValueError
            known.add(key)
            if start <= day <= end and r[_WEEK[day.weekday()]] == "1":
                active.add(key)
        except (DrawingError, ValueError):
            bad["calendar"] += 1
    for r in _rows(files, bad, "calendar_dates", "service_id date exception_type"):
        try:
            key, when = _name(r["service_id"]), _date(r["date"])
            if r["exception_type"] not in ("1", "2"):
                raise ValueError
            if when == day:
                if key in changed:
                    raise ValueError
                changed.add(key)
                if r["exception_type"] == "1":
                    active.add(key)
                else:
                    active.discard(key)
        except (DrawingError, ValueError):
            bad["calendar_dates"] += 1
    return active


def _stops(files: dict[str, bytes], bad: Counter[str], radius: float,
           at: tuple[float, float] | None = None) -> dict[str, Stop]:
    stops = {}
    for r in _rows(files, bad, "stops", "stop_id stop_lat stop_lon"):
        if r.get("location_type", "") not in ("", "0"):
            continue
        try:
            key = _name(r["stop_id"])
            name = _name(r.get("stop_name") or key)
            lat = _number(float(r["stop_lat"]), "latitude", -90, 90)
            lon = _number(float(r["stop_lon"]), "longitude", -180, 180)
            if key in stops:
                raise ValueError
        except (ValueError, DrawingError):
            bad["stops"] += 1
            continue
        if len(stops) >= MAX_STOPS:
            raise DrawingError("Reduce the number of stops in this feed.")
        if not stops:
            lat0, lon0 = at or (lat, lon)
        # Local equirectangular map about the first platform. No walks inferred from it.
        x = radius * math.radians(lon - lon0) * math.cos(math.radians(lat0))
        stops[key] = Stop(key, x, radius * math.radians(lat - lat0), name)
    return stops


def _transfers(files: dict[str, bytes], bad: Counter[str], stops: dict[str, Stop],
               default_walk: int) -> Iterator[Transfer]:
    seen = set()
    for r in _rows(files, bad, "transfers", "from_stop_id to_stop_id transfer_type"):
        a, b, kind = r["from_stop_id"], r["to_stop_id"], r["transfer_type"] or "0"
        try:
            if (a, b) in seen or a not in stops or b not in stops \
                    or kind not in ("0", "1", "2", "3") or any(r.get(k) for k in (
                        "from_route_id", "to_route_id", "from_trip_id", "to_trip_id")):
                raise ValueError
            value = r.get("min_transfer_time")
            if kind == "2" and not value:
                raise ValueError
            delay = _integer(int(value), "transfer time") if value else default_walk
            seen.add((a, b))
            yield Transfer(a, b, None if kind == "3" else delay)
        except (DrawingError, ValueError):
            bad["transfers"] += 1


def _kind(code: str) -> str:
    """GTFS route types, the basic ones and the longer European list."""
    n = int(code) if code.isdecimal() else 3
    for low, high, kind in ((0, 0, "tram"), (1, 1, "metro"), (2, 2, "rail"), (4, 4, "ferry"),
                            (5, 5, "tram"), (12, 12, "metro"), (100, 199, "rail"),
                            (400, 499, "metro"), (900, 999, "tram"), (1000, 1299, "ferry")):
        if low <= n <= high:
            return kind
    return "bus"


def _lines(files: dict[str, bytes], bad: Counter[str]) -> tuple[dict[str, str], dict[str, str]]:
    """The names that passengers know, and the kind by name. Two lines with one name keep their
    identifiers too."""
    names, kinds = {}, {}
    for r in _rows(files, bad, "routes", "route_id"):
        label = r.get("route_short_name") or r.get("route_long_name") or r["route_id"]
        try:
            names[_name(r["route_id"])] = _name(label)
            kinds[r["route_id"]] = _kind(r.get("route_type", ""))
        except DrawingError:
            bad["routes"] += 1
    often = Counter(names.values())
    names = {k: v if often[v] == 1 else f"{v} ({k})"[:256] for k, v in names.items()}
    return names, {names[k]: v for k, v in kinds.items() if k in names}


def _between(rows: list[tuple], stops: dict[str, Stop]) -> list[tuple] | None:
    """Stops without times get them from the timed stops around, by the distance between."""
    timed = [n for n, r in enumerate(rows) if r[2] is not None]
    if not timed or timed[0] != 0 or timed[-1] != len(rows) - 1:
        return None
    rows = list(rows)
    for a, b in zip(timed, timed[1:]):
        at = [stops[r[1]] for r in rows[a:b + 1]]
        far = [0.0]
        for s, t in zip(at, at[1:]):
            far.append(far[-1] + math.hypot(t.x - s.x, t.y - s.y))
        start, end = rows[a][3], rows[b][2]
        for n in range(a + 1, b):
            part = far[n - a] / far[-1] if far[-1] else (n - a) / (b - a)
            when = start + round(part * (end - start))
            rows[n] = (*rows[n][:2], when, when, *rows[n][4:])
    return rows


def walks(stops: Iterable[Stop], reach: float, listed: Iterable[Transfer] = ()
          ) -> Iterator[Transfer]:
    """The listed changes, and a walk both ways between all other stops within reach metres."""
    _number(reach, "the walk between stops in metres", 0, 2000)
    stops = list(stops)
    seen = set()
    for link in listed:
        seen.add((link.start, link.end))
        yield link
    if not reach or len(stops) < 2:
        return
    points = shapely.points([(s.x, s.y) for s in stops])
    a, b = shapely.STRtree(points).query(points, predicate="dwithin", distance=reach / DETOUR)
    far = shapely.distance(points[a], points[b])
    for i, j, m in sorted(zip(a.tolist(), b.tolist(), far.tolist())):
        if i != j and (stops[i].id, stops[j].id) not in seen:
            yield Transfer(stops[i].id, stops[j].id, math.ceil(m * DETOUR / WALK))


def _runs(files: dict[str, bytes], bad: Counter[str], stops: dict[str, Stop],
          active: set[str], notes: list[str], labels: dict[str, str]) -> Iterator[Trip]:
    routes = {}
    for r in _rows(files, bad, "trips", "route_id service_id trip_id"):
        try:
            trip, line, service = map(_name, (r["trip_id"], r["route_id"], r["service_id"]))
            if trip in routes:
                raise ValueError
        except (DrawingError, ValueError):
            bad["trips"] += 1
            continue
        if len(routes) >= MAX_TRIPS:
            raise DrawingError("Reduce the number of trips in the feed.")
        routes[trip] = labels.get(line, line) if service in active else None

    periods = defaultdict(list)
    approximate = False
    rejected = set()
    columns = "trip_id start_time end_time headway_secs"
    for r in _rows(files, bad, "frequencies", columns, rejected):
        key = r["trip_id"]
        try:
            if key not in routes:
                raise ValueError
            spans = periods[key]  # A damaged frequency row must not create a scheduled trip.
            a, b = seconds(r["start_time"]), seconds(r["end_time"])
            gap = _integer(int(r["headway_secs"]), "headway", 1)
            exact = r.get("exact_times") or "0"
            if b <= a or exact not in ("0", "1"):
                raise ValueError
            approximate |= exact == "0"
            spans.append((a, b, gap))
        except (DrawingError, ValueError):
            bad["frequencies"] += 1
    if approximate:
        notes.append("Approximate frequencies use even departures from the period start.")

    calls = defaultdict(list)
    invalid = set()
    columns = "trip_id stop_id stop_sequence arrival_time departure_time"
    idle = {key for key, line in routes.items() if line is None}
    for r in _rows(files, bad, "stop_times", columns, invalid, idle):
        key, stop = r["trip_id"], r["stop_id"]
        if key in idle:
            continue
        try:
            if key not in routes or stop not in stops:
                raise ValueError
            i = _integer(int(r["stop_sequence"]), "stop sequence", 0, 2**31 - 1)
            a, d = r["arrival_time"], r["departure_time"]
            a, d = (seconds(a or d), seconds(d or a)) if a or d else (None, None)
            pick, drop = r.get("pickup_type") or "0", r.get("drop_off_type") or "0"
            if (a is not None and a > d) or {pick, drop} - {"0", "1", "2", "3"}:
                raise ValueError
            calls[key].append((i, stop, a, d, pick != "0", drop != "0"))
        except (DrawingError, ValueError):
            bad["stop_times"] += 1
            if key in routes:
                invalid.add(key)

    guessed = 0
    for key, line in routes.items():
        if line is None or key in invalid:
            continue
        rows = sorted(calls.pop(key, []), key=lambda r: r[0])
        blank = sum(r[2] is None for r in rows)
        if blank:
            rows = _between(rows, stops) or []
        if not 2 <= len(rows) <= MAX_STOPS or len({r[0] for r in rows}) != len(rows):
            bad["trips"] += 1
            continue
        _, names, arr, dep, no_pick, no_drop = zip(*rows)
        t = Trip(key, line, names, arr, dep, frozenset(i for i, v in enumerate(no_pick) if v),
                 frozenset(i for i, v in enumerate(no_drop) if v))
        try:
            _valid_trip(t, stops)
        except DrawingError:
            bad["trips"] += 1
            continue
        guessed += blank
        if key not in periods:
            if key not in rejected:
                yield t
            continue
        last = 0
        for a, b, gap in sorted(periods[key]):
            if a < last or arr[0] + a < dep[0] or a + (b - a - 1) // gap * gap + dep[-1] \
                    - dep[0] > MAX_TIME:
                bad["frequencies"] += 1
                continue
            last = b
            for start in range(a, b, gap):
                shift = start - dep[0]
                yield replace(t, id=f"{key}@{start}", arrivals=tuple(v + shift for v in arr),
                              departures=tuple(v + shift for v in dep))
    if guessed:
        notes.append(f"{guessed} stops have no times in the file. They were put in between the "
                     "timed stops by distance.")


def read(source: str | Path | bytes, day: date, *, default_walk: int = 0,
         radius: float = 6_371_000, near: float = 0,
         at: tuple[float, float] | None = None,
         window: tuple[int, int] | None = None) -> Network:
    """Read a folder, zip path or zip bytes. Assumed sphere radius in m, walk fallback in s.
    People also walk between stops up to near metres apart, 0 for listed changes only.
    at: latitude and longitude of the middle of the map, or else the first stop.
    window: keep only trips that are on their way between these two times."""
    if type(day) is not date:
        raise DrawingError("Choose a service date for the timetable.")
    _integer(default_walk, "the default walk in seconds")
    _number(radius, "the assumed Earth radius in metres", 1, 7e6)
    try:
        files = _files(source)
    except (OSError, ValueError, TypeError, RuntimeError, EOFError, zipfile.BadZipFile,
            zlib.error) as exc:
        raise DrawingError("Open an undamaged GTFS folder or zip.") from exc
    if not {"stops", "trips", "stop_times"} <= files.keys() or not (
            {"calendar", "calendar_dates"} & files.keys()):
        raise DrawingError("Include stops, trips, stop times and a service calendar at the root.")
    bad = Counter()
    active = _services(files, bad, day)
    stops = _stops(files, bad, radius, at)
    notes = [f"Service on {day}. Local spherical map with radius {radius:g} m.",
             f"Changes listed without a time take {default_walk} s."
             + (f" People walk up to {near:g} m to another stop." if near else "")]
    labels, kinds = _lines(files, bad)
    runs = _runs(files, bad, stops, active, notes, labels)
    if window:
        runs = (t for t in runs if t.departures[0] <= window[1] and t.arrivals[-1] >= window[0])
    net = network(stops.values(), runs,
                  walks(stops.values(), near, _transfers(files, bad, stops, default_walk)))
    net.damaged, net.notes, net.kinds = bad, notes, kinds
    if not net.trips:
        notes.append("No usable trips on this service date.")
    return net


@dataclass(frozen=True)
class Leg:
    start: str
    end: str
    depart: int
    arrive: int
    trip: str | None = None  # None for a walk
    line: str | None = None


@dataclass(frozen=True)
class Journey:
    depart: int
    arrive: int
    legs: tuple[Leg, ...]

    @property
    def rides(self) -> int:
        return sum(leg.trip is not None for leg in self.legs)


@dataclass(frozen=True, slots=True)
class _Label:
    time: int
    previous: "_Label | None" = None
    leg: Leg | None = None

    def journey(self) -> Journey:
        legs = []
        current = self
        while current.leg is not None:
            legs.append(current.leg)
            current = current.previous
        return Journey(current.time, self.time, tuple(reversed(legs)))


def _stop(net: Network, key: str) -> None:
    if _name(key) not in net.stops:
        raise DrawingError("Choose a stop in this network.")


def _walk(net: Network, reached: dict[str, _Label], ready: dict[str, _Label],
          seeds: dict[str, _Label], initial: bool, trace: bool) -> dict[str, _Label]:
    """Close walking paths after each round. Arrival and permission to board can differ."""
    marked = {}
    queue = []
    for s, label in seeds.items():
        delay = 0 if initial else net.change.get(s, 0)
        if delay is not None and (s not in ready or label.time + delay < ready[s].time):
            ready[s] = marked[s] = (_Label(label.time + delay, label.previous, label.leg)
                                    if delay else label)
        if s in net.walks:
            heappush(queue, (label.time, s))
    while queue:
        time, s = heappop(queue)
        if time != reached[s].time:
            continue
        for end, cost in net.walks[s]:
            arrival = time + cost
            if end in ready and ready[end].time <= arrival:
                continue
            label = (_Label(arrival, reached[s], Leg(s, end, time, arrival)) if trace
                     else _Label(arrival))
            ready[end] = marked[end] = label
            if end not in reached or arrival < reached[end].time:
                reached[end] = label
                if end in net.walks:
                    heappush(queue, (arrival, end))
    return marked


def _search(net: Network, origin: str, start: int, target: str | None = None,
            exact_first: bool = False) -> tuple[dict[str, _Label], list[Journey]]:
    """RAPTOR. Mark only improved boarding times and scan each affected pattern once."""
    reached = {origin: _Label(start)}
    ready = {}
    trace = target is not None
    marked = _walk(net, reached, ready, reached.copy(), True, trace)
    options = [reached[target].journey()] if target in reached else []
    if exact_first:
        # Access on foot can only board at this event. Later arrivals by bus may
        # transfer after the window, even at a platform also reachable on foot.
        reached, ready = {}, {}
    while marked:
        patterns = {}
        for s in marked:
            for p, i in net._at.get(s, ()):
                if p not in patterns or i < patterns[p]:
                    patterns[p] = i
        seeds = {}
        for p, first in patterns.items():
            pattern = net._patterns[p]
            trips = pattern.trips
            stops = trips[0].stops
            bus, board, previous = None, first, None
            for i in range(first, len(stops)):
                s = stops[i]
                if bus is not None and i not in bus.no_drop:
                    arrival = bus.arrivals[i]
                    if s not in reached or arrival < reached[s].time:
                        if trace:
                            leg = Leg(stops[board], s, bus.departures[board], arrival,
                                      bus.id, bus.line)
                            label = _Label(arrival, previous, leg)
                        else:
                            label = _Label(arrival)
                        reached[s] = seeds[s] = label
                if s not in marked or i in trips[0].no_pickup:
                    continue
                time = marked[s].time
                # A tie can still catch an earlier trip that reaches the next stop sooner.
                if bus is not None and (time > bus.departures[i] or bus is trips[0]):
                    continue
                times = pattern.departures[i]
                index = bisect_left(times, time)
                if index < len(trips) and (not exact_first or times[index] == time):
                    bus, board, previous = trips[index], i, marked[s]
        exact_first = False
        marked = _walk(net, reached, ready, seeds, False, trace)
        if target in reached and (not options or reached[target].time < options[-1].arrive):
            options.append(reached[target].journey())
    return reached, options


def earliest(net: Network, origin: str, start: str | int) -> dict[str, int]:
    """Absolute arrival seconds for every reachable stop, including the origin."""
    _stop(net, origin)
    return {s: v.time for s, v in _search(net, origin, seconds(start))[0].items()}


def fastest(net: Network, origin: str, target: str, start: str | int) -> Journey | None:
    """One earliest arrival, preferring fewer boardings on a tie."""
    _stop(net, origin)
    _stop(net, target)
    options = _search(net, origin, seconds(start), target)[1]
    return options[-1] if options else None


def _window(start: str | int, end: str | int) -> tuple[int, int]:
    a, b = seconds(start), seconds(end)
    if b <= a:
        raise DrawingError("End the departure window after it begins.")
    return a, b


def _events(net: Network, origin: str, a: int, b: int) -> tuple[dict[str, _Label], set[int]]:
    access = {origin: _Label(0)}
    _walk(net, access, {}, access.copy(), True, True)
    events = set()
    for s, label in access.items():
        for p, i in net._at.get(s, ()):
            times = net._patterns[p].departures[i]
            lo, hi = bisect_left(times, a + label.time), bisect_left(times, b + label.time)
            events.update(t - label.time for t in times[lo:hi])
    return access, events


def journeys(net: Network, origin: str, target: str, start: str | int,
             end: str | int) -> list[Journey]:
    """All distinct Pareto choices by departure, arrival and rides in [start, end).

    Leave just in time for the first bus after shortest access walks. Equal outcomes
    have one representative. A pure walk is shown once, at the start of the window.
    """
    _stop(net, origin)
    _stop(net, target)
    a, b = _window(start, end)
    access, events = _events(net, origin, a, b)
    out, best = [], {}
    if target in access:
        walk = access[target].journey()
        out.append(Journey(a, a + walk.arrive, tuple(
            replace(leg, depart=leg.depart + a, arrive=leg.arrive + a) for leg in walk.legs)))
    for time in sorted(events, reverse=True):
        for trip in _search(net, origin, time, target, True)[1]:
            k = trip.rides
            if k and all(r > k or arrival > trip.arrive for r, arrival in best.items()):
                out.append(trip)
                best[k] = trip.arrive
    return sorted(out, key=lambda j: (j.depart, j.arrive))


@dataclass(frozen=True)
class Travel:
    median: float | None
    p90: int | None
    reached: int


@dataclass
class Profile:
    origin: str
    departures: range
    times: dict[str, Travel]


def profile(net: Network, origin: str, start: str | int, end: str | int, step: int = 60,
            progress: Callable[[int, int], bool | None] | None = None) -> Profile:
    """Travel seconds over evenly sampled departures including initial waits.

    An unreachable sample ranks above any finite time. None means the percentile
    is unreachable. Median averages the middle pair, p90 uses nearest rank.
    Return False from progress(completed, total) to cancel between searches.
    """
    _stop(net, origin)
    a, b = _window(start, end)
    departures = range(a, b, _integer(step, "the sampling interval in seconds", 1))
    if len(departures) * len(net.stops) > MAX_SAMPLES:
        raise DrawingError("Shorten the departure window or increase the sampling interval.")
    samples = {s: [] for s in net.stops}
    # Until the next first boarding is missed, every transit arrival stays the same.
    # Search at the latest sample in each group, then compare with walking at each sample.
    access, events = _events(net, origin, a, b)
    cuts = {(event - a) // step + 1 for event in events}
    left = 0
    for right in sorted(cuts | {len(departures)}):
        if progress is not None and progress(left, len(departures)) is False:
            raise DrawingError("The travel time search was stopped.")
        group = departures[left:right]
        for s, label in _search(net, origin, group[-1])[0].items():
            if s in access:
                walk = access[s].time
                samples[s].extend(min(walk, label.time - t) for t in group)
            else:
                samples[s].extend(label.time - t for t in group)
        left = right
    times = {}
    n = len(departures)
    rank = (9 * n + 9) // 10
    for s, values in samples.items():
        values.sort()
        middle = (values[(n - 1) // 2] + values[n // 2]) / 2 if len(values) > n // 2 else None
        times[s] = Travel(middle, values[rank - 1] if len(values) >= rank else None, len(values))
    if progress is not None:
        progress(n, n)
    return Profile(origin, departures, times)


@dataclass(frozen=True)
class Change:
    stop: str
    before: Travel
    after: Travel
    outcome: str
    saved: float | None  # median seconds, negative if slower


def compare(before: Profile, after: Profile) -> list[Change]:
    """Compare like departure samples, retaining even added and removed destinations."""
    if before.origin != after.origin or before.departures != after.departures:
        raise DrawingError("Compare the same origin and departure times.")
    missing = Travel(None, None, 0)
    out = []
    for s in sorted(before.times.keys() | after.times.keys()):
        old, new = before.times.get(s, missing), after.times.get(s, missing)
        saved = None
        if old.median is None:
            result = "unreachable" if new.median is None else "gained access"
        elif new.median is None:
            result = "lost access"
        else:
            saved = old.median - new.median
            result = "faster" if saved > 0 else "slower" if saved < 0 else "unchanged"
        out.append(Change(s, old, new, result, saved))
    return out


def vehicles(net: Network, turnaround: int = 0, near: float = 0) -> dict[str, int]:
    """Minimum scheduled path cover per line, with changes only at matching terminals.

    In the bipartite matching of finishes to starts, process starts in time order.
    At each terminal any available finish can serve every later start there, so
    taking one now never reduces the maximum matching. Each unmatched start needs a bus.
    Ends of one line up to near metres apart are one terminal: the two sides of a street.
    """
    _number(near, "the size of a terminal in metres", 0, 2000)
    ends = defaultdict(set)
    for trip in net.trips:
        ends[trip.line] |= {trip.stops[0], trip.stops[-1]}
    same = {}
    for line, keys in ends.items():
        places = []
        for s in sorted(keys):
            at = net.stops[s]
            first = next((p for p in places if math.hypot(p.x - at.x, p.y - at.y) <= near), None)
            if first is None:
                places.append(at)
            same[line, s] = (first or at).id
    _integer(turnaround, "the turnaround in seconds")
    available = defaultdict(list)
    fleet = Counter()
    for trip in sorted(net.trips, key=lambda t: t.departures[0]):
        heap = available[trip.line, same[trip.line, trip.stops[0]]]
        if heap and heap[0] <= trip.departures[0]:
            heappop(heap)
        else:
            fleet[trip.line] += 1
        heappush(available[trip.line, same[trip.line, trip.stops[-1]]],
                 trip.arrivals[-1] + turnaround)
    return dict(fleet)


def headway(load: float, capacity: int) -> int:
    """Largest whole-second interval supplying load passengers per hour in one direction."""
    _number(load, "the hourly passenger load", 1e-6, 1e9)
    _integer(capacity, "the capacity", 1, 1_000_000)
    gap = math.floor(3600 * capacity / load)
    if gap < 1:
        raise DrawingError("Increase the capacity to carry this load at one-second intervals.")
    return gap


@dataclass(frozen=True)
class Demand:
    start: str
    end: str
    time: str | int
    people: int
    line: str | None = None  # None takes the first direct service with space


@dataclass(frozen=True)
class Visit:
    trip: str
    line: str
    stop: str
    position: int
    arrival: float
    departure: float
    boarded: int
    alighted: int
    load: int
    refused: int


@dataclass
class Simulation:
    capacity: int | dict[str, int]
    requested: int
    completed: int
    waiting: dict[tuple[str, str], int]
    visits: list[Visit]
    peak: dict[str, int]
    fleet: dict[str, int]
    # For each repeated pattern and position, the actual sorted departure gaps in seconds.
    gaps: dict[tuple[str, tuple[str, ...], int], tuple[float, ...]]
    bunched: dict[str, int]
    notes: list[str]

    @property
    def left_behind(self) -> int:
        return sum(self.waiting.values())


@dataclass
class _Queue:
    time: int
    end: str
    people: int
    line: str | None


def simulate(net: Network, demand: Iterable[Demand], capacity: int | dict[str, int], *,
             boarding: float | dict[str, float] = 0, variation: float = 0, seed: int = 0,
             bunch_ratio: float = 0.5, turnaround: int = 0) -> Simulation:
    """One service day. All operating defaults are assumptions, not prescribed values.

    A stop opens for boarding at the later of arrival and scheduled departure. Each
    segment's running time gets an independent uniform fractional change. A short gap
    is one below bunch_ratio times the corresponding scheduled gap in sorted order.
    Capacity and boarding may be given for each line.
    """
    names = {t.line for t in net.trips}
    room, slow = ({n: v.get(n) for n in names} if isinstance(v, dict) else dict.fromkeys(names, v)
                  for v in (capacity, boarding))
    for v in room.values():
        _integer(v, "the bus capacity", 1, 1_000_000)
    for v in slow.values():
        _number(v, "seconds to board one passenger", 0, 3600)
    _number(variation, "the fractional running time variation", 0, 1)
    _number(bunch_ratio, "the short gap ratio", 0, 1)
    rng = random.Random(_integer(seed, "the seed", 0, 2**63 - 1))
    fleet = vehicles(net, turnaround)
    waiting = defaultdict(list)
    requested = 0
    for i, q in enumerate(demand):
        if i >= MAX_LINKS or not isinstance(q, Demand):
            raise DrawingError(f"Give up to {MAX_LINKS} passenger groups.")
        _stop(net, q.start)
        _stop(net, q.end)
        if q.start == q.end or (q.line is not None and _name(q.line) not in fleet):
            raise DrawingError("Choose different stops and a line in service.")
        requested += _integer(q.people, "the passenger count", 1, 1_000_000)
        waiting[q.start].append(_Queue(seconds(q.time), q.end, q.people, q.line))
    for queue in waiting.values():
        queue.sort(key=lambda q: q.time)

    events, visits = [], []
    onboard = defaultdict(Counter)
    stops = {}
    clocks = defaultdict(list)
    peak = dict.fromkeys(fleet, 0)
    for n, t in enumerate(net.trips):
        heappush(events, (t.departures[0], n, 0, t.arrivals[0]))
        pattern = t.stops, t.no_drop
        if pattern not in stops:
            positions = defaultdict(list)
            for i, s in enumerate(t.stops):
                if i not in t.no_drop:
                    positions[s].append(i)
            stops[pattern] = positions
    completed = 0
    while events:
        time, n, i, arrival = heappop(events)
        t = net.trips[n]
        s = t.stops[i]
        aboard = onboard[n]
        alighted = aboard.pop(i, 0)
        completed += alighted
        load = aboard.total()
        boarded = refused = 0
        last = i == len(t.stops) - 1
        if not last and i not in t.no_pickup and waiting.get(s):
            positions = stops[t.stops, t.no_drop]
            queue = waiting[s]
            for q in queue:
                if q.time > time:
                    break
                if q.line is not None and q.line != t.line:
                    continue
                where = positions.get(q.end, ())
                j = bisect_left(where, i + 1)
                if j == len(where):
                    continue
                count = min(q.people, room[t.line] - load)
                if count:
                    aboard[where[j]] += count
                    boarded += count
                    load += count
                    q.people -= count
                refused += q.people
            if boarded:
                waiting[s] = [q for q in queue if q.people]
        departure = time + boarded * slow[t.line]
        peak[t.line] = max(peak[t.line], load)
        visits.append(Visit(t.id, t.line, s, i, arrival, departure, boarded, alighted, load,
                            refused))
        if not last:
            clocks[t.line, t.stops, i].append((t.departures[i], departure))
            run = t.arrivals[i + 1] - t.departures[i]
            at = departure + run * (1 + rng.uniform(-variation, variation))
            heappush(events, (max(at, t.departures[i + 1]), n, i + 1, at))
        else:
            del onboard[n]

    gaps, bunched = {}, Counter()
    for key, pairs in clocks.items():
        if len(pairs) > 1:
            planned, actual = map(sorted, zip(*pairs))
            gaps[key] = tuple(b - a for a, b in zip(actual, actual[1:]))
            bunched[key[0]] += sum(g < bunch_ratio * (b - a)
                                   for g, a, b in zip(gaps[key], planned, planned[1:]))
    left = Counter()
    for s, queue in waiting.items():
        for q in queue:
            left[s, q.end] += q.people
    shown = [" to ".join(f"{v:g}" for v in sorted({min(d.values()), max(d.values())})) if d else "-"
             for d in (room, slow)]
    notes = [f"Capacity {shown[0]}, boarding {shown[1]} s each, turnaround {turnaround} s.",
             f"Uniform running time variation +/-{variation:.1%}, seed {seed}.",
             f"Short gaps are below {bunch_ratio:.0%} of planned gaps at the same position.",
             "Direct passengers only. Fleet assumes scheduled times and matching terminals."]
    return Simulation(capacity, requested, completed, dict(left), visits, peak, fleet, gaps,
                      dict(bunched), notes)


def draw(net: Network, travel: Profile, day: Simulation, *,
         bands: tuple[int, int] = (900, 1800)) -> Drawing:
    """Peak segment loads and median stop times. Band limits in seconds are display choices."""
    if not isinstance(bands, (list, tuple)) or len(bands) != 2 \
            or _integer(bands[0], "the first band", 1) >= _integer(bands[1], "the second band", 1):
        raise DrawingError("Give two increasing time band limits in seconds.")
    if travel.times.keys() != net.stops.keys() or day.peak.keys() != {t.line for t in net.trips}:
        raise DrawingError("Use a profile and simulation from the same network.")
    xy = {s.id: (s.x, s.y) for s in net.stops.values()}
    xs, ys = zip(*xy.values())
    pad = max(1, (max(xs) - min(xs)) * 0.06, (max(ys) - min(ys)) * 0.06)
    out = Drawing((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad),
                  "Public transport from " + travel.origin,
                  colors={"BUS": 5, "FULL": 1, "NEAR": 3, "MIDDLE": 30, "FAR": 6, "NO-MEDIAN": 8})
    trips = {t.id: t for t in net.trips}
    loads, boards = Counter(), Counter()
    for visit in day.visits:
        if visit.trip not in trips:
            raise DrawingError("Simulate the same trips that are to be drawn.")
        t = trips[visit.trip]
        boards[t.line] += visit.boarded
        if visit.position + 1 < len(t.stops):
            segment = t.line, visit.stop, t.stops[visit.position + 1]
            loads[segment] = max(loads[segment], visit.load)
    for (line, a, b), load in sorted(loads.items(), key=lambda item: item[1]):
        room = day.capacity[line] if isinstance(day.capacity, dict) else day.capacity
        full = load == room
        out.line([xy[a], xy[b]], "FULL" if full else "BUS", "#bc3328" if full else "#24538d",
                 width=0.32 + 1.4 * load / room)

    colours = [("NEAR", "#208360"), ("MIDDLE", "#cf8419"), ("FAR", "#7747a2"),
               ("NO-MEDIAN", "#8895a0")]
    counts = [0] * 4
    for s, point in xy.items():
        value = travel.times[s].median
        index = 3 if value is None else bisect_left(bands, value)
        counts[index] += 1
        layer, colour = colours[index]
        origin = s == travel.origin
        out.area(Point(*point).buffer(out.mm(1.9 if origin else 1.15)), layer, colour, "#ffffff")
        if origin or len(xy) <= 40:
            out.text((point[0], point[1] + out.mm(3.6)), net.stops[s].name or s, "STOP-NAMES",
                     size=2.3, bold=origin, halo=True)
    out.table("Median journey including waits", ["Stop colour", "Time", "Stops"], [
        ["Green", f"Up to {bands[0] / 60:g} min", counts[0]],
        ["Amber", f"Over {bands[0] / 60:g} to {bands[1] / 60:g} min", counts[1]],
        ["Purple", f"Over {bands[1] / 60:g} min", counts[2]],
        ["Grey", "No finite median", counts[3]]])
    runs = Counter(t.line for t in net.trips)
    out.table("Lines", ["Line", "Trips", "Buses", "Boarded", "Peak load", "Short gaps"], [
        [line, runs[line], day.fleet[line], boards[line], day.peak[line], day.bunched.get(line, 0)]
        for line in sorted(runs)])
    out.table("Travel seconds", ["Stop", "Name", "Median", "90th", "Reached"], [
        [s, net.stops[s].name, v.median if v.median is not None else "-",
         v.p90 if v.p90 is not None else "-", v.reached] for s, v in travel.times.items()],
        digits=1)
    out.tables[-1]["wide"] = True
    out.check(day.left_behind == 0, f"{day.completed} of {day.requested} passengers arrived",
              f"{day.left_behind} still waiting at the end of service.")
    if net.damaged:
        out.check(False, "Check damaged or unsupported records",
                  ", ".join(f"{k} ({n})" for k, n in net.damaged.items()))
    samples = travel.departures
    out.notes.extend([f"{len(samples)} departures from {samples.start} to before {samples.stop} "
                      f"every {samples.step} s after service midnight.",
                      "Thicker lines carry more people. Red segments reached capacity.",
                      "Straight links join stops. Scheduled journeys ignore capacity and delays.",
                      *net.notes, *day.notes,
                      "A transport engineer should check demand, times, transfers and fleet."])
    out.signs = ["Transport engineer"]
    return out



# Optional adapters. The host registers these when it assembles its routers and project book.
def _scenario(data: dict, archive: bytes | None = None) -> tuple[Network, Simulation]:
    try:
        if archive is None:
            net = typed((Stop(**s) for s in data["stops"]), (Line(**r) for r in data["lines"]),
                        (Transfer(**w) for w in data.get("transfers", [])))
        else:
            net = read(archive, date.fromisoformat(data["day"]),
                       default_walk=data.get("default_walk", 0))
        demand = (Demand(**q) for q in data.get("demand", []))
        day = simulate(net, demand, data["capacity"], **data.get("operations", {}))
    except (KeyError, ValueError, TypeError) as exc:
        raise DrawingError("Check the timetable, passenger groups and operating inputs.") from exc
    return net, day


def project_module() -> tuple[list[Fact], Module]:
    """City figures for typed services. Pass facts and module to the project's Book."""
    facts = [
        Fact("transit.stops", "Bus stops", kind="table", scale="city"),
        Fact("transit.lines", "Timetable", kind="table", scale="city"),
        Fact("transit.demand", "Passengers by stop pair", kind="table", scale="city"),
        Fact("transit.capacity", "Bus capacity", "people", low=1, high=1e6, scale="city"),
        Fact("transit.fleet", "Scheduled fleet", "buses", scale="city"),
        Fact("transit.completed", "Passengers delivered", "people", scale="city"),
        Fact("transit.waiting", "Passengers left behind", "people", scale="city")]

    def run(values: dict) -> dict:
        data = {key.removeprefix("transit."): value for key, value in values.items()}
        if int(data["capacity"]) != data["capacity"]:
            raise DrawingError("Give a whole number of passengers per bus.")
        data["capacity"] = int(data["capacity"])
        _, day = _scenario(data)
        return {"transit.fleet": (sum(day.fleet.values()), "Same terminals, no turnaround."),
                "transit.completed": (day.completed, "Direct trips at scheduled times."),
                "transit.waiting": (day.left_behind, "At the end of service.")}

    module = Module("transit.service", "Public transport",
                    ("transit.stops", "transit.lines", "transit.capacity", "transit.demand"),
                    ("transit.fleet", "transit.completed", "transit.waiting"), run,
                    basis="Scheduled path cover and first-come direct boarding",
                    review="Transport engineer")
    return facts, module


def make_router():
    """Build the optional FastAPI route. Accept zip bytes or typed rows, never a server path."""
    from fastapi import APIRouter, File, Form, UploadFile

    from ..site.api import answer

    router = APIRouter()

    @router.post("/api/transit")
    def transit(settings: str = Form(..., max_length=1_000_000),
                file: UploadFile | None = File(None), kind: str = Form(""),
                title: str = Form(""), date: str = Form("")):
        def make() -> Drawing:
            try:
                data = json.loads(settings)
                archive = file.file.read(MAX_BYTES + 1) if file is not None else None
                net, day = _scenario(data, archive)
                travel = profile(net, data["origin"], data["start"], data["end"],
                                 data.get("step", 60))
                return draw(net, travel, day, bands=data.get("bands", (900, 1800)))
            except (KeyError, ValueError, TypeError, RecursionError) as exc:
                raise DrawingError("Give the settings and departure window as JSON.") from exc

        return answer(make, kind, title, date)

    return router

