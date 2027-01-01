"""What a change does to the whole project, worked out before it is made.

Both plans, the one of now and the one with the change, are measured with the same functions that
make the drawings and lists. So nothing here is an estimate: a figure that cannot be worked out is
left out and the reason is given. Costs come from the rate book that the user has chosen, or only
from the rates typed for this plan.
"""

import json
import math
from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import Point

from .. import boq
from ..cost import api as money
from ..cost.estimate import Estimate
from ..model import DIMS, DrawingError, Item, Items
from ..site import permit, rules
from ..site.findings import Sheet
from .change import Result
from .elements import Model

NAMES = {"plaster_in": "Inside plaster", "plaster_out": "Outside plaster",
         "paint_in": "Inside paint", "paint_out": "Outside paint", "walls": "Brick or block work",
         "floor": "Flooring", "skirting": "Skirting", "doors": "Doors", "windows": "Windows"}
ROWS = {"Inside plaster on walls": "plaster_in", "Outside plaster": "plaster_out",
        "Inside paint on walls and ceiling": "paint_in", "Outside paint": "paint_out",
        "Brick or block work in walls": "walls", "Flooring": "floor", "Skirting": "skirting"}
UNITS = {"walls": "cu m", "skirting": "m", "doors": "nos", "windows": "nos"}
WET = ("toilet", "kitchen")


@dataclass(frozen=True)
class Site:
    """What the user has told about the project. Without a plot there is no FSI."""

    place: str = ""
    zone: str = ""
    use: str = rules.HOUSE
    road: float = 9.0
    plot: float = 0.0  # square metres
    floors: int = 1  # floors like this one
    others: float = 0.0  # counted area of all other floors together
    tall: float = 3.0
    rates: tuple = ()  # (what, rate) as typed
    price: str = ""  # materials, rate book, tax and heights, as JSON. Without it no cost

    @classmethod
    def read(cls, text: str) -> "Site":
        try:
            data = json.loads(text or "{}")
            place, use = str(data.get("place") or ""), str(data.get("use") or rules.HOUSE)
            if place and (place not in rules.PLACES or place == "own") or use not in rules.USES:
                raise ValueError("place")
            number = {n: float(data.get(n) or low) for n, low in (
                ("road", 9), ("plot", 0), ("floors", 1), ("others", 0), ("tall", 3))}
            rates = tuple(sorted((k, float(v)) for k, v in (data.get("rates") or {}).items()
                                 if k in NAMES and v not in ("", None)))
            price = data.get("cost")
            if price is not None and not isinstance(price, dict):
                raise ValueError("cost")
            if not all(math.isfinite(v) and 0 <= v < 1e8 for v in (
                    *number.values(), *(v for _, v in rates))) or not (
                    1 <= number["floors"] <= 60 and 2 <= number["tall"] <= 8):
                raise ValueError("number")
        except (ValueError, TypeError, AttributeError) as exc:
            raise DrawingError("The figures of the project are not valid.") from exc
        return cls(place, str(data.get("zone") or "")[:40], use, number["road"], number["plot"],
                   int(number["floors"]), number["others"], number["tall"], rates,
                   "" if price is None or rates else json.dumps(price, sort_keys=True))


@dataclass
class State:
    """One version of the plan with all that is measured on it."""

    sheet: Sheet
    model: Model
    amounts: dict[str, float] = field(default_factory=dict)
    areas: dict[str, float] = field(default_factory=dict)
    openings: dict[str, int] = field(default_factory=dict)
    price: Estimate | None = None
    missing: list[str] = field(default_factory=list)


def measure(sheet: Sheet, items: Items, box, site: Site) -> State:
    """``items``: the lines with their model, as the sheet was made from."""
    model = items.model
    out = State(sheet, model)
    plan = sheet.plan
    if plan is None or not plan.rooms:
        out.missing.append("Areas and quantities: no closed rooms were found")
        return out
    out.areas = {"built": permit.built(plan), "counted": permit.counted(plan),
                 "carpet": permit.carpet(plan), "ground": permit.outline(plan).area}
    try:
        made = boq.of_plan(items, 1000 / model.per, box, site.tall)
    except DrawingError as exc:
        out.missing.append(f"Quantities: {exc}")
        return out
    for title, rows in made["parts"]:
        for r in rows:
            if r.text in ROWS:
                out.amounts[ROWS[r.text]] = r.amount
            elif title in ("Doors", "Windows", "Ventilators"):
                kind = "doors" if title == "Doors" else "windows"
                out.amounts[kind] = out.amounts.get(kind, 0) + r.amount
                out.openings[r.text] = out.openings.get(r.text, 0) + int(r.amount)
    if site.price:
        try:
            out.price = price(items, box, site, made)
        except DrawingError as exc:
            out.missing.append(f"Cost: {exc}")
    return out


def price(items: Items, box, site: Site, made: dict | None = None) -> Estimate:
    """The same estimate as in the panel of costs: same heights, same rates. ``made``: the amounts
    for the usual heights, if they are known."""
    wish = json.loads(site.price)
    try:
        high, plinth = float(wish.get("height", site.tall)), float(wish.get("plinth", 0.45))
    except (TypeError, ValueError) as exc:
        raise DrawingError("the heights are no numbers") from exc
    if not (2.2 <= high <= 10 and 0 <= plinth <= 3):
        raise DrawingError("the height of the walls has to be between 2.2 and 10 m, that of the "
                           "plinth between 0 and 3 m")
    if made is None or (high, plinth) != (site.tall, 0.45):
        made = boq.of_plan(items, 1000 / items.model.per, box, high, plinth)
    return money.price(made, wish)


# --------------------------------------------------------------------------- #
# Before and after
# --------------------------------------------------------------------------- #


def compare(was: State, now: State, done: Result, step: dict, drawn: list[Item], gone: list[Item],
            site: Site) -> dict:
    """Everything that differs. ``drawn``, ``gone``: the lines that come and go."""
    changed = [now.model.elements[e["id"]] for e in step["set"]
               if e["id"] in now.model.elements]
    lost = [was.model.elements[i] for i in step["gone"] if i in was.model.elements]
    rooms = _rooms(was, now)
    new, solved, stays = _findings(was.sheet, now.sheet)
    out = {
        "ok": done.ok, "problems": [p.to_dict() for p in {
            p.text: p for p in reversed(done.problems)}.values()][::-1],
        "elements": _elements(was.model, changed, lost),
        "rooms": rooms, "areas": _areas(was, now),
        "amounts": _amounts(was, now, site), "openings": _openings(was, now),
        "new": new, "solved": solved, "stays": stays,
        "drawings": _drawings(was, now, changed, lost, rooms, drawn, gone),
        "missing": list(dict.fromkeys(was.missing + now.missing)),
    }
    out["cost"] = _cost(out["amounts"], site, was.price, now.price)
    out["site"], more = _site(was, now, site)
    out["missing"] += more
    return out


def _elements(old: Model, changed, lost) -> list[dict]:
    words = {"wall": "Walls", "door": "Doors", "window": "Windows", "block": "Solid parts"}
    out = []
    for kind, name in words.items():
        fresh = sum(e.kind == kind and e.id not in old.elements for e in changed)
        other = sum(e.kind == kind and e.id in old.elements for e in changed)
        gone = sum(e.kind == kind for e in lost)
        if fresh or other or gone:
            out.append({"what": name, "new": fresh, "changed": other, "gone": gone})
    return out


def _rooms(was: State, now: State) -> list[dict]:
    """Every room whose floor or openings change. Rooms are paired by the place they take."""
    if was.sheet.plan is None or now.sheet.plan is None:
        return []
    old, new = was.sheet.plan.rooms, now.sheet.plan.rooms
    pairs = sorted(((a.shape.intersection(b.shape).area, i, k) for i, a in enumerate(old)
                    for k, b in enumerate(new) if a.shape.intersects(b.shape)), reverse=True)
    left, right, out = {}, set(), []
    # In a new layout a room may lie somewhere else: its name says which one it is.
    names = [[r.name for r in rs if not r.name.startswith("Room ")] for rs in (old, new)]
    for i, a in enumerate(old):
        if names[0].count(a.name) == names[1].count(a.name) == 1:
            left[i] = next(k for k, b in enumerate(new) if b.name == a.name)
            right.add(left[i])
    for area, i, k in pairs:
        if i not in left and k not in right and area > 0.2 * min(old[i].shape.area,
                                                                 new[k].shape.area):
            left[i] = k
            right.add(k)

    def told(r) -> dict:
        x0, y0, x1, y1 = r.shape.bounds
        glass = sum(o.width for o in r.openings if o.kind == "window")
        return {"area": round(r.shape.area, 3), "wide": round(x1 - x0, 3),
                "deep": round(y1 - y0, 3), "glass": round(glass, 3),
                "doors": sum(o.kind == "door" for o in r.openings)}

    for i, a in enumerate(old):
        if i not in left:
            out.append({"name": a.name, "was": told(a), "now": None})
            continue
        b = new[left[i]]
        one, two = told(a), told(b)
        if any(abs(one[n] - two[n]) > (0.004 if n == "area" else 0.0015) for n in one):
            out.append({"name": b.name if not b.name.startswith("Room") else a.name,
                        "was": one, "now": two})
    out += [{"name": b.name, "was": None, "now": told(b)} for k, b in enumerate(new)
            if k not in right]
    return out


def _areas(was: State, now: State) -> list[dict]:
    words = {"carpet": "Carpet area", "built": "Built-up area",
             "counted": "Area counted in the FSI"}
    if not was.areas or not now.areas:
        return []
    return [{"what": words[n], "unit": "sq m", "was": round(was.areas[n], 2),
             "now": round(now.areas[n], 2)} for n in words]


def _amounts(was: State, now: State, site: Site) -> list[dict]:
    """Quantities of this floor, times the floors that are like it."""
    if not was.amounts or not now.amounts:
        return []
    out = []
    for n, name in NAMES.items():
        a, b = (s.amounts.get(n, 0.0) * site.floors for s in (was, now))
        if abs(a - b) > 0.004:
            out.append({"key": n, "what": name, "unit": UNITS.get(n, "sq m"), "was": round(a, 2),
                        "now": round(b, 2)})
    return out


def _openings(was: State, now: State) -> list[dict]:
    """The list of doors and windows: sizes that come or go."""
    def sizes(s):
        found: dict[str, int] = {}
        for text, n in s.openings.items():
            size = text.split(": ", 1)[-1]
            kind = "Door" if text.startswith("D") else "Window"
            found[f"{kind} {size}"] = found.get(f"{kind} {size}", 0) + n
        return found
    a, b = sizes(was), sizes(now)
    if not was.amounts or not now.amounts:
        return []
    return [{"what": k, "was": a.get(k, 0), "now": b.get(k, 0)} for k in sorted({*a, *b})
            if a.get(k, 0) != b.get(k, 0)]


def by_book(was: Estimate, now: Estimate, site: Site) -> dict:
    parts = [dict(e.outline()["parts"]) for e in (was, now)]
    tax = 1 + now.gst / 100
    rows = [{"what": p, "by": round((parts[1].get(p, 0) - parts[0].get(p, 0)) * tax, 2),
             "rate": None} for p in dict.fromkeys([*parts[0], *parts[1]])]
    by = round(now.total - was.total, 2)
    return {"rows": [r for r in rows if abs(r["by"]) >= 0.01], "by": by, "without": [],
            "book": now.book.name, "gst": now.gst, "floors": site.floors,
            "all": round(by * site.floors, 2), "total": now.total}


def _cost(amounts: list[dict], site: Site, was: Estimate | None, now: Estimate | None) -> dict:
    """The difference in money: by the rate book, or only for work with a typed rate."""
    if was and now:
        return by_book(was, now, site)
    rates = dict(site.rates)
    rows = [{"what": r["what"], "by": round((r["now"] - r["was"]) * rates[r["key"]], 2),
             "rate": rates[r["key"]]} for r in amounts if r["key"] in rates]
    return {"rows": rows, "by": round(sum(r["by"] for r in rows), 2) if rows else None,
            "without": [r["what"] for r in amounts if r["key"] not in rates]}


def _findings(was: Sheet, now: Sheet) -> tuple[list[dict], list[dict], int]:
    """Mistakes and broken rules that the change brings, and those that it puts right."""
    def told(s: Sheet, f) -> dict:
        at = None
        if f.at is not None and not f.at.is_empty and s.plan is not None:
            at = [round(v, 3) for v in s.to_edit((f.at.centroid.x, f.at.centroid.y))]
        return {"kind": f.kind, "level": f.level, "text": f.text, "why": f.why, "at": at}

    def key(f) -> tuple:  # the same trouble with another number in it is not a new one
        words = "".join(c for c in f.text if not c.isdigit() and c not in ".,'\"/- ")
        return f.kind, words

    left = list(was.findings)
    new = []
    for f in now.findings:
        same = [g for g in left if key(g) == key(f)]
        if not same:
            new.append(f)
            continue
        exact = [g for g in same if g.text == f.text] or same
        spot = f.at.centroid if f.at is not None and not f.at.is_empty else None
        best = min(exact, key=lambda g: g.at.centroid.distance(spot) if spot is not None
                   and g.at is not None and not g.at.is_empty else math.inf)
        left.remove(best)
    return ([told(now, f) for f in new], [told(was, f) for f in left],
            len(now.findings) - len(new))


# --------------------------------------------------------------------------- #
# Plot and rules
# --------------------------------------------------------------------------- #


def _site(was: State, now: State, site: Site) -> tuple[list[dict], list[str]]:
    """FSI, cover and parking, where a plot and a place were given."""
    if not was.areas or not now.areas:
        return [], []
    if not site.plot:
        return [], ["FSI, ground cover and parking: type the area of the plot"]
    out, missing = [], []
    total = [s.areas["counted"] * site.floors + site.others for s in (was, now)]
    row = {"what": "FSI used", "unit": "", "was": round(total[0] / site.plot, 3),
           "now": round(total[1] / site.plot, 3), "limit": None, "most": None, "clause": ""}
    out.append(row)
    cover = [s.areas["ground"] / site.plot for s in (was, now)]
    out.append({"what": "Ground covered", "unit": "%", "was": round(cover[0] * 100, 1),
                "now": round(cover[1] * 100, 1), "limit": None, "most": None, "clause": ""})
    if not site.place:
        return out, ["Limits of FSI and parking: choose the building rules"]
    place = rules.PLACES[site.place]
    base, most, clause = rules.fsi(place, site.zone, site.road, site.plot, site.use)
    row |= {"limit": base, "most": most if most < rules.FREE else None, "clause": clause}
    if limit := rules.coverage(place, site.plot):
        out[1] |= {"limit": round(limit[0] * 100, 1), "clause": limit[1]}
    spaces = [rules.parking(place, site.use, site.plot, t, s.areas["ground"])
              for t, s in zip(total, (was, now))]
    if spaces[0] is None:
        missing.append(f"Parking: no table for {place.name} is in the software")
        return out, missing
    for n, name, unit in (("cars", "Cars needed", ""), ("scooters", "Scooters needed", ""),
                          ("area", "Parking needed", "sq m")):
        if n in spaces[0]:
            out.append({"what": name, "unit": unit, "was": round(spaces[0][n], 1),
                        "now": round(spaces[1][n], 1), "limit": None, "most": None,
                        "clause": spaces[1]["clause"]})
    return out, missing


# --------------------------------------------------------------------------- #
# Other drawings
# --------------------------------------------------------------------------- #


def _drawings(was: State, now: State, changed, lost, rooms, drawn, gone) -> list[dict]:
    """Drawings that show what changes. ``by``: "made" for those that this software makes anew
    from the edited plan, "check" for those that somebody else has to look at again."""
    out: list[dict] = []

    def say(name, why, by="made"):
        out.append({"name": name, "why": why, "by": by})

    parts = [e for e in (*changed, *lost) if e.kind != "way"]
    sizes = sum(i.kind == "text" and i.layer == DIMS for i in drawn)
    if drawn or gone:
        say("Floor plan", f"{sizes} written sizes are renewed" if sizes else
            "Lines or words of it change")
    if not parts:
        return out
    if any(e.kind in ("door", "window") for e in parts):
        say("Door and window list", "Openings change")
    outside = False
    if was.areas and now.areas:
        edges = [permit.outline(s.sheet.plan) for s in (was, now)]
        outside = edges[0].symmetric_difference(edges[1]).area > 0.001 or any(
            edges[0].boundary.distance(Point(was.sheet.from_edit(_middle(e))))
            < e.thick / 2 + 0.03 for e in parts if e.kind in ("door", "window"))
    if outside:
        say("Elevations", "The outer walls or an opening in them change")
    say("Sections and 3D model", "Walls or openings change")
    wet = [r["name"] for r in rooms if _kind(was, now, r["name"]) in WET]
    if wet:
        say("Toilet and kitchen details", ", ".join(sorted(set(wet))[:6]))
    if rooms:
        say("Furniture and electrical layout", f"{len(rooms)} rooms change")
        say("Room list, quantities and area statement", "Areas or openings change")
    walls = [e for e in parts if e.kind == "wall" and _moves(was.model.elements.get(e.id), e, lost)]
    if any(e.kind == "block" for e in parts) or any(
            max(e.thick, was.model.elements.get(e.id, e).thick) >= 0.2 for e in walls):
        say("Structure", "A thick wall or a solid part changes. The structural engineer has to "
            "agree", "check")
    if outside or walls:
        say("Floors above and below", "Walls, shafts and stairs have to stand over each other",
            "check")
    if wet:
        say("Plumbing and drainage", "A toilet or a kitchen changes", "check")
    return out


def _middle(e) -> tuple[float, float]:
    return (e.a[0] + e.b[0]) / 2, (e.a[1] + e.b[1]) / 2


def _moves(old, new, lost) -> bool:
    """Whether a wall is new, gone, thicker or in another place. One that only follows the wall
    at its end stays where it is."""
    if old is None or any(new is e for e in lost) or abs(old.thick - new.thick) > 1e-6:
        return True
    n = np.array([-old.way[1], old.way[0]])
    return abs(n @ (np.array(new.a) - old.a)) > 1e-4 or abs(old.way @ new.way) < 0.9999


def _kind(was: State, now: State, name: str) -> str:
    for s in (now, was):
        for r in s.sheet.plan.rooms if s.sheet.plan else ():
            if r.name == name:
                return r.kind
    return ""
