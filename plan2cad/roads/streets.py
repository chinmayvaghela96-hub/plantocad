"""New streets for a junction: each road of a design may get the street its width allows."""

from ..model import DrawingError
from ..site import street


def solve(arm: dict, wish: dict) -> dict:
    """The sizes of a road with a new street in place of what is there."""
    parts, _ = street.solve(street.Wish(
        float(wish["wide"]), wish["use"], wish["lanes"], wish["cycle"], wish["parking"]))
    names = [p.name for p in parts]
    if "Service road" in names:
        raise DrawingError("A street with service roads cannot be tested here. Take 50 m or less.")
    if names == ["Shared street"]:
        lanes, road, median = 1, parts[0].width, 0.0
    else:
        roads = [p for p in parts if p.name == "Carriageway"]
        lanes, road = roads[0].lanes, sum(p.width for p in roads)
        median = sum(p.width for p in parts if p.name == "Median")
    side = (wish["wide"] - road - median) / 2
    ways = bool(arm["lanes_in"]) + bool(arm["lanes_out"])
    width = min(3.75, road / (2 * lanes))  # a wide mixed lane is no two lanes
    side += (road - 2 * lanes * width) / 2
    if ways == 1:  # one way: both halves serve it, the median goes to the sides
        lanes, side, median = 2 * lanes, side + median / 2, 0.0
    return {"lanes_in": lanes if arm["lanes_in"] else 0,
            "lanes_out": lanes if arm["lanes_out"] else 0,
            "lane_width": round(width, 3), "median": round(median, 3),
            "footpath": round(max(0.0, side), 3)}


def filled(arms: list[dict], option: dict) -> dict:
    """The option with the sizes of its new streets written out for ``design.layout``."""
    changes = option.get("arms")
    if not changes or not any(c.get("street") for c in changes):
        return option
    return {**option, "arms": [
        {**c, **solve(arm, c["street"])} if c.get("street") else c
        for arm, c in zip(arms, changes)]}


def words(change: dict, arm: dict) -> str:
    """What one new street is, for the page and the report."""
    lanes = change["lanes_in"] or change["lanes_out"]
    each = " each way" if change["lanes_in"] and change["lanes_out"] else ", one way"
    middle = f", median {change['median']:.2f} m" if change["median"] else ""
    less = max(arm[k] - change[k] for k in ("lanes_in", "lanes_out"))
    lost = "" if less <= 0 else f". That is {less} lane{'s' if less > 1 else ''} less than today"
    return (f"{change['street']['wide']:g} m wide: {lanes} lane{'s' if lanes > 1 else ''}{each}"
            f"{middle}, {change['footpath']:.2f} m a side for people, trees and parking{lost}")
