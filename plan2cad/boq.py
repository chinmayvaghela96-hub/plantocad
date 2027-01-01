"""Quantities for the estimate (BOQ), measured from the same shapes that are drawn.

Rates are never invented: the rate column is left empty for the office's own rates, and the sheet
adds up by itself once they are typed in.
"""

import io
from dataclasses import dataclass

import shapely
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import convert, marking
from .model import DrawingError, Item
from .roads import design, job, lanes

FOOT = 0.3048
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FILL = PatternFill("solid", fgColor="FFF4CC")  # cells for the user to fill in
HEAD = PatternFill("solid", fgColor="E8ECEF")
LINE = Border(*[Side(style="thin", color="C9CFD4")] * 4)


@dataclass
class Row:
    text: str
    unit: str
    amount: float
    how: str = ""
    priced: bool = True  # not for amounts that are only told, or counted in another row


Part = tuple[str, list[Row]]


# --------------------------------------------------------------------------- #
# A floor plan
# --------------------------------------------------------------------------- #


def of_plan(items: list[Item], mm_per_unit: float, box=None, height: float = 3.0,
            plinth: float = 0.45) -> dict:
    """Walls, finishes and openings of one floor, in metres."""
    plan, origin, near = convert.layout(items, mm_per_unit, box)
    marks = marking.mark_plan(plan, near, 1000 / mm_per_unit, origin, "mm")
    rooms, _ = marking._rooms(plan)
    if not rooms:
        raise DrawingError("No closed rooms were found, so nothing can be measured.")
    tall = {r["tag"]: r["height"] / 1000 for r in marks["schedule"]}
    openings = [(plan.openings[t["opening"]], t["kind"], min(height, tall[t["text"]]))
                for t in marks["tags"] if t["text"] in tall]
    taken = shapely.union_all([o.footprint for o in plan.openings])
    gaps = [g.run.strip(g.start, g.end) for g in plan.gaps if g.end - g.start <= 2.5]
    gaps = [g for g in gaps if g.intersection(taken).area < 0.3 * g.area]

    def face(edge) -> tuple[float, float]:
        """Wall surface along one side, openings taken off, and the width of doors in it."""
        area, doors = edge.length * height, 0.0
        for opening, kind, high in openings:
            wide = min(opening.width, _touch(edge, opening.footprint))
            area -= wide * high
            doors += wide if kind == "door" else 0
        for gap in gaps:  # nothing is built here
            wide = _touch(edge, gap)
            area -= wide * height
            doors += wide
        return max(0.0, area), doors

    table, inside, skirting = [], 0.0, 0.0
    names = {round(r["area"], 4): r["name"] for r in marks["rooms"]}
    for number, room in enumerate(rooms, 1):
        area, doors = face(room.exterior)
        inside += area
        skirting += max(0.0, room.exterior.length - doors)
        name = names.get(round(room.area, 4)) or f"Room {number}"
        table.append([name, round(room.area, 2), round(room.exterior.length, 2), round(area, 2)])
    outer = _outline(plan, rooms, gaps)
    built = sum(shapely.Polygon(ring).area for ring in outer)
    outside = sum(face(ring)[0] for ring in outer)
    walls = plan.filled.area * height - sum(
        o.footprint.area * high for o, _, high in openings)
    carpet = sum(r.area for r in rooms)
    parts: list[Part] = [
        ("Walls", [
            Row("Brick or block work in walls", "cu m", walls,
                f"Wall area in plan x {height:g} m, openings taken off, lintels not taken off")]),
        ("Plaster and paint", [
            Row("Inside plaster on walls", "sq m", inside, "Openings taken off, one side each"),
            Row("Ceiling plaster", "sq m", carpet, "Same as the floor area"),
            Row("Outside plaster", "sq m", outside, "Openings taken off, plinth not included"),
            Row("Inside paint on walls and ceiling", "sq m", inside + carpet),
            Row("Outside paint", "sq m", outside),
        ]),
        ("Floor", [
            Row("Flooring", "sq m", carpet, "Clear floor of all rooms"),
            Row("Skirting", "m", skirting, "Room edges without doors and openings"),
            Row("Filling under the floor up to the plinth", "cu m", carpet * plinth,
                f"Plinth {plinth:g} m; ground floor only"),
        ]),
    ]
    for kind, title in (("door", "Doors"), ("window", "Windows"), ("ventilator", "Ventilators")):
        rows = [Row(f"{r['tag']}: {r['width']:.0f} x {r['height']:.0f} mm", "nos", r["count"],
                    "Height is a standard value, confirm it")
                for r in marks["schedule"] if r["kind"] == kind]
        if rows:
            parts.append((title, rows))
    return {
        "parts": parts,
        "areas": [["Carpet area (clear floor of all rooms)", carpet],
                  ["Area under walls", max(0.0, built - carpet)],
                  ["Built-up area", built]],
        "rooms": table,
        "floors": [(row[0], room) for row, room in zip(table, rooms)],
        "walls": _by_thickness(plan, walls, height, openings),
        "openings": [{"tag": r["tag"], "kind": r["kind"], "width": r["width"],
                      "height": r["height"], "count": r["count"]} for r in marks["schedule"]],
        "not_in": "Foundations, columns, beams, slabs, steel, wiring and plumbing are not in the "
                  "plan and so not in this list. One floor is measured.",
    }


def _by_thickness(plan, volume: float, height: float, openings) -> dict[str, float]:
    """Half-brick walls are paid by their face, thicker ones by volume."""
    half = 0.0749  # half of 150 mm: what is thinner disappears
    thick = plan.filled.buffer(-half, join_style="mitre").buffer(half, join_style="mitre")
    thin = [p for p in shapely.get_parts(plan.filled.difference(thick.buffer(1e-6)))
            if p.geom_type == "Polygon" and p.area > 0.02]
    face = solid = 0.0
    for p in thin:
        ring = p.length / 2  # with its inner edges: thin walls often close a room
        wide = (ring - max(0.0, ring * ring - 4 * p.area) ** 0.5) / 2  # as a rectangle
        face += p.area / max(wide, 0.05) * height
        solid += p.area * height
    thin = shapely.union_all(thin)
    for opening, _, high in openings:
        if opening.footprint.intersection(thin).area > 0.5 * opening.footprint.area:
            face -= opening.width * high
            solid -= opening.footprint.area * high
    return {"thick_m3": max(0.0, volume - solid), "thin_m2": max(0.0, face),
            "thin_m3": max(0.0, solid)}


def _outline(plan, rooms, gaps) -> list:
    whole = shapely.union_all([plan.filled, *rooms, *gaps]).buffer(0.01).buffer(-0.01)
    return [p.exterior for p in getattr(whole, "geoms", [whole])]


def built_up(plan) -> float:
    """Everything inside the outer face of the outer walls, in square metres."""
    rooms, _ = marking._rooms(plan)
    gaps = [g.run.strip(g.start, g.end) for g in plan.gaps if g.end - g.start <= 2.5]
    return sum(shapely.Polygon(ring).area for ring in _outline(plan, rooms, gaps))


def _touch(edge, shape) -> float:
    """Length of an edge that runs along an opening in the wall."""
    near = edge.intersection(shape.buffer(0.02, join_style="mitre"))
    return max(0.0, near.length - 0.04) if near.length > 0.1 else 0.0


# --------------------------------------------------------------------------- #
# Roads
# --------------------------------------------------------------------------- #


def of_marking(made: job.Job) -> dict:
    """Paint and cat eyes of a marked road."""
    m = made.marking

    def long(lines) -> float:
        return sum(g.length for g in lines)

    kinds: dict[str, int] = {}
    for *_, kind in m.arrows:
        kinds[kind] = kinds.get(kind, 0) + 1
    paint = [
        Row("Edge line, 150 mm wide", "sq m", long(m.solid) * lanes.WIDTH,
            f"{long(m.solid):.0f} m"),
        Row("Entry and exit line, 200 mm wide, half painted", "sq m", long(m.dashed) * 0.2 * 0.5,
            f"{long(m.dashed):.0f} m, 0.5 m line and 0.5 m gap"),
        Row("Lane line, 150 mm wide", "sq m", long(m.lanes) * lanes.WIDTH,
            f"{len(m.lanes)} dashes, {long(m.lanes):.0f} m painted"),
        Row("Centre line, 150 mm wide", "sq m", long(m.middle) * lanes.WIDTH,
            f"{long(m.middle):.0f} m"),
        Row("Zebra crossing", "sq m", long(m.bars) * lanes.BAR, f"{len(m.bars)} bars"),
        Row("Stop line, 200 mm wide", "sq m", long(m.stops) * 0.2, f"{long(m.stops):.0f} m"),
        Row("Yellow box", "sq m", long(m.box) * lanes.WIDTH, f"{long(m.box):.0f} m of line"),
        Row("Marks on the ramps of a raised crossing", "sq m", sum(g.area for g in m.humps),
            f"{len(m.humps)} marks"),
    ]
    for kind, count in sorted(kinds.items()):
        paint.append(Row(f"Arrow, {kind.replace('-', ' ')}", "sq m",
                         count * job.ARROW[kind].area, f"{count} arrow{'s' if count > 1 else ''}"))
    studs: dict[str, int] = {}
    for _, color in m.studs:
        studs[color] = studs.get(color, 0) + 1
    parts = [("Road marking paint", [r for r in paint if r.amount > 0])]
    if m.words:
        parts.append(("Letters", [Row("Letters painted on the road", "nos", len(m.words))]))
    if studs:
        parts.append(("Cat eyes (road studs)", [
            Row(f"Cat eye, {c}", "nos", n, f"Every {lanes.STUD:g} m")
            for c, n in sorted(studs.items())]))
    return {"parts": parts, "areas": [["Road surface", m.road.area]], "rooms": [],
            "not_in": "Removing old paint, primer and traffic control during the work are not in "
                      "this list."}


def of_junction(plan: design.Layout, today: design.Layout | None = None) -> dict:
    """Surfaces, kerbs and marking of a junction design, and what is new against today."""
    paint = design.markings(plan)
    ends = shapely.union_all([design._strip(a, a.line.drawn - 0.05, a.line.drawn + 5, 5)
                              for a in plan.arms])
    kerb = plan.road.boundary.difference(ends).length
    medians = shapely.union_all(plan.medians) if plan.medians else shapely.Polygon()
    island = shapely.Point(0, 0).buffer(plan.island, quad_segs=64) if (
        plan.control == "roundabout") else shapely.Polygon()
    surface = plan.road.difference(medians).difference(island)
    lines = sum(shapely.LineString(p).length for p in paint["lanes"])
    stops = sum(shapely.LineString(p).length for p in paint["stops"])
    parts: list[Part] = [
        ("Road and footpath in the finished design", [
            Row("Road surface", "sq m", surface.area),
            Row("Footpath", "sq m", plan.footpaths.area),
            Row("Kerb along the road", "m", kerb),
        ]),
        ("Marking", [
            Row("Lane lines, 100 mm wide, 3 m line and 4.5 m gap", "sq m", lines * 0.4 * 0.1,
                f"{lines:.0f} m of lane line"),
            Row("Stop or give-way lines, 300 mm wide", "sq m", stops * 0.3, f"{stops:.0f} m"),
            Row("Zebra crossings", "sq m", sum(shapely.Polygon(b).area for b in paint["zebra"]),
                f"{len(paint['zebra'])} bars"),
            Row("Lane arrows", "nos", len(paint["arrows"])),
        ]),
    ]
    if plan.medians or not island.is_empty:
        parts[0][1].append(Row("Kerb around medians and island", "m",
                               medians.length + island.length))
        parts[0][1].append(Row("Medians and island", "sq m", medians.area + island.area))
    if plan.control == "signal":
        entries = sum(bool(a.lanes_in) for a in plan.arms)
        parts.append(("Signals", [Row("Approaches that need a vehicle signal", "nos", entries,
                                      "Poles, lamps and cables by the signal engineer")]))
    if today is not None:
        old = today.road.difference(shapely.union_all(today.medians)) if today.medians \
            else today.road
        if today.control == "roundabout":
            old = old.difference(shapely.Point(0, 0).buffer(today.island, quad_segs=64))
        ground = shapely.union_all([today.road, today.footpaths])
        kept = today.road.boundary.buffer(0.05)
        rows = [
            Row("New road surface where there is none today", "sq m",
                surface.difference(old).area),
            Row("Road surface to be turned into footpath, median or island", "sq m",
                old.difference(surface).area),
            Row("New kerb line along the road", "m",
                plan.road.boundary.difference(ends).difference(kept).length),
            Row("Land needed outside today's road and footpath", "sq m",
                shapely.union_all([plan.road, plan.footpaths]).difference(ground).area,
                priced=False),
        ]
        rows = [r for r in rows if r.amount > 0.5]
        if rows:
            parts.insert(0, ("Work that changes today's road", rows))
            name, whole = parts[1]
            for row in whole:  # else the new parts would be paid for twice
                row.priced = False
            parts[1] = (f"{name}, for information", whole)
    return {"parts": parts, "areas": [], "rooms": [],
            "not_in": "Moving pipes, cables, trees and drains, and buying land, are not in this "
                      "list. Quantities follow the map, not a site survey."}


# --------------------------------------------------------------------------- #
# Excel
# --------------------------------------------------------------------------- #


def to_xlsx(made: dict, title: str, note: str = "", more=None) -> bytes:
    """A sheet with formulas: type rates in the yellow cells and the total follows.

    ``more`` gets the workbook, to put further sheets into it."""
    book = Workbook()
    page = book.active
    page.title = "Quantities"
    page["A1"] = _safe(title or "Quantities")
    page["A1"].font = Font(size=14, bold=True)
    page["A2"] = "Type your rates in the yellow cells. Amounts and totals follow by themselves."
    head = 4
    _row(page, head, ["No.", "Item", "Unit", "Quantity", "Rate", "Amount", "How it was measured"],
         bold=True)
    row, sums = head + 1, []
    for letter, (name, lines) in enumerate(made["parts"]):
        page.cell(row, 1, chr(65 + letter)).font = Font(bold=True)
        page.cell(row, 2, name).font = Font(bold=True)
        row += 1
        first = row
        for n, line in enumerate(lines, 1):
            _row(page, row, [f"{chr(65 + letter)}{n}", _safe(line.text), line.unit,
                             round(line.amount, 2), None if line.priced else "-",
                             f'=IF(E{row}="","",D{row}*E{row})' if line.priced else None,
                             line.how])
            if line.priced:
                page.cell(row, 5).fill = FILL
            page.cell(row, 4).number_format = "#,##0" if line.unit == "nos" else "#,##0.00"
            page.cell(row, 5).number_format = page.cell(row, 6).number_format = "#,##0.00"
            row += 1
        if not any(line.priced for line in lines):
            row += 1
            continue
        page.cell(row, 2, f"Total: {name}").font = Font(italic=True)
        total = page.cell(row, 6, f"=SUM(F{first}:F{row - 1})")
        total.number_format, total.font = "#,##0.00", Font(italic=True)
        sums.append(f"F{row}")
        row += 2
    for text, formula in (("Total", "=" + "+".join(sums)),
                          ("Extra for unforeseen work, %", None),
                          ("Total with extra", f"=F{row}*(1+N(F{row + 1})/100)")):
        page.cell(row, 2, text).font = Font(bold=True)
        cell = page.cell(row, 6, formula)
        cell.number_format, cell.font = "#,##0.00", Font(bold=True)
        if formula is None:
            cell.fill = FILL
        row += 1
    row += 1
    for text in (made["not_in"], note, "Measured automatically from the drawing. Check before "
                                       "you order or tender."):
        if text:
            page.cell(row, 2, text).alignment = Alignment(wrap_text=True, vertical="top")
            page.merge_cells(start_row=row, start_column=2, end_row=row, end_column=7)
            page.row_dimensions[row].height = 32
            row += 1
    _widths(page, [6, 50, 8, 12, 12, 14, 58])
    page.freeze_panes = f"A{head + 1}"
    _print(page)
    if made["areas"] or made["rooms"]:
        _areas(book.create_sheet("Areas"), made)
    if more:
        more(book)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def _areas(page, made: dict) -> None:
    _row(page, 1, ["Area", "sq m", "sq ft"], bold=True)
    row = 2
    for name, area in made["areas"]:
        _row(page, row, [name, round(area, 2), f"=B{row}/{FOOT * FOOT:.8f}"])
        row += 1
    if made["rooms"]:
        built = row - 1
        for text, formula in (("Plot area, sq m (type it)", None),
                              ("Built-up area on all floors, sq m", f"=B{built}"),
                              ("Ground coverage, %", f'=IF(B{row}="","",B{built}/B{row}*100)'),
                              ("FSI (floor area / plot area)",
                               f'=IF(B{row}="","",B{row + 1}/B{row})')):
            _row(page, row, [text, formula])
            row += 1
        page.cell(built + 1, 2).fill = page.cell(built + 2, 2).fill = FILL
        page.cell(row, 1, "FSI rules differ by city. Check which areas your authority counts.")
        row += 2
        _row(page, row, ["Room", "Floor, sq m", "Edge, m", "Wall surface, sq m"], bold=True)
        for line in made["rooms"]:
            row += 1
            _row(page, row, [_safe(line[0]), *line[1:]])
    for cells in page.iter_rows(min_row=2, min_col=2, max_col=4):
        for cell in cells:
            cell.number_format = "#,##0.00"
    _widths(page, [46, 16, 14, 20])
    _print(page)


def _safe(text: str) -> str:
    """Names come from drawings; a leading sign could be read as a formula."""
    text = "".join(c for c in str(text) if c >= " ")
    return " " + text if text[:1] in ("=", "+", "-", "@") else text


def _row(page, row: int, values: list, bold: bool = False) -> None:
    for column, value in enumerate(values, 1):
        cell = page.cell(row, column, value)
        cell.border = LINE
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        if bold:
            cell.font, cell.fill = Font(bold=True), HEAD


def _widths(page, sizes: list[float]) -> None:
    for column, size in enumerate(sizes, 1):
        page.column_dimensions[get_column_letter(column)].width = size


def _print(page) -> None:
    page.page_setup.orientation, page.page_setup.paperSize = "landscape", 9
    page.page_setup.fitToWidth, page.page_setup.fitToHeight = 1, 0
    page.sheet_properties.pageSetUpPr.fitToPage = True
