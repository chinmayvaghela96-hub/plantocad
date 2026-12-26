"""Preliminary storm drainage. Lengths in m, time in minutes, flow in m3/s.

Rain is in mm/h for a return period in years. Slopes are fall divided by run.
Have a drainage engineer verify the storm, levels, soil tests and outfall.
"""

import math
from bisect import bisect_left
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

from ..model import DrawingError
from ..site.drawing import SOFT, Drawing

# FHWA HEC-22, 3rd ed. (2009), Ch. 3, Rational Method, runoff coefficient table.
# Guidance only. Always supply C, even for these surfaces.
USUAL = {"asphalt": (0.70, 0.95), "concrete": (0.80, 0.95), "roof": (0.75, 0.95),
         "brick": (0.70, 0.85)}
_GRAVITY = 9.80665  # conventional standard acceleration, 3rd CGPM (1901)


def _num(x: float, name: str, low: float = 1e-8, high: float = 1e8) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not low <= x <= high:
        raise DrawingError(f"Enter {name} from {low:g} to {high:g}.")
    return float(x)


def _items(values: Sequence, name: str, limit: int = 1000) -> Sequence:
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= limit:
        raise DrawingError(f"Give between 1 and {limit} {name}.")
    return values


def _name(value: str) -> None:
    if (not isinstance(value, str) or not value.strip() or len(value) > 40
            or not value.isprintable()):
        raise DrawingError("Give each name in 1 to 40 printable characters.")


def _axis(values: Sequence[float], name: str) -> tuple[float, ...]:
    axis = tuple(_num(x, name) for x in _items(values, name, 500))
    if any(a >= b for a, b in zip(axis, axis[1:])):
        raise DrawingError(f"List {name} in increasing order without repeats.")
    return axis


@dataclass(frozen=True)
class IDF:
    a: float
    m: float
    b: float
    n: float


@dataclass(frozen=True)
class Table:
    minutes: Sequence[float]
    years: Sequence[float]
    rates: Sequence[Sequence[float]]  # row per return period, column per duration

    def __post_init__(self) -> None:
        times, years = _axis(self.minutes, "durations"), _axis(self.years, "return periods")
        rows = tuple(_axis_row(row, len(times)) for row in _items(self.rates, "rows", 500))
        if len(rows) != len(years):
            raise DrawingError("Give one row of rain intensities per return period.")
        if any(a > b for r, s in zip(rows, rows[1:]) for a, b in zip(r, s)):
            raise DrawingError("Check the table where rarer storms have lower intensities.")
        object.__setattr__(self, "minutes", times)
        object.__setattr__(self, "years", years)
        object.__setattr__(self, "rates", rows)


def _axis_row(row: Sequence[float], count: int) -> tuple[float, ...]:
    values = tuple(_num(v, "rain intensity", high=1e5) for v in _items(row, "rates", 500))
    if len(values) != count or any(a < b for a, b in zip(values, values[1:])):
        raise DrawingError("Give one intensity per duration, level or falling across a row.")
    return values


@dataclass(frozen=True)
class Daily:
    mm: float
    years: float


Rain = IDF | Table | Daily


def _bracket(x: float, axis: Sequence[float]) -> tuple[int, int, float]:
    if x < axis[0] or x > axis[-1]:
        raise DrawingError("Extend the rain table to cover this duration and return period.")
    j = bisect_left(axis, x)
    if axis[j] == x:
        return j, j, 0
    return j - 1, j, (x - axis[j - 1]) / (axis[j] - axis[j - 1])


def intensity(rain: Rain, minutes: float, years: float) -> float:
    """Bilinear table interpolation, no extrapolation. Daily depth is for one frequency."""
    t = _num(minutes, "rain duration")
    y = _num(years, "return period")
    if isinstance(rain, IDF):
        a = _num(rain.a, "a")
        m = _num(rain.m, "m", 0, 10)
        b = _num(rain.b, "b", 0)
        n = _num(rain.n, "n", high=10)
        rate = a * y**m / (t + b)**n
    elif isinstance(rain, Daily):
        # IMD cube-root reduction, e.g. Rashid, Faruque & Alam (2012), Sylhet IDF study.
        if y != _num(rain.years, "return period") or t > 1440:
            raise DrawingError("Use the period of the daily rain and a duration up to 24 hours.")
        rate = _num(rain.mm, "one-day depth") * (t / 1440)**(1 / 3) * 60 / t
    elif isinstance(rain, Table):
        i, j, u = _bracket(t, rain.minutes)
        k, upper, v = _bracket(y, rain.years)
        low, high = rain.rates[k], rain.rates[upper]
        rate = (1 - v) * ((1 - u) * low[i] + u * low[j]) + v * ((1 - u) * high[i] + u * high[j])
    else:
        raise DrawingError("Give IDF coefficients, a rain table or a daily depth.")
    return _num(rate, "rain intensity in mm/h", high=1e5)


def concentration(entry: float, length: float, speed: float) -> float:
    return _num(entry, "entry time", 0) + _num(length, "flow length") / _num(speed, "speed") / 60


def kirpich(length: float, fall: float) -> float:
    """Kirpich (1940), small agricultural watersheds, SI form with minutes and metres."""
    length = _num(length, "flow length")
    return 0.01947 * length**0.77 * (_num(fall, "fall") / length)**-0.385


@dataclass(frozen=True)
class Surface:
    name: str
    area: float
    coefficient: float


def _areas(surfaces: Sequence[Surface]) -> tuple[float, float]:
    total = effective = 0.0
    for s in _items(surfaces, "surfaces"):
        if not isinstance(s, Surface):
            raise DrawingError("Give the name, area and coefficient for each surface.")
        _name(s.name)
        total += _num(s.area, "surface area", high=1e10)
        effective += s.area * _num(s.coefficient, "runoff coefficient", 0, 1)
    return total, effective


@dataclass(frozen=True)
class Hydrograph:
    minutes: tuple[float, ...]
    flows: tuple[float, ...]

    @property
    def peak(self) -> float:
        return max(self.flows)

    @property
    def volume(self) -> float:
        return sum(30 * (b - a) * (x + y) for a, b, x, y in self.segments())

    def segments(self) -> zip:
        return zip(self.minutes, self.minutes[1:], self.flows, self.flows[1:])


@dataclass(frozen=True)
class Runoff:
    area: float
    coefficient: float
    tc: float
    duration: float
    rate: float
    graph: Hydrograph
    surfaces: tuple[Surface, ...]
    rain: Rain
    years: float

    @property
    def peak(self) -> float:
        return self.graph.peak


def runoff(surfaces: Sequence[Surface], rain: Rain, years: float, tc: float,
           duration: float | None = None) -> Runoff:
    """Rational triangle at Tc. Modified rational for a rectangular storm of any duration.

    Assume travel times uniformly distributed from 0 to Tc. Convolving two boxes gives
    ramps of length min(duration, Tc), conserving the rain on the effective area.
    """
    area, effective = _areas(surfaces)
    tc = _num(tc, "time of concentration")
    d = tc if duration is None else _num(duration, "storm duration")
    rate = intensity(rain, d, years)
    short, long = sorted((tc, d))
    q = rate * effective / 3600000 * short / tc
    if short == long:
        graph = Hydrograph((0, tc, 2 * tc), (0, q, 0))
    else:
        graph = Hydrograph((0, short, long, tc + d), (0, q, q, 0))
    return Runoff(area, effective / area, tc, d, rate, graph, tuple(surfaces), rain, years)


@dataclass(frozen=True)
class Change:
    before: Runoff
    after: Runoff
    extra_peak: float
    extra_volume: float


def compare(before: Sequence[Surface], after: Sequence[Surface], rain: Rain, years: float,
            tc_before: float, tc_after: float, duration: float | None = None) -> Change:
    """Compare design peaks at respective Tc, or specify a common storm for volume comparison."""
    a = runoff(before, rain, years, tc_before, duration)
    b = runoff(after, rain, years, tc_after, duration)
    if not math.isclose(a.area, b.area):
        raise DrawingError("Give the same total site area before and after building.")
    return Change(a, b, b.peak - a.peak, b.graph.volume - a.graph.volume)


# Uniform flow, Manning in SI (Chow, Open-Channel Hydraulics, 1959, Ch. 5).
@dataclass(frozen=True)
class Section:
    shape: str  # circular pipe, rectangular or trapezium open drain
    width: float  # inside diameter or bed width
    height: float | None = None  # required for open drains
    side: float = 0  # horizontal per vertical on each side of a trapezium

    @property
    def rise(self) -> float:
        side = _num(self.side, "side slope", 0, 100)
        if self.shape == "circular" and self.height is None and side == 0:
            return _num(self.width, "diameter", 0.001, 100)
        if (self.shape == "rectangular" and side == 0) or (self.shape == "trapezium" and side > 0):
            _num(self.width, "bed width", 0.001, 100)
            return _num(self.height, "drain height", 0.001, 100)
        raise DrawingError("Give a pipe diameter, a rectangle or a trapezium with sloping sides.")


@dataclass(frozen=True)
class Flow:
    area: float
    perimeter: float
    speed: float
    discharge: float


def manning(section: Section, slope: float, roughness: float, depth: float | None = None) -> Flow:
    if not isinstance(section, Section):
        raise DrawingError("Choose a circular, rectangular or trapezium section.")
    height = section.rise
    d = height if depth is None else _num(depth, "water depth", 0, height)
    s = _num(slope, "fall per metre", high=10)
    n = _num(roughness, "Manning roughness", high=1)
    w = section.width
    if section.shape == "circular":
        angle = 4 * math.asin(math.sqrt(d / w))
        segment = angle - math.sin(angle)
        if angle < 0.001:  # Taylor series avoids cancellation near the invert.
            segment = angle**3 * (1 / 6 - angle**2 / 120)
        area = w * w * segment / 8
        perimeter = w * angle / 2
    else:
        area = d * (w + d * section.side)
        perimeter = w + 2 * d * math.hypot(1, section.side)
    speed = (area / perimeter)**(2 / 3) * math.sqrt(s) / n if area else 0.0
    return Flow(area, perimeter, speed, area * speed)


@dataclass(frozen=True)
class Node:
    name: str
    x: float
    y: float
    ground: float
    invert: float | None = None  # fixed outgoing bed, else lowest incoming bed
    surfaces: Sequence[Surface] = ()
    tc: float | None = None  # local inlet time


@dataclass(frozen=True)
class Drain:
    start: str
    end: str
    slope: float
    roughness: float
    sizes: Sequence[Section]  # stock sizes, in order of preference
    wall: float = 0  # assumed crown thickness for pipes, change for actual stock


@dataclass(frozen=True)
class Limits:
    min_speed: float
    max_speed: float
    cover: float
    min_slope: float
    freeboard: float


@dataclass(frozen=True)
class Reach:
    drain: Drain
    section: Section
    length: float
    area: float
    effective: float
    tc: float
    rate: float
    peak: float
    capacity: float
    depth: float
    speed: float
    travel: float
    upstream: float
    downstream: float
    cover: float | None
    freeboard: float | None
    failures: tuple[str, ...]


@dataclass
class Network:
    nodes: dict[str, Node]
    inverts: dict[str, float]
    reaches: list[Reach]
    years: float
    limits: Limits
    rain: Rain


def _trial(drain: Drain, size: Section, limits: Limits, a: Node, b: Node, bed: float,
           length: float, area: float, effective: float, tc: float, rate: float) -> Reach:
    q = rate * effective / 3600000
    s, n = drain.slope, drain.roughness
    end = bed - s * length
    available = min(a.ground - bed, b.ground - end)
    problems = []
    cover = free = None
    height = size.rise
    pipe = size.shape == "circular"
    if pipe:
        cover = available - height - drain.wall
        if cover + 1e-9 < limits.cover:
            problems.append(f"Cover {cover:.3f} m is below {limits.cover:g} m.")
        usable = height
    else:
        height = max(0, min(height, available))
        usable = max(0, height - limits.freeboard)
    capacity = manning(size, s, n, usable).discharge
    full = manning(size, s, n, height)
    if q > capacity + 1e-12:
        problems.append(f"Peak {q:.5g} exceeds capacity {capacity:.5g} m3/s.")
    # Conservative full-pipe capacity. Use the shallow normal-depth root below it.
    depth = height
    if q == 0:
        depth = 0.0
    elif q < full.discharge:
        lo, hi = 0.0, height
        for _ in range(42):
            mid = (lo + hi) / 2
            if manning(size, s, n, mid).discharge < q:
                lo = mid
            else:
                hi = mid
        depth = hi
    speed = manning(size, s, n, depth).speed
    if not pipe:
        free = min(size.rise, available) - depth
        if free + 1e-9 < limits.freeboard or q > full.discharge:
            problems.append(f"Freeboard of {limits.freeboard:g} m cannot be maintained.")
    if not limits.min_speed <= speed <= limits.max_speed:
        problems.append(f"Speed {speed:.3g} m/s is outside "
                        f"{limits.min_speed:g} to {limits.max_speed:g} m/s.")
    if s < limits.min_slope:
        problems.append(f"Fall {s:g} m/m is below {limits.min_slope:g} m/m.")
    if b.invert is not None and end + 1e-9 < b.invert:
        problems.append(f"Receiving invert at {b.name} is higher than the arriving drain.")
    travel = length / speed / 60 if speed else 0.0
    if q and not speed:
        problems.append("No flow depth is available, so travel time is unknown.")
    return Reach(drain, size, length, area, effective, tc, rate, q, capacity, depth, speed,
                 travel, bed, end, cover, free, tuple(problems))


def design(nodes: Sequence[Node], drains: Sequence[Drain], rain: Rain, years: float,
           limits: Limits) -> Network:
    """Recompute intensity at each junction for the longest arriving time and all upstream CA."""
    if not isinstance(limits, Limits):
        raise DrawingError("Give speed, cover, fall and freeboard limits.")
    low = _num(limits.min_speed, "least speed", 0)
    _num(limits.max_speed, "greatest speed", max(low, 1e-8))
    _num(limits.cover, "least cover", 0)
    _num(limits.min_slope, "least fall per metre", 0, 10)
    _num(limits.freeboard, "least freeboard", 0)
    lookup, incoming, outgoing = {}, {}, {}
    for node in _items(nodes, "nodes"):
        if not isinstance(node, Node):
            raise DrawingError("Give the name, position and level of each node.")
        _name(node.name)
        if node.name in lookup:
            raise DrawingError("Give every node a different name.")
        for z in (node.x, node.y, node.ground):
            _num(z, "coordinates and levels", -1e8)
        if node.invert is not None:
            _num(node.invert, "invert level", -1e8, node.ground)
        lookup[node.name] = node
        incoming[node.name] = []
    for d in _items(drains, "drains"):
        if not isinstance(d, Drain):
            raise DrawingError("Give the ends, fall, roughness and sizes of each drain.")
        _name(d.start)
        _name(d.end)
        if d.start not in lookup or d.end not in lookup:
            raise DrawingError("Connect both ends of every drain to named nodes.")
        if d.start in outgoing:
            raise DrawingError(f"Remove the flow split at {d.start}.")
        outgoing[d.start] = d
        incoming[d.end].append(d.start)
    waiting = {k: len(v) for k, v in incoming.items()}
    ready = deque(k for k in waiting if not waiting[k])
    order = []
    while ready:
        k = ready.popleft()
        order.append(k)
        if k in outgoing:
            end = outgoing[k].end
            waiting[end] -= 1
            if not waiting[end]:
                ready.append(end)
    if len(order) != len(lookup):
        raise DrawingError("Remove the loop so each drain leads to an outlet.")
    reaches, beds = {}, {}
    for k in order:
        a = lookup[k]
        upstream = [reaches[key] for key in incoming[k]]
        if a.invert is None and not upstream:
            raise DrawingError(f"Give the starting invert at {k}.")
        bed = a.invert if a.invert is not None else min(r.downstream for r in upstream)
        beds[k] = bed
        if not isinstance(a.surfaces, (list, tuple)):
            raise DrawingError(f"List the surfaces at {k}.")
        if k not in outgoing:
            if not upstream or a.surfaces or a.tc is not None:
                raise DrawingError(f"Connect {k} and put its runoff upstream of an outlet.")
            continue
        area, effective, tc = 0.0, 0.0, 0.0
        if a.surfaces:
            area, effective = _areas(a.surfaces)
            tc = _num(a.tc, "local inlet time")
        elif a.tc is not None or not upstream:
            raise DrawingError(f"Give surfaces with an inlet time at {k}.")
        # A dry branch must not reduce the design intensity for a wet inlet.
        times = [tc] if effective else []
        for r in upstream:
            area += r.area
            effective += r.effective
            if r.effective:
                times.append(r.tc + r.travel)
        tc = max(times) if times else max([tc, *(r.tc for r in upstream)])
        rate = intensity(rain, tc, years)
        d = outgoing[k]
        b = lookup[d.end]
        length = _num(math.hypot(b.x - a.x, b.y - a.y), "drain length", 0.001)
        _num(d.slope, "drain fall per metre", high=10)
        _num(d.roughness, "Manning roughness", high=1)
        _num(d.wall, "pipe crown thickness", 0, 10)
        choices = []
        sizes = _items(d.sizes, "stock sizes", 100)
        for section in sizes:
            if not isinstance(section, Section):
                raise DrawingError("Give the stock sections in order of preference.")
            _ = section.rise
        for section in sizes:
            trial = _trial(d, section, limits, a, b, bed, length, area, effective, tc, rate)
            choices.append(trial)
            if not trial.failures:
                break
        # Prefer a passing size, then one carrying the flow, then the greatest capacity.
        reaches[k] = min(choices, key=lambda r: (
            bool(r.failures), max(0, r.peak - r.capacity), len(r.failures)))
    return Network(lookup, beds, list(reaches.values()), years, limits, rain)


@dataclass(frozen=True)
class Routing:
    seconds: list[float]
    storage: list[float]
    outflow: list[float]
    released: float
    peak: float
    volume: float  # greatest storage
    area: float


def _outlet(diameter: float, cd: float) -> float:
    # Torricelli, free discharge to air. User supplies the discharge coefficient.
    opening = math.pi * _num(diameter, "orifice diameter", high=100)**2 / 4
    return _num(cd, "discharge coefficient", high=1) * opening * math.sqrt(2 * _GRAVITY)


def _steps(graph: Hydrograph, step: float) -> list[tuple[float, float]]:
    """Seconds and exact volume under each linear piece."""
    _num(step, "routing step in seconds")
    if not isinstance(graph, Hydrograph):
        raise DrawingError("Give a hydrograph of minutes and flows.")
    times = _items(graph.minutes, "times", 10000)
    flows = _items(graph.flows, "flows", 10000)
    if len(times) != len(flows) or len(times) < 2 or times[0] != 0:
        raise DrawingError("Give matching times and flows starting at minute zero.")
    for t, q in zip(times, flows):
        _num(t, "time", 0, 2e8)
        _num(q, "flow", 0, 1e12)
    parts = []
    for a, b, x, y in graph.segments():
        if b <= a:
            raise DrawingError("Give the hydrograph in strictly increasing time order.")
        count = math.ceil((b - a) * 60 / step)
        # Resolve short ramps even when the requested maximum step spans the whole storm.
        if x != y:
            count = max(count, 32)
        if count + len(parts) > 200000:
            raise DrawingError("Use a larger step to keep routing within 200,000 intervals.")
        dt = (b - a) * 60 / count
        parts.extend((dt, dt * (x + (y - x) * ((i + 0.5) / count))) for i in range(count))
    return parts


def _pool(parts: list[tuple[float, float]], area: float, outlet: float,
          record: bool) -> Routing:
    # Trapezoidal continuity (Modified Puls). With y = sqrt(storage), solve
    # y² + dt*k*y/2 = old storage + inflow volume - dt*old outflow/2.
    k = outlet / math.sqrt(area)
    t = stored = released = greatest = out = 0.0
    times, volumes, rates = [0.0], [0.0], [0.0]
    for dt, added in parts:
        total = stored + added
        rhs = total - dt * out / 2
        half = dt * k / 4
        dry = rhs < 0
        if dry:
            # Empty before the step ends. With residual inflow use an implicit end rate.
            rhs = total if added else 0.0
            half *= 2
        y = rhs / (math.sqrt(rhs + half * half) + half)
        stored = y * y
        new_out = k * y
        greatest = max(greatest, stored)
        if record:
            if dry:
                released += dt * new_out if added else total
            else:
                released += dt * (out + new_out) / 2
            t += dt
            times.append(t)
            volumes.append(stored)
            rates.append(new_out)
        out = new_out
    return Routing(times, volumes, rates, released, k * math.sqrt(greatest), greatest, area)


def route(graph: Hydrograph, area: float, diameter: float, cd: float,
          step_seconds: float = 5) -> Routing:
    """Initially empty, constant plan area, outlet centre at datum. Stop at the last inflow time."""
    return _pool(_steps(graph, step_seconds), _num(area, "pool area", high=1e12),
                 _outlet(diameter, cd), True)


@dataclass(frozen=True)
class Storage:
    duration: float
    volume: float
    trials: list[tuple[float, float]]  # minutes, required m3
    permitted: float
    diameter: float | None = None
    routing: Routing | None = None


def storage(surfaces: Sequence[Surface], rain: Rain, years: float, tc: float,
            durations: Sequence[float], permitted: float, *, depth: float | None = None,
            cd: float | None = None, step_seconds: float = 5) -> Storage:
    """Size for a regulated release, or supply depth and Cd to size a bottom orifice and pool.

    For the regulator integrate just the part of each trapezoid above the allowed rate.
    For the orifice choose the opening at full head and find the footprint by bisection.
    """
    limit = _num(permitted, "allowed discharge", 0)
    _num(step_seconds, "routing step in seconds")
    storms = _axis(durations, "storm durations")
    outlet = diameter = None
    if depth is not None or cd is not None:
        head = _num(depth, "usable head")
        unit = _outlet(1, cd)
        if not limit:
            raise DrawingError("Use regulated storage without an orifice for zero release.")
        diameter = math.sqrt(limit / (unit * math.sqrt(head)))
        outlet = _outlet(diameter, cd)
    trials, work = [], 0
    for d in storms:
        graph = runoff(surfaces, rain, years, tc, d).graph
        excess = max(0, graph.peak - limit)
        if not excess:
            volume = 0.0
        elif outlet is None:
            volume = 60 * excess * (abs(d - tc) + min(d, tc) * excess / graph.peak)
        else:
            parts = _steps(graph, step_seconds)
            work += len(parts)
            if work > 200000:
                raise DrawingError("Use fewer durations or a larger step for the storage search.")
            lo, hi = 0.0, graph.volume / head
            for _ in range(42):
                mid = (lo + hi) / 2
                if _pool(parts, mid, outlet, False).volume > head * mid:
                    lo = mid
                else:
                    hi = mid
            volume = hi * head
        trials.append((d, volume))
    critical, volume = max(trials, key=lambda row: row[1])
    result = None
    if diameter is not None and volume:
        graph = runoff(surfaces, rain, years, tc, critical).graph
        result = route(graph, volume / head, diameter, cd, step_seconds)
    return Storage(critical, volume, trials, limit, diameter, result)


@dataclass(frozen=True)
class Recharge:
    area: float
    length: float
    volume: float  # excavation
    drain_hours: float


def recharge(volume: float, width: float, depth: float, voids: float, soil_mm_h: float,
             hours: float) -> Recharge:
    """Pit or trench accepting the full batch immediately, infiltrating through the base only."""
    volume = _num(volume, "water volume")
    width = _num(width, "width")
    depth = _num(depth, "depth")
    voids = _num(voids, "void fraction", high=1)
    rate = _num(soil_mm_h, "tested infiltration in mm/h") / 1000
    hours = _num(hours, "time to empty in hours")
    area = max(volume / (depth * voids), volume / (rate * hours))
    return Recharge(area, area / width, area * depth, volume / (rate * area))


_BLUE, _RED, _EARTH = "#126294", "#b3261e", "#885633"
_REVIEW = "A drainage engineer must check the storm, levels, sizes and discharge consent."


def _size(s: Section) -> str:
    if s.shape == "circular":
        return f"Dia {s.width:g}"
    suffix = f", {s.side:g}H:1V" if s.side else ""
    return f"{s.width:g} x {s.height:g}{suffix}"


def _sheet(box: tuple[float, float, float, float], name: str, graph: bool = False) -> Drawing:
    d = Drawing(box, name, graph=graph)
    d.colors = {"DRAIN": 5, "GROUND": 32, "FAIL": 1, "GRID": 9, "TEXT": 7, "BEFORE": 3}
    d.signs = ["Drainage engineer"]
    d.notes.append(_REVIEW)
    return d


def _rain_note(rain: Rain, years: float) -> str:
    if isinstance(rain, Daily):
        source = f"IMD cube-root estimate from {rain.mm:g} mm in 24 h. Check local short storms."
    elif isinstance(rain, IDF):
        source = f"IDF in minutes, a={rain.a:g}, m={rain.m:g}, b={rain.b:g}, n={rain.n:g}."
    else:
        source = "Linear interpolation of supplied intensities in minutes and years."
    return f"{years:g} year rain. {source}"


def plan(net: Network) -> Drawing:
    """Plan in surveyed coordinates. Labels give ground, outgoing invert and section in metres."""
    xs = [n.x for n in net.nodes.values()]
    ys = [n.y for n in net.nodes.values()]
    pad = max(1, 0.15 * max(max(xs) - min(xs), max(ys) - min(ys)))
    d = _sheet((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad), "Storm drains")
    levels, sizes, flows, inputs = [], [], [], []
    for r in net.reaches:
        link = r.drain
        a, b = net.nodes[link.start], net.nodes[link.end]
        name = f"{a.name} to {b.name}"
        color, layer = (_RED, "FAIL") if r.failures else (_BLUE, "DRAIN")
        d.line([(a.x, a.y), (b.x, b.y)], layer, color, 0.55)
        ux, uy = (b.x - a.x) / r.length, (b.y - a.y) / r.length
        x, y = (a.x + b.x) / 2, (a.y + b.y) / 2
        f = min(d.mm(3), 0.1 * r.length)
        d.line([(x - f * (ux - uy / 2), y - f * (uy + ux / 2)), (x, y),
                (x - f * (ux + uy / 2), y - f * (uy - ux / 2))], layer, color, 0.4)
        d.text((x - uy * d.mm(3), y + ux * d.mm(3)), _size(r.section), "TEXT", 2.3,
               math.degrees(math.atan2(uy, ux)), color, halo=True)
        d.check(not r.failures, name, " ".join(r.failures) or "Within the supplied limits.")
        levels.append([name, r.length, r.upstream, r.downstream, link.slope])
        inputs.append([name, r.section.shape, link.roughness,
                       link.wall if r.cover is not None else "-", r.effective])
        sizes.append([name, _size(r.section), r.depth, r.speed,
                      "-" if r.cover is None else r.cover,
                      "-" if r.freeboard is None else r.freeboard])
        flows.append([name, r.area, r.tc, r.travel, r.rate, r.peak * 1000, r.capacity * 1000])
    for k, n in net.nodes.items():
        f = d.mm(1.3)
        d.line([(n.x + f, n.y), (n.x, n.y + f), (n.x - f, n.y), (n.x, n.y - f)],
               "DRAIN", _BLUE, 0.35, closed=True)
        d.text((n.x, n.y + 3 * f), f"{k}  GL {n.ground:.3f}", "TEXT", bold=True, halo=True)
        d.text((n.x, n.y - 3 * f), f"IL {net.inverts[k]:.3f}", "TEXT", halo=True)
    d.table("Bed levels (m)", ["Drain", "Run", "Start", "End", "Fall m/m"], levels, 5)
    d.table("Design inputs", ["Drain", "Shape", "n", "Wall m", "CA m2"], inputs, 4)
    d.table("Sections (m)", ["Drain", "Size", "Depth", "m/s", "Cover", "Free"], sizes, 3)
    d.table(f"{net.years:g} year storm", ["Drain", "m2", "Tc min", "Run min", "mm/h",
                                        "L/s", "Max L/s"], flows, 3)
    lim = net.limits
    d.notes += [_rain_note(net.rain, net.years),
                f"Speed {lim.min_speed:g} to {lim.max_speed:g} m/s. Minimum cover {lim.cover:g} m, "
                f"fall {lim.min_slope:g} m/m and freeboard {lim.freeboard:g} m.",
                "GL is ground and IL is the outgoing bed or outlet level. Red drains fail a check.",
                "Uniform flow only. Check tailwater, junction losses and intermediate ground.",
                "Travel times on overloaded drains are provisional. Recheck downstream times."]
    return d


def long_section(net: Network, start: str, vertical: float = 5) -> Drawing:
    """Follow one branch to its outfall, drawing drops at junctions."""
    by_start = {r.drain.start: r for r in net.reaches}
    _name(start)
    if start not in by_start:
        raise DrawingError("Choose a starting node with an outgoing drain.")
    v = _num(vertical, "vertical exaggeration", 0.1, 1000)
    line, levels = [], []
    while start in by_start:
        r = by_start[start]
        line.append(r)
        start = r.drain.end
        levels.extend([r.upstream, r.downstream, net.inverts[start], net.nodes[start].ground,
                       net.nodes[r.drain.start].ground, r.upstream + r.section.rise])
    base = math.floor(min(levels))
    length = sum(r.length for r in line)
    top = (max(levels) - base) * v
    pad = max(1, 0.1 * max(length, top))
    d = _sheet((-pad, -pad, length + pad, top + pad), f"Long section, vertical x{v:g}")
    rows = []
    x = 0.0
    for r in line:
        a, b = net.nodes[r.drain.start], net.nodes[r.drain.end]
        end = x + r.length
        y0, y1 = (r.upstream - base) * v, (r.downstream - base) * v
        z = (net.inverts[b.name] - base) * v
        d.line([(x, (a.ground - base) * v), (end, (b.ground - base) * v)], "GROUND", _EARTH, 0.5)
        d.line([(x, y0), (end, y1), (end, z)], "DRAIN", _RED if r.failures else _BLUE, 0.5)
        rise = r.section.rise * v
        d.line([(x, y0 + rise), (end, y1 + rise)], "DRAIN", _BLUE, dash=True)
        d.text(((x + end) / 2, min(y0, y1) - d.mm(4)), _size(r.section), "TEXT")
        if not rows:
            rows.append([a.name, x, a.ground, "-", r.upstream])
        rows.append([b.name, end, b.ground, r.downstream, net.inverts[b.name]])
        x = end
    for name, x, ground, _, bed in rows:
        y = (ground - base) * v
        d.line([(x, y), (x, (bed - base) * v)], "GRID", SOFT, dash=True)
        d.text((x, y + d.mm(5)), name, "TEXT", bold=True)
        d.text((x, -d.mm(5)), f"{x:g} m", "TEXT")
    d.table("Levels (m)", ["Node", "Chainage", "Ground", "In", "Out"], rows, 3)
    d.notes.append(f"Datum {base:g} m. Brown is ground, dashed blue is the section top.")
    return d


def hydrograph(result: Runoff | Change, tank: Storage | None = None) -> Drawing:
    """Plot one storm or overlay before and after building."""
    storms = [("Runoff", result)] if isinstance(result, Runoff) else [
        ("Before", result.before), ("After", result.after)]
    d = _sheet((-28, -18, 238, 152), "Runoff hydrograph", True)
    duration = max(r.graph.minutes[-1] for _, r in storms)
    peak = max(r.peak for _, r in storms) or 0.001
    for i in range(6):
        x, y = i * 44, i * 24
        d.line([(0, y), (220, y)], "GRID", SOFT, 0.14)
        d.text((-3, y), f"{200 * i * peak:.4g}", "TEXT", align="right")
        d.text((x, -5), f"{i * duration / 5:.4g}", "TEXT")
    d.line([(0, 120), (0, 0), (220, 0)], "GRID")
    d.text((110, -12), "Minutes from start", "TEXT")
    d.text((0, 130), "Flow (L/s)", "TEXT")
    rows, areas = [], []
    for i, (name, r) in enumerate(storms):
        layer, color = ("BEFORE", "#447542") if name == "Before" else ("DRAIN", _BLUE)
        d.line([(220 * t / duration, 120 * q / peak)
                for t, q in zip(r.graph.minutes, r.graph.flows)], layer, color, 0.6, dash=i == 0)
        d.text((66 + 90 * i, 138), f"{name}  {r.peak * 1000:.4g} L/s", layer, color=color)
        rows.append([name, r.duration, r.tc, r.rate, r.peak * 1000, r.graph.volume])
        for s in r.surfaces:
            areas.append([name, s.name, s.area, s.coefficient])
            bounds = USUAL.get(s.name.lower())
            if bounds and not bounds[0] <= s.coefficient <= bounds[1]:
                d.check(None, f"Check {s.name} runoff coefficient.",
                        f"HEC-22 usually gives {bounds[0]} to {bounds[1]}.")
    d.table("Storms", ["Case", "Min", "Tc min", "mm/h", "L/s", "m3"], rows, 3)
    d.table("Catchment", ["Case", "Surface", "m2", "C"], areas, 3)
    d.table("Hydrograph", ["Case", "Minutes", "L/s"],
            [[name, t, q * 1000] for name, r in storms
             for t, q in zip(r.graph.minutes, r.graph.flows)], 4)
    d.notes.append(_rain_note(storms[0][1].rain, storms[0][1].years))
    if len(storms) == 2 and result.before.duration != result.after.duration:
        d.notes.append("Design storms have different durations. Compare volumes at equal duration.")
    if tank is not None:
        d.table("Storage by duration", ["Minutes", "m3"], [list(p) for p in tank.trials], 4)
        d.notes.append(f"Allow {tank.permitted * 1000:g} L/s. Provide {tank.volume:.4g} m3 "
                       f"for the {tank.duration:g} minute storm.")
        if tank.routing:
            d.check(tank.routing.peak <= tank.permitted * (1 + 1e-9),
                    f"Routed peak {tank.routing.peak * 1000:.4g} L/s",
                    f"Orifice diameter {tank.diameter:.5g} m, area {tank.routing.area:.5g} m2.")
    d.notes.append("Uniform rain and a linear rise and fall. Check local rainfall and inlet times.")
    return d
