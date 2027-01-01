"""Streets of a town from widths and lengths to money: what lies in the ground, how much, how dear.

The street tool divides each width (IRC 86, 103 and SP 118). The pavement is that of the codes:
asphalt by plates 1 to 8 of IRC 37:2012 for the axles of clause 4.6, paving blocks by table 1 of
IRC SP 63:2004, concrete by clauses 4.6 and 4.7 of IRC SP 62:2014. Loose stone is the middle of
tables 4 and 5 of IRC 19:2005, bitumen the least share of table 7 of IRC 111:2009, sprayed
emulsion the middle of IRC 16:2008. Rates are those of the official books. They have no price for
bitumen, so without a typed one the sum says that it is missing.
"""

import math
from dataclasses import dataclass, field, replace

from ..model import DrawingError
from ..site import street
from .book import Book, Rate
from .estimate import Line

# Traffic in million standard axles, and layers in mm for each strength of the ground (CBR, %):
# granular sub-base, granular base, dense bituminous macadam, wearing course.
AXLES = (2, 5, 10, 20, 30, 50, 100, 150)
_WEAR = (40, 40, 40, 40, 50, 50)
PLATES: dict[int, tuple[tuple[int, int, int, int], ...]] = {
    3: ((335, 225, 50, 25), (335, 250, 60, 25), *(
        (380, 250, d, w) for d, w in zip((90, 120, 140, 135, 155, 170), _WEAR))),
    4: ((265, 225, 50, 20), (285, 250, 60, 25), *(
        (330, 250, d, w) for d, w in zip((80, 110, 130, 130, 140, 155), _WEAR))),
    5: ((215, 225, 50, 20), (250, 250, 55, 25), *(
        (300, 250, d, w) for d, w in zip((70, 100, 120, 115, 130, 145), _WEAR))),
    6: ((175, 225, 50, 20), (210, 250, 50, 25), *(
        (260, 250, d, w) for d, w in zip((65, 90, 105, 110, 125, 140), _WEAR))),
    7: ((150, 225, 50, 20), (180, 250, 50, 25), *(
        (230, 250, d, w) for d, w in zip((60, 90, 110, 100, 120, 140), _WEAR))),
    8: ((150, 225, 50, 20), (150, 250, 50, 25), *(
        (200, 250, d, w) for d, w in zip((60, 85, 100, 100, 115, 135), _WEAR))),
    9: ((150, 225, 50, 20), (150, 250, 50, 25), *(
        (200, 250, d, w) for d, w in zip((50, 80, 95, 95, 110, 125), _WEAR))),
    15: ((100, 250, 30, 20), (150, 250, 40, 25), *(
        (200, 250, d, w) for d, w in zip((40, 60, 65, 65, 80, 100), _WEAR))),
}
DAMAGE = ((150, 1.5, 0.5), (1500, 3.5, 1.5), (math.inf, 4.5, 2.5))  # vehicles a day, plain, hills
SHARE = {2: 0.75, 3: 0.60, 4: 0.45}  # of one direction, by lanes each way (4.5.1)
SUBGRADE = 0.5  # metres of rolled ground below the pavement (5.1)
STONE = (1.21 + 1.43) / 2  # loose for one of the rolled layer, table 4
BINDER = (0.22 + 0.24) / 2 / 0.75  # murrum in a rolled base, table 5
HEAVY, VOIDS = 2.7, 0.04  # of the stone, and air in the mix: IRC 111, note of table 7 and 4.2
CHIPS = 1.5  # tonnes in a cubic metre of loose chips, assumed
PRIME, TACK, AGAIN = 0.85, 0.275, 0.25  # kg of emulsion for a square metre, IRC 16: on macadam,
# over the prime coat, and on a layer of asphalt
LIFT = 0.1  # metres, the thickest layer of macadam rolled at once (IRC 111, table 1)
NARROW = 6.0  # metres: a narrower road carries the trucks of both ways in one track
BLOCK, SAND, UNDER = 0.060, 0.035, 0.200  # blocks of the rate book; base of a footpath, SP 63
KERB = 0.15
PAVINGS = {"asphalt": "Asphalt", "blocks": "Paving blocks", "concrete": "Concrete"}
BOOKS = {"ahmedabad": ("Ahmedabad", ("ahmedabad-roads-2024-25", "ahmedabad-2023-24")),
         "mahesana": ("Mahesana", ("mahesana-2024-25",))}
PIPES = {150: "24007BA", 250: "24007CA", 300: "24007DA", 450: "24007EA", 500: "24007FA",
         600: "24007GA", 900: "24007HA", 1000: "24007KA", 1200: "24007MA"}
RAISED = {"Footpath", "Trees and lights", "Cycle track", "Median"}
COLORS = {"Ground rolled": "#c9b79c", "Sub-base": "#b8a88e", "Base": "#9f978a",
          "Dense macadam": "#5d6168", "Wearing course": "#33373d", "Blocks on sand": "#b9786a",
          "Concrete": "#c4c8cc"}


@dataclass(frozen=True)
class Street:
    name: str
    wide: float  # metres from plot to plot
    long: float
    trucks: float = 50.0  # trucks and buses a day, both ways, when it opens
    paving: str = "asphalt"


@dataclass(frozen=True)
class Wish:
    cbr: float = 5.0  # per cent, of the rolled ground
    growth: float = 5.0  # per cent a year
    years: int = 15
    hills: bool = False
    damage: float | None = None  # standard axles of one truck, None: by the traffic
    use: str = "homes"
    drain: int = 0  # bore of the storm water pipe in mm, 0: none
    sewer: int = 0
    deep: float = 1.5  # metres, mean depth of the trenches
    apart: float = 30.0  # metres between manholes
    bitumen: float | None = None  # rupees a tonne
    emulsion: float | None = None
    gst: float = 18.0


@dataclass
class Layer:
    name: str
    thick: float


@dataclass
class Done:
    street: Street
    parts: list
    axles: float
    layers: list[Layer]
    beds: list[Layer]  # below the blocks where cars park
    lines: list[Line] = field(default_factory=list)

    @property
    def net(self) -> float:
        return round(sum(x.cost or 0 for x in self.lines), 2)


@dataclass
class Found:
    streets: list[Done]
    wish: Wish
    books: list[Book]

    @property
    def net(self) -> float:
        return round(sum(s.net for s in self.streets), 2)

    @property
    def total(self) -> float:
        return round(self.net * (1 + self.wish.gst / 100), 2)

    @property
    def missing(self) -> dict[str, tuple[float, str]]:
        """What has no price: amount and unit."""
        out: dict[str, tuple[float, str]] = {}
        for s in self.streets:
            for x in s.lines:
                if x.rate is None:
                    out[x.text] = (out.get(x.text, (0.0,))[0] + x.amount, x.unit)
        return out

    def sums(self) -> list[Line]:
        """All streets together, one line for each item."""
        out: dict[tuple, Line] = {}
        for s in self.streets:
            for x in s.lines:
                key = (x.part, x.text, x.unit)
                had = out.get(key)
                out[key] = replace(x, amount=x.amount + (had.amount if had else 0),
                                   how=x.how if not had or had.how == x.how else "")
        order = list(dict.fromkeys(k[0] for k in out))
        return sorted(out.values(), key=lambda x: order.index(x.part))


def axles(trucks: float, lanes: int, wish: Wish) -> float:
    """Standard axles on the busiest lane in the whole life, in millions (clause 4.6).

    ``trucks``: both ways together. ``lanes``: each way, 0 a street of a single lane."""
    factor = wish.damage or next(
        (h if wish.hills else p) for most, p, h in DAMAGE if trucks <= most)
    share = 1.0 if lanes == 0 else 0.5 if lanes == 1 else 0.5 * SHARE[min(lanes, 4)]
    r = wish.growth / 100
    days = 365 * (((1 + r) ** wish.years - 1) / r if r else wish.years)
    return days * trucks * share * factor / 1e6


def pavement(paving: str, million: float, trucks: float, cbr: float) -> list[Layer]:
    """From the ground up."""
    if paving == "asphalt":
        if million > AXLES[-1]:
            raise DrawingError(f"{million:,.0f} million axles are more than the charts of IRC 37 "
                               "hold (150). This road needs its own design.")
        ground = max((c for c in PLATES if c <= cbr), default=None)
        if ground is None:
            raise DrawingError("Ground below a CBR of 3% has to be made better first.")
        sub, base, dense, wear = PLATES[ground][next(
            i for i, n in enumerate(AXLES) if million <= n)]
        return [Layer("Sub-base", sub / 1000), Layer("Base", base / 1000),
                Layer("Dense macadam", dense / 1000), Layer("Wearing course", wear / 1000)]
    if paving == "blocks":
        if million >= 10:
            raise DrawingError("From 10 million axles on, IRC SP 63 asks for blocks of 80 mm and "
                               "more. The rate book has 60 mm only: take asphalt for this street.")
        if cbr < 5:
            raise DrawingError("Under paving blocks the ground needs a CBR of 5% or more "
                               "(IRC SP 63).")
        return [Layer("Sub-base", 0.2 if cbr > 10 else 0.25), Layer("Base", 0.25),
                Layer("Blocks on sand", BLOCK + SAND)]
    if trucks > 150:
        raise DrawingError("More than 150 trucks and buses a day need a concrete road designed by "
                           "IRC 58. Take asphalt for this street.")
    if cbr < 4:
        raise DrawingError("Under a concrete street the ground needs a CBR of 4% or more "
                           "(IRC SP 62).")
    return [Layer("Sub-base", 0.1), Layer("Base", 0.075),
            Layer("Concrete", 0.16 if trucks <= 50 else 0.17)]


def _lifts(thick: float) -> int:
    return max(1, math.ceil(thick / LIFT - 1e-9))


def _mix(thick: float, wearing: bool) -> tuple[float, float]:
    """Share of bitumen by weight, and tonnes in a rolled cubic metre with 4% of air."""
    if not wearing:
        share = 0.04 if thick / _lifts(thick) > 0.075 else 0.045
    elif thick <= 0.025:
        share = 0.05  # semi-dense
    else:
        share = 0.052 if thick >= 0.05 else 0.054
    return share, (1 - VOIDS) / ((1 - share) / HEAVY + share)  # bitumen as heavy as water


def _rate(books: list[Book], code: str) -> Rate:
    for b in books:
        if code in b.rates:
            return b.rates[code]
    raise DrawingError(f"The rate books have no item {code}.")


def _sane(streets: list[Street], w: Wish) -> None:
    def fits(name, v, low, high):
        if not isinstance(v, (int, float)) or not math.isfinite(v) or not low <= v <= high:
            raise DrawingError(f"{name} has to be between {low:g} and {high:g}.")
    if not streets:
        raise DrawingError("Give at least one street: name, width and length.")
    if len(streets) > 500:
        raise DrawingError("At most 500 streets at once.")
    for s in streets:
        fits(f"{s.name}: the width", s.wide, 3, 150)
        fits(f"{s.name}: the length", s.long, 1, 200_000)
        fits(f"{s.name}: trucks and buses a day", s.trucks, 0, 100_000)
        if s.paving not in PAVINGS:
            raise DrawingError(f"{s.name}: “{s.paving}” is no paving. Take asphalt, blocks or "
                               "concrete.")
    fits("The CBR of the ground, %,", w.cbr, 1, 100)
    fits("The growth of traffic, %,", w.growth, 0, 20)
    fits("The life of the road, years,", w.years, 5, 40)
    fits("The depth of the trenches, m,", w.deep, 0.5, 1.5)
    fits("The way between manholes, m,", w.apart, 5, 200)
    fits("The tax, %,", w.gst, 0, 50)
    if w.damage is not None:
        fits("The standard axles of a truck", w.damage, 0.1, 20)
    for name, v in (("The price of bitumen", w.bitumen), ("The price of emulsion", w.emulsion)):
        if v is not None:
            fits(name, v, 1, 10_000_000)
    for v in (w.drain, w.sewer):
        if v and v not in PIPES:
            raise DrawingError("Choose the pipe from the list.")
        if v and v / 1000 + 0.15 > w.deep:
            raise DrawingError(f"A pipe of {v} mm does not fit in a trench of {w.deep:g} m.")


def solve(streets: list[Street], wish: Wish, books: list[Book]) -> Found:
    _sane(streets, wish)
    return Found([_street(s, wish, books) for s in streets], wish, books)


def _street(s: Street, w: Wish, books: list[Book]) -> Done:
    parts, _ = street.solve(street.Wish(wide=s.wide, use=w.use))
    lanes = max(p.lanes for p in parts)
    if lanes == 1 and next(p.width for p in parts if p.lanes) < NARROW - 1e-9:
        lanes = 0
    million = axles(s.trucks, lanes, w)
    try:
        layers = pavement(s.paving, million, s.trucks, w.cbr)
    except DrawingError as exc:
        raise DrawingError(f"{s.name}: {exc}") from exc
    beds = [Layer("Sub-base", 0.2 if w.cbr > 10 else 0.25), Layer("Base", 0.25)]
    done = Done(s, parts, million, layers, beds)

    def add(part: str, text: str, unit: str, amount: float, *codes: str, how="",
            typed: float | None = None) -> None:
        if amount > 1e-9:
            rates = [_rate(books, c) for c in codes]
            if typed is not None:
                rates = [Rate("typed", text, unit, typed, "Typed for this estimate", own=True)]
            done.lines.append(Line(part, text, unit, round(amount, 3), rates, how))

    def stone(part: str, volume: float, base: bool) -> None:
        what = "base" if base else "sub-base"
        add(part, f"Crushed stone for the {what}, loose", "cu m", STONE * volume, "26011C",
            how=f"{STONE:g} of the rolled layer")
        add(part, f"Spreading the {what}", "cu m", STONE * volume, "26018B")
        if base:
            add(part, "Murrum to bind the base", "cu m", BINDER * volume, "26016A", "26020A",
                how=f"{BINDER:.3f} of the rolled layer")
        add(part, f"Rolling the {what}", "cu m", volume, "26118C" if base else "26118B")

    wide = sum(p.width for p in parts if p.name in ("Carriageway", "Service road",
                                                    "Shared street"))
    road, deep = wide * s.long, sum(x.thick for x in layers)
    add("Ground", "Cutting the road box", "cu m", road * deep, "26008",
        how=f"{wide:.2f} m wide, {deep * 1000:.0f} mm deep")
    add("Ground", "Rolling the ground below", "cu m", road * SUBGRADE, "26118",
        how="The top 500 mm")
    for x in layers:
        volume = road * x.thick
        if x.name in ("Sub-base", "Base"):
            stone("Carriageway", volume, x.name == "Base")
        elif x.name == "Concrete":
            add("Carriageway", "Concrete slab, M30", "cu m", volume, "05057",
                how="Joints, side forms and surface are not in the rate")
        elif x.name == "Blocks on sand":
            add("Carriageway", "Paving blocks of 60 mm on sand", "sq m", road, "14033")
        else:
            share, dense = _mix(x.thick, x.name == "Wearing course")
            tonnes = volume * dense
            tack = AGAIN
            if x.name == "Dense macadam":
                tack = TACK + AGAIN * (_lifts(x.thick) - 1)
                add("Carriageway", "Spraying the prime coat", "sq m", road, "26024")
                add("Carriageway", "Bitumen emulsion", "tonne", road * PRIME / 1000,
                    typed=w.emulsion)
            name = x.name.lower()
            add("Carriageway", f"Chips for the {name}", "cu m", tonnes * (1 - share) / CHIPS,
                "26012D", how=f"{CHIPS:g} t in a loose cubic metre, assumed")
            add("Carriageway", f"Mixing, laying and rolling the {name}", "tonne", tonnes, "26036",
                how=f"{dense:.2f} t in a rolled cubic metre")
            add("Carriageway", f"Bitumen in the {name}", "tonne", tonnes * share, typed=w.bitumen,
                how=f"{100 * share:g}% of the mix, the least of IRC 111")
            add("Carriageway", "Bitumen emulsion, tack coats", "tonne", road * tack / 1000,
                typed=w.emulsion)
    for name, part, drop, base in (("Footpath", "Footpaths", KERB, UNDER),
                                   ("Cycle track", "Cycle tracks", 0.10, UNDER),
                                   ("Parking", "Parking", 0.0, None)):
        area = sum(p.width for p in parts if p.name == name) * s.long
        under = UNDER if base else sum(x.thick for x in beds)
        add(part, f"Cutting the ground: {part.lower()}", "cu m",
            area * max(0.0, under + BLOCK + SAND - drop), "26008")
        if base:
            stone(part, area * base, True)
        else:
            for x in beds:
                stone(part, area * x.thick, x.name == "Base")
        add(part, "Paving blocks of 60 mm on sand", "sq m", area, "14033")
    edges = sum((a.name in RAISED) != (b.name in RAISED) for a, b in zip(parts, parts[1:]))
    add("Kerbs", "Kerb stones, M250", "m", edges * s.long, "14032", how=f"{edges} lines of kerb")
    for part, bore in (("Storm water", w.drain), ("Sewer", w.sewer)):
        if bore:
            add(part, f"Trench for the pipe of {bore} mm", "cu m",
                s.long * w.deep * (bore / 1000 + 0.6), "26075B",
                how=f"{bore / 1000 + 0.6:.2f} m wide, {w.deep:g} m deep in the mean")
            add(part, f"Concrete pipe NP2, {bore} mm", "m", s.long, PIPES[bore])
            add(part, "Manholes, 1.50 m deep", "each", math.floor(s.long / w.apart) + 1, "24008B",
                how=f"One every {w.apart:g} m. The book gives one size")
    return done
