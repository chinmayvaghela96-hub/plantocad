"""Built land and people on a grid of squares for any place, 1975 to 2020.

Global Human Settlement Layer R2023A of the European Commission, Joint Research Centre,
CC BY 4.0: the ground that buildings cover (GHS-BUILT-S), the part of it that is mainly not
housing, and residents (GHS-POP). The files hold the whole world. Only the small tiles over
the place are read, without a key. The numbers are estimates from satellites and censuses and
not a survey: the last census in India is that of 2011.
"""

from __future__ import annotations

import math
import struct
import threading
import urllib.error
import urllib.request
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

from ..model import DrawingError

SOURCE = "https://jrc-ghsl.s3.amazonaws.com"
CREDIT = ("Built land and people: Global Human Settlement Layer R2023A, European Commission, "
          "Joint Research Centre, CC BY 4.0, changed to this grid.")
YEARS = tuple(range(1975, 2021, 5))  # the later maps of the set are forecasts, not observations
KINDS = {"built": ("ghs-built-s", "BUILT_S"), "trade": ("ghs-built-s-nres", "BUILT_S_NRES"),
         "people": ("ghs-pop", "POP")}
_EARTH = 6371008.8
_MOST = 64  # tiles of one map in one question
_KEPT: OrderedDict = OrderedDict()
_LOCK = threading.Lock()


def _address(kind: str, year: int) -> str:
    folder, name = KINDS[kind]
    return (f"{SOURCE}/{folder}/r2023a/4326/3asec/{year}/"
            f"GHS_{name}_E{year}_GLOBE_R2023A_4326_3ss_V1_0.tif")


def _bytes(url: str, first: int, count: int) -> bytes:
    """Part of a file. An answer with the whole file, gigabytes, is never read."""
    ask = urllib.request.Request(url, headers={
        "User-Agent": "plan2cad", "Range": f"bytes={first}-{first + count - 1}"})
    with urllib.request.urlopen(ask, timeout=30) as reply:
        if reply.status != 206:
            raise OSError("the server does not give parts of a file")
        return reply.read(count)


@dataclass(frozen=True)
class Tiff:
    """What is needed to find one tile of a tiled TIFF: TIFF 6.0 and BigTIFF."""

    url: str
    wide: int
    high: int
    tile: tuple[int, int]
    dtype: str
    packed: bool
    step: tuple[float, float]  # degrees
    corner: tuple[float, float]  # west, north
    offsets: tuple[int, int]  # where the list of tiles starts, bytes of one entry
    counts: tuple[int, int]


_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 11: 4, 12: 8, 16: 8}
_CODE = {1: "B", 3: "H", 4: "I", 11: "f", 12: "d", 16: "Q"}


def header(url: str, data: bytes) -> Tiff:
    """Reads the start of the file. Kinds that do not occur in the set are refused."""
    order = {b"II": "<", b"MM": ">"}.get(data[:2])
    if order is None:
        raise ValueError("no TIFF")
    magic = struct.unpack(order + "H", data[2:4])[0]
    big = magic == 43
    if magic not in (42, 43):
        raise ValueError("no TIFF")
    at = struct.unpack(order + ("Q" if big else "I"), data[8:16] if big else data[4:8])[0]
    head, entry, inline = ("Q", 20, 8) if big else ("H", 12, 4)
    size = struct.calcsize(head)
    count = struct.unpack(order + head, data[at:at + size])[0]
    tags = {}
    for n in range(count):
        row = data[at + size + n * entry:at + size + (n + 1) * entry]
        tag, kind = struct.unpack(order + "HH", row[:4])
        many = struct.unpack(order + ("Q" if big else "I"), row[4:4 + inline])[0]
        length = many * _SIZE.get(kind, 1)
        place = at + size + n * entry + 4 + inline
        if length > inline:
            place = struct.unpack(order + ("Q" if big else "I"), row[-inline:])[0]
        tags[tag] = kind, many, place

    def read(tag: int, default=None):
        if tag not in tags:
            return default
        kind, many, place = tags[tag]
        raw = data[place:place + many * _SIZE[kind]]
        return struct.unpack(f"{order}{many}{_CODE[kind]}", raw)

    code = {1: "u", 2: "i", 3: "f"}[read(339, (1,))[0]]
    if read(259, (1,))[0] not in (1, 8, 32946) or read(317, (1,))[0] != 1 or \
            read(277, (1,))[0] != 1 or 322 not in tags:
        raise ValueError("a kind of TIFF that is not read")
    sx, sy, _ = read(33550)
    i, j, _, x, y, _ = read(33922)
    return Tiff(url, read(256)[0], read(257)[0], (read(322)[0], read(323)[0]),
                f"{order}{code}{read(258)[0] // 8}", read(259, (1,))[0] != 1, (sx, sy),
                (x - i * sx, y + j * sy), (tags[324][2], _SIZE[tags[324][0]]),
                (tags[325][2], _SIZE[tags[325][0]]))


def _kept(key, make):
    with _LOCK:
        if key in _KEPT:
            _KEPT.move_to_end(key)
            return _KEPT[key]
    value = make()
    with _LOCK:
        _KEPT[key] = value
        while len(_KEPT) > 200:
            _KEPT.popitem(last=False)
    return value


def _tile(f: Tiff, n: int) -> np.ndarray:
    def read():
        (o, a), (c, b) = f.offsets, f.counts
        order = f.dtype[0]
        code = {2: "H", 4: "I", 8: "Q"}
        start = struct.unpack(order + code[a], _bytes(f.url, o + n * a, a))[0]
        long = struct.unpack(order + code[b], _bytes(f.url, c + n * b, b))[0]
        cols, rows = f.tile
        if not long:  # nothing but sea
            return np.zeros((rows, cols), np.float32)
        if long > 40_000_000:
            raise ValueError("a tile that is too large")
        raw, full = _bytes(f.url, start, long), rows * cols * np.dtype(f.dtype).itemsize
        if f.packed:
            raw = zlib.decompressobj().decompress(raw, full)
        return np.frombuffer(raw, f.dtype, rows * cols).reshape(rows, cols).astype(np.float32)
    return _kept((f.url, n), read)


def _metres(lat: float) -> tuple[float, float]:
    """Metres of one degree to the north and to the east, on a sphere of equal surface."""
    up = math.radians(1) * _EARTH
    return up, up * math.cos(math.radians(lat))


def window(kind: str, year: int, lat: float, lon: float, reach: float, cell: float = 100.0,
           stop=None) -> np.ndarray:
    """An even grid of squares round a place, north on top. For ``built`` and ``trade`` the
    covered part of each square, 0 to 1, for ``people`` the people in it."""
    if kind not in KINDS or year not in YEARS:
        raise DrawingError(f"Choose one of the years {YEARS[0]} to {YEARS[-1]}, five apart.")
    if not (-55 <= lat <= 66 and -179 <= lon <= 179):
        raise DrawingError("Choose a place between 55 degrees south and 66 degrees north.")
    if not (0.5 * cell <= reach <= 30_000 and cell >= 50):
        raise DrawingError("Ask for at most 30 km to each side and squares of 50 m or more.")
    url = _address(kind, year)
    try:
        f = _kept(url, lambda: header(url, _bytes(url, 0, 65536)))
        up, side = _metres(lat)
        half = int(round(reach / cell))
        # Each square is the mean of nine points, so that no cell of the source is skipped.
        fine = (np.arange(-half * 3, half * 3) + 0.5) * cell / 3
        col = ((lon + fine / side) - f.corner[0]) / f.step[0]
        row = (f.corner[1] - (lat - fine / up)) / f.step[1]
        c0, r0 = int(col.min()) // f.tile[0], int(row.min()) // f.tile[1]
        c1, r1 = int(col.max()) // f.tile[0], int(row.max()) // f.tile[1]
        across = -(-f.wide // f.tile[0])
        if (c1 - c0 + 1) * (r1 - r0 + 1) > _MOST or r0 < 0 or c0 < 0:
            raise DrawingError("This area is too large for the free maps. Ask for a smaller one.")
        places = [(r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]
        with ThreadPoolExecutor(6) as pool:
            tiles = list(pool.map(lambda p: _tile(f, p[0] * across + p[1]), places))
    except (urllib.error.URLError, OSError, ValueError, KeyError, struct.error,
            zlib.error) as exc:
        raise DrawingError("The free map of built land did not answer. Try again in a minute, "
                           "or give your own maps.") from exc
    wide = c1 - c0 + 1
    sheet = np.vstack([np.hstack(tiles[n:n + wide]) for n in range(0, len(tiles), wide)])
    r, c = row.astype(int), col.astype(int)
    got = sheet[np.ix_(r - r0 * f.tile[1], c - c0 * f.tile[0])]
    got = np.where(np.isfinite(got) & (got > 0), got, 0.0)  # sea and gaps are negative
    # What a cell of the source holds, for each square metre of it.
    lats = f.corner[1] - (r + 0.5) * f.step[1]
    area = np.array([(f.step[0] * _metres(v)[1]) * (f.step[1] * up) for v in lats])
    share = (got / area[:, None]).reshape(2 * half, 3, 2 * half, 3).mean(axis=(1, 3))
    return share * cell * cell if kind == "people" else np.clip(share, 0, 1)
