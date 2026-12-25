"""From the picture of a camera to metres on the road.

The lines somebody draws across the roads, from kerb to kerb at the stop lines, are also on the
plan of the junction. Their ends tie the picture to the plan, spread over the whole junction, as
far as the road is flat and the lens draws straight lines straight. How well they fit each other
tells whether the plan has the right sizes, and how sure a length is follows from moving the
ends by as much as they are off.
"""

import math

import numpy as np

from ..model import DrawingError
from .count import Gate
from .design import Layout

SLIP = 0.003  # of the picture's width: how far the end of a line by hand is off the kerb, usually
KERB = 0.6  # metres that a kerb or stop line of a good plan may lie elsewhere
WORST = 3.0  # metres: with more than this between the lines and the plan, one of them is wrong


def _solve(picture: np.ndarray, metres: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """The flat projection that takes spots of the picture closest to spots on the ground. Its
    third row is 1 at the origin, so what is positive lies on this side of the horizon."""
    size, far = np.abs(picture).max(), np.abs(metres).max()
    p, m = picture / size, metres / far
    x, y, u, v = p[:, 0], p[:, 1], m[:, 0], m[:, 1]
    zero, one = np.zeros(len(p)), np.ones(len(p))
    rows = np.vstack([np.column_stack([x, y, one, zero, zero, zero, -u * x, -u * y]),
                      np.column_stack([zero, zero, zero, x, y, one, -v * x, -v * y])])
    out = np.concatenate([u, v])
    w = np.concatenate([weight, weight])
    deep = np.ones(len(w))
    for _ in range(12):  # each round weighs the spots by what they are off on the ground
        k = w / deep
        h = np.linalg.lstsq(rows * k[:, None], out * k, rcond=None)[0]
        now = 1 + x * h[6] + y * h[7]
        if (now <= 0.02).any():
            break
        now = np.concatenate([now, now])
        if np.abs(now - deep).max() < 1e-9:
            break
        deep = now
    view = np.append(h, 1.0).reshape(3, 3) @ np.diag([1 / size, 1 / size, 1])
    return np.diag([far, far, 1]) @ view


class Ground:
    """``picture``: spots in pixels; ``metres``: where the same spots lie on the plan."""

    def __init__(self, picture, metres, wide: float) -> None:
        p, m = np.array(picture, float), np.array(metres, float)
        if len(p) < 4 or p.shape != m.shape:
            raise DrawingError("The scale of the picture needs lines across two roads.")
        self.wide = float(wide)
        self.middle = p.mean(0)
        p = p - self.middle
        self.view = _solve(p, m, np.ones(len(p)))
        self.stretch = 1.0
        for _ in range(3):  # a slip of a pixel is more metres far away
            weight = 1 / np.hypot(KERB, SLIP * wide * self._pixel(p))
            self.view = _solve(p, m, weight / weight.max())
        here = self.metres(p + self.middle)
        if not np.isfinite(here).all():
            raise DrawingError("The lines do not fit the plan of this junction.")
        apart = here - m
        self.off = float(np.sqrt((apart ** 2).sum(1).mean()))
        free = 2 * len(p) - 8
        usual = np.hypot(KERB, SLIP * wide * self._pixel(p))
        # What the lines are off by themselves, when there are enough of them to tell.
        more = 1.0 if free < 4 else max(1.0, math.sqrt(
            ((apart / usual[:, None]) ** 2).sum() / free))
        chance = np.random.default_rng(5)
        self._other = []
        for _ in range(40):
            try:
                self._other.append(_solve(p + chance.normal(0, SLIP * wide * more, p.shape),
                                          m + chance.normal(0, KERB * more, m.shape), weight))
            except np.linalg.LinAlgError:
                continue

    def _pixel(self, p: np.ndarray) -> np.ndarray:
        """Metres on the road that one pixel covers, at spots seen from the middle."""
        spots = self.metres(np.vstack([p, p + [1, 0], p + [0, 1]]) + self.middle)
        a, b, c = spots.reshape(3, -1, 2)
        size = np.sqrt((((b - a) ** 2).sum(1) + ((c - a) ** 2).sum(1)) / 2)
        return np.where(np.isfinite(size), size, 1e3)

    def metres(self, points, view=None) -> np.ndarray:
        """Where spots of the picture lie; those at or above the horizon come out as not known."""
        p = np.atleast_2d(np.array(points, float)) - self.middle
        view = self.view if view is None else view
        deep = p @ view[2, :2] + 1.0
        out = np.full(p.shape, np.nan)
        good = deep > 1e-6
        out[good] = (p[good] @ view[:2, :2].T + view[:2, 2]) / deep[good][:, None] * self.stretch
        return out

    def doubt(self, points, origin) -> np.ndarray:
        """How far off the distance from ``origin`` may be for every spot, as a part of it."""
        middle = np.array([origin], float)
        far = np.hypot(*(self.metres(points) - self.metres(middle)).T)
        other = np.array([np.hypot(*(self.metres(points, v) - self.metres(middle, v)).T)
                          for v in self._other])
        other = np.where(np.isfinite(other), other, 1e6)
        # The middle half of the tries tells the usual spread; single wild ones do not count.
        off = np.median(np.abs(other - far), axis=0) * 1.48 * 1.96
        out = off / np.maximum(far, 1e-6)
        return np.where(np.isfinite(out), out, np.inf)

    def length(self, a, b) -> tuple[float, float]:
        """Metres between two spots of the picture, and how far off that may be (95 of 100)."""
        size = math.dist(*self.metres([a, b]))
        return size, size * float(self.doubt([b], a)[0])


def from_lines(gates: list[Gate], arms: list[int], plan: Layout, wide: float) -> Ground:
    """The scale from the lines across the roads. ``gates`` in pixels."""
    if len(gates) < 2:
        raise DrawingError("The scale of the picture needs lines across two roads.")
    picture, metres = [], []
    for gate, number in zip(gates, arms):
        arm = plan.arms[number]
        a, b, into = (np.array(v, float) for v in (gate.a, gate.b, gate.into))
        # Somebody who drives in keeps left. In a picture, where down counts up, left of a
        # direction (x, y) is (y, -x).
        if (a - b) @ np.array([into[1], -into[0]]) < 0:
            a, b = b, a
        picture += [a, b]
        metres += [arm.line.point(arm.stop, -arm.outer_in(arm.stop)),
                   arm.line.point(arm.stop, arm.outer_out(arm.stop))]
    ground = Ground(picture, metres, wide)
    if ground.off > WORST:
        raise DrawingError(
            f"The lines and the plan do not fit each other: they are {ground.off:.0f} m apart. "
            "Draw every line from kerb to kerb at the stop line, and check the road sizes.")
    return ground
