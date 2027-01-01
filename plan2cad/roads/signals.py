"""Signal timings for each part of the day, and one green wave along a road.

Seconds, metres and passenger car units (PCU) an hour. The rules used:

* Traffic that a width passes in an hour of green, its change with the slope, the cycle after
  Webster, lost time and effective green: IRC:SP:41-1994, 7.6.
* Green for people on foot (width at 1.2 m/s and 7 s), cycles in steps of 5 s and up to 120 s, at
  most 4 phases, joined signals within 1 km: IRC:93-1985, part II 14 and 22. The shortest green of
  10 s: the same, part IV 1.
* Average delay of a driver: Highway Capacity Manual 2000, chapter 16, uniform and incremental
  delay with random arrivals and fixed times. It stays finite when a road is overloaded.
* The green wave is the widest band in the sense of Morgan and Little (1964), found by looking at
  every offset of whole seconds, so no wider one exists for these greens and this speed.
"""

import math
import re
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import Polygon, box

from ..model import DrawingError
from ..site import lists
from ..site.drawing import INK, Drawing

WIDTHS = (3.0, 3.5, 4.0, 4.5, 5.0, 5.5)  # IRC:SP:41-1994, 7.6.1.1
PASSES = (1850, 1890, 1950, 2250, 2550, 2990)
WALK, READY, LEAST = 1.2, 7.0, 10  # m/s, s, s
STEP, PHASES, JOINED = 5, 4, 1000.0
MOST_ROWS, MOST_JUNCTIONS, MOST_PERIODS = 400, 20, 24
WAYS = {"": "", "-": "", "no": "", "side": "", "out": "out", "away": "out", "up": "out",
        "forward": "out", "in": "in", "back": "in", "down": "in", "towards": "in"}
WISHES = {"both": "The same both ways", "traffic": "More for the side with more traffic",
          "out": "Only in the direction of the distances", "in": "Only against them"}


@dataclass(frozen=True)
class Approach:
    name: str
    phase: int
    width: float
    slope: float = 0.0  # per cent, up towards the junction is positive
    walk: float = 0.0  # metres that people cross while this phase is green
    way: str = ""  # "out" or "in" along the road of the green wave
    flows: tuple[float, ...] = ()
    now: float | None = None  # green of today

    @property
    def passes(self) -> float:
        return saturation(self.width, self.slope)


@dataclass
class Junction:
    name: str
    at: float
    approaches: list[Approach] = field(default_factory=list)

    @property
    def phases(self) -> list[int]:
        return sorted({a.phase for a in self.approaches})


@dataclass(frozen=True)
class Wish:
    amber: int = 3
    red: int = 2  # all red after each amber
    lost: float = 2.0  # of a phase, by a slow start and in the amber. IRC:SP:41-1994, 7.6.2
    longest: int = 120
    cycle: int = 0  # 0: found
    speed: float = 40.0  # km/h, of the green wave
    favour: str = "both"
    minutes: float = 15.0  # how long the peak lasts, for the delay
    give: float = 10.0  # per cent more delay that a wider green wave may cost. Assumed


@dataclass
class Plan:
    """One junction in one period."""

    junction: Junction
    cycle: int
    greens: dict[int, int]
    least: dict[int, int]
    webster: float | None  # None: the traffic is more than any cycle passes
    load: dict[int, float]  # by the number of the approach: flow over what can pass
    delay: dict[int, float]
    queue: dict[int, float]
    wait: float
    today: float | None = None
    offset: int = 0  # start of the cycle, against that of the first junction


@dataclass
class Wave:
    cycle: int
    out: float  # seconds that pass every junction without a stop
    back: float
    out_from: float  # where the band leaves the first junction
    back_from: float  # and the last one
    offsets: list[int]  # starts of the cycles


@dataclass
class Period:
    name: str
    plans: list[Plan]
    wave: Wave | None = None
    others: list[tuple[int, float, float, float]] = field(default_factory=list)

    @property
    def wait(self) -> float:
        return _mean([(p.wait, _flow(p.junction, self._n)) for p in self.plans])

    _n: int = 0


@dataclass
class Found:
    wish: Wish
    junctions: list[Junction]
    periods: list[Period]


def saturation(width: float, slope: float = 0.0) -> float:
    """PCU that pass in an hour of green. IRC:SP:41-1994, 7.6.1.1 and 7.6.1.2."""
    if not 3 <= width <= 18:
        raise DrawingError("The rule covers approaches 3 to 18 m wide. Split a wider one in two.")
    if not -10 <= slope <= 10:
        raise DrawingError("Give a slope between -10 and 10 %.")
    base = 525 * width if width > 5.5 else float(np.interp(width, WIDTHS, PASSES))
    return base * (1 - 0.03 * slope)


def _flow(j: Junction, n: int) -> float:
    return sum(a.flows[n] for a in j.approaches)


def _mean(pairs: list[tuple[float, float]]) -> float:
    whole = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / whole if whole else 0.0


def delay(flow: float, passes: float, green: float, cycle: float, minutes: float = 15.0) -> float:
    """Average seconds that a driver loses. ``green`` is the effective one. HCM 2000, 16-9 ff."""
    share = green / cycle
    most = passes * share
    x, hours = flow / most, minutes / 60
    even = 0.5 * cycle * (1 - share) ** 2 / (1 - min(1.0, x) * share)
    return even + 900 * hours * (x - 1 + math.sqrt((x - 1) ** 2 + 4 * x / (most * hours)))


def least_green(j: Junction, phase: int) -> int:
    walk = max(a.walk for a in j.approaches if a.phase == phase)
    return max(LEAST, math.ceil(walk / WALK + READY - 1e-9) if walk else 0)


def _effective(green: float, w: Wish) -> float:
    return green + w.amber - w.lost


def _split(j: Junction, n: int, cycle: int, w: Wish) -> tuple[dict[int, int], float] | None:
    """Whole seconds of green that cost the drivers least, and their total delay."""
    phases = j.phases
    left = cycle - len(phases) * (w.amber + w.red)
    greens = {p: least_green(j, p) for p in phases}
    if left < sum(greens.values()):
        return None
    groups = {p: [(a.flows[n], a.passes) for a in j.approaches if a.phase == p] for p in phases}
    known: dict[tuple[int, int], float] = {}

    def cost(p: int, g: int) -> float:
        if (p, g) not in known:
            known[p, g] = sum(q * delay(q, s, _effective(g, w), cycle, w.minutes)
                              for q, s in groups[p] if q)
        return known[p, g]

    for _ in range(left - sum(greens.values())):
        best = max(phases, key=lambda p: cost(p, greens[p]) - cost(p, greens[p] + 1))
        greens[best] += 1
    better = len(phases) > 1
    while better:  # the cost has a small kink where a road is just full
        better = False
        for a in phases:
            for b in phases:
                for much in (1, 3, 8):
                    if a == b or greens[a] - much < least_green(j, a):
                        continue
                    was = cost(a, greens[a]) + cost(b, greens[b])
                    if cost(a, greens[a] - much) + cost(b, greens[b] + much) < was - 1e-9:
                        greens[a] -= much
                        greens[b] += much
                        better = True
    return greens, sum(cost(p, g) for p, g in greens.items())


def webster(j: Junction, n: int, w: Wish) -> float | None:
    """The cycle with the least delay. IRC:SP:41-1994, 7.6.3."""
    lost = len(j.phases) * (w.lost + w.red)
    y = sum(max(a.flows[n] / a.passes for a in j.approaches if a.phase == p) for p in j.phases)
    return (1.5 * lost + 5) / (1 - y) if y < 1 else None


def shortest(j: Junction, w: Wish) -> int:
    need = sum(least_green(j, p) + w.amber + w.red for p in j.phases)
    return STEP * math.ceil(need / STEP)


def _cycles(junctions: list[Junction], w: Wish) -> list[int]:
    need = {j.name: shortest(j, w) for j in junctions}
    worst = max(need, key=need.get)
    if need[worst] > w.longest:
        raise DrawingError(f"The people on foot and the shortest greens at {worst} need a cycle "
                           f"of {need[worst]} s, more than the {w.longest} s allowed.")
    if w.cycle and w.cycle < need[worst]:
        raise DrawingError(f"{worst} needs a cycle of at least {need[worst]} s.")
    return [w.cycle] if w.cycle else list(range(need[worst], w.longest + 1, STEP))


def timing(j: Junction, n: int, w: Wish, cycle: int = 0) -> Plan:
    """The best plan of one junction by itself, or for a cycle that is given."""
    tried = {c: _split(j, n, c, w) for c in ([cycle] if cycle else _cycles([j], w))}
    best = min((c for c in tried if tried[c]), key=lambda c: tried[c][1], default=None)
    if best is None:
        raise DrawingError(f"A cycle of {cycle} s is too short for {j.name}.")
    greens = tried[best][0]
    load, lost, queue = {}, {}, {}
    for k, a in enumerate(j.approaches):
        g, q = _effective(greens[a.phase], w), a.flows[n]
        load[k] = q * best / (a.passes * g)
        lost[k] = delay(q, a.passes, g, best, w.minutes)
        # What stands there when the last one of the red has started, and what never gets away.
        queue[k] = q * (best - g) / 3600 / max(1 - q / a.passes, 0.05) + max(
            0.0, q - a.passes * g / best) * w.minutes / 60
    plan = Plan(j, best, greens, {p: least_green(j, p) for p in j.phases}, webster(j, n, w), load,
                lost, queue, _mean([(lost[k], a.flows[n]) for k, a in enumerate(j.approaches)]))
    plan.today = _today(j, n, w)
    return plan


def _today(j: Junction, n: int, w: Wish) -> float | None:
    """The average delay with the greens of today and the same amber and red."""
    if any(a.now is None for a in j.approaches):
        return None
    green = {}
    for a in j.approaches:
        if green.setdefault(a.phase, a.now) != a.now:
            raise DrawingError(f"{j.name}, phase {a.phase}: its roads have different greens of "
                               "today. Give one green for each phase.")
    cycle = sum(green.values()) + len(green) * (w.amber + w.red)
    return _mean([(delay(a.flows[n], a.passes, _effective(a.now, w), cycle, w.minutes),
                   a.flows[n]) for a in j.approaches])


# The green wave -------------------------------------------------------------


def _starts(p: Plan, w: Wish) -> dict[int, int]:
    """When each phase begins in the cycle of its junction."""
    out, t = {}, 0
    for k in p.junction.phases:
        out[k] = t
        t += p.greens[k] + w.amber + w.red
    return out


def _main(p: Plan, way: str, w: Wish) -> tuple[int, int] | None:
    phases = {a.phase for a in p.junction.approaches if a.way == way}
    if len(phases) > 1:
        raise DrawingError(f"{p.junction.name}: the road of the green wave has more than one "
                           f"phase for “{way}”. Mark only the one that goes straight on.")
    return next(((_starts(p, w)[k], p.greens[k]) for k in phases), None)


def _remains(since: np.ndarray, green: int) -> np.ndarray:
    """How long it stays green, that many seconds after it turned green."""
    return np.where(since < green, green - since, 0)


def wave(plans: list[Plan], w: Wish, weights: tuple[float, float] = (1.0, 1.0)) -> Wave:
    """The widest bands. The plans stand in the order of the road and share a cycle."""
    cycle = plans[0].cycle
    first, last = plans[0].junction.at, plans[-1].junction.at
    pace = w.speed / 3.6
    ways = [(_main(p, "out", w), _main(p, "in", w)) for p in plans]
    offs = np.arange(cycle)
    # The band away starts at second 0 at the first junction. All offsets may turn together, so
    # this leaves nothing out. The band back leaves the last junction at any second.
    outs, backs, tables = [], [], []
    for p, (out, back) in zip(plans, ways):
        go, come = round((p.junction.at - first) / pace), round((last - p.junction.at) / pace)
        a = (_remains((go - offs - out[0]) % cycle, out[1]) if out else np.full(cycle, cycle))
        b = (_remains((offs[None] + come - offs[:, None] - back[0]) % cycle, back[1])
             if back else np.full((cycle, cycle), cycle))
        # Widest band back by its start, over the offsets that leave at least n s away.
        order = np.argsort(-a, kind="stable")
        best = np.maximum.accumulate(b[order], axis=0)
        count = (a[None] >= np.arange(cycle + 1)[:, None]).sum(1)
        tables.append(np.where(count[:, None] > 0, best[np.maximum(count - 1, 0)], -1))
        outs.append(a)
        backs.append(b)
    away = np.arange(cycle + 1)[:, None]
    back = np.min(tables, axis=0)
    both = np.minimum(away, back)
    if w.favour == "both":
        score = both * 1e4 + away + back
    elif w.favour == "traffic":
        score = weights[0] * away + weights[1] * back + 1e-6 * both
    else:
        score = (away * 1e4 + back) if w.favour == "out" else (back * 1e4 + away)
    score = np.where(back < 0, -1.0, score)
    n, start = np.unravel_index(int(np.argmax(score)), score.shape)
    need = back[n, start]
    chosen = []
    for a, b in zip(outs, backs):
        fits = (a >= n) & (b[:, start] >= need)
        chosen.append(int(np.argmax(np.where(fits, np.minimum(a, 999) + b[:, start], -1))))
    return _measure(plans, ways, chosen, int(start), w)


def _measure(plans, ways, offsets, start, w: Wish) -> Wave:
    """The bands that these offsets give, measured again from the greens themselves."""
    cycle, pace = plans[0].cycle, w.speed / 3.6
    first, last = plans[0].junction.at, plans[-1].junction.at
    got = []
    for way, begin in ((0, 0), (1, start)):
        before, after = cycle, cycle
        for p, both, o in zip(plans, ways, offsets):
            if not both[way]:
                continue
            far = p.junction.at - first if way == 0 else last - p.junction.at
            since = (begin + round(far / pace) - o - both[way][0]) % cycle
            stays = both[way][1] - since
            before, after = (min(before, since), min(after, stays)) if stays > 0 else (0, 0)
            if stays <= 0:
                break
        got.append((begin - before, before + after))
    zero = offsets[0]
    return Wave(cycle, float(got[0][1]), float(got[1][1]), float((got[0][0] - zero) % cycle),
                float((got[1][0] - zero) % cycle), [(o - zero) % cycle for o in offsets])


def _joined(junctions: list[Junction]) -> bool:
    return len(junctions) > 1 and all(any(a.way for a in j.approaches) for j in junctions)


def _worth(v: Wave, w: Wish, flows: list[float]) -> float:
    """The share of the cycle in which one can drive through."""
    if w.favour == "traffic":
        return (v.out * flows[0] + v.back * flows[1]) / max(sum(flows), 1) / v.cycle
    return {"both": min(v.out, v.back), "out": v.out, "in": v.back}[w.favour] / v.cycle


def solve(junctions: list[Junction], names: list[str], w: Wish = Wish()) -> Found:
    _valid(junctions, names, w)
    junctions = sorted(junctions, key=lambda j: j.at)
    periods = []
    for n, name in enumerate(names):
        if not _joined(junctions):
            periods.append(Period(name, [timing(j, n, w, w.cycle) for j in junctions], _n=n))
            continue
        flows = [sum(a.flows[n] for j in junctions for a in j.approaches if a.way == way)
                 for way in ("out", "in")]
        tried = {}
        for c in _cycles(junctions, w):
            plans = [timing(j, n, w, c) for j in junctions]
            tried[c] = plans, wave(plans, w, tuple(flows))
        # One cycle for all. The least delay, or a little more where the wave gets much wider.
        cost = {c: _mean([(p.wait, _flow(p.junction, n)) for p in plans])
                for c, (plans, _) in tried.items()}
        most = min(cost.values()) * (1 + w.give / 100) + 1e-9
        cycle = max((c for c in tried if cost[c] <= most),
                    key=lambda c: (_worth(tried[c][1], w, flows), -cost[c]))
        period = Period(name, *tried[cycle], _n=n)
        for p, o in zip(period.plans, period.wave.offsets):
            p.offset = o
        period.others = [(c, cost[c], wv.out, wv.back) for c, (_, wv) in tried.items()]
        periods.append(period)
    return Found(w, junctions, periods)


def _valid(junctions: list[Junction], names: list[str], w: Wish) -> None:
    if not junctions or not names:
        raise DrawingError("Give at least one junction and one period with traffic.")
    if len(junctions) > MOST_JUNCTIONS or len(names) > MOST_PERIODS:
        raise DrawingError(f"At most {MOST_JUNCTIONS} junctions and {MOST_PERIODS} periods at "
                           "one time.")
    if w.favour not in WISHES or not 5 <= w.speed <= 100 or not 2 <= w.amber <= 5 \
            or not 0 <= w.red <= 10 or not 0 <= w.lost <= w.amber + 5 \
            or not 30 <= w.longest <= 240 or not 1 <= w.minutes <= 120 \
            or not 0 <= w.give <= 100:
        raise DrawingError("Check the amber, the red, the speed and the longest cycle.")
    if w.cycle and (w.cycle % STEP or w.cycle > w.longest):
        raise DrawingError(f"Give a cycle in steps of {STEP} s, at most {w.longest} s.")
    places = [j.at for j in junctions]
    if len(junctions) > 1 and len(set(places)) < len(places):
        raise DrawingError("Two junctions stand at the same distance.")
    for j in junctions:
        if len(j.phases) < 2:
            raise DrawingError(f"{j.name} has one phase only. A signal needs at least two.")
        if len(j.phases) > 8:
            raise DrawingError(f"{j.name} has more than 8 phases.")
        for a in j.approaches:
            a.passes  # noqa: B018 - checks the width and the slope
            if len(a.flows) != len(names) or not all(0 <= q <= 20_000 for q in a.flows):
                raise DrawingError(f"{j.name}, {a.name}: give 0 to 20,000 PCU an hour for "
                                   "every period.")
            if not 0 <= a.walk <= 60 or a.now is not None and not 5 <= a.now <= 200:
                raise DrawingError(f"{j.name}, {a.name}: check the crossing width and the green "
                                   "of today.")
        if not any(any(a.flows) for a in j.approaches):
            raise DrawingError(f"{j.name} has no traffic.")


# Reading --------------------------------------------------------------------

HEADS = {
    "junction": r"(junction|signal|intersection)\b", "at": r"(at|distance|chainage)\b",
    "name": r"(road|approach|arm|from)\b", "phase": r"(phase|stage)\b", "width": r"width\b",
    "slope": r"(slope|gradient|grade)\b", "walk": r"(walk|on foot|people|pedestrians?|crossing)\b",
    "way": r"(way|direction|wave)\b", "now": r"(green )?(now|today|existing)\b",
}


def read(content: bytes, name: str) -> tuple[list[Junction], list[str]]:
    """One line for each road into a junction. Columns that are none of ours are the periods."""
    cells = next((c for c in lists.sheets(content, name).values()
                  if lists.rows(c, HEADS, ("name", "phase", "width")) is not None), None)
    if cells is None:
        raise DrawingError("The first line needs the headings Junction, At, Road, Phase and Width, "
                           "and one column for each period.")
    top = next(n for n in range(len(cells))
               if lists.rows([cells[n]], HEADS, ("name", "phase", "width")) is not None)
    # A heading is ours only once. What is left are the periods.
    left = {i: h.strip()[:24] for i, h in enumerate(cells[top]) if h.strip()}
    taken = set()
    for i, h in list(left.items()):
        key = next((k for k, how in HEADS.items() if k not in taken
                    and re.match(how, h, re.I)), None)
        if key:
            taken.add(key)
            del left[i]
    for h in left.values():  # a size with an unknown name must not pass for traffic
        if re.search(r"(\b(m|s|cm|mm|metres?|seconds?|lanes?|length|number|no|id|name)\.?|%)$", h,
                     re.I):
            raise DrawingError(f"The heading “{h}” is not known. The periods need names such as "
                               "Morning or 9 to 10.")
    if len(set(left.values())) < len(left):
        raise DrawingError("Two periods have the same name.")
    if not left:
        raise DrawingError("Add a column for each period, such as Morning, with the PCU an hour.")
    out: dict[str, Junction] = {}
    lines = [row for row in cells[top + 1:] if any(c.strip() for c in row)]
    if len(lines) > MOST_ROWS:
        raise DrawingError(f"Give at most {MOST_ROWS} roads.")
    found = lists.rows(cells[top:], HEADS, ("name", "phase", "width"))
    for n, (row, line) in enumerate(zip(found, lines), 1):
        def value(key: str, default: float | None, row=row, n=n):
            said = row.get(key, "")
            if not said:
                if default is None:
                    raise DrawingError(f"Road {n} of the list has no {key}.")
                return default
            return lists.number(said, key)

        j = row.get("junction") or "Junction"
        phase = value("phase", None)
        if phase != int(phase) or not 1 <= phase <= 20:
            raise DrawingError(f"Road {n} of the list: number the phases 1, 2, 3.")
        way = row.get("way", "").lower()
        if way not in WAYS:
            raise DrawingError(f"Road {n} of the list: write out, in or nothing for the way.")
        at = value("at", out[j].at if j in out else 0.0)
        here = out.setdefault(j, Junction(j[:40], at))
        if here.at != at:
            raise DrawingError(f"{j} stands at two distances.")
        flows = tuple(lists.number(line[i], h) if i < len(line) and line[i].strip() else 0.0
                      for i, h in left.items())
        here.approaches.append(Approach(
            row["name"][:40] or f"Road {len(here.approaches) + 1}", int(phase),
            value("width", None), value("slope", 0.0), value("walk", 0.0), WAYS[way], flows,
            value("now", math.nan)))
    for j in out.values():
        j.approaches = [Approach(**{**vars(a), "now": None}) if a.now is not None and
                        math.isnan(a.now) else a for a in j.approaches]
    return list(out.values()), list(left.values())


# Drawing --------------------------------------------------------------------

_TINTS = ("#3f8f6b", "#4b7fb5", "#b98235", "#8a6bb0", "#5c98a0", "#a8656f", "#7c8a3c", "#6b7480")


def draw(found: Found) -> Drawing:
    out = _bars(found)
    out.pages = [_diagram(found, p) for p in found.periods if p.wave]
    _tell(out, found)
    return out


def _bars(found: Found) -> Drawing:
    rows = [(p, plan) for p in found.periods for plan in p.plans]
    long, high = max(plan.cycle for _, plan in rows), 9.0
    top = len(rows) * high
    out = Drawing((-46, -9, long + 6, top + 5), "Signal timings", graph=True,
                  signs=["Traffic engineer"])
    for k in range(len({a.phase for j in found.junctions for a in j.approaches})):
        out.colors[f"PHASE-{k + 1}"] = (3, 5, 30, 6, 4, 1, 2, 8)[k % 8]
    for n, (period, plan) in enumerate(rows):
        y = top - (n + 1) * high + 1.5
        out.text((-3, y + 3), plan.junction.name, "NAMES", 2.6, align="right", bold=True)
        out.text((-3, y + 0.2), period.name, "NAMES", 2.2, align="right")
        begins = _starts(plan, found.wish)
        for k, phase in enumerate(plan.junction.phases):
            t, g = begins[phase], plan.greens[phase]
            out.area(box(t, y, t + g, y + 5), f"PHASE-{k + 1}", _TINTS[k % 8])
            out.area(box(t + g, y, t + g + found.wish.amber, y + 5), "AMBER", "#e2b33c")
            if found.wish.red:
                a = t + g + found.wish.amber
                out.area(box(a, y, a + found.wish.red, y + 5), "ALL-RED", "#b8433a")
            out.text((t + g / 2, y + 2.5), f"{g} s", "SECONDS", 2.4, color="#ffffff")
        out.text((plan.cycle + 1, y + 2.5), f"{plan.cycle} s", "SECONDS", 2.2, align="left")
    out.line([(0, -1), (long, -1)], "AXIS", INK, 0.2)
    for t in range(0, long + 1, 10):
        out.line([(t, -1), (t, -2)], "AXIS", INK, 0.2)
        out.text((t, -4), str(t), "AXIS", 2.0)
    out.text((long / 2, -7.5), "Seconds from the start of the cycle", "AXIS", 2.2)
    out.more["row"] = "signals"
    return out


def _diagram(found: Found, period: Period) -> Drawing:
    """Time to the right, the road upwards, and the band that meets no red."""
    w, wv, plans = found.wish, period.wave, period.plans
    span = 3 * wv.cycle
    first, last = plans[0].junction.at, plans[-1].junction.at
    k = 0.62 * span / (last - first)
    out = Drawing((-0.24 * span, -0.12 * span, 1.04 * span, 0.7 * span),
                  f"Green wave, {period.name}", graph=True, signs=["Traffic engineer"])
    out.colors |= {"BAND-AWAY": 3, "BAND-BACK": 5, "RED": 1}
    frame = box(0, -0.02 * span, span, 0.64 * span)
    ride = (last - first) / (w.speed / 3.6)
    y0, y1 = 0.0, (last - first) * k
    for wide, begin, a, b, layer, tint in (
            (wv.out, wv.out_from, y0, y1, "BAND-AWAY", "#7cc4a0"),
            (wv.back, wv.back_from, y1, y0, "BAND-BACK", "#86b2dc")):
        if not wide:
            continue
        for turn in range(-2 - int(ride // wv.cycle), 4):
            t = begin + turn * wv.cycle
            band = Polygon([(t, a), (t + wide, a), (t + wide + ride, b), (t + ride, b)])
            for part in shapely.get_parts(band.intersection(frame)):
                if part.geom_type == "Polygon" and part.area > 0:
                    out.area(part, layer, tint, alpha=0.55)
    for p in plans:
        y = (p.junction.at - first) * k
        out.text((-3, y), p.junction.name, "NAMES", 2.4, align="right", bold=True)
        out.text((-3, y - out.mm(3.4)), f"{p.junction.at:g} m, starts at {p.offset} s", "NAMES",
                 1.9, align="right")
        for way, side in (("out", 1), ("in", -1)):
            main = _main(p, way, w)
            if not main:
                continue
            red = wv.cycle - main[1]
            for turn in range(-2, 5):
                t = p.offset + main[0] + main[1] + turn * wv.cycle
                a, b = max(0, t), min(span, t + red)
                if b > a:
                    h = out.mm(0.55) * side
                    out.line([(a, y + h), (b, y + h)], "RED", "#b8433a", 0.7)
    for t in range(0, span + 1, 30):
        out.line([(t, -0.035 * span), (t, -0.045 * span)], "AXIS", INK, 0.2)
        out.text((t, -0.065 * span), str(t), "AXIS", 2.0)
    out.text((span / 2, -0.1 * span), "Seconds. Red lines: the signal is red, above for the way "
             "up the page, below for the way down", "AXIS", 2.1)
    out.table("Offsets", ["Junction", "At m", "Its cycle starts, s"],
              [[p.junction.name, p.junction.at, p.offset] for p in plans])
    if len(period.others) > 1:
        out.table("Other cycles", ["Cycle s", "Lost by a driver s", "Wave away s", "Wave back s"],
                  [[c, d, int(a), int(b)] for c, d, a, b in period.others], digits=1)
        out.notes.append(f"Chosen: the widest wave, as a share of the cycle, that costs at most "
                         f"{w.give:g} % more delay than the best cycle.")
    out.notes.append(f"The bands are drawn at {w.speed:g} km/h with a cycle of {wv.cycle} s.")
    return out


def _tell(out: Drawing, found: Found) -> None:
    w = found.wish
    full = [(p.name, q.junction.name, q.junction.approaches[k].name, x) for p in found.periods
            for q in p.plans for k, x in q.load.items() if x > 0.9]
    over = [f for f in full if f[3] > 1]
    out.check(not over, "Every road gets through" if not over else
              f"{len(over)} {'road has' if len(over) == 1 else 'roads have'} more traffic than "
              "can pass", "; ".join(f"{j}, {a}, {p}: {100 * x:.0f} %" for p, j, a, x in over[:5]))
    if len(full) > len(over):
        out.check(None, f"{len(full) - len(over)} roads are more than 90 % full", "; ".join(
            f"{j}, {a}, {p}: {100 * x:.0f} %" for p, j, a, x in full if x <= 1))
    many = [j.name for j in found.junctions if len(j.phases) > PHASES]
    if many:
        out.check(None, f"More than {PHASES} phases at {', '.join(many)}",
                  "IRC:93-1985 prefers at most 4.")
    for p in found.periods:
        before = [(q.today, _flow(q.junction, p._n)) for q in p.plans]
        then = f", {_mean(before):.0f} s with the greens of today" if all(
            t is not None for t, _ in before) else ""
        out.check(None, f"{p.name}: a driver loses {p.wait:.0f} s at a signal on average{then}")
        if p.wave:
            v = p.wave
            out.check(None if min(v.out, v.back) <= 0 else True,
                      f"{p.name}: green wave of {v.out:.0f} s away and {v.back:.0f} s back",
                      f"In a cycle of {v.cycle} s at {w.speed:g} km/h. The band says who can drive "
                      "through, not how many do.")
    if any(p.wave for p in found.periods):
        far = [(a.name, b.name) for a, b in zip(found.junctions, found.junctions[1:])
               if b.at - a.at > JOINED]
        if far:
            out.check(None, "More than 1 km between " + "; ".join(f"{a} and {b}" for a, b in far),
                      "IRC:93-1985 joins signals up to 1 km apart. Farther on, the vehicles have "
                      "spread out.")
    out.table("Signal plans", ["Period", "Junction", "Cycle s", "Starts at s", "Phase", "For",
                               "Green s", "Amber s", "All red s", "Least green s"],
              [[p.name, q.junction.name, q.cycle, q.offset, k, ", ".join(
                  a.name for a in q.junction.approaches if a.phase == k), g, w.amber, w.red,
                q.least[k]] for p in found.periods for q in p.plans for k, g in q.greens.items()])
    out.tables[-1]["wide"] = True
    out.table("Roads", ["Period", "Junction", "Road", "PCU an hour", "Can pass", "Full %",
                        "Lost by a driver s", "Queue, PCU"],
              [[p.name, q.junction.name, a.name, a.flows[p._n],
                round(a.flows[p._n] / q.load[k]) if q.load[k] else
                round(a.passes * _effective(q.greens[a.phase], w) / q.cycle),
                100 * q.load[k], q.delay[k], q.queue[k]]
               for p in found.periods for q in p.plans
               for k, a in enumerate(q.junction.approaches)])
    out.tables[-1]["wide"] = True
    out.notes += [
        "What a width can pass, the slope, the lost time: IRC:SP:41-1994. Green for people on "
        "foot, steps of 5 s: IRC:93-1985. Delay: Highway Capacity Manual 2000.",
        f"Amber {w.amber} s, all red {w.red} s and {w.lost:g} s lost in each phase, a peak of "
        f"{w.minutes:g} minutes. Change them to what is used here.",
        "Right turns that must find a gap in the opposite traffic are not reduced. Give them a "
        "line and a phase of their own, or count them for more PCU.",
        "The delay counts vehicles that arrive at any time and is a careful figure: simulated "
        "vehicles lost 7 to 20 % less. It does not show the gain of the "
        "green wave. The queue is that at the end of red, vehicles that come late included.",
        "The method uses counts and does not see driving without lanes, buses that stop or parked "
        "vehicles. Look at the junction after the change and adjust.",
    ]
