"""Read a DXF into the shared model without changing any coordinate."""

import copy
import io
import math
import re
from collections import Counter

import ezdxf
import ezdxf.filemanagement
import ezdxf.recover
from ezdxf import bbox
from ezdxf.document import Drawing
from ezdxf.lldxf.encoding import decode_dxf_unicode, has_dxf_unicode
from ezdxf.lldxf.tagger import binary_tags_loader

from .cad_export import (
    _INSUNITS,
    _WALL_NAME,
    UNIT_TO_METRES,
    _block_parts,
    _entity_segments,
    _transformed,
)
from .model import DrawingError, Item, flaw

_MAX_DEPTH = 8
_MAX_ITEMS = 250_000
_OFTEN = 8  # a block used so often is unpacked once and then copied
_CODED_BREAK = re.compile(r"\\U\+00[01]", re.IGNORECASE)  # it would split the file
_INHERIT = "\0"  # the layer of whatever the block is placed on


# Markers AutoCAD wants inside these, which small programs often leave out.
_MARKERS = {
    b"LWPOLYLINE": b"AcDbPolyline", b"MTEXT": b"AcDbMText", b"HATCH": b"AcDbHatch",
    b"SPLINE": b"AcDbSpline", b"ELLIPSE": b"AcDbEllipse",
}
# Modelled in 3D: a plan needs none of them, and damaged data in one stops the whole file.
_MODELLED = {b"3DSOLID", b"BODY", b"REGION", b"SURFACE", b"EXTRUDEDSURFACE", b"LOFTEDSURFACE",
             b"REVOLVEDSURFACE", b"SWEPTSURFACE", b"PLANESURFACE"}
_COMMON = {b"5", b"6", b"8", b"48", b"60", b"62", b"67", b"330", b"370", b"420", b"440"}


def _mended(content: bytes) -> bytes:
    """The same file with the missing markers put in and without 3D solids."""
    lines = [line.strip(b"\r") for line in content.split(b"\n")]
    pairs = [(lines[i].strip(), lines[i + 1]) for i in range(0, len(lines) - 1, 2)]
    # These shapes came after release 12, so the file cannot be as old as it says.
    names = [value.strip() for _, value in pairs]
    if b"$ACADVER" in names:
        at = names.index(b"$ACADVER") + 1
        if at < len(pairs) and names[at] in (b"AC1006", b"AC1009"):
            pairs[at] = (b"1", b"AC1015")
    elif b"HEADER" in names:
        at = names.index(b"HEADER") + 1
        pairs[at:at] = [(b"9", b"$ACADVER"), (b"1", b"AC1015")]
    else:
        pairs[:0] = [(b"0", b"SECTION"), (b"2", b"HEADER"), (b"9", b"$ACADVER"),
                     (b"1", b"AC1015"), (b"0", b"ENDSEC")]
    out, i = [], 0
    while i < len(pairs):
        end = i + 1
        while end < len(pairs) and pairs[end][0] != b"0":
            end += 1
        head, body = pairs[i], pairs[i + 1:end]
        if head[0] == b"0" and head[1].strip() in _MODELLED:
            i = end
            continue
        marker = _MARKERS.get(head[1].strip()) if head[0] == b"0" else None
        if marker and not any(code == b"100" for code, _ in body):
            split = next((n for n, (code, _) in enumerate(body) if code not in _COMMON), len(body))
            body = [*body[:split], (b"100", b"AcDbEntity"), (b"100", marker), *body[split:]]
        out += [head, *body]
        i = end
    return b"\n".join(part for pair in out for part in pair) + b"\n"


def _plain(content: bytes):
    """A sound file read the short way, or None where the careful way has to look."""
    if content.startswith(b"AutoCAD Binary DXF") or b"$INSUNITS" not in content:
        return None  # without units in the file a default would pass for a stated one
    try:
        info = ezdxf.filemanagement.dxf_stream_info(
            io.StringIO(content.decode("latin-1").replace("\r\n", "\n")))
        text = content.decode(info.encoding, "strict").replace("\r\n", "\n")
        if _CODED_BREAK.search(text):
            return None
        if has_dxf_unicode(text):
            text = decode_dxf_unicode(text)
        doc = ezdxf.read(io.StringIO(text))
        found = doc.audit()
    except Exception:
        return None
    return None if found.errors or found.fixes else doc


def opened(content: bytes):
    """A CAD file as a document. Sound ones take the short way, all others are mended."""
    if content.startswith(b"AutoCAD Binary DXF"):
        doc = Drawing.load(binary_tags_loader(content))
        doc.audit()
        return doc
    return _plain(content) or ezdxf.recover.read(io.BytesIO(content))[0]


def load(content: bytes):
    if b"3DSOLID" in content and b"ENTITIES" in content:
        content = _mended(content)
    try:
        return opened(content)
    except Exception as exc:
        try:
            if b"ENTITIES" not in content:
                raise exc
            return ezdxf.recover.read(io.BytesIO(_mended(content)))[0]
        except Exception:
            raise DrawingError(
                "This file could not be read as a DXF. In AutoCAD use Save As and pick a DXF type."
            ) from exc


def dump(doc) -> bytes:
    """The file of a drawing. Old versions keep their own letters, not UTF-8."""
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode(doc.output_encoding, "dxfreplace")


def _shapes(entity):
    """Yield Item fields for one non-insert entity."""
    kind = entity.dxftype()
    if kind == "LINE":
        a, b = entity.dxf.start, entity.dxf.end
        if (a.x, a.y) != (b.x, b.y):
            yield {"kind": "poly", "pts": [(a.x, a.y), (b.x, b.y)]}
    elif kind in ("ARC", "CIRCLE"):
        normal = entity.dxf.extrusion
        if kind == "ARC" and entity.dxf.start_angle == entity.dxf.end_angle:
            return
        full = kind == "CIRCLE" or (entity.dxf.end_angle - entity.dxf.start_angle) % 360 == 0
        if normal.x or normal.y:
            segments = _entity_segments(entity)
            if segments:
                points = [segments[0][0], *(end for _, end in segments)]
                closed = full and bool(normal.z)
                yield {"kind": "poly", "pts": points[:-1] if closed else points, "closed": closed}
            return
        center = entity.ocs().to_wcs(entity.dxf.center)
        shape = {"c": (center.x, center.y), "r": entity.dxf.radius}
        if full:
            yield {"kind": "circle", **shape}
        else:
            a0, a1 = entity.dxf.start_angle % 360, entity.dxf.end_angle % 360
            if entity.dxf.extrusion.z < 0:  # mirrored block
                a0, a1 = (180 - a1) % 360, (180 - a0) % 360
            yield {"kind": "arc", **shape, "a0": a0, "a1": a1}
    elif kind in ("LWPOLYLINE", "POLYLINE"):
        if kind == "POLYLINE" and not (entity.is_2d_polyline or entity.is_3d_polyline):
            return
        if entity.has_arc:
            for part in entity.virtual_entities():
                yield from _shapes(part)
            return
        if kind == "LWPOLYLINE":
            points = [(v.x, v.y) for v in entity.vertices_in_wcs()]
        else:
            points = [(v.x, v.y) for v in entity.points_in_wcs()]
        points = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
        if len(points) > 1:
            closed = entity.closed if kind == "LWPOLYLINE" else entity.is_closed
            yield {"kind": "poly", "pts": points, "closed": bool(closed and len(points) > 2)}
    elif kind == "MLINE":
        for part in entity.virtual_entities():
            yield from _shapes(part)
    elif kind in ("SPLINE", "ELLIPSE"):
        try:
            curve = entity.construction_tool()
            samples = (curve.vertices(curve.params(48)) if kind == "ELLIPSE"
                       else curve.approximate(48))
            points = [(p.x, p.y) for p in samples]
        except (ArithmeticError, ValueError, ezdxf.DXFError):
            return  # counted by visit
        closed = entity.closed if kind == "SPLINE" else curve.param_span == math.tau
        if closed and points and math.dist(points[0], points[-1]) < 1e-9:
            points.pop()
        yield {"kind": "poly", "pts": points, "closed": closed}
    elif kind in ("TEXT", "ATTRIB", "MTEXT"):
        text = (entity.plain_text() or "").replace("\\~", " ").replace("\n", " ").strip()
        if not text:
            return
        height = entity.dxf.char_height if kind == "MTEXT" else entity.dxf.height
        if kind == "MTEXT":
            direction = entity.get_rotation()
        else:
            direction = entity.dxf.rotation
        a = math.radians(direction)
        # Measured box in the text's own direction, so alignment options do not matter.
        flat = entity.copy()
        if kind == "MTEXT":
            flat.set_rotation(0)
        else:
            flat.dxf.rotation = 0
            flat.dxf.extrusion = (0, 0, 1)  # measure in the text's own plane
        box = bbox.extents([flat], fast=False)
        anchor = entity.dxf.insert
        if kind != "MTEXT" and (entity.dxf.halign or entity.dxf.valign):
            anchor = entity.dxf.get("align_point") or anchor
        if box.has_data:
            dx, dy = box.extmin.x - anchor.x, box.extmin.y - anchor.y
            width, tall = box.size.x, box.size.y
        else:
            dx, dy, width, tall = 0.0, 0.0, len(text) * height * 0.8, height
        x = anchor.x + dx * math.cos(a) - dy * math.sin(a)
        y = anchor.y + dx * math.sin(a) + dy * math.cos(a)
        if kind != "MTEXT" and entity.dxf.extrusion.z < 0:
            # The left-handed box needs its other edge as the new baseline.
            x, y = -x + tall * math.sin(a), y + tall * math.cos(a)
            direction = 180 - direction
        yield {
            "kind": "text", "pts": [(x, y)], "text": text, "h": tall or height,
            "w": width, "rot": direction % 360,
        }


def _plain_matrix(insert) -> tuple | None:
    """Scale, mirror (1 or -1), turn and shift of a block that is only moved, turned, resized."""
    x, y = insert.dxf.get("xscale", 1), insert.dxf.get("yscale", 1)
    if abs(abs(x) - abs(y)) > 1e-9 * abs(x) or tuple(insert.dxf.get("extrusion", (0, 0, 1))) != (
            0, 0, 1):
        return None
    m = insert.matrix44()
    o = m.transform((0, 0, 0))
    a, b = m.transform_direction((1, 0, 0)), m.transform_direction((0, 1, 0))
    return abs(x), 1 if x * y > 0 else -1, (a.x, a.y, b.x, b.y), (o.x, o.y)


def _moved(item: Item, scale: float, mirror: int, turn, shift) -> Item:
    (ax, ay, bx, by), (dx, dy) = turn, shift
    out = copy.copy(item)
    out.pts = [(ax * x + bx * y + dx, ay * x + by * y + dy) for x, y in item.pts]
    if item.c:
        x, y = item.c
        out.c, out.r = (ax * x + bx * y + dx, ay * x + by * y + dy), item.r * scale
    angle = math.degrees(math.atan2(ay, ax))
    if item.kind == "arc":
        a, b = (item.a0, item.a1) if mirror > 0 else (-item.a1, -item.a0)
        out.a0, out.a1 = (a + angle) % 360, (b + angle) % 360
    if item.kind == "text":
        out.h, out.w, out.rot = item.h * scale, item.w * scale, item.rot + angle
    return out


def read_dxf(content: bytes, most: int = _MAX_ITEMS) -> dict:
    return read_doc(load(content), most)


def read_doc(doc, most: int = _MAX_ITEMS, space=None, bare: bool = False) -> dict:
    """The items of an open drawing, or of one of its blocks (``space``). ``bare``: words without
    any line will do."""
    space = doc.modelspace() if space is None else space
    for insert in [e for e in doc.entitydb.values() if e.dxftype() == "INSERT"]:
        # Some programs write 0 for "not scaled".
        for axis in ("xscale", "yscale", "zscale"):
            if insert.dxf.get(axis, 1) == 0:
                insert.dxf.set(axis, 1)
    hidden = {
        layer.dxf.name.lower() for layer in doc.layers if layer.is_off() or layer.is_frozen()
    }
    used = {entity.dxf.get("layer", "0").lower() for entity in space}
    # Walls switched off in the file: without them there is no plan, so show them.
    shown = set()
    if not any(_WALL_NAME.search(name) for name in used - hidden):
        shown = {name for name in used & hidden if _WALL_NAME.search(name)}
        hidden -= shown
    colors = {layer.dxf.name.lower(): layer.color for layer in doc.layers}
    patterns = {layer.dxf.name.lower(): layer.dxf.linetype.upper() for layer in doc.layers}
    items: list[Item] = []
    skipped: dict[str, int] = {}

    times = Counter(e.dxf.name for e in doc.entitydb.values() if e.dxftype() == "INSERT")
    unpacked: dict[str, list[Item] | None] = {}

    def once(name) -> list[Item] | None:
        """What a block that is used often holds, in its own coordinates."""
        if name not in unpacked:
            unpacked[name] = None  # a block that holds itself
            block = doc.blocks.get(name)
            if times[name] >= _OFTEN and block is not None:
                inside: list[Item] = []
                visit((e for e in block if e.dxftype() != "ATTDEF"), _INHERIT, "-", 1, inside)
                unpacked[name] = inside
        return unpacked[name]

    def stamp(insert, layer, top, out) -> bool:
        if patterns.get(layer.lower(), "CONTINUOUS") != "CONTINUOUS":
            return False  # resolve inherited linetypes on this insertion
        matrix = _plain_matrix(insert)
        inside = once(insert.dxf.name) if matrix else None
        if inside is None or matrix[1] < 0 and any(i.kind == "text" for i in inside):
            return False
        if len(out) + len(inside) > most:
            raise DrawingError("This drawing is too large. Save just the plan as a DXF.")
        for item in inside:
            made = _moved(item, *matrix)
            if flaw(made):
                skipped["damaged shape"] = skipped.get("damaged shape", 0) + 1
                continue
            if made.src == _INHERIT:
                made.src = layer
                if not made.pen and layer != _INHERIT:
                    made.pen = f"{colors.get(layer.lower(), 7)}"
            made.id, made.handle = len(out), top
            out.append(made)
        return True

    def visit(entities, parent, handle, depth, items, matrix=None) -> None:
        for entity in entities:
            layer = entity.dxf.get("layer", "0")
            if layer == "0" and parent:
                layer = parent
            if layer.lower() in hidden or entity.dxf.get("invisible", 0):
                continue
            top = handle or entity.dxf.handle or ""
            kind = entity.dxftype()
            if kind == "INSERT":
                if depth < _MAX_DEPTH:
                    copies = entity.multi_insert() if entity.mcount > 1 else [entity]
                    for single in copies:
                        if matrix is None and stamp(single, layer, top, items):
                            visit(single.attribs, layer, top, depth + 1, items)
                            continue
                        try:
                            parts, transform = _block_parts(single, matrix)
                            if transform is None:
                                parts = list(parts)
                        except (ArithmeticError, ValueError, ezdxf.DXFError):
                            skipped["damaged block"] = skipped.get("damaged block", 0) + 1
                            parts, transform = [], None
                        visit(parts, layer, top, depth + 1, items, transform)
                        visit(single.attribs, layer, top, depth + 1, items, matrix)
                else:
                    skipped["block depth"] = skipped.get("block depth", 0) + 1
                continue
            if matrix is not None:
                if kind != "ATTDEF":
                    parts = list(_transformed(entity, matrix))
                    if not parts:
                        skipped[kind] = skipped.get(kind, 0) + 1
                    visit(parts, layer, top, depth, items)
                continue
            if kind == "DIMENSION":
                visit(entity.virtual_entities(), layer, top, depth + 1, items)
                continue
            found = False
            for shape in _shapes(entity):
                found = True
                if len(items) >= most:
                    raise DrawingError("This drawing is too large. Save just the plan as a DXF.")
                color = entity.dxf.get("color", 256)
                if color in (0, 256):
                    color = "" if layer == _INHERIT else colors.get(layer.lower(), 7)
                linetype = entity.dxf.get("linetype", "BYLAYER").upper()
                if linetype == "BYLAYER":
                    linetype = patterns.get(layer.lower(), linetype)
                item = Item(
                    id=len(items), src=layer, handle=top, pen=f"{color}",
                    dashed=any(k in linetype for k in ("DASH", "HIDDEN", "CENTER", "DOT")),
                    **shape,
                )
                if flaw(item):  # damaged in the file: left out and counted, never drawn wrong
                    skipped["damaged shape"] = skipped.get("damaged shape", 0) + 1
                else:
                    items.append(item)
            if not found and kind not in ("POINT", "ATTDEF", "VIEWPORT"):
                skipped[kind] = skipped.get(kind, 0) + 1

    visit(space, None, "", 0, items)
    if not bare and not any(item.kind != "text" for item in items):
        raise DrawingError("This DXF has no lines in model space.")
    unit = _INSUNITS.get(int(doc.header.get("$INSUNITS", 0) or 0))
    return {
        "items": items,
        "unit": unit,
        "mm_per_unit": UNIT_TO_METRES[unit] * 1000 if unit else None,
        "skipped": skipped,
        "shown": sorted(shown),
        "hidden": sorted(used & hidden),
    }
