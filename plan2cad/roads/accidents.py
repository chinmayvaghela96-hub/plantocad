"""Accident lists, network density and screening for a traffic engineer.

Distances and chainages are metres. A named centre line is one continuous route,
in increasing chainage from zero. Supply geographic lines only with geographic lists.
"""

import csv
import io
import math
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from difflib import get_close_matches
from zipfile import ZipFile

import numpy as np
import shapely
from openpyxl import load_workbook
from shapely.geometry import LineString, Point
from shapely.ops import substring

from ..model import DrawingError, Pt
from ..site.drawing import Drawing

# Resource limits for an interactive report, not engineering criteria.
MAX_ROWS, MAX_COLUMNS, MAX_PIECES = 10_000, 64, 5000
MAX_BYTES, MAX_EXPANDED = 4_000_000, 16_000_000


@dataclass(frozen=True)
class Accident:
    row: int
    day: date
    clock: time
    killed: int
    grievous: int
    minor: int
    vehicles: tuple[str, ...]
    kind: str
    xy: Pt | None = None
    chainage: float | None = None
    road: str = ""
    distance: float | None = None


@dataclass
class Records:
    events: list[Accident] = field(default_factory=list)
    omitted: list[tuple[int, str]] = field(default_factory=list)
    geographic: bool = False


@dataclass(frozen=True)
class Wish:
    # Assumptions for analysis, change them here. Weights per crash and per casualty.
    snap: float = 30
    piece: float = 100
    bandwidth: float = 250
    alpha: float = 0.05
    crash: float = 1
    killed: float = 1
    grievous: float = 1
    minor: float = 1
    # MoRTH, protocol for black spots on National Highways of 28 October 2015. It counts three
    # calendar years: set the end to a 31 December for them.
    stretch: float = 500
    years: int = 3
    serious_crashes: int = 5
    deaths: int = 10
    end: date | None = None  # inclusive, default latest usable date


@dataclass
class Piece:
    road: str
    start: float
    end: float
    line: LineString
    count: int = 0
    score: float = 0
    density: float = 0  # crashes per metre, averaged over the piece
    z: float | None = None
    adjusted_p: float = 1
    hot: bool = False
    expected: float | None = None
    eb: float | None = None


@dataclass(frozen=True)
class Stretch:
    road: str
    start: float
    end: float
    count: int
    serious: int
    deaths: int
    score: float
    flagged: bool


@dataclass(frozen=True)
class Fit:
    rate: float
    dispersion: float  # NB2 variance = mean + dispersion * mean squared
    expected: list[float]
    estimates: list[float]


@dataclass(frozen=True)
class Comparison:
    before: int
    after: int
    exposure_before: float
    exposure_after: float
    confidence: float
    ratio: float | None
    low: float
    high: float | None  # unbounded


@dataclass
class Found:
    wish: Wish
    events: list[Accident]
    omitted: list[tuple[int, str]]
    pieces: list[Piece]
    stretches: list[Stretch]
    patterns: dict[str, Counter]
    period: tuple[date, date] | None
    fit: Fit | None
    notes: list[str]
    traffic: dict[str, float] = field(default_factory=dict)


# Reading --------------------------------------------------------------------

_NAMES = {
    "date": "date|day|accident date|date of accident|crash date|collision date",
    "time": "time|hour|accident time|time of accident|crash time|collision time",
    "x": "x|x m|x coordinate|easting|easting m|east",
    "y": "y|y m|y coordinate|northing|northing m|north",
    "lon": "longitude|long|lon|lng|longitude degrees",
    "lat": "latitude|lat|latitude degrees",
    "chain": "chainage|chainage m|chainage metres|chainage meters|ch|ch m|station|"
             "distance m|metre post",
    "km": "chainage km|chainage in km|ch km|km|km post|kilometre|kilometer",
    "road": "road|route|road name|road id|route id|highway",
    "killed": "killed|deaths|dead|fatalities|persons killed|fatal|death",
    "grievous": "grievous|grievously injured|grievous injuries|serious|seriously injured|"
                "serious injuries|grievous hurt|major injuries|persons grievously injured",
    "minor": "minor|minor injuries|slight|slightly injured|minor injured|simple injuries|"
             "persons with minor injuries",
    "vehicles": "vehicles|vehicle|vehicle type|vehicles involved|type of vehicle|vehicle types",
    "kind": "kind|type|accident type|type of accident|crash type|collision type|nature|"
            "collision|nature of accident|accident kind|crash kind",
    "id": "id|accident id|crash id|case number|fir number",
}


def _key(value: str) -> str:
    return re.sub("[^a-z0-9]", "", value.lower())


def _columns(row: list[str]) -> dict[str, int]:
    names = {_key(n): k for k, text in _NAMES.items() for n in text.split("|")}
    found = {}
    for i, cell in enumerate(row):
        key = re.sub(r"^(numberof|noof|total)", "", _key(cell))
        # Never guess units from similar words (e.g. 'ch km' versus 'ch m').
        if key not in names and 4 <= len(key) <= 36 and not key.endswith(("km", "miles")):
            near = get_close_matches(key, names, n=2, cutoff=0.8)
            if len({names[n] for n in near}) == 1:
                key = near[0]
        if key in names:
            name = names[key]
            if name in found:
                raise DrawingError(f"Keep only one column for {name}.")
            found[name] = i
    for key in ("date", "time", "killed", "grievous", "minor", "vehicles", "kind"):
        if key not in found:
            raise DrawingError(f"Add a column for {key} to the first row.")
    if "chain" in found and "km" in found:
        raise DrawingError("Give chainage in either metres or kilometres.")
    if {"lon", "lat"} <= found.keys() and {"x", "y"} <= found.keys():
        raise DrawingError("Choose either longitude and latitude or x and y.")
    if not ({"lon", "lat"} <= found.keys() or {"x", "y"} <= found.keys()
            or {"chain", "km"} & found.keys()):
        raise DrawingError("Give x and y, longitude and latitude, or chainage.")
    return found


def _excel(content: bytes) -> Iterator[tuple[int, Sequence]]:
    # Bound XML before openpyxl allocates styles, shared strings or sparse cells.
    with ZipFile(io.BytesIO(content)) as archive:
        files = archive.infolist()
        if len(files) > 200 or sum(f.file_size for f in files) > MAX_EXPANDED:
            raise DrawingError("Save a smaller workbook with just the accident list.")
        for item in files:
            data = archive.read(item)
            if (b"<!DOCTYPE" in data or b"<!ENTITY" in data or
                    (item.filename.endswith((".xml", ".rels")) and b"\0" in data)):
                raise DrawingError("Save the sheet again as a plain Excel workbook.")
            if item.filename.startswith("xl/worksheets/") and item.filename.endswith(".xml"):
                if data.count(b"<c ") > 200_000:
                    raise DrawingError("Reduce the number of cells in the sheet.")
    book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
    try:
        sheet = book.active
        if (sheet.max_column or 0) > MAX_COLUMNS or (sheet.max_row or 0) > MAX_ROWS + 1:
            raise DrawingError("Reduce the sheet to 10,000 records and 64 columns.")
        sheet.reset_dimensions()
        yield from enumerate(sheet.iter_rows(values_only=True), 1)
    finally:
        book.close()


def _rows(content: bytes, name: str) -> Iterator[tuple[int, Sequence]]:
    ending = name.rpartition(".")[2].lower()
    if ending == "xlsx":
        yield from _excel(content)
    elif ending == "csv":
        text = content.decode("utf-8-sig")
        first = text.partition("\n")[0]
        mark = max(",;\t", key=first.count)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=mark, strict=True)
        while True:
            line = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                break
            yield line, row
    else:
        raise DrawingError("Save the accident list as CSV or XLSX.")


def _number(value: str, label: str, low: float = 0, high: float = 1e8) -> float:
    try:
        number = float(value)
        if low <= number <= high:
            return number
    except ValueError:
        pass
    raise ValueError(f"Check {label} ({low:g} to {high:g}).")


def _when(day: str, clock: str) -> tuple[date, time]:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y",
                "%d-%b-%Y", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.strptime(day.strip(), fmt).date()
            break
        except ValueError:
            continue
    else:
        raise ValueError("Give the date as DD/MM/YYYY, DD.MM.YYYY or YYYY-MM-DD.")
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%H"):
        try:
            return d, datetime.strptime(clock, fmt).time()
        except ValueError:
            continue
    raise ValueError("Give the time as HH:MM.")


def _record(n: int, cells: dict[str, str], geo: bool) -> Accident:
    day, clock = _when(cells["date"], cells["time"])
    counts = []
    for key in ("killed", "grievous", "minor"):
        v = _number(cells[key], key, high=100_000)
        if not v.is_integer():
            raise ValueError(f"Give a whole number for {key}.")
        counts.append(int(v))
    vehicles = tuple(v.strip().casefold() for v in re.split("[,;/|+]", cells["vehicles"])
                     if v.strip())
    kind = cells["kind"].casefold()
    if not vehicles or not kind:
        raise ValueError("Give the vehicles and kind of accident.")
    a, b = ("lon", "lat") if geo else ("x", "y")
    xy = chainage = None
    if cells.get(a) or cells.get(b):
        x, y = (180, 90) if geo else (1e8, 1e8)
        xy = (_number(cells.get(a, ""), a, -x, x), _number(cells.get(b, ""), b, -y, y))
    elif cells.get("chain") or cells.get("km"):
        value = cells.get("chain") or cells["km"]
        match = re.fullmatch(r"(\d+)\+(\d{1,3}(?:\.\d+)?)", value)
        if match:
            chainage = 1000 * _number(match[1], "km", high=99_999) + float(match[2])
        else:
            scale = 1000 if "km" in cells else 1
            chainage = scale * _number(value, "chainage", high=1e8 / scale)
    else:
        raise ValueError("Give coordinates or chainage.")
    return Accident(n, day, clock, *counts, vehicles, kind, xy, chainage, cells.get("road", ""))


def read(content: bytes, name: str) -> Records:
    """Read the first CSV row or active worksheet header, retaining source row numbers."""
    if not isinstance(content, bytes) or not 0 < len(content) <= MAX_BYTES:
        raise DrawingError("Give a non-empty accident list of at most 4 MB.")
    result = Records()
    seen = {}
    try:
        rows = _rows(content, name)
        _, header = next(rows, (0, ()))
        if not header or len(header) > MAX_COLUMNS:
            raise DrawingError("Start with a heading row of at most 64 columns.")
        columns = _columns([str(c) for c in header])
        result.geographic = {"lon", "lat"} <= columns.keys()
        for index, (n, row) in enumerate(rows, 1):
            if index > MAX_ROWS:
                raise DrawingError("Use at most 10,000 accident rows.")
            try:
                if len(row) > len(header) or not row:
                    raise ValueError("Check the number of cells against the headings.")
                cells = {k: str(row[i]).strip() if i < len(row) and row[i] is not None else ""
                         for k, i in columns.items()}
                if any(len(c) > 160 or re.search(r"[\x00-\x1f]", c) for c in cells.values()):
                    raise ValueError("Use short, single-line values in the accident cells.")
                event = _record(n, cells, result.geographic)
                key = cells.get("id") or replace(event, row=0)
                if key in seen:
                    what = "accident ID" if cells.get("id") else "record"
                    raise ValueError(f"Duplicate {what} from row {seen[key]}.")
                seen[key] = n
                result.events.append(event)
            except ValueError as exc:
                result.omitted.append((n, str(exc)))
    except DrawingError:
        raise
    except Exception as exc:
        raise DrawingError("Check the file and save it as UTF-8 CSV or plain XLSX.") from exc
    finally:
        rows.close()
    return result


# Counts ---------------------------------------------------------------------


def _valid(x: float, low: float, high: float) -> bool:
    return type(x) in (int, float) and low <= x <= high


def fit_nb(counts: Sequence[int], exposure: Sequence[float]) -> Fit:
    """Local NB2 intercept with log exposure offset. Return gamma-Poisson posterior means."""
    if not 2 <= len(counts) == len(exposure) <= MAX_PIECES:
        raise DrawingError("Give a count and exposure for each of at least two road pieces.")
    if any(type(y) is not int or not 0 <= y <= MAX_ROWS for y in counts):
        raise DrawingError("Give whole accident counts from 0 to 10,000.")
    if any(not _valid(t, 1e-12, 1e15) for t in exposure):
        raise DrawingError("Give positive finite exposure for each piece.")
    total = sum(counts)
    sum_exposure = math.fsum(exposure)
    weights = [t / sum_exposure for t in exposure]
    means = [total * w for w in weights]
    # Method of moments. Residual i is Y_i - w_i sum(Y), so variance j enters
    # the residual sum of squares with coefficient ||unit_j - w||².
    norm = math.fsum(w * w for w in weights)
    factors = [(1 - w) ** 2 + max(0, norm - w * w) for w in weights]
    extra = math.fsum((y - m) ** 2 - f * y for y, m, f in zip(counts, means, factors))
    denom = math.fsum(f * m * m for f, m in zip(factors, means))
    dispersion = max(0.0, extra / denom) if denom else 0.0
    # For fixed dispersion the NB score in log rate is decreasing through zero.
    rate = total / sum_exposure
    if dispersion:
        lo, hi = 0.0, max(y / t for y, t in zip(counts, exposure))
        for _ in range(100):
            rate = (lo + hi) / 2
            score = math.fsum((y - rate * t) / (1 + dispersion * rate * t)
                              for y, t in zip(counts, exposure))
            if score > 0:
                lo = rate
            else:
                hi = rate
    expected = [rate * t for t in exposure]
    estimates = [m * (1 + dispersion * y) / (1 + dispersion * m)
                 for m, y in zip(expected, counts)]
    return Fit(rate, dispersion, expected, estimates)


def _tail(n: int, k: int, p: float) -> float:
    """Binomial P(X >= k). Sum from the observation into the shorter tail."""
    if k <= 0 or p >= 1:
        return 1.0
    if k > n or p <= 0:
        return 0.0
    if k <= n * p:
        return 1 - _upper(n, n - k + 1, 1 - p)
    return _upper(n, k, p)


def _upper(n: int, k: int, p: float) -> float:
    term = math.exp(math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
                    + k * math.log(p) + (n - k) * math.log1p(-p))
    total = term
    while k < n and term > total * 1e-16:
        term *= (n - k) * p / ((k + 1) * (1 - p))
        total += term
        k += 1
    return min(1.0, total)


def before_after(before: int, after: int, exposure_before: float = 1,
                 exposure_after: float = 1, confidence: float = 0.95) -> Comparison:
    """Independent Poisson rates, equal exposure assumed unless specified.

    Conditional on the total, after is binomial. Invert its two tails (Clopper-Pearson)
    and transform the odds back to the rate ratio. None denotes an open upper end.
    """
    if any(type(n) is not int or not 0 <= n <= MAX_ROWS for n in (before, after)):
        raise DrawingError("Give whole before and after counts from 0 to 10,000.")
    if not before + after:
        raise DrawingError("Include at least one crash to compare the two rates.")
    if not all(_valid(e, 1e-12, 1e15) for e in (exposure_before, exposure_after)):
        raise DrawingError("Give positive finite exposure in both periods.")
    if not _valid(confidence, 0.001, 0.999999):
        raise DrawingError("Choose confidence from 0.001 to 0.999999.")

    def lower(k: int) -> float:
        if not k:
            return 0.0
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2
            if _tail(before + after, k, mid) < (1 - confidence) / 2:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2

    scale = exposure_before / exposure_after
    a, b = lower(after), lower(before)
    return Comparison(before, after, exposure_before, exposure_after, confidence,
                      scale * after / before if before else None,
                      scale * a / (1 - a), scale * (1 - b) / b if before else None)


def _gi(pieces: list[Piece], ends: list[tuple[Pt, Pt]], nodes: dict[Pt, list[int]],
        alpha: float) -> None:
    """Getis-Ord Gi* with binary weights for self and pieces meeting at either end.

    For fixed counts' total, a uniform point process puts a binomial number in
    each neighbourhood. Test the local sum directly, even with unequal lengths
    and sparse data. Bonferroni controls the family including overlapping tests.
    """
    n = len(pieces)
    total = sum(s.count for s in pieces)
    length = math.fsum(s.end - s.start for s in pieces)
    mean = total / n
    sd = math.sqrt(math.fsum((s.count - mean) ** 2 for s in pieces) / n)
    for piece, (a, b) in zip(pieces, ends):
        near = set(nodes[a] + nodes[b])
        size = len(near)
        if size == n or not sd:
            continue
        local = sum(pieces[i].count for i in near)
        piece.z = (local - size * mean) / (sd * math.sqrt(size * (n - size) / (n - 1)))
        share = math.fsum(pieces[i].end - pieces[i].start for i in near) / length
        piece.adjusted_p = min(1.0, n * _tail(total, local, share))
        piece.hot = piece.z > 0 and piece.adjusted_p <= alpha


# Centre lines ---------------------------------------------------------------


@dataclass
class _Network:
    lines: dict[str, LineString]
    pieces: list[Piece] = field(default_factory=list)
    starts: dict[str, list[float]] = field(default_factory=dict)
    offsets: dict[str, int] = field(default_factory=dict)
    ends: list[tuple[Pt, Pt]] = field(default_factory=list)
    nodes: dict[Pt, list[int]] = field(default_factory=lambda: defaultdict(list))


def _network(lines: dict[str, LineString], step: float) -> _Network:
    """Cut first at every at-grade crossing, then divide each link evenly."""
    net = _Network(lines)
    shapes = list(lines.values())
    tree = shapely.STRtree(shapes)
    cuts = [{0.0, line.length} for line in shapes]
    junctions = 0
    for i, line in enumerate(shapes):
        for j in tree.query(line, predicate="intersects"):
            if j <= i:
                continue
            crossing = line.intersection(shapes[j])
            if crossing.length:
                raise DrawingError("Remove overlapping lengths of road before mapping crashes.")
            for point in shapely.get_parts(crossing):
                cuts[i].add(line.project(point))
                cuts[j].add(shapes[j].project(point))
                junctions += 1
                if junctions > 20_000:
                    raise DrawingError("Simplify the network or use fewer junctions.")
    for (road, line), distances in zip(lines.items(), cuts):
        net.starts[road] = []
        net.offsets[road] = len(net.pieces)
        positions = sorted(distances)
        for a, b in zip(positions, positions[1:]):
            count = math.ceil((b - a) / step)
            if len(net.pieces) + count > MAX_PIECES:
                raise DrawingError("Use longer pieces or fewer roads to stay under 5,000 pieces.")
            if b - a < 1e-5:
                raise DrawingError("Check for almost coincident road junctions.")
            for k in range(count):
                start = a + (b - a) * k / count
                end = a + (b - a) * (k + 1) / count if k + 1 < count else b
                part = substring(line, start, end)
                # One micrometre grid only for matching computed intersection endpoints.
                ends = tuple((round(x, 6), round(y, 6))
                             for x, y in (part.coords[0], part.coords[-1]))
                if ends[0] == ends[1]:
                    raise DrawingError("Split closed roads into open lines at junctions.")
                for node in ends:
                    net.nodes[node].append(len(net.pieces))
                net.starts[road].append(start)
                net.ends.append(ends)
                net.pieces.append(Piece(road, start, end, part))
    return net


def _locate(events: list[Accident], lines: dict[str, LineString], limit: float,
            omitted: list[tuple[int, str]]) -> list[Accident]:
    if not lines:
        return list(events)
    names = list(lines)
    tree = shapely.STRtree(list(lines.values()))
    found = []
    for event in events:
        road = event.road
        if road and road not in lines:
            omitted.append((event.row, "Match the road name to a supplied line."))
            continue
        if event.chainage is not None:
            if not road and len(lines) != 1:
                omitted.append((event.row, "Name the road for this chainage."))
                continue
            road = road or names[0]
            along = event.chainage
            if along > lines[road].length:
                omitted.append((event.row, f"Chainage beyond the end of {road}."))
                continue
            point = lines[road].interpolate(along)
            distance = 0.0
        else:
            point = Point(event.xy)
            if not road:
                # Input order breaks exact ties, including junctions.
                road = names[min(tree.query_nearest(point))]
            distance = lines[road].distance(point)
            if distance > limit:
                omitted.append((event.row, f"Road is {distance:.3f} m away (limit {limit:g} m)."))
                continue
            along = lines[road].project(point)
            point = lines[road].interpolate(along)
        found.append(replace(event, xy=(point.x, point.y), road=road, chainage=along,
                             distance=distance))
    return found


def _score(event: Accident, w: Wish) -> float:
    return (w.crash + w.killed * event.killed + w.grievous * event.grievous
            + w.minor * event.minor)


def _density(net: _Network, events: list[Accident], w: Wish) -> None:
    """Okabe, Satoh & Sugihara (2009), discontinuous equal split at nodes.

    Each directed walk carries a fraction of a unit triangular half-kernel.
    Integrate analytically between successive nodes. At a leaf reflect back to
    conserve mass on a finite observed network, including at isolated endpoints.
    """
    sources = Counter()
    for event in events:
        road, at = event.road, event.chainage
        i = net.offsets[road] + bisect_right(net.starts[road], at) - 1
        part = net.pieces[i]
        part.count += 1
        part.score += _score(event, w)
        sources[i, at] += 1

    h = w.bandwidth
    visits = 0
    for (index, at), count in sources.items():
        part = net.pieces[index]
        a, b = net.ends[index]
        stack = []
        if at == part.start or at == part.end:
            stack.append((a if at == part.start else b, None, 0.0, float(count)))
        else:
            for node, distance in ((a, at - part.start), (b, part.end - at)):
                length = min(h, distance)
                part.density += count * length * (2 * h - length) / (2 * h * h)
                if distance < h:
                    stack.append((node, index, distance, count / 2))
        while stack:
            node, last, travelled, mass = stack.pop()
            edges = net.nodes[node]
            share = mass / (len(edges) - int(last is not None and len(edges) > 1))
            for i in edges:
                if i == last and len(edges) > 1:
                    continue
                visits += 1
                if visits > 1_000_000:
                    raise DrawingError("Reduce the bandwidth or simplify the junctions.")
                piece = net.pieces[i]
                length = piece.end - piece.start
                start = h - travelled
                stop = max(0.0, start - length)
                piece.density += share * (start - stop) * (start + stop) / (h * h)
                if stop > 0:
                    a, b = net.ends[i]
                    stack.append((b if node == a else a, i, travelled + length, share))
    for piece in net.pieces:
        piece.density /= piece.end - piece.start


def _stretches(events: list[Accident], lines: dict[str, LineString], w: Wish) -> list[Stretch]:
    """All inclusion-maximal groups in closed windows along each route, in one pass."""
    routes = defaultdict(list)
    for e in events:
        if e.chainage is not None:
            routes[e.road].append(e)
    result = []
    for road, group in routes.items():
        group.sort(key=lambda e: e.chainage)
        length = lines[road].length if lines else None
        right = serious = deaths = prior = 0
        score = 0.0
        for left, first in enumerate(group):
            start = first.chainage
            if length is not None:
                start = min(start, max(0, length - w.stretch))
            end = min(start + w.stretch, length) if length is not None else start + w.stretch
            while right < len(group) and group[right].chainage <= end:
                e = group[right]
                serious += int(e.killed + e.grievous > 0)
                deaths += e.killed
                score += _score(e, w)
                right += 1
            if right > prior:
                flagged = serious >= w.serious_crashes or deaths >= w.deaths
                result.append(Stretch(road, start, end, right - left, serious, deaths,
                                      score, flagged))
                prior = right
            serious -= int(first.killed + first.grievous > 0)
            deaths -= first.killed
            score -= _score(first, w)
    return sorted(result, key=lambda s: (-s.flagged, -s.score, -s.deaths, s.road, s.start))


def places(stretches: list[Stretch]) -> list[Stretch]:
    """The ranked stretches without those that overlap a worse one: each bad place one time."""
    out: list[Stretch] = []
    for s in stretches:
        if not any(s.road == p.road and s.start < p.end and s.end > p.start for p in out):
            out.append(s)
    return out


# Analysis -------------------------------------------------------------------


def centre_lines(content: bytes, name: str) -> dict[str, LineString]:
    """The roads of a CAD drawing by their layers, at the coordinates of the file."""
    from ..site import lists

    layers: dict[str, list] = {}
    for layer, line in lists.drawn(content, name, True)[1]:
        layers.setdefault(layer or "0", []).append(line)
    out = {}
    for layer, lines in layers.items():
        whole = shapely.line_merge(shapely.MultiLineString(lines))
        parts = sorted(shapely.get_parts(whole), key=lambda g: -g.length)
        for n, line in enumerate(parts, 1):
            out[layer if len(parts) == 1 else f"{layer} {n}"] = line
    if not out:
        raise DrawingError("Draw the middle of each road as one open line, on a layer with the "
                           "name of the road.")
    return out


def _validate(w: Wish) -> None:
    if not all(_valid(v, 0.01, 1e6) for v in (w.piece, w.bandwidth, w.stretch)):
        raise DrawingError("Give positive piece, bandwidth and stretch lengths in metres.")
    if not _valid(w.snap, 0, 1e6) or not _valid(w.alpha, 1e-9, 0.5):
        raise DrawingError("Use a non-negative snap limit and a test level up to 0.5.")
    weights = (w.crash, w.killed, w.grievous, w.minor)
    if not all(_valid(v, 0, 1e6) for v in weights) or not any(weights):
        raise DrawingError("Use non-negative severity weights with at least one above zero.")
    if any(type(v) is not int or not 1 <= v <= 1e6
           for v in (w.years, w.serious_crashes, w.deaths)) or w.years > 100:
        raise DrawingError("Use whole positive thresholds and a period of at most 100 years.")
    if w.end is not None and type(w.end) is not date:
        raise DrawingError("Give the last day as a calendar date.")


def _map(records: Records, roads: Mapping[str, LineString], notes: list[str],
         omitted: list[tuple[int, str]]
         ) -> tuple[list[Accident], dict[str, LineString]]:
    if not isinstance(roads, Mapping) or len(roads) > 500:
        raise DrawingError("Supply up to 500 named road lines.")
    if len(records.events) > MAX_ROWS:
        raise DrawingError("Reduce the list to 10,000 accidents.")
    events = []
    for event in records.events:
        if (type(event.day) is not date or type(event.clock) is not time
                or not event.kind or not event.vehicles):
            omitted.append((event.row, "Check the date, time, kind and vehicles."))
        elif any(type(c) is not int or not 0 <= c <= 100_000
                 for c in (event.killed, event.grievous, event.minor)):
            omitted.append((event.row, "Check all three casualty counts."))
        elif event.chainage is not None and not _valid(event.chainage, 0, 1e8):
            omitted.append((event.row, "Check the chainage in metres."))
        elif event.chainage is None and (
            not isinstance(event.xy, (tuple, list)) or len(event.xy) != 2
            or not all(_valid(v, -1e8, 1e8) for v in event.xy)
        ):
            omitted.append((event.row, "Give two finite coordinates or a chainage."))
        else:
            events.append(event)
    lines = {}
    vertices = 0
    for name, line in roads.items():
        if (not isinstance(name, str) or not name.strip() or len(name) > 80
                or not name.isprintable() or not isinstance(line, LineString)
                or line.is_empty or line.has_z):
            raise DrawingError("Give each road a short name and a two-dimensional line.")
        vertices += len(line.coords)
        if vertices > 20_000:
            raise DrawingError("Simplify the roads to at most 20,000 vertices.")
        if not all(len(p) == 2 and all(abs(v) <= 1e8 for v in p) for p in line.coords):
            raise DrawingError("Check the road coordinates and supply finite values in range.")
        if not line.is_simple or line.is_closed or not line.length:
            raise DrawingError("Split each road into simple open lines of positive length.")
        lines[name] = line
    if records.geographic:
        origin = (next(iter(lines.values())).coords[0] if lines else
                  next((e.xy for e in events if e.xy is not None), None))
        if not origin:
            return events, lines
        lon, lat = origin
        notes.append(f"Local spherical approximation around {lon:g}, {lat:g} degrees. "
                     "Use surveyed metre coordinates for precise chainage.")

        def project(point: Pt) -> Pt:
            x, y = point
            if not (-180 <= x <= 180 and -90 < y < 90 and abs(lat - y) <= 1
                    and abs(lon - x) <= 1):
                raise DrawingError("Use local metre coordinates for a large or polar area.")
            # Equirectangular projection, IUGG mean Earth radius rounded to nearest km.
            scale = math.pi * 6_371_000 / 180
            return (x - lon) * scale * math.cos(math.radians(lat)), (y - lat) * scale

        lines = {name: LineString([project(p) for p in line.coords])
                 for name, line in lines.items()}
        mapped = []
        for e in events:
            try:
                mapped.append(replace(e, xy=project(e.xy)) if e.xy else e)
            except DrawingError as exc:
                omitted.append((e.row, str(exc)))
        events = mapped
    return events, lines


def _period(events: list[Accident], w: Wish, omitted: list[tuple[int, str]]
            ) -> tuple[list[Accident], tuple[date, date] | None]:
    end = w.end or max((e.day for e in events), default=None)
    if not end:
        return [], None
    if end.year <= w.years:
        raise DrawingError("Choose a later end date for the study period.")
    try:
        prior = end.replace(year=end.year - w.years)
    except ValueError:  # Leap day falling in a non-leap year
        prior = end.replace(year=end.year - w.years, day=28)
    start = prior + timedelta(days=1)
    used = []
    for e in events:
        if start <= e.day <= end:
            used.append(e)
        else:
            omitted.append((e.row, f"Outside {start} through {end}."))
    return used, (start, end)


def solve(records: Records, roads: Mapping[str, LineString] | None = None,
          traffic: Mapping[str, float] | None = None, wish: Wish = Wish()) -> Found:
    """Screen one study period. Traffic is mean vehicles/day per named route."""
    _validate(wish)
    notes = []
    omitted = list(records.omitted)
    events, lines = _map(records, roads if roads is not None else {}, notes, omitted)
    events = _locate(events, lines, wish.snap, omitted)
    events, period = _period(events, wish, omitted)
    if not events:
        notes.append("No usable crashes in this period. Check the list and its coverage.")
    if lines:
        notes.append("Crossings connect at grade. The first supplied line wins distance ties. "
                     "Check junctions, bridges and route directions on site.")
    else:
        notes.append("No centre lines supplied. Only reported chainages can form stretches. "
                     "Route extents, network density and local tests are unavailable.")
    net = _network(lines, wish.piece)
    if net.pieces:
        _density(net, events, wish)
        _gi(net.pieces, net.ends, net.nodes, wish.alpha)
    fit = None
    if traffic is not None:
        if (not lines or not isinstance(traffic, Mapping) or set(traffic) != set(lines)
                or any(not _valid(t, 1e-6, 1e9) for t in traffic.values())):
            raise DrawingError("Give positive daily traffic for every named road.")
        if len(net.pieces) < 2 or not events:
            notes.append("A local traffic fit needs at least two pieces and one crash.")
        else:
            exposure = [traffic[p.road] * (p.end - p.start) / 1000 for p in net.pieces]
            fit = fit_nb([p.count for p in net.pieces], exposure)
            for piece, expected, eb in zip(net.pieces, fit.expected, fit.estimates):
                piece.expected, piece.eb = expected, eb
            notes.append("Empirical Bayes allows for regression to the mean. An unusually high "
                         "count may fall by chance. Check comparable roads and traffic coverage.")
            if not fit.dispersion:
                notes.append("No excess variance was estimated. The Poisson limit pools rates.")
    patterns = {
        "Hour": Counter(e.clock.hour for e in events),
        "Weekday": Counter(e.day.strftime("%A") for e in events),
        "Kind": Counter(e.kind for e in events),
        "Vehicle": Counter(v for e in events for v in e.vehicles),
    }
    return Found(wish, events, sorted(omitted), net.pieces, _stretches(events, lines, wish),
                 patterns, period, fit, notes, dict(traffic or {}))


# Drawing --------------------------------------------------------------------


def draw(found: Found, comparison: Comparison | None = None) -> Drawing:
    """Density map and supporting tables for site review."""
    w = found.wish
    pieces = sorted(found.pieces, key=lambda s: (-s.hot, -s.density, -s.score, s.road, s.start))
    points = [e.xy for e in found.events if e.xy]
    extent = [p for s in pieces for p in s.line.coords] or points or [(0, 0)]
    xs, ys = zip(*extent)
    margin = max(1, 0.06 * max(max(xs) - min(xs), max(ys) - min(ys)))
    box = min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin
    out = Drawing(box, "Road accidents and places to inspect", signs=["Traffic engineer"])
    worst = places(found.stretches)
    if worst:
        bad = [s for s in worst if s.flagged]
        out.check(None if bad else True, f"{len(bad)} {'place' if len(bad) == 1 else 'places'} "
                  "that would count as a black spot", "; ".join(
                      f"{s.road or 'the road'} from {s.start:.0f} to {s.end:.0f} m: {s.serious} "
                      f"fatal or grievous crashes, {s.deaths} deaths" for s in bad[:5]))
    out.check(None, f"{len(found.events)} crashes used, {len(found.omitted)} rows left out",
              "Check duplicates and completeness of reporting before a site visit.")
    out.check(None, f"{sum(e.killed for e in found.events)} killed, "
              f"{sum(e.grievous for e in found.events)} grievous injuries, "
              f"{sum(e.minor for e in found.events)} minor injuries")
    if found.period:
        out.check(None, f"From {found.period[0]:%d.%m.%Y} to {found.period[1]:%d.%m.%Y}",
                  "End supplied by user" if w.end else "Ends on the last usable crash date")
    out.notes.extend(found.notes)
    out.notes += [
        f"Score per crash {w.crash:g}, plus {w.killed:g} per death, {w.grievous:g} per "
        f"grievous injury and {w.minor:g} per minor injury. Review these assumed weights.",
        "These patterns cannot establish a cause. A traffic engineer should check visibility, "
        "crossings and speeds on site before considering any measures.",
    ]
    if pieces:
        top = max(s.density for s in pieces)
        colours = [("NONE", "#bfcad2", 8), ("LOW", "#2985ac", 5), ("MID", "#df9a31", 30),
                   ("HIGH", "#ba3525", 1)]
        for name, _, cad in colours:
            out.colors[f"DENSITY-{name}"] = cad
        for s in reversed(pieces):
            band = math.ceil(3 * (s.density / top)) if top else 0
            name, colour, _ = colours[band]
            out.line(s.line.coords, f"DENSITY-{name}", colour, 1.2)
        r = out.mm(0.7)
        for x, y in points:
            out.line([(x - r, y), (x, y + r), (x + r, y), (x, y - r)], "CRASH", "#16202a", 0.2,
                     closed=True)
        labels = []
        for rank, s in enumerate(pieces, 1):
            if len(labels) == 12:
                break
            if not s.density:
                continue
            mid = s.line.interpolate(0.5, normalized=True)
            if all(mid.distance(q) > out.mm(12) for q in labels):
                out.text((mid.x, mid.y + out.mm(3)), str(rank), "RANK", bold=True, halo=True)
                labels.append(mid)
        longest: dict[str, Piece] = {}
        for s in pieces:
            if s.road not in longest or s.start < longest[s.road].start:
                longest[s.road] = s
        for road, s in longest.items():
            a, b = (np.array(s.line.coords[i], float) for i in (0, -1))
            turn = math.degrees(math.atan2(*(b - a)[::-1]))
            n = np.array([-(b - a)[1], (b - a)[0]]) / max(float(np.hypot(*(b - a))), 1e-9)
            n = n if n[1] < 0 or n[1] == 0 and n[0] > 0 else -n
            whole = [p for q in pieces if q.road == road for p in q.line.coords]
            mid = np.mean(whole, axis=0)
            near = min((q for q in pieces if q.road == road), key=lambda q: math.dist(
                q.line.interpolate(0.5, normalized=True).coords[0], mid))
            at = np.array(near.line.interpolate(0.5, normalized=True).coords[0]) + n * out.mm(5)
            out.text(tuple(at), road, "ROAD-NAME", 2.6, turn=turn, halo=True)
        out.notes += [
            f"Crashes/km, grey zero, blue to {1000 * top / 3:.3g}, amber to "
            f"{2000 * top / 3:.3g}, red above. Labels give selected piece ranks.",
            f"Snap limit {w.snap:g} m, pieces up to {w.piece:g} m. Triangular density, "
            f"{w.bandwidth:g} m bandwidth, equal split at junctions, reflection at dead ends.",
            f"Gi* includes touching pieces and self. Hot requires positive z and a one-sided "
            f"Bonferroni p at most {w.alpha:g} under uniform crashes per metre. "
            "Blank z means no variation or the whole network is in range.",
        ]
        out.table("Ranked road pieces", [
            "Rank", "Road", "From m", "To m", "Crashes", "Score", "Crashes/km", "Gi* z",
            "Adjusted p", "Hot", "Expected", "EB"],
            [[i, s.road, s.start, s.end, s.count, s.score, 1000 * s.density, s.z,
              f"{s.adjusted_p:.8g}", "Yes" if s.hot else "No", s.expected, s.eb]
             for i, s in enumerate(pieces, 1)], digits=5)
        out.tables[-1]["wide"] = True
        if found.traffic:
            out.table("Traffic inputs", ["Road", "Vehicles per day"],
                      [[r, v] for r, v in found.traffic.items()])
        if found.fit:
            out.notes.append(f"Local NB2 rate {found.fit.rate:.6g} per (daily vehicles x km) "
                             f"for this period, dispersion {found.fit.dispersion:.6g}.")
    else:
        r = out.mm(1.5)
        for x, y in points:
            out.line([(x - r, y), (x + r, y)], "CRASH", "#ba3525", 0.55)
            out.line([(x, y - r), (x, y + r)], "CRASH", "#ba3525", 0.55)
        if not points:
            out.text((0, 0), "No mapped coordinates", "NOTE")
    if found.stretches:
        out.notes += [
            f"Black spot by the MoRTH protocol for National Highways of 2015, {w.stretch:g} m over "
            f"{w.years} years, {w.serious_crashes} fatal or grievous crashes or "
            f"{w.deaths} deaths. It counts calendar years: end on a 31 December for them. Other "
            "roads may have other limits.",
            "Each row is the worst stretch of its place; stretches that overlap it are left out. "
            "Short routes stop at their ends. A flag is a suggestion for inspection only.",
        ]
        out.table("Ranked stretches", ["Rank", "Road", "From m", "To m", "Crashes",
                                        "Fatal or grievous", "Deaths", "Score", "Inspect"],
                  [[i, s.road, s.start, s.end, s.count, s.serious, s.deaths, s.score,
                    "Yes" if s.flagged else "No"] for i, s in enumerate(worst, 1)],
                  digits=4)
        out.tables[-1]["wide"] = True
    if comparison:
        c = comparison
        high = "unbounded" if c.high is None else f"{c.high:.6g}"
        out.table("Before and after", ["Measure", "Value"], [
            ["Before crashes / exposure", f"{c.before} / {c.exposure_before:g}"],
            ["After crashes / exposure", f"{c.after} / {c.exposure_after:g}"],
            ["After / before rate", c.ratio if c.ratio is not None else "No baseline events"],
            [f"{100 * c.confidence:g}% interval", f"{c.low:.6g} to {high}"],
        ])
        out.notes.append("Independent Poisson rates, exact conditional interval. "
                         "Selection, regression to the mean and trends can distort comparisons.")
    for title, counts in found.patterns.items():
        if counts:
            out.table(title, [title, "Mentions" if title == "Vehicle" else "Crashes"],
                      [[key, value] for key, value in sorted(counts.items())])
    if found.omitted:
        out.table("Rows left out", ["Source row", "Reason"], [[n, r] for n, r in found.omitted])
        out.tables[-1]["wide"] = True
    return out

