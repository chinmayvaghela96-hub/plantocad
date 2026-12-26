"""Horizontal coordinates. Angles in degrees, grid distances in metres."""

import math
import re
from dataclasses import dataclass, replace
from itertools import combinations
from typing import TYPE_CHECKING

import numpy as np
import shapely

from ..model import DrawingError

if TYPE_CHECKING:
    from .vector import Layer

# EPSG 7030 (WGS 84), conversions 16042 to 16047 and method 1024.
_A, _F = 6378137.0, 1 / 298.257223563
_E = math.sqrt(_F * (2 - _F))
_K, _EAST = 0.9996, 500000
_ZONES = range(32601, 32661)  # north of the equator; India has 42 to 47
_N = _F / (2 - _F)


def _series(n: float) -> tuple[float, tuple, tuple]:
    # Karney (2011), Transverse Mercator with an accuracy of a few nanometers,
    # Krüger series for A, alpha and beta through n**6.
    a = _A / (1 + n) * (1 + n**2 / 4 + n**4 / 64 + n**6 / 256)
    alpha = (
        n / 2
        - 2 * n**2 / 3
        + 5 * n**3 / 16
        + 41 * n**4 / 180
        - 127 * n**5 / 288
        + 7891 * n**6 / 37800,
        13 * n**2 / 48
        - 3 * n**3 / 5
        + 557 * n**4 / 1440
        + 281 * n**5 / 630
        - 1983433 * n**6 / 1935360,
        61 * n**3 / 240 - 103 * n**4 / 140 + 15061 * n**5 / 26880 + 167603 * n**6 / 181440,
        49561 * n**4 / 161280 - 179 * n**5 / 168 + 6601661 * n**6 / 7257600,
        34729 * n**5 / 80640 - 3418889 * n**6 / 1995840,
        212378941 * n**6 / 319334400,
    )
    beta = (
        n / 2
        - 2 * n**2 / 3
        + 37 * n**3 / 96
        - n**4 / 360
        - 81 * n**5 / 512
        + 96199 * n**6 / 604800,
        n**2 / 48 + n**3 / 15 - 437 * n**4 / 1440 + 46 * n**5 / 105 - 1118711 * n**6 / 3870720,
        17 * n**3 / 480 - 37 * n**4 / 840 - 209 * n**5 / 4480 + 5569 * n**6 / 90720,
        4397 * n**4 / 161280 - 11 * n**5 / 504 - 830251 * n**6 / 7257600,
        4583 * n**5 / 161280 - 108847 * n**6 / 3991680,
        20648693 * n**6 / 638668800,
    )
    return a, alpha, beta


_R, _ALPHA, _BETA = _series(_N)


def _numbers(x, y):
    try:
        xy = np.asarray([x, y], dtype=float)
        if np.isfinite(xy).all():
            return xy
    except (TypeError, ValueError, OverflowError):
        pass
    raise DrawingError("Give finite numbers for both coordinates.")


def utm_zone(lon: float, lat: float) -> int:
    """UTM zone number, including the Norway and Svalbard exceptions."""
    x, y = _numbers(lon, lat)
    if x.ndim or abs(x) > 180 or not -80 <= y <= 84:
        raise DrawingError("Give a longitude within ±180° and a latitude from 80°S to 84°N.")
    if 56 <= y < 64 and 3 <= x < 12:
        return 32
    if 72 <= y <= 84 and 0 <= x < 42:
        return 31 + 2 * sum(int(x >= edge) for edge in (9, 21, 33))
    return min(60, int((x + 180) // 6) + 1)


def _known(code: int) -> None:
    if isinstance(code, str) and "Kalianpur" in code:
        raise DrawingError("Kalianpur 1975 is known but needs a surveyor's datum transformation.")
    if not isinstance(code, int) or (code not in _ZONES and code not in (4326, 3857)):
        raise DrawingError("Use WGS 84, Web Mercator or a northern UTM zone on WGS 84.")


def _geographic(x, y) -> None:
    if np.any(np.abs(x) > 180 + 1e-9) or np.any(np.abs(y) > 90 + 1e-9):
        raise DrawingError("Check the longitude and latitude in degrees.")


def _zone(lam, lat) -> None:
    # Allow neighbouring zones for jobs that cross the nominal boundary.
    if np.any(np.abs(lam) > 12) or np.any(lat < -1e-10) or np.any(lat > 84 + 1e-10):
        raise DrawingError("Choose a nearer UTM zone and check for latitudes outside 0° to 84°N.")


def _project(lon, lat, epsg: int):
    _known(epsg)
    _geographic(lon, lat)
    if epsg == 4326:
        return lon, lat, 0, 1
    phi = np.radians(lat)
    if epsg == 3857:
        if np.any(np.abs(lat) >= 90):
            raise DrawingError("Web Mercator cannot show the poles.")
        return _A * np.radians(lon), _A * np.arcsinh(np.tan(phi)), 0, 1 / np.cos(phi)
    delta = lon - (6 * (epsg - 32600) - 183)
    _zone(delta, lat)
    lam = np.radians(delta)
    s, c = np.sin(lam), np.cos(lam)
    tau = np.tan(phi)
    t = np.sinh(np.arcsinh(tau) - _E * np.arctanh(_E * np.sin(phi)))
    h = np.hypot(t, c)
    xi, eta = np.arctan2(t, c), np.arcsinh(s / h)
    north, east, p, q = xi, eta, 1, 0
    for j, a in enumerate(_ALPHA, 1):
        u, v = 2 * j * xi, 2 * j * eta
        north = north + a * np.sin(u) * np.cosh(v)
        east = east + a * np.cos(u) * np.sinh(v)
        p = p + 2 * j * a * np.cos(u) * np.cosh(v)
        q = q + 2 * j * a * np.sin(u) * np.sinh(v)
    gamma = np.arctan2(t * s, c * np.hypot(1, t)) + np.arctan2(q, p)
    scale = _K * _R / _A * np.sqrt(1 + (1 - _E**2) * tau**2) * np.hypot(p, q) / h
    return _EAST + _K * _R * east, _K * _R * north, np.degrees(gamma), scale


def _unproject(x, y, epsg: int):
    _known(epsg)
    if epsg == 4326:
        _geographic(x, y)
        return x, y
    if epsg == 3857:
        if np.any(np.abs(x) > np.pi * _A) or np.any(np.abs(y) > 40 * _A):
            raise DrawingError("Check the Web Mercator coordinates in metres.")
        return np.degrees(x / _A), np.degrees(np.arctan(np.sinh(y / _A)))
    xi, eta = y / (_K * _R), (x - _EAST) / (_K * _R)
    if np.any(np.abs(eta) > 1) or np.any(np.abs(xi) > np.pi / 2):
        raise DrawingError("Check the UTM easting and northing in metres.")
    u, v = xi, eta
    for j, b in enumerate(_BETA, 1):
        u = u - b * np.sin(2 * j * xi) * np.cosh(2 * j * eta)
        v = v - b * np.cos(2 * j * xi) * np.sinh(2 * j * eta)
    lam = np.degrees(np.arctan2(np.sinh(v), np.cos(u)))
    psi = np.arcsinh(np.sin(u) / np.hypot(np.sinh(v), np.cos(u)))
    phi = np.arctan(np.sinh(psi))
    for _ in range(8):  # Invert the conformal latitude by fixed point iteration.
        phi = np.arctan(np.sinh(psi + _E * np.arctanh(_E * np.sin(phi))))
    lat = np.degrees(phi)
    _zone(lam, lat)
    return lam + 6 * (epsg - 32600) - 183, lat


def forward(lon: float, lat: float, epsg: int) -> tuple[float, float, float, float]:
    """Easting, northing, convergence (degrees east positive), point scale."""
    xy = _numbers(lon, lat)
    if xy.ndim != 1:
        raise DrawingError("Give one longitude and latitude.")
    return tuple(map(float, _project(*xy, epsg)))


def inverse(x: float, y: float, epsg: int) -> tuple[float, float]:
    """Grid coordinates to WGS 84 longitude, latitude."""
    xy = _numbers(x, y)
    if xy.ndim != 1:
        raise DrawingError("Give one easting and northing.")
    return tuple(map(float, _unproject(*xy, epsg)))


def to(layer: "Layer", epsg: int) -> "Layer":
    """Transform XY only. Keep heights, measures and attributes with their vertices."""
    from .vector import Layer, _validate

    if not isinstance(layer, Layer):
        raise DrawingError("Give a GIS layer to transform.")
    _known(layer.crs)
    _known(epsg)
    try:
        _validate([layer])
    except (AttributeError, TypeError, ValueError, OverflowError) as exc:
        raise DrawingError("Check the layer fields, coordinates and feature values.") from exc

    def convert(coords):
        if not np.isfinite(coords).all():
            raise DrawingError("Check for missing or infinite coordinates.")
        lon, lat = _unproject(*coords.T, layer.crs)
        return np.column_stack(_project(lon, lat, epsg)[:2])

    shapes = shapely.transform([f.geometry for f in layer.features], convert)
    features = [
        replace(f, geometry=g, values=f.values.copy()) for f, g in zip(layer.features, shapes)
    ]
    return replace(layer, crs=epsg, features=features, notes=layer.notes.copy(), wkt=None)


# WKT1 (OGC 01-009) and WKT2 (ISO 19162), common EPSG parameter aliases.
def from_prj(text: str) -> int | str | None:
    """Recognise supported definitions by ellipsoid, operation, units and parameters."""
    if not isinstance(text, str) or not text.strip():
        raise DrawingError("Give the coordinate system as WKT text.")
    w = re.sub(r"[\s_]", "", text.upper()).replace("(", "[").replace(")", "]")
    if w.count("[") != w.count("]") or not w.endswith("]"):
        return None
    if re.search(r"KALIANPUR(?:19)?75", w):
        zone = re.search(r"INDIAZONE([IV]+[AB]?|\d+[AB]?)", w)
        suffix = f" / India zone {zone[1]}" if zone else ""
        return f"Kalianpur 1975{suffix} (known, but not converted)"
    if not w.startswith(("PROJCS[", "PROJCRS[", "GEOGCS[", "GEOGCRS[", "GEODCRS[")):
        return None
    number = r"([-+0-9.E]+)"
    ellipse = re.search(r'(?:ELLIPSOID|SPHEROID)\["[^"]*",' + number + "," + number, w)
    try:
        if not ellipse or tuple(map(float, ellipse.groups())) != (_A, 298.257223563):
            return None
        if "GEOCENTRIC" in w or "CS[CARTESIAN,3" in w:
            return None
        datum = re.search(r'(?:DATUM|ENSEMBLE)\["([^"]+)"', w)
        if datum and any(key in datum[1] for key in ("NAD", "ETRS", "KALIANPUR", "TOKYO")):
            return None
        shift = re.search(r"TOWGS84\[([^\]]+)\]", w)
        if shift and any(float(value) != 0 for value in shift[1].split(",")):
            return None
        for unit, factor in re.findall(r'(LENGTH|ANGLE|SCALE)UNIT\["[^"]*",' + number, w):
            expected = math.pi / 180 if unit == "ANGLE" else 1
            if not math.isclose(float(factor), expected):
                return None
        prime = re.search(r'PRIMEM\["[^"]*",' + number, w)
        if prime and float(prime[1]) != 0:
            return None
        units = re.findall(r'(?<![A-Z])(?:LENGTH|ANGLE)?UNIT\["[^"]*",' + number, w)
        if not w.startswith("PROJ"):
            if units and not math.isclose(float(units[-1]), math.pi / 180):
                return None
            return 4326
        if units and float(units[-1]) != 1:
            return None
        method = re.search(r'(?:METHOD|PROJECTION)\["([^"]+)"', w)
        if not method:
            return None
        params = {
            key: float(value) for key, value in re.findall(r'PARAMETER\["([^"]+)",' + number, w)
        }
        lon = params.get("CENTRALMERIDIAN", params.get("LONGITUDEOFNATURALORIGIN"))
        lat = params.get("LATITUDEOFORIGIN", params.get("LATITUDEOFNATURALORIGIN"))
        scale = params.get("SCALEFACTOR", params.get("SCALEFACTORATNATURALORIGIN"))
        east, north = params.get("FALSEEASTING"), params.get("FALSENORTHING")
        if method[1] == "TRANSVERSEMERCATOR" and (lat, scale, east, north) == (0, _K, _EAST, 0):
            return next((z for z in _ZONES if lon == 6 * (z - 32600) - 183), None)
        web = method[1] in ("MERCATORAUXILIARYSPHERE", "POPULARVISUALISATIONPSEUDOMERCATOR")
        if method[1] == "MERCATOR1SP" and (
            re.search(r'(?:AUTHORITY|ID)\["EPSG","?3857"?\]', w) or "+A=6378137+B=6378137" in w
        ):
            web = True
        if (
            web
            and lon == east == north == 0
            and lat in (0, None)
            and scale in (1, None)
            and params.get("STANDARDPARALLEL1", 0) == 0
            and params.get("AUXILIARYSPHERETYPE", 0) == 0
        ):
            return 3857
    except ValueError:
        return None
    return None


def _wkt(code: int) -> str:
    _known(code)
    geo = (
        'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
        'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433],AUTHORITY["EPSG","4326"]]'
    )
    if code == 4326:
        return geo
    if code == 3857:
        name, method, lon, k, east = "Pseudo-Mercator", "Mercator_1SP", 0, 1, 0
    else:
        zone = code - 32600
        name, method, lon, k, east = (
            f"UTM zone {zone}N",
            "Transverse_Mercator",
            zone * 6 - 183,
            _K,
            _EAST,
        )
    extension = (
        'EXTENSION["PROJ4","+proj=merc +a=6378137 +b=6378137 +units=m +no_defs"],'
        if code == 3857
        else ""
    )
    return (
        f'PROJCS["WGS 84 / {name}",{geo},PROJECTION["{method}"],'
        f'PARAMETER["latitude_of_origin",0],PARAMETER["central_meridian",{lon}],'
        f'PARAMETER["scale_factor",{k}],PARAMETER["false_easting",{east}],'
        f'PARAMETER["false_northing",0],UNIT["metre",1],{extension}AUTHORITY["EPSG","{code}"]]'
    )


@dataclass
class Fit:
    matrix: np.ndarray  # two rows, acting on [x, y, 1]
    residuals: np.ndarray  # observed minus fitted, in target units
    rms: float
    outliers: list[int]  # zero-based indices
    notes: list[str]

    def apply(self, x: float, y: float) -> tuple[float, float]:
        xy = _numbers(x, y)
        if xy.ndim != 1:
            raise DrawingError("Give one point at a time.")
        return tuple(map(float, self.matrix @ np.r_[xy, 1]))


def _solve(x: np.ndarray, y: np.ndarray, kind: str) -> np.ndarray | None:
    a, b = x.mean(axis=0), y.mean(axis=0)
    u, v = x - a, y - b
    if kind == "shift":
        linear = np.eye(2)
    elif kind == "similar":
        d = (u * u).sum()
        if d == 0:
            return None
        c = (u * v).sum() / d
        s = (u[:, 0] @ v[:, 1] - u[:, 1] @ v[:, 0]) / d
        linear = np.array([[c, -s], [s, c]])
    else:
        coeff, _, rank, _ = np.linalg.lstsq(u, v, rcond=None)
        if rank != 2:
            return None
        linear = coeff.T
    return np.column_stack((linear, b - linear @ a))


def _suspects(x, y, kind, minimum, threshold, trials, notes, matrix):
    # Adapt the least median method (Rousseeuw, 1984) to radial errors.
    n = len(x)
    rng = np.random.default_rng(0)
    if math.comb(n, minimum) <= trials:
        samples = combinations(range(n), minimum)
    else:
        samples = (rng.choice(n, minimum, replace=False) for _ in range(trials))
    floor = 128 * np.finfo(float).eps * max(1, np.abs(y).max())
    # A minimal affine sample fits three pairs exactly. With five pairs the
    # ordinary median would therefore tie every possible triple at zero.
    rank = max(n // 2, minimum)
    if n == minimum + 1:
        error = np.linalg.norm(y - (x @ matrix[:, :2].T + matrix[:, 2]), axis=1)
        if np.max(error) > floor:
            notes.append("Four pairs cannot isolate a bad affine control. Add more points.")
            return list(range(n))
        return []
    best, candidates = math.inf, set()
    for ids in samples:
        ids = list(ids)
        m = _solve(x[ids], y[ids], kind)
        if m is None:
            continue
        r = np.linalg.norm(y - (x @ m[:, :2].T + m[:, 2]), axis=1)
        score = np.partition(r, rank)[rank]
        if score < best - floor:
            candidates.clear()
            best = score
        if score <= best + floor:
            candidates.add(tuple(np.flatnonzero(r > max(floor, threshold * score)).tolist()))
    if len(candidates) > 1:
        notes.append("Several groups fit equally well. Check the flagged pairs with more controls.")
    return sorted(set().union(*candidates))


def fit(pairs, kind: str, *, threshold: float = 4.0, trials: int = 128) -> Fit:
    """Least squares on all pairs. Flagging threshold and trial cap are assumptions."""
    if kind not in ("shift", "similar", "affine"):
        raise DrawingError("Choose shift, similar or affine for the fit.")
    minimum = {"shift": 1, "similar": 2, "affine": 3}[kind]
    try:
        data = np.asarray(list(pairs), dtype=float)
        if data.ndim == 2 and data.shape[1] == 4:
            data = data.reshape(-1, 2, 2)
        if (
            data.shape[1:] != (2, 2)
            or not minimum <= len(data) <= 200_000
            or not np.isfinite(data).all()
            or np.abs(data).max() > 1e50
            or not math.isfinite(threshold)
            or threshold <= 1
            or not isinstance(trials, int)
            or trials < 1
        ):
            raise ValueError
        x, y = data[:, 0], data[:, 1]
        notes = []
        with np.errstate(all="raise", under="ignore"):
            matrix = _solve(x, y, kind)
            if matrix is None:
                raise DrawingError("Use distinct control points spread across the site.")
            residuals = y - (x @ matrix[:, :2].T + matrix[:, 2])
            rms = math.sqrt(np.sum(residuals**2) / len(x))
            outliers = (
                _suspects(x, y, kind, minimum, threshold, trials, notes, matrix)
                if len(x) >= 4
                else []
            )
        return Fit(matrix, residuals, rms, outliers, notes)
    except (ValueError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise DrawingError(
            f"Give at least {minimum} finite point pairs and check the fit settings."
        ) from exc
