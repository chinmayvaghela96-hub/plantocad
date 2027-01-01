"""Real roads from OpenStreetMap, reduced to one junction with its arms.

Map data (c) OpenStreetMap contributors, ODbL. Coordinates are metres east and north of the
chosen point. The map rarely holds lane counts or widths in India, so every such value is
marked as assumed unless the map states it.
"""

import copy
import json
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict, defaultdict
from dataclasses import asdict, dataclass, field

from ..model import DrawingError, Pt
from .design import layout

SERVERS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
MAP = "https://api.openstreetmap.org/api/0.6/map.json"
SEARCH = "https://nominatim.openstreetmap.org/search"
AGENT = {"User-Agent": "plan2cad-demo/0.1"}
REACH = 320  # metres of map around the point
NEARBY = 280  # how far from the chosen point a junction is looked for
ARM = 180  # metres of road drawn on each arm

# Usual lanes one way when the map does not say.
_LANES = {"motorway": 3, "trunk": 3, "primary": 3, "secondary": 2, "tertiary": 1,
          "unclassified": 1, "residential": 1, "living_street": 1}
_RANK = {name: n for n, name in enumerate(_LANES)}
_CACHE: OrderedDict = OrderedDict()
_LOCK = threading.Lock()
_FULL = {"until": 0.0}


@dataclass
class Arm:
    name: str
    path: list[Pt]  # centre line, from the junction outwards
    lanes_in: int
    lanes_out: int
    lane_width: float = 3.5
    median: float = 0.0
    footpath: float = 2.0
    kind: str = "residential"
    assumed: list[str] = field(default_factory=list)


def _request(url: str, data: bytes | None = None, timeout: int = 45):
    request = urllib.request.Request(url, data=data, headers=AGENT)
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return json.loads(reply.read(30_000_000))


def search(text: str) -> list[dict]:
    """Places by name, or a pasted "latitude, longitude"."""
    pair = re.match(r"^\s*(-?\d+\.\d+)\s*[, ]\s*(-?\d+\.\d+)\s*$", text)
    if pair:
        lat, lon = map(float, pair.groups())
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise DrawingError("Give a latitude within 90 degrees and longitude within 180.")
        return [{"name": f"{lat:.5f}, {lon:.5f}", "lat": lat, "lon": lon}]
    query = urllib.parse.urlencode({"q": text, "format": "jsonv2", "limit": 6})
    try:
        found = _request(f"{SEARCH}?{query}", timeout=15)
    except (OSError, ValueError) as exc:
        raise DrawingError("The map search did not answer. Try again in a minute.") from exc
    return [
        {"name": p["display_name"], "lat": float(p["lat"]), "lon": float(p["lon"])}
        for p in found
    ]


def _box(lat: float, lon: float) -> str:
    """The same place asked from the map's own server, which allows only small areas."""
    up = REACH / 111_200
    side = up / math.cos(math.radians(lat))
    return f"{MAP}?bbox={lon - side:.6f},{lat - up:.6f},{lon + side:.6f},{lat + up:.6f}"


def fetch(lat: float, lon: float) -> dict:
    """Raw map data around a point. Kept in memory so the free server is asked only once."""
    key = (lat, lon)
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return copy.deepcopy(_CACHE[key])
    near = f"(around:{REACH},{lat:.6f},{lon:.6f})"
    query = (f"[out:json][timeout:40];(way{near}[highway];way{near}[building];"
             f"node{near}[highway=traffic_signals];);(._;>;);out body;")
    body = urllib.parse.urlencode({"data": query}).encode()
    # The free servers are often full for a few seconds, so ask twice, then the map itself.
    order = (SERVERS[0], None, *SERVERS)
    if time.time() < _FULL["until"]:
        order = order[1:]
    for ask in order:
        try:
            data = _request(ask, body, 12) if ask else _request(_box(lat, lon), timeout=30)
        except (OSError, ValueError):
            if ask == SERVERS[0]:  # do not wait for it again in the next minutes
                _FULL["until"] = time.time() + 300
            time.sleep(0.5)
            continue
        if any(e["type"] == "way" and "highway" in e.get("tags", {})
               for e in data.get("elements", [])):
            with _LOCK:
                _CACHE[key] = copy.deepcopy(data)
                while len(_CACHE) > 50:
                    _CACHE.popitem(last=False)
            return data
        raise DrawingError("The map has no roads here. Pick another place.")
    raise DrawingError("The free map server is busy. Try again in a minute.")


class _Map:
    """Roads as a graph of points in metres."""

    def __init__(self, data: dict, lat: float, lon: float) -> None:
        # Metres per degree on the WGS84 ellipsoid at this latitude.
        p = math.radians(lat)
        self.ky = 111132.954 - 559.822 * math.cos(2 * p) + 1.175 * math.cos(4 * p)
        self.kx = 111412.84 * math.cos(p) - 93.5 * math.cos(3 * p) + 0.118 * math.cos(5 * p)
        nodes = [e for e in data["elements"] if e["type"] == "node"]
        self.at = {
            e["id"]: ((e["lon"] - lon) * self.kx, (e["lat"] - lat) * self.ky) for e in nodes
        }
        self.signals = [
            self.at[e["id"]] for e in nodes
            if e.get("tags", {}).get("highway") == "traffic_signals"
        ]
        self.roads, self.raised, self.buildings = [], [], []
        for way in data["elements"]:
            tags = way.get("tags", {})
            if way["type"] != "way" or any(n not in self.at for n in way["nodes"]):
                continue
            if "building" in tags:
                self.buildings.append([self.at[n] for n in way["nodes"]])
                continue
            kind = tags.get("highway", "").removesuffix("_link")
            if kind not in _LANES:
                continue
            if tags.get("bridge", "no") != "no" or tags.get("tunnel", "no") != "no":
                self.raised.append(way)
            else:
                self.roads.append(way | {"kind": kind})
        self.links = defaultdict(list)  # node -> [(next node, way, "in"/"out"/"both")]
        for way in self.roads:
            one = way["tags"].get("oneway")
            ring = way["tags"].get("junction") in ("roundabout", "circular")
            for a, b in zip(way["nodes"], way["nodes"][1:]):
                if one == "-1":
                    a, b = b, a
                both = one not in ("yes", "1", "true", "-1") and not ring
                self.links[a].append((b, way, "both" if both else "out"))
                self.links[b].append((a, way, "both" if both else "in"))

    def ring(self, way) -> bool:
        """A closed loop small enough to be a traffic island."""
        nodes = way["nodes"]
        if nodes[0] != nodes[-1] or len(nodes) < 4:
            return False
        around = sum(math.dist(self.at[a], self.at[b]) for a, b in zip(nodes, nodes[1:]))
        return around < 400


def _centre(roads: _Map, reach: float = 90):
    """Nodes forming the junction nearest to the chosen point, its middle and island size."""
    rings = []
    for way in roads.roads:
        if roads.ring(way):
            points = [roads.at[n] for n in way["nodes"][:-1]]
            c = _mean(points)
            rings.append((math.hypot(*c), c, set(way["nodes"]),
                          sum(math.dist(c, p) for p in points) / len(points)))
    # Few people click the exact spot, so a bigger road counts as nearer.
    best = None
    for node, links in roads.links.items():
        if len({n for n, *_ in links}) < 3:
            continue
        rank = sorted(_RANK[w["kind"]] for _, w, _ in links)[2]
        score = math.hypot(*roads.at[node]) + 12 * rank
        if best is None or score < best[0]:
            best = (score, node)
    ring = min(rings, default=None, key=lambda r: r[0])
    if ring and ring[0] < reach and (best is None or ring[0] < best[0] + 40):
        return ring[1], ring[2], ring[3]
    if best is None or math.hypot(*roads.at[best[1]]) > reach:
        raise DrawingError("No road junction was found here. Click closer to the middle of one.")
    # Divided roads cross at several nodes; take the ones a short road apart.
    group, edge = {best[1]}, [(best[1], 0.0)]
    shortest = {best[1]: 0.0}
    while edge:
        node, gone = edge.pop()
        for other, *_ in roads.links[node]:
            far = gone + math.dist(roads.at[node], roads.at[other])
            if far <= 28 and far < shortest.get(other, math.inf) and (
                math.dist(roads.at[other], roads.at[best[1]]) <= 28
            ):
                shortest[other] = far
                if len({n for n, *_ in roads.links[other]}) >= 3:
                    group.add(other)
                edge.append((other, far))
    return _mean([roads.at[n] for n in group]), group, 0.0


def _mean(points) -> Pt:
    return sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)


def _follow(roads: _Map, a: int, b: int, way: dict) -> list[Pt]:
    """The road onwards from a to b, keeping to the same road where it meets others."""
    path, seen = [roads.at[a], roads.at[b]], {a, b}
    length = 0.0
    while length < ARM + 60:
        heading = math.atan2(path[-1][1] - path[-2][1], path[-1][0] - path[-2][0])
        ways = []
        for other, w, _ in roads.links[b]:
            if other in seen:
                continue
            turn = abs(_angle(math.atan2(roads.at[other][1] - path[-1][1],
                                         roads.at[other][0] - path[-1][0]) - heading))
            same = w["id"] == way["id"] or (
                w["tags"].get("name") and w["tags"].get("name") == way["tags"].get("name"))
            if turn < 1.2 and (same or w["kind"] == way["kind"]):
                ways.append((not same, turn, other, w))
        if not ways:
            break
        *_, other, way = min(ways, key=lambda x: x[:2])
        length += math.dist(path[-1], roads.at[other])
        path.append(roads.at[other])
        seen.add(other)
        b = other
    return path


def _angle(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


def _resample(path: list[Pt], centre: Pt, radius: float, step: float = 10) -> list[Pt]:
    """Points on the path at equal distances from the circle around the junction."""
    if not math.isfinite(step) or step <= 0:
        raise DrawingError("Give a positive distance between road points.")
    limit = int(ARM // step) + 1
    start = next((i for i, p in enumerate(path) if math.dist(p, centre) > radius), None)
    if start is None:
        return []
    a, b = path[max(start - 1, 0)], path[start]
    low, high = 0.0, 1.0
    for _ in range(40):  # where the road crosses the circle
        mid = (low + high) / 2
        p = (a[0] + (b[0] - a[0]) * mid, a[1] + (b[1] - a[1]) * mid)
        low, high = (mid, high) if math.dist(p, centre) < radius else (low, mid)
    points = [(a[0] + (b[0] - a[0]) * high, a[1] + (b[1] - a[1]) * high), *path[start:]]
    out, need = [points[0]], step
    for a, b in zip(points, points[1:]):
        size = math.dist(a, b)
        # The circle bisection can put the first station just beyond its true position.
        while size and need <= size + 1e-8:
            need = min(need, size)
            out.append((a[0] + (b[0] - a[0]) * need / size, a[1] + (b[1] - a[1]) * need / size))
            if len(out) >= limit:
                return out[:limit]
            need += step
        need -= size
    return out


def _lanes(way: dict, two_way: bool) -> int | None:
    try:
        count = int(way["tags"].get("lanes", ""))
    except (TypeError, ValueError, OverflowError):
        return None
    return max(1, count // 2 if two_way else count) if 0 < count <= (10 if two_way else 5) else None


def junction(lat: float, lon: float, data: dict | None = None) -> dict:
    """The junction at a point or, when there is none, the best one a short walk away.

    The name of a place often leads to a square or a shop beside the junction.
    """
    whole = fetch(lat, lon) if data is None else data
    if not isinstance(whole, dict) or not isinstance(whole.get("elements"), list):
        raise DrawingError("Give map data with a list of elements.")
    for e in whole["elements"]:
        if not isinstance(e, dict) or not isinstance(e.get("type"), str) or not isinstance(
                e.get("tags", {}), dict):
            raise DrawingError("Check the element types and tags in the map file.")
        if e["type"] in ("node", "way") and not isinstance(e.get("id"), int):
            raise DrawingError("Give each road and point a numeric map identifier.")
        if e["type"] == "node" and not all(
                isinstance(e.get(k), (float, int)) and -limit <= e[k] <= limit
                for k, limit in (("lat", 90), ("lon", 180))):
            raise DrawingError("Give every map point a valid latitude and longitude.")
        if e["type"] == "way" and (
                not isinstance(e.get("nodes"), list) or not e["nodes"]
                or not all(isinstance(n, int) for n in e["nodes"])):
            raise DrawingError("Give each map way a list of point numbers.")
    here = None
    try:
        here = _read(lat, lon, whole)
        if _fits(here):
            return here
        problem = None
    except DrawingError as exc:
        problem = exc
    roads = _Map(whole, lat, lon)
    spots = []
    for node, links in roads.links.items():
        far = math.hypot(*roads.at[node])
        if len({n for n, *_ in links}) >= 3 and far < NEARBY:
            spots.append((far + 40 * sorted(_RANK[w["kind"]] for _, w, _ in links)[2],
                          roads.at[node]))
    tried = []
    for _, (x, y) in sorted(spots):
        if len(tried) == 12:
            break
        if any(math.dist((x, y), t) < 45 for t in tried):
            continue
        tried.append((x, y))
        there = lat + y / roads.ky, lon + x / roads.kx
        try:
            place = _read(*there, whole)
            # Read the map around the new spot, so that no road is cut short.
            if data is None and math.hypot(x, y) > REACH - ARM:
                place = _read(*there, fetch(*there))
        except DrawingError:
            continue
        if not _fits(place):
            continue
        why = "The roads split at too sharp an angle" if here else "There is no junction"
        place["warnings"].insert(0, f"{why} at the place itself. This one is "
                                    f"{round(math.hypot(x, y), -1):.0f} m away.")
        return place
    if here:
        return here
    raise problem


def _fits(place: dict) -> bool:
    """Whether the roads can be laid out as one junction, not just as a slip road splitting."""
    try:
        layout(place["arms"], {"control": "none"})
    except DrawingError:
        return False
    return True


def _read(lat: float, lon: float, data: dict) -> dict:
    """The junction nearest to a point: its arms, buildings around it and today's control."""
    roads = _Map(data, lat, lon)
    centre, group, island = _centre(roads)
    size = max([math.dist(centre, roads.at[n]) for n in group] + [island])
    radius = size + 14

    legs, todo, seen = [], list(group), set(group)
    while todo:
        node = todo.pop()
        for other, way, side in roads.links[node]:
            if math.dist(roads.at[other], centre) > radius:
                path = _resample(_follow(roads, node, other, way), centre, radius)
                if len(path) >= 4:
                    forward = (node, other) in zip(way["nodes"], way["nodes"][1:])
                    legs.append({"path": path, "way": way, "side": side, "forward": forward})
            elif other not in seen:
                seen.add(other)
                todo.append(other)

    arms: list[Arm] = []
    used: set[int] = set()
    for i, leg in enumerate(legs):
        if i in used:
            continue
        used.add(i)
        way, path = leg["way"], leg["path"]
        twin = None
        if leg["side"] != "both":  # the other half of a divided road
            options = [
                (math.dist(path[2], other["path"][2]), j) for j, other in enumerate(legs)
                if j not in used and {leg["side"], other["side"]} == {"in", "out"}
                and math.dist(path[2], other["path"][2]) < 30
                and abs(_angle(_bearing(path) - _bearing(other["path"]))) < 0.8
            ]
            twin = min(options, default=(0, None))[1]
        lanes = _lanes(way, leg["side"] == "both")
        usual = _LANES[way["kind"]]
        assumed = ["lane width", "footpath"] + ([] if lanes else ["lanes"])
        count = {"in": lanes or usual, "out": lanes or usual}
        if leg["side"] == "both":
            forward = "out" if leg["forward"] else "in"
            backward = "in" if leg["forward"] else "out"
            tags = way["tags"]
            known = set()
            for key, side in (("lanes:forward", forward), ("lanes:backward", backward)):
                if key in tags:
                    value = _lanes({"tags": {"lanes": tags[key]}}, False)
                    if value:
                        count[side] = value
                        known.add(side)
            if lanes and len(known) == 1 and "lanes:both_ways" not in tags:
                side = next(iter(known))
                balance = int(tags["lanes"]) - count[side]
                if 1 <= balance <= 5:
                    count["out" if side == "in" else "in"] = balance
            if lanes and int(tags["lanes"]) != sum(count.values()):
                assumed.append("lanes")
        median = 0.0
        if twin is not None:
            used.add(twin)
            other = legs[twin]
            n = min(len(path), len(other["path"]))
            gap = sorted(math.dist(a, b) for a, b in zip(path[:n], other["path"][:n]))[n // 2]
            path = [_mean(pair) for pair in zip(path[:n], other["path"][:n])]
            theirs = _lanes(other["way"], False)
            if not theirs and "lanes" not in assumed:
                assumed.append("lanes")
            count[other["side"]] = theirs or usual
            # The map draws the middle of each half, so their distance limits the median.
            median = round(max(0.6, min(gap - 3.5 * (count["in"] + count["out"]) / 2, 6)), 1)
            assumed.append("median")
        elif leg["side"] != "both":
            count["in" if leg["side"] == "out" else "out"] = 0
        arms.append(Arm(
            name=way["tags"].get("name", ""), path=[(p[0], p[1]) for p in path],
            lanes_in=count["in"], lanes_out=count["out"], median=median,
            kind=way["kind"], assumed=assumed,
        ))

    # Lanes into a housing plot next to a main junction are not arms of it.
    main = sorted(_RANK[a.kind] for a in arms)
    if len(main) >= 3 and main[2] <= _RANK["tertiary"]:
        arms = [a for a in arms if _RANK[a.kind] <= _RANK["tertiary"]]
    if len(arms) < 3:
        raise DrawingError("Fewer than three roads meet here, so there is no junction to study.")
    if len(arms) > 6:
        raise DrawingError("More than six roads meet here. Click closer to one junction.")
    arms.sort(key=lambda a: -_bearing(a.path))  # clockwise
    compass = ["East", "North-east", "North", "North-west", "West", "South-west", "South",
               "South-east"]
    out = []
    for arm in arms:
        side = compass[round(math.degrees(_bearing(arm.path)) / 45) % 8]
        d = asdict(arm)
        d["path"] = [(round(p[0] - centre[0], 3), round(p[1] - centre[1], 3)) for p in arm.path]
        d["side"] = side
        d["name"] = arm.name or f"{side} road"
        out.append(d)

    signal = any(math.dist(p, centre) < size + 40 for p in roads.signals)
    warnings = []
    for way in roads.raised:
        if any(math.dist(roads.at[n], centre) < 60 for n in way["nodes"]):
            warnings.append("A bridge or underpass passes here. Only the ground level is studied.")
            break
    half = [d["side"].lower() for d in out if not d["lanes_in"] or not d["lanes_out"]]
    if half:
        warnings.append(f"Read as one-way: the {' and '.join(half)} road. If the other direction "
                        "is missing, type its lanes in the table below.")
    names = sorted({
        w["tags"]["name"] for w in roads.roads
        if roads.ring(w) and w["tags"].get("name") and w["nodes"][0] in group
    })
    streets = list(dict.fromkeys(a.name for a in arms if a.name))
    return {
        "name": names[0] if names else " / ".join(streets[:2]) or "Junction",
        "lat": lat + centre[1] / roads.ky, "lon": lon + centre[0] / roads.kx,
        "arms": out,
        "today": "roundabout" if island else "signal" if signal else "none",
        "island": round(island, 1),
        "buildings": [
            [(round(x - centre[0], 2), round(y - centre[1], 2)) for x, y in shape]
            for shape in roads.buildings
            if min(math.dist(p, centre) for p in shape) < ARM + 40
        ],
        "warnings": warnings,
    }


def _bearing(path: list[Pt]) -> float:
    far = path[min(4, len(path) - 1)]
    return math.atan2(far[1] - path[0][1], far[0] - path[0][0])
