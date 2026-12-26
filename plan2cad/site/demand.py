"""Parking that several uses need together, hour by hour.

Rates: URDPFI Guidelines 2014, tables 8.11 and 8.12 (after the Delhi plan of 2021), in equivalent
car spaces (ECS) for 100 sq m of floor. Space for one: table 8.13. A vehicle in ECS: IRC:SP:12-2015,
table 6.2, which also names shared parking (6.8) for uses with different busy hours.

No Indian table of the hours is known to us, so none is built in. The hours are typed, from a count
on the place. An hour that nobody typed counts as full, so a gap never makes the result too small.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..model import DrawingError

if TYPE_CHECKING:
    from .drawing import Drawing

RATES = {"homes": 2.0, "shops": 3.0, "commercial": 3.0, "factory": 2.0, "government": 1.8,
         "public": 2.0, "hospital": 2.0, "mixed": 2.0, "metro": 2.0, "amusement park": 3.0,
         "hotel": 3.0, "community hall": 3.0, "club": 2.0, "auditorium": 2.0, "court": 1.8}
SPACES = {"open": ("Open ground", 23), "ground": ("Ground floor, covered", 28),
          "basement": ("Basement", 32), "ramps": ("Many levels with ramps", 30),
          "lifts": ("Many levels with lifts", 16)}
BIKE = 0.25  # ECS of a two-wheeler
COLORS = ("#1b5e8c", "#c8752d", "#4d7f52", "#8a5a9c", "#b8a03a", "#5d6b75", "#a8433f", "#3f8f8f")


@dataclass(frozen=True)
class Use:
    name: str
    floor: float  # sq m
    rate: float  # ECS for 100 sq m

    @property
    def spaces(self) -> float:
        return self.floor * self.rate / 100


@dataclass(frozen=True)
class Hours:
    """From an hour to another, the part of its spaces that a use fills. 22 to 6 goes over night."""

    use: str
    start: float
    end: float
    part: float  # %


@dataclass(frozen=True)
class Day:
    name: str
    parts: dict[str, list[float]]  # 24 values from 0 to 1 for each use
    guessed: dict[str, int]  # hours that were not typed
    total: list[float]  # ECS

    @property
    def peak(self) -> tuple[int, float]:
        n = max(range(24), key=lambda h: (round(self.total[h], 9), -h))
        return n, self.total[n]


@dataclass(frozen=True)
class Result:
    uses: list[Use]
    days: list[Day]
    apart: float  # ECS when each use has its own
    shared: float  # ECS in the busiest hour of all days
    needed: int  # spaces, with those kept free
    cars: int
    bikes: int
    land: float  # sq m
    where: str
    free: float
    there: int | None
    notes: list[str] = field(default_factory=list)


def rate(name: str) -> float:
    """The rate of the guideline for a use named in plain words."""
    got = RATES.get(" ".join(name.lower().split()))
    if got is None:
        raise DrawingError(f"There is no rate for “{name}”. Type one as a third value, or use one "
                           f"of these names: {', '.join(RATES)}.")
    return got


def _day(name: str, uses: Sequence[Use], hours: Sequence[Hours]) -> Day:
    known = {u.name.lower(): u.name for u in uses}
    parts: dict[str, list[float | None]] = {u.name: [None] * 24 for u in uses}
    for h in hours:
        use = known.get(" ".join(h.use.lower().split()))
        if use is None:
            raise DrawingError(f"“{h.use}” has hours, but it is not among the uses.")
        for v in (h.start, h.end):
            if v != int(v) or not 0 <= v <= 24:
                raise DrawingError(f"{h.use}: type whole hours from 0 to 24.")
        if h.start == h.end or h.start == 24:
            raise DrawingError(f"{h.use}: the hours must start and end at different times.")
        if not math.isfinite(h.part) or not 0 <= h.part <= 100:
            raise DrawingError(f"{h.use}: the part must be from 0 to 100%.")
        n, end = int(h.start), int(h.end) % 24
        while True:
            if parts[use][n] is not None:
                raise DrawingError(f"{h.use}: the hour from {n}:00 is typed twice.")
            parts[use][n] = h.part / 100
            n = (n + 1) % 24
            if n == end:
                break
    full = {k: [1.0 if v is None else v for v in p] for k, p in parts.items()}
    return Day(name, full, {k: p.count(None) for k, p in parts.items()},
               [math.fsum(u.spaces * full[u.name][n] for u in uses) for n in range(24)])


def solve(uses: Sequence[Use], weekday: Sequence[Hours] = (), weekend: Sequence[Hours] = (), *,
          free: float = 10, bikes: float = 0, where: str = "open", there: int | None = None
          ) -> Result:
    """``free``: % of the spaces that stay empty in the busiest hour, so that nobody has to search.
    ``bikes``: % of the demand, in ECS, that comes on two wheels."""
    if not 1 <= len(uses) <= len(COLORS):
        raise DrawingError(f"Type 1 to {len(COLORS)} uses.")
    if len({u.name.lower() for u in uses}) < len(uses):
        raise DrawingError("A use stands twice.")
    for u in uses:
        if not (math.isfinite(u.floor) and 0 < u.floor <= 1e7):
            raise DrawingError(f"{u.name}: type its floor area in sq m.")
        if not (math.isfinite(u.rate) and 0 < u.rate <= 50):
            raise DrawingError(f"{u.name}: type a rate from 0 to 50 spaces for 100 sq m.")
    if not (math.isfinite(free) and 0 <= free <= 50 and math.isfinite(bikes) and 0 <= bikes <= 100):
        raise DrawingError("Type 0 to 50% kept free and 0 to 100% two-wheelers.")
    if where not in SPACES:
        raise DrawingError("Choose where the vehicles stand.")
    days = [_day("Weekday", uses, weekday)]
    if weekend:
        days.append(_day("Weekend", uses, weekend))
    shared = max(d.peak[1] for d in days)
    with_free = shared / (1 - free / 100)
    cars = math.ceil(with_free * (1 - bikes / 100) - 1e-9)
    two = math.ceil(with_free * bikes / 100 / BIKE - 1e-9)
    needed = math.ceil(with_free - 1e-9)
    out = Result(list(uses), days, math.fsum(u.spaces for u in uses), shared, needed, cars, two,
                 (cars + two * BIKE) * SPACES[where][1], where, free, there)
    gaps = {f"{k} ({d.name.lower()})": n for d in days for k, n in d.guessed.items() if n}
    if gaps:
        out.notes.append("Hours nobody typed count as full: " + ", ".join(
            f"{k} {n} hours" for k, n in gaps.items()) + ". So the need is never too small for "
            "that reason, but it may be too large.")
    out.notes.extend([
        "Hours must come from a count of parked vehicles at places like these in the same town. "
        "One count on one day is a weak base: count a weekday and a weekend.",
        "The rules of the authority ask for the spaces of each use added up, unless it agrees to "
        "sharing. Show it both numbers.",
        "Shared spaces work only when everybody may use them and the walk is short.",
        f"{free:g}% of the spaces stay free in the busiest hour, "
        "an assumption: change it for your place.",
        "Rates of the URDPFI Guidelines 2014 after the Delhi plan of 2021. In Gujarat the rules "
        "count the area for parking in another way: see the plot tool.",
    ])
    return out


def draw(r: Result) -> Drawing:
    from shapely.geometry import box

    from .drawing import INK, SOFT, Drawing

    tall, wide = 62.0, 208.0
    high = 36 + len(r.days) * (tall + 24)
    out = Drawing((0, 0, 250, high), "Parking hour by hour", graph=True)
    out.text((0, high - 5), "Spaces filled in every hour", "TEXT", 5, color=INK, align="left",
             bold=True)
    for n, (u, color) in enumerate(zip(r.uses, COLORS)):
        x, y = 62 * (n % 4), high - 13 - 5 * (n // 4)
        out.area(box(x, y - 1.5, x + 3, y + 1.5), "USES", color)
        name = u.name if len(u.name) <= 22 else u.name[:21] + "…"
        out.text((x + 4.5, y), name, "TEXT", 2.6, color=INK, align="left")
    top = max(r.shared, r.needed, r.there or 0, 1e-9)
    for k, d in enumerate(r.days):
        y0 = high - 32 - k * (tall + 24) - tall
        out.line([(14, y0), (14 + wide, y0)], "AXES", SOFT, 0.2)
        out.text((14, y0 + tall + 4), d.name, "TEXT", 3, color=INK, align="left", bold=True)
        for h in range(24):
            y, x = y0, 14 + h * wide / 24
            for u, color in zip(r.uses, COLORS):
                part = u.spaces * d.parts[u.name][h] * tall / top
                if part > 1e-6:
                    out.area(box(x + 0.7, y, x + wide / 24 - 0.7, y + part), "USES", color)
                    y += part
            if h % 3 == 0:
                out.text((x, y0 - 4), f"{h}:00", "TEXT", 2.4, color=SOFT)
        lines = [(r.needed, "needed")] + ([(r.there, "there")] if r.there is not None else [])
        last = None
        for value, word in lines:
            y = y0 + value * tall / top
            out.line([(14, y), (14 + wide, y)], "AXES", INK, 0.35, dash=word == "needed")
            at = y if last is None or abs(y - last) > 4 else last + (4 if y >= last else -4)
            out.text((14 + wide + 2, at), f"{value:,} {word}", "TEXT", 2.6, color=INK, align="left")
            last = at
    hour = max(((d, *d.peak) for d in r.days), key=lambda t: t[2])
    out.check(None, f"{r.needed:,} spaces are enough for all uses together",
              f"The busiest hour is {hour[0].name.lower()} from {hour[1]}:00 with "
              f"{hour[2]:,.1f} filled. Each use on its own would need {r.apart:,.1f}.")
    if r.there is not None:
        out.check(r.there >= r.needed, f"{r.there:,} spaces are there" + (
            "" if r.there >= r.needed else f", {r.needed - r.there:,} are missing"))
    out.table("Spaces", ["What", "Number"], [
        ["Each use on its own, ECS", f"{r.apart:,.1f}"], ["Busiest hour, ECS", f"{r.shared:,.1f}"],
        [f"With {r.free:g}% free, ECS", f"{r.needed:,}"], ["For cars", f"{r.cars:,}"],
        ["For two-wheelers", f"{r.bikes:,}"],
        [f"Area, {SPACES[r.where][0].lower()}, sq m", f"{r.land:,.0f}"]])
    out.table("Uses", ["Use", "Floor, sq m", "For 100 sq m", "ECS"],
              [[u.name, f"{u.floor:,.0f}", f"{u.rate:g}", f"{u.spaces:,.1f}"] for u in r.uses])
    out.table("Filled in every hour, ECS", ["From", *(d.name for d in r.days)],
              [[f"{h}:00", *(f"{d.total[h]:,.1f}" for d in r.days)] for h in range(24)])
    out.notes.extend(r.notes)
    return out
