"""Built land on a fixed square grid. Row zero is north, column zero west.

The first interval supplies all fitted parameters. Only the last observed map
starts the forward runs. All grids must describe the same place and alignment.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from statistics import NormalDist
from typing import TYPE_CHECKING

import numpy as np

from ..model import DrawingError

if TYPE_CHECKING:
    from ..site.drawing import Drawing

Progress = Callable[[int, int], None]
Stop = Callable[[], bool]
TERMS = ("Intercept", "Road (m)", "Centre (m)", "Slope (deg)", "Built neighbours")
COVERED = ("Buildings on it (%)", "Buildings around it (%)")  # only if the maps give the cover
SPREADS = (1.0, 0.5, 0.25, 0.1)  # tried where the noise scale is left open
_CELLS = 1_000_000
_YEARS = 100


@dataclass(frozen=True)
class Map:
    year: int
    cell_m: float
    built: np.ndarray
    cover: np.ndarray | None = None  # part of each cell under buildings, 0 to 1


@dataclass(frozen=True)
class Drivers:
    road_m: np.ndarray
    centre_m: np.ndarray
    slope_deg: np.ndarray
    protected: np.ndarray


@dataclass(frozen=True)
class Settings:
    """Assumptions to change here. Penalty applies to mean loss, after scaling."""

    penalty: float = 0.001
    l1_share: float = 0.5
    blocks: int = 5
    runs: int = 30
    seed: int = 0
    # Gumbel noise in log odds, larger spreads growth out. None: the one of SPREADS that puts
    # the growth of the first interval best, which the later maps do not take part in.
    temperature: float | None = 1.0


@dataclass(frozen=True)
class Fold:
    axis: str
    first: int  # inclusive, zero based
    last: int
    cells: int
    log_loss: float | None  # no estimate if the training part has only one class


@dataclass(frozen=True)
class Fit:
    years: tuple[int, int]
    coefficients: tuple[float, ...]  # TERMS order, original units
    intervals: tuple[tuple[float, float] | None, ...]
    folds: tuple[Fold, ...]
    gains: int
    eligible: int


@dataclass(frozen=True)
class Scores:
    merit: float | None  # undefined for an empty union
    quantity: float
    allocation: float


@dataclass(frozen=True)
class Test:
    years: tuple[int, int]
    requested: int
    allocated: int
    observed: int
    model: Scores
    unchanged: Scores
    edge: Scores

    @property
    def beats_both(self) -> bool:
        """Require higher mean change overlap and no more total disagreement."""
        a = self.model
        return all(a.merit is not None and b.merit is not None and a.merit > b.merit
                   and a.quantity + a.allocation <= b.quantity + b.allocation + 1e-14
                   for b in (self.unchanged, self.edge))


    @property
    def finds_places(self) -> bool:
        """Whether the growth lies better than at the edge, whatever its amount."""
        a, b = self.model, self.edge
        return a.merit is not None and a.merit > (b.merit or 0) and a.allocation <= b.allocation


@dataclass(frozen=True)
class Forecast:
    fit: Fit
    settings: Settings
    test: Test | None
    start: Map
    protected: np.ndarray
    annual_m2: tuple[float, ...]
    annual_cells: tuple[int, ...]
    probability: np.ndarray  # built by the final year, including existing cells
    first_run: np.ndarray  # year built, start year for existing, 0 if still open
    density_per_ha: float | None


def _number(v: float, name: str, low: float, high: float, integer: bool = False) -> float:
    kinds = (int, np.integer) if integer else (int, float, np.integer, np.floating)
    if isinstance(v, bool) or not isinstance(v, kinds) or not low <= v <= high:
        kind = "whole number" if integer else "number"
        raise DrawingError(f"Give {name} as a {kind} from {low:g} to {high:g}.")
    return float(v)


def _grid(a: np.ndarray, name: str, shape: tuple | None = None,
          limit: float | None = None) -> np.ndarray:
    if (not isinstance(a, np.ndarray) or np.ma.isMaskedArray(a) or a.ndim != 2
            or not 0 < a.size <= _CELLS or (shape is not None and shape != a.shape)):
        raise DrawingError(f"Give {name} on the same grid of 1 to {_CELLS:,} cells.")
    if limit is None:
        if a.dtype.kind not in "buif" or not ((a == 0) | (a == 1)).all():
            raise DrawingError(f"Use only zero and one for {name}.")
        return np.ascontiguousarray(a, dtype=bool)
    if a.dtype.kind not in "uif" or not (a.min() >= 0 and a.max() <= limit):
        raise DrawingError(f"Give {name} from 0 to {limit:g} in every cell.")
    return np.ascontiguousarray(a, dtype=float)


def _inputs(maps: Sequence[Map], d: Drivers, s: Settings) -> tuple[list[Map], Drivers]:
    if not isinstance(maps, Sequence) or len(maps) not in (2, 3):
        raise DrawingError("Supply two or three dated maps in time order.")
    if not isinstance(d, Drivers) or not isinstance(s, Settings):
        raise DrawingError("Supply the four driver grids and growth settings.")
    _number(s.blocks, "spatial blocks", 2, 20, True)
    _number(s.runs, "runs", 1, 500, True)
    _number(s.seed, "the seed", 0, 2**32 - 1, True)
    _number(s.penalty, "the elastic penalty", 1e-8, 100)
    _number(s.l1_share, "the L1 share", 0, 1)
    if s.temperature is not None:
        _number(s.temperature, "the noise scale", 1e-6, 100)
    history = []
    shape = None
    for m in maps:
        if not isinstance(m, Map):
            raise DrawingError("Give each map a year, a cell side in metres and a built grid.")
        year = int(_number(m.year, "the map year", 1, 9999, True))
        side = _number(m.cell_m, "the cell side in metres", 0.001, 1e6)
        built = _grid(m.built, "built land", shape)
        shape = built.shape
        if history:
            prev = history[-1]
            if side != prev.cell_m or not 1 <= year - prev.year <= _YEARS:
                raise DrawingError("Use equal cell sizes and dates 1 to 100 years apart in order.")
            if (prev.built & ~built).any():
                raise DrawingError("Check the alignment or use maps without loss of built land.")
        cover = None if m.cover is None else _grid(m.cover, "the cover", shape, 1.0)
        history.append(Map(year, side, built, cover))
    if len({m.cover is None for m in history}) > 1:
        raise DrawingError("Give the cover with every map or with none.")
    protected = _grid(d.protected, "protected land", shape)
    if (protected & history[-1].built & ~history[0].built).any():
        raise DrawingError("Check the protection grid where new building was recorded.")
    return history, Drivers(_grid(d.road_m, "road distance in metres", shape, 1e9),
                            _grid(d.centre_m, "centre distance in metres", shape, 1e9),
                            _grid(d.slope_deg, "slope in degrees", shape, 90), protected)


def _neighbours(built: np.ndarray) -> np.ndarray:
    """Eight neighbours, outside empty. Two separable sums, excluding the cell."""
    strip = built.astype(np.uint8)
    strip[:, 1:] += built[:, :-1]
    strip[:, :-1] += built[:, 1:]
    count = strip - built
    count[1:] += strip[:-1]
    count[:-1] += strip[1:]
    return count


def _ground(d: Drivers, m: Map) -> list[np.ndarray]:
    """What stays the same while a run goes on, in the order of the terms."""
    fields = [d.road_m, d.centre_m, d.slope_deg]
    if m.cover is not None:
        # The mean over seven by seven cells. Nothing is built outside of the grid.
        total = np.pad(m.cover, 4)[:-1, :-1].cumsum(0).cumsum(1)
        around = (total[7:, 7:] - total[:-7, 7:] - total[7:, :-7] + total[:-7, :-7]) / 49
        fields += [100 * m.cover, 100 * np.clip(around, 0, 1)]
    return fields


def _check(stop: Stop | None) -> None:
    if stop is not None and not callable(stop):
        raise DrawingError("Give a stop function that returns true to cancel.")
    if stop is not None and stop():
        raise DrawingError("Growth calculation stopped at your request.")


def _step(h: np.ndarray, linear: np.ndarray, beta: np.ndarray, lasso: float) -> np.ndarray:
    """Coordinate descent on one five-variable weighted least squares problem."""
    b = beta.copy()
    for _ in range(500):
        delta = 0.0
        for j, row in enumerate(h):
            q = linear[j] - row @ b + row[j] * b[j]
            if j:
                q = math.copysign(max(0, abs(q) - lasso), q)
            v = q / row[j] if row[j] else 0.0
            delta = max(delta, abs(v - b[j]))
            b[j] = v
        if delta < 1e-9:
            break
    return b - beta


def _regress(data: np.ndarray, y: np.ndarray, s: Settings,
             stop: Stop | None) -> tuple[np.ndarray, np.ndarray]:
    """Elastic-net logistic IRLS, Friedman, Hastie & Tibshirani (2010), sections 2-3.

    Work on a private design matrix, with means and scales from training only.
    Backtrack if the local quadratic step would raise the penalised loss.
    """
    x = np.ones((len(data) + 1, y.size))
    centre = data.mean(axis=1)
    scale = data.std(axis=1)
    fixed = np.ptp(data, axis=1) == 0
    if ((scale == 0) & ~fixed).any():
        raise DrawingError("Rescale the driver with values too small to distinguish.")
    scale[fixed] = 1
    x[1:] = (data - centre[:, None]) / scale[:, None]
    x[1:][fixed] = 0
    beta = np.zeros(len(x))
    beta[0] = math.log(y.sum() / (y.size - y.sum()))
    lasso = s.penalty * s.l1_share
    ridge = s.penalty * (1 - s.l1_share)

    def loss(b: np.ndarray, z: np.ndarray) -> float:
        v = b[1:]
        return (np.logaddexp(0, z * (1 - 2 * y)).mean()
                + lasso * np.abs(v).sum() + ridge * (v @ v) / 2)

    z = beta @ x
    cost = loss(beta, z)
    for _ in range(80):
        _check(stop)
        p = 1 / (1 + np.exp(np.clip(-z, -700, 700)))
        h = (x * (p * (1 - p))) @ x.T / y.size
        linear = h @ beta + x @ (y - p) / y.size
        h.flat[len(x) + 1::len(x) + 1] += ridge
        step = _step(h, linear, beta, lasso)
        if np.max(np.abs(step)) < 1e-7:
            slopes = beta[1:] / scale
            return np.r_[beta[0] - slopes @ centre, slopes], np.r_[False, fixed]
        for _ in range(30):
            trial = beta + step
            z = trial @ x
            new = loss(trial, z)
            if new <= cost + 1e-14:
                beta, cost = trial, new
                break
            step *= 0.5
        else:
            break
    raise DrawingError("The fit did not settle, try a larger penalty or remove duplicate drivers.")


def _fit(a: Map, b: Map, d: Drivers, s: Settings, tick: Callable[[], None],
         stop: Stop | None) -> Fit:
    eligible = ~(a.built | d.protected)
    y = b.built[eligible].astype(float)
    if not y.any() or y.all():
        raise DrawingError("The first interval needs both growth and remaining buildable land.")
    first, *rest = (v[eligible] for v in (_neighbours(a.built), *_ground(d, a)))
    data = np.array([*rest[:3], first, *rest[3:]])
    beta, fixed = _regress(data, y, s, stop)
    tick()
    # Contiguous strips across the widest spread of eligible sites.
    rows, cols = np.nonzero(eligible)
    axis, pos = ("row", rows) if np.ptp(rows) >= np.ptp(cols) else ("column", cols)
    bands = np.array_split(np.unique(pos), s.blocks)
    folds, estimates = [], []
    for band in bands:
        _check(stop)
        if band.size:
            held = (pos >= band[0]) & (pos <= band[-1])
            train = y[~held]
            score = None
            if train.any() and not train.all():
                coef, constant = _regress(data[:, ~held], train, s, stop)
                estimates.append(coef)
                fixed |= constant
                z = coef[0] + coef[1:] @ data[:, held]
                score = float(np.logaddexp(0, z * (1 - 2 * y[held])).mean())
            folds.append(Fold(axis, int(band[0]), int(band[-1]), int(held.sum()), score))
        tick()
    # Delete-one-block jackknife, normal approximation. Undefined if a fit was lost.
    k = len(estimates)
    intervals = [None] * len(beta)
    if k == len(folds) and k >= 2:
        width = NormalDist().inv_cdf(0.975) * math.sqrt(k - 1) * np.std(estimates, axis=0)
        for i, (v, w) in enumerate(zip(beta, width)):
            if not fixed[i]:
                intervals[i] = (float(v - w), float(v + w))
    return Fit((a.year, b.year), tuple(map(float, beta)), tuple(intervals),
               tuple(folds), int(y.sum()), y.size)


def fit(before: Map, after: Map, drivers: Drivers, settings: Settings = Settings(),
        *, stop: Stop | None = None) -> Fit:
    """Fit the conversion of initially open, unprotected cells over one interval."""
    _check(stop)
    (a, b), d = _inputs([before, after], drivers, settings)
    return _fit(a, b, d, settings, lambda: None, stop)


def _scores(hits: int, actual: int, predicted: int, n: int) -> Scores:
    # Binary gain maps: Pontius et al. (2008), Pontius & Millones (2011).
    union = actual + predicted - hits
    return Scores(hits / union if union else None, abs(actual - predicted) / n,
                  2 * (min(actual, predicted) - hits) / n)


def compare(start: np.ndarray, observed: np.ndarray, predicted: np.ndarray) -> Scores:
    """Change figure of merit and quantity and allocation fractions of the full grid."""
    a = _grid(start, "initial land")
    b = _grid(observed, "observed land", a.shape)
    c = _grid(predicted, "predicted land", a.shape)
    if (a & ~(b & c)).any():
        raise DrawingError("Compare maps that keep all the initial built cells.")
    real, model = b & ~a, c & ~a
    return _scores(int((real & model).sum()), int(real.sum()), int(model.sum()), a.size)


def _demand(side: float, land: Sequence[float] | None, population: Sequence[float] | None,
            density: float | None) -> tuple[tuple[float, ...], tuple[int, ...]]:
    def series(values: Sequence[float], name: str, low: int, high: int) -> list[Fraction]:
        if isinstance(values, np.ndarray):
            valid = values.ndim == 1 and not np.ma.isMaskedArray(values)
        else:
            valid = isinstance(values, Sequence) and not isinstance(values, (bytes, str))
        if not valid or not low <= len(values) <= high:
            raise DrawingError(f"Give {low} to {high} yearly values for {name}.")
        return [Fraction(str(_number(v, name, 0, 1e15))) for v in values]

    if land is not None and population is None and density is None:
        areas = series(land, "new land in square metres", 1, _YEARS)
    elif land is None and population is not None and density is not None:
        rate = Fraction(str(_number(density, "people per hectare", 1e-6, 1e9)))
        people = series(population, "population including the starting year", 2, _YEARS + 1)
        areas = [(b - a) * 10_000 / rate for a, b in zip(people, people[1:])]
        if min(areas) < 0:
            raise DrawingError("Use non-decreasing populations or give the new land each year.")
    else:
        raise DrawingError("Give either annual new land or population totals with a density.")
    # Carry spare area forward. Decimal inputs at whole cell boundaries stay exact.
    cell = Fraction(str(side)) ** 2
    total = Fraction(0)
    targets = [0]
    for area in areas:
        total += area
        targets.append(math.ceil(total / cell))
    return tuple(map(float, areas)), tuple(b - a for a, b in zip(targets, targets[1:]))


def _edge(around: np.ndarray, count: int, rng: np.random.Generator) -> np.ndarray:
    """Fill the highest neighbour counts first, sampling only the boundary tie."""
    totals = np.bincount(around, minlength=9)[::-1].cumsum()
    cutoff = 8 - totals.searchsorted(count)
    above = np.flatnonzero(around > cutoff)
    tied = np.flatnonzero(around == cutoff)
    return np.r_[above, rng.choice(tied, count - above.size, replace=False)]


def _largest(rank: np.ndarray, count: int, rng: np.random.Generator) -> np.ndarray:
    """Partition values without carrying a second array of indices through the sort."""
    cutoff = np.partition(rank, -count)[-count]
    selected = np.flatnonzero(rank >= cutoff)
    if selected.size == count:
        return selected
    above = np.flatnonzero(rank > cutoff)
    tied = np.flatnonzero(rank == cutoff)
    return np.r_[above, rng.choice(tied, count - above.size, replace=False)]


def _run(start: Map, sites: np.ndarray, annual: tuple[int, ...], rng: np.random.Generator,
         base: np.ndarray | None, neighbour: float, tick: Callable[[], None],
         dates: np.ndarray | None = None) -> np.ndarray:
    """Synchronous Moore updates. Keys are drawn in coordinate order before selection."""
    built = start.built.copy()
    potential = None if base is None else base.copy()
    for year, count in enumerate(annual, start.year + 1):
        if count:
            # Gumbel top-k: sample without replacement, proportional to exp(logit / T).
            # For the edge control only ties are random. Both see last year's neighbours.
            if potential is None:
                around = _neighbours(built).ravel()[sites]
                selected = _edge(around, count, rng)
                chosen = sites[selected]
                keep = np.ones(sites.size, bool)
                keep[selected] = False
                sites = sites[keep]
            else:
                rank = rng.standard_exponential(sites.size)
                # Guard the logarithm at the generator's possible zero endpoint.
                np.maximum(rank, np.finfo(float).tiny, out=rank)
                np.log(rank, out=rank)
                np.subtract(potential, rank, out=rank)
                if neighbour:
                    rank += _neighbours(built).ravel()[sites] * neighbour
                selected = _largest(rank, count, rng)
                potential[selected] = -np.inf
                chosen = sites[selected]
            built.flat[chosen] = True
            if dates is not None:
                dates.flat[chosen] = year
        tick()
    return built


def _mean(rows: list[Scores]) -> Scores:
    m = [v.merit for v in rows if v.merit is not None]
    return Scores(math.fsum(m) / len(m) if m else None, rows[0].quantity,
                  math.fsum(v.allocation for v in rows) / len(rows))


def _base(model: Fit, d: Drivers, start: Map) -> tuple[np.ndarray, float]:
    """Log odds of every cell without its neighbours, and the weight of one neighbour. The
    intercept cancels when selecting a fixed number of sites."""
    _, road, centre, slope, around, *cover = model.coefficients
    fields = _ground(d, start)
    return sum(v * w for v, w in zip(fields, (road, centre, slope, *cover))), around


def _spread(a: Map, b: Map, d: Drivers, model: Fit, s: Settings, stop: Stop | None) -> float:
    """The noise scale that puts the growth of the interval of the fit best."""
    base, neighbour = _base(model, d, a)
    sites = np.flatnonzero(~(a.built | d.protected))
    count = b.year - a.year
    targets = [model.gains * i // count for i in range(count + 1)]
    annual = tuple(v - u for u, v in zip(targets, targets[1:]))
    real = b.built & ~a.built
    hits = []
    for t in SPREADS:
        _check(stop)
        hits.append(sum(int((real & _run(
            a, sites, annual, np.random.default_rng([s.seed, i, 3]), base.ravel()[sites] / t,
            neighbour / t, lambda: _check(stop))).sum()) for i in range(3)))
    return SPREADS[int(np.argmax(hits))]


def _test(start: Map, end: Map, d: Drivers, model: Fit, s: Settings, base: np.ndarray,
          neighbour: float, tick: Callable[[], None]) -> Test:
    # Extrapolate the *first* rate only, even when the second interval is longer.
    duration = model.years[1] - model.years[0]
    sites = np.flatnonzero(~(start.built | d.protected))
    capacity = sites.size
    potential = base.ravel()[sites]
    targets = [(model.gains * i + duration // 2) // duration
               for i in range(end.year - start.year + 1)]
    annual = tuple(min(b, capacity) - min(a, capacity) for a, b in zip(targets, targets[1:]))
    actual = end.built & ~start.built
    observed, allocated = int(actual.sum()), sum(annual)
    model_scores, edge_scores = [], []
    for i in range(s.runs):
        for field, scores in ((potential, model_scores), (None, edge_scores)):
            rng = np.random.default_rng([s.seed, i, 1])
            result = _run(start, sites, annual, rng, field, neighbour, tick)
            hits = int((actual & result).sum())
            scores.append(_scores(hits, observed, allocated, actual.size))
    return Test((start.year, end.year), targets[-1], allocated, observed, _mean(model_scores),
                _scores(0, observed, 0, actual.size), _mean(edge_scores))


def solve(maps: Sequence[Map], drivers: Drivers, *, land_m2: Sequence[float] | None = None,
          population: Sequence[float] | None = None, density_per_ha: float | None = None,
          settings: Settings = Settings(), progress: Progress | None = None,
          stop: Stop | None = None) -> Forecast:
    """Forecast from the latest map, optionally testing against it first.

    Supply new square metres per year or annual population totals starting with the
    latest mapped year. Progress receives (completed, total), stop returns True to cancel.
    """
    _check(stop)
    history, d = _inputs(maps, drivers, settings)
    start = history[-1]
    areas, annual = _demand(start.cell_m, land_m2, population, density_per_ha)
    if start.year + len(annual) > 9999:
        raise DrawingError("Choose a forecast ending by year 9999.")
    sites = np.flatnonzero(~(start.built | d.protected))
    if sum(annual) > sites.size:
        raise DrawingError(f"Reduce demand to the {sites.size:,} open, unprotected cells.")
    years = start.year - history[1].year
    total = 1 + int(settings.blocks) + int(settings.runs) * (2 * years + len(annual))
    done = 0

    def tick() -> None:
        nonlocal done
        done += 1
        if progress is not None:
            progress(done, total)
        _check(stop)

    if progress is not None:
        if not callable(progress):
            raise DrawingError("Give a progress function accepting completed and total steps.")
        progress(0, total)
    model = _fit(history[0], history[1], d, settings, tick, stop)
    if settings.temperature is None:
        settings = replace(settings, temperature=_spread(
            history[0], history[1], d, model, settings, stop))
    test = None
    if years:
        base, around = _base(model, d, history[1])
        test = _test(history[1], start, d, model, settings, base / settings.temperature,
                     around / settings.temperature, tick)
    base, around = _base(model, d, start)
    base, neighbour = base / settings.temperature, around / settings.temperature
    counts = np.zeros(start.built.shape, np.uint16)
    dates = np.where(start.built, start.year, 0).astype(np.uint16)
    potential = base.ravel()[sites]
    for i in range(settings.runs):
        counts += _run(start, sites, annual, np.random.default_rng([settings.seed, i, 2]),
                       potential, neighbour, tick, dates if i == 0 else None)
    return Forecast(model, settings, test, start, d.protected, areas, annual,
                    counts / settings.runs, dates, density_per_ha)


def _map(out: Drawing, f: Forecast, width: float, height: float, span: float) -> None:
    """Bound the CAD entity count even on a million-cell grid."""
    from shapely.geometry import box

    colours = (
        ("OPEN", "#ffffff", "0%"),
        ("LOW", "#dbeafe", "Up to 25%"),
        ("MEDIUM", "#87b9ec", "25-50%"),
        ("HIGH", "#347fc2", "50-75%"),
        ("VERY-HIGH", "#123f72", "Over 75%"),
        ("EXISTING", "#aab2ba", "Already built"),
        ("PROTECTED", "#76ad76", "Protected open"),
    )
    rows, cols = f.start.built.shape
    size = math.ceil(max(rows, cols) / 120)
    y, x = np.arange(0, rows, size), np.arange(0, cols, size)
    cells = np.outer(np.diff(np.r_[y, rows]), np.diff(np.r_[x, cols]))

    def sums(grid: np.ndarray) -> np.ndarray:
        return np.add.reduceat(np.add.reduceat(grid, y, axis=0), x, axis=1)

    share = sums(f.probability) / cells
    bands = np.searchsorted([0, 0.25, 0.5, 0.75], share)
    bands[sums(f.start.built) == cells] = 5
    bands[sums(f.protected & ~f.start.built) == cells] = 6
    side = f.start.cell_m
    for i, row in zip(y, bands):
        top = height - i * side
        edges = np.r_[0, np.flatnonzero(np.diff(row)) + 1, len(row)]
        for a, b in zip(edges, edges[1:]):
            if row[a]:
                layer, colour, _ = colours[row[a]]
                out.area(box(x[a] * side, max(0, top - size * side),
                             min(width, b * size * side), top), layer, colour)
    out.line([(0, 0), (width, 0), (width, height), (0, height)], "BOUNDARY", closed=True)
    left = (width - span) / 2
    end = f.start.year + len(f.annual_cells)
    out.text((width/2, height + span*0.045), f"Built by {end}   |   {f.settings.runs} runs",
             "TEXT", 3.2, bold=True)
    for i, (layer, colour, label) in enumerate(colours):
        x0 = left + (i % 4) * span / 4
        y0 = -(0.055 + 0.05 * (i // 4)) * span
        out.area(box(x0, y0, x0 + span*0.028, y0 + span*0.022), layer, colour, "#565f69")
        out.text((x0 + span*0.04, y0 + span*0.011), label, "TEXT", 2.1, align="left")
    out.notes.append(f"North is up. Each cell is {side:g} m square. White means no run built "
                     "there. Protected sites already built stay built.")
    if size > 1:
        out.notes.append(f"Map colours average final built probability over tiles of up to "
                         f"{size} by {size} cells. Grey and green mark uniform tiles only.")


def draw(result: Forecast) -> Drawing:
    """Probability map, temporal comparison, fitted effects and land budget."""
    from ..site.drawing import Drawing

    f = result
    model, s, test = f.fit, f.settings, f.test
    height, width = (v * f.start.cell_m for v in f.start.built.shape)
    span = max(width, height, 10)
    name = "Urban growth"
    if test is None:
        message = "No independent time test. Supply a third map to compare forecasts."
    elif test.beats_both:
        message = "Growth beat both simple forecasts on the held-out interval."
    elif test.finds_places:
        more = "too much" if test.allocated > test.observed else "too little"
        message = (f"Growth was placed better than along the edge, but the earlier rate gave "
                   f"{more} of it.")
    else:
        message = "Growth did not beat both simple forecasts."
        name = message
    out = Drawing(((width - span)/2, -0.14*span, (width + span)/2, height + 0.13*span),
                  name, signs=["Town planner"])
    out.check(None if test is None or test.finds_places and not test.beats_both
              else test.beats_both, message)
    out.notes.append(message)
    out.text((width/2, height + span*0.095), message, "TEXT", 2.5, bold=True,
             color="#b3261e" if test and not (test.beats_both or test.finds_places)
             else "#1d2733")
    _map(out, f, width, height, span)
    if test is not None:
        rows = []
        for label, v in (("This method", test.model), ("Nothing is built", test.unchanged),
                         ("Only along the edge", test.edge)):
            rows.append([label, "-" if v.merit is None else 100*v.merit,
                         100*v.quantity, 100*v.allocation])
        out.table(f"Tested on {test.years[0]} to {test.years[1]}, %",
                  ["Forecast", "Found right", "Wrong amount", "Wrong place"], rows, digits=1)
        out.notes.extend([
            f"The earlier rate gave {test.requested} cells. Growth and edge each placed "
            f"{test.allocated} within capacity. The map recorded {test.observed}.",
            "Found right: cells built in both, of all cells built in the forecast or in reality "
            "(figure of merit). Wrong amount and wrong place: parts of the whole map (quantity "
            "and allocation disagreement). A dash means that neither map changed.",
        ])
    out.table("New land by year", ["Year", "Asked (m2)", "Cells", "Placed (m2)"],
              [[str(year), area, count, count * f.start.cell_m**2]
               for year, area, count in zip(range(f.start.year + 1, 10000), f.annual_m2,
                                            f.annual_cells)], digits=3)
    out.table(f"Log odds, {model.years[0]} to {model.years[1]}",
              ["Term", "Effect", "Low", "High"],
              [[term, f"{v:.5g}", *(("-", "-") if interval is None else
                                     (f"{x:.5g}" for x in interval))]
               for term, v, interval in zip(TERMS + COVERED, model.coefficients,
                                            model.intervals)])
    out.table("Spatial checks", ["Held out (from 0)", "Cells", "Log loss"],
              [[f"{b.axis} {b.first}-{b.last}", b.cells,
                b.log_loss if b.log_loss is not None else "-"] for b in model.folds], digits=5)
    out.notes.extend([
        f"Fitted {model.gains} gains among {model.eligible} open sites. Elastic penalty "
        f"{s.penalty:g}, L1 share {s.l1_share:g}, noise scale {s.temperature:g}, seed {s.seed}.",
        "Approximate 95% block jackknife limits can be unreliable with few blocks or shrinkage. "
        "A dash marks a constant driver or a training set missing one outcome.",
        "Annual draws use the first interval's odds and eight neighbours. Drivers and protection "
        "stay fixed. Run frequencies depend on the scenario and omit fitting uncertainty.",
        "Cumulative area rounds up to whole cells. A town planner must check the maps, land "
        "availability and local restrictions before using these estimates.",
    ])
    if f.density_per_ha is not None:
        out.notes.append(f"New residents use {f.density_per_ha:g} people per hectare.")
    return out
