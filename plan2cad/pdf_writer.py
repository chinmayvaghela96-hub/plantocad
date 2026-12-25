"""A very small PDF writer: lines, filled shapes and Helvetica text, in millimetres."""

import math
import zlib

_WIDTHS = dict(zip(
    range(32, 127),
    [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278]
    + [556] * 10 + [278, 278, 584, 584, 584, 556, 1015]
    + [667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722,
       667, 611, 722, 667, 944, 667, 667, 611]
    + [278, 278, 278, 469, 556, 333]
    + [556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333,
       500, 278, 556, 500, 722, 500, 500, 500]
    + [334, 260, 334, 584],
))
_PT = 72 / 25.4
_CAPITAL = 0.718  # height of a capital letter for font size 1


def text_width(text: str, height: float) -> float:
    """``height`` is the height of a capital letter."""
    return sum(_WIDTHS.get(ord(c), 556) for c in text) / 1000 * height / _CAPITAL


class Page:
    def __init__(self, width: float, height: float) -> None:
        self.size = (width, height)
        self._out: list[str] = [f"{_PT:.6f} 0 0 {_PT:.6f} 0 0 cm 1 j 1 J"]

    def clip(self, x: float, y: float, w: float, h: float) -> None:
        self._out.append(f"q {x:.3f} {y:.3f} {w:.3f} {h:.3f} re W n")

    def unclip(self) -> None:
        self._out.append("Q")

    def path(self, pts, *, closed=False, width=0.18, color=(0, 0, 0), fill=None, dash=None):
        if len(pts) < 2:
            return
        steps = [f"{x:.3f} {y:.3f} {'l' if n else 'm'}" for n, (x, y) in enumerate(pts)]
        if fill:
            self._out.append("{:.3f} {:.3f} {:.3f} rg".format(*fill))
        self._out.append("{:.3f} {:.3f} {:.3f} RG".format(*color) + f" {width:.3f} w "
                         + (f"[{dash[0]} {dash[1]}] 0 d" if dash else "[] 0 d"))
        paint = {(True, True): "b", (True, False): "b", (False, True): "s", (False, False): "S"}
        self._out.append(" ".join(steps) + " " + paint[bool(fill), closed])

    def text(self, at, text: str, height: float, *, turn=0.0, align="left", color=(0, 0, 0)):
        """``align`` left or center: ``at`` is the base line start or the middle of the text."""
        data = text.encode("cp1252", "replace")
        size, a = height / _CAPITAL, math.radians(turn)
        c, s = math.cos(a), math.sin(a)
        x, y = at
        if align == "center":
            u, v = -text_width(text, height) / 2, -height / 2
            x, y = x + u * c - v * s, y + u * s + v * c
        safe = data.replace(b"\\", rb"\\").replace(b"(", rb"\(").replace(b")", rb"\)")
        self._out.append("{:.3f} {:.3f} {:.3f} rg".format(*color) + (
            f" BT /F1 {size:.3f} Tf {c:.5f} {s:.5f} {-s:.5f} {c:.5f} {x:.3f} {y:.3f} Tm "
            f"({safe.decode('latin-1')}) Tj ET"))

    def content(self) -> bytes:
        return "\n".join(self._out).encode("latin-1")


def write(pages: list[Page], title: str = "") -> bytes:
    objects: list[bytes] = [b"", b"", (b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                                       b"/Encoding /WinAnsiEncoding >>")]
    kids = []
    for page in pages:
        data = zlib.compress(page.content())
        objects.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n%s\nendstream"
                       % (len(data), data))
        w, h = (v * _PT for v in page.size)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w:.3f} {h:.3f}] /Contents "
            f"{len(objects)} 0 R /Resources << /Font << /F1 3 0 R >> >> >>".encode())
        kids.append(f"{len(objects)} 0 R")
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    name = title.encode("utf-16-be").hex()
    objects.append(f"<< /Title <FEFF{name}> /Producer (plan2cad) >>".encode())
    out, places = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
    for n, body in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % p for p in places)
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, len(objects), start)
    return bytes(out)
