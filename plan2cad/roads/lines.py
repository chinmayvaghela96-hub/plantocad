"""The buses and trains of a town: how far people get with them, and how full they are.

The lines and stops come from OpenStreetMap or from a timetable file (GTFS). What a new line would
change can be drawn in. People and zones are those of ``urban.region`` and ``town``, trips and the
share of public transport those of the ministry survey there. The timetable search is ``transit``.
"""

from __future__ import annotations

import gzip
import json
import math
import re
import time
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import shapely

from ..model import DrawingError
from ..urban import grids, region
from . import demand, osm, town, transit

if TYPE_CHECKING:
    from ..site.drawing import Drawing

# What the map does not say. All of it is assumed and is told on the sheet: km/h with the halts,
# minutes between two vehicles, metres on the way for one metre straight.
SPEED = {"bus": 15.0, "tram": 18.0, "metro": 33.0, "rail": 35.0, "ferry": 10.0}
GAP = {"bus": 15.0, "tram": 10.0, "metro": 8.0, "rail": 15.0, "ferry": 20.0}
WAY = {"bus": 1.25, "tram": 1.15, "metro": 1.05, "rail": 1.05, "ferry": 1.05}
KINDS = {"bus": "bus", "trolleybus": "bus", "share_taxi": "bus", "tram": "tram",
         "light_rail": "metro", "subway": "metro", "monorail": "metro", "train": "rail",
         "ferry": "ferry"}
NAMES = {"bus": "Bus", "tram": "Tram", "metro": "Metro", "rail": "Train", "ferry": "Ferry"}
NEAR = 400.0  # metres on foot from one stop to another
TRAIN_WALK = 1.5  # people walk so much further to a train: 12 minutes and 8 to a bus (TfL, PTAL)
SUBURBAN = 8000.0  # metres between the halts, above it is a train to other towns
WIDE = 3000.0  # metres from end to end, a river or a lake that is a barrier
STARTS = 12  # homes and works for each zone, at as many times
SAMPLES = 300  # seconds between two departures that are tried
BANDS = ((15, "#1f7a54"), (30, "#7fb069"), (45, "#e3b23c"), (60, "#e08a3c"))
HERE = "\u2022 here"
NEW = "New line"
LARGEST = 10_000.0  # metres to each side that the map server is asked for
_SAMPLE = Path(__file__).parent / "sample_lines.json.gz"


@dataclass(frozen=True)
class Route:
    """One line in one direction."""

    name: str
    kind: str
    stops: tuple[str, ...]
    gap: float = 0.0  # minutes, 0 if not known
    minutes: float = 0.0  # from end to end, 0 if not known


@dataclass
class Lines:
    stops: dict[str, transit.Stop]
    routes: list[Route]
    left: int = 0  # lines of the map without their stops


@dataclass(frozen=True)
class Wish:
    reach: float = 5000.0
    start: str = "08:00"
    end: str = "09:00"
    at: tuple[float, float] = (0.0, 0.0)  # where the journeys start
    walk: float = 800.0  # metres on foot to a bus stop
    bus_gap: float = GAP["bus"]  # minutes, where the map gives none
    bus_speed: float = SPEED["bus"]
    room: int = 60  # people in a bus
    train: int = 800  # people in a train
    new: tuple[tuple[tuple[float, float], ...], ...] = ()
    new_gap: float = 10.0
    new_kind: str = "bus"
    year: int = 2027
    growth: float = 1.5
    people: float = 0.0
    counted: float = 0.0  # people who got on in the whole window today, 0 if not known


def _minutes(text: str | None) -> float:
    """8, 00:18 or 00:18:00. The first of several."""
    found = re.match(r"\s*(?:(\d{1,2}):(\d{2})(?::(\d{2}))?|(\d{1,3}(?:\.\d+)?))", text or "")
    if not found:
        return 0.0
    h, m, s, plain = found.groups()
    return float(plain) if plain else 60 * int(h) + int(m) + int(s or 0) / 60


def _ask(lat: float, lon: float, reach: float) -> dict:
    up, side = (reach / v for v in grids._metres(lat))
    here = f"({lat - up:.5f},{lon - side:.5f},{lat + up:.5f},{lon + side:.5f})"
    body = urllib.parse.urlencode({"data": (
        f'[out:json][timeout:80];relation[type=route][route~"^({"|".join(KINDS)})$"]{here}->.r;'
        ".r out body;node(r.r);out body;way(r.r)[~\"^(public_transport|railway|highway)$\"~"
        '"^(platform|bus_stop|station)$"];out center;')}).encode()
    for n, server in enumerate((*osm.SERVERS, osm.SERVERS[0])):
        try:
            data = osm._request(server, body, 90)
            if "elements" in data and "remark" not in data:
                return data
        except (OSError, ValueError):
            time.sleep(1 + n)
    raise DrawingError("The free map server is busy. Try again in a minute.")


def read(data: dict, lat: float, lon: float, reach: float) -> Lines:
    """The lines of the map with their halts in the order of travel."""
    up, side = grids._metres(lat)
    places = {}
    for e in data["elements"]:
        spot = e.get("center", e)
        if e["type"] != "relation" and "lat" in spot:
            places[e["type"], e["id"]] = (
                (spot["lon"] - lon) * side, (spot["lat"] - lat) * up,
                (e.get("tags") or {}).get("name:en") or (e.get("tags") or {}).get("name") or "")
    out, seen = Lines({}, []), set()
    for e in sorted((e for e in data["elements"] if e["type"] == "relation"),
                    key=lambda e: e["id"]):
        tags = e.get("tags") or {}
        kind = KINDS.get(tags.get("route", ""))
        if kind is None or e["id"] in seen:
            continue
        seen.add(e["id"])
        found = {"stop": [], "platform": []}
        for m in e.get("members", ()):
            role = (m.get("role") or "stop").split("_")[0]
            if (m["type"], m["ref"]) in places and role in found and (
                    m["type"] == "node" or role == "platform"):
                found[role].append((m["type"], m["ref"]))
        halts = max(found.values(), key=len)  # most maps have both for one halt
        halts = [h for n, h in enumerate(halts) if not n or h != halts[n - 1]]
        if len(halts) < 2:
            out.left += 1
            continue
        xy = np.array([places[h][:2] for h in halts])
        far = np.hypot(*np.diff(xy, axis=0).T)
        if kind == "rail" and np.median(far) > SUBURBAN:
            continue  # a train to other towns
        if not (np.abs(xy) <= reach).all(1).any():
            continue
        name = tags.get("ref") or tags.get("name:en") or tags.get("name") or "without a name"
        name = f"{NAMES[kind]} {name}" if kind != "bus" or name[:3].lower() != "bus" else name
        ids = []
        for h in halts:
            key = f"{h[0][0]}{h[1]}"
            x, y, label = places[h]
            label = "".join(c for c in label if c.isprintable())[:80]
            out.stops[key] = transit.Stop(key, x, y, label)
            ids.append(key)
        # Since version 2 every direction is a line of its own. Before, one line stood for both.
        both = tags.get("public_transport:version") != "2" and ids[0] != ids[-1]
        for way in (ids, ids[::-1]) if both else (ids,):
            out.routes.append(Route("".join(c for c in name if c.isprintable())[:60], kind,
                                    tuple(way), _minutes(tags.get("interval")),
                                    _minutes(tags.get("duration"))))
    return out


def fetch(lat: float, lon: float, reach: float) -> Lines:
    """From the free map server. The lines of one town are always there."""
    def ask():
        kept = json.loads(gzip.decompress(_SAMPLE.read_bytes())) if _SAMPLE.exists() else None
        if kept and math.dist((lat, lon), (kept["lat"], kept["lon"])) < 1e-4:
            return kept
        return _ask(lat, lon, LARGEST)

    data = grids._kept(("lines", round(lat, 4), round(lon, 4)), ask)
    return read(data, lat, lon, reach)


def _clock(t: float) -> str:
    return f"{int(t) // 3600:02d}:{int(t) // 60 % 60:02d}"


def trips(lines: Lines, wish: Wish) -> tuple[list[transit.Trip], dict[str, str], Counter]:
    """A timetable for the hours round the window, the kind of each line, and how many lines have
    gaps and speeds from the map."""
    a, b = transit.seconds(wish.start), transit.seconds(wish.end)
    out, kinds, names = [], {}, {"gap": set(), "minutes": set()}
    for n, r in enumerate(lines.routes):
        at = np.array([(lines.stops[s].x, lines.stops[s].y) for s in r.stops])
        far = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(at, axis=0).T))])
        new = r.name.startswith(NEW)
        speed = wish.bus_speed if r.kind == "bus" else SPEED[r.kind]
        whole = 60 * r.minutes or far[-1] * WAY[r.kind] / (speed / 3.6)
        if not 60 <= whole <= 6 * 3600:
            continue
        gap = 60 * (r.gap or (wish.bus_gap if r.kind == "bus" else GAP[r.kind]))
        for what, v in (("gap", r.gap), ("minutes", r.minutes)):
            if v and not new:
                names[what].add(r.name)
        when = np.round(far / far[-1] * whole).astype(int).tolist()
        for i in range(1, len(when)):  # two halts at one place
            when[i] = max(when[i], when[i - 1])
        kinds[r.name] = r.kind
        # Lines do not all start at the full hour: that would make every change a perfect one.
        first = a - whole - 900 + (n * 0.6180339887 % 1) * gap
        first += gap * math.ceil(max(0.0, -first) / gap)
        for start in np.arange(first, b + 2 * 3600, gap):
            start = int(start)
            times = tuple(start + v for v in when)
            if times[-1] <= transit.MAX_TIME:
                out.append(transit.Trip(f"{n}@{start}", r.name, r.stops, times, times))
    known = Counter({k: len(v) for k, v in names.items()},
                    lines=sum(not n.startswith(NEW) for n in kinds))
    return out, kinds, known


def added(lines: Lines, wish: Wish) -> Lines:
    """The same with the new lines, both ways."""
    out = Lines(dict(lines.stops), list(lines.routes), lines.left)
    for n, points in enumerate(wish.new):
        if len(points) < 2:
            raise DrawingError("Click two stops or more for a new line.")
        ids = []
        for k, (x, y) in enumerate(points):
            key = f"new{n + 1}.{k + 1}"
            out.stops[key] = transit.Stop(key, x, y, f"New stop {k + 1}")
            ids.append(key)
        name = f"{NEW} {n + 1}"
        out.routes += [Route(name, wish.new_kind, tuple(way), wish.new_gap)
                       for way in (ids, ids[::-1])]
    return out


def _foot(far):
    return np.ceil(np.asarray(far) * transit.DETOUR / transit.WALK)


@dataclass
class Service:
    net: transit.Network
    kinds: dict[str, str]
    known: Counter
    minutes: np.ndarray  # from the place to each square of 100 m, the median of the departures
    reached: dict[int, float]  # people within so many minutes
    close: float  # people who live within the walk to a stop
    fleet: dict[str, int]
    loads: Counter = field(default_factory=Counter)  # (line, from, to): most people on board
    rides: Counter = field(default_factory=Counter)  # boardings of each line in the window
    helped: float = 0.0  # part of the riders who find a way that is not only on foot
    wanted: float = 0.0  # people who would ride in the window
    full: float = 0.0  # people left behind at a full vehicle when service ends
    changes: float = 0.0  # mean rides of a journey
    takes: float = 0.0  # mean minutes of a journey with its wait
    room: dict[str, int] = field(default_factory=dict)
    factor: float = 1.0  # of the riders of the survey, so that as many get on as were counted


@dataclass
class Result:
    wish: Wish
    place: region.Region
    people: np.ndarray
    lines: Lines
    now: Service
    then: Service | None
    source: str
    notes: list[str]


def _squares(size: int, reach: float) -> np.ndarray:
    at = (np.arange(size) + 0.5) * region.CELL - reach
    x, y = np.meshgrid(at, -at)
    return np.column_stack([x.ravel(), y.ravel()])


class Water:
    """Rivers and large lakes, which people cross only on a bridge."""

    def __init__(self, place: region.Region):
        self.bridges = np.zeros((0, 2))
        self.shape = None
        if place.water is None or place.water.is_empty:
            return
        parts = shapely.get_parts(place.water.simplify(15))
        x0, y0, x1, y1 = shapely.bounds(parts).T
        parts = parts[np.maximum(x1 - x0, y1 - y0) > WIDE]  # people walk round the others
        if not len(parts):
            return
        self.shape = shapely.union_all(parts).buffer(-10)  # a bank drawn a little too wide
        shapely.prepare(self.shape)
        roads = np.array([shapely.LineString(t.points) for t in place.streets])
        over = shapely.intersection(roads[shapely.intersects(self.shape, roads)], self.shape)
        over = shapely.get_parts(shapely.line_merge(shapely.union_all(over)))
        over = over[[self._bridge(v) for v in over]]
        if len(over):
            middle = shapely.line_interpolate_point(over, 0.5, normalized=True)
            self.bridges = np.column_stack([shapely.get_x(middle), shapely.get_y(middle)])

    def _bridge(self, way) -> bool:
        """It goes from bank to bank. Along the bank it would be much further, unlike for a road
        beside the river that dips into it."""
        rings = [g for p in shapely.get_parts(self.shape) for g in (p.exterior, *p.interiors)]
        found = []
        for k in (0, -1):
            end = shapely.get_point(way, k)
            far = shapely.distance(rings, end)
            if far.min() > 1:
                return False  # it ends in the water
            found.append((int(far.argmin()), end))
        (a, start), (b, end) = found
        if a != b:
            return True  # to an island
        along = abs(rings[a].project(start) - rings[a].project(end))
        return min(along, rings[a].length - along) > 3 * way.length

    def between(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        """Whether water lies between pairs of places."""
        if self.shape is None or not len(a):
            return np.zeros(len(a), bool)
        ways = shapely.linestrings(np.stack([a, b], 1))
        wet = shapely.intersects(self.shape, ways)
        wet[wet] = shapely.length(shapely.intersection(ways[wet], self.shape)) > 30
        return wet

    def far(self, at: np.ndarray, spots: np.ndarray) -> np.ndarray:
        """Metres from a place to each spot, over the best bridge where water is between."""
        out = np.hypot(*(spots - at).T)
        wet = self.between(np.broadcast_to(at, spots.shape), spots)
        if wet.any():
            out[wet] = math.inf
            for b in self.bridges:
                out[wet] = np.minimum(out[wet], math.dist(at, b) + np.hypot(*(spots[wet] - b).T))
        return out


def _around(stops: list[transit.Stop], spots: np.ndarray, walk: float, water: Water,
            trains: set[str] = frozenset()) -> tuple:
    """Every stop within the walk of every spot: spot, stop, seconds on foot."""
    points = shapely.points([(s.x, s.y) for s in stops])
    a, b = shapely.STRtree(points).query(shapely.points(spots), predicate="dwithin",
                                         distance=TRAIN_WALK * walk / transit.DETOUR)
    at = np.array([(s.x, s.y) for s in stops])
    most = np.array([TRAIN_WALK * walk if s.id in trains else walk for s in stops])
    near = np.hypot(*(at[b] - spots[a]).T) * transit.DETOUR <= most[b]
    a, b = a[near], b[near]
    dry = ~water.between(spots[a], at[b])
    a, b = a[dry], b[dry]
    return a, b, _foot(np.hypot(*(at[b] - spots[a]).T))


def _reach(net: transit.Network, real: list[transit.Stop], spots: np.ndarray, wish: Wish,
           water: Water, access: tuple) -> np.ndarray:
    """Minutes from the place to each spot: the median over departures in the window."""
    a, b, foot, first, last = access
    some = np.flatnonzero(last > first)
    straight = _foot(water.far(np.array(wish.at), spots))
    got = []
    start, end = transit.seconds(wish.start), transit.seconds(wish.end)
    for t in range(start, end, SAMPLES):
        found = transit.earliest(net, HERE, t)
        at = np.array([found.get(s.id, math.inf) for s in real]) - t
        best = straight.copy()
        if len(some):
            best[some] = np.minimum(best[some], np.minimum.reduceat(at[b] + foot, first[some]))
        got.append(best)
    return np.median(got, 0) / 60


def _riders(s: region.Survey, wish: Wish) -> tuple[list[town.Zone], np.ndarray, list]:
    """People who would use public transport in the window, from the zone where they live to the
    one where they work or shop. And for each zone some homes and some works."""
    grown = (1 + wish.growth / 100) ** (wish.year - region.HISTORY[-1])
    zones = [z for z in town._zones(s, grown, wish.reach) if z.inside]
    people = np.array([z.people for z in zones])
    rate, mean, share, _ = town.habits(max(wish.people, people.sum()), wish.year,
                                       town.surveyed(s.place.lat, s.place.lon))
    at = np.array([z.at for z in zones])
    far = 1.3 * np.hypot(*(at[:, None] - at[None]).transpose(2, 0, 1))
    np.fill_diagonal(far, [0.5214 * 1.3 * z.side for z in zones])
    hours = (transit.seconds(wish.end) - transit.seconds(wish.start)) / 3600
    made = people * rate * town.PEAK * share["Bus"] * hours
    drawn = town.pull(people, np.array([z.trade for z in zones])) * made.sum()
    drawn *= made.sum() / drawn.sum()
    free = demand.gravity(made, drawn, far, beta_per_km=0.0).mean_m
    least = demand.gravity(made, drawn, far, beta_per_km=4.0).mean_m
    aim = np.clip(1000 * mean, 1.02 * least, max(0.95 * free, 1.02 * least))
    q = demand.gravity(made, drawn, far, target_m=float(aim)).trips
    return zones, q, _places(s, wish, zones, grown)


def _places(s: region.Survey, wish: Wish, zones: list[town.Zone], grown: float) -> list:
    """For every zone and start a home and a work, picked by how many people live in a square of
    100 m and how much is built there. With one middle for a zone nobody would live near a stop."""
    size = s.ground.shape[0]
    spots = _squares(size, s.place.reach)
    people = s.people[region.HISTORY[-1]].ravel() * grown
    works = town.pull(np.maximum(people, 1e-9), s.trade.ravel())
    rng = np.random.default_rng(1)
    cuts = np.linspace(size // 2 - round(wish.reach / region.CELL),
                       size // 2 + round(wish.reach / region.CELL), town.SIDE + 1).round()
    row, column = np.divmod(np.arange(len(spots)), size)
    block = (np.searchsorted(cuts, row, side="right") - 1) * 100 + np.searchsorted(
        cuts, column, side="right") - 1
    out = []
    for z in zones:
        r, c = np.searchsorted(cuts, (size / 2 - z.at[1] / region.CELL,
                                      size / 2 + z.at[0] / region.CELL), side="right") - 1
        here = np.flatnonzero(block == r * 100 + c)
        both = []
        for w in (people[here], works[here]):
            w = w if w.sum() > 0 else np.ones(len(here))
            # Evenly through the sorted weights: fewer starts give a steadier answer than dice.
            at = (np.arange(STARTS) + rng.random(STARTS)) / STARTS
            both.append(rng.permutation(here[np.minimum(
                np.searchsorted(np.cumsum(w) / w.sum(), at), len(here) - 1)]))
        out.append(both)
    return out


def _ride(out: Service, riders, spots: np.ndarray, real: list[transit.Stop], access: tuple,
          water: Water, wish: Wish) -> None:
    """Send everybody on the journey that arrives first, then run the vehicles with their room."""
    zones, q, places = riders
    q = q * out.factor
    a, b, foot, first, last = access
    start, end = transit.seconds(wish.start), transit.seconds(wish.end)
    ids = [s.id for s in real]
    rng = np.random.default_rng(1)
    groups, whole, helped, rides, took = [], 0.0, 0.0, 0.0, 0.0
    for k in range(STARTS):
        out_, back = (0, 1) if k % 2 == 0 else (1, 0)  # half go out, half come home
        t = int(start + (k + 0.5) * (end - start) / STARTS)
        ends = np.array([p[back][k] for p in places])
        for i, p in enumerate(places):
            many = (q[i] if k % 2 == 0 else q[:, i]) / STARTS
            whole += many.sum()
            origin = int(p[out_][k])
            if first[origin] == last[origin] or not many.any():
                continue  # no stop within the walk
            found = transit._search(out.net, _start(i, k), t, HERE)[0]
            at = np.array([found[s].time if s in found else math.inf for s in ids])
            walk = t + _foot(water.far(spots[origin], spots[ends]))
            for j in np.flatnonzero(many):
                near = slice(first[ends[j]], last[ends[j]])
                if near.start == near.stop:
                    continue
                there = at[b[near]] + foot[near]
                best = int(there.argmin())
                if there[best] >= walk[j]:
                    continue
                legs = [g for g in found[ids[b[near][best]]].journey().legs if g.trip]
                if not legs:
                    continue
                helped += many[j]
                rides += many[j] * len(legs)
                took += many[j] * (there[best] - t)
                n = int(many[j] + rng.random())
                if n:
                    # Somebody who changes waits for the next ride from when the first should be
                    # there, also if that one is late.
                    groups += [transit.Demand(g.start, g.end, max(g.depart - 60, t), n, g.line)
                               for g in legs]
    out.wanted, out.helped = whole, helped / whole if whole else 0.0
    if not groups:
        return
    out.changes, out.takes = rides / helped, took / helped / 60
    day = transit.simulate(out.net, groups, out.room,
                           boarding={k: 2.0 if v == "bus" else 0.0 for k, v in out.kinds.items()})
    runs = {t.id: t for t in out.net.trips}
    for v in day.visits:
        t = runs[v.trip]
        out.rides[v.line] += v.boarded
        if v.position + 1 < len(t.stops):
            key = v.line, v.stop, t.stops[v.position + 1]
            out.loads[key] = max(out.loads[key], v.load)
    out.full = day.left_behind / max(day.requested, 1)


def _start(zone: int, k: int) -> str:
    return f"\u2022 {zone}.{k}"


def _service(lines: Lines, wish: Wish, survey: region.Survey, riders, water: Water,
             ready=None, factor: float = 0.0) -> Service:
    if ready is None:
        runs, kinds, known = trips(lines, wish)
        if not runs:
            raise DrawingError("No line here has stops on the map. Draw a new line or open a "
                               "timetable file.")
    else:
        runs, kinds, known = ready
        if wish.new:
            more, other, _ = trips(Lines(lines.stops, [r for r in lines.routes
                                                       if r.name.startswith(NEW)]), wish)
            runs, kinds = [*runs, *more], kinds | other
    used = {s for t in runs for s in t.stops}
    real = [s for s in lines.stops.values() if s.id in used]
    trains = {s for t in runs for s in t.stops if kinds[t.line] in ("metro", "rail")}
    size = survey.ground.shape[0]
    squares = _squares(size, survey.place.reach)
    a, b, foot = _around(real, squares, wish.walk, water, trains)
    order = np.argsort(a, kind="stable")
    a, b, foot = a[order], b[order], foot[order]
    first, last = (np.searchsorted(a, np.arange(len(squares)), side=v) for v in ("left", "right"))
    access = a, b, foot, first, last
    links = list(transit.walks(real, NEAR))
    places = {s.id: (s.x, s.y) for s in real}
    wet = water.between(*(np.array([places[getattr(k, end)] for k in links]).reshape(-1, 2)
                          for end in ("start", "end")))
    links = [k for k, w in zip(links, wet) if not w]
    ways = _around(real, np.array([wish.at]), wish.walk, water, trains)
    extra = [transit.Stop(HERE, *map(float, wish.at))]
    links += [transit.Transfer(HERE, real[j].id, int(s)) for _, j, s in zip(*ways)]
    for i, place in enumerate(riders[2]):
        for k in range(STARTS):
            c = int(place[k % 2][k])
            extra.append(transit.Stop(_start(i, k), *map(float, squares[c])))
            links += [transit.Transfer(_start(i, k), real[b[n]].id, int(foot[n]))
                      for n in range(first[c], last[c])]
    net = transit.network([*real, *extra], runs, links)
    minutes, close = _reach(net, real, squares, wish, water, access), last > first
    grown = (1 + wish.growth / 100) ** (wish.year - region.HISTORY[-1])
    people = survey.people[region.HISTORY[-1]].ravel() * grown
    inside = (np.abs(squares) <= wish.reach).all(1)
    fleet = transit.vehicles(net, 300, NEAR)
    out = Service(net, kinds, known, minutes.reshape(size, size),
                  {m: float(people[(minutes <= m) & inside].sum()) for m, _ in BANDS},
                  float(people[close & inside].sum()), fleet)
    out.room = {k: wish.room if v in ("bus", "ferry") else wish.train for k, v in kinds.items()}
    out.factor = factor or 1.0
    _ride(out, riders, squares, real, access, water, wish)
    if wish.counted and not factor:
        for _ in range(2):  # a full vehicle leaves some behind, so once more
            if not out.rides:
                raise DrawingError("Nobody gets on here, so the count cannot be used.")
            out.factor = min(out.factor * wish.counted / sum(out.rides.values()), 50.0)
            out.rides, out.loads = Counter(), Counter()
            _ride(out, riders, squares, real, access, water, wish)
    return out


def solve(s: region.Survey, wish: Wish, lines: Lines | None = None,
          timetable: bytes = b"", day: date | None = None) -> Result:
    a, b = transit.seconds(wish.start), transit.seconds(wish.end)
    if not 900 <= b - a <= 4 * 3600:
        raise DrawingError("Choose a time of 15 minutes to 4 hours, like 08:00 to 09:00.")
    for v, low, high, text in (
            (wish.walk, 200, 2000, "Walk 200 to 2,000 m to a stop."),
            (wish.bus_gap, 2, 120, "A bus runs every 2 to 120 minutes."),
            (wish.new_gap, 2, 120, "The new line runs every 2 to 120 minutes."),
            (wish.bus_speed, 5, 60, "Buses drive 5 to 60 km/h."),
            (wish.room, 5, 400, "A bus takes 5 to 400 people."),
            (wish.train, 50, 5000, "A train takes 50 to 5,000 people.")):
        if not low <= v <= high:
            raise DrawingError(text)
    if not 0 <= wish.counted <= 5e6:
        raise DrawingError("Check the number of people who get on.")
    if max(map(abs, wish.at)) > wish.reach:
        raise DrawingError("Start on this map.")
    notes, ready, source = [], None, "OpenStreetMap"
    if timetable:
        net = transit.read(timetable, day or date.today(), at=(s.place.lat, s.place.lon),
                           window=(a - 900, b + 7200))
        up = grids._metres(s.place.lat)[0] / (math.radians(1) * transit.EARTH)
        net.stops = {k: transit.Stop(k, v.x * up, v.y * up, v.name) for k, v in net.stops.items()}
        runs = list(net.trips)
        here = {k for k, v in net.stops.items() if max(abs(v.x), abs(v.y)) <= wish.reach}
        if not any(here.intersection(t.stops) for t in runs):
            raise DrawingError("This timetable has nothing on this map at this time of this day. "
                               "Choose its town, another date or another hour.")
        names = {t.line for t in runs}
        ready = runs, {n: net.kinds.get(n, "bus") for n in names}, Counter(lines=len(names))
        lines = Lines(net.stops, [])
        source, notes = "the timetable file", list(net.notes)
        if net.damaged:
            notes.append("Rows that could not be used: " + ", ".join(
                f"{n} in {k}" for k, n in net.damaged.items()) + ".")
    riders, water = _riders(s, wish), Water(s.place)
    both = added(lines, wish) if wish.new else None
    if not timetable and not any(True for _ in lines.routes):
        if both is None:
            raise DrawingError("The open map has no lines with stops here. Draw a new line or "
                               "open a timetable file.")
        now = None
    else:
        now = _service(lines, wish, s, riders, water, ready)
    then = _service(both, wish, s, riders, water, ready,
                    now.factor if now else 0.0) if both else None
    return Result(wish, s.place, s.people[region.HISTORY[-1]], both or lines, now or then,
                  then if now else None, source, notes)


def _stop_name(lines: Lines, key: str) -> str:
    s = lines.stops[key]
    side = ("north" if s.y > 0 else "south") if abs(s.y) > abs(s.x) else (
        "east" if s.x > 0 else "west")
    return s.name or f"a stop {math.hypot(s.x, s.y) / 1000:.1f} km {side}"


def _water(d, place: region.Region, r: float) -> None:
    if place.water is None or place.water.is_empty:
        return
    for g in shapely.get_parts(place.water.simplify(r / 400).intersection(
            shapely.box(-r, -r, r, r))):
        if g.geom_type == "Polygon" and g.area > (r / 100) ** 2:
            d.area(g, "WATER", "#d3e6f3")


def _frame(d, t: Result, title: str, caption: str) -> None:
    r = t.wish.reach
    d.line([(-r, -r), (r, -r), (r, r), (-r, r)], "BOUNDARY", closed=True)
    d.text((0, 1.04 * r), title, "TEXT", 3.2, bold=True)
    d.text((-r, -1.13 * r), caption, "TEXT", 2.1, align="left")


def _ways(d, t: Result, s: Service, load: bool) -> None:
    """Every stretch between two stops once, with the fullest vehicle of both ways."""
    r, frame = t.wish.reach, shapely.box(-t.wish.reach, -t.wish.reach, t.wish.reach, t.wish.reach)
    parts = {}
    for trip in s.net.trips:
        for a, b in zip(trip.stops, trip.stops[1:]):
            key = trip.line, *sorted((a, b))
            parts[key] = max(parts.get(key, 0), s.loads[trip.line, a, b])
    for (name, a, b), people in sorted(parts.items(), key=lambda p: p[1]):
        p, q = s.net.stops[a], s.net.stops[b]
        full = people / s.room[name]
        new, rails = name.startswith(NEW), s.kinds[name] not in ("bus", "ferry")
        colour = "#1f6fb8" if new else "#39424c"
        layer = "NEW-LINE" if new else "RAIL" if rails else "BUS"
        wide = 1.0 if new or rails else 0.35
        if load:
            _, colour, _, layer = max(f for f in FULL if full >= f[0])
            wide = 0.3 + 2.2 * min(full, 1)
        for g in shapely.get_parts(shapely.LineString([(p.x, p.y), (q.x, q.y)]).intersection(
                frame)):
            if g.geom_type == "LineString" and g.length > 1:
                d.line(g.coords, layer, colour, wide)
    used = {k for trip in s.net.trips for k in trip.stops}
    for k in used:
        p = s.net.stops[k]
        if max(abs(p.x), abs(p.y)) < 0.995 * r:
            new = k.startswith("new")
            d.area(shapely.Point(p.x, p.y).buffer(d.mm(1.1 if new else 0.55)),
                   "NEW-LINE" if new else "STOPS", "#1f6fb8" if new else "#ffffff",
                   "#1f6fb8" if new else "#39424c", 0.15)


FULL = ((0.0, "#3f8f5f", "Seats or space", "SPACE"), (0.5, "#d9a62e", "Over half full", "HALF"),
        (0.85, "#d9702e", "Nearly full", "NEARLY"), (0.999, "#c0392b", "Full", "FULL"))


def draw(t: Result) -> Drawing:
    """How far people get from one place, and how full the vehicles are."""
    from ..site.drawing import Drawing, number

    r, s, wish = t.wish.reach, t.then or t.now, t.wish
    box = (-r, -1.17 * r, r, r * 1.08)
    d = Drawing(box, "How far people get", signs=["Transport planner"])
    _water(d, t.place, r)
    size = len(s.minutes)
    spots = _squares(size, t.place.reach).reshape(size, size, 2)
    half = region.CELL / 2
    land = shapely.box(-r, -r, r, r)
    if t.place.water is not None and not t.place.water.is_empty:
        land = land.difference(t.place.water.simplify(r / 400))
    last = None
    for m, colour in BANDS:
        x, y = spots[s.minutes <= m].T
        shape = shapely.union_all(shapely.box(x - half, y - half, x + half, y + half))
        ring = (shape if last is None else shape.difference(last)).intersection(land)
        d.area(ring, f"WITHIN-{m}-MIN", colour, alpha=0.55, width=0)
        last = shape
    _ways(d, t, s, False)
    d.area(shapely.Point(wish.at).buffer(d.mm(1.8)), "START", "#c0392b", "#ffffff", 0.4)
    for n, (m, colour) in enumerate(BANDS):
        x = -r + n * r / 2
        d.line([(x, -1.07 * r), (x + 0.09 * r, -1.07 * r)], f"WITHIN-{m}-MIN", colour, 1.6)
        d.text((x + 0.11 * r, -1.07 * r), f"{m} minutes", "TEXT", 2.2, align="left")
    _frame(d, t, f"How far people get from the red point, {wish.start} to {wish.end}",
           "On foot and with the lines shown, wait included. Half of the departures are quicker.")
    known, rough = s.known, town._about
    if t.source == "OpenStreetMap":
        missing = known["lines"] - known["gap"]
        d.check(None, f"{known['lines']} lines are on the open map here, {missing} of them "
                "without how often they run", f"For those, buses every {wish.bus_gap:g} minutes at "
                f"{wish.bus_speed:g} km/h and the usual times of trains are assumed."
                + (f" {t.lines.left} more lines have no stops on the map and are left out."
                   if t.lines.left else "") +
                " Towns have many more buses than the open map knows. A timetable file is better.")
        if t.now is s and not any(v == "bus" for v in s.kinds.values()):
            d.check(False, "No bus line with its stops is on the open map here.",
                    "What you see is trains only.")
    everybody = t.people * (1 + wish.growth / 100) ** (wish.year - region.HISTORY[-1])
    inside = (np.abs(spots) <= r).all(2)
    whole = float(everybody[inside].sum())
    head = ["", "Before", "With the new line"] if t.then else None

    def row(text, value):
        got = [value(v) for v in ((t.now, t.then) if t.then else (s,))]
        return [text, *got]

    d.table("People within reach of the red point", head, [
        row(f"{m} minutes", lambda v, m=m: number(rough(v.reached[m]), 0)) for m, _ in BANDS])
    d.table("Stops near home", head, [
        row(f"People within {wish.walk:g} m on foot of a bus or {TRAIN_WALK * wish.walk:g} m of "
            "a train",
            lambda v: number(rough(v.close), 0)),
        row("Part of all people on this map", lambda v: f"{100 * v.close / max(whole, 1):.0f}%")])
    if t.then:
        more = t.then.reached[45] - t.now.reached[45]
        d.check(more > 0 if abs(more) > 0.005 * max(t.now.reached[45], 1) else None,
                f"With the new line {number(rough(abs(more)), 0)} "
                f"{'more' if more >= 0 else 'fewer'} people are within 45 minutes"
                if rough(abs(more)) else
                "The new line brings nobody more within 45 minutes of the red point")
    d.notes += t.notes + [
        f"Walks are 1.3 times as long as the straight line, at {transit.WALK:g} m/s. Up to "
        f"{wish.walk:g} m to a bus, {TRAIN_WALK * wish.walk:g} m to a train and {NEAR:g} m from "
        "one stop to another. Rivers are crossed on the bridges of main roads.",
        "Lines are drawn straight from stop to stop."]
    d.more |= {"facts": {"transit.near": round(100 * s.close / max(whole, 1), 1),
                         "transit.reach45": rough(s.reached[45]),
                         "transit.vehicles": sum(s.fleet.values())}}

    e = Drawing(box, "How full the vehicles are", signs=["Transport planner"])
    _water(e, t.place, r)
    _ways(e, t, s, True)
    for n, (_, colour, text, layer) in enumerate(FULL):
        x = -r + n * r / 2
        e.line([(x, -1.07 * r), (x + 0.09 * r, -1.07 * r)], layer, colour, 1.6)
        e.text((x + 0.11 * r, -1.07 * r), text, "TEXT", 2.2, align="left")
    _frame(e, t, f"The fullest vehicle on each stretch, {wish.start} to {wish.end}",
           "Width and colour: people on board against the room of one vehicle.")
    e.check(None, f"{100 * s.helped:.0f}% of those who would ride find a line that helps them",
            f"About {number(rough(s.wanted, 2), 0)} people on this map would use public transport "
            "in this time, " + ("by the count you gave." if wish.counted else "by the survey of "
            "the ministry.") + " The others are quicker on foot or have no line here. People who "
            "come from outside this map are not counted.")
    if not wish.counted:
        e.check(None, "The numbers of riders are rough and rather too low.",
                "For the metro of Ahmedabad this gives half of the riders counted in 2026 or less, "
                "if a tenth of the day rides in the busy hour. Type how many get on in this time, "
                "and it is fitted to that.")
    if s.full:
        e.check(False, f"{100 * s.full:.1f}% of the rides find no room at all")
    full = Counter()
    for (name, _, _), people in s.loads.items():
        full[name] = max(full[name], people)
    rows = []
    for name in sorted(s.fleet, key=lambda n: (not n.startswith(NEW), -s.rides[n]))[:25]:
        rows.append([name, NAMES[s.kinds[name]], number(rough(s.rides[name], 2), 0),
                     f"{100 * full[name] / s.room[name]:.0f}", s.fleet[name]])
    e.table("Lines", ["Line", "Kind", "Get on", "Fullest, %", "Vehicles"], rows)
    top = sorted(s.loads.items(), key=lambda p: -p[1] / s.room[p[0][0]])[:8]
    e.table("The fullest stretches", ["Line", "From", "To", "People on board"], [
        [k[0], _stop_name(t.lines, k[1]), _stop_name(t.lines, k[2]), v] for k, v in top if v])
    if s.takes:
        e.table("A journey", None, [["Time with the wait, minutes", f"{s.takes:.0f}"],
                                    ["Rides", f"{s.changes:.1f}"]])
    e.notes += [f"A bus takes {wish.room} people, a train {wish.train}. Everybody takes the "
                "journey that arrives first. Nobody gives up because of a full vehicle, a fare or "
                "a late bus.",
                "Vehicles: those of the timetable between about two hours before and after, which "
                "turn round in 5 minutes at each end.",
                "A transport planner must check demand, timetable and fleet before use."]
    if t.source == "OpenStreetMap":
        for x in (d, e):
            x.notes.append("Lines and stops: \u00a9 OpenStreetMap contributors, ODbL. People: "
                           "Global Human Settlement Layer, European Commission.")
    d.pages = [e]
    return d
