"""The traffic of a town on its main roads in the busiest hour, from who lives where.

Trips, modes and lengths by the size of the town: Ministry of Urban Development, "Traffic and
transportation policies and strategies in urban areas in India", Wilbur Smith Associates, 2008
(tables 2.10, 2.17 to 2.22, 3.13, 3.14 and 5.6). Car units, hourly volumes of roads and the share
of the busiest hour: IRC:106-1990, tables 1 and 2, clauses 6.1 and 8.1. The method is ``demand``,
the maps are ``urban.region``.

How many cars there are cannot be known from a map. So the level is set by something measured: the
speed on the main roads in the busiest hour, typed in or that of towns of this size, or counts.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import numpy as np
import shapely

from ..model import DrawingError
from ..urban import grids, region
from . import demand

if TYPE_CHECKING:
    from ..site.drawing import Drawing

# People in the middle of a class of towns, trips a day by year, mean trip in km, modes of 2007 in
# % (walk, cycle, two-wheeler, bus, car, auto), goods vehicles in % of all, and the forecast of bus,
# own vehicles with autos, and walk with cycle by year. Between the classes it is interpolated.
TOWNS = (
    (3e5, (0.8, 0.8, 0.9, 1.0), 2.4, (34, 3, 26, 5, 27, 5), 9,
     ((5, 57, 38), (4, 59, 36), (3, 66, 31), (2, 72, 26))),
    (7e5, (1.0, 1.0, 1.1, 1.2), 3.5, (32, 20, 24, 9, 12, 3), 6,
     ((9, 39, 53), (8, 42, 50), (6, 51, 43), (5, 58, 36))),
    (1.4e6, (1.1, 1.2, 1.3, 1.4), 4.7, (24, 19, 24, 13, 12, 8), 5,
     ((13, 43, 44), (12, 46, 43), (10, 52, 38), (9, 57, 34))),
    (2.8e6, (1.3, 1.3, 1.4, 1.6), 5.7, (25, 18, 29, 10, 12, 6), 4,
     ((10, 47, 43), (9, 49, 42), (8, 51, 41), (8, 52, 40))),
    (5.7e6, (1.4, 1.5, 1.6, 1.8), 7.2, (25, 11, 26, 21, 10, 7), 4,
     ((22, 42, 36), (21, 45, 35), (15, 51, 34), (12, 54, 34))),
    (1.2e7, (1.5, 1.6, 1.8, 2.0), 10.4, (22, 8, 9, 44, 10, 7), 3,
     ((46, 24, 30), (42, 28, 30), (31, 40, 29), (26, 46, 28))),
)
RATE_YEARS = (2007, 2011, 2021, 2031)
LONGER = ((2.5, 2.7, 3.3, 4.0), (3.5, 3.8, 4.6, 5.6), (4.9, 5.3, 6.5, 7.9), (5.8, 6.2, 7.5, 9.1),
          (7.3, 7.7, 9.0, 10.4), (10.3, 11.0, 12.7, 14.8))  # forecast of the mean trip, km
PEAK_SPEED = (28, 24, 24, 22, 21, 17)  # km/h on main roads in the busiest hour
# The towns that were surveyed: where, trips of one person a day, mean trip in km, modes in %.
CITIES = {
    "Gangtok": (27.33, 88.61, 0.87, 2.1, (56, 0, 4, 0, 40, 0)),
    "Panaji": (15.49, 73.83, 0.76, 2.4, (34, 3, 26, 5, 27, 5)),
    "Shimla": (31.10, 77.17, 0.78, 3.0, (58, 1, 8, 16, 17, 0)),
    "Puducherry": (11.94, 79.81, 0.96, 3.0, (40, 15, 30, 7, 4, 4)),
    "Bikaner": (28.02, 73.31, 0.81, 2.6, (46, 19, 22, 0, 8, 5)),
    "Raipur": (21.25, 81.63, 0.94, 3.0, (35, 28, 25, 0, 9, 4)),
    "Bhubaneswar": (20.29, 85.82, 0.96, 3.9, (28, 21, 30, 4, 12, 4)),
    "Chandigarh": (30.73, 76.78, 1.18, 4.5, (23, 18, 10, 18, 28, 3)),
    "Hubli-Dharwad": (15.36, 75.12, 0.92, 3.9, (23, 19, 25, 22, 10, 0)),
    "Guwahati": (26.15, 91.75, 0.98, 4.1, (21, 21, 20, 8, 18, 12)),
    "Amritsar": (31.63, 74.87, 1.08, 4.5, (27, 25, 31, 0, 14, 4)),
    "Thiruvananthapuram": (8.51, 76.95, 1.03, 4.7, (26, 19, 14, 21, 10, 10)),
    "Madurai": (9.92, 78.12, 1.14, 5.2, (34, 18, 15, 16, 7, 9)),
    "Agra": (27.18, 78.01, 1.06, 4.4, (27, 21, 31, 2, 17, 3)),
    "Bhopal": (23.25, 77.41, 1.14, 4.4, (26, 17, 31, 15, 9, 3)),
    "Kochi": (9.97, 76.28, 1.21, 5.5, (16, 5, 14, 51, 9, 6)),
    "Patna": (25.60, 85.13, 1.25, 4.5, (26, 31, 20, 0, 12, 10)),
    "Varanasi": (25.32, 82.99, 1.13, 4.9, (24, 17, 34, 0, 10, 15)),
    "Nagpur": (21.15, 79.09, 1.29, 5.0, (21, 28, 35, 12, 3, 2)),
    "Jaipur": (26.91, 75.79, 1.26, 6.0, (26, 13, 26, 22, 8, 4)),
    "Kanpur": (26.45, 80.33, 1.20, 5.6, (29, 19, 21, 9, 16, 7)),
    "Surat": (21.19, 72.83, 1.28, 6.0, (27, 16, 34, 0, 16, 7)),
    "Pune": (18.52, 73.86, 1.30, 6.1, (22, 11, 35, 12, 12, 7)),
    "Ahmedabad": (23.03, 72.58, 1.41, 6.2, (22, 14, 25, 16, 17, 6)),
    "Hyderabad": (17.39, 78.48, 1.45, 7.9, (22, 9, 19, 35, 9, 7)),
    "Chennai": (13.06, 80.25, 1.50, 8.6, (22, 9, 20, 31, 10, 8)),
    "Bengaluru": (12.97, 77.59, 1.41, 9.6, (26, 7, 17, 35, 8, 7)),
    "Kolkata": (22.57, 88.36, 1.56, 10.0, (19, 11, 4, 54, 8, 4)),
    "Delhi": (28.63, 77.22, 1.55, 10.2, (21, 12, 5, 43, 14, 6)),
    "Mumbai": (19.08, 72.88, 1.67, 11.9, (27, 6, 7, 45, 8, 7)),
}
NEAR_CITY = 20_000.0  # m from the middle of a surveyed town
GROUP = (2, 2, 1, 0, 1, 1)  # which column of the forecast each mode belongs to
MODES = ("Walk", "Cycle", "Two-wheeler", "Bus", "Car", "Auto")
# People in one vehicle. Assumptions: the study gives none.
SEATS = {"Cycle": 1.0, "Two-wheeler": 1.3, "Bus": 35.0, "Car": 1.8, "Auto": 1.8}
# Car units where 5% and where 10% or more of the vehicles are of that kind. IRC:106, table 1.
UNITS = {"Cycle": (0.4, 0.5), "Two-wheeler": (0.5, 0.75), "Bus": (2.2, 3.7), "Car": (1.0, 1.0),
         "Auto": (1.2, 2.0), "Goods": (2.2, 3.7)}
PEAK = 0.09  # of a day, middle of 8 to 10 per cent. IRC:106, 6.1
# PCU an hour in all at service level C, by lanes and kind of road. IRC:106, table 2.
BOTH = {"arterial": {2: 1500, 4: 3000, 6: 4800}, "sub": {2: 1200, 4: 2400, 6: 3800},
        "collector": {2: 900, 4: 1800}}
DIVIDED = {"arterial": {4: 3600, 6: 5400, 8: 7200}, "sub": {4: 2900, 6: 4300},
           "collector": {4: 1800}}  # no divided collector in the table, as if undivided
CLASS = {"motorway": "arterial", "trunk": "arterial", "primary": "sub", "secondary": "sub",
         "tertiary": "collector"}
SPEEDS = {"motorway": 80, "trunk": 55, "primary": 45, "secondary": 40, "tertiary": 30}  # assumed
FULL = 0.7  # service level C is this part of the capacity. IRC:106, 8.1
# Trips to work and business, of all that do not go home. Ahmedabad 54% (City and GEF study, table
# 2-10), Surat 57% (Comprehensive Mobility Plan, table 3-51). The others go to schools, shops and
# people, and those are where people live.
WORK = 0.56
WALKED = 1.0  # km, an assumption: walks are shorter than the mean of all trips
MOST = 4000  # roads in the network, so that an answer comes within a minute or two
MORE = 2.0  # times the trips of the survey, no more is believed
CLOSE = 0.002  # with 0.005 one road in ten was 150 PCU from the exact answer in a grid town
STRETCH = 1500.0  # m each way from the click, in which a road is made wider
SIDE = 8  # zones along each side of the map. The land round it, twice as wide, has larger ones


@dataclass(frozen=True)
class Wish:
    reach: float = 5000.0  # what is shown. The roads and people twice as far away count too
    year: int = 2027
    growth: float = 1.5  # people, % a year after 2020
    people: float = 0.0  # in the whole town, 0: those on the map
    speed: float = 0.0  # km/h on the main roads in the busiest hour, 0: as in towns of this size
    measured: int = 2027  # the year of that speed
    peak: float = PEAK
    counts: tuple[tuple[float, float, float], ...] = ()  # east, north, PCU an hour both ways


@dataclass
class Zone:
    at: np.ndarray
    people: float
    trade: float  # square metres under buildings that are mainly no homes
    side: float
    inside: bool = True


@dataclass
class Load:
    """What one network carries."""

    flow: np.ndarray  # PCU an hour for each piece, forward and back
    minutes: np.ndarray
    ratio: np.ndarray  # of the capacity
    hours: float  # all car units together, on the map that is shown
    whole: float  # the same with the land round it and the small streets
    speed: float  # km/h, mean
    full: float  # km of road above capacity, on the map that is shown
    gap: float
    met: bool
    arcs: np.ndarray = field(repr=False, default=None)  # the flow on every arc


@dataclass
class Town:
    wish: Wish
    place: region.Region
    spots: np.ndarray
    pieces: list[region.Piece]
    zones: list[Zone]
    size: float  # people of the whole town
    people: float
    city: str  # one of CITIES or nothing
    trips: np.ndarray  # car units between the zones
    rate: float
    mean: float  # km, of trips that are not walked
    limited: bool  # the map is too small for trips of that length
    hour: float  # trips of people, all modes
    share: dict[str, float]
    units: dict[str, float]
    vehicles: dict[str, float]
    inside: float  # part of the car units that stays in its zone
    aim: float = 0.0  # km/h
    level: float = 1.0
    now: Load = None
    then: Load | None = None
    changed: dict[int, str] = field(default_factory=dict)
    checks: list[tuple[int, float, float, bool]] = field(default_factory=list)
    factor: float = 1.0
    kinds: tuple[str, ...] = ()


def habits(people: float, year: int,
           city: str = "") -> tuple[float, float, dict[str, float], float]:
    """Trips of one person a day, their mean length in km, the modes and the goods vehicles in %,
    for a town of this size. The place is asked only for the towns that were surveyed."""
    at = np.log([t[0] for t in TOWNS])

    def size(values):
        return float(np.interp(math.log(max(people, 1)), at, values))

    def time(values):
        return float(np.interp(year, RATE_YEARS, values))

    share = []
    for n in range(len(MODES)):
        rows = []
        for _, _, _, modes, _, later in TOWNS:
            modes = CITIES[city][4] if city else modes
            group = [k for k, g in enumerate(GROUP) if g == GROUP[n]]
            whole = sum(modes[k] for k in group)
            column = [y[GROUP[n]] for y in later]
            # A surveyed town starts from its own modes and changes as towns of its size do.
            rows.append((modes[n] / whole if whole else 0) * (
                time(column) / column[0] * whole if city else time(column)))
        share.append(size(rows))
    rate, mean = size([time(t[1]) for t in TOWNS]), size([time(row) for row in LONGER])
    if city:
        rate = CITIES[city][2] * size([time(t[1]) / t[1][0] for t in TOWNS])
        mean = CITIES[city][3] * size([time(row) / row[0] for row in LONGER])
    return (rate, mean,
            {m: v / sum(share) for m, v in zip(MODES, share)}, size([t[4] for t in TOWNS]))


def capacity(kind: str, lanes: int, one_way: bool) -> float:
    """PCU an hour in one direction. ``lanes``: of this line of the map. A main road that is drawn
    as two lines, one for each way, is a divided road."""
    group = CLASS[kind]
    table, whole = (DIVIDED, 2 * lanes) if one_way else (BOTH, lanes)
    known = sorted(table[group].items())
    low, high = known[0], known[-1]
    if whole <= low[0]:
        total = low[1] * whole / low[0]
    elif whole >= high[0]:
        total = high[1] * whole / high[0]
    else:
        total = float(np.interp(whole, *zip(*known)))
    return total / 2 / FULL


def _units(vehicles: dict[str, float]) -> dict[str, float]:
    total = sum(vehicles.values())
    return {k: float(np.interp(v / total, (0.05, 0.1), UNITS[k])) for k, v in vehicles.items()}


def _zones(s: region.Survey, growth: float, reach: float) -> list[Zone]:
    people, trade = s.people[region.HISTORY[-1]] * growth, s.trade * region.CELL ** 2
    size = people.shape[0]
    at = (np.arange(size) + 0.5) * region.CELL - s.place.reach
    near = int(round(reach / region.CELL))
    frame = size // 2 - near, size // 2 + near
    squares = []
    for (low, high), skip in ((frame, None), ((0, size), frame)):
        cuts = np.linspace(low, high, SIDE + 1).round().astype(int)
        squares += [(r0, r1, c0, c1, skip) for r0, r1 in zip(cuts, cuts[1:])
                    for c0, c1 in zip(cuts, cuts[1:])]
    out = []
    for r0, r1, c0, c1, skip in squares:
        p, t = people[r0:r1, c0:c1].copy(), trade[r0:r1, c0:c1].copy()
        if skip:  # without what the small squares have already
            a, b = (slice(max(skip[0] - v, 0), max(skip[1] - v, 0)) for v in (r0, c0))
            p[a, b] = t[a, b] = 0
        if p.sum() < 50 and t.sum() < 500:
            continue
        w = p / max(p.sum(), 1) + t / max(t.sum(), 1) + 1e-9
        if skip:
            w[a, b] = 0
        out.append(Zone(np.array([(w.sum(0) @ at[c0:c1]) / w.sum(),
                                  -(w.sum(1) @ at[r0:r1]) / w.sum()]), float(p.sum()),
                        float(t.sum()), (c1 - c0) * region.CELL, not skip))
    if len(out) < 4:
        raise DrawingError("Hardly anybody lives here. Choose a town.")
    return out


def _network(pieces, spots, zones, changed=None, water=None) -> demand.Network:
    """The roads and, for each zone, ways from its middle to the nearest junctions. These stand
    for all the small streets and carry what is put on them, slowly."""
    nodes = [demand.Node(*map(float, p)) for p in spots]
    links = []
    if water is not None and not water.is_empty:  # rivers and lakes, not ponds and ditches
        parts = shapely.get_parts(water.simplify(20))
        water = shapely.union_all(parts[shapely.area(parts) > 20_000])
        shapely.prepare(water)
    for n, p in enumerate(pieces):
        what, lanes = (changed or {}).get(n), p.street.lanes
        if what == "wider":
            lanes += 1 if p.street.one_way else 2
        speed = p.street.speed or SPEEDS[p.street.kind]
        room = 1.0 if what == "closed" else capacity(p.street.kind, lanes, p.street.one_way)
        links.append(demand.Link(p.start, p.end, max(p.long, 1.0),
                                 1.0 if what == "closed" else speed, room, p.street.one_way))
    numbers = []
    for z in zones:
        numbers.append(len(nodes))
        far = np.hypot(*(spots - z.at).T)
        near = np.argsort(far)
        if water is not None and not water.is_empty:  # not over a river where no bridge is
            ways = shapely.linestrings([[z.at, spots[n]] for n in near[:12]])
            over = shapely.intersects(water, ways)
            wet = np.zeros(len(ways))
            wet[over] = shapely.length(shapely.intersection(ways[over], water))
            near = near[:12][wet < 60] if (wet < 60).any() else near
        for n in near[:4]:
            links.append(demand.Link(numbers[-1], int(n), max(1.3 * float(far[n]), 50.0), 10.0,
                                     1e6, False))
        nodes.append(demand.Node(*map(float, z.at)))
    return demand.Network(nodes, links, numbers, through=False)


def _far(network: demand.Network, zones: list[Zone]) -> np.ndarray:
    """Metres between the zones along the roads. In a zone: the mean between two places of a
    square, with a third more for the streets."""
    g = demand._Graph(network)
    long = np.array([network.links[a.link].length_m for a in g.arcs])
    out = np.zeros((len(zones), len(zones)))
    for i, root in enumerate(network.zones):
        before, order = g.tree(root, long.tolist())
        far = np.zeros(len(before))
        for n in order[1:]:
            far[n] = far[g.arcs[before[n]].start] + long[before[n]]
        out[i] = far[network.zones]
    np.fill_diagonal(out, [0.5214 * 1.3 * z.side for z in zones])
    return out


def _load(network: demand.Network, q: np.ndarray, pieces, reach: float, near: float = CLOSE,
          most: int = 200, start: np.ndarray | None = None) -> Load:
    got = demand.assign(network, q, tolerance=near, max_iterations=most, start=start)
    count = len(pieces)
    flow, minutes, ratio = (np.zeros((count, 2)) for _ in range(3))
    for a, f, t, r in zip(got.arcs, got.flow, got.minutes, got.ratio):
        if a.link < count:
            way = 0 if a.start == pieces[a.link].start else 1
            flow[a.link, way], minutes[a.link, way], ratio[a.link, way] = f, t, r
    long = np.array([p.long for p in pieces]) / 1000
    shown = np.array([bool((np.abs(p.points) <= reach).all(1).any()) for p in pieces])
    hours = float((flow * minutes)[shown].sum() / 60)
    way = float((flow * long[:, None])[shown].sum())
    return Load(flow, minutes, ratio, hours, float((got.flow * got.minutes).sum() / 60),
                way / hours if hours else 0.0,
                float(long[(ratio > 1).any(1) & shown].sum()), got.relative_gap,
                got.converged, got.flow)


def nearest(pieces: list[region.Piece], x: float, y: float, most: float) -> int | None:
    """The road at a place, if one runs there."""
    best = None, most
    for n, p in enumerate(pieces):
        a, b = p.points[:-1], p.points[1:]
        d = b - a
        u = np.clip(((x, y) - a)[:, 0] * d[:, 0] + ((x, y) - a)[:, 1] * d[:, 1], 0, None)
        u = np.minimum(u / np.maximum((d * d).sum(1), 1e-9), 1)
        far = float(np.hypot(*(a + d * u[:, None] - (x, y)).T).min())
        if far < best[1]:
            best = n, far
    return best[0]


def _twin(pieces: list[region.Piece], n: int) -> int | None:
    """The line of the other way, where a road is drawn as two lines."""
    p = pieces[n]
    if not p.street.one_way:
        return None
    middle = p.points[len(p.points) // 2]
    way = p.points[-1] - p.points[0]
    for m, q in enumerate(pieces):
        if m == n or not q.street.one_way or q.street.kind != p.street.kind:
            continue
        other = q.points[-1] - q.points[0]
        if way @ other < -0.8 * np.hypot(*way) * np.hypot(*other) and \
                nearest([q], *middle, 45.0) == 0:
            return m
    return None


def surveyed(lat: float, lon: float) -> str:
    """The surveyed town at this place, if there is one."""
    up, side = grids._metres(lat)
    far = {name: math.hypot((c[0] - lat) * up, (c[1] - lon) * side) for name, c in CITIES.items()}
    best = min(far, key=far.get)
    return best if far[best] <= NEAR_CITY else ""


def pull(people: np.ndarray, trade: np.ndarray) -> np.ndarray:
    """The part of all trips that goes to each place."""
    homes = people / people.sum()
    return WORK * trade / trade.sum() + (1 - WORK) * homes if trade.sum() > 0 else homes


def _trips(zones: list[Zone], far: np.ndarray, wish: Wish, year: int, city: str) -> dict:
    """Car units between the zones in the busiest hour of a year, and what they are made of."""
    people = np.array([z.people for z in zones])
    here = people.sum() * (1 + wish.growth / 100) ** (year - region.HISTORY[-1])
    rate, mean_all, share, goods = habits(max(wish.people, people.sum()), year, city)
    ride = 1 - share["Walk"]
    mean = max(1.0, (mean_all - share["Walk"] * min(WALKED, mean_all / 2)) / ride) * 1000
    hour = float(rate * wish.peak * here)
    vehicles = {m: hour * share[m] / seats for m, seats in SEATS.items()}
    vehicles["Goods"] = sum(vehicles.values()) * goods / (100 - goods)
    units = _units(vehicles)
    each = sum(vehicles[m] * units[m] for m in vehicles) / (hour * ride)  # car units for a rider

    # Half of the trips of the hour start at home and half end there, so that both directions of
    # a road are loaded.
    made = people / people.sum() * hour * ride
    drawn = pull(people, np.array([z.trade for z in zones])) * made.sum()
    drawn *= made.sum() / drawn.sum()
    free = demand.gravity(made, drawn, far, beta_per_km=0.0).mean_m
    least = demand.gravity(made, drawn, far, beta_per_km=4.0).mean_m
    got = demand.gravity(made, drawn, far,
                         target_m=float(np.clip(mean, 1.02 * least, max(0.95 * free,
                                                                        1.02 * least))))
    q = (got.trips + got.trips.T) / 2 * each
    return {"trips": q, "rate": rate, "mean": got.mean_m / 1000, "limited": mean > 0.95 * free,
            "hour": hour, "share": share, "units": units, "vehicles": vehicles,
            "inside": float(np.trace(q) / q.sum())}


def _level(network: demand.Network, q: np.ndarray, pieces, reach: float,
           aim: float) -> tuple[float, Load]:
    """The part of the trips with which the main roads are as fast as was measured, and their
    flow."""
    def load(part: float, near: float, most: int) -> Load:
        first = None
        if flows:  # the nearest answer, with more or fewer cars on the same ways
            other = min(flows, key=lambda p: abs(math.log(p / part)))
            first = flows[other] * (part / other)
        got = _load(network, q * part, pieces, reach, near, most, first)
        flows[part] = got.arcs
        return got

    flows = {}
    low = 0.02
    fast = load(low, 0.02, 8).speed
    if aim >= 0.98 * fast:
        raise DrawingError(f"Empty main roads here allow {fast:.0f} km/h. Type a lower speed.")
    part, slope, last = 0.25, 2.0, None
    for turn in range(12):
        # Near the aim the answer has to be a good one: drivers on poor roads look slow.
        got = load(part, *((0.02, 12) if turn < 2 or abs(last[1]) > 0.1 else (CLOSE, 200)))
        off = math.log(max(got.speed, 1e-3) / aim)
        if abs(off) < 0.04 and got.gap <= CLOSE:
            break
        if last and abs(math.log(part / last[0])) > 0.05:
            slope = min(max((last[1] - off) / math.log(part / last[0]), 1.0), 6.0)
        last = part, off
        if part >= MORE and off > 0:
            got = load(part, CLOSE, 200)
            break
        if abs(off) >= 0.04:
            part = min(max(part * math.exp(min(max(off / slope, -1.0), 1.0)), low), MORE)
    return part, got


def solve(s: region.Survey, wish: Wish) -> Town:
    first = region.HISTORY[-1]
    if not (first <= wish.year <= 2045 and first <= wish.measured <= 2045 and
            -5 <= wish.growth <= 10):
        raise DrawingError("Choose years from 2020 to 2045 and a growth of -5 to 10% a year.")
    if not 0.05 <= wish.peak <= 0.2 or not (wish.speed == 0 or 4 <= wish.speed <= 60) or not (
            0 <= wish.people <= 5e7):
        raise DrawingError("Check the share of the busiest hour, the speed and the people.")
    place = s.place
    for last in range(len(region.MAIN), 1, -1):  # the smaller roads are left out if too many
        kinds = region.MAIN[:last]
        # Further out only the larger roads count: those lead here.
        part = region.Region(place.lat, place.lon, place.reach, [
            t for t in place.streets if t.kind in region.MAIN[:min(last, 3)] or t.kind in kinds
            and (np.abs(t.points) <= 1.05 * wish.reach).all(1).any()])
        try:
            spots, pieces = region.network(part)
        except DrawingError:
            if last == len(region.MAIN):
                raise
            continue
        if len(pieces) <= MOST:
            break
    else:
        raise DrawingError("This area has too many roads. Choose a smaller one.")
    zones = _zones(s, 1.0, wish.reach)
    here = sum(z.people for z in zones)
    city = surveyed(place.lat, place.lon)
    network = _network(pieces, spots, zones, water=place.water)
    far = _far(network, zones)
    then = _trips(zones, far, wish, wish.measured, city)
    now = _trips(zones, far, wish, wish.year, city)
    grown = (1 + wish.growth / 100) ** (wish.year - region.HISTORY[-1])
    for z in zones:
        z.people *= grown
    out = Town(wish, place, spots, pieces, zones, max(wish.people, here), here * grown, city,
               **now, kinds=kinds)
    out.aim = wish.speed or float(np.interp(math.log(max(out.size, 1)),
                                            np.log([t[0] for t in TOWNS]), PEAK_SPEED))
    out.level, out.now = _level(network, then["trips"], pieces, wish.reach, out.aim)
    q = now["trips"] * out.level
    if wish.year != wish.measured:
        out.now = _load(network, q, pieces, wish.reach)
    _compare(out, wish)
    step = out.factor
    for _ in range(2):  # with less traffic some go back to shorter roads, so once more
        if abs(step - 1) < 0.02:
            break
        q = q * step
        out.now = _load(network, q, pieces, wish.reach, start=out.now.arcs * step)
        pairs = [(c[1], now) for c, now in zip(out.checks, after(out)) if not c[3]]
        step = float(np.clip(sum(r for r, _ in pairs) / max(sum(f for _, f in pairs), 1), .5, 2))
        out.factor *= step
    out.factor /= step  # the last one was not used
    return out


def _road(pieces: list[region.Piece], n: int, x: float, y: float) -> list[int]:
    """The road with the name of this piece, as far as it goes on within STRETCH of the click."""
    first = pieces[n].street
    out, ends = [n], {pieces[n].start, pieces[n].end}
    if not first.name:
        return out
    left = [m for m, p in enumerate(pieces) if m != n and p.street.name == first.name and
            np.hypot(*(p.points - (x, y)).T).min() <= STRETCH]
    while True:
        more = [m for m in left if pieces[m].start in ends or pieces[m].end in ends]
        if not more:
            return out
        for m in more:
            out.append(m)
            left.remove(m)
            ends |= {pieces[m].start, pieces[m].end}


def altered(t: Town, edits: tuple[tuple[float, float, str], ...]) -> Town:
    """The same trips with some roads wider or closed. Drivers choose their roads anew."""
    out = replace(t, changed={}, then=None)
    for x, y, what in edits:
        if what not in ("wider", "closed"):
            raise DrawingError("A road can be made wider or closed.")
        n = nearest(t.pieces, x, y, max(150.0, 0.03 * t.wish.reach))
        if n is None:
            raise DrawingError("No main road runs where you clicked.")
        for m in _road(t.pieces, n, x, y) if what == "wider" else (n,):
            out.changed[m] = what
            twin = _twin(t.pieces, m)
            if twin is not None:
                out.changed[twin] = what
    if out.changed:
        network = _network(t.pieces, t.spots, t.zones, out.changed, t.place.water)
        out.then = _load(network, t.trips * t.level * t.factor, t.pieces, t.wish.reach,
                         start=None if "closed" in out.changed.values() else t.now.arcs)
    return out


def _compare(t: Town, wish: Wish) -> None:
    """Real counts. Every third one is held back and only used to see how good the rest is."""
    for n, (x, y, real) in enumerate(wish.counts):
        at = nearest(t.pieces, x, y, 60.0)
        if at is None:
            raise DrawingError(f"Count {n + 1}: no main road of the map within 60 m.")
        other = _twin(t.pieces, at)
        flow = t.now.flow[at].sum() + (t.now.flow[other].sum() if other is not None else 0)
        t.checks.append((at, real, float(flow), n % 3 == 2 and len(wish.counts) >= 3))
    used = [(real, flow) for _, real, flow, held in t.checks if not held]
    if used and sum(f for _, f in used) > 0:
        t.factor = float(np.clip(sum(r for r, _ in used) / sum(f for _, f in used), 0.1, 10))


def after(t: Town) -> list[float]:
    """The flow at each count with the numbers that are drawn."""
    out = []
    for at, *_ in t.checks:
        other = _twin(t.pieces, at)
        out.append(float(t.now.flow[at].sum() + (
            t.now.flow[other].sum() if other is not None else 0)))
    return out


def counts(content: bytes, lat: float, lon: float) -> tuple[tuple[float, float, float], ...]:
    """A list with latitude, longitude and PCU an hour in both directions."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DrawingError("Save the counts as CSV in UTF-8.") from exc
    up, side = grids._metres(lat)
    out = []
    for line in text.splitlines()[:501]:
        row = [c.strip() for c in re.split(r"[,;\t]", line)]
        if not any(row):
            continue
        try:
            a, b, v = (float(c) for c in row[:3])
        except ValueError as exc:
            if not out and not re.match(r"-?\d", row[0]):
                continue  # the heading
            raise DrawingError("Each line of the counts is: latitude, longitude, PCU an hour.") \
                from exc
        if not (abs(a) <= 90 and abs(b) <= 180 and 0 < v <= 50_000):
            raise DrawingError("Check the places and the numbers of the counts.")
        out.append(((b - lon) * side, (a - lat) * up, v))
    if not out:
        raise DrawingError("No counts were found in this file.")
    return tuple(out)


BANDS = ((0.0, "#4f9d69", "Under 50%", "FREE"), (0.5, "#c9b037", "50 to 70%", "BUSY"),
         (0.7, "#e08a1e", "70 to 100%", "DENSE"), (1.0, "#c0392b", "More than it can carry",
                                                  "FULL"))


def _about(v: float, figures: int = 3) -> int:
    """A few figures. More would look surer than it is."""
    return int(round(v, figures - 1 - int(math.floor(math.log10(v))))) if v >= 1 else 0


def _name(t: Town, n: int) -> str:
    name, p = t.pieces[n].street.name, t.pieces[n].points[len(t.pieces[n].points) // 2]
    side = ("north" if p[1] > 0 else "south") if abs(p[1]) > abs(p[0]) else (
        "east" if p[0] > 0 else "west")
    return f"{name or t.pieces[n].street.kind.title() + ' road'}, {math.hypot(*p) / 1000:.1f} km " \
           f"{side}"


def draw(t: Town) -> Drawing:
    from ..site.drawing import Drawing, number

    r, load = t.wish.reach, t.then or t.now
    d = Drawing((-r, -1.17 * r, r, r * 1.08), "Traffic of the town", signs=["Traffic engineer"])
    frame = (-r, -r, r, r)
    if t.place.water is not None and not t.place.water.is_empty:
        for g in shapely.get_parts(t.place.water.simplify(r / 400).intersection(
                shapely.box(*frame))):
            if g.geom_type == "Polygon" and g.area > (r / 100) ** 2:
                d.area(g, "WATER", "#d3e6f3")
    inside = sum(z.people for z in t.zones if z.inside)
    most = max(float(load.flow.sum(1).max()), 1.0)
    for n in np.argsort(load.ratio.max(1)):
        n = int(n)
        line = shapely.LineString(t.pieces[n].points).intersection(shapely.box(*frame))
        full = float(load.ratio[n].max())
        _, colour, _, layer = max(b for b in BANDS if full >= b[0])
        wide = 0.15 + 1.9 * math.sqrt(float(load.flow[n].sum()) / most)
        closed = t.changed.get(n) == "closed"
        for g in shapely.get_parts(line):
            if g.geom_type == "LineString" and g.length > 1:
                points = g.simplify(r / 2000).coords
                if t.changed.get(n) == "wider":
                    d.line(points, "CHANGED", "#1f6fb8", wide + 1.2)
                d.line(points, "CLOSED" if closed else layer, "#8b949e" if closed else colour,
                       0.4 if closed else wide, dash=closed)
    d.line([(-r, -r), (r, -r), (r, r), (-r, r)], "BOUNDARY", closed=True)
    d.text((0, 1.04 * r), f"Busiest hour of {t.wish.year}, {number(_about(inside), 0)} people "
           "on this map",
           "TEXT", 3.2,
           bold=True)
    for n, (_, colour, text, layer) in enumerate(BANDS):
        x = -r + n * r / 2
        d.line([(x, -1.07 * r), (x + 0.09 * r, -1.07 * r)], layer, colour, 1.6)
        d.text((x + 0.11 * r, -1.07 * r), text, "TEXT", 2.2, align="left")
    d.text((-r, -1.13 * r), "Colour: how much of its capacity a road uses. Width: how much runs "
           "on it.", "TEXT", 2.1, align="left")

    held = [(real, now) for (_, real, _, h), now in zip(t.checks, after(t)) if h]
    if held:
        good = sum(geh(now, real) < 5 for real, now in held)
        d.check(good / len(held) >= 0.85, f"{good} of {len(held)} held back counts come out with "
                "GEH under 5", "These counts took no part in the fit. 85% is the usual aim.")
    elif t.checks:
        d.check(None, "Give three counts or more, so that one can be held back as a test.")
    else:
        d.check(None, "No counts were given: this is an estimate.",
                "It shows where traffic gathers and what a change does to it. Give counts of some "
                "roads before you decide anything by the numbers of one road.")
    if not load.met:
        d.check(None, f"Drivers could still save a little by other roads (gap {100 * load.gap:.1f}"
                "%).")
    if t.level >= MORE:
        d.check(None, f"Even {MORE:g} times the usual traffic leaves these roads faster than "
                f"{t.aim:.0f} km/h", "So the level is that of twice the usual trips. Type the "
                "speed that is driven here, or give counts.")
    if t.limited:
        d.check(None, "The map is smaller than the trips of such a town.", "Trips that leave it "
                "are missing. Choose a larger area.")
    if t.then:
        a, b = t.now, t.then
        names = sorted({t.pieces[n].street.name or "a road without a name" for n in t.changed})
        long = {w: sum(t.pieces[n].long / (2 if t.pieces[n].street.one_way else 1)
                       for n, v in t.changed.items() if v == w) / 1000 for w in ("wider", "closed")}
        d.notes.append("Changed: " + ", ".join(f"{v:.1f} km {w}" for w, v in long.items() if v) +
                       f" ({', '.join(names[:4])}). A wider road has one lane more each way, up "
                       f"to {STRETCH / 1000:g} km from the click.")
        less = 100 * (1 - b.whole / a.whole)
        doubt = 100 * max(a.gap, b.gap)  # so far each answer may be from the exact one
        if abs(less) <= doubt:
            d.check(None, f"The change makes less than {doubt:.1f}% difference to all time on the "
                    "way", "That is too little to tell from the rounding of this method. Look at "
                    "the roads beside it.")
        else:
            d.check(less > 0, f"The change saves {less:.1f}% of all time on the way" if less > 0
                else f"The change costs {-less:.1f}% more time on the way")
        d.table("Before and after", ["", "Before", "After"], [
            ["Time of all vehicles here and round here, PCU hours", a.whole, b.whole],
            ["On the roads of this map", a.hours, b.hours], ["Mean speed, km/h", a.speed,
                                                                   b.speed],
            ["Roads over capacity, km", a.full, b.full]], digits=1)
    rows = []
    shown = [n for n in np.argsort(-load.ratio.max(1))
             if (np.abs(t.pieces[n].points) <= r).all(1).any()]
    for n in shown[:12]:
        w = int(load.ratio[n].argmax())
        rows.append([_name(t, int(n)), _about(load.flow[n].sum(), 2),
                     f"{100 * load.ratio[n, w]:.0f}"])
    d.table("The fullest roads", ["Road and its distance from the middle", "PCU an hour",
                                  "% of capacity"], rows)
    if t.checks:
        d.table("Counts", ["Road", "Counted", "Here", "GEH", "Use"], [
            [_name(t, at), _about(real), _about(now), f"{geh(now, real):.1f}",
             "test" if h else "fit"] for (at, real, _, h), now in zip(t.checks, after(t))])
    d.table("Vehicles in the hour", ["Kind", "Share of trips %", "Vehicles", "PCU each"], [
        [m, f"{100 * t.share[m]:.0f}" if m in t.share else "-", _about(v * t.level * t.factor),
         f"{t.units[m]:.2f}"]
        for m, v in t.vehicles.items()])
    d.table("Trips", None, [
        ["People on this map", _about(inside)], ["With the land round it", _about(t.people)],
        ["Trips of one person a day", f"{t.rate:.2f}"],
        ["Part of them in the busiest hour, %", f"{100 * t.wish.peak:g}"],
        ["Trips in the hour, also on foot", _about(t.hour)],
        ["Mean length without walks, km", f"{t.mean:.1f}"],
        ["Time of all vehicles, PCU hours", _about(load.hours)],
        ["Mean speed, km/h", f"{load.speed:.1f}"],
        ["Roads over capacity, km", f"{load.full:.1f}"]])
    lanes = sum(p.street.known for p in t.pieces) / len(t.pieces)
    d.notes += [
        f"Trips, modes and lengths: {t.city or 'Indian towns of this size'} in the survey of the "
        "Ministry of Urban Development of 2008 with its forecast of how they change. People in "
        "one vehicle are assumed: " + ", ".join(
            f"{k.lower()} {v:g}" for k, v in SEATS.items()) + ".",
        f"The amount of traffic is {MORE:g} times that of the survey, the most that is believed."
        if t.level >= MORE else "The amount of traffic is set so that the main roads have "
        f"{t.aim:.0f} km/h in the busiest hour of {t.wish.measured}, " + (
            "as you typed." if t.wish.speed else "what the survey found in towns of this size.") +
        f" That takes {100 * t.level:.0f}% of the trips that the survey would give. The others "
        "are taken to use small streets or another hour, or are fewer than in the survey.",
        "Hourly volumes and car units are from IRC:106-1990. Trunk roads count as arterials, "
        "primary and secondary roads as sub-arterials, tertiary roads as collectors. "
        f"{100 * lanes:.0f}% of the roads have their lanes on the map, for the others they are "
        "assumed.",
        f"The roads are {', '.join(t.kinds)} roads of the map. Traffic that passes through the "
        "whole area is missing, and so are small streets and waiting at signals.",
        f"People and large roads up to {t.place.reach / 1000:g} km from the middle count too, so "
        "that traffic to and from the land round the map is there.",
        f"{100 * t.inside:.0f}% of the traffic stays within its part of the town, a square of "
        f"{t.zones[0].side / 1000:.1f} km, and does not show on the map.",
        "Drivers take the quickest road until nobody can gain by another one. Time on a full "
        "road grows by the curve of the US Bureau of Public Roads (0.15, 4).",
        grids.CREDIT + " Roads: (c) OpenStreetMap contributors, ODbL.",
    ]
    if t.factor != 1:
        d.notes.append(f"All trips were multiplied by {t.factor:.2f} to fit the counts.")
    d.more |= {"facts": {"traffic.hours": round(load.hours), "traffic.speed": round(load.speed, 1),
                         "traffic.full": round(load.full, 1)}}
    return d


def geh(model: float, real: float) -> float:
    return math.sqrt(2 * (model - real) ** 2 / (model + real)) if model + real else 0.0
