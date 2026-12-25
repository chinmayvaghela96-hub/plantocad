"""Measure a room in the finished model as one does on site: from the face of a wall straight
across to the face of the wall opposite.

A room need not be a rectangle for that. In a living room with a bay the longest clear length and
the clear width are taken at different places, and a passage can end where the floor ends.
"""

import re

import numpy as np

SURE = 0.02  # a written size and the model differ by no more than this
_LEAST = 0.12  # a face must stand opposite for this long to be measured
_REACH = 40.0


def tolerance(text: str) -> float:
    """What is written with one decimal, as 1.3X0.9, says no more than 5 cm."""
    numbers = re.findall(r"\d+(?:[.,](\d+))?", text)
    metres = re.fullmatch(r"\W*\d{1,2}[.,]\d\s*m?\s*[xX×*]\s*\d{1,2}([.,]\d)?\s*m?\W*", text)
    return 0.05 if metres and any(numbers) else SURE


class Free:
    """The free space between walls. ``edges`` are the sides of everything that stands."""

    def __init__(self, edges: list, lines: list = ()):
        self.solid = self._sides(edges)
        self.drawn = self._sides(lines)

    @staticmethod
    def _sides(edges) -> tuple[np.ndarray, np.ndarray]:
        """For each axis: from, to, place at from, place at to, of the edges across it."""
        out = []
        data = np.array([(*a, *b) for a, b in edges], dtype=float).reshape(-1, 4)
        for axis in (0, 1):
            low, high = data[:, 1 - axis], data[:, 3 - axis]
            place, end = data[:, axis], data[:, 2 + axis]
            turn = low > high
            rows = np.c_[np.where(turn, high, low), np.where(turn, low, high),
                         np.where(turn, end, place), np.where(turn, place, end)]
            out.append(rows[rows[:, 1] - rows[:, 0] > 1e-6])
        return tuple(out)

    @staticmethod
    def _cut(rows: np.ndarray, level: float) -> tuple[np.ndarray, np.ndarray]:
        """Where a line across at this level meets the edges, and if square to them."""
        hit = rows[(rows[:, 0] <= level) & (level < rows[:, 1])]
        share = (level - hit[:, 0]) / (hit[:, 1] - hit[:, 0])
        square = np.abs(hit[:, 3] - hit[:, 2]) <= 0.01 * (hit[:, 1] - hit[:, 0]) + 0.001
        return hit[:, 2] + share * (hit[:, 3] - hit[:, 2]), square

    def across(self, axis: int, place: float, level: float) -> tuple[float, float, bool] | None:
        """The clear stretch through a point: its ends, and if both are faces square to it."""
        at, square = self._cut(self.solid[axis], level)
        left, right = at < place, at > place
        if not left.any() or not right.any() or left.sum() % 2 or right.sum() % 2:
            return None  # open on one side, or the point is inside a wall
        a = np.flatnonzero(left)[np.argmax(at[left])]
        b = np.flatnonzero(right)[np.argmin(at[right])]
        if at[b] - at[a] > _REACH:
            return None
        return float(at[a]), float(at[b]), bool(square[a] and square[b])

    def stretches(self, axis: int, at) -> list[tuple[float, float]]:
        """All clear stretches along an axis in the part of the room seen from a point."""
        other = self.across(1 - axis, at[1 - axis], at[axis])
        if other is None:
            return []
        low, high, _ = other
        rows = self.solid[axis]
        inside = np.unique(np.r_[low, rows[:, 0], rows[:, 1], high])
        inside = inside[(inside >= low) & (inside <= high)]
        found: dict = {}
        for a, b in zip(inside, inside[1:]):
            if b - a > 1e-4 and (hit := self.across(axis, at[axis], (a + b) / 2)) and hit[2]:
                key = round(hit[0], 3), round(hit[1], 3)
                found[key] = found.get(key, 0.0) + b - a
        return [ends for ends, long in found.items() if long >= _LEAST]

    def _spans(self, axis: int, place: float, low: float, high: float) -> float:
        """Share of the stretch at this place along which a line is drawn."""
        rows = self.drawn[axis]
        rows = rows[(np.abs(rows[:, 2] - place) <= 0.006) & (np.abs(rows[:, 3] - place) <= 0.006)]
        done = low
        total = 0.0
        for a, b in sorted(rows[:, :2].tolist()):
            a, b = max(a, done), min(b, high)
            if b > a:
                total, done = total + b - a, b
        return total / max(high - low, 1e-9)

    def edges_of_floor(self, axis: int, at) -> list[tuple[float, float]]:
        """Stretches from a wall to a single line that closes an open side of the room.

        With a second line close behind, it would be a wall that is missing in the model.
        """
        rows, out = self.drawn[axis], []
        level, here = at[1 - axis], at[axis]
        rows = rows[(rows[:, 0] <= level) & (level <= rows[:, 1])
                    & (np.abs(rows[:, 3] - rows[:, 2]) <= 0.003)]
        for place in np.unique(rows[:, 2].round(3)):
            if not 0.2 < abs(place - here) < _REACH:
                continue
            way = 1.0 if place > here else -1.0
            side = self.across(1 - axis, level, place - way * 0.01)
            wall = self._cut(self.solid[axis], level)
            faces = wall[0][wall[1]]
            between = (faces - here) * way
            if side is None or ((between > 0) & (between < abs(place - here) - 0.005)).any():
                continue  # a wall stands before the line
            back = faces[(faces - here) * way < 0]
            if not len(back) or self._spans(axis, place, side[0], side[1]) < 0.9:
                continue
            behind = self.drawn[axis]
            gap = (behind[:, 2] - place) * way
            twins = np.unique(behind[(gap >= 0.04) & (gap <= 0.36)][:, 2].round(3))
            if any(self._spans(axis, t, side[0], side[1]) >= 0.7 for t in twins):
                continue
            end = back[np.argmin(np.abs(back - here))]
            out.append(tuple(sorted((float(end), float(place)))))
        return out

    def ends_of_walls(self, axis: int, at) -> list[tuple[float, float]]:
        """Stretches from a wall to where another wall ends, in a room open to the next one."""
        level, here = at[1 - axis], at[axis]
        rows = self.solid[axis]
        faces = self._cut(rows, level)[0]
        rows = rows[(np.abs(rows[:, 3] - rows[:, 2]) <= 0.003) & (rows[:, 1] - rows[:, 0] >= 0.04)
                    & (np.abs(rows[:, 2] - here) > 0.2) & (np.abs(rows[:, 2] - here) < _REACH)]
        out = []
        for place in np.unique(rows[:, 2].round(3)):
            way = 1.0 if place > here else -1.0
            off = (faces - here) * way
            if not (off < 0).any() or ((off > 0) & (off < abs(place - here) + 0.05)).any():
                continue  # nothing to measure from, or a wall closes the room here or before
            side = self.across(1 - axis, level, place - way * 0.01)
            if side is None:
                continue
            own = rows[np.abs(rows[:, 2] - place) <= 0.002]
            if (((own[:, 0] >= level) & (own[:, 0] <= side[1] + 0.02))
                    | ((own[:, 1] <= level) & (own[:, 1] >= side[0] - 0.02))).any():
                back = faces[off < 0]
                end = back[np.argmin(np.abs(back - here))]
                out.append(tuple(sorted((float(end), float(place)))))
        return out

    def fits(self, at, size: tuple[float, float], sure: float = SURE) -> float | None:
        """The error of a written size, if both its lengths are found in the model.

        They end at walls, but one end may be an open side of the room: the edge of the floor, or
        in line with the end of a wall.
        """
        long = [np.array([b - a for a, b in self.stretches(axis, at)]) for axis in (0, 1)]
        best = self._least(long, size)
        if best > sure + 1e-6:
            for axis in (0, 1):
                if len(long[1 - axis]) and (more := [*self.edges_of_floor(axis, at),
                                                     *self.ends_of_walls(axis, at)]):
                    tried = list(long)
                    tried[axis] = np.array([b - a for a, b in more])
                    best = min(best, self._least(tried, size))
        return float(best) if best <= sure + 1e-6 else None

    @staticmethod
    def _least(long: list, size) -> float:
        if not len(long[0]) or not len(long[1]):
            return np.inf
        return min(max(np.abs(long[0] - w).min(), np.abs(long[1] - h).min())
                   for w, h in (size, size[::-1]))
