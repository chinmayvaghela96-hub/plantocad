"""One finding of the drawing check, and the sheet it stands on."""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np
import shapely
from shapely.geometry import Point, Polygon, box

from ..edit import elements
from ..model import Item
from . import rooms

KINDS = {"rule": "Building rules", "size": "Written sizes", "room": "Rooms",
         "door": "Doors and windows", "wall": "Walls", "stair": "Stairs",
         "floor": "Floor over floor", "word": "Words", "file": "The CAD file"}
LEVELS = {"high": "Must be put right", "medium": "Look at it", "low": "Tidy up"}


@dataclass
class Finding:
    kind: str
    sure: bool | None  # True: the drawing contradicts itself or a rule. None: a question
    text: str
    why: str
    at: Polygon | None = None  # in metres, on the plan
    count: int = 1
    fix: str = ""  # what would put it right
    ops: list[dict] = field(default_factory=list)  # the same as changes for the editor
    spots: list[tuple[float, float]] = field(default_factory=list)  # many places worth a look

    @property
    def level(self) -> str:
        """How much it matters. A question about what is built matters more than one about words."""
        if self.kind in ("word", "file") or self.spots:
            return "low"
        return "high" if self.sure else "medium"


@dataclass
class Sheet:
    name: str
    items: list[Item]
    found: dict
    at: object  # a point of the drawing in metres
    k: float  # metres of one unit
    plan: rooms.Plan | None
    findings: list[Finding]
    passed: list[str]
    turn: float = 0.0
    given: elements.Model | None = None  # of a plan that is being edited
    skipped: list[str] = field(default_factory=list)  # what could not be checked, and why

    @cached_property
    def _words(self) -> tuple[list[Item], shapely.STRtree]:
        found = texts(self)
        return found, shapely.STRtree(shapely.points([self.at(i.text_center()) for i in found])
                                      if found else [])

    def words_in(self, shape: Polygon) -> list[Item]:
        found, tree = self._words
        return [found[k] for k in sorted(tree.query(shape, "contains"))]

    @cached_property
    def model(self) -> elements.Model | None:
        """Walls and openings with the names that the editor uses."""
        if self.given is not None or self.plan is None or self.plan.flat is None:
            return self.given
        return elements.take_apart(self.plan.flat, self.plan.origin, self.plan.per)

    def to_edit(self, p) -> list[float]:
        """A point of the plan as the editor counts it: not turned."""
        c, s = self.plan.turn
        x, y = p[0] * c - p[1] * s, p[0] * s + p[1] * c
        m = self.model
        return [float(v) for v in m.to_plan((x * self.plan.per + self.plan.origin[0],
                                             y * self.plan.per + self.plan.origin[1]))]

    def from_edit(self, p) -> tuple[float, float]:
        return self.at(self.model.to_drawing(p))

    def way_to_edit(self, v) -> np.ndarray:
        return np.array(self.to_edit(v)) - self.to_edit((0.0, 0.0))

    def element(self, shape: Polygon, *kinds: str) -> elements.Element | None:
        """What the editor calls an opening or a wall that lies here."""
        if self.model is None:
            return None
        spot = Point(self.to_edit(shape.centroid.coords[0]))
        near = [e for e in self.model.of(*kinds) if e.shape.distance(spot) < 0.03]
        return min(near, key=lambda e: e.shape.centroid.distance(spot), default=None)


def around(points: Sequence, grow=0.15) -> Polygon:
    p = np.asarray(points, float)
    (x0, y0), (x1, y1) = p.min(0), p.max(0)
    return box(x0 - grow, y0 - grow, x1 + grow, y1 + grow)


def word_box(s: Sheet, item: Item, share=1.0) -> Polygon:
    a = math.radians(item.rot)
    (x, y), w, h = item.pts[0], item.w * share, item.h
    c, n = math.cos(a), math.sin(a)
    return Polygon([s.at((x + u * c - v * n, y + u * n + v * c))
                    for u, v in ((0, 0), (w, 0), (w, h), (0, h))])


def texts(s: Sheet) -> list[Item]:
    return [i for i in s.items if i.kind == "text" and i.text.strip() and i.h > 0]


def say(mm: float, s: Sheet) -> str:
    if s.found["units"] == "ft":
        inch = round(mm / 25.4 * 2) / 2
        ft, rest = divmod(inch, 12)
        return f"{ft:.0f}'-{rest:g}\""
    return f"{mm:,.0f} mm"


def grain(text: str, value: float, feet: bool) -> float:
    """How finely a size is written, in mm."""
    if feet:
        return 25.4 / 8 if "/" in text or re.search("[⅛⅜⅝⅞¼½¾]", text) else 25.4
    after = re.search(r"\d[.,](\d+)", text)
    number = re.search(r"\d+(?:[.,]\d+)?", text)
    if not after or not number:
        plain = float(number[0]) if number else value
        return max(1.0, value / plain) if plain else 1.0
    unit = value / max(float(number[0].replace(",", ".")), 1e-9)
    return max(1.0, unit * 10 ** -len(after[1]))
