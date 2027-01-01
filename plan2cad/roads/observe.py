"""What a video shows about a junction beyond the count: queues, waiting, speeds, the signal.

Everything here was seen. Nothing is taken from a simulation, and what the camera could not see
is told as not known. Waiting follows the usual field method: look every few seconds, add up the
standing vehicles, and share that time among those that drove through.
"""

import copy
import math

import numpy as np

from ..model import DrawingError
from .count import KINDS, Gate, Way
from .ground import Ground
from .traffic import RUSH, rush

LOOK = 2.0  # seconds between looks at the queues
STILL = 1.4  # metres a second: slower is standing, the same border as in the simulation
STILL_SIZES = 0.4  # the same without a scale, in sizes of the vehicle itself
GAP = 18.0  # metres of free road that end a queue, as in the simulation
PARKED = 240.0  # seconds without moving, never having driven: parked, no traffic
ONLINE = 1.2  # sizes of a vehicle that it may stand beyond the line and still wait there
HIDDEN = 150.0  # seconds that somebody may stand behind another before being seen again
UNSURE = 0.25  # a distance that may be further off than this part of it is not used
SLOT = 300.0  # seconds in one line of the table over time


def _feet(way: Way) -> np.ndarray:
    """Time, and where the vehicle touches the road."""
    low = 0 if way.down else 0.5
    return np.array([(p[0], p[1], p[5] + low * p[7], p[3]) for p in way.path], float)


class Approach:
    """The vehicles that drove, or stood, towards one line."""

    def __init__(self) -> None:
        self.paths: list[np.ndarray] = []  # time, distance to the line, metres a second, still
        self.view = math.nan  # metres of road the camera sees
        self.crossed: list[tuple] = []  # time, kind, way


def _speeds(path: np.ndarray, where: np.ndarray) -> np.ndarray:
    """How fast it moved around every look, over a little less than a second."""
    t = path[:, 0]
    low = np.maximum(np.searchsorted(t, t - 0.45), 0)
    high = np.minimum(np.searchsorted(t, t + 0.45, "right") - 1, len(t) - 1)
    # At low frame rates a window may contain just the sample itself.
    alone = high == low
    low[alone] = np.maximum(0, low[alone] - 1)
    high[alone] = np.minimum(len(t) - 1, high[alone] + 1)
    span = np.maximum(t[high] - t[low], 1e-6)
    return np.hypot(*(where[high] - where[low]).T) / span


def _past(path: np.ndarray, gate: Gate) -> np.ndarray:
    """How far beyond the line every place is for somebody driving in, in sizes of the vehicle."""
    a, b, into = (np.array(v, float) for v in (gate.a, gate.b, gate.into))
    normal = np.array([-(b - a)[1], (b - a)[0]])
    if normal @ into < 0:
        normal = -normal
    return (path[:, 1:3] - a) @ normal / math.dist(gate.a, gate.b) / path[:, 3]


def mended(paths: list[np.ndarray]) -> list[np.ndarray]:
    """Join the pieces of vehicles that were hidden while they stood: one that vanishes standing
    still and another that appears in the same place later are the same."""
    ends = []
    for path in paths:
        size = np.median(path[:, 3])
        speed = _speeds(path, path[:, 1:3]) / size
        ends.append((speed[-1] < STILL_SIZES, speed[0] < 3 * STILL_SIZES, size))
    order = sorted(range(len(paths)), key=lambda n: paths[n][0, 0])
    chain, taken = {}, set()
    for late in order:
        if not ends[late][1]:
            continue
        begin, best = paths[late][0], None
        for early in order:
            if early == late or early in taken or not ends[early][0]:
                continue
            stop = paths[early][-1]
            wait, size = begin[0] - stop[0], ends[early][2]
            if not 0 < wait < HIDDEN or not 0.6 < ends[late][2] / size < 1.7:
                continue
            off = np.hypot(*(begin[1:3] - stop[1:3])) / size
            if off < 0.7 and (best is None or off + wait / HIDDEN < best[0]):
                best = off + wait / HIDDEN, early
        if best:
            chain[late] = best[1]
            taken.add(best[1])
    out: dict[int, np.ndarray] = {}
    for n in order:  # the earlier piece always comes first
        out[n] = np.vstack([out.pop(chain[n]), paths[n]]) if n in chain else paths[n]
    return list(out.values())


def approaches(ways: list[Way], found: list[tuple], gates: list[Gate],
               ground: Ground | None) -> list[Approach]:
    """Sort every way to the road it came on. One that never reached a line, because it still
    stood there at the end or was lost behind another, goes where the others drove."""
    out = [Approach() for _ in gates]
    first: dict[int, tuple] = {}
    leaving = set()
    for when, gate, sign, _, way in found:
        if sign > 0:
            out[gate].crossed.append((when, way.kind, way))
            first.setdefault(id(way), (when, gate))
        elif id(way) not in first:
            leaving.add(id(way))
    parts, clouds, others, rest = [[] for _ in gates], [[] for _ in gates], [], []
    for way in ways:
        path = _feet(way)
        if id(way) in first:
            when, gate = first[id(way)]
            # Who waits at the front stands on the line, or a little over it.
            over = np.flatnonzero((path[:, 0] > when) & (_past(path, gates[gate]) > ONLINE))
            before = path[: over[0]] if len(over) else path
            if len(before) > 1:
                parts[gate].append(before)
                clouds[gate].append(before[::3])
        elif id(way) in leaving:
            others.append(path[::3])
        else:
            rest.append(path)
    cloud = [np.vstack(c)[:, 1:3] if c else np.zeros((0, 2)) for c in clouds]
    away = np.vstack(others)[:, 1:3] if others else np.zeros((0, 2))
    cloud = [c[:: max(1, len(c) // 600)] for c in cloud]
    away = away[:: max(1, len(away) // 1200)]

    def near(p: np.ndarray, group: np.ndarray) -> float:
        if not len(group):
            return math.inf
        return float(np.median(np.min(np.hypot(p[:, None, 0] - group[None, :, 0],
                                               p[:, None, 1] - group[None, :, 1]), axis=1)))

    for path in rest:
        some = path[:: max(1, len(path) // 12), 1:3]
        gaps = [near(some, c) for c in cloud]
        n = int(np.argmin(gaps)) if gaps else 0
        moved = np.hypot(*np.ptp(path[:, 1:3], axis=0)) / np.median(path[:, 3])
        if (gaps and gaps[n] < 0.8 * np.median(path[:, 3]) and gaps[n] < near(some, away)
                and (_past(path, gates[n]) < ONLINE).mean() > 0.8
                and not (moved < 1.5 and path[-1, 0] - path[0, 0] > PARKED)):
            parts[n].append(path)

    for gate, mine, group in zip(gates, parts, out):
        mine = mended(mine)
        if ground is not None:
            middle = ground.metres([(np.array(gate.a) + gate.b) / 2])[0]
            spots = [ground.metres(p[:, 1:3]) for p in mine]
            whole = np.vstack(spots) if spots else np.zeros((0, 2))
            whole = whole[np.isfinite(whole).all(1)]
            if len(whole) < 5 or not np.isfinite(middle).all():
                continue
            back = np.median(whole, axis=0) - middle
            back /= max(np.hypot(*back), 1e-9)
            # Far away a slip of the marks moves everything: there the scale says nothing.
            some = np.vstack(mine)[:, 1:3]
            some = some[:: max(1, len(some) // 800)]
            away_ = (ground.metres(some) - middle) @ back
            bad = away_[(ground.doubt(some, (np.array(gate.a) + gate.b) / 2) > UNSURE)
                        & (away_ > 8)]
            limit = float(np.percentile(bad, 2)) if len(bad) else math.inf
        for n, path in enumerate(mine):
            if ground is None:
                speed = _speeds(path, path[:, 1:3]) / path[:, 3]
                far = np.zeros(len(path))
                still = speed < STILL_SIZES
            else:
                good = np.isfinite(spots[n]).all(1)
                if good.sum() < 2:
                    continue
                path, spot = path[good], spots[n][good]
                speed = _speeds(path, spot)
                far, still = (spot - middle) @ back, speed < STILL
                near_ = far <= limit
                if near_.sum() < 2:
                    continue
                path, far, speed, still = path[near_], far[near_], speed[near_], still[near_]
            group.paths.append(np.column_stack([path[:, 0], far, speed, still]))
        if ground is not None and group.paths:
            reach = [p[:, 1].max() for p in group.paths]
            group.view = float(np.percentile(reach, 80))
    return out


def looks(group: Approach, start: float, end: float) -> tuple[np.ndarray, np.ndarray]:
    """How many stood there at every look, and how far back the queue reached, in metres."""
    times = np.arange(start + LOOK / 2, end, LOOK)
    standing: list[list[float]] = [[] for _ in times]
    for path in group.paths:
        first = int(np.searchsorted(times, path[0, 0]))
        last = int(np.searchsorted(times, path[-1, 0], "right"))
        for n in range(first, last):
            k = int(np.abs(path[:, 0] - times[n]).argmin())
            # Somebody hidden for a moment while standing still stands there.
            later = k + int(path[k, 0] < times[n])
            near = abs(path[k, 0] - times[n]) < 0.5
            if path[k, 3] and (near or (path[later - 1, 3] and path[later, 3])):
                standing[n].append(float(path[k, 1]))
    number = np.array([len(s) for s in standing], float)
    length = np.zeros(len(times))
    if not math.isnan(group.view):
        for n, s in enumerate(standing):
            tail = 0.0
            for d in sorted(max(0.0, v) for v in s):
                if d - tail > GAP:
                    break
                tail = d
            length[n] = tail
    return number, length


def _apart(values: np.ndarray, start: float, end: float) -> float:
    """How far off the mean may be, from how much parts of the time differ among themselves."""
    parts = np.array_split(values, max(2, min(10, int((end - start) // 90))))
    means = np.array([p.mean() for p in parts if len(p)])
    return 1.96 * float(means.std(ddof=1)) / math.sqrt(len(means)) if len(means) > 1 else math.nan


def _number(value: float, digits: int = 1) -> float | None:
    return None if not math.isfinite(value) else round(float(value), digits)


def length(seconds: float) -> str:
    """How long a film is, in words."""
    return f"{seconds:.0f} seconds" if seconds < 120 else f"{seconds / 60:.3g} minutes"


def period(groups: list[Approach], start: float, end: float) -> list[dict]:
    """The figures of every road for a part of the video."""
    if not all(isinstance(t, (int, float)) and math.isfinite(t) for t in (start, end)) or not (
            0 <= start < end):
        raise DrawingError("Give a non-negative start and a later end time in seconds.")
    out, minutes = [], (end - start) / 60
    for group in groups:
        through = [c for c in group.crossed if start <= c[0] < end]
        count = len(through)
        standing, length = looks(group, start, end)
        known = not math.isnan(group.view)
        queue = float(np.percentile(length, 95)) if known and len(length) else math.nan
        moving = np.concatenate([p[(p[:, 3] == 0) & (p[:, 0] >= start) & (p[:, 0] < end), 2]
                                 for p in group.paths] or [np.zeros(0)]) if known else np.zeros(0)
        mean = float(standing.mean()) if len(standing) else 0.0
        bins = int((end - start) // RUSH)
        steps = [int((c[0] - start) // RUSH) for c in through]
        out.append({
            "vehicles": count,
            "hour": round(count * 3600 / (end - start)),
            "hour_off": round(1.96 * math.sqrt(max(count, 1)) / minutes * 60),
            "kinds": {k: sum(c[1] == n for c in through) for n, k in enumerate(KINDS)},
            "rush": round(rush(np.bincount(steps, minlength=bins)[:bins].tolist()), 2),
            "standing": round(mean, 2),
            "standing_off": _number(_apart(standing, start, end), 2),
            "stopped": _number(mean * (end - start) / count) if count else None,
            "queue": _number(queue, 0),
            "view": _number(group.view, 0),
            # The queue ran out of the picture: it was at least this long.
            "beyond": bool(known and (length > 0.9 * group.view).mean() > 0.05),
            "speed": _number(float(np.percentile(moving, 85)) * 3.6, 0)
            if len(moving) > 60 else None,
        })
    return out


def pairs(found: list[tuple], roads: int) -> list:
    """From which line to which, by kind, for the vehicles that were followed all the way."""
    out = np.zeros((roads, roads, len(KINDS)), int)
    inside: dict[int, int] = {}
    for _, gate, sign, _, way in found:
        if sign > 0:
            inside[id(way)] = gate
        elif id(way) in inside:
            out[inside.pop(id(way)), gate, way.kind] += 1
    return out.tolist()


def slots(groups: list[Approach], seconds: float) -> list[dict]:
    """The count over time, in parts of five minutes; a last short part is left out."""
    out = []
    for n in range(int(seconds // SLOT)):
        start = n * SLOT
        out.append({"minute": round(start / 60), "roads": [
            [sum(start <= t < start + SLOT and kind == k for t, kind, _ in g.crossed)
             for k in range(len(KINDS))] for g in groups]})
    return out


def signal(groups: list[Approach], seconds: float, left: set[int] = frozenset()) -> dict | None:
    """The cycle of a signal and the green of every road, if the traffic shows one that repeats.

    At a signal every road drives at the same part of each cycle. The cycle is the time at which
    the video, laid over itself, shows that most clearly. ``left`` are vehicles that turned left,
    which often need no green. Signals worked by hand do not repeat, and give nothing.
    """
    times = [np.array([t for t, _, way in g.crossed if id(way) not in left]) for g in groups]
    busy = [n for n, t in enumerate(times) if len(t) >= 20]
    if len(busy) < 2 or seconds < 240:
        return None
    parts = 12

    def clear(cycle: float) -> float:
        """How uneven the roads drive over the cycle; about 1 when there is no pattern."""
        whole = 0.0
        for n in busy:
            hist = np.bincount((times[n] % cycle / cycle * parts).astype(int) % parts,
                               minlength=parts)
            usual = len(times[n]) / parts
            whole += ((hist - usual) ** 2 / usual).sum() / (parts - 1) / len(times[n])
        return whole / len(busy)

    tried = np.arange(35, min(240, seconds / 4), 0.5)
    if not len(tried):
        return None
    score = np.array([clear(c) for c in tried])
    best = float(score.max())
    usual = 1 / float(np.mean([len(times[n]) for n in busy]))
    # All in a quarter of the cycle would give 0.27, all in half of it 0.09, and chance 1 / count.
    if best < 0.05 or best < 4 * usual:
        return None
    # Twice the cycle repeats as well: the shortest that is nearly as clear is the real one.
    good = np.flatnonzero(score > 0.8 * best)
    first = good[: np.flatnonzero(np.diff(good) > 4)[0] + 1] if (np.diff(good) > 4).any() else good
    cycle = float(tried[first[score[first].argmax()]])
    fine = np.arange(cycle - 0.6, cycle + 0.61, 0.05)
    cycle = float(fine[np.argmax([clear(c) for c in fine])])

    greens = []
    for n, t in enumerate(times):
        if n not in busy:
            greens.append(None)
            continue
        phase = np.sort(t % cycle)
        many = math.ceil(0.9 * len(phase))
        twice = np.concatenate([phase, phase + cycle])
        spans = twice[many - 1:many - 1 + len(phase)] - twice[:len(phase)]
        k = int(spans.argmin())
        greens.append({"start": float(phase[k]), "green": float(spans[k])})
    if any(greens[n]["green"] > 0.8 * cycle for n in busy):
        return None
    zero = min(greens[n]["start"] for n in busy)
    return {"cycle": round(cycle, 1),
            "roads": [g and {"start": round((g["start"] - zero) % cycle, 1),
                             "green": round(g["green"], 1)} for g in greens]}


def together(seen: dict) -> list[tuple[int, int]]:
    """Roads whose greens overlap for more than half of the shorter one."""
    out, cycle = [], seen["cycle"]
    known = [(n, r) for n, r in enumerate(seen["roads"]) if r]
    for k, (i, a) in enumerate(known):
        for j, b in known[k + 1:]:
            shared = 0.0
            for shift in (-cycle, 0, cycle):
                shared += max(0.0, min(a["start"] + a["green"], b["start"] + shift + b["green"])
                              - max(a["start"], b["start"] + shift))
            if shared > 0.5 * min(a["green"], b["green"]):
                out.append((i, j))
    return out


def whole(got: dict, turns: list[list[str]], ground: Ground | None) -> dict:
    """All that was seen, for the page: the entire video, and its two halves apart so that one
    can set the simulation and the other test it."""
    seconds, gates, found = got["seconds"], got["gates"], got["found"]
    groups = approaches(got["ways"], found, gates, ground)
    left, inside = set(), {}
    for _, gate, sign, _, way in found:
        if sign > 0:
            inside[id(way)] = gate
        elif id(way) in inside and turns[inside[id(way)]][gate] == "left":
            left.add(id(way))
    seen = {"seconds": seconds, "scaled": ground is not None,
            "roads": period(groups, 0, seconds), "pairs": pairs(found, len(gates)),
            "slots": slots(groups, seconds), "signal": signal(groups, seconds, left),
            "halves": [period(groups, 0, seconds / 2), period(groups, seconds / 2, seconds)]
            if seconds >= 600 else None}
    if seen["halves"]:  # what the first half shows alone, for a fair test on the second
        early = [copy.copy(g) for g in groups]
        for g in early:
            g.crossed = [c for c in g.crossed if c[0] < seconds / 2]
        seen["signal_first"] = signal(early, seconds / 2, left)
        if seen["signal_first"]:
            seen["signal_first"]["together"] = together(seen["signal_first"])
    if seen["signal"]:
        seen["signal"]["together"] = together(seen["signal"])
    if got.get("people") is not None:
        minutes = seconds / 60
        many = [sum(at == n for _, at in got["people"]) for n in range(len(gates))]
        seen["people"] = [{"walked": n, "hour": round(n / minutes * 60),
                           "hour_off": round(1.96 * math.sqrt(max(n, 1)) / minutes * 60)}
                          for n in many]
    return seen
