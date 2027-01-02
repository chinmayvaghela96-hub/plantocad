"""Stairs, balconies, open spaces and lift shafts of one storey, read from the drawn lines.

Everything is in metres. Nothing here is a standard value: steps lie where their lines are drawn
and balconies end where theirs are. A written size next to a name says which lines are meant.
"""

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize

from . import measure, safe, winding
from .model import DIMS, DOOR, PATTERN, WALL, WINDOW, Item
from .scale import parse_room_size

_OUTSIDE = re.compile(
    r"\b(balcon(y|ies)|bal|sit[- ]?outs?|deck|verand[a-z]*|otta|terrace|loggia)\b", re.I)
_VOID = re.compile(
    r"^\W*((open )?to (the )?below|(open )?void|cut[- ]?out|double[- ]height|below [a-z. ]{3,30}"
    r"|[a-z. ]{3,30} below|o\.?t\.?s\.?|open to (the )?sky)\W*$", re.I)
_NO_ROOM = re.compile(  # also the tags of doors and windows, and the arrows of stairs
    r"hand ?rail|railing|parapet|ledge|sun ?shade|\bhigh\b|\blvl\b|"
    r"^\W*([a-z]{0,2}[dwv]|op|up|dn|down)[- ]?\d*\W*$", re.I)
_THING = re.compile(  # what has its size written too, but is no room between walls
    r"man ?hole|louv|grill|\bsumps?\b|\btanks?\b|transformer|\bslope\b|hand ?rail|signage|"
    r"cut ?out|\blong\b|\bheight\b|\bhigh\b|\bgates?\b|\bcar ?park|parking bay", re.I)
_TINY = re.compile(r"^\W*\d+([.,]\d+)?\s*[xX×]\s*\d+([.,]\d+)?\W*$")
_NOT_VOID = re.compile(r"beam|slab|window|vent|duct|loft|tank|level|floor|step|see|note", re.I)
_LIFT = re.compile(r"^\W*(lift|elevator)\W*\d*\W*$", re.I)
_UP = re.compile(r"^\W*(up|sube|sobe|monte)\b(?!.*(slab|per))", re.I)
_DOWN = re.compile(r"^\W*(dn|down|baja|desce|descend)\b", re.I)
_STAIR = re.compile(r"\bstair|\bescaler|\bescada|\btreppe|\bescalier", re.I)
_RISERS = re.compile(r"\b(\d{1,2})\s*(?:nos?\.?\s*)?(?:r|risers?)\b", re.I)
_TAG = re.compile(r"^\W*[DW]\d*[-_ .]", re.I)  # D-TERRACE is the door to it

_NOT_ROOF = re.compile(
    r"margin|set ?back|plot|basement|sun ?shade|ch+aj+a|weather|beam|loft|parking|road", re.I)

TREAD = (0.20, 0.36)  # from line to line
WIDTH = (0.6, 3.5)
RISER = (0.12, 0.215)
STRIP = 0.26  # widest parapet beside an edge
SURE = 0.02  # a written size and the drawn lines differ less than this


@dataclass
class Flight:
    """Steps between two landings. Every line is one riser; ``lines`` go from end to end."""

    lines: list[tuple[tuple[float, float], tuple[float, float]]]
    known: bool = False  # a line runs up its middle
    head: int = 0  # an arrow points to its last line (1) or to its first (-1)
    treads: list[Polygon] | None = None  # the steps, where the lines turn

    @cached_property
    def area(self) -> Polygon:
        if self.treads:
            whole = safe.union_all(self.treads, grid_size=0.001)
            return max(shapely.get_parts(whole), key=lambda p: p.area)
        (a, b), (c, d) = self.lines[0], self.lines[-1]
        return Polygon([a, b, d, c])

    @property
    def width(self) -> float:
        return math.dist(*self.lines[0])

    @property
    def way(self) -> np.ndarray:
        way = np.mean(self.lines[-1], axis=0) - np.mean(self.lines[0], axis=0)
        return way / max(float(np.linalg.norm(way)), 1e-9)

    @property
    def leaves(self) -> np.ndarray:
        """The way people walk over its last line."""
        return self.way if not self.treads else Flight(self.lines[-2:]).way

    @property
    def enters(self) -> np.ndarray:
        return self.way if not self.treads else Flight(self.lines[:2]).way

    @property
    def tread(self) -> float:
        """From line to line, on the straight part if it has one."""
        middle = np.mean(self.lines, axis=1)
        if self.treads:
            return float(np.median(np.linalg.norm(np.diff(middle, axis=0), axis=1)))
        return float(np.linalg.norm(middle[-1] - middle[0])) / (len(self.lines) - 1)

    def steps(self) -> list[Polygon]:
        return self.treads or [Polygon([a, b, d, c])
                               for (a, b), (c, d) in zip(self.lines, self.lines[1:])]

    def turned(self) -> "Flight":
        return Flight(self.lines[::-1], self.known, -self.head,
                      self.treads and self.treads[::-1])

    def moved(self, dx: float, dy: float) -> "Flight":
        return Flight([tuple((x + dx, y + dy) for x, y in line) for line in self.lines],
                      self.known, self.head, winding.shift(self.treads, dx, dy))


@dataclass
class Stair:
    flights: list[Flight]  # from the bottom to the top
    landings: list[Polygon]  # one after every flight but the last
    goes: str  # "up" from this storey, "down" from it, or "" when the plan does not say
    guess: bool = False  # the plan does not say which end is the bottom
    written: int = 0  # number of risers written next to it

    @property
    def risers(self) -> int:
        return sum(len(f.lines) for f in self.flights)

    @cached_property
    def area(self):
        return safe.union_all([f.area for f in self.flights] + self.landings, grid_size=0.001)

    def moved(self, dx: float, dy: float) -> "Stair":
        return Stair([f.moved(dx, dy) for f in self.flights],
                     [affinity.translate(p, dx, dy) for p in self.landings],
                     self.goes, self.guess, self.written)


@dataclass
class Place:
    """A named part of the storey: outside, void or lift."""

    kind: str
    name: str
    shape: Polygon
    size: tuple[float, float] | None  # as written
    off: float | None = None  # largest difference from it
    inner: Polygon | None = None  # without the parapet or railing around it


@dataclass
class Found:
    stairs: list[Stair] = field(default_factory=list)
    places: list[Place] = field(default_factory=list)
    lines: list = field(default_factory=list)  # drawn outlines, for the railings
    warnings: list[str] = field(default_factory=list)
    sizes: list[dict] = field(default_factory=list)  # every written room size and what was made
    dashes: list = field(default_factory=list)  # dashed lines: outlines of what is above
    texts: list = field(default_factory=list)

    def move(self, dx: float, dy: float) -> None:
        self.stairs = [s.moved(dx, dy) for s in self.stairs]
        for place in self.places:
            place.shape = affinity.translate(place.shape, dx, dy)
            place.inner = place.inner and affinity.translate(place.inner, dx, dy)
        self.lines = [((a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy)) for a, b in self.lines]


# --------------------------------------------------------------------------- #
# Lines
# --------------------------------------------------------------------------- #


def _angle(a, b) -> float:
    """Direction from 0 to pi in steps of a hundredth, but exact for lines along x and y."""
    angle = math.atan2(b[1] - a[1], b[0] - a[0]) % math.pi
    if min(angle, math.pi - angle) < 0.004:
        return 0.0
    return math.pi / 2 if abs(angle - math.pi / 2) < 0.004 else round(angle, 2)


def _joined(segments: list, gap: float = 0.02) -> list:
    """Straight lines with the pieces of one line put together and copies removed."""
    rows = defaultdict(list)
    for (x0, y0), (x1, y1) in segments:
        angle = _angle((x0, y0), (x1, y1))
        c, s = math.cos(angle), math.sin(angle)
        t = sorted((x0 * c + y0 * s, x1 * c + y1 * s))
        rows[angle].append((((y0 + y1) * c - (x0 + x1) * s) / 2, *t))
    out = []
    for angle, row in rows.items():
        c, s = math.cos(angle), math.sin(angle)
        row.sort()
        start = 0
        for n in range(1, len(row) + 1):
            if n < len(row) and row[n][0] - row[start][0] <= 0.004:
                continue
            group = sorted(row[start:n], key=lambda r: r[1])
            start = n
            offset, low, high = group[0]
            for o, a, b in [*group[1:], (0.0, math.inf, math.inf)]:
                if a <= high + gap:
                    high = max(high, b)
                    continue
                out.append(((low * c - offset * s, low * s + offset * c),
                            (high * c - offset * s, high * s + offset * c)))
                offset, low, high = o, a, b
    return out


def _dashed(pieces: list) -> list:
    """Dashed lines that a file holds as many short lines: equal dashes with equal gaps."""
    rows = defaultdict(list)
    for a, b in pieces:
        if 0.03 <= math.dist(a, b) <= 1.2:
            angle = _angle(a, b)
            c, s = math.cos(angle), math.sin(angle)
            t = sorted((a[0] * c + a[1] * s, b[0] * c + b[1] * s))
            rows[angle].append((((a[1] + b[1]) * c - (a[0] + b[0]) * s) / 2, *t))
    out = []
    for angle, row in rows.items():
        c, s = math.cos(angle), math.sin(angle)
        row.sort()
        start = 0
        for n in range(1, len(row) + 1):
            if n < len(row) and row[n][0] - row[start][0] <= 0.004:
                continue
            group = np.array(sorted(row[start:n], key=lambda r: r[1]))
            start = n
            if len(group) < 5:
                continue
            gaps = group[1:, 1] - np.maximum.accumulate(group[:-1, 2])
            for run in np.split(np.arange(len(group)), np.flatnonzero(
                    (gaps > 0.6) | (gaps < 0.015)) + 1):
                if len(run) < 5:
                    continue
                dash, space = group[run, 2] - group[run, 1], gaps[run[:-1]]
                even = np.abs(dash - np.median(dash)) <= 0.15 * np.median(dash)
                same = np.abs(space - np.median(space)) <= 0.2 * np.median(space)
                # The first and last dash may be cut short.
                if (~even).sum() > 2 + 0.05 * len(run) or (~same).sum() > 1 + 0.05 * len(run) or (
                        np.median(space) > 2 * np.median(dash)):
                    continue
                o = float(np.median(group[run, 0]))
                low, high = float(group[run, 1].min()), float(group[run, 2].max())
                out.append(tuple((t * c - o * s, t * s + o * c) for t in (low, high)))
    return out


def _dashed_steps(pieces: list) -> list:
    """Steps drawn with three or more dashes each, many of them with the same two ends."""
    rows = defaultdict(list)
    for a, b in pieces:
        if 0.04 <= math.dist(a, b) <= 0.45:
            angle = _angle(a, b)
            c, s = math.cos(angle), math.sin(angle)
            rows[angle].append((((a[1] + b[1]) * c - (a[0] + b[0]) * s) / 2,
                                *sorted((a[0] * c + a[1] * s, b[0] * c + b[1] * s))))
    out = []
    for angle, row in rows.items():
        c, s = math.cos(angle), math.sin(angle)
        row.sort()
        start, found = 0, []
        for n in range(1, len(row) + 1):
            if n < len(row) and row[n][0] - row[start][0] <= 0.004:
                continue
            group = np.array(sorted(row[start:n], key=lambda r: r[1]))
            start = n
            gaps = group[1:, 1] - np.maximum.accumulate(group[:-1, 2])
            small = gaps[(gaps >= 0.02) & (gaps <= 0.3)]
            if len(small) < 2:
                continue
            most = 1.3 * float(np.median(small))  # the wall between two flights is wider
            for run in np.split(group, np.flatnonzero((gaps > most) | (gaps < 0.015)) + 1):
                low, high = float(run[:, 1].min()), float(run[:, 2].max())
                if len(run) >= 3 and WIDTH[0] <= high - low <= WIDTH[1]:
                    found.append((float(np.median(run[:, 0])), low, high))
        for o, low, high in found:
            if sum(abs(a - low) <= 0.05 and abs(b - high) <= 0.05 for _, a, b in found) >= 4:
                out.append(tuple((t * c - o * s, t * s + o * c) for t in (low, high)))
    return out


def overhang(dashes: list, slab, texts: list):
    """What a dashed outline around the top storey closes off: the roof beyond the walls."""
    if not dashes or slab.is_empty:
        return Polygon()
    lines = []
    for a, b in dashes:
        a, b = np.array(a), np.array(b)
        more = (b - a) / np.linalg.norm(b - a) * 0.12  # a corner can fall in a gap
        lines.append(LineString([a - more, b + more]))
    cells = polygonize(safe.union_all([*lines, slab.boundary], grid_size=0.0005))
    out = []
    for cell in cells:
        if cell.area < 1 or slab.contains(cell.representative_point()):
            continue
        beside = cell.boundary.intersection(slab.boundary.buffer(0.002)).length
        around = beside >= 0.6 * slab.boundary.length  # eaves on all sides
        if around:
            fits = shapely.hausdorff_distance(slab.convex_hull, cell.convex_hull) <= 1.6
        else:  # not the narrow shade over a window
            fits = beside >= 0.5 and cell.area >= 3 and not cell.buffer(-0.45).is_empty
        if fits and not any(_NOT_ROOF.search(text) and cell.contains(at) for text, at in texts):
            out.append(cell)
    return safe.union_all(out, grid_size=0.0005)


# --------------------------------------------------------------------------- #
# Stairs
# --------------------------------------------------------------------------- #


def _flights(lines: list, solid, short: list) -> list[Flight]:
    same = defaultdict(list)
    for a, b in lines:
        if math.dist(a, b) >= 0.5:
            same[_angle(a, b)].append((a, b))
    for angle in sorted(same):  # lines a hair apart may fall on both sides of a hundredth
        more = same.get(round(angle + 0.01, 2))
        if more and 0 < angle != math.pi / 2:
            same[angle + 0.005] = same[angle] + more
    rows = {}
    for angle, members in same.items():
        c, s = math.cos(angle), math.sin(angle)
        rows[angle] = [(((a[1] + b[1]) * c - (a[0] + b[0]) * s) / 2,
                        *sorted((a[0] * c + a[1] * s, b[0] * c + b[1] * s))) for a, b in members]
    found = []
    for angle, row in rows.items():
        data = np.array(sorted(row))
        ends = defaultdict(list)
        for n, (_, low, high) in enumerate(data):
            if WIDTH[0] <= high - low <= 2 * WIDTH[1]:  # one line may cross two flights
                for i in (0, 1):  # two grids, so that near values share a cell in one of them
                    ends[i, round(low / 0.05 + i / 2), round(high / 0.05 + i / 2)].append(n)
        c, s = math.cos(angle), math.sin(angle)
        for group in ends.values():
            if len(group) < 3:
                continue
            offsets = data[group, 0]
            low, high = np.median(data[group, 1]), np.median(data[group, 2])
            # A landing or floor edge that runs on past the steps is a riser too.
            wide = (data[:, 1] <= low + 0.03) & (data[:, 2] >= high - 0.03)
            all_offsets = np.unique(np.r_[offsets, data[wide, 0]].round(4))
            twin = wide & (data[:, 2] - data[:, 1] <= 2.6 * (high - low))
            both = np.unique(np.r_[offsets, data[twin, 0]].round(4))
            # Just twice as long and level at one side: the flight next to it has them too.
            at_side = (np.abs(data[:, 1] - low) <= 0.02) | (np.abs(data[:, 2] - high) <= 0.02)
            double = twin & at_side & (
                np.abs((data[:, 2] - data[:, 1]) / (high - low) - 2) <= 0.06)
            pair = np.unique(np.r_[offsets, data[double, 0]].round(4))
            used: set = set()
            for chain in _chains(offsets, all_offsets, both, pair):
                if used & set(chain):
                    continue
                used |= set(chain)
                found.append(Flight([((low * c - o * s, low * s + o * c),
                                      (high * c - o * s, high * s + o * c)) for o in chain]))
        found += [Flight([((a * c - o * s, a * s + o * c), (b * c - o * s, b * s + o * c))
                          for o, a, b in chain]) for chain in _skewed(data)]
    across = shapely.STRtree([LineString(line) for line in lines])
    found = [half for f in found
             for half in _halves(f, [lines[i] for i in across.query(f.area)], short)
             if half.width <= WIDTH[1]]
    found.sort(key=lambda f: (-len(f.lines), -f.width))
    out: list[Flight] = []
    for flight in found:
        area = flight.area
        if solid.intersection(area).area > 0.1 * area.area:
            flight = _before_wall(flight, solid)
        elif not flight.treads and len(flight.lines) > 4:
            steps = flight.steps()  # the far face of a wall at its end is no step
            inside = [solid.intersection(s).area > 0.6 * s.area for s in (steps[0], steps[-1])]
            if any(inside):
                flight = Flight(flight.lines[inside[0]:len(flight.lines) - inside[1]])
        area = flight.area
        if any(o.area.intersection(area).area > 0.2 * min(area.area, o.area.area) for o in out):
            continue
        if solid.intersection(area).area > 0.1 * area.area:
            continue
        near = [lines[i] for i in across.query(area)]
        level = sum(_angle(*line) == _angle(*flight.lines[0]) for line in near)
        if level > 3 * len(flight.lines) + 4:  # hatching: in so many lines any step fits
            continue
        crossing = _crossings(flight, near)
        # Handrails run close to the sides; more lines further in are tiles, not steps.
        inner = [at for at in crossing if 0.2 < at * flight.width < flight.width - 0.2]
        if len(inner) > 3 or _paved(flight, near):
            continue
        flight.known = any(0.25 <= at <= 0.75 for at in crossing)
        flight.head = _head(flight, near, short) if flight.known else 0
        out.append(flight)
    return out


def _before_wall(flight: Flight, solid) -> Flight:
    """The longest part of it that no wall crosses: the far face of a wall is not a step."""
    if flight.treads:
        return flight
    best, start = (0, 0), 0
    for n, step in enumerate([*flight.steps(), None]):
        if step is None or solid.intersection(step).area > 0.35 * step.area:
            best, start = max(best, (n - start, start)), n + 1
    count, start = best
    return Flight(flight.lines[start:start + count + 1]) if count >= 3 else flight


def _chains(own: np.ndarray, every: np.ndarray, both: np.ndarray,
            pair: np.ndarray) -> list[list[float]]:
    """Longest evenly spaced rows of lines, with one more line at either end if it fits.

    ``both`` are the lines that run on over a second flight beside this one, ``pair`` those of
    them that end exactly where that flight does.
    """
    own = np.unique(own.round(4))
    out = []
    for i, start in enumerate(own):
        for second in own[i + 1:]:
            step = second - start
            if step < TREAD[0]:
                continue
            if step > TREAD[1]:
                break
            chain = [float(start), float(second)]
            while True:
                mean = (chain[-1] - chain[0]) / (len(chain) - 1)
                near = own[np.abs(own - chain[-1] - mean) <= 0.012]
                if not len(near):
                    break
                chain.append(float(near[np.argmin(np.abs(near - chain[-1] - mean))]))
            if len(chain) >= 3:
                out.append((chain, mean))
    out.sort(key=lambda c: -len(c[0]))
    done = []
    for chain, mean in out[:40]:
        for end, sign in ((0, -1), (-1, 1)):  # past a line with other ends, to more of its own
            while len(chain) < 30:
                near, ahead = (_nearest(rest, chain[end] + n * sign * mean, 0.012 * n)
                               for rest, n in ((every, 1), (own, 2)))
                more = [near, ahead] if near is not None and ahead is not None else None
                if not more:
                    break
                chain = [*more[::-1], *chain] if sign < 0 else [*chain, *more]
                while (near := _nearest(own, chain[end] + sign * mean, 0.012)) is not None:
                    chain = [near, *chain] if sign < 0 else [*chain, near]
        # Four lines of its own are surely steps: then a few may run on over both flights.
        turns = [both] * 3 + [every] if len(chain) >= 5 else [pair] * 3 + [every]
        for rest, end, sign in [(r, *e) for r in turns for e in ((0, -1), (-1, 1))]:
            at = _nearest(rest, chain[end] + sign * mean, 0.012)
            if at is not None:
                chain = [at, *chain] if sign < 0 else [*chain, at]
        if 4 <= len(chain) <= 30:
            done.append(chain)
    return done


def _nearest(places: np.ndarray, at: float, reach: float) -> float | None:
    off = np.abs(places - at)
    n = int(np.argmin(off)) if len(off) else -1
    return float(places[n]) if n >= 0 and off[n] <= reach else None


def _skewed(data: np.ndarray) -> list[list[tuple[float, float, float]]]:
    """Steps whose ends shift by the same bit from line to line, along a slanting wall."""
    rows = data[(data[:, 2] - data[:, 1] >= WIDTH[0]) & (data[:, 2] - data[:, 1] <= WIDTH[1])]
    out, used = [], np.zeros(len(rows), dtype=bool)
    for i, start in enumerate(rows):
        for j in range(i + 1, len(rows)):
            shift = rows[j] - start
            if shift[0] > TREAD[1]:
                break
            slant = np.abs(shift[1:])
            if shift[0] < TREAD[0] or slant.min() < 0.01 or slant.max() > 0.15:
                continue
            chain, at = [i, j], rows[j]
            while True:
                near = np.flatnonzero(np.abs(rows - at - shift).max(axis=1) <= 0.015)
                if not len(near):
                    break
                chain.append(int(near[0]))
                at = rows[near[0]]
            if len(chain) >= 5 and not used[chain].any():
                used[chain] = True
                out.append([tuple(rows[n].tolist()) for n in chain])
    return out


def _crossings(flight: Flight, near: list) -> list[float]:
    """Where lines run up the flight over most of its length: 0 and 1 are its sides."""
    way = flight.way
    a, b = np.array(flight.lines[0])
    side = (b - a) / np.linalg.norm(b - a)
    run = float((np.mean(flight.lines[-1], axis=0) - np.mean(flight.lines[0], axis=0)) @ way)
    out: list[float] = []
    for p, q in near:
        p, q = np.array(p) - a, np.array(q) - a
        along = sorted((float(p @ way), float(q @ way)))
        at = (float(p @ side), float(q @ side))
        if abs(at[0] - at[1]) > 0.05 * max(along[1] - along[0], 0.01):
            continue
        place = sum(at) / 2 / flight.width
        shared = min(along[1], run) - max(along[0], 0)
        if shared >= 0.6 * run and 0.06 < place < 0.94 and all(abs(place - o) > 0.02 for o in out):
            out.append(place)
    return out


def _halves(flight: Flight, near: list, short: list) -> list[Flight]:
    """Two flights side by side whose steps are drawn as one.

    A handrail runs between them, each half has an arrow of its own, or one line parts them and
    the only arrow is on one half.
    """
    if flight.width < 1.6:
        return [flight]
    middle = [at for at in _crossings(flight, near) if 0.35 < at < 0.65]
    if len(middle) == 1 and 0.47 < middle[0] < 0.53:
        sides = [side for side, _ in _arrows(flight, near, short)]
        if sides and (max(sides) < 0.4 or min(sides) > 0.6):
            middle *= 2
    if len(middle) < 2 or (max(middle) - min(middle)) * flight.width > 0.45:
        sides = [side for side, _ in _arrows(flight, near, short)]
        if not any(s < 0.45 for s in sides) or not any(s > 0.55 for s in sides):
            return [flight]
        middle = [0.5, 0.5]
    out = []
    for low, high in ((0, min(middle)), (max(middle), 1)):
        lines = []
        for a, b in flight.lines:
            a, way = np.array(a), np.array(b) - a
            lines.append((tuple((a + low * way).tolist()), tuple((a + high * way).tolist())))
        out.append(Flight(lines))
    return out


def _arrows(flight: Flight, near: list, short: list) -> list[tuple[float, int]]:
    """(place across the flight, which way it points) of every arrow on it."""
    a, b = np.array(flight.lines[0])
    side = (b - a) / flight.width
    out = []
    for p, q in near:
        if head := _head(flight, [(p, q)], short):
            out.append((float((np.add(p, q) / 2 - a) @ side) / flight.width, head))
    return out


def _head(flight: Flight, near: list, short: list) -> int:
    """Which way the arrow on a flight points."""
    way = flight.way
    best = [0, 0]
    for a, b in near:
        long = math.dist(a, b)
        if abs(float((np.array(b) - a) @ way)) < 0.99 * long or long < 0.6:
            continue
        for end in (a, b):
            ahead = float((np.array(end) - np.add(a, b) / 2) @ way) > 0
            barbs = 0
            for p, q in short:
                if min(math.dist(p, end), math.dist(q, end)) <= 0.08:
                    lean = abs(float((np.array(q) - p) @ way)) / math.dist(p, q)
                    barbs += 0.5 <= lean <= 0.998
            best[ahead] = max(best[ahead], barbs)
    return 1 if best[1] >= 2 > best[0] else -1 if best[0] >= 2 > best[1] else 0


def _paved(flight: Flight, near: list) -> bool:
    """Paving has joints across its rows, steps have at most a line or two up the middle."""
    inside, way = flight.area.buffer(-0.15), flight.way
    if inside.is_empty:
        return False
    joints = sum(
        LineString((p, q)).intersection(inside).length for p, q in near
        if abs(float((np.array(q) - p) @ way)) > 0.95 * math.dist(p, q)
    )
    return joints > 3.5 * inside.area / (flight.width - 0.3)


def _gap(a, b) -> float:
    return LineString(a).distance(LineString(b))


def _landing(a: Flight, b: Flight, solid) -> Polygon | None:
    """The floor between the end of one flight and the start of the next."""
    angle = math.degrees(math.atan2(a.leaves[1], a.leaves[0]))
    pivot = a.lines[-1][0]
    points = affinity.rotate(shapely.MultiPoint([*a.lines[-1], *b.lines[0]]), -angle, origin=pivot)
    x0, y0, x1, y1 = points.bounds
    if float(a.leaves @ b.enters) < -0.9:  # back beside itself: the landing reaches to the wall
        ahead = box(x1 + 0.01, y0 + 0.05, x1 + 2.5, y1 - 0.05)
        hit = affinity.rotate(solid, -angle, origin=pivot).intersection(ahead)
        x1 = hit.bounds[0] if not hit.is_empty and hit.bounds[0] - x1 >= 0.5 else x1 + a.width
    shape = affinity.rotate(box(x0, y0, x1, y1), angle, origin=pivot)
    if shape.area < 0.2 or solid.intersection(shape).area > 0.15 * shape.area:
        return None
    # People step from one flight over it to the other, not through a wall.
    ends = [LineString(a.lines[-1]).buffer(0.05), LineString(b.lines[0]).buffer(0.05)]
    parts = [p for p in shapely.get_parts(shape.difference(solid)) if isinstance(p, Polygon)
             and all(p.intersection(e).area >= 0.4 * e.intersection(shape).area > 0 for e in ends)]
    return max(parts, key=lambda p: p.area) if parts else None


def _bridged(a: Flight, b: Flight, near: list) -> Flight | None:
    """One flight of two that a break line cuts apart, with the steps between them.

    What is left of those steps is still drawn, in the same places as whole ones would be.
    """
    if a.treads or b.treads or float(a.way @ b.way) < 0.999:
        return None
    first = b.lines[0] if math.dist(b.lines[0][0], a.lines[-1][0]) < math.dist(
        b.lines[0][1], a.lines[-1][0]) else b.lines[0][::-1]
    gap = np.subtract(first, a.lines[-1])
    count = round(float(gap[0] @ a.way) / a.tread)
    if not 2 <= count <= 6 or abs(a.tread - b.tread) > 0.012 or max(
            np.linalg.norm(g - a.way * a.tread * count) for g in gap) > 0.05:
        return None
    made = []
    for n in range(1, count):
        line = np.add(a.lines[-1], gap * n / count)
        band = LineString(line).buffer(0.012)
        drawn = sum(LineString(s).intersection(band).length for s in near)
        if drawn < 0.12 * a.width:
            return None
        made.append(tuple(map(tuple, line.tolist())))
    rest = b.lines if first == b.lines[0] else [line[::-1] for line in b.lines]
    return Flight([*a.lines, *made, *rest], a.known or b.known, a.head or b.head)


def _wound(a: Flight, b: Flight | None, near: list, solid) -> Flight | None:
    """One flight of ``a``, the winders after it and ``b``."""
    if not (made := winding.turn(a, b, near, solid)):
        return None
    lines, treads, side = made
    if b is None:
        out = lines[-1][1 - side], lines[-1][side]
        way = (np.array(a.lines[-1][side]) - a.lines[-1][1 - side]) / a.width
        rest = winding.after(lines[-1], way, a.tread, near)
        if math.dist(*out) > 1.3 * a.width:
            rest = []
        lines, more = lines + rest, Flight([lines[-1], *rest]).steps() if rest else []
    else:
        # The same side of every line lies at the inner corner.
        ends = [math.dist(e, a.lines[-1][side]) for e in b.lines[0]]
        flip = (ends[1] < ends[0]) != (side == 1)
        rest = [line[::-1] for line in b.lines] if flip else b.lines
        lines, more = lines + rest, b.steps()
    return Flight([*a.lines, *lines], a.known, a.head or (b.head if b else 0),
                  [*a.steps(), *treads, *more])


def _climb(start: Flight, flights: list[Flight], solid, lines: list = (), tree=None,
           ) -> tuple[list[Flight], list[Polygon]]:
    """Follow a stair from its first flight on, over its landings and winders."""
    def near_end(flight: Flight) -> list:
        spot = LineString(flight.lines[-1]).buffer(2 * flight.width)
        return [lines[i] for i in np.sort(tree.query(spot, predicate="intersects"))]

    def ended(way: list, landings: list) -> tuple[list[Flight], list[Polygon]]:
        if tree is not None:
            taken = shapely.union_all([f.area for f in [*way, *flights]]).buffer(-0.05)

            def wind(flight: Flight) -> Flight:
                if flight.treads and abs(float(flight.leaves @ Flight(
                        flight.lines[-3:-1]).way)) < 0.99:
                    return flight  # it ends in winders already
                made = _wound(flight, None, near_end(flight), solid)
                fresh = made and safe.union_all(made.treads[len(flight.steps()):], 0.001)
                return made if made and fresh.intersection(
                    taken).area < 0.1 * fresh.area else flight

            way = [*way[:-1], wind(way[-1])]
            way = [wind(way[0].turned()).turned(), *way[1:]]
        return way, landings

    way, landings, left = [start], [], [
        f for f in flights if not f.area.equals(start.area)]
    while left:
        end = way[-1].lines[-1]
        near = min(((_gap(end, g.lines[0]), n, g) for n, f in enumerate(left)
                    for g in (f, f.turned())), key=lambda item: item[0])
        gap, n, following = near
        if gap > 1.5 or abs(following.width - way[-1].width) > 0.35 * way[-1].width:
            break
        if tree is not None and (one := _bridged(way[-1], following, near_end(way[-1]))
                                 or _wound(way[-1], following, near_end(way[-1]), solid)):
            way[-1] = one
            del left[n]
            continue
        landing = _landing(way[-1], following, solid)
        if landing is None:
            break
        landings.append(landing)
        way.append(following)
        del left[n]
    return ended(way, landings)


def _stairs(lines: list, solid, words: list, short: list) -> tuple[list[Stair], list[str]]:
    # A stair farther off is on the next plan of the sheet.
    around = solid.envelope.buffer(1.5)
    flights = [f for f in _flights(lines, solid, short) if around.intersects(f.area)]
    round_ = [Flight(rows, treads=steps) for rows, steps in winding.spirals(lines, solid)]
    round_ = [f for f in round_ if around.intersects(f.area)]
    flights = [f for f in flights if not any(
        r.area.intersection(f.area).area > 0.3 * f.area.area for r in round_)]
    tree = shapely.STRtree([LineString(line) for line in lines])
    out: list[Stair] = []

    def add(flight: Flight, goes: str, top: bool, guess: bool = False) -> None:
        """A stair from its first flight on, or with ``top`` from its last flight back."""
        way, landings = ([flight], []) if any(flight.area.equals(r.area) for r in round_) else (
            _climb(flight, flights, solid, lines, tree))
        if top:
            way, landings = [f.turned() for f in way[::-1]], landings[::-1]
        stair = Stair(way, landings, goes, guess)
        if not any(o.goes in (goes, "") and o.area.intersection(stair.area).area
                   > 0.5 * stair.area.area for o in out):
            out.append(stair)

    ends = [(f, LineString(f.lines[0])) for flight in [*flights, *round_]
            for f in (flight, flight.turned())]
    for flight in flights:  # winders before a flight: the word stands at the first of them
        for f in (flight, flight.turned()):
            start = _climb(f, flights, solid, lines, tree)[0][0]
            if start.treads and math.dist(start.lines[0][0], f.lines[0][0]) > 0.1:
                ends.append((f, LineString(start.lines[0])))
    for text, at in words:
        goes = "up" if _UP.match(text) else "down" if _DOWN.match(text) else ""
        if goes and ends:  # the word stands at the first step, before it or on it
            flight, first = min(ends, key=lambda e: e[1].distance(at))
            if first.distance(at) <= 1.3:
                add(flight, goes, goes == "down")

    def free(flight: Flight) -> bool:
        return not any(o.area.intersection(flight.area).area > 0.3 * flight.area.area for o in out)

    for flight in flights:  # without a word an arrow points up
        if flight.head and len(flight.lines) >= 5 and free(flight):
            add(flight if flight.head < 0 else flight.turned(), "", True)
    for text, at in words:
        near = _STAIR.search(text) and [
            f for f in [*flights, *round_] if f.area.distance(at) <= 1.2 and free(f)]
        if near:
            flight = min(near, key=lambda f: f.area.distance(at))
            # People reach the first step from the open side.
            first = max((flight, flight.turned()),
                        key=lambda f: solid.distance(LineString(f.lines[0])))
            add(first, "", False, True)
    for flight in sorted(flights, key=lambda f: -solid.distance(LineString(f.lines[0]))):
        # No word and no arrow: two or more flights joined by landings, with the steps of one
        # storey, are still a stair. A shelf or a row of boards has no landing.
        if not 0.75 <= flight.width <= 2.2 or not free(flight):
            continue
        ways = [(_climb(f, [o for o in flights if free(o)], solid, lines, tree)[0], f)
                for f in (flight, flight.turned())]
        way, first = max(ways, key=lambda w: sum(len(f.lines) for f in w[0]))
        treads = [f.tread for f in way]
        widths = [f.width for f in way]
        winds = any(f.treads for f in way)  # nothing else is drawn like winders
        count = sum(len(f.lines) for f in way)
        if (1 if winds else 2) <= len(way) <= 4 and (11 if winds else 14) <= count <= 24 and (
                max(treads) - min(treads) <= 0.018 and max(widths) <= 1.1 * min(widths)
                and all(solid.envelope.buffer(0.5).contains(f.area) for f in way)):
            add(first, "", False, True)
    for text, at in words:
        if count := _RISERS.search(text):
            near = min(out, key=lambda s: s.area.distance(at), default=None)
            if near and near.area.distance(at) <= 1.2:
                near.written = int(count[1])
    warnings = []
    if not out and any(_STAIR.search(text) for text, _ in words):
        warnings.append("A stair is marked here, but its steps could not be read, so it is not "
                        "in the 3D.")
    elif any(f.known and len(f.lines) >= 7 and free(f) for f in flights):
        warnings.append("Something here is drawn like a stair, but no UP, DN, STAIR or arrow says "
                        "so. It is not in the 3D.")
    return out, warnings


# --------------------------------------------------------------------------- #
# Named places
# --------------------------------------------------------------------------- #


class _Faces:
    """Lines along x and y, to find the box that a written size describes."""

    def __init__(self, lines: list, solid):
        self.solid = solid
        shapely.prepare(solid)
        rows: tuple[dict, dict] = (defaultdict(list), defaultdict(list))
        for a, b in lines:
            long = math.dist(a, b)
            for axis in (0, 1):
                if abs(a[axis] - b[axis]) <= 0.003 * long and long >= 0.1:
                    ends = sorted((a[1 - axis], b[1 - axis]))
                    rows[axis][round((a[axis] + b[axis]) / 2, 3)].append(ends)
        self.at, self.spans = [], []
        for row in rows:
            places, spans = [], []
            for value in sorted(row):
                if places and value - places[-1] <= 0.004:
                    spans[-1] += row[value]
                else:
                    places.append(value)
                    spans.append(list(row[value]))
            self.at.append(np.array(places))
            self.spans.append(spans)

    def cover(self, axis: int, n: int, low: float, high: float) -> float:
        """Share of the stretch from low to high that is drawn."""
        done, total = low, 0.0
        for a, b in sorted(self.spans[axis][n]):
            a, b = max(a, done), min(b, high)
            if b > a:
                total, done = total + b - a, b
        return total / (high - low)

    def _pairs(self, axis: int, at: float, size: float, other: float, mid: float) -> list:
        places = self.at[axis]
        out = []
        for i in np.flatnonzero((places > at - size) & (places < at)):
            for j in np.flatnonzero(np.abs(places - places[i] - size) <= SURE):
                drawn = min(self.cover(axis, n, mid - other, mid + other) for n in (i, j))
                if places[j] > at and drawn >= 0.12:
                    out.append((drawn, int(i), int(j)))
        # Boards and tiles give many pairs of the right size; the outline is drawn longest.
        return [pair[1:] for pair in sorted(out, reverse=True)[:150]]

    def find(self, at: Point, size: tuple[float, float]) -> tuple[Polygon, float] | None:
        """The box of this size around a point whose sides are drawn best, and its error."""
        best = None
        for wide, high in {size, size[::-1]}:
            xs = self._pairs(0, at.x, wide, high, at.y)
            ys = self._pairs(1, at.y, high, wide, at.x) if xs else []
            for (i, j) in xs:
                x0, x1 = self.at[0][i], self.at[0][j]
                for (m, n) in ys:
                    y0, y1 = self.at[1][m], self.at[1][n]
                    cover = [self.cover(0, i, y0, y1), self.cover(0, j, y0, y1),
                             self.cover(1, m, x0, x1), self.cover(1, n, x0, x1)]
                    if sum(cover) < 2.6 or min(cover) < 0.2:
                        continue
                    off = max(abs(x1 - x0 - wide), abs(y1 - y0 - high))
                    score = sum(cover) - 10 * off
                    if best is None or score > best[0]:
                        inner = [box(x0, y0, x0 + 0.08, y1), box(x1 - 0.08, y0, x1, y1),
                                 box(x0, y0, x1, y0 + 0.08), box(x0, y1 - 0.08, x1, y1)]
                        # Measured from the face of a wall, never through the wall itself.
                        if any(self.solid.intersection(s).area > 0.5 * s.area for s in inner):
                            continue
                        best = (score, box(x0, y0, x1, y1), off)
        return best and best[1:]


class _Closed:
    """Rooms with walls and doors all round, also those that are no plain rectangle.

    ``more`` are outlines of balconies and the like, which have no walls.
    """

    def __init__(self, solid, more: list = ()):
        free = solid.envelope.difference(solid)
        self.rooms = [p for p in [*shapely.get_parts(free), *more] if isinstance(p, Polygon)]
        self.tree = shapely.STRtree(self.rooms)

    def find(self, at: Point, size: tuple[float, float]) -> tuple[Polygon, float] | None:
        """The room around a point, if from end to end it is as long and wide as written."""
        for n in self.tree.query(at, predicate="within"):
            room = self.rooms[n]
            x0, y0, x1, y1 = room.bounds
            turned = np.array(room.minimum_rotated_rectangle.exterior.coords)
            whole = [(x1 - x0, y1 - y0), tuple(np.hypot(*np.diff(turned, axis=0)[:2].T))]
            if 0.6 * room.envelope.area < room.area and room.area > 0.98 * room.convex_hull.area:
                # Between slanting walls the width in the middle is written.
                whole += [side for a, b in whole
                          for side in ((a, room.area / a), (room.area / b, b))]
            for sides in whole:
                off = max(abs(a - b) for a, b in zip(sorted(sides), sorted(size)))
                if off <= SURE:
                    return room, float(off)
        return None


def named_sizes(texts: list) -> list[tuple[Point, tuple[float, float], str, Point | None]]:
    """Every written size in metres with the name it belongs to: where, size, name, where.

    A name that stands closer to a size of its own, as that of a small shaft in a balcony, is not
    the name of the next size. What a railing or ledge is called is no name of a room.
    """
    sized, names, out = [], [], []
    for text, at in texts:
        tail = re.search(r"\d.*$", text)
        size = parse_room_size(tail[0]) if tail and len(text) <= 60 else None
        word = re.search(r"[^\W\d_]{2}", text) and not _NO_ROOM.search(text)
        if size:
            sized.append((at, (size[0] / 1000, size[1] / 1000), text if word else ""))
        elif _TINY.match(text):  # too small for a room, but some name belongs to it
            sized.append((at, None, ""))
        elif word and len(text) <= 40:
            names.append((text, at))
    if not sized:
        return out
    spots, own = shapely.STRtree([s[0] for s in sized]), defaultdict(list)
    for (_, at), n in zip(names, spots.nearest([at for _, at in names]) if names else []):
        own[int(n)].append(at)
    tree = shapely.STRtree([at for _, at in names]) if names else None
    for n, (at, size, name) in enumerate(sized):
        if size is None:
            continue
        spot = at if name else None
        if not name and tree is not None:
            near = [names[i] for i in np.sort(tree.query(at.buffer(1.8)))]
            mine = [(t, p) for t, p in near if any(p is o for o in own[n])]
            if mine or near:
                name, spot = min(mine or near, key=lambda t: t[1].distance(at))
        out.append((at, size, name, spot))
    return out


def _name_of(at: Point, texts: list) -> Point | None:
    """Where the name stands that a written size belongs to, when it is a text of its own."""
    near = [(spot.distance(at), text, spot) for text, spot in texts
            if spot.distance(at) <= 1.0 and re.search(r"[^\W\d_]{2}", text)]
    if not near:
        return None
    _, text, spot = min(near, key=lambda n: n[0])
    tail = re.search(r"\d.*$", text)
    return None if tail and parse_room_size(tail[0]) else spot


def _turn(points, angle: float) -> np.ndarray:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return np.asarray(points, dtype=float) @ np.array([[c, s], [-s, c]])


def _slants(edges: list) -> list[float]:
    """Directions other than along x and y in which a good part of the walls runs."""
    lengths: dict[float, float] = defaultdict(float)
    for a, b in edges:
        if (long := math.dist(a, b)) >= 0.5:
            lengths[round(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 90, 1)] += long
    whole, out = sum(lengths.values()), []
    for angle in sorted(lengths, key=lengths.get, reverse=True)[:12]:
        if lengths[angle] < 0.02 * whole or len(out) == 4:
            break
        if min(angle, 90 - angle) > 0.2 and all(abs(angle - o) > 0.2 for o in out):
            out.append(angle)
    return out


def _part(shape, solid, at: Point) -> Polygon | None:
    parts = [p for p in shapely.get_parts(safe.difference(shape, solid, 0.0005))
             if isinstance(p, Polygon) and p.area > 0.2]
    return min(parts, key=lambda p: p.distance(at)) if parts else None


def _widened(shape: Polygon, faces: _Faces, solid) -> Polygon:
    """Take in the parapet or railing drawn just outside, as wide as it is drawn."""
    x0, y0, x1, y1 = shape.bounds
    sides = [x0, y0, x1, y1]
    for n, (axis, sign, low, high) in enumerate(
            ((0, -1, y0, y1), (1, -1, x0, x1), (0, 1, y0, y1), (1, 1, x0, x1))):
        for i in np.flatnonzero(np.abs(faces.at[axis] - sides[n]) <= STRIP):
            value = float(faces.at[axis][i])
            if (value - sides[n]) * sign > 0.02 and faces.cover(axis, i, low, high) >= 0.8:
                strip = box(*((min(value, sides[n]), low, max(value, sides[n]), high) if axis == 0
                              else (low, min(value, sides[n]), high, max(value, sides[n]))))
                if solid.intersection(strip).area <= 0.2 * strip.area:
                    sides[n] = value
    if sides == [x0, y0, x1, y1]:
        return shape
    grown = safe.difference(safe.union_all([shape, *(
        s for s in shapely.get_parts(box(*sides).difference(box(x0, y0, x1, y1)))
    )], grid_size=0.0005), solid, grid_size=0.0005)
    parts = [p for p in shapely.get_parts(grown) if isinstance(p, Polygon)]
    return max(parts, key=lambda p: p.area)


def _cell(at: Point, lines: shapely.STRtree, boundary) -> Polygon | None:
    """The closed outline around a name that has no size."""
    near = at.buffer(12).envelope
    edges = lines.geometries.take(np.sort(lines.query(near, predicate="intersects")))
    linework = safe.union_all([*edges, boundary.intersection(near)], grid_size=0.001)
    around = [p for p in polygonize(linework) if p.contains(at)]
    if not around:
        return None
    cell = Polygon(min(around, key=lambda p: p.area).exterior)
    return cell if 0.8 <= cell.area <= 150 else None


def _places(texts: list, lines: list, outline: list, solid) -> tuple[list[Place], list, list]:
    sizes = []
    for text, at in texts:
        tail = re.search(r"\d.*$", text)
        if tail and (size := parse_room_size(tail[0])):
            sizes.append((text, at, (size[0] / 1000, size[1] / 1000)))
    faces = _Faces([*lines, *_edges(solid)], solid)
    long = shapely.STRtree([LineString(line) for line in outline if math.dist(*line) >= 0.3])
    boundary = solid.boundary
    places, warnings = [], []
    for text, at in texts:
        name = " ".join(re.sub(r"\d.*$", "", text).split()).strip(" -:")
        kind = ("lift" if _LIFT.match(text) else "outside" if _OUTSIDE.search(name) and
                len(name) <= 40 else "void" if _VOID.match(name) and not _NOT_VOID.search(name)
                else "")
        if not kind or _TAG.match(text) or re.search(r"\bplan\b", text, re.I):
            continue
        found = None
        for _, spot, size in sorted(sizes, key=lambda s: s[1].distance(at))[:3]:
            if abs(spot.x - at.x) > 1.5 or abs(spot.y - at.y) > 1.0:
                continue
            if hit := faces.find(at, size) or faces.find(spot, size):
                shape = _part(hit[0], solid, at)
                if shape is not None:
                    found = Place(kind, name.capitalize(), shape, size, hit[1])
                    break
        if found is None and (cell := _cell(at, long, boundary)) is not None:
            shape = _part(cell, solid, at)
            if shape is not None:
                found = Place(kind, name.capitalize(), shape, None)
        if found is None:
            if kind != "lift":
                warnings.append(f"{name.capitalize()}: its outline could not be read, so it is "
                                "not in the 3D.")
            continue
        found.inner = found.shape
        if kind == "outside" and re.search(r"balcon|\bbal\b|terrace|loggia", name, re.I):
            found.shape = _widened(found.shape, faces, solid)
        if not any(p.kind == kind and p.shape.intersection(found.shape).area
                   > 0.5 * min(p.shape.area, found.shape.area) for p in places):
            places.append(found)
    return places, warnings, sizes


def _edges(shape) -> list:
    out = []
    for polygon in shapely.get_parts(shape):
        if isinstance(polygon, Polygon):
            for ring in (polygon.exterior, *polygon.interiors):
                points = list(ring.coords)
                out += list(zip(points, points[1:]))
    return out


def find(items: list[Item], origin, k: float, walls, openings) -> Found:
    """``origin`` and ``k`` turn the drawing's units into metres: (x - origin) / k."""
    solid = safe.union_all([walls, *openings], grid_size=0.0005)
    reach = solid.envelope.buffer(4)
    x0, y0, x1, y1 = solid.envelope.buffer(12).bounds  # a terrace can reach far out

    def real(p):
        return (p[0] - origin[0]) / k, (p[1] - origin[1]) / k

    texts, drawn, outline, short, dashes, loose = [], [], [], [], [], []
    for item in items:
        if item.kind == "text":
            at = Point(real(item.text_center()))
            if item.text.strip() and reach.contains(at):
                texts.append((item.text.strip(), at))
        elif item.kind == "poly" and not item.outline and item.layer != DIMS:
            for a, b in item.segments():
                a, b = real(a), real(b)
                if (math.dist(a, b) >= 0.04 and max(a[0], b[0]) >= x0 and min(a[0], b[0]) <= x1
                        and max(a[1], b[1]) >= y0 and min(a[1], b[1]) <= y1):
                    drawn.append((a, b))
                    if math.dist(a, b) <= 0.7:
                        short.append((a, b))
                    if item.layer != PATTERN and not item.dashed:
                        outline.append((a, b))
                        if item.layer not in (WALL, DOOR, WINDOW):
                            loose.append((a, b))
                    if item.dashed and item.layer != PATTERN:
                        dashes.append((a, b))
    lines = [line for line in _joined(drawn) if math.dist(*line) >= 0.15]
    outline = [line for line in _joined(outline) if math.dist(*line) >= 0.15]
    stairs, stair_notes = _stairs(lines, walls, texts, short)
    if not stairs and (steps := _dashed_steps(short)):
        stairs, stair_notes = _stairs([*lines, *steps], walls, texts, short)
        if not stairs and not stair_notes and any(
                len(f.lines) >= 5 and walls.envelope.contains(f.area.centroid)
                for f in _flights(steps, walls, short)):
            stair_notes = ["Dashed steps are drawn here, but not a whole stair, so it is not "
                           "in the 3D."]
    places, notes, sizes = _places(texts, lines, outline, solid)
    found = Found(stairs, places, outline, [*stair_notes, *notes], texts=texts,
                  dashes=[*_joined(dashes), *_dashed(loose)])
    # Does the model itself have every size that is written on the plan?
    edges = [*_edges(solid), *(
        e for p in places for shape in (p.shape, p.inner) for e in _edges(shape))]
    made = _Faces(edges, solid)
    turned = [] if all(made.find(at, size) for _, at, size in sizes) else [
        (angle, _Faces([tuple(map(tuple, _turn(e, -angle))) for e in edges],
                       affinity.rotate(solid, -angle, origin=(0, 0))))
        for angle in _slants(edges)]
    closed = free = None
    things = {(at.x, at.y) for at, _, name, _ in named_sizes(texts) if _THING.search(name)}
    for text, at, size in sizes:
        if (at.x, at.y) in things or _THING.search(text):
            continue
        if solid.envelope.buffer(3).contains(at):
            hit = made.find(at, size)
            for angle, faces in turned if hit is None else ():  # a wing that stands at an angle
                if hit := faces.find(Point(_turn([at.coords[0]], -angle)[0]), size):
                    break
            if hit is None and (name := _name_of(at, texts)) is not None:
                hit = made.find(name, size)  # the size of a narrow shaft stands beside it
            if hit is None:
                closed = closed or _Closed(solid, [p.inner for p in places])
                hit = closed.find(at, size)
            if hit is None:
                free = free or measure.Free(edges, outline)
                sure = measure.tolerance(re.search(r"\d.*$", text)[0])
                off = free.fits(at.coords[0], size, sure)
                if off is None and name is not None:
                    off = free.fits(name.coords[0], size, sure)
                hit = off is not None and (None, off)
            found.sizes.append({"text": text, "off_mm": round(hit[1] * 1000) if hit else None,
                                "at": at})
    return found
