"""Sections as a CAD file, sheets, a table and a 3D piece of street.

Everything is put together once, as a list of lines, areas, sizes and words in metres. The page,
the PDF and the CAD file then only draw that list.
"""

import io
import re

import ezdxf
import numpy as np
import shapely
from ezdxf.enums import TextEntityAlignment
from openpyxl import Workbook
from openpyxl.styles import Font
from shapely.geometry import LineString, Polygon, box

from .. import boq
from .. import cad_export as cad
from ..building import view
from ..pdf_writer import Page, text_width, write
from .sections import CLOSE, Section, value_of

W, H = 420.0, 297.0
FRAME = (12.0, 30.0, 396.0, 255.0)
SCALES = (20, 25, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500, 600, 750, 1000, 1500, 2000,
          2500, 5000)
LAYERS = {"SEC-GROUND": 7, "SEC-STRIP": 8, "SEC-FILL": 9, "SEC-WATER": 5, "SEC-LEVEL": 6,
          "SEC-DIM": 3, "SEC-TEXT": 2, "SEC-PROFILE": 4}
INK, BLUE, PINK, GREEN, GREY = ((0.08, 0.1, 0.13), (0.1, 0.4, 0.75), (0.65, 0.1, 0.5),
                                (0.1, 0.42, 0.25), (0.45, 0.48, 0.52))
WATER = (0.74, 0.86, 0.94)
HEIGHT = 1.9  # of the letters on paper, mm
PIECE = 30.0  # metres of street in the 3D model


def _color(item) -> tuple[float, float, float] | None:
    found = re.search(r"([\d.]+),([\d.]+),([\d.]+)", item.fill or item.pen)
    return tuple(float(v) for v in found.groups()) if found else None


def _rgb(text: str, usual=(0.85, 0.85, 0.83)) -> tuple:
    found = re.search(r"([\d.]+),([\d.]+),([\d.]+)", text or "")
    return tuple(float(v) for v in found.groups()) if found else usual


def _mark(v) -> str:
    wrong = not v.moved and abs(v.drawn - v.written) >= CLOSE
    return f"{v.written:.3f}  {v.name.upper()}" + (" (CHECK)" if wrong else "")


def _sides(made: Section) -> tuple[float, float]:
    """Room in millimetres for the words left and right of the ground line."""
    room = [8.0 if made.strips else 28.0, 8.0]
    for v in made.levels:
        n = v.side > 0
        room[n] = max(room[n], text_width(_mark(v), HEIGHT) + 9 * HEIGHT)
    return room[0], room[1]


def print_scale(made: Section) -> int:
    """1:n at which it fits on A3, with room for the levels at both ends."""
    down = -made.bottom if made.strips else 0
    high = float(np.ptp(made.ground[:, 1])) + 6 + down
    for n in SCALES:
        if made.wide / n * 1000 + sum(_sides(made)) < FRAME[2] - 4 and \
                high / n * 1000 < FRAME[3] - 60:
            return n
    return SCALES[-1]


# --------------------------------------------------------------------------- #
# Put together
# --------------------------------------------------------------------------- #


def _rest(made: Section) -> list:
    """Trees, people, cars and notes as the sheet has them, without what is drawn anew."""
    names = {v.name for v in made.levels} | {s.name for s in made.strips}
    marks = [box(*v.mark) for v in made.levels]
    edges = np.array([s.a for s in made.strips] + [made.wide]) if made.strips else np.zeros(0)
    ground = LineString(made.ground).buffer(0.03)
    heights = [v.y for v in made.levels] + [w[2] for w in made.water]
    out = []
    for i in made.items:
        if i.kind == "text":
            if value_of(i.text) is not None or re.search(r"\bsection\b", i.text, re.I) or \
                    i.text.strip() in names:
                continue
            x, y = made.at([i.text_center()])[0]
            if not -0.02 * made.wide < x < 1.02 * made.wide or (made.strips and y < 0):
                continue
            out.append(("text", made.at(i.pts[:1])[0], i))
            continue
        raw = np.array(i.outline_points())
        if len(raw) < 2:
            continue
        own = box(*raw.min(0), *raw.max(0))
        if any(m.covers(own) for m in marks):
            continue
        p = made.at([*raw, raw[0]] if i.closed else raw)
        low, high = p.min(0), p.max(0)
        flat = high[1] - low[1] < 0.02
        if flat and (i.dashed or high[0] < 0 or low[0] > made.wide) and any(
                abs(low[1] - y) < 0.05 for y in heights):
            continue
        if made.strips and (high[1] < made.bottom + 0.05 or (
                high[0] - low[0] < 0.02 and high[1] < 1 and np.abs(edges - low[0]).min() < 0.05)):
            continue
        if not i.filled and ground.covers(LineString(p)):
            continue
        if i.filled:
            shade = _color(i)
            if shade and shade[2] > shade[0] + 0.12 and shade[2] >= shade[1] and \
                    high[0] - low[0] > 0.1 * made.wide:
                continue  # the water
            if made.strips and low[1] < made.bottom + 0.1:
                continue  # the strips
        out.append(("area" if i.filled else "line", p, i))
    return out


def picture(made: Section, n: int | None = None) -> list[dict]:
    """What to draw, in order. ``n``: the print scale the words are sized for."""
    n = n or print_scale(made)
    mm = n / 1000  # metres for a millimetre of paper
    h = HEIGHT * mm
    out: list[dict] = []

    def add(kind, layer, points, **more):
        out.append({"kind": kind, "layer": layer,
                    "points": [(float(x), float(y)) for x, y in points], **more})

    def words(text, x, y, layer="SEC-TEXT", size=h, turn=0, align="left", color=INK):
        add("text", layer, [(x, y)], text=text, size=size, turn=turn, align=align, color=color)

    for a, b, top in made.water:
        for part in shapely.get_parts(made.wet((a, b, top))):
            if part.geom_type == "Polygon":
                add("area", "SEC-WATER", part.exterior.coords, color=WATER)
    for strip in made.strips:
        add("area", "SEC-FILL", body(made, strip).exterior.coords, color=_rgb(strip.color))
    for kind, p, i in _rest(made):
        shade = _color(i)
        if kind == "text":
            words(" ".join(i.text.split()), *p, size=i.h * made.unit, turn=i.rot,
                  color=GREY)
        elif kind == "area":
            add("area", "", p, color=shade or GREY, source=i.src)
        else:
            add("line", "", p, color=shade or GREY, width=0.06, source=i.src)
    for a, b, top in made.water:
        for part in shapely.get_parts(made.wet((a, b, top))):
            x0, _, x1, _ = part.bounds
            add("line", "SEC-WATER", [(x0, top), (x1, top)], color=BLUE, width=0.2)
        words(f"WATER LEVEL {made.level(top):.2f}", (a + b) / 2, top + 0.6 * h, "SEC-WATER",
              align="middle", color=BLUE)
    for strip in made.strips:
        add("line", "SEC-STRIP", body(made, strip).exterior.coords, color=GREY, width=0.13)
        name = strip.name.upper()
        across = text_width(name, 1) * h < strip.b - strip.a - h
        words(name, (strip.a + strip.b) / 2, made.bottom / 2, size=h, turn=0 if across else 90,
              align="center")
    add("line", "SEC-GROUND", made.ground, color=INK, width=0.5)
    _level_marks(made, add, words, h)
    low = made.bottom if made.strips else 0.0
    if made.strips:
        y = low - 4 * h
        for strip in made.strips:
            add("size", "SEC-DIM", [(strip.a, low), (strip.b, low)], line=y, size=h, color=GREEN)
        add("size", "SEC-DIM", [(made.strips[0].a, low), (made.strips[-1].b, low)],
            line=y - 4 * h, size=h, color=GREEN)
        low = y - 6 * h
    else:
        low = _profile(made, add, words, h, mm)
    words(made.title.upper(), 0, low - 5 * h, size=2 * h)
    words(f"Scale 1:{n} at A3, same scale up and across", 0, low - 7.4 * h, color=GREY)
    return out


def body(made: Section, strip) -> Polygon:
    top = shapely.clip_by_rect(LineString(made.ground), strip.a - 1e-9, -1e4, strip.b + 1e-9, 1e4)
    points = np.vstack([np.array(g.coords) for g in getattr(top, "geoms", [top])
                        if g.geom_type == "LineString"])
    points = points[(points[:, 0] > strip.a - 1e-6) & (points[:, 0] < strip.b + 1e-6)]
    # A kerb face stands on the edge: this strip starts and ends at its own height.
    inner = _own_top(points, strip)
    return Polygon([(strip.a, made.bottom), (strip.b, made.bottom), *inner[::-1]])


def _own_top(points: np.ndarray, strip) -> np.ndarray:
    if points[0, 0] > points[-1, 0]:
        points = points[::-1]
    first = np.flatnonzero(np.abs(points[:, 0] - strip.a) < 1e-6)
    last = np.flatnonzero(np.abs(points[:, 0] - strip.b) < 1e-6)
    start = first[-1] if len(first) else 0
    end = last[0] if len(last) else len(points) - 1
    inner = points[start:end + 1].copy()
    if len(inner) < 2:
        inner = points[[0, -1]].copy()
    inner[0, 0], inner[-1, 0] = strip.a, strip.b
    return inner


def _level_marks(made: Section, add, words, h: float) -> None:
    for side in (-1, 1):
        marks = sorted((v for v in made.levels if v.side == side), key=lambda v: v.y)
        end = -2 * h if side < 0 else made.wide + 2 * h
        places: list[float] = []
        for v in marks:  # words need room, so close levels are fanned out
            places.append(max(v.y, places[-1] + 2.4 * h if places else -1e9))
        shift = sum(p - v.y for p, v in zip(places, marks)) / max(len(marks), 1)
        for v, place in zip(marks, places):
            place -= shift
            near = made.ground[np.abs(made.ground[:, 1] - v.y) < 0.02]
            start = (near[:, 0].min() if side < 0 else near[:, 0].max()) if len(near) else (
                0.0 if side < 0 else made.wide)
            add("line", "SEC-LEVEL", [(start, v.y), (end, v.y)], color=GREY, width=0.09, dash=True)
            turn = end + side * 3 * h
            add("line", "SEC-LEVEL", [(end, v.y), (turn, place), (turn + side * 1.5 * h, place)],
                color=PINK, width=0.13)
            add("area", "SEC-LEVEL", [(end, v.y), (end - 0.5 * h, v.y + 0.9 * h),
                                      (end + 0.5 * h, v.y + 0.9 * h)], color=PINK)
            words(_mark(v), turn + side * 2 * h, place - h / 2, "SEC-LEVEL",
                  align="left" if side > 0 else "right", color=PINK)


def points_of(made: Section, least: float = 0.0) -> np.ndarray:
    """Where the ground turns. With ``least`` the smallest turns that crowd others are left out."""
    line = np.array(LineString(made.ground).simplify(0.03).coords)
    if not least:
        return line
    weight = np.full(len(line), np.inf)
    for n in range(1, len(line) - 1):
        weight[n] = Polygon(line[n - 1:n + 2]).area
    keep: list[int] = []
    for n in np.argsort(-weight, kind="stable"):
        if all(abs(line[n, 0] - line[k, 0]) >= least for k in keep):
            keep.append(int(n))
    return line[sorted(keep)]


def _profile(made: Section, add, words, h: float, mm: float) -> float:
    """The two rows under a ground line: distance and level at every turn."""
    top, row = -5 * h, 9 * h
    left = -13 * h
    for k in range(3):
        add("line", "SEC-PROFILE", [(left, top - k * row), (made.wide + 1.5 * h, top - k * row)],
            color=GREY, width=0.13)
    words("LEVEL", left + 0.8 * h, top - row / 2 - h / 2, "SEC-PROFILE")
    words("DISTANCE", left + 0.8 * h, top - 1.5 * row - h / 2, "SEC-PROFILE")
    for x, y in points_of(made, 1.7 * h):
        add("line", "SEC-PROFILE", [(x, y), (x, top)], color=GREY, width=0.06, dash=True)
        for k, text in enumerate((f"{made.level(y):.2f}", f"{x:.2f}")):
            words(text, x, top - (k + 0.5) * row, "SEC-PROFILE", size=0.85 * h, turn=90,
                  align="center")
    return top - 2 * row


def outline(found: list[Section]) -> list[dict]:
    """For the page. Tiny shapes are left out, they cannot be seen there."""
    out = []
    for made in found:
        art = []
        least = made.wide / 1500
        for a in picture(made):
            p = np.array(a["points"])
            if a["kind"] in ("line", "area") and not a["layer"].startswith("SEC") and \
                    np.ptp(p, axis=0).max() < least:
                continue
            art.append({k: v for k, v in a.items() if k not in ("layer", "source")}
                       | {"rest": not a["layer"]}
                       | {"points": [[round(x, 3), round(y, 3)] for x, y in a["points"]]})
        out.append({"title": made.title, "proof": made.proof, "notes": made.notes,
                    "scale": print_scale(made), "wide": round(made.wide, 2), "art": art,
                    "strips": [{"name": s.name, "width": s.width, "off_mm": None if s.written is
                                None else round(abs(span - s.written) * 1000)}
                               for s, span in zip(made.strips, np.diff(made.fit[0]) if made.fit
                                                  else [s.b - s.a for s in made.strips])],
                    "total": made.total, "levels": [
                        {"name": v.name, "written": v.written, "drawn": v.drawn,
                         "ok": v.moved or abs(v.drawn - v.written) < CLOSE} for v in made.levels],
                    "water": [_lake(made, w) for w in made.water]})
    return out


def _lake(made: Section, water) -> dict:
    wet = made.wet(water)
    wide = sum(p.bounds[2] - p.bounds[0] for p in shapely.get_parts(wet) if not p.is_empty)
    deep = water[2] - wet.bounds[1] if not wet.is_empty else 0.0
    return {"level": round(made.level(water[2]), 3), "wide": round(wide, 2),
            "deep": round(deep, 2), "area": wet.area}


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #


def to_pdf(found: list[Section], title: str = "", date: str = "") -> bytes:
    pages = []
    for number, made in enumerate(found, 1):
        page, n = Page(W, H), print_scale(made)
        art = picture(made, n)
        k = 1000 / n
        spread = np.array([p for a in art if a["layer"].startswith("SEC") for p in a["points"]]
                          + [q for a in art if not a["layer"] for q in a["points"][:1]])
        low, high = spread[:, 1].min(), min(spread[:, 1].max() + 4 / k,
                                            spread[:, 1].min() + (FRAME[3] - 8) / k)
        left, right = _sides(made)
        ox = FRAME[0] + (FRAME[2] - left - right - made.wide * k) / 2 + left
        oy = FRAME[1] + max(4, (FRAME[3] - (high - low) * k) / 2) - low * k

        def at(p, k=k, ox=ox, oy=oy):
            return ox + p[0] * k, oy + p[1] * k

        x, y, w, h = FRAME
        page.path([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], closed=True, width=0.35)
        page.clip(*FRAME)
        for a in art:
            _paint(page, a, at, k)
        page.unclip()
        page.path([(12, 8), (408, 8), (408, 25), (12, 25)], closed=True, width=0.35)
        page.text((16, 17.5), (title or made.title)[:70], 3.2)
        page.text((16, 11), made.title[:90], 2.0)
        page.text((250, 17.5), f"Scale 1:{n} at A3", 2.4)
        page.text((250, 11), f"Size proven: {made.proof}", 1.7)
        page.text((345, 17.5), f"Sheet {number} of {len(found)}" + (f"  |  {date}" if date else ""),
                  2.0)
        page.text((345, 11), "Automatic draft: engineer to check", 1.7)
        pages.append(page)
    return write(pages, title)


def _paint(page: Page, a: dict, at, k: float) -> None:
    if a["kind"] == "area":
        page.path([at(p) for p in a["points"]], closed=True, width=0.01, color=a["color"],
                  fill=a["color"])
    elif a["kind"] == "line":
        page.path([at(p) for p in a["points"]], width=a["width"], color=a["color"],
                  dash=(1.2, 0.8) if a.get("dash") else None)
    elif a["kind"] == "text":
        size, (x, y) = a["size"] * k, at(a["points"][0])
        wide = text_width(a["text"], size)
        if a["align"] in ("middle", "right"):
            x -= wide / (2 if a["align"] == "middle" else 1)
        page.text((x, y), a["text"], size, turn=a["turn"], color=a["color"],
                  align="center" if a["align"] == "center" else "left")
    else:
        (x0, y0), (x1, _) = (at(p) for p in a["points"])
        _, y = at((0, a["line"]))
        size = a["size"] * k
        for x in (x0, x1):
            page.path([(x, y0 - 0.8 * size), (x, y - 0.6 * size)], width=0.09, color=a["color"])
            page.path([(x - 0.5 * size, y - 0.5 * size), (x + 0.5 * size, y + 0.5 * size)],
                      width=0.25, color=a["color"])
        page.path([(x0, y), (x1, y)], width=0.13, color=a["color"])
        text = f"{a['points'][1][0] - a['points'][0][0]:.3f}"
        fits = text_width(text, size) < x1 - x0 - 0.4 * size  # otherwise it goes under the line
        page.text(((x0 + x1) / 2, y + size if fits else y - 1.3 * size), text, size,
                  align="center", color=a["color"])


def to_dxf(found: list[Section]) -> bytes:
    """Real size in metres, side by side, each at its true level: Y 80 is level 80."""
    doc = ezdxf.new("R2010", units=6)
    doc.header["$LTSCALE"] = 1.0
    space = doc.modelspace()
    for name, color in LAYERS.items():
        doc.layers.add(name, color=color)
    doc.linetypes.add("SEC-DASH", [1.0, 0.6, -0.4])
    right = 0.0
    for made in found:
        n = print_scale(made)
        mm = n / 1000
        ox, oy = right + 60 * mm, made.datum or 0.0
        right = ox + made.wide + 60 * mm
        style = f"SEC-{n}"
        if style not in doc.dimstyles:
            size = doc.dimstyles.new(style)
            h = HEIGHT * mm
            size.dxf.dimtxt, size.dxf.dimasz, size.dxf.dimtsz = h, 0.7 * h, 0.5 * h
            size.dxf.dimexo, size.dxf.dimexe, size.dxf.dimgap = 0.8 * h, 0.6 * h, 0.4 * h
            size.dxf.dimtad, size.dxf.dimtih, size.dxf.dimtoh = 1, 0, 0
            size.dxf.dimscale, size.dxf.dimdec, size.dxf.dimzin = 1, 3, 0
            size.dxf.dimtix = 1
            size.dxf.dimclrd = size.dxf.dimclre = size.dxf.dimclrt = 0

        def at(p, ox=ox, oy=oy):
            return float(ox + p[0]), float(oy + p[1])

        for a in picture(made, n):
            layer = a["layer"] or _layer(doc, a)
            here = {"layer": layer}
            points = [at(p) for p in a["points"]]
            if a["kind"] == "line":
                if a.get("dash"):
                    here |= {"linetype": "SEC-DASH", "ltscale": 2 * mm}
                space.add_lwpolyline(points, dxfattribs=here)
            elif a["kind"] == "area" and a["layer"]:
                hatch = space.add_hatch(color=256, dxfattribs=here)
                hatch.rgb = tuple(round(255 * v) for v in a["color"])
                hatch.paths.add_polyline_path(points, is_closed=True)
            elif a["kind"] == "text":
                place = {"left": TextEntityAlignment.LEFT, "right": TextEntityAlignment.RIGHT,
                         "middle": TextEntityAlignment.CENTER,
                         "center": TextEntityAlignment.MIDDLE_CENTER}[a["align"]]
                space.add_text(a["text"], height=a["size"], rotation=a["turn"], dxfattribs=here
                               ).set_placement(points[0], align=place)
            elif a["kind"] == "size":
                size, wide = a["size"], points[1][0] - points[0][0]
                fits = text_width(f"{wide:.3f}", size) < wide - 0.4 * size
                under = None if fits else at(((a["points"][0][0] + a["points"][1][0]) / 2,
                                              a["line"] - 1.3 * size))
                space.add_linear_dim(base=at((0, a["line"])), p1=points[0], p2=points[1],
                                     location=under, dimstyle=style, dxfattribs=here).render()
    stream = io.StringIO()
    doc.write(stream)
    return doc.encode(stream.getvalue())


def _layer(doc, a: dict) -> str:
    """Trees and people stay on the layers they had."""
    name = re.sub(r'[<>/\\":;?*|=`,]', "_", (a.get("source") or "").split("|")[-1]).strip()
    name = name or "SEC-OTHER"
    if name not in doc.layers:
        layer = doc.layers.add(name)
        if 0.2 < sum(a["color"]) < 2.8:
            layer.rgb = tuple(round(255 * min(v, 1)) for v in a["color"])
    return name


def to_xlsx(found: list[Section], title: str = "") -> bytes:
    """One page a section. The length is for the user to type; areas and volumes follow."""
    book = Workbook()
    book.remove(book.active)
    for number, made in enumerate(found, 1):
        page = book.create_sheet(re.sub(r"[\\/*?:\[\]']", "", f"{number} {made.title}")[:31])
        page["A1"] = boq._safe(made.title)
        page["A1"].font = Font(size=14, bold=True)
        page["A2"] = boq._safe(f"{title}  Size proven: {made.proof}.".strip())
        page["A3"], page["C3"] = "Length of road or lake, m (type it)", None
        page["C3"].fill = boq.FILL
        row = 5
        if made.strips:
            boq._row(page, row, ["No.", "Strip", "Width, m", "Area for the length, sq m"], True)
            first = row + 1
            for n, strip in enumerate(made.strips, 1):
                row += 1
                boq._row(page, row, [n, boq._safe(strip.name), strip.width,
                                     f'=IF($C$3="","",C{row}*$C$3)'])
                page.cell(row, 3).number_format = "0.000"
            row += 1
            boq._row(page, row, ["", "Total", f"=SUM(C{first}:C{row - 1})",
                                 f'=IF($C$3="","",C{row}*$C$3)'], True)
            page.cell(row, 3).number_format = "0.000"
            row += 2
        for water in made.water:
            lake = _lake(made, water)
            for text, value, unit in (("Water level", lake["level"], "m"),
                                      ("Width of the water", lake["wide"], "m"),
                                      ("Deepest water", lake["deep"], "m"),
                                      ("Water in the section", lake["area"], "sq m"),
                                      ("Water for the length", f'=IF($C$3="","",C{row + 3}*$C$3)',
                                       "cu m")):
                boq._row(page, row, ["", text, value, unit])
                row += 1
            row += 1
        if made.levels:
            boq._row(page, row, ["No.", "Level", "Written, m", "Drawn, m", "Check"], True)
            for n, v in enumerate(made.levels, 1):
                row += 1
                bad = not v.moved and abs(v.drawn - v.written) >= CLOSE
                boq._row(page, row, [n, boq._safe(v.name), v.written, v.drawn,
                                     "Does not match, check" if bad else "Fits"])
            row += 2
        boq._row(page, row, ["No.", "Ground", "Distance, m", "Level, m"], True)
        for n, (x, y) in enumerate(points_of(made), 1):
            row += 1
            boq._row(page, row, [n, "", round(float(x), 2), round(made.level(float(y)), 3)])
        row += 2
        for text in (*made.notes, "Measured automatically from the drawing. Check before use."):
            page.cell(row, 1, boq._safe(text))
            row += 1
        boq._widths(page, [6, 34, 16, 24, 24])
        boq._print(page)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def solids(made: Section, length: float = PIECE) -> tuple[list, dict]:
    """The street of a section, drawn out along the road."""
    out, colors = [], {}
    for n, strip in enumerate(made.strips, 1):
        name = f"m{n}"
        colors[name] = (*_rgb(strip.color), 1.0)
        shape = body(made, strip)
        deep = max(made.bottom, float(made.ground[:, 1].min()) - 0.5)
        shape = shape.intersection(box(-1e4, deep, 1e4, 1e4))
        out += [cad._Solid(strip.name or f"Strip {n}", name, part, 0.0, length, upright=True)
                for part in cad._polygons(shapely.set_precision(shape, 0.001))]
    return out, colors


def to_dae(found: list[Section]) -> str:
    made = next(s for s in found if s.strips)
    return cad._write_dae(*solids(made))


def view3d(found: list[Section]) -> dict | None:
    made = next((s for s in found if s.strips), None)
    if not made:
        return None
    parts, colors = solids(made)
    return {**view(parts, []), "colors": colors}
