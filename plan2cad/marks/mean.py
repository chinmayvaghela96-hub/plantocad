"""What a correction by hand asks for on the plan as it is now.

A sentence is made of the mark and its words ("delete the door", "make the kitchen 500 wider") and
goes through the same reader as typed instructions, so both obey the same rules. Where two things
fit, the choices come back. Nothing is changed here.
"""

import math
import re
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon

from .. import marking
from ..edit import change as changes
from ..edit import mean
from ..edit.change import Refused, _faces, _normal
from ..edit.elements import Element, Model
from ..model import DIMS, TEXT, DrawingError, Item
from ..site.rooms import kind_of
from .find import usual

SURE = 0.75
_ODD = "These are not usual words for a room. Check how they were read."
_N = r"(?:\d+(?:[.,]\d+)?|\d+\s*['-]\s*-?\s*\d+(?:\.\d+)?)"
_SIZE = re.compile(rf"\s*({_N}\s*(?:mm|cm|mtr|mt|m|ft|feet|inch|in|['\"])*\"?)\s*", re.I)
_FEET = re.compile(r"(\d+)\s*(?:ft|feet|foot|')\.?\s*-?\s*(\d+(?:\.\d+)?)(?:\s+(\d/\d+))?\s*"
                   r"(?:inch(?:es)?|ins?\b|\")", re.I)
_DELETE = re.compile(r"\b(deleted?|del|removed?|omit(?:ted)?|cancel(?:led|ed)?|demolish(?:ed)?|"
                     r"dismantled?|erased?|eliminated?|scrap(?:ped)?|get rid of|not wanted|"
                     r"(?:take|knock|pull)(?: it| this| the \w+)? (?:out|off|away|down)|"
                     r"no (?:more )?(?:door|window|wall)|"
                     r"not? (?:required|req\w*|needed|need)|no need)\b", re.I)
# "do not delete the door", "door not to be removed": what stays is no order to change it.
_KEEP = re.compile(
    r"\b(?:do ?n[o']?t|don'?t|never|(?:should |shall |must )?not(?: to)?(?: be)?|no need to|avoid|"
    r"without)\s+(?:be |to |the |this |it |ever )*(?:delet|remov|omit|cancel|demolish|dismantl|"
    r"eras|tak|mov|shift|slid|push|pull|chang|mak|clos|block|touch|disturb|alter|widen|reduc|"
    r"increas|flip|break|cut|add|provid)\w*|"
    r"\b(?:retain|to remain|remains?|as is|as it is|unchanged|no change)\b", re.I)
_MOVE = re.compile(r"\b(move|shift|slide|push|pull)\w*\b", re.I)
_WIDE = re.compile(r"\bwide?(?:th)?\b", re.I)
# One order: what to do, one size, and which way or what of.
_ORDER = re.compile(
    r"(?:\b(?:move|shift|slide|push|pull|make|change|to|width|wide|add|new|give|provide|door|window|"
    r"wall|the)\s+)*(?<![\d.])\d[\d,.]*(?:\s*(?:mm|cm|m|ft)\b)?(?:\s+(?:to|the|left|right|up|"
    r"down|top|bottom|wider?|narrower|thk|thick|deeper|longer|bigger|smaller|more|less|door|window|"
    r"wall)\b)*", re.I)
_ADDS = re.compile(r"\b(?:add|new|provide|give|put)\b.*\b(?:door|window|wall)\b", re.I)
_WAY = re.compile(r"\b(left|right|up|down|top|bottom)\b", re.I)
_THICK = re.compile(r"\b(thk|thick\w*|th|thc?k)\b", re.I)
_MORE = re.compile(r"\b(wider|deeper|longer|bigger|larger|increase\w*|extend\w*|more|\+)", re.I)
_LESS = re.compile(r"\b(narrower|smaller|reduce\w*|decrease\w*|less|shorter)\b", re.I)
_TO = re.compile(r"^(?:change|convert|make|rename|call|use|name)?\s*(?:it|this|room)?\s*"
                 r"(?:to|as|into|=|->)?\s*(?:an?|the)?\s*(.+)$", re.I)
_REMARK = re.compile(r"^(ok|okay|yes|no|good|fine|approved|noted|check|see|pls check|\?+)\W*$",
                     re.I)


@dataclass
class Fix:
    """What a correction asks for, ready to be looked at."""

    state: str = "note"  # ready, ask, note (nothing to change), stuck (has to be done by hand)
    title: str = ""
    ops: list = field(default_factory=list)
    choices: list = field(default_factory=list)  # [{"text", "ops", "at"}]
    why: str = ""
    at: list = field(default_factory=list)
    sure: float = 1.0

    def to_dict(self) -> dict:
        return dict(self.__dict__) | {"sure": round(self.sure, 2)}


def _size_words(text: str) -> str:
    """The one size in the text, as it can be said in a sentence."""
    if m := _FEET.search(text):  # 3 ft 6 in, 3'-6", 3 feet 6 1/2 inches
        return f"{m[1]}'{m[2]}{' ' + m[3] if m[3] else ''}\""
    found = re.search(rf"({_N})\s*(mm|cm|mtr|mt|m|ft|feet|inch|'|\")?((?:\s*-?\s*\d+\s*\"))?", text,
                      re.I)
    if not found:
        return ""
    unit = {"mtr": "m", "mt": "m", "feet": "ft"}.get((found[2] or "").lower(), found[2] or "")
    number = found[1].replace(",", ".")
    more = (found[3] or "").strip()
    return f"{number}{unit if unit in ('', chr(39), chr(34)) else ' ' + unit}{more}"


def _of(ring) -> Polygon:
    p = Polygon(ring)
    return p if p.is_valid else p.buffer(0)


def _way_word(v) -> str:
    v = np.asarray(v, float)
    if np.hypot(*v) < 1e-6:
        return ""
    v = v / np.hypot(*v)
    word = max(("left", "right", "up", "down"), key=lambda w: v @ mean.WAYS[w])
    return word if v @ mean.WAYS[word] > 0.8 else ""


_MISS = 0.15  # how far a tip lies from what it means, of the height of the writing
_CLEAR = math.log(9)  # one reading must be nine times as likely as the next, or it is asked


class _Look:
    """One plan, looked at for one correction after another."""

    def __init__(self, m: Model, rooms: list, items: dict[int, Item], feet: bool, off: float):
        self.m, self.shapes, self.items, self.feet = m, rooms, items, feet
        self.r = mean._Reader(m, rooms, items, [], [], feet)
        self.reach = max(0.35, off)
        self.fits = 0.0  # how well the last cross fits what it strikes out, 0 the best
        self.words = [(i, Point(m.to_plan(i.text_center()))) for i in items.values()
                      if i.kind == "text" and i.text.strip()]
        self.long = {i.id: (max(i.w, i.h) / m.per, i.h / m.per) for i, _ in self.words}

    # ---- what lies there ---------------------------------------------------

    def room(self, p) -> mean._Room | None:
        return next((r for r in self.r.rooms if r.shape.contains(Point(p))), None)

    def at_tip(self, tail, tip, wide=1.0) -> list[tuple[float, Element]]:
        """Doors, windows and walls that a pointer means, the nearest first. The hand stops a
        little before the thing or runs a little past it."""
        d = np.subtract(tip, tail)
        d = d / max(np.hypot(*d), 1e-9)
        ray = LineString([np.subtract(tip, d * 0.5 * self.reach),
                          np.add(tip, d * 1.6 * self.reach)])
        p, out = Point(tip), []
        for e in self.m.elements.values():
            if e.kind not in ("door", "window", "wall"):
                continue
            far = min(e.shape.distance(p), 0.25 * self.reach + 0.5 * e.shape.distance(p)
                      if e.shape.intersects(ray) else math.inf)
            if far <= wide * self.reach:
                # A door leaves room for its leaf: people point at the leaf as well.
                out.append((far * (0.55 if e.kind != "wall" else 1.0), e))
        for item in self._leaves(p):
            out.append((0.0, item))
        best: dict[str, tuple] = {}
        for far, e in out:
            if e.id not in best or far < best[e.id][0]:
                best[e.id] = far, e
        return sorted(best.values(), key=lambda q: q[0])

    def meant(self, found: list[tuple[float, Element]]) -> list[Element]:
        """Of the things near a tip those that may be meant, the likeliest first. Who points at a
        door or a window means that short stretch; who points at a wall means any place along it,
        and seldom just the place where a window stands."""
        miss = _MISS * self.reach

        def odds(far: float, e: Element) -> float:
            return -0.5 * (far / miss) ** 2 - (1.4 if e.kind == "wall" else 0.0)

        out = sorted(((odds(far, e), n, e) for n, (far, e) in enumerate(found)),
                     key=lambda q: (-q[0], q[1]))
        return [e for o, _, e in out if o > out[0][0] - _CLEAR][:3]

    def _leaves(self, p: Point) -> list[Element]:
        """The door in whose swing a place lies."""
        out = []
        for e in self.m.of("door"):
            middle = np.add(e.a, e.b) / 2
            off = np.subtract((p.x, p.y), middle)
            if abs(off @ e.way) < 0.5 * e.long and abs(off @ _normal(e)) < 0.75 * e.long:
                out.append(e)
        return out if len(out) == 1 else []

    def in_ring(self, ring: Polygon) -> list[Element]:
        big = ring.buffer(0.05)
        out = [(e.shape.intersection(big).area / max(e.shape.area, 1e-9), e)
               for e in self.m.of("door", "window") if e.shape.intersects(big)]
        return [e for share, e in sorted(out, key=lambda q: -q[0]) if share > 0.55]

    def walls_in(self, ring: Polygon) -> list[tuple[Element, float]]:
        out = [(e, e.shape.intersection(ring).length / 2) for e in self.m.of("wall")
               if e.shape.intersects(ring)]
        return sorted(out, key=lambda q: -q[1])

    def words_in(self, ring: Polygon) -> list[Item]:
        c = ring.centroid
        return [i for i, p in sorted(self.words, key=lambda q: q[1].distance(c))
                if ring.buffer(0.02).contains(p)]

    # ---- saying it ---------------------------------------------------------

    def say(self, texts: list[str], chosen: list[str], fix: Fix) -> Fix:
        """The first of these sentences that can be done."""
        last = None
        for text in dict.fromkeys(t for t in texts if t):
            got = mean.understand(text, self.m, self.shapes, self.items, (), chosen, self.feet)
            if got.steps and not got.ask and not got.refused:
                fix.state, fix.ops, fix.title = "ready", got.steps, "; ".join(got.said)
                return fix
            if got.ask and got.ask["choices"]:
                fix.state, fix.why = "ask", got.ask["text"]
                for n, c in enumerate(got.ask["choices"]):
                    one = mean.understand(text, self.m, self.shapes, self.items, [n], chosen,
                                          self.feet)
                    if one.steps and not one.ask and not one.refused:
                        fix.choices.append({"text": c["text"], "ops": one.steps, "at": c["at"]})
                    elif one.refused:
                        got.refused = one.refused  # why none of the answers can be done
                if fix.choices:
                    return fix
            if last is None or got.refused and not got.refused.startswith("This was not"):
                last = got
        fix.state = "stuck"
        fix.why = (last.refused or last.ask and last.ask["text"]) if last else ""
        return fix

    def one_of(self, fix: Fix, question: str, options: list[Fix]) -> Fix:
        good = [o for o in options if o.state == "ready"]
        if len(good) == 1 and options[0] is good[0]:
            # The likeliest one, and nothing else here can be done.
            good[0].at = good[0].at or fix.at
            return good[0]
        if not good:
            return options[0] if options else fix
        fix.state, fix.why = "ask", question
        fix.choices = [{"text": o.title, "ops": o.ops, "at": o.at or fix.at} for o in good]
        return fix

    # ---- deleting ----------------------------------------------------------

    def delete(self, e: Element, near) -> Fix:
        """Takes out a door or a window, or of a wall just the piece between the same rooms."""
        fix = Fix(at=[float(v) for v in near])
        if e.kind != "wall":
            fix.ops = [{"op": "delete", "id": e.id}]
            fix.title = f"Delete the {self.r.about(e)}"
        else:
            t = float(e.way @ np.asarray(near, float))
            sides = self.r.sides(e)
            spans = [min((s for s in side.values()),
                         key=lambda s: max(s[0] - t, t - s[1], 0)) for side in sides if side]
            lo = max([s[0] for s in spans], default=-math.inf)
            hi = min([s[1] for s in spans], default=math.inf)
            whole = float(e.way @ e.a), float(e.way @ e.b)
            fix.ops = [{"op": "delete", "id": e.id}]
            fix.title = f"Take out the {self.r.about(e)}"
            if lo < t < hi and hi - lo < e.long - 0.02 and hi - lo > 0.05:
                n = _normal(e)
                middle = n * float(n @ e.a)
                cut = {"op": "cut", "id": e.id, "a": (e.way * max(lo, whole[0]) + middle).tolist(),
                       "b": (e.way * min(hi, whole[1]) + middle).tolist()}
                try:
                    changes.apply(self.m, [cut], self.shapes)
                    fix.ops = [cut]
                    fix.title = f"Take out {mean._mm(hi - lo)} of the {self.r.about(e)}"
                except Refused as why:  # never the whole wall in its place
                    return Fix("stuck", f"Take out {mean._mm(hi - lo)} of the {self.r.about(e)}",
                               why=changes.plain(str(why)), at=fix.at)
        try:
            changes.apply(self.m, fix.ops, self.shapes)
            fix.state = "ready"
        except Refused as why:
            fix.state, fix.why = "stuck", changes.plain(str(why))
        return fix

    def crossed(self, box: Polygon, kinds=("door", "window", "wall")) -> Fix:
        """What a cross or a scribble strikes out."""
        c = np.array(box.centroid.coords[0])
        size = math.sqrt(max(box.area, 1e-9))
        found = []
        for e in self.m.of(*kinds):
            far = e.shape.distance(Point(c))
            if e.kind == "wall":
                if far < 0.22 * size:
                    found.append((0.3 + far / size, e))
            else:
                off = float(np.hypot(*(np.add(e.a, e.b) / 2 - c)))
                if off < 0.55 * size or box.contains(Point(np.add(e.a, e.b) / 2)):
                    # A cross about as large as the opening is meant for it.
                    found.append((off / size + 0.12 * abs(math.log(max(e.long, .1) / size)), e))
        for e in self._leaves(Point(c)):
            if e.kind in kinds and not any(o is e for _, o in found):
                found.append((0.3, e))
        found.sort(key=lambda q: q[0])
        fix = Fix(at=c.tolist())
        if not found:
            fix.why = "Nothing of the plan was found under this mark. What should go?"
            return fix
        best = self.fits = found[0][0]
        near = [e for s, e in found if s < best + 0.12][:4]
        fix = self.one_of(fix, "What should go?", [self.delete(e, self._on(e, c)) for e in near])
        return fix

    @staticmethod
    def _on(e: Element, p) -> np.ndarray:
        n = _normal(e)
        return e.way * float(e.way @ p) + n * float(n @ e.a)

    # ---- words with a thing ------------------------------------------------

    def about(self, e: Element, text: str, near, arrow: str) -> Fix:
        """Words that belong to a door, a window or a wall."""
        t, size, kind = text.lower(), _size_words(text), e.kind
        fix = Fix(at=[float(v) for v in near])
        way = _WAY.search(t)
        way = {"top": "up", "bottom": "down"}.get(way[1], way[1]) if way else arrow
        alone = bool(_SIZE.fullmatch(t))
        if _DELETE.search(t) and not size:
            named = re.search(r"\b(door|window)\b", t)
            if kind == "wall" and named:  # never a wall for a door
                return Fix("stuck", why=f"No {named[1]} was found here.", at=fix.at)
            return self.delete(e, self._on(e, near))
        if kind == "wall":
            other = re.search(r"\b(door|window|win|opening)\b", t)
            if other and _MOVE.search(t):
                return Fix("stuck", why=f"No {other[1]} was found here that could move.", at=fix.at)
            if other:
                return self.new_opening(e, "door" if other[1] == "door" else "window", size, near)
            if _MOVE.search(t) and size:
                if not way:
                    return self.one_of(fix, "Which way?", [
                        self.say([f"move the wall {size} {w}"], [e.id], Fix(at=fix.at))
                        for w in self._ways(e)])
                return self.say([f"move the wall {size} {way}"], [e.id], fix)
            if _THICK.search(t) and size:
                if not self._thin(size):
                    return Fix("stuck", why=f"A wall of {size} is not usual. Is this read right?",
                               at=fix.at)
                return self.say([f"make the wall {size} thick"], [e.id], fix)
            if _THICK.search(t) is None and not alone and _MORE.search(t):
                return Fix("stuck", why="Which room should grow?", at=fix.at)
            if size and re.search(r"\bwall\b", t) and not way and self._thin(size):
                # Who wants a wall moved says so, or which way.
                got = self.say([f"make the wall {size} thick"], [e.id], fix)
                if got.state == "ready":
                    got.sure = min(got.sure, 0.7)
                    got.why = got.why or "Is this how thick the wall should be?"
                    return got
                fix = Fix(at=fix.at)
            if alone or size and re.search(r"\bwall\b", t) and not _WAY.search(t):
                thick = self.say([f"make the wall {size} thick"], [e.id], Fix(at=fix.at))
                thick = [thick] if self._thin(size) else []
                return self.one_of(fix, "What should this size change?", thick + [
                    self.say([f"move the wall {size} {w}"], [e.id], Fix(at=fix.at))
                    for w in ([arrow] if arrow in self._ways(e) else self._ways(e))])
            if size and way and _WAY.search(t):
                got = self.say([f"move the wall {size} {way}"], [e.id], fix)
                got.sure = min(got.sure, 0.6)
                got.why = got.why or "One word was not understood. Is moving the wall meant?"
                return got
            if size:
                return Fix("stuck", why="This points at a wall. What should have this size?",
                           at=fix.at)
            return self.say([f"{t} the wall", text], [e.id], fix)
        other = {"door": "window", "window": "door"}[kind]
        if re.search(rf"\b{other}\b", t):
            return self.say([f"change the {kind} to a {other} of {size}" if size else "",
                             f"change the {kind} to a {other}"], [e.id], fix)
        # "150 down" on a door: no door is made 150 wide downwards.
        bare = not _MOVE.search(t) and _WAY.search(t) and not re.search(
            r"\b(wid\w*|make|change|from)\b", t)
        if (_MOVE.search(t) or bare) and size:
            if not way:
                return self.one_of(fix, "Which way?", [
                    self.say([f"move the {kind} {size} {w}"], [e.id], Fix(at=fix.at))
                    for w in self._ways(e, along=True)])
            got = self.say([f"move the {kind} {size} {way}"], [e.id], fix)
            if bare:
                got.sure = min(got.sure, 0.7)
                got.why = got.why or f"Is moving the {kind} meant?"
            return got
        if re.search(r"\b(deep\w*|shallow\w*|long\w*)\b", t):
            return Fix("stuck", why=f"A {kind} has no depth here. Which room is meant?", at=fix.at)
        if size and (_MORE.search(t) or _LESS.search(t)) and not re.search(r"\bto\b", t):
            word = "wider" if _MORE.search(t) else "narrower"
            return self.say([f"make the {kind} {size} {word}"], [e.id], fix)
        if size:
            return self.say([f"make the {kind} {size} wide"], [e.id], fix)
        if re.search(r"\b(flip|swing|other side|reverse|open\w*)\b", t):
            return self.say([text, f"flip the {kind}"], [e.id], fix)
        return self.say([text, f"{t} the {kind}"], [e.id], fix)

    def _thin(self, size: str) -> bool:
        number = float(re.match(r"[\d.]+", size)[0]) if re.match(r"[\d.]+", size) else 0
        return "'" not in size and (50 <= number <= 450 and " m" not in size.replace(" mm", "")
                                    or number <= 18 and '"' in size)

    def _ways(self, e: Element, along=False) -> list[str]:
        d = e.way if along else _normal(e)
        return ["left", "right"] if abs(d[0]) > abs(d[1]) else ["up", "down"]

    def new_opening(self, wall: Element, kind: str, size: str, near) -> Fix:
        """A door or a window at the place that is pointed at."""
        fix = Fix(at=[float(v) for v in near])
        got = self.say([f"add a {kind} {size} to the wall"], [wall.id], Fix())
        step = got.ops[0] if got.state == "ready" else None
        if step is None:
            return Fix("stuck", why=got.why, at=fix.at)
        width = step["width"]
        t = float(wall.way @ np.asarray(near, float))
        gaps = self.r._gaps(wall, (float(wall.way @ wall.a), float(wall.way @ wall.b)), width)
        spot = min((min(max(t, a + width / 2), b - width / 2) for a, b in gaps),
                   key=lambda v: abs(v - t))
        if abs(spot - t) > 0.6 + width / 2:
            return Fix("stuck", why=f"There is no room for a {kind} of {mean._mm(width)} here.",
                       at=fix.at)
        n = _normal(wall)
        step = step | {"at": (wall.way * spot + n * float(n @ wall.a)).tolist()}
        fix.ops, fix.state = [step], "ready"
        fix.title = got.title
        if not size:
            fix.sure, fix.why = 0.6, "No size was read, so the usual width was taken. Is it right?"
        return fix

    # ---- printed words that were struck out ------------------------------------

    def rewrite(self, item: Item, text: str, near) -> Fix:
        """New words in place of printed ones: a name, a size, or anything else."""
        fix = Fix(at=[float(v) for v in near])
        old = " ".join(item.text.split())
        if not text:
            fix.state, fix.title = "ready", f"Erase the words {old}"
            fix.ops = [{"op": "erase", "items": [item.id]}]
            return fix
        room = next((r for r in self.r.rooms
                     if r.at == self.m.to_plan(item.text_center())), None)
        size = _size_words(text)
        if room is not None and not _SIZE.fullmatch(text) and not re.match(r"\d", text):
            return self.rename(room, text, fix)
        numbers = re.findall(_N, old)
        if size and numbers and (item.layer == DIMS or re.fullmatch(
                r"[\d\s.,'\"xX×*mMftFT()\-]+", old)):
            pair = re.search(r"\d\D*?[xX×*]\s*\d", text)
            inside = self.room(self.m.to_plan(item.text_center()))
            if pair and inside:
                return self.say([f"make the {inside.name} {text}"], [], fix)
            if not pair:
                return self.dimension(item, size, fix)
        fix.state, fix.title = "ready", f"Write {text} in place of {old}"
        fix.ops = [{"op": "write", "item": item.id, "text": text}]
        if re.search("[A-Za-z]{3}", old) and (not usual(text) or re.search(r"\d{2}", text)):
            fix.sure, fix.why = 0.6, _ODD
        return fix

    def rename(self, room: mean._Room, text: str, fix: Fix) -> Fix:
        name = _TO.match(text)[1].strip(" .,:;") or text
        if name.lower() == room.name.lower():
            fix.why = f"The room is called {room.name} already."
            return fix
        known = usual(name) and not re.search(r"\d{2}", name)
        got = self.say([f"rename {room.name} to {name}"], [], fix)
        if not known and got.state == "ready":
            got.sure = min(got.sure, 0.6)
            got.why = _ODD
        return got

    def _mm(self, size: str) -> float | None:
        """A written size in millimetres."""
        from ..edit import say

        try:
            order = say.parse(f"make the Hall {size} wide", ["Hall"], self.feet)[0]
        except (DrawingError, ValueError):
            return None
        return order.get("wide") if order.get("do") == "size" else None

    def dimension(self, item: Item, size: str, fix: Fix) -> Fix:
        """A size of the drawing that was written anew: one of the walls it ends at moves."""
        want = self._mm(size)
        old = self._mm(_size_words(item.text))
        if not want or not old:
            fix.state, fix.why = "stuck", "This size could not be read."
            return fix
        want, old = want / 1000, old / 1000
        c = np.array(self.m.to_plan(item.text_center()))
        a = math.radians(item.rot)
        d = np.array([math.cos(a), math.sin(a)])
        n = np.array([-d[1], d[0]])
        ends = []
        for sign in (-1, 1):
            goal = float(d @ c) + sign * old / 2
            near = []
            for e in self.m.of("wall"):
                if abs(e.way @ d) > 0.05:
                    continue
                lo, hi = _faces(e)
                turn = float(_normal(e) @ d)
                faces = [lo * turn, hi * turn, (lo + hi) / 2 * turn]
                off = min(abs(f - goal) for f in faces)
                span = sorted((float(n @ e.a), float(n @ e.b)))
                aside = max(span[0] - float(n @ c), float(n @ c) - span[1], 0)
                if off < max(0.25 * old, 0.12) and aside < 6:
                    near.append((off * 4 + aside, e, faces))
            ends.append(sorted(near, key=lambda q: q[0])[:4])
        options = []
        for _, first, fa in ends[0]:
            for _, second, fb in ends[1]:
                if first is not second and any(abs(abs(y - x) - old) < 0.012
                                               for x in fa for y in fb):
                    options.append((first, second))
        if not options:
            fix.state = "stuck"
            fix.why = (f"The walls between which {' '.join(item.text.split())} was measured were "
                       "not found. Click the wall and move it.")
            return fix
        first, second = options[0]
        by, out = want - old, []
        for e, sign in ((second, 1), (first, -1)):
            turn = math.copysign(1, float(_normal(e) @ d))
            way = _way_word(d * sign * math.copysign(1, by))
            step = [{"op": "move", "id": e.id, "by": by * sign * turn}]
            one = Fix("ready", f"Move the {self.r.about(e)} {mean._mm(abs(by))} {way}", step,
                      at=self.r.spot(e))
            try:
                done = changes.apply(self.m, step, self.shapes)
                if any(p.level == "stop" for p in done.problems):
                    continue
            except Refused:
                continue
            out.append(one)
        return self.one_of(fix, f"{mean._mm(old)} becomes {mean._mm(want)}. Which wall moves?",
                           out) if len(out) != 1 else out[0]

    # ---- words in a room ---------------------------------------------------

    def in_room(self, room: mean._Room, text: str, fix: Fix) -> Fix:
        t, size = text.lower(), _size_words(text)
        named = room.name.lower() in t
        texts = [text] if named else []
        pair = re.search(r"\d\D*?[xX×*]\s*\d", text)
        other = re.search(r"\b(door|window)\b", t)
        if pair and not other:
            texts.append(f"make the {room.name} {pair.string[pair.start():]}")
        elif other and re.search(r"\b(add|new|provide|give|put|here)\b", t):
            texts.append(f"add a {other[1]} {size} to the {room.name}")
        elif size and (_MORE.search(t) or _LESS.search(t)):
            word = "wider" if _MORE.search(t) else "narrower"
            if re.search(r"\b(depth|deep|deeper|length|long|longer)\b", t):
                word = "deeper" if _MORE.search(t) else "less deep"
            texts.append(f"make the {room.name} {size} {word}")
        elif size and re.search(r"\b(wide|width)\b", t):
            texts.append(f"make the {room.name} {size} wide")
        elif size and re.search(r"\b(deep|depth|long|length)\b", t):
            texts.append(f"make the {room.name} {size} deep")
        elif not size:
            name = _TO.match(text)[1].strip(" .,:;")
            changed = re.match(r"^(change|convert|make|rename|call|use as)\b", t)
            if changed and marking.is_room(name) or (
                    kind_of(name) != "room" and len(name.split()) < 4):
                return self.rename(room, name, fix)
        got = self.say([*texts, text], [], fix)
        if got.state == "stuck" and not got.why.strip():
            got.state = "note"
        return got

    # ---- new walls ---------------------------------------------------------

    def new_wall(self, a, b, fix: Fix) -> Fix | None:
        """A line from wall to wall is a new wall."""
        a, b = np.array(a, float), np.array(b, float)
        long = float(np.hypot(*(b - a)))
        if long < 0.6:
            return None
        walls = self.m.of("wall")
        ways = [e.way for e in sorted(walls, key=lambda e: -e.long)[:40]]
        ways += [np.array([-w[1], w[0]]) for w in ways]
        d = max(ways, key=lambda w: abs(w @ (b - a)), default=None)
        if d is None or abs(d @ (b - a)) < 0.985 * long:
            return None
        d = d * math.copysign(1, float(d @ (b - a)))
        n = np.array([-d[1], d[0]])
        middle = float(n @ (a + b)) / 2
        line = LineString([a, b])
        for e in walls:
            if abs(e.way @ d) > 0.99:
                lo, hi = _faces(e)
                turn = float(_normal(e) @ n)
                near = min(abs(middle - v * turn) for v in (lo, hi, (lo + hi) / 2))
                if near < 0.3 and e.shape.buffer(0.3).intersection(line).length > 0.6 * long:
                    return None  # along a wall that stands: this strikes it out
        ends = []
        for p, way in ((a, -d), (b, d)):
            p = d * float(d @ p) + n * middle
            probe = LineString([p - way * 0.6, p + way * max(0.6, self.reach)])
            hit = [(probe.project(Point(shapely.get_coordinates(
                e.shape.intersection(probe))[0])), e) for e in walls if e.shape.intersects(probe)]
            if not hit:
                return None
            e = min(hit, key=lambda q: abs(q[0] - 0.6))[1]
            q = shapely.get_coordinates(e.shape.intersection(LineString([
                p - way * 0.8, p + way * 1.2])))
            ends.append(q[np.argmin((q - p) @ way)] if len(q) else p)
        inner = [e.thick for e in walls if self.r.outside(e) is None]
        thick = float(np.median(inner)) if inner else 0.115
        a, b = (d * float(d @ q) + n * middle for q in ends)
        # To the nearest 10 mm from the wall that runs beside it: a hand is not finer than that.
        op = {"op": "add_wall", "a": a.tolist(), "b": b.tolist(), "thick": round(thick, 4)}
        try:
            changes.apply(self.m, [op], self.shapes)
        except Refused as why:
            return Fix("stuck", why=changes.plain(str(why)), at=fix.at)
        room = self.room((a + b) / 2)
        fix.ops, fix.state, fix.sure = [op], "ready", 0.6
        fix.title = (f"New wall of {mean._mm(thick)}, {mean._mm(float(np.hypot(*(b - a))))} long"
                     + (f", in {room.name}" if room else ""))
        fix.why = ("Its place is only as exact as the hand that drew it. Check the clear sizes "
                   "beside it.")
        return fix


def _shape(group: dict, *kinds) -> dict | None:
    return next((p for p in group["parts"] if p["kind"] in kinds), None)


def mean_of(group: dict, look: _Look) -> Fix:
    """What this correction asks for."""
    text = " ".join(str(group.get("text") or "").split())
    if len(orders := _orders(text)) > 1:
        # Two notes that stand close were read as one. Half of it must not be done in silence.
        each = [_mean(group, o, look) for o in orders]
        out = Fix(at=each[0].at)
        good = [e for e in each if e.state == "ready"]
        if not good:
            out.state, out.why = "stuck", "Two notes run together here. Leave the words of one."
            return out
        out = look.one_of(out, "Two notes run together here. Which one belongs to this mark?", good)
        out.sure = min(out.sure, 0.5)
        out.why = out.why or f"Read as “{text}”, which is more than one order. Is this the one?"
        return out
    out = _mean(group, text, look)
    if _WIDE.search(text) and _WAY.search(text) and not _MORE.search(text) and not \
            _LESS.search(text) and not _MOVE.search(text) and out.state == "ready":
        # A width has no way. Written in haste "slide 300 down" looks like "wide 300 down".
        moved = _mean(group, _WIDE.sub("move", text, count=1), look)
        both = Fix(at=out.at)
        if moved.state == "ready" and moved.ops != out.ops:
            out = look.one_of(both, "Is it a move or a width?", [moved, out])
        else:
            out.sure = min(out.sure, 0.5)
            out.why = f"“{text}” names a width and a way. Is it read right?"
    if out.state == "ready" and _shape(group, "strike") and (order := _ORDER.search(text)) and \
            marking.is_room(" ".join((text[:order.start()] + " " + text[order.end():]).split())):
        out.sure = min(out.sure, 0.5)
        out.why = f"“{text}” holds an order and a name, and a line runs over printed words. " \
                  "Is it a new name?"
    for op in out.ops if out.state == "ready" else ():
        was = look.m.elements.get(op.get("id")) if op.get("op") == "width" else None
        if was is not None and not 0.4 <= op["width"] / max(was.long, 1e-6) <= 2.5:
            out.sure = min(out.sure, 0.6)
            out.why = out.why or f"From {was.long * 1000:,.0f} to {op['width'] * 1000:,.0f} mm " \
                                 "is a large change. Is the figure read right?"
    other = " ".join(str(group.get("other") or "").split())
    if out.state == "stuck" and " already" not in out.why and other and other != text:
        # 100 for a door cannot be; 700, the next best reading of the same strokes, can.
        second = _mean(group, other, look)
        if second.state == "ready":
            second.sure = 0.5
            second.why = f"Read as {text}, which does not fit here. Is {other} right?"
            return second
    if out.why == _ODD and group.get("read") == 1:  # typed, not read
        out.why, out.sure = "", 1.0
    read = float(group.get("read") or 0) if text else 1.0
    drawn = min((p.get("sure", 1.0) for p in group["parts"]), default=1.0)
    out.sure = min(out.sure, read, 0.5 + drawn / 2)
    return out


def _mean(group: dict, text: str, look: _Look) -> Fix:
    out_ = _shape(group, "cross", "scribble", "strike")
    ring_, pointer = _shape(group, "loop"), _shape(group, "arrow", "line")
    words = _of(group["box"]) if group.get("box") else None
    centre = (words or _of(group["parts"][0]["box"])).centroid.coords[0]
    fix = Fix(at=[float(v) for v in centre])
    remark = bool(_REMARK.match(text))
    if kept := _KEEP.search(text):
        fix.why = f"“{kept[0]}”: nothing is changed here. Correct the words if a change is meant."
        return fix
    if re.fullmatch(r"\d\W*", text):
        fix.state, fix.why = "stuck", "A single digit says too little. Correct how it was read."
        return fix
    over = None
    if out_ is not None and out_["kind"] == "strike" and text and words and out_.get("ends"):
        over = _points(out_, text, words, look)
        if over:  # the line only runs over the printed words on its way
            out_, pointer = None, over
        elif _ADDS.search(text) and not _DELETE.search(text):
            # Nobody calls a room "give 750 window": the line is no strike.
            if pointer is None:
                fix.state = "stuck"
                fix.why = "Where should it go? A line to the wall would show it."
                return fix
            out_ = None
    if out_ is not None:
        box = _of(out_["box"])
        printed = [i for i in look.words_in(box if out_["kind"] != "strike" else box.buffer(
            0.5 * look.reach)) if i.layer in (TEXT, DIMS) or i.kind == "text"]
        printed = [i for i in printed if 2.6 * look.long[i.id][0] > math.sqrt(box.area)
                   or out_["kind"] == "strike"]
        rival = None
        if out_["kind"] == "strike" and printed and out_.get("ends"):
            fits = sorted(((_struck(out_, i, text, look), i.id, i) for i in printed))
            printed = [i for fit, _, i in fits if fit < 1.5]  # not a word that it only passes
            rival = printed[1] if len(printed) > 1 and fits[1][0] < fits[0][0] + 0.35 else None
        got = look.crossed(box) if out_["kind"] != "strike" else Fix(at=fix.at)
        small = printed and (out_["kind"] == "strike" or got.state in ("note", "stuck") or
                             Point(look.m.to_plan(printed[0].text_center())).distance(
                                 box.centroid) < 0.2 * math.sqrt(box.area))
        if small and got.state == "ready" and out_["kind"] != "strike" and not text:
            # A cross on a window over which a remark is printed: the better fit of the two.
            one = printed[0]
            aside = Point(look.m.to_plan(one.text_center())).distance(box.centroid)
            size = math.sqrt(box.area)
            words_ = aside / size + 0.12 * abs(math.log(look.long[one.id][0] / size)) + (
                0 if one.layer in (TEXT, DIMS) else 0.15)
            small = words_ < look.fits + 0.12
        if small:
            instead = "" if remark or _DELETE.search(text) else text
            new = look.rewrite(printed[0], instead, box.centroid.coords[0])
            if rival is not None and not _told(text):
                return look.one_of(fix, "Which words are struck out?", [
                    new, look.rewrite(rival, instead, box.centroid.coords[0])])
            if out_["kind"] == "strike" and text and new.state == "ready" and (
                    _told(text) or _long(out_) > 1.6 * look.long[printed[0].id][0]):
                new.sure = min(new.sure, 0.6)
                new.why = f"The line runs over the words {' '.join(printed[0].text.split())}. " \
                          "Are they meant, or what the line points at?"
            if got.state == "ready" and not instead:
                return look.one_of(fix, "What should go?", [got, new])
            if not text and new.state == "ready" and marking.is_room(printed[0].text):
                new.sure = 0.6
                new.why = "A room without a name? Look whether a new name stands beside it."
            elif not text and new.state == "ready" and out_["kind"] == "strike":
                new.sure = 0.6
                new.why = "A line through these words. Is it not a new wall?"
            return new
        if text and got.state == "ready" and not _DELETE.search(text) and not remark:
            got.why = f"The words {text} beside it were not used. Read them before you go on."
            got.sure = min(got.sure, 0.6)
        if out_["kind"] == "strike" and got.state == "note":
            got.why = "This line strikes out nothing that was found on the plan."
        return got
    if ring_ is not None or pointer is not None:
        if ring_ is not None:
            ring = _of(ring_.get("ring") or ring_["box"])
            near = ring.centroid.coords[0]
            things = look.in_ring(ring)
            printed = look.words_in(ring)
            if not things and not printed:
                walls = [e for e, much in look.walls_in(ring) if much > 0.3 * math.sqrt(ring.area)]
                things = walls[:3]
            arrow = ""
        else:
            tail, tip = pointer["ends"]
            near = tip
            things = look.meant(look.at_tip(tail, tip))
            printed = [i for i in look.words_in(Point(tip).buffer(0.5 * look.reach))][:1]
            arrow = _way_word(np.subtract(tip, tail))
        doubt = False
        fix.at = [float(v) for v in near]
        name = _TO.match(text)[1].strip(" .,:;") if text else ""
        if name and not _told(text) and len(name.split()) < 4 and (
                marking.is_room(name) or kind_of(name) != "room"):
            if (room := look.room(near)) is not None:
                return look.rename(room, name, fix)
        if not text:
            if ring_ is not None:
                fix.why = "Something is circled, but nothing is written with it."
                return fix
            if pointer["kind"] == "line":
                wall = look.new_wall(*pointer["ends"], fix)
                if wall is not None:
                    return wall
                c = np.add(tail, tip) / 2
                along = [e for e, much in look.walls_in(LineString([tail, tip]).buffer(0.15))
                         if much > 0.5 * math.dist(tail, tip) and abs(e.way @ np.subtract(
                             tip, tail)) > 0.97 * math.dist(tail, tip)]
                if along:
                    got = look.one_of(fix, "What should go?", [
                        look.delete(along[0], look._on(along[0], c))])
                    got.sure = min(got.sure, 0.6)
                    got.why = got.why or "A line along a wall: is it struck out?"
                    return got
                fix.why = "A line without words. Write what it means."
                return fix
            return _pushed(look, tail, tip, fix)
        if remark:
            fix.why = "A remark, nothing to change."
            return fix
        t = text.lower()
        wanted = [k for k in ("door", "window", "wall") if re.search(rf"\b{k}\b", t)]
        adds = re.search(r"\b(add|new|provide|give|put|here)\b", t)
        if wanted and wanted[0] != "wall" and not _DELETE.search(t) and (
                adds or not any(e.kind == wanted[0] for e in things)):
            walls = [e for e in things if e.kind == "wall"]
            if ring_ is None and not walls:
                walls = [e for _, e in look.at_tip(tail, tip) if e.kind == "wall"][:1]
            if ring_ is None and len(walls) > 1:
                # In a corner the hand is as near to one wall as to the other.
                far = {e.id: d for d, e in look.at_tip(tail, tip)}
                first = min(far[w.id] for w in walls)
                tied = [w for w in walls if far[w.id] < first + 0.06 * look.reach]
                got = look.one_of(fix, "In which wall?", [
                    look.about(w, text, look._on(w, near), arrow) for w in tied])
                if got.state == "ask":
                    return got
            for n, wall in enumerate(walls):
                got = look.about(wall, text, look._on(wall, near), arrow)
                if got.state == "ready" or n == len(walls) - 1:
                    if n:
                        got.sure = min(got.sure, 0.6)
                    return got
        elif wanted or _THICK.search(t):
            # What the words name counts for more than what the hand came closest to.
            kind = wanted[0] if wanted else "wall"
            around = [e for _, e in (look.at_tip(near, near, 2.0) if ring_ is not None
                                     else look.at_tip(tail, tip, 2.0)) if e.kind == kind]
            same = [e for e in things if e.kind == kind] or around[:1]
            if not same and wanted:
                fix.state, fix.why = "stuck", f"No {kind} was found here."
                return fix
            things = same or things
            if things and ring_ is None and not _MOVE.search(t) and _size_words(text):
                near_ = look.at_tip(tail, tip, 2.0)
                far = {e.id: d for d, e in near_}
                least = min((d for d, e in near_ if e.kind == "wall"), default=math.inf)
                doubt = things[0].kind != "wall" and far.get(
                    things[0].id, 0) > least + 0.12 * look.reach
        elif _DELETE.search(t) and things and all(e.kind == "wall" for e in things):
            # Taking out a wall is much; perhaps the door or the window beside it is meant.
            beside = [e for _, e in (look.at_tip(near, near, 2.0) if ring_ is not None
                                     else look.at_tip(tail, tip, 2.0)) if e.kind != "wall"]
            things = things[:1] + beside[:2]
            if beside:
                return look.one_of(fix, "What should go?", [
                    look.delete(e, look._on(e, near)) for e in things])
        way = _WAY.search(t)
        if things and way and ring_ is None and _size_words(text) and not _MORE.search(t):
            # Of the things near the tip those that can move the way that is written.
            way = {"top": "up", "bottom": "down"}.get(way[1], way[1])
            can = [e for e in things if way in look._ways(e, along=e.kind != "wall")]
            if not can:
                can = [e for _, e in look.at_tip(tail, tip, 2.0)
                       if way in look._ways(e, along=e.kind != "wall")
                       and (not wanted or e.kind == wanted[0])][:1]
                doubt = bool(can)
            things = can or things
        if things and not wanted and re.search(
                r"\b(wid\w*|make|change)\b", t) and _size_words(text) and not _MOVE.search(
                    t) and not _THICK.search(t) and all(e.kind == "wall" for e in things):
            # A wall has no width: the door or the window beside the tip, or within the ring.
            beside = [e for _, e in look.at_tip(tail, tip, 2.0) if e.kind != "wall"][:1] \
                if ring_ is None else sorted(
                    (e for e in look.m.elements.values() if e.kind in ("door", "window") and
                     e.shape.intersects(ring)), key=lambda e: e.shape.distance(ring.centroid))[:2]
            doubt, things = bool(beside) and ring_ is None, beside or things
        if not things and _DELETE.search(t) and not printed:
            fix.state, fix.why = "stuck", "Nothing was found where this points. What should go?"
            return fix
        room = look.room(near)
        if printed and ring_ is not None and (not things or len(things) > 2):
            return look.rewrite(printed[0], text, near) if not _DELETE.search(text) else \
                look.rewrite(printed[0], "", near)
        if things and not (len(things) > 1 and room and _MORE.search(t)):
            if things[0].kind != "wall" and len(things) > 1:
                things = [e for e in things if e.kind != "wall"]
            got = look.one_of(fix, "Which one is meant?", [
                look.about(e, text, near, arrow) for e in things])
            if doubt and got.state == "ready":
                got.sure = min(got.sure, 0.6)
                got.why = got.why or (
                    f"What lies nearest to the arrow cannot move {way}, so the next "
                    f"{things[0].kind} was taken. Is it the right one?" if way else
                    f"The arrow ends at a wall, and the {things[0].kind} is beside it. Is this "
                    "one meant, or a new one?")
            walls = [e for _, e in look.at_tip(tail, tip) if e.kind == "wall"] \
                if ring_ is None and got.state == "stuck" and _size_words(text) else []
            if walls and wanted and wanted[0] == things[0].kind and not _MOVE.search(t):
                # The door there cannot be changed like this. Perhaps a new one is meant.
                new = look.about(walls[0], text, look._on(walls[0], near), arrow)
                if new.state == "ready":
                    new.sure = 0.5
                    new.why = f"The {things[0].kind} beside it cannot take this size. Is a new " \
                              "one meant here?"
                    return new
            return got
        if room is not None:
            return look.in_room(room, text, fix)
        return look.say([text], [], fix)
    if remark or not text:
        fix.why = "A remark, nothing to change."
        return fix
    # Words alone: about the thing they name when it is beside them, else about the room.
    room = look.room(centre)
    named = re.search(r"\b(door|window|wall)\b", text, re.I)
    if named and not re.search(r"\b(add|new|provide|give|put)\b", text, re.I):
        for _, e in look.at_tip(np.subtract(centre, (0.01, 0)), centre):
            if e.kind == named[1].lower():
                got = look.about(e, text, centre, "")
                if got.state in ("ready", "ask"):
                    got.sure = min(got.sure, 0.6)
                    got.why = got.why or f"The nearest {e.kind} was taken. Is it the right one?"
                    return got
                break
    if room is not None:
        got = look.in_room(room, text, fix)
        if got.state == "stuck" and not _MORE.search(text.lower()) and not _LESS.search(
                text.lower()):
            things = look.at_tip(np.subtract(centre, (0.01, 0)), centre)
            if things:
                other = look.about(things[0][1], text, centre, "")
                if other.state in ("ready", "ask"):
                    other.sure = min(other.sure, 0.6)
                    return other
        return got
    near = look.at_tip(np.subtract(centre, (0.01, 0)), centre)
    if near:
        got = look.about(near[0][1], text, centre, "")
        got.sure = min(got.sure, 0.6)
        if got.state in ("ready", "ask"):
            return got
    return look.say([text], [], fix)


def _orders(text: str) -> list[str]:
    """The orders in these words, where there is more than one: “slide 200 down 1000 wide”."""
    if re.search(r"\d\s*[x×*/:]\s*\d|\bfrom\b|\d\s*(?:'|ft|feet|-)\s*\d|\band\b|[,;&]\s*[a-z]",
                 text, re.I):
        return []  # a size of two figures, feet and inches, or a sentence that joins its parts
    found = [m[0].strip() for m in _ORDER.finditer(text)]
    clear = [o for o in found if re.search(r"[a-z]{2}", re.sub(r"\d\s*(?:mm|cm|ft)", "", o), re.I)]
    return clear if len(clear) > 1 and len(clear) == len(found) else []


def _told(text: str) -> bool:
    """Whether the words say what to do with a thing, and are not new words for the plan."""
    return bool(_DELETE.search(text) or _MOVE.search(text) or _THICK.search(text)
                or _size_words(text) and re.search(
                    r"\b(wid\w*|make|change|deep\w*|door|window|wall|add|provide|new|left|right|"
                    r"up|down)\b", text, re.I))


def _struck(mark: dict, item: Item, text: str, look: _Look) -> float:
    """How badly a line fits as the one that strikes out these printed words, 0 the best."""
    a, b = np.array(mark["ends"], float)
    long, high = look.long[item.id]
    d = (b - a) / max(_long(mark), 1e-9)
    off = np.array(look.m.to_plan(item.text_center())) - (a + b) / 2
    out = 0.5 * abs(off @ np.array([-d[1], d[0]])) / max(high, 1e-6)
    out += abs(off @ d) / max(long, 1e-6) + 0.7 * abs(math.log(max(_long(mark), 1e-6) / long))
    # A room gets another name, a size another size.
    same = marking.is_room(text) == marking.is_room(item.text) if text else True
    return float(out) + (0.0 if same else 0.5)


def _long(mark: dict) -> float:
    return math.dist(*mark["ends"]) if mark.get("ends") else 0.0


def _points(mark: dict, text: str, words: Polygon, look: _Look) -> dict | None:
    """A line over printed words that goes well beyond them and comes from a note that says what to
    do: it points at something. Its tail is the end at the note."""
    a, b = sorted(mark["ends"], key=lambda p: words.distance(Point(p)))
    line = LineString([a, b])
    printed = [i for i, p in look.words if line.distance(p) < 0.5 * look.reach]
    if not _told(text) or not printed or words.distance(Point(a)) > 2 * look.reach:
        return None
    if _long(mark) < 1.6 * max(look.long[i.id][0] for i in printed):
        return None
    return mark | {"kind": "line", "ends": [a, b]}


def _pushed(look: _Look, tail, tip, fix: Fix) -> Fix:
    """An arrow that starts at a thing and has no words: move it, but how far?"""
    start = [e for e in look.m.of("wall", "door", "window")
             if e.shape.distance(Point(tail)) < 0.3 * look.reach + 0.05]
    way = _way_word(np.subtract(tip, tail))
    start.sort(key=lambda e: e.kind == "wall")
    for e in start:
        if way in look._ways(e, along=e.kind != "wall"):
            by = max(50, round(math.dist(tail, tip) * 1000 / 50) * 50)
            got = look.say([f"move the {e.kind} {by} mm {way}"], [e.id], fix)
            if got.state == "ready":
                got.sure = 0.5
                got.why = "No size is written. This is how long the arrow is. Correct it if needed."
                return got
    fix.why = "An arrow without words. Write what it means."
    return fix


def every(groups: list[dict], m: Model, rooms: list, items: dict[int, Item], feet: bool,
          off: float = 0.0) -> list[Fix]:
    """``off``: how far a hand misses by, in metres of this plan."""
    look = _Look(m, rooms, items, feet, off)
    out = []
    for g in groups:
        try:
            out.append(mean_of(g, look))
        except DrawingError as why:
            at = _of(g["box"] or g["parts"][0]["box"]).centroid.coords[0]
            out.append(Fix("stuck", why=changes.plain(str(why)), at=list(at)))
    return out


__all__ = ["Fix", "every", "mean_of"]
