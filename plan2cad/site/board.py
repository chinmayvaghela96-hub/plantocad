"""Load, wires, breakers, phases and the distribution board of a home.

Demand: SP 30:2011 (National Electrical Code), Part 1, 5.5 and Table 2, individual household.
Wires: smallest sizes from its Table 1, currents from IS 3961 (Part 5):1968, Tables 1 and 8, for
two single PVC copper wires in a conduit; resistance from IS 8130:1984, Table 2. Phases of the
supply: Gujarat Electricity Supply Code 2015, 3.2.
"""

import math
from dataclasses import dataclass, field

from shapely.geometry import box

from ..model import DrawingError
from .drawing import INK, SOFT, Drawing, number

VOLTS = 230.0
FACTOR = 0.9  # power factor: assumed
AIR = 45  # degrees around the wires: assumed for a Gujarat summer
# Square millimetres: amperes of two wires (one phase) and of four wires (three phases) in a
# conduit at 40 degrees behind a coarse fuse, and ohms for a kilometre at 20 degrees.
WIRES = {1.5: (13, 11, 12.1), 2.5: (18, 16, 7.41), 4: (24, 20, 4.61), 6: (31, 25, 3.08),
         10: (42, 35, 1.83), 16: (57, 48, 1.15), 25: (71, 60, 0.727), 35: (91, 77, 0.524),
         50: (120, 100, 0.387)}
CLOSE = 1.23  # a miniature circuit-breaker acts sooner than a coarse fuse
WARM = {25: 1.22, 30: 1.15, 35: 1.08, 40: 1.0, 45: 0.91, 50: 0.82}
HOT = 1.2  # resistance at 70 degrees against 20: IS 8130, clause 6.3
BREAKERS = (6, 10, 16, 20, 25, 32, 40, 50, 63, 80, 100, 125)
DROP_FINAL, DROP_ALL = 3.0, 4.0  # percent: SP 30, Part 1, 5.3 and 4.8
SINGLE = 6000  # watts connected, up to which Gujarat gives one phase
CEILING = 3.0  # metres to the slab, where the conduits run, unless the page says otherwise
BOARD_AT, SWITCH_AT = 1.6, 1.25
AT = {"light": CEILING, "fan": CEILING, "exhaust": 2.1, "socket": 0.23, "power": 0.23, "ac": 2.2,
      "geyser": 1.8}
RED, YELLOW, BLUE = "#b3261e", "#b08900", "#1f4fa3"
PHASES = {"R": RED, "Y": YELLOW, "B": BLUE}


def amps(watts: float) -> float:
    return watts / VOLTS / FACTOR


def carries(size: float, phases: int = 1, air: int = AIR) -> float:
    return WIRES[size][0 if phases == 1 else 1] * CLOSE * WARM[air]


def lost(size: float, current: float, metres: float) -> float:
    """Percent of the voltage lost there and back on one phase."""
    return 100 * 2 * WIRES[size][2] * HOT * metres / 1000 * current / VOLTS


def breaker(current: float) -> int:
    got = next((b for b in BREAKERS if b >= current - 1e-9), 0)
    if not got:
        raise DrawingError("More than 125 A on one board: this supply needs its own design.")
    return got


def wire(protect: float, current: float, metres: float, least: float = 1.5,
         phases: int = 1) -> float:
    """The smallest wire that its breaker protects and that keeps the voltage up."""
    for size in WIRES:
        if size >= least and carries(size, phases) >= protect and (
                lost(size, current, metres) <= DROP_FINAL):
            return size
    raise DrawingError("No wire up to 50 sq mm is enough: put a second board nearer.")


def largest(currents: list[float], rest: float = 0.4) -> float:
    """All of the largest and a share of every other: Table 2, ix and x, for one household."""
    c = sorted(currents, reverse=True)
    return c[0] + rest * sum(c[1:]) if c else 0.0


def demand(lights: float, circuits: list[float], points: list[float], heaters: float) -> dict:
    """Amperes that run at once. Lights and fans 66 percent; socket circuits and single points the
    largest and 40 percent of the others; water heaters with a thermostat all of it."""
    out = {"Lights and fans": (lights, 0.66 * lights), "Power sockets": (
        sum(circuits), largest(circuits)), "Small sockets and AC": (sum(points), largest(points)),
        "Water heaters": (heaters, heaters)}
    return {k: v for k, v in out.items() if v[0] > 0}


@dataclass
class Way:
    """One way of the board: a circuit from ``wiring.circuits`` with its wire and breaker."""

    name: str
    rooms: list[str]
    points: int
    watts: int
    amps: float
    metres: float  # to its farthest point
    wire: float
    breaker: int
    loss: float
    phase: str = "R"


@dataclass
class Board:
    ways: list[Way]
    parts: dict  # of the demand
    connected: int
    phases: int
    each: dict[str, float]  # amperes at once on every phase
    main: int
    feed: float
    split: list[str] = field(default_factory=list)  # rooms with sockets on two phases


def _far(a, b, up: float, down: float) -> float:
    """Up the wall, along the walls below the slab, and down again."""
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + up + down


def _length(w, spot, supply, tall: float) -> float:
    if supply is None or w.board is None:
        return 0.0
    drop = abs(tall - min(AT[spot.kind], tall))
    if spot.kind in ("light", "fan", "exhaust"):  # by way of the switch
        return _far(supply.at, w.board.at, tall - BOARD_AT, tall - SWITCH_AT) + _far(
            w.board.at, spot.at, tall - SWITCH_AT, drop)
    return _far(supply.at, spot.at, tall - BOARD_AT, drop)


def solve(wired: list, supply, lines: list[dict], watts: dict, tall: float = CEILING) -> Board:
    if not lines:
        raise DrawingError("There is nothing to wire on this floor.")
    ways = []
    for c in lines:
        mine = [(w, s) for w in wired for s in _own(c, w)]
        far = max((_length(w, s, supply, tall) for w, s in mine), default=0.0)
        now = amps(c["watts"])
        protect = max(breaker(now), int(c["breaker"].split()[0]))
        size = wire(protect, now, far, float(c["wire"]))
        ways.append(Way(c["name"], c["rooms"], c["points"], c["watts"], now, far, size, protect,
                        lost(size, now, far)))
    spots = [s for w in wired for s in w.spots]
    parts = _demand(spots, ways, watts)
    connected = sum(w.watts for w in ways)
    phases = 1 if connected <= SINGLE else 3
    split = _phases(ways, wired) if phases == 3 else []
    each = {p: sum(v[1] for v in _demand(
        [s for w in wired for x in ways if x.phase == p for s in _own({"name": x.name}, w)],
        [x for x in ways if x.phase == p], watts).values())
        for p in ("RYB" if phases == 3 else "R")}
    most = max(each.values())
    main = breaker(most)
    feed = next((s for s in WIRES if s >= 2.5 and carries(s, phases) >= main), None)
    if feed is None:
        raise DrawingError("The supply needs more than 50 sq mm: it needs its own design.")
    return Board(ways, parts, connected, phases, each, main, feed, split)


def _own(c: dict, w) -> list:
    """The points of one circuit in one room."""
    if c["name"][0] == "L":
        return [s for s in w.spots if s.kind in ("light", "fan", "exhaust", "socket")] \
            if w.light == c["name"] else []
    if c["name"] not in w.power:
        return []
    big = [s for s in w.spots if s.kind == "power"]
    groups = [big[i:i + 2] for i in range(0, len(big), 2)] + [
        [s] for s in w.spots if s.kind in ("ac", "geyser")]
    return groups[w.power.index(c["name"])]


def _demand(spots: list, ways: list[Way], watts: dict) -> dict:
    load = {k: amps(v) for k, v in watts.items()}
    special = sum(s.kind in ("ac", "geyser") for s in spots)
    power = [w.amps for w in ways if w.name[0] == "P"]
    # A power circuit is one of sockets when it is not the only point of an AC or a heater.
    for s in spots:
        if s.kind in ("ac", "geyser"):
            power.remove(min(power, key=lambda a: abs(a - load[s.kind])))
    assert len(power) + special == sum(w.name[0] == "P" for w in ways)
    return demand(sum(load[s.kind] for s in spots if s.kind in ("light", "fan", "exhaust")), power,
                  [load[s.kind] for s in spots if s.kind in ("socket", "ac")],
                  sum(load[s.kind] for s in spots if s.kind == "geyser"))


def _phases(ways: list[Way], wired: list) -> list[str]:
    """Share the circuits out, the largest first, each to the phase with least on it. All power
    circuits of a room stay on one phase (SP 30, Part 3, 6.1.6) where that keeps the balance."""
    rooms: dict[str, list[Way]] = {}
    for w in wired:
        mine = [x for x in ways if x.name in w.power]
        if mine:
            rooms.setdefault(mine[0].name, []).extend(mine)
    groups = [*rooms.values(), *([x] for x in ways if x.name[0] == "L")]

    def share(groups) -> tuple[float, dict]:
        on, put = dict.fromkeys("RYB", 0.0), {}
        for g in sorted(groups, key=lambda g: -sum(x.watts for x in g)):
            p = min("RYB", key=lambda p: on[p])
            on[p] += sum(x.watts for x in g)
            put |= {x.name: p for x in g}
        return max(on.values()) - min(on.values()), put

    whole, alone = share(groups), share([[x] for x in ways])
    # Only a clearly better balance is worth two phases in one room.
    put = whole[1] if whole[0] <= alone[0] + 0.15 * sum(x.watts for x in ways) else alone[1]
    for x in ways:
        x.phase = put[x.name]
    return [w.room.name for w in wired if len({
        *(put[n] for n in w.power), *([put[w.light]] if w.light and any(
            s.kind == "socket" for s in w.spots) else [])}) > 1]


def sheet(b: Board) -> Drawing:
    """The board as one line: supply, meter, breakers, and a way for every circuit."""
    n = len(b.ways) + (3 if b.phases == 3 else 1)
    step, wide = 1.0, max(n, 9) * 1.0
    d = Drawing((-1.6, -4.9, wide + 0.6, 6.3), "Distribution board",
                colors={"E-BORD": 5, "E-POWR": 1, "E-WIRE": 8, "TEXT": 7}, graph=True)
    x, many = wide / 2 - 0.5, "three phases and neutral" if b.phases == 3 else "phase and neutral"

    def boxed(y, title, words):
        d.area(box(x - 0.45, y - 0.32, x + 0.45, y + 0.32), "E-BORD", "#ffffff", INK, 0.3)
        d.text((x, y), title, "TEXT", 2.4, bold=True)
        d.text((x + 0.65, y), words, "TEXT", 2.3, color=INK, align="left")

    d.line([(x, 5.9), (x, 0.9)], "E-WIRE", INK, 0.5)
    d.text((x + 0.65, 5.8), f"Supply {'400/' if b.phases == 3 else ''}230 V, {many}", "TEXT", 2.3,
           align="left")
    boxed(4.7, "kWh", "Meter of the electricity company")
    boxed(3.4, f"{b.main} A", f"Main breaker, {4 if b.phases == 3 else 2} poles. Wires to it "
          f"{b.feed:g} sq mm copper")
    leak = next(s for s in (25, 40, 63, 80, 100, 125) if s >= b.main)
    boxed(2.1, "RCCB", f"Earth leakage breaker, {leak} A. SP 30:2011, Part 3, 14.2 h")
    d.line([(0, 0.9), (max(len(b.ways) - 1, 1) * step, 0.9)], "E-BORD", INK, 0.9)
    spare = ["R"] if b.phases == 1 else list("RYB")
    for i, w in enumerate([*b.ways, *spare]):
        way = isinstance(w, Way)
        phase, at = w.phase if way else w, i * step
        color = PHASES[phase] if b.phases == 3 else INK
        d.line([(at, 0.9), (at, -1.2)], "E-WIRE", color, 0.4, dash=not way)
        d.area(box(at - 0.36, -0.3, at + 0.36, 0.3), "E-BORD", "#ffffff", color, 0.3)
        d.text((at, 0), f"{w.breaker} A" if way else "spare", "TEXT", 2.0)
        if b.phases == 3:
            d.text((at + 0.14, 0.6), phase, "TEXT", 2.0, color=color, align="left", bold=True)
        if way:
            d.text((at, -1.45), w.name, "TEXT", 2.3, bold=True)
            d.text((at + 0.06, -1.75), f"{w.wire:g} sq mm, {_short(w.rooms)}", "TEXT", 1.9,
                   turn=90, color=SOFT, align="right")
    if spare:
        d.line([(0, 0.9), ((n - 1) * step, 0.9)], "E-BORD", INK, 0.9)
    _judge(d, b)
    return d


def _short(rooms: list[str]) -> str:
    text = ", ".join(rooms)
    return text if len(text) <= 34 else f"{rooms[0]} and {len(rooms) - 1} more"


def _judge(d: Drawing, b: Board) -> None:
    run = sum(v[1] for v in b.parts.values())
    d.check(True, f"{number(b.connected / 1000, 1)} kW connected: supply with "
            f"{'one phase' if b.phases == 1 else 'three phases'}",
            "Gujarat Electricity Supply Code 2015, 3.2: one phase up to 6 kW. The electricity "
            "company decides")
    worst = max(b.ways, key=lambda w: w.loss)
    d.check(True, f"Voltage lost on the way: at most {number(worst.loss, 1)} percent, on circuit "
            f"{worst.name}", f"Kept to {DROP_FINAL:g} percent here, {DROP_ALL:g} percent with the "
            "wires before the board. SP 30:2011, Part 1, 4.8 and 5.3")
    lights = sum(w.name[0] == "L" for w in b.ways)
    d.check(lights > 1 or None, f"{lights} light {'circuit' if lights == 1 else 'circuits'}",
            "SP 30:2011, Part 3, 6.1.7 recommends at least two in a home")
    if b.phases == 3:
        high, low = max(b.each.values()), min(b.each.values())
        d.check(high - low <= 0.35 * high or None, "Phases carry " + ", ".join(
            f"{p} {number(v, 1)} A" for p, v in b.each.items()), "As even as whole circuits allow")
        if b.split:
            d.check(None, f"Sockets on two phases in {', '.join(b.split[:4])}",
                    "SP 30:2011, Part 3, 6.1.6: better one phase for a room, or 2 m between them")
    rows = [[k, number(a, 1), number(v, 1)] for k, (a, v) in b.parts.items()]
    d.table("Load, amperes at 230 V", ["Part", "All of it", "At once"], [
        *rows, ["Together", number(sum(v[0] for v in b.parts.values()), 1), number(run, 1)]])
    head = ["Way", "Rooms", "W", "A", "Breaker", "Wire, sq mm", "Metres", "Loss, %"]
    d.table("Ways of the board", head + (["Phase"] if b.phases == 3 else []), [
        [w.name, ", ".join(w.rooms), w.watts, number(w.amps, 1), f"{w.breaker} A", f"{w.wire:g}",
         number(w.metres, 1), number(w.loss, 1)] + ([w.phase] if b.phases == 3 else [])
        for w in b.ways])
    full = max(sum(w.amps for w in b.ways if w.phase == p) for p in b.each)
    d.table("Board", None, [
        ["Main breaker", f"{b.main} A"], ["Bars of the board, at least", f"{math.ceil(full)} A"],
        ["Ways in use", len(b.ways)], ["Spare ways", 3 if b.phases == 3 else 1]])
    d.notes += [
        "What runs at once: SP 30:2011 Table 2 for one household. Lights 66 percent; the largest "
        "socket circuit and 40 percent of the others; water heaters in full.",
        "Wires: single PVC copper wires, one circuit in each conduit, IS 3961 (Part 5):1968, at "
        f"{AIR} degrees. Several circuits in one conduit need thicker wires.",
        f"Assumed: power factor {FACTOR:g}, conduits run below the slab along the walls. The wires "
        "from the meter are not checked for length. Short-circuit current, the type of breaker "
        "and the earthing are not worked out.",
        "The National Electrical Code was revised after 2011; that edition was not at hand. A "
        "licensed electrical engineer must check this sheet before work starts."]


__all__ = ["AIR", "Board", "Way", "breaker", "carries", "demand", "largest", "lost", "sheet",
           "solve", "wire"]
