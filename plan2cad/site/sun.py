"""Where the sun stands, and how long shadows are. Times are sun time: 12 is when it is highest."""

import math

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import MultiPoint, Polygon

DAYS = {"21 December": 355, "21 March": 80, "21 June": 172}


def tilt(day) -> np.ndarray:
    """Declination in radians, after Spencer; right to about 0.04 degrees."""
    g = 2 * np.pi * (np.asarray(day, float) - 1) / 365
    return (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
            + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))


def late(day) -> float:
    """Equation of time: minutes that the sun is ahead of the mean clock."""
    g = 2 * math.pi * (day - 1) / 365
    return 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                     - 0.014615 * math.cos(2 * g) - 0.04089 * math.sin(2 * g))


def to(lat: float, day, hour) -> np.ndarray:
    """Unit vectors to the sun: east, north, up."""
    p, d = math.radians(lat), tilt(day)
    h = np.radians(15 * (np.asarray(hour, float) - 12))
    east = -np.cos(d) * np.sin(h)
    north = np.sin(d) * math.cos(p) - np.cos(d) * math.sin(p) * np.cos(h)
    up = np.sin(d) * math.sin(p) + np.cos(d) * math.cos(p) * np.cos(h)
    return np.stack(np.broadcast_arrays(east, north, up), -1)


def rise(lat: float, day) -> float:
    """Hour of sunrise; the sun sets as long after 12 as it rises before. Air bends the light."""
    p, d = math.radians(lat), float(tilt(day))
    c = (math.sin(math.radians(-0.833)) - math.sin(p) * math.sin(d)) / (math.cos(p) * math.cos(d))
    return 12 - math.degrees(math.acos(min(1.0, max(-1.0, c)))) / 15


def clock(hour: float, day: int, lon: float) -> str | None:
    """India's clock at a sun time."""
    if not 68 <= lon <= 98:
        return None
    minutes = round(hour * 60 - late(day) - 4 * (lon - 82.5))
    return f"{minutes // 60}:{minutes % 60:02d}"


def shadow(shape: Polygon, high: float, sun: np.ndarray) -> Polygon:
    """On level ground, with the ground under the building itself."""
    if sun[2] <= 0.02 or high <= 0:
        return shape
    dx, dy = -sun[0] / sun[2] * high, -sun[1] / sun[2] * high
    ring = np.array(shapely.geometry.polygon.orient(shape).exterior.coords)
    far = affinity.translate(shape, dx, dy)
    sides = [MultiPoint([a, b, b + (dx, dy), a + (dx, dy)]).convex_hull
             for a, b in zip(ring, ring[1:])]
    return shapely.union_all([shape, far, *(s for s in sides if s.geom_type == "Polygon")])
