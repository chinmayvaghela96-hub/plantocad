"""Changes of single lines and words: what is no wall, door or window.

A word is written anew, a line is taken away, a size is added. The same undo and the same history
hold them as the changes of walls.
"""

import math
from collections.abc import Iterable
from dataclasses import replace

import numpy as np

from ..model import DIMS, TEXT, Item, flaw
from .change import Refused
from .elements import Model

KINDS = ("write", "erase", "carry", "join", "stretch", "size", "label")
MOST = 200  # characters of one text
WIDE = 0.6  # width of a letter as a share of its height


class Lines:
    """The items of a drawing while they are changed. ``items`` itself stays as it is."""

    def __init__(self, items: dict[int, Item], m: Model):
        self.items, self.m = items, m
        self.gone: list[int] = []
        self.new: dict[int, Item] = {}
        self.next = max(items, default=0) + 1

    def get(self, number) -> Item:
        if type(number) is not int:
            raise Refused("It is not clear which line or word is meant.")
        item = self.new.get(number) or (None if number in self.gone else self.items.get(number))
        if item is None:
            raise Refused("This line or word is not on the drawing any more.")
        return item

    def drop(self, item: Item) -> None:
        if item.id in self.new:
            del self.new[item.id]
        else:
            self.gone.append(item.id)

    def add(self, item: Item) -> Item:
        if wrong := flaw(item):
            raise Refused(f"This would leave {wrong}.")
        item = replace(item, id=self.next, made=True, handle="")
        self.new[item.id] = item
        self.next += 1
        return item

    def swap(self, item: Item, **new) -> Item:
        self.drop(item)
        return self.add(replace(item, **new))

    @property
    def handles(self) -> list[str]:
        return sorted({self.items[i].handle for i in self.gone if self.items[i].handle})


def _text(change: dict) -> str:
    text = " ".join(str(change.get("text") or "").split())
    if not text:
        raise Refused("Type the words first.")
    if len(text) > MOST or not text.isprintable():
        raise Refused(f"A text can have {MOST} letters at most.")
    return text


def _place(m: Model, change: dict, name: str) -> tuple[float, float]:
    try:
        if not isinstance(change[name], (list, tuple, np.ndarray)) or any(
                isinstance(v, bool) for v in change[name]):
            raise ValueError
        x, y = (float(v) for v in change[name])
    except (KeyError, TypeError, ValueError, OverflowError):
        raise Refused(f"The place for '{name}' is missing.") from None
    if not (abs(x) < 1e5 and abs(y) < 1e5):
        raise Refused("This place is not on the drawing.")
    return x, y


def _usual(items: Iterable[Item], layer: str, otherwise: float) -> Item:
    """A text of this layer with the usual height, to write new ones like it."""
    known = sorted((i for i in items if i.kind == "text" and i.layer == layer and i.h > 0),
                   key=lambda i: i.h)
    return known[len(known) // 2] if known else Item(0, "text", [(0.0, 0.0)], h=otherwise,
                                                     layer=layer, text="0")


def apply(items: dict[int, Item], changes: list[dict], m: Model) -> Lines:
    """The drawing after these changes. Raises Refused with a reason that is safe to show."""
    page = Lines(items, m)
    for change in changes:
        _do(page, change)
    return page


def _do(page: Lines, change: dict) -> None:
    op, m = change.get("op"), page.m
    if op in ("erase", "carry", "stretch"):
        numbers = change.get("items")
        if not isinstance(numbers, list) or not numbers or len(numbers) > 5000 or not all(
                type(n) is int for n in numbers):
            raise Refused("It is not clear which lines are meant.")
        selected = [page.get(n) for n in dict.fromkeys(numbers)]
    if op == "write":
        item = page.get(change.get("item"))
        if item.kind != "text":
            raise Refused("This is a line, not a text.")
        text = _text(change)
        if text != item.text:
            page.swap(item, text=text, w=item.w * len(text) / max(len(item.text), 1))
    elif op == "erase":
        for item in selected:
            page.drop(item)
    elif op == "carry":
        dx, dy = (v * m.per for v in _place(m, change, "by"))
        for item in selected:
            page.swap(item, pts=[(x + dx, y + dy) for x, y in item.pts],
                      c=(item.c[0] + dx, item.c[1] + dy) if item.c else None)
    elif op == "join":  # one end of a line to another place
        item = page.get(change.get("item"))
        end = change.get("end")
        if item.kind != "poly" or len(item.pts) < 2 or type(end) is not int or end not in (0, -1):
            raise Refused("Only the end of a line can be moved.")
        pts = list(item.pts)
        pts[end] = tuple(float(v) for v in m.to_drawing(_place(m, change, "to")))
        page.swap(item, pts=pts)
    elif op == "stretch":  # the corners at these places move, all else stays
        near = change.get("near")
        if not isinstance(near, list) or not 0 < len(near) <= 20:
            raise Refused("It is not clear which corners are meant.")
        spots = [m.to_drawing(_place(m, {"near": p}, "near")) for p in near]
        dx, dy = (v * m.per for v in _place(m, change, "by"))
        for item in selected:
            if item.kind == "poly":
                page.swap(item, pts=[
                    (p[0] + dx, p[1] + dy) if any(math.dist(p, q) < 0.003 * m.per for q in spots)
                    else p for p in item.pts])
    elif op == "label":
        text, at = _text(change), m.to_drawing(_place(m, change, "at"))
        like = _usual(items_now(page), TEXT, 0.18 * m.per)
        wide = WIDE * like.h * len(text)
        page.add(replace(like, text=text, w=wide, rot=0.0, src=like.src, layer=TEXT,
                         pts=[(at[0] - wide / 2, at[1] - like.h / 2)]))
    elif op == "size":
        _size(page, change)
    else:
        raise Refused("This change is not known.")


def items_now(page: Lines) -> list[Item]:
    gone = set(page.gone)
    return [i for n, i in page.items.items() if n not in gone] + list(page.new.values())


def _size(page: Lines, change: dict) -> None:
    """A dimension from a to b, its line ``off`` metres to the left of that way."""
    m = page.m
    a, b = (np.array(_place(m, change, n)) for n in "ab")
    try:
        off = float(change.get("off", 0.6))
    except (TypeError, ValueError, OverflowError):
        raise Refused("How far away the size stands is not clear.") from None
    run = float(np.hypot(*(b - a)))
    if run < 0.02 or not abs(off) < 100:
        raise Refused("A size needs two different places.")
    if (b - a)[0] < -1e-9 or abs((b - a)[0]) <= 1e-9 and (b - a)[1] < 0:  # so it can be read
        a, b, off = b, a, -off
    d = (b - a) / run
    n = np.array([-d[1], d[0]])
    every = items_now(page)
    like = _usual(every, DIMS, 0.15 * m.per)
    high = like.h / m.per
    pen = next((i for i in every if i.layer == DIMS and i.kind == "poly"), Item(0, "poly"))

    def line(*points):
        page.add(Item(0, "poly", [tuple(map(float, m.to_drawing(p))) for p in points],
                      layer=DIMS, src=pen.src, pen=pen.pen))

    p, q, side = a + n * off, b + n * off, math.copysign(1.0, off or 1.0)
    line(p, q)
    for foot, end in ((a, p), (b, q)):
        if abs(off) > high:
            line(foot + n * side * 0.4 * high, end + n * side * 0.4 * high)
        tick = (d + n) * 0.35 * high
        line(end - tick, end + tick)
    if change.get("text") is not None and not isinstance(change["text"], str):
        raise Refused("Type the words for this dimension.")
    text = _text(change) if change.get("text") else _number(run, every)
    wide = WIDE * high * len(text)
    start = (p + q) / 2 - d * wide / 2 + n * 0.35 * high
    page.add(replace(like, text=text, w=wide * m.per, layer=DIMS, src=like.src,
                     pts=[tuple(map(float, m.to_drawing(start)))],
                     rot=math.degrees(math.atan2(d[1], d[0]))))


def _number(run: float, items: list[Item]) -> str:
    """The length as the other sizes of this drawing are written."""
    from .lines import like, near

    known = [i.text for i in items if i.kind == "text" and i.layer == DIMS]
    for text in known[:40]:
        if out := like(text.strip(), run * 1000):
            return out
    return near(run * 1000)
