"""What a file shows, a building or a road, from the words and layers in it."""

import io
import re

import pypdfium2 as pdfium
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfparser import PDFParser
from pdfminer.pdftypes import resolve1

from . import dwg
from .model import DrawingError

_BUILDING = re.compile(
    r"\b(bed ?room|m\.? ?bed|living|drawing room|dining|kitchen|toilet|wash|bath|w\.?c|"
    r"pantry|pooja|puja|store|study|balcony|terrace|passage|lobby|foyer|closet|wardrobe|"
    r"stair(?:case)?|lift|ground floor|first floor|floor plan|door|window|lintel|sill|cabin|"
    r"reception|office|conference|garage|porch|verandah?|sitout|walls?|bhk|flat|unit|house|roof|column|floor|"
    r"muro|planta|cocina|ba\u00f1o|escalera|dormitorio|\w*w\u00e4nde|fenster|t\u00fcr|k\u00fcche|"
    r"mur|porte|fen\u00eatre|cuisine|chambre)s?\b", re.I)
_ROAD = re.compile(
    r"\b(road|carriage ?way|kerbs?|curbs?|lane|median|foot ?path|side ?walk|cycle ?track|"
    r"junction|highway|chainage|zebra|crossing|asphalt|r\.?o\.?w|right of way|street|muz|"
    r"service lane|bus (?:stop|bay|lane)|traffic|centre ?line|lane marking|camber|"
    r"road level|flyover|divider|service road|green strip)s?\b", re.I)
PICTURES = ("jpg", "jpeg", "png", "tif", "tiff", "bmp", "webp")


def find(content: bytes, name: str) -> dict:
    """``kind`` is plan, road, survey or unsure. Unsure is for the user to answer."""
    ending = name.rpartition(".")[2].lower()
    if ending in PICTURES:
        return {"kind": "plan"}
    if ending in ("csv", "txt", "xlsx", "asc", "xyz", "pnt"):
        return {"kind": "survey"}
    if ending == "pdf":
        texts = _pdf(content)
        if not any(t.strip() for t in texts):
            return {"kind": "plan"}  # a scan: only plans can be read from a picture
    elif ending in ("dwg", "dxf"):
        texts = _cad(dwg.to_dxf(content) if ending == "dwg" else content)
    else:
        raise DrawingError("Open a photo, PDF, DWG or DXF file, or a list of survey points.")
    return {"kind": judge(texts)}


def judge(texts: list[str]) -> str:
    """Different words count, not how often one of them stands there."""
    text = "\n".join(t.replace("_", " ").replace("-", " ") for t in texts)
    building, road = ({re.sub(r"\W", "", w.lower()) for w in find.findall(text)}
                      for find in (_BUILDING, _ROAD))
    if len(building) >= 1.5 * len(road) and building:
        return "plan"
    if len(road) >= 1.5 * len(building) and road:
        return "road"
    return "unsure"


def _pdf(content: bytes) -> list[str]:
    try:
        doc = pdfium.PdfDocument(content)
        try:
            pages = [doc[n].get_textpage().get_text_range() for n in range(min(len(doc), 5))]
        finally:
            doc.close()
    except pdfium.PdfiumError as exc:
        raise DrawingError("This PDF could not be read. It may be damaged or locked.") from exc
    return pages if not any(p.strip() for p in pages) else pages + _layers(content)


def _layers(content: bytes) -> list[str]:
    """A PDF saved from CAD keeps the names of the layers."""
    try:
        catalog = PDFDocument(PDFParser(io.BytesIO(content))).catalog
        groups = resolve1(resolve1(catalog["OCProperties"])["OCGs"])
        names = [resolve1(g)["Name"] for g in groups]
    except Exception:  # most files have none, and nothing depends on it
        return []
    return [n.decode("utf-16", "replace") if n[:2] in (b"\xfe\xff", b"\xff\xfe")
            else n.decode("latin-1") for n in names if isinstance(n, bytes)]


def _cad(content: bytes) -> list[str]:
    """Layers that are used, and all words. Read as plain lines, since only words count."""
    lines = content.decode("utf-8", "replace").splitlines()
    used, kind = set(), ""
    for code, value in zip(lines[::2], lines[1::2]):
        code = code.strip()
        if code == "0":
            kind = value.strip()
        elif code == "8" or code in ("1", "3") and kind in ("TEXT", "MTEXT", "ATTRIB"):
            used.add(re.sub(r"\\[A-Za-z][^;\\]*;", " ", value))
    return sorted(used)
