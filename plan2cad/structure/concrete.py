"""Sections of reinforced concrete by the limit state method of IS 456:2000, with the limits of
IS 13920:2016 for earthquakes.

Lengths in mm, forces in N, moments in N mm, strengths in N/sq mm. Nothing here knows a building.
"""

import math
from functools import lru_cache

import numpy as np

ES = 2e5
BARS = (12, 16, 20, 25)
# Table 19: steel in %, and what the concrete alone carries in shear for M20, M25, M30, M35, M40.
_PT = (0.15, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 2.75, 3.0)
_TC = {20: (0.28, 0.36, 0.48, 0.56, 0.62, 0.67, 0.72, 0.75, 0.79, 0.81, 0.82, 0.82, 0.82),
       25: (0.29, 0.36, 0.49, 0.57, 0.64, 0.70, 0.74, 0.78, 0.82, 0.85, 0.88, 0.90, 0.92),
       30: (0.29, 0.37, 0.50, 0.59, 0.66, 0.71, 0.76, 0.80, 0.84, 0.88, 0.91, 0.94, 0.96),
       35: (0.29, 0.37, 0.50, 0.59, 0.67, 0.73, 0.78, 0.82, 0.86, 0.90, 0.93, 0.96, 0.99),
       40: (0.30, 0.38, 0.51, 0.60, 0.68, 0.74, 0.79, 0.84, 0.88, 0.92, 0.95, 0.98, 1.01)}
_TMAX = {20: 2.8, 25: 3.1, 30: 3.5, 35: 3.7, 40: 4.0}  # table 20
GRADES = tuple(_TC)
# Cold worked bars (fig. 23A): share of the design stress, and the strain beyond the elastic one.
_KNEE = ((0.8, 0.0), (0.85, 0.0001), (0.9, 0.0003), (0.95, 0.0007), (0.975, 0.001), (1.0, 0.002))
# Table 26: panels held on four sides, ly/lx, then for each case the short span at the edges and in
# the middle, and the two figures of the long span.
RATIO = (1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.75, 2.0)
PANELS = {
    1: ((.032, .037, .043, .047, .051, .053, .060, .065),
        (.024, .028, .032, .036, .039, .041, .045, .049), .032, .024),
    2: ((.037, .043, .048, .051, .055, .057, .064, .068),
        (.028, .032, .036, .039, .041, .044, .048, .052), .037, .028),
    3: ((.037, .044, .052, .057, .063, .067, .077, .085),
        (.028, .033, .039, .044, .047, .051, .059, .065), .037, .028),
    4: ((.047, .053, .060, .065, .071, .075, .084, .091),
        (.035, .040, .045, .049, .053, .056, .063, .069), .047, .035),
    5: ((.045, .049, .052, .056, .059, .060, .065, .069),
        (.035, .037, .040, .043, .044, .045, .049, .052), 0.0, .035),
    6: ((0,) * 8, (.035, .043, .051, .057, .063, .068, .080, .088), .045, .035),
    7: ((.057, .064, .071, .076, .080, .084, .091, .097),
        (.043, .048, .053, .057, .060, .064, .069, .073), 0.0, .043),
    8: ((0,) * 8, (.043, .051, .059, .065, .071, .076, .087, .096), .057, .043),
    9: ((0,) * 8, (.056, .064, .072, .079, .085, .089, .100, .107), 0.0, .056)}


def area(dia: float) -> float:
    return math.pi * dia * dia / 4


def steel(strain, fy: float):
    """Stress in a bar at a strain, in compression or tension."""
    e, top = np.abs(strain), fy / 1.15
    if fy <= 250:
        return np.sign(strain) * np.minimum(e * ES, top)
    at = [0.0] + [k * top / ES + more for k, more in _KNEE]
    return np.sign(strain) * np.interp(e, at, [0.0] + [k * top for k, _ in _KNEE])


def deepest(fy: float) -> float:
    """The neutral axis may lie no deeper, as a share of the effective depth (38.1)."""
    return 0.0035 / (0.0055 + 0.87 * fy / ES)


def limit(b: float, d: float, fck: float, fy: float) -> float:
    """The most that a section carries with steel in the tension side alone (G-1.1 c)."""
    k = deepest(fy)
    return 0.36 * k * (1 - 0.42 * k) * b * d * d * fck


def flexure(m: float, b: float, d: float, fck: float, fy: float, top: float = 50.0):
    """Steel for a moment: in tension and, where the concrete is not enough, in compression."""
    most = limit(b, d, fck, fy)
    alone = min(m, most)
    x = (1 - math.sqrt(1 - 4 * 0.42 * alone / (0.36 * fck * b * d * d))) / 0.84  # of d
    tension = 0.36 * fck * b * x * d / (0.87 * fy)
    if m <= most:
        return tension, 0.0
    lever = d - top
    strain = 0.0035 * (1 - top / (deepest(fy) * d))
    stress = float(steel(strain, fy)) - 0.446 * fck
    return tension + (m - most) / (0.87 * fy * lever), (m - most) / (stress * lever)


def _stress(strain: float, fy: float) -> float:
    """``steel`` for one bar, without the cost of arrays."""
    e, top = abs(strain), fy / 1.15
    way = 1 if strain >= 0 else -1
    if fy <= 250 or e * ES <= 0.8 * top:
        return way * min(e * ES, top)
    low, at = 0.8, 0.8 * top / ES
    for k, more in _KNEE[1:]:
        far = k * top / ES + more
        if e <= far:
            return way * top * (low + (k - low) * (e - at) / (far - at))
        low, at = k, far
    return way * top


@lru_cache(maxsize=20000)
def holds(ast: float, asc: float, b: float, d: float, fck: float, fy: float,
          top: float = 50.0) -> float:
    """The moment that a section with this steel carries."""
    low, high = 1e-4, 1.0
    for _ in range(50):
        x = (low + high) / 2
        xu = x * d
        press = 0.36 * fck * b * xu
        if asc:
            s = (_stress(0.0035 * (1 - top / xu), fy))
            press += asc * (s - (0.446 * fck if s > 0 else 0))
        pull = ast * (_stress(0.0035 * (1 - x) / x, fy))
        low, high = (x, high) if press < pull else (low, x)
    xu = min(x, deepest(fy)) * d
    out = 0.36 * fck * b * xu * (d - 0.42 * xu)
    if asc:
        s = (_stress(0.0035 * (1 - top / xu), fy))
        out += asc * (s - (0.446 * fck if s > 0 else 0)) * (d - top)
    return out


def bare_shear(pt: float, fck: float) -> float:
    """Table 19, in between by a straight line."""
    return float(np.interp(pt, _PT, _TC[min(40, int(fck // 5 * 5))]))


def stirrups(v: float, b: float, d: float, pt: float, fck: float, fy: float, dia: float = 8,
             legs: int = 2, alone: bool = True) -> float | None:
    """Spacing of upright links in mm, None where the section is too small for any link (40.4).
    ``alone``: the concrete helps."""
    stress = v / (b * d)
    if stress > _TMAX[min(40, int(fck // 5 * 5))]:
        return None
    fy = min(fy, 415.0)
    a = legs * area(dia)
    far = min(300.0, 0.75 * d, 0.87 * fy * a / (0.4 * b))  # 26.5.1.5 and 26.5.1.6
    left = v - (bare_shear(pt, fck) * b * d if alone else 0)
    return min(far, 0.87 * fy * a * d / left) if left > 0 else far


def slender(pt: float, fs: float) -> float:
    """Fig. 4: how much longer a span may be with little steel under little stress."""
    k = 0.225 + 0.00322 * fs + 0.625 * math.log10(max(pt, 0.05))
    return min(2.0, 1 / k) if k > 0 else 2.0


def panel(ratio: float, short_held: int, long_held: int) -> tuple[float, float, float, float]:
    """Moment figures of a slab on four sides: short span at the edge and in the middle, long span
    at the edge and in the middle. ``short_held``, ``long_held``: how many of the two short and two
    long edges go on into the next slab."""
    case = {(2, 2): 1, (1, 2): 2, (2, 1): 3, (1, 1): 4, (0, 2): 5, (2, 0): 6, (0, 1): 7, (1, 0): 8,
            (0, 0): 9}[short_held, long_held]
    edge, mid, edge_y, mid_y = PANELS[case]
    r = min(max(ratio, 1.0), 2.0)
    return float(np.interp(r, RATIO, edge)), float(np.interp(r, RATIO, mid)), edge_y, mid_y


# --------------------------------------------------------------------------- #
# Columns
# --------------------------------------------------------------------------- #


@lru_cache(maxsize=4000)
def curve(b: float, h: float, rows: tuple, fck: float, fy: float) -> tuple:
    """Load and moment that a column carries together, for bending over the depth ``h``.
    ``rows``: (distance from the pressed edge, steel area). By 38.1 and 39.1."""
    n = 80
    y = (np.arange(n) + 0.5) * h / n
    at, a = np.array([r[0] for r in rows]), np.array([r[1] for r in rows])
    xs = np.concatenate([np.linspace(0.04, 1.0, 60), 1 + np.geomspace(0.01, 30, 50)]) * h
    strain0 = np.where(xs <= h, 0.0035, 0.002 * xs / (xs - 3 * h / 7))
    e = strain0[:, None] * (1 - y / xs[:, None])
    k = np.clip(e / 0.002, 0, 1)
    press = 0.446 * fck * (2 * k - k * k)
    bar = strain0[:, None] * (1 - at / xs[:, None])
    k = np.clip(bar / 0.002, 0, 1)
    force = a * (steel(bar, fy) - 0.446 * fck * (2 * k - k * k))
    p = press.sum(axis=1) * b * h / n + force.sum(axis=1)
    m = (press * (h / 2 - y)).sum(axis=1) * b * h / n + (force * (h / 2 - at)).sum(axis=1)
    pull = -0.87 * fy * a.sum()
    return np.concatenate([[pull], p]), np.concatenate([[0.0], m])


def bends(p, b: float, h: float, rows: tuple, fck: float, fy: float):
    """The moment that a column carries beside the load ``p``; 0 where the load is too much."""
    ps, ms = curve(b, h, rows, fck, fy)
    return np.maximum(0.0, np.interp(p, ps, ms, left=0.0, right=0.0))


def squash(b: float, h: float, a: float, fck: float, fy: float) -> float:
    """Puz of 39.6."""
    return 0.45 * fck * (b * h - a) + 0.75 * fy * a


def used(p, mx, my, b: float, h: float, bars: "Cage", fck: float, fy: float):
    """How much of a column the load and both moments use up, 1 is all (39.6)."""
    x, y = (np.maximum(1.0, bends(p, *s, fck, fy)) for s in (
        (b, h, bars.over_h), (h, b, bars.over_b)))
    n = np.interp(p / squash(b, h, bars.area, fck, fy), (0.2, 0.8), (1.0, 2.0))
    return (np.abs(mx) / x) ** n + (np.abs(my) / y) ** n


class Cage:
    """Bars of a column: ``along_b`` and ``along_h`` count them on a side, corners in both."""

    def __init__(self, b: float, h: float, along_b: int, along_h: int, dia: int, cover: float = 40):
        self.along, self.dia = (along_b, along_h), dia
        self.count = 2 * (along_b + along_h) - 4
        self.area = self.count * area(dia)
        edge = self.edge = cover + 8 + dia / 2
        self.over_h = self._rows(h, edge, along_b, along_h)
        self.over_b = self._rows(b, edge, along_h, along_b)

    def _rows(self, deep: float, edge: float, flat: int, up: int) -> tuple:
        at = np.linspace(edge, deep - edge, up)
        return tuple((round(float(y), 3), (flat if n in (0, up - 1) else 2) * area(self.dia))
                     for n, y in enumerate(at))

    def __str__(self):
        return f"{self.count}-{self.dia}"


@lru_cache(maxsize=200)
def cages(b: float, h: float, cover: float = 40) -> tuple:
    """Bars that fit a column, the lightest first: 0.8 to 4%, no two further apart than 200 mm."""
    out = []
    for dia in BARS:
        need = [max(2, math.ceil((s - 2 * cover - 16 - dia) / 200) + 1) for s in (b, h)]
        for more_b in range(3):
            for more_h in range(3):
                n = need[0] + more_b, need[1] + more_h
                if any((s - 2 * cover - 16 - dia) / (k - 1) < dia + 40 for s, k in zip((b, h), n)):
                    continue
                c = Cage(b, h, *n, dia, cover)
                if 0.008 <= c.area / (b * h) <= 0.04:
                    out.append(c)
    return tuple(sorted(out, key=lambda c: (c.area, c.count)))


# --------------------------------------------------------------------------- #
# Footings
# --------------------------------------------------------------------------- #


def footing(load: float, side: float, b: float, h: float, fck: float, fy: float) -> tuple:
    """Depth and steel in sq mm for a metre, of a square footing under a factored load. The soil
    presses evenly. Shear right through at the distance d, and round the column at d/2 (34.2.4)."""
    q = load / side ** 2
    arm = (side - min(b, h)) / 2
    moment = q * arm * arm / 2  # for 1 mm of width
    ks = min(1.0, 0.5 + min(b, h) / max(b, h))
    around = ks * 0.25 * math.sqrt(fck)
    for d in np.arange(200.0, 3000.0, 10.0):
        if moment > limit(1, d, fck, fy):
            continue
        ast = max(flexure(moment, 1, d, fck, fy)[0], 0.0012 * (d + 60))
        punch = load - q * (b + d) * (h + d)
        if punch > around * 2 * (b + h + 2 * d) * d:
            continue
        if q * max(0.0, arm - d) <= bare_shear(100 * ast / d, fck) * d:
            return float(d), 1000 * ast
    return math.inf, math.inf
