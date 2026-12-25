"""Random house plans with known answers, plotted to PDF the way CAD programs do."""

import math
import random
from dataclasses import dataclass, field

import shapely
from shapely.geometry import box

K = 0.5522847498


@dataclass
class Truth:
    items: list = field(default_factory=list)  # (layer, kind, data) in mm
    doors: int = 0
    windows: int = 0
    size: tuple = (0, 0)

    def line(self, layer, *pts, closed=False):
        self.items.append((layer, "poly", (list(pts), closed)))

    def arc(self, layer, c, r, a0, a1):
        self.items.append((layer, "arc", (c, r, a0, a1)))

    def text(self, layer, p, h, s, rot=0):
        self.items.append((layer, "text", (p, h, s, rot)))


def feet(mm):
    eighths = round(mm / 25.4 * 8)
    ft, rest = divmod(eighths, 96)
    inch, frac = divmod(rest, 8)
    if frac:
        g = math.gcd(frac, 8)
        return f"{ft}'-{inch} {frac // g}/{8 // g}\""
    return f"{ft}'-{inch}\""


def chains(t: Truth, xs, ys, fmt=lambda v: f"{v:.0f}") -> None:
    """Dimension lines below and on the left: every stop, and the whole."""
    def chain(stops, level, vertical):
        def at(s, o):
            return (o, s) if vertical else (s, o)

        t.line("A-ANNO-DIMS", at(stops[0], level), at(stops[-1], level))
        for s in stops:
            t.line("A-ANNO-DIMS", at(s, level - 100), at(s, level + 250))
            t.line("A-ANNO-DIMS", at(s - 60, level - 60), at(s + 60, level + 60))
        for a, b in zip(stops, stops[1:]):
            if b - a < 500:
                continue
            label = fmt(b - a)
            width = len(label) * 0.556 * 130 / 0.7
            mid = (a + b) / 2 - width / 2
            p = (level - 50, mid) if vertical else (mid, level + 50)
            t.text("A-ANNO-DIMS", p, 130, label, 90 if vertical else 0)

    chain(xs, -900, False)
    chain([xs[0], xs[-1]], -1500, False)
    chain(ys, -900, True)
    chain([ys[0], ys[-1]], -1500, True)


def house(seed: int, imperial=False, furniture=True, dims=True) -> Truth:
    rnd = random.Random(seed)
    unit = 25.4 if imperial else 1
    snap = 3 * 25.4 if imperial else 50
    outer, inner = (9 * unit, 4.5 * unit) if imperial else (230, 115)

    def q(v):
        return round(v / snap) * snap

    W, H = q(rnd.uniform(9000, 15000)), q(rnd.uniform(7000, 12000))
    t = Truth(size=(W, H))
    walls = [box(0, 0, W, outer), box(0, H - outer, W, H), box(0, 0, outer, H),
             box(W - outer, 0, W, H)]
    rooms, openings = [], []

    def split(x0, y0, x1, y1, depth):
        w, h = x1 - x0, y1 - y0
        if depth == 0 or max(w, h) < 5200:
            rooms.append((x0, y0, x1, y1))
            return
        if w > h:
            x = x0 + q(w * rnd.uniform(0.4, 0.6))
            walls.append(box(x, y0, x + inner, y1))
            y = y0 + q(rnd.uniform(300, h - 1300))
            openings.append(("D", x, y, x + inner, y + q(900), rnd))
            split(x0, y0, x, y1, depth - 1)
            split(x + inner, y0, x1, y1, depth - 1)
        else:
            y = y0 + q(h * rnd.uniform(0.4, 0.6))
            walls.append(box(x0, y, x1, y + inner))
            x = x0 + q(rnd.uniform(300, w - 1300))
            openings.append(("D", x, y, x + q(900), y + inner, rnd))
            split(x0, y0, x1, y, depth - 1)
            split(x0, y + inner, x1, y1, depth - 1)

    split(outer, outer, W - outer, H - outer, 3)
    # A partition may land on a door made earlier; a real plan would not do that.
    solid = shapely.union_all(walls)
    kept = []
    for o in openings:
        zone = box(*o[1:5])
        beside = zone.buffer(150).difference(zone)
        others = [w for w in walls if w.intersection(zone).area < 0.99 * zone.area]
        if shapely.union_all(others).intersection(beside).area < 500:
            kept.append(o)
    for x0, y0, x1, y1 in rooms:
        for horizontal, edge in ((True, y0 == outer), (True, y1 == H - outer),
                                 (False, x0 == outer), (False, x1 == W - outer)):
            length = (x1 - x0) if horizontal else (y1 - y0)
            if not edge or length < 2200 or rnd.random() < 0.35:
                continue
            w = q(rnd.choice([900, 1200, 1500]))
            s = q((length - w) / 2)
            if horizontal:
                y = 0 if y0 == outer else H - outer
                kept.append(("W", x0 + s, y, x0 + s + w, y + outer, rnd))
                if y0 == outer and y1 == H - outer:
                    pass
            else:
                x = 0 if x0 == outer else W - outer
                kept.append(("W", x, y0 + s, x + outer, y0 + s + w, rnd))
    unique = []
    for o in kept:
        if not any(box(*o[1:5]).buffer(100).intersects(box(*u[1:5])) for u in unique):
            unique.append(o)
    solid = solid.difference(shapely.union_all([box(*o[1:5]) for o in unique]))
    for part in getattr(solid, "geoms", [solid]):
        for ring in (part.exterior, *part.interiors):
            c = list(ring.coords)
            for a, b in zip(c, c[1:]):
                t.line("A-WALL", a, b)
    for kind, x0, y0, x1, y1, _ in unique:
        across = x1 - x0 > y1 - y0
        if kind == "W":
            t.windows += 1
            t.line("A-GLAZ", (x0, y0), (x1, y0), (x1, y1), (x0, y1), closed=True)
            if across:
                t.line("A-GLAZ", (x0, (y0 + y1) / 2), (x1, (y0 + y1) / 2))
            else:
                t.line("A-GLAZ", ((x0 + x1) / 2, y0), ((x0 + x1) / 2, y1))
            continue
        t.doors += 1
        flip = rnd.random() < 0.5
        if across:
            r, y = x1 - x0, y1
            h = x0 if not flip else x1
            t.line("A-DOOR", (h, y), (h, y + r))
            t.arc("A-DOOR", (h, y), r, *((0, 90) if not flip else (90, 180)))
        else:
            r, x = y1 - y0, x1
            h = y0 if not flip else y1
            t.line("A-DOOR", (x, h), (x + r, h))
            t.arc("A-DOOR", (x, h), r, *((0, 90) if not flip else (270, 360)))

    names = ["LIVING ROOM", "BED ROOM", "KITCHEN", "TOILET", "DINING", "M.BED", "POOJA", "STORE"]
    for i, (x0, y0, x1, y1) in enumerate(rooms):
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        t.text("A-ANNO-TEXT", (cx - 700, cy + 100), 180, names[i % len(names)])
        a, b = x1 - x0, y1 - y0
        label = f"{feet(a)} X {feet(b)}" if imperial else f"{a:.0f} x {b:.0f}"
        t.text("A-ANNO-TEXT", (cx - 700, cy - 200), 130, label)
        if not furniture:
            continue
        if i % 3 == 0:  # bed with two pillows
            t.line("A-OTHER", (x0 + 100, y1 - 2100), (x0 + 1600, y1 - 2100), (x0 + 1600, y1 - 100),
                   (x0 + 100, y1 - 100), closed=True)
            for dx in (200, 900):
                t.line("A-OTHER", (x0 + dx, y1 - 500), (x0 + dx + 600, y1 - 500),
                       (x0 + dx + 600, y1 - 180), (x0 + dx, y1 - 180), closed=True)
        elif i % 3 == 1:  # kitchen platform 600 deep, sink
            t.line("A-OTHER", (x1 - 600, y0), (x1 - 600, y0 + 1800))
            t.line("A-OTHER", (x1 - 500, y0 + 700), (x1 - 150, y0 + 700), (x1 - 150, y0 + 1150),
                   (x1 - 500, y0 + 1150), closed=True)
            t.arc("A-OTHER", (x1 - 325, y0 + 925), 40, 0, 360)
        else:  # floor tiles
            for n in range(1, 7):
                t.line("A-PATT", (x0 + 100, y0 + 100 + n * 300), (x0 + 1900, y0 + 100 + n * 300))
                t.line("A-PATT", (x0 + 100 + n * 300, y0 + 100), (x0 + 100 + n * 300, y0 + 1900))
    if dims:
        fmt = feet if imperial else (lambda v: f"{v:.0f}")
        xs = sorted({0, W, *(r[0] for r in rooms), *(r[2] for r in rooms)})
        ys = sorted({0, H, *(r[1] for r in rooms), *(r[3] for r in rooms)})

        chains(t, xs, ys, fmt)
    return t


def flat(wrong=False) -> Truth:
    """A flat with two bedrooms, two toilets and a stair, with nothing in its rooms yet.
    ``wrong``: a kitchen and toilet too narrow, windows too small, a steep and narrow stair."""
    wide, high = 10490, 9290
    t = Truth(size=(wide, high))
    rooms = {"LIVING ROOM": (230, 230, 5030, 3830), "KITCHEN": (5145, 230, 7745, 3830),
             "PASSAGE": (230, 3945, 7745, 4945), "STAIR": (7860, 230, 10260, 4945),
             "BED ROOM 1": (230, 5060, 4030, 9060), "TOILET 1": (4145, 5060, 5645, 7060),
             "TOILET 2": (4145, 7175, 5645, 9060), "BED ROOM 2": (5760, 5060, 10260, 9060)}
    doors = [(3800, 3830, 1000, 115, 0), (5300, 3830, 900, 115, 180), (2900, 4945, 900, 115, 0),
             (4745, 4945, 750, 115, 0), (6000, 4945, 900, 115, 0), (4030, 8110, 115, 750, 0),
             (7745, 4000, 115, 900, 180)]
    windows = [(1700, 0, 1800, 230), (5845, 0, 1200, 230), (8460, 0, 1200, 230),
               (1200, 9060, 1800, 230), (4600, 9060, 600, 230), (7100, 9060, 1800, 230),
               (0, 1300, 230, 1200), (10260, 6300, 230, 1500)]
    if wrong:
        rooms |= {"KITCHEN": (5145, 230, 6795, 3830), "UTILITY": (6910, 230, 7745, 3830),
                  "LIVING ROOM": (230, 230, 5030, 3830), "TOILET 2": (4545, 7175, 5645, 9060),
                  "BED ROOM 1": (230, 5060, 4430, 9060)}
        rooms["TOILET 1"], rooms["BED ROOM 1"] = (4545, 5060, 5645, 7060), (230, 5060, 4430, 9060)
        doors[5] = (4430, 8110, 115, 750, 0)
        doors.append((6980, 3830, 700, 115, 180))
        windows = [(2100, 0, 900, 230), (5445, 0, 600, 230), (8760, 0, 600, 230),
                   (1700, 9060, 900, 230), (7100, 9060, 1200, 230)]
    x0, y0, x1, _ = rooms["STAIR"]
    low, step, run = y0 + 1150, 230 if wrong else 270, 900 if wrong else 1150
    return _drawn(t, rooms, doors, windows, (x0, x1, low, step, run), low + 2300)


def bungalow(upper=False) -> Truth:
    """A house with a living room, two floors of bedrooms and the stair at the back."""
    t = Truth(size=(9230, 11190))
    names = ["BED ROOM 2", "BED ROOM 3", "FAMILY LOUNGE", "BED ROOM 4", "TOILET 2"] if upper \
        else ["LIVING ROOM", "BED ROOM 1", "DINING", "KITCHEN", "TOILET 1"]
    rooms = dict(zip(names, [
        (230, 230, 4830, 4230), (4945, 230, 9000, 4230), (230, 4345, 6485, 6845),
        (230, 6960, 3830, 10960), (3945, 8960, 6485, 10960)])) | {
            "PASSAGE": (3945, 6960, 6485, 8845), "LOBBY": (6600, 4345, 9000, 6130),
            "STAIR": (6600, 6245, 9000, 10960)}
    doors = [(2600, 4230, 1000, 115, 0), (5200, 4230, 900, 115, 180), (1200, 6845, 900, 115, 0),
             (4400, 6845, 900, 115, 0), (4900, 8845, 750, 115, 0), (6485, 4800, 115, 900, 0),
             (7900, 6130, 900, 115, 180)]
    windows = [(1700, 0, 1800, 230), (6000, 0, 1800, 230), (9000, 1500, 230, 1200),
               (0, 1500, 230, 1200), (0, 4600, 230, 2000), (0, 8000, 230, 1800),
               (1200, 10960, 1200, 230), (4900, 10960, 600, 230), (7200, 10960, 1200, 230)]
    if not upper:
        doors.append((600, 0, 1000, 230, 0))
        windows[0] = (2400, 0, 1800, 230)
    x0, _, x1, y1 = rooms["STAIR"]
    return _drawn(t, rooms, doors, windows, (x0, x1, y1 - 1150 - 8 * 270, 270, 1150),
                  y1 - 1150 - 8 * 270 + 300)


def _drawn(t: Truth, rooms, doors, windows, stair, up) -> Truth:
    wide, high = t.size
    solid = box(0, 0, wide, high).difference(shapely.union_all([box(*r) for r in rooms.values()]))
    for x, y, w, h, *_ in [*doors, *windows]:
        solid = solid.difference(box(x, y, x + w, y + h))
    for part in getattr(solid, "geoms", [solid]):
        for ring in (part.exterior, *part.interiors):
            c = list(ring.coords)
            for a, b in zip(c, c[1:]):
                t.line("A-WALL", a, b)
    for x, y, w, h in windows:
        t.line("A-GLAZ", (x, y), (x + w, y), (x + w, y + h), (x, y + h), closed=True)
        t.line("A-GLAZ", *(((x, y + h / 2), (x + w, y + h / 2)) if w > h else
                           ((x + w / 2, y), (x + w / 2, y + h))))
    for x, y, w, h, turn in doors:
        r = max(w, h)
        if w > h:  # opens upwards, or downwards
            at, way = ((x, y + h), 1) if not turn else ((x, y), -1)
            t.line("A-DOOR", at, (x, at[1] + way * r))
            t.arc("A-DOOR", at, r, *((0, 90) if way > 0 else (270, 360)))
        else:
            at, way = ((x + w, y), 1) if not turn else ((x, y), -1)
            t.line("A-DOOR", at, (at[0] + way * r, y))
            t.arc("A-DOOR", at, r, *((0, 90) if way > 0 else (90, 180)))
    x0, x1, low, step, run = stair
    for n in range(9):
        t.line("A-OTHER", (x0, low + n * step), (x0 + run, low + n * step))
        t.line("A-OTHER", (x1 - run, low + n * step), (x1, low + n * step))
    t.text("A-ANNO-TEXT", (x1 - 700, up), 130, "UP")
    for name, (a, b, c, d) in rooms.items():
        x, y = (a + c) / 2 - 60 * len(name), (b + d) / 2 + (1500 if name == "STAIR" else 60)
        t.text("A-ANNO-TEXT", (x, y), 180, name)
        t.text("A-ANNO-TEXT", (x, y - 240), 130, f"{c - a} x {d - b}")
    chains(t, sorted({0, wide, *(v for r in rooms.values() for v in r[::2])}),
           sorted({0, high, *(v for r in rooms.values() for v in r[1::2])}))
    return t


PENS = {"A-WALL": (0.7, 0), "A-DOOR": (0.25, 0), "A-GLAZ": (0.25, 0), "A-OTHER": (0.18, 0),
        "A-PATT": (0.1, 0.5), "A-ANNO-DIMS": (0.13, 0), "A-ANNO-TEXT": (0.13, 0)}


def to_pdf(truth: Truth, ratio=100, layers=None, one_pen=False, digits=3, rotate=0,
           note="", chords=False, resize=1.0, hide=()) -> tuple[bytes, float, tuple]:
    """Return (pdf bytes, mm per point, page position of the plan origin)."""
    mm_per_pt = 25.4 / 72 * ratio / resize
    margin = 2600 / mm_per_pt
    page = (truth.size[0] / mm_per_pt + 2 * margin, truth.size[1] / mm_per_pt + 2 * margin)
    f = lambda v: f"{v:.{digits}f}"  # noqa: E731

    def at(p):
        return p[0] / mm_per_pt + margin, p[1] / mm_per_pt + margin

    def xy(p):
        return " ".join(f(v) for v in at(p))

    names = sorted({i[0] for i in truth.items})
    out = []
    for layer, kind, data in truth.items:
        width, gray = (0.25, 0) if one_pen else PENS[layer]
        if layers:
            out.append(f"/OC /L{names.index(layer)} BDC")
        out.append(f"{width} w {gray} G {gray} g")
        if kind == "poly":
            pts, closed = data
            out.append(f"{xy(pts[0])} m " + " ".join(f"{xy(p)} l" for p in pts[1:])
                       + (" s" if closed else " S"))
        elif kind == "arc":
            c, r, a0, a1 = data
            sweep = a1 - a0
            if chords:
                n = max(8, round(sweep / 5))
                pts = [(c[0] + r * math.cos(math.radians(a0 + sweep * i / n)),
                        c[1] + r * math.sin(math.radians(a0 + sweep * i / n)))
                       for i in range(n + 1)]
                out.append(f"{xy(pts[0])} m " + " ".join(f"{xy(p)} l" for p in pts[1:]) + " S")
            else:
                n = math.ceil(sweep / 90)
                step = math.radians(sweep / n)
                k = 4 / 3 * math.tan(step / 4)
                for i in range(n):
                    a, b = math.radians(a0) + i * step, math.radians(a0) + (i + 1) * step
                    p0 = (c[0] + r * math.cos(a), c[1] + r * math.sin(a))
                    p3 = (c[0] + r * math.cos(b), c[1] + r * math.sin(b))
                    p1 = (p0[0] - k * r * math.sin(a), p0[1] + k * r * math.cos(a))
                    p2 = (p3[0] + k * r * math.sin(b), p3[1] - k * r * math.cos(b))
                    if i == 0:
                        out.append(f"{xy(p0)} m")
                    out.append(f"{xy(p1)} {xy(p2)} {xy(p3)} c")
                out.append("S")
        else:
            p, h, s, rot = data
            size = h / 0.7 / mm_per_pt
            a = math.radians(rot)
            s = s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
            out.append(f"BT /F1 {f(size)} Tf {f(math.cos(a))} {f(math.sin(a))} {f(-math.sin(a))} "
                       f"{f(math.cos(a))} {xy(p)} Tm ({s}) Tj ET")
        if layers:
            out.append("EMC")
    if note:
        out.append(f"BT /F1 8 Tf 20 10 Td ({note}) Tj ET")
    stream = "\n".join(out).encode("latin-1")

    objects = [None, None, None, None, stream]
    ocgs = [f"<< /Type /OCG /Name ({(layers or {}).get(n, n)}) >>" for n in names] if layers else []
    refs = " ".join(f"{6 + i} 0 R" for i in range(len(ocgs)))
    off = " ".join(f"{6 + names.index(n)} 0 R" for n in hide)
    oc = f"/OCProperties << /OCGs [{refs}] /D << /Order [{refs}] /OFF [{off}] >> >>" if ocgs else ""
    props = " ".join(f"/L{i} {6 + i} 0 R" for i in range(len(ocgs)))
    objects[0] = f"<< /Type /Catalog /Pages 2 0 R {oc} >>"
    objects[1] = "<< /Type /Pages /Kids [3 0 R] /Count 1 >>"
    objects[2] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {f(page[0])} {f(page[1])}] "
                  f"/Rotate {rotate} /Contents 5 0 R /Resources << /Font << /F1 4 0 R >> "
                  f"/Properties << {props} >> >> >>")
    objects[3] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    body, offsets = b"%PDF-1.5\n", []
    for i, obj in enumerate([*objects, *ocgs], 1):
        offsets.append(len(body))
        if isinstance(obj, bytes):
            data = b"<< /Length %d >>\nstream\n" % len(obj) + obj + b"\nendstream"
        else:
            data = obj.encode("latin-1")
        body += b"%d 0 obj\n" % i + data + b"\nendobj\n"
    start = len(body)
    body += b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1)
    body += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    size = len(offsets) + 1
    body += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (size, start)
    return body, mm_per_pt, at((0, 0))
