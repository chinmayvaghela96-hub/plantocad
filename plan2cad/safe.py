"""Checks on incoming workbooks and geometry operations that do not give up.

GEOS now and then fails with a TopologyException when many shapes that nearly touch are put
on a grid. On a slightly different grid the same shapes work, so these try again.
"""

import io
import re
import zipfile
import zlib
from typing import BinaryIO
from xml.parsers import expat

import numpy as np
import shapely
from openpyxl.utils.cell import coordinate_to_tuple
from shapely.errors import GEOSException

from .mend import RAW
from .model import DrawingError

# Same package limits as site.lists.sheets. The cell budget includes blank spaces
# between sparse entries, since list readers materialise the whole rectangle.
MAX_PARTS = 300
MAX_UNPACKED = 60_000_000
MAX_CELLS = 1_000_000  # assumed memory budget for lists, change it here


def _no_dtd(*args) -> None:
    raise DrawingError("Save the workbook without XML document types or entities.")


def _check_xml(stream: BinaryIO) -> int:
    rows = columns = current_row = current_column = 0
    worksheet = False

    def start(tag: str, attrs: dict) -> None:
        nonlocal rows, columns, current_row, current_column, worksheet
        tag = tag.rpartition("}")[2]
        if tag == "worksheet":
            worksheet = True
        if not worksheet:
            return
        if tag == "row":
            current_row = int(attrs.get("r", current_row + 1))
            current_column = 0
            rows = max(rows, current_row)
        elif tag in ("dimension", "c"):
            ref = attrs.get("ref" if tag == "dimension" else "r")
            if ref:
                end = ref.rpartition(":")[2]
                if not re.fullmatch(r"[a-zA-Z]{1,3}[1-9][0-9]{0,6}", end):
                    raise DrawingError("Check the cell addresses in the workbook.")
                row, current_column = coordinate_to_tuple(end)
                rows = max(rows, row)
            elif tag == "c":
                current_column += 1
            columns = max(columns, current_column)

    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartDoctypeDeclHandler = _no_dtd
    parser.StartElementHandler = start
    while chunk := stream.read(65536):
        parser.Parse(chunk, False)
    parser.Parse(b"", True)
    return rows * max(columns, 1)


def check_workbook(content: bytes) -> None:
    """Check package sizes and stream XML before any reader builds rows or strings."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as pack:
            parts = pack.infolist()
            if len(parts) > MAX_PARTS or sum(p.file_size for p in parts) > MAX_UNPACKED:
                raise DrawingError("Save a smaller workbook with just the sheets you need.")
            cells = 0
            for part in parts:
                if part.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise DrawingError("Save the list as a standard Excel workbook.")
                if part.filename.lower().endswith((".xml", ".rels")):
                    with pack.open(part) as stream:
                        cells += _check_xml(stream)
                    if cells > MAX_CELLS:
                        raise DrawingError("Remove unused rows and columns from the workbook.")
    except (zipfile.BadZipFile, zlib.error, expat.ExpatError, EOFError, RuntimeError,
            ValueError, LookupError, OverflowError) as exc:
        raise DrawingError("Save the list again as a readable Excel workbook.") from exc


def _flat(shape):
    """Only the areas of a mix: a cut along an edge can leave a line behind."""
    if shape.geom_type != "GeometryCollection":
        return shape
    return shapely.union_all([g for g in shapely.get_parts(shape)
                              if g.geom_type in ("Polygon", "MultiPolygon")])


def _again(work, shapes, grid: float):
    try:
        return work(shapes, grid)
    except GEOSException:
        shapes = [_flat(s) for s in shapes]
    try:
        return work(shapes, grid)
    except GEOSException:
        pass
    for other in (grid / 7, grid * 1.37, grid * 2.9):
        try:
            return work(shapes, other)
        except GEOSException:
            continue
    # Mended one by one and joined without a grid; this cannot fail on valid shapes.
    return shapely.make_valid(work([_flat(shapely.make_valid(s)) for s in shapes], None))


def union_all(shapes, grid_size: float):
    return _again(lambda s, g: RAW["union_all"](s, grid_size=g), list(shapes), grid_size)


def union_apart(shapes, grid_size: float):
    """The same as ``union_all`` for many shapes of which few touch: only those that lie at each
    other are joined, which is much quicker. Corners can differ by the rounding to the grid."""
    shapes = np.array([s for s in shapes if not s.is_empty], dtype=object)
    if len(shapes) < 2:
        return union_all(shapes, grid_size)
    one, other = shapely.STRtree(shapes).query(shapes, predicate="dwithin", distance=4 * grid_size)
    first = list(range(len(shapes)))

    def root(n: int) -> int:
        while first[n] != n:
            first[n] = first[first[n]]
            n = first[n]
        return n

    for a, b in zip(one.tolist(), other.tolist()):
        a, b = root(a), root(b)
        first[max(a, b)] = min(a, b)
    groups: dict[int, list] = {}
    for n, shape in enumerate(shapes):
        groups.setdefault(root(n), []).append(shape)
    return shapely.multipolygons([part for g in groups.values() for part in shapely.get_parts(
        _flat(union_all(g if len(g) > 1 else g * 2, grid_size)))])


def difference(one, two, grid_size: float):
    return _again(lambda s, g: RAW["difference"](*s, grid_size=g), [one, two], grid_size)


def intersection(one, two, grid_size: float):
    return _again(lambda s, g: RAW["intersection"](*s, grid_size=g), [one, two], grid_size)
