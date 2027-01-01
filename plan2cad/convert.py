"""Whole pipeline: file in, checked and layered drawing out, plus CAD exports."""

import hashlib
import io
import math
import pickle
import re
import threading
from collections import OrderedDict

import ezdxf
from ezdxf.enums import TextEntityAlignment
from shapely.geometry import MultiPoint, Point, Polygon

from . import (
    balconies,
    cad_export,
    dwg,
    dxf_reader,
    ifcread,
    marking,
    pdf_reader,
    poured,
    safe,
    shafts,
    storeys,
    written,
)
from .classify import classify, is_cast
from .model import (
    DIMS,
    DOOR,
    LAYERS,
    OTHER,
    PATTERN,
    TEXT,
    WALL,
    WINDOW,
    DrawingError,
    Item,
    usable,
)
from .paper import sheet as paper_sheet
from .scale import (
    MM_PER_POINT,
    bare_unit,
    check_dimensions,
    find_scale,
    imperial,
    match_dimensions,
    parse_length,
    uses_units,
)

PICTURES = ("jpg", "jpeg", "png", "tif", "tiff", "bmp", "webp")


def _first_plan(content: bytes) -> int:
    """The page of the lowest floor above ground; an application form in front is no plan."""
    floors = storeys.floor_pages(content)
    above = [f for f in floors if f["level"] >= 0] or floors
    return above[0]["page"] if above else pdf_reader.first_plan(content)


def read(content: bytes, filename: str, page: int = 1) -> dict:
    """``page`` 0 opens the first page that has a floor plan on it.

    One file goes through several tools, so the last ones are kept in memory.
    """
    extension = filename.rpartition(".")[2].lower()
    key = "file", hashlib.sha256(content).hexdigest(), extension
    if (known := _known((*key, page))) is None:
        known = _read(content, extension, page)
        _remember((*key, page), known)
        if known.get("page") and known["page"] != page:
            _remember((*key, known["page"]), known)
    return known


def _read(content: bytes, extension: str, page: int) -> dict:
    if extension == "dwg":
        content, extension = dwg.to_dxf(content), "dxf"
    if extension in ("heic", "heif"):
        raise DrawingError("This is an iPhone HEIC picture. Share it as JPG, or set Camera, "
                           "Formats to Most Compatible, and try again.")
    if extension in PICTURES:
        return _read_paper(paper_sheet.open_picture(content), "picture", 1, 1)
    if extension == "ifc":
        return _read_ifc(content, page)
    if extension not in ("pdf", "dxf"):
        raise DrawingError("Upload a DWG, DXF, IFC or PDF, or a JPG or PNG picture of a floor "
                           "plan.")
    if extension == "pdf":
        page = page or _first_plan(content)
        source = pdf_reader.read_pdf(content, page)
        if source["is_scan"]:
            result = _read_paper(pdf_reader.page_picture(content, page), "scan",
                                 source["pages"], source["page"])
            floors = storeys.floor_pages(content) if source["pages"] > 1 else []
            result["floors"] = storeys.complete(floors, result["areas"], result["page"])
            return result
        if not any(item.kind != "text" for item in source["items"]):
            raise DrawingError("No lines were found on this page. Try another page.")
        declared = None
        drawn = _drawn_words(source)
    else:
        source = dxf_reader.read_dxf(content)
        declared = source["mm_per_unit"]
        drawn = []
    source["items"] += drawn
    result = analyse(source["items"], declared=declared, page=source.get("size"),
                     cad=extension == "dxf")
    result["type"] = extension
    result["pages"], result["page"] = source.get("pages", 1), source.get("page", 1)
    result["warnings"] = []
    floors = storeys.floor_pages(content) if result["pages"] > 1 else []
    result["floors"] = storeys.complete(floors, result["areas"], result["page"])
    if drawn:
        result["warnings"].append("The letters on this page are drawn as lines, so names and "
                                  "sizes were read like on a scan. Check them.")
    if source.get("has_image"):
        if any(area["openings"] for area in result["areas"]):
            result["warnings"].append(
                "Part of this page is a picture. Only real lines were converted.")
        elif traced := _pasted_plan(content, source):
            return traced
        else:
            result["warnings"].append("Part of this page is a picture, and no floor plan was "
                                      "found in it. Only real lines were converted.")
    if source.get("skipped"):
        kinds = ", ".join(f"{n} {kind}" for kind, n in sorted(source["skipped"].items()))
        result["warnings"].append(f"Not shown here, but kept in the DXF: {kinds}.")
    if source.get("shown"):
        names = ", ".join(source["shown"])
        result["warnings"].append(f"The wall layer was switched off in this file and is shown: "
                                  f"{names}.")
    if source.get("hidden"):
        names = ", ".join(source["hidden"][:8])
        result["warnings"].append(f"Layers switched off in the file were left out: {names}.")
    return result


def _drawn_words(source: dict) -> list[Item]:
    """Names and sizes of a page without room names: CAD programs often plot letters as lines."""
    items = source["items"]
    written = [item for item in items if item.kind == "text"]
    if len(items) < 100 or len(written) > 200 or any(
            marking.is_room(i.text) for i in written):
        return []
    import cv2
    import numpy as np

    from .paper import words

    # Only the short strokes: no wall or size line runs through the letters then.
    wide, high = source["size"]
    k = min(10, 5000 / max(wide, high))
    picture = np.full((round(high * k), round(wide * k)), 255, np.uint8)
    strokes = []
    for item in items:
        points = np.array(item.outline_points())
        if len(points) > 1 and np.ptp(points, axis=0).max() <= 14:
            places = np.c_[points[:, 0], high - points[:, 1]] * k * 16
            cv2.polylines(picture, [np.round(places).astype(np.int32)], item.closed, 0,
                          max(2, round(k * 0.4)), cv2.LINE_AA, 4)
            middle = (points.min(0) + points.max(0)) / 2
            strokes.append((item, *middle))
    if len(strokes) < 30:
        return []
    middles = np.array([(x, y) for _, x, y in strokes])
    found = words.read(picture, words.find_quickly(picture))
    in_feet = words.uses_feet([word.text for word in found])
    out = []
    for number, word in enumerate(found, max(item.id for item in items) + 1):
        text = word.text
        if parse_length(text) is None and (sizes := words.sizes(text, in_feet)):
            text = sizes[0][0]
        across, up = (word.high, word.wide) if word.upright else (word.wide, word.high)
        left = max(0, int(word.middle[0] - across / 2))
        top = max(0, int(word.middle[1] - up / 2))
        ink = np.argwhere(picture[top:top + int(up) + 1, left:left + int(across) + 1] < 128)
        if not len(ink):
            continue
        (y0, x0), (y1, x1) = ink.min(0), ink.max(0) + 1  # the letters without room around them
        x0, x1, y0, y1 = (left + x0) / k, (left + x1) / k, high - (top + y1) / k, (
            high - (top + y0) / k)
        inside = np.flatnonzero((middles > (x0, y0)).all(1) & (middles < (x1, y1)).all(1))
        letters = sum(c.isalnum() for c in text)
        if any(x0 - i.w <= i.pts[0][0] <= x1 and y0 - i.h <= i.pts[0][1] <= y1 for i in written):
            continue
        if word.sure < 0.8 or len(inside) < letters or not (
            letters >= 3 or marking._ROOM_WORDS.search(text) or ("'" in text and parse_length(text))
        ) or any(c.isalpha() and ord(c) > 0x24F for c in text):
            continue  # a window or a chair that looks a little like a letter
        for n in inside:
            strokes[n][0].outline = True
        w, h = (y1 - y0, x1 - x0) if word.upright else (x1 - x0, y1 - y0)
        out.append(Item(number, "text", [(x1, y0) if word.upright else (x0, y0)], text=text,
                        w=float(w), h=float(h), rot=90.0 if word.upright else 0.0, outline=True))
    return out


def _pasted_plan(content: bytes, source: dict) -> dict | None:
    """A scanned plan inside a sheet whose frame and title are real lines."""
    try:
        found = _read_paper(pdf_reader.page_picture(content, source["page"]), "scan",
                            source["pages"], source["page"])
    except DrawingError:
        return None
    kinds = [item["layer"] for item in found["items"] if item["kind"] != "text"]
    if DOOR not in kinds and WINDOW not in kinds:
        return None
    return found


def _read_paper(gray, kind: str, pages: int, page: int) -> dict:
    """A photo or scan: trace it, then treat it like any other drawing."""
    from .paper.read import read_paper

    found = read_paper(gray)
    fit = found["fit"]
    result = analyse(found["items"], declared=1.0 if fit.scale else None)
    result |= {"type": kind, "pages": pages, "page": page, "picture": found["picture"]}
    warnings = ["This was traced from a picture: walls, doors, windows, sizes and names. "
                "Furniture is not traced. Compare it with the photo underneath."]
    openings = sum(len(b.holes) for b in found["bands"])
    if openings < 2 and not fit.scale:
        warnings.insert(0, "This may not be a floor plan: no doors, windows or sizes were "
                           "recognised in it. Check the picture.")
    if fit.scale:
        result["scale"] |= {
            "source": "paper", "agree": fit.agree, "of": fit.of, "proven": True, "note": "",
        }
        if fit.agree < 0.5 * fit.of:
            result["scale"] |= {
                "proven": False,
                "note": f"Only {fit.agree} of {fit.of} written sizes fit the drawing. "
                        "Check one known size.",
            }
        loose = fit.walls - fit.fixed
        if loose:
            warnings.append(
                f"{fit.fixed} of {fit.walls} wall lines are exact from the written sizes. The "
                f"other {loose} were measured on the picture and may be a few centimetres off.")
        misses = [s.text or s.word.text for s in fit.sizes if not s.ok]
        if misses:
            warnings.append("These written sizes were not used, because they did not match the "
                            f"walls or could not be read well: {', '.join(misses[:8])}.")
    else:
        result["scale"] |= {
            "mm_per_unit": None, "proven": False, "source": "", "agree": 0, "of": fit.of,
            "note": "Too few written sizes could be read to be sure of the scale. "
                    "Set one known size.",
        }
    result["warnings"] = warnings
    return _plain(result)


def _plain(value):
    """The same data without numpy numbers, which cannot be sent to the browser."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value.item() if hasattr(value, "item") else value


def _read_ifc(content: bytes, page: int) -> dict:
    """A building model from Revit, ArchiCAD or another program: every storey is one page."""
    model = ifcread.read(content)
    drawn = [(s, items) for s in sorted(model.storeys, key=lambda s: s.elevation)
             if s.walls and (items := ifcread.plan(s))]
    if not drawn:
        raise DrawingError("No storey with walls was found in this IFC file.")
    ground = next((n for n, (s, _) in enumerate(drawn) if s.elevation > -0.5 and s.spaces),
                  next((n for n, (s, _) in enumerate(drawn) if s.elevation > -0.5), 0))
    at = min(page - 1, len(drawn) - 1) if page else ground
    storey, items = drawn[at]
    for item in items:
        item.src, item.sure = item.layer, True
    result = analyse(items, declared=1.0, cad=True)
    names = [s.name or f"Storey {n + 1}" for n, (s, _) in enumerate(drawn)]
    for area in result["areas"]:
        area["name"] = names[at]
    result |= {"type": "ifc", "pages": len(drawn), "page": at + 1, "floors": [], "storeys": names}
    result["warnings"] = [
        f"This is {names[at]}, cut 1.2 m above its floor. Doors and windows stand where the model "
        "has them. The side a door opens to is drawn as the file says it, so check a few."]
    left = sum(model.unsupported.values())
    if left:
        result["warnings"].append(f"{left} shapes of the model are of a kind that is not read "
                                  "and are left out of this plan.")
    lost = [w.name or w.global_id for w in storey.walls if not w.area]
    if lost:
        result["warnings"].append(f"{len(lost)} walls have no shape and are not drawn: "
                                  + ", ".join(lost[:3]) + ("…" if len(lost) > 3 else "."))
    return result


def analyse(
    items: list[Item], declared: float | None = None, chosen: float | None = None,
    page: tuple[float, float] | None = None, cad: bool = False,
) -> dict:
    """``chosen`` is a scale the user set by hand; it always wins."""
    everything = items
    items = [item for item in items if item.kind == "text" or not item.outline]
    for item in everything:
        if item.kind != "text" and item.outline:  # part of a letter: nothing to measure
            item.layer, item.sure = TEXT, True
    matches = match_dimensions(items)
    bare, certain = bare_unit(items, matches, chosen or declared)
    if bare:
        matches = match_dimensions(items, bare)
    if chosen:
        if not (math.isfinite(chosen) and 1e-6 < chosen < 1e7):
            raise DrawingError("That scale is not valid.")
        scale = {"mm_per_unit": chosen, "source": "user", "agree": 0, "of": len(matches),
                 "proven": True, "note": ""}
    else:
        scale = find_scale(items, matches, declared, cad, page)
        if not certain:
            scale["proven"] = False
            scale["note"] = "The written sizes look like centimetres. Check one known size."
    issues, dimensions, areas = [], [], []
    solid = None
    if not cad:
        solid = poured.find(items, page, bare, scale["mm_per_unit"] if scale["proven"] else None)
        if chosen and not solid:  # a size set by hand is a little off, the walls are the same
            solid = poured.find(items, page, bare)
    if solid and not scale["proven"]:
        scale = {"mm_per_unit": solid["mm_per_unit"], "source": "rooms", "agree": solid["agree"],
                 "of": solid["of"], "proven": True, "note": ""}
    if scale["mm_per_unit"]:
        dimensions, used = check_dimensions(matches, scale["mm_per_unit"])
        if scale["source"] != "rooms":
            scale["agree"], scale["of"] = sum(d["ok"] for d in dimensions), len(dimensions)
        if scale["source"] == "note" and certain and declared is None and not cad and (
            scale["agree"] >= max(4, 0.8 * scale["of"])
        ):  # the printed scale and the written sizes say the same
            scale["proven"], scale["note"] = True, ""
        issues = [
            {
                "kind": "dimension",
                "message": f'Written "{d["text"]}" ({d["written"]:.0f} mm) but the line measures '
                f'{d["measured"]:.0f} mm.',
                "at": [list(p) for p in d["line"]],
                "ids": [d["id"]],
            }
            for d in dimensions
            if not d["ok"]
        ]
        found, areas = classify(items, scale["mm_per_unit"], used, page, bare,
                                 marks=uses_units(matches),
                                 filled=solid["walls"] if solid else set())
        issues += found
        known = {item.id for item in everything}
        everything = everything + [item for item in items if item.id not in known]
        storeys.name_areas(items, areas)
        ratio = scale["mm_per_unit"] / MM_PER_POINT
        if not cad and ratio >= 390 and not solid and not any(a.get("name") for a in areas):
            # Walls are thinner than a pen here. What looks like rooms are tables and plots.
            areas = []
            for item in everything:
                if item.layer in (WALL, DOOR, WINDOW):
                    item.layer, item.sure = OTHER, True
            issues = [i for i in issues if i["kind"] == "dimension"] + [{
                "kind": "no_walls", "at": [], "ids": [],
                "message": f"This is drawn at 1:{ratio:.0f}, so it is a site or a land layout and "
                           "not a floor plan. No walls were looked for. It can be saved as CAD "
                           "at true size."}]
    return {
        "items": [item.to_dict() for item in usable(everything)],
        "scale": scale,
        "dimensions": dimensions,
        "issues": issues,
        "areas": areas,
        "units": "ft" if imperial(matches) or (solid and solid["feet"]) else "mm",
        "page_size": page,
    }


def _bytes_of(doc) -> bytes:
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def corner_of(items: list[Item]) -> tuple[float, float]:
    """Lower left corner of the drawing; it becomes 0,0 in the CAD file."""
    points = [p for item in items if item.kind != "text" for p in item.outline_points()]
    return min((p[0] for p in points), default=0.0), min((p[1] for p in points), default=0.0)


def build_dxf(
    items: list[Item], mm_per_unit: float, doors: list[list[Item]] | None = None,
    marks: dict | None = None,
) -> bytes:
    """Write a layered DXF in millimetres at real size."""
    return _bytes_of(dxf_document(items, mm_per_unit, doors, marks))


def _write(target, item: Item, layer: str, at, k: float) -> None:
    """One line, arc or text in a CAD file."""
    style = {"layer": layer}
    if item.dashed:
        style |= {"linetype": "DASHED", "ltscale": 10}
    if item.kind == "poly" and len(item.pts) == 2:
        target.add_line(at(item.pts[0]), at(item.pts[1]), dxfattribs=style)
    elif item.kind == "poly":
        target.add_lwpolyline([at(p) for p in item.pts], close=item.closed, dxfattribs=style)
    elif item.kind == "circle":
        target.add_circle(at(item.c), item.r * k, dxfattribs=style)
    elif item.kind == "arc":
        target.add_arc(at(item.c), item.r * k, item.a0, item.a1, dxfattribs=style)
    elif item.kind == "text" and not item.outline:
        height = max(item.h * k, 1.0)
        target.add_text(item.text, height=height, rotation=item.rot, dxfattribs=style) \
            .set_placement(at(item.pts[0]), align=TextEntityAlignment.LEFT)


def dxf_document(items, mm_per_unit, doors=None, marks=None):
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1
    for name, color in LAYERS.items():
        doc.layers.add(name, color=color)
    space = doc.modelspace()
    ox, oy = corner_of(items)
    homes = {}
    for number, group in enumerate(doors or [], 1):
        block = doc.blocks.new(f"DOOR_{number}")
        space.add_blockref(block.name, (0, 0), dxfattribs={"layer": DOOR})
        homes.update({item.id: block for item in group})

    def at(p):
        return ((p[0] - ox) * mm_per_unit, (p[1] - oy) * mm_per_unit)

    for item in items:
        layer = item.layer if item.layer in LAYERS else OTHER
        if layer == OTHER and item.src:
            layer = re.sub(r'[<>/\\":;?*|=`,]', "_", item.src)[:200]  # keep the PDF's own name
            if layer not in doc.layers:
                doc.layers.add(layer, color=LAYERS[OTHER])
        _write(homes.get(item.id, space), item, layer, at, mm_per_unit)
    if marks:
        marking.draw(doc, marks, at, mm_per_unit)
    return doc


def relayer_dxf(content: bytes, items: list[Item], marks: dict | None = None) -> bytes:
    """Keep the user's own DXF exactly as it is and only move entities to clean layers."""
    if content[:4] == b"AC10":
        content = dwg.to_dxf(content)
    doc = dxf_reader.load(content)
    wanted: dict[str, set[str]] = {}
    for item in items:
        wanted.setdefault(item.handle, set()).add(item.layer)
    for name, color in LAYERS.items():
        if name not in doc.layers:
            doc.layers.add(name, color=color)
    cut = getattr(items, "cut", frozenset())
    space = doc.modelspace()
    if cut or any(i.made for i in items):
        _edit(doc, space, items, cut)
    for entity in space:
        layers = wanted.get(entity.dxf.handle)
        # A block holding several kinds of things keeps its own layers.
        # Anything we did not recognise also stays on the layer the user gave it.
        if layers and len(layers) == 1 and layers <= {WALL, DOOR, WINDOW}:
            entity.dxf.layer = next(iter(layers))
    if marks:
        marking.draw(doc, marks, lambda p: (p[0], p[1]), 1.0)
    return _bytes_of(doc)


def _edit(doc, space, items: list[Item], cut) -> None:
    """Exchanges what an edit changed; every other entity of the file stays untouched."""
    for entity in [e for e in space if e.dxf.handle in cut]:
        space.delete_entity(entity)
    if "DASHED" not in doc.linetypes:
        doc.linetypes.add("DASHED", [0.75, 0.5, -0.25])
    for item in items:
        if item.made or item.handle in cut:
            layer = item.layer if item.layer != OTHER or item.src not in doc.layers else item.src
            _write(space, item, layer, lambda p: (p[0], p[1]), 1.0)


def _door_groups(items: list[Item], mm_per_unit: float) -> list[list[Item]]:
    """One group per door, so neighbouring swings that touch are not read as one door."""
    near = 80 / mm_per_unit
    arcs = [i for i in items if i.layer == DOOR and i.kind == "arc"]
    lines = [i for i in items if i.layer == DOOR and i.kind == "poly"]
    groups: list[list[Item]] = []
    for arc in arcs:
        tips = arc.outline_points()
        tips = (tips[0], tips[-1])
        partner = next(  # a double door: two swings that meet in the middle
            (
                g for g in groups
                for other in g
                if other.kind == "arc"
                and abs(other.r - arc.r) < near
                and abs(math.dist(other.c, arc.c) - 2 * arc.r) < near
                and any(math.dist(t, o) < near for t in tips for o in
                        (other.outline_points()[0], other.outline_points()[-1]))
            ),
            None,
        )
        if partner:
            partner.append(arc)
        else:
            groups.append([arc])
    for line in lines:
        best = min(
            ((min(math.dist(p, i.c) for p in line.pts), n)
             for n, g in enumerate(groups) for i in g if i.kind == "arc"),
            default=(math.inf, 0),
        )
        if best[0] < near:
            groups[best[1]].append(line)
        else:
            groups.append([line])
    # Loose door lines with no swing (sliding doors) are clustered later by the exporter.
    return [g for g in groups if any(i.kind == "arc" for i in g)]


def within(items: list[Item], box: list[float] | None, slack: float = 0.0) -> list[Item]:
    """Items touching ``box``; all of them if there is no box."""
    if not box:
        return items
    x0, y0, x1, y1 = box[0] - slack, box[1] - slack, box[2] + slack, box[3] + slack
    out = []
    for item in items:
        xs, ys = zip(*item.outline_points())
        if min(xs) <= x1 and max(xs) >= x0 and min(ys) <= y1 and max(ys) >= y0:
            out.append(item)
    return out


def build_model(
    items: list[Item], mm_per_unit: float, wall_height_m: float, box: list[float] | None = None
):
    """3D model for SketchUp, from exactly the lines the user sees on the wall layers."""
    plan, _, _ = layout(items, mm_per_unit, box)
    try:
        return cad_export.model_of(plan, wall_height_m)
    except cad_export.CadConversionError as exc:
        raise DrawingError(str(exc)) from exc


def _plan_items(items: list[Item], mm_per_unit: float, box: list[float] | None) -> list[Item]:
    items = within(items, box, 100 / mm_per_unit)
    if not any(item.layer == WALL for item in items):
        raise DrawingError("Set at least one line to the Walls layer first.")
    return [item for item in items if item.layer in (WALL, DOOR, WINDOW) and item.kind != "text"]


def mark(
    items: list[Item], mm_per_unit: float, box: list[float] | None = None,
    units: str = "mm",
) -> dict:
    """The marking a draftsman would add, in the drawing's own coordinates."""
    plan, origin, near = layout(items, mm_per_unit, box)
    return marking.mark_plan(plan, near, 1000 / mm_per_unit, origin, units)


def _cast(flat: list[Item], mm_per_unit: float) -> list[list]:
    """Outlines of the walls and columns drawn solid, where build_dxf puts them."""
    points = [p for item in flat for p in item.outline_points()]
    ox, oy = min(p[0] for p in points), min(p[1] for p in points)
    return [[((x - ox) * mm_per_unit, (y - oy) * mm_per_unit) for x, y in item.pts]
            for item in flat if is_cast(item)]


def layout(items: list[Item], mm_per_unit: float, box: list[float] | None = None):
    """Walls and openings in metres, where their 0,0 lies, and the items around the plan."""
    if (model := getattr(items, "model", None)) is not None:
        return _edited(items, model, mm_per_unit, box)
    key = (getattr(items, "key", ""), mm_per_unit, tuple(box or ()))
    if key[0] and (known := _known(key)):
        (plan, (x0, y0, x1, y1)), (ox, oy) = known
        k = 1000 / mm_per_unit
        return plan, (ox, oy), within(
            items, [x0 * k + ox, y0 * k + oy, x1 * k + ox, y1 * k + oy], 5 * k)
    if any(i.made for i in (within(items, box, 0) if box else items)):
        # Never read again what an edit has settled.
        raise DrawingError("This drawing was edited, but its walls were not sent along. Open the "
                           "edited project again.")
    flat = _plan_items(items, mm_per_unit, box)
    try:
        plan = cad_export.layout_dxf(
            build_dxf(flat, mm_per_unit, doors=_door_groups(flat, mm_per_unit)),
            unit="mm", wall_layers=[WALL], cast=_cast(flat, mm_per_unit),
        )
    except cad_export.CadConversionError as exc:
        raise DrawingError(str(exc)) from exc
    # build_dxf moves the plan to its lower left corner; undo that here.
    points = [p for item in flat for p in item.outline_points()]
    ox = min(p[0] for p in points) + plan.origin[0] / mm_per_unit
    oy = min(p[1] for p in points) + plan.origin[1] / mm_per_unit
    k = 1000 / mm_per_unit
    x0, y0, x1, y1 = plan.filled.bounds
    near = within(items, [x0 * k + ox, y0 * k + oy, x1 * k + ox, y1 * k + oy], 5 * k)
    bounds = plan.filled.bounds  # of the plan as read, which decides what lies near
    _open_balconies(plan, near, (ox, oy), k)
    rooms, waiting = _clear_rooms(plan, near, (ox, oy), k)
    _wall_shafts(plan, near, (ox, oy), k)
    _close_rooms(plan, near, rooms, (ox, oy), k)
    _finish_rooms(plan, near, rooms, (ox, oy), k)
    _put_back(plan, waiting)
    plan.openings = cad_export._once(plan.openings)  # a door that closes a room may stand
    if key[0]:
        _remember(key, ((plan, bounds), (ox, oy)))
    return plan, (ox, oy), near


_READ: OrderedDict[tuple, bytes] = OrderedDict()  # files and floors read before
_READ_LOCK = threading.Lock()


def _known(key: tuple):
    """A copy of what was read before: whoever gets it may change it."""
    with _READ_LOCK:
        found = _READ.get(key)
        if found is None:
            return None
        _READ.move_to_end(key)
    return pickle.loads(found)


def _remember(key: tuple, value) -> None:
    data = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
    with _READ_LOCK:
        _READ[key] = data
        while len(_READ) > 16 or sum(map(len, _READ.values())) > 200e6 and len(_READ) > 1:
            _READ.popitem(last=False)


def _edited(items, model, mm_per_unit: float, box):
    """An edited plan: its walls are what the user made them."""
    k = 1000 / mm_per_unit
    if abs(model.per / k - 1) > 1e-6:
        raise DrawingError("The scale was changed after the plan was edited.")
    if box and model.box and max(abs(a - b) for a, b in zip(box, model.box)) > 0.01 * k:
        raise DrawingError("Only the plan that was edited can be used here. Choose it on the "
                           "sheet.")
    plan = model.layout()
    x0, y0, x1, y1 = plan.filled.bounds
    ox, oy = model.origin
    near = within(list(items), [x0 * k + ox, y0 * k + oy, x1 * k + ox, y1 * k + oy], 5 * k)
    return plan, model.origin, near


def _open_balconies(plan, items: list[Item], origin, k: float) -> None:
    """Take the railings and low walls of balconies out of the walls."""
    texts = [(i.text.strip(), Point(_metres([i.text_center()], origin, k)[0])) for i in items
             if i.kind == "text"]
    if not any(balconies.NAME.search(text) for text, _ in texts):
        return
    lines = [line for i in items if i.kind == "poly" and i.layer not in (DIMS, PATTERN)
             and not i.dashed for line in _lines(_metres(i.outline_points(), origin, k))]
    edges, more, found = balconies.edges(
        texts, lines, plan.filled, [o.footprint for o in plan.openings])
    # Lines side by side in a railing look like a window, but windows stand outside the balcony.
    plan.openings = [o for o in plan.openings if not any(
        b.intersection(o.footprint).area > 0.8 * o.footprint.area for b in found)]
    if edges:
        plan.drawn = plan.filled
        for name in ("filled", "solid"):
            left = safe.difference(getattr(plan, name), safe.union_all(edges, 0.0005), 0.0005)
            if more:
                fresh = safe.union_all(more, 0.0005)
                if name == "solid" and plan.openings:
                    fresh = safe.difference(fresh, safe.union_all(
                        [o.footprint for o in plan.openings], 0.0005), 0.0005)
                left = safe.union_all([left, fresh], 0.0005)
            setattr(plan, name, cad_export._tidy(left))


def _put_back(plan, waiting: list) -> None:
    """Walls that were taken away to stand a little further back, where none came."""
    back = [band for band, place in waiting
            if place.intersection(plan.filled).area < 0.7 * place.area]
    if back:
        for name in ("filled", "solid"):
            setattr(plan, name, cad_export._tidy(
                safe.union_all([getattr(plan, name), *back], grid_size=0.0005)))


def _clear_rooms(plan, items: list[Item], origin, k: float) -> tuple[list, list]:
    """Take away what reaches into a room of a written size, and return those rooms.

    Also what was taken away only because another wall is to come behind it."""
    texts = [(i.text.strip(), Point(_metres([i.text_center()], origin, k)[0])) for i in items
             if i.kind == "text"]
    lines = [line for i in items if i.kind == "poly" and i.layer not in (DIMS, PATTERN)
             and not i.dashed for line in _lines(_metres(i.outline_points(), origin, k))]
    rooms = [r for r in written.boxes(texts, lines, plan.filled)
             if r[0].intersects(plan.filled.envelope)]
    if bands := written.reaching_in(rooms, lines, plan.filled):
        plan.drawn = plan.filled if plan.drawn is None else plan.drawn
        gone = safe.union_all([band for band, _ in bands], 0.0005)
        for name in ("filled", "solid"):
            setattr(plan, name, cad_export._tidy(
                safe.difference(getattr(plan, name), gone, 0.0005)))
        for opening in plan.openings:
            if opening.footprint.intersects(gone):
                left = safe.difference(opening.footprint, gone, 0.0005)
                if isinstance(left, Polygon) and left.area > 0.3 * opening.footprint.area:
                    opening.footprint = left
    return rooms, [(band, place) for band, place in bands if place is not None]


def _close_rooms(plan, items: list[Item], rooms: list, origin, k: float) -> None:
    lines, doors = [], [o.footprint for o in plan.openings]
    for item in items:
        if item.kind != "poly" or item.layer in (DIMS, PATTERN) or item.dashed:
            continue
        points = _metres(item.outline_points(), origin, k)
        if item.layer in (DOOR, WINDOW):
            doors.append(MultiPoint(points).envelope.buffer(0.01))
        else:
            lines += _lines(points)
    if made := written.missing(rooms, lines, doors, plan.filled):
        plan.drawn = plan.filled if plan.drawn is None else plan.drawn
        plan.filled = cad_export._tidy(safe.union_all([plan.filled, *made], grid_size=0.0005))
        plan.solid = cad_export._tidy(safe.union_all([plan.solid, *made], grid_size=0.0005))


def _finish_rooms(plan, items: list[Item], rooms: list, origin, k: float) -> None:
    """Doors, windows and walls that are drawn along a room of a written size and were missed."""
    texts = [(i.text.strip(), Point(_metres([i.text_center()], origin, k)[0])) for i in items
             if i.kind == "text"]
    lines, symbols = [], []
    for item in items:
        if item.kind != "poly" or item.layer in (DIMS, PATTERN) or item.dashed:
            continue
        points = _metres(item.outline_points(), origin, k)
        lines += _lines(points)
        if item.layer in (DOOR, WINDOW):
            symbols.append(("door" if item.layer == DOOR else "window",
                            MultiPoint(points).envelope.buffer(0.005)))
    made = written.unfinished(rooms, lines, symbols, texts, plan.filled)
    if not made:
        return
    plan.drawn = plan.filled if plan.drawn is None else plan.drawn
    more = [shape for _, shape in made]
    plan.filled = cad_export._tidy(safe.union_all([plan.filled, *more], grid_size=0.0005))
    if walls := [shape for kind, shape in made if kind == "wall"]:
        plan.solid = cad_export._tidy(safe.union_all([plan.solid, *walls], grid_size=0.0005))
    for kind, shape in made:
        if kind != "wall":
            a, b = shape.exterior.coords[:2]
            plan.openings.append(cad_export.Opening(kind, shape, math.dist(a, b)))


def _metres(points, origin, k: float) -> list:
    return [((x - origin[0]) / k, (y - origin[1]) / k) for x, y in points]


def _lines(points: list) -> list:
    return [(tuple(a), tuple(b)) for a, b in zip(points, points[1:])]


def _wall_shafts(plan, items: list[Item], origin, k: float) -> None:
    """Close the walls round the pipe shafts whose second face is in a pen of its own."""
    texts = [(i.text.strip(), Point(_metres([i.text_center()], origin, k)[0])) for i in items
             if i.kind == "text"]
    if not any(shafts.NAME.search(text) for text, _ in texts):
        return
    lines, rings, doors = [], [], [o.footprint for o in plan.openings]
    for item in items:
        if item.kind != "poly" or item.layer in (DIMS, PATTERN) or item.dashed:
            continue
        points = _metres(item.outline_points(), origin, k)
        if item.layer in (DOOR, WINDOW):
            doors.append(MultiPoint(points).envelope.buffer(0.01))
            continue
        lines += _lines(points)
        if len(points) >= 4 and (item.closed or math.dist(points[0], points[-1]) < 0.01):
            rings.append(Polygon(points))
    made, assumed = shafts.walls(texts, lines, rings, doors, plan.filled)
    if made:
        plan.drawn = plan.filled if plan.drawn is None else plan.drawn
        plan.filled = cad_export._tidy(safe.union_all([plan.filled, *made], grid_size=0.0005))
        plan.solid = cad_export._tidy(safe.union_all([plan.solid, *made], grid_size=0.0005))
    if assumed:
        plan.warnings.append(
            f"{assumed} side(s) of pipe shafts are drawn with a single line. They were given a "
            f"wall of {shafts.ASSUMED * 1000:.0f} mm, or {shafts.BOARD * 1000:.0f} mm where the "
            "shaft is narrow. Check them.")
