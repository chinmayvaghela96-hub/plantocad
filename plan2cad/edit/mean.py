"""What instructions from ``say.py`` mean on a plan: the exact changes for ``change.py``.

Rooms, sides and "the wall between" are found by measuring, not by guessing. Where two things fit,
a question with the possible answers comes back instead of a change. Instructions follow each other:
the second one sees the plan as the first one leaves it.
"""

import functools
import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon

from .. import marking, safe
from ..model import TEXT, Item
from ..site.rooms import _NUMBER, kind_of
from . import change as changes
from . import lines, say
from .change import Refused, _faces, _normal, _span, clear
from .elements import Element, Model

WAYS = {"left": (-1.0, 0.0), "right": (1.0, 0.0), "top": (0.0, 1.0), "bottom": (0.0, -1.0),
        "up": (0.0, 1.0), "down": (0.0, -1.0)}
USUAL = {"door": 0.9, "window": 1.2}
FREE = 0.1  # wall that stays between an opening and a corner
MOST = 12


class Ask(Exception):
    """Two or more things fit. ``choices``: (text, place on the plan)."""

    def __init__(self, text: str, choices: list[tuple[str, tuple[float, float]]]):
        super().__init__(text)
        self.text, self.choices = text, choices


@dataclass
class Meant:
    steps: list[dict] = field(default_factory=list)
    said: list[str] = field(default_factory=list)  # what was understood, one line each
    ask: dict | None = None
    refused: str = ""
    call: str = ""  # "undo" or "redo"
    times: int = 1  # how often
    doubts: list[str] = field(default_factory=list)  # to be confirmed by the user

    def to_dict(self) -> dict:
        return {"steps": self.steps, "said": self.said, "ask": self.ask,
                "refused": self.refused, "call": self.call, "times": self.times,
                "doubts": self.doubts}


@dataclass
class _Room:
    name: str
    shape: Polygon
    at: tuple[float, float]


def _mm(v: float) -> str:
    return f"{round(v * 1000):,} mm"


def named(rooms: list[Polygon], labels: list[tuple[str, tuple]]) -> list[_Room]:
    """Every closed room by the words written in it. Two of one name get numbers."""
    tree = shapely.STRtree(rooms) if rooms else None
    inside: dict[int, list] = {}
    for text, at in labels:
        for i in tree.query(Point(at), "within") if tree is not None else ():
            inside.setdefault(int(i), []).append((text, at))
    found = [(inside[i][0][0], r, inside[i][0][1]) for i, r in enumerate(rooms) if i in inside]
    found.sort(key=lambda f: (-round(f[2][1], 1), f[2][0]))  # from the top left
    out, seen = [], {}
    names = [f[0].casefold() for f in found]
    for name, shape, at in found:
        if names.count(name.casefold()) > 1:
            seen[name.casefold()] = seen.get(name.casefold(), 0) + 1
            name = f"{name} {seen[name.casefold()]}"
        out.append(_Room(name, shape, at))
    return out


@functools.lru_cache(6)
def _outline(shapes: tuple[bytes, ...]):
    """All that the building covers, from its rooms and walls. The same plan is asked about many
    times: every mark of a hand and every sentence starts from it."""
    solid = safe.union_all(shapely.from_wkb(list(shapes)), 0.0005).buffer(0.01)
    return safe.union_all([Polygon(p.exterior) for p in shapely.get_parts(solid)], 0.0005)


class _Reader:
    def __init__(self, m: Model, rooms: list[Polygon], items: dict[int, Item], answers: list,
                 chosen: list[str], feet: bool):
        self.m, self.shapes, self.items = m, rooms, items
        self.answers, self.chosen, self.feet = list(answers), chosen, feet
        self.out = Meant()
        texts = [i for i in items.values() if i.kind == "text" and i.layer == TEXT
                 and marking.is_room(i.text)]
        self.labels = [(self._name(i.text), m.to_plan(i.text_center())) for i in texts]
        self.label_items = {self._name(i.text): i for i in texts}
        self.start = set(m.elements)
        self.now: dict[str, str] = {}  # new names by the old ones
        self.rooms = named(rooms, self.labels)

    @staticmethod
    def _name(text: str) -> str:
        """The name without a size behind it."""
        text = " ".join(text.split())
        for part in (text.split("(")[0], text):
            if len(part.strip()) > 2:
                text = part.strip()
                break
        number = _NUMBER.match(text)
        cut = number.end() if number else next(
            (n for n, c in enumerate(text) if c.isdigit()), len(text))
        return text[:cut].strip(" -:,.") or text

    # ---- doing -------------------------------------------------------------

    def do(self, steps: list[dict], text: str) -> None:
        """Takes the steps on the plan as it is by now, so that the next one builds on them."""
        walls = [s for s in steps if s["op"] in changes.KINDS]
        if walls:
            done = changes.apply(self.m, walls, self.shapes)
            self.m, self.shapes = done.model, done.rooms
        for s in steps:
            if s["op"] == "label":
                self.labels.append((s["text"], tuple(s["at"])))
        self.rooms = named(self.shapes, self.labels)
        self.out.steps += steps
        self.out.said.append(text)

    def ref(self, e: Element) -> dict:
        """How a step names an element. One made by an earlier step has no number yet."""
        if e.id in self.start:
            return {"id": e.id}
        return {"id": "", "spot": [(e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2],
                "of": e.kind}

    def pick(self, text: str, options: list[tuple[str, tuple, object]]):
        """The one that is meant: the only one, or the one the user answers."""
        if len(options) == 1:
            return options[0][2]
        if self.answers:
            n = self.answers.pop(0)
            if isinstance(n, int) and 0 <= n < len(options):
                return options[n][2]
        raise Ask(text, [(t, at) for t, at, _ in options[:MOST]])

    # ---- finding -----------------------------------------------------------

    def room(self, name: str) -> _Room:
        name = self.now.get(name.casefold(), name)
        found = [r for r in self.rooms if r.name.casefold() == name.casefold()]
        if not found:
            raise Refused(f"{name} is not closed by walls all round, so it cannot be measured. "
                          "Close it first, or change its walls by hand.")
        return found[0]

    def sides(self, e: Element) -> tuple[dict, dict]:
        """Which rooms lie along both faces of a wall or an opening, and over what length."""
        lo, hi = _faces(e)
        d, n = e.way, _normal(e)
        t = float(d @ e.a), float(d @ e.b)
        out: tuple[dict, dict] = ({}, {})
        for k, offset in enumerate((lo - 0.03, hi + 0.03)):
            probe = LineString([d * t[0] + n * offset, d * t[1] + n * offset])
            for i in self.tree.query(probe, "intersects"):
                piece = self.shapes[i].intersection(probe)
                if piece.length > min(0.05, 0.3 * e.long):
                    along = shapely.get_coordinates(piece) @ d
                    out[k][int(i)] = (float(along.min()), float(along.max()), piece.length)
        return out

    @property
    def tree(self):
        if getattr(self, "_of", None) is not self.shapes:
            self._of = self.shapes
            self._tree = shapely.STRtree(self.shapes) if self.shapes else shapely.STRtree([])
            self._whole = _outline(tuple(shapely.to_wkb([*self.shapes, self.m.filled()]).tolist()))
        return self._tree

    def index(self, room: _Room) -> int:
        return next(i for i, s in enumerate(self.shapes) if s is room.shape)

    def called(self, i: int) -> str:
        return next((r.name for r in self.rooms if r.shape is self.shapes[i]), "a room without a "
                    "name")

    def outside(self, e: Element) -> int | None:
        """The face of a wall that looks outside: 0 or 1."""
        lo, hi = _faces(e)
        d, n = e.way, _normal(e)
        _ = self.tree
        middle = float(d @ e.a), float(d @ e.b)
        for k, offset in enumerate((lo - 0.05, hi + 0.05)):
            probe = LineString([d * middle[0] + n * offset, d * middle[1] + n * offset])
            if probe.intersection(self._whole).length < 0.4 * probe.length:
                return k
        return None

    def spot(self, e: Element) -> tuple[float, float]:
        return (e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2

    def about(self, e: Element) -> str:
        """An element in words: what it is and between which rooms."""
        sides = self.sides(e)
        names = [self.called(max(s, key=lambda i: s[i][2])) for s in sides if s]
        k = self.outside(e)
        if k is not None:
            names = names[:1] + ["outside"]
        size = f" of {_mm(e.long)}" if e.kind != "wall" else ""
        return f"{e.kind}{size} between {' and '.join(names)}" if len(names) == 2 else \
            f"{e.kind}{size}"

    def at_side(self, e: Element, where: dict) -> str:
        """On which side of the room that was named it is."""
        if len(where.get("rooms", [])) != 1:
            return ""
        i = self.index(self.room(where["rooms"][0]))
        low, high = self.sides(e)
        if (i in low) == (i in high):
            return ""
        out = _normal(e) * (1 if i in low else -1)
        return f", on the {max(say.SIDES, key=lambda s: out @ WAYS[s])}"

    def among(self, where: dict) -> list[_Room]:
        """The rooms an instruction names."""
        if "kind" in where:
            return [r for r in self.rooms if kind_of(r.name) == where["kind"]]
        return [self.room(n) for n in where.get("rooms", [])]

    def walls(self, where: dict) -> list[tuple[Element, tuple[float, float] | None]]:
        """The walls that are meant, each with the stretch of it that lies at the room."""
        every = self.m.of("wall")
        if where.get("new"):  # the one an instruction before has just made
            made = [e for e in every if e.id not in self.start]
            if not made:
                raise Refused("There is no new wall yet.")
            low, high = self.sides(made[-1])
            both = [t for s in (low, high) for t in s.values()]
            t = (max(b[0] for b in both), min(b[1] for b in both)) if both else None
            return [(made[-1], t)]
        if where.get("chosen"):
            out = [e for e in every if e.id in self.chosen]
            if not out:
                raise Refused("Click the wall first, or say between which rooms it is.")
            return [(e, None) for e in out]
        rooms = self.among(where)
        if not rooms:
            if where.get("outer") or where.get("inner"):
                out = [e for e in every if (self.outside(e) is not None) == bool(
                    where.get("outer"))]
            else:
                out = every
            return [(e, None) for e in out]
        ids = [self.index(r) for r in rooms]
        both = len(ids) == 2 and not where.get("all")
        found = []
        for e in every:
            if (where.get("outer") or where.get("inner")) and (
                    self.outside(e) is not None) != bool(where.get("outer")):
                continue
            low, high = self.sides(e)
            if both:
                a, b = ids
                pair = (low.get(a), high.get(b)) if a in low and b in high else (
                    low.get(b), high.get(a)) if b in low and a in high else None
                if pair is None:
                    continue
                t = max(pair[0][0], pair[1][0]), min(pair[0][1], pair[1][1])
                if t[1] - t[0] > 0.05:
                    found.append((e, t))
                continue
            for i in ids:
                for k, side in enumerate((low, high)):
                    if i not in side or side[i][2] < 0.12:
                        continue
                    # The room lies on this side, so the wall is on the other side of the room.
                    out = _normal(e) * (1 if k == 0 else -1)
                    if where.get("side") and out @ WAYS[where["side"]] < 0.7:
                        continue
                    found.append((e, side[i][:2]))
        if not found:
            if both:
                raise Refused(f"No wall stands between {rooms[0].name} and {rooms[1].name}.")
            side = f" on the {where['side']}" if where.get("side") else ""
            raise Refused(f"No straight wall was found{side} of {rooms[0].name}.")
        return found

    def wall(self, where: dict, word: str) -> tuple[Element, tuple[float, float] | None]:
        """The one wall that is meant. Pieces of one straight line count as one wall."""
        found = self.walls(where)
        lines_: list[list] = []
        for e, t in found:
            for group in lines_:
                f = group[0][0]
                if abs(e.way @ f.way) > 0.999 and abs(_normal(f) @ (np.array(e.a) - f.a)) < 0.03:
                    group.append((e, t))
                    break
            else:
                lines_.append([(e, t)])

        def long(g):
            return sum(t[1] - t[0] if t else e.long for e, t in g)

        lines_.sort(key=long, reverse=True)
        if where.get("side") or len(where.get("rooms", [])) == 2:  # a small step is not meant
            lines_ = [g for g in lines_ if long(g) > 0.25 * long(lines_[0])]
        best = [max(g, key=lambda x: x[1][1] - x[1][0] if x[1] else x[0].long) for g in lines_]
        return self.pick(f"Which wall should be {word}?", [
            (f"The {self.about(e)}{self.at_side(e, where)}, {_mm(t[1] - t[0] if t else e.long)} "
             "long", self.spot(e), (e, t)) for e, t in best])

    def openings(self, kind: str, where: dict, word: str) -> list[Element]:
        """The doors or windows that are meant."""
        every = self.m.of(kind)
        if where.get("chosen"):
            out = [e for e in every if e.id in self.chosen]
            if not out:
                raise Refused(f"Click the {kind} first, or say in which room it is.")
            return out
        rooms = self.among(where)
        if where.get("outer") or where.get("inner"):
            every = [e for e in every if (self.outside(e) is not None) == bool(where.get("outer"))]
        if not every:
            raise Refused(f"No matching {kind} was found on the plan.")
        if not rooms:
            if where.get("all") or where.get("outer") or where.get("inner"):
                return every
            raise Refused(f"Which {kind}? Say the room.")
        ids = [self.index(r) for r in rooms]
        found = []
        for e in every:
            low, high = self.sides(e)
            both = len(ids) == 2 and not where.get("all")
            if both and not (ids[0] in low and ids[1] in high or ids[1] in low and ids[0] in high):
                continue
            if not both and not any(i in low or i in high for i in ids):
                continue
            if where.get("side"):
                i = next(i for i in ids if i in low or i in high)
                out = _normal(e) * (1 if i in low else -1)
                if out @ WAYS[where["side"]] < 0.7:
                    continue
            found.append(e)
        names = " and ".join(r.name for r in rooms)
        if not found:
            side = f" on the {where['side']}" if where.get("side") else ""
            raise Refused(f"No {kind} was found{side} at {names}.")
        if where.get("all") or len(found) == 1:
            return found
        return [self.pick(f"Which {kind} of {names} should be {word}?", [
            (f"The {self.about(e)}{self.at_side(e, where)}", self.spot(e), e) for e in found])]

    # ---- one method for every instruction ------------------------------------

    def one(self, order: dict) -> None:
        getattr(self, f"_{order['do']}")(order)

    def _delete(self, o):
        if o["what"] != "wall":
            found = self.openings(o["what"], o["where"], "deleted")
            self.do([{"op": "delete", **self.ref(e)} for e in found],
                    f"Delete {self._count(found)}")
            return
        where = o["where"]
        if where.get("all") or where.get("outer") and not where.get("rooms") or where.get("inner"):
            raise Refused("Deleting all walls at once is not done from a sentence. Say between "
                          "which rooms.")
        if len(where.get("rooms", [])) == 2:
            found = self.walls(where)
        else:
            found = [self.wall(where, "deleted")]
        steps = []
        for e, t in found:
            step = {"op": "delete", **self.ref(e)}
            if t is not None and t[1] - t[0] < e.long - 0.02:
                # Only what stands between the rooms goes. The ends inside other walls stay, or
                # those would get a hole.
                d, n = e.way, _normal(e)
                middle = n * float(n @ e.a)
                part = {"op": "cut", **self.ref(e), "a": list(map(float, d * t[0] + middle)),
                        "b": list(map(float, d * t[1] + middle))}
                step = part
            steps.append(step)
        text = " and ".join(dict.fromkeys(self.about(e) for e, _ in found))
        self.do(steps, f"Take out the {text}")

    def _count(self, found: list[Element]) -> str:
        if len(found) == 1:
            return f"the {self.about(found[0])}"
        return f"{len(found)} {found[0].kind}s"

    def _move(self, o):
        where, to = o["where"], o["to"]
        if where.get("rooms") and len(where["rooms"]) == 1 and not where.get("side") \
                and to in WAYS and not where.get("outer"):
            options = []
            for side in say.SIDES:
                if abs(np.dot(WAYS[side], WAYS[to])) > 0.5:
                    options += [(f"The {side} wall", self.spot(e), (e, t))
                                for e, t in [self.wall(where | {"side": side}, "moved")]]
            e, _ = self.pick(f"Which wall of {where['rooms'][0]} should be moved?", options)
        else:
            e, _ = self.wall(where, "moved")
        n = _normal(e)
        if to in WAYS:
            share = float(n @ WAYS[to])
        else:
            goal = self.room(to)
            low, high = self.sides(e)
            i = self.index(goal)
            share = -1.0 if i in low else 1.0 if i in high else 0.0
            if not share:
                raise Refused(f"{goal.name} is not at this wall, so it cannot be moved towards it.")
        if abs(share) < 0.7:
            ways = "left or right" if abs(n[0]) > 0.7 else "up or down"
            raise Refused(f"This wall can only be moved {ways}.")
        by = o["by"] / 1000 * math.copysign(1, share)
        self.do([{"op": "move", **self.ref(e), "by": by}],
                f"Move the {self.about(e)} {_mm(o['by'] / 1000)} "
                + (to if to in WAYS else f"towards {to}"))

    def _thick(self, o):
        where, thick = o["where"], o["thick"] / 1000
        many = where.keys() & {"all", "outer", "inner", "kind"} and not where.get("side")
        found = self.walls(where) if many else [self.wall(where, "changed")]
        found = list({e.id: e for e, _ in found}.values())
        steps = []
        for e in found:
            if abs(e.thick - thick) < changes.FINE:
                continue
            step = {"op": "thick", **self.ref(e), "thick": thick}
            k = self.outside(e)
            if k is not None:  # the outside of the building stays
                step["keep"] = ("low", "high")[k]
            steps.append(step)
        if not steps:
            raise Refused(f"These walls are {_mm(thick)} thick already.")
        kept = ", outside face stays" if any("keep" in s for s in steps) else ""
        self.do(steps, f"Make {len(steps)} wall{'s' if len(steps) > 1 else ''} {_mm(thick)} thick"
                       f"{kept}")

    def _width(self, o):
        found = self.openings(o["what"], o["where"], "changed")
        steps = []
        for e in found:
            width = o["width"] / 1000 if "width" in o else e.long + o["by"] / 1000
            if not 0.3 <= width <= 12:
                raise Refused(f"A {o['what']} of {_mm(width)} is not possible.")
            if abs(width - e.long) > changes.FINE:
                steps.append({"op": "width", **self.ref(e), "width": width})
        if not steps:
            raise Refused(f"This {o['what']} is {_mm(width)} wide already.")
        size = _mm(steps[0]["width"]) if len(steps) == 1 or "width" in o else \
            f"{_mm(abs(o['by']) / 1000)} {'wider' if o['by'] > 0 else 'narrower'}"
        was = f", now {_mm(found[0].long)}" if len(found) == 1 else ""
        wide = "" if "by" in o and len(steps) > 1 else " wide"
        self.do(steps, f"Make {self._count(found)} {size}{wide}{was}")

    def _shift(self, o):
        (e, *more) = self.openings(o["what"], o["where"], "moved")
        if more:
            raise Refused(f"Move one {o['what']} at a time.")
        host = self.m.elements.get(e.host)
        if host is None:
            raise Refused(f"This {o['what']} does not stand in one straight wall. Move it by hand.")
        share = float(host.way @ WAYS[o["to"]]) if o["to"] in WAYS else 0
        if abs(share) < 0.7:
            ways = "left or right" if abs(host.way[0]) > 0.7 else "up or down"
            raise Refused(f"This {o['what']} can only be moved {ways} in its wall.")
        self.do([{"op": "slide", **self.ref(e), "by": o["by"] / 1000 * math.copysign(1, share)}],
                f"Move the {self.about(e)} {_mm(o['by'] / 1000)} {o['to']}")

    def _swing(self, o):
        found = self.openings("door", o["where"], "turned")
        page = lines._Page(list(self.items.values()), self.m)
        drawn = lines._symbols(page, self.m, found)
        steps = []
        for e in found:
            now = e.swing or lines.swing_of(page, e, drawn.get(e.id, [])) or \
                lines._usual_swing(self.m, e)
            end, side = now
            if o["how"] == "hinge":
                end = "b" if end == "a" else "a"
            elif into := o.get("into"):
                low, high = self.sides(e)
                home = self.index(self.room(into if into not in ("in", "out")
                                            else o["where"]["rooms"][0]))
                want = "-" if home in low else "+" if home in high else ""
                if not want:
                    raise Refused(f"This door does not lead to {into}.")
                if into == "out":
                    want = "+" if want == "-" else "-"
                if want == side:
                    raise Refused("This door opens that way already.")
                side = want
            else:
                side = "-" if side == "+" else "+"
            steps.append({"op": "swing", **self.ref(e), "swing": end + side})
        how = "Hinge at the other end" if o["how"] == "hinge" else "Open to the other side"
        self.do(steps, f"{how}: {self._count(found)}")

    def _kind(self, o):
        found = self.openings(o["what"], o["where"], "changed")
        self.do([{"op": "kind", **self.ref(e), "kind": o["into"]} for e in found],
                f"Make a {o['into']} of {self._count(found)}")

    def _lock(self, o):
        on = o["do"] == "lock"
        if o["what"] == "wall":
            where = o["where"]
            found = list({e.id: e for e, _ in self.walls(where)}.values())
        else:
            found = self.openings(o["what"], o["where"], "locked")
        found = [e for e in found if e.locked != on]
        if not found:
            raise Refused(f"These are {'' if on else 'not '}locked already.")
        self.do([{"op": "lock", **self.ref(e), "on": on} for e in found],
                f"{'Lock' if on else 'Unlock'} {self._count(found)}")

    _unlock = _lock

    def _rename(self, o):
        room = self.room(o["room"])
        n = next(i for i, (_, at) in enumerate(self.labels) if at == room.at)
        item = next((i for i in self.items.values() if i.kind == "text" and i.layer == TEXT
                     and self.m.to_plan(i.text_center()) == room.at), None)
        text = o["name"]
        if item is not None:
            old = " ".join(item.text.split())
            if old.isupper():
                text = text.upper()
            rest = old[len(self._name(old)):]  # a size behind the name stays
            step = {"op": "write", "item": item.id, "text": text + rest}
        else:
            raise Refused(f"The name {room.name} is not one text on the drawing. Change it by "
                          "hand.")
        self.labels[n] = (o["name"], room.at)
        self.now[o["room"].casefold()] = o["name"]
        self.do([step], f"Call {room.name} {o['name']}")

    # sizes of rooms

    def _frame(self, room: _Room) -> tuple[np.ndarray, np.ndarray]:
        """The two directions of the walls round a room: nearest to left-right and to up."""
        p = shapely.get_coordinates(room.shape.exterior)
        d = np.diff(p, axis=0)
        best = d[np.argmax(np.hypot(*d.T))]
        angle = math.atan2(best[1], best[0]) % (math.pi / 2)
        if angle > math.pi / 4:
            angle -= math.pi / 2
        return np.array([math.cos(angle), math.sin(angle)]), np.array([-math.sin(angle),
                                                                       math.cos(angle)])

    def _at(self, room: _Room, way: np.ndarray) -> tuple[np.ndarray, float]:
        """The place at which a room is measured: in the size that most of it has, not in a
        niche, beside a pillar or against a wall that stands free in the room. With that size."""
        across = np.array([-way[1], way[0]])
        p = shapely.get_coordinates(room.shape.exterior)
        t, u = p @ way, p @ across
        inside, about = room.shape.buffer(-0.03), room.shape.buffer(0.03)
        near_by = [e.shape for e in self.m.elements.values()
                   if e.kind != "way" and e.shape.intersects(about)]
        solid = [s for s in near_by if s.intersects(inside)]
        inner = safe.union_all(solid, 0.001) if solid else None
        round_ = safe.union_all(near_by, 0.001) if near_by else Polygon()
        near = float(np.array(room.at) @ across)
        found: dict[tuple, list] = {}
        for v in np.linspace(u.min(), u.max(), 42)[1:-1]:
            line = LineString([way * (t.min() - 1) + across * v, way * (t.max() + 1) + across * v])
            hit = line.intersection(room.shape)
            parts = [g for g in getattr(hit, "geoms", [hit]) if g.length > 0.3]
            if not parts:
                continue
            best = max(parts, key=lambda g: g.length)
            free = inner is None or not best.intersects(inner)
            if not free:
                rest = best.difference(inner)
                best = max(getattr(rest, "geoms", [rest]), key=lambda g: g.length)
                if best.length < 0.3:
                    continue
            s = shapely.get_coordinates(best) @ way
            held = all(round_.distance(Point(p)) < 0.02 for p in best.coords)
            key = free and held, round(float(s.min()), 2), round(float(s.max()), 2)
            found.setdefault(key, []).append(
                (abs(v - near), v, float(s.min() + s.max()) / 2, float(np.ptp(s))))
        if not found:
            raise Refused(f"{room.name} is too narrow to be measured.")
        _, v, mid, size = min(found[max(found, key=lambda k: (k[0], len(found[k])))])
        return way * mid + across * v, size

    def _measure(self, room: _Room, axis: str) -> tuple[np.ndarray, np.ndarray, tuple]:
        wide, deep = self._frame(room)
        way = wide if axis == "wide" else deep
        at, size = self._at(room, way)
        found = clear(self.m, at, way)
        if found[0] is not None and found[2] is not None and (
                found[0] + found[2] > size + 0.05):
            raise Refused(f"{room.name} is open on one side here, so it has no size in this "
                          "direction. Say which wall to move and by how much.")
        return at, way, found

    def _axis(self, room: _Room) -> str:
        size = {a: (lambda c: (c[0] or 0) + (c[2] or 0))(self._measure(room, a)[2])
                for a in ("wide", "deep")}
        if abs(size["wide"] - size["deep"]) < 0.03 * max(size.values()):
            return self.pick(f"{room.name} is about square. Which way?", [
                ("Left to right", room.at, "wide"), ("Up and down", room.at, "deep")])
        return max(size, key=size.get)

    def resize(self, name: str, axis: str, side: str | None, size=None, by=None) -> None:
        room = self.room(name)
        if axis == "long":
            axis = self._axis(room)
        at, way, (back, first, ahead, second) = self._measure(room, axis)
        if first is None or second is None:
            raise Refused(f"{room.name} is open on this side, so it has no size here.")
        now = back + ahead
        want = size if size is not None else now + by
        if want < 0.3:
            raise Refused(f"{room.name} is only {_mm(now)} here.")
        if abs(want - now) < changes.FINE:
            raise Refused(f"{room.name} is {_mm(now)} here already.")
        names = ("right", "left") if axis == "wide" else ("top", "bottom")
        base = {"op": "room", "at": list(map(float, at)), "way": list(map(float, way)),
                "size": want}
        options, bad = [], []
        for word, end, e in ((names[0], "ahead", second), (names[1], "back", first)):
            if side and side != word:
                continue
            step = base | {"side": end}
            try:
                done = changes.apply(self.m, [step], self.shapes)
                stops = [p.text for p in done.problems if p.level == "stop"]
                if abs(self._long(done.rooms, at, way) - want) > 0.002:  # measured once more
                    raise Refused(f"{room.name} would not get this size everywhere. Move its "
                                  "walls by hand.")
            except Refused as why:
                stops = [str(why)]
            host = self.m.elements.get(e.host, e)
            options.append((f"The {word} wall" + (", an outer wall" if self.outside(host)
                                                  is not None else ""),
                            self._edge(at, way, back, ahead, end), (step, word)))
            bad.append(stops)
        good = [o for o, stops in zip(options, bad, strict=True) if not stops]
        only = "" if len(good) == len(options) else "; the other one would clash"
        if not good and any("would not get this size" in b[-1] for b in bad):
            raise Refused(next(b[-1] for b in bad if "would not get this size" in b[-1]))
        if not good and len(options) == 1 and bad[0]:
            good = options  # the page shows what is wrong with it
        step, word = self.pick(f"{room.name}: which wall should move?", good or options)
        what = "wide" if axis == "wide" else "deep"
        self.do([step], f"{room.name} {_mm(want)} {what}, now {_mm(now)}. The {word} wall moves"
                + (only if not side and good else ""))

    @staticmethod
    def _long(rooms: list[Polygon], at, way) -> float:
        """How long the room at a place is, seen on its outline."""
        room = next((r for r in rooms if r.distance(Point(at)) < 1e-6), None)
        if room is None:
            return 0.0
        hit = room.intersection(LineString([at - way * 60, at + way * 60]))
        return next((g.length for g in getattr(hit, "geoms", [hit])
                     if g.distance(Point(at)) < 1e-6), 0.0)

    @staticmethod
    def _edge(at, way, back, ahead, end) -> tuple[float, float]:
        p = at + way * (ahead if end == "ahead" else -back)
        return float(p[0]), float(p[1])

    def _size(self, o):
        done = 0
        for axis in ("wide", "deep", "long"):
            if axis in o:
                side = o.get("side")
                if side and axis != "long" and say.AXIS[side] != axis:
                    side = None
                try:
                    self.resize(o["room"], axis, side, size=o[axis] / 1000)
                    done += 1
                except Refused as why:
                    if "already" not in str(why) or len(o) < 4:
                        raise
        if not done:
            raise Refused(f"{o['room']} has this size already.")

    def _grow(self, o):
        self.resize(o["room"], o["axis"], o.get("side"), by=o["by"] / 1000)

    # new things

    def _usual(self, kind: str, room: _Room | None) -> float:
        """The width most openings like this one have on the plan."""
        same = [round(e.long, 3) for e in self.m.of(kind) if room and any(
            kind_of(self.called(i)) == kind_of(room.name) for s in self.sides(e) for i in s)]
        every = same or [round(e.long, 3) for e in self.m.of(kind)]
        if not every:
            toilet = room and kind_of(room.name) == "toilet"
            return 0.75 if kind == "door" and toilet else USUAL[kind]
        return max(sorted(set(every)), key=every.count)

    def _add(self, o):
        kind, where = o["what"], o["where"]
        given = o.get("width")
        if where.get("chosen") or where.get("new"):
            e, t = self.wall(where, "used")
            stretch, room = (e, t or (float(e.way @ e.a), float(e.way @ e.b))), None
        else:
            room = self.room(where["rooms"][0])
            width = given / 1000 if given else self._usual(kind, room)
            if len(where["rooms"]) == 2 or where.get("side"):
                stretch = self.wall(where, "used")
            else:
                # The walls where such an opening makes sense: a window looks outside, a door
                # leads to another room.
                found = [(e, t) for e, t in self.walls(where)
                         if (self.outside(e) is not None) == (kind == "window")]
                fits = [(e, t) for e, t in found if self._gaps(e, t, width)]
                if not fits:
                    raise Refused(f"{room.name} has no wall with room for a {kind} of "
                                  f"{_mm(width)}.")
                stretch = self.pick(f"In which wall of {room.name} should the {kind} be?", [
                    (f"The {self.about(e)}{self.at_side(e, where)}", self._middle(e, t), (e, t))
                    for e, t in fits])
        width = given / 1000 if given else self._usual(kind, room)
        e, t = stretch
        d, n = e.way, _normal(e)
        if start := o.get("from"):
            up = float(d @ WAYS[start["side"]])
            if abs(up) < 0.7:
                raise Refused(f"This wall has no end on the {start['side']}.")
            m = t[1] - start["mm"] / 1000 - width / 2 if up > 0 else \
                t[0] + start["mm"] / 1000 + width / 2
            if not t[0] - 0.001 <= m - width / 2 <= m + width / 2 <= t[1] + 0.001:
                raise Refused(f"The {kind} would reach past the wall, which is "
                              f"{_mm(t[1] - t[0])} long here.")
        else:
            gaps = self._gaps(e, t, width)
            if not gaps:
                raise Refused(f"There is no room for a {kind} of {_mm(width)} in this wall. "
                              f"The longest free piece is {_mm(self._free(e, t))}.")
            a, b = max(gaps, key=lambda g: g[1] - g[0])
            m = (a + b) / 2
        at = d * m + n * float(n @ e.a)
        ref = self.ref(e)
        step = {"op": "add_opening", "wall": ref["id"], "kind": kind, "width": width,
                "at": list(map(float, at))}
        self.do([step], f"New {kind} of {_mm(width)} in the {self.about(e)}"
                        + ("" if given else ", the usual width here"))

    def _gaps(self, e, t, width) -> list[tuple[float, float]]:
        """Free pieces of a wall that take an opening of this width."""
        a, out = t[0] + FREE, []
        for s in [*sorted(_span(e, o) for o in self.m.inside(e.id)), (t[1], t[1])]:
            b = min(s[0], t[1]) - FREE
            if b - a >= width - 1e-6:
                out.append((a, b))
            a = max(a, s[1] + FREE)
        return out

    def _free(self, e, t) -> float:
        return max((b - a for a, b in self._gaps(e, t, 0.01)), default=0.0)

    def _middle(self, e, t) -> tuple[float, float]:
        p = e.way * sum(t) / 2 + _normal(e) * float(_normal(e) @ e.a)
        return float(p[0]), float(p[1])

    def _thin(self) -> float:
        """How thick the inner walls of this plan are."""
        inner = [round(e.thick, 2) for e in self.m.of("wall") if self.outside(e) is None]
        return max(sorted(set(inner)), key=inner.count) if inner else 0.1

    def _split(self, o):
        room = self.room(o["room"])
        wide, deep = self._frame(room)
        thick = o["thick"] / 1000 if "thick" in o else self._thin()
        kind = o.get("wall") or self.pick(f"Which way should the new wall in {room.name} run?", [
            ("Up and down, a left and a right part", room.at, "upright"),
            ("Left to right, a top and a bottom part", room.at, "flat")])
        across, along = (wide, deep) if kind == "upright" else (deep, wide)
        at, _ = self._at(room, across)
        back, _, ahead, _ = clear(self.m, at, across)
        if back is None or ahead is None:
            raise Refused(f"{room.name} is open on this side.")
        if start := o.get("from"):
            mm = start["mm"] / 1000 + thick / 2  # the clear size of the part
            t = -back + mm if start["side"] in ("left", "bottom") else ahead - mm
            if not -back + 0.1 < t < ahead - 0.1:
                raise Refused(f"{room.name} is only {_mm(back + ahead)} here.")
        else:
            t = (ahead - back) / 2
        spot = at + across * t
        low, _, high, _ = clear(self.m, spot, along)
        if low is None or high is None:
            raise Refused(f"{room.name} is open on this side.")
        a, b = spot - along * low, spot + along * high
        parts = [back + t - thick / 2, ahead - t - thick / 2]
        if kind == "flat":
            parts.reverse()
        self.do([{"op": "add_wall", "a": list(map(float, a)), "b": list(map(float, b)),
                  "thick": thick}],
                f"New wall of {_mm(thick)} in {room.name}: {_mm(parts[0])} "
                f"{'left' if kind == 'upright' else 'above'} and {_mm(parts[1])} "
                f"{'right' if kind == 'upright' else 'below'}")

    def _room(self, o):
        home = self.room(o["in"])
        wide, deep = self._frame(home)
        w, h, thick = o["wide"] / 1000, o["deep"] / 1000, self._thin()
        up, side = o["corner"].split()
        x, y = wide * (1 if side == "right" else -1), deep * (1 if up == "top" else -1)
        p = shapely.get_coordinates(home.shape.exterior)
        # The corner of the room that lies farthest that way and has walls on both sides.
        corner = p[np.argmax(p @ (x + y))]
        inner = corner - x * w - y * h
        need = Polygon([corner, corner - x * (w + thick), inner - x * thick - y * thick,
                        corner - y * (h + thick)])
        if home.shape.buffer(0.005).intersection(need).area < 0.999 * need.area:
            raise Refused(f"{o['name']} of {_mm(w)} x {_mm(h)} does not fit into the {o['corner']} "
                          f"corner of {home.name}.")
        ex, ey = inner - x * thick / 2, inner - y * thick / 2
        turn = inner - x * thick / 2 - y * thick / 2
        steps = [{"op": "add_wall", "a": list(map(float, ex + y * h)), "b": list(map(float, turn)),
                  "thick": thick},
                 {"op": "add_wall", "a": list(map(float, ey + x * w)), "b": list(map(float, turn)),
                  "thick": thick}]
        door = min(0.75 if kind_of(o["name"]) in ("toilet", "store") else 0.9, max(w, h) - 0.25)
        if door >= 0.6:
            at = ey + x * w / 2 if w >= h else ex + y * h / 2
            steps.append({"op": "add_opening", "wall": "", "kind": "door", "width": door,
                          "at": list(map(float, at))})
        like = next((i for i in self.items.values() if i.kind == "text" and i.layer == TEXT
                     and marking.is_room(i.text)), None)
        text = o["name"].upper() if like is None or like.text.isupper() else o["name"]
        middle = corner - x * w / 2 - y * h / 2
        steps.append({"op": "label", "text": text, "at": list(map(float, middle))})
        self.do(steps, f"New {o['name']} of {_mm(w)} x {_mm(h)} in the {o['corner']} corner of "
                       f"{home.name}" + (f", door {_mm(door)}" if door >= 0.6 else ""))


def understand(text: str, m: Model, rooms: list[Polygon], items: dict[int, Item], answers=(),
               chosen=(), feet: bool = False) -> Meant:
    """The changes a sentence asks for on this plan, or what has to be asked first."""
    reader = _Reader(m, rooms, items, list(answers), list(chosen), feet)
    orders, reader.out.doubts = say.read(text, [r.name for r in reader.rooms], feet, bool(chosen))
    if orders[0]["do"] in ("undo", "redo") and all(o == orders[0] for o in orders):
        return Meant(call=orders[0]["do"], times=len(orders))
    for order in orders:
        if order["do"] == "unknown":
            reader.out.refused = ("This was not understood. Say what to change and where, such as: "
                                  "make the kitchen 500 wider.")
        elif order["do"] == "ask":
            reader.out.ask = {"text": order["why"], "choices": []}
        elif order["do"] in ("undo", "redo"):
            reader.out.refused = f"Say {order['do']} alone, not together with other changes."
        else:
            try:
                reader.one(order)
                continue
            except Ask as why:
                reader.out.ask = {"text": why.text, "choices": [
                    {"text": t, "at": [round(float(v), 3) for v in at]} for t, at in why.choices]}
            except Refused as why:
                reader.out.refused = changes.plain(str(why))
        reader.out.steps.clear()
        reader.out.said.clear()
        break
    return reader.out

