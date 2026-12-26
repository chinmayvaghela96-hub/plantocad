"""Different buildings for one plot: a full block, a bar, two bars, an L, a U, a court, a tower.

All of them stand on the ground that the margins leave and keep the same limits of height, cover
and FSI. Each is measured in the same way, so they can be compared by what matters to the user.
"""

import math
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import Polygon, box

DEEP = (8.0, 11.0, 14.0, 17.0)  # of a bar with rooms on both sides
NEAR = 6.0  # this far from an outside wall a room still gets daylight
GAP = 6.0  # least open width between two blocks: a choice of this tool, not a rule
STEP = 0.5
LEAST = 0.45  # a shape with less than this share of the most floor area is not offered
MATTERS = {"all": "A bit of everything", "area": "Most floor area", "light": "Daylight and air",
           "open": "Open ground", "low": "A low building"}
NAMES = {"full": "Full block", "bar": "One slim bar", "two": "Two bars", "l": "L shape",
         "u": "U shape", "court": "Around a court", "tower": "Tower"}


@dataclass(eq=False)
class Form:
    key: str
    kind: str
    body: shapely.Geometry
    band: object  # the height band whose margins it keeps
    floors: int = 0
    built: float = 0.0
    light: float = 0.0  # share of a floor near an outside wall
    open: float = 0.0  # ground without building and without the common plot
    wall: float = 0.0  # outside wall for a square metre of floor
    gap: float = 0.0  # between its blocks
    score: float = 0.0

    @property
    def name(self) -> str:
        return NAMES[self.kind]

    @property
    def plate(self) -> float:
        return self.body.area


def _runs(ground: Polygon, y: np.ndarray, deep: float) -> list[list[tuple[float, float]]]:
    """For a strip from every ``y`` on: the stretches of x where it lies on this ground."""
    x0, _, x1, _ = ground.bounds
    strips = shapely.box(x0, y, x1, y + deep)
    away = shapely.difference(strips, ground.buffer(1e-6, join_style="mitre"))
    out = []
    for g in away:
        spans = sorted((p.bounds[0], p.bounds[2]) for p in shapely.get_parts(g) if p.area > 1e-9)
        free, at = [], x0
        for a, b in [*spans, (x1, x1)]:
            if a - at > 1:
                free.append((at, a))
            at = max(at, b)
        out.append(free)
    return out


def _levels(ground: Polygon, deep: float) -> np.ndarray:
    _, y0, _, y1 = ground.bounds
    if y1 - y0 < deep - 1e-6:
        return np.empty(0)
    step = max(STEP, (y1 - y0) / 80)
    return np.unique(np.append(np.arange(y0, y1 - deep, step), max(y1 - deep, y0)))


def _in_frame(ground: Polygon):
    """Bars, two bars, L, U and tower whose walls run along x and y."""
    turned = affinity.affine_transform(ground, [0, 1, 1, 0, 0, 0])  # x and y change places
    for deep in DEEP:
        y = _levels(ground, deep)
        if not len(y):
            continue
        rows = _runs(ground, y, deep)
        best = [max(r, key=lambda s: s[1] - s[0], default=None) for r in rows]
        long = np.array([s[1] - s[0] if s else 0.0 for s in best])
        if long.max() < deep:
            continue
        n = int(long.argmax())

        def bar(i, best=best, y=y, deep=deep):
            return box(best[i][0], y[i], best[i][1], y[i] + deep)

        yield "bar", deep, bar(n), 0.0
        pairs = [(long[i] + long[k], i, k) for i in range(len(y)) if long[i] >= deep
                 for k in np.flatnonzero((y >= y[i] + deep + GAP) & (long >= deep))]
        if pairs:
            most = max(p[0] for p in pairs)
            # Of the pairs that are as long, the ones that stand furthest apart.
            _, i, k = max((p for p in pairs if p[0] > most - 0.5), key=lambda p: y[p[2]] - y[p[1]])
            yield "two", deep, bar(i).union(bar(k)), float(y[k] - y[i] - deep)
        # An arm at one end of a bar, or one at both ends.
        found = {"l": None, "u": None}
        some = np.flatnonzero(long >= 1.5 * deep)[::2]
        lefts = sorted({round(v, 6) for i in some for v in (best[i][0], best[i][1] - deep)})
        columns = dict(zip(lefts, _runs(turned, np.array(lefts), deep) if lefts else []))
        for i in some:
            a, b = best[i]
            arms = []
            for left in (a, b - deep):
                free = columns[round(left, 6)]
                own = [s for s in free if s[0] < y[i] + 1e-3 and s[1] > y[i] + deep - 1e-3]
                arms.append((left, *own[0]) if own else None)
            for way in (0, 1):  # both arms to the same side of the bar
                parts = []
                for arm in arms:
                    if arm is None:
                        parts.append(None)
                        continue
                    low, high = (arm[1], y[i] + deep) if way == 0 else (y[i], arm[2])
                    parts.append(box(arm[0], low, arm[0] + deep, high)
                                 if high - low >= deep + 4 else None)
                one = max((p for p in parts if p is not None), key=lambda p: p.area, default=None)
                own = (b - a) * deep
                if one is not None:
                    size = own + one.area - deep * deep
                    if found["l"] is None or size > found["l"][0] + 1e-6:
                        found["l"] = size, [i, one], 0.0
                if all(p is not None for p in parts) and b - a - 2 * deep >= GAP:
                    size = own + parts[0].area + parts[1].area - 2 * deep * deep
                    if found["u"] is None or size > found["u"][0] + 1e-6:
                        found["u"] = size, [i, *parts], b - a - 2 * deep
        for kind, got in found.items():
            if got:
                first, *more = got[1]
                yield kind, deep, shapely.union_all([bar(first), *more]), float(got[2])
    for deep in (16.0, 20.0, 24.0):
        y = _levels(ground, deep)
        spots = [(max(min(s[1] - s[0], 1.2 * deep), 0), s, v) for v, r in zip(
            y, _runs(ground, y, deep) if len(y) else []) for s in r]
        if spots and max(s[0] for s in spots) >= deep:
            wide, s, v = max(spots, key=lambda q: q[0])
            yield "tower", deep, box(s[0], v, s[0] + wide, v + deep), 0.0


def _around(ground: Polygon):
    for deep in DEEP[1:]:
        yard = ground.buffer(-deep, join_style="mitre")
        yard = yard.buffer(-GAP / 2, join_style="mitre").buffer(GAP / 2, join_style="mitre")
        yard = max(shapely.get_parts(yard), key=lambda p: p.area, default=Polygon())
        if yard.geom_type == "Polygon" and yard.area > GAP * GAP:
            a = shapely.minimum_clearance(yard)
            yield "court", deep, ground.difference(yard), max(GAP, min(float(a), 99.0))


def _angles(sides: list[np.ndarray]) -> list[float]:
    """The directions of the sides, the longest first; a right angle more is the same frame."""
    out: list[float] = []
    for s in sorted(sides, key=lambda s: -np.hypot(*(s[-1] - s[0]))):
        d = s[-1] - s[0]
        t = math.degrees(math.atan2(d[1], d[0])) % 90
        if all(min(abs(t - u), 90 - abs(t - u)) > 4 for u in out):
            out.append(t)
    return out[:3]


def _measure(form: Form, r: dict) -> Form | None:
    c, area = form.band, r["area"]
    body = form.body
    if body.area > c.plate + 0.05:  # the cover or the size of one floor is limited
        return None
    form.floors = min(c.fit, math.ceil(r["allowed"] * area / body.area - 1e-6))
    if form.floors < 1:
        return None
    form.built = min(r["allowed"] * area, form.floors * body.area)
    form.light = 1 - body.buffer(-NEAR, join_style="mitre").area / body.area
    form.open = area - body.area - (c.common.area if c.common is not None else 0.0)
    form.wall = body.length * r["wish"].floor / body.area
    return form


def full(r: dict) -> Form:
    from .plot import _sized

    c = r["pick"]
    parts = [p for p in shapely.get_parts(c.ground) if p.area > 5]
    return _measure(Form("full", "full", _sized(shapely.multipolygons(parts), c.plate), c), r)


def find(r: dict, matters: str = "all", most: int = 6) -> list[Form]:
    """The full block and the best building of every other kind, the best first."""
    first = full(r)
    if first is None:
        return []
    made: dict[str, list[Form]] = {}
    seen = set()
    for n, c in enumerate(r["choices"]):
        spot = c.ground.wkb, c.fit, c.plate
        if c.fit < 1 or c.plate <= 1 or spot in seen:
            continue
        seen.add(spot)
        for ground in shapely.get_parts(c.ground):
            if ground.area < 40:
                continue
            pieces = [(*p, 0) for p in _around(ground)]
            for t in _angles(r["sides"]):
                for quarter in (0, 90):
                    flat = affinity.rotate(ground, -t - quarter, origin=(0, 0))
                    pieces += [(kind, deep, affinity.rotate(body, t + quarter, origin=(0, 0)), gap,
                                round(t + quarter)) for kind, deep, body, gap in _in_frame(flat)]
            for kind, deep, body, gap, turn in pieces:
                key = f"{kind}-{deep:g}-{turn}-{n}"
                form = _measure(Form(key, kind, body, c, gap=gap), r)
                if form and form.plate <= 0.93 * first.plate:
                    made.setdefault(kind, []).append(form)
    every = [first, *(f for fs in made.values() for f in fs)]
    top = max(f.built for f in every)
    high = max(f.floors for f in every)
    weight = {k: 3.0 if k == matters else 1.0 for k in ("area", "light", "open", "low")}
    for f in every:
        f.score = (weight["area"] * f.built / top + weight["light"] * f.light
                   + weight["open"] * f.open / r["area"] + weight["low"] * (1 - f.floors / high))
    best = [max((f for f in fs if f.built >= LEAST * top), key=lambda f: f.score, default=None)
            for fs in made.values()]
    best = [f for f in best if f is not None]
    out = [f for f in best if not any(_beats(g, f) for g in [first, *best] if g is not f)]
    out = sorted(out, key=lambda f: -f.score)[:most - 1]
    return sorted([first, *out], key=lambda f: -f.score)


def _beats(a: Form, b: Form) -> bool:
    """``a`` is at least as good in everything and clearly better in something."""
    one = np.array([a.built / max(b.built, 1), a.light - b.light + 1, a.open / max(b.open, 1),
                    b.floors / a.floors, b.wall / a.wall])
    return bool((one > 0.999).all() and (one > 1.02).any())


def pick(r: dict, key: str) -> Form | None:
    """The building with this key again, or the full block."""
    first = full(r)
    if not key or key == "full" or first is None:
        return first
    kind, deep, turn, band = (key.split("-") + ["", "", ""])[:4]
    try:
        c = r["choices"][int(band)]
        turn = float(turn)
    except (ValueError, IndexError):
        return first
    angle = min((t + q for t in _angles(r["sides"]) for q in (0, 90)),
                key=lambda a: abs(a - turn), default=0.0)
    found = []
    for ground in shapely.get_parts(c.ground):
        if ground.area < 40:
            continue
        flat = affinity.rotate(ground, -angle, origin=(0, 0))
        some = _around(ground) if kind == "court" else (
            (k, d, affinity.rotate(b, angle, origin=(0, 0)), g) for k, d, b, g in _in_frame(flat))
        for k, d, body, gap in some:
            if k == kind and f"{d:g}" == deep:
                form = _measure(Form(key, kind, body, c, gap=gap), r)
                found += [form] if form else []
    return max(found, key=lambda f: f.built, default=first)


def use(r: dict, form: Form) -> dict:
    """The answer of plot.solve with this building in it."""
    if form.kind == "full":
        return r
    c = replace(form.band, plate=form.plate, floors=form.floors, built=form.built)
    c.wide, c.body, c.fit = form.band.wide, form.body, form.band.fit
    return r | {"pick": c, "form": form}


def path(shape) -> str:
    out = []
    for p in shapely.get_parts(shape):
        if p.geom_type != "Polygon":
            continue
        for ring in (p.exterior, *p.interiors):
            out.append("M" + "L".join(f"{x:.2f} {-y:.2f}" for x, y in ring.coords[:-1]) + "Z")
    return "".join(out)


def cards(r: dict, forms: list[Form], chosen: str, park) -> dict:
    """What the page shows to choose from."""
    x0, y0, x1, y1 = r["plot"].bounds
    top = {"built": max(f.built for f in forms), "light": max(f.light for f in forms),
           "open": max(f.open for f in forms), "floors": min(f.floors for f in forms),
           "wall": min(f.wall for f in forms)}
    out = []
    for f in forms:
        need = park(r | {"pick": replace(f.band, plate=f.plate, floors=f.floors, built=f.built)})
        rows = [["Floor area", f"{f.built:,.0f} sq m, FSI {f.built / r['area']:.2f}",
                 f.built > top["built"] - 0.5],
                ["Floors", f"{f.floors}", f.floors == top["floors"]],
                ["Open ground", f"{f.open:,.0f} sq m, {100 * f.open / r['area']:.0f}%",
                 f.open > top["open"] - 0.5],
                [f"Floor within {NEAR:g} m of an outside wall", f"{100 * f.light:.0f}%",
                 f.light > top["light"] - 0.005],
                ["Outside wall for 1 sq m of floor", f"{f.wall:.2f} sq m",
                 f.wall < top["wall"] + 0.005]]
        if need and "area" in need:
            levels = math.ceil(need["area"] / max(0.85 * f.plate, 1))
            rows.append(["Parking under the building", f"{levels} level{'s' * (levels > 1)}",
                         False])
        out.append({"key": f.key, "name": f.name, "rows": rows, "parts": [
            [path(r["plot"]), "#fdf0df"], [path(f.band.ground), "#dbe7f9"],
            *([[path(f.band.common), "#cfe9cf"]] if f.band.common is not None else []),
            [path(f.body), "#1259c3"]]})
    return {"field": "shape", "chosen": chosen, "title": "Other buildings for this plot",
            "box": [round(v, 2) for v in (x0, -y1, x1 - x0, y1 - y0)], "list": out}
