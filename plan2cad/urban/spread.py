"""Where a town is likely to grow: the free maps of a place laid on one grid for ``growth``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from ..model import DrawingError
from . import grids, growth, region

if TYPE_CHECKING:
    from ..site.drawing import Drawing

CELL, HISTORY = region.CELL, region.HISTORY
SHARE = 0.2  # a square counts as built when buildings cover this part of it. An assumption.
LAST = 2050


@dataclass(frozen=True)
class Wish:
    reach: float = 10_000.0
    until: int = 2035
    land: float | None = None  # new built land, hectares a year. None: as in the last ten years
    people: float | None = None  # more people by the last year, instead of land
    density: float = 150.0  # people for each hectare of new land
    share: float = SHARE
    runs: int = 30


@dataclass
class Town:
    """All that is known of a place, each grid with north on top."""

    place: region.Region
    maps: list[growth.Map]
    drivers: growth.Drivers
    people: dict[int, float]
    lost: int  # squares that an older map shows as built and a newer one does not


def town(lat: float, lon: float, reach: float, share: float = SHARE) -> Town:
    return lay(region.survey(lat, lon, reach), share)


def lay(s: region.Survey, share: float) -> Town:
    place, reach = s.place, s.place.reach
    water = region.painted(place.water, reach, CELL)
    kept = region.painted(place.kept, reach, CELL) | water
    maps, before, lost = [], np.zeros(water.shape, bool), 0
    for year, c in s.cover.items():
        now = c >= share
        lost += int((before & ~now).sum())
        before = before | now  # a town does not shrink in this method
        maps.append(growth.Map(year, CELL, before, c))
    # Ground that was built on is not kept free, whatever the map says today.
    kept &= ~maps[-1].built
    half = water.shape[0] // 2
    at = (np.arange(-half, half) + 0.5) * CELL
    x, y = np.meshgrid(at, -at)
    drivers = growth.Drivers(
        region.distance([s.points for s in place.streets], reach, CELL), np.hypot(x, y),
        region.slopes(s.ground, CELL), kept)
    return Town(place, maps, drivers, {y: float(v.sum()) for y, v in s.people.items()}, lost)


def solve(t: Town, wish: Wish) -> growth.Forecast:
    start = t.maps[-1]
    count = wish.until - start.year
    if not 1 <= count <= LAST - start.year:
        raise DrawingError(f"Choose a year from {start.year + 1} to {LAST}.")
    settings = growth.Settings(runs=wish.runs, temperature=None)
    if wish.people is not None:
        if wish.people <= 0:
            raise DrawingError("Type how many more people will live here.")
        old = t.people[start.year]
        series = [old + wish.people * n / count for n in range(count + 1)]
        return growth.solve(t.maps, t.drivers, population=series, density_per_ha=wish.density,
                            settings=settings)
    if wish.land is None:
        gain = int(start.built.sum() - t.maps[-2].built.sum())
        land = gain * CELL * CELL / (start.year - t.maps[-2].year)
        if not land:
            raise DrawingError("Nothing was built here in the last ten years. Type the new land.")
    else:
        land = wish.land * 1e4
    return growth.solve(t.maps, t.drivers, land_m2=[land] * count, settings=settings)


def draw(t: Town, f: growth.Forecast, wish: Wish) -> Drawing:
    out = growth.draw(f)
    reach = t.place.reach
    for s in t.place.streets:
        if s.kind != "tertiary" or reach <= 5000:
            p = np.clip(s.points, -reach, reach) + reach
            if np.ptp(p, axis=0).max() > 1:
                out.line([tuple(v) for v in p.round(1).tolist()], "ROADS", "#4a525b", 0.18)
    out.text((reach, reach), "+", "TEXT", 4, bold=True)
    now = t.people[HISTORY[-1]]
    land = [int(m.built.sum()) * CELL * CELL / 1e4 for m in t.maps]
    out.table("The place until now", ["Year", "Built land (ha)", "People"],
              [[str(m.year), h, t.people[m.year]] for m, h in zip(t.maps, land)], digits=0)
    out.notes.extend([
        f"A square of {CELL:g} m counts as built when buildings cover {100 * wish.share:g}% of "
        "it or more. Distance to the centre is that to the cross in the middle.",
        "Lakes, rivers, forest, reserves, army land and airports of the map stay free. Town "
        "planning schemes, ownership and prices are not known here.",
        "Roads and protected land are those of today, also for the test on the past. So the "
        "test is a little kinder than a real forecast.",
        grids.CREDIT + " People are estimates and not a census. Roads and land: (c) "
        "OpenStreetMap contributors, ODbL. Heights: open terrain tiles.",
    ])
    if t.lost:
        out.notes.append(f"{t.lost:,} squares are built on an older map and not on a newer one. "
                         "They are kept as built.")
    out.more |= {"facts": {"growth.built": round(land[-1]),
                           "growth.land": round(sum(f.annual_cells) * CELL * CELL / 1e4),
                           "growth.people": round(now)}}
    return out
