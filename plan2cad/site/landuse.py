"""Existing land use: every piece of land, coloured by its use, with the areas.

The pieces come from the free map around an address, or from the plots of a drawing. What nobody
has mapped stays white. It gets a number, so that it can be looked up on the ground, written into
the list and read back.
"""

import csv
import io
import math
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from openpyxl import load_workbook
from shapely.geometry import Point, Polygon, box

from .. import safe
from ..cad_export import _Solid
from ..model import DrawingError
from . import around, scheme, survey, uses
from .analysis import MAPS, _north, _Room, _streets
from .drawing import Drawing, rgb
from .uses import USES

BESIDE = {"motorway": 5, "trunk": 5, "primary": 4, "secondary": 3, "tertiary": 2.5,
          "unclassified": 1.5, "residential": 1.5, "living_street": 1, "pedestrian": 0.5}
RAIL = 7.5  # metres of railway land to each side of a track
YARD = 25.0  # land this near to a building belongs to it, if nobody else claims it
SMALL = 80.0  # square metres: a smaller piece goes to its neighbour
MOST = 6000  # buildings
OPEN = ("agriculture", "water", "vacant", "")


@dataclass(frozen=True)
class Wish:
    reach: float = 500.0
    size: str = "metro"
    each: bool = False  # every building on its own
    paint: tuple = ()  # (x, y, use): what the user has corrected


@dataclass
class Piece:
    shape: Polygon
    use: str
    name: str = ""
    no: str = ""
    given: bool = False  # by the user, not by the map

    @property
    def at(self) -> Point:
        return self.shape.representative_point()


@dataclass
class Ground:
    pieces: list[Piece]
    frame: Polygon
    houses: list[around.Building] = field(default_factory=list)
    place: around.Place | None = None
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# From the free map
# --------------------------------------------------------------------------- #


def _solid(shape, least=0.0) -> list[Polygon]:
    return [g for g in shapely.get_parts(shape) if g.geom_type == "Polygon" and g.area > least]


def _flat(shape) -> object:
    """Only the areas: lines and points that are left over from cutting go."""
    return shapely.MultiPolygon(_solid(shape))


def _join(shapes) -> object:
    return _flat(safe.union_all([_flat(s) for s in shapes], grid_size=0.01))


def _ways(place: around.Place, frame) -> object:
    """Road and railway land. The strip between two halves of one road belongs to it."""
    parts = [w.line.buffer(w.size / 2 + BESIDE[w.kind], cap_style="flat", quad_segs=4)
             for w in place.roads if w.kind in BESIDE and w.line.intersects(frame)]
    parts += [w.line.buffer(RAIL, cap_style="flat") for w in place.lines if w.kind == "rail"]
    if not parts:
        return Polygon()
    all_ = _join(parts).buffer(4, join_style="mitre").buffer(-4, join_style="mitre")
    holes = [Polygon(r) for p in _solid(all_) for r in p.interiors]
    return _join([all_, *(h for h in holes if h.area < 4 * SMALL)]).intersection(frame)


def _use_of_houses(houses: list, land: list, trade: list) -> list[str]:
    """What the building is, what is in it, and what the land around it is."""
    found = [h.use for h in houses]
    shapes = [h.shape for h in houses]
    middles = shapely.point_on_surface(np.array(shapes, dtype=object))
    zone = [""] * len(houses)
    if land:
        sizes = [s.area for *_, s in land]
        for h, n in zip(*shapely.STRtree([s for *_, s in land]).query(
                middles, predicate="within"), strict=True):
            old = zone[h]
            if old == "" or sizes[n] < sizes[old]:
                zone[h] = n
    inside = defaultdict(set)
    if trade:
        for t, h in zip(*shapely.STRtree(shapes).query([p for _, p in trade], predicate="within"),
                        strict=True):
            inside[h].add(trade[t][0])
    for i, own in enumerate(found):
        around_it = land[zone[i]][0] if zone[i] != "" else ""
        whole = zone[i] != "" and land[zone[i]][1]
        if whole:
            found[i] = around_it  # the canteen of a school is school
            continue
        base = own or (around_it if around_it not in OPEN else "")
        more = inside[i] & {"commercial", "public"}
        if base == "residential" and more:
            found[i] = "mixed"
        elif not base and more:
            found[i] = "public" if more == {"public"} else "commercial"
        else:
            found[i] = base
    return found


def _yards(houses: list, frame) -> list:
    """The land that is nearer to a building than to any other, within reach."""
    points, owner = [], []
    for n, h in enumerate(houses):
        ring = shapely.segmentize(h.shape.exterior, 6)
        p = np.array(ring.coords[:-1])
        points.append(p)
        owner.append(np.full(len(p), n))
    points, owner = np.concatenate(points), np.concatenate(owner)
    points = np.round(points, 2)
    points, first = np.unique(points, axis=0, return_index=True)
    owner = owner[first]
    cells = shapely.get_parts(shapely.voronoi_polygons(
        shapely.MultiPoint(points), extend_to=frame.buffer(50)))
    c, p = shapely.STRtree(cells).query(shapely.points(points), predicate="within")[::-1]
    mine = defaultdict(list)
    for cell, point in zip(c, p, strict=True):
        mine[owner[point]].append(cells[cell])
    # The cells of one house share whole sides, so they join exactly and fast.
    return [_flat(shapely.coverage_union_all(mine[n])).intersection(
                h.shape.buffer(YARD, quad_segs=3)) if mine[n]
            else h.shape for n, h in enumerate(houses)]


def around_place(place: around.Place, wish: Wish) -> Ground:
    reach = min(wish.reach, place.reach)
    frame = box(-reach, -reach, reach, reach)
    shapely.prepare(frame)
    houses = [h for h in place.buildings if h.shape.intersects(frame)]
    if len(houses) > MOST:
        raise DrawingError("There are too many buildings here. Show a smaller area.")
    land = [v for v in place.land if v[3].intersects(frame) and v[0] not in ("water",)]
    ways = _ways(place, frame)
    water = _join([w for _, w in place.water] + [
        w.line.buffer(3 if w.kind == "canal" else 1.5) for w in place.lines
        if w.kind in ("canal", "stream", "drain")]).intersection(frame).difference(ways)
    rest = _flat(frame.difference(ways).difference(water))
    made: list[Piece] = []

    def take(shape, use: str, name: str = "") -> None:
        """Gives land to a use, as far as it is still free."""
        nonlocal rest
        if not shape.intersects(rest):
            return
        got = _flat(safe.intersection(shape, rest, grid_size=0.01))
        if got.area > 1:
            made.append(Piece(got, use, name))
            rest = _flat(safe.difference(rest, shape, grid_size=0.01))

    # What holds for all of its land comes first, the smallest before the larger around it.
    kinds = _use_of_houses(houses, land, place.trade)
    for use, whole, name, shape in sorted(land, key=lambda v: v[3].area):
        if whole and shape.area > 30:
            take(shape, use, name)
    # Then each building with its yard, then what the map says of the whole area.
    free = rest
    if houses:
        shapely.prepare(free)
        yards = _yards(houses, frame)
        for h, use, yard in zip(houses, kinds, yards, strict=True):
            got = _flat(safe.intersection(_flat(yard), free, grid_size=0.01))
            if got.area > 1:
                made.append(Piece(got, use, h.name))
        rest = _flat(safe.difference(free, _join(yards), grid_size=0.01))
    wide = sorted(((u, n, s) for u, w, n, s in land if not w), key=lambda v: v[2].area)
    for use, name, shape in wide:
        take(shape, use, name if use not in ("residential", "commercial") else "")
    made += [Piece(rest, "")]
    pieces = _blocks(made, frame.difference(ways).difference(water), wish.each)
    pieces += [Piece(p, "water") for p in _solid(water)]
    pieces += [Piece(p, "transport", "Roads and railway") for p in _solid(ways)]
    return Ground(pieces, frame, [_with(h, k) for h, k in zip(houses, kinds, strict=True)], place,
                  [MAPS])


def _with(house: around.Building, use: str) -> around.Building:
    return around.Building(house.shape, house.high, house.known, house.name, use)


def _blocks(made: list[Piece], free, each: bool) -> list[Piece]:
    """One piece for each use in each block between the streets."""
    blocks = _solid(free, 1)
    tree = shapely.STRtree(blocks)
    parts = defaultdict(list)
    for n, m in enumerate(made):
        for g in _solid(m.shape, 0.5):
            hit = tree.query(g.representative_point(), predicate="dwithin", distance=0.1)
            if len(hit):
                named = m.use in ("public", "recreation", "transport", "industrial") and m.name
                key = n if each and m.use != "" or each and n < len(made) - 1 else named or ""
                parts[int(hit[0]), m.use, key].append((g, m.name))
    out = []
    for (block, use, key), shapes in parts.items():
        name = key if isinstance(key, str) else shapes[0][1]
        out += [(block, Piece(p, use, name)) for p in _solid(_join([g for g, _ in shapes]))]
    # A splinter goes to the neighbour that it touches most.
    by_block = defaultdict(list)
    for block, piece in out:
        by_block[block].append(piece)
    done = []
    for group in by_block.values():
        group.sort(key=lambda p: p.shape.area)
        while len(group) > 1 and group[0].shape.area < SMALL:
            small = group.pop(0)
            edge = small.shape.buffer(0.05)
            into = max(group, key=lambda p: p.shape.intersection(edge).area)
            whole = safe.union_all([into.shape, small.shape], grid_size=0.01)
            if whole.geom_type != "Polygon":
                done.append(small)  # it touches nothing: a corner on its own
                continue
            into.shape = whole
            group.sort(key=lambda p: p.shape.area)
        done += group
    return [p for p in done if p.shape.area > 5]


# --------------------------------------------------------------------------- #
# From a drawing of the plots
# --------------------------------------------------------------------------- #


def plots(content: bytes, name: str, page: int = 1) -> Ground:
    land = scheme.read(content, name, page)
    pieces = []
    for p in land.plots:
        words = [w for w in p.words if not re.fullmatch(r"[\W\d]*", w)]
        use = next((u for w in words if (u := uses.of_words(w))), "")
        pieces.append(Piece(p.shape, use, words[0][:40] if words and use else "", p.no))
    whole = shapely.union_all([p.shape for p in pieces])
    near = whole.buffer(15, join_style="mitre").buffer(-15, join_style="mitre")
    ways = near.difference(whole)
    if land.roads is not None:  # drawn over the plots
        ways = ways.union(land.roads)
        pieces = [replace(p, shape=g) for p in pieces
                  for g in _solid(p.shape.difference(land.roads))]
    pieces += [Piece(g, "transport", "Roads", given=True) for g in _solid(ways.buffer(-0.5).buffer(
        0.5, join_style="mitre"), 20)]
    x0, y0, x1, y1 = near.bounds
    off = 0.03 * max(x1 - x0, y1 - y0)
    return Ground(pieces, box(x0 - off, y0 - off, x1 + off, y1 + off), notes=land.notes)


# --------------------------------------------------------------------------- #
# The list of the survey
# --------------------------------------------------------------------------- #

_HEAD = {"no": r"^(no\b|number|plot|piece|survey|f\.?\s*p|s\.?\s*no|parcel)", "use": r".*\buse\b",
         "x": r"^(east|x\b)", "y": r"^(north|y\b)", "name": r"^(name|remark|what)"}


def listed(content: bytes, name: str) -> list[dict]:
    """Rows with a number and a use, from CSV or from any sheet of an Excel file."""
    if len(content) > 10_000_000:
        raise DrawingError("Split the survey into files of at most 10 MB.")
    if name.rpartition(".")[2].lower() in ("xlsx", "xlsm"):
        try:
            # Same archive budget as lists.sheets. Sparse sheets can expand further.
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if len(archive.infolist()) > 300 or sum(
                        i.file_size for i in archive.infolist()) > 60_000_000:
                    raise DrawingError("This Excel file is too large.")
            book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            sheets, cells = [], 0
            try:
                for sheet in book.worksheets:
                    rows = []
                    for row in sheet.iter_rows(values_only=True):
                        cells += max(1, len(row))
                        if cells > 1_000_000:
                            raise DrawingError("Split the survey into smaller Excel files.")
                        rows.append(["" if v is None else str(v).strip() for v in row])
                    sheets.append(rows)
            finally:
                book.close()
        except DrawingError:
            raise
        except Exception as exc:
            raise DrawingError("This Excel file could not be opened.") from exc
    else:
        try:
            sheets = [survey.rows(content, name)]
        except csv.Error as exc:
            raise DrawingError("Check the column lengths and separators in the survey.") from exc
    out = []
    for rows in sheets:
        where, first = {}, 0
        for first, row in enumerate(rows[:15]):  # noqa: B007
            where = {}
            for i, cell in enumerate(row):
                for key, how in _HEAD.items():
                    if key not in where and i not in where.values() and re.match(
                            how, cell.lower()):
                        where[key] = i
            if {"no", "use"} <= set(where):
                break
        else:
            continue
        for row in rows[first + 1:]:
            got = {k: row[i] for k, i in where.items() if i < len(row)}
            if got.get("no") and got.get("use"):
                out.append(got | {"no": got["no"].removesuffix(".0")})
    if not out:
        raise DrawingError("The list needs a first row with the names Plot and Use, and one row "
                           "for each plot.")
    return out


def _number(text: str) -> str:
    return re.sub(r"\d", lambda m: str(int(m[0])), text)


def _coordinate(text: str) -> float | None:
    if re.fullmatch(r"[+-]?\d+,\d+", text) and len(text.split(",")[1]) != 3:
        text = text.replace(",", ".")
    return survey._value(text)


def fill(ground: Ground, rows: list[dict], paint=()) -> dict:
    """Writes the uses of the list, then the corrections by hand, into the pieces."""
    by_no = {}
    for p in ground.pieces:
        if p.no:
            no = _number(p.no)
            by_no[no] = None if no in by_no else p
    tree = shapely.STRtree([p.shape for p in ground.pieces])
    known = {u[0].lower(): key for key, u in USES.items() if key}
    got = {"rows": len(rows), "used": 0, "unread": [], "lost": []}

    def there(x, y) -> Piece | None:
        hit = tree.query(Point(x, y), predicate="within")
        return ground.pieces[int(hit[0])] if len(hit) == 1 else None

    for r in rows:
        east, north = r.get("x", "").strip(), r.get("y", "").strip()
        piece = by_no.get(_number(r["no"]))
        if east or north:
            x, y = _coordinate(east), _coordinate(north)
            if x is None or y is None:
                piece = None
            else:
                # A single comma before three digits can mean thousands or decimals.
                xs = {x, float(east.replace(",", "."))} if re.fullmatch(
                    r"[+-]?\d+,\d{3}", east) else {x}
                ys = {y, float(north.replace(",", "."))} if re.fullmatch(
                    r"[+-]?\d+,\d{3}", north) else {y}
                hits = {id(p): p for a in xs for b in ys if (p := there(a, b)) is not None}
                if len(hits) == 1:
                    piece = next(iter(hits.values()))
                elif id(piece) not in hits:
                    piece = None
        text = r["use"].strip().lower()
        if text in ("", USES[""][0].lower()):
            continue
        use = known.get(text) or uses.of_words(text)
        if piece is None:
            got["lost"].append(r["no"])
        elif not use:
            got["unread"].append(f"{r['use'].strip()[:30]} (No. {r['no']})")
        else:
            piece.use, piece.given = use, True
            piece.name = r.get("name", "")[:40] or piece.name
            got["used"] += 1
    for x, y, use in paint:
        piece = there(x, y)
        if piece is not None and use in USES:
            piece.use, piece.given = use, True
    return got


# --------------------------------------------------------------------------- #
# The sheet
# --------------------------------------------------------------------------- #


def number(pieces: list[Piece]) -> None:
    """From the top left, row by row, for the pieces that have no number of their own."""
    taken = {_number(p.no) for p in pieces}
    bare = [p for p in pieces if not p.no and p.name not in ("Roads and railway", "Roads")
            and p.use != "water"]
    bare.sort(key=lambda p: (-round(p.at.y / 60), p.at.x))
    free = (str(k) for k in range(1, 10 ** 6) if str(k) not in taken)
    for p in bare:
        p.no = next(free)


def shares(pieces: list[Piece]) -> dict[str, float]:
    out = dict.fromkeys(USES, 0.0)
    for p in pieces:
        out[p.use] += p.shape.area
    return out


def _tone(color: str, by: float) -> str:
    return "#%02x%02x%02x" % tuple(round(255 * v * by) for v in rgb(color))


def draw(ground: Ground, wish: Wish, rows: list[dict] | None = None) -> Drawing:
    if not ground.pieces or any(p.shape.is_empty or not p.shape.is_valid or p.shape.area <= 0
                                for p in ground.pieces):
        raise DrawingError("Give a land-use map with closed pieces of positive area.")
    if wish.size not in uses.SIZES or any(p.use not in USES for p in ground.pieces):
        raise DrawingError("Choose a listed town size and land use.")
    if not ground.place:
        shapes = [p.shape for p in ground.pieces]
        if math.fsum(p.area for p in shapes) > shapely.union_all(shapes).area + 1e-7:
            raise DrawingError("Separate overlapping plots before adding up land uses.")
    ground = replace(ground, pieces=[replace(p) for p in ground.pieces])  # the map is kept
    pieces = ground.pieces
    number(pieces)
    got = fill(ground, rows or [], wish.paint)
    x0, y0, x1, y1 = ground.frame.bounds
    strip = 0.075 * max(x1 - x0, y1 - y0)
    d = Drawing((x0, y0 - strip, x1, y1), "Existing land use", colors={
        **{_layer(u): v[2] for u, v in USES.items()}, "BUILDINGS": 8, "NUMBERS": 7,
        "ROAD NAMES": 7, "NORTH": 7, "NAMES": 7, "LEGEND": 7})
    for p in sorted(pieces, key=lambda p: p.use != "transport"):
        d.area(p.shape, _layer(p.use), USES[p.use][1], "#ffffff" if p.use else "#9aa3ae",
               0.18 if p.use else 0.25)
    for h in ground.houses:
        shape = h.shape.intersection(ground.frame)
        d.area(shape, "BUILDINGS", _tone(USES[h.use][1], 0.8) if h.use else "#d9dde2")
    room = _Room(d)
    if ground.place:
        _streets(room, ground.place, ground.frame)
    for p in sorted(pieces, key=lambda p: -p.shape.area):
        if p.name and p.no and p.use in ("public", "recreation", "transport", "industrial",
                                         "commercial"):
            at = p.at
            room.put((at.x, at.y), p.name, "NAMES", 1.7)
    for p in sorted(pieces, key=lambda p: (p.use != "", -p.shape.area)):
        if p.no:
            at = shapely.maximum_inscribed_circle(p.shape)
            size = min(2.0, at.length / d.mm(1) * 0.8)
            if size >= 0.9:
                room.put(at.coords[0], p.no, "NUMBERS", size,
                         color="#b3261e" if not p.use else "#4d5661", bold=not p.use)
    _north(d)
    _legend(d, [u for u, a in shares(pieces).items() if a > 0], x0, x1, y0, strip)
    _judge(d, ground, wish, got)
    _tables(d, ground, wish)
    _model(d, ground)
    d.notes = [*ground.notes, "The pieces are not property lines. Streets are drawn as wide as "
               "streets of their kind usually are."] if ground.place else ground.notes
    d.more = {"pieces": [{"at": [round(p.at.x, 1), round(p.at.y, 1)], "rings": [
        [round(v, 1) for c in r.coords[:-1] for v in c] for r in (
            p.shape.exterior, *p.shape.interiors)]} for p in pieces]}
    return d


def _legend(d: Drawing, used: list[str], x0, x1, y0, strip) -> None:
    across = (len(used) + 1) // 2 if len(used) > 5 else len(used)
    step, high = (x1 - x0) / max(across, 4), strip * 0.26
    size = min(2.3, high / d.mm(1) * 0.75, step / d.mm(1) * 0.046)
    for n, use in enumerate(used):
        x, y = x0 + n % across * step, y0 - strip * (0.5 + 0.42 * (n // across))
        d.area(box(x, y, x + 1.5 * high, y + high), "LEGEND", USES[use][1], "#7a828c", 0.13)
        d.text((x + 1.9 * high, y + high / 2 - d.mm(size) * 0.36), USES[use][0], "LEGEND", size,
               align="left")


def _layer(use: str) -> str:
    return f"USE {USES[use][0].split(',')[0].upper()}"


def _judge(d: Drawing, ground: Ground, wish: Wish, got: dict) -> None:
    area = shares(ground.pieces)
    all_ = sum(area.values())
    white = [p for p in ground.pieces if not p.use]
    known = math.floor(1000 * (1 - area[""] / all_)) / 10
    if white:
        d.check(None, f"The use of {known:g}% of the land is known. {len(white)} white "
                f"piece{'s' * (len(white) > 1)} must be looked up on the ground",
                "click them here, or write them into the Excel list and add it")
    else:
        d.check(True, "Every piece of land has a use")
    if got["rows"]:
        d.check(not got["unread"] and not got["lost"], f"{got['used']} uses were read from the "
                "list")
    if got["unread"]:
        d.check(False, f"These words were not understood: {', '.join(got['unread'][:5])}")
    if got["lost"]:
        d.check(False, f"Check coordinates or numbers not on the map: {', '.join(got['lost'][:8])}")
    land = sum(area[u] for u in uses.DEVELOPED)
    n = list(uses.SIZES).index(wish.size)
    if known >= 70 and land > 0:
        for use in ("recreation", "public"):
            low, high = uses.SHARES[use][n]
            part = 100 * area[use] / land
            if part < low:
                need = (low - part) / 100 * land
                d.check(None, f"{USES[use][0]}: {part:.1f}% of the developed land. The national "
                        f"guide says {low} to {high}%, which would be {need / 10000:.1f} ha more",
                        f"URDPFI table 5.2, {uses.SIZES[wish.size].lower()}. It is meant for a "
                        "whole town")
    if ground.place:
        d.check(None, "The free map can be old or wrong. Check a sample on the ground")


def _tables(d: Drawing, ground: Ground, wish: Wish) -> None:
    area = shares(ground.pieces)
    all_ = sum(area.values())
    count = defaultdict(int)
    for p in ground.pieces:
        count[p.use] += 1
    d.table("Land use", ["Use", "Pieces", "Hectares", "% of all"], [
        [USES[u][0], count[u], round(a / 10000, 2), round(100 * a / all_, 1)]
        for u, a in area.items() if a > 0] + [
        ["All", len(ground.pieces), round(all_ / 10000, 2), 100.0]])
    land = sum(area[u] for u in uses.DEVELOPED)
    if land > 0:
        n = list(uses.SIZES).index(wish.size)
        half = area["mixed"] / 2  # counted half as homes and half as shops
        rows = []
        for use, limits in uses.SHARES.items():
            low, high = limits[n]
            part = 100 * (area[use] + half * (use in ("residential", "commercial"))) / land
            rows.append([USES[use][0], round(part, 1), f"{low} to {high}"])
        d.table("Developed land, compared", ["Use", "Here, %", f"{uses.SIZES[wish.size]}, %"],
                rows)
    d.table("List for the survey", ["No.", "Use", "Sq m", "Name", "East", "North"], [
        [int(p.no) if re.fullmatch(r"[1-9][0-9]{0,14}", p.no) else p.no,
         USES[p.use][0], round(p.shape.area), p.name,
          p.at.x, p.at.y]
        for p in sorted((p for p in ground.pieces if p.no), key=lambda p: [
            int(t) if t.isdecimal() and len(t) < 16 else 0 for t in re.split(r"(\d+)", p.no)])])


def _model(d: Drawing, ground: Ground) -> None:
    d.materials = {f"use {u}": (*rgb(v[1]), 1.0) for u, v in USES.items()}
    d.materials["use "] = (0.8, 0.82, 0.85, 1.0)
    out = []
    for p in ground.pieces:
        for g in _solid(p.shape.simplify(0.2)):
            out.append(_Solid(f"{p.no} {USES[p.use][0]}".strip(), f"use {p.use}",
                              shapely.geometry.polygon.orient(g), -0.2,
                              0.0 if p.use == "transport" else 0.15, "Land"))
    for n, h in enumerate(ground.houses, 1):
        if h.shape.within(ground.frame):
            out.append(_Solid(h.name or f"Building {n}", f"use {h.use}",
                              shapely.geometry.polygon.orient(h.shape.simplify(0.1)), 0.15,
                              max(h.high, 1.0), "Buildings"))
    d.solids, d.storeys = out, ["Land", "Buildings"]
