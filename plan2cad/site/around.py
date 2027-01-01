"""What free maps know about a place: the map itself, a year of sun and wind, ground heights.

Map (c) OpenStreetMap contributors, ODbL. Weather: NASA POWER. Heights: open terrain tiles
(in India mainly SRTM of NASA and USGS). None of them needs a key. All coordinates are metres
east and north of the chosen point.
"""

import gzip
import json
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import cv2
import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box

from ..model import DrawingError
from ..roads import osm
from . import sun, uses

REACH = 1000  # metres of map to each side
FLOOR = 3.0  # metres, where the map says only how many floors
WIDTHS = {"motorway": 22, "trunk": 18, "primary": 14, "secondary": 11, "tertiary": 9,
          "unclassified": 6, "residential": 6, "living_street": 5, "service": 4, "track": 3,
          "pedestrian": 4, "footway": 1.5, "path": 1.2, "cycleway": 2, "steps": 1.5}
KINDS = {  # what is counted, and the words of the map for it
    "Bus stop": ("highway=bus_stop", "amenity=bus_station"),
    "Railway or metro station": ("railway=station", "railway=halt"),
    "School": ("amenity=school", "amenity=kindergarten"),
    "College": ("amenity=college", "amenity=university"),
    "Hospital or clinic": ("amenity=hospital", "amenity=clinic"),
    "Medical shop": ("amenity=pharmacy",),
    "Market or grocery": ("amenity=marketplace", "shop=supermarket", "shop=convenience",
                          "shop=mall"),
    "Park or garden": ("leisure=park", "leisure=garden"),
    "Bank": ("amenity=bank",),
    "Place of worship": ("amenity=place_of_worship",),
    "Police": ("amenity=police",), "Fire station": ("amenity=fire_station",),
}
_KIND = {tag: kind for kind, tags in KINDS.items() for tag in tags}
_GREEN = {"leisure": {"park", "garden", "pitch", "playground", "golf_course"},
          "landuse": {"grass", "forest", "recreation_ground", "farmland", "orchard",
                      "greenfield", "cemetery", "village_green", "meadow"},
          "natural": {"wood", "scrub", "grassland"}}
WEATHER = "https://power.larc.nasa.gov/api/temporal"
HEIGHTS = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium"
_KEPT: OrderedDict = OrderedDict()
_LOCK = threading.Lock()
_POOL = ThreadPoolExecutor(6)


@dataclass
class Building:
    shape: Polygon
    high: float
    known: bool  # the map gives the height or the floors
    name: str = ""
    use: str = ""


@dataclass
class Way:
    line: LineString
    kind: str
    name: str = ""
    size: float = 0.0  # width of a road, kilovolts of a power line
    known: bool = False
    walk: bool = True  # open to people on foot


@dataclass
class Place:
    lat: float
    lon: float
    reach: float = REACH
    buildings: list[Building] = field(default_factory=list)
    roads: list[Way] = field(default_factory=list)
    lines: list[Way] = field(default_factory=list)  # rail, power, pipe, river, canal, bank
    water: list[tuple[str, Polygon]] = field(default_factory=list)
    green: list[Polygon] = field(default_factory=list)
    spots: list[tuple[str, str, object]] = field(default_factory=list)
    near: list[tuple[str, str, object]] = field(default_factory=list)  # jails, old monuments
    land: list[tuple[str, bool, str, Polygon]] = field(default_factory=list)  # see uses.of_tags
    trade: list[tuple[str, Point]] = field(default_factory=list)  # shops, clinics and so on
    weather: dict | None = None
    ground: np.ndarray | None = None  # x, y, z on an even grid
    late: list[str] = field(default_factory=list)  # what did not come


# --------------------------------------------------------------------------- #
# Asking
# --------------------------------------------------------------------------- #


def _part(name: str, how, lat: float, lon: float):
    """One kind of data. Kept, and asked only once also if two pages want it together."""
    key = (name, round(lat, 5), round(lon, 5))
    with _LOCK:
        job = _KEPT.get(key)
        if job is None or job.done() and job.exception():
            job = _KEPT[key] = _POOL.submit(how, lat, lon)
            while len(_KEPT) > 60:
                _KEPT.popitem(last=False)
    return job


def fetch(lat: float, lon: float, wait: float = 40) -> Place:
    if not (-60 <= lat <= 66 and -180 <= lon <= 180):
        raise DrawingError("Choose a place between 60 degrees south and 66 degrees north.")
    if math.dist((lat, lon), _sample()[0]) < 1e-6:
        return _sample()[1]
    end = time.monotonic() + wait
    jobs = [_part("map", _map, lat, lon), _part("weather", _weather, lat, lon),
            _part("ground", _ground, lat, lon)]
    found = []
    for n, job in enumerate(jobs):
        try:
            found.append(job.result(max(0.1, end - time.monotonic())))
        except DrawingError:
            if not n:
                raise
            found.append(None)
        except (OSError, ValueError, KeyError, Late, cv2.error) as exc:
            if not n:
                raise DrawingError("The free map did not answer. Try again in a minute.") from exc
            found.append(None)
    (raw, reach), weather, ground = found
    place = read(raw, lat, lon, reach)
    place.weather, place.ground = weather, ground
    place.late = [t for t, v in (("sun, wind and rain", weather), ("ground heights", ground))
                  if v is None]
    return place


def _sample() -> tuple[tuple[float, float], Place]:
    """A place that is always there, also without the internet."""
    if not hasattr(_sample, "kept"):
        raw = json.loads(gzip.decompress((Path(__file__).parent / "sample.json.gz").read_bytes()))
        place = read({"elements": raw["map"]}, raw["lat"], raw["lon"], REACH)
        place.weather, place.ground = raw["weather"], np.array(raw["ground"], float)
        _sample.kept = (raw["lat"], raw["lon"]), place
    return _sample.kept


def _bounds(lat: float, lon: float, reach: float) -> tuple[float, float, float, float]:
    up = reach / 111_000
    side = up / math.cos(math.radians(lat))
    return lat - up, lon - side, lat + up, lon + side


def _map(lat: float, lon: float) -> tuple[dict, float]:
    s, w, n, e = _bounds(lat, lon, REACH)
    here = f"({s:.6f},{w:.6f},{n:.6f},{e:.6f})"
    wanted = "".join(f"nwr[{k}]{here};" for k in (
        "building", "highway", "amenity", "leisure", "landuse", "natural", "waterway",
        "railway", "power", "historic", "shop", "office", "tourism", '"man_made"="pipeline"'))
    body = urllib.parse.urlencode(
        {"data": f"[out:json][timeout:25];({wanted});(._;>;);out body;"}).encode()
    if time.time() >= osm._FULL["until"]:
        # The shared server is asked first. If it is full, the map itself answers.
        try:
            data = osm._request(osm.SERVERS[0], body, 7)
            if data.get("elements"):
                return data, REACH
        except (OSError, ValueError):
            osm._FULL["until"] = time.time() + 300
    for reach in (REACH, 600, 350):  # the map's own server gives at most 50,000 points
        s, w, n, e = _bounds(lat, lon, reach)
        try:
            return osm._request(f"{osm.MAP}?bbox={w:.6f},{s:.6f},{e:.6f},{n:.6f}",
                                timeout=25), reach
        except urllib.error.HTTPError as exc:
            if exc.code != 400:
                raise
    raise DrawingError("The map of this place is too large. Pick a place beside it.")


def _weather(lat: float, lon: float) -> dict:
    where = f"longitude={lon:.3f}&latitude={lat:.3f}&format=JSON&community=RE"
    year = date.today().year - 1
    hourly = _POOL.submit(osm._request, (
        f"{WEATHER}/hourly/point?parameters=WS10M,WD10M,ALLSKY_SFC_SW_DNI,ALLSKY_SFC_SW_DIFF"
        f"&start={year}0101&end={year}1231&{where}"), None, 30)
    usual = osm._request(
        f"{WEATHER}/climatology/point?parameters=T2M,T2M_MAX,T2M_MIN,PRECTOTCORR,RH2M&{where}",
        timeout=30)
    out = digest(lat, usual["properties"]["parameter"],
                 hourly.result(35)["properties"]["parameter"], year)
    return out | {"level": round(float(usual["geometry"]["coordinates"][2]))}


def digest(lat: float, usual: dict, hourly: dict, year: int) -> dict:
    """A year of hours reduced to what is drawn."""
    names = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
    days = np.array([31, 28.25, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31])
    warm = np.array([usual["T2M"][m] for m in names])
    rain = np.array([usual["PRECTOTCORR"][m] for m in names]) * days
    stamps = sorted(hourly["WS10M"])
    month = np.array([int(t[4:6]) - 1 for t in stamps])
    hour = np.array([int(t[8:10]) for t in stamps])
    count = np.array([(date(int(t[:4]), int(t[4:6]), int(t[6:8])) - date(int(t[:4]), 1, 1)).days
                      + 1 for t in stamps])
    speed, way, beam, sky = (np.array([hourly[k][t] for t in stamps], float) for k in (
        "WS10M", "WD10M", "ALLSKY_SFC_SW_DNI", "ALLSKY_SFC_SW_DIFF"))
    if min(speed.min(), way.min(), beam.min(), sky.min()) < -90:  # -999 stands for a gap
        good = np.minimum.reduce([speed, way, beam, sky]) > -90
        if good.mean() < 0.9:
            raise ValueError("too many gaps")
        month, hour, count, speed, way, beam, sky = (
            v[good] for v in (month, hour, count, speed, way, beam, sky))
    up = sun.to(lat, count, hour + 0.5)
    seasons = {"hot": sorted(np.argsort(-warm)[:4].tolist()),
               "wet": sorted(np.argsort(-rain)[:3].tolist()),
               "cool": sorted(np.argsort(warm)[:4].tolist())}
    roses, walls = {}, {}
    sector = (np.round(way / 22.5).astype(int)) % 16
    strong = np.digitize(speed, (1.0, 3.0, 5.0, 8.0)) - 1  # below 1 m/s there is no direction
    for name, months in seasons.items():
        now = np.isin(month, months)
        table = np.zeros((16, 4))
        on = now & (strong >= 0)
        np.add.at(table, (sector[on], strong[on]), 1)
        roses[name] = (table / now.sum()).round(5).tolist()
        walls[name] = []
        for a in np.radians(np.arange(8) * 45.0):
            hit = np.maximum(0, up[..., 0] * math.sin(a) + up[..., 1] * math.cos(a))
            power = np.where(up[..., 2] > 0, beam * hit, 0) + sky / 2
            walls[name].append(round(float(power[now].mean() * 24 / 1000), 3))
    return {"year": year, "months": seasons, "roses": roses, "walls": walls,
            "calm": {k: round(1 - float(np.sum(v)), 4) for k, v in roses.items()},
            "speed": {k: round(float(speed[np.isin(month, m)].mean()), 2)
                      for k, m in seasons.items()},
            "warm": warm.round(1).tolist(), "rain": rain.round(1).tolist(),
            "high": [round(float(usual["T2M_MAX"][m]), 1) for m in names],
            "low": [round(float(usual["T2M_MIN"][m]), 1) for m in names],
            "damp": [round(float(usual["RH2M"][m])) for m in names]}


def _ground(lat: float, lon: float, reach: float = 500, step: float = 25) -> np.ndarray:
    zoom = 14
    n = 2 ** zoom
    ky, kx = _metres(lat)
    axis = np.arange(-reach, reach + 1, step)
    x, y = np.meshgrid(axis, axis)
    r = np.radians(lat + y / ky)
    col = (lon + x / kx + 180) / 360 * n
    row = (1 - np.arcsinh(np.tan(r)) / np.pi) / 2 * n
    c0, r0 = int(col.min() - 0.1), int(row.min() - 0.1)
    c1, r1 = int(col.max() + 0.1), int(row.max() + 0.1)
    whole = np.zeros(((r1 - r0 + 1) * 256, (c1 - c0 + 1) * 256), np.float32)
    for i in range(r0, r1 + 1):
        for j in range(c0, c1 + 1):
            request = urllib.request.Request(f"{HEIGHTS}/{zoom}/{j % n}/{i}.png",
                                             headers=osm.AGENT)
            with urllib.request.urlopen(request, timeout=20) as reply:
                image = cv2.imdecode(np.frombuffer(reply.read(2_000_000), np.uint8),
                                     cv2.IMREAD_COLOR).astype(np.float32)
            whole[(i - r0) * 256:(i - r0 + 1) * 256, (j - c0) * 256:(j - c0 + 1) * 256] = \
                image[..., 2] * 256 + image[..., 1] + image[..., 0] / 256 - 32768
    # The radar saw roofs and trees too, so only the wide shape of the land is kept.
    pixel = 156543.03 * math.cos(math.radians(lat)) / n
    whole = cv2.GaussianBlur(cv2.medianBlur(whole, 5), (0, 0), 60 / pixel)
    z = cv2.remap(whole, ((col - c0) * 256 - 0.5).astype(np.float32),
                  ((row - r0) * 256 - 0.5).astype(np.float32), cv2.INTER_LINEAR)
    return np.stack([x, y, z], -1).round(2)


# --------------------------------------------------------------------------- #
# Reading the map
# --------------------------------------------------------------------------- #


def _metres(lat: float) -> tuple[float, float]:
    """Metres of one degree north and one degree east, on the WGS84 ellipsoid."""
    p = math.radians(lat)
    return (111132.954 - 559.822 * math.cos(2 * p) + 1.175 * math.cos(4 * p),
            111412.84 * math.cos(p) - 93.5 * math.cos(3 * p) + 0.118 * math.cos(5 * p))


def _number(text: str | None) -> float:
    found = re.search(r"\d+(?:\.\d+)?", text or "")
    return float(found[0]) if found else 0.0


def _high(tags: dict) -> tuple[float, bool]:
    high = _number(tags.get("height") or tags.get("building:height"))
    if "'" in tags.get("height", "") or "ft" in tags.get("height", ""):
        high *= 0.3048
    floors = _number(tags.get("building:levels"))
    if 2 <= high <= 400:
        return high, True
    if 1 <= floors <= 120:
        return floors * FLOOR, True
    return 2 * FLOOR, False


def read(data: dict, lat: float, lon: float, reach: float = REACH) -> Place:
    ky, kx = _metres(lat)
    at, ways, place = {}, {}, Place(lat, lon, reach)
    frame = box(-reach, -reach, reach, reach)
    rings = []
    for e in data["elements"]:
        if e["type"] == "node":
            at[e["id"]] = ((e["lon"] - lon) * kx, (e["lat"] - lat) * ky)
        elif e["type"] == "way":
            ways[e["id"]] = e
    for e in data["elements"]:
        tags = e.get("tags") or {}
        if not tags:
            continue
        if e["type"] == "node":
            _spot(place, tags, Point(at[e["id"]]))
            if use := uses.of_tags(tags)[0]:
                place.trade.append((use, Point(at[e["id"]])))
        elif e["type"] == "way":
            p = [at[n] for n in e["nodes"] if n in at]
            if len(p) < 2:
                continue
            shape = LineString(p)
            if e["nodes"][0] == e["nodes"][-1] and len(p) > 3:
                shape = _whole(Polygon(p)) or shape
            _sort(place, tags, shape)
        elif tags.get("type") == "multipolygon":
            parts = {"outer": [], "inner": []}
            full = True
            for m in e.get("members", []):
                way = ways.get(m["ref"]) if m["type"] == "way" else None
                p = [at[n] for n in way["nodes"] if n in at] if way else []
                full &= m["type"] != "way" or len(p) > 1
                if len(p) > 1:
                    parts["inner" if m.get("role") == "inner" else "outer"].append(LineString(p))
            if full and parts["outer"]:
                solid, holes = (shapely.union_all(shapely.get_parts(shapely.polygonize(
                    shapely.get_parts(shapely.line_merge(shapely.union_all(parts[k])))))) if
                    parts[k] else Polygon() for k in ("outer", "inner"))
                for piece in shapely.get_parts(solid.difference(holes)):
                    if piece.geom_type == "Polygon" and piece.area > 1:
                        _sort(place, tags, piece)
            elif tags.get("natural") == "water" or "water" in tags:
                rings.append((tags, parts["outer"]))
    _rivers(place, rings, frame)
    place.water = [(k, w) for k, s in place.water for w in shapely.get_parts(s.intersection(frame))
                   if w.geom_type == "Polygon" and w.area > 1]  # a small tank is water too
    place.green = [w for s in place.green for w in shapely.get_parts(s.intersection(frame))
                   if w.geom_type == "Polygon" and w.area > 20]
    return place


def _whole(shape: Polygon) -> Polygon | None:
    if not shape.is_valid:
        shape = max(shapely.get_parts(shape.buffer(0)), key=lambda g: g.area, default=None)
    return shape if shape is not None and shape.area > 0.5 else None


def _rivers(place: Place, rings, frame) -> None:
    """A river is larger than the map asked for. Its water is where its middle line runs."""
    middle = [w.line for w in place.lines if w.kind == "river"]
    for tags, lines in rings:
        kind = "river" if tags.get("water") == "river" else "lake"
        banks = shapely.union_all(lines).intersection(frame)
        for g in shapely.get_parts(shapely.line_merge(banks)
                                   if banks.geom_type == "MultiLineString" else banks):
            if g.geom_type == "LineString" and g.length > 1:
                place.lines.append(Way(g, f"{kind} bank", _name(tags)))
        if banks.is_empty or not middle:
            continue
        faces = shapely.get_parts(shapely.polygonize(shapely.get_parts(
            shapely.union_all([banks, frame.exterior]))))
        for f in faces:
            if any(m.intersection(f).length > 0.3 * min(m.length, math.sqrt(f.area))
                   for m in middle) and f.area < 0.8 * frame.area:
                place.water.append((kind, f))


def _sort(place: Place, tags: dict, shape) -> None:
    solid = shape.geom_type == "Polygon"
    line = LineString(shape.exterior.coords) if solid else shape
    name = _name(tags)
    use, whole = uses.of_tags(tags)
    house = solid and tags.get("building", "no") != "no"
    if use and solid and not house:
        place.land.append((use, whole, name, shape))
    if house:
        if tags.get("location") != "underground":
            place.buildings.append(Building(shape, *_high(tags), name, use))
    elif "highway" in tags and tags["highway"].removesuffix("_link") in WIDTHS and \
            tags.get("area") != "yes":
        kind = tags["highway"].removesuffix("_link")
        wide, lanes = _number(tags.get("width")), _number(tags.get("lanes"))
        known = 1 <= wide <= 100
        size = wide if known else lanes * 3.3 if 1 <= lanes <= 12 else WIDTHS[kind]
        if tags.get("oneway") == "yes" and not known and not lanes:
            size *= 0.6
        foot, rule = tags.get("foot", ""), tags.get("access", "")
        walk = foot not in ("no", "private") and (
            rule not in ("no", "private") or foot in ("yes", "designated", "permissive"))
        place.roads.append(Way(line, kind, name, size, known, walk))
    elif tags.get("railway") in ("rail", "subway", "light_rail", "narrow_gauge", "monorail") \
            and tags.get("tunnel") != "yes":
        place.lines.append(Way(line, "rail", name))
    elif tags.get("power") in ("line", "minor_line"):
        volts = max((float(v) for v in re.findall(r"\d+", tags.get("voltage", ""))), default=0)
        place.lines.append(Way(line, "power", name, volts / 1000 or (
            11 if tags["power"] == "minor_line" else 0), bool(volts)))
    elif tags.get("man_made") == "pipeline":
        place.lines.append(Way(line, "pipe", tags.get("substance", "")))
    elif tags.get("natural") == "water" or tags.get("landuse") in ("reservoir", "basin"):
        kind = "river" if tags.get("water") == "river" or tags.get("waterway") else "lake"
        if solid:
            place.water.append((kind, shape))
            place.lines.append(Way(line, f"{kind} bank", name))
    elif "waterway" in tags:
        kind = tags["waterway"]
        if kind in ("river", "canal", "stream", "drain", "ditch") and tags.get("tunnel") in (
                None, "no"):
            place.lines.append(Way(line, kind, name))
    elif solid and any(tags.get(k) in v for k, v in _GREEN.items()):
        place.green.append(shape)
    _spot(place, tags, shape)


def _name(tags: dict) -> str:
    """In letters that every PDF reader and AutoCAD can show."""
    for key in ("name:en", "name", "int_name"):
        name = tags.get(key, "").strip()[:60]
        if name and name.encode("cp1252", "ignore").decode("cp1252") == name:
            return name
    return ""


def _spot(place: Place, tags: dict, shape) -> None:
    name = _name(tags)
    kind = next((_KIND[f"{k}={v}"] for k, v in tags.items() if f"{k}={v}" in _KIND), None)
    if kind:
        place.spots.append((kind, name, shape))
    if tags.get("amenity") == "prison":
        place.near.append(("jail", name, shape))
    if tags.get("historic") in ("monument", "fort", "archaeological_site", "ruins", "castle",
                                "city_gate", "tomb") or "heritage" in tags:
        place.near.append(("monument", name, shape))


def airport(lat: float, lon: float) -> tuple[str, float]:
    """The nearest airport of India and its distance in km. OurAirports, public domain."""
    if not hasattr(airport, "all"):
        airport.all = json.loads((Path(__file__).parent / "airports.json").read_text("utf-8"))
    ky, kx = _metres(lat)
    return min(((n, math.hypot((a - lat) * ky, (b - lon) * kx) / 1000)
                for n, a, b in airport.all), key=lambda v: v[1])
