"""Green within a walk: who has a park near, how much there is for each person, and where new ones
would help most people.

Streets, parks and houses come from the free map. People are spread over the houses by their floor
area. New places are chosen so that as many people as possible come within the walk (the maximal
covering problem), exactly where the search ends in time and by the best next place otherwise.
"""

import math
import time
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import Point, Polygon, box

from ..model import DrawingError
from . import analysis, around, landuse, walk
from .analysis import MAPS
from .drawing import Drawing

HOMES = ("residential", "mixed", "")  # most houses on the map have no use written
ROOM = 30.0  # sq m of floor for one person, walls and stairs too: an assumption
FLOORS = 2.0  # where the map does not say
LEAST, NARROW = 450.0, 7.5  # NBC in URDPFI 8.4.5.2: the smallest recreation space, its width
EACH = (10.0, 12.0)  # sq m of open space a person, URDPFI 8.4.5
BUILT = 3.0  # of it inside the built area, NBC in URDPFI 8.4.5
MOST = 60  # places that are compared
PICKS = 5
TONES = ("#1f8a4c", "#8dbb3c", "#e8a13a", "#c8584a")


@dataclass(frozen=True)
class Wish:
    reach: float = 600.0
    within: float = 500.0  # a walk to a park
    new: int = 3
    people: float = 0.0  # in the area; 0: from the houses
    room: float = ROOM
    spots: tuple[tuple[float, float], ...] = ()  # land that the user names


@dataclass
class Park:
    shape: object
    name: str
    area: float


@dataclass
class Spot:
    shape: Polygon
    why: str  # where it comes from
    gain: float = 0.0  # people who would come within the walk, if it were the only one
    far: np.ndarray | None = None


@dataclass
class Green:
    frame: Polygon
    houses: list[around.Building]
    people: np.ndarray
    parks: list[Park]
    far: np.ndarray  # metres from each house to the nearest park
    spots: list[Spot]
    chosen: list[int]
    exact: bool
    wish: Wish
    place: around.Place
    guessed: dict = field(default_factory=dict)

    @property
    def area(self) -> float:
        return sum(p.area for p in self.parks)

    def reached(self, within: float, extra: int = 0) -> float:
        """People within this walk, with the first new places."""
        far = self.far
        for n in self.chosen[:extra]:
            far = np.minimum(far, self.spots[n].far)
        return float(self.people[far <= within].sum())


def cover(gains: np.ndarray, people: np.ndarray, count: int, wait: float = 3.0
          ) -> tuple[list[int], bool]:
    """The places that together bring most people within the walk. ``gains``: place by house, true
    where the house would come within it. True when nothing better is possible."""
    gains = gains & (people > 0)
    alone = gains @ people
    order = [int(n) for n in np.argsort(-alone, kind="stable") if alone[n] > 0]
    count = min(count, len(order))
    if not count:
        return [], True
    best, left = [], np.ones(len(people), bool)
    for _ in range(count):  # the best next one
        more = (gains & left) @ people
        n = int(np.argmax(more))
        if more[n] <= 0:
            break
        best.append(n)
        left &= ~gains[n]
    top = float(people[~left].sum())
    end, exact = time.monotonic() + wait, True

    def search(start: int, picked: list[int], open_: np.ndarray, had: float) -> None:
        nonlocal best, top, exact
        if had > top + 1e-9:
            best, top = picked[:], had
        need = count - len(picked)
        if not need or not exact:
            return
        if time.monotonic() > end:
            exact = False
            return
        rest = order[start:]
        more = (gains[rest] & open_) @ people if rest else np.zeros(0)
        # No set of ``need`` places can bring more than the sum of their single gains.
        if len(more) == 0 or had + np.sort(more)[-need:].sum() <= top + 1e-9:
            return
        for k in range(len(rest)):
            if had + np.sort(more[k:])[-need:].sum() <= top + 1e-9:
                return
            if more[k] > 0:
                n = rest[k]
                search(start + k + 1, [*picked, n], open_ & ~gains[n], had + float(more[k]))

    search(0, [], np.ones(len(people), bool), 0.0)
    # The one that helps most comes first.
    out, left = [], np.ones(len(people), bool)
    while best:
        n = max(best, key=lambda m: (float((gains[m] & left) @ people), -m))
        out.append(n)
        best.remove(n)
        left &= ~gains[n]
    return out, exact


def _parks(place: around.Place, frame) -> list[Park]:
    found = [(n, s) for k, n, s in place.spots if k == "Park or garden"]
    out = []
    for name, shape in sorted(found, key=lambda v: -v[1].area):
        if any(p.shape.intersection(shape).area > 0.5 * shape.area > 0 for p in out):
            continue  # a garden in a park
        if shape.geom_type == "Point" and any(p.shape.distance(shape) < 5 for p in out):
            continue
        if shape.distance(frame) < 1000:
            out.append(Park(shape, name, shape.intersection(frame).area))
    return out


def _worked(place: around.Place, key: tuple, make):
    """What stays the same when only a wish changes is worked out once for a place."""
    kept = place.__dict__.setdefault("_worked", {})
    if key not in kept:
        if len(kept) > 200:
            kept.clear()
        kept[key] = make()
    return kept[key]


def _spots(place: around.Place, wish: Wish, frame, parks: list[Park]) -> list[Spot]:
    """Open land that could become a park: what the map calls vacant, and the land it says nothing
    about. Pieces that are too small or too narrow for the code are left out."""
    ground = _worked(place, ("ground", wish.reach), lambda: landuse.around_place(
        place, landuse.Wish(reach=wish.reach)))
    here = shapely.union_all([p.shape for p in parks])
    out = []
    for x, y in wish.spots:
        at = Point(x, y)
        piece = next((p.shape for p in ground.pieces if p.use not in ("transport", "water")
                      and p.shape.contains(at)), None)
        if piece is None:
            raise DrawingError("One of your places lies on a road, in water or outside the map.")
        out.append(Spot(piece, "yours"))
    if out:
        return out
    for p in ground.pieces:
        if p.use not in ("vacant", ""):
            continue
        core = p.shape.buffer(-NARROW / 2).buffer(NARROW / 2).difference(here)
        for part in shapely.get_parts(core):
            if part.geom_type == "Polygon" and part.area >= LEAST:
                out.append(Spot(part, "vacant on the map" if p.use == "vacant"
                                else "nothing on the map"))
    return sorted(out, key=lambda s: (s.why != "vacant on the map", -s.shape.area))[:4 * MOST]


def solve(place: around.Place, wish: Wish) -> Green:
    if not 0 <= wish.new <= PICKS:
        raise DrawingError(f"Ask for 0 to {PICKS} new places.")
    reach = min(wish.reach, place.reach)
    frame = box(-reach, -reach, reach, reach)
    net = _worked(place, ("net",), lambda: walk.Net(place))
    inside = [b for b in place.buildings if frame.contains(b.shape.centroid)]
    uses = landuse._use_of_houses(inside, place.land, place.trade) if inside else []
    pairs = [(b, u) for b, u in zip(inside, uses) if u in HOMES and b.shape.area > 15]
    if not pairs:
        raise DrawingError("The map shows no houses here. Pick a place with houses.")
    houses = [b for b, _ in pairs]
    floor = np.array([b.shape.area * max(1, round(b.high / around.FLOOR) if b.known else FLOORS)
                      for b in houses])
    people = floor / wish.room
    if wish.people:
        people = floor / floor.sum() * wish.people
    # Where each house stands on the streets.
    doors = []
    for b in houses:
        n = int(net.tree.nearest(b.shape))
        edge = net.lines[n]
        s = edge.project(b.shape.centroid)  # the door is in the middle of the front
        doors.append((n, s, edge.interpolate(s).distance(b.shape)))

    def far(shape) -> np.ndarray:
        return _worked(place, ("far", reach, shape.wkb), lambda: walked(shape))

    def walked(shape) -> np.ndarray:
        try:
            made = walk.walks(net, shape)
        except DrawingError:  # no street near
            return np.full(len(doors), math.inf)
        return np.array([made.along(n, s)[0] + beside for n, s, beside in doors])

    parks = _parks(place, frame)
    now = np.full(len(houses), math.inf)
    for p in parks:
        now = np.minimum(now, far(p.shape))
    spots = _spots(place, wish, frame, parks) if wish.new else []
    if len(spots) > MOST and not wish.spots:
        # First a straight look: how many people without a park live round it.
        at = shapely.points([b.shape.centroid.coords[0] for b in houses])
        need = people * (now > wish.within)
        near = [float(need[shapely.distance(at, s.shape) <= wish.within].sum()) for s in spots]
        spots = [spots[n] for n in np.argsort(-np.array(near), kind="stable")[:MOST]]
    for s in spots:
        s.far = far(s.shape)
        s.gain = float(people[(s.far <= wish.within) & (now > wish.within)].sum())
    chosen, exact = [], True
    if spots:
        without = now > wish.within
        gains = np.array([(s.far <= wish.within) & without for s in spots])
        chosen, exact = cover(gains, people, wish.new)
    unknown = sum(1 for _, u in pairs if not u) / len(pairs)
    return Green(frame, houses, people, parks, now, spots, chosen, exact, wish, place, {
        "use": unknown, "floors": sum(not b.known for b in houses) / len(houses)})


def _band(far: float) -> int:
    return sum(far > top for top in walk.NEAR)


def draw(g: Green) -> Drawing:
    d = Drawing(g.frame.bounds, "Green within a walk", colors={
        "HOUSES 300": 3, "HOUSES 500": 62, "HOUSES 800": 30, "HOUSES FAR": 1, "PARKS": 94,
        "NEW": 5, "ROADS": 9, "WATER": 5, "GREEN": 3, "BUILDINGS": 8, "RAILWAY": 7})
    analysis._map(d, g.place, g.frame)
    names = [f"HOUSES {top:.0f}" for top in walk.NEAR] + ["HOUSES FAR"]
    for b, far in zip(g.houses, g.far):
        n = _band(far)
        d.area(b.shape.intersection(g.frame), names[n], TONES[n], "#ffffff", 0.08)
    room = analysis._Room(d)
    for k, n in enumerate(g.chosen, 1):
        s = g.spots[n]
        d.area(s.shape, "NEW", "#8fc1e8", "#1d5f9c", 0.5)
        at = s.shape.representative_point()
        d.area(at.buffer(d.mm(2.6)), "NEW", "#1d5f9c", "#ffffff", 0.2)
        room.put((at.x, at.y), str(k), "NEW", 3.0, color="#ffffff", bold=True, keep=True)
    for p in g.parks:
        d.area(p.shape.intersection(g.frame), "PARKS", "#3f9b57", "#22613a", 0.35)
        at = p.shape.centroid
        if g.frame.contains(at):
            if p.shape.area == 0:
                d.area(at.buffer(d.mm(1.2)), "PARKS", "#3f9b57", "#22613a", 0.35)
            room.put((at.x, at.y), p.name or "Park", "PARKS", 1.9, color="#16432a", bold=True)
    analysis._streets(room, g.place, g.frame)
    analysis._north(d)

    people, walk_ = float(g.people.sum()), g.wish.within
    each = g.area / people
    share = g.reached(walk_) / people
    d.check(share >= 0.999 or None, f"{100 * share:.0f}% of the people have a park within "
            f"{walk_:.0f} m on foot", "The national guidelines want daily places within 300 to "
            "800 m")
    d.check(each >= BUILT, f"{each:.1f} sq m of park for each person",
            f"At least {BUILT:.0f} inside the built area (NBC), and {EACH[0]:.0f} to {EACH[1]:.0f} "
            "with all open land (URDPFI 8.4.5)")
    if g.chosen:
        after = g.reached(walk_, len(g.chosen)) / people
        d.check(None, f"{len(g.chosen)} new place{'s' if len(g.chosen) > 1 else ''} would bring "
                f"it to {100 * after:.0f}%", "Look who owns the land. The map may not show a "
                "building or a plan for it")
    elif g.wish.new:
        d.check(None, "No open land on the map would bring more people near a park",
                "Click land on the map that you have in mind")
    if not g.parks:
        d.check(None, "The map shows no park here", "It may miss small ones")
    d.table("People within a walk of a park", ["Walk, m", "Today, %", "With the new places, %"], [
        [f"{top:.0f}", round(100 * g.reached(top) / people),
         round(100 * g.reached(top, len(g.chosen)) / people)] for top in walk.NEAR])
    rows, had = [], g.reached(walk_)
    for k, n in enumerate(g.chosen, 1):
        now = g.reached(walk_, k)
        rows.append([k, round(g.spots[n].shape.area), round(now - had), round(100 * now / people),
                     g.spots[n].why])
        had = now
    if rows:
        d.table("New places, the best first", ["No.", "Sq m", "People more", "Then, %",
                                               "Land"], rows)
    want = people * BUILT - g.area
    d.table("The area", None, [
        ["People, estimated" if not g.wish.people else "People, as typed", round(people)],
        ["Houses", len(g.houses)], ["Parks on the map", len(g.parks)],
        ["Park area inside the sheet, sq m", round(g.area)],
        [f"Park area for {BUILT:.0f} sq m a person, sq m", round(people * BUILT)],
        ["Missing for it, sq m", max(0, round(want))]])
    d.table("Colours of the houses", None, [
        ["Green", "a park within 300 m on foot"], ["Light green", "300 to 500 m"],
        ["Orange", "500 to 800 m"], ["Red", "further, or no way to one"]])
    d.notes += [MAPS, "People are spread over the houses by floor area, " + (
        "as many as typed." if g.wish.people else f"{g.wish.room:g} sq m for each, an assumption. "
        "Type the real number if you have it."),
                f"{100 * g.guessed['use']:.0f}% of the houses have no use on the map and count as "
                f"homes; {100 * g.guessed['floors']:.0f}% have no height and count with "
                f"{FLOORS:.0f} floors.",
                "Walks follow the streets. The gate of a park is taken on the side nearest to a "
                "street.",
                ("The new places are the best set of all that were compared: "
                 if g.exact else "The new places are a good set, not surely the best one: ")
                + f"{len(g.spots)} pieces of open land of {LEAST:.0f} sq m and more, at least "
                f"{NARROW:g} m wide (NBC)."]
    x = [round(v) for n in g.chosen for v in g.spots[n].shape.representative_point().coords[0]]
    d.more |= {"new": x, "facts": {
        "green.each": round(each, 2), "green.reach": round(100 * share)}}
    return d


