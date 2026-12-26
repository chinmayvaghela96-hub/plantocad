"""Between the plan of the editor and the search: the brief of a flat as it is drawn, and a found
layout as changes that the editor can make, show and undo."""

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box

from .. import marking
from ..edit import mean
from ..edit.elements import Model
from ..model import DIMS, DOOR, TEXT, WALL, WINDOW, DrawingError
from ..site import comply
from ..site.findings import Sheet
from ..site.rooms import Opening, Room
from .brief import LIVED, WAYS, Brief, Need, needs_of
from .place import Made

FREE = ("bed", "living", "kitchen", "toilet", "passage", "store", "work", "room")
THICK = 0.4  # an inner wall is never thicker
BEHIND = {"outside": ("living", "bed", "kitchen", "work", "passage")}
SAY = {"passage": "PASSAGE", "living": "LIVING", "store": "STORE", "work": "ROOM"}
STUB = 0.35  # a shorter piece of wall inside the flat is what is left between openings
LOAD = 0.19  # a wall of this thickness may carry the floor above


@dataclass
class Flat:
    """Rooms that hang together by their doors, behind one front door."""

    rooms: list[Room]
    outline: Polygon
    door: Opening | None
    kept: list[Room] = field(default_factory=list)  # inside or beside, and not to be changed
    names: dict[str, str] = field(default_factory=dict)  # of the plan to the words on the drawing
    kinds: dict[str, str] = field(default_factory=dict)  # what each room is used for
    guessed: set[str] = field(default_factory=set)  # rooms without a name on the drawing

    @property
    def area(self) -> float:
        return sum(r.shape.area for r in self.rooms)


def written(s: Sheet, rooms: list[Polygon]) -> dict[str, str]:
    """The words on the drawing for every room, as the editor finds them."""
    model = s.model
    texts = [i for i in s.items if i.kind == "text" and i.layer == TEXT and marking.is_room(i.text)]
    known = mean.named(rooms, [(mean._Reader._name(i.text), model.to_plan(i.text_center()))
                               for i in texts])
    out = {}
    for r in s.plan.rooms:
        at = Point(s.to_edit(r.shape.representative_point().coords[0]))
        out[r.name] = next((k.name for k in known if k.shape.contains(at)), "") or r.name
    return out


def _doors(plan) -> list[tuple[Opening, list[Room]]]:
    return [(o, [r for r in plan.rooms if any(x is o for x in r.openings)])
            for o in plan.openings if o.kind == "door"]


def flats(s: Sheet, rooms: list[Polygon], kinds: dict | None = None,
          front: list[float] | None = None) -> list[Flat]:
    """The flats of this floor, the largest first. A house is one flat. ``kinds`` is what the
    user says of rooms, ``front`` the place of the front door as the editor counts."""
    plan = s.plan
    names = written(s, rooms)
    stairs = [t.area for t in plan.stairs]
    used, guessed = _uses(s, kinds or {})
    free = [r for r in plan.rooms if used[r.name] in FREE
            and not any(t.intersection(r.shape).area > 0.3 * t.area for t in stairs)]
    index = {id(r): n for n, r in enumerate(free)}
    links: list[set[int]] = [set() for _ in free]
    for _, two in _doors(plan):
        ids = [index[id(r)] for r in two if id(r) in index]
        if len(ids) == 2:
            links[ids[0]].add(ids[1])
            links[ids[1]].add(ids[0])
    for e in s.model.of("way"):
        gate = Polygon([s.from_edit(p) for p in e.shape.exterior.coords]).buffer(0.06)
        near = [n for n, r in enumerate(free) if r.shape.intersects(gate)]
        for a in near:
            links[a] |= set(near) - {a}
    # A lobby with two homes behind it belongs to the building.
    shared = set()

    def home(part: set[int]) -> bool:
        has = {used[free[k].name] for k in part}
        return len(part) > 2 and ("kitchen" in has or {"living", "toilet"} <= has)

    for n, r in enumerate(free):
        if used[r.name] == "passage" and sum(
                home(part) and bool(links[n] & part)
                for part in _groups(links, shared | {n})) > 1:
            shared.add(n)
    out = []
    for part in _groups(links, shared):
        mine = [free[n] for n in sorted(part)]
        if len(mine) < 3 or sum(r.shape.area for r in mine) < 15 or not any(
                used[r.name] in (*LIVED, "kitchen") for r in mine):
            continue  # a block of toilets or stores is no home
        outline = _closed(mine, plan)
        if outline is None:
            continue
        out.append(Flat(mine, outline, _front(s, mine, used, front),
                        [r for r in plan.rooms if not any(r is q for q in mine)], names,
                        used, guessed & {r.name for r in mine}))
    return sorted(out, key=lambda f: -f.area)


def _uses(s: Sheet, said: dict[str, str]) -> tuple[dict[str, str], set[str]]:
    """What every room is for. A room without a name is taken by its doors and its size, and
    whoever looks at the result is told so."""
    plan = s.plan
    out = {r.name: said.get(r.name) or r.kind for r in plan.rooms}
    doors = _doors(plan)
    ways = [Polygon([s.from_edit(p) for p in e.shape.exterior.coords]).buffer(0.06)
            for e in s.model.of("way")]
    guessed = set()
    for r in plan.rooms:
        if r.kind != "room" or r.name in said:
            continue
        beyond = {q.name for _, two in doors if any(q is r for q in two) for q in two} - {r.name}
        beyond |= {q.name for w in ways if w.intersects(r.shape) for q in plan.rooms
                   if q is not r and q.shape.intersects(w)}
        wide, area = comply._wide(r.shape), r.shape.area
        if not beyond or wide < 0.75:
            out[r.name] = "shaft"  # nobody walks in there
            continue
        guessed.add(r.name)
        if len(beyond) > 1:
            out[r.name] = "passage" if wide < 2.1 or area < 9 else "living"
        else:
            out[r.name] = "store" if area < 5 or not any(
                o.kind == "window" for o in r.openings) else "work"
    return out, guessed


def _groups(links: list[set[int]], without: set[int]) -> list[set[int]]:
    left, out = set(range(len(links))) - without, []
    while left:
        part, todo = set(), [min(left)]
        while todo:
            n = todo.pop()
            if n not in part:
                part.add(n)
                todo += links[n] - without - part
        left -= part
        out.append(part)
    return out


def _closed(rooms: list[Room], plan) -> Polygon | None:
    """The floor of these rooms together with the walls between them."""
    whole = shapely.union_all([r.shape for r in rooms])
    whole = whole.buffer(THICK / 2, join_style="mitre").buffer(-THICK / 2, join_style="mitre")
    others = [r.shape.buffer(0.05, join_style="mitre") for r in plan.rooms
              if not any(r is q for q in rooms)]
    if others:
        whole = whole.difference(shapely.union_all(others))
    whole = max((p for p in shapely.get_parts(whole) if p.geom_type == "Polygon"),
                key=lambda p: p.area, default=None)
    if whole is None or whole.area < 0.9 * sum(r.shape.area for r in rooms):
        return None
    whole = Polygon(whole.exterior, [h for h in whole.interiors if Polygon(h).area > 0.02])
    whole = whole.simplify(0.012)
    whole = Polygon(_square(whole.exterior), [_square(h) for h in whole.interiors])
    if not whole.is_valid:
        return None
    whole = shapely.set_precision(whole, 0.001)
    return whole if whole.geom_type == "Polygon" else None


def _square(ring) -> list[tuple[float, float]]:
    """Walls that are drawn a few millimetres out of line are taken as straight."""
    p = np.array(ring.coords)[:-1]
    n = len(p)
    out = p.copy()
    for axis in (0, 1):  # sides that run along this axis share one value on the other
        step = np.abs(np.roll(p, -1, axis=0) - p)
        flat = (step[:, 1 - axis] < 0.035) & (step[:, axis] > 8 * step[:, 1 - axis])
        if not flat.any() or flat.all():
            continue
        first = next(k for k in range(n) if not flat[k])
        run: list[int] = []
        for k in range(first + 1, first + n + 1):
            if flat[k % n]:
                run.append(k % n)
                continue
            if run:
                long = step[run, axis]
                middle = (p[run, 1 - axis] + p[np.add(run, 1) % n, 1 - axis]) / 2
                out[[*run, (run[-1] + 1) % n], 1 - axis] = (middle * long).sum() / long.sum()
            run = []
    return [tuple(q) for q in out]


def _front(s: Sheet, mine: list[Room], used: dict, spot: list[float] | None) -> Opening | None:
    """The door that leads out: to the stair or a common lobby first."""
    plan, best = s.plan, None
    if spot is not None:
        at = Point(s.from_edit(spot))
        near = [(o.shape.distance(at), k) for k, (o, two) in enumerate(_doors(plan))
                if sum(any(r is q for q in mine) for r in two) == 1]
        if near and min(near)[0] < 0.6:
            return _doors(plan)[min(near)[1]][0]
    for o, two in _doors(plan):
        own = [r for r in two if any(r is q for q in mine)]
        if len(own) != 1 or used[own[0].name] in ("toilet", "store"):
            continue
        beyond = next((r for r in two if r is not own[0]), None)
        rank = {"stair": 4, "passage": 4, "living": 3, "room": 3}.get(used[beyond.name], 0) \
            if beyond else 2
        if beyond and beyond.kind == "outside":
            rank = 1 + 2 * bool(shapely.get_parts(beyond.shape).size and any(
                w in beyond.name.lower() for w in ("porch", "otta", "verand", "entry", "entrance")))
        rank += o.width + 1.2 * (used[own[0].name] in WAYS)
        if best is None or rank > best[0]:
            best = rank, o
    if best:
        return best[1]
    # Many drawings leave the front door out and show only the gap in the wall.
    for e in s.model.of("way"):
        gap = Polygon([s.from_edit(p) for p in e.shape.exterior.coords])
        touch = [r for r in plan.rooms if r.shape.distance(gap) < 0.05]
        own = [r for r in touch if any(r is q for q in mine)]
        wide = math.dist(s.from_edit(e.a), s.from_edit(e.b))
        if len(own) != 1 or used[own[0].name] not in WAYS or not 0.7 <= wide <= 2.5:
            continue
        beyond = {used[r.name] for r in touch if r is not own[0]}
        rank = (3 if beyond & {"stair", "passage"} else 1 if not beyond or "outside" in beyond
                else -9) - abs(wide - 1.0)
        if rank > -3 and (best is None or rank > best[0]):
            best = rank, Opening("way", gap, wide)
    return best[1] if best else None


def brief(s: Sheet, flat: Flat, keep: set[str] = frozenset(), wishes: dict | None = None,
          fixed: bool = False, share: float = 1 / 7, tall: float = 1.2, wheel: bool = False
          ) -> tuple[Brief, Flat]:
    """What the new layout has to have. ``keep``: rooms that stay as they are."""
    plan, wishes = s.plan, wishes or {}
    free = [r for r in flat.rooms if r.name not in keep]
    if len(free) < 3:
        raise DrawingError("Leave at least three rooms free, so that something can change.")
    outline = _closed(free, plan)
    if outline is None:
        raise DrawingError("The rooms that are left do not lie together. Keep fewer rooms.")
    if flat.door is None:
        raise DrawingError("The front door was not found on this plan. Name the hall or the stair, "
                           "or add the door first.")
    model = s.model
    inner = outline.buffer(0.02, join_style="mitre")
    walls, thick = [], []
    for e in model.of("wall"):
        a, b = s.from_edit(e.a), s.from_edit(e.b)
        line = LineString([a, b]).intersection(inner)
        if line.length < 0.2:
            continue
        if e.locked:  # it stays, and the rooms go round it
            shape = Polygon([s.from_edit(p) for p in e.shape.exterior.coords])
            outline = max(shapely.get_parts(outline.difference(shape.buffer(0.001))),
                          key=lambda p: p.area)
            continue
        walls += [q for q in getattr(line, "geoms", [line]) if q.length > 0.2]
        thick.append((e.thick, line.length))
    thin = sorted(t for t, _ in thick if 0.05 <= t <= LOAD)
    wall = thin[len(thin) // 2] if thin else 0.115
    needs, now, kinds = [], {}, {}
    for r in free:
        kind = flat.kinds[r.name]
        kind = "work" if kind == "room" else kind
        now[r.name], kinds[r.name] = r.shape, kind
        if kind == "passage":
            continue
        least, wide, sky = needs_of(kind)
        own = comply._wide(r.shape)
        area = float(wishes.get(r.name) or r.shape.area)
        needs.append(Need(r.name, kind, area, min(least, 0.97 * area), min(wide, own - 0.01)
                          if own < wide else wide, sky, _belongs(plan, r, flat.kinds)))
        if kind == "work" and not any(o.kind == "window" for o in r.openings):
            needs[-1].sky = False  # it has no window today either
    baths = [n for n in needs if n.kind == "toilet"]
    if wheel and baths:  # one toilet in which a wheelchair can turn
        big = max(baths, key=lambda n: n.area)
        big.wide, big.least, big.area = 1.5, 2.6, max(big.area, 2.9)
    names = {n.name for n in needs}
    for n in needs:
        if n.to not in names:
            n.to = ""
    if not any(n.kind == "living" for n in needs) and not any(k == "passage" for k in
                                                              kinds.values()):
        raise DrawingError("A living room or a passage has to be free: all rooms are reached "
                           "through it.")
    sky = _panes(s, outline, _sky(plan, outline))
    windows, ports, door = [], [], None
    for o in plan.openings:
        line = _on(outline, o.shape)
        if line is None:
            continue
        if o is flat.door:
            door = line
        elif o.kind == "window":
            windows.append(line)
        else:
            beyond = next((r for r in plan.rooms if any(x is o for x in r.openings)
                           and not any(r is q for q in free)), None)
            ports.append((line, BEHIND["outside"] if beyond is None or beyond.kind == "outside"
                          else (*LIVED, "kitchen", "passage", "toilet") if beyond.kind == "shaft"
                          else WAYS))
    for e in model.of("way"):
        shape = Polygon([s.from_edit(p) for p in e.shape.exterior.coords])
        line = _on(outline, shape)
        if flat.door.kind == "way" and shape.equals(flat.door.shape):
            door = line
            continue
        kept = [r for r in plan.rooms if not any(r is q for q in free)
                and r.shape.distance(shape) < 0.05]
        if line is not None and kept and line.length < 6:
            ports.append((line, BEHIND.get(kept[0].kind, WAYS)))
    if door is None:  # the front door belongs to a room that is kept
        door = next((p for p, may in ports if may == WAYS), None)
        if door is None:
            raise DrawingError("The rooms that are left have no door to the rest. Free the room "
                               "with the front door too.")
        ports = [q for q in ports if q[0] is not door]
    columns = [Polygon([s.from_edit(p) for p in e.shape.exterior.coords])
               for e in model.of("block")]
    columns = [c for c in columns if _column(c) and c.intersection(outline).area > 0.5 * c.area]
    wet = [r.shape for r in plan.rooms if r.kind in ("toilet", "kitchen")]
    b = Brief(outline, wall, needs, door, sky, windows, [], ports, columns, now, kinds, wet, walls,
              fixed, share, tall, wheel)
    return b, Flat(free, outline, flat.door, flat.kept, flat.names, flat.kinds, flat.guessed)


def _column(shape: Polygon) -> bool:
    """Not only the square where two walls meet."""
    x0, y0, x1, y1 = shape.bounds
    return min(x1 - x0, y1 - y0) >= 0.19 and shape.area >= 0.04


def _belongs(plan, room: Room, used: dict) -> str:
    """The bed room of a bath that opens to nothing else."""
    if used[room.name] != "toilet":
        return ""
    doors = [two for _, two in _doors(plan) if any(r is room for r in two)]
    others = {r.name: used[r.name] for two in doors for r in two if r is not room}
    return next(iter(others)) if len(others) == 1 and set(others.values()) <= {
        "bed", "work"} else ""


def _on(outline: Polygon, shape: Polygon) -> LineString | None:
    """The stretch of the outline in front of an opening in the wall behind it."""
    if shape.distance(outline.exterior) > 0.05 and not any(
            shape.distance(h) < 0.05 for h in outline.interiors):
        return None
    if shape.intersection(outline).area > 0.3 * shape.area:
        return None
    best = None
    for ring in (outline.exterior, *outline.interiors):
        for p, q in zip(ring.coords, ring.coords[1:]):
            side = LineString([p, q])
            strip = side.buffer(0.06, cap_style="flat").intersection(shape)
            if strip.is_empty:
                continue
            d = np.subtract(q, p) / side.length
            t = (shapely.get_coordinates(shape) - p) @ d
            a, b = max(t.min(), 0.0), min(t.max(), side.length)
            if b - a > 0.2 and (best is None or b - a > best[0]):
                best = b - a, LineString([np.add(p, d * a), np.add(p, d * b)])
    return best[1] if best else None


def _sky(plan, outline: Polygon) -> list[LineString]:
    """Where the outline looks to the open air through one wall."""
    behind = comply.Behind(plan)
    room = Room("Flat", "living", Polygon(outline.exterior))
    out = []
    for n, (p, d, length) in enumerate(room.sides):
        if length < 0.5:
            continue
        t, _, kind = behind.look(room, n)
        start = None
        for k in range(len(t) + 1):
            good = k < len(t) and kind[k] == "s"
            if good and start is None:
                start = k
            elif not good and start is not None:
                if (k - start) * comply.STEP >= 0.55:
                    out.append(LineString([p + d * start * comply.STEP,
                                           p + d * min(k * comply.STEP, length)]))
                start = None
    return out


def _panes(s: Sheet, outline: Polygon, sky: list[LineString]) -> list[LineString]:
    """The parts of ``sky`` with one straight wall behind them, where nothing stands in it."""
    model, inner = s.model, outline.buffer(-0.03, join_style="mitre")
    shape = {e.id: Polygon([s.from_edit(p) for p in e.shape.exterior.coords])
             for e in model.of("wall", "block")}
    line = {e.id: LineString([s.from_edit(e.a), s.from_edit(e.b)]) for e in model.of("wall")}
    goes = {i for i, q in line.items() if q.intersection(inner).length >= 0.08}
    _, joined = _straight(s, outline, goes)
    out = []
    for q in sky:
        p, end = np.array(q.coords[0]), np.array(q.coords[-1])
        d = (end - p) / q.length
        strip = q.buffer(0.09, cap_style="flat").difference(outline.buffer(0.01))
        walls, solid = {}, []
        for i, part in shape.items():
            if not part.intersects(strip):
                continue
            t = (shapely.get_coordinates(part.intersection(strip)) - p) @ d
            span = float(t.min()), float(t.max())
            way = np.subtract(*line[i].coords) if i in line else None
            if way is not None and abs(way @ d) > 0.98 * line[i].length:
                walls.setdefault(joined.get(i, i), []).append(span)
            elif i not in goes:
                solid.append((span[0] - 0.08, span[1] + 0.08))
        for spans in walls.values():
            start, stop = max(min(a for a, _ in spans), 0.0), min(max(b for _, b in spans),
                                                                  q.length)
            for a, b in [*sorted(solid), (stop, math.inf)]:
                if min(a, stop) - start >= 0.55:
                    out.append(LineString([p + d * start, p + d * min(a, stop)]))
                start = max(start, b)
    return out


# --------------------------------------------------------------------------- #
# Back into the editor
# --------------------------------------------------------------------------- #


@dataclass
class Changes:
    ops: list[dict]
    built: float  # metres of new wall
    pulled: float  # metres of wall taken down
    load: list[str] = field(default_factory=list)  # walls that go and may carry load


def changes(s: Sheet, b: Brief, flat: Flat, made: Made) -> Changes:
    """The whole layout as changes of walls, openings and names."""
    model = s.model

    def at(p) -> list[float]:
        return [round(v, 5) for v in s.to_edit(p)]

    out = Changes([], 0.0, 0.0)
    ends, gone, more = [], [], []
    inner = b.outline.buffer(-0.03, join_style="mitre")
    stubs, tails, rest = set(), {}, []  # what goes with others, and what is left of walls
    for e in model.elements.values():
        shape = Polygon([s.from_edit(p) for p in e.shape.exterior.coords])
        part = shape.intersection(inner).area
        # Openings go with their walls, and so do the bits where old walls met.
        if part > 0.3 * e.shape.area if e.kind in ("way", "door", "window") else (
                part > 0 and not e.locked and (e.kind == "wall" and e.long < STUB
                                               or e.kind == "block" and not _column(shape))):
            if e.locked:
                raise DrawingError(f"{e.id} is locked and stands inside. Unlock it, or keep the "
                                   "rooms beside it.")
            gone.append({"op": "delete", "id": e.id})
            stubs.add(e.id)
    for e in model.of("wall"):
        if e.locked or e.id in stubs:
            continue
        a, c = np.array(s.from_edit(e.a)), np.array(s.from_edit(e.b))
        line = LineString([a, c])
        inside = line.intersection(inner)
        if inside.length < 0.08:
            continue
        out.pulled += inside.length
        if e.thick >= LOAD:
            out.load.append(e.id)
        d = (c - a) / max(line.length, 1e-9)
        t = (shapely.get_coordinates(inside) - a) @ d
        # What is left of it stands at the edge of the flat, as deep as the wall there.
        before, after = float(t.min()) - 0.03, line.length - float(t.max()) - 0.03
        if before < 0.35 and after < 0.35:
            gone.append({"op": "delete", "id": e.id})
            tails[e.id] = [(end, at(a + d * (before if end == "b" else line.length - after)),
                            LineString([a, a + d * before] if end == "b" else [
                                a + d * (line.length - after), c]).buffer(
                                    e.thick / 2, cap_style="flat"))
                           for end, long in (("b", before), ("a", after)) if long > 0.09]
            continue
        rest += [LineString(q).buffer(e.thick / 2, cap_style="flat") for q, long in (
            ([a, a + d * before], before), ([a + d * (line.length - after), c], after))
            if long >= 0.35]
        if before >= 0.35 and after >= 0.35:
            ends.append({"op": "end", "id": e.id, "end": "b", "to": at(a + d * before)})
            more.append({"op": "add_wall", "a": at(a + d * (line.length - after)), "b": at(c),
                         "thick": round(e.thick, 4)})
        elif before >= 0.35:
            ends.append({"op": "end", "id": e.id, "end": "b", "to": at(a + d * before)})
        else:
            ends.append({"op": "end", "id": e.id, "end": "a",
                         "to": at(a + d * (line.length - after))})
    gone.sort(key=lambda o: model.elements[o["id"]].kind == "wall")  # openings first
    taken = {o["id"] for o in (*gone, *ends)}
    merges, joined = _straight(s, b.outline, taken)
    walls = []
    stay = [(Polygon([s.from_edit(p) for p in e.shape.exterior.coords]),
             np.subtract(s.from_edit(e.b), s.from_edit(e.a)) / max(e.long, 1e-9))
            for e in model.of("wall") if e.id not in taken]
    for o in merges:  # one wall, also where there was a gap between its pieces
        group = [model.elements[i] for i in o["ids"]]
        e = max(group, key=lambda g: g.long)
        d = np.subtract(s.from_edit(e.b), s.from_edit(e.a)) / e.long
        base = np.array(s.from_edit(e.a))
        t = [(np.array(s.from_edit(p)) - base) @ d for g in group for p in (g.a, g.b)]
        stay.append((LineString([base + d * min(t), base + d * max(t)]).buffer(
            e.thick / 2, cap_style="flat"), d))
    # Where an old wall ran through the outer wall, its end is a piece of the outer wall.
    solid = shapely.union_all([w for w, _ in stay] + [
        Polygon([s.from_edit(p) for p in e.shape.exterior.coords]) for e in model.of(
            "block", "door", "window") if e.id not in taken] + [
        LineString(w).buffer(b.wall / 2 + 0.01, cap_style="flat") for w in made.walls])
    for o in list(gone):
        left = [t for t in tails.get(o["id"], []) if t[2].difference(solid).area > 0.1 * t[2].area]
        if left:
            gone.remove(o)
            end, spot, _ = left[0]
            ends.append({"op": "end", "id": o["id"], "end": end, "to": spot})
            if len(left) > 1:
                e = model.elements[o["id"]]
                more.append({"op": "add_wall", "a": left[1][1], "b": [round(v, 5) for v in e.b],
                             "thick": round(e.thick, 4)})
    rest += [t[2] for o in ends for t in tails.get(o["id"], [])]
    rest += [LineString([s.from_edit(e.a), s.from_edit(e.b)]).buffer(e.thick / 2, cap_style="flat")
             for e in model.of("wall") if e.id not in taken]
    open_, apart = _apart(s, b.outline, shapely.union_all([solid, *rest]))
    dropped = {o["id"] for o in gone}
    gone = [{"op": "delete", "id": i} for i in open_ if i not in dropped] + gone
    new = []
    for a, c in made.walls:  # not where a wall stands already
        line, d = LineString([a, c]), np.subtract(c, a) / math.dist(a, c)
        old = [w for w, v in stay if abs(d @ v) > 0.98 and w.intersects(line)]
        # Hairlines in the shape of an old wall are no wall.
        left = line.difference(shapely.union_all(old).buffer(-0.01, join_style="mitre").buffer(
            0.012, join_style="mitre")) if old else line
        new += [(q.coords[0], q.coords[-1]) for q in getattr(left, "geoms", [left])
                if q.length > 0.08]
    for a, c in sorted(new, key=lambda w: -math.dist(*w)):
        out.built += math.dist(a, c)
        walls.append({"op": "add_wall", "a": at(a), "b": at(c), "thick": round(b.wall, 4)})
    walls += [{"op": "open" if math.dist(a, c) > 0.3 else "add_wall", "a": at(a), "b": at(c),
               "thick": round(thick, 4)} for a, c, thick in apart]
    doors = []
    for g in made.gates:
        if g.open:
            run = LineString([g.a, g.b])
            cut = [run.interpolate(v) for v in (0, run.length)]
            walls.append({"op": "open", "a": at(cut[0].coords[0]), "b": at(cut[1].coords[0]),
                          "thick": round(b.wall, 4)})
            continue
        doors.append({"op": "add_opening", "kind": "door", "at": at(g.middle),
                      "width": round(math.dist(g.a, g.b), 4)})
        doors.append({"op": "swing", "spot": at(g.middle), "of": "door",
                      "swing": _swing(s, g, made.rooms[g.into])})
    glass = []
    old = [next(o for o in s.plan.openings if o.kind == "window" and (
        q := _on(b.outline, o.shape)) is not None and q.equals_exact(w, 1e-6)) for w in b.windows]
    known = [s.element(o.shape, "window") for o in old]
    for n in made.gone:
        if known[n] is not None and not known[n].locked:
            glass.append({"op": "delete", "id": known[n].id})
    for g in made.glass:
        wide, spot = math.dist(g.a, g.b), ((g.a[0] + g.b[0]) / 2, (g.a[1] + g.b[1]) / 2)
        if g.old >= 0:
            e = known[g.old]
            if e is None:
                continue
            if abs(wide - e.long) > 0.004:
                glass.append({"op": "width", "id": e.id, "width": round(wide, 4)})
            if Point(b.windows[g.old].centroid).distance(Point(spot)) > 0.004:
                glass.append({"op": "slide", "id": e.id, "to": at(spot)})
            continue
        wall = _outer(s, b, g)
        wall = joined.get(wall, wall)
        if wall:
            glass.append({"op": "add_opening", "wall": wall, "kind": "window", "at": at(spot),
                          "width": round(wide, 4)})
    lines = _erased(s, b.outline)
    ends += merges
    names = []
    for name, shape in made.rooms.items():
        words = SAY[made.kinds[name]] if name in flat.guessed else flat.names.get(name) or name
        names.append({"op": "label", "text": words.upper() if words == name else words,
                      "at": at(_middle(shape))})
    out.ops = [*gone, *ends, *more, *walls, *doors, *glass,
               *([{"op": "erase", "items": lines}] if lines else []), *names]
    return out


def _apart(s: Sheet, outline: Polygon, solid) -> tuple[list[str], list[tuple]]:
    """Where the flat goes over into other floor without a wall, that line has to stay, also when
    the walls it ran between go. Gives the old open ways there and the new ones in their place."""
    ways = []
    for e in s.model.of("way"):
        shape = Polygon([s.from_edit(p) for p in e.shape.exterior.coords])
        if not e.locked and shape.distance(outline.exterior) < 0.03:
            ways.append((e, shape, shape.intersection(outline).area / max(shape.area, 1e-9)))
    out, used = [], set()
    solid = solid.buffer(0.01, join_style="mitre")
    ccw = outline.exterior.is_ccw
    for p, q in zip(outline.exterior.coords, outline.exterior.coords[1:]):
        side = LineString([p, q])
        if side.length < 0.12:
            continue
        d = np.subtract(q, p) / side.length
        n = np.array([d[1], -d[0]]) * (1 if ccw else -1)  # out of the flat
        shift = n * 0.03
        behind = LineString([p + shift, q + shift])
        left = behind.difference(solid)
        for gap in getattr(left, "geoms", [left]):
            if gap.length < 0.12:  # rooms close over such a crack
                continue
            here = [(w, e) for e, w, _ in ways if w.intersection(gap).length > 0.05]
            clean = [e for e, w, share in ways if share < 0.05 and w.intersection(
                gap).length > 0.9 * gap.length and abs(
                    np.subtract(s.from_edit(e.b), s.from_edit(e.a)) @ d) > 0.9 * e.long]
            thick = clean[0].thick if clean else 0.06
            used |= {e.id for _, e in here} - {e.id for e in clean}  # these may stay
            a, c = np.array(gap.coords[0]) - d * 0.011, np.array(gap.coords[-1]) + d * 0.011
            out.append((a - shift + n * thick / 2, c - shift + n * thick / 2, thick))
    return sorted(used), out


def _straight(s: Sheet, outline: Polygon, taken: set[str]) -> tuple[list[dict], dict[str, str]]:
    """The outer walls were read in pieces, from one inner wall to the next. The new layout has
    its walls elsewhere, so the pieces become one."""
    near = outline.buffer(0.03, join_style="mitre")
    walls = [e for e in s.model.of("wall") if e.id not in taken and not e.locked and Polygon(
        [s.from_edit(p) for p in e.shape.exterior.coords]).intersects(near)]
    ops, joined, seen = [], {}, set()
    others = [e for e in s.model.of("wall", "block") if e.id not in taken]

    def blocked(one, two) -> bool:
        """Something else stands between these two."""
        n = np.array([-one.way[1], one.way[0]])
        t = sorted((float(one.way @ p), k) for k, e in ((0, one), (1, two)) for p in (e.a, e.b))
        low, high = t[1][0], t[2][0]
        if t[0][1] != t[1][1] or high - low < 0.001:
            return False
        c = one.way * (low + high) / 2 + n * float(n @ one.a)
        gap = LineString([c - one.way * (high - low) / 2, c + one.way * (high - low) / 2]).buffer(
            one.thick / 2, cap_style="flat")
        return any(e.shape.intersection(gap).area > 0.003 and (
            e.kind == "block" or abs(e.way @ n) < 0.98) for e in others
            if e is not one and e is not two and e.shape.intersects(gap))

    for first in walls:
        if first.id in seen:
            continue
        d = first.way
        n = np.array([-d[1], d[0]])
        line = [e for e in walls if e.id not in seen and abs(e.way @ n) < 1e-3 and abs(
            n @ (np.array(e.a) - first.a)) < 0.015 and abs(e.thick - first.thick) < 0.03]
        line.sort(key=lambda e: min(d @ e.a, d @ e.b))
        group, end = [], -math.inf
        for e in [*line, None]:
            low, high = sorted((d @ e.a, d @ e.b)) if e else (math.inf, 0)
            if group and (low - end > THICK or blocked(group[-1], e)):
                if first in group and len(group) > 1:
                    ops.append({"op": "merge", "ids": [g.id for g in group]})
                    host = max(group, key=lambda g: g.long).id
                    joined |= {g.id: host for g in group}
                    seen |= {g.id for g in group}
                group = []
            if e:
                group.append(e)
                end = max(high, end) if len(group) > 1 else high
        seen.add(first.id)
    return ops, joined


def _middle(shape: Polygon) -> tuple[float, float]:
    c = shape.centroid
    p = c if shape.buffer(-0.3).contains(c) else shapely.maximum_inscribed_circle(
        shape, tolerance=0.02).centroid
    return p.x, p.y


def _swing(s: Sheet, g, room: Polygon) -> str:
    """Hinge and side in the words of the editor, whose wall may run the other way."""
    a, b = np.array(s.to_edit(g.a)), np.array(s.to_edit(g.b))
    d = b - a
    turned = d[0] < -1e-9 or abs(d[0]) <= 1e-9 and d[1] < 0
    hinge = g.hinge or "a"
    # A new wall runs from its first to its last point, both sorted as the frame counts.
    del turned
    n = np.array([-d[1], d[0]])
    inside = np.array(s.to_edit(room.representative_point().coords[0]))
    c = np.array(s.to_edit(g.middle))
    near = room.exterior.interpolate(room.exterior.project(Point(g.middle))).coords[0]
    side = (np.array(s.to_edit(near)) - c) @ n
    if abs(side) < 1e-6:
        side = (inside - c) @ n
    return hinge + ("+" if side > 0 else "-")


def _outer(s: Sheet, b: Brief, g) -> str:
    """The wall behind the outline that a new window stands in."""
    c = np.array([(g.a[0] + g.b[0]) / 2, (g.a[1] + g.b[1]) / 2])
    d = np.subtract(g.b, g.a) / math.dist(g.a, g.b)
    n = np.array([-d[1], d[0]])
    if b.outline.buffer(-0.001).contains(Point(c + n * 0.05)):
        n = -n
    spot = Point(s.to_edit(c + n * 0.05))
    way = s.way_to_edit(d)
    best = [e for e in s.model.of("wall") if e.shape.distance(spot) < 0.03
            and abs(e.way @ way) > 0.99]
    return max(best, key=lambda e: e.long).id if best else ""


def _erased(s: Sheet, outline: Polygon) -> list[int]:
    """Furniture, names and sizes inside the flat: they belong to the old rooms."""
    near = outline.buffer(0.04, join_style="mitre")
    shapely.prepare(near)
    out = []
    for i in s.items:
        if i.layer in (WALL, DOOR, WINDOW) or i.outline and i.kind != "text":
            continue
        if i.kind == "text":
            points = [i.text_center()]
        else:
            points = i.outline_points()
        p = np.array([s.at(q) for q in points])
        if len(p) and shapely.contains_xy(near, p).all():
            out.append(i.id)
    return out


def stale(s: Sheet, outline: Polygon) -> int:
    """Sizes outside the flat that may still tell of its old walls."""
    frame = box(*outline.bounds).buffer(3)
    return sum(i.kind == "text" and i.layer == DIMS and frame.contains(Point(s.at(i.text_center())))
               and not outline.contains(Point(s.at(i.text_center()))) for i in s.items)


def model_of(s: Sheet) -> Model:
    if s.model is None:
        raise DrawingError("No walls were found on this plan.")
    return s.model
