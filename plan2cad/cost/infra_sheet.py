"""The streets to price, out of a list or a drawing, and the sheets that show what they cost."""

import re
from collections import defaultdict

from shapely.geometry import Polygon, box

from ..model import DrawingError
from ..site import lists
from ..site.drawing import INK, SOFT, Drawing, number
from ..site.street import LOOK
from .infra import COLORS, KERB, PAVINGS, RAISED, STONE, Done, Found, Street

_HEADS = {"name": r"(street|road|name)\b(?!.*(width|length))", "wide": r"width|wide|r\.?o\.?w",
          "long": r"length|long\b", "trucks": r"truck|cvpd|commercial|heavy",
          "paving": r"paving|surface|pavement"}
_WIDTH = re.compile(r"(\d+(?:\.\d+)?)\s*(?:m|mt|mtr|metres?|meters?)?(?![\w.])", re.I)
_ROAD = re.compile(r"road|street|r\.?o\.?w|\bcl\b|cent(?:er|re)", re.I)
SHOWN = 24  # streets with a bar of their own


def _paving(word: str, usual: str) -> str:
    said = word.strip().lower()
    if not said:
        return usual
    for key, how in (("asphalt", r"asph|bitum|tar|flex"), ("blocks", r"block|paver"),
                     ("concrete", r"conc|cc\b|rigid|rcc")):
        if re.match(how, said):
            return key
    raise DrawingError(f"“{word[:30]}” is no paving. Write asphalt, blocks or concrete.")


def typed(text: str, trucks: float, paving: str) -> list[Street]:
    """Lines like “Main road, 18, 640”, and after that trucks a day and the paving."""
    out = []
    for n, line in enumerate(filter(None, (t.strip() for t in re.split(r"[\n;]", text))), 1):
        # “1,200” is one number only where the other commas stand before a blank.
        comma = r",(?!\d{3}(?:\D|$))|\t" if ", " in line else r"[,\t]"
        cells = [c.strip() for c in re.split(comma, line)]
        if not 3 <= len(cells) <= 5:
            raise DrawingError(f"Line {n}, “{line[:40]}”, needs a name, the width and the length "
                               "in metres. Trucks a day and the paving may follow.")
        out.append(Street(cells[0][:60] or f"Street {n}",
                          lists.number(cells[1], f"the width in line {n}"),
                          lists.number(cells[2], f"the length in line {n}"),
                          lists.number(cells[3], f"the trucks in line {n}")
                          if len(cells) > 3 and cells[3] else trucks,
                          _paving(cells[4] if len(cells) > 4 else "", paving)))
    return out


def read(content: bytes, name: str, trucks: float, paving: str) -> tuple[list[Street], list[str]]:
    """An Excel or CSV list, or the middle lines of a drawing: a layer for each width."""
    if name.rpartition(".")[2].lower() in ("dwg", "dxf"):
        return _drawn(content, name, trucks, paving)
    for cells in lists.sheets(content, name).values():
        rows = lists.rows(cells, _HEADS, ("wide", "long"))
        if rows:
            break
    else:
        raise DrawingError("The list needs the headings Street, Width m and Length m. Trucks a "
                           "day and Paving may be added.")
    return [Street((r.get("name") or f"Street {n}")[:60],
                   lists.number(r["wide"], f"the width of street {n}"),
                   lists.number(r["long"], f"the length of street {n}"),
                   lists.number(r["trucks"], f"the trucks of street {n}")
                   if r.get("trucks") else trucks,
                   _paving(r.get("paving", ""), paving)) for n, r in enumerate(rows, 1)], []


def _drawn(content, name, trucks, paving) -> tuple[list[Street], list[str]]:
    _, lines, notes = lists.drawn(content, name)
    long: dict[str, float] = defaultdict(float)
    for layer, line in lines:
        long[layer] += line.length
    out, left = [], []
    for layer, metres in long.items():
        found = _WIDTH.findall(layer)
        wide = [float(v) for v in found if 3 <= float(v) <= 150]
        if len(wide) == 1 and _ROAD.search(layer):
            out.append(Street(layer[:60], wide[0], metres, trucks, paving))
        else:
            left.append(layer)
    if not out:
        raise DrawingError("Draw the middle line of every street, and write the width in the name "
                           "of its layer, such as ROAD 18 M.")
    if left:
        notes.append(f"Not counted, because the layer names no road with a width: "
                     f"{', '.join(left[:6])}{' and more' if len(left) > 6 else ''}.")
    notes.append("Lengths are those of the middle lines. Where streets cross, the crossing is "
                 "counted in both.")
    return out, notes


# -- sheets -- #

def draw(found: Found, notes: list[str] = ()) -> Drawing:
    out = _bars(found)
    kinds: dict[tuple, list[Done]] = defaultdict(list)
    for s in found.streets:
        kinds[s.street.wide, s.street.paving, tuple((x.name, x.thick) for x in s.layers)].append(s)
    out.pages = [_section(same) for same in kinds.values()][:30]
    _tell(out, found, list(notes), len(kinds))
    return out


def _bars(found: Found) -> Drawing:
    """What each street costs, without tax, by what the money goes into."""
    rows = sorted(found.streets, key=lambda s: -s.net)
    rest = rows[SHOWN:]
    rows = rows[:SHOWN]
    parts = list(dict.fromkeys(x.part for s in found.streets for x in s.lines))
    tints = ("#b79c78", "#565c64", "#b9786a", "#d99a86", "#8fa3b8", "#c9a24b", "#5f93b8", "#7d8f5f")
    most, high = max(s.net for s in rows) or 1, 8.0
    k, top = 150 / most, len(rows) * high
    out = Drawing((-62, -14, 190, top + 6), "What the streets cost", graph=True,
                  signs=["Engineer", "Quantity surveyor"])
    for n, p in enumerate(parts):
        out.colors[p.upper().replace(" ", "-")] = (30, 8, 1, 11, 5, 40, 140, 3)[n % 8]
    for n, s in enumerate(rows):
        y, x = top - (n + 1) * high + 1.5, 0.0
        out.text((-3, y + 3.9), s.street.name[:34], "NAMES", 2.5, align="right", bold=True)
        out.text((-3, y + 0.4), f"{s.street.wide:g} m wide, {number(s.street.long, 0)} m long",
                 "NAMES", 1.9, color=SOFT, align="right")
        for i, p in enumerate(parts):
            money = sum(x.cost or 0 for x in s.lines if x.part == p)
            if money * k > 0.01:
                out.area(box(x, y, x + money * k, y + 5), p.upper().replace(" ", "-"),
                         tints[i % 8])
                x += money * k
        open_ = " + bitumen" if any(v.rate is None for v in s.lines) else ""
        out.text((x + 2, y + 2.5), lakh(s.net) + open_, "MONEY", 2.3, align="left")
    x = 0.0
    for i, p in enumerate(parts):
        out.area(box(x, -6.5, x + 3, -3.5), p.upper().replace(" ", "-"), tints[i % 8])
        out.text((x + 4, -5), p, "NAMES", 2.0, align="left")
        x += 9 + out.mm(1.1 * len(p) + 3)
    if rest:
        out.text((0, -11), f"{len(rest)} more streets, {lakh(sum(s.net for s in rest))}, are in "
                           "the table", "NAMES", 2.0, color=SOFT, align="left")
    return out


def lakh(rupees: float) -> str:
    if rupees >= 1e7:
        return f"Rs {rupees / 1e7:,.2f} crore"
    return f"Rs {rupees / 1e5:,.2f} lakh" if rupees >= 1e5 else f"Rs {number(rupees, 0)}"


def _section(same: list[Done]) -> Drawing:
    """The layers are thin beside the width, so heights are drawn larger."""
    s = same[0]
    w, k = s.street.wide, max(2.0, s.street.wide / 8)
    deep = sum(x.thick for x in s.layers) + 0.5
    out = Drawing((-0.06 * w, -k * (deep + 0.12) - 0.2 * w, 1.06 * w, k * 0.3 + 0.07 * w),
                  f"Section {w:g} m, {PAVINGS[s.street.paving].lower()}", graph=True,
                  signs=["Engineer"])
    out.colors |= {n.upper().replace(" ", "-"): c for n, c in zip(
        COLORS, (32, 42, 9, 251, 250, 12, 254))}
    x = 0.0
    road = None
    for p in s.parts:
        a, b = x, x + p.width
        x = b
        if p.name in ("Carriageway", "Service road", "Shared street"):
            y = 0.0
            for layer in reversed(s.layers):
                _bed(out, a, b, y, layer.thick, layer.name, k)
                y -= layer.thick
            _bed(out, a, b, y, 0.5, "Ground rolled", k)
            if p.name != "Service road" and (road is None or p.width > road[1] - road[0]):
                road = a, b
        else:
            up = KERB if p.name in RAISED else 0.0
            up = LOOK[p.name][1] if p.name == "Cycle track" else up
            if p.name in ("Trees and lights", "Median"):
                out.area(box(a, -0.3 * k, b, up * k), "GREEN", LOOK[p.name][0], INK, 0.13)
            else:
                blocks = [("Blocks on sand", 0.095)]
                blocks += [("Base", 0.2)] if p.name != "Parking" else [
                    (q.name, q.thick) for q in reversed(s.beds)]
                for name, thick in blocks:
                    _bed(out, a, b, up, thick, name, k)
                    up -= thick
        out.dim((a, k * 0.3), (b, k * 0.3), 0.0, size=1.9)
        out.label(box(a, k * 0.3 + out.mm(3), b, k * 0.3 + out.mm(8)),
                  [(p.name, 2.2, False)], "TEXT")
    a, b = road
    y = 0.0
    for n, layer in enumerate([*reversed(s.layers), None]):
        thick, name = (layer.thick, layer.name) if layer else (0.5, "Ground rolled")
        mid, low = y - thick / 2, -k * deep - out.mm(7 + 5 * n)
        at = a + (b - a) * (0.12 + 0.05 * (len(s.layers) - n))  # no line through a word
        out.line([(at, mid * k), (at, low)], "TEXT", SOFT, 0.13)
        out.line([(at, low), (at + out.mm(3), low)], "TEXT", SOFT, 0.13)
        out.text((at + out.mm(4), low), f"{name}, {thick * 1000:.0f} mm", "TEXT", 2.3,
                 align="left")
        y -= thick
    out.text((w / 2, k * 0.3 + 0.05 * w), "Heights are drawn larger than widths", "TEXT", 2.0,
             color=SOFT)
    out.table("Streets with this section", ["Street", "Length m", "Rs a metre"], [
        [x.street.name, float(round(x.street.long, 2)), round(x.net / x.street.long, 2)]
        for x in same])
    return out


def _bed(out, a, b, top, thick, name, k) -> None:
    out.area(Polygon([(a, top * k), (b, top * k), (b, (top - thick) * k), (a, (top - thick) * k)]),
             name.upper().replace(" ", "-"), COLORS[name], INK, 0.13)


def _tell(out: Drawing, found: Found, notes: list[str], kinds: int) -> None:
    w, streets = found.wish, found.streets
    long = sum(s.street.long for s in streets)
    short = found.missing
    out.check(not short, f"{lakh(found.net)} without tax, {lakh(found.total)} with {w.gst:g}% GST"
              if not short else f"{lakh(found.net)} without tax, and still without the price of "
              + " and ".join(f"{number(v, 1)} {u}s of {_short(t)}" for t, (v, u) in
                             _joined(short).items()),
              "" if not short else "The books have no price for them. Type today's price")
    out.check(None, f"{lakh(found.net / long * 1000)} a kilometre over {number(long, 0)} m",
              "Without tax")
    low = [s.street.name for s in streets if s.axles < 2 and s.street.paving == "asphalt"]
    if low:
        out.check(None, f"Few trucks at {', '.join(low[:5])}{' and more' if len(low) > 5 else ''}: "
                        "the layers of 2 million axles were taken, the least of the charts",
                  "IRC 37:2012. Village roads may be thinner by IRC SP 72")
    if w.cbr < 5:
        out.check(None, "Below footpaths, cycle tracks and parking the ground has to be improved "
                        "to a CBR of 5%. That is not in the sum", "IRC SP 63:2004, note of table 1")
    if w.cbr < 8 and any(s.street.trucks >= 450 for s in streets):
        out.check(None, "Roads with 450 trucks a day and more need chosen soil with a CBR of 8% "
                        "on top of the ground. It is not in the sum", "IRC 37:2012")
    if kinds > 30:
        out.check(None, f"30 of {kinds} sections are drawn")
    out.table("What it costs", None, [
        ["Streets", len(streets)], ["Length, m", float(round(long, 2))],
        *([p, round(sum(x.cost or 0 for s in streets for x in s.lines if x.part == p), 2)]
          for p in dict.fromkeys(x.part for s in streets for x in s.lines)),
        ["Without tax, Rs", found.net], [f"GST {w.gst:g}%, Rs", round(found.total - found.net, 2)],
        ["Together, Rs", found.total]])
    out.table("Streets", ["Street", "Width m", "Length m", "Rs", "Rs a metre"], [
        [s.street.name, float(s.street.wide), float(round(s.street.long, 2)), s.net,
         round(s.net / s.street.long, 2)] for s in streets])
    out.table("Pavements", ["Street", "Trucks a day", "Million axles", "Paving",
                            "Layers from the top, mm"], [
        [s.street.name, round(s.street.trucks), round(s.axles, 2), PAVINGS[s.street.paving],
         " + ".join(f"{x.thick * 1000:.0f}" for x in reversed(s.layers))] for s in streets])
    lines = found.sums()
    for part in dict.fromkeys(x.part for x in lines):
        mine = [x for x in lines if x.part == part]
        out.table(part, ["Item", "Unit", "Amount", "Rate Rs", "Cost Rs"], [
            [x.text + (f" ({x.how[0].lower() + x.how[1:]})" if x.how else ""), x.unit,
             round(x.amount, 2), "no price" if x.rate is None else x.rate, x.cost] for x in mine]
            + [["Together", "", None, None, round(sum(x.cost or 0 for x in mine), 2)]])
    used = {r.code: r for x in lines for r in x.rates if r.code != "typed"}
    out.table("Where the rates come from", ["Item of the book", "Rs", "Unit", "Book"], [
        [r.text, r.rate, r.unit, r.source] for _, r in sorted(used.items())])
    out.notes += [*notes,
                  "Widths by IRC 86, 103 and SP 118. Asphalt by IRC 37:2012, blocks by IRC SP "
                  "63:2004, concrete by IRC SP 62:2014 with a joint every 3.25 m and a base as for "
                  "a CBR of 4%. IRC 37 has a newer edition of 2018.",
                  f"Loose stone is {STONE:g} times the rolled layer (IRC 19). Chips weigh 1.5 t in "
                  "a loose cubic metre, an assumption.",
                  "Not in the sum: lamps, trees, signs and lines, side drains and gullies, water, "
                  "gas and power lines, carting soil further than 50 m, filling, land, design and "
                  "supervision, surprises.",
                  *(["Manholes are of the one size in the book, for a 150 mm sewer and 1.50 m "
                     "deep. Large pipes need larger ones."] if w.drain or w.sewer else []),
                  "A first estimate. An engineer has to test the ground, count the trucks and sign "
                  "the design."]


def _joined(short: dict) -> dict[str, tuple[float, str]]:
    out: dict[str, tuple[float, str]] = {}
    for text, (v, u) in short.items():
        key = "Bitumen emulsion" if "emulsion" in text else "Bitumen"
        out[key] = (out.get(key, (0.0,))[0] + v, u)
    return out


def _short(text: str) -> str:
    return text[0].lower() + text[1:]

