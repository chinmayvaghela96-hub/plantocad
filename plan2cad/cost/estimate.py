"""From measured quantities to money: which items of the rate book a piece of work needs.

One measured row can need several items: a wall above the plinth is the item for brick work and
the extra for its height. The amounts are those of ``boq``; here nothing is measured again.
"""

import datetime as dt
import math
from collections.abc import Iterable
from dataclasses import dataclass, field

from ..model import DrawingError
from .book import Book, Rate

FRAME = 0.100 * 0.0625  # square metres, the usual section of a door frame
SKIRTING = 0.10  # metres high
GST = 18.0  # per cent on works contracts; the office can set another

CHOICES: dict[str, dict[str, str]] = {
    "brick": {"clay": "Clay bricks", "modular": "Modular clay bricks", "flyash": "Fly ash bricks",
              "block": "Solid concrete blocks", "aac": "Aerated concrete blocks"},
    "floor": {"vitrified": "Vitrified tiles 600 x 600", "large": "Vitrified tiles 900 x 900",
              "ceramic": "Ceramic tiles", "kota": "Polished Kota stone",
              "terrazzo": "Terrazzo tiles, polished"},
    "paint": {"emulsion": "Plastic emulsion", "distemper": "Washable distemper",
              "dry": "Dry distemper", "lime": "Lime wash"},
    "plaster": {"site": "Mixed on the site", "ready": "Ready-mixed"},
}
WALL = {"clay": ("06002BA", "06006B"), "modular": ("06002AA", "06006A"),
        "flyash": ("06002CA", "06006C"), "block": ("07012A", "07013"), "aac": ("06014",)}
# By the face. Aerated blocks are paid by volume in every thickness.
THIN = {"clay": ("06008B2A", "06010B"), "modular": ("06008B1A", "06010A"),
        "flyash": ("06008B3A", "06010C"), "block": ("07014A",), "aac": ("06014",)}
# On walls, and what a ceiling takes on top of it.
PAINT = {"emulsion": ("18031", "18033"), "distemper": ("18022", "18025"),
         "dry": ("18016", "18019"), "lime": ("18001", "18004")}
PLASTER = {"site": ("17002C", "17001C"), "ready": ("17019", "17020")}  # walls, ceiling
FLOOR = {"vitrified": "14008CA", "large": "14008DA", "ceramic": "14008BA", "kota": "14012AA",
         "terrazzo": "14004CA"}
EDGE = {"vitrified": "14009CA", "large": "14009CA", "ceramic": "14009BA", "kota": "14013A",
        "terrazzo": "14005CA"}


@dataclass(frozen=True)
class Choice:
    brick: str = "clay"
    floor: str = "vitrified"
    paint: str = "emulsion"
    plaster: str = "site"

    def __post_init__(self):
        for name, known in CHOICES.items():
            if getattr(self, name) not in known:
                raise DrawingError(f"There is no choice “{getattr(self, name)}” for {name}.")


@dataclass
class Line:
    part: str
    text: str
    unit: str
    amount: float
    rates: list[Rate] = field(default_factory=list)  # together they make the price of a unit
    how: str = ""

    @property
    def rate(self) -> float | None:
        return round(sum(r.rate for r in self.rates), 2) if self.rates else None

    @property
    def cost(self) -> float | None:
        return None if self.rate is None else round(self.amount * self.rate, 2)


@dataclass
class Estimate:
    lines: list[Line]
    book: Book
    gst: float
    floor_area: float
    not_in: str
    notes: list[str] = field(default_factory=list)

    @property
    def net(self) -> float:
        return round(sum(x.cost or 0 for x in self.lines), 2)

    @property
    def total(self) -> float:
        return round(self.net * (1 + self.gst / 100), 2)

    @property
    def without(self) -> list[str]:
        return [x.text for x in self.lines if x.rate is None]

    def parts(self) -> list[tuple[str, float]]:
        out: dict[str, float] = {}
        for x in self.lines:
            out[x.part] = out.get(x.part, 0) + (x.cost or 0)
        return list(out.items())

    def outline(self) -> dict:
        """For the page."""
        return {"net": self.net, "floor_area": self.floor_area, "gst": self.gst,
                "total": self.total,
                "each": self.net / self.floor_area if self.floor_area else None,
                "book": self.book.name, "tax": self.book.tax, "publisher": self.book.publisher,
                "not_in": self.not_in, "notes": self.notes, "without": self.without,
                "parts": self.parts(),
                "lines": [{"part": x.part, "text": x.text, "unit": x.unit,
                           "amount": x.amount, "rate": x.rate, "cost": x.cost,
                           "how": x.how, "items": [{"code": r.code, "text": r.text, "rate": r.rate,
                                                    "source": r.source, "own": r.own}
                                                   for r in x.rates]} for x in self.lines]}


def of_floor(made: dict, book: Book, choice: Choice | None = None, gst: float = GST,
             ground: bool = True, today: dt.date | None = None) -> Estimate:
    """``made``: the amounts of one floor, as ``boq.of_plan`` gives them."""
    if not (math.isfinite(gst) and 0 <= gst <= 50):
        raise DrawingError("The tax has to be between 0 and 50 per cent.")
    choice = choice or Choice()
    had = {r.text: r for _, rows in made["parts"] for r in rows}
    split, out = made["walls"], []

    def add(part: str, text: str, unit: str, amount: float, codes: Iterable[str], how="") -> None:
        if amount > 1e-9:
            out.append(Line(part, text, unit, round(amount, 4), [book.get(c) for c in codes], how))

    masonry, blocks = CHOICES["brick"][choice.brick].lower(), choice.brick in ("block", "aac")
    add("Walls", f"{'Block' if blocks else 'Brick'} work in walls, {masonry}", "cu m",
        split["thick_m3"], WALL[choice.brick],
        had["Brick or block work in walls"].how)
    thin = f"{'Thin' if blocks else 'Half-brick'} walls, {masonry}"
    if choice.brick == "aac":
        add("Walls", thin, "cu m", split["thin_m3"], THIN["aac"],
            "Walls thinner than 150 mm, openings off")
    else:
        add("Walls", thin, "sq m", split["thin_m2"], THIN[choice.brick],
            "Walls thinner than 150 mm, one face, openings off" + (
                ". The blocks of the book are 100 mm thick" if choice.brick == "block" else ""))
    inside, ceiling = had["Inside plaster on walls"], had["Ceiling plaster"]
    add("Plaster", "Inside plaster 15 mm on walls", "sq m", inside.amount,
        [PLASTER[choice.plaster][0]], inside.how)
    add("Plaster", "Ceiling plaster 10 mm", "sq m", ceiling.amount,
        [PLASTER[choice.plaster][1], "17006"], ceiling.how)
    outside = had["Outside plaster"]
    add("Plaster", "Outside plaster 20 mm, sand faced", "sq m", outside.amount, ["17009"],
        outside.how)
    paint = CHOICES["paint"][choice.paint].lower()
    first, extra = PAINT[choice.paint]
    add("Paint", f"Inside paint on walls, {paint}, two coats", "sq m", inside.amount, [first])
    add("Paint", f"Paint on ceilings, {paint}, two coats", "sq m", ceiling.amount, [first, extra])
    add("Paint", "Outside weatherproof paint, two coats", "sq m", outside.amount, ["19031"])
    name = CHOICES["floor"][choice.floor]
    floor, skirt = had["Flooring"], had["Skirting"]
    add("Floor", f"Floor: {name}", "sq m", floor.amount, [FLOOR[choice.floor]], floor.how)
    add("Floor", f"Skirting {SKIRTING * 1000:.0f} mm high: {name}", "sq m",
        skirt.amount * SKIRTING, [EDGE[choice.floor]], f"{skirt.amount:.2f} m long")
    fill = next((r for t, r in had.items() if t.startswith("Filling under")), None)
    if ground and fill:
        add("Floor", "Murrum filling under the floor", "cu m", fill.amount, ["04008A"], fill.how)
    for o in made["openings"]:
        wide, high, count = o["width"] / 1000, o["height"] / 1000, o["count"]
        size = f"{o['tag']}: {o['width']:.0f} x {o['height']:.0f} mm"
        if o["kind"] == "door":
            add("Doors and windows", f"Door shutter {size}, {count} nos", "sq m",
                count * wide * high, ["10011"], "Flush shutter 35 mm")
            add("Doors and windows", f"Door frame {size}, {count} nos", "cu m",
                count * (2 * high + wide) * FRAME, ["10001A"], "Teak, 100 x 62.5 mm")
            add("Doors and windows", f"Paint on door {size}, {count} nos", "sq m",
                2 * count * wide * high, ["19014"], "Both faces, two coats")
        else:
            add("Doors and windows", f"{o['kind'].title()} {size}, {count} nos", "sq m",
                count * wide * high, ["11026"], "Aluminium, sliding, tinted glass")
    notes = [f"Rates: {book.name}, {book.publisher}, {book.tax}."]
    doubts = {r.code: r.doubt for x in out for r in x.rates if r.doubt and not r.own}
    notes += [f"Item {c}: {t}." for c, t in doubts.items()]
    if book.age(today) >= 1:
        notes.append(f"The rate book is of {book.year}. Prices of today can be higher: put in your "
                     "own rates where you know them.")
    if any(r.own for x in out for r in x.rates):
        notes.append("Own rates stand over those of the book.")
    return Estimate(out, book, gst, dict(made["areas"]).get("Built-up area", 0.0),
                    made["not_in"], notes)
