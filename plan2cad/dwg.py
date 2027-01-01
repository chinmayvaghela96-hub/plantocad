"""DWG in and out through LibreDWG, which runs as a separate program (GPL-3, not bundled)."""

import collections
import functools
import io
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from ezdxf import colors
from ezdxf.filemanagement import dxf_stream_info

from .dxf_reader import opened
from .model import DrawingError

_PARTS = {"VERTEX", "SEQEND", "ATTRIB", "SECTION", "ENDSEC", "EOF"}  # not objects of their own
_TOOLS = Path(__file__).parents[1] / "tools" / "libredwg"


def _tool(name: str) -> str | None:
    for place in (os.environ.get("LIBREDWG"), _TOOLS):
        if place:
            for file in (Path(place) / f"{name}.exe", Path(place) / name):
                if file.is_file():
                    return str(file)
    return shutil.which(name)


@functools.lru_cache(maxsize=None)
def plain_color(rgb: tuple[int, int, int]) -> int:
    """The nearest of CAD's 255 numbered colours. The DWG made here cannot hold any other.

    Its tints are strong. The tint counts for more than the shade: pale red for cut and pale blue
    for fill must not both become grey.
    """
    def parts(c):
        tint = [v - sum(c) / 3 for v in c]
        return sum(c) / 3, [200 * v / (math.hypot(*tint) or 1) for v in tint]

    def far(n):
        other = colors.int2rgb(colors.DXF_DEFAULT_COLORS[n])
        if grey:
            return math.dist(other, rgb)
        (light, tint), (light2, tint2) = parts(rgb), parts(other)
        return math.dist([light, *tint], [light2, *tint2])

    grey = max(rgb) - min(rgb) < 32
    return min(range(250, 256) if grey else range(10, 250), key=far)


def available() -> bool:
    return bool(_tool("dwg2dxf") and _tool("dxf2dwg"))


def _convert(name: str, content: bytes, source: str, target: str, *more: str) -> bytes:
    program = _tool(name)
    if not program:
        raise DrawingError("DWG files need the free LibreDWG tools, which are not installed "
                           "here. In AutoCAD use Save As and choose DXF.")
    with tempfile.TemporaryDirectory() as folder:
        one, two = Path(folder) / source, Path(folder) / target
        one.write_bytes(content)
        try:
            subprocess.run([program, "-y", *more, "-o", str(two), str(one)], cwd=folder,
                           capture_output=True, timeout=180, check=False,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise DrawingError("Converting this DWG took too long.") from exc
        if not two.is_file() or two.stat().st_size < 500:
            raise DrawingError("This DWG could not be read. In AutoCAD use Save As and choose DXF.")
        return two.read_bytes()


@functools.lru_cache(maxsize=2)  # one file is opened by several steps in a row
def to_dxf(content: bytes) -> bytes:
    if content[:2] != b"AC":
        raise DrawingError("This file is not a DWG drawing.")
    return _convert("dwg2dxf", content, "in.dwg", "out.dxf")


def _objects(content: bytes):
    """Section, kind, layer and whether it is on a sheet, for every object of a text DXF.

    Reading a big road drawing in full takes half a minute. Counting needs four of its tags.
    """
    encoding = "utf-8"
    if not content.isascii() and b"$ACADVER" in content:
        encoding = dxf_stream_info(io.StringIO(content.decode("latin-1"))).encoding
    lines = content.decode(encoding, "surrogateescape").split("\n")
    codes, values = lines[::2], lines[1::2]
    section = kind = layer = ""
    paper = fresh = False
    for code, value in zip(codes, values):
        code = code.strip()
        if code == "0":
            if kind and kind not in _PARTS:
                yield section, kind, layer, paper
            kind, layer, paper = value.strip(), "", False
            fresh = True
            if kind in ("SECTION", "ENDSEC"):
                fresh, section = kind == "SECTION", ""
        elif code == "2" and fresh and kind == "SECTION":
            section, kind, fresh = value.strip(), "", False
        elif code == "2" and fresh and (section, kind) == ("TABLES", "LAYER"):
            layer, fresh = value, False
        elif code == "8" and not layer and section in ("BLOCKS", "ENTITIES"):
            layer = value
        elif code == "67" and section == "ENTITIES":
            paper = value.strip() == "1"


def _name(layer: str) -> str:
    """CAD takes "HATCH" and "Hatch" as one layer."""
    plain = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m[1], 16)), layer.strip("\r"))
    return plain.lower() or "0"


def _census(content: bytes) -> collections.Counter:
    """How many objects of each kind lie on each layer."""
    return collections.Counter((kind, _name(layer)) for section, kind, layer, paper
                               in _objects(content) if section == "ENTITIES" and not paper)


def _all_layers(content: bytes) -> bytes:
    """DXF may use a layer without listing it. A DWG cannot: the object would lose its layer."""
    used, known = {"0"}, {"0"}
    for section, _, layer, _ in _objects(content):
        (known if section == "TABLES" else used).add(_name(layer))
    if used <= known:
        return content
    doc = opened(content)
    for name in {e.dxf.layer for e in doc.entitydb.values() if e.dxf.hasattr("layer")}:
        if name not in doc.layers:  # asked each time: "Hatch" is listed once "HATCH" is
            doc.layers.add(name)
    text = io.StringIO()
    doc.write(text)
    return text.getvalue().encode(doc.output_encoding, "dxfreplace")


def _plain_colors(content: bytes) -> bytes:
    """Exact colours become numbered ones. Left alone, every pale fill turns black on paper."""
    if not re.search(rb"\n *420\r?\n", content):
        return content
    lines = content.decode("utf-8", "surrogateescape").split("\n")
    out, section, kind, spot, done = [], "", "", None, False
    for code, value in zip(lines[::2], lines[1::2]):
        tag, end = code.strip(), "\r" * value.endswith("\r")
        if tag == "0":
            kind, spot, done = value.strip(), None, False
        elif tag == "2" and kind == "SECTION":
            section = value.strip()
        elif section in ("TABLES", "BLOCKS", "ENTITIES") and tag in ("62", "420"):
            if tag == "62" and not done:
                spot = len(out) + 1
            elif tag == "62":  # the exact colour stood before it and counts
                if value.strip().startswith("-"):
                    out[spot] = "-" + out[spot].lstrip("-")
                continue
            else:
                n, done = plain_color(tuple(colors.int2rgb(int(value) & 0xffffff))), True
                if spot is None:
                    spot = len(out) + 1
                    code, value = code.replace("420", " 62"), f"{n}{end}"
                else:  # a layer that is switched off has a number below zero
                    out[spot] = f"{'-' * out[spot].strip().startswith('-')}{n}{end}"
                    continue
        out += [code, value]
    return "\n".join([*out, *lines[len(lines) // 2 * 2:]]).encode("utf-8", "surrogateescape")


def from_dxf(content: bytes) -> bytes:
    """A DWG, given out only when reading it back shows every object of the DXF."""
    content = _plain_colors(_all_layers(content))
    made = _convert("dxf2dwg", content, "in.dxf", "out.dwg", "--as", "r2000")
    lost = _census(content) - _census(to_dxf(made))
    if lost:
        raise DrawingError(f"{sum(lost.values())} objects would be lost in the DWG, so it was not "
                           "saved. Use the DXF; AutoCAD opens it the same way.")
    return made
