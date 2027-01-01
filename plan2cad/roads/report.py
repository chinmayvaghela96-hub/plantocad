"""The report a client gets: the junction today, what is wrong, the new design and the proof."""

import math

import shapely

from .. import boq
from ..pdf_writer import Page, text_width, write
from . import design, flow, traffic
from .observe import length

W, H = 420.0, 297.0  # A3, millimetres
EDGE = 14.0
GREY, SOFT, INK = (0.45, 0.48, 0.52), (0.86, 0.88, 0.9), (0.12, 0.14, 0.17)
ROAD, WALK, HOUSE = (0.36, 0.38, 0.42), (0.86, 0.83, 0.76), (0.93, 0.93, 0.94)
GREEN, WHITE, ACCENT = (0.62, 0.76, 0.55), (1, 1, 1), (0.07, 0.35, 0.76)
CONTROL = {"signal": "Signal", "roundabout": "Roundabout", "none": "No control"}


def _wrap(text: str, size: float, wide: float) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        more = f"{line} {word}".strip()
        if line and text_width(more, size) > wide:
            lines.append(line)
            line = word
        else:
            line = more
    return [*lines, line] if line else lines


def _paragraph(page: Page, x: float, y: float, text: str, wide: float, size: float = 2.6,
               color=INK, mark: str = "") -> float:
    for n, line in enumerate(_wrap(text, size, wide - (4 if mark else 0))):
        if mark and not n:
            page.text((x, y), mark, size, color=ACCENT)
        page.text((x + (4 if mark else 0), y), line, size, color=color)
        y -= size * 1.75
    return y - size * 0.5


def _head(page: Page, title: str, place: str, number: int, total: int, date: str) -> None:
    page.path([(0, H - 22), (W, H - 22), (W, H), (0, H)], closed=True, fill=ACCENT, color=ACCENT)
    page.text((EDGE, H - 14.5), title, 5, color=WHITE)
    page.text((W - EDGE - text_width(place, 3), H - 13.5), place, 3, color=WHITE)
    foot = f"{date + '    ' if date else ''}Page {number} of {total}"
    page.text((W - EDGE - text_width(foot, 2.2), 7), foot, 2.2, color=GREY)
    page.text((EDGE, 7), "Map data: OpenStreetMap contributors. Concept from a public map, not a "
                         "survey. A traffic engineer must check it before construction.", 2.2,
              color=GREY)


def _drawing(page: Page, place: dict, plan: design.Layout, box, view) -> None:
    """The junction from above inside ``box``; ``view`` is the ground shown, in metres."""
    x, y, w, h = box
    x0, y0, x1, y1 = view
    k = min(w / (x1 - x0), h / (y1 - y0))
    ox, oy = x + w / 2 - k * (x0 + x1) / 2, y + h / 2 - k * (y0 + y1) / 2

    def at(points):
        return [(ox + k * p[0], oy + k * p[1]) for p in points]

    def area(shape, fill, line=None):
        for part in getattr(shape, "geoms", [shape]):
            if part.geom_type == "Polygon" and not part.is_empty:
                page.path(at(part.exterior.coords[:-1]), closed=True, fill=fill,
                          color=line or fill, width=0.12)

    page.clip(*box)
    page.path([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], closed=True,
              fill=(0.975, 0.975, 0.97), color=SOFT)
    for house in place["buildings"]:
        page.path(at(house), closed=True, fill=HOUSE, color=(0.8, 0.81, 0.83), width=0.12)
    # Footpaths may close around the road, so the road is painted over them.
    area(shapely.union_all([plan.footpaths, plan.road]), WALK)
    area(plan.road, ROAD)
    for shape in plan.medians:
        area(shape, GREEN)
    if plan.control == "roundabout":
        area(shapely.Point(0, 0).buffer(plan.island), GREEN)
        for n in range(1, plan.ring_lanes):
            ring = shapely.Point(0, 0).buffer(plan.island + n * design.RING_WIDTH).exterior
            page.path(at(ring.coords), color=WHITE, width=0.12 * max(k, 1), dash=(3 * k, 4.5 * k))
    paint = design.markings(plan)
    for line in paint["lanes"]:
        page.path(at(line), color=WHITE, width=max(0.1, 0.12 * k), dash=(3 * k, 4.5 * k))
    for line in paint["stops"]:
        page.path(at(line), color=WHITE, width=max(0.15, 0.3 * k))
    for bar in paint["zebra"]:
        page.path(at(bar), closed=True, fill=WHITE, color=WHITE, width=0.02)
    for house in design.conflicts(plan, place["buildings"]):
        page.path(at(house["outline"]), closed=True, fill=(0.93, 0.5, 0.45),
                  color=(0.7, 0.15, 0.1), width=0.3)
    page.unclip()
    for n, arm in enumerate(plan.arms):
        # The letter sits on the road where it leaves the picture.
        far = arm.line.drawn
        while far > arm.stop + 5:
            px, py = at([arm.line.point(far)])[0]
            clear = not (px > x + w - 20 and py > y + h - 24 or px < x + w / 3 + 8 and py < y + 16)
            if clear and x + 5 < px < x + w - 5 and y + 5 < py < y + h - 5:
                break
            far -= 2
        px, py = at([arm.line.point(far)])[0]
        disc = [(px + 3.4 * math.cos(a / 8 * math.pi), py + 3.4 * math.sin(a / 8 * math.pi))
                for a in range(16)]
        page.path(disc, closed=True, fill=WHITE, color=ACCENT, width=0.4)
        page.text((px, py), chr(65 + n), 3, align="center", color=ACCENT)
    metres = next(m for m in (100, 50, 20, 10, 5) if m * k < w / 3)
    for px, py, wide, high in ((x + 2, y + 2, metres * k + 6, 9), (x + w - 14, y + h - 19, 12, 17)):
        page.path([(px, py), (px + wide, py), (px + wide, py + high), (px, py + high)],
                  closed=True, fill=WHITE, color=SOFT, width=0.12)
    page.path([(x + 5, y + 5), (x + 5 + metres * k, y + 5)], width=0.6)
    page.text((x + 5, y + 7), f"{metres} m", 2.4)
    nx, ny = x + w - 8, y + h - 16
    page.path([(nx, ny), (nx, ny + 9)], width=0.4)
    page.path([(nx - 1.8, ny + 5.5), (nx, ny + 9), (nx + 1.8, ny + 5.5)], width=0.4)
    page.text((nx, ny + 12), "N", 3, align="center")


def _on_foot(result: dict) -> str:
    """The worst crossing of a design for somebody who walks."""
    rows = result.get("walking") or []
    if not result["signal"]:
        return "until there is a gap"
    if not rows:
        return "not assessed"
    if any(r["wait"] is None for r in rows):
        return "never long enough"
    text = str(max(r["wait"] for r in rows))
    return text if all(r["free"] for r in rows) else text + ", with turning traffic"


def _through(result: dict) -> str:
    """Exits can include vehicles waiting at the start of the counting period."""
    return str(result["through"])


def _numbers(page: Page, x: float, y: float, wide: float, result: dict) -> float:
    """The three figures that matter, big."""
    late = result["delay"]
    shown = [("over 300 s" if late > 300 else f"{late:.0f} s", "lost by a driver"),
             (f"{result['queue']} m", "largest 95th percentile queue"),
             (_through(result), f"exits per hour, {result['wanted']} requested")]
    step = wide / 3
    for n, (big, small) in enumerate(shown):
        page.text((x + n * step, y - 6), big, 5.5, color=ACCENT)
        _paragraph(page, x + n * step, y - 11.5, small, step - 3, 2.3, GREY)
    return y - 26


def _table(page: Page, x: float, y: float, widths: list[float], rows: list[list[str]],
           best: int | None = None) -> float:
    for n, row in enumerate(rows):
        lines = [_wrap(str(v), 2.5, w - 3) or [""] for v, w in zip(row, widths)]
        high = 4.4 * max(map(len, lines)) + 2.6
        if not n:
            page.path([(x, y), (x + sum(widths), y), (x + sum(widths), y - high), (x, y - high)],
                      closed=True, fill=(0.93, 0.95, 0.95), color=(0.93, 0.95, 0.95))
        at = x
        for c, (cell, w) in enumerate(zip(lines, widths)):
            for i, line in enumerate(cell):
                page.text((at + 1.5, y - 4.4 - 4.4 * i), line, 2.5,
                          color=ACCENT if best is not None and c == best else INK)
            at += w
        y -= high
        page.path([(x, y), (x + sum(widths), y)], width=0.12, color=SOFT)
    return y


def build(place: dict, options: list[dict], results: list[dict], flaws: list[str],
          changes: list[list[str]], counts: list[dict], chosen: int, sample: bool,
          title: str = "", date: str = "", years: int = 0, growth: float = 0,
          watched: dict | None = None, fit: dict | None = None) -> bytes:
    """``options[0]`` is today; ``chosen`` is the design that is proposed. ``watched`` is what a
    video showed and ``fit`` how the simulation compares with it."""
    plans = [design.layout(place["arms"], o) for o in options]
    now, new = plans[0], plans[chosen]
    title = title or "Junction improvement report"
    name = place["name"] if len(place["name"]) < 70 else place["name"][:67] + "..."
    total, side = 5 + bool(watched), 128.0
    # Both pictures show the same ground at the same scale.
    reach = max(a.stop for p in (now, new) for a in p.arms) + 32
    left = (EDGE, 16.0, W - 2 * EDGE - side - 8, H - 46.0)
    ratio = left[2] / left[3]
    view = (-reach * ratio, -reach, reach * ratio, reach)
    x = W - EDGE - side

    def sheet(number, head, text):
        page = Page(W, H)
        _head(page, title, name, number, total, date)
        page.text((x if number < 3 else EDGE, H - 33), head, 4.4, color=ACCENT)
        return page, _paragraph(page, x if number < 3 else EDGE, H - 40, text,
                                side if number < 3 else W - 2 * EDGE, 2.6, GREY) - 2

    pages = []
    page, y = sheet(1, "The junction today", CONTROL[options[0]["control"]] + ", tested with "
                    f"{results[0]['wanted']} vehicles an hour.")
    _drawing(page, place, now, left, view)
    y = _numbers(page, x, y, side, results[0])
    page.text((x, y), "What is wrong", 3.4)
    y -= 7
    for text in flaws or ["No issues were flagged by these checks."]:
        y = _paragraph(page, x, y, text, side, mark="-")
    pages.append(page)

    page, y = sheet(2, "The proposed design" if chosen else "Today's junction is kept",
                    options[chosen]["name"])
    _drawing(page, place, new, left, view)
    y = _numbers(page, x, y, side, results[chosen])
    page.text((x, y), "What changes", 3.4)
    y -= 7
    for text in changes[chosen] or ["No changes listed."]:
        y = _paragraph(page, x, y, text, side, mark="-")
    signal = results[chosen]["signal"]
    if signal:
        page.text((x, y - 3), "Signal timing", 3.4)
        y -= 6
        rows = [["Green for", "Seconds"]]
        for group, green in zip(signal["groups"], signal["greens"]):
            roads = sorted({(m["arm"], m["turn"]) for m in group})
            by = {}
            for arm, kind in roads:
                by.setdefault(arm, []).append(kind)
            rows.append(["; ".join(f"{chr(65 + a)} {', '.join(k)}" for a, k in by.items()),
                         f"{green:g}"])
        if signal.get("walk"):
            rows.append(["People walking", f"{signal['walk']:g}"])
        y = _table(page, x, y, [side - 26, 26], rows)
        y = _paragraph(page, x, y - 5, f"After each vehicle green allow {traffic.YELLOW:g} s "
                       f"yellow and {traffic.ALL_RED:g} s all red. After a walking phase allow "
                       f"{traffic.ALL_RED:g} s all red.", side, 2.3, GREY)
    pages.append(page)

    page, y = sheet(3, "Comparing options", "SUMO used the entered demand for each design. "
                    "The number of runs can differ if a junction jammed.")
    wide = min(62.0, (W - 2 * EDGE - 70) / len(options))
    hits = [{str(c["outline"]) for c in design.conflicts(p, place["buildings"])} for p in plans]
    rows = [["", *(o["name"] for o in options)],
            ["Control", *(CONTROL[o["control"]] for o in options)],
            ["Simulation runs", *(str(len(r["runs"])) for r in results)],
            ["Time lost by a driver, seconds",
             *("over 300" if r["delay"] > 300 else f"{r['delay']:.0f}" for r in results)],
            ["Largest 95th percentile queue, metres", *(str(r["queue"]) for r in results)],
            ["Exits / demand per hour", *(f"{_through(r)} / {r['wanted']}" for r in results)],
            ["Too full", *("Yes" if r["overloaded"] else "No" for r in results)],
            *([["Copes with this much more traffic", *(flow.reserve(r) for r in results)]]
              if any("reserve" in r for r in results) else []),
            ["Highest mean wait to cross, seconds", *(_on_foot(r) for r in results)],
            ["New buildings touched on the map", *(str(len(h - hits[0])) for h in hits)]]
    y = _table(page, EDGE, y, [70, *[wide] * len(options)], rows, chosen + 1) - 12
    page.text((EDGE, y), "Time lost on each road, seconds", 3.4)
    rows = [["Road", *(o["name"] for o in options)]]
    for n, arm in enumerate(place["arms"]):
        lost = [next((a["delay"] for a in r["arms"] if a["arm"] == n), None) for r in results]
        if any(v is not None for v in lost):
            rows.append([f"{chr(65 + n)}: {arm['name']}", *(
                "-" if v is None else "over 300" if v > 300 else f"{v:.0f}" for v in lost)])
    y = _table(page, EDGE, y - 4, [70, *[wide] * len(options)], rows, chosen + 1) - 12
    ahead = f", grown {growth:g}% a year for {years} years" if years else ""
    page.text((EDGE, y), "Traffic used, vehicles in the busiest hour" + ahead, 3.4)
    kinds = {"two_wheeler": "Two-wheelers", "auto": "Autos", "car": "Cars", "bus": "Buses",
             "truck": "Trucks"}
    rows = [["Road", *(kinds.get(k, k) for k in traffic.KINDS)]]
    rows += [[f"{chr(65 + n)}: {a['name']}", *(f"{c[k]:g}" for k in traffic.KINDS)]
             for n, (a, c) in enumerate(zip(place["arms"], counts)) if a["lanes_in"]]
    y = _table(page, EDGE, y - 4, [70, *[34] * len(traffic.KINDS)], rows) - 6
    if sample:
        _paragraph(page, EDGE, y, "SAMPLE TRAFFIC: these counts were not made on site. Put in a "
                   "real count before any decision.", W - 2 * EDGE, 3, (0.75, 0.2, 0.1))
    pages.append(page)

    page, y = sheet(4, "Who drives where", "Vehicles an hour, as the designs were tested with"
                    + ahead + ". The width of a stream is its car units.")
    if sample:
        source = "SAMPLE TRAFFIC, invented."
    elif watched:
        source = f"Counted in {length(watched['seconds'])} of video."
    else:
        source = "Typed in by hand."
    y = _paragraph(page, EDGE, y, source, W - 2 * EDGE, 3)
    flow.diagram(page, (EDGE, 16, W - 2 * EDGE - 70, y - 18), place, new, counts)
    for n, (turn, name_) in enumerate(flow.TURN.items()):
        at = W - EDGE - 60, y - 10 - 8 * n
        page.path([at, (at[0] + 12, at[1])], width=2, color=flow.COLOUR[turn])
        page.text((at[0] + 16, at[1] - 1), name_, 3)
    pages.append(page)

    if watched:
        page, y = sheet(5, "What the video showed", f"{length(watched['seconds'])}. "
                        "All of this was SEEN; nothing here comes from the simulation. Vehicles "
                        "that stood or drove hidden behind others are missing.")
        rows = [["Road", "Came in, an hour", "Standing time, s", "Queue, m", "People walking over, "
                 "an hour"]]
        for n, (arm, road) in enumerate(zip(watched["arms"], watched["roads"])):
            afoot = (watched.get("people") or [None] * 9)[n]
            queue = "not known" if road["queue"] is None else (
                f"more than {road['queue']:.0f}" if road["beyond"] else f"{road['queue']:.0f}")
            rows.append([f"{chr(65 + arm)}: {place['arms'][arm]['name']}",
                         f"{road['hour']} ± {road['hour_off']}",
                         "-" if road["stopped"] is None else f"{road['stopped']:.0f}", queue,
                         "not counted" if afoot is None else str(afoot["hour"])])
        y = _table(page, EDGE, y, [110, 50, 50, 50, 70], rows) - 8
        if watched.get("why"):
            y = _paragraph(page, EDGE, y, "No lengths: " + watched["why"], W - 2 * EDGE, 2.5, GREY)
        if watched.get("signal"):
            y = _paragraph(page, EDGE, y, f"Traffic suggests a cycle of "
                           f"{watched['signal']['cycle']:g} seconds.", W - 2 * EDGE)
        y -= 6
        page.text((EDGE, y), "Does the simulation behave like this road?", 3.4)
        y -= 7
        if fit is None:
            y = _paragraph(page, EDGE, y, "Not tested. The simulation drives as usual.",
                           W - 2 * EDGE)
        else:
            y = _paragraph(page, EDGE, y, flow.verdict(fit), W - 2 * EDGE, 2.8,
                           INK if fit["good"] else (0.75, 0.2, 0.1))
            for note in fit["notes"]:
                y = _paragraph(page, EDGE, y, note, W - 2 * EDGE, 2.4, GREY, "-")
            by: dict[int, dict] = {}
            for p in fit["pairs"]:
                by.setdefault(p["arm"], {})[p["what"]] = p
            heads = {"flow": "Vehicles an hour", "rush": "In 10 s while a queue drains",
                     "stopped": "Standing time, s", "queue": "Queue, m"}
            rows = [["Road", *(f"{h}: seen / simulated" for h in heads.values())]]
            for arm, some in sorted(by.items()):
                rows.append([f"{chr(65 + arm)}: {place['arms'][arm]['name']}", *(
                    "-" if k not in some else f"{some[k]['seen']:g} / {some[k]['simulated']:g}"
                    + ("" if some[k]["good"] else "  (apart)") for k in heads)])
            _table(page, EDGE, y - 2, [110, 65, 72, 65, 65], rows)
        pages.append(page)

    page, y = sheet(total, "Quantities of the proposed design", "For a first estimate. The Excel "
                    "file has the same list with room for rates.")
    made = boq.of_junction(new, now if chosen else None)
    rows = [["Item", "Quantity", "Unit"]]
    for part, lines in made["parts"]:
        rows.append([part.upper(), "", ""])
        rows += [[r.text, f"{r.amount:,.0f}", r.unit] for r in lines]
    y = _table(page, EDGE, y, [180, 34, 24], rows) - 7
    _paragraph(page, EDGE, y, made["not_in"], 238, 2.5, GREY)
    pages.append(page)
    return write(pages, title)
