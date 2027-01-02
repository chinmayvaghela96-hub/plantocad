"""Forces in a building frame of beams and columns whose floors do not change their shape.

Each floor moves as a whole (two ways and round), each joint on it also sinks and tilts two ways.
Floors only touch the floors next to them, so the sums go floor by floor and stay quick.
Units: m, kN, kN m. x to the right, y up the sheet, z up. Moments and forces at the two ends of a
member are those the joint puts on the member, in the member's own directions.
"""

from dataclasses import dataclass, field

import numpy as np

CRACKED = (0.35, 0.70)  # IS 1893-1:2016, 6.4.3.1: share of the full stiffness, beams and columns
PARTS = 24  # a beam's load is kept in this many pieces


@dataclass
class Beam:
    a: int  # joint at either end
    b: int
    wide: float
    deep: float
    soft: float = 1.0  # share of its stiffness that is counted


@dataclass
class Column:
    at: int  # the joint, the same number on the floor below
    x: float  # size along x and along y
    y: float


@dataclass
class Floor:
    """A floor with what stands below it. ``load[case]`` is kN for each piece of each beam, down."""

    high: float  # of the columns below
    beams: list
    columns: list
    joints: np.ndarray  # x, y
    load: dict = field(default_factory=dict)
    point: dict = field(default_factory=dict)  # kN on each joint, down


def twist(b: float, d: float) -> float:
    b, d = min(b, d), max(b, d)
    return b**3 * d * (1 / 3 - 0.21 * b / d * (1 - b**4 / (12 * d**4)))


def _bend(ei: float, long: float, gav: float = 0.0) -> np.ndarray:
    """Stiffness for (push, turn) at both ends; turning is the slope of the push."""
    f = 12 * ei / (gav * long * long) if gav else 0.0
    k = ei / (long**3 * (1 + f))
    p, q = (4 + f) * long * long, (2 - f) * long * long
    return k * np.array([[12, 6 * long, -12, 6 * long], [6 * long, p, -6 * long, q],
                         [-12, -6 * long, 12, -6 * long], [6 * long, q, -6 * long, p]])


class Frame:
    def __init__(self, floors: list, e: float, mass_at: np.ndarray | None = None):
        """``e``: modulus of the concrete in kN/sq m. ``mass_at``: the point of each floor whose
        moves are kept, mostly its centre of mass."""
        self.floors, self.e, self.g = floors, e, 0.42 * e
        self.at = np.array(mass_at if mass_at is not None
                           else [f.joints.mean(axis=0) for f in floors], float)
        self._members()
        self._solve()

    # A floor's unknowns: u, v, turn of the whole floor, then sink, tilt x, tilt y of each joint.
    def _members(self):
        self.kb, self.kc = [], []
        for n, f in enumerate(self.floors):
            own, j = [], f.joints
            for b in f.beams:
                d = j[b.b] - j[b.a]
                long = float(np.hypot(*d))
                c, s = d / long
                i = b.soft * CRACKED[0] * b.wide * b.deep**3 / 12
                k = np.zeros((6, 6))
                # Own: sink, tilt in the plane, twist. Tilt is the slope dw/ds = -ry c + rx s.
                k[np.ix_([0, 1, 3, 4], [0, 1, 3, 4])] = _bend(self.e * i, long)
                # A beam need not resist twist when the floor stands without it (IS 456, 41.1).
                t = 0.01 * b.soft * self.g * twist(b.wide, b.deep) / long
                k[np.ix_([2, 5], [2, 5])] = [[t, -t], [-t, t]]
                r = np.zeros((6, 6))
                for o in (0, 3):
                    r[o, o] = 1
                    r[o + 1, o + 1], r[o + 1, o + 2] = s, -c
                    r[o + 2, o + 1], r[o + 2, o + 2] = c, s
                at = [3 + 3 * b.a + q for q in range(3)] + [3 + 3 * b.b + q for q in range(3)]
                own.append((k @ r, r, at, long))
            self.kb.append(own)
            own = []
            for col in f.columns:
                low = self.floors[n - 1] if n else None
                top = self._column(n, col.at)
                bottom = self._column(n - 1, col.at) if low is not None else None
                area, g = col.x * col.y, self.g / 1.2
                i_y = CRACKED[1] * col.x**3 * col.y / 12  # bending along x
                i_x = CRACKED[1] * col.y**3 * col.x / 12
                k = np.zeros((12, 12))  # u v w rx ry rz below, the same above
                # Along x: du/dz = ry. Along y: dv/dz = -rx.
                k[np.ix_([0, 4, 6, 10], [0, 4, 6, 10])] += _bend(self.e * i_y, f.high, g * area)
                flip = np.array([1, -1, 1, -1])
                k[np.ix_([1, 3, 7, 9], [1, 3, 7, 9])] += _bend(
                    self.e * i_x, f.high, g * area) * np.outer(flip, flip)
                for o, stiff in ((2, self.e * area / f.high),
                                 (5, 0.1 * self.g * twist(col.x, col.y) / f.high)):
                    k[np.ix_([o, o + 6], [o, o + 6])] += stiff * np.array([[1, -1], [-1, 1]])
                own.append((k, top, bottom))
            self.kc.append(own)

    def _column(self, n: int, joint: int):
        """u, v, w, tilts and turn of a joint out of its floor's unknowns."""
        x, y = self.floors[n].joints[joint] - self.at[n]
        at = [0, 1, 2] + [3 + 3 * joint + q for q in range(3)]
        t = np.zeros((6, 6))
        t[0, 0], t[0, 2], t[1, 1], t[1, 2], t[5, 2] = 1, -y, 1, x, 1
        t[2, 3] = t[3, 4] = t[4, 5] = 1
        return t, at

    def _solve(self):
        size = [3 + 3 * len(f.joints) for f in self.floors]
        own = [np.zeros((s, s)) for s in size]
        link = [np.zeros((size[n], size[n - 1])) if n else None for n in range(len(size))]
        for n in range(len(size)):
            for k, r, at, _ in self.kb[n]:
                own[n][np.ix_(at, at)] += r.T @ k
            for k, (t, at), bottom in self.kc[n]:
                own[n][np.ix_(at, at)] += t.T @ k[6:, 6:] @ t
                if bottom is not None:
                    s, low = bottom
                    own[n - 1][np.ix_(low, low)] += s.T @ k[:6, :6] @ s
                    link[n][np.ix_(at, low)] += t.T @ k[6:, :6] @ s
        # From the top down: what the floors above add to a floor.
        self.size, self.link, self.up = size, link, [None] * len(size)
        for n in reversed(range(len(size))):
            try:
                low = np.linalg.cholesky(own[n])
            except np.linalg.LinAlgError:
                raise ValueError("The frame does not stand: a beam or a floor has no support."
                                 ) from None
            self.up[n] = low
            if n:
                half = np.linalg.solve(low, link[n])
                own[n - 1] -= half.T @ half

    def moves(self, push: list) -> list:
        """Moves of all floors under forces on their unknowns, a column for each case."""
        push = [p.astype(float).copy() for p in push]
        half = [None] * len(push)
        for n in reversed(range(len(push))):
            half[n] = np.linalg.solve(self.up[n], push[n])
            if n:
                push[n - 1] -= self.link[n].T @ np.linalg.solve(self.up[n].T, half[n])
        out = []
        for n in range(len(push)):
            right = half[n]
            if n:
                right = right - np.linalg.solve(self.up[n], self.link[n] @ out[-1])
            out.append(np.linalg.solve(self.up[n].T, right))
        return out

    # ------------------------------------------------------------------ #

    def _held(self, long: float, load: np.ndarray):
        """Forces at both clamped ends of a beam under pieces of load, all down."""
        s = (np.arange(PARTS) + 0.5) / PARTS
        a, b = s * long, (1 - s) * long
        ma, mb = (load * a * b * b).sum() / long**2, -(load * a * a * b).sum() / long**2
        va = (load * b * b * (3 * a + b)).sum() / long**3
        return np.array([va, ma, 0, load.sum() - va, mb, 0])  # of the joints on the beam, up

    def down(self, case: str):
        """Forces under loads that act down: (beams, columns) as in :meth:`forces`."""
        push, held = [], []
        for n, f in enumerate(self.floors):
            p = np.zeros((self.size[n], 1))
            own = []
            for (_, r, at, long), load in zip(self.kb[n], f.load.get(case, ())):
                h = self._held(long, load)
                own.append(h)
                p[at, 0] -= r.T @ h
            for j, q in enumerate(f.point.get(case, ())):
                p[3 + 3 * j, 0] -= q
            push.append(p)
            held.append(own)
        return self.forces(self.moves(push), held)

    def forces(self, moved: list, held: list | None = None):
        """End forces for each case. Beams: (cases, beams, 6) with shear up, moment (positive
        where it sags the beam at its start), twist at a, then at b.
        Columns: (cases, columns, 12)."""
        beams, columns = [], []
        for n, f in enumerate(self.floors):
            m = moved[n]
            own = np.zeros((m.shape[1], len(f.beams), 6))
            for i, (k, _, at, _) in enumerate(self.kb[n]):
                own[:, i] = (k @ m[at]).T
                if held:
                    own[:, i] += held[n][i]
            beams.append(own)
            own = np.zeros((m.shape[1], len(f.columns), 12))
            for i, (k, (t, at), bottom) in enumerate(self.kc[n]):
                high = t @ m[at]
                low = bottom[0] @ moved[n - 1][bottom[1]] if bottom else np.zeros_like(high)
                own[:, i] = (k @ np.vstack([low, high])).T
            columns.append(own)
        return beams, columns

    def soft(self) -> np.ndarray:
        """Moves of the floors as a whole under a unit push and turn on each: (3 N, 3 N)."""
        n = len(self.size)
        out = self.moves(self._pushes(np.eye(3 * n)))
        return np.vstack([o[:3] for o in out])

    def _pushes(self, whole: np.ndarray) -> list:
        """``whole``: (3 N, cases), force along x, along y and turn for each floor."""
        out = []
        for n, s in enumerate(self.size):
            p = np.zeros((s, whole.shape[1]))
            p[:3] = whole[3 * n:3 * n + 3]
            out.append(p)
        return out

    def sideways(self, whole: np.ndarray):
        """(moves of the floors, beam forces, column forces) for pushes on the floors."""
        moved = self.moves(self._pushes(whole))
        return np.vstack([m[:3] for m in moved]), *self.forces(moved)


def along(end: np.ndarray, load: np.ndarray, long: float):
    """Sagging moment and shear at the edges of a beam's pieces: two (..., PARTS + 1)."""
    s = np.linspace(0, long, PARTS + 1)
    mid = (np.arange(PARTS) + 0.5) * long / PARTS
    arm = np.clip(s[:, None] - mid[None, :], 0, None)
    gone = (s[:, None] > mid[None, :]).astype(float)
    m = -end[..., 1:2] + end[..., 0:1] * s - (arm @ load[..., None])[..., 0]
    v = end[..., 0:1] - (gone @ load[..., None])[..., 0]
    return m, v
