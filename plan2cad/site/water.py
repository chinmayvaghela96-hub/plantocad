"""How much water a building needs in a day, and how large its two tanks have to be.

IS 1172:1993, 4.1 and Table 1, gives the litres for each person. SP 35 (S&T):1987 gives the tanks:
Table 16 (storage for each person), Table 17 (storage for flushing), 5.4.2.3 e (half a day to a day
above, at least half of that below) and D-6 (balance of what flows in and out, hour by hour).
"""

import math
import re
from dataclasses import dataclass, field

from shapely.geometry import Polygon, box

from ..model import DrawingError
from .details import Pane, compose
from .drawing import INK, SOFT, Drawing, number

# Litres for a person in a day, from and to, by the size of the town.
TOWNS = {
    "large": ("Town above 1 lakh people, with flushing", 150, 200),
    "middle": ("Town of 20,000 to 1 lakh people, with flushing", 100, 150),
    "small": ("Up to 20,000 people, without flushing", 70, 100),
    "ews": ("LIG or EWS homes in a large town", 135, 135),
}
FLUSH = 45  # of the litres at home, where the standard counts flushing in


@dataclass(frozen=True)
class Use:
    name: str
    each: str
    litres: float  # in a day
    store: float = 0  # litres in the upper tank for each, SP 35 Table 16; 0: not in the table


USES = {
    "office": Use("Offices", "person", 45, 35), "canteen": Use(
        "Offices with a canteen", "person", 45, 45),
    "school": Use("Day school", "person", 45, 25),
    "boarding": Use("Boarding school", "person", 135, 90),
    "hostel": Use("Hostel", "person", 135, 90), "hotel": Use("Hotel", "person", 180, 135),
    "restaurant": Use("Restaurant", "seat", 70), "cinema": Use("Cinema, hall", "seat", 15),
    "hospital": Use("Hospital with laundry", "bed", 340),
    "nurses": Use("Nurses' home, medical quarters", "person", 135, 135),
    "factory": Use("Factory without bathrooms", "person", 30),
    "bathing": Use("Factory with bathrooms", "person", 45),
}
LARGE_HOSPITAL = 100, 450  # more beds than this: litres for a bed

# What is drawn in each hour, in parts of the average hour: SP 35, Table 61.
DAY = (*[0.2] * 4, 0.4, 0.8, *[2.25] * 4, 1, 1, 0.6, 2.25, 0.7, 0.7, 0.7, 2.25, 0.9, 0.9, 0.7, 0.7,
       0.4, 0.2)
FREE = 0.15  # metres between the water and the top: SP 35, D-6.3
MOST = 1_000_000


@dataclass
class Wish:
    homes: int = 0
    people: float = 5  # in a home
    town: str = "large"
    litres: float = 0  # for a person in a day; 0: the lower figure of the standard
    toilets: int = 1  # water closets in a home
    others: list[tuple[str, int]] = field(default_factory=list)
    supply: str = "0-24"  # hours in which the town gives water
    pumping: str = "6-10, 14-18"
    days: float = 1  # of water in the lower tank
    fire: float = 0  # litres kept for fire
    reuse: bool = False  # treated water for flushing
    sewage: float = 80  # per cent of the water that leaves as sewage
    depth_below: float = 2.0  # of water, metres
    depth_above: float = 1.2


@dataclass
class Found:
    wish: Wish
    rows: list[tuple[str, float, str, float, float]]  # use, number, of what, litres each, litres
    residents: float
    rate: float
    range: tuple[float, float]  # litres a day at both ends of the standard
    total: float  # litres a day
    flushing: float
    reused: float
    fresh: float
    sewage: float
    above: float  # litres
    below: float
    why_above: list[tuple[str, float]]
    why_below: list[tuple[str, float]]
    pump: float  # litres an hour
    level_above: list[tuple[float, float]]  # hour, litres in the tank
    level_below: list[tuple[float, float]]


def hours(text: str, name: str) -> list[tuple[float, float]]:
    """“6-10, 14-18” as spans of the day; “22-2” goes over midnight."""
    out = []
    parts = [p for p in re.split(r"[,;]", text) if p.strip()]
    for part in parts:
        m = re.fullmatch(r"\s*(\d{1,2})(?:[:.](\d\d))?\s*(?:-|–|to)\s*(\d{1,2})(?:[:.](\d\d))?\s*",
                         part)
        if not m or int(m[2] or 0) > 59 or int(m[4] or 0) > 59:
            raise DrawingError(f"{name}: write the hours like 6-10, 14-18.")
        a, b = int(m[1]) + int(m[2] or 0) / 60, int(m[3]) + int(m[4] or 0) / 60
        if a > 24 or b > 24 or a == b:
            raise DrawingError(f"{name}: the hours go from 0 to 24.")
        out += [(a, b)] if a < b else [s for s in ((a, 24.0), (0.0, b)) if s[1] > s[0]]
    out.sort()
    if not out or len(out) > 24:
        raise DrawingError(f"{name}: write the hours like 6-10, 14-18.")
    if any(b > c + 1e-9 for (_, b), (c, _) in zip(out, out[1:])):
        raise DrawingError(f"{name}: two of the times lie over each other.")
    return out


def _by(t: float, spans: list[tuple[float, float]]) -> float:
    """Part of the day's water that has flowed until hour ``t``, evenly over the spans."""
    return sum(max(0.0, min(t, b) - a) for a, b in spans) / sum(b - a for a, b in spans)


def _drawn(t: float) -> float:
    n = min(int(t), 23)
    return (sum(DAY[:n]) + DAY[n] * (t - n)) / 24


def _balance(come, go, ticks: list[float], total: float) -> tuple[float, list]:
    """The least tank that never runs dry or over in a day like all others, and what is in it."""
    left = [(come(t) - go(t)) * total for t in ticks]
    low = min(left)
    return max(left) - low, [(t, v - low) for t, v in zip(ticks, left)]


def _number(value, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low <= value <= high:
        raise DrawingError(f"{name}: type a number from {low:g} to {number(high, 0)}.")
    return value


def solve(wish: Wish) -> Found:
    if wish.town not in TOWNS:
        raise DrawingError("Choose the size of the town from the list.")
    homes = _number(wish.homes, "Homes", 0, MOST)
    people = _number(wish.people, "People in a home", 0.5, 50)
    toilets = _number(wish.toilets, "Toilets in a home", 1, 20)
    _number(wish.litres, "Litres for a person", 0, 1000)
    _number(wish.days, "Days in the lower tank", 0, 15)
    _number(wish.fire, "Water for fire", 0, 5_000_000)
    _number(wish.sewage, "Share that leaves as sewage", 1, 100)
    _number(wish.depth_below, "Depth of water below", 0.5, 6)
    _number(wish.depth_above, "Depth of water above", 0.3, 5)
    _, low, high = TOWNS[wish.town]
    rate, residents = wish.litres or low, homes * people
    rows, other, stores = [], 0.0, []
    if homes:
        rows.append(("Homes", residents, "person", rate, residents * rate))
        stores.append(residents * 70)
    for key, count in wish.others:
        if key not in USES:
            raise DrawingError("Choose the other uses from the list.")
        use, count = USES[key], _number(count, USES[key].name, 0, MOST)
        if not count:
            continue
        each = LARGE_HOSPITAL[1] if key == "hospital" and count > LARGE_HOSPITAL[0] else use.litres
        rows.append((use.name, count, use.each, each, count * each))
        other += count * each
        stores.append(count * use.store or count * each / 2)
    total = sum(r[4] for r in rows)
    if total <= 0:
        raise DrawingError("Type how many homes there are, or how many people another use has.")

    counted = wish.town != "small"
    flushing = residents * min(FLUSH, rate) if counted else 0.0
    sewage = total * wish.sewage / 100
    reused = min(flushing, sewage) if wish.reuse else 0.0

    supply, pumping = hours(wish.supply, "Town water"), hours(wish.pumping, "Pumping")
    ticks = sorted({float(h) for h in range(25)} | {v for s in (*supply, *pumping) for v in s})
    need_above, above_line = _balance(lambda t: _by(t, pumping), _drawn, ticks, total)
    need_below, below_line = _balance(lambda t: _by(t, supply), lambda t: _by(t, pumping), ticks,
                                      total)
    why_above = [("Balance of pumping and use, hour by hour", need_above),
                 ("Storage by the number of people", sum(stores)),
                 ("Half a day's water", total / 2)]
    if homes and counted:
        why_above.append(("Storage for flushing the toilets of the homes",
                          homes * (270 + 180 * (toilets - 1))))
    above = max(v for _, v in why_above)
    why_below = [("Balance of town water and pumping, hour by hour", need_below),
                 ("Half of the upper tank", above / 2)]
    if wish.days:
        why_below.append((f"Water for {wish.days:g} day{'' if wish.days == 1 else 's'}",
                          total * wish.days))
    below = max(v for _, v in why_below) + wish.fire
    # The lines show the tanks as built: fullest at the top, the rest is the reserve.
    top = max(v for _, v in above_line)
    above_line = [(t, v + above - top) for t, v in above_line]
    top = max(v for _, v in below_line)
    below_line = [(t, v + below - top) for t, v in below_line]
    ends = (residents * low + other, residents * high + other)
    return Found(wish, rows, residents, rate, ends, total, flushing, reused, total - reused, sewage,
                 above, below, why_above, why_below, total / sum(b - a for a, b in pumping),
                 above_line, below_line)


def size(litres: float, depth: float) -> tuple[float, float]:
    """Inside length and width, half as long again as wide, up to the next 5 cm."""
    wide = math.ceil(math.sqrt(litres / 1000 / depth / 1.5) * 20 - 1e-9) / 20
    return math.ceil(litres / 1000 / depth / wide * 20 - 1e-9) / 20, wide


# --------------------------------------------------------------------------- #
# The sheets
# --------------------------------------------------------------------------- #

WALL, WATER, CONCRETE, EDGE = 0.2, "#cfe4f2", "#c9ced6", "#4b5663"
COLORS = {"A-WALL": 7, "P-WATR": 5, "TEXT": 7, "DIMENSIONS": 8, "P-PIPE": 1, "GRID": 9}


def _tank(litres: float, depth: float):
    long, wide = size(litres, depth)

    def plan(d: Drawing, x, y):
        inner = box(x + WALL, y + WALL, x + WALL + long, y + WALL + wide)
        d.area(box(x, y, x + long + 2 * WALL, y + wide + 2 * WALL).difference(inner), "A-WALL",
               CONCRETE, EDGE, 0.3)
        d.area(inner, "P-WATR", WATER)
        d.dim((x + WALL, y), (x + WALL + long, y), -d.mm(8))
        d.dim((x, y + WALL), (x, y + WALL + wide), d.mm(8))

    def section(d: Drawing, x, y):
        tall = depth + FREE
        inner = box(x + WALL, y + WALL, x + WALL + long, y + WALL + tall)
        d.area(box(x, y, x + long + 2 * WALL, y + tall + 2 * WALL).difference(inner), "A-WALL",
               CONCRETE, EDGE, 0.3)
        d.area(box(x + WALL, y + WALL, x + WALL + long, y + WALL + depth), "P-WATR", WATER)
        d.line([(x + WALL, y + WALL + depth), (x + WALL + long, y + WALL + depth)], "P-WATR",
               "#2f7fb0", 0.35)
        d.dim((x, y + WALL), (x, y + WALL + depth), d.mm(8))

    return long, wide, plan, section


def tanks(found: Found) -> Drawing:
    w, panes, rows = found.wish, [], []
    for name, litres, depth in (("Lower tank", found.below, w.depth_below),
                                ("Upper tank", found.above, w.depth_above)):
        long, wide, plan, section = _tank(litres, depth)
        if max(long, wide) > 200:
            raise DrawingError("One tank would be longer than 200 m. Give the water more depth, or "
                               "work out one building at a time.")
        panes += [Pane(f"{name}, plan", long + 2 * WALL, wide + 2 * WALL, plan),
                  Pane(f"{name}, section", long + 2 * WALL, depth + FREE + 2 * WALL, section)]
        rows.append([name, number(litres, 0), f"{long:.2f} x {wide:.2f}", f"{depth:.2f}",
                     f"{depth + FREE:.2f}"])
    out = compose("Water tanks", panes)
    out.colors = COLORS
    low, high = found.range
    out.check(None, f"{number(found.total, 0)} litres a day", "IS 1172:1993, 4.1 and Table 1" + (
        f". At both ends of the standard: {number(low, 0)} to {number(high, 0)} litres"
        if high > low else ""))
    if found.residents:
        least = TOWNS[w.town][1]
        out.check(found.rate >= least, f"{found.rate:g} litres for each person at home",
                  f"The standard asks for at least {least} here")
    out.check(found.above >= found.total / 2 - 1e-6, f"Upper tank {number(found.above, 0)} litres",
              f"{found.above / found.total:.2f} of a day's water. SP 35:1987, 5.4.2.3: half a day "
              "to a day. It is the largest of the figures in the table")
    out.check(found.below - w.fire >= found.above / 2 - 1e-6, f"Lower tank "
              f"{number(found.below, 0)} litres", "SP 35:1987, 5.4.2.3: at least half of the upper "
              "tank")
    if found.above > found.total * 1.0001:
        out.check(None, "The upper tank holds more than a day's water",
                  "Water that stands long goes stale: ask the engineer about a smaller one")
    if w.reuse and found.flushing:
        out.check(found.sewage >= found.flushing, f"Treated water for flushing: "
                  f"{number(found.reused, 0)} litres a day", "It needs its own pipes, tanks and a "
                  "treatment plant")
    out.table("Water in a day", ["Use", "Number", "Of", "Litres each", "Litres a day"], [
        [a, number(b, 0) if b == int(b) else number(b, 1), c, f"{d:g}", number(e, 0)]
        for a, b, c, d, e in found.rows] + [["Total", "", "", "", number(found.total, 0)]])
    out.table("Where it goes", None, [
        *([["Flushing at home, litres a day", number(found.flushing, 0)]]
          if found.flushing else []),
        *([["Of that from treated water", number(found.reused, 0)]] if w.reuse else []),
        ["Fresh water, litres a day", number(found.fresh, 0)],
        ["Fresh water, cubic metres a year", number(found.fresh * 365 / 1000, 0)],
        [f"Sewage at {w.sewage:g}%, litres a day", number(found.sewage, 0)],
        ["Pump, litres a minute", number(found.pump / 60, 0)]])
    out.table("Tanks", ["Tank", "Litres", "Inside, m", "Water, m", "Inside height, m"], rows)
    out.table("Upper tank: the largest counts", ["By", "Litres"],
              [[a, number(b, 0)] for a, b in found.why_above])
    out.table("Lower tank: the largest counts", ["By", "Litres"], [
        *[[a, number(b, 0)] for a, b in found.why_below],
        *([["Added for fire", number(w.fire, 0)]] if w.fire else [])])
    out.notes += [f"Assumed: {w.people:g} people in a home, and {w.sewage:g}% of the water leaves "
                  "as sewage. Change them if you know better figures.",
                  "Water for fire is only in here if you typed it: the fire officer and the "
                  "National Building Code decide how much. Gardens, pools and cooling towers are "
                  "not counted.",
                  "Walls of the tanks are drawn 200 mm thick. The structural engineer designs "
                  "them. A public health engineer has to check this sheet."]
    return out


def day(found: Found) -> Drawing:
    """What is in both tanks from midnight to midnight."""
    wide, high = 24.0, 6.0
    panels = (("Upper tank", found.above, found.level_above, 8.4),
              ("Lower tank", found.below, found.level_below, 0.0))
    d = Drawing((-1.6, -1.2, wide + 0.4, 8.4 + high + 1.0), "Through the day",
                colors=COLORS, graph=True)
    for name, full, line, y in panels:
        for h in range(0, 25, 2):
            d.line([(h, y), (h, y + high)], "GRID", "#dfe3e8", 0.1)
            d.text((h, y - 0.35), f"{h}:00", "TEXT", 2, color=SOFT)
        for part in (0, 0.25, 0.5, 0.75, 1):
            d.line([(0, y + part * high), (wide, y + part * high)], "GRID", "#dfe3e8", 0.1)
            d.text((-0.15, y + part * high), number(full * part, 0), "TEXT", 2, color=SOFT,
                   align="right")
        points = [(t, y + v / full * high) for t, v in line]
        d.area(Polygon([(0, y), *points, (wide, y)]).buffer(0), "P-WATR", WATER)
        d.line(points, "P-WATR", "#2f7fb0", 0.5)
        d.text((0, y + high + 0.45), f"{name}, litres in it", "TEXT", 2.8, color=INK, align="left",
               bold=True)
    d.table("Hours", None, [["Town water", found.wish.supply], ["Pumping", found.wish.pumping]])
    least = min(v for _, v in found.level_above)
    d.check(least >= -1e-6, f"The upper tank never runs dry: at least {number(max(least, 0), 0)} "
            "litres stay in it", "On a usual day, with the use through the day of SP 35, Table 61")
    d.notes += ["Every day is taken as the same. On a day without town water the lower tank has to "
                "do alone."]
    return d


def make(wish: Wish) -> list[Drawing]:
    found = solve(wish)
    return [tanks(found), day(found)]
