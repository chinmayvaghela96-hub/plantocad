"""The cheapest materials for a floor that still do what was asked of them.

Every material the rate book prices is put into the same estimate, so a difference is that of the
whole floor and never of a catalogue price. The parts of a floor do not touch each other's amounts:
the cheapest mix is the cheapest of each part, which the tests compare with every mix there is.

Heat through a wall: thermal conductivity and density by table 7 of Eco-Niwas Samhita 2018 (k of
bricks by density), U by its annexure 5, for the same wall of 230 mm with plaster on both sides.
"""

from dataclasses import dataclass, replace

from ..energy.envelope import u_value
from ..model import DrawingError
from .book import Book
from .estimate import CHOICES, Choice, Estimate, of_floor

# W/(m K) and kg per cubic metre
STUFF = {"clay": (0.980, 1920), "modular": (0.980, 1920), "flyash": (0.856, 1650),
         "block": (1.411, 2349), "aac": (0.184, 642)}
PLASTER = (0.721, 1762)
THICK, IN, OUT = 0.23, 0.015, 0.020  # metres
LIGHT = {"aac"}  # walls that only fill a frame of columns, unless an engineer proves more
TITLES = {"brick": "Walls", "plaster": "Plaster", "floor": "Floor", "paint": "Paint inside"}
# What else changes with the material. A price alone says half.
KNOW = {
    ("brick", "modular"): "Walls of 200 and 100 mm instead of 230 and 115 mm: the rooms "
                          "grow. Priced here for the walls as drawn.",
    ("brick", "block"): "Heavy. Thin walls are 100 mm.",
    ("brick", "aac"): "Light walls: less steel in the frame, which is not counted here.",
    ("plaster", "ready"): "Less sand and waste on the site, and the same mix every time.",
    ("floor", "terrazzo"): "Has to be polished on the site.",
    ("floor", "kota"): "Needs polish again after years.",
    ("paint", "distemper"): "Can be washed, but wears sooner than emulsion.",
    ("paint", "dry"): "Cannot be washed.",
    ("paint", "lime"): "Cannot be washed and has to be renewed often.",
}


@dataclass
class Option:
    group: str
    name: str
    text: str
    more: float  # rupees with tax, against the present choice
    allowed: bool
    why: str = ""  # why it is not allowed
    know: str = ""
    u: float | None = None
    weight: float | None = None  # kg per square metre of a wall of 230 mm


@dataclass
class Found:
    now: Estimate
    best: Estimate
    was: Choice
    choice: Choice  # of the best
    options: list[Option]
    changed: list[str]

    @property
    def saved(self) -> float:
        return round(self.now.total - self.best.total, 2)


def wall(name: str) -> tuple[float, float]:
    """U in W/(sq m K) and the weight of a square metre."""
    k, dense = STUFF[name]
    return (u_value(((IN, PLASTER[0]), (THICK, k), (OUT, PLASTER[0]))),
            dense * THICK + PLASTER[1] * (IN + OUT))


def find(made: dict, book: Book, choice: Choice, gst: float, ground: bool = True,
         free: tuple[str, ...] = ("brick", "plaster"), frame: bool = False,
         cool: bool = True) -> Found:
    """``free``: what may change. ``frame``: columns carry the building. ``cool``: no wall that
    lets in more heat than the present one."""
    if unknown := set(free) - set(CHOICES):
        raise DrawingError(f"There is nothing called “{sorted(unknown)[0]}” to choose.")
    now, options, best = of_floor(made, book, choice, gst, ground), [], choice
    limit = wall(choice.brick)[0]
    for group, known in CHOICES.items():
        rows = []
        for name, text in known.items():
            there = name == getattr(choice, group)
            cost = now if there else of_floor(made, book, replace(choice, **{group: name}), gst,
                                              ground)
            u, weight = wall(name) if group == "brick" else (None, None)
            why = ""
            if group == "brick" and not there:
                if name in LIGHT and not frame:
                    why = "Only where columns carry the building."
                elif cool and u > limit + 1e-9:
                    why = "Lets in more heat than the present wall."
            rows.append(Option(group, name, text, round(cost.total - now.total, 2), not why, why,
                               KNOW.get((group, name), ""), u, weight))
        rows.sort(key=lambda o: (o.more, o.name != getattr(choice, group)))
        options += rows
        if group in free:
            best = replace(best, **{group: next(o.name for o in rows if o.allowed)})
    changed = [g for g in CHOICES if getattr(best, g) != getattr(choice, g)]
    return Found(now, of_floor(made, book, best, gst, ground) if changed else now, choice, best,
                 options, changed)


def outline(found: Found) -> dict:
    """For the page."""
    here = {o.group: [] for o in found.options}
    for o in found.options:
        here[o.group].append({
            "name": o.name, "text": o.text, "more": o.more, "allowed": o.allowed, "why": o.why,
            "know": o.know, "u": None if o.u is None else round(o.u, 2),
            "weight": None if o.weight is None else round(o.weight)})
    return {"now": found.now.total, "best": found.best.total, "saved": found.saved,
            "choice": {g: getattr(found.choice, g) for g in CHOICES}, "changed": found.changed,
            "groups": [{"id": g, "title": TITLES[g], "options": rows} for g, rows in here.items()],
            "notes": NOTES + found.now.notes[:1]}


NOTES = ["Each difference is that of the whole floor with tax, by the rates in use here.",
         "U and weight are for a wall of 230 mm with plaster on both sides, by the figures of "
         "Eco-Niwas Samhita.",
         "A structural engineer has to agree before the material of a wall is changed."]
