"""What so many people need: schools, clinics, halls, parks and safety with their land, and the
water, sewage, power and waste of a town.

URDPFI Guidelines 2014, volume I, Ministry of Urban Development: tables 8.48 to 8.51, 8.53, 8.55
to 8.59 and 8.61 for the services, 8.3.1 (tables 8.26 and the fire water), 8.3.5 and table 8.44 for
the networks. The guideline itself asks to look for later norms before a plan is made.

Two places of it are not followed as printed. In 8.4.3 the beds at 80% occupancy are multiplied by
80% where they must be divided. In 8.3.1.2 the fire water, 100 times the root of P, has no unit;
the CPHEEO manual it quotes means kilolitres a day and P in thousands.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..model import DrawingError

if TYPE_CHECKING:
    from ..site.drawing import Drawing

LAKH = 100_000
MOST = 1e9
ROWS = 80


@dataclass(frozen=True)
class Norm:
    """One unit for so many people (from, to) on so many hectares (from, to)."""

    name: str
    group: str
    few: float
    many: float
    small: float
    large: float
    table: str

    def __post_init__(self) -> None:
        good = all(math.isfinite(v) for v in (self.few, self.many, self.small, self.large))
        if not good or not 0 < self.few <= self.many <= MOST:
            raise DrawingError(f"{self.name}: one unit must serve 1 to {MOST:,.0f} people.")
        if not 0 <= self.small <= self.large <= 1e5:
            raise DrawingError(f"{self.name}: type its land in hectares, 0 to 100,000.")


def _norms() -> tuple[Norm, ...]:
    rows = {
        ("Schools", "8.48"): [
            ("Nursery school", 2500, 0.08), ("Primary school", 5000, 0.40),
            ("Senior secondary school", 7500, 1.80),
            ("Integrated school", (90_000, LAKH), 3.50),
            ("Integrated school with hostel", (90_000, LAKH), 3.90),
            ("School for physically challenged", 45_000, 0.70),
            ("School for mentally challenged", 10 * LAKH, 0.20)],
        ("Colleges", "8.49"): [
            ("College", 1.25 * LAKH, 5.00),
            ("Technical centre with polytechnic", 10 * LAKH, 4.00),
            ("Technical centre with coaching", 10 * LAKH, 4.00),
            ("Engineering college", 10 * LAKH, 6.00), ("Medical college", 10 * LAKH, 15.00),
            ("Nursing institute", 10 * LAKH, 0.20)],
        ("Health", "8.50"): [
            ("Dispensary", 15_000, (0.08, 0.12)), ("Nursing home", (45_000, LAKH), (0.20, 0.30)),
            ("Polyclinic", LAKH, (0.20, 0.30)), ("Hospital of 80 beds", LAKH, 1.00),
            ("Hospital of 200 beds", LAKH, 3.70), ("Multi-speciality hospital", LAKH, 9.00),
            ("Speciality hospital", LAKH, 3.70), ("General hospital of 500 beds", 2.5 * LAKH, 6.00),
            ("Family welfare centre", 50_000, (0.05, 0.08)),
            ("Diagnostic centre", 50_000, (0.05, 0.08)),
            ("Veterinary hospital", 5 * LAKH, 0.20), ("Dispensary for animals", LAKH, 0.03)],
        ("Community", "8.51"): [
            ("Anganwadi", 5000, (0.02, 0.03)), ("Community room", 5000, 0.075),
            ("Community hall or library", 15_000, 0.20),
            ("Music and drama centre", LAKH, 0.10), ("Meditation centre", LAKH, 0.50),
            ("Recreational club", LAKH, 1.00), ("Old age home", 5 * LAKH, (0, 0.10)),
            ("Religious place", 5000, 0.04), ("Religious places of a sub city", 10 * LAKH, 4.00),
            ("Children's centre", 10 * LAKH, (0, 0.10)), ("Care centre", 10 * LAKH, (0, 0.10)),
            ("Working people's hostel", 10 * LAKH, (0, 0.10)),
            ("Adult education centre", 10 * LAKH, (0, 0.10)),
            ("Night shelter", 10 * LAKH, (0, 0.10)),
            ("Fair ground", 10 * LAKH, 15.00)],
        ("Parks", "8.53"): [
            ("Housing area park", 5000, 0.50), ("Neighbourhood park", 15_000, 1.00),
            ("Community park", LAKH, 5.00), ("District park", 5 * LAKH, 25.00),
            ("Sub city park", 10 * LAKH, 100.00)],
        ("Open grounds", "8.55"): [
            ("Community ground", LAKH, 2.00), ("District ground", 5 * LAKH, 4.00),
            ("Sub city ground", 10 * LAKH, 8.00)],
        ("Sports", "8.56"): [
            ("Play area of a housing unit", 5000, 0.50), ("Neighbourhood play area", 15_000, 1.50),
            ("District sports centre", LAKH, 8.00), ("Divisional sports centre", 10 * LAKH, 20.00)],
        ("Supply", "8.57"): [
            ("Gas godown", (40_000, 50_000), 0.052), ("Milk booth", 5000, 0.015)],
        ("Safety", "8.58, 8.59"): [
            ("Police post", (40_000, 50_000), 0.16), ("Police station", 90_000, 1.50),
            ("District police office", 10 * LAKH, 4.80), ("Police line", 20 * LAKH, (4.00, 6.00)),
            ("District jail", 10 * LAKH, 10.00), ("Civil defence", 10 * LAKH, 2.00),
            ("Fire station", 2 * LAKH, 1.00)],
        ("Shops", "8.61"): [
            ("Convenience shops", 5000, 0.15), ("Local shopping centre", 15_000, 0.46),
            ("Community centre with shops", LAKH, 5.00), ("District centre", 5 * LAKH, 40.00),
            ("Wholesale market", 10 * LAKH, 10.00), ("Weekly market", (50_000, LAKH), 0.40)],
    }

    def two(v):
        return v if isinstance(v, tuple) else (v, v)
    return tuple(Norm(name, group, *two(people), *two(land), table)
                 for (group, table), some in rows.items() for name, people, land in some)


NORMS = _norms()
GROUPS = tuple(dict.fromkeys(n.group for n in NORMS))

# Litres for a person in a day at the most, table 8.26.
WATER = {"none": ("Piped water without sewers", 70), "town": ("Town with sewers", 135),
         "metro": ("Metropolitan city with sewers", 150)}
LOST = 15  # % of the water in the pipes, the most for a new network
SEWAGE = 80  # % of the water used, an assumption written on the sheet
UNITS = 1000  # of electricity for a person in a year, 8.3.5
SUBSTATION = 15_000  # people for one of 11 kV
WASTE = {"Homes": (0.3, 0.6), "Shops": (0.1, 0.2), "Street sweeping": (0.05, 0.2),
         "Institutions": (0.05, 0.2)}  # kg for a person in a day, table 8.44
ADMITTED, STAY, FILLED = 1 / 50, 5, 0.8  # a year for a person, days, part of the beds: 8.4.3


@dataclass(frozen=True)
class Need:
    norm: Norm
    exact: tuple[float, float]  # people over people served, from and to
    units: tuple[int, int]
    have: int | None

    @property
    def missing(self) -> tuple[int, int]:
        have = self.have or 0
        return max(0, self.units[0] - have), max(0, self.units[1] - have)

    @property
    def land(self) -> tuple[float, float]:
        """Hectares of all of them, those that stand already counted with the same land."""
        return self.units[0] * self.norm.small, self.units[1] * self.norm.large

    @property
    def new_land(self) -> tuple[float, float]:
        return self.missing[0] * self.norm.small, self.missing[1] * self.norm.large


@dataclass(frozen=True)
class Services:
    """A day of the whole town, but for ``power``, in kWh a year."""

    litres: float  # for a person
    water: float  # MLD at the taps
    made: float  # MLD that leave the works
    sewage: float
    fire: float | None  # cu m a day; none up to 50,000 people
    power: float
    load: float  # MW, average over the year
    substations: int
    waste: tuple[float, float]  # tonnes a day
    beds: float


@dataclass(frozen=True)
class Result:
    people: float
    today: float | None
    area: float | None  # hectares
    needs: list[Need]
    before: dict[str, tuple[int, int]]  # units for the people of today
    services: Services
    started: float  # part of a unit's people from which it is built
    spare: float
    notes: list[str] = field(default_factory=list)

    def land(self, group: str | None = None, new: bool = False) -> tuple[float, float]:
        """``new``: for what is missing, of those services only whose number is known."""
        some = [n.new_land if new else n.land for n in self.needs
                if group in (None, n.norm.group) and not (new and n.have is None)]
        return math.fsum(a for a, _ in some), math.fsum(b for _, b in some)


def _number(value: float, what: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low <= value <= high:
        raise DrawingError(f"{what} must be from {low:,g} to {high:,g}.")
    return float(value)


def units(people: float, served: float, started: float = 0.5) -> int:
    """Whole units: the last one is built when ``started`` of its people are there."""
    exact = people / served
    full = math.floor(exact + 1e-9)
    left = exact - full
    return full + (left > 1e-9 and left >= started - 1e-9)


def services(people: float, town: str = "town", lost: float = LOST, sewage: float = SEWAGE,
             each: float = UNITS) -> Services:
    if town not in WATER:
        raise DrawingError("Choose the kind of water network from the list.")
    people = _number(people, "The people", 1, MOST)
    _number(lost, "The water lost in pipes, %,", 0, 60)
    _number(sewage, "The part of the water that becomes sewage, %,", 0, 100)
    _number(each, "The electricity for a person in a year, kWh,", 0, 20_000)
    litres = WATER[town][1]
    water = people * litres / 1e6
    return Services(
        litres, water, water / (1 - lost / 100), water * sewage / 100,
        100 * math.sqrt(people / 1000) if people > 50_000 else None,
        people * each, people * each / 8760 / 1000, units(people, SUBSTATION, 0),
        tuple(people * math.fsum(w[k] for w in WASTE.values()) / 1000 for k in (0, 1)),
        people * ADMITTED * STAY / 365 / FILLED)


def names(norms: Sequence[Norm]) -> dict[str, str]:
    return {" ".join(n.name.lower().split()): n.name for n in norms}


def _known(name: str, norms: Sequence[Norm]) -> str:
    """The norm that is meant. A part of a name is enough when it fits one norm only."""
    word, of = " ".join(name.lower().split()), names(norms)
    some = [of[word]] if word in of else [v for k, v in of.items() if word and word in k]
    if len(some) != 1:
        near = some or [n.name for n in norms if n.name.lower()[:4] == word[:4]]
        raise DrawingError(f"“{name}” " + ("fits more than one service" if some else
                           "is not in the list of services") + (
                               ": " + ", ".join(near[:6]) if near else "") + ".")
    return some[0]


def change(own: Sequence[tuple[str, float, float]], norms: Sequence[Norm] = NORMS) -> list[Norm]:
    """Own norms: name, people for one, hectares. 0 people leaves a service out."""
    out = {n.name: n for n in norms}
    seen = set()
    for name, people, land in own:
        name = " ".join(name.split())
        same = names(list(out.values())).get(name.lower(), name)
        if same.lower() in seen:
            raise DrawingError(f"“{name}” stands twice in your own norms.")
        seen.add(same.lower())
        if people == 0:
            if same not in out:
                raise DrawingError(f"“{name}” is not in the list, so it cannot be left out.")
            del out[same]
            continue
        group = out[same].group if same in out else "Own"
        out[same] = Norm(same, group, people, people, land, land, "own")
    if len(out) > 2 * ROWS:
        raise DrawingError("Too many own norms.")
    return list(out.values())


def solve(people: float, *, today: float | None = None, area: float | None = None,
          have: Mapping[str, int] | None = None, norms: Sequence[Norm] = NORMS,
          groups: Sequence[str] | None = None, started: float = 0.5, spare: float = 0,
          town: str = "town", lost: float = LOST, sewage: float = SEWAGE, each: float = UNITS
          ) -> Result:
    """``area``: hectares of the plan. ``have``: what stands already, by name. ``spare``: % more
    people, for those who come in from villages around (8.4.1 names 25% for a town that serves
    a region)."""
    people = _number(people, "The people", 1, MOST)
    if today is not None:
        _number(today, "The people of today", 0, MOST)
    if area is not None:
        _number(area, "The area of the plan, hectares,", 0.01, 1e7)
    _number(started, "The part of the people from which a unit is built", 0, 1)
    _number(spare, "The people added, %,", 0, 100)
    if groups is not None:
        norms = [n for n in norms if n.group in groups or n.group == "Own"]
    if not norms:
        raise DrawingError("Choose at least one kind of service.")
    stand: dict[str, int] = {}
    for name, number in (have or {}).items():
        known = _known(name, norms)
        if number != int(number) or not 0 <= number <= 1e6:
            raise DrawingError(f"{name}: type how many there are, a whole number.")
        if known in stand:
            raise DrawingError(f"“{known}” stands twice in what is there.")
        stand[known] = int(number)
    served = people * (1 + spare / 100)

    def of(n: Norm, p: float) -> tuple[int, int]:
        return units(p, n.many, started), units(p, n.few, started)
    needs = [Need(n, (served / n.many, served / n.few), of(n, served), stand.get(n.name))
             for n in norms]
    before = {n.name: of(n, today * (1 + spare / 100)) for n in norms} if today else {}
    out = Result(people, today, area, needs, before, services(people, town, lost, sewage, each),
                 started, spare)
    out.notes.extend([
        "Norms of the URDPFI Guidelines 2014, volume I, chapter 8. They rest on the National "
        "Building Code 2005 and the Delhi plan of 2021, and ask you to look for later norms and "
        "for those of the state before a plan is made. Type those as your own norms.",
        f"The guideline does not say when a part of a unit is built. Here the last one counts from "
        f"{started * 100:g}% of its people on.",
        "A number is not yet a place: schools, clinics and shops of the neighbourhood should lie "
        "300 to 800 m on foot from the homes (8.4.1).",
        "Several hospitals and schools stand side by side in the tables for the same people. Leave "
        "out those your town does not plan, by typing them with 0 people.",
    ])
    if today and today > people:
        out.notes.append("Fewer people are expected than live there today.")
    return out


def _span(a: float, b: float, digits: int = 0) -> str:
    """Two numbers, or one where they are the same once rounded."""
    a, b = f"{a:,.{digits}f}", f"{b:,.{digits}f}"
    return a if a == b else f"{a} to {b}"


def draw(r: Result) -> Drawing:
    """What is needed and what is there as rows of small squares, and the tables."""
    from shapely.geometry import Polygon

    from ..site.drawing import INK, SOFT, Drawing

    rows = [n for n in r.needs if n.units[1] or n.have]
    late = [n for n in r.needs if not n.units[1] and not n.have]
    split = max(1, math.ceil(len(rows) / 2))
    high = 5.2 * split + 26
    out = Drawing((0, 0, 280, high), "Services for the people", graph=True)
    known = any(n.have is not None for n in r.needs)
    out.text((0, high - 5), f"Services for {r.people:,.0f} people", "TEXT", 5, color=INK,
             align="left", bold=True)
    out.text((0, high - 12), "One square is one unit" + (
        "; full squares stand already" if known else "") + ". A longer row is shortened.", "TEXT",
        2.6, color=SOFT, align="left")
    for k, n in enumerate(rows):
        x, y = 143 * (k // split), high - 20 - 5.2 * (k % split)
        out.text((x, y), n.norm.name, "TEXT", 2.5, color=INK, align="left")
        need, have = n.units[1], n.have or 0
        show = min(max(need, have), 14)
        for i in range(show):
            sure = i < n.units[0]
            box = [(x + 58 + 3.6 * i, y - 1.4), (x + 61 + 3.6 * i, y - 1.4),
                   (x + 61 + 3.6 * i, y + 1.6), (x + 58 + 3.6 * i, y + 1.6)]
            if i < have * show / max(need, have, 1):
                out.area(Polygon(box), "THERE", "#2f7d5b")
            else:
                out.line(box, "NEEDED", INK if sure else SOFT, 0.25, closed=True)
        out.text((x + 60 + 3.6 * show + 1, y), _span(*n.units), "TEXT", 2.5, color=INK,
                 align="left", bold=True)

    s, land, new = r.services, r.land(), r.land(new=True)
    out.check(None, f"Land for all services: {_span(*land, 1)} hectares" + (
        f", {_span(100 * land[0] / r.area, 100 * land[1] / r.area, 1)}% of the plan" if r.area
        else ""))
    if r.area and land[0] > r.area:
        out.checks[-1]["ok"] = False
        out.checks[-1]["why"] = "The services alone need more land than the plan has."
    if known:
        told = [n for n in r.needs if n.have is not None]
        short = [n for n in told if n.missing[0]]
        out.check(not short, (f"{len(short)} of the" if short else "None of the") + f" {len(told)} "
                  f"services you counted {'is' if len(short) == 1 else 'are'} short",
                  "" if not short else "Most missing: " + ", ".join(
                      f"{n.norm.name} {_span(*n.missing)}" for n in sorted(
                          short, key=lambda n: -n.missing[0] / n.units[0])[:4]) +
                  f". New land for them {_span(*new, 1)} hectares, if those that stand are "
                  "large enough.")
    if known and len(told) < len(r.needs):
        out.notes.append(f"{len(r.needs) - len(told)} services are not judged: you did not say "
                         "how many there are.")
    out.check(None, f"Water to make: {s.made:,.2f} million litres a day",
              f"{s.litres:g} litres a person, and what the pipes lose")
    head = ["Service", "People for one", "Needed", "Units"]
    if r.before:
        head.append("For today")
    if known:
        head += ["There", "Missing"]
    head += ["Hectares each", "Hectares", "Table"]
    table = []
    for n in r.needs:
        row = [n.norm.name, _span(n.norm.few, n.norm.many), _span(*n.exact, 2), _span(*n.units)]
        if r.before:
            row.append(_span(*r.before[n.norm.name]))
        if known:
            row += ["not told"] * 2 if n.have is None else [str(n.have), _span(*n.missing)]
        table.append([*row, _span(n.norm.small, n.norm.large, 3), _span(*n.land, 2), n.norm.table])
    out.table("Land by kind", ["Kind", "Hectares", *(["New"] if known else [])],
              [[g, _span(*r.land(g), 2), *([_span(*r.land(g, True), 2)] if known else [])]
               for g in dict.fromkeys(n.norm.group for n in r.needs)])
    out.table("Water, power and waste", ["What", "Amount", "How"], [
        ["Water at the taps", f"{s.water:,.2f} MLD", f"{s.litres:g} litres a person, table 8.26"],
        ["Water to make", f"{s.made:,.2f} MLD", "With the losses in the pipes"],
        ["Water to fight fire", "not asked" if s.fire is None else f"{s.fire:,.0f} cu m",
         "Up to 50,000 people" if s.fire is None else "100 √P, P in thousands"],
        ["Sewage", f"{s.sewage:,.2f} MLD", "Part of the water used, assumed"],
        ["Electricity", f"{s.power / 1e6:,.1f} million kWh a year", "8.3.5, all uses together"],
        ["Average load", f"{s.load:,.1f} MW", "The peak is higher"],
        ["11 kV substations", str(s.substations), "One for 15,000 people, 8.3.5"],
        ["Waste", f"{_span(*s.waste, 1)} tonnes a day", "Table 8.44"],
        ["Hospital beds", f"{math.ceil(s.beds):,}", "8.4.3, 5 days, 80% filled"]])
    out.table("Services one by one", head, table)
    out.tables[-1]["wide"] = True
    if late:
        first = sorted(late, key=lambda n: n.norm.many)
        out.notes.append("Not yet for so many people: " + ", ".join(
            f"{n.norm.name} (one for {_span(n.norm.few, n.norm.many)})" for n in first[:12]) + (
                f" and {len(first) - 12} more" if len(first) > 12 else "") + ".")
    out.notes.extend(r.notes)
    out.notes.extend([
        "Beds: the guideline's own example prints 220 for a million people. It multiplies by 80% "
        "where it must divide; 343 is right and used here.",
        "Power is the national aim of 2005 for all uses. A town with much industry or cooling "
        "needs more: ask the supply company.",
        "A planner checks norms, places and land with the authority before they go into a plan."])
    return out
