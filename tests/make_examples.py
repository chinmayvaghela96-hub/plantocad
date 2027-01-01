"""Make the example files and start page pictures: python -m tests.make_examples"""

import io
import math
from dataclasses import replace
from pathlib import Path

import ezdxf
import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, MultiPoint, Polygon, box
from shapely.ops import linemerge, voronoi_diagram

from plan2cad import compare, convert, update
from plan2cad.roads import job
from plan2cad.site import (
    analysis,
    audit,
    comply,
    details,
    highway,
    landuse,
    layout,
    parking,
    permit,
    plot,
    rooms,
    scheme,
    street,
    survey,
)
from plan2cad.site import around as place
from tests import photos
from tests.plans import bungalow, flat, house, to_pdf

OUT = Path(convert.__file__).parent / "static" / "examples"


def road() -> list[LineString]:
    """Kerbs of a dual carriageway with a bend, a side street and a crossing street."""
    limit = box(-210, -120, 210, 150)
    turn = np.linspace(0, math.radians(28), 30)
    r = 260
    axis = LineString([(-300, 0), *((-40 + r * math.sin(a), r - r * math.cos(a)) for a in turn),
                       (-40 + r * math.sin(turn[-1]) + 260 * math.cos(turn[-1]),
                        r - r * math.cos(turn[-1]) + 260 * math.sin(turn[-1]))])
    street = LineString([(-60, -200), (-75, 220)]).buffer(5.2)
    side = LineString([(95, 40), (140, -200)]).buffer(3.6)
    median = axis.buffer(1.0, cap_style="flat").difference(street.buffer(7))
    area = axis.buffer(11.7, cap_style="flat").union(street).union(side)
    area = area.buffer(8).buffer(-8).difference(median.buffer(-0.45).buffer(0.45))
    line = area.intersection(limit).boundary.difference(limit.boundary.buffer(0.01))
    line = linemerge(line) if line.geom_type != "LineString" else line
    return list(getattr(line, "geoms", [line]))


def road_dxf() -> bytes:
    doc = ezdxf.new("R2010", units=6)
    doc.layers.add("KERB", color=5)
    for g in road():
        doc.modelspace().add_lwpolyline(list(g.coords), dxfattribs={"layer": "KERB"})
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode()


def svg(shapes, view, ground) -> str:
    """``shapes``: (points, stroke, width, fill, closed) with y up; ``view`` = x0, y0, x1, y1."""
    x0, y0, x1, y1 = view
    body = []
    for points, stroke, width, fill, closed in shapes:
        path = "M" + "L".join(f"{x - x0:.2f} {y1 - y:.2f}" for x, y in points)
        body.append(f'<path d="{path}{"Z" if closed else ""}" fill="{fill}" stroke="{stroke}" '
                    f'stroke-width="{width}" fill-rule="evenodd"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {x1 - x0:.1f} {y1 - y0:.1f}">'
            f'<rect width="100%" height="100%" fill="{ground}"/>{"".join(body)}</svg>')


def around(cx, cy, wide):
    return cx - wide / 2, cy - wide * 0.3125, cx + wide / 2, cy + wide * 0.3125


def road_picture(content: bytes, view) -> str:
    made = job.run(job.read(content, "road.dxf"))
    d = job.outline(made)
    ox, oy = made.origin * made.unit
    view = (view[0] - ox, view[1] - oy, view[2] - ox, view[3] - oy)
    shapes = []
    for n, ring in enumerate(d["surface"]):  # the outside first, then the islands
        shapes.append((ring, "#e8ebee", 0.4, "#a9bd8f" if n else "#4d5863", True))
    for name, width in (("solid", 0.25), ("lanes", 0.25), ("dashed", 0.25), ("yellow", 0.2),
                        ("bars", 0.5), ("stops", 0.4)):
        color = "#ffd23f" if name == "yellow" else "#fff"
        shapes += [(line, color, width, "none", False) for line in d[name]]
    shapes += [(line, "none", 0, "#fff", True) for line in d["shapes"]]
    return svg(shapes, view, "#c7d3b4")


def plan_picture(truth) -> str:
    data = convert.read(to_pdf(truth)[0], "house.pdf")
    k = data["scale"]["mm_per_unit"]
    color = {"A-WALL": "#16202b", "A-DOOR": "#c25a00", "A-GLAZ": "#0a86b8",
             "A-ANNO-DIMS": "#c02748"}
    shapes, points = [], []
    for item in data["items"]:
        if item["layer"] not in color:
            continue
        if item["kind"] == "poly":
            line = item["pts"]
        elif item["kind"] == "arc":
            sweep = (item["a1"] - item["a0"]) % 360
            line = [(item["c"][0] + item["r"] * math.cos(math.radians(item["a0"] + sweep * i / 20)),
                     item["c"][1] + item["r"] * math.sin(math.radians(item["a0"] + sweep * i / 20)))
                    for i in range(21)]
        else:
            continue
        line = [(x * k / 1000, y * k / 1000) for x, y in line]
        points += line
        shapes.append((line, color[item["layer"]], 0.07 if item["layer"] == "A-WALL" else 0.04,
                       "none", item.get("closed", False)))
    p = np.array(points)
    (x0, y0), (x1, y1) = p.min(0), p.max(0)
    wide = max(x1 - x0, (y1 - y0) * 1.6) * 1.12
    return svg(shapes, around((x0 + x1) / 2, (y0 + y1) / 2, wide), "#edf2f8")


def tint(color) -> str:
    """Colours of the compare tool are shares of red, green and blue."""
    if isinstance(color, str):
        return color
    return "#" + "".join(f"{round(c * 255):02x}" for c in color)


def art_picture(art, view, ground, skip=()) -> str:
    """A picture of a drawing of the site tools. ``skip``: layers that are left out."""
    x0, y0, x1, y1 = view
    body, wide = [], x1 - x0
    for a in art:
        if a["group"] in skip or a["kind"] == "text":
            continue
        width = a["width"] * wide / 900
        rings = a["points"] if a["kind"] == "area" else [a["points"]]
        if a["kind"] == "lines":
            rings = np.reshape(a["points"], (-1, 4))
        close = bool(a["kind"] == "area" or a.get("closed"))
        path = ""
        for r in rings:
            p = r if hasattr(r[0], "__len__") else list(zip(r[::2], r[1::2]))
            path += "M" + "L".join(f"{x - x0:.2f} {y1 - y:.2f}" for x, y in p) + "Z" * close
        if a["kind"] == "area":
            edge = f' stroke="{a["edge"]}" stroke-width="{width:.3f}"' if a["edge"] else ""
            body.append(f'<path d="{path}" fill="{a["color"]}" fill-opacity="{a["alpha"]}" '
                        f'fill-rule="evenodd"{edge}/>')
        else:
            body.append(f'<path d="{path}" fill="none" stroke="{tint(a["color"])}" '
                        f'stroke-width="{width:.3f}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {wide:.1f} {y1 - y0:.1f}">'
            f'<rect width="100%" height="100%" fill="{ground}"/>{"".join(body)}</svg>')


def mistakes():
    """The flat with the slips a tired draftsman makes."""
    truth = flat()
    swap = {"3800": "3900", "4800 x 3600": "4600 x 3600", "BED ROOM 2": "BED ROOM 1",
            "KITCHEN": "KITCHAN"}
    for n, (layer, kind, data) in enumerate(truth.items):
        if kind == "text" and data[2] in swap:
            truth.items[n] = layer, kind, (data[0], data[1], swap.pop(data[2]), data[3])
        elif layer == "A-OTHER" and kind == "poly" and data[0][0] == (7860, 1380 + 4 * 270):
            truth.items[n] = layer, kind, ([(x, y + 40) for x, y in data[0]], data[1])
    n = next(n for n, i in enumerate(truth.items) if i[0] == "A-WALL" and (230, 230) in i[2][0])
    layer, kind, data = truth.items[n]
    truth.items[n] = layer, kind, ([(230, 252) if p == (230, 230) else p for p in data[0]], data[1])
    assert not swap
    return truth


def a_set() -> dict[str, bytes]:
    """A flat where one wall moved, and two drawings that were made on the old plan."""
    names = {"A-WALL": "BASE-WALL", "A-DOOR": "BASE-DOOR", "A-GLAZ": "BASE-WINDOW"}
    sizes = {"3800 x 4000": "4100 x 4000", "1500 x 2000": "1200 x 2000",
             "1500 x 1885": "1200 x 1885"}

    def base(late=False, own=None) -> bytes:
        doc = ezdxf.new("R2010", units=4, setup=True)
        space = doc.modelspace()

        def m(p):
            return (p[0] + (300 if late and 4000 <= p[0] <= 4150 and p[1] >= 5000 else 0), p[1])

        for layer, kind, data in flat().items:
            if own and layer not in names:
                continue
            look = {"layer": names[layer] if own else layer}
            if kind == "poly":
                space.add_lwpolyline([m(p) for p in data[0]], close=data[1], dxfattribs=look)
            elif kind == "arc":
                space.add_arc(m(data[0]), *data[1:], dxfattribs=look)
            else:
                text = sizes.get(data[2], data[2]) if late else data[2]
                space.add_text(text, height=data[1], rotation=data[3], dxfattribs=look
                               ).set_placement(m(data[0]))
        if own:
            own(doc, space)
        out = io.StringIO()
        doc.write(out)
        return out.getvalue().encode()

    def electrical(doc, space):
        for name, color in (("E-LIGHT", 2), ("E-SWITCH", 1), ("E-WIRE", 3), ("E-NOTE", 7)):
            doc.layers.add(name, color=color)
        switch, lamp = doc.blocks.new("SWITCH"), doc.blocks.new("LAMP")
        switch.add_circle((0, 0), 70)
        switch.add_line((50, 50), (170, 170))
        lamp.add_circle((0, 0), 160)
        for a in (45, 135, 225, 315):
            c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
            lamp.add_line((160 * c, 160 * s), (0, 0))
        for lamp_at, switch_at in (((2130, 7060), (3950, 6300)), ((8000, 6900), (5830, 6300)),
                                   ((2630, 1500), (4950, 3000)), ((4950, 7600), (4225, 7300)),
                                   ((6500, 1400), (7650, 3000))):
            space.add_line(lamp_at, switch_at, {"layer": "E-WIRE", "linetype": "DASHED"})
            space.add_blockref("LAMP", lamp_at, {"layer": "E-LIGHT"})
            space.add_blockref("SWITCH", switch_at, {"layer": "E-SWITCH"})
        space.add_text("ELECTRICAL LAYOUT", height=250, dxfattribs={"layer": "E-NOTE"}
                       ).set_placement((0, -900))

    def furniture(doc, space):
        doc.layers.add("F-FURNITURE", color=6)
        for name, w, h in (("BED", 1800, 2000), ("WARDROBE", 600, 1800), ("SOFA", 2100, 850),
                           ("BASIN", 550, 450)):
            block = doc.blocks.new(name)
            block.add_lwpolyline([(0, 0), (w, 0), (w, h), (0, h)], close=True)
            block.add_line((0, h * 0.75), (w, h * 0.75))
        for name, at in (("BED", (1200, 7050)), ("WARDROBE", (3420, 6100)), ("BED", (7900, 7050)),
                         ("SOFA", (1300, 300)), ("BASIN", (4160, 8300))):
            space.add_blockref(name, at, {"layer": "F-FURNITURE"})
        space.add_text("FURNITURE LAYOUT", height=250, dxfattribs={"layer": "F-FURNITURE"}
                       ).set_placement((0, -900))

    return {"set-old.dxf": base(), "set-new.dxf": base(True),
            "set-electrical.dxf": base(own=electrical), "set-furniture.dxf": base(own=furniture)}


def new_road() -> tuple[bytes, bytes]:
    """A surveyed strip of rolling land with a few houses, and the corners of a road through it."""
    way = np.array([(0, 0), (255, 24), (430, 175), (720, 160)], float)
    path, rng = LineString(way), np.random.default_rng(8)
    dx, dy = 253100.0, 2547300.0

    def level(x, y):
        return (61 + 1.7 * math.sin(x / 88) + 1.1 * math.cos(x / 47 + 1) + 0.012 * y
                + 0.9 * math.sin((x + y) / 130))

    rows = []

    def add(p, code="GL"):
        rows.append(f"{len(rows) + 1},{p[0] + dx:.3f},{p[1] + dy:.3f},"
                    f"{level(*p) + rng.normal(0, 0.012):.3f},{code}")

    for s in np.arange(0, path.length + 1, 14):
        a = np.array(path.interpolate(s).coords[0])
        b = np.array(path.interpolate(min(s + 1, path.length)).coords[0])
        c = np.array(path.interpolate(max(s - 1, 0)).coords[0])
        d = (b - c) / np.hypot(*(b - c))
        for off in (-34, -26, -18, -11, -5, 0, 5, 11, 18, 26, 34):
            add(a + np.array([-d[1], d[0]]) * (off + rng.normal(0, 0.5)) + d * rng.normal(0, 1))
    for n, (x, y, w, h) in enumerate(((120, 32, 14, 9), (300, 92, 12, 10), (520, 132, 16, 9),
                                      (600, 186, 11, 11)), 1):
        for p in ((x, y), (x + w, y), (x + w, y + h), (x, y + h)):
            add(p, f"BLD{n}")
    for x, y in ((60, -14), (92, 25), (208, 38), (356, 95), (398, 170), (470, 191), (640, 149)):
        add((x, y), "TREE")
    for x in (40, 90, 140, 190, 240):
        add((x, 0.094 * x + 13), "EP")
    corners = [f"{n},{x + dx:.3f},{y + dy:.3f},{r}" for n, ((x, y), r) in enumerate(
        zip(way, ("", 120, 150, "")), 1)]
    return ("\n".join(["Point,Easting,Northing,Level,Code", *rows]).encode(),
            "\n".join(["Point,Easting,Northing,Radius", *corners]).encode())


def accident_list() -> tuple[bytes, bytes]:
    """Three invented roads and three years of invented accidents: most of them anywhere, some
    in one bad place on the ring road."""
    import datetime as dt

    ways = {"RING-ROAD": [(0, 0), (900, 60), (1900, 40), (2900, 180), (3800, 160)],
            "STATION-ROAD": [(900, 60), (960, 700), (930, 1500)],
            "MARKET-ROAD": [(2900, 180), (2860, 800), (3000, 1450)]}
    doc = ezdxf.new()
    doc.units = 6
    for name, way in ways.items():
        doc.layers.add(name)
        doc.modelspace().add_lwpolyline(way, dxfattribs={"layer": name})
    rng = np.random.default_rng(28)
    lines = {n: LineString(w) for n, w in ways.items()}
    spots = [("RING-ROAD", rng.uniform(0, lines["RING-ROAD"].length)) for _ in range(16)]
    spots += [("RING-ROAD", 1900 + rng.normal(0, 70)) for _ in range(17)]
    spots += [(n, rng.uniform(0, lines[n].length)) for n in ("STATION-ROAD", "MARKET-ROAD")
              for _ in range(6)]
    rows, busy = [], [1, 1, 1, 1, 1, 2, 3, 4, 6, 6, 5, 4, 4, 4, 4, 5, 6, 8, 10, 10, 9, 7, 4, 2]
    for name, s in spots:
        at = lines[name].interpolate(s)
        x, y = at.x + rng.normal(0, 4), at.y + rng.normal(0, 4)
        day = dt.date(2023, 1, 1) + dt.timedelta(days=int(rng.integers(0, 1096)))
        hour = rng.choice(24, p=np.array(busy) / sum(busy))
        kind = rng.choice(["Pedestrian", "Rear end", "Head on", "Side swipe", "Overturned"],
                          p=[0.3, 0.25, 0.12, 0.23, 0.1])
        who = "Two-wheeler" if kind == "Pedestrian" else rng.choice(
            ["Two-wheeler+Car", "Two-wheeler+Truck", "Car+Auto", "Two-wheeler+Bus"])
        killed = int(rng.random() < 0.22)
        grievous = int(rng.random() < 0.45) if killed else int(rng.random() < 0.6)
        rows.append((day, f"{day:%d.%m.%Y},{hour:02d}:{int(rng.integers(0, 60)):02d},{killed},"
                          f"{grievous},{int(rng.integers(0, 3))},{who},{kind},{x:.1f},{y:.1f}"))
    text = io.StringIO()
    doc.write(text)
    return ("\n".join(["Date,Time,Killed,Grievous,Minor,Vehicles,Kind,X,Y",
                       *(r for _, r in sorted(rows))]).encode(), text.getvalue().encode())


def tool_pictures() -> None:
    def save(name, drawing, view, skip=("DIMENSIONS",)):
        text = art_picture(drawing.outline()["art"], view, "#edf2f8", skip)
        (OUT / f"{name}.svg").write_text(text, encoding="utf-8")

    corner = Polygon([(0, 0), (26, 0), (29, 24), (2, 28)])
    save("plot", plot.draw(corner, plot.Wish(road=18)), around(14, 10, 62))
    wish = parking.Wish("inside", every=8.2, bikes=40)
    level = Polygon([(0, 0), (58, 0), (58, 38), (0, 38)])
    save("parking", parking.draw(level, parking.typed_columns(level, wish), wish),
         around(29, 19, 63))
    land = Polygon([(0, 0), (140, -12), (175, 90), (90, 150), (-20, 110)])
    save("layout", layout.draw(land, layout.Wish(9, 18)), around(78, 66, 215))
    points = survey.read((OUT / "survey.csv").read_bytes(), "survey.csv")
    cx, cy = (points.xyz[:, :2].min(0) + points.xyz[:, :2].max(0)) / 2
    save("survey", survey.draw(points), around(cx, cy, 150), ("SPOT-LEVEL", "GRID"))
    points = survey.read((OUT / "new-road.csv").read_bytes(), "new-road.csv")
    line = highway.read_line((OUT / "new-road-line.csv").read_bytes(), "new-road-line.csv")
    made = highway.draw(points, highway.Wish(), line)[0]
    cx, cy = (points.xyz[:, :2].min(0) + points.xyz[:, :2].max(0)) / 2
    save("highway", made, around(cx - 50, cy, 290), ("GRID", "CHAINAGE", "CURVES"))
    made = scheme.draw(scheme.read((OUT / "village.dxf").read_bytes(), "village.dxf"),
                       scheme.Wish())
    save("scheme", made, around(500, 385, 720), ("ORIGINAL-PLOT",))
    made = street.draw(street.Wish(24))
    save("street", made, around(12, 1.2, 25.5), ("DIMENSIONS", "BOUNDARY"))
    made = details.make(rooms.typed("toilet", 2.4, 1.8), details.Wish(sheets=("toilet",)))[0]
    here = landuse.Wish(250)
    save("landuse", landuse.draw(landuse.around_place(place.fetch(23.0262, 72.5535), here), here),
         around(0, 0, 420), ("NUMBERS", "LEGEND"))
    near = analysis.make(place.fetch(23.0262, 72.5535), analysis.Wish())[1]
    x, y = near.more["plot"]
    save("site", near, around(x + 10, y, 130))
    save("rules", comply.make(rooms.read((OUT / "flat-wrong.pdf").read_bytes(), "flat.pdf"),
                              comply.Wish())[0], around(5.2, 4.6, 15.5))
    made = permit.make([rooms.read((OUT / f"house-{n}.pdf").read_bytes(), "house.pdf")
                        for n in ("ground", "first")], permit.Wish(wide=12, deep=20))[0]
    x0, y0, x1, y1 = made.box
    save("approval", made, around((x0 + x1) / 2, (y0 + y1) / 2 + 2, 34))
    marked = audit.draw(audit.run((OUT / "flat-mistakes.pdf").read_bytes(), "flat.pdf"))[0]
    save("audit", marked, around(3.6, 2.6, 10.5))
    save("details", made, around(2.05, 7.35, 5.0))
    base = update.changed(*(update.open_file((OUT / n).read_bytes(), n)
                            for n in ("set-old.dxf", "set-new.dxf")))
    made = update.update(base, (OUT / "set-electrical.dxf").read_bytes(), "E.dxf").made
    (OUT / "update.svg").write_text(art_picture(compare.outline(made)["art"], around(
        4300, 6700, 6400), "#edf2f8"), encoding="utf-8")
    old, new = (compare.read((OUT / n).read_bytes(), n)[0] for n in ("old.dxf", "new.dxf"))
    d = compare.outline(compare.run(old, new))
    x0, y0, x1, y1 = d["box"]
    view = around((x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, 1.6 * (y1 - y0)) * 1.06)
    (OUT / "compare.svg").write_text(art_picture(d["art"], view, "#edf2f8"), encoding="utf-8")


def village(count=60, wide=1000.0, high=760.0, seed=2, turn=0.0, road=True) -> tuple[bytes, bytes]:
    """A made-up village map with crooked fields, and the list of its owners."""
    rng = np.random.default_rng(seed)
    w, h = wide, high
    site = Polygon([(0, 0), (w * .55, -h * .06), (w, h * .03), (w * 1.02, h * .6), (w * .93, h),
                    (w * .4, h * 1.06), (-w * .02, h * .9)])
    cols = round((count * w / h) ** 0.5)
    rows = math.ceil(count / cols)
    x, y = np.meshgrid((np.arange(cols) + .5) / cols * w, (np.arange(rows) + .5) / rows * h)
    p = np.c_[x.ravel(), y.ravel()] + rng.normal(0, .2, (cols * rows, 2)) * [w / cols, h / rows]
    cells = voronoi_diagram(MultiPoint(p), envelope=site.buffer(w)).geoms
    fields = [f for c in cells for f in shapely.get_parts(c.intersection(site)) if f.area > 300]
    doc = ezdxf.new("R2010", units=6)
    space = doc.modelspace()
    for name, color in (("SURVEY-PLOTS", 1), ("NUMBERS", 7), ("DP-ROAD", 8)):
        doc.layers.add(name, color=color)
    lines = ["Plot,Owner,Survey no,Tenure,Area"]
    for n, f in enumerate(fields, 1):
        f = affinity.rotate(f, turn, origin=(0, 0))
        space.add_lwpolyline(list(f.exterior.coords)[:-1], close=True,
                             dxfattribs={"layer": "SURVEY-PLOTS"})
        q = f.representative_point()
        space.add_text(str(n), height=9, dxfattribs={"layer": "NUMBERS", "insert": (q.x, q.y)})
        lines.append(f"{n},Owner {n},{100 + n}/1,{'New' if n % 9 == 4 else 'Old'},"
                     f"{f.area * rng.uniform(.99, 1.01):.0f}")
    if road:
        band = affinity.rotate(box(-60, h * .47, w * 1.1, h * .47 + 24), turn, origin=(0, 0))
        space.add_lwpolyline(list(band.exterior.coords)[:-1], close=True,
                             dxfattribs={"layer": "DP-ROAD"})
    out = io.StringIO()
    doc.write(out)
    return doc.encode(out.getvalue()), "\n".join(lines).encode()


def version(pdf: bytes, late: bool) -> bytes:
    """The example house as a CAD file. The later one has three changes."""
    data = convert.read(pdf, "house.pdf")
    k = data["scale"]["mm_per_unit"]
    doc = ezdxf.new(units=4)
    space, swings = doc.modelspace(), 0
    for i in data["items"]:
        look = {"layer": i["layer"]}
        doc.layers.add(i["layer"]) if i["layer"] not in doc.layers else None
        if i["kind"] == "poly":
            space.add_lwpolyline([(x * k, y * k) for x, y in i["pts"]], close=i["closed"],
                                 dxfattribs=look)
        elif i["kind"] == "arc":
            swings += 1
            if late and swings == 1:  # a door is gone
                continue
            space.add_arc([v * k for v in i["c"]], i["r"] * k, i["a0"], i["a1"], dxfattribs=look)
        elif i["kind"] == "text":
            text = i["text"].replace("BED ROOM", "STUDY") if late else i["text"]
            space.add_text(text, height=i["h"] * k, rotation=i["rot"], dxfattribs=look | {
                "insert": [v * k for v in i["pts"][0]]})
            if late and text.startswith("LIVING"):  # a new cupboard
                x, y = (v * k for v in i["pts"][0])
                space.add_lwpolyline([(x - 900, y - 1500), (x + 900, y - 1500), (x + 900, y - 1000),
                                      (x - 900, y - 1000)], close=True)
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode()


def half_a_set() -> bytes:
    """The approval drawings of the house, without the sheet of the landscape and the
    wall, and without a key plan."""
    plans = [rooms.read((OUT / f"house-{n}.pdf").read_bytes(), "a.pdf", 0)
             for n in ("ground", "first")]
    made = permit.make(plans, permit.Wish(floors=2, wide=20, deep=26, number="FP 12"))
    kept = [d for d in made if not d.name.startswith("Landscape")]
    return replace(kept[0], pages=kept[1:]).to_pdf()


def main() -> None:
    OUT.mkdir(exist_ok=True)
    truth = house(4)
    (OUT / "house.pdf").write_bytes(to_pdf(truth)[0])
    gray, _, _ = photos.sheet(truth)
    (OUT / "house-photo.jpg").write_bytes(photos.as_file(photos.photo(gray, 3)))
    content = road_dxf()
    (OUT / "road.dxf").write_bytes(content)
    (OUT / "road.svg").write_text(road_picture(content, around(60, 25, 130)), encoding="utf-8")
    (OUT / "junction.svg").write_text(road_picture(content, around(-66, 0, 78)), encoding="utf-8")
    (OUT / "plan.svg").write_text(plan_picture(truth), encoding="utf-8")
    for name, late in (("old.dxf", False), ("new.dxf", True)):
        (OUT / name).write_bytes(version((OUT / "house.pdf").read_bytes(), late))
    (OUT / "flat.pdf").write_bytes(to_pdf(flat())[0])
    (OUT / "house-ground.pdf").write_bytes(to_pdf(bungalow())[0])
    (OUT / "house-first.pdf").write_bytes(to_pdf(bungalow(True))[0])
    (OUT / "flat-wrong.pdf").write_bytes(to_pdf(flat(True))[0])
    (OUT / "flat-mistakes.pdf").write_bytes(to_pdf(mistakes())[0])
    (OUT / "approval-set.pdf").write_bytes(half_a_set())
    for name, content in a_set().items():
        (OUT / name).write_bytes(content)
    for name, content in zip(("village.dxf", "owners.csv"), village()):
        (OUT / name).write_bytes(content)
    for name, content in zip(("accidents.csv", "accident-roads.dxf"), accident_list()):
        (OUT / name).write_bytes(content)
    for name, content in zip(("new-road.csv", "new-road-line.csv"), new_road()):
        (OUT / name).write_bytes(content)
    tool_pictures()


if __name__ == "__main__":
    main()
