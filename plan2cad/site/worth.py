"""What a plot is worth with each use: how much may be built, what it sells for, what it costs, and
what is left for the land.

The residual method: money in less money out, month by month, brought back to today with a yearly
rate. Nothing about the market is known here. Every price, cost and share comes from the user.
"""

import math
import re
from dataclasses import dataclass, replace

from shapely.geometry import Polygon, box

from ..model import DrawingError
from . import plot as plots
from . import rules
from .drawing import INK, SOFT, Drawing
from .drawing import number as rupees
from .lists import number

GOOD, PALE, BAD = "#1f8a4c", "#8dbb3c", "#c8584a"


@dataclass(frozen=True)
class Use:
    use: str
    price: float  # Rs for a sq m of carpet area
    cost: float  # Rs to build a sq m of built area
    carpet: float = 0.0  # carpet area as a share of the built area


@dataclass(frozen=True)
class Terms:
    months: int = 24  # building
    start: int = 6  # before building: permissions
    sold: float = 0.5  # of the sales money that comes while building; the rest at the end
    fees: float = 0.08  # architect, permissions, unforeseen: of the building cost
    selling: float = 0.03  # of the sales
    profit: float = 0.15  # of the sales, for the builder
    rate: float = 0.12  # a year
    land: float = 0.0  # Rs asked for the whole plot, 0 if not known


@dataclass
class Case:
    use: Use
    paid: bool
    floors: int
    built: float
    sales: float
    build: float  # with fees
    bought: float  # paid FSI
    selling: float
    profit: float
    left: float  # for the land, today
    even: float  # price of carpet area at which nothing is left
    tdr: float = 0.0  # sq m to buy at the market, not in the money


def uses(text: str, known: tuple[str, ...]) -> tuple[Use, ...]:
    """Lines like “Flats, 65000, 28000, 65”: the use, price, building cost and carpet %."""
    out = []
    names = {rules.USES[k].casefold(): k for k in known} | {k.casefold(): k for k in known}
    for n, line in enumerate(filter(None, (t.strip() for t in re.split(r"[\n;]", text))), 1):
        cells = [c.strip() for c in re.split(r"\s*(?:,(?!\d{2,3}(?:\D|$))|\t)\s*", line)]
        if len(cells) != 4:
            raise DrawingError(f"Line {n}, “{line[:40]}”, needs 4 values: use, price of a sq m "
                               "carpet, cost of a sq m built, and carpet in % of built.")
        use = names.get(cells[0].casefold()) or next(
            (k for t, k in names.items() if t.startswith(cells[0].casefold()[:5])
             and len(cells[0]) > 3), None)
        if use is None:
            raise DrawingError(f"Line {n}: “{cells[0][:30]}” is not a use of this rule book. It "
                               f"has: {', '.join(rules.USES[k] for k in known)}.")
        price, cost, carpet = (number(c, t) for c, t in zip(
            cells[1:], ("price", "building cost", "carpet share"), strict=True))
        if not (0 < price <= 1e7 and 0 < cost <= 1e6 and 20 <= carpet <= 100):
            raise DrawingError(f"Line {n}: give a price and a cost above 0 and a carpet area of 20 "
                               "to 100% of the built area.")
        if any(u.use == use for u in out):
            raise DrawingError(f"Line {n}: {rules.USES[use]} is there twice.")
        out.append(Use(use, price, cost, carpet / 100))
    if not out:
        raise DrawingError("Type at least one use: Flats, price, building cost, carpet %.")
    return tuple(out)


def _terms(t: Terms) -> None:
    numbers = (t.sold, t.fees, t.selling, t.profit, t.rate, t.land)
    if any(not math.isfinite(v) or v < 0 for v in numbers) or not 1 <= t.months <= 120 \
            or not 0 <= t.start <= 60 or t.sold > 1 or t.fees > 1 or t.selling + t.profit >= 1 \
            or t.rate > 1:
        raise DrawingError("Check the months and the shares. Selling and profit together stay "
                           "under 100%.")


def today(t: Terms, sales: float, build: float, bought: float) -> float:
    """What all the money in and out is worth today, without the land. The FSI is paid for when
    the permission comes, building costs fall evenly on its months, at the end of each."""
    def back(month: float) -> float:
        return (1 + t.rate) ** (-month / 12)

    steps = sum(back(t.start + m) for m in range(1, t.months + 1)) / t.months
    net = sales * (1 - t.selling - t.profit)
    return (net * (t.sold * steps + (1 - t.sold) * back(t.start + t.months))
            - build * steps - bought * back(t.start))


def case(r: dict, use: Use, t: Terms, floors: int | None = None) -> Case:
    """One building on this plot. ``floors``: fewer than the rules allow."""
    c, wish, place, area = r["pick"], r["wish"], r["place"], r["area"]
    floors = c.floors if floors is None else min(floors, c.floors)
    built = min(c.built, floors * c.plate)
    paid = max(0.0, built - r["base"] * area)
    tdr = max(0.0, paid - rules.premium(place, wish.road) * area) \
        if place.kind == "maharashtra" else 0.0
    bought = rules.price_share(place, wish.use) * (paid - tdr) * wish.price \
        if place.kind in ("gujarat", "maharashtra") else 0.0
    sales = built * use.carpet * use.price
    build = built * use.cost * (1 + t.fees)
    left = today(t, sales, build, bought)
    one = today(t, built * use.carpet, 0, 0)  # of one rupee more for each sq m of carpet
    even = use.price - left / one if one > 0 else math.inf
    return Case(use, wish.paid, floors, built, sales, build, bought, t.selling * sales,
                t.profit * sales, left, even, tdr)


@dataclass
class Worth:
    plot: Polygon
    area: float
    terms: Terms
    wish: plots.Wish
    cases: list[Case]  # the best first
    steps: list[Case]  # the best use, floor by floor
    answers: dict  # of the plot tool, by use and FSI
    shut: list[tuple[str, str]]  # uses that do not work here, and why


def solve(ground: Polygon, wish: plots.Wish, wanted: tuple[Use, ...], t: Terms) -> Worth:
    _terms(t)
    place = rules.PLACES.get(wish.place)
    if place is None:
        raise DrawingError("Choose a listed place.")
    cases, answers, shut = [], {}, []
    for use in wanted:
        for paid in (False, True):
            try:
                r = plots.solve(ground, replace(wish, use=use.use, paid=paid))
            except DrawingError as exc:
                shut.append((rules.USES[use.use], str(exc)))
                break
            if paid and r["most"] <= r["base"] + 1e-9:
                continue  # there is no FSI to buy
            if r["pick"].floors < 1 or r["pick"].built < 1:
                shut.append((rules.USES[use.use], "the margins leave no room for a building"))
                break
            answers[use.use, paid] = r
            cases.append(case(r, use, t))
    if not cases:
        raise DrawingError("Nothing that you typed can be built here: " + "; ".join(
            f"{name}: {why}" for name, why in shut))
    cases.sort(key=lambda c: (-c.left, c.paid))
    best = cases[0]
    r = answers[best.use.use, best.paid]
    steps = [case(r, best.use, t, n) for n in range(1, r["pick"].floors + 1)]
    return Worth(ground, r["area"], t, wish, cases, steps, answers, shut)


def _lakh(v: float) -> str:
    """12.3 lakh, 4.56 crore."""
    sign, v = "-" if v < 0 else "", abs(v)
    return f"{sign}{v / 1e7:.2f} crore" if v >= 1e7 else f"{sign}{v / 1e5:.1f} lakh"


def _name(c: Case) -> str:
    return rules.USES[c.use.use] + (", with paid FSI" if c.paid else "")


def draw(w: Worth) -> list[Drawing]:
    return [_bars(w), _steps(w)] if len(w.steps) > 1 else [_bars(w)]


def _bars(w: Worth) -> Drawing:
    top = max([abs(c.left) for c in w.cases] + [w.terms.land, 1.0])
    low = min([c.left for c in w.cases] + [0.0])
    wide, high = 20.0, float(len(w.cases)) * 1.4
    zero = wide * -low / (top - low)
    k = (wide - zero) / top
    d = Drawing((-10.0, -1.8, wide + 6, high + 1.2), "Worth of the plot", graph=True, colors={
        "BARS": 3, "WORDS": 7, "LAND": 1})
    best = w.cases[0]
    for n, c in enumerate(w.cases):
        y = high - (n + 0.5) * 1.4
        d.text((-0.4, y), _name(c), "WORDS", 2.5, align="right", bold=c is best)
        a, b = sorted((zero, zero + k * c.left))
        d.area(box(a, y - 0.4, max(b, a + 0.02), y + 0.4), "BARS",
               BAD if c.left < 0 else GOOD if c is best else PALE)
        d.text((max(b, zero) + 0.3, y), f"Rs {_lakh(c.left)}", "WORDS", 2.3, align="left",
               color=INK)
    d.line([(zero, 0), (zero, high)], "WORDS", SOFT, 0.18)
    if w.terms.land:
        x = zero + k * w.terms.land
        d.line([(x, 0), (x, high)], "LAND", "#c8372d", 0.35, dash=True)
        d.text((x, high + 0.5), f"asked: Rs {_lakh(w.terms.land)}", "LAND", 2.3, color="#c8372d")
    d.text((zero, -0.9), "Left for the land, in today's money", "WORDS", 2.6, align="left",
           color=SOFT)

    if best.left <= 0:
        d.check(False, "No use pays for itself at these prices",
                f"{_name(best)} comes nearest. It needs Rs {rupees(best.even, 0)} for a sq m")
    else:
        d.check(True, f"{_name(best)} leaves most: Rs {_lakh(best.left)} for the land",
                f"Rs {rupees(best.left / w.area, 0)} for each sq m of plot")
        if len(w.cases) > 1 and w.cases[1].left > 0.9 * best.left:
            d.check(None, f"{_name(w.cases[1])} is less than 10% behind",
                    "That is closer than prices are known. Take what the place needs")
    if w.terms.land:
        d.check(best.left >= w.terms.land, f"The price asked is Rs {_lakh(w.terms.land)}",
                f"{'It leaves' if best.left >= w.terms.land else 'It is too high by'} Rs "
                f"{_lakh(abs(best.left - w.terms.land))}" + (
                    " above the profit" if best.left >= w.terms.land else ""))
    weak = today(w.terms, 0.9 * best.sales, 1.1 * best.build, best.bought)
    d.check(None if weak > 0 else False, f"With sales 10% lower and costs 10% higher: Rs "
            f"{_lakh(weak)}", "Try worse prices before you pay for the land")
    for name, why in w.shut:
        d.check(None, f"{name}: not possible here", why)
    if any(c.paid and c.bought == 0 and c.built > 0 and not w.wish.price for c in w.cases):
        d.check(None, "Paid FSI counts as free here", "Type the government land rate (jantri)")
    if any(c.tdr > 1 for c in w.cases):
        d.check(None, "TDR has to be bought too", "Its market price is not in the money")
    lines = (("Floors", lambda c: c.floors), ("Built, sq m", lambda c: round(c.built)),
             *((name, lambda c, k=key: round(getattr(c, k) / 1e5, 1)) for name, key in (
                 ("Sales", "sales"), ("Building and fees", "build"), ("Paid FSI", "bought"),
                 ("Selling", "selling"), ("Profit", "profit"), ("Left for land", "left"))))
    d.table("All uses, Rs in lakh", ["", *(_name(c) for c in w.cases)], [
        [name, *(of(c) for c in w.cases)] for name, of in lines], digits=1)
    d.table("For one sq m, Rs", ["Use", "Price typed", "Price where nothing is left",
                                 "Left, a sq m of plot"], [
        [_name(c), round(c.use.price), round(c.even), round(c.left / w.area)] for c in w.cases])
    shifts = (-0.1, 0.0, 0.1)
    d.table(f"{_name(best)}: left for the land, Rs in lakh",
            ["Cost", *(f"Sales {100 * s:+.0f}%" if s else "Sales as typed" for s in shifts)], [
                [f"{100 * b:+.0f}%" if b else "as typed", *(round(today(
                    w.terms, (1 + s) * best.sales, (1 + b) * best.build, best.bought) / 1e5, 1)
                    for s in shifts)] for b in shifts], digits=1)
    t = w.terms
    d.notes += [
        "Every price, cost and share is as typed. They decide the answer, so take them from real "
        "sales near the plot and from a contractor.",
        f"{t.start} months before building, {t.months} months of building, {100 * t.sold:.0f}% of "
        f"the sales money while building and the rest at the end, {100 * t.rate:g}% a year. "
        f"Fees and the unforeseen {100 * t.fees:g}% of the building cost, selling "
        f"{100 * t.selling:g}%, profit {100 * t.profit:g}% of the sales.",
        "Not in it: GST and other taxes, stamp duty, fees of the authority, parking sold apart, "
        "mixed use in one building, a rise of prices.",
        "How much may be built comes from the rule book of the plot tool: see the sheet there. "
        "This is a first look, not a valuation by a registered valuer."]
    d.more |= {"facts": {"worth.land": round(best.left)}}
    return d


def _steps(w: Worth) -> Drawing:
    """Does one floor more still pay?"""
    values = [c.left for c in w.steps]
    low, top = min([0.0, *values]), max([0.0, *values])
    span = (top - low) or 1.0
    wide, high = 24.0, 12.0
    step = wide / len(values)
    base = high * -low / span
    d = Drawing((-4.0, -2.4, wide + 2, high + 1.6), "Floor by floor", graph=True, colors={
        "BARS": 3, "WORDS": 7})
    best = max(range(len(values)), key=lambda n: (round(values[n]), -n))
    each = max(1, math.ceil(len(values) / 16))
    for n, v in enumerate(values):
        a, b = sorted((base, base + high * v / span))
        d.area(box(n * step + 0.1 * step, a, (n + 1) * step - 0.1 * step, max(b, a + 0.02)),
               "BARS", BAD if v < 0 else GOOD if n == best else PALE)
        if n % each == 0 or n == best:
            d.text(((n + 0.5) * step, b + 0.45), _lakh(v), "WORDS", 2.0, bold=n == best)
            d.text(((n + 0.5) * step, min(0.0, base) - 0.6), str(n + 1), "WORDS", 2.4)
    d.line([(0, base), (wide, base)], "WORDS", SOFT, 0.18)
    d.text((0, -1.7), f"Floors of {_name(w.cases[0]).lower()}, and what each height leaves for "
           "the land, Rs", "WORDS", 2.6, align="left", color=SOFT)
    d.check(None if best < len(values) - 1 else True, f"{best + 1} floor"
            f"{'s' if best else ''} leave most for the land", "" if best == len(values) - 1 else
            "More floors are allowed, but they do not pay at these prices")
    d.table("One floor more, Rs in lakh", ["Floors", "Built, sq m", "Left for land",
                                           "By the last floor"], [
        [n + 1, round(c.built), round(c.left / 1e5, 1), round(
            (c.left - (w.steps[n - 1].left if n else 0)) / 1e5, 1)]
        for n, c in enumerate(w.steps)], digits=1)
    d.notes += ["The cost of a sq m is taken the same for every height. Higher buildings cost "
                "more: lifts, fire safety, a stronger frame. Type a higher cost to see it."]
    return d
