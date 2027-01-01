"""The heat of one room, hour by hour: through walls and roof with all their layers, through the
glass, from people and lamps, and what stays in the brick for the evening.

A heat balance, the method that the professional programs use: every layer is cut into slices, the
inside faces exchange heat with the air and with each other, and the air is held by the machine or
left alone. It is checked against the published cases of ASHRAE Standard 140 (tests/test_heat.py).
"""

import math
from dataclasses import dataclass, field

import numpy as np

SIGMA = 5.67e-8
GLOW = 0.9  # emissivity of plaster, brick, paint and glass
# Heat that the air takes from a face inside, W/(sq m K): up, sideways, down. Still air by
# McAdams, as in the ASHRAE Handbook: 1.52, 1.31 and 0.76 times the cube root of about 4 degrees.
UP, SIDE, DOWN = 2.4, 2.1, 1.2
STEPS = 4  # of an hour
AIR = 1006.0  # J/(kg K)
N_GLASS = 1.526
SOAK = 0.09  # of a clear sheet of 3 mm that lets 83% through


@dataclass(frozen=True)
class Layer:
    thick: float  # m
    k: float  # W/(m K)
    dense: float = 0.0  # kg/cu m; 0 for a layer that stores nothing
    store: float = 0.0  # J/(kg K)


@dataclass(frozen=True)
class Face:
    """A wall, roof or floor of the room, its layers from the far side to the room."""
    area: float
    layers: tuple[Layer, ...]
    way: float = 0.0  # where it looks, degrees clockwise from north
    tilt: float = 90.0  # 0 a roof, 90 a wall, 180 a floor over open air
    far: str = "out"  # out: sun and air. none: the same room behind it. near: a room without AC
    dark: float = 0.6  # share of the sun that it takes up
    sink: float = 0.0  # kept from the other side: degrees under the air outside, for "near"


@dataclass(frozen=True)
class Pane:
    """Glass in an outer wall. Overhang: depth, and how far its edge is above the glass."""
    area: float
    way: float
    u: float
    shgc: float
    high: float = 1.5
    deep: float = 0.0
    gap: float = 0.0
    wide: float = 0.0  # of one window, for the fins
    fin: float = 0.0
    side: float = 0.0


@dataclass
class Room:
    faces: list[Face]
    panes: list[Pane]
    volume: float
    leak: float = 0.5  # air changes an hour
    dense: float = 1.2  # of the air
    wind: float = 3.0  # m/s, for the outer face


@dataclass
class Sky:
    """Hours in a row. Sun as it comes through the middle of each hour."""
    air: np.ndarray
    beam: np.ndarray  # W/sq m, square to the sun
    cloud: np.ndarray  # diffuse on flat ground
    flat: np.ndarray  # all on flat ground
    sun: np.ndarray  # (n, 3): east, north, up
    sky: np.ndarray  # temperature of the sky, as a radiator sees it
    far: np.ndarray = field(default_factory=lambda: np.zeros(0))  # day of the year
    ground: float = 0.2


# Perez and others 1990: brightness of the ring round the sun and of the horizon, by clearness.
_CLEAR = (1.065, 1.23, 1.5, 1.95, 2.8, 4.5, 6.2)
_PEREZ = np.array([
    (-0.008, 0.588, -0.062, -0.060, 0.072, -0.022), (0.130, 0.683, -0.151, -0.019, 0.066, -0.029),
    (0.330, 0.487, -0.221, 0.055, -0.064, -0.026), (0.568, 0.187, -0.295, 0.109, -0.152, -0.014),
    (0.873, -0.392, -0.362, 0.226, -0.462, 0.001), (1.132, -1.237, -0.412, 0.288, -0.823, 0.056),
    (1.060, -1.600, -0.359, 0.264, -1.127, 0.131), (0.678, -0.327, -0.250, 0.156, -1.377, 0.251)])


def normal(way: float, tilt: float) -> np.ndarray:
    a, b = math.radians(way), math.radians(tilt)
    return np.array([math.sin(a) * math.sin(b), math.cos(a) * math.sin(b), math.cos(b)])


def falls(s: Sky, way: float, tilt: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Beam, diffuse of the sky and light from the ground on a face, and the cosine of the beam."""
    n = normal(way, tilt)
    cos = np.clip(s.sun @ n, 0, 1)
    up = np.clip(s.sun[:, 2], 0, 1)
    beam = np.where(up > 0, s.beam, 0) * cos
    zenith = np.arccos(np.clip(up, 0, 1))
    with np.errstate(divide="ignore", invalid="ignore"):
        kz = 1.041 * zenith ** 3
        clear = np.where(s.cloud > 0, ((s.cloud + s.beam) / s.cloud + kz) / (1 + kz), 1)
        mass = 1 / (up + 0.50572 * (96.07995 - np.degrees(zenith)).clip(0.1) ** -1.6364)
    beyond = 1367 * (1 + 0.033 * np.cos(2 * np.pi * s.far / 365)) if len(s.far) else 1367
    bright = np.clip(s.cloud * mass / beyond, 0, 1)
    f = _PEREZ[np.searchsorted(_CLEAR, clear, side="right")]
    ring = np.maximum(0, f[:, 0] + f[:, 1] * bright + f[:, 2] * zenith)
    edge = f[:, 3] + f[:, 4] * bright + f[:, 5] * zenith
    sees = (1 + n[2]) / 2
    sky = s.cloud * ((1 - ring) * sees + ring * cos / np.maximum(0.087, up)
                     + edge * math.sin(math.radians(tilt)))
    return beam, np.maximum(0, sky), s.flat * s.ground * (1 - n[2]) / 2, cos


def through(cos: np.ndarray, panes: int) -> np.ndarray:
    """What clear glass lets through at a slant, as a share of what it lets through square on: what
    both faces throw back (Fresnel, both polarisations) and what the sheet soaks up on the way."""
    def passes(a):
        b = np.arcsin(np.sin(a) / N_GLASS)
        out = 0
        for r in ((np.sin(a - b) / np.sin(a + b)) ** 2, (np.tan(a - b) / np.tan(a + b)) ** 2):
            left = np.exp(-SOAK / np.cos(b))
            t = left * (1 - r) ** 2 / (1 - (r * left) ** 2)
            back = r * (1 + left * t)
            out = out + (t if panes == 1 else t * t / (1 - back * back)) / 2
        return out

    a = np.arccos(np.clip(cos, 1e-4, 0.999999))
    return np.where(np.asarray(cos) <= 0, 0, passes(a) / passes(np.array(1e-3)))


def _all_ways(panes: int) -> float:
    """The same for light from the whole half of the sky."""
    a = (np.arange(90) + 0.5) * math.pi / 180
    w = np.sin(2 * a)
    return float((through(np.cos(a), panes) * w).sum() / w.sum())


def lit(p: Pane, sun: np.ndarray) -> np.ndarray:
    """Share of the glass that the sun reaches past an overhang and fins on both sides."""
    n, a = normal(p.way, 90), math.radians(p.way)
    along = np.array([math.cos(a), -math.sin(a), 0])
    front = sun @ n
    with np.errstate(divide="ignore", invalid="ignore"):
        drop = np.where(front > 1e-6, sun[:, 2] / front, 0) * p.deep - p.gap
        over = np.where(front > 1e-6, np.abs(sun @ along) / front, 0) * p.fin - p.side
    down = np.clip(drop / p.high, 0, 1) if p.deep else 0
    wide = np.clip(over / p.wide, 0, 1) if p.fin and p.wide else 0
    return (1 - down) * (1 - wide)


def _slices(face: Face, step: float) -> tuple[np.ndarray, np.ndarray]:
    """Heat kept by the nodes and how well each passes it to the next, for a sq m. The first node is
    the outer surface and the last one the inner, which keep nothing themselves."""
    keep, pass_ = [0.0], []
    open_ = 0.0  # resistance since the last node
    for y in face.layers:
        if y.dense * y.store <= 0:
            open_ += y.thick / y.k
            continue
        fine = math.sqrt(y.k / (y.dense * y.store) * step)
        n = min(12, max(1, math.ceil(y.thick / (1.5 * fine))))
        half = y.thick / n / y.k / 2
        for _ in range(n):
            pass_.append(1 / (open_ + half))
            keep.append(y.dense * y.store * y.thick / n)
            open_ = half
    pass_.append(1 / max(open_, 1e-6))
    keep.append(0.0)
    return np.array(keep), np.array(pass_)


@dataclass
class Course:
    air: np.ndarray  # mean of each hour
    cool: np.ndarray  # W that the machine takes out, mean of each hour
    warm: np.ndarray
    parts: dict  # W, mean of each hour: what comes in through the glass from the sun ...


def run(room: Room, sky: Sky, heat: np.ndarray, glow: np.ndarray, cool=None, warm=None,
        before: int = 72) -> Course:
    """``heat``: W of people, lamps and things to the air, ``glow``: W that they radiate. ``cool``
    and ``warm``: degrees that the air may reach, NaN where the machine is off. ``before``: hours
    that are run first, taken from the end."""
    hours = len(sky.air)
    off = np.full(hours, np.nan)
    cool = off if cool is None else np.broadcast_to(np.asarray(cool, float), hours)
    warm = off if warm is None else np.broadcast_to(np.asarray(warm, float), hours)
    step = 3600 / STEPS
    faces, panes = room.faces, room.panes
    cut = [_slices(f, step) for f in faces]
    first = np.concatenate([[0], np.cumsum([len(c[0]) for c in cut])]).astype(int)
    n = int(first[-1]) + len(panes) + 2
    star, air = n - 2, n - 1
    a = np.zeros((n, n))
    keep = np.zeros(n)
    drive = np.zeros((hours, n))
    wind = 4 + 4 * room.wind  # ISO 6946

    def join(i, j, w):
        a[i, i] += w
        a[j, j] += w
        a[i, j] -= w
        a[j, i] -= w

    # Every face sees all the others through one point (a star), so that a small room stays right.
    inside = [f.area for f in faces] + [p.area for p in panes]
    whole = sum(inside)
    warm_ = 4 * SIGMA * 298.0 ** 3
    glow_out = GLOW * 4 * SIGMA * 290.0 ** 3
    sun_in, sun_air = np.zeros(hours), np.zeros(hours)
    for p in panes:
        beam, diffuse, ground, cos = falls(sky, p.way, 90)
        sheets = 1 if p.u > 4 else 2
        open_ = lit(p, sky.sun)
        # An overhang hides part of the sky too.
        seen = 1 - 0.5 * p.deep / math.hypot(p.deep, p.gap + p.high / 2) if p.deep else 1.0
        got = p.shgc * p.area * (beam * open_ * through(cos, sheets)
                                 + (diffuse * seen + ground) * _all_ways(sheets))
        taken = 0.06 * sheets  # what the sheets soak up and give to the air of the room
        sun_in += got * (1 - taken)
        sun_air += got * taken
    takes = [f.area * 0.6 for f in faces]
    lost = 0.4 * sum(0.7 * p.area for p in panes) / (sum(takes) + sum(0.7 * p.area for p in panes))
    low = [i for i, f in enumerate(faces) if f.tilt > 135] or list(range(len(faces)))
    for i, f in enumerate(faces):
        k0, k1 = first[i], first[i + 1] - 1
        keep[k0:k1 + 1] = cut[i][0] * f.area
        for j, w in enumerate(cut[i][1]):
            join(k0 + j, k0 + j + 1, w * f.area)
        if f.far == "out":
            n_up = math.cos(math.radians(f.tilt))
            sees = (1 + n_up) / 2 * (math.sqrt((1 + n_up) / 2) if f.tilt < 180 else 0)
            a[k0, k0] += (wind + glow_out) * f.area
            beam, diffuse, ground, _ = falls(sky, f.way, f.tilt) if f.tilt < 180 else (0, 0, 0, 0)
            drive[:, k0] += f.area * (wind * sky.air
                                      + glow_out * (sees * sky.sky + (1 - sees) * sky.air)
                                      + f.dark * (beam + diffuse + ground))
        elif f.far == "near":
            a[k0, k0] += f.area / 0.13
            drive[:, k0] += f.area / 0.13 * (sky.air - f.sink)
        inner = UP if f.tilt > 135 else DOWN if f.tilt < 45 else SIDE
        join(k1, air, inner * f.area)
        ring = warm_ / (1 / GLOW - 1 + 1 / (1 - f.area / whole * 0.5))
        join(k1, star, ring * f.area)
        share = 0.6 / sum(faces[j].area for j in low) * f.area if i in low else 0.0
        drive[:, k1] += sun_in * (share + (0.4 - lost) * takes[i] / sum(takes))
        drive[:, k1] += glow * f.area / whole
    for i, p in enumerate(panes):
        k = first[-1] + i
        core = 1 / max(1 / p.u - 0.13, 0.02)  # from the outside air to the inner face of the glass
        a[k, k] += core * p.area
        # The glass looks at the cold sky as well.
        colder = glow_out * 0.354 * (sky.air - sky.sky) / (wind + glow_out)
        drive[:, k] += core * p.area * (sky.air - colder) + glow * p.area / whole
        join(k, air, SIDE * p.area)
        join(k, star, warm_ / (1 / GLOW - 1 + 1 / (1 - p.area / whole * 0.5)) * p.area)
    blow = room.leak * room.volume * room.dense * AIR / 3600
    a[air, air] += blow
    drive[:, air] += blow * sky.air + heat + sun_air
    keep[air] = room.volume * room.dense * AIR
    solved = np.linalg.inv(a + np.diag(keep / step))
    reach = solved[:, air]
    x = np.full(n, float(np.nanmean(np.where(np.isnan(cool), sky.air, cool))))
    got = Course(np.zeros(hours), np.zeros(hours), np.zeros(hours), {
        "sun": sun_in * (1 - lost) + sun_air})
    push = drive @ solved.T
    hold = solved * (keep / step)
    for h in (k % hours for k in range(-before, hours)):  # the same day again, or the year's end
        t = q = w = 0.0
        for _ in range(STEPS):
            x = hold @ x + push[h]
            now = x[air]
            if now > cool[h]:
                need = (cool[h] - now) / reach[air]
                q -= need
                x = x + reach * need
            elif now < warm[h]:
                need = (warm[h] - now) / reach[air]
                w += need
                x = x + reach * need
            t += x[air]
        got.air[h], got.cool[h], got.warm[h] = t / STEPS, q / STEPS, w / STEPS
    return got
