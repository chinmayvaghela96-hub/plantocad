"""Population forecasts for one unchanged boundary. Areas in square metres.

These are mathematical variants, not prescribed design values. See HANDOVER.md
for conventions, data requirements and the hand calculations in test_people.py.
"""

from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from statistics import fmean
from typing import TYPE_CHECKING
from xml.etree import ElementTree

import numpy as np
from openpyxl import load_workbook

from ..model import DrawingError

if TYPE_CHECKING:
    from ..site.drawing import Drawing

Count = tuple[int, int]
# Input and calculation limits, not planning coefficients.
_MAX = 10**12
_FILE = 1_000_000
_UNPACKED = 4_000_000
_NAMES = {
    "arithmetic": "Arithmetical increase",
    "geometric": "Geometrical increase",
    "incremental": "Incremental increase",
    "decreasing": "Decreasing growth rate",
    "logistic3": "Three-point logistic",
    "logistic": "Least-squares logistic",
    "graph": "Simple graph (log fit)",
    "ratio": "Regional ratio",
    "cohort": "Cohort component",
}


@dataclass(frozen=True)
class Ward:
    name: str
    people: int  # last census, complete partition of the place
    area_m2: float
    net_m2: float


@dataclass(frozen=True)
class Ages:
    """0-4, 5-9, ... with the final group open at the top."""

    female: Sequence[int]
    male: Sequence[int]

    @property
    def total(self) -> int:
        return sum(self.female) + sum(self.male)


@dataclass(frozen=True)
class Components:
    """Five-year flows, classified by age at the end (including newborn deaths)."""

    female_births: int
    male_births: int
    deaths: Ages
    migration: Ages  # signed net arrivals


@dataclass(frozen=True)
class Scenario:
    """Starting ages and successive five-year assumptions known at that date."""

    start: Ages
    steps: Sequence[Components]


@dataclass(frozen=True)
class Holdout:
    origin: int
    year: int
    actual: int
    predicted: float

    @property
    def error_pct(self) -> float:
        return 100 * (self.predicted - self.actual) / self.actual


@dataclass
class Curve:
    name: str
    values: dict[int, float]
    checks: list[Holdout]
    reason: str  # missing inputs or unsuitable history
    limited: list[int]
    points: dict[int, float] = field(default_factory=dict)
    common_mape: float | None = None

    @property
    def mape(self) -> float | None:
        """Mean absolute percentage error across all available checks."""
        return fmean(abs(c.error_pct) for c in self.checks) if self.checks else None


@dataclass(frozen=True)
class Density:
    year: int
    ward: str | None
    people: float
    gross_ha: float  # people per hectare
    net_ha: float | None
    households: int | None


@dataclass(frozen=True)
class Homes:
    year: int
    growth: int
    replacing: int | None
    sharing: int | None

    @property
    def total(self) -> int | None:
        if self.replacing is None or self.sharing is None:
            return None
        return self.growth + self.replacing + self.sharing


@dataclass
class Forecast:
    counts: list[Count]
    curves: dict[str, Curve]
    method: str
    why: str
    ranges: dict[int, tuple[float, float]]
    density: list[Density]
    homes: list[Homes]
    ages: dict[int, Ages]
    notes: list[str]


def _number(value: object, label: str, low: float, high: float = _MAX) -> float:
    if type(value) not in (int, float) or not low <= value <= high:
        raise DrawingError(f"Enter {label} between {low:g} and {high:g}.")
    return float(value)


def _integer(value: object, label: str, low: int = 0, high: int = _MAX) -> int:
    number = _number(value, label, low, high)
    if not number.is_integer():
        raise DrawingError(f"Enter a whole number for {label}.")
    return int(number)


def _rows(data: object, label: str, least: int, most: int) -> Sequence:
    if not isinstance(data, (list, tuple)) or not least <= len(data) <= most:
        raise DrawingError(f"Supply {least} to {most} entries for {label}.")
    return data


def _counts(rows: Sequence[Count]) -> list[Count]:
    result = []
    for row in _rows(rows, "the census", 2, 20):
        year, people = _rows(row, "year and people in each row", 2, 2)
        year = _integer(year, "the census year", 1, 9999)
        if result and year <= result[-1][0]:
            raise DrawingError("List the census years in increasing order without repeats.")
        result.append((year, _integer(people, "the population", 1)))
    return result


def _excel(content: bytes) -> list[tuple]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        parts = archive.infolist()
        if len(parts) > 100 or sum(p.file_size for p in parts) > _UNPACKED:
            raise DrawingError("Export just the census sheet in a smaller workbook.")
        for part in parts:
            if part.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise DrawingError("Save the census in a standard XLSX workbook.")
            data = archive.read(part)
            if b"<!DOCTYPE" in data.replace(b"\0", b""):
                raise DrawingError("Save the workbook without XML document types.")
            if part.filename.startswith("xl/worksheets/") and part.filename.endswith(".xml"):
                # Check sparse cells before openpyxl fills or truncates a row.
                seen = set()
                for cell in ElementTree.fromstring(data).iterfind(".//{*}c"):
                    ref = cell.get("r", "")
                    if not re.fullmatch(r"[AB](?:[1-9]|1[0-9]|2[01])", ref) or ref in seen:
                        raise DrawingError("Keep just one census table in columns A and B.")
                    seen.add(ref)
    book = load_workbook(io.BytesIO(content), read_only=True, keep_links=False)
    try:
        if len(book.worksheets) != 1:
            raise DrawingError("Supply a workbook with only the census sheet.")
        sheet = book.worksheets[0]
        # Do not trust the saved dimension or expand sparse rows and columns.
        sheet.reset_dimensions()
        rows = []
        for row in sheet.iter_rows(max_col=3, values_only=True):
            if len(rows) >= 21 or row[2] is not None:
                raise DrawingError("Keep only two census columns and up to 20 counts.")
            rows.append(row[:2])
        return rows
    finally:
        book.close()


def read(content: bytes, name: str) -> list[Count]:
    """UTF-8 CSV or a single XLSX sheet, optional year,people header."""
    if not isinstance(content, bytes) or not 0 < len(content) <= _FILE:
        raise DrawingError("Supply a non-empty census file of at most 1 MB.")
    extension = name.lower().rpartition(".")[2] if isinstance(name, str) else ""
    try:
        if extension == "xlsx":
            rows = _excel(content)
        elif extension == "csv":
            rows = []
            for row in csv.reader(io.StringIO(content.decode("utf-8-sig")), strict=True):
                if len(rows) >= 21 or len(row) != 2:
                    raise DrawingError("Keep only two census columns and up to 20 counts.")
                rows.append(tuple(cell.strip() for cell in row))
        else:
            raise DrawingError("Supply census counts as a CSV or XLSX file.")
    except DrawingError:
        raise
    except Exception as exc:
        raise DrawingError("Save the census again as UTF-8 CSV or a valid XLSX file.") from exc
    if rows and tuple(str(v).strip().lower() for v in rows[0]) in (
        ("year", "people"), ("year", "population")
    ):
        rows = rows[1:]

    def cell(v: object) -> object:
        if isinstance(v, str) and len(v) <= 16 and v.isascii() and v.isdecimal():
            return int(v)
        return v

    return _counts([(cell(y), cell(p)) for y, p in rows])


def _ages(data: Ages, n: int, signed: bool = False) -> Ages:
    if not isinstance(data, Ages):
        raise DrawingError("Give female and male counts in the same five-year groups.")

    def groups(values: Sequence[int]) -> tuple[int, ...]:
        return tuple(_integer(v, "an age count", -_MAX if signed else 0)
                     for v in _rows(values, "each age series", n, n))

    return Ages(groups(data.female), groups(data.male))


def advance(start: Ages, step: Components) -> Ages:
    """Age once, add births, subtract deaths, then add signed migration."""
    if not isinstance(start, Ages) or not isinstance(step, Components):
        raise DrawingError("Supply starting ages and all flows for the next five years.")
    n = len(_rows(start.female, "five-year age groups", 2, 40))
    start = _ages(start, n)
    deaths = _ages(step.deaths, n)
    moved = _ages(step.migration, n, signed=True)

    def age(group: Sequence[int], born: int, died: Sequence[int],
            net: Sequence[int]) -> tuple[int, ...]:
        later = [_integer(born, "births"), *group[:-1]]
        later[-1] += group[-1]
        if any(d > p or p - d + m < 0 for p, d, m in zip(later, died, net)):
            raise DrawingError("Reduce deaths or departures in the affected age and sex group.")
        return tuple(p - d + m for p, d, m in zip(later, died, net))

    return Ages(age(start.female, step.female_births, deaths.female, moved.female),
                age(start.male, step.male_births, deaths.male, moved.male))


def _scenarios(counts: list[Count], scenarios: Mapping[int, Scenario]
               ) -> dict[int, dict[int, Ages]]:
    history = dict(counts)
    paths = {}
    for year, scenario in scenarios.items():
        year = _integer(year, "a cohort starting year", 1, 9999)
        if year not in history or not isinstance(scenario, Scenario):
            raise DrawingError("Start each cohort scenario at one of the census years.")
        path = {}
        state = scenario.start
        for i, step in enumerate(_rows(scenario.steps, "five-year steps", 1, 40), 1):
            later = advance(state, step)
            if i == 1 and state.total != history[year]:
                raise DrawingError("Match the starting age groups to that census total.")
            if later.total > _MAX:
                raise DrawingError("Check the cohort flows for an excessive population.")
            state = later
            path[year + 5 * i] = state
        paths[year] = path
    return paths


def _three(counts: list[Count]) -> tuple[float, float, float] | None:
    """K, log odds at the last count, slope per year. 1/P is constant + exponential."""
    year, c = counts[-1]
    lookup = dict(counts)
    for mid, b in reversed(counts[:-1]):
        a = lookup.get(2 * mid - year)
        if a and a < b < c and b * b > a * c:
            ratio = a * (c - b) / (c * (b - a))
            k = b * (b * (a + c) - 2 * a * c) / (b * b - a * c)
            if k > c and 0 < ratio < 1:
                return k, math.log(c / (k - c)), -math.log(ratio) / (year - mid)
    return None


def _logistic(counts: list[Count]) -> tuple[float, float, float] | None:
    """Damped Gauss-Newton least squares in population, scaled by the last count.

    Fit log capacity, log odds and slope. Numerical starting points and tolerances
    below govern the solver only. Reject flat, exponential and singular limits.
    """
    if len(counts) < 3 or counts[-1][1] <= counts[0][1]:
        return None
    three = _three(counts)
    if len(counts) == 3 and counts[2][0] - counts[1][0] == counts[1][0] - counts[0][0]:
        return three
    end, scale = counts[-1]
    span = end - counts[0][0]
    t = np.array([(y - end) / span for y, p in counts])
    obs = np.array([p / scale for y, p in counts])
    if np.max(np.abs(np.log(obs) + t * math.log(obs[0]))) < 1e-13:
        return None  # exact exponential, no finite saturation
    seeds = []
    if three:
        k, a, b = three
        seeds.append([math.log(k / scale), a, b * span])
    for multiple in (1.05, 2, 10):
        k = multiple * max(obs)
        logits = np.log(obs / (k - obs))
        slope = (logits[-1] - logits[0])
        seeds.append([math.log(k), logits[-1], slope])
    best, fit = math.inf, None
    for seed in seeds:
        params = np.array(seed)
        damping = 1e-5
        for _ in range(80):
            log_k, a, b = params
            fraction = 1 / (1 + np.exp(np.clip(-a - b * t, -700, 700)))
            model = math.exp(log_k) * fraction
            error = obs - model
            loss = error @ error
            change = model * (1 - fraction)
            jac = np.column_stack((model, change, change * t))
            try:
                delta = np.linalg.solve(jac.T @ jac + damping * np.eye(3), jac.T @ error)
            except np.linalg.LinAlgError:
                break
            if loss < 1e-26 or (np.linalg.norm(delta) < 1e-9 and damping < 1):
                if loss < best and b > 0 and np.linalg.cond(jac) < 1e9:
                    fit = math.exp(log_k) * scale, float(a), float(b / span)
                    best = loss
                break
            trial = params + delta
            h, u, v = trial
            if -30 < h < 30 and v > 0:
                diff = obs - math.exp(h) / (1 + np.exp(np.clip(-u - v * t, -700, 700)))
                if diff @ diff < loss:
                    params = trial
                    damping = max(1e-14, damping / 3)
                    continue
            damping *= 10
            if damping > 1e10:
                break
        if best < 1e-26:
            break
    return fit


def _decreasing(last: int, rate: float, drop: float, periods: float) -> float:
    """Compound each reduced rate, prorating the last partial period."""
    result = float(last)
    for i in range(math.ceil(periods)):
        factor = 1 + (rate - (i + 1) * drop) * min(1, periods - i)
        if factor <= 0:
            return 0.0
        result *= factor
    return result


def _project(counts: list[Count], years: list[int], saturation: int | None,
             region: dict[int, int], path: dict[int, Ages]) -> dict[str, Curve]:
    end, last = counts[-1]
    first, initial = counts[0]
    span = end - first
    series = {key: Curve(name, {}, [], "", []) for key, name in _NAMES.items()}

    def put(key: str, year: int, value: float) -> None:
        curve = series[key]
        if saturation is not None and math.isclose(value, saturation, rel_tol=1e-14):
            value = saturation
        if value < 0 or (saturation is not None and value > saturation):
            curve.limited.append(year)
            value = 0 if value < 0 else saturation
        if not math.isfinite(value) or value > _MAX:
            curve.reason = "Outside the calculation range. Check the horizon or set saturation."
            return
        curve.values[year] = float(value)

    def exp(log_value: float) -> float:
        return math.exp(log_value) if log_value < 700 else math.inf

    # Regional shares and age scenarios can be checked from the very first census.
    for year in years:
        if year in region and end in region:
            put("ratio", year, last * region[year] / region[end])
        else:
            series["ratio"].reason = "Supply regional totals at the origin and target."
        if year in path:
            put("cohort", year, path[year].total)
        else:
            series["cohort"].reason = "Supply ages and five-year flows through the target."
    if len(counts) == 1:
        return series

    pairs = list(zip(counts, counts[1:]))
    gaps = {b[0] - a[0] for a, b in pairs}
    changes = [b[1] - a[1] for a, b in pairs]
    rates = [(b[1] - a[1]) / a[1] for a, b in pairs]
    mean_year = fmean(y for y, p in counts)
    mean_log = fmean(math.log(p) for y, p in counts)
    slope = sum((y - mean_year) * (math.log(p) - mean_log) for y, p in counts) / sum(
        (y - mean_year) ** 2 for y, p in counts)
    for year in years:
        dt = year - end
        put("arithmetic", year, last + (last - initial) * dt / span)
        put("geometric", year, last * exp(math.log(last / initial) * dt / span))
        put("graph", year, exp(mean_log + slope * (year - mean_year)))
    if len(counts) < 3 or len(gaps) != 1:
        for key in ("incremental", "decreasing"):
            series[key].reason = "Needs at least three equally spaced counts."
    else:
        increment = (changes[-1] - changes[0]) / (len(changes) - 1)
        drop = (rates[0] - rates[-1]) / (len(rates) - 1)
        for year in years:
            n = (year - end) / (end - counts[-2][0])
            put("incremental", year, last + n * fmean(changes) + n * (n + 1) * increment / 2)
            if drop >= 0:
                put("decreasing", year, _decreasing(last, rates[-1], drop, n))
            else:
                series["decreasing"].reason = "The growth rate has risen on average."
    for key, model in (("logistic3", _three(counts)), ("logistic", _logistic(counts))):
        if model is None:
            series[key].reason = ("Needs an equally spaced rising triple with slowing growth."
                                  if key == "logistic3" else "No stable rising logistic fit.")
            continue
        k, a, b = model
        for year in years:
            put(key, year, k / (1 + exp(-a - b * (year - end))))
    return series


def _choose(curves: dict[str, Curve], years: list[int], method: str) -> tuple[str, str]:
    complete = [key for key, curve in curves.items() if len(curve.values) == len(years)]
    errors = {key: {c.year: abs(c.error_pct) for c in curves[key].checks}
              for key in complete if curves[key].checks}
    common = sorted(set.intersection(*(set(e) for e in errors.values()))) if errors else []
    if common:
        for key, error in errors.items():
            curves[key].common_mape = fmean(error[y] for y in common)
    if method != "auto":
        if method not in complete:
            reason = curves[method].reason if isinstance(method, str) and method in curves else ""
            raise DrawingError(reason or "Choose a method that covers every requested year.")
        return method, "Chosen by the user."
    if not common:
        if "arithmetic" not in complete:
            raise DrawingError("Shorten the forecast or choose an available method.")
        return "arithmetic", "No common check year. A straight continuation is shown as a baseline."
    scores = {key: curves[key].common_mape for key in errors}
    best = min(scores.values())
    tied = [key for key, score in scores.items() if math.isclose(score, best, abs_tol=1e-9)]
    why = (f"Lowest mean absolute percentage error ({best:.2f}%) among complete, tested curves "
           f"on common years {', '.join(map(str, common))}.")
    if len(tied) > 1:
        why += " Ties follow table order."
    return tied[0], why


def _mapping(values: Mapping | None, label: str, most: int) -> Mapping:
    if values is None:
        return {}
    if not isinstance(values, Mapping) or not 1 <= len(values) <= most:
        raise DrawingError(f"Give {label} by year with 1 to {most} entries.")
    return values


def _areas(area: float, net: float | None, wards: Sequence[Ward], last: int) -> float | None:
    _number(area, "the gross area in square metres", 1)
    if net is not None:
        _number(net, "the net area in square metres", 1, area)
    names = set()
    for ward in _rows(wards, "wards", 0, 500):
        if (not isinstance(ward, Ward) or not isinstance(ward.name, str)
                or not ward.name.isprintable() or not 1 <= len(ward.name.strip()) <= 60
                or ward.name.strip().casefold() in names):
            raise DrawingError("Give each ward a different short name.")
        names.add(ward.name.strip().casefold())
        _integer(ward.people, "the ward population", 0, last)
        _number(ward.area_m2, "the gross ward area", 1, area)
        _number(ward.net_m2, "the net ward area", 1, ward.area_m2)
    if wards:
        if sum(w.people for w in wards) != last:
            raise DrawingError("Match the sum of ward populations to the last census.")
        total_net = sum(w.net_m2 for w in wards)
        if not math.isclose(sum(w.area_m2 for w in wards), area) or (
                net is not None and not math.isclose(total_net, net)):
            raise DrawingError("Match the ward areas to the gross and net totals.")
        return total_net
    return net


def _density(year: int, people: float, ward: str | None, area: float, net: float | None,
             size: float | None) -> Density:
    # Round up only after removing floating-point noise near an integer.
    households = None
    if size is not None:
        q = people / size
        households = round(q) if abs(q - round(q)) <= 8 * math.ulp(q) else math.ceil(q)
    return Density(year, ward, people, people * 10000 / area,
                   people * 10000 / net if net else None, households)


def forecast(counts: Sequence[Count], area_m2: float, years: Sequence[int], *,
             net_m2: float | None = None, wards: Sequence[Ward] = (),
             today: int | None = None, household_size: float | None = None,
             replacing: Mapping[int, int] | None = None, sharing: Mapping[int, int] | None = None,
             occupied_homes: int | None = None,
             region: Mapping[int, int] | None = None, cohorts: Mapping[int, Scenario] | None = None,
             saturation: int | None = None, method: str = "auto") -> Forecast:
    """Project after the last census. Use today for a later, explicitly dated baseline.

    Regional counts must include the last census year and all targets. Supply earlier
    regional counts and/or scenarios keyed by census origin for retrospective checks.
    Replacing and sharing are separate cumulative numbers of homes since the baseline.
    Alternatively give occupied baseline homes to estimate the entire sharing backlog.
    """
    history = _counts(counts)
    end, last = history[-1]
    base = end if today is None else _integer(today, "the baseline year", end, 9999)
    targets = [_integer(y, "a forecast year", end + 1, min(end + 200, 9999))
               for y in _rows(years, "forecast years", 1, 50)]
    if len(set(targets)) != len(targets) or min(targets) < base:
        raise DrawingError("Give different forecast years on or after the baseline.")
    targets = sorted(set(targets + ([base] if base > end else [])))
    net = _areas(area_m2, net_m2, wards, last)
    if saturation is not None:
        saturation = _integer(saturation, "saturation at or above the last count", last)
    if household_size is not None:
        household_size = _number(household_size, "people per household", 1, last)
    replacement = _mapping(replacing, "replacement homes", 51)
    shared = _mapping(sharing, "homes to end sharing", 51)
    if occupied_homes is not None and (household_size is None or shared):
        raise DrawingError("Give household size and use either occupied homes or sharing needs.")
    for figures in (replacement, shared):
        for y, value in figures.items():
            if household_size is None or _integer(y, "the housing year", 1, 9999) not in targets:
                raise DrawingError("Give household size and use forecast years for housing needs.")
            _integer(value, "the number of homes")
    regional = {_integer(y, "the region year", 1, 9999): _integer(p, "the regional population", 1)
                for y, p in _mapping(region, "regional totals", 71).items()}
    if regional:
        if not {end, *targets} <= regional.keys():
            raise DrawingError("Give regional totals for the last count and every forecast year.")
        if any(y in regional and regional[y] < p for y, p in history):
            raise DrawingError("Check that the region contains the place at every census.")
    paths = _scenarios(history, _mapping(cohorts, "cohort scenarios", 20))
    ages = paths.get(end, {})
    curves = _project(history, list(range(end + 1, targets[-1] + 1)), saturation, regional, ages)
    for curve in curves.values():
        curve.points = curve.values
        curve.values = {y: curve.points[y] for y in targets if y in curve.points}
        curve.limited = [y for y in curve.limited if y in targets]
        if len(curve.values) == len(targets):
            curve.reason = ""
    for i in range(1, len(history)):
        origin = history[i - 1][0]
        year, actual = history[i]
        trial = _project(history[:i], [year], saturation, regional, paths.get(origin, {}))
        for key, curve in trial.items():
            if year in curve.values:
                curves[key].checks.append(Holdout(origin, year, actual, curve.values[year]))
    chosen, why = _choose(curves, targets, method)
    ranges = {}
    for year in targets:
        values = [curve.values[year] for curve in curves.values() if year in curve.values]
        ranges[year] = min(values), max(values)
    selected = {end: last, **curves[chosen].values}
    density, homes = [], []
    baseline = _density(base, selected[base], None, area_m2, net, household_size)
    if occupied_homes is not None:
        occupied = _integer(occupied_homes, "occupied homes", 0, baseline.households)
        shared = dict.fromkeys(targets, baseline.households - occupied)
    for year, people in selected.items():
        row = _density(year, people, None, area_m2, net, household_size)
        density.append(row)
        for ward in wards:
            density.append(_density(year, people * ward.people / last, ward.name,
                                    ward.area_m2, ward.net_m2, household_size))
        if year > end and row.households is not None:
            homes.append(Homes(year, max(0, row.households - baseline.households),
                               replacement.get(year), shared.get(year)))
    notes = [
        f"Baseline {base} " + ("(last census)." if base == end else "(projected)."),
        "The range spans available methods. It is not a confidence interval.",
        "Checks predict the next count from earlier counts only. Errors are relative to actuals.",
        "Use unchanged boundaries. Have a town planner review the assumptions and a water "
        "supply engineer check any design population.",
    ]
    if len(history) <= 3:
        notes.append("Three counts or fewer give at most one trend check. Ranking is unreliable.")
    if saturation is not None:
        notes.append(f"Forecasts and checks are capped at the supplied {saturation:,} people.")
    if wards:
        notes.append("Ward shares and gross and net areas stay fixed at the last census.")
    if net is None:
        notes.append("Enter net area for net density.")
    if household_size is None:
        notes.append("Enter people per household for households and housing need.")
    else:
        notes.append(f"At {household_size:g} people per household, round up separately. "
                     f"Growth is above {base}. Blank housing inputs are unknown.")
    if occupied_homes is not None:
        notes.append(f"Allow one home per baseline household above {occupied_homes:,} occupied "
                     "homes to end sharing. No vacancy allowance is included.")
    if regional:
        notes.append("The regional share stays fixed. Checks depend on supplied regional totals.")
    if paths:
        notes.append("Cohort checks need scenarios known at each origin. Age totals show "
                     "the supplied flows before any cap. Only five-year endpoints are projected.")
    if any(c.limited for c in curves.values()):
        notes.append("Some projections reached zero or the supplied ceiling. See the limits table.")
    return Forecast(history, curves, chosen, why, ranges, density, homes, ages, notes)


def _graph(out: Drawing, result: Forecast) -> None:
    from shapely.geometry import Point, Polygon

    first = result.counts[0][0]
    end, last = result.counts[-1]
    final = max(result.ranges)
    peak = max([p for _, p in result.counts] +
               [p for curve in result.curves.values() for p in curve.points.values()])
    unit = 10 ** math.floor(math.log10(peak / 5))
    tick = max(1, next(n * unit for n in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10)
                       if n * unit * 5 >= peak))
    steps = math.ceil(peak / tick)

    def x(year: int) -> float:
        return 34 + 220 * (year - first) / (final - first)

    def y(people: float) -> float:
        return 44 + 135 * people / (steps * tick)

    out.text((34, 203), "Population forecast", "TEXT", 5, align="left", bold=True)
    out.text((34, 193), "People", "TEXT", 3, align="left")
    out.text((254, 193), f"Selected    {result.curves[result.method].name}", "TEXT",
             3, align="right", bold=True)
    for i in range(steps + 1):
        level = y(i * tick)
        out.line([(34, level), (254, level)], "GRID", "#dbe2e9", 0.15)
        out.text((31, level), f"{i * tick:,g}" if tick % 1 else f"{i * tick:,.0f}",
                 "TEXT", 2.6, align="right")
    labels = [first, final]
    for year in [end, *result.ranges, *(yr for yr, _ in result.counts)]:
        if all(abs(x(year) - x(other)) >= 14 for other in labels):
            labels.append(year)
    for year in labels:
        out.text((x(year), 39), str(year), "TEXT", 2.6)
    out.line([(x(end), 44), (x(end), 184)], "ORIGIN", "#798895", dash=True)
    colours = ("#1b65ac", "#bd5214", "#218455", "#a23567", "#6c45a8", "#007782",
               "#907019", "#46547f", "#984427")
    drawn = []
    for (key, curve), colour in zip(result.curves.items(), colours):
        if not curve.values:
            continue
        points = [(x(end), y(last)), *((x(yr), y(p)) for yr, p in curve.points.items())]
        drawn.append((key, points, colour))

    # Shade between the lines actually plotted, including sparse scenario endpoints.
    grid = np.arange(end, final + 1)
    lines = []
    for _, points, _ in drawn:
        xs, ys = zip(*points)
        lines.append(np.interp([x(yr) for yr in grid], xs, ys, right=np.nan))
    low, high = np.nanmin(lines, axis=0), np.nanmax(lines, axis=0)
    for i, year in enumerate(grid[1:], 1):
        if low[i] < high[i] or low[i - 1] < high[i - 1]:
            a, b = x(year - 1), x(year)
            out.area(Polygon([(a, low[i - 1]), (b, low[i]), (b, high[i]), (a, high[i - 1])]),
                     "RANGE", "#deebf5")
    for yr, (minimum, maximum) in result.ranges.items():
        out.line([(x(yr), y(minimum)), (x(yr), y(maximum))], "LIMITS", "#849bb0", 0.4)
    for key, points, colour in sorted(drawn, key=lambda item: item[0] == result.method):
        chosen = key == result.method
        out.line(points, key.upper(), colour, 0.9 if chosen else 0.42, dash=not chosen)
    out.line([(x(yr), y(p)) for yr, p in result.counts], "CENSUS", width=0.6)
    for yr, p in result.counts:
        out.area(Point(x(yr), y(p)).buffer(1.25), "CENSUS", "#1d2733")
    legend = [("Census counts", "#1d2733"), ("Method range", "#deebf5")]
    legend.extend((result.curves[k].name, colour) for k, _, colour in drawn)
    for i, (name, colour) in enumerate(legend):
        left, top = 34 + 56 * (i % 4), 27 - 8 * (i // 4)
        out.line([(left, top), (left + 7, top)], "KEY", colour, 2 if i == 1 else 0.8)
        out.text((left + 9, top), name, "TEXT", 2.4, align="left")


def draw(result: Forecast) -> Drawing:
    """A graph and the tables used by the page, Excel, PDF and CAD exports."""
    from ..site.drawing import Drawing

    out = Drawing((0, 0, 260, 212), "Population and density", graph=True)
    _graph(out, result)
    selected = result.curves[result.method]
    out.check(None, f"{selected.name}. {result.why}")
    out.table("People by forecast year", ["Year", "Low", "Selected", "High"],
              [[str(yr), round(lo), round(selected.values[yr]), round(hi)]
               for yr, (lo, hi) in result.ranges.items()])
    out.table("Mean absolute error (%)", ["Method", "Checks", "All", "Common"],
              [[c.name, len(c.checks), c.mape, c.common_mape] for c in result.curves.values()],
              digits=2)
    out.table("Census", ["Year", "People"], [[str(yr), p] for yr, p in result.counts])
    for c in result.curves.values():
        if c.reason:
            out.notes.append(f"{c.name}. {c.reason}")
    out.notes.extend(result.notes)
    out.notes.append("The solid curve is selected. Lines join available points. "
                     "The common column uses the same check years for each eligible method.")
    out.table("Population by method", ["Method", "Year", "People"],
              [[c.name, str(yr), p] for c in result.curves.values() for yr, p in c.values.items()],
              digits=2)
    checks = [[c.name, str(h.origin), str(h.year), h.actual, h.predicted, h.error_pct]
              for c in result.curves.values() for h in c.checks]
    if checks:
        out.table("Checks against later counts",
                  ["Method", "From", "Year", "Actual", "Forecast", "Error (%)"], checks, digits=2)
        out.tables[-1]["wide"] = True
    limits = [[c.name, str(yr), c.values[yr]] for c in result.curves.values() for yr in c.limited]
    if limits:
        out.table("Limits applied", ["Method", "Year", "People"], limits)
    out.table("Density in people per hectare",
              ["Year", "Area", "People", "Gross", "Net", "Households"],
              [[str(r.year), r.ward or "Whole place", r.people, r.gross_ha, r.net_ha, r.households]
               for r in result.density], digits=2)
    out.tables[-1]["wide"] = True
    if result.homes:
        out.table("Homes needed", ["Year", "Growth", "Replace", "Sharing", "Total"],
                  [[str(r.year), r.growth, r.replacing, r.sharing, r.total] for r in result.homes])
    if result.ages:
        rows = []
        for year, ages in result.ages.items():
            for i, (female, male) in enumerate(zip(ages.female, ages.male)):
                group = f"{5*i}+" if i == len(ages.female) - 1 else f"{5*i}-{5*i+4}"
                rows.append([str(year), group, female, male, female + male])
        out.table("Cohorts before limits", ["Year", "Age", "Female", "Male", "Total"], rows)
        out.tables[-1]["wide"] = True
    return out
