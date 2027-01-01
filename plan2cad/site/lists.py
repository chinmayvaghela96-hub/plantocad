"""Small lists that a person types or keeps in Excel or CSV, and lines out of a drawing."""

import csv
import io
import re
import zipfile

import numpy as np
from openpyxl import load_workbook
from shapely.affinity import scale
from shapely.geometry import LineString, Polygon

from .. import dwg, dxf_reader
from ..model import DrawingError
from . import land

ROWS = 5000
_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?$")


def number(text: str, what: str) -> float:
    """One number. Commas between thousands and lakhs are fine, a decimal comma is not guessed."""
    said = str(text).strip().replace(" ", "")
    if re.fullmatch(r"[-+]?\d{1,3}(,\d{2,3})*,\d{3}(\.\d*)?", said):
        said = said.replace(",", "")
    if not _NUMBER.match(said):
        raise DrawingError(f"“{str(text).strip()[:40]}” is no number for {what}.")
    return float(said)


def typed(text: str, columns: tuple[str, ...], least: int = 1, most: int = 200) -> list[tuple]:
    """Lines like “West, 1200, 14.5”: a column whose name begins with = stays a word."""
    out = []
    for n, line in enumerate(filter(None, (t.strip() for t in re.split(r"[\n;]", text))), 1):
        cells = [c.strip() for c in re.split(r"\s*(?:,(?!\d{2,3}(?:\D|$))|\t|:)\s*", line)]
        cells = [c for c in cells if c]
        if len(cells) != len(columns):
            raise DrawingError(f"Line {n}, “{line[:40]}”, needs {len(columns)} values: "
                               f"{', '.join(c.strip('=').lower() for c in columns)}.")
        out.append(tuple(c if name[0] == "=" else number(c, name.lower())
                         for c, name in zip(cells, columns)))
        if len(out) > most:
            raise DrawingError(f"Type at most {most} lines.")
    if len(out) < least:
        raise DrawingError(f"Type at least {least} line{'s' if least > 1 else ''}: "
                           f"{', '.join(c.strip('=').lower() for c in columns)}.")
    return out


def sheets(content: bytes, name: str) -> dict[str, list[list[str]]]:
    """All cells as words, by sheet. A CSV is one sheet without a name."""
    if name.rpartition(".")[2].lower() == "xlsx":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                if len(z.infolist()) > 300 or sum(i.file_size for i in z.infolist()) > 60_000_000:
                    raise DrawingError("This Excel file is too large.")
            book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            return {s.title: [[_word(c) for c in row[:60]] for _, row in
                              zip(range(ROWS + 1), s.iter_rows(values_only=True))]
                    for s in book.worksheets[:20]}
        except DrawingError:
            raise
        except Exception as exc:  # openpyxl raises many kinds for a damaged file
            raise DrawingError("This Excel file could not be opened.") from exc
    text = None
    for code in ("utf-8-sig", "cp1252"):
        try:
            text = content.decode(code)
            break
        except UnicodeDecodeError:
            continue
    if text is None or "\0" in text:
        raise DrawingError("Save the list as Excel or as CSV and open it again.")
    first = text.split("\n", 1)[0]
    mark = max(",;\t", key=first.count)
    try:
        return {"": [[c.strip() for c in row[:60]] for _, row in
                     zip(range(ROWS + 1), csv.reader(io.StringIO(text), delimiter=mark))]}
    except csv.Error as exc:
        raise DrawingError("This CSV file could not be read.") from exc


def _word(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return f"{value:%Y-%m-%d}"
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return str(value).strip()


def rows(cells: list[list[str]], heads: dict[str, str], need: tuple[str, ...]) -> list[dict] | None:
    """Rows under a line of headings. ``heads``: pattern of the heading by its key."""
    for n, line in enumerate(cells[:15]):  # noqa: B007
        where = {}
        for i, cell in enumerate(line):
            key = next((k for k, how in heads.items()
                        if k not in where and re.match(how, cell, re.I)), None)
            if key:
                where[key] = i
        if set(need) <= set(where):
            break
    else:
        return None
    if len(cells) > ROWS:
        raise DrawingError(f"The list has more than {ROWS} rows.")
    out = []
    for line in cells[n + 1:]:
        got = {k: line[i] if i < len(line) else "" for k, i in where.items()}
        if any(got.values()):
            out.append(got)
    return out


def drawn(content: bytes, name: str, grid: bool = False) -> tuple[list, list, list[str]]:
    """Closed shapes and open lines of a CAD drawing with their layers, in metres. ``grid``: they
    stay at the coordinates of the file, else the lowest corner becomes 0, 0."""
    ending = name.rpartition(".")[2].lower()
    if ending not in ("dwg", "dxf"):
        raise DrawingError("Open a CAD drawing, DWG or DXF.")
    found = dxf_reader.read_dxf(dwg.to_dxf(content) if ending == "dwg" else content)
    closed = land._closed(found["items"])
    rings = {id(i) for i in found["items"] if i.kind == "poly" and len(i.pts) > 2 and i.closed}
    lines = []
    for i in found["items"]:
        if id(i) in rings or i.kind not in ("line", "poly", "arc"):
            continue
        pts = i.outline_points() if i.kind == "arc" else i.pts
        if len(pts) > 1 and len({tuple(p[:2]) for p in pts}) > 1:
            lines.append((i.src, LineString([p[:2] for p in pts])))
    if not closed and not lines:
        raise DrawingError("Nothing that could be measured was found in this drawing.")
    notes, unit = [], (found["mm_per_unit"] or 0) / 1000
    if not unit:
        both = np.array([g.bounds for _, g in (*closed, *lines)])
        size = max(both[:, 2].max() - both[:, 0].min(), both[:, 3].max() - both[:, 1].min())
        unit = 0.001 if size > 5000 else 1.0
        notes.append(f"The file does not say its unit. {'Millimetres' if unit < 1 else 'Metres'} "
                     "fit the size. Compare one side.")
    x = 0.0 if grid else min(g.bounds[0] for _, g in (*closed, *lines))
    y = 0.0 if grid else min(g.bounds[1] for _, g in (*closed, *lines))

    def moved(g):
        return scale(type(g)(np.asarray((g.exterior if isinstance(g, Polygon) else g).coords)[:, :2]
                             - (x, y)), unit, unit, origin=(0, 0))

    return [(k, moved(p)) for k, p in closed], [(k, moved(p)) for k, p in lines], notes
