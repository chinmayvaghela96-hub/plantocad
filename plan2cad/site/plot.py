"""What may be built on a plot: margins, area, height, floors, parking, and the shape in 3D."""

import math
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon

from ..cad_export import _Solid
from ..model import DrawingError
from . import land, rules, shapes
from .drawing import Drawing

PLINTH = 0.45
STILT = rules.STILT
COLORS = {"PLOT": 7, "ROAD": 8, "MARGIN": 30, "BUILDABLE": 5, "BUILDING": 5, "COMMON-PLOT": 3,
          "DIMENSIONS": 8, "TEXT": 7}


@dataclass
class Choice:
    height: float  # limit of this band
    margin: rules.Margins
    ground: shapely.Geometry  # where the building may stand
    floors: int = 0
    built: float = 0.0
    plate: float = 0.0
    common: Polygon | None = None
    fit: int = 0  # floors that the height allows
    counted_stilt: float = 0.0


@dataclass
class Wish:
    place: str = "auda"
    zone: str = "R1"
    use: str = rules.FLATS
    road: float = 12.0
    road2: float = 0.0
    roads: tuple[int, ...] = (1,)
    paid: bool = True
    floor: float = 3.0
    most: int = 0  # floors the client wants at most
    price: float = 0.0  # government land rate for a square metre
    front: float = 3.0  # the rest is for a place that is not in the tables
    rear: float = 3.0
    side: float = 3.0
    fsi: float = 1.8
    height: float = 15.0
    cover: float = 100.0
    flat: float = 60.0  # carpet area of one flat, for parking in Maharashtra
    shape: str = ""  # which building of shapes.py, the full block if empty
    matters: str = "all"  # what the other buildings are chosen by
    compare: bool = False


def _strip(line: np.ndarray, wide: float, before: float, after: float):
    """Land closer to this side than its margin. At an outward corner the line runs on."""
    if wide <= 0:
        return Polygon()
    p, caps = line.copy(), []
    for end, turn, inner in ((0, before, 1), (-1, after, -2)):
        if turn > 0:  # an outward corner
            d = p[end] - p[inner]
            p[end] = p[end] + d / np.hypot(*d) * 3 * wide
        else:
            # Tangents around a re-entrant corner, so no chord cuts into the setback.
            d = line[end] - line[inner]
            step = math.pi / 128
            angles = math.atan2(d[1], d[0]) + (np.arange(256) + 0.5) * step
            unit = np.column_stack((np.cos(angles), np.sin(angles)))
            caps.append(Polygon(line[end] + unit * (wide / math.cos(step / 2))))
    strip = LineString(p).buffer(wide, cap_style="flat", join_style="mitre")
    return shapely.union_all([strip, *caps]) if caps else strip


def _ground(plot: Polygon, sides: list[np.ndarray], wide: list[float]):
    turn = []
    for a, b in zip(sides, [*sides[1:], sides[0]]):
        u, v = a[-1] - a[-2], b[1] - b[0]
        turn.append(float(u[0] * v[1] - u[1] * v[0]))
    strips = [_strip(s, w, turn[i - 1], turn[i]) for i, (s, w) in enumerate(zip(sides, wide))]
    left = plot.difference(shapely.union_all(strips)).buffer(0)
    # A strip too thin for any room is not land to build on.
    trimmed = left.buffer(-1.2, join_style="mitre").buffer(1.2, join_style="mitre")
    return trimmed.intersection(left).buffer(0) if min(turn) < 0 else trimmed


def _common(plot: Polygon, sides, roads, need: float) -> list[Polygon]:
    """Places for the common plot: along each side without a road, one straight cut."""
    out = []
    size = max(plot.length, 1)
    for i, s in enumerate(sides):
        if i in roads or len(s) > 2:
            continue
        d = (s[1] - s[0]) / np.hypot(*(s[1] - s[0]))
        inward = np.array([-d[1], d[0]])

        def cut(deep, long=size, s=s, d=d, inward=inward):
            a = s[0] - d * (size if long == size else 0)
            b = a + d * (long + (size if long == size else 0))
            return plot.intersection(Polygon([a, b, b + inward * deep, a + inward * deep]))

        low, high = 0.0, size
        for _ in range(50):
            mid = (low + high) / 2
            low, high = (mid, high) if cut(mid).area < need else (low, mid)
        deep = high
        if deep < 10:  # too thin: make it 10 m deep and shorter
            low, high = 0.0, float(np.hypot(*(s[1] - s[0])))
            for _ in range(50):
                mid = (low + high) / 2
                low, high = (mid, high) if cut(10.0, mid).area < need else (low, mid)
            piece = cut(10.0, high)
        else:
            piece = cut(deep)
        piece = max(shapely.get_parts(piece), key=lambda g: g.area)
        if piece.geom_type == "Polygon" and piece.area >= need - 1e-7 \
                and not piece.buffer(-4.9).is_empty:
            out.append(piece)
    return out


def _margins(place, wish: Wish, area: float, height: float, floor: float = 0.0) -> rules.Margins:
    if place.kind == "own":
        return rules.Margins(wish.front, wish.rear, wish.side, 2, clause="typed by you")
    return rules.margins(place, wish.use, wish.road, area, height, floor)


def _choice(plot, sides, roles, wish, place, height, need, floor=0.0, spots=None) -> Choice:
    area = round(plot.area, 7)  # remove coordinate noise at survey origins
    m = _margins(place, wish, area, height, floor)
    front = [m.front] + [rules.margins(place, wish.use, wish.road2, area, height,
                                       floor).front
                         if wish.road2 and place.kind != "own" else m.front] * len(sides)
    order = {i: n for n, i in enumerate(i - 1 for i in wish.roads)}
    base = [front[order[i]] if i in order else 0.0 for i in range(len(sides))]
    ways = [("rear", "left", "right")] if m.sides == 2 else [("rear", "left"), ("rear", "right")]
    if m.any_side:
        ways = [("rear",), ("left",), ("right",)]
    if m.sides == 0 or len(order) == len(sides):
        ways = [("rear",)]
    best = None
    if spots is None:
        spots = _common(plot, sides, order, need) if need else [None]
    for way in ways:
        wide = [base[i] if i in order else (m.rear if role == "rear" else m.side)
                if role in way else 0.0 for i, role in enumerate(roles)]
        if not any(r in way for r in roles) and len(ways) > 1:
            continue
        free = _ground(plot, sides, wide)
        for spot in spots or [None]:
            ground = free
            if spot is not None:
                far = height > 25 or rules.special(place, wish.use, height, floor)
                gap = 6.0 if far else 3.0
                ground = ground.difference(spot.buffer(gap, join_style="mitre")).buffer(0)
            if best is None or ground.area > best[0].area + 0.01:
                best = ground, spot, wide
    if best is None:
        raise DrawingError("The sides of this plot could not be told apart. Choose the road side.")
    out = Choice(height, m, best[0], common=best[1])
    out.wide = best[2]
    return out


def solve(plot: Polygon, wish: Wish) -> dict:
    place = rules.PLACES.get(wish.place)
    if not place or wish.use not in place.uses:
        raise DrawingError("Choose a listed place and building use.")
    if not isinstance(plot, Polygon) or plot.is_empty or not plot.is_valid or not math.isfinite(
            plot.area) or plot.area <= 0:
        raise DrawingError("Give one closed plot with a positive area and no crossing sides.")
    values = [wish.road, wish.road2, wish.floor, wish.price, wish.flat]
    if place.kind == "own":
        values += [wish.front, wish.side, wish.rear, wish.fsi, wish.height, wish.cover]
    if any(not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in values) \
            or min(wish.road, wish.floor, wish.flat) <= 0 or not isinstance(wish.most, int) \
            or wish.most < 0 or place.kind == "own" and not (
                wish.fsi > 0 and wish.height > 0 and 0 < wish.cover <= 100):
        raise DrawingError("Check the road, floor sizes, floor count and plot limits.")
    sides = land.sides(plot)
    roads = wish.roads
    if not roads or any(not isinstance(r, int) or not 1 <= r <= len(sides) for r in roads) \
            or len(set(roads)) != len(roads):
        raise DrawingError("Choose each road side once using its number on this plot.")
    face = land.facing(sides[roads[0] - 1])
    along = np.array([-face[1], face[0]])
    out = [land.facing(s) for s in sides]
    # The rear looks away from the road. Everything else is left or right.
    roles = ["road" if i + 1 in roads else "rear" if o @ face < -0.7 else
             "left" if o @ along > 0 else "right" for i, o in enumerate(out)]
    if "rear" not in roles and not any(o @ face < -0.7 for o in out):
        free = [i for i, r in enumerate(roles) if r != "road"]
        if free:
            roles[min(free, key=lambda i: out[i] @ face)] = "rear"
    area = round(plot.area, 7)
    if place.kind == "own":
        base = most = wish.fsi
        limit, clause, fsi_clause = wish.height, "typed by you", "typed by you"
    else:
        base, most, fsi_clause = rules.fsi(place, wish.zone, wish.road, area, wish.use)
        limit, clause = rules.most_height(place, wish.use, wish.road)
    allowed = most if wish.paid else base
    cover = (wish.cover / 100, "typed by you") if place.kind == "own" else rules.coverage(
        place, area)
    counted = STILT if place.kind == "delhi" and (area > 100 or wish.use != rules.HOUSE) else 0.0
    choices = []
    if wish.floor <= 0.15 or limit > 300:  # slab thickness and the plot tool's height limit
        raise DrawingError("Give a floor taller than the slab and a height limit up to 300 m.")
    heights = rules.bands(place, wish.use, limit)
    if place.kind == "maharashtra":
        # Side margins vary continuously with height. Compare actual whole storeys.
        top = int((limit - PLINTH) / wish.floor + 1e-9)
        heights = [PLINTH + n * wish.floor for n in range(1, min(wish.most or top, top) + 1)]
    common = {}
    for height in heights or [limit]:
        need, _ = rules.common_plot(place, area, height, wish.use)
        if need and need not in common:
            common[need] = _common(plot, sides, {i - 1 for i in roads}, need)
        c = _choice(plot, sides, roles, wish, place, height, need, spots=common.get(need))
        small = math.inf
        if c.ground.area >= 500 and rules.special(place, wish.use, 0, 500):
            # A floor of 500 sq m makes it a special building: wider margins, or a smaller floor.
            big = _choice(plot, sides, roles, wish, place, height, need, 500, common.get(need))
            if big.ground.area >= 500 and wish.road >= 12:
                c = big
            else:
                small = 499.0
        c.counted_stilt = counted
        c.plate = min(c.ground.area, cover[0] * area if cover else math.inf, small, allowed * area)
        fit = max(0, int((height - PLINTH - counted) / wish.floor + 1e-9))
        c.fit = fit = min(fit, wish.most) if wish.most else fit
        c.floors = min(fit, math.ceil(allowed * area / c.plate - 1e-10)) if c.plate > 1 else 0
        c.built = min(allowed * area, c.floors * c.plate)
        choices.append(c)
    most_built = max(c.built for c in choices)
    # Of the bands that give nearly the same area, the lowest building costs least: nobody builds
    # one more floor for the last half percent. The note says what is left.
    pick = next(c for c in choices if c.built >= 0.995 * most_built)
    return {"place": place, "wish": wish, "plot": plot, "sides": sides, "roles": roles,
            "area": area, "base": base, "most": most, "allowed": allowed, "limit": limit,
            "more": most_built - pick.built,
            "limit_clause": clause, "fsi_clause": fsi_clause, "cover": cover,
            "choices": choices, "pick": pick}


def _height(c: Choice, wish: Wish, floors: int | None = None) -> float:
    return PLINTH + c.counted_stilt + (c.floors if floors is None else floors) * wish.floor


def draw(plot: Polygon, wish: Wish, notes: list[str] | None = None) -> Drawing:
    first = r = solve(plot, wish)
    if r["pick"].plate > 1 and not r["pick"].floors:
        raise DrawingError("The height limit leaves no room for a floor above the plinth.")
    form = shapes.pick(r, wish.shape) if wish.shape else None
    if form is not None:
        r = shapes.use(r, form)
    place, c, sides = r["place"], r["pick"], r["sides"]
    if c.plate <= 1:
        raise DrawingError("The margins leave no room to build on this plot. Check its size, the "
                           "road side and the use.")
    x0, y0, x1, y1 = plot.bounds
    road_draw = min(max(wish.road, 3), 0.35 * max(x1 - x0, y1 - y0))
    road_draw = max(road_draw, 0.18 * max(x1 - x0, y1 - y0))
    order = {i - 1: n for n, i in enumerate(wish.roads)}
    beside = shapely.union_all([plot, *(Polygon(
        [*sides[i], *(sides[i] + land.facing(sides[i]) * road_draw)[::-1]]) for i in order)])
    x0, y0, x1, y1 = beside.bounds
    pad = 0.08 * max(x1 - x0, y1 - y0)
    out = Drawing((x0 - pad, y0 - pad, x1 + pad, y1 + pad), "What may be built", colors=COLORS)
    for i, n in order.items():
        s, face = sides[i], land.facing(sides[i])
        wide = wish.road2 if n and wish.road2 else wish.road
        show = road_draw
        out.area(Polygon([*s, *(s + face * show)[::-1]]), "ROAD", "#dfe3e8")
        mid = _middle(s) + face * (show + out.mm(7)) / 2
        d = s[-1] - s[0]
        out.text(mid, f"ROAD {wide:g} m WIDE", "ROAD", 2.8, math.degrees(math.atan2(d[1], d[0])),
                 "#4c5866")
    out.area(plot, "MARGIN", "#fdf0df")
    if c.common is not None:
        out.area(c.common, "COMMON-PLOT", "#cfe9cf", "#2f7d3a")
        name = "COMMON PLOT" if place.kind == "gujarat" else "OPEN SPACE"
        out.label(c.common, [(name, 2.4, False), (f"{c.common.area:.1f} sq m", 2.4, True)],
                  "COMMON-PLOT", "#22602b")
    out.area(c.ground, "BUILDABLE", "#bcd4f6", "#1259c3", 0.35)
    if "form" in r:
        out.area(form.body, "BUILDING", "#5b8fdc", "#0b3f8f", 0.45)
        big = max(shapely.get_parts(form.body), key=lambda p: p.area)
        out.label(big, [(f"{form.name.upper()}, {form.floors} FLOORS", 2.4, False),
                        (f"{form.plate:.1f} sq m", 3.0, True)], "TEXT", "#ffffff")
    else:
        out.label(c.ground, [("BUILDING MAY STAND HERE", 2.7, False),
                             (f"{c.ground.area:.1f} sq m", 3.6, True)], "TEXT", "#0b3f8f")
    out.line(plot.exterior.coords[:-1], "PLOT", width=0.6, closed=True)
    ends = []
    for i, s in enumerate(sides):
        length, face = LineString(s).length, land.facing(s)
        if len(s) == 2:
            out.dim(s[0], s[1], -out.mm(5))
        else:
            out.text(_middle(s) + face * out.mm(4), f"{length:.2f}", "DIMENSIONS", 2.2)
        spot = _middle(s) + face * out.mm(11)
        ends.append({"n": i + 1, "points": [round(float(v), 3) for v in s.ravel()],
                     "road": i in order})
        if i not in order:
            out.text(spot, str(i + 1), "TEXT", 2.4, color="#8a94a1")
        wide = c.wide[i]
        if wide > 0 and wide > out.mm(1.5):
            for share in (0.22, 0.78, 0.5):
                a = np.array(LineString(s).interpolate(share, normalized=True).coords[0])
                if c.common is None or not LineString([a, a - face * wide]).buffer(
                        out.mm(3)).intersects(c.common):
                    out.dim(a, a - face * wide, 0.0)
                    break
    out.more["sides"] = ends
    out.more["facts"] = {"plot.area": round(r["area"], 1)}
    _judge(out, r)
    _tables(out, r)
    if wish.compare:
        forms = shapes.find(first, wish.matters)
        if "form" in r and form.key not in {f.key for f in forms}:
            forms.append(form)
        if len(forms) > 1:
            chosen = r["form"].key if "form" in r else "full"
            out.more["options"] = shapes.cards(first, forms, chosen, _parking)
            out.table("Compare buildings", ["", "Floors", "Built area", "FSI", "On the ground",
                                            "Open ground", "Near daylight"],
                      [[f.name, f.floors, round(f.built, 1), round(f.built / r["area"], 2),
                        round(f.plate, 1), round(f.open, 1), f"{100 * f.light:.0f}%"]
                       for f in forms])
    out.notes += [*(notes or []), f"Rules: {place.code}. Newer changes are not in it. Confirm "
                  "with the authority before you design or buy.",
                  "Ask the architect to verify this preliminary shape and the site constraints." + (
                       " Stairs, lifts and parking under the building do not count in FSI."
                       if place.kind == "gujarat" else "")]
    _model(out, r)
    return out


def _middle(s: np.ndarray) -> np.ndarray:
    return np.array(LineString(s).interpolate(0.5, normalized=True).coords[0])


def _parking(r: dict) -> dict | None:
    c = r["pick"]
    wish = r["wish"]
    return rules.parking(r["place"], wish.use, r["area"], c.built, round(c.plate, 7), wish.flat)


def _judge(out: Drawing, r: dict) -> None:
    place, wish, c, area = r["place"], r["wish"], r["pick"], r["area"]
    use = rules.use_check(place, wish.use, wish.road, wish.zone)
    if use:
        out.check(use[0], use[1], use[2])
    for one in rules.conditions(place, wish.use, wish.road, area):
        out.check(*one)
    if area > 100_000:
        out.check(None, f"The plot has {area / 10000:,.0f} hectares. Check the unit of the drawing",
                  "A drawing in millimetres that says metres looks like this")
    front = sum(LineString(r["sides"][i - 1]).length for i in wish.roads[:1])
    if place.kind == "gujarat":
        need = rules.frontage(area)
        out.check(front >= need - 1e-9,
                  f"The plot is {front:.3f} m wide at the road. {need:g} m is needed", "table 6.49")
    m = c.margin
    side = "any one side" if m.any_side else "one side" if m.sides == 1 else "both sides"
    if len(wish.roads) > 1:
        streets = ", ".join(f"side {i} {c.wide[i - 1]:g} m" for i in wish.roads)
        others = [f"side {i} {w:g} m" for i, w in enumerate(c.wide, 1) if i not in wish.roads and w]
        text = f"Margins at roads, {streets}"
        if others:
            text += ". Also keep " + ", ".join(others)
    elif m.any_side:
        text = f"Keep open: {m.front:g} m at the road and {m.side:g} m at {side}"
    elif m.sides == 0 and m.rear == 0:
        text = f"Keep open: {m.front:g} m at the road" if m.front else "No open margin is needed"
    else:
        text = f"Keep open: {m.front:g} m at the road, {m.rear:g} m at the back"
        text += f", {m.side:g} m on {side}" if m.sides else ""
    out.check(True, text, m.clause)
    if m.sides == 1 and not m.any_side and not any(
            w for w, role in zip(c.wide, r["roles"]) if role in ("left", "right")):
        out.check(None, "The second road was counted as the open side",
                  "Ask the authority if a corner plot needs a side margin as well")
    full = c.built >= r["allowed"] * area - 1e-7
    form = r.get("form")
    if form and form.gap:
        out.check(None, f"{form.gap:.1f} m stay open between the blocks. The rule for the distance "
                  "between buildings of one plot is not in this tool",
                  "Ask the authority. The tool keeps at least 6 m")
    why = "" if full else ". You asked for fewer floors" if wish.most and c.floors == wish.most \
        else f". A higher building would add only {r['more']:.1f} sq m" if r["more"] > 0.05 \
        and not form else ". The height and margins stop you first" if not form else \
        ". This shape does not use all of it"
    if wish.use == rules.HOTEL and r["allowed"] == rules.FREE:
        out.check(True, f"FSI {c.built / area:.2f} fits. There is no upper limit, all over "
                  f"{r['base']:g} is paid" + why, r["fsi_clause"])
    else:
        out.check(True if full else None, f"FSI {c.built / area:.2f} fits. {r['allowed']:g} is "
                  "allowed" + why, r["fsi_clause"])
    out.check(_height(c, wish) <= r["limit"] + 1e-6 or None,
              f"Height {_height(c, wish):.2f} m. The road allows {r['limit']:g} m",
              r["limit_clause"])
    park = _parking(r)
    if park and "area" in park:
        levels = math.ceil(park["area"] / max(0.85 * c.plate, 1))
        out.check(None, f"Parking {park['area']:.0f} sq m. Allow about {levels} "
                  f"level{'' if levels == 1 else 's'} at 85% usable area per floor. "
                  "Check the layout and access", park["clause"])
    elif park:
        count = [f"{n} {word}{'' if n == 1 else 's'}" for n, word in (
            (park["cars"], "car"), (park.get("scooters", 0), "scooter")) if n]
        words = "Parking for " + " and ".join(count) if count else "No car parking is needed"
        out.check(True, words + (". Your city's factor of 0.4 to 1.0 may lower it" if count and
                                 park.get("how") else ""),
                  "; ".join(v for v in (park["clause"], park.get("how")) if v))
    if place.kind == "maharashtra":
        need, clause = rules.common_plot(place, area, c.height)
        if need:
            out.check(c.common is not None, f"Open space of {need:.0f} sq m" + (
                "" if c.common is not None else " does not fit in one piece"), clause)
        if rules.special(place, wish.use, _height(c, wish), c.plate):
            out.check(wish.road >= 12, "This is a special building: road of 12 m, 6 m free on all "
                      "sides for the fire engine, fire certificate", "regulation 3.3.9")
        out.check(None, f"Stairs: {rules.stairs(place, wish.use, _height(c, wish))}", "table 9-G")
    if place.kind == "gujarat":
        need, clause = rules.common_plot(place, area, c.height, wish.use)
        if need:
            out.check(c.common is not None, f"Common plot of {need:.0f} sq m" + (
                "" if c.common is not None else " does not fit in one piece"), clause)
        high = _height(c, wish)
        if place.group in ("D1", "D2", "RUDA") and 30 <= wish.road < 36 and high > 45 \
                and wish.use not in (rules.HOTEL, rules.OFFICE):
            out.check(None, "Over 45 m of height the rule book of 2019 asks for a 36 m road. The "
                      "change to 30 m was published in November 2020. Ask the authority",
                      "table 6.23")
        works = wish.use in (rules.FACTORY, rules.PARK)
        if high > 10 and not (wish.use == rules.HOUSE and high <= 12 or works):
            out.check(None, "Lifts are needed", "clause 13.12")
        if high + STILT > 15:
            out.check(None, "Keep a clear way of 6 m for the fire engine", "clause 6.17")
        if room := rules.telecom(place, wish.use, c.built, high):
            out.check(None, *room)
        if c.built > r["base"] * area + 0.5 and wish.use in (rules.FLATS, rules.SHOPS):
            out.check(None, "A rated green building gets 7 to 12% of the paid FSI without charge",
                      "clause 17.6, September 2024")
        stair = rules.stairs(place, wish.use, high)
        out.check(None, f"Stairs: {stair}", "table 13.2")


def _tables(out: Drawing, r: dict) -> None:
    place, wish, c, area = r["place"], r["wish"], r["pick"], r["area"]
    if len(r["choices"]) > 1:
        out.table("Compare building heights",
                  ["Height up to", "Back and side", "Ground area", "Floors", "Built area", "FSI"],
                  [[f"{k.height:g} m" + (" (best)" if k is c else ""),
                    f"{k.margin.rear:g} m / {k.margin.side:g} m",
                    round(k.plate, 1), k.floors, round(k.built, 1), round(k.built / area, 2)]
                   for k in r["choices"]])
    paid = max(0.0, c.built - r["base"] * area)
    rows = [["Plot area", "", round(area, 2)],
            ["Free FSI", f"{r['base']:g}", round(r["base"] * area, 2)]]
    if r["base"] < r["most"] < rules.FREE:
        rows += [["Paid FSI, most", f"{r['most'] - r['base']:.2f}",
                  round((r["most"] - r["base"]) * area, 2)]]
    rows += [["Built area", f"FSI {c.built / area:.2f}", round(c.built, 2)],
             ["of that paid", "", round(paid, 2)],
             ["Ground cover", f"{100 * c.plate / area:.1f}%", round(c.plate, 2)],
             ["Margins and open land", "", round(area - c.plate - (
                 c.common.area if c.common is not None else 0), 2)]]
    if c.common is not None:
        rows.append(["Common plot" if place.kind == "gujarat" else "Open space",
                     f"{100 * c.common.area / area:.1f}%", round(c.common.area, 2)])
    park = _parking(r)
    if park and "area" in park:
        guests = f" + {100 * park['visitors']:.0f}% visitors" if park["visitors"] else ""
        rows.append(["Parking", f"{100 * park['share']:.0f}%{guests}", round(park["area"], 2)])
    out.table("Area statement, sq m", None, rows)
    left = c.built
    floors = []
    for n in range(c.floors):
        now = min(left, c.plate)
        left -= now
        floors.append(["Ground floor" if n == 0 else f"Floor {n}", round(now, 2)])
    out.table("Floor areas, sq m", None, floors)
    if wish.price and paid and place.kind in ("gujarat", "maharashtra"):
        share, bought = rules.price_share(place, wish.use), 0.0
        if place.kind == "maharashtra":
            bought = max(0.0, paid - rules.premium(place, wish.road) * area)
        cost = share * (paid - bought) * wish.price
        rows = [["Paid area, sq m", round(paid - bought, 2)],
                ["Government land rate, Rs per sq m", wish.price],
                ["Share of the land rate", f"{100 * share:.0f}%"], ["Rs", round(cost, 0)]]
        if bought:
            rows.append(["To buy as TDR at the market price, sq m", round(bought, 2)])
        if place.kind == "gujarat" and wish.use in (rules.FLATS, rules.SHOPS):
            rows += [[f"Free of it as a green building, {name}, Rs", round(cost * part, 0)]
                     for part, name in rules.GREEN]
        out.table("Cost of paid FSI", None, rows)


def _model(out: Drawing, r: dict) -> None:
    place, wish, c = r["place"], r["wish"], r["pick"]
    out.materials = {"land": (0.80, 0.84, 0.74, 1.0), "road": (0.42, 0.44, 0.47, 1.0),
                     "mass": (0.93, 0.93, 0.90, 1.0), "stilt": (0.62, 0.64, 0.67, 1.0),
                     "green": (0.52, 0.70, 0.45, 1.0)}
    solids = [_Solid("Plot", "land", shapely.geometry.polygon.orient(r["plot"]), -0.3, 0.0,
                     "Model")]
    for n, i in enumerate(wish.roads):
        s = r["sides"][i - 1]
        wide = wish.road2 if n and wish.road2 else wish.road
        solids.append(_Solid("Road", "road", Polygon(
            [*s, *(s + land.facing(s) * wide)[::-1]]).buffer(0), -0.3, -0.05, "Model"))
    if c.common is not None:
        solids.append(_Solid("Common plot", "green", c.common, 0.0, 0.08, "Model"))
    parts = [p for p in shapely.get_parts(c.ground) if p.area > 5]
    shape = r["form"].body if "form" in r else _sized(shapely.multipolygons(parts), c.plate)
    stilt = STILT if wish.use != rules.HOUSE or place.kind == "delhi" and r["area"] > 100 else 0.0
    z = PLINTH + stilt
    pieces = [p for p in shapely.get_parts(shape) if p.area > 1]
    for p in pieces:
        if stilt:
            legs = [q for q in shapely.get_parts(p.buffer(-0.4)) if q.area > 1]
            solids += [_Solid("Parking", "stilt", q, 0.0, z, "Model") for q in legs]
        else:
            solids.append(_Solid("Plinth", "stilt", p, 0.0, z, "Model"))
    left = c.built
    for n in range(c.floors):
        now = _sized(shape, min(left, c.plate))
        left -= min(left, c.plate)
        for p in shapely.get_parts(now):
            if p.area > 1e-8:
                solids.append(_Solid(f"Slab {n}", "floor", p, z, z + 0.15, "Model"))
                for q in shapely.get_parts(p.buffer(-0.12, join_style="mitre")):
                    if q.area > 0.5:
                        solids.append(_Solid(f"Floor {n}", "mass", q, z + 0.15,
                                             z + wish.floor, "Model"))
        z += wish.floor
    out.solids = solids


def _sized(shape, area: float):
    """Drawn in evenly from all sides until it has this area."""
    if shape.area <= area + 1e-8:
        return shape
    low, high = 0.0, math.sqrt(shape.area)
    for _ in range(40):
        mid = (low + high) / 2
        low, high = (mid, high) if shape.buffer(-mid, join_style="mitre").area > area else (
            low, mid)
    return shape.buffer(-high, join_style="mitre")
