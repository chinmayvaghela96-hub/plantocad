"""How fast the traffic moves right now, from TomTom.

It is the one thing here that needs an outside service. It gives speeds, never the number of
vehicles, so a count is still needed for the simulation.
"""

import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from shapely.geometry import LineString, Point

from .. import licence
from ..model import DrawingError


def _key() -> str:
    """The user's own TomTom key, from developer.tomtom.com. Never part of the program itself.

    Taken from PLAN2CAD_TOMTOM_KEY, or from a file tomtom.key beside the licence or beside the code.
    """
    if key := os.environ.get("PLAN2CAD_TOMTOM_KEY", "").strip():
        return key
    for folder in (licence._file().parent, Path(__file__).resolve().parents[2]):
        try:
            return (folder / "tomtom.key").read_text("utf-8").strip()
        except (OSError, ValueError):
            continue
    return ""


# It stays on this side: the page never sees it. Empty: the page does not offer the speeds.
KEY = _key()

URL = "https://api.tomtom.com/traffic/services/4/flowSegmentData/absolute/18/json"
AT = 60  # metres from the junction, where the queue stands
NEAR = 25  # a road further away than this is another road


def _scale(lat: float) -> tuple[float, float]:
    """Metres in one degree east and one degree north."""
    p = math.radians(lat)
    return (111412.84 * math.cos(p) - 93.5 * math.cos(3 * p) + 0.118 * math.cos(5 * p),
            111132.954 - 559.822 * math.cos(2 * p) + 1.175 * math.cos(4 * p))


def _ask(lat: float, lon: float) -> dict | None:
    query = urllib.parse.urlencode({"key": KEY, "point": f"{lat:.6f},{lon:.6f}", "unit": "kmph"})
    request = urllib.request.Request(f"{URL}?{query}", headers={"User-Agent": "plan2cad-demo/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=15) as reply:
            return json.loads(reply.read(2_000_000))["flowSegmentData"]
    except urllib.error.HTTPError as exc:
        # Raised without its cause, as that holds the address with the key in it.
        if exc.code in (401, 403):
            raise DrawingError("TomTom does not accept the key of this program. It may be old or "
                               "not allowed to use the Traffic Flow service.") from None
        if exc.code == 429:
            raise DrawingError("The requests for the speeds are used up for now. Try again "
                               "tomorrow.") from None
        if exc.code == 400:
            return None  # no road it knows near this point
        raise DrawingError("TomTom did not answer. Try again in a minute.") from None
    except (OSError, ValueError, KeyError, TypeError):
        raise DrawingError("TomTom did not answer. Check the internet connection.") from None


def speeds(place: dict) -> list[dict | None]:
    """For each road the speed now, the speed when empty and the seconds lost in each km."""
    if not KEY:
        raise DrawingError("The speeds of this moment are not switched on in this program.")
    east, north = _scale(place["lat"])
    out = []
    for arm in place["arms"]:
        line = LineString(arm["path"])
        at = line.interpolate(max(0.0, min(AT - math.hypot(*arm["path"][0]), line.length)))
        got = _ask(place["lat"] + at.y / north, place["lon"] + at.x / east)
        try:
            found = got["coordinates"]["coordinate"] if got else []
            shape = [((p["longitude"] - place["lon"]) * east,
                      (p["latitude"] - place["lat"]) * north) for p in found]
            if len(shape) < 2 or LineString(shape).distance(Point(at)) > NEAR:
                out.append(None)
                continue
            now, free = float(got["currentSpeed"]), float(got["freeFlowSpeed"])
            # Its travel times are for a stretch that can be many km long, so they are not used.
            lost = max(0, round(3600 / now - 3600 / free)) if now > 0 and free > 0 else 0
            out.append({"speed": got["currentSpeed"], "free": got["freeFlowSpeed"], "lost": lost,
                        "sure": round(float(got.get("confidence", 0)), 2),
                        "closed": bool(got.get("roadClosure"))})
        except (KeyError, TypeError, ValueError):
            raise DrawingError("TomTom sent an answer that cannot be read.") from None
    return out
