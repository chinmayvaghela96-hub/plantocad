"""The search itself: many layouts side by side, each generation from the best of the last.

A layout is a list of cuts, and thousands of them are held as columns of a few arrays, so numpy
scores a whole generation at once. That score is only an estimate; what it likes best goes to the
exact judge in search.py, and only layouts without a fault there are kept.
"""

import numpy as np
import shapely

from .brief import WAYS
from .search import KINDS, TINY, Layout, differ, parted, sound, today


def _integral(shell, x, y):
    """Sample Shell's piecewise bilinear cumulative area on the cut lattice."""
    table = np.asarray(shell.total)
    rows = np.asarray([np.interp(x, shell.x, row) for row in table])
    return np.ascontiguousarray([np.interp(y, shell.y, col) for col in rows.T])


def _rect(table, a, b, c, d):
    return table[c, d] - table[c, b] - table[a, d] + table[a, b]


def _extents(whole, x, y, axis):
    """Outer bounds on x for each interval of y, or vice versa.

    Intersect the outline segments with each lattice strip. Only the two
    endpoints of a clipped segment can be extrema. Rounding outwards keeps
    all floor area, including small projections and slanted walls.
    """
    lo, hi = np.full(len(y) - 1, np.inf), np.full(len(y) - 1, -np.inf)
    for poly in shapely.get_parts(whole):
        points = np.asarray(poly.exterior.coords)[:, [axis, 1 - axis]]
        for (p, q), (r, t) in zip(points, points[1:]):
            if q == t:
                continue
            if q > t:
                p, q, r, t = r, t, p, q
            mask = (y[:-1] < t) & (y[1:] > q)
            left = p + (r - p) * ((np.maximum(y[:-1][mask], q) - q) / (t - q))
            right = p + (r - p) * ((np.minimum(y[1:][mask], t) - q) / (t - q))
            lo[mask] = np.minimum(lo[mask], np.minimum(left, right))
            hi[mask] = np.maximum(hi[mask], np.maximum(left, right))
    low = np.clip(x.searchsorted(lo, "right") - 1, 0, len(x) - 1)
    high = np.clip(x.searchsorted(hi), 0, len(x) - 1)
    first = np.zeros((len(y), len(y)), np.int32)
    last = np.full_like(first, len(x) - 1)
    for i in range(len(y) - 1):
        first[i, i + 1 :] = np.minimum.accumulate(low[i:])
        last[i, i + 1 :] = np.maximum.accumulate(high[i:])
    return first, last


class Population:
    """One column per tree. Each split keeps one room and introduces a new one.

    Reading the splits backwards gives a list of merges, so any permutation
    of rooms and any choice of earlier parent gives a valid slicing tree.
    The same tree can be resized by changing only its vector of cut positions.
    """

    def __init__(self, search):
        self.s = s = search
        self.rng = np.random.default_rng(s.random.getrandbits(64))
        self.found = {}
        self.checked = set()
        self.orig = today(s)
        self.tested = {}
        self.verified = {}
        self.seeds = {}
        self.diverse = []
        self.winners = []
        self.epoch = 0
        self.wet = [p.centroid.coords[0] for p in s.b.wet]
        x0, y0, x1, y1 = s.shell.whole.bounds
        self.x = np.linspace(x0, x1, max(2, round((x1 - x0) / 0.035) + 1))
        self.y = np.linspace(y0, y1, max(2, round((y1 - y0) / 0.035) + 1))
        self.dx, self.dy = self.x[1] - x0, self.y[1] - y0
        gx, gy, gu, gv = s.shell.box
        self.mx = np.searchsorted(np.arange(gx, gu, 0.25) + 0.125, self.x)
        self.my = np.searchsorted(np.arange(gy, gv, 0.25) + 0.125, self.y)
        self.area = _integral(s.shell, self.x, self.y)
        self.left, self.right = _extents(s.shell.whole, self.x, self.y, 0)
        self.bottom, self.top = _extents(s.shell.whole, self.y, self.x, 1)
        self.batch = 1400
        # Difference from the current plan is a sum of rectangular queries.
        self.maps = self._counts(self.orig)
        self.floor = np.count_nonzero(self.orig)
        self.cores = []
        # A neck that already splits the entire shell cannot support a
        # room spanning both sides. Estimate usable area on the comparison
        # grid for each separate component of the eroded floor.
        for neck in (0.55, 0.88):
            core = s.shell.whole.buffer(-s.shell.half - neck, join_style="mitre")
            parts = [p for p in shapely.get_parts(core) if p.area > 0.1]
            if len(parts) < 2:
                continue
            idx = [
                i
                for i, r in enumerate(s.b.needs)
                if (0.55 if r.kind == "living" else min(r.wide, 1.8) / 2 - 0.02) == neck
            ]
            if not idx:
                continue
            tx, ty = np.meshgrid(
                np.arange(gx, gu, 0.25) + 0.125, np.arange(gy, gv, 0.25) + 0.125, indexing="ij"
            )
            tables = []
            for part in parts:
                mask = shapely.contains_xy(part.buffer(neck + 0.01, join_style="mitre"), tx, ty)
                tables.append(np.pad(mask.cumsum(0).cumsum(1), ((1, 0), (1, 0))))
            self.cores.append((idx, tables, 0.8 if neck == 0.55 else 0.88))

    def _counts(self, grid):
        return np.pad(
            (grid.T[None, :, :] == np.arange(1, len(KINDS) + 1)[:, None, None])
            .cumsum(1, dtype=np.int32)
            .cumsum(2, dtype=np.int32),
            ((0, 0), (1, 0), (1, 0)),
        )

    def _targets(self):
        """Use exact successes to steer a restart away from repeats."""
        maps = []
        best = []
        trials = 0
        archive = [*self.verified.values(), *self.found.values()]
        for f in sorted(archive, key=lambda f: f.cost)[:80]:
            key = tuple(f.boxes)
            if not self.tested.get(key, True):
                continue
            here = parted(self.s, f)
            if differ(here, self.orig) < 0.3 or any(differ(here, m) < 0.3 for m in maps):
                continue
            if key not in self.tested:
                if trials >= 8:
                    continue
                self.tested[key] = sound(self.s, f)
                trials += 1
            if self.tested[key]:
                self.verified[key] = f
                maps.append(here)
                best.append(f)
                if len(maps) == 3:
                    break
        self.winners = best
        self.diverse = (
            [(self._counts(m), np.count_nonzero(m)) for m in maps] if len(maps) < 3 else []
        )

    def restart(self, lanes):
        if self.found and self.epoch % 3 != 0:
            self._targets()
        else:
            self.diverse = []
        self.epoch += 1
        s = self.s
        self.n = s.n + lanes
        self.rooms = list(range(s.n)) + [-1] * lanes
        kinds = s.kind + ["passage"] * lanes
        self.kinds = kinds
        self.ids = np.array([KINDS.index(k) for k in kinds])[:, None]
        self.ways = [i for i, k in enumerate(kinds) if k in WAYS]
        self.doors = [i for i, k in enumerate(kinds) if k not in WAYS]
        self.width = np.array([s.b.door(kinds[i]) + 0.1 for i in self.doors])[:, None]
        self.size = np.array(s.gross + [max(3.3, min(7.0, s.spare / max(lanes, 1)))] * lanes)
        self.target = np.array([r.area for r in s.b.needs] + [1.0] * lanes)[:, None]
        self.minarea = np.array([r.least for r in s.b.needs] + [0.0] * lanes)[:, None]
        self.wide = np.array([r.wide for r in s.b.needs] + [0.98] * lanes)[:, None]
        self.sky = np.array([bool(r.sky) for r in s.b.needs] + [False] * lanes)[:, None]
        self.bath = self.ids == KINDS.index("toilet")
        self.living = self.ids == KINDS.index("living")
        self.store = self.ids == KINDS.index("store")
        self.kitchen = self.ids == KINDS.index("kitchen")
        self.bed = self.ids == KINDS.index("bed")
        self.lane = self.ids == KINDS.index("passage")
        self.exits = ~(self.bath | self.store)
        self.aspect = np.where(self.bath | self.kitchen | self.store, 2.6, 2.0)
        self.elite = None
        self.refine = None
        if len(self.winners) >= 3:
            for f in self.winners:
                if len(f.boxes) == self.n:
                    self.refine = self.seeds.get(tuple(f.boxes))
                    break

    def _fresh(self, m):
        rng, n = self.rng, self.n
        genes = np.empty((3, n, m), dtype=np.int32)
        genes[0] = rng.random((n, m)).argsort(axis=0)
        genes[1] = rng.random((n, m)) * np.arange(n)[:, None]
        genes[2] = rng.integers(4, size=(n, m))
        return genes

    def _build(self, genes, fresh):
        """Seed cuts by weighted area and record the four cut indices per leaf."""
        rng, n, m = self.rng, self.n, genes.shape[2]
        order, parent, direction = genes
        cols = np.arange(m)
        src = np.take_along_axis(order, parent, axis=0)
        mass = np.broadcast_to(self.size[:, None], (n, m)).copy()
        mass *= rng.uniform(0.91, 1.09, mass.shape)
        mass[self.s.n :] *= rng.uniform(0.6, 1.25, (n - self.s.n, m))
        fraction = np.empty_like(mass)
        single = np.broadcast_to(np.arange(n)[:, None] >= self.s.n, (n, m)).copy()
        lane = np.zeros((n, m), np.int8)
        for k in range(n - 1, 0, -1):
            a, b = src[k], order[k]
            one, two = mass[a, cols], mass[b, cols]
            mass[a, cols] = one + two
            fraction[k] = one / (one + two)
            lane[k] = single[a, cols].astype(np.int8) - single[b, cols]
            single[a, cols] = False

        nx, ny = len(self.x) - 1, len(self.y) - 1
        cuts = np.empty((n + 2, m), np.int32)
        cuts[0], cuts[1], cuts[2] = 0, nx, ny
        edges = np.empty((4, n, m), np.int32)
        edges[:] = np.array([0, 0, 1, 2])[:, None, None]
        strip = self.s.b.lane + self.s.b.wall
        for k in range(1, n):
            a, b = src[k], order[k]
            bounds = edges[:, a, cols]
            edges[:, b, cols] = bounds
            x, y, u, v = cuts[bounds, cols]
            vertical = (direction[k] & 1) == 0
            if fresh:
                # Long-side splits are especially useful for narrow shells.
                prefer = (u - x) * self.dx > (v - y) * self.dy
                vertical[:fresh] = np.where(
                    rng.random(fresh) < 0.52, prefer[:fresh], vertical[:fresh]
                )
                direction[k, :fresh] = (direction[k, :fresh] & 2) + ~vertical[:fresh]
            flip = direction[k] >= 2
            axis = direction[k] & 1
            edges[axis + 2 * (~flip), a, cols] = k + 2
            edges[axis + 2 * flip, b, cols] = k + 2
            lo, hi = np.where(vertical, x, y), np.where(vertical, u, v)
            f = np.where(flip, 1 - fraction[k], fraction[k])
            side = np.where(flip, -lane[k], lane[k])
            span = hi - lo
            at = lo + span * f
            # One interpolation correction accounts for bays and cutouts.
            full = _rect(self.area, x, y, u, v)
            mid = np.rint(at).astype(np.int32)
            left = _rect(self.area, x, y, np.where(vertical, mid, u), np.where(vertical, v, mid))
            err = full * f - left
            at = mid + err * np.where(
                err > 0,
                (hi - mid) / np.maximum(full - left, 0.001),
                (mid - lo) / np.maximum(left, 0.001),
            )
            lane_width = strip / np.where(vertical, self.dx, self.dy)
            at = np.where(side == 0, at, np.where(side > 0, lo + lane_width, hi - lane_width))
            cuts[k + 2] = np.rint(np.minimum(hi, np.maximum(lo, at)))
        return edges, cuts

    def _offspring(self, generation):
        rng, n, m = self.rng, self.n, self.batch
        if self.elite is None:
            g = self._fresh(m)
            return g, *self._build(g, m)
        genes, edges, cuts = self.elite
        keep = genes.shape[-1]
        polish = generation >= 13
        new = m // 28 if polish else m // 14
        grow = m // 5 if polish else m * 2 // 5
        parents = (keep * rng.random(m) ** 1.65).astype(np.int32)
        if polish:
            parents[grow : grow + m // 5] %= min(6, keep)
        parents[-keep:] = np.arange(keep)
        g = genes[:, :, parents].copy(order="C")
        g[:, :, :new] = self._fresh(new)
        # Swap rooms, reattach a branch, or turn a cut, then reallocate area.
        j = np.arange(new, grow)
        k = rng.integers(1, n, len(j))
        op = rng.random(len(j))
        t = op < 0.42
        a, b, c = k[t], rng.integers(0, n - 1, t.sum()), j[t]
        b += b >= a
        g[0, a, c], g[0, b, c] = g[0, b, c], g[0, a, c]
        t = (op >= 0.42) & (op < 0.65)
        g[1, k[t], j[t]] = rng.random(t.sum()) * k[t]
        t = op >= 0.65
        g[2, k[t], j[t]] ^= rng.integers(1, 4, t.sum(), dtype=np.int32)
        e = edges[:, :, parents].copy(order="C")
        p = cuts[:, parents].copy(order="C")
        # Keep the parent's earlier cuts for some local changes. Rebuilding
        # every wall from the requested areas would undo previous repairs.
        inherited = p[:, :grow].copy()
        e[:, :, :grow], p[:, :grow] = self._build(g[:, :, :grow], new)
        retain = rng.random(len(j)) < 0.45
        upto = np.where(op < 0.42, np.minimum(k, g[1, k, j] + 1), k)
        rows = np.arange(1, n)[:, None] < (upto * retain)
        p[3:, new:grow] = np.where(rows, inherited[3:, new:grow], p[3:, new:grow])
        # Local repair. Move one or several absolute wall coordinates.
        end = m - keep
        count = end - grow
        if polish and self.refine is not None:
            # Revisit a verified design late in the restart, after other
            # topologies have had time to evolve independently.
            pool = slice(grow, grow + m // 16)
            g[:, :, pool], e[:, :, pool], p[:, pool] = self.refine
        change = rng.random((n - 1, count)) < rng.uniform(0, 0.7, count)
        change[rng.integers(n - 1, size=count), np.arange(count)] = True
        delta = rng.standard_normal(change.shape) * np.exp(rng.uniform(-0.3, 2.65, count))
        if polish:
            delta[:, : m // 4] *= 0.35
        positions = p[3:, grow:end]
        positions += np.rint(change * delta).astype(np.int32)
        np.clip(
            positions,
            0,
            np.where(g[2, 1:, grow:end] & 1, len(self.y) - 1, len(self.x) - 1),
            out=positions,
        )
        return g, e, p

    def _same(self, counts, ix):
        a, b, c, d = ix
        ids = self.ids
        return (counts[ids, c, d] - counts[ids, c, b] - counts[ids, a, d] + counts[ids, a, b]).sum(
            axis=0
        )

    def _score(self, grid):
        """A smooth proxy only for selection. judge remains the acceptance test."""
        s, shell = self.s, self.s.shell
        wall, half, goals = s.b.wall, shell.half, s.goals
        a, b, c, d = grid
        # Discard only exterior space, preserving the partition inside the
        # shell. A cut across an L need not span its missing arm.
        a, c = np.maximum(a, self.left[b, d]), np.minimum(c, self.right[b, d])
        b, d = np.maximum(b, self.bottom[a, c]), np.minimum(d, self.top[a, c])
        legal = ((c > a) & (d > b)).all(axis=0)
        c, d = np.maximum(a, c), np.maximum(b, d)
        x, y, u, v = self.x[a], self.y[b], self.x[c], self.y[d]
        w, h = u - x, v - y
        real = _rect(self.area, a, b, c, d)
        solid = real / np.maximum(w * h, 1e-6)
        fw = np.where(solid < 0.999, real / np.maximum(h, 0.01), w) - wall
        fh = np.where(solid < 0.999, real / np.maximum(w, 0.01), h) - wall
        short, long = np.minimum(fw, fh), np.maximum(fw, fh)
        net = np.where(
            solid > 0.999,
            real - wall * (fw + fh) - wall * wall,
            real * (1 - 1.1 * wall / np.maximum(short, 0.3)),
        )
        off = net / self.target - 1
        off = np.where(self.bath, np.maximum(abs(off) - 0.15, 0), off)
        deficit = np.maximum(self.minarea - net, 0) / np.maximum(self.minarea, 1)
        narrow = np.maximum(self.wide - short, 0) / np.maximum(self.wide, 0.5)
        small = np.maximum(-off - 0.22, 0)
        hollow = np.maximum(np.where(self.living, 0.55, 0.7) - solid, 0)
        bad = np.where(self.lane, False, (deficit > 0) | (small > 0) | (hollow > 0)) | (narrow > 0)
        penalty = np.where(self.lane, 0.0, deficit * 20 + small * 9 + hollow * 24) + narrow * 19
        penalty += 1.35 * bad
        soft = goals["area"] * np.where(off < 0, 6.0, 2.2) * off * off
        soft += 0.6 * np.maximum(long / np.maximum(short, 0.1) - self.aspect, 0)
        soft += np.where(
            self.living, 1.5 * np.maximum(0.85 - solid, 0), 2 * np.maximum(0.95 - solid, 0)
        )
        soft = np.where(self.lane, 0.05 + 0.02 * long, soft)
        lit = np.zeros_like(x)
        ways = np.zeros(x.shape, np.int8)
        for axis, p, start, end in shell.sky:
            lo, hi, left, r = (x, u, y, v) if axis else (y, v, x, u)
            run = np.minimum(end, r - half) - np.maximum(start, left + half)
            ok = (lo - half < p) & (hi + half > p) & (run > 0.55)
            lit += run * ok
            ways |= (ok * np.where(p > (lo + hi) * 0.5, 4 if axis else 1, 8 if axis else 2)).astype(
                np.int8
            )
        if s.b.fixed:
            lit.fill(0)
            for axis, p, start, end in shell.windows:
                lo, hi, left, r = (x, u, y, v) if axis else (y, v, x, u)
                run = np.minimum(end, r - half) - np.maximum(start, left + half)
                ok = (lo - half < p) & (hi + half > p) & (run > 0.02)
                lit += run * ok
                cross = ok & (run < end - start - 0.02)
                penalty += cross * 4
                bad |= cross
        dark = self.sky & ~self.bath & (lit < (0.55 if s.b.fixed else 1.0))
        bad |= dark
        penalty += dark * (7 - 3 * lit)
        soft += 0.35 * goals["air"] * (self.sky & self.bath & (lit < 0.5))
        soft += (self.sky & ~self.bath) * (
            0.8 * goals["light"]
            * np.maximum(1 - lit * s.b.tall / s.b.share / np.maximum(net, 0.01), 0)
            + 0.06 * goals["air"] * ((ways != 0) & ((ways & (ways - 1)) == 0))
            + 0.03 * goals["light"] * np.maximum(long - 5, 0)
        )

        new = w + h
        for axis, p, start, end in shell.walls:
            side, left, r = (u, y, v) if axis else (v, x, u)
            new -= (abs(side - p) < 0.03) * np.maximum(
                np.minimum(end, r) - np.maximum(start, left), 0
            )
        soft += 0.012 * goals["cost"] * new
        for i, kind in enumerate(self.kinds):
            if kind in ("toilet", "kitchen") and self.wet:
                cx, cy = (x[i] + u[i]) * 0.5, (y[i] + v[i]) * 0.5
                soft[i] += (
                    0.05
                    * goals["cost"]
                    * np.sqrt(
                        np.minimum.reduce([(cx - p) ** 2 + (cy - q) ** 2 for p, q in self.wet])
                    )
                )

        total = (penalty + soft).sum(axis=0)
        valid = legal & ~bad.any(axis=0)
        total[~legal] = 1e6
        axis, p, start, end = shell.entrance
        lo, hi, left, r = (x, u, y, v) if axis else (y, v, x, u)
        at = (start + end) * 0.5
        entry = (lo - half - 0.02 < p) & (hi + half + 0.02 > p) & (left < at) & (r > at)
        fit = np.maximum(left + half - 0.03 - start, 0) + np.maximum(end - r + half - 0.03, 0)
        ok = (entry & (fit <= 0) & (self.living | self.lane)).any(axis=0)
        valid &= ok
        total += (~ok) * 2.5
        dist = fit + np.maximum(lo - half - 0.02 - p, 0) + np.maximum(p - hi - half - 0.02, 0)
        if self.ways:
            total += np.minimum(8.0, 4 * dist[self.ways].min(axis=0))
        for axis, p, start, end in shell.outside:
            lo, hi, left, r = (x, u, y, v) if axis else (y, v, x, u)
            run = np.minimum(end, r - half) - np.maximum(start, left + half)
            good = ((lo - half < p) & (hi + half > p) & (run > 0.8) & self.exits).any(axis=0)
            valid &= good
            total += 5 * (~good)
        for axis, p, start, end, may in shell.ports:
            lo, hi, left, r = (x, u, y, v) if axis else (y, v, x, u)
            allowed = np.array([k in may for k in self.kinds])[:, None]
            good = (
                (lo - half - 0.02 < p)
                & (hi + half + 0.02 > p)
                & (left + half - 0.03 < start)
                & (r - half + 0.03 > end)
                & allowed
            ).any(axis=0)
            total += 6 * (~good)
            valid &= good

        self._access(x, y, u, v, entry, total, valid)
        ix = self.mx[a], self.my[b], self.mx[c], self.my[d]
        for idx, tables, need in self.cores:
            sub = tuple(t[idx] for t in ix)
            usable = np.maximum.reduce([_rect(table, *sub) for table in tables]) * 0.0625
            loss = np.maximum(need - 0.015 - usable / np.maximum(net[idx], 0.1), 0)
            total += np.minimum(loss * 18, 5).sum(axis=0)
        if self.floor:
            same = self._same(self.maps, ix) / self.floor
            total += np.maximum(same - 0.697, 0) * 22 + (same > 0.7) * 1.2
        for counts, floor in self.diverse:
            same = self._same(counts, ix) / max(floor, 1)
            total += np.maximum(same - 0.696, 0) * 25 + (same > 0.7) * 1.7
        return total, valid, (x, y, u, v)

    def _access(self, x, y, u, v, entry, total, valid):
        """Door graph distances from the entrance, and near misses at short walls."""
        wall, goals = self.s.b.wall, self.s.goals

        def contact(i, j):
            across = np.minimum(u[i], u[j]) - np.maximum(x[i], x[j])
            along = np.minimum(v[i], v[j]) - np.maximum(y[i], y[j])
            return (
                np.where(
                    across == 0, along, np.where(along == 0, across, np.minimum(across, along))
                )
                - wall
            )

        ways, doors = self.ways, self.doors
        if not ways:
            valid[:] = False
            return
        steps = np.where(entry[ways], 0, 99)
        if len(ways) > 1:
            edges = [
                (i, j, contact(a, b)) for i, a in enumerate(ways) for j, b in enumerate(ways[:i])
            ]
            for _ in range(len(ways) - 1):
                for i, j, run in edges:
                    adj = run >= 0.95
                    steps[i] = np.where(adj, np.minimum(steps[i], steps[j] + 1), steps[i])
                    steps[j] = np.where(adj, np.minimum(steps[j], steps[i] + 1), steps[j])
            disconnected = (steps == 99).sum(axis=0)
            valid &= disconnected == 0
            total += 6 * np.minimum(disconnected, len(ways) - 1)
        if not doors:
            return
        # Still reward useful room contacts before the front door has been solved.
        best = np.full((len(doors), x.shape[1]), -10.0)
        rank = np.full(best.shape, 100)
        via = np.zeros(best.shape, bool)
        kitchen = self.kitchen[doors]
        for t, i in enumerate(ways):
            run = contact(i, doors)
            np.maximum(best, run, out=best)
            lane = self.kinds[i] == "passage"
            value = np.minimum(steps[t], len(ways)) + 10 * (kitchen == lane)
            better = (run > self.width) & (value < rank)
            rank[:] = np.where(better, value, rank)
            via[:] = np.where(better, lane, via)
        fee = 0.03 * goals["circulation"] * (rank % 10)
        fee += (self.bed[doors] & ~via) * (0.22 * goals["privacy"])
        fee += (
            self.bath[doors] * goals["privacy"] * np.where(~via, 0.30, np.where(rank == 0, 0.08, 0))
        )
        fee += (kitchen & via) * (0.12 * goals["circulation"])
        for t, i in enumerate(doors):
            if self.s.to[i] >= 0:
                best[t] = contact(i, self.s.to[i])
                fee[t] = 0
            elif self.kinds[i] == "store":
                for j, k in enumerate(self.kinds):
                    if k == "kitchen":
                        best[t] = np.maximum(best[t], contact(i, j))
        missed = best <= self.width
        valid &= ~missed.any(axis=0)
        total += np.where(missed, 2.8 + np.minimum(5, (self.width - best) * 3.5), fee).sum(axis=0)

    def advance(self, generation):
        g, e, p = self._offspring(generation)
        grid = p[e, np.arange(p.shape[1])]
        score, valid, coords = self._score(grid)
        x, y, u, v = coords
        # A coarse spatial signature limits takeover by clones of one design.
        key = np.floor((x + u) * 0.34).astype(np.int64) * 113 + np.floor((y + v) * 0.34).astype(
            np.int64
        )
        key = (key * (self.ids + 17) ** 5).sum(axis=0)
        order = np.argsort(score)
        first = np.unique(key[order], return_index=True)[1]
        selected = order[np.sort(first)[: self.batch // 7]]
        self.elite = g[:, :, selected], e[:, :, selected], p[:, selected]
        if valid.any():
            self._save(selected[valid[selected]], coords, (g, e, p))

    def _save(self, indices, coords, genes):
        s = self.s
        for j in indices[:6]:
            boxes = list(zip(*(row[:, j].tolist() for row in coords)))
            check = tuple(boxes)
            if check in self.checked:
                continue
            self.checked.add(check)
            cost, faults, links = s.judge(boxes, self.rooms)
            if faults < TINY:
                key = (
                    s.sign(boxes, self.rooms, links),
                    tuple(
                        (round((b[0] + b[2]) * 0.25), round((b[1] + b[3]) * 0.25))
                        for b in boxes[s.n :]
                    ),
                )
                if key not in self.found or cost < self.found[key].cost:
                    self.found[key] = Layout(boxes, self.rooms, cost, faults, links)
                    self.seeds[check] = tuple(t[..., j : j + 1].copy() for t in genes)
