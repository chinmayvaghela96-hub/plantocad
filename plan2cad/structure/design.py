"""Concrete frame of a building: loads, earthquake, and the size and steel of every member.

Loads by IS 875-1 and -2, earthquake by IS 1893-1:2016 with its amendments, members by IS 456 and
the ductile rules of IS 13920:2016. A first design for an engineer to check and sign, never the
last one. Units outside the sections: m, kN. Sections are handed on in mm and N.
"""

import math
from dataclasses import dataclass, field, replace
from itertools import product

import numpy as np

from ..model import DrawingError
from . import concrete as rc
from .frame import PARTS, Beam, Column, Floor, Frame, along

CONCRETE = 25.0  # kN/cu m, IS 875-1
BRICK = 20.0
PLASTER = 0.6  # kN/sq m of wall, both faces
RAILING = 1.5  # kN/m round a balcony
ZONES = {"II": 0.10, "III": 0.16, "IV": 0.24, "V": 0.36}
LEAST = {"II": 0.007, "III": 0.011, "IV": 0.016, "V": 0.024}  # of the weight, table 7
SOILS = {"hard": (0.40, 1.0), "medium": (0.55, 1.36), "soft": (0.67, 1.67)}
MORE_SOIL = {"hard": 1.5, "medium": 1.25, "soft": 1.0}  # pressure in an earthquake, table 1
DUCTILE = 5.0  # R of a special moment resisting frame
DRIFT = 0.004  # of the height of a storey
LINKED = 0.02  # stiffness left to a short beam that would only draw shear
SHORT = 2.4  # m, a beam that may become such a link
STRONG = 1.4  # columns against beams at a joint, 7.2.1 of IS 13920
COVER, LINK = 25.0, 10.0  # of beams, mm; the link is 8, 10 or 12 and 10 is set aside for it
SIDE_COVER = 40.0  # of columns
SPACING = (60, 70, 75, 80, 90, 100, 110, 125, 150, 175, 200, 225, 250, 275, 300)
ROUNDS = 40


class TooMuch(DrawingError):
    """No sensible section carries this."""


class Weak(Exception):
    """No bars of one size do for a run of beams."""

    def __init__(self, run: int, why: str):
        super().__init__(run, why)
        self.run, self.why = run, why


@dataclass(frozen=True)
class Wish:
    floors: int = 4  # slabs above the ground, the roof included
    high: float = 3.0
    deep: float = 1.5  # from the plinth to the top of the footings
    zone: str = "III"
    soil: str = "medium"
    bearing: float = 150.0  # kN/sq m that the soil safely takes
    importance: float = 1.2
    infill: bool = True  # brick walls in the frames
    finish: float = 1.0  # kN/sq m on every slab
    roof_finish: float = 2.0
    roof_live: float = 1.5
    parapet: float = 1.0  # m of wall round the roof
    fck: float = 25.0
    fy: float = 500.0


@dataclass(frozen=True)
class Panel:
    """A slab between beams on all four sides."""

    x0: float
    y0: float
    x1: float
    y1: float
    live: float = 2.0
    more: float = 0.0  # kN/sq m beside the slab and its finish, like a sunk floor or light walls

    @property
    def sides(self):
        a, b = self.x1 - self.x0, self.y1 - self.y0
        return min(a, b), max(a, b)


@dataclass
class Layout:
    joints: np.ndarray
    beams: list  # (joint, joint)
    walls: list  # thickness in m of the wall on each beam, 0 for none
    panels: list
    columns: list  # joints with a column
    edge: list = field(default_factory=list)  # beams along the outline
    hung: list = field(default_factory=list)  # sq m of balcony that hang on a metre of each beam
    reach: float = 0.0  # how far the deepest of them stands out
    loose: list = field(default_factory=list)  # balconies that touch no beam
    others: int = 0  # further buildings on the same sheet
    through: dict = field(default_factory=dict, repr=False)  # at joints without a column
    found: dict = field(default_factory=dict, repr=False)  # slabs beside each beam

    def __post_init__(self):
        self.joints = np.asarray(self.joints, float)
        # Every beam runs to the right or up, so that the pieces of a long one follow each other.
        self.beams = [(a, b) if (self.joints[b] - self.joints[a]).sum() > 0 else (b, a)
                      for a, b in self.beams]
        if not self.edge:
            self.edge = [len(self._beside(n)) < 2 for n in range(len(self.beams))]
        self.hung = self.hung or [0.0] * len(self.beams)

    def runs(self) -> list:
        """Beams that act as one: straight on from column to column, or to where the line ends.

        Where two beams cross without a column the one with the shorter way between its columns
        runs through and the other one rests on it.
        """
        stands, after, before = set(self.columns), {}, {}
        way, long = [], []
        for n, (a, b) in enumerate(self.beams):
            d = np.abs(self.joints[b] - self.joints[a])
            way.append(int(d[1] > d[0]))
            long.append(float(d.sum()))
            after[a, way[n]] = before[b, way[n]] = n

        def reach(j, w):
            """How far the next columns are apart on a line through a joint."""
            total = 0.0
            for step, end in ((after, 1), (before, 0)):
                at = j
                while at not in stands:
                    if (at, w) not in step:
                        return math.inf
                    n = step[at, w]
                    total += long[n]
                    at = self.beams[n][end]
            return total

        through = {}
        for j in range(len(self.joints)):
            if j not in stands:
                both = [w for w in (0, 1) if (j, w) in after and (j, w) in before]
                if both:
                    through[j] = min(both, key=lambda w: reach(j, w))
        follows = {after[j, w] for j, w in through.items()}
        out = []
        for n in range(len(self.beams)):
            if n in follows:
                continue
            run = [n]
            while through.get(b := self.beams[run[-1]][1]) == way[n]:
                run.append(after[b, way[n]])
            out.append(run)
        self.through = through
        return out

    def _beside(self, n: int) -> list:
        """(panel, distance of the beam's start from a corner of that side, way, side) of slabs."""
        if n in self.found:
            return self.found[n]
        a, b = (self.joints[j] for j in self.beams[n])
        out = []
        for k, p in enumerate(self.panels):
            for axis, lo, hi, at in ((0, p.x0, p.x1, p.y0), (0, p.x0, p.x1, p.y1),
                                     (1, p.y0, p.y1, p.x0), (1, p.y0, p.y1, p.x1)):
                if max(abs(a[1 - axis] - at), abs(b[1 - axis] - at)) > 0.02:
                    continue
                if min(a[axis], b[axis]) > lo - 0.02 and max(a[axis], b[axis]) < hi + 0.02:
                    out.append((k, a[axis] - lo, 1 if b[axis] > a[axis] else -1, hi - lo))
        self.found[n] = out
        return out

    def spread(self, n: int) -> list:
        """(panel, width of slab in m that each piece of this beam carries): the slab is cut at
        45 degrees from its corners (24.5 of IS 456)."""
        a, b = (self.joints[j] for j in self.beams[n])
        long = float(np.hypot(*(b - a)))
        s = (np.arange(PARTS) + 0.5) * long / PARTS
        out = []
        for k, start, way, side in self._beside(n):
            at = start + way * s
            out.append((k, np.minimum(np.minimum(at, side - at), self.panels[k].sides[0] / 2)))
        return out


def grid(xs, ys, live: float = 2.0, outer: float = 0.23, inner: float = 0.115) -> Layout:
    """Columns at every crossing of two sets of lines."""
    xs, ys = np.cumsum([0, *xs]), np.cumsum([0, *ys])
    nx, ny = len(xs), len(ys)
    joints = [(x, y) for y in ys for x in xs]
    beams = [(r * nx + c, r * nx + c + 1) for r in range(ny) for c in range(nx - 1)]
    beams += [(r * nx + c, (r + 1) * nx + c) for c in range(nx) for r in range(ny - 1)]
    panels = [Panel(xs[c], ys[r], xs[c + 1], ys[r + 1], live)
              for r in range(ny - 1) for c in range(nx - 1)]
    out = Layout(joints, beams, [0.0] * len(beams), panels, list(range(len(joints))))
    out.walls = [outer if e else inner for e in out.edge]
    return out


# --------------------------------------------------------------------------- #
# Earthquake
# --------------------------------------------------------------------------- #


def spectrum(t: float, soil: str, modal: bool = False) -> float:
    """Sa/g for 5% damping, 6.4.2."""
    corner, k = SOILS[soil]
    if modal and t < 0.10:
        return 1 + 15 * t
    return 2.5 if t <= corner else k / min(t, 4.0)


def share(t: float, w: Wish, modal: bool = False) -> float:
    """The part of the weight that pushes sideways, Ah."""
    return ZONES[w.zone] / 2 * spectrum(t, w.soil, modal) * w.importance / DUCTILE


def period(high: float, base: float, infill: bool) -> float:
    """7.6.2: a bare frame, or one filled with walls over the length ``base``."""
    return 0.09 * high / math.sqrt(base) if infill else 0.075 * high**0.75


@dataclass
class Quake:
    weight: np.ndarray  # of each floor, kN
    spin: np.ndarray  # its moment of inertia, kN sq m
    periods: np.ndarray
    mass: np.ndarray  # (modes, 2): part of the whole mass that each moves along x and y
    push: np.ndarray  # (floors, 2): force on each floor along x and y
    base: np.ndarray  # force at the foot along x and y
    static: np.ndarray  # the least that it may be, by 7.6
    away: np.ndarray  # (floors, 2): centre of stiffness less centre of mass, x and y


def quake(frame: Frame, weight: np.ndarray, spin: np.ndarray, high: np.ndarray, size: tuple,
          w: Wish) -> Quake:
    """Modes of the building, and the push on each floor from the shears that they give together
    (7.7.5)."""
    n = len(weight)
    soft = frame.soft()
    m = np.stack([weight, weight, spin], 1).ravel() / 9.81
    root = np.sqrt(m)
    value, mode = np.linalg.eigh(root[:, None] * soft * root[None, :])
    order = np.argsort(-value)
    value, mode = np.maximum(value[order], 1e-12), mode[:, order] / root[:, None]
    t = 2 * np.pi * np.sqrt(value)
    above = float(high[1:].sum()) if len(high) > 1 else float(high.sum())
    push, base, static = np.zeros((n, 2)), np.zeros(2), np.zeros(2)
    mass = np.zeros((3 * n, 2))
    a = np.array([share(float(x), w, True) for x in t])
    beta = t[:, None] / t[None, :]
    z = 0.05  # 7.7.5.3, complete quadratic combination
    near = 8 * z * z * (1 + beta) * beta**1.5 / (
        (1 - beta**2) ** 2 + 4 * z * z * beta * (1 + beta) ** 2)
    for k in range(2):
        part = mode[k::3].T @ m[k::3]  # the modes have a mass of 1
        mass[:, k] = part**2 / m[k::3].sum()
        force = a[:, None] * part[:, None] * mode[k::3].T * m[k::3] * 9.81  # mode, floor
        shear = np.cumsum(force[:, ::-1], axis=1)[:, ::-1]
        v = np.sqrt(np.maximum(np.einsum("if,ij,jf->f", shear, near, shear), 0))
        least = max(share(period(above, size[k], w.infill), w), LEAST[w.zone])
        static[k] = least * weight.sum()
        v *= max(1.0, static[k] / v[0])
        push[:, k] = v - np.append(v[1:], 0)
        base[k] = v[0]
    at = np.arange(n) * 3
    turn = soft[at + 2, at + 2]
    # A push along x at a height y over the centre turns the floor by -y; along y at x by +x.
    away = np.stack([-soft[at + 2, at + 1] / turn, soft[at + 2, at] / turn], 1)
    return Quake(weight, spin, t, mass, push, base, static, away)


# --------------------------------------------------------------------------- #
# Steel
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Bars:
    """Bars in one face of a beam: some of one size, perhaps in two layers."""

    count: int
    dia: int
    layers: int = 1

    @property
    def area(self) -> float:
        return self.count * rc.area(self.dia)

    @property
    def inside(self) -> float:
        """From the face of the concrete to the middle of the steel, mm."""
        return COVER + LINK + self.dia / 2 + (self.layers - 1) * (self.dia + 25) / 2

    def __str__(self):
        return f"{self.count}-{self.dia}"


def bars(need, wide: float, most: float, only: int = 0) -> Bars:
    """The least steel for a beam ``wide`` mm. ``need(inside)``: area for a depth to the steel.
    ``only``: the size of bar that it must be."""
    best = None
    for dia in rc.BARS:
        if dia > most or only and dia != only:
            continue
        row = int((wide - 2 * (COVER + LINK) + 25) // (dia + 25))
        for layers in (1, 2):
            n = need(Bars(1, dia, layers).inside) / rc.area(dia)
            n = max(2, math.ceil(n - 1e-9))
            if row < 2 or (layers == 1 and n > row) or n > 2 * row:
                continue
            b = Bars(n, dia, layers)
            if best is None or (b.area * (1.05 if layers > 1 else 1), b.count) < (
                    best.area * (1.05 if best.layers > 1 else 1), best.count):
                best = b
            break
    if best is None:
        raise TooMuch("steel")
    return best


def spaced(most: float) -> int:
    """The largest usual spacing that is not above ``most``."""
    fits = [s for s in SPACING if s <= most + 1e-9]
    if not fits:
        raise TooMuch("links")
    return fits[-1]


@dataclass
class BeamSteel:
    top: tuple  # at the start, in the middle, at the end
    bottom: tuple
    link: int  # size of the links
    legs: int
    close: int  # their spacing next to the columns, over 2 d
    wide: int  # and between them
    hog: tuple  # moment that the section carries at either end, kN m
    sag: tuple
    shear: float


@dataclass
class ColumnSteel:
    cage: rc.Cage
    used: float
    close: int
    wide: int
    link: int
    legs: tuple  # of each link, across x and across y
    zone: float  # length of the close links at either end, mm
    load: float  # the largest, kN


@dataclass
class Slab:
    thick: float
    steel: tuple  # (size, spacing) short way below and above, long way below and above
    span: float


@dataclass
class Footing:
    side: float
    deep: float
    steel: tuple  # size, spacing both ways
    load: float
    pressure: float


def tied(size: float, count: int, legs: int, link: float, dia: float) -> list:
    """Places across a column, in mm, of the legs of a link and its ties. A tie holds one of the
    ``count`` bars of that side, so ties do not always stand evenly."""
    edge = SIDE_COVER + link + dia / 2
    at = [edge + i * (size - 2 * edge) / (count - 1) for i in range(count)]
    want = [at[0] + i * (at[-1] - at[0]) / (legs - 1) for i in range(1, legs - 1)]
    inner = {min(at[1:-1], key=lambda v: abs(v - q)) for q in want} if count > 2 else set()
    half = SIDE_COVER + link / 2
    return [half, *sorted(inner), size - half]


def slab(p: Panel, thick: float, held: tuple, load: float, fck: float, fy: float) -> Slab:
    """Steel of a slab (annex D). ``held``: how many short and long edges go on."""
    short, long = p.sides
    mm = thick * 1000
    edge, mid, edge_y, mid_y = rc.panel(long / short, *held)
    w = 1.5 * load
    if long / short > 2:  # one way: simply held or going on, table 12 for even spans
        mid = 1 / 8 if held[1] == 0 else 1 / 10 if held[1] == 1 else 1 / 12
        edge, edge_y, mid_y = 0 if held[1] == 0 else 1 / 10, 0, 0
    out, least = [], 0.0012 * 1000 * mm
    for n, k in enumerate((mid, edge, mid_y, edge_y)):
        m = k * w * short * short * 1e6  # N mm for a metre
        d = mm - 20 - 5 - (10 if n > 1 else 0)
        if m > rc.limit(1000, d, fck, fy):
            raise TooMuch("slab")
        need = max(rc.flexure(m, 1000, d, fck, fy)[0], least)
        dia = 8 if need <= 1000 * rc.area(8) / 100 else 10
        s = min(1000 * rc.area(dia) / need, 300, 3 * d)
        if s < 90:
            raise TooMuch("slab")
        out.append((dia, int(s // 10 * 10)))
        if n == 0:
            give = 1000 * rc.area(dia) / out[0][1]
            stress = 0.58 * fy * need / give
            basic = 20 if held[1] == 0 else 23 if held[1] == 1 else 26
            if short * 1000 / d > basic * rc.slender(100 * give / 1000 / d, stress):
                raise TooMuch("slab")
    return Slab(thick, tuple(out), short)


# --------------------------------------------------------------------------- #
# The whole frame
# --------------------------------------------------------------------------- #


@dataclass
class Design:
    layout: Layout
    wish: Wish
    slab: list  # one for each panel, the same on every floor but the roof
    beams: list  # [floor][beam] (wide, deep) in m, floor 0 is the plinth
    columns: list  # [floor][column] (x, y)
    runs: list  # beams that act as one, each a list of beams
    links: set  # beams that only link two close columns
    beam_steel: list  # [floor][run]
    column_steel: list
    footings: list
    quake: Quake
    drift: np.ndarray  # (floors, 2), part of the storey
    sway: np.ndarray  # stability index, annex E of IS 456
    twist: float  # largest move of a corner against the mean of the two ends
    rounds: int
    dead: float
    live: float
    left: list = field(default_factory=list)  # what this design does not meet


def less_live(floors: int) -> float:
    """Of the live load in a column that carries so many floors (IS 875-2, 3.2.1)."""
    return 1 - (0.0 if floors <= 1 else 0.1 if floors == 2 else 0.2 if floors == 3 else
                0.3 if floors == 4 else 0.4 if floors <= 10 else 0.5)


def _between(at: np.ndarray, s: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """``np.interp`` of many rows over the same places."""
    hi = np.clip(np.searchsorted(s, at, side="right"), 1, len(s) - 1)
    lo = hi - 1
    gap = s[hi] - s[lo]
    part = np.where(gap > 0, (at - s[lo]) / np.where(gap > 0, gap, 1), 1.0)
    return rows[:, lo] * (1 - part) + rows[:, hi] * part


def _joined(layout: Layout) -> list:
    """For each joint the runs of beams that end there: (run, which end, direction out of it)."""
    out = [[] for _ in layout.joints]
    for n, run in enumerate(layout.runs()):
        a, b = layout.beams[run[0]][0], layout.beams[run[-1]][1]
        d = layout.joints[b] - layout.joints[a]
        d = d / np.hypot(*d)
        out[a].append((n, 0, d))
        out[b].append((n, 1, -d))
    return out


def _held(layout: Layout) -> list:
    """How many short and long edges of each slab go on into another one."""
    out = []
    for k, p in enumerate(layout.panels):
        sides = {}
        for n in range(len(layout.beams)):
            near = layout._beside(n)
            if k not in [q[0] for q in near]:
                continue
            a, b = (layout.joints[j] for j in layout.beams[n])
            flat = abs(b[0] - a[0]) > abs(b[1] - a[1])
            key = ("x", round(a[1], 2)) if flat else ("y", round(a[0], 2))
            sides[key] = sides.get(key, True) and len(near) > 1
        wide = p.x1 - p.x0 >= p.y1 - p.y0
        long = sum(on for (way, _), on in sides.items() if (way == "x") == wide)
        short = sum(on for (way, _), on in sides.items() if (way == "x") != wide)
        out.append((min(short, 2), min(long, 2)))
    return out


def _cases(quakes: bool = True) -> tuple:
    """Factors on (dead, live, x near, x far, y near, y far, up and down), and which of the rows
    hold an earthquake. 6.3 of IS 1893-1, table 18 of IS 456."""
    rows = [(1.5, 1.5, 0, 0, 0, 0, 0)]
    for dead, live, e in ((1.2, 1.2, 1.2), (1.5, 0, 1.5), (0.9, 0, 1.5)):
        for main, far, s, t, v in product((0, 1, 2), (0, 1), (1, -1), (1, -1), (1, -1)):
            k = [0.3, 0.3, 0.3]
            k[main] = 1.0
            r = [dead, live, 0, 0, 0, 0, v * e * k[2]]
            r[2 + far], r[4 + far] = s * e * k[0], t * e * k[1]
            rows.append(tuple(r))
    c = np.array(rows)
    return c, c[:, 2:].any(axis=1)


class _Work:
    """One round after another: loads, forces, steel, larger sections where they are too small."""

    def __init__(self, layout: Layout, wish: Wish):
        self.l, self.w = layout, wish
        self.joined, self.runs = _joined(layout), layout.runs()
        self.lines = self._lines()
        self.links = set()  # short beams between close columns that take no part in an earthquake
        self.long = [float(np.hypot(*(layout.joints[b] - layout.joints[a])))
                     for a, b in layout.beams]
        self.spread = [layout.spread(n) for n in range(len(layout.beams))]
        self.held = _held(layout)
        self.levels = wish.floors + 1  # the plinth beams are a level of their own
        self.high = np.array([wish.deep, *[wish.high] * wish.floors])
        self.bands = [0 if n <= 4 else 1 + (n - 5) // 4 for n in range(self.levels)]
        self._slabs()
        self._start()

    def _slabs(self):
        w = self.w
        thick = 0.125
        while True:
            try:
                self.slab = [slab(p, thick, h, max(
                    thick * CONCRETE + w.finish + p.live + p.more,
                    thick * CONCRETE + w.roof_finish + w.roof_live), w.fck, w.fy)
                    for p, h in zip(self.l.panels, self.held)]
                break
            except TooMuch:
                thick = round(thick + 0.01, 3)
                if thick > 0.25:
                    raise TooMuch("A slab is too large. Add a beam, no span over about 7 m."
                                  ) from None
        self.thick = thick

    def _start(self):
        w, l = self.w, self.l  # noqa: E741
        deep = [0.0] * len(self.long)
        for run in self.runs:
            d = max(0.35, round(math.ceil(sum(self.long[k] for k in run) / 13 / 0.05) * 0.05, 3))
            for k in run:
                deep[k] = d
        typical = [(0.23, d) for d in deep]
        self.beams = [[(0.23, max(0.35, min(d, 0.45))) for d in deep],
                      *[list(typical) for _ in range(w.floors)]]
        area = np.zeros(len(l.joints))
        for n, (a, b) in enumerate(l.beams):
            whole = sum(s.sum() for _, s in self.spread[n]) * self.long[n] / PARTS
            area[a] += whole / 2
            area[b] += whole / 2
        far = ((l.joints[:, None] - l.joints[l.columns]) ** 2).sum(2).argmin(1)
        for j in range(len(l.joints)):
            if j not in l.columns:
                area[l.columns[far[j]]] += area[j]
                area[j] = 0
        bands = self.bands[-1] + 1
        self.columns = []
        for j in l.columns:
            own = []
            for band in range(bands):
                floors = self.levels - self.bands.index(band)
                need = 14.0 * area[j] * floors / (0.3 * w.fck * 1000)
                side = max(0.30, math.ceil(math.sqrt(need) / 0.05) * 0.05)
                own.append([side, side])
            self.columns.append(own)

    # ------------------------------------------------------------------ #

    def _floors(self) -> list:
        w, l = self.w, self.l  # noqa: E741
        out = []
        for n in range(self.levels):
            roof, plinth = n == self.levels - 1, n == 0
            dead, live = [], []
            above = 0.0 if roof else w.high
            for k, (wide, deep) in enumerate(self.beams[n]):
                piece = self.long[k] / PARTS
                d = np.full(PARTS, wide * (deep - (0 if plinth else self.thick)) * CONCRETE)
                t = l.walls[k]
                if roof:
                    d += w.parapet * (0.115 * BRICK + PLASTER) if l.edge[k] else 0.0
                elif t:
                    d += max(0.0, above - self.beams[n + 1][k][1]) * (t * BRICK + PLASTER)
                v = np.zeros(PARTS)
                if not plinth:  # the ground floor rests on the earth
                    for p, s in self.spread[k]:
                        panel = l.panels[p]
                        d += s * (self.thick * CONCRETE + panel.more * (not roof)
                                  + (w.roof_finish if roof else w.finish))
                        v += s * (w.roof_live if roof else panel.live)
                    if l.hung[k] and not roof:
                        d += l.hung[k] * (self.thick * CONCRETE + w.finish)
                        v += l.hung[k] * 3.0
                        d += RAILING
                dead.append(d * piece)
                live.append(v * piece)
            point = np.zeros(len(l.joints))
            cols = []
            for j, own in zip(l.columns, self.columns):
                x, y = own[self.bands[n]]
                cols.append(Column(j, x, y))
                point[j] += x * y * self.high[n] * CONCRETE
            beams = [Beam(a, b, *size, LINKED if k in self.links else 1.0)
                     for k, ((a, b), size) in enumerate(zip(l.beams, self.beams[n]))]
            out.append(Floor(float(self.high[n]), beams, cols, l.joints, {"D": dead, "L": live},
                             {"D": point, "L": np.zeros(len(l.joints))}))
        return out

    def _weights(self, floors: list):
        """Weight of each floor for the earthquake, its middle and its resistance to turning. The
        columns below count half to the floor and half to the one under it."""
        l = self.l  # noqa: E741
        mid = np.array([(l.joints[a] + (np.arange(PARTS)[:, None] + 0.5) / PARTS
                         * (l.joints[b] - l.joints[a])) for a, b in l.beams]).reshape(-1, 2)
        part = np.array([0.25 if max(p.live for p in l.panels) <= 3 else 0.5])[0]
        out = []
        for n, f in enumerate(floors):
            roof = n == self.levels - 1
            own = np.concatenate([d + (0 if roof else part) * v
                                  for d, v in zip(f.load["D"], f.load["L"])])
            q = f.point["D"] / 2
            if not roof:
                q = q + floors[n + 1].point["D"] / 2
            at, much = np.vstack([mid, l.joints]), np.concatenate([own, q])
            centre = (at * much[:, None]).sum(0) / much.sum()
            out.append((much.sum(), centre, (much * ((at - centre) ** 2).sum(1)).sum()))
        return (np.array([o[0] for o in out]), np.array([o[1] for o in out]),
                np.array([o[2] for o in out]), part)

    def _forces(self):
        w = self.w
        self.floors = self._floors()
        weight, centre, spin, part = self._weights(self.floors)
        e = 5000 * math.sqrt(w.fck) * 1000
        frame = Frame(self.floors, e, centre)
        size = tuple(np.ptp(self.l.joints, axis=0))
        q = self.quake = quake(frame, weight, spin, self.high, size, w)
        n = self.levels
        whole = np.zeros((3 * n, 4))
        for k in range(2):  # a push along x is off the centre along y, and the other way round
            away = q.away[:, 1 - k]
            more = 0.05 * size[1 - k]
            way = np.where(away >= 0, 1, -1)
            # Towards the far side of the stiffness: 1.5 e + .05 b, of which e is in the frame.
            for c, off in enumerate((-0.5 * away - way * more, way * more)):
                whole[k::3, 2 * k + c] = q.push[:, k]
                whole[2::3, 2 * k + c] = q.push[:, k] * off * (-1 if k == 0 else 1)
        moved, beams, cols = frame.sideways(whole)
        db, dc = frame.down("D")
        lb, lc = frame.down("L")
        up = 2 / 3 * ZONES[w.zone] / 2 * 2.5 * w.importance / DUCTILE
        self.up, self.moved, self.size, self.centre = up, moved, size, centre
        self.cases_b = [np.concatenate([db[i], lb[i], beams[i], up * (db[i] + part * lb[i])])
                        for i in range(n)]
        self.cases_c = []
        for i in range(n):
            live = lc[i].copy()
            live[..., [2, 8]] *= less_live(n - max(i, 1))
            self.cases_c.append(np.concatenate([dc[i], live, cols[i], up * (dc[i] + part * lc[i])]))
        self.factor = (1.0, part)
        # Drift of the corners of the outline, and how much one end moves more than the middle.
        lo, hi = self.l.joints.min(0), self.l.joints.max(0)
        corner = np.array([(x, y) for x in (lo[0], hi[0]) for y in (lo[1], hi[1])])
        u = np.zeros((n, 4, 4, 2))  # floor, case, corner, way
        for i in range(n):
            d = corner - centre[i]
            m = moved[3 * i:3 * i + 3]
            u[i, :, :, 0] = m[0][:, None] - m[2][:, None] * d[:, 1]
            u[i, :, :, 1] = m[1][:, None] + m[2][:, None] * d[:, 0]
        gap = np.diff(np.concatenate([np.zeros((1, 4, 4, 2)), u]), axis=0)
        self.drift = np.stack([np.abs(gap[:, 2 * k:2 * k + 2, :, k]).max((1, 2)) / self.high
                               for k in range(2)], 1)
        mean = [np.abs(u[:, 2 * k:2 * k + 2, :, k]) for k in range(2)]
        self.twist = max(float((m.max(2) * 2 / (m.max(2) + m.min(2))).max()) for m in mean)
        down = np.cumsum((weight)[::-1])[::-1] * 1.2
        shear = np.cumsum(q.push[::-1], axis=0)[::-1]
        mid = np.stack([np.abs(np.diff(np.concatenate([[0], moved[k::3, 2 * k]]))) for k in
                        range(2)], 1)
        self.sway = down[:, None] * mid / (shear * self.high[:, None])
        self.stiff = shear / mid

    # ------------------------------------------------------------------ #

    def _size(self, level: int, run: int) -> tuple:
        return self.beams[level][self.runs[run][0]]

    def _side(self, level: int, joint: int, way) -> float:
        """Size of the column at a joint along a direction, 0 without a column."""
        if joint not in self.at:
            return 0.0
        x, y = self.columns[self.at[joint]][self.bands[level]]
        return x if abs(way[0]) > abs(way[1]) else y

    def _groups(self) -> list:
        """Floors whose beams get the same steel: those beside one size of column, the roof and
        the plinth alone."""
        out = {}
        for n in range(self.levels):
            key = -1 if n == 0 else -2 if n == self.levels - 1 else self.bands[n]
            out.setdefault(key, []).append(n)
        return list(out.values())

    def _lines(self) -> list:
        """Runs of beams that follow each other straight on, over columns too."""
        own = list(range(len(self.runs)))

        def top(k):
            while own[k] != k:
                k = own[k]
            return k

        self.beside = {}  # (run, end): the run and the end on the other side of the joint
        for meet in self.joined:
            for (k, e, d), (q, f, g) in product(meet, meet):
                if k != q and d @ g < -0.99:
                    self.beside[k, e] = q, f
                    own[top(k)] = top(q)
        out = {}
        for k in own:
            out.setdefault(top(k), [])
        for k in range(len(self.runs)):
            out[top(k)].append(k)
        return list(out.values())

    def _most(self, n: int, r: int) -> float:
        """The thickest bar that the columns at both ends hold (1/20 of the column, IS 13920)."""
        run = self.runs[r]
        a, b = self.l.beams[run[0]][0], self.l.beams[run[-1]][1]
        way = self.l.joints[b] - self.l.joints[a]
        return min([1000 * self._side(n, j, way) / 20 for j in (a, b) if j in self.at] or [25])

    def _alike(self) -> bool:
        """One size of bar in each face of a line of beams, the same bars on both sides of a
        column and on the floors of a group. True if a beam had to grow for it."""
        grew = False
        for group, line in product(self._groups(), self.lines):
            while (fits := self._fitted(group, line)) is not True:
                grew = True
                if fits is None:  # a loose link now: the forces are others
                    break
        return grew

    def _fitted(self, group: list, line: list) -> bool | None:
        """One line of beams. False if a beam of it had to be made larger, None if one became a
        loose link."""
        most = min(self._most(n, k) for n in group for k in line)
        sizes = []
        for face in ("top", "bottom"):
            need = [max(getattr(self.steel_b[n][k], face)[i].area for n in group)
                    for k in line for i in range(3)]
            cost = {d: sum(n * (1 + 0.03 * max(0, n - 4)) for n in (  # and not too many bars
                max(2, math.ceil(a / rc.area(d) - 0.02)) for a in need))
                    * rc.area(d) for d in rc.BARS if d <= most}
            sizes.append(sorted(cost, key=cost.get))
        guilty = None
        for pair in sorted(product(*map(enumerate, sizes)), key=lambda p: p[0][0] + p[1][0]):
            try:
                found = self._same(group, line, (pair[0][1], pair[1][1]))
            except Weak as problem:
                guilty = guilty or problem
                continue
            for (n, k), steel in found.items():
                self.steel_b[n][k] = steel
            return True
        if guilty.why == "shear" and self._link(guilty.run):
            return None
        self._larger_beam(group[0], guilty.run)
        return False

    def _same(self, group: list, line: list, dias: tuple) -> dict:
        least = {k: [0.0] * 6 for k in line}
        for _ in range(12):
            found = {}
            for n, k in product(group, line):
                try:
                    found[n, k] = self._beam(n, k, tuple(least[k]), dias)
                except TooMuch as problem:
                    raise Weak(k, str(problem)) from None
            now = {k: [max(x) for x in zip(*([b.area for b in (*found[n, k].top,
                                                               *found[n, k].bottom)]
                                             for n in group))] for k in line}
            for k, e in product(line, (0, 1)):
                if (k, e) in self.beside:
                    q, f = self.beside[k, e]
                    for face in (0, 3):
                        a, b = face + 2 * e, face + 2 * f
                        now[k][a] = now[q][b] = max(now[k][a], now[q][b])
            if now == least:
                break
            least = now
        else:
            raise Weak(min(line, key=lambda k: self._size(group[0], k)), "steel")
        for k in line:
            own = [found[n, k] for n in group]
            give = max(own, key=lambda b: b.legs * rc.area(b.link))
            both = {"link": give.link, "legs": give.legs, "close": min(b.close for b in own),
                    "wide": min(b.wide for b in own)}
            for n in group:
                found[n, k] = replace(found[n, k], **both)
        return found

    def _beam(self, n: int, r: int, at_least: tuple = (0.0,) * 6,
              dias: tuple = (0, 0)) -> BeamSteel:
        w, run = self.w, self.runs[r]
        a, b = self.l.beams[run[0]][0], self.l.beams[run[-1]][1]
        wide, deep = (1000 * v for v in self.beams[n][run[0]])
        long = sum(self.long[k] for k in run)
        way = (self.l.joints[b] - self.l.joints[a]) / long
        faces = [self._side(n, j, way) / 2 for j in (a, b)]
        if sum(faces) > 0.8 * long:  # columns that nearly touch
            faces = [f * 0.8 * long / sum(faces) for f in faces]
        f, s, m, v, start = self.floors[n], [], [], [], 0.0
        for k in run:
            load = np.zeros((7, PARTS))
            load[0], load[1] = f.load["D"][k], f.load["L"][k]
            load[6] = self.up * (load[0] + self.factor[1] * load[1])
            one, two = along(self.cases_b[n][:, k], load, self.long[k])
            s.append(start + np.linspace(0, self.long[k], PARTS + 1))
            m.append(one)
            v.append(two)
            start += self.long[k]
        s, m, v = np.concatenate(s), np.concatenate(m, 1), np.concatenate(v, 1)
        # What the ends would carry if the beam could turn there, under 1.2 (dead and live).
        q, p = 1.2 * (v[0] + v[1]), 1.2 * (m[0] + m[1])
        slope = (p[-1] - p[0]) / long
        gravity = max(abs(q[0] - slope), abs(q[-1] - slope))
        fall = abs(q[0] - q[len(q) // 4]), abs(q[-1] - q[-len(q) // 4])
        m, v = self.c @ m, self.c @ v
        at = np.clip(s, faces[0], long - faces[1])
        m, v = (_between(at, s, r) for r in (m, v))
        t = np.abs(self.c @ np.concatenate([self.cases_b[n][:, k][:, [2, 5]] for k in run], 1)
                   ).max(1)
        ratio = 1 + deep / wide
        mt = t[:, None] * ratio / 1.7  # 41.4.2
        where = (at - faces[0]) / (long - sum(faces))
        parts = where <= 0.25, (where >= 0.25) & (where <= 0.75), where >= 0.75
        hog = [max(0.0, float((mt - m)[:, p].max())) * 1e6 for p in parts]
        sag = [max(0.0, float((mt + m)[:, p].max())) * 1e6 for p in parts]
        least = 0.24 * math.sqrt(w.fck) / w.fy
        held = [j in self.at for j in (a, b)]
        most = self._most(n, r)

        def steel(moment, floor, dia):
            def need(inside):
                d = deep - inside
                pull, press = rc.flexure(moment, wide, d, w.fck, w.fy)
                if pull > 0.025 * wide * d:
                    raise TooMuch("steel")
                wanted.append(press)
                return max(pull, least * wide * d, floor)
            wanted = []
            return bars(need, wide, most, dia), max(wanted)

        top, bottom = [None] * 3, [None] * 3
        press_top, press_bottom = [0.0] * 3, [0.0] * 3
        for i in range(3):
            top[i], press_bottom[i] = steel(hog[i], at_least[i], dias[0])
        for i in range(3):
            floor = max(press_bottom[i], 0.5 * top[i].area if i != 1 else 0.0,
                        max(x.area for x in top) / 4, at_least[3 + i])
            bottom[i], press_top[i] = steel(sag[i], floor, dias[1])
        for i in range(3):
            floor = max(press_top[i], max(x.area for x in top) / 4)
            if top[i].area < floor:
                top[i] = steel(hog[i], floor, dias[0])[0]
        d = deep - max(x.inside for x in (*top, *bottom))

        def carries(pull, press):
            return rc.holds(pull.area, press.area, wide, deep - pull.inside, w.fck, w.fy,
                            press.inside) / 1e6
        up, down = ([carries(x[i], y[i]) for i in (0, 2)] for x, y in ((top, bottom),
                                                                     (bottom, top)))
        # Shear when the ends at columns have given way. A loose link never gets there.
        if run[0] in self.links:
            held = [False, False]
        clear = long - sum(faces)
        plastic = gravity + 1.4 * max(down[0] * held[0] + up[1] * held[1],
                                      up[0] * held[0] + down[1] * held[1]) / clear
        torsion = float(t.max()) * 1e6
        force = max(plastic, float(np.abs(v).max())) * 1000
        if rc.stirrups(force + 1.6 * torsion / wide, wide, d, 1, w.fck, w.fy) is None:
            self.said = plastic, float(np.abs(v).max()), torsion / 1e6, gravity, clear, faces
            raise TooMuch("shear")
        b1, d1 = wide - 2 * (COVER + LINK) - 16, deep - 2 * (COVER + LINK) - 16

        def links(v):
            """Steel of all legs for a mm of beam. Concrete does not help (6.3.4)."""
            fy = 0.87 * min(w.fy, 415.0)
            return max(v / (fy * d), torsion / (b1 * d1 * fy) + v / (2.5 * d1 * fy), 1e-9)
        small = min(x.dia for x in (*top, *bottom))
        # Between the hinges the shear falls by the load only.
        inner = max(float(np.abs(v[:, parts[1]]).max()) * 1000, force - 1000 * min(fall))
        for legs, dia in ((2, 8), (2, 10), (4, 8), (2, 12), (4, 10)):
            if legs > 2 and wide < 300:
                continue
            give = legs * rc.area(dia)
            far = give / links(force)
            if far >= SPACING[0]:
                break
        else:
            raise TooMuch("links")
        return BeamSteel(tuple(top), tuple(bottom), dia, legs,
                         spaced(min(d / 4, 8 * small, 100, far)),
                         spaced(min(d / 2, 300, give / links(inner))),
                         tuple(up), tuple(down), force / 1000)

    def _beam_moments(self, n: int, joint: int, axis: int) -> tuple:
        """Sum of what the beams along an axis carry at a joint, for both ways of sway, and the
        steel that pulls there in mm2."""
        both, pull = np.zeros(2), np.zeros(2)
        for k, end, d in self.joined[joint]:
            c = abs(d[axis])
            if c < 0.3:
                continue
            s = self.steel_b[n][k]
            i = 0 if end == 0 else 2
            first = d[axis] > 0
            both += c * np.array([s.hog[end], s.sag[end]] if first else [s.sag[end], s.hog[end]])
            pull += c * np.array([s.top[i].area, s.bottom[i].area] if first else
                                 [s.bottom[i].area, s.top[i].area])
        return both, pull

    def _column(self, c: int, band: int) -> ColumnSteel:
        """The lightest bars that do."""
        asked = self._asked(c, band)
        b, h = asked[:2]
        for cage in rc.cages(b, h):
            much = self._holds(asked, cage)
            steel = None if much is None else self._ties(cage, much, asked)
            if steel:
                return steel
        raise TooMuch("column")

    def _shared(self, steel: list) -> None:
        """Columns of the same sizes get the same bars and links."""
        like = {}
        for c, own in enumerate(self.columns):
            like.setdefault(tuple(map(tuple, own)), []).append(c)
        for (key, group), band in product(like.items(), range(len(steel[0]))):
            if len(group) < 2:
                continue
            b, h = (1000 * v for v in key[band])
            asked = [self._asked(c, band) for c in group]
            least = max(steel[c][band].cage.area for c in group)
            for cage in rc.cages(b, h):
                if cage.area < least - 1:
                    continue
                much = [self._holds(a, cage) for a in asked]
                if None in much:
                    continue
                try:
                    own = [self._ties(cage, m, a) for m, a in zip(much, asked)]
                except TooMuch:
                    continue
                if None in own:
                    continue
                give = max(own, key=lambda x: x.link)
                much = [self._holds(a, give.cage) for a in asked]
                if None in much:
                    continue
                legs = tuple(max(x.legs[i] for x in own) for i in (0, 1))
                for c, x, m in zip(group, own, much):
                    steel[c][band] = replace(
                        x, cage=give.cage, used=m, link=give.link, legs=legs,
                        close=min(o.close for o in own),
                        wide=min(o.wide for o in own), zone=max(o.zone for o in own))
                break

    def _asked(self, c: int, band: int) -> tuple:
        """What a column must carry over the floors where it keeps its size."""
        w, j = self.w, self.l.columns[c]
        x, y = self.columns[c][band]
        b, h = 1000 * x, 1000 * y
        levels = [n for n in range(self.levels) if self.bands[n] == band]
        ps, ms, heavy, shears = [], [], 0.0, [0.0, 0.0]
        for n in levels:
            f = self.c @ self.cases_c[n][:, c]
            p = f[:, 2]
            high = self.high[n]
            deep = min(self._size(n, k)[1] for k, _, _ in self.joined[j])
            for axis in (0, 1):
                shears[axis] = max(shears[axis], float(np.abs(f[:, axis]).max()))
            low = f[:, [3, 4]]
            top = -f[:, [9, 10]]
            top = low + (top - low) * (1 - deep / 2 / high)
            clear = high - deep
            sway = [1.2 if s > 0.04 else 1.0 for s in self.sway[n]]
            for m in (low, top):
                out = []
                for axis, side, k in ((1, h, sway[1]), (0, b, sway[0])):
                    own = np.abs(m[:, 1 - axis])
                    ratio = k * clear * 1000 / side
                    if ratio > 12:  # 39.7.1
                        own = own + np.maximum(p, 0) * side / 1000 / 2000 * ratio**2
                    least = np.maximum(p, 0) * max(0.02, clear / 500 + side / 30000)
                    out.append((own, least))
                (mx, ex), (my, ey) = out
                for pair in ((np.maximum(mx, ex), my), (mx, np.maximum(my, ey))):
                    ps.append(p)
                    ms.append(np.stack(pair, 1))
            heavy = max(heavy, float(p[self.shaken].max()))
        if heavy * 1000 > 0.4 * w.fck * b * h:
            raise TooMuch("load")
        p, m = np.concatenate(ps) * 1000, np.concatenate(ms) * 1e6
        # What the beams ask for at each joint above, and the shear when they give way.
        ask, roof_free = np.zeros(2), w.floors > 4
        for n in levels:
            for axis in range(2):
                both, pull = self._beam_moments(n, j, axis)
                two = n + 1 < self.levels
                if two or not roof_free:
                    ask[axis] = max(ask[axis], STRONG * both.max() / (2 if two else 1))
                story = (self.high[n] + (self.high[n + 1] if two else 0)) / (2 if two else 1)
                shear = 1.4 * both.max() / story
                shears[axis] = max(shears[axis], shear)
                self._joint(n, j, axis, pull.max(), shear, b, h)
        if levels[0]:  # a thinner column starts here: the joint under it counts as well
            for axis in range(2):
                both, _ = self._beam_moments(levels[0] - 1, j, axis)
                ask[axis] = max(ask[axis], STRONG * both.max() / 2)
        return b, h, p, m, ask, shears, levels

    def _holds(self, asked: tuple, cage) -> float | None:
        """How much of a column is used, None if its bars are not enough."""
        w, (b, h, p, m, ask, _, _) = self.w, asked
        ends = 0, float(p.min())
        # Mx bends over y: a sway along y. bends(): over the depth named second.
        over_y = min(float(rc.bends(q, b, h, cage.over_h, w.fck, w.fy)) for q in ends)
        over_x = min(float(rc.bends(q, h, b, cage.over_b, w.fck, w.fy)) for q in ends)
        if over_x < ask[0] * 1e6 or over_y < ask[1] * 1e6:
            return None
        much = float(rc.used(p, m[:, 0], m[:, 1], b, h, cage, w.fck, w.fy).max())
        return much if much <= 1 else None

    def _joint(self, n, j, axis, pull, shear, b, h):
        """9.1 of IS 13920: the concrete between the beams."""
        w = self.w
        meet = self.joined[j]
        if not pull:
            return
        faces = sum(1 for way in ((1, 0), (-1, 0), (0, 1), (0, -1))
                    if any(d @ np.array(way) > 0.9 for _, _, d in meet))
        deep, across = (b, h) if axis == 0 else (h, b)
        wide = min(1000 * self._size(n, k)[0] for k, _, d in meet if abs(d[axis]) >= 0.3)
        eff = min(across, wide + 0.5 * deep)
        k = 1.5 if faces == 4 else 1.2 if faces == 3 else 1.0
        if 1.25 * w.fy * pull - 1000 * shear > k * math.sqrt(w.fck) * eff * deep:
            raise TooMuch("joint")

    def _ties(self, cage, much: float, asked: tuple) -> ColumnSteel | None:
        """Links for these bars, None if the bars are too weak inside thicker links."""
        w = self.w
        b, h, p, _, _, shears, levels = asked
        most, low = float(p.max()), float(p.min())
        cover, side = SIDE_COVER, min(b, h)
        least = min(self.high[n] - min(d for _, d in self.beams[n]) for n in levels) * 1000
        whole, core = b * h, (b - 2 * cover) * (h - 2 * cover)
        for dia, more in product((8, 10, 12), (0, 1, 2)):
            if dia > 8 and cage.edge != cover + dia + cage.dia / 2:  # thicker links: bars go inward
                cage = rc.Cage(b, h, *cage.along, cage.dia, cover + dia - 8)
                much = self._holds(asked, cage)
                if much is None:
                    return None
            legs, gaps = [], []
            for size, own in ((b, cage.along[0]), (h, cage.along[1])):
                n = max(2, math.ceil((size - 2 * cover) / 300) + 1) + more
                at = tied(size, own, n, dia, cage.dia)
                legs.append(len(at))
                gaps.append(max(v - u for u, v in zip(at, at[1:])))
            if max(gaps) > 300:  # 7.6.1 of IS 13920
                continue
            ash = max(gaps) * w.fck / w.fy * max(0.18 * (whole / core - 1), 0.05)
            at = [side / 4, 6 * cage.dia, 100.0, rc.area(dia) / ash]
            wide = [side / 2, 300.0]
            # Shear along x is carried by legs that run along x: their number goes with h.
            for v, across, deep, n in ((shears[0], h, b, legs[1]), (shears[1], b, h, legs[0])):
                d = deep - cover - dia - cage.dia / 2
                pt = 100 * cage.area / 2 / (across * d)
                helped = min(1.5, 1 + 3 * max(0.0, low) / (b * h * w.fck))
                s = rc.stirrups(1000 * v / helped, across, d, pt, w.fck, w.fy, dia, n)
                if s is None:
                    raise TooMuch("shear")
                at.append(s)
                wide.append(s)
            if min(*at, *wide) >= SPACING[0]:
                return ColumnSteel(cage, much, spaced(min(at)), spaced(min(wide)), dia,
                                   tuple(legs), max(b, h, least / 6, 450.0), most / 1000)
        raise TooMuch("shear")

    def _footing(self, c: int, cage) -> Footing:
        """Square, its middle under the column. At the foot of the column act its load and both
        moments, the soil presses by a straight line."""
        w = self.w
        f = self.cases_c[0][:, c]
        x, y = (1000 * v for v in self.columns[c][0])
        rows = [(1.0, 1.0, 0, 0, 0, 0, 0)]
        rows += [(1, 1, s * (1 - far) * i, s * far * i, t * (1 - far) * o, t * far * o, 0)
                 for far, s, t, (i, o) in product((0, 1), (1, -1), (1, -1), ((1, .3), (.3, 1)))]
        rows += [(1, 0, *r[2:]) for r in rows[1:]]
        each = np.array(rows) @ f
        p = each[:, 2] * 1.1  # the footing and the earth on it
        m = np.abs(each[:, [3, 4]]) + np.abs(each[:, [1, 0]]) * 0.5
        allowed = np.full(len(rows), w.bearing * MORE_SOIL[w.soil])
        allowed[0] = w.bearing
        side = 1.0
        while side < 8:
            press = p / side**2 + 6 * m.sum(1) / side**3
            away = m.sum(1) / np.maximum(p, 1e-9)
            lift = away > side / 6  # part of it lifts off: the rest presses more
            with np.errstate(divide="ignore", invalid="ignore"):
                press = np.where(lift, np.where(away < side / 2, 2 * p / (
                    3 * side * np.maximum(side / 2 - away, 1e-6)), np.inf), press)
            if (press <= allowed).all() and (p > 0).all():
                break
            side = round(side + 0.1, 2)
        else:
            return Footing(math.inf, math.inf, (0, 0), float(p[0] / 1.1), math.inf)
        up = 1.5 * max(float(press[0]), float(press[1:].max()) if len(press) > 1 else 0) / 1.1
        deep, steel = rc.footing(up * side**2 * 1000, side * 1000, x, y, w.fck, w.fy)[:2]
        # The bars of the column need room to hold: 0.67 of 47 bar sizes, they bend at the foot.
        deep = max(float(deep), 0.0)
        for dia in (10, 12, 16, 20):
            s = 1000 * rc.area(dia) / steel
            if s >= 100:
                break
        return Footing(side, deep / 1000, (dia, int(min(s, 300) // 10 * 10)),
                       float(p[0] / 1.1), float(press[0]))

    # ------------------------------------------------------------------ #

    def run(self) -> Design:
        self.c, self.shaken = _cases()
        self.at = {j: n for n, j in enumerate(self.l.columns)}
        bands = self.bands[-1] + 1
        for turn in range(ROUNDS):  # noqa: B007
            self._forces()
            grew = self._grow_for_drift()
            self.steel_b = [[None] * len(self.runs) for _ in range(self.levels)]
            for n in range(self.levels):
                for k in range(len(self.runs)):
                    while self.steel_b[n][k] is None:
                        try:
                            self.steel_b[n][k] = self._beam(n, k)
                        except TooMuch as problem:
                            if str(problem) == "shear" and self._link(k):
                                grew = True
                                break
                            self._larger_beam(n, k)
                            grew = True
            if grew or self._carried() or self._alike():
                continue
            grew = False
            steel = [[None] * bands for _ in self.l.columns]
            for c in range(len(self.l.columns)):
                for band in range(bands):
                    while steel[c][band] is None:
                        try:
                            steel[c][band] = self._column(c, band)
                        except TooMuch:
                            self._larger_column(c, band)
                            grew = True
            if not grew:
                break
        else:
            raise TooMuch("No frame of usual sizes was found. Try shorter spans or more columns.")
        self._shared(steel)
        foot = [self._footing(c, steel[c][0].cage) for c in range(len(self.l.columns))]
        for side in {f.side for f in foot}:  # the same size, the same depth and steel
            own = [f for f in foot if f.side == side]
            deep = max(f.deep for f in own)
            dia, gap = max((f.steel for f in own), key=lambda s: rc.area(s[0]) / max(s[1], 1))
            for f in own:
                f.deep, f.steel = deep, (dia, gap)
        return Design(
            self.l, self.w, self.slab, self.beams,
            [[tuple(own[self.bands[n]]) for own in self.columns] for n in range(self.levels)],
            self.runs, self.links, self.steel_b,
            [[own[self.bands[n]] for own in steel] for n in range(self.levels)],
            foot, self.quake, self.drift, self.sway, self.twist, turn + 1,
            sum(float(sum(d.sum() for d in f.load["D"]) + f.point["D"].sum())
                for f in self.floors),
            sum(float(sum(d.sum() for d in f.load["L"])) for f in self.floors), self._left())

    def _grow_for_drift(self) -> bool:
        """Deeper beams and columns along the way that moves too much, all alike so that the
        building does not begin to turn."""
        worst = float(self.drift.max())
        if worst <= DRIFT:
            return False
        n, way = (int(v) for v in np.unravel_index(np.argmax(self.drift), self.drift.shape))
        more = 0.05 * (1 if worst < 1.3 * DRIFT else 2 if worst < 2 * DRIFT else 3)
        for k, (a, b) in enumerate(self.l.beams):
            d = self.l.joints[b] - self.l.joints[a]
            if abs(d[way]) < abs(d[1 - way]) or self.beams[1][k][1] >= 0.75:
                continue
            wide, deep = self.beams[1][k]
            deep = round(deep + more, 3)
            size = max(wide, 0.30 if deep > 0.5 else 0.23), deep
            for i in range(1, self.levels):
                self.beams[i][k] = size
        for own in self.columns:
            for b in range(self.bands[n] + 1):
                if own[b][way] < 1.0:
                    own[b][way] = round(own[b][way] + more, 3)
                    own[b][1 - way] = max(own[b][1 - way],
                                          math.ceil(own[b][way] * 0.45 / 0.05 - 1e-6) * 0.05)
        return True

    def _link(self, k: int) -> bool:
        """Growing a short beam between close columns only draws more shear into it."""
        run = self.runs[k]
        if run[0] in self.links or sum(self.long[i] for i in run) > SHORT:
            return False
        self.links |= set(run)
        for n, i in product(range(self.levels), run):
            self.beams[n][i] = (0.23, 0.35)
        return True

    def _carried(self) -> bool:
        """A beam that carries another one is at least as deep."""
        grew = False
        own = {k: r for r, run in enumerate(self.runs) for k in run}
        for j, way in self.l.through.items():
            below = next(own[k] for k, (a, b) in enumerate(self.l.beams)
                         if j in (a, b) and self._way(k) == way)
            for k, _, _ in self.joined[j]:
                for n in (0, 1):
                    while self._size(n, below)[1] < self._size(n, k)[1] - 1e-6:
                        self._larger_beam(n, below)
                        grew = True
        return grew

    def _way(self, k: int) -> int:
        a, b = (self.l.joints[j] for j in self.l.beams[k])
        return int(abs(b[1] - a[1]) > abs(b[0] - a[0]))

    def _larger_beam(self, n: int, k: int):
        """All typical floors keep one size of each beam."""
        same = [0] if n == 0 else list(range(1, self.levels))
        wide, deep = self._size(n, k)
        if deep < 0.60 or wide >= 0.35:
            deep = round(deep + 0.05, 3)
        else:
            wide = {0.23: 0.30}.get(wide, 0.35)
        if deep > 0.95:
            raise TooMuch("A beam needs more than 950 mm. Try shorter spans.")
        for i, part in product(same, self.runs[k]):
            self.beams[i][part] = (wide, deep)

    def _larger_column(self, c: int, band: int):
        own = self.columns[c]
        x, y = own[band]
        if max(x, y) >= 1.2:
            raise TooMuch("A column needs more than 1.2 m. Try more columns.")
        axis = 0 if x <= y else 1
        own[band][axis] = round(own[band][axis] + 0.05, 3)
        for b in range(band):  # never thinner below
            for a in range(2):
                own[b][a] = max(own[b][a], own[band][a])

    def _left(self) -> list:
        """What the codes ask beyond this design."""
        out, w = [], self.w
        if self.twist > 1.4:
            out.append("The building turns too much in an earthquake: one end moves more than 1.4 "
                       "times the middle. Change the columns (IS 1893-1, table 5).")
        elif self.twist > 1.2:
            out.append("One end moves over 1.2 times the middle in an earthquake. The turning "
                       "mode must be quicker than both others (IS 1893-1, table 5).")
        k = self.stiff[1:]
        if len(k) > 1 and (k[:-1] < 0.95 * k[1:]).any():
            out.append("A storey is less stiff than the one above it (IS 1893-1, table 6).")
        for a in range(2):
            if self.quake.mass[:3 * self.levels, a].sum() < 0.9:
                out.append("The modes hold less than 90% of the mass.")
        if self.links:
            out.append("Some columns stand so close that the beam between them cannot take its "
                       "share in an earthquake. It is taken as a loose link; joining the two "
                       "columns to a wall is better.")
        if max(p.live for p in self.l.panels) > 0.75 * (self.thick * CONCRETE + w.finish):
            out.append("The live load is high: loads on every other span must be checked too "
                       "(IS 456, 22.4.1).")
        return out


def design(layout: Layout, wish: Wish) -> Design:
    if not 1 <= wish.floors <= 15:
        raise ValueError("This tool designs 1 to 15 floors.")
    return _Work(layout, wish).run()


__all__ = ["Bars", "Design", "Layout", "Panel", "TooMuch", "Wish", "design", "grid", "replace"]
