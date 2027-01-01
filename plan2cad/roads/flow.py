"""Who drives and walks where: the movement diagram, and a workbook with every figure.

The workbook keeps what was seen in a video apart from what a simulation gave, on sheets that say
so. A figure that nobody measured stays empty.
"""

import io
import math

import ezdxf
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from ..boq import _print, _row, _safe, _widths
from . import access
from .design import Layout, movements
from .drawing import _Pen
from .observe import length
from .traffic import KINDS, PCU, flows

KIND = {"two_wheeler": "Two-wheelers", "auto": "Autos", "car": "Cars", "bus": "Buses",
        "truck": "Trucks"}
TURN = {"left": "Left", "straight": "Ahead", "right": "Right"}
COLOUR = {"left": (0.05, 0.55, 0.45), "straight": (0.07, 0.35, 0.76), "right": (0.78, 0.32, 0.08)}
PEN = {"left": 94, "straight": 5, "right": 30}
WIDEST = 12.0  # metres that the traffic of the busiest road takes in the diagram
ROOM = 1.2  # metres between two streams


def bands(plan: Layout, counts: list[dict]) -> list[dict]:
    """The streams of the diagram: from, to, turn, vehicles and car units an hour, the middle of
    the band in metres and its width. Every road's streams lie side by side, in the order in
    which they turn off, so none crosses another before the junction."""
    demand, moves = flows(plan, counts), movements(plan)
    units = {pair: sum(PCU[k] * n for k, n in kinds.items()) for pair, kinds in demand.items()}
    most = max([sum(u for (i, _), u in units.items() if i == arm) for arm in moves]
               + [sum(u for (_, j), u in units.items() if j == arm)
                  for arm in range(len(plan.arms))], default=0)
    if not most:
        return []
    scale = WIDEST / most
    # Work clockwise from each arm, even if a drawing has been mirrored.
    angle = [math.atan2(y, x) for x, y in (a.line.point(a.stop + 5) for a in plan.arms)]
    start, end = {}, {}
    for i, ways in moves.items():
        # From the median outwards: right turns, ahead, left turns.
        side = -plan.arms[i].median / 2 - ROOM
        for j, _ in sorted(ways, key=lambda pair: (angle[pair[0]] - angle[i]) % math.tau):
            wide = units[i, j] * scale
            start[i, j] = side - wide / 2
            side -= wide + ROOM
    for j in range(len(plan.arms)):
        side = plan.arms[j].median / 2 + ROOM
        # Who turns right into a road ends at its median.
        into = [i for i in sorted(moves, key=lambda i: (angle[j] - angle[i]) % math.tau)
                if (i, j) in units]
        for i in into:
            wide = units[i, j] * scale
            end[i, j] = side + wide / 2
            side += wide + ROOM
    out = []
    for i, ways in moves.items():
        a = plan.arms[i].line
        # Allocate the rounding remainder once per approach so its labels add up.
        totals = {j: sum(demand[i, j].values()) for j, _ in ways}
        labels = {j: math.floor(v) for j, v in totals.items()}
        spare = round(sum(totals.values())) - sum(labels.values())
        for j in sorted(totals, key=lambda j: labels[j] - totals[j])[:spare]:
            labels[j] += 1
        for j, kind in ways:
            b = plan.arms[j].line
            if not totals[j]:
                continue
            near_a, near_b = plan.arms[i].stop + 6, plan.arms[j].stop + 6
            far_a, far_b = near_a + 26, near_b + 26
            p, q = a.point(near_a, start[i, j]), b.point(near_b, end[i, j])
            (ux, uy), (vx, vy) = a.direction(near_a), b.direction(near_b)
            pull = 0.55 * math.dist(p, q)
            c = (p[0] - ux * pull, p[1] - uy * pull)
            d = (q[0] - vx * pull, q[1] - vy * pull)
            curve = [tuple((1 - t) ** 3 * p[k] + 3 * (1 - t) ** 2 * t * c[k]
                           + 3 * (1 - t) * t * t * d[k] + t ** 3 * q[k] for k in (0, 1))
                     for t in (n / 24 for n in range(25))]
            out.append({"from": i, "to": j, "turn": kind, "vehicles": labels[j],
                        "pcu": units[i, j], "width": max(units[i, j] * scale, 0.15),
                        "path": [a.point(far_a, start[i, j]), *curve, b.point(far_b, end[i, j])],
                        "label": a.point(far_a + 7, start[i, j])})
    return out


def _tip(band: dict) -> list:
    """The arrow head at the end of a stream."""
    (x0, y0), (x, y) = band["path"][-2:]
    size = math.dist((x0, y0), (x, y))
    ux, uy = (x - x0) / size, (y - y0) / size
    half, long = max(1.2, 0.5 * band["width"] + 0.7), max(2.4, 0.8 * band["width"] + 1.4)
    return [(x - uy * half, y + ux * half), (x + ux * long, y + uy * long),
            (x + uy * half, y - ux * half)]


def diagram(page, box: tuple, place: dict, plan: Layout, counts: list[dict]) -> None:
    """The movement diagram on a page of the report. ``box`` in millimetres."""
    x, y, w, h = box
    streams = bands(plan, counts)
    reach = max(a.stop for a in plan.arms) + 52
    k = min(w, h) / 2 / reach

    def at(p):
        return x + w / 2 + p[0] * k, y + h / 2 + p[1] * k

    page.clip(*box)
    page.path([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], closed=True,
              fill=(0.975, 0.975, 0.97), color=(0.86, 0.88, 0.9))
    for part in getattr(plan.road, "geoms", [plan.road]):
        page.path([at(p) for p in part.exterior.coords[:-1]], closed=True,
                  fill=(0.9, 0.91, 0.92), color=(0.8, 0.82, 0.84))
    for band in sorted(streams, key=lambda b: -b["width"]):
        page.path([at(p) for p in band["path"]], width=band["width"] * k,
                  color=COLOUR[band["turn"]])
        page.path([at(p) for p in _tip(band)], closed=True, fill=COLOUR[band["turn"]],
                  color=COLOUR[band["turn"]])
    page.unclip()
    for band in streams:
        px, py = at(band["label"])
        page.text((px, py - 0.9), str(band["vehicles"] or "<1"), 2.5, align="center",
                  color=COLOUR[band["turn"]])
    for n, arm in enumerate(plan.arms):
        px, py = at(arm.line.point(arm.stop + 47))
        page.text((px, py - 1.4), chr(65 + n), 4, align="center", color=(0.12, 0.14, 0.17))


def to_dxf(place: dict, plan: Layout, counts: list[dict], note: str) -> bytes:
    """The movement diagram in CAD, over the kerbs of the design, in metres."""
    doc = ezdxf.new("R2010", setup=["linetypes"])
    doc.header["$INSUNITS"], doc.header["$MEASUREMENT"] = 6, 1
    names = {"left": "FLOW-LEFT", "straight": "FLOW-AHEAD", "right": "FLOW-RIGHT"}
    for turn, layer in names.items():
        doc.layers.add(layer, color=PEN[turn])
    doc.layers.add("FLOW-KERB", color=8)
    doc.layers.add("FLOW-TEXT", color=7)
    pen = _Pen(doc)
    for part in getattr(plan.road, "geoms", [plan.road]):
        pen.line("FLOW-KERB", *list(part.exterior.coords)[:-1], closed=True)
    for band in bands(plan, counts):
        layer = names[band["turn"]]
        pen.line(layer, *band["path"], const_width=round(band["width"], 3))
        pen.space.add_solid([*_tip(band)[:2], _tip(band)[2], _tip(band)[2]],
                            dxfattribs={"layer": layer})
        pen.text(layer, str(band["vehicles"] or "<1"), band["label"], 2.0)
    for n, arm in enumerate(plan.arms):
        pen.text("FLOW-TEXT", f"{chr(65 + n)}: {arm.name}", arm.line.point(arm.stop + 50), 2.4)
    x0, y0, _, _ = plan.road.bounds
    lines = [f"Movement diagram: {place['name']}", "Vehicles an hour. The width of a stream is "
             f"its car units: {WIDEST:g} m for the busiest road.", note]
    for n, text in enumerate(lines):
        pen.space.add_text(text, height=2.0, dxfattribs={"layer": "FLOW-TEXT"}).set_placement(
            (x0, y0 - 6 - 3.6 * n))
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


# --------------------------------------------------------------------------- #
# The workbook
# --------------------------------------------------------------------------- #

SEEN = "SEEN in the video. Nothing on this sheet comes from a simulation."
MADE = "SIMULATED with SUMO. Use it to compare designs, not to promise a delay."
WHAT = {"flow": "Vehicles an hour", "rush": "Vehicles in 10 s while a queue drains",
        "stopped": "Standing time of a driver, s", "queue": "Queue exceeded 1/20 of the time, m"}


class _Sheet:
    """Rows one below the other, with a title and a line that says where the figures come from."""

    def __init__(self, book: Workbook, name: str, source: str, widths: list[float]) -> None:
        self.page = book.create_sheet(name)
        self.page["A1"], self.page["A2"] = name, source
        self.page["A1"].font = Font(size=14, bold=True)
        self.page["A2"].font = Font(bold=True, color="8A3B00")
        self.row = 4
        _widths(self.page, widths)
        _print(self.page)

    def add(self, values: list, bold: bool = False) -> None:
        _row(self.page, self.row, values, bold=bold)  # names went through ``_safe`` before
        self.row += 1

    def tell(self, text: str) -> None:
        cell = self.page.cell(self.row, 1, _safe(text))
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        self.page.merge_cells(start_row=self.row, start_column=1, end_row=self.row, end_column=6)
        self.page.row_dimensions[self.row].height = 15 * (1 + len(text) // 95)
        self.row += 1


def _road(place: dict, n: int) -> str:
    return _safe(f"{chr(65 + n)}: {place['arms'][n]['name']}")


def _seen(book: Workbook, place: dict, watched: dict) -> None:
    arms, roads = watched["arms"], watched["roads"]
    minutes = watched["seconds"] / 60
    sheet = _Sheet(book, "Counted", SEEN, [34, *[14] * 9])
    sheet.tell(f"{length(watched['seconds'])} of video. ± estimates sampling error assuming "
               "independent arrivals at a steady rate. It is unreliable for small counts or "
               "traffic in waves and excludes missed vehicles.")
    sheet.add(["Road", *KIND.values(), "All", "All in an hour", "±", "Car units an hour"], True)
    for arm, road in zip(arms, roads):
        kinds = [road["kinds"][k] for k in KINDS]
        n = sheet.row
        sheet.add([_road(place, arm), *kinds, f"=SUM(B{n}:F{n})", road["hour"], road["hour_off"],
                   round(sum(PCU[k] * road["kinds"][k] for k in KINDS) * 60 / minutes)])
    if watched.get("people"):
        sheet.row += 1
        sheet.add(["People walking over the road", "In the video", "In an hour", "±"], True)
        for arm, some in zip(arms, watched["people"]):
            sheet.add([_road(place, arm), some["walked"], some["hour"], some["hour_off"]])

    sheet = _Sheet(book, "Turns", SEEN, [34, 34, *[14] * 6])
    sheet.tell("Only vehicles that were followed from one line to another. The others are in the "
               "count but not here.")
    sheet.add(["From", "To", *KIND.values(), "All"], True)
    for i, row in enumerate(watched["pairs"]):
        for j, kinds in enumerate(row):
            if sum(kinds):
                n = sheet.row
                sheet.add([_road(place, arms[i]), _road(place, arms[j]), *kinds,
                           f"=SUM(C{n}:G{n})"])

    if watched["slots"]:
        sheet = _Sheet(book, "Every 5 minutes", SEEN, [16, *[20] * 7])
        sheet.add(["From minute", *(_road(place, a) for a in arms), "All"], True)
        last = chr(65 + len(arms))
        for slot in watched["slots"]:
            n = sheet.row
            sheet.add([slot["minute"], *map(sum, slot["roads"]), f"=SUM(B{n}:{last}{n})"])

    sheet = _Sheet(book, "Queues and waiting", SEEN, [34, 18, 14, 20, 20, 20, 22])
    rule = ("Standing means below 1.4 m/s." if watched["scaled"] else
            "Standing is estimated from movement relative to vehicle size.")
    sheet.tell(rule + " Standing time is all the time vehicles stood, "
               "shared among those that drove through. Who stood hidden behind others is missing, "
               "so the real time is somewhat longer.")
    if not watched["scaled"]:
        sheet.tell("The picture has no scale, so there are no lengths and no speeds: "
                   + (watched.get("why") or ""))
    sheet.add(["Road", "Standing on average", "±", "Standing time, s", "Queue, m",
               "Road in the picture, m", "Speed, km/h (85 of 100 are slower)"], True)
    for arm, road in zip(arms, roads):
        queue = road["queue"]
        sheet.add([_road(place, arm), road["standing"], road["standing_off"], road["stopped"],
                   f"more than {queue:.0f}" if road["beyond"] else queue, road["view"],
                   road["speed"]])
    signal = watched.get("signal")
    if signal:
        sheet.row += 1
        sheet.tell(f"The traffic repeats every {signal['cycle']:g} seconds, as at a signal.")
        sheet.add(["Road", "Starts at, s", "Drives for, s"], True)
        for arm, road in zip(arms, signal["roads"]):
            if road:
                sheet.add([_road(place, arm), road["start"], road["green"]])


def _fitted(book: Workbook, place: dict, fit: dict) -> None:
    sheet = _Sheet(book, "Seen and simulated", "SEEN in the video beside SIMULATED for the same "
                   "minutes.", [34, 40, 14, 14, 14, 18])
    sheet.tell(verdict(fit))
    for note in fit["notes"]:
        sheet.tell(note)
    sheet.add(["Road", "Figure", "Seen", "Simulated", "Apart", "Close enough"], True)
    for p in fit["pairs"]:
        sheet.add([_road(place, p["arm"]), WHAT[p["what"]], p["seen"], p["simulated"],
                   p["off"], "Yes" if p["good"] else "No"])
    sheet.tell("For flows, apart is the GEH figure, and below 5 is close enough. For the others "
               "it is the plain difference.")


def verdict(fit: dict) -> str:
    """In plain words, whether the simulation behaves like the road."""
    if not fit["pairs"]:
        return "The video shows too little traffic to test the simulation."
    close, all_ = sum(p["good"] for p in fit["pairs"]), len(fit["pairs"])
    where = ("on minutes of the video that were not used to set it" if fit["tested"]
             else "on the same minutes that set it, which proves less")
    text = f"Tested {where}: {close} of {all_} figures are close to what was seen. "
    return text + ("The simulation behaves like this road." if fit["good"] else
                   "The simulation does NOT behave like this road. Compare designs with care, "
                   "and check the count, the signal times and the road sizes.")


def _designs(book: Workbook, place: dict, options: list[dict], results: list[dict]) -> None:
    kind = {"signal": "Signal", "roundabout": "Roundabout", "none": "No control"}
    sheet = _Sheet(book, "Designs compared", MADE, [40, *[24] * len(options)])
    names = [_safe(o.get("name") or f"Option {n + 1}") for n, o in enumerate(options)]
    sheet.add(["", *names], True)
    sheet.add(["Control", *(kind[o["control"]] for o in options)])
    sheet.add(["Time lost by a driver, s", *(r["delay"] for r in results)])
    sheet.add(["Runs, s", *(", ".join(f"{v:g}" for v in r["runs"]) for r in results)])
    sheet.add(["Largest 95th percentile queue, m", *(r["queue"] for r in results)])
    sheet.add(["Vehicles that want to come through, an hour", *(r["wanted"] for r in results)])
    sheet.add(["Vehicles that get through, an hour",
               *(r["through"] for r in results)])
    sheet.add(["Too full", *("Yes" if r["overloaded"] else "No" for r in results)])
    if any("reserve" in r for r in results):
        sheet.add(["Copes with this much more traffic", *(reserve(r) for r in results)])
    for n, _ in enumerate(place["arms"]):
        late = [next((a["delay"] for a in r["arms"] if a["arm"] == n), None) for r in results]
        if any(v is not None for v in late):
            sheet.add([f"Time lost on {_road(place, n)}, s", *late])

    sheet = _Sheet(book, "Signal times", MADE, [28, 14, 44, 14])
    sheet.add(["Design", "Cycle, s", "Green for", "Green, s"], True)
    for name, result in zip(names, results):
        signal = result["signal"]
        for group, green in zip(*(signal["groups"], signal["greens"])) if signal else ():
            who: dict[int, list] = {}
            for m in group:
                who.setdefault(m["arm"], []).append(TURN[m["turn"]].lower())
            sheet.add([name, signal["cycle"],
                       "; ".join(f"{chr(65 + a)} {', '.join(t)}" for a, t in who.items()), green])
        if signal and signal.get("walk"):
            sheet.add([name, signal["cycle"], "People on foot, over every road",
                       signal["walk"]])

    sheet = _Sheet(book, "On foot", "MEASURED on the designs and worked out from their signals, "
                   f"for people who walk {access.WALK:g} m a second.", [28, 34, 16, 18, 16, 60])
    sheet.add(["Design", "Road", "Kerb to kerb, m", "In one go, m", "Wait, s", "In words"], True)
    for name, option, result in zip(names, options, results):
        for row in result.get("walking", []):
            sheet.add([name, _road(place, row["arm"]), row["width"], row["stretch"],
                       row["wait"], access.words(row, option["control"])])


def reserve(result: dict) -> str:
    """How much more traffic a design copes with, in a word or two."""
    more = result.get("reserve")
    if result["overloaded"]:
        return "none, it is too full"
    if more is None:
        return "not tested"
    return "none to speak of" if not more else f"{'at least ' if more >= 1 else ''}{more:.0%}"


def workbook(place: dict, options: list[dict], results: list[dict],
             counts: list[dict], source: str, watched: dict | None = None,
             fit: dict | None = None, date: str = "") -> bytes:
    """Every figure in Excel. ``source`` says where the traffic comes from."""
    book = Workbook()
    page = book.active
    page.title = "Traffic used"
    page["A1"] = _safe(place["name"])
    page["A1"].font = Font(size=14, bold=True)
    page["A2"] = source + (f" {date}" if date else "")
    page["A2"].font = Font(bold=True, color="8A3B00")
    _row(page, 4, ["Road", *KIND.values(), "All", "Left, %", "Ahead, %", "Right, %"], bold=True)
    for n, (arm, c) in enumerate(zip(place["arms"], counts)):
        if not arm["lanes_in"]:
            continue
        row = 5 + n
        _row(page, row, [_road(place, n), *(c[k] for k in KINDS),
                         f"=SUM(B{row}:F{row})", c["left"], c["straight"], c["right"]])
    page.cell(6 + len(counts), 1, "Vehicles an hour, as the designs were tested with.")
    _widths(page, [38, *[14] * 9])
    _print(page)
    if watched:
        _seen(book, place, watched)
    if fit:
        _fitted(book, place, fit)
    if results:
        _designs(book, place, options, results)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()
