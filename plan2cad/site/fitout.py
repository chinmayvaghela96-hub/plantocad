"""Where the fittings of a toilet and a kitchen go. Every free place along the walls is tried."""

import functools

import numpy as np
import shapely
from shapely.geometry import Point, Polygon

from .rooms import Fit, Room

# Indian Standard 2064:1993: worktop at most 800 high and 600 deep, basin axis 500 mm from a side
# wall with 600 mm in front, mirror from 1200 mm, shower at most 2200 mm. The other sizes are usual
# ones of the shops.
WC, BASIN = (0.37, 0.68), (0.50, 0.42)
COUNTER, HOB, SINK, FRIDGE = 0.60, 0.60, 0.60, 0.70
STEP = 0.05


def blocked(room: Room, deep: float = 0.7) -> Polygon:
    """Floor that must stay free for the doors."""
    out = []
    for o in room.openings:
        if o.kind != "door":
            continue
        for n in range(len(room.sides)):
            out += [room.patch(n, a, b, deep) for a, b, x in room.cuts(n, "door") if x is o]
        if o.swing is not None and o.swing.intersection(room.shape).area > 0.4 * o.swing.area:
            out.append(o.swing)
    return shapely.union_all(out) if out else Polygon()


def door_at(room: Room) -> Point:
    doors = [o for o in room.openings if o.kind == "door"]
    return shapely.union_all([d.shape for d in doors]).centroid if doors else room.shape.centroid


def _places(room: Room, size, zone, front: float, taken, corners=False) -> list[tuple]:
    """(side, a, b, body, body with the free floor before it, to the nearer corner)"""
    wide, deep = size
    inner, out = room.shape.buffer(0.01), []
    shapely.prepare([inner, taken])
    for n, (_, _, length) in enumerate(room.sides):
        if length < wide:
            continue
        spots = [0.0, length - wide] if corners else \
            np.unique(np.round([*np.arange(0, length - wide + 1e-6, STEP), length - wide], 3))
        a, half = np.asarray(spots, float), max(zone, wide) / 2
        m = a + wide / 2
        a = a[(m - half >= -0.011) & (m + half <= length + 0.011)]
        m = a + wide / 2
        bodies = _patches(room, n, a, a + wide, deep)
        frees = _patches(room, n, m - half, m + half, deep + front)
        good = shapely.contains(inner, bodies) & shapely.contains(inner, frees)
        hit = np.nonzero(good & shapely.intersects(taken, bodies))[0]
        good[hit] = shapely.area(shapely.intersection(bodies[hit], taken)) <= 1e-4
        out += [(n, a[i], a[i] + wide, bodies[i], frees[i], min(a[i], length - a[i] - wide))
                for i in np.nonzero(good)[0]]
    return out


def _patches(room: Room, side: int, a: np.ndarray, b: np.ndarray, deep: float) -> np.ndarray:
    """``Room.patch`` for many stretches of one side at once."""
    p, d, _ = room.sides[side]
    far = np.array([-d[1], d[0]]) * deep
    low, high = p + d * a[:, None], p + d * b[:, None]
    return shapely.polygons(np.stack([low, high, high + far, low + far], axis=1))


def _apart(p: list, q: list, shared=False) -> np.ndarray:
    """Which pairs work: no body in another body or in the free floor of another."""
    b, f = np.array([x[3] for x in p])[:, None], np.array([x[4] for x in p])[:, None]
    c, g = np.array([x[3] for x in q])[None], np.array([x[4] for x in q])[None]
    return _clear(b, g) & _clear(b if shared else f, c)


def _clear(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Which pairs overlap by less than a square centimetre.

    The boxes round two shapes settle nearly all pairs, in a room that stands askew the boxes
    along its walls. Only what they leave open is cut out.
    """
    out, open_ = _boxes(a, b)
    if np.count_nonzero(open_) > 50:
        x, y = np.diff(shapely.get_coordinates(a[0, 0])[:2], axis=0)[0]
        size = np.hypot(x, y)
        turn = np.array([[x, -y], [y, x]]) / size
        clear, still = _boxes(*(shapely.transform(s, lambda q: q @ turn) for s in (a, b)))
        out, open_ = np.where(open_, clear, out), open_ & still
    i, j = np.nonzero(open_)
    if len(i):
        out[i, j] = shapely.area(shapely.intersection(a[i, 0], b[0, j])) < 1e-4
    return out


def _boxes(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """What boxes can say: which pairs are clear, and which stay open. Shapes share at most what
    their boxes share, and at least that less what each shape leaves free of its own box."""
    p, q = shapely.bounds(a), shapely.bounds(b)
    sides = np.maximum(np.minimum(p[..., 2:], q[..., 2:]) - np.maximum(p[..., :2], q[..., :2]), 0)
    most = sides[..., 0] * sides[..., 1]
    least = most - _free(a, p) - _free(b, q)
    clear = most < 1e-4 - 1e-9
    return clear, ~clear & (least <= 1e-4 + 1e-9)


def _free(shape: np.ndarray, box_: np.ndarray) -> np.ndarray:
    return (box_[..., 2] - box_[..., 0]) * (box_[..., 3] - box_[..., 1]) - shapely.area(shape)


def _once(place):
    """The same room is asked for by several sheets. Its shape and doors are part of the key."""
    @functools.wraps(place)
    def kept(room: Room, *more):
        key = (place.__name__, more, room.shape.wkb, len(room.lines), tuple(
            (o.kind, o.shape.wkb, o.swing.wkb if o.swing is not None else b"")
            for o in room.openings))
        if key not in room.placed:
            room.placed[key] = place(room, *more)
        fits, notes = room.placed[key]
        return list(fits), list(notes)

    return kept


@_once
def toilet(room: Room, wanted=("wc", "basin", "shower")) -> tuple[list[Fit], list[str]]:
    """The best places, and what did not fit."""
    door = door_at(room)
    glass = [o.shape.centroid for o in room.openings if o.kind == "window"]
    # shower, free width of WC, floor before WC and basin: roomy first, then tight
    # and the floor inside the door. In the tight ones people also stand on the shower floor.
    for shower, zone, side, front, inside in (
            ((1.2, 0.9), 0.9, 1.0, 0.6, 0.7), ((0.9, 0.9), 0.8, 1.0, 0.6, 0.7),
            ((0.9, 0.9), 0.8, 0.8, 0.6, 0.7), ((0.9, 0.8), 0.76, 0.7, 0.5, 0.6),
            ((0.9, 0.8), 0.76, 0.6, 0.5, 0.5), ((0.75, 0.75), 0.70, 0.55, 0.45, 0.45)):
        taken, shared = blocked(room, inside), side < 0.75
        lists = []
        for kind in wanted:
            if kind == "shower":
                spots = _places(room, shower, 0, 0, taken, True)
                if shower[0] != shower[1]:
                    spots += _places(room, shower[::-1], 0, 0, taken, True)
            else:
                size = WC if kind == "wc" else BASIN
                wide = zone if kind == "wc" else side
                spots = _places(room, size, wide, front, taken)
            lists.append(spots)
        if not all(lists):
            continue
        worth = []
        for kind, spots in zip(wanted, lists):
            far = shapely.distance(np.array([s[3] for s in spots]), door)
            edge = np.array([s[5] for s in spots])
            pull = {"shower": 0.9, "wc": 0.25, "basin": -0.35}[kind]
            v = pull * far - (0.25 * edge if kind != "shower" else 0)
            if kind == "shower" and glass:
                v -= 0.1 * shapely.distance(np.array([s[3] for s in spots]), glass[0])
            worth.append(v)
        best = _choose(lists, worth, shared and wanted[-1] == "shower")
        if best:
            fits = [Fit(k, s[0], s[1], s[2], (WC if k == "wc" else BASIN)[1] if k != "shower"
                        else _deep(room, s), s[3]) for k, s in zip(wanted, best)]
            return fits, []
    if len(wanted) > 1:
        drop = "shower" if "shower" in wanted else "basin" if "basin" in wanted else wanted[-1]
        fits, lost = toilet(room, tuple(w for w in wanted if w != drop))
        return fits, [drop, *lost]
    return [], list(wanted)


def _deep(room: Room, spot) -> float:
    return spot[3].area / (spot[2] - spot[1])


def _choose(lists: list, worth: list, shared=False):
    if len(lists) == 1:
        return [lists[0][int(np.argmax(worth[0]))]]

    def pair(i, j):
        near = np.array([[a[0] == b[0] for b in lists[j]] for a in lists[i]])
        apart = _apart(lists[i], lists[j], shared and j == len(lists) - 1)
        return np.where(apart, 0.25 * near, -np.inf)

    if len(lists) == 2:
        v = worth[0][:, None] + worth[1][None] + pair(0, 1)
        i, j = np.unravel_index(int(np.argmax(v)), v.shape)
        return [lists[0][i], lists[1][j]] if np.isfinite(v[i, j]) else None
    ab, ac, bc = pair(0, 1), pair(0, 2), pair(1, 2)
    best = None
    for c in range(len(lists[2])):
        v = worth[0][:, None] + worth[1][None] + ab + ac[:, c][:, None] + bc[:, c][None]
        i, j = np.unravel_index(int(np.argmax(v)), v.shape)
        if np.isfinite(v[i, j]) and (best is None or v[i, j] + worth[2][c] > best[0]):
            best = v[i, j] + worth[2][c], [lists[0][i], lists[1][j], lists[2][c]]
    return best and best[1]


@_once
def kitchen(room: Room) -> tuple[list[Fit], list[str]]:
    """A worktop along one wall, an L or a U: the longest that leaves room to stand."""
    taken, sides = blocked(room, 0.75), room.sides
    runs: dict[int, tuple[float, float]] = {}
    for n, (_, _, length) in enumerate(sides):
        free = [(0.0, length)]
        for a, b, _ in room.cuts(n, "door"):
            free = [r for s, e in free for r in ((s, min(e, a - 0.05)), (max(s, b + 0.05), e))
                    if r[1] - r[0] > 0.5]
        good = []
        for a, b in free:  # shorten it until no door hits it
            grid = np.arange(a, b + 1e-6, STEP)
            clear = [room.patch(n, s, min(s + STEP, b), COUNTER).intersection(taken).area < 1e-4
                     and room.shape.buffer(0.01).contains(room.patch(n, s, min(s + STEP, b),
                                                                     COUNTER))
                     for s in grid[:-1]]
            start = None
            for s, ok in zip([*grid[:-1], grid[-1]], [*clear, False]):
                if ok and start is None:
                    start = s
                if not ok and start is not None:
                    good.append((start, min(s, b) if s < grid[-1] else b))
                    start = None
        if good:
            runs[n] = max(good, key=lambda r: r[1] - r[0])
    best = None
    many = len(sides)
    for n in runs:
        for group in ([n], [n, (n + 1) % many], [(n - 1) % many, n, (n + 1) % many]):
            if len(set(group)) < len(group) or any(g not in runs for g in group):
                continue
            strips = [room.patch(g, *runs[g], COUNTER) for g in group]
            top = shapely.union_all(strips)
            if len(group) > 1 and top.geom_type != "Polygon":
                continue
            floor = room.shape.difference(top)
            stand = floor.buffer(-0.45).buffer(0.449)  # 900 mm to stand in
            reach = [stand.intersection(room.patch(g, *runs[g], 0.5, COUNTER)).area
                     / (0.5 * max(runs[g][1] - runs[g][0] - COUNTER * (len(group) - 1), 0.3))
                     for g in group]
            if min(reach) < 0.75:
                continue
            length = top.area / COUNTER
            glass = sum(b - a for g in group for a, b, _ in room.cuts(g, "window"))
            worth = min(length, 4.5) + 0.6 * min(glass, 1.5) - 0.35 * (len(group) - 1)
            if best is None or worth > best[0]:
                best = worth, group, top, length
    if best is None:
        return [], ["worktop"]
    _, group, top, length = best
    lost = []
    fridge = _fridge(room, runs, group, taken)
    if fridge is None:
        lost.append("fridge")
    top = shapely.union_all([room.patch(g, *runs[g], COUNTER) for g in group])
    length = top.area / COUNTER
    fits = [Fit("counter", g, *runs[g], COUNTER, room.patch(g, *runs[g], COUNTER)) for g in group]
    window = [(g, (max(a, runs[g][0]) + min(b, runs[g][1])) / 2) for g in group
              for a, b, _ in room.cuts(g, "window") if min(b, runs[g][1]) - max(a, runs[g][0]) > .4]
    spots = [(g, m) for g in group for m in np.arange(runs[g][0] + 0.45, runs[g][1] - 0.4499, STEP)
             if not any(o != g and room.patch(o, *runs[o], COUNTER).intersects(
                 room.patch(g, m - 0.3, m + 0.3, 0.3).buffer(-0.02)) for o in group)]
    if not spots:
        return fits, ["sink", "hob", *lost]

    def where(s):
        p, d, _ = sides[s[0]]
        n = np.array([-d[1], d[0]])
        return p + d * s[1] + n * COUNTER / 2

    xy = np.array([where(s) for s in spots])
    ends = np.array([min(m - runs[g][0], runs[g][1] - m) for g, m in spots])
    if window:
        goal = where(window[0])
        sink = int(np.argmin(np.hypot(*(xy - goal).T)))
    else:
        sink = int(np.argmin(np.abs(ends - 0.6)))
    away = np.hypot(*(xy - xy[sink]).T)
    under = np.array([any(a - 0.1 < m < b + 0.1 for a, b, _ in room.cuts(g, "window"))
                      for g, m in spots])
    door = np.hypot(*(xy - np.array(door_at(room).coords[0])).T)
    value = -np.abs(away - 1.5) - 1.5 * under - 0.5 * (door < 1.0) - 0.3 * (ends < 0.5)
    value[away < 0.95] = -np.inf  # 900 mm for each activity
    if np.isfinite(value.max()):
        chosen = [("sink", sink), ("hob", int(np.argmax(value)))]
    else:
        chosen = [("sink", sink)]
        lost.append("hob")
    for kind, n in chosen:
        g, m = spots[n]
        fits.append(Fit(kind, g, m - 0.3, m + 0.3, COUNTER, room.patch(g, m - 0.3, m + 0.3,
                                                                      COUNTER)))
    if fridge:
        fits.append(fridge)
    if length < 1.8:
        lost.append("a worktop of 1.8 m")
    return fits, lost


def _fridge(room: Room, runs: dict, group: list, taken) -> Fit | None:
    """On a wall of its own, or at the end of a worktop, which gets shorter."""
    front = [room.patch(g, *runs[g], COUNTER + 0.6) for g in group]
    spots = [f for f in _places(room, (FRIDGE, FRIDGE), 0, 0.6, shapely.union_all([taken, *front]))
             if not any(min(b, f[2]) - max(a, f[1]) > 0.05 for a, b, _ in room.cuts(f[0]))]
    if spots:
        top = shapely.union_all(front)
        f = min(spots, key=lambda s: s[3].distance(top) + 0.5 * s[5])
        return Fit("fridge", f[0], f[1], f[2], FRIDGE, f[3])
    if sum(b - a for a, b in (runs[g] for g in group)) < 2.6:
        return None
    ends = []
    for g in group:
        a, b = runs[g]
        others = [room.patch(o, *runs[o], COUNTER) for o in group if o != g]
        for s, e, rest in ((a, a + FRIDGE, (a + FRIDGE + 0.03, b)),
                           (b - FRIDGE, b, (a, b - FRIDGE - 0.03))):
            body = room.patch(g, s, e, FRIDGE)
            if rest[1] - rest[0] < 0.9 or any(body.intersects(o.buffer(-0.01)) for o in others) \
                    or body.intersection(taken).area > 1e-3 or any(
                        min(q, e) - max(p, s) > 0.05 for p, q, _ in room.cuts(g)):
                continue
            ends.append((body.distance(door_at(room)), g, s, e, rest, body))
    if not ends:
        return None
    _, g, s, e, runs[g], body = min(ends, key=lambda q: q[0])
    return Fit("fridge", g, s, e, FRIDGE, body)


def drawn(room: Room) -> list[Fit]:
    """Fittings the plan already shows, known by their size and by the wall behind them."""
    if not room.lines or room.kind not in ("toilet", "kitchen"):
        return []
    whole = shapely.union_all([shapely.buffer(s, 0.02) for s in room.lines])
    out: list[Fit] = []
    for part in shapely.get_parts(whole):
        points = shapely.get_coordinates(part)
        near = [(n, *_along(room, n, points, 0.02)) for n in range(len(room.sides))]
        near = [s for s in near if s[3] < 0.08 and s[2] - s[1] > 0.2]
        for n, a, b, _, deep, frame in sorted(near, key=lambda s: s[3]):
            wide = b - a
            kind = ""
            if room.kind == "toilet":
                if 0.33 <= wide <= 0.52 and 0.55 <= deep <= 0.82:
                    kind = "wc"
                elif 0.38 <= wide <= 0.95 and 0.3 <= deep <= 0.56:
                    kind = "basin"
                elif min(wide, deep) >= 0.7 and max(wide, deep) <= 1.9:
                    kind = "shower"
            elif deep <= 0.75 and wide >= 1.2:
                kind = "counter"
            if kind and (kind == "counter" or not any(f.kind == kind for f in out)):
                out.append(Fit(kind, n, a, b, deep, frame, True))
                break
    return out


def _along(room: Room, side: int, points: np.ndarray, fat=0.0) -> tuple:
    """From, to, distance off the side, depth, and the frame along this side of lines that were
    made ``fat`` metres fatter all round."""
    p, d, length = room.sides[side]
    q = points - p
    t, n = q @ d, q @ np.array([-d[1], d[0]])
    a, b, near, far = (float(v) for v in (t.min() + fat, t.max() - fat, n.min() + fat,
                                          n.max() - fat))
    if a < -0.1 or b > length + 0.1:
        return 0.0, 0.0, 9.0, 0.0, None
    return max(a, 0.0), min(b, length), abs(near), far, room.patch(side, a, b, far - near, near)
