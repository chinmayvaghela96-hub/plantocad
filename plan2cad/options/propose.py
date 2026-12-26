"""Layouts for a flat that is there: search, draw, read back, measure. Nothing is offered that was
not read back from its own drawing as it was meant."""

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import shapely
from shapely.geometry import Point, Polygon

from ..edit import change
from ..model import DrawingError
from ..site import comply
from ..site.findings import Sheet
from . import place
from .measure import Figures, Place, figures
from .plan import Changes, Flat, brief, changes, stale
from .search import Search, choose

OFF = 0.02  # a room may differ this much from what was meant


@dataclass
class Option:
    ops: list[dict]
    figures: Figures
    rooms: list[dict]
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ops": self.ops, "figures": self.figures.to_dict(), "rooms": self.rooms,
                "notes": self.notes}


@dataclass
class Offer:
    today: Option
    options: list[Option]
    tries: int = 0
    seconds: float = 0.0
    why: str = ""  # when there is nothing to offer
    dropped: dict[str, int] = field(default_factory=dict)  # layouts that failed the check

    def to_dict(self) -> dict:
        return {"today": self.today.to_dict(), "options": [o.to_dict() for o in self.options],
                "tries": self.tries, "seconds": round(self.seconds, 1), "why": self.why,
                "dropped": self.dropped}


def _rings(s: Sheet, places: list[Place], flat: Flat) -> list[dict]:
    out = []
    for p in places:
        at = p.room.shape.representative_point()
        out.append({"name": p.name, "kind": p.kind, "area": round(p.room.shape.area, 2),
                    "words": flat.names.get(p.name) or p.name,
                    "at": [round(v, 3) for v in s.to_edit((at.x, at.y))],
                    "ring": [[round(v, 3) for v in s.to_edit(q)]
                             for q in p.room.shape.exterior.coords[:-1]]})
    return out


def find(s: Sheet, flat: Flat, rooms: list[Polygon], redo: Callable[[list[dict]], Sheet],
         wish: comply.Wish, keep: set[str] = frozenset(), wishes: dict | None = None,
         fixed: bool = False, wheel: bool = False, goals: dict | None = None, count: int = 5,
         seconds: float = 8.0, seed: int = 1, rounds: int | None = None) -> Offer:
    """``redo`` makes changes on the plan and gives the finished drawing, read again."""
    began = time.perf_counter()
    local = comply.rules.PLACES[wish.place].kind == "gujarat"
    b, free = brief(s, flat, keep, wishes, fixed, 1 / 7 if local else 1 / 10, wish.glass,
                    wheel)
    now = [Place(r.name, flat.kinds[r.name], r) for r in flat.rooms]
    first = Option([], figures(s.plan, now, flat.door, wish, b.wet), _rings(s, now, flat))
    search = Search(b, goals, seed)
    found = search.run(seconds if rounds is None else math.inf, rounds=rounds)
    offer = Offer(first, [], search.tries)
    end = time.perf_counter() + max(seconds, 4.0) if rounds is None else math.inf

    def drop(why: str) -> bool:
        offer.dropped[why] = offer.dropped.get(why, 0) + 1
        return False

    shell = Polygon([s.to_edit(p) for p in free.outline.exterior.coords]).buffer(0.01)
    # Rooms of today that go on outside the flat without a door, as to an open verandah.
    beyond = shapely.union_all([r.difference(shell) for r in rooms
                                if r.intersection(shell).area > 0.5]).buffer(0.03)

    def fits(layout) -> bool:
        if time.perf_counter() > end:
            return drop("time")
        try:
            made = place.make(search, layout)
            todo = changes(s, b, free, made)
            walls = [o for o in todo.ops if o["op"] in change.KINDS]
            done = change.apply(s.model, walls, rooms)
        except (place.Misfit, change.Refused):
            return drop("cannot be drawn")
        if not done.ok:
            return drop("walls and openings clash")
        for shape in made.rooms.values():
            want = Polygon([s.to_edit(p) for p in shape.exterior.coords])
            got = max(done.rooms, key=lambda r: r.intersection(want).area, default=None)
            slack = max(OFF * want.area, 0.05)
            if got is None or abs(got.intersection(shell).area - want.area) > slack or (
                    got.difference(shell).difference(beyond).area > slack):
                return drop("rooms do not close")
        try:
            sheet = redo(todo.ops)
        except DrawingError:
            return drop("cannot be drawn")
        option = _read_back(s, sheet, flat, free, made, todo, wish, b.wet)
        if option is None:
            return drop("read back differently")
        offer.options.append(option)
        return True

    choose(search, found, count, fits=fits)
    offer.seconds = time.perf_counter() - began
    if not offer.options:
        offer.why = _why(b, found, offer)
    return offer


def _door_at(old: Sheet, new: Sheet, flat: Flat):
    """The front door on the new drawing: it has to be where it was."""
    c = flat.door.shape.centroid
    at = Point(new.from_edit(old.to_edit((c.x, c.y))))
    front = min((o for o in new.plan.openings if o.kind == "door"),
                key=lambda o: o.shape.centroid.distance(at), default=None)
    return front if front and front.shape.centroid.distance(at) <= 0.1 else None


def _read_back(old: Sheet, new: Sheet, flat: Flat, free: Flat, made: place.Made, todo: Changes,
               wish: comply.Wish, wet: list[Polygon]) -> Option | None:
    if new.plan is None:
        return None
    places = []
    stay = {r.name for r in flat.rooms} - {r.name for r in free.rooms}
    meant = [(n, made.kinds[n], q) for n, q in made.rooms.items()]
    meant += [(r.name, flat.kinds[r.name], r.shape) for r in flat.rooms if r.name in stay]
    for name, kind, shape in meant:
        want = Polygon([new.from_edit(old.to_edit(p)) for p in shape.exterior.coords])
        got = max(new.plan.rooms, key=lambda r: r.shape.intersection(want).area, default=None)
        if got is None or abs(got.shape.area - want.area) > max(OFF * want.area, 0.05) or any(
                p.room is got for p in places):
            return None
        places.append(Place(name, kind, got))
    if flat.door.kind == "way":
        front = replace(flat.door, shape=Polygon([
            new.from_edit(old.to_edit(p)) for p in flat.door.shape.exterior.coords]))
    else:
        front = _door_at(old, new, flat)
    if front is None:
        return None
    moved = [Polygon([new.from_edit(old.to_edit(p)) for p in w.exterior.coords]) for w in wet]
    f = figures(new.plan, places, front, wish, moved)
    f.built, f.pulled = todo.built, todo.pulled
    notes = []
    if todo.load:
        one = len(todo.load) == 1
        notes.append(f"{', '.join(todo.load)} {'is' if one else 'are'} thick enough to carry the "
                     "floor above. An engineer has to agree before "
                     f"{'it goes' if one else 'they go'}.")
    old_sizes = stale(old, free.outline)
    if old_sizes:
        notes.append("Dimension lines outside the flat still show the old walls. Check them.")
    if f.pipes > 1.5:
        notes.append(f"A toilet or kitchen moves by {f.pipes:.1f} m. Check the slope of its drain "
                     "and what lies below.")
    return Option(todo.ops, f, _rings(new, places, flat), notes)


def _why(b, found, offer: Offer) -> str:
    if not found:
        size = sum(n.area for n in b.needs)
        if size > 0.97 * b.outline.area:
            return ("The rooms fill the whole flat, and no other way of laying them out was found. "
                    "Make some rooms smaller, or leave one out.")
        return ("No other layout was found that keeps all rooms, their light and their doors. Free "
                "more rooms, or make some of them smaller.")
    if offer.dropped:
        return ("Layouts were found, but none of them could be drawn without a clash. Free more "
                "rooms and try again.")
    return "All layouts that were found are nearly the same as today's."
