"""A town and its surroundings: the main roads as a network, water, land nobody may build on and
how steep it is. Map (c) OpenStreetMap contributors, ODbL. Heights: open terrain tiles."""

from __future__ import annotations

import base64
import gzip
import json
import math
import re
import time
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
import shapely
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union

from ..model import DrawingError
from ..roads import osm
from ..site import around
from . import grids

MAIN = ("motorway", "trunk", "primary", "secondary", "tertiary")
# Assumed where the map gives no number of lanes: both ways together.
LANES = {"motorway": 4, "trunk": 4, "primary": 4, "secondary": 2, "tertiary": 2}


@dataclass
class Street:
    points: np.ndarray  # metres east and north of the place
    kind: str
    name: str = ""
    one_way: bool = False
    lanes: int = 2  # in all, both ways
    known: bool = False  # the map gives the lanes
    speed: float | None = None  # km/h, only where the map gives a limit
    nodes: list[int] = field(default_factory=list)


@dataclass
class Region:
    lat: float
    lon: float
    reach: float
    streets: list[Street] = field(default_factory=list)
    water: object = None  # one shape, or an empty one
    kept: object = None  # forest, reserves, army land, airports


def _whole(text: str | None) -> float | None:
    found = re.match(r"\s*(\d+(?:\.\d+)?)", text or "")
    return float(found[1]) if found else None


def _ask(lat: float, lon: float, reach: float) -> dict:
    up, side = (reach / v for v in grids._metres(lat))
    here = f"({lat - up:.5f},{lon - side:.5f},{lat + up:.5f},{lon + side:.5f})"
    roads = "|".join(f"{k}|{k}_link" for k in MAIN)
    wanted = (f'way[highway~"^({roads})$"]{here};wr[natural=water]{here};'
              f'wr[waterway=riverbank]{here};wr[landuse~"^(forest|military|reservoir)$"]{here};'
              f'wr[leisure=nature_reserve]{here};wr[boundary=protected_area]{here};'
              f"wr[aeroway=aerodrome]{here};")
    body = urllib.parse.urlencode(
        {"data": f"[out:json][timeout:60];({wanted});(._;>;);out body;"}).encode()
    for n, server in enumerate((*osm.SERVERS, osm.SERVERS[0])):
        try:
            data = osm._request(server, body, 70)
            if data.get("elements"):
                return data
        except (OSError, ValueError):
            time.sleep(1 + n)
    raise DrawingError("The free map server is busy. Try again in a minute.")


def read(data: dict, lat: float, lon: float, reach: float) -> Region:
    up, side = grids._metres(lat)
    where, ways, groups = {}, {}, []
    for e in data.get("elements", []):
        if e["type"] == "node":
            where[e["id"]] = (e["lon"] - lon) * side, (e["lat"] - lat) * up
        elif e["type"] == "way":
            ways[e["id"]] = e
        else:
            groups.append(e)
    out = Region(lat, lon, reach)
    water, kept = [], []

    def line(way):
        return [where[n] for n in way.get("nodes", ()) if n in where]

    def land(tags: dict, shape) -> None:
        if tags.get("natural") == "water" or tags.get("waterway") == "riverbank" or \
                tags.get("landuse") == "reservoir":
            water.append(shape)
        else:
            kept.append(shape)

    for w in ways.values():
        tags, points = w.get("tags", {}), line(w)
        kind = tags.get("highway", "").removesuffix("_link")
        if kind in MAIN and len(points) > 1 and tags.get("area") != "yes":
            one = tags.get("oneway") in ("yes", "1", "true", "-1") or \
                tags.get("junction") == "roundabout" or kind == "motorway"
            back = tags.get("oneway") == "-1"
            lanes = _whole(tags.get("lanes"))
            speed = _whole(tags.get("maxspeed"))
            if speed and "mph" in tags["maxspeed"]:
                speed *= 1.609344
            nodes = [n for n in w["nodes"] if n in where]
            out.streets.append(Street(
                np.array(points[::-1] if back else points), kind, tags.get("name", ""), one,
                int(lanes) if lanes and 1 <= lanes <= 16 else max(
                    1, LANES[kind] // (2 if one else 1)), bool(lanes),
                speed if speed and 5 <= speed <= 140 else None, nodes[::-1] if back else nodes))
        elif len(points) > 3 and w["nodes"][0] == w["nodes"][-1] and any(
                k in tags for k in ("natural", "waterway", "landuse", "leisure", "boundary",
                                    "aeroway")):
            land(tags, Polygon(points))
    for g in groups:
        sides = {"outer": [], "inner": []}
        for m in g.get("members", ()):
            if m["type"] == "way" and m["ref"] in ways and len(p := line(ways[m["ref"]])) > 1:
                sides["inner" if m.get("role") == "inner" else "outer"].append(LineString(p))
        rings = [unary_union(list(polygonize(unary_union(v)))) if v else Polygon()
                 for v in (sides["outer"], sides["inner"])]
        if not rings[0].is_empty:
            land(g.get("tags", {}), rings[0].difference(rings[1]))
    out.water, out.kept = (shapely.union_all([shapely.make_valid(s) for s in v])
                           if v else Polygon() for v in (water, kept))
    if not out.streets:
        raise DrawingError("The map has no main roads here. Pick another place.")
    return out


def fetch(lat: float, lon: float, reach: float) -> Region:
    if not 1000 <= reach <= 20_000:
        raise DrawingError("Choose between 1 and 20 km to each side.")
    key = ("region", round(lat, 4), round(lon, 4), round(reach))
    return grids._kept(key, lambda: read(_ask(lat, lon, reach), lat, lon, reach))


def heights(lat: float, lon: float, reach: float, cell: float) -> np.ndarray:
    """Ground heights in the middle of every square, north on top."""
    half = int(round(reach / cell))
    zoom = int(np.clip(round(math.log2(
        40_075_017 * math.cos(math.radians(lat)) / 256 / (cell * 0.6))), 7, 13))
    up, side = grids._metres(lat)
    at = (np.arange(-half, half) + 0.5) * cell
    n = 2 ** zoom
    lats = np.radians(lat - at / up)
    col = (lon + at / side + 180) / 360 * n
    row = (1 - np.arcsinh(np.tan(lats)) / np.pi) / 2 * n
    c0, c1, r0, r1 = int(col.min()), int(col.max()), int(row.min()), int(row.max())
    if (c1 - c0 + 1) * (r1 - r0 + 1) > 60:
        raise DrawingError("This area is too large for the free heights.")

    def tile(p):
        url = f"{around.HEIGHTS}/{zoom}/{p[1]}/{p[0]}.png"
        ask = urllib.request.Request(url, headers=osm.AGENT)
        with urllib.request.urlopen(ask, timeout=25) as reply:
            image = cv2.imdecode(np.frombuffer(reply.read(2_000_000), np.uint8),
                                 cv2.IMREAD_COLOR)
        if image is None or image.shape[:2] != (256, 256):
            raise ValueError("no picture")
        b, g, r = (image[:, :, k].astype(np.float32) for k in range(3))
        return r * 256 + g + b / 256 - 32768

    places = [(r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]
    try:
        with ThreadPoolExecutor(6) as pool:
            tiles = list(pool.map(tile, places))
    except (OSError, ValueError, cv2.error) as exc:
        raise DrawingError("The free ground heights did not answer. Try again in a minute.") \
            from exc
    wide = c1 - c0 + 1
    sheet = np.vstack([np.hstack(tiles[k:k + wide]) for k in range(0, len(tiles), wide)])
    x, y = np.meshgrid((col - c0) * 256 - 0.5, (row - r0) * 256 - 0.5)
    ground = cv2.remap(sheet, x.astype(np.float32), y.astype(np.float32), cv2.INTER_LINEAR,
                       borderMode=cv2.BORDER_REPLICATE)
    # The radar saw roofs and trees too, so only the wide shape of the land is kept.
    return cv2.GaussianBlur(cv2.medianBlur(ground, 5), (0, 0), 1.0)


def slopes(ground: np.ndarray, cell: float) -> np.ndarray:
    """Degrees, from the heights of the squares beside each one."""
    dy, dx = np.gradient(ground.astype(float), cell)
    return np.degrees(np.arctan(np.hypot(dx, dy)))


def _pixels(points, reach: float, cell: float) -> np.ndarray:
    p = np.asarray(points, float)
    return np.column_stack([(p[:, 0] + reach) / cell - 0.5, (reach - p[:, 1]) / cell - 0.5])


def painted(shape, reach: float, cell: float) -> np.ndarray:
    """The squares whose middle lies in a shape."""
    half = int(round(reach / cell))
    at = (np.arange(-half, half) + 0.5) * cell
    if shape is None or shape.is_empty:
        return np.zeros((2 * half, 2 * half), bool)
    shapely.prepare(shape)
    x, y = np.meshgrid(at, -at)
    return shapely.contains_xy(shape, x, y)


def distance(lines: list[np.ndarray], reach: float, cell: float) -> np.ndarray:
    """Metres from the middle of every square to the nearest of the lines, to about a third of a
    square."""
    half, fine = int(round(reach / cell)), 3
    size = 2 * half * fine
    page = np.full((size, size), 255, np.uint8)
    for p in lines:
        q = np.round(_pixels(p, reach, cell / fine) * 16).astype(np.int32)
        cv2.polylines(page, [q.reshape(-1, 1, 2)], False, 0, 1, cv2.LINE_8, 4)
    if page.all():
        raise DrawingError("The map has no main roads here. Pick another place.")
    far = cv2.distanceTransform(page, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    return far[1::fine, 1::fine].astype(float) * cell / fine


CELL = 100.0
HISTORY = (2000, 2010, 2020)
_SAMPLE = Path(__file__).parent / "sample.json.gz"


@dataclass
class Survey:
    """A region with what the free maps know of each square of 100 m, north on top."""

    place: Region
    cover: dict[int, np.ndarray]  # part under buildings
    people: dict[int, np.ndarray]
    trade: np.ndarray  # part under buildings that are mainly no homes, last year
    ground: np.ndarray


def survey(lat: float, lon: float, reach: float) -> Survey:
    kept = sample()
    if kept is not None and math.dist((lat, lon), (kept.place.lat, kept.place.lon)) < 1e-4 and \
            reach <= kept.place.reach:
        return _part(kept, reach)
    place = fetch(lat, lon, reach)
    got = {(k, y): grids.window(k, y, lat, lon, reach, CELL)
           for k in ("built", "people") for y in HISTORY}
    return Survey(place, {y: got["built", y] for y in HISTORY},
                  {y: got["people", y] for y in HISTORY},
                  grids.window("trade", HISTORY[-1], lat, lon, reach, CELL),
                  heights(lat, lon, reach, CELL))


def _part(s: Survey, reach: float) -> Survey:
    """The middle of a survey."""
    off = s.ground.shape[0] // 2 - int(round(reach / CELL))
    cut = (slice(off, s.ground.shape[0] - off),) * 2
    frame = shapely.box(-reach, -reach, reach, reach)
    p = s.place
    place = Region(p.lat, p.lon, reach, [
        t for t in p.streets if (np.abs(t.points) <= reach).all(1).any()],
        p.water.intersection(frame), p.kept.intersection(frame))
    return Survey(place, {y: v[cut] for y, v in s.cover.items()},
                  {y: v[cut] for y, v in s.people.items()}, s.trade[cut], s.ground[cut])


def pack(s: Survey) -> bytes:
    """A survey as one small file."""
    def grid(a, unit, kind):
        raw = np.round(np.asarray(a) / unit).astype(kind).tobytes()
        return base64.b64encode(raw).decode()

    p = s.place
    return gzip.compress(json.dumps({
        "lat": p.lat, "lon": p.lon, "reach": p.reach,
        "streets": [[np.round(t.points).astype(int).tolist(), t.kind, t.name, t.one_way, t.lanes,
                     t.known, t.speed, t.nodes] for t in p.streets],
        "water": shapely.to_wkb(shapely.set_precision(p.water, 1), hex=True),
        "kept": shapely.to_wkb(shapely.set_precision(p.kept, 1), hex=True),
        "cover": {y: grid(v, 0.005, "<u1") for y, v in s.cover.items()},
        "people": {y: grid(v, 0.1, "<u2") for y, v in s.people.items()},
        "trade": grid(s.trade, 0.005, "<u1"), "ground": grid(s.ground, 0.1, "<i2"),
    }, ensure_ascii=False).encode(), 9, mtime=0)


def unpack(data: bytes) -> Survey:
    d = json.loads(gzip.decompress(data))
    size = 2 * int(round(d["reach"] / CELL))

    def grid(text, unit, kind):
        return np.frombuffer(base64.b64decode(text), kind).reshape(size, size) * unit

    place = Region(d["lat"], d["lon"], d["reach"], [
        Street(np.array(t[0], float), *t[1:]) for t in d["streets"]],
        shapely.from_wkb(d["water"]), shapely.from_wkb(d["kept"]))
    return Survey(place, {int(y): grid(v, 0.005, "<u1") for y, v in d["cover"].items()},
                  {int(y): grid(v, 0.1, "<u2") for y, v in d["people"].items()},
                  grid(d["trade"], 0.005, "<u1"), grid(d["ground"], 0.1, "<i2"))


def sample() -> Survey | None:
    """A town that is always there, also without the internet."""
    if not _SAMPLE.exists():
        return None
    return grids._kept("sample", lambda: unpack(_SAMPLE.read_bytes()))


@dataclass
class Piece:
    """A road between two junctions."""

    start: int
    end: int
    points: np.ndarray
    street: Street

    @property
    def long(self) -> float:
        return float(np.hypot(*np.diff(self.points, axis=0).T).sum())


def network(region: Region) -> tuple[np.ndarray, list[Piece]]:
    """Junctions and the roads between them: the part that hangs together, without the corners in
    between. Places in metres."""
    used = Counter()
    for s in region.streets:
        used.update(s.nodes)
        used.update((s.nodes[0], s.nodes[-1]))
    loose = []
    for s in region.streets:
        cut = [n for n, v in enumerate(s.nodes) if n in (0, len(s.nodes) - 1) or used[v] > 1]
        loose += [(s.nodes[a], s.nodes[b], s.points[a:b + 1], s) for a, b in zip(cut, cut[1:])]
    loose = [p for p in loose if p[0] != p[1]]
    # Where two pieces of one road simply go on, they are one.
    more = True
    while more:
        more = False
        at: dict[int, list[int]] = {}
        for n, (a, b, _, _) in enumerate(loose):
            at.setdefault(a, []).append(n)
            at.setdefault(b, []).append(n)
        gone = set()
        for node, pair in at.items():
            if len(pair) != 2 or pair[0] == pair[1] or gone & set(pair):
                continue
            p, q = (loose[n] for n in pair)
            s, t = p[3], q[3]
            if (s.kind, s.one_way, s.lanes, s.speed) != (t.kind, t.one_way, t.lanes, t.speed):
                continue
            if p[1] != node:
                p, q = q, p
            if p[1] != node:  # both begin here
                if s.one_way:
                    continue
                p = (p[1], p[0], p[2][::-1], p[3])
            if q[0] != node:  # both end here
                if s.one_way:
                    continue
                q = (q[1], q[0], q[2][::-1], q[3])
            if p[0] == q[1]:
                continue
            loose[pair[0]] = (p[0], q[1], np.vstack([p[2], q[2][1:]]), p[3])
            loose[pair[1]] = None
            gone |= set(pair)
            more = True
        loose = [p for p in loose if p is not None]
    return _strong(loose)


def _strong(loose: list[tuple]) -> tuple[np.ndarray, list[Piece]]:
    """Only the junctions from which one can drive to all the others and back."""
    ahead: dict[int, list[int]] = {}
    behind: dict[int, list[int]] = {}
    spot = {}
    for a, b, points, s in loose:
        spot[a], spot[b] = points[0], points[-1]
        ahead.setdefault(a, []).append(b)
        behind.setdefault(b, []).append(a)
        if not s.one_way:
            ahead.setdefault(b, []).append(a)
            behind.setdefault(a, []).append(b)

    def reached(first, ways):
        seen, todo = {first}, [first]
        while todo:
            for v in ways.get(todo.pop(), ()):
                if v not in seen:
                    seen.add(v)
                    todo.append(v)
        return seen

    left, best = set(spot), set()
    while left and len(left) > len(best):
        first = min(left)
        both = reached(first, ahead) & reached(first, behind)
        best = both if len(both) > len(best) else best
        left -= both
    number = {v: n for n, v in enumerate(sorted(best))}
    pieces = [Piece(number[a], number[b], p, s) for a, b, p, s in loose
              if a in number and b in number]
    if len(pieces) < 2:
        raise DrawingError("The main roads here do not make a network. Choose a larger area.")
    return np.array([spot[v] for v in sorted(best)]), pieces
