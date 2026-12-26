"""The correction report: every mark on the print, how it was read and what was done with it."""

import base64
import binascii
import io
import zipfile
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image
from shapely.geometry import Point

from ..edit.elements import Model
from ..marking import is_room
from ..model import Item
from ..site.drawing import Drawing
from ..site.reply import _RELS, _TYPES, _W, _par, _run

STATES = {"made": "Done", "skipped": "Left as it is", "open": "Still open"}
COLORS = {"made": "#1d7a46", "skipped": "#6b7280", "open": "#b3261e"}
KINDS = {"cross": "cross", "strike": "struck out", "loop": "circle", "arrow": "arrow",
         "line": "line", "scribble": "scribble", "other": "stroke"}
MOST_CROP = 400_000


@dataclass
class Row:
    """One mark of the print."""

    no: int
    state: str
    text: str = ""  # as it stands now, corrected by hand or not
    read: str = ""  # as the software first read it
    parts: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)
    why: str = ""
    at: tuple[float, float] | None = None  # metres of the plan
    crop: bytes = b""  # JPEG

    @property
    def drawn(self) -> str:
        words = [KINDS.get(p, "stroke") for p in dict.fromkeys(self.parts)]
        return ", ".join(words) or "words only"

    @property
    def said(self) -> str:
        if not self.text:
            return "no words" + (f' (first read as "{self.read}")' if self.read else "")
        first = f' (first read as "{self.read}")' if self.read and self.read != self.text else ""
        return f'"{self.text}"{first}'

    @property
    def done(self) -> str:
        if self.state == "made":
            return "; ".join(self.changes) or "Done by hand"
        return self.why or ("Nobody has decided yet" if self.state == "open" else "No change")


def picture(data: str) -> bytes:
    """The small picture of a mark as the page sends it back, made anew so that it is surely one."""
    if not data.startswith("data:image/jpeg;base64,") or len(data) > MOST_CROP:
        return b""
    try:
        raw = base64.b64decode(data.split(",", 1)[1], validate=True)
    except (binascii.Error, ValueError):
        return b""
    try:  # the size stands in the head of the file: a small file can hold a huge picture
        with Image.open(io.BytesIO(raw)) as head:
            if head.format != "JPEG" or max(head.size) > 2000:
                return b""
    except (OSError, ValueError, Image.DecompressionBombError):
        return b""
    found = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if found is None:
        return b""
    return cv2.imencode(".jpg", found, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


def _latin(text: str) -> str:
    return text.encode("cp1252", "replace").decode("cp1252")


def sheet(rows: list[Row], m: Model, items: list[Item], source: str) -> Drawing:
    """The plan as it is now with the number of each mark, and the list."""
    lines = []
    for e in m.elements.values():
        if e.kind != "way" and not e.shape.is_empty:
            lines.append((e.kind, e.shape))
    boxes = np.array([s.bounds for _, s in lines] or [(0, 0, 1, 1)])
    low, high = boxes[:, :2].min(0) - 1, boxes[:, 2:].max(0) + 1
    for r in rows:
        if r.at:
            low, high = np.minimum(low, np.array(r.at) - 1), np.maximum(high, np.array(r.at) + 1)
    d = Drawing((*map(float, low), *map(float, high)), "Corrections by hand")
    for i in items:
        if i.kind == "text" or i.dashed:
            continue
        p = np.array([m.to_plan(q) for q in i.outline_points()])
        if len(p) > 1 and (p > low - 0.01).all() and (p < high + 0.01).all():
            d.line(p, "PLAN", "#9aa3af", 0.13, closed=i.closed)
    for kind, shape in lines:
        if kind == "wall":
            d.area(shape, "WALLS", "#d5d9e0", "#374151", 0.18)
    for kind, shape in lines:
        if kind != "wall":
            d.area(shape, "OPENINGS", "#ffffff" if kind == "door" else "#cfe8f5", "#374151", 0.13)
    for i in items:
        if i.kind == "text" and is_room(i.text):
            p = np.array(m.to_plan(i.text_center()))
            if (p > low).all() and (p < high).all():
                d.text(p, _latin(" ".join(i.text.split())), "NAMES", 2.0, color="#6b7280")
    used: list[tuple[float, float]] = []
    for r in rows:
        if r.at is None:
            continue
        x, y = r.at
        step = d.mm(5.2)
        while any(abs(x - u) < step and abs(y - v) < step * 0.9 for u, v in used):
            x += step
        used.append((x, y))
        d.area(Point(x, y).buffer(max(d.mm(1.6 + 0.9 * len(str(r.no))), d.mm(2.2))),
               "CORRECTIONS", COLORS[r.state], "#ffffff", 0.18)
        d.text((x, y), str(r.no), "CORRECTIONS", 2.0, color="#ffffff", bold=True)
    d.table("Corrections", None, [["Marks on the print", len(rows)], *(
        [t, sum(r.state == s for r in rows)] for s, t in STATES.items())])
    d.table("One by one", ["No.", "Drawn", "Written", "Result", "What was done, or why not"], [
        [r.no, r.drawn, _latin(r.said), STATES[r.state], _latin(r.done)] for r in rows])
    d.tables[-1]["wide"] = True
    d.notes += [f"Marked print: {_latin(source)}." if source else "", NOTE]
    d.notes = [n for n in d.notes if n]
    return d


NOTE = ("The marks were read by software and taken over by the person who worked on the plan. "
        "Compare the finished drawing with the marked print before it is used.")

_PICTURE = (
    '<w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/'
    'wordprocessingDrawing" distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{x}" cy="{y}"/>'
    '<wp:docPr id="{n}" name="Mark {n}" descr="Mark {n} on the print"/><a:graphic xmlns:a="http://'
    'schemas.openxmlformats.org/drawingml/2006/main"><a:graphicData uri="http://schemas.openxml'
    'formats.org/drawingml/2006/picture"><pic:pic xmlns:pic="http://schemas.openxmlformats.org/'
    'drawingml/2006/picture"><pic:nvPicPr><pic:cNvPr id="{n}" name="mark{n}.jpg"/><pic:cNvPicPr/>'
    '</pic:nvPicPr><pic:blipFill><a:blip xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
    '2006/relationships" r:embed="mark{n}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
    '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{x}" cy="{y}"/></a:xfrm><a:prstGeom '
    'prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
    '</wp:inline></w:drawing></w:r>')


def _cell(wide: int, inside: str, shade: str = "") -> str:
    fill = f'<w:shd w:val="clear" w:color="auto" w:fill="{shade}"/>' if shade else ""
    return f'<w:tc><w:tcPr><w:tcW w:w="{wide}" w:type="dxa"/>{fill}</w:tcPr>{inside}</w:tc>'


def word(rows: list[Row], title: str, source: str, date: str) -> bytes:
    """The same as a Word document, with the picture of each mark."""
    widths = [600, 3300, 2500, 1200, 2700]
    edge = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="808080"/>' for s in (
        "top", "left", "bottom", "right", "insideH", "insideV"))
    table = [f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/><w:tblBorders>{edge}'
             '</w:tblBorders><w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>'
             + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths) + "</w:tblGrid>"]
    heads = ("No.", "On the print", "Read as", "Result", "What was done, or why not")
    table.append("<w:tr><w:trPr><w:tblHeader/></w:trPr>" + "".join(
        _cell(w, _par(_run(t, True, 10), after=40), "E8ECF2") for w, t in zip(widths, heads))
        + "</w:tr>")
    pictures = {}
    for r in rows:
        shown = _run(r.drawn, False, 10)
        found = cv2.imdecode(np.frombuffer(r.crop, np.uint8), cv2.IMREAD_COLOR) if r.crop else None
        if found is not None:
            pictures[r.no] = r.crop
            h, w = found.shape[:2]
            fit = min(1_950_000 / w, 1_300_000 / h, 9525)
            shown = _PICTURE.format(n=r.no, x=round(w * fit), y=round(h * fit))
        parts = [_run(str(r.no), True, 10), shown, _run(r.said, False, 10),
                 _run(STATES[r.state], True, 10, COLORS[r.state][1:].upper()),
                 _run(r.done, False, 10)]
        table.append("<w:tr><w:trPr><w:cantSplit/></w:trPr>" + "".join(
            _cell(w, _par(p, after=40)) for w, p in zip(widths, parts)) + "</w:tr>")
    count = {s: sum(r.state == s for r in rows) for s in STATES}
    body = [_par(_run("Corrections by hand", True, 15)),
            _par(_run(" / ".join(t for t in (title, f"marked print: {source}" if source else "",
                                             date) if t))),
            _par(_run(", ".join(f"{n} {STATES[s].lower()}" for s, n in count.items() if n)
                      + f", {len(rows)} marks in all.")),
            "".join(table) + "</w:tbl>", _par(_run(""), after=60), _par(_run(NOTE, False, 9,
                                                                         "606060"))]
    page = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="800" '
            'w:bottom="1134" w:left="800" w:header="567" w:footer="567" w:gutter="0"/></w:sectPr>')
    links = "".join(
        f'<Relationship Id="mark{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        f'relationships/image" Target="media/mark{n}.jpg"/>' for n in pictures)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as pack:
        pack.writestr("[Content_Types].xml", _TYPES.replace(
            '<Default Extension="xml"', '<Default Extension="jpg" ContentType="image/jpeg"/>'
            '<Default Extension="xml"'))
        pack.writestr("_rels/.rels", _RELS)
        pack.writestr("word/_rels/document.xml.rels",
                      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships '
                      'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                      f"{links}</Relationships>")
        pack.writestr("word/document.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                      f"<w:document {_W}><w:body>{''.join(body)}{page}</w:body></w:document>")
        for n, data in pictures.items():
            pack.writestr(f"word/media/mark{n}.jpg", data)
    return stream.getvalue()
