"""Static travel demand for one hour at a time. Rows are origins, columns destinations.

All behavioural inputs come from the caller. No local rates, standards or approval
thresholds are inferred. A traffic engineer must check the surveys and model.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from heapq import heappop, heappush

import numpy as np
from numpy.typing import ArrayLike

from ..model import DrawingError
from ..site.drawing import Drawing

# Computational limits, not design advice.
MAX_ZONES = 500
MAX_LINKS = 50_000
Progress = Callable[[int, float], bool | None]


def _number(x: float, name: str, low: float = 0, high: float = 1e9) -> float:
    if (isinstance(x, bool) or not isinstance(x, (int, float, np.integer, np.floating))
            or not low <= x <= high or not math.isfinite(x)):
        raise DrawingError(f"Enter {name} between {low:g} and {high:g}.")
    return float(x)


def _size(items: Sequence, name: str, limit: int) -> int:
    if not isinstance(items, (list, tuple, np.ndarray)) or (
        isinstance(items, np.ndarray) and not items.ndim
    ) or not 1 <= len(items) <= limit:
        raise DrawingError(f"Supply between 1 and {limit} {name}.")
    return len(items)


def _array(values: ArrayLike, name: str, shape: tuple[int, ...]) -> np.ndarray:
    try:
        if len(values) == shape[0]:
            if len(shape) == 2 and any(len(row) != shape[1] for row in values):
                raise ValueError
            a = np.asarray(values)
            if (a.shape == shape and a.dtype.kind in "iuf" and np.isfinite(a).all()
                    and a.min() >= 0 and a.max() <= 1e12):
                if not isinstance(values, np.ndarray):
                    cells = (v for row in values for v in row) if a.ndim == 2 else iter(values)
                    if any(isinstance(v, (bool, np.bool_)) for v in cells):
                        raise ValueError
                return a.astype(float)
    except (TypeError, ValueError, OverflowError):
        pass
    raise DrawingError(f"Enter non-negative {name} of shape {shape} up to 10^12.")


def _matrix(values: ArrayLike, name: str = "trips") -> np.ndarray:
    n = _size(values, "zones", MAX_ZONES)
    return _array(values, name, (n, n))


@dataclass(frozen=True)
class Zone:
    population: float
    made_per_person: float
    attractors: float  # e.g. jobs, or population again for a residential rate
    drawn_per_attractor: float


@dataclass
class Ends:
    made: np.ndarray
    drawn: np.ndarray
    attraction_factor: float


def generate(zones: Sequence[Zone], *, scale_attractions: bool = False) -> Ends:
    """Person trips in the hour. Scaling to productions needs explicit consent."""
    _size(zones, "zones", MAX_ZONES)
    if not all(isinstance(z, Zone) for z in zones) or type(scale_attractions) is not bool:
        raise DrawingError("Supply a Zone for each area and choose whether to scale attractions.")
    p = np.array([_number(z.population, "population") *
                  _number(z.made_per_person, "production rate") for z in zones])
    a = np.array([_number(z.attractors, "attractors") *
                  _number(z.drawn_per_attractor, "attraction rate") for z in zones])
    if min(p.sum(), a.sum()) <= 0 or max(p.sum(), a.sum()) > 1e12:
        raise DrawingError("Enter positive totals of at most 10^12 trips on each side.")
    if not scale_attractions and not math.isclose(p.sum(), a.sum(), rel_tol=1e-12):
        raise DrawingError("Match the totals or choose to scale attractions to productions.")
    factor = float(p.sum() / a.sum()) if scale_attractions else 1.0
    return Ends(p, a * factor, factor)


@dataclass
class Distribution:
    trips: np.ndarray
    beta_per_km: float
    mean_m: float


def gravity(made: ArrayLike, drawn: ArrayLike, distances_m: ArrayLike, *,
            beta_per_km: float | None = None, target_m: float | None = None) -> Distribution:
    """Furness (1965) balancing with exponential impedance and optional mean calibration."""
    d = _matrix(distances_m, "distances in metres")
    n = len(d)
    p = _array(made, "productions", (n,))
    a = _array(drawn, "attractions", (n,))
    total = p.sum()
    if total <= 0 or not math.isclose(total, a.sum(), rel_tol=1e-12):
        raise DrawingError("Supply matching, positive trip totals.")
    if (beta_per_km is None) == (target_m is None):
        raise DrawingError("Give either a deterrence coefficient or a mean trip length.")
    active = np.ix_(p > 0, a > 0)
    rows, cols = p[p > 0, None], a[a > 0]
    # Row and column factors cancel in balancing. Remove them before exponentiation.
    cost = d[active] / 1000
    cost -= cost.min(axis=1, keepdims=True)
    cost -= cost.min(axis=0)

    def balance(beta: float) -> Distribution:
        w = np.exp(-beta * cost)
        for _ in range(5000):
            w *= rows / w.sum(axis=1, keepdims=True)
            w *= cols / w.sum(axis=0)
            if np.max(abs(w.sum(axis=1, keepdims=True) / rows - 1)) < 1e-10:
                trips = np.zeros_like(d)
                trips[active] = w
                return Distribution(trips, beta, float((trips * d).sum() / total))
        raise DrawingError("Check the mean or reduce deterrence so both margins can balance.")

    if beta_per_km is not None:
        return balance(_number(beta_per_km, "deterrence"))
    target = _number(target_m, "mean distance in metres", 0, 1e12)
    tolerance = max(1e-6, target * 1e-8)
    first = balance(0)
    if abs(first.mean_m - target) <= tolerance:
        return first
    if target > first.mean_m or target < d[active].min() or not cost.max():
        raise DrawingError("Choose a mean attainable with non-negative deterrence.")
    lo, hi = 0.0, 1 / cost.max()
    for _ in range(60):
        result = balance(hi)
        if abs(result.mean_m - target) <= tolerance:
            return result
        if result.mean_m < target:
            break
        lo, hi = hi, hi * 2
    else:
        raise DrawingError("Increase the mean trip length to an attainable value.")
    for _ in range(60):
        mid = (lo + hi) / 2
        result = balance(mid)
        if abs(result.mean_m - target) <= tolerance:
            return result
        if result.mean_m > target:
            lo = mid
        else:
            hi = mid
    raise DrawingError("Check the requested mean and the distances.")


@dataclass(frozen=True)
class Mode:
    name: str
    minutes: ArrayLike
    rupees: ArrayLike
    constant: float
    per_minute: float
    per_rupee: float
    occupancy: float  # people per vehicle
    pcu: float  # car units per vehicle, zero for modes off this road network


@dataclass
class Split:
    people: dict[str, np.ndarray]
    car_units: np.ndarray


def split(trips: ArrayLike, modes: Sequence[Mode]) -> Split:
    """Multinomial logit (McFadden, 1974), with user utilities for each mode."""
    q = _matrix(trips)
    _size(modes, "modes", 32)
    utilities, factors = {}, []
    for m in modes:
        if (not isinstance(m, Mode) or not isinstance(m.name, str) or not m.name.strip()
                or m.name in utilities):
            raise DrawingError("Give each mode a distinct name.")
        t = _array(m.minutes, "minutes", q.shape)
        c = _array(m.rupees, "fares", q.shape)
        utilities[m.name] = (_number(m.constant, "mode constant", -1e9)
                             + _number(m.per_minute, "time coefficient", -1e9) * t
                             + _number(m.per_rupee, "cost coefficient", -1e9) * c)
        factors.append(_number(m.pcu, "car units") / _number(m.occupancy, "occupancy", 1e-6))
    u = np.stack(list(utilities.values()))
    weights = np.exp(u - u.max(axis=0))
    people = q * (weights / weights.sum(axis=0))
    car_units = np.einsum("i,ijk->jk", factors, people)
    if car_units.sum() > 1e12:
        raise DrawingError("Check occupancy and car units so the total is at most 10^12 PCU/h.")
    return Split(dict(zip(utilities, people)), car_units)


@dataclass
class Forecast:
    low: np.ndarray
    middle: np.ndarray
    high: np.ndarray


def forecast(trips: ArrayLike, low: ArrayLike, middle: ArrayLike, high: ArrayLike) -> Forecast:
    """Direct growth, with a multiplier for the whole matrix or one per OD pair."""
    q = _matrix(trips)
    factors = [_number(f, "growth factor") if np.isscalar(f)
               else _array(f, "growth factors", q.shape) for f in (low, middle, high)]
    if np.any(factors[0] > factors[1]) or np.any(factors[1] > factors[2]):
        raise DrawingError("Order growth factors from low to high for every zone pair.")
    if (q * factors[2]).sum() > 1e12:
        raise DrawingError("Check growth factors so the forecast is at most 10^12 trips.")
    return Forecast(*(q * f for f in factors))


@dataclass(frozen=True)
class Node:
    x: float
    y: float


@dataclass(frozen=True)
class BPR:
    # Assumptions, change here or pass local calibration. BPR Traffic Assignment Manual (1964).
    alpha: float = 0.15
    power: float = 4.0


@dataclass(frozen=True)
class Curve:
    """User knots (flow/capacity, time/free time), linear between and past the last two."""

    points: Sequence[tuple[float, float]]


@dataclass(frozen=True)
class Link:
    start: int
    end: int
    length_m: float
    speed_kph: float
    capacity: float  # PCU/hour in each direction
    one_way: bool
    curve: BPR | Curve = BPR()


@dataclass(frozen=True)
class Network:
    nodes: Sequence[Node]
    links: Sequence[Link]
    zones: Sequence[int]  # node indices, in matrix order
    through: bool = True  # False: a zone is the middle of an area, nobody drives through it


@dataclass(frozen=True)
class Arc:
    link: int
    start: int
    end: int


def _index(i: int, size: int, name: str) -> int:
    if not isinstance(i, (int, np.integer)) or isinstance(i, bool) or not 0 <= i < size:
        raise DrawingError(f"Use a {name} index from 0 to {size - 1}.")
    return int(i)


class _Graph:
    def __init__(self, network: Network):
        if not isinstance(network, Network):
            raise DrawingError("Supply a road network.")
        n = _size(network.nodes, "nodes", MAX_LINKS)
        _size(network.links, "links", MAX_LINKS)
        _size(network.zones, "zones", MAX_ZONES)
        for node in network.nodes:
            if not isinstance(node, Node):
                raise DrawingError("Give each node its coordinates in metres.")
            _number(node.x, "easting", -1e9)
            _number(node.y, "northing", -1e9)
        self.zones = [_index(i, n, "zone node") for i in network.zones]
        if len(set(self.zones)) != len(self.zones):
            raise DrawingError("Choose a different road node for each zone.")
        self.ends = set() if network.through else set(self.zones)
        self.arcs: list[Arc] = []
        self.adj: list[list[tuple[int, int]]] = [[] for _ in range(n)]
        free, capacity, alpha, power = [], [], [], []
        self.tables: list[tuple[int, np.ndarray, np.ndarray]] = []
        for i, link in enumerate(network.links):
            if not isinstance(link, Link) or type(link.one_way) is not bool:
                raise DrawingError("Give each link its data and mark it one-way or two-way.")
            u = _index(link.start, n, "node")
            v = _index(link.end, n, "node")
            if u == v:
                raise DrawingError("Choose different nodes for the ends of a link.")
            length = _number(link.length_m, "length in metres", 1e-6)
            speed = _number(link.speed_kph, "speed in km/h", 1e-6)
            cap = _number(link.capacity, "capacity in PCU/h", 1e-6)
            curve = link.curve
            if isinstance(curve, BPR):
                a = _number(curve.alpha, "BPR alpha")
                b = _number(curve.power, "BPR power", 1e-6, 12)
            elif isinstance(curve, Curve):
                k = _size(curve.points, "delay points", 1000)
                x, y = _array(curve.points, "delay points", (k, 2)).T
                if k < 2 or x[0] != 0 or y[0] != 1 or min(np.diff(x)) < 1e-9 or min(np.diff(y)) < 0:
                    raise DrawingError("Start at (0, 1), increase flow and never reduce time.")
                a, b = 0.0, 1.0
            else:
                raise DrawingError("Choose BPR or a table of delays for each link.")
            for start, end in ([(u, v)] if link.one_way else [(u, v), (v, u)]):
                j = len(self.arcs)
                self.arcs.append(Arc(i, start, end))
                self.adj[start].append((end, j))
                free.append(0.06 * length / speed)  # 60 minutes/hour, 1000 metres/km
                capacity.append(cap)
                alpha.append(a)
                power.append(b)
                if isinstance(curve, Curve):
                    self.tables.append((j, x, y))
        self.free = np.array(free)
        self.capacity = np.array(capacity)
        self.alpha = np.array(alpha)
        self.power = np.array(power)

    def times(self, flow: np.ndarray) -> np.ndarray:
        ratio = flow / self.capacity
        factor = 1 + self.alpha * ratio**self.power
        for j, x, y in self.tables:
            r = ratio[j]
            if r <= x[-1]:
                factor[j] = np.interp(r, x, y)
            else:
                factor[j] = y[-1] + (r - x[-1]) * (y[-1] - y[-2]) / (x[-1] - x[-2])
        return self.free * factor

    def slopes(self, flow: np.ndarray) -> np.ndarray:
        """Diagonal of the Beckmann Hessian, with right slopes at table knots."""
        ratio = flow / self.capacity
        slope = self.alpha * self.power * np.power(
            ratio, self.power - 1, out=np.zeros_like(flow), where=ratio > 0)
        linear = self.power == 1
        slope[linear] = self.alpha[linear]
        for j, x, y in self.tables:
            i = min(len(x) - 1, int(np.searchsorted(x, ratio[j], side="right")))
            slope[j] = (y[i] - y[i-1]) / (x[i] - x[i-1])
        return slope * self.free / self.capacity

    def tree(self, root: int, times: list[float]) -> tuple[list[int], list[int]]:
        """Dijkstra (1959), keeping arc indices so parallel roads remain distinct."""
        dist = [math.inf] * len(self.adj)
        dist[root] = 0.
        parent = [-1] * len(dist)
        order = []
        queue = [(0., root)]
        while queue:
            t, u = heappop(queue)
            if t > dist[u]:
                continue
            order.append(u)
            if u in self.ends and u != root:
                continue
            for v, j in self.adj[u]:
                new = t + times[j]
                if new < dist[v]:
                    dist[v] = new
                    parent[v] = j
                    heappush(queue, (new, v))
        return parent, order

    def load(self, trips: np.ndarray, times: np.ndarray) -> np.ndarray:
        """One tree per active origin, loading from leaves towards the root."""
        cost = times.tolist()
        flow = [0.] * len(cost)
        for root, row in zip(self.zones, trips.tolist()):
            if not any(row):
                continue
            parent, order = self.tree(root, cost)
            amount = [0.] * len(parent)
            for v, q in zip(self.zones, row):
                if q and root != v and parent[v] < 0:
                    raise DrawingError(f"Connect node {root} to {v} in the direction of travel.")
                amount[v] = q
            for v in reversed(order):
                if v != root and amount[v]:
                    j = parent[v]
                    flow[j] += amount[v]
                    amount[self.arcs[j].start] += amount[v]
        return np.array(flow)


@dataclass
class Assignment:
    network: Network
    trips: np.ndarray
    arcs: list[Arc]
    flow: np.ndarray
    minutes: np.ndarray
    ratio: np.ndarray
    method: str
    iterations: int
    relative_gap: float
    tolerance: float

    @property
    def converged(self) -> bool:
        return self.relative_gap <= self.tolerance


def _step(graph: _Graph, flow: np.ndarray, direction: np.ndarray) -> float:
    # Minimise the Beckmann integral by bisecting its directional derivative.
    lo, hi = 0., 1.
    for _ in range(40):
        mid = (lo + hi) / 2
        if (direction * graph.times(flow + mid * direction)).sum() < 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _conjugate(graph: _Graph, flow: np.ndarray, shortest: np.ndarray,
               history: list[np.ndarray]) -> np.ndarray:
    """Bi-conjugate Frank-Wolfe, Mitradjieva and Lindberg (2013).

    Project the new direction off the last two in the current Hessian metric.
    Past targets less current flow span those directions. Use only convex
    combinations, falling back to one direction or ordinary FW at a restart.
    """
    if not history or np.any(graph.power < 1):
        return shortest
    h = graph.slopes(flow)
    if h.max() > 0:
        h /= h.max()  # common scale cancels from the projection
    d = shortest - flow
    p = history[-1] - flow
    hp = h * p
    pp = (p * hp).sum()
    if pp <= 0:
        return shortest
    dp = (d * hp).sum()
    if len(history) == 2:
        r = history[0] - flow
        hr = h * r
        rr = (r * hr).sum()
        pr = (p * hr).sum()
        dr = (d * hr).sum()
        det = pp * rr - pr * pr
        if det > 1e-12 * pp * rr:
            a = (pr * dr - rr * dp) / det
            b = (pr * dp - pp * dr) / det
            if a >= 0 and b >= 0:
                return (shortest + a * history[-1] + b * history[0]) / (1 + a + b)
    a = max(0., -dp / pp)
    return (shortest + a * history[-1]) / (1 + a)


def _report(progress: Progress | None, iteration: int, gap: float) -> None:
    if progress is not None and progress(iteration, gap) is False:
        raise DrawingError("Traffic calculation stopped at your request.")


def _iterations(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 100_000:
        raise DrawingError("Choose between 1 and 100000 iterations.")


def assign(network: Network, trips: ArrayLike, method: str = "equilibrium", *,
           fractions: Sequence[float] = (0.4, 0.3, 0.2, 0.1), tolerance: float = 1e-3,
           max_iterations: int = 500, progress: Progress | None = None,
           start: ArrayLike | None = None) -> Assignment:
    """Assign hourly PCU. Return False from progress(iteration, gap) to stop.

    Equilibrium uses bi-conjugate Frank-Wolfe. Choose frank_wolfe for plain FW.
    Incremental fractions are assumptions, change them here. Diagonal trips stay
    in their zone. Gap uses final times and a fresh shortest-path load in all methods.
    ``start``: the flow of each arc for the same trips, from an answer for the same or nearly
    the same roads. An equilibrium then starts there, which saves most of the rounds.
    """
    g = _Graph(network)
    n = len(g.zones)
    q = _array(trips, "car units per hour", (n, n))
    if q.sum() > 1e12:
        raise DrawingError("Reduce the total demand to at most 10^12 PCU/h.")
    tolerance = _number(tolerance, "gap tolerance", 1e-12, 1)
    _iterations(max_iterations)
    if not isinstance(method, str) or method not in (
        "all_or_nothing", "incremental", "equilibrium", "frank_wolfe"
    ):
        raise DrawingError("Choose all_or_nothing, incremental, equilibrium or frank_wolfe.")
    if method == "incremental":
        k = _size(fractions, "increments", 1000)
        parts = _array(fractions, "increments", (k,))
        if min(parts) <= 0 or abs(parts.sum() - 1) > 1e-12:
            raise DrawingError("Give positive increments that add to one.")
    else:
        parts = [1.]
    equilibrium = method in ("equilibrium", "frank_wolfe")
    flow = np.zeros_like(g.free)
    if start is not None:
        if not equilibrium:
            raise DrawingError("Only an equilibrium can go on from another answer.")
        flow, parts = _array(start, "flow to start with", g.free.shape).copy(), []
    times = g.times(flow)
    shortest = g.load(q, times)
    limit = max_iterations if equilibrium else len(parts)
    history: list[np.ndarray] = []
    for iteration in range(1, limit + 1):
        if iteration <= len(parts):
            flow += parts[iteration - 1] * shortest
        else:
            # Frank and Wolfe (1956), feasible convex combination of complete loads.
            target = _conjugate(g, flow, shortest, history)
            if ((target - flow) * times).sum() >= 0:
                target = shortest
            direction = target - flow
            step = _step(g, flow, direction)
            flow += step * direction
            if method == "equilibrium":
                history = [*history[-1:], target] if step < 1 - 1e-10 else []
        times = g.times(flow)
        shortest = g.load(q, times)
        total = (flow * times).sum()
        # For partial assignment, compare with the same fraction of total demand.
        share = parts[:iteration].sum() if method == "incremental" else 1.
        gap = max(0., float(1 - share * (shortest * times).sum() / total)) if total else 0.
        _report(progress, iteration, gap)
        if equilibrium and gap <= tolerance:
            break
    return Assignment(network, q, g.arcs, flow, times, flow / g.capacity, method,
                      iteration, gap, tolerance)


@dataclass(frozen=True)
class Peak:
    zones: Sequence[Zone]
    distances_m: ArrayLike
    target_m: float
    modes: Sequence[Mode]
    scale_attractions: bool = False


@dataclass
class Result:
    ends: Ends
    distribution: Distribution
    modes: Split
    roads: Assignment


def solve(network: Network, peak: Peak, **options) -> Result:
    """One of the two surveys. Pass assignment options through to assign."""
    if not isinstance(peak, Peak):
        raise DrawingError("Supply the rates, distances, mean and modes for this peak hour.")
    ends = generate(peak.zones, scale_attractions=peak.scale_attractions)
    od = gravity(ends.made, ends.drawn, peak.distances_m, target_m=peak.target_m)
    modes = split(od.trips, peak.modes)
    return Result(ends, od, modes, assign(network, modes.car_units, **options))


@dataclass
class Peaks:
    morning: Result
    evening: Result


def peaks(network: Network, morning: Peak, evening: Peak, **options) -> Peaks:
    """Independent peak hours, without assuming that evening reverses morning."""
    return Peaks(solve(network, morning, **options), solve(network, evening, **options))


@dataclass(frozen=True)
class Count:
    arc: int  # index into Assignment.arcs, not the input link list
    observed: float  # PCU/h
    sd: float  # measurement standard deviation, PCU/h
    held_back: bool = False


@dataclass
class Fit:
    count: Count
    modelled: float
    geh: float


@dataclass
class Estimate:
    trips: np.ndarray
    fit: list[Fit]
    iterations: int
    converged: bool
    warning: str = ("Many matrices can fit the same counts. Routes are fixed here. "
                    "Reassign and check independent counts with a traffic engineer.")


def _counts(counts: Sequence[Count], size: int) -> None:
    _size(counts, "counts", 10_000)
    seen = set()
    for count in counts:
        if not isinstance(count, Count) or type(count.held_back) is not bool:
            raise DrawingError("Give each count its arc, value, uncertainty and holdout flag.")
        i = _index(count.arc, size, "directed arc")
        if i in seen:
            raise DrawingError("Use each directed count location only once.")
        seen.add(i)
        _number(count.observed, "observed PCU/h", 0, 1e12)
        _number(count.sd, "count standard deviation", 1e-6, 1e12)


def _fit(count: Count, predicted: float) -> Fit:
    # Geoffrey E. Havers' GEH statistic. No pass threshold is assumed for PCU.
    total = predicted + count.observed
    geh = abs(predicted - count.observed) * math.sqrt(2 / total) if total else 0.
    return Fit(count, float(predicted), float(geh))


def validate(roads: Assignment, counts: Sequence[Count]) -> list[Fit]:
    """Compare independent observations with a fresh assignment, without fitting."""
    _counts(counts, len(roads.arcs))
    return [_fit(c, roads.flow[c.arc]) for c in counts]


def _incidence(g: _Graph, times: list[float], counts: Sequence[Count]) -> np.ndarray:
    """Observed arcs along one shortest path at fixed reference times per OD."""
    n = len(g.zones)
    if n * n * len(counts) > 8_000_000:
        raise DrawingError("Use fewer counts or zones to fit the matrix in memory.")
    index = {c.arc: k for k, c in enumerate(counts)}
    h = np.zeros((len(counts), n, n))
    for i, root in enumerate(g.zones):
        parent, _ = g.tree(root, times)
        for j, dest in enumerate(g.zones):
            while dest != root:
                arc = parent[dest]
                if arc < 0:
                    break  # unreachable pairs have no road incidence and retain their prior
                if arc in index:
                    h[index[arc], i, j] = 1
                dest = g.arcs[arc].start
    return h.reshape(len(counts), -1)


def estimate(reference: Assignment, counts: Sequence[Count], prior_sd: float, *,
             tolerance: float = 1e-8, max_iterations: int = 2000,
             progress: Progress | None = None) -> Estimate:
    """Non-negative diagonal GLS on the reference OD and surveyed hourly PCU.

    Fixed shortest paths at reference times. Independent errors with a common
    prior SD per cell. Holdouts enter only the final report. Progress gets the
    relative projected gradient, and can return False to stop.
    """
    g = _Graph(reference.network)
    _counts(counts, len(g.arcs))
    _iterations(max_iterations)
    sd = _number(prior_sd, "prior standard deviation", 1e-6, 1e12)
    tol = _number(tolerance, "fit tolerance", 1e-12, 1)
    train = [i for i, c in enumerate(counts) if not c.held_back]
    if not train:
        raise DrawingError("Keep at least one count for fitting.")
    h = _incidence(g, reference.minutes.tolist(), counts)
    prior = reference.trips.ravel()
    sigma = np.array([counts[i].sd for i in train])
    a = h[train] / sigma[:, None]
    b = np.array([counts[i].observed for i in train]) / sigma
    # Row sum bound for the largest eigenvalue of A.T A + I/sd².
    weight = 1 / sd**2
    lipschitz = np.einsum("ij,i->j", a, a.sum(axis=1)).max() + weight
    x = y = prior.copy()
    scale = max(1., np.max(prior) * weight, np.einsum("ij,i->j", a, b).max())
    for k in range(1, max_iterations + 1):
        residual = np.einsum("ij,j->i", a, y) - b
        grad = np.einsum("ij,i->j", a, residual) + (y - prior) * weight
        new = np.maximum(y - grad / lipschitz, 0)
        error = float(abs(y - new).max() * lipschitz / scale)
        _report(progress, k, error)
        # Accelerated projected gradient, with iteration-dependent momentum.
        y = new + (k - 1) / (k + 2) * (new - x)
        x = new
        if error <= tol:
            break
    predicted = np.einsum("ij,j->i", h, x)
    fit = [_fit(c, v) for c, v in zip(counts, predicted)]
    return Estimate(x.reshape(reference.trips.shape), fit, k, error <= tol)


def draw(result: Result | Assignment, title: str = "Peak hour",
         counts: Sequence[Count] | None = None) -> Drawing:
    """Two maps on the same scale. Offset parallel directions for legibility."""
    roads = result.roads if isinstance(result, Result) else result
    xy = np.array([(p.x, p.y) for p in roads.network.nodes], dtype=float)
    pad = max(1., float(np.ptp(xy, axis=0).max()) * 0.06)
    box = (*map(float, xy.min(axis=0) - pad), *map(float, xy.max(axis=0) + pad))
    out = Drawing(box, f"{title} - flow in PCU/h", colors={"FLOW": 5, "ZONES": 7})
    other = Drawing(box, f"{title} - flow / capacity", colors={"RATIO": 1, "ZONES": 7})
    out.pages.append(other)
    groups: dict[tuple[int, int], list[int]] = {}
    for i, arc in enumerate(roads.arcs):
        groups.setdefault(tuple(sorted((arc.start, arc.end))), []).append(i)
    peak = float(max(roads.flow))
    for (u, v), group in groups.items():
        vec = xy[v] - xy[u]
        length = math.hypot(*vec)
        if not length:
            raise DrawingError("Separate the coordinates of linked nodes for the map.")
        normal = np.array([-vec[1], vec[0]]) / length
        spacing = min(out.mm(2.2), pad / len(group), length / len(group))
        for rank, i in enumerate(group):
            arc = roads.arcs[i]
            start, end = xy[arc.start], xy[arc.end]
            offset = normal * spacing * (rank - (len(group) - 1) / 2)
            a, b = start + offset, end + offset
            tip = a + 0.65 * (b - a)
            size = min(out.mm(2), length / 5, pad / 2)
            back = tip - size * (b - a) / length
            wing = normal * size * 0.5
            ratio = roads.ratio[i]
            width = 0.2 + (1.4 * float(roads.flow[i]) / peak if peak else 0)
            color = "#b3261e" if ratio > 1 else "#1259c3"
            for page, layer, ink, weight in ((out, "FLOW", "#1259c3", width),
                                             (other, "RATIO", color, 0.2 + min(1.4, ratio))):
                page.line([a, b], layer, ink, float(weight))
                page.line([back + wing, tip, back - wing], layer, ink, 0.3)
    for page in (out, other):
        for j, node in enumerate(roads.network.zones):
            page.text(xy[node], f"Z{j}", "ZONES", 2.4, bold=True, halo=True)
        page.notes += ["Arrows show direction. Parallel links are offset. Coordinates in metres.",
                       "A traffic engineer must check rates, networks, calibration and counts.",
                       "Static hourly demand excludes queues carrying over and within-zone travel "
                       "on roads. Capacity affects travel time and is not a hard limit."]
    out.notes.append(f"Line width increases with flow up to {peak:.2f} PCU/h.")
    other.notes.append("Red exceeds capacity. Blue is at or below it. Width grows up to V/C 1.4.")
    out.check(roads.converged, f"{roads.method}, relative gap {roads.relative_gap:.4g}",
              f"Target {roads.tolerance:g} after {roads.iterations} iterations at final times.")
    curves = {link.curve for link in roads.network.links if isinstance(link.curve, BPR)}
    if curves:
        out.table("BPR inputs", ["Alpha", "Power"],
                  [[b.alpha, b.power] for b in sorted(curves, key=lambda b: (b.alpha, b.power))],
                  digits=4)
        out.notes.append("Check BPR inputs against local measurements. Defaults are assumptions.")
    if any(isinstance(link.curve, Curve) for link in roads.network.links):
        out.notes.append("User delay tables extend linearly beyond their last point.")
    worst = sorted(range(len(roads.arcs)), key=lambda i: -roads.ratio[i])[:10]
    out.table("Highest flow / capacity", ["Arc", "From", "To", "PCU/h", "V/C", "min"],
              [[i, roads.arcs[i].start, roads.arcs[i].end, float(roads.flow[i]),
                float(roads.ratio[i]), float(roads.minutes[i])] for i in worst], digits=3)
    if isinstance(result, Result):
        d = result.distribution
        out.notes.append(f"Attractions multiplied by {result.ends.attraction_factor:.5g}. "
                         f"Mean {d.mean_m:.2f} m with deterrence {d.beta_per_km:.5g} per km.")
        out.table("People by mode", ["Mode", "Trips/h"],
                  [[name, float(q.sum())] for name, q in result.modes.people.items()], digits=2)
    if counts is not None:
        out.table("Check against counts", ["Arc", "Held back", "Count", "Model", "GEH"],
                  [[f.count.arc, "Yes" if f.count.held_back else "No", f.count.observed,
                    f.modelled, f.geh] for f in validate(roads, counts)], digits=3)
    matrices = [("Car units/h", roads.trips)]
    if isinstance(result, Result):
        matrices.append(("Person trips/h", result.distribution.trips))
    for name, matrix in matrices:
        for start in range(0, len(matrix), 6):
            columns = range(start, min(start + 6, len(matrix)))
            out.table(f"{name} to Z{start}-Z{columns[-1]}", ["From", *[f"Z{j}" for j in columns]],
                      [[f"Z{i}", *row[columns].tolist()] for i, row in enumerate(matrix)], digits=3)
    return out
