"""What has to be bought for one floor: cement, sand, bricks and tiles, and how much is cut away.

Cement: “Standards for cement consumption”, chapter 28 of the rate book of the Ahmedabad Municipal
Corporation 2023-24, pages 180 to 189. The same pages give the cement in a cubic metre of mortar,
and with it the share of mortar in a wall. Bricks: the sizes of IS 1077:1992. Tiles are laid out
room by room and counted one by one, with the offcuts used again.
"""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
import shapely
from shapely import affinity

from ..model import DrawingError
from .estimate import Estimate

BAG = 50.0  # kilograms
LOOSE = 1440.0  # kilograms of cement in a cubic metre, the usual figure for mixes by volume
BRICK, MODULAR = (0.230, 0.110, 0.070), (0.190, 0.090, 0.090)  # metres
JOINT, SAW = 0.010, 0.003  # metres: joint in a wall, and what the cut of a tile takes away
# Item of the rate book: kilograms of cement for one unit, and parts of sand to one of cement.
CEMENT = {
    "06002BA": (60.00, 6), "06002CA": (60.00, 6), "06008B2A": (8.68, 5), "06008B3A": (8.68, 5),
    "06002AA": (52.50, 6), "06008B1A": (7.75, 5), "07012A": (23.81, 6), "07014A": (4.09, 4),
    "14004CA": (11.61, 6), "17002C": (4.13, 6), "17001C": (2.85, 6),
    # 12 mm of 1:3 takes 12/20 of the 11.42 kg of 20 mm; the rest of the 16.83 kg is 1:1.
    "17009": (16.83, (11.42 * 0.6 * 3 + (16.83 - 11.42 * 0.6)) / 16.83),
    # The page has glazed tiles only; vitrified ones lie on the same bed.
    "14008BA": (10.44, 3), "14008CA": (10.44, 3), "14008DA": (10.44, 3),
    "14009BA": (9.52, 3), "14009CA": (9.52, 3), "14012AA": (12.00, 6), "14013A": (12.52, 3),
}
SOLID = {"06002BA": BRICK, "06002CA": BRICK, "06002AA": MODULAR}
FACE = {"06008B2A": BRICK, "06008B3A": BRICK, "06008B1A": MODULAR}
TILES = {"14008BA": 0.300, "14008CA": 0.600, "14008DA": 0.900}  # metres, square
# Per cent lost on the site by breaking and spilling. Usual allowances, not from a standard.
WASTE = {"cement": 3.0, "sand": 10.0, "bricks": 5.0, "tiles": 2.0}
NAMES = {"cement": "Cement", "sand": "Sand", "bricks": "Bricks", "tiles": "Tiles"}


@dataclass
class Need:
    name: str
    unit: str
    net: float  # in the finished work
    buy: float  # with what is cut away and lost, in whole pieces or bags
    how: str

    @property
    def waste(self) -> float:
        return 100 * (self.buy / self.net - 1) if self.net else 0.0


@dataclass
class Laid:
    """The tiles of one room."""

    name: str
    area: float
    whole: int
    cut: int  # tiles that are cut
    pieces: int  # cut pieces that lie on the floor
    turn: float
    start: tuple[float, float]


def _pieces(room, size: float, step: float, at: tuple[float, float]) -> tuple[int, list]:
    """Whole tiles and the sizes of the cut ones, for one place of the grid."""
    x0, y0, x1, y1 = room.bounds
    xs = np.arange(at[0] - step * math.ceil((at[0] - x0) / step + 1), x1, step)
    ys = np.arange(at[1] - step * math.ceil((at[1] - y0) / step + 1), y1, step)
    gx, gy = (g.ravel() for g in np.meshgrid(xs, ys))
    tiles = shapely.box(gx, gy, gx + size, gy + size)
    inside = shapely.covers(room, tiles)
    parts = shapely.intersection(tiles[~inside], room)
    cut = []
    for p in shapely.get_parts(parts):  # one tile can leave pieces on both sides of a wall
        if p.area < 1e-5:
            continue
        a, b, c, d = p.bounds
        if min(c - a, d - b) > 0.002:
            cut.append((max(c - a, d - b), min(c - a, d - b)))
    return int(inside.sum()), cut


def _open(cuts: list, size: float, rest: list) -> int:
    """How many tiles have to be opened for these pieces. ``rest``: offcuts, kept up to date."""
    count = 0
    for a, b in sorted(cuts, reverse=True):
        best = None
        for i, (w, h) in enumerate(rest):
            if (a <= w + 1e-9 and b <= h + 1e-9) and (best is None or w * h < best[0]):
                best = w * h, i
        if best:
            w, h = rest.pop(best[1])
        else:
            count, w, h = count + 1, size, size
        # Two straight cuts leave two rectangles; the way with the larger one is taken.
        ways = [((w - a - SAW, h), (a, h - b - SAW)), ((w, h - b - SAW), (w - a - SAW, b))]
        left = max(ways, key=lambda s: max(max(p, 0) * max(q, 0) for p, q in s))
        rest += [(max(p, q), min(p, q)) for p, q in left if min(p, q) > 0.03]
    return count


def lay(rooms: Iterable[tuple[str, object]], size: float, joint: float = 0.003) -> list[Laid]:
    """Each room with its best grid of tiles. Offcuts of one room serve in the next."""
    if not 0.05 <= size <= 2:
        raise DrawingError("A tile has to be between 50 mm and 2 m.")
    out, rest, step = [], [], size + joint
    for name, room in rooms:
        ring = np.array(room.simplify(0.02).exterior.coords)
        way = np.diff(ring, axis=0)
        long = way[np.argmax(np.hypot(*way.T))]
        turn = math.degrees(math.atan2(long[1], long[0])) % 90
        flat = affinity.rotate(room, -turn, origin=(0, 0))
        shapely.prepare(flat)
        x0, y0, x1, y1 = flat.bounds
        starts = [sorted({round(s, 4) for s in (
            lo, hi - size, (lo + hi) / 2, (lo + hi - size) / 2, (lo + hi - step) / 2)})
            for lo, hi in ((x0, x1), (y0, y1))]
        best = None
        for at in ((x, y) for x in starts[0] for y in starts[1]):
            whole, cut = _pieces(flat, size, step, at)
            kept = list(rest)
            opened = _open(cut, size, kept)
            thin = min((b for _, b in cut), default=size)
            # Few tiles, and strips narrower than a third of a tile only where they save a lot.
            count = whole + opened
            worth = (count + (max(1.01, 0.05 * count) if thin < size / 3 else 0), len(cut))
            if best is None or worth < best[0]:
                best = worth, Laid(name, room.area, whole, opened, len(cut), turn, at), kept
        out.append(best[1])
        rest = best[2]
    return out


def losses(wish: dict | None) -> dict[str, float]:
    got = {}
    for k, usual in WASTE.items():
        try:
            got[k] = float((wish or {}).get(k, usual))
        except (TypeError, ValueError) as exc:
            raise DrawingError(f"{NAMES[k]}: the loss is no number.") from exc
        if not (math.isfinite(got[k]) and 0 <= got[k] <= 50):
            raise DrawingError(f"{NAMES[k]}: the loss has to be between 0 and 50 per cent.")
    return got


def of(found: Estimate, rooms: list[tuple[str, object]], wish: dict | None = None) -> dict:
    """What the lines of an estimate need. ``rooms``: names and floors in metres."""
    loss = losses(wish)
    cement = sand = bricks = 0.0
    brick = BRICK
    without, tiles, laid = [], [], []
    for x in found.lines:
        code = next((r.code for r in x.rates if r.code in CEMENT), None)
        if code is None:
            without.append(x.text)
            continue
        kilos, parts = CEMENT[code]
        cement += x.amount * kilos
        sand += x.amount * kilos * parts / LOOSE
        a, b, c = size = SOLID.get(code) or FACE.get(code) or BRICK
        if code in SOLID or code in FACE:
            brick = size
        if code in SOLID:
            bricks += x.amount / ((a + JOINT) * (b + JOINT) * (c + JOINT))
        elif code in FACE:
            bricks += x.amount / ((a + JOINT) * (c + JOINT))
        if code in TILES:
            size = TILES[code]
            laid = lay(rooms, size)
            count = sum(r.whole + r.cut for r in laid)
            net = sum(r.area for r in laid) / size ** 2
            tiles.append(Need(f"Floor tiles {size * 1000:.0f} x {size * 1000:.0f} mm", "nos", net,
                              math.ceil(count * (1 + loss["tiles"] / 100) - 1e-9),
                              f"{count} laid out one by one, offcuts used again, "
                              f"{loss['tiles']:g} per cent for breaking"))
    needs = []
    if cement:
        needs.append(Need("Cement", "bags of 50 kg", cement / BAG, math.ceil(
            cement / BAG * (1 + loss["cement"] / 100) - 1e-9),
            f"{cement:,.0f} kg by the consumption the rate book sets for each item, "
            f"{loss['cement']:g} per cent lost"))
        needs.append(Need("Sand", "cu m", sand, round(sand * (1 + loss["sand"] / 100) + 0.05, 1),
                          f"By the mix of each mortar, {loss['sand']:g} per cent lost"))
    if bricks:
        size = " x ".join(f"{s * 1000:.0f}" for s in brick)
        needs.append(Need(f"Bricks {size} mm", "nos", bricks, math.ceil(
            bricks * (1 + loss["bricks"] / 100) / 10 - 1e-9) * 10,
            f"10 mm joints, {loss['bricks']:g} per cent broken"))
    # What lies or stands in mortar but has no figure in the table: the list is short by it.
    bare = [t for t in without if re.match(r"Block|Thin|Inside plaster|Ceiling plaster", t)]
    return {"needs": needs + tiles, "laid": laid, "loss": loss, "without": without,
            "notes": ([f"The book has no cement figure for: {'; '.join(bare)}. Blocks and ready "
                       "mix have to be added to this list."] if bare else [])}


def outline(made: dict) -> dict:
    """For the page."""
    return {
        "needs": [{"name": n.name, "unit": n.unit, "net": round(n.net, 2), "buy": n.buy,
                   "waste": round(n.waste, 1), "how": n.how} for n in made["needs"]],
        "rooms": [{"name": r.name, "area": round(r.area, 2), "whole": r.whole, "cut": r.cut}
                  for r in made["laid"]],
        "loss": made["loss"], "names": NAMES, "notes": made["notes"] + NOTES}


NOTES = ["Cement by the official consumption table of the rate book, which allows 5 per cent more "
         "or less. Losses are usual allowances: put in those of your site.",
         "Not in the list: paint, stone slabs, timber, windows, steel and concrete."]
