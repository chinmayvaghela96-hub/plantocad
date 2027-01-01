"""Measured CAD drawing (DXF, in metres) of one junction option."""

import io
import math

import ezdxf
from ezdxf.enums import MTextEntityAlignment, TextEntityAlignment

from ..model import DrawingError
from . import design
from .design import EXTRA_LENGTH, RING_WIDTH, SETBACK, TAPER, ZEBRA, Layout

KERB, MEDIAN, FOOT, LANE = "R-KERB", "R-MEDIAN", "R-FOOTPATH", "R-LANE"
STOP, CROSS, ARROW, CENTRE = "R-STOP", "R-ZEBRA", "R-ARROW", "R-CENTRE"
DIM, TEXT, SHEET, BUILDING = "R-DIM", "R-TEXT", "R-SHEET", "R-BUILDING"
LAYERS = {KERB: 7, MEDIAN: 3, FOOT: 8, LANE: 4, STOP: 1, CROSS: 7, ARROW: 4, CENTRE: 8,
          DIM: 1, TEXT: 2, SHEET: 7, BUILDING: 9}
H = 1.0  # text height in metres: 2 mm on a 1:500 print


def with_arcs(points: list) -> list[tuple[float, float, float]]:
    """Turn runs of short chords back into true arcs, as (x, y, bulge) vertices."""
    if len(points) < 2:
        return [(*p[:2], 0.0) for p in points]
    closed = math.dist(points[0], points[-1]) < 1e-6
    pts = [tuple(p[:2]) for p in points[:-1]] if closed else [tuple(p[:2]) for p in points]
    n = len(pts)

    def circle(i):
        if not closed and (i == 0 or i == n - 1):
            return None
        (ax, ay), (bx, by), (cx, cy) = pts[i - 1], pts[i], pts[(i + 1) % n]
        # Work relative to the middle point to avoid subtracting survey coordinates squared.
        ax, ay, cx, cy = ax - bx, ay - by, cx - bx, cy - by
        d = 2 * (ay * cx - ax * cy)
        if abs(d) < 1e-6 or max(math.dist(pts[i - 1], pts[i]),
                                math.dist(pts[i], pts[(i + 1) % n])) > 3:
            return None
        a, c = ax * ax + ay * ay, cx * cx + cy * cy
        x = bx + (c * ay - a * cy) / d
        y = by + (a * cx - c * ax) / d
        r = math.dist((x, y), (bx, by))
        return (x, y, r) if r < 200 else None

    round_ = [circle(i) for i in range(n)]

    def same(p, q):
        return p and q and math.dist(p[:2], q[:2]) < 0.02 * p[2] and abs(p[2] - q[2]) < 0.02 * p[2]

    # Begin at a vertex where no arc passes through, so that no run is cut in two.
    start = next((i for i in range(n) if not round_[i]), 0) if closed else 0
    order = [(start + i) % n for i in range(n)] + ([start] if closed else [])
    out, k = [], 0
    while k < len(order):
        i = order[k]
        m = k + 1
        while m < len(order) - 1 and round_[order[m]] and (
            m == k + 1 or same(round_[order[m]], round_[order[k + 1]])
        ):
            m += 1
        if closed and k == 0 and m == n and n >= 8:
            # A single DXF bulge cannot join a point to itself. Use two arcs.
            m = n // 2
        if m - k >= 4 and not (closed and k == 0 and m == n):
            x, y, r = round_[order[k + 1]]
            a, b = pts[i], pts[order[m]]
            mid = pts[order[(k + m) // 2]]
            turn = (mid[0] - a[0]) * (b[1] - mid[1]) - (mid[1] - a[1]) * (b[0] - mid[0])
            t0, t1 = math.atan2(a[1] - y, a[0] - x), math.atan2(b[1] - y, b[0] - x)
            sweep = (t1 - t0) % (2 * math.pi) if turn > 0 else -((t0 - t1) % (2 * math.pi))
            out.append((*a, math.tan(sweep / 4)))
            k = m
        else:
            out.append((*pts[i], 0.0))
            k += 1
    return out[:-1] if closed else out


def utm(lat: float, lon: float) -> tuple[str, float, float]:
    """WGS84 position on the UTM grid that surveyors use: zone, easting and northing."""
    if not (isinstance(lat, (int, float)) and -80 <= lat <= 84
            and isinstance(lon, (int, float)) and -180 <= lon <= 180):
        raise DrawingError("Give a latitude from -80 to 84 and longitude from -180 to 180.")
    zone = min(60, int((lon + 180) // 6) + 1)
    a, f = 6378137.0, 1 / 298.257223563
    e2 = f * (2 - f)
    p, m = math.radians(lat), math.radians(lon - (zone * 6 - 183))
    n = a / math.sqrt(1 - e2 * math.sin(p) ** 2)
    t, c = math.tan(p) ** 2, e2 / (1 - e2) * math.cos(p) ** 2
    q = math.cos(p) * m
    arc = a * ((1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256) * p
               - (3 * e2 / 8 + 3 * e2**2 / 32 + 45 * e2**3 / 1024) * math.sin(2 * p)
               + (15 * e2**2 / 256 + 45 * e2**3 / 1024) * math.sin(4 * p)
               - 35 * e2**3 / 3072 * math.sin(6 * p))
    ep = e2 / (1 - e2)
    east = 500000 + 0.9996 * n * (
        q + (1 - t + c) * q**3 / 6 + (5 - 18 * t + t * t + 72 * c - 58 * ep) * q**5 / 120)
    north = 0.9996 * (arc + n * math.tan(p) * (
        q * q / 2 + (5 - t + 9 * c + 4 * c * c) * q**4 / 24
        + (61 - 58 * t + t * t + 600 * c - 330 * ep) * q**6 / 720))
    return f"{zone}{'N' if lat >= 0 else 'S'}", east, north + (0 if lat >= 0 else 1e7)


class _Pen:
    def __init__(self, doc) -> None:
        self.space = doc.modelspace()

    def line(self, layer, *points, closed=False, curved=False, **more) -> None:
        points = with_arcs(points) if curved else [(*p[:2], 0.0) for p in points]
        self.space.add_lwpolyline(points, format="xyb", close=closed,
                                  dxfattribs={"layer": layer, **more})

    def text(self, layer, value, at, height=H, turn=0.0,
             align=TextEntityAlignment.MIDDLE_CENTER) -> None:
        self.space.add_text(value, height=height, rotation=turn, dxfattribs={"layer": layer}) \
            .set_placement(at, align=align)

    def dim(self, a, b, base, text="<>") -> None:
        angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        if not -90.01 < angle <= 90:  # read from the bottom or the right
            a, b, angle = b, a, angle - 180 if angle > 0 else angle + 180
        self.space.add_linear_dim(base=base, p1=a, p2=b, angle=angle, text=text, dimstyle="ROAD",
                                  dxfattribs={"layer": DIM}).render()


def build(place: dict, option: dict, plan: Layout, result: dict | None,
          counts: list[dict] | None, invented: bool = False) -> bytes:
    doc = ezdxf.new("R2010", setup=["linetypes"])
    doc.header["$INSUNITS"], doc.header["$MEASUREMENT"] = 6, 1
    for name, color in LAYERS.items():
        doc.layers.add(name, color=color)
    doc.layers.get(CENTRE).dxf.linetype = "CENTER"
    doc.header["$LTSCALE"] = 0.1
    style = doc.dimstyles.new("ROAD")
    style.dxf.dimtxt, style.dxf.dimasz, style.dxf.dimtsz = 0.9 * H, 0.6 * H, 0.45 * H
    style.dxf.dimexo, style.dxf.dimexe, style.dxf.dimgap = 0.3, 0.5, 0.35
    style.dxf.dimtad, style.dxf.dimtih, style.dxf.dimtoh = 1, 0, 0
    style.dxf.dimdec, style.dxf.dimzin, style.dxf.dimscale = 2, 0, 1
    style.dxf.dimdsep = ord(".")
    style.dxf.dimclrd = style.dxf.dimclre = style.dxf.dimclrt = 0
    pen = _Pen(doc)

    # ---- the road ----
    for shape in place["buildings"]:
        pen.line(BUILDING, *(shape[:-1] if shape and shape[0] == shape[-1] else shape), closed=True)
    for ring in design.rings(plan.road):
        pen.line(KERB, *ring, closed=True, curved=True)
    for ring in design.rings(plan.footpaths):
        pen.line(FOOT, *ring, closed=True, curved=True)
    for shape in plan.medians:
        pen.line(MEDIAN, *list(shape.exterior.coords)[:-1], closed=True)
    paint = design.markings(plan)
    for line in paint["lanes"]:
        pen.line(LANE, *line, linetype="DASHED", ltscale=30)
    for line in paint["stops"]:
        pen.line(STOP, *line, const_width=0.3)
    for bar in paint["zebra"]:
        pen.line(CROSS, *bar, closed=True)
    for arrow in paint["arrows"]:
        _arrow(pen, arrow)
    for arm in plan.arms:
        pen.line(CENTRE, *[arm.line.point(d) for d in arm.line.stations(0, arm.line.drawn)])
    if plan.control == "roundabout":
        pen.space.add_circle((0, 0), plan.island, dxfattribs={"layer": KERB})
        for n in range(1, plan.ring_lanes):
            pen.space.add_circle((0, 0), plan.island + n * RING_WIDTH, dxfattribs={
                "layer": LANE, "linetype": "DASHED", "ltscale": 30})

    # ---- sizes ----
    for number, arm in enumerate(plan.arms):
        _arm_sizes(pen, arm)
        end = arm.line.drawn
        across = arm.outer_out(end) + arm.footpath + 5
        spot = arm.line.point(end - 25, across)
        ux, uy = arm.line.direction(end - 25)
        turn = math.degrees(math.atan2(uy, ux))
        turn = turn - 180 if turn > 90 else turn + 180 if turn <= -90 else turn
        pen.text(TEXT, f"{chr(65 + number)}: {arm.name} ({arm.side})", spot, 1.6 * H, turn)
    _corners(pen, plan)
    if plan.control == "roundabout":
        r = plan.island
        pen.space.add_radius_dim(center=(0, 0), radius=r, angle=20, dimstyle="ROAD",
                                 dxfattribs={"layer": DIM}).render()
        # Along an arm, clear of the corner sizes.
        ux, uy = plan.arms[-1].line.direction(plan.ring)
        pen.dim((r * ux, r * uy), (plan.ring * ux, plan.ring * uy), (0, 0))

    # ---- sheet ----
    x0, y0, x1, y1 = plan.road.bounds
    _sheet(pen, place, option, plan, result, counts, invented, x1 + 25, y1)
    pen.line(SHEET, (x0 - 12, y1), (x0 - 12, y1 - 9))
    pen.line(SHEET, (x0 - 14, y1 - 3), (x0 - 12, y1), (x0 - 10, y1 - 3))
    pen.text(SHEET, "N", (x0 - 12, y1 + 2), 2 * H)

    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _arrow(pen: _Pen, arrow: dict) -> None:
    (x, y), (ux, uy) = arrow["at"], arrow["way"]

    def at(f, s):  # forward and to the left of the driving direction
        return x + ux * f - uy * s, y + uy * f + ux * s

    pen.line(ARROW, at(-2, 0), at(0, 0))
    for turn in arrow["turns"]:
        if turn == "straight":
            pen.line(ARROW, at(0, 0), at(2, 0))
            pen.line(ARROW, at(1.3, 0.35), at(2, 0), at(1.3, -0.35))
        else:
            s = 1 if turn == "left" else -1
            pen.line(ARROW, at(0, 0), at(0.6, 0), at(0.6, s * 1.1))
            pen.line(ARROW, at(0.95, s * 0.55), at(0.6, s * 1.1), at(0.25, s * 0.55))


def _arm_sizes(pen: _Pen, arm) -> None:
    line, half = arm.line, arm.median / 2

    def across(d, base):
        """One row of widths over the whole road, and its total."""
        left, right = arm.outer_out(d), -arm.outer_in(d)
        stops = [left + arm.footpath, left, half, -half, right, right - arm.footpath]
        row = line.point(base)
        for a, b in zip(stops, stops[1:]):
            if a - b > 0.05:
                pen.dim(line.point(d, a), line.point(d, b), row)
        pen.dim(line.point(d, stops[0]), line.point(d, stops[-1]), line.point(base + 3))

    across(arm.stop + 16, arm.stop + 16)
    if arm.extra:
        across(min(arm.stop + EXTRA_LENGTH + TAPER + 8, line.drawn - 6),
               min(arm.stop + EXTRA_LENGTH + TAPER + 8, line.drawn - 6))
        side = -arm.outer_in(arm.stop) - arm.footpath - 3
        for a, b in ((arm.stop, arm.stop + EXTRA_LENGTH),
                     (arm.stop + EXTRA_LENGTH, arm.stop + EXTRA_LENGTH + TAPER)):
            p, q = line.point(a, side), line.point(b, side)
            pen.dim(p, q, p, f"{b - a:.2f} {'EXTRA LANE' if a == arm.stop else 'TAPER'}")
    side = arm.outer_out(arm.stop) + arm.footpath + 2.5
    near = arm.mouth + SETBACK
    at = line.straight(near + ZEBRA / 2)
    pen.dim(at(near, side), at(near + ZEBRA, side), at(near, side))
    if arm.lanes_in:
        pen.dim(at(near + ZEBRA, side), at(arm.stop, side), at(near, side + 2.5))


def _corners(pen: _Pen, plan: Layout) -> None:
    """Radius of every rounded kerb corner, taken from the drawn arc itself."""
    for ring in design.rings(plan.road):
        path = with_arcs(ring)
        for (x0, y0, bulge), (x1, y1, _) in zip(path, path[1:] + path[:1]):
            angle = 4 * math.atan(bulge)
            size = math.dist((x0, y0), (x1, y1))
            if abs(angle) < 0.35 or size < 1:
                continue
            radius = size / 2 / abs(math.sin(angle / 2))
            if abs(radius - plan.corner) > 0.05:
                continue
            h = size / 2 / math.tan(angle / 2)
            cx = (x0 + x1) / 2 - (y1 - y0) / size * h
            cy = (y0 + y1) / 2 + (x1 - x0) / size * h
            mid = math.degrees(math.atan2((y0 + y1) / 2 - cy, (x0 + x1) / 2 - cx))
            pen.space.add_radius_dim(center=(cx, cy), radius=radius, angle=mid, dimstyle="ROAD",
                                     dxfattribs={"layer": DIM}).render()


def _table(pen: _Pen, title: str, rows: list[list[str]], x: float, y: float) -> float:
    """Draw a table and return the height below it."""
    widths = [max(len(str(r[i])) for r in rows) * 0.92 * H + 1.6 for i in range(len(rows[0]))]
    tall = 2.2 * H
    pen.text(SHEET, title, (x, y), 1.3 * H, align=TextEntityAlignment.BOTTOM_LEFT)
    y -= 0.8
    for n in range(len(rows) + 1):
        pen.line(SHEET, (x, y - n * tall), (x + sum(widths), y - n * tall))
    edge = x
    for i, width in enumerate([*widths, 0]):
        pen.line(SHEET, (edge, y), (edge, y - len(rows) * tall))
        if i < len(widths):
            for n, row in enumerate(rows):
                pen.text(SHEET, str(row[i]), (edge + width / 2, y - (n + 0.5) * tall))
        edge += width
    return y - len(rows) * tall - 5


def _sheet(pen, place, option, plan, result, counts, invented, x, y) -> None:
    pen.text(SHEET, place["name"].upper(), (x, y - 2), 3 * H, align=TextEntityAlignment.LEFT)
    pen.text(SHEET, f"OPTION {option.get('name', '')}".upper(), (x, y - 6), 1.8 * H,
             align=TextEntityAlignment.LEFT)
    pen.text(SHEET, "CONCEPT ONLY - NOT FOR CONSTRUCTION", (x, y - 9.5), 1.5 * H,
             align=TextEntityAlignment.LEFT)
    y -= 15
    rows = [["ARM", "ROAD", "LANES IN", "LANES OUT", "LANE", "MEDIAN", "FOOTPATH"]]
    for n, arm in enumerate(plan.arms):
        lanes = f"{arm.lanes_in}+{arm.extra}" if arm.extra else str(arm.lanes_in)
        rows.append([chr(65 + n), arm.name[:28], lanes, str(arm.lanes_out),
                     f"{arm.lane_width:.2f}", f"{arm.median:.2f}", f"{arm.footpath:.2f}"])
    y = _table(pen, "ROAD SIZES (METRES)", rows, x, y)

    for n, arm in enumerate(plan.arms):  # cross-sections, twice as large as the plan
        y = _section(pen, chr(65 + n), arm, x, y)

    if counts:
        rows = [["ARM", "TWO-WHEELER", "AUTO", "CAR", "BUS", "TRUCK", "LEFT %", "STRAIGHT %",
                 "RIGHT %"]]
        for n, (arm, c) in enumerate(zip(plan.arms, counts)):
            if arm.lanes_in:
                rows.append([chr(65 + n), *(f"{c.get(k, 0):g}" for k in (
                    "two_wheeler", "auto", "car", "bus", "truck", "left", "straight", "right"))])
        title = "INVENTED SAMPLE TRAFFIC, NOT COUNTED" if invented else "TRAFFIC USED"
        y = _table(pen, f"{title} (VEHICLES PER HOUR)", rows, x, y)
    if result and result.get("signal"):
        names = {"left": "L", "straight": "S", "right": "R"}
        rows = [["PHASE", "GREEN FOR", "SECONDS"]]
        for n, (group, green) in enumerate(
                zip(result["signal"]["groups"], result["signal"]["greens"]), 1):
            who: dict[int, str] = {}
            for g in group:
                who[g["arm"]] = who.get(g["arm"], "") + names[g["turn"]]
            rows.append([str(n), "  ".join(f"{chr(65 + a)}:{t}" for a, t in who.items()),
                         f"{green:g}"])
        if result["signal"].get("walk"):
            rows.append(["WALK", "WALK THEN 2 S ALL RED", f"{result['signal']['walk']:g}"])
        y = _table(pen, f"SIGNAL, {result['signal']['cycle']} S CYCLE (3 S YELLOW, 2 S ALL RED)",
                   rows, x, y)
    if result:
        rows = [["ARM", "AVERAGE DELAY (S)", "LONG QUEUE (M)"]]
        for a in result["arms"]:
            rows.append([chr(65 + a["arm"]), f"{a['delay']:.0f}", str(a["queue"])])
        y = _table(pen, "SIMULATED (FOR COMPARING OPTIONS ONLY)", rows, x, y)

    zone, east, north = utm(place["lat"], place["lon"])
    known = sorted({v for arm in place["arms"] for v in arm.get("assumed", [])})
    notes = [
        "1. All sizes are in metres. North is up.",
        f"2. Drawing point 0,0 is latitude {place['lat']:.6f}, longitude {place['lon']:.6f} "
        f"(WGS84), UTM {zone} E {east:.1f} N {north:.1f}. The map can be several metres off.",
        "3. Road lines come from a public map, not from a survey. Survey the site, and have an "
        "engineer check the design against the IRC codes, before any construction.",
    ]
    if known:
        notes.append(f"4. Not in the map and assumed unless corrected by the user: "
                     f"{', '.join(known)}.")
    notes.append("Map data (c) OpenStreetMap contributors, ODbL.")
    text = pen.space.add_mtext("\\P".join(notes), dxfattribs={
        "layer": SHEET, "char_height": H, "width": 78})
    text.set_location((x, y + 2), attachment_point=MTextEntityAlignment.TOP_LEFT)


def _section(pen: _Pen, letter: str, arm, x: float, y: float) -> float:
    """Typical cross-section away from the junction, looking outwards."""
    s, kerb = 2.0, 0.30  # drawn twice as large; the kerb is 150 mm high
    parts = [("FOOTPATH", arm.footpath, kerb), ("OUT", arm.lane_width * arm.lanes_out, 0),
             ("MEDIAN", arm.median, kerb), ("IN", arm.lane_width * arm.lanes_in, 0),
             ("FOOTPATH", arm.footpath, kerb)]
    pen.text(SHEET, f"SECTION {letter}-{letter}, LOOKING AWAY FROM THE JUNCTION (2X)", (x, y),
             1.3 * H, align=TextEntityAlignment.BOTTOM_LEFT)
    y -= 4
    at, outline = x, [(x, y)]
    for name, width, level in parts:
        if width < 0.05:
            continue
        outline += [(at, y + level), (at + width * s, y + level)]
        pen.dim((at, y), (at + width * s, y), (at, y - 3), f"{width:.2f}")
        if width * s > 0.7 * H * len(name):
            pen.text(SHEET, name, (at + width * s / 2, y + 1.3), 0.8 * H)
        at += width * s
    outline.append((at, y))
    pen.line(KERB, *outline)
    pen.dim((x, y), (at, y), (x, y - 5.5), f"{(at - x) / s:.2f}")
    return y - 11
