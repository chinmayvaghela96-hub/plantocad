"""Put back together what plotting took apart: fractions, dashed curves and solid fills."""

import math
import re
from collections import defaultdict

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree

from .model import HOLE, Item, arc_angles, fit_circle

_WHOLE = re.compile(r"(\d+\s*['’′][\s–-]*)?\d*$")


def _join_fractions(items: list[Item]) -> set[int]:
    """AutoCAD stacks the 1 and the 2 of a half above each other as separate texts."""
    texts = [i for i in items if i.kind == "text" and i.h > 0]
    small = [i for i in texts if i.text.isdecimal() and len(i.text) <= 2 or i.text in "\"”″"]
    if not small:
        return set()
    tree = STRtree([Point(i.pts[0]) for i in small])
    gone: set[int] = set()
    for item in texts:
        if item.id in gone or not _WHOLE.fullmatch(item.text) or not re.search(r"\d", item.text):
            continue
        a = math.radians(item.rot)
        ux, uy = math.cos(a), math.sin(a)
        x, y = item.pts[0]
        top = bottom = mark = None
        near = Point(x + ux * item.w, y + uy * item.w)
        for i in tree.query(near, predicate="dwithin", distance=2 * item.h):
            other = small[i]
            if other is item or other.id in gone or abs(other.rot - item.rot) > 1:
                continue
            dx, dy = other.pts[0][0] - x, other.pts[0][1] - y
            along, up = (dx * ux + dy * uy - item.w) / item.h, (dy * ux - dx * uy) / item.h
            if other.text in "\"”″":
                if abs(up) < 0.2 and -0.3 < along < 1.6:
                    mark = other
            elif -0.5 < along < 0.8 and 0.3 < up < 1.2:
                top = other
            elif -0.5 < along < 0.8 and -1.2 < up < -0.3:
                bottom = other
        if not (top and bottom and mark) or int(bottom.text) not in (2, 4, 8, 16, 32, 64):
            continue
        end = (mark.pts[0][0] - x) * ux + (mark.pts[0][1] - y) * uy + mark.w
        item.text = f'{item.text} {top.text}/{bottom.text}"'
        item.w = end
        gone |= {top.id, bottom.id, mark.id}
    return gone


def _join_fills(items: list[Item], new) -> set[int]:
    """Solid walls are plotted as many small filled triangles; keep only their outline."""
    groups: dict[tuple, list[Item]] = defaultdict(list)
    for item in items:
        if item.kind == "poly" and item.filled and item.closed and len(item.pts) <= 8:
            groups[item.pen, item.fill, item.src].append(item)
    gone: set[int] = set()
    for members in groups.values():
        shapes = [(i, Polygon(i.pts)) for i in members]
        shapes = [(i, s) for i, s in shapes if s.is_valid and s.area > 0]
        if len(shapes) < 2:
            continue
        # Only shapes that touch another one can be parts of something larger.
        every = np.array([s for _, s in shapes], dtype=object)
        a, b = STRtree(every).query(every, predicate="dwithin", distance=0.06)
        near = sorted(set(a[a != b].tolist()))
        if not near:
            continue
        shapes = [shapes[n] for n in near]
        merged = shapely.union_all(shapely.buffer(every[near], 0.02, join_style="mitre"))
        merged = merged.buffer(-0.02, join_style="mitre").simplify(0.01)
        parts = [p for p in getattr(merged, "geoms", [merged]) if isinstance(p, Polygon)]
        tree = STRtree([s for _, s in shapes])
        for part in parts:
            inside = [
                shapes[i][0] for i in tree.query(part.buffer(0.05), predicate="contains")
            ]
            if len(inside) < 2 or part.is_empty:
                continue
            gone |= {i.id for i in inside}
            for n, ring in enumerate((part.exterior, *part.interiors)):
                new(inside[0], kind="poly", pts=[tuple(p) for p in ring.coords[:-1]],
                    closed=True, filled=True, fill=inside[0].fill + (HOLE if n else ""))
    return gone


def _join_chords(items: list[Item], new) -> set[int]:
    """A curve plotted as single strokes, each starting where the last one ended."""
    gone: set[int] = set()

    def close(run: list[Item]) -> None:
        points = [run[0].pts[0], *(i.pts[1] for i in run)]
        fit = fit_circle(points)
        if not fit or not 5 <= fit[1] <= 250 or fit[2] > 0.1:
            return
        a0, a1, sweep = arc_angles(fit[0], points)
        if abs(sweep) > 300 or abs(sweep) < 3 and math.dist(points[0], points[-1]) > 16:
            return  # as good as straight
        if len(points) >= 6 and abs(sweep) >= 30:
            new(run[0], kind="arc", c=fit[0], r=fit[1], a0=a0, a1=a1)
        else:
            new(run[0], kind="poly", pts=points)
        gone.update(i.id for i in run)

    run: list[Item] = []
    heading = None
    for item in items:
        if (item.kind != "poly" or len(item.pts) != 2 or item.dashed or item.filled
                or math.dist(*item.pts) > 16):
            close(run) if len(run) > 1 else None
            run, heading = [], None
            continue
        (ax, ay), (bx, by) = item.pts
        # A stroke shorter than the plotter's step has no direction of its own.
        way = math.atan2(by - ay, bx - ax) if math.dist(*item.pts) > 0.4 else None
        fits = bool(run) and math.dist(run[-1].pts[1], item.pts[0]) < 0.005 and (
            run[-1].pen, run[-1].src) == (item.pen, item.src)
        if fits and way is not None and heading is not None:
            fits = abs((way - heading + math.pi) % (2 * math.pi) - math.pi) <= 0.6
        if not fits:
            close(run) if len(run) > 1 else None
            run, heading = [], None
        run.append(item)
        heading = way if way is not None else heading
    close(run) if len(run) > 1 else None
    return gone


def _join_dashes(items: list[Item], new) -> set[int]:
    """Join the separate strokes of a dashed arc or line into one dashed item."""
    pool, strokes, bits = [], [], defaultdict(list)
    for item in items:
        if item.kind not in ("poly", "arc") or item.closed or item.filled or len(item.pts) > 9:
            continue
        pts = item.outline_points()
        chord = math.dist(pts[0], pts[-1])
        if 1.0 <= chord <= 16 and LineString(pts).length < 1.03 * chord:
            pool.append(item)
            strokes.append(pts)
        elif 0.15 <= chord < 1.0 and len(pts) == 2:
            bits[item.pen, item.src].append((item, pts))
    ends = [(p, n, e) for n, s in enumerate(strokes) for e, p in ((0, s[0]), (1, s[-1]))]
    if len(ends) < 8:
        return set()
    at = np.array([p for p, *_ in ends], dtype=float)
    owner, side = np.arange(len(ends)) // 2, np.arange(len(ends)) % 2
    size = [math.dist(s[0], s[-1]) for s in strokes]
    long = np.array(size)[owner]
    along = at[1::2] - at[0::2]
    # Direction in which a stroke leaves through each of its ends.
    heading = np.arctan2(along[:, 1], along[:, 0])[owner] + np.where(side == 1, 0, math.pi)
    names: dict[tuple[str, str], int] = {}
    style = np.array([names.setdefault((i.pen, i.src), len(names)) for i in pool])[owner]

    def turn(angle):
        return (angle + math.pi) % (2 * math.pi) - math.pi

    # All neighbours at once: a sheet can hold 30,000 short strokes. In parts, for memory.
    points = shapely.points(at)
    tree = STRtree(points)
    link: dict[tuple[int, int], tuple[int, int]] = {}
    for start in range(0, len(ends), 4000):
        i, j = tree.query(points[start:start + 4000], predicate="dwithin", distance=14)
        i = i + start
        keep = (owner[i] != owner[j]) & (style[i] == style[j])
        i, j = i[keep], j[keep]
        step = at[j] - at[i]
        gap = np.hypot(step[:, 0], step[:, 1])
        keep = (gap >= 0.3) & (gap <= 1.2 * np.maximum(long[i], long[j]))
        i, j, step, gap = i[keep], j[keep], step[keep], gap[keep]
        across = turn(np.arctan2(step[:, 1], step[:, 0]) - heading[i])
        bend = turn(heading[j ^ 1] - heading[i])
        keep = (np.abs(across) <= 0.35) & (np.abs(bend) <= 0.6)
        i, j, gap = i[keep], j[keep], gap[keep]
        order = np.lexsort((gap, i))
        i, j = i[order], j[order]
        first = np.unique(i, return_index=True)[1]
        for n, m in zip(i[first].tolist(), j[first].tolist()):
            link[n // 2, n % 2] = (m // 2, m % 2)
    link = {k: v for k, v in link.items() if link.get(v) == k}

    gone: set[int] = set()
    seen: set[int] = set()
    for n in range(len(pool)):
        for e in (0, 1):
            if n in seen or (n, 1 - e) in link or (n, e) not in link:
                continue
            chain, at = [], (n, e)
            while True:
                m, out = at
                chain.append((m, out))
                seen.add(m)
                following = link.get(at)
                if not following or following[0] in seen:
                    break
                at = (following[0], 1 - following[1])
            if len(chain) < 3:
                continue
            path = []
            for m, out in chain:
                path += strokes[m] if out else strokes[m][::-1]
            lengths = sorted(size[m] for m, _ in (chain[1:-1] if len(chain) > 3 else chain))
            if lengths[-1] > 1.5 * lengths[0]:
                continue
            first, reach = pool[chain[0][0]], math.dist(path[0], path[-1])
            strays = max(LineString([path[0], path[-1]]).distance(Point(p)) for p in path)
            if strays < 0.03:
                if len(chain) < 5:
                    continue
                new(first, kind="poly", pts=[path[0], path[-1]], dashed=True)
            else:
                fit = fit_circle(path)
                if not fit or fit[2] > 0.02 + 0.004 * fit[1] or fit[1] > 2 * reach:
                    continue
                # What was left over for a last dash can be shorter than a letter's stroke.
                far = 1.3 * max(math.dist(path[k], path[k + 1]) for k in range(len(path) - 1))
                rest = [(i, p) for i, p in bits.get((first.pen, first.src), ()) if all(
                    abs(math.dist(fit[0], q) - fit[1]) <= 0.12 for q in p)]
                tails = set()
                for end in (-1, 0):
                    near = [(math.dist(path[end], q), i.id, p if n == 0 else p[::-1])
                            for i, p in rest for n, q in enumerate(p)]
                    if near and 0.3 <= min(near)[0] <= far:
                        _, number, p = min(near)
                        path = [*path, *p] if end else [*p[::-1], *path]
                        tails.add(number)
                if len(chain) == 3 and len(path) < 10 and not (
                        fit[1] <= 60 and 40 <= abs(arc_angles(fit[0], path)[2]) <= 200):
                    continue
                a0, a1, _ = arc_angles(fit[0], path)
                gone.update(tails)
                new(first, kind="arc", c=fit[0], r=fit[1], a0=a0, a1=a1, dashed=True)
            gone |= {pool[m].id for m, _ in chain}
    return gone


def _join_arcs(items: list[Item], new) -> set[int]:
    """One arc for several that carry on from each other round the same centre."""
    arcs = [i for i in items if i.kind == "arc" and (i.a1 - i.a0) % 360 > 0]
    if len(arcs) < 2:
        return set()
    paths = [i.outline_points() for i in arcs]  # counter-clockwise, from a0 to a1
    starts = STRtree([Point(p[0]) for p in paths])
    follow: dict[int, int] = {}
    for n, arc in enumerate(arcs):
        for m in starts.query(Point(paths[n][-1]), predicate="dwithin", distance=0.05).tolist():
            other = arcs[m]
            if (
                m != n and m not in follow.values()
                and (other.pen, other.src, other.dashed) == (arc.pen, arc.src, arc.dashed)
                and abs(other.r - arc.r) < 0.05 * arc.r
                and math.dist(other.c, arc.c) < 0.05 * arc.r
            ):
                follow[n] = m
                break
    gone: set[int] = set()
    for n in set(follow) - set(follow.values()):  # a full circle has no first piece
        chain = [n]
        while chain[-1] in follow:
            chain.append(follow[chain[-1]])
        if sum((arcs[m].a1 - arcs[m].a0) % 360 for m in chain) > 350:
            continue
        path = [p for m in chain for p in paths[m]]
        fit = fit_circle(path)
        if not fit or fit[2] > 0.02 + 0.004 * fit[1]:
            continue
        a0, a1, _ = arc_angles(fit[0], path)
        new(arcs[n], kind="arc", c=fit[0], r=fit[1], a0=a0, a1=a1, dashed=arcs[n].dashed)
        gone |= {arcs[m].id for m in chain}
    return gone


def tidy(items: list[Item]) -> list[Item]:
    made: list[Item] = []

    def new(like: Item, **values) -> None:
        made.append(Item(id=0, pen=like.pen, src=like.src, **values))

    def finish(items: list[Item], gone: set[int]) -> list[Item]:
        out = [i for i in items if i.id not in gone] + made
        made.clear()
        for number, item in enumerate(out):
            item.id = number
        return out

    items = finish(items, _join_chords(items, new))
    gone = _join_fractions(items) | _join_fills(items, new) | _join_dashes(items, new)
    items = finish(items, gone)
    return finish(items, _join_arcs(items, new))
