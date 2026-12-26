"""The marked plan as it comes in: a photo, a scan, or a PDF with comments in it."""

import io
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from pypdfium2 import raw

from .. import pages
from ..model import DrawingError
from ..paper import sheet

LONGEST = 3400
MOST_NOTES = 2_000


@dataclass
class Source:
    """``only``: the pixels of the comments of a PDF; None where the pen has to be found."""

    bgr: np.ndarray
    only: np.ndarray | None = None
    texts: list[tuple[tuple, str]] = field(default_factory=list)  # typed notes, (box, words)
    pages: int = 1
    page: int = 0
    notes: list[str] = field(default_factory=list)


def open_colour(content: bytes) -> np.ndarray:
    """The picture in colour, the right way up according to the camera."""
    try:
        picture = Image.open(io.BytesIO(content), formats=["JPEG", "PNG", "TIFF", "BMP", "WEBP"])
        if picture.width * picture.height > sheet.MAX_PIXELS:
            raise DrawingError("This picture is too large. Save it at a lower resolution.")
        picture = ImageOps.exif_transpose(picture)
        if picture.mode in ("RGBA", "LA", "PA", "P"):
            picture = picture.convert("RGBA")
            picture = Image.alpha_composite(Image.new("RGBA", picture.size, "white"), picture)
        elif picture.mode.startswith(("I", "F")):
            wide = np.asarray(picture, np.float32)
            picture = Image.fromarray((wide / max(float(wide.max()), 1.0) * 255).astype(np.uint8))
        rgb = np.asarray(picture.convert("RGB"))
    except DrawingError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, MemoryError,
            Image.DecompressionBombError) as exc:
        raise DrawingError("This picture could not be opened. Save it as JPG or PNG.") from exc
    if min(rgb.shape[:2]) < 300:
        raise DrawingError("This picture is too small to read. Use one at least 1500 pixels wide.")
    k = min(1.0, LONGEST / max(rgb.shape[:2]))
    if k < 1:
        rgb = cv2.resize(rgb, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def _shot(page, scale: float, notes: bool) -> np.ndarray:
    return page.render(scale=scale, may_draw_forms=False, draw_annots=notes,
                       prefer_bgrx=False).to_numpy()[:, :, :3].copy()


def _said(annot) -> str:
    size = raw.FPDFAnnot_GetStringValue(annot, b"Contents", None, 0)
    if size <= 2:
        return ""
    if size > 8 * MOST_NOTES:
        size = 8 * MOST_NOTES
    store = (raw.FPDF_WCHAR * (size // 2 + 1))()
    raw.FPDFAnnot_GetStringValue(annot, b"Contents", store, size)
    text = bytes(store)[:size].decode("utf-16-le", "ignore").split("\0")[0]
    return " ".join(text.split())[:MOST_NOTES]


def _comments(page) -> list[tuple[int, str, tuple[float, float, float, float]]]:
    """Every comment of a page: its kind, its words, its box in points (x to the right, y up)."""
    out = []
    skip = {raw.FPDF_ANNOT_LINK, raw.FPDF_ANNOT_POPUP, raw.FPDF_ANNOT_WIDGET}
    for n in range(min(raw.FPDFPage_GetAnnotCount(page), 5_000)):
        annot = raw.FPDFPage_GetAnnot(page, n)
        if not annot:
            continue
        try:
            kind = raw.FPDFAnnot_GetSubtype(annot)
            hidden = raw.FPDFAnnot_GetFlags(annot) & (
                raw.FPDF_ANNOT_FLAG_HIDDEN | raw.FPDF_ANNOT_FLAG_NOVIEW)
            box = raw.FS_RECTF()
            if kind in skip or hidden or not raw.FPDFAnnot_GetRect(annot, box):
                continue
            out.append((kind, _said(annot), (min(box.left, box.right), min(box.bottom, box.top),
                                             max(box.left, box.right), max(box.bottom, box.top))))
        finally:
            raw.FPDFPage_CloseAnnot(annot)
    return out


def _pdf(content: bytes, number: int | None) -> Source:
    with pages.opened(content) as document:
        count = len(document)
        if not count:
            raise DrawingError("This PDF has no pages.")
        if number is None:  # the first page somebody wrote on
            number = 0
            for n in range(min(count, 60)):
                page = document[n]
                if _comments(page):
                    number = n
                    break
        if not 0 <= number < count:
            raise DrawingError("This PDF does not have that page.")
        page = document[number]
        size = max(page.get_size())
        if not size > 0:
            raise DrawingError("This page of the PDF is empty.")
        scale = LONGEST / size
        comments = _comments(page)
        plain = _shot(page, scale, False)
        if not comments:
            return Source(plain, None, [], count, number)
        _unpin(page)
        marked = _shot(page, scale, True)
        differ = cv2.absdiff(marked, plain).max(2) > 40
        only = differ.astype(np.uint8)
        texts = []
        for kind, words, box in comments:
            px = _pixels(page, box, marked.shape)
            if not words or kind == raw.FPDF_ANNOT_STAMP:
                continue
            x0, y0, x1, y1 = px
            if kind == raw.FPDF_ANNOT_FREETEXT:
                # Its letters are known and need no reading; the frame is no mark.
                only[max(0, y0 - 7):y1 + 7, max(0, x0 - 7):x1 + 7] = 0
                texts.append((px, words))
            else:  # a comment that hangs on a shape, or a pin
                if kind == raw.FPDF_ANNOT_TEXT:
                    texts.append((px, words))
                else:
                    high = round(0.012 * LONGEST)
                    texts.append(((x0, y1, x0 + high * min(12, len(words)) // 2, y1 + high),
                                  words))
        return Source(marked, only, texts, count, number)


def _unpin(page) -> None:
    """Take the pins off the page in memory. Their icon is no mark, and viewers draw it larger than
    its box says."""
    for n in reversed(range(min(raw.FPDFPage_GetAnnotCount(page), 5_000))):
        annot = raw.FPDFPage_GetAnnot(page, n)
        pin = annot and raw.FPDFAnnot_GetSubtype(annot) == raw.FPDF_ANNOT_TEXT
        if annot:
            raw.FPDFPage_CloseAnnot(annot)
        if pin:
            raw.FPDFPage_RemoveAnnot(page, n)


def _pixels(page, box, shape) -> tuple[int, int, int, int]:
    """A box of the page in pixels of its picture, also when the page is turned."""
    import ctypes

    h, w = shape[:2]
    at = []
    for x, y in ((box[0], box[1]), (box[2], box[3])):
        u, v = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(page, 0, 0, w, h, 0, x, y, u, v)
        at.append((u.value, v.value))
    (a, b), (c, d) = at
    x0, x1 = (min(max(v, 0), w) for v in sorted((a, c)))
    y0, y1 = (min(max(v, 0), h) for v in sorted((b, d)))
    return x0, y0, x1, y1


def load(content: bytes, page: int | None = None) -> Source:
    if not content:
        raise DrawingError("This file is empty.")
    if content[:1024].lstrip()[:5] == b"%PDF-":
        return _pdf(content, page)
    if content[:6] in (b"AC1015", b"AC1018", b"AC1021", b"AC1024", b"AC1027", b"AC1032"):
        raise DrawingError("Give a photo, a scan or a PDF of the marked print.")
    return Source(open_colour(content))
