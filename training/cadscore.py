"""How good is the CAD that comes out of a scan? Measured on the drawing, not on pixels.

    python -m training.cadscore FOLDER [--model FILE] [--perfect] [--most 30] [--out FILE]

FOLDER holds pictures as train.py takes them (ink above, answer bits below) and beside each one
NAME.truth.pkl with the exact shapes in metres. ``--perfect`` gives the tracing the true answer
instead of the model's: what is still wrong then is the fault of the tracing.

Only what lies on or near the building counts. All sizes are in metres inside, mm in the report.
"""

import argparse
import json
import math
import pickle
import time
import zlib
from pathlib import Path

import cv2
import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Polygon

from plan2cad.paper import read
from plan2cad.paper.trace import only_plans, outline, trace

from .paper import age
from .train import held, project

REACH = (0.025, 0.05, 0.1)  # a wall line counts as right within this many metres
LEAST = 0.25  # shorter bits of wall line are not asked for
STEP = 0.1  # wall lines are compared every 10 cm


def _faces(shape) -> tuple[np.ndarray, np.ndarray]:
    """Points along the straight sides of walls, and the direction of each side."""
    points, ways = [], []
    for part in shapely.get_parts(shape.simplify(0.01)):
        if not isinstance(part, Polygon):
            continue
        for ring in (part.exterior, *part.interiors):
            c = np.array(ring.coords)
            for a, b in zip(c, c[1:]):
                size = math.dist(a, b)
                if size < LEAST:
                    continue
                n = max(1, round(size / STEP))
                points.append(a + (b - a) * ((np.arange(n) + 0.5) / n)[:, None])
                ways += [(b - a) / size] * n
    return (np.concatenate(points), np.array(ways)) if points else (np.zeros((0, 2)),) * 2


def _off(shape, points, ways) -> np.ndarray:
    """Distance from every point to the nearest side that runs the same way."""
    sides = []
    for part in shapely.get_parts(shape.simplify(0.005)):
        if isinstance(part, Polygon):
            for ring in (part.exterior, *part.interiors):
                c = np.array(ring.coords)
                sides += [s for s in zip(c, c[1:]) if math.dist(*s) > 0.02]
    out = np.full(len(points), 9.0)
    if not sides or not len(points):
        return out
    lines = shapely.linestrings(np.array(sides))
    to = np.array([(b - a) / math.dist(a, b) for a, b in sides])
    spots = shapely.points(points)
    i, j = shapely.STRtree(lines).query(spots, predicate="dwithin", distance=0.5)
    along = np.abs((ways[i] * to[j]).sum(1)) > 0.985  # 10 degrees
    i, j = i[along], j[along]
    np.minimum.at(out, i, shapely.distance(spots[i], lines[j]))
    return out


def _runs(points, bad) -> int:
    """How many separate pieces of wall the wrong points make: each is one fix by hand."""
    if not bad.any():
        return 0
    whole = shapely.union_all(shapely.buffer(shapely.points(points[bad]), 0.17))
    return sum(p.area > 0.16 for p in shapely.get_parts(whole))


def _pairs(mine: list, true: list, reach: float) -> list[tuple[int, int]]:
    """Openings that are the same one: nearest first, every one used once."""
    near = sorted((math.dist(a["at"], b["at"]), i, j) for i, a in enumerate(mine)
                  for j, b in enumerate(true)
                  if math.dist(a["at"], b["at"]) <= reach
                  and min(a["width"], b["width"]) > 0.6 * max(a["width"], b["width"]))
    out, left, right = [], set(), set()
    for _, i, j in near:
        if i not in left and j not in right:
            out.append((i, j))
            left.add(i)
            right.add(j)
    return out


def _rooms(shape) -> list[Polygon]:
    closed = shape.buffer(0.02, join_style="mitre").buffer(-0.02, join_style="mitre")
    return [h for p in shapely.get_parts(closed) if isinstance(p, Polygon)
            for h in map(Polygon, p.interiors) if h.area > 1.0]


def _same_rooms(mine, true) -> tuple[int, int, int]:
    tree, hit, used = shapely.STRtree(true), 0, set()
    for room in mine:
        for j in tree.query(room, predicate="intersects"):
            both = room.intersection(true[j]).area
            if j not in used and both > 0.7 * (room.area + true[j].area - both):
                used.add(j)
                hit += 1
                break
    return hit, len(mine), len(true)


def traced(parts: np.ndarray, per: float) -> dict:
    """Walls, openings and rooms in metres, from the four pictures of the model."""
    bands, slants = only_plans(*trace(parts))
    whole = affinity.scale(outline(bands, slants), 1 / per, 1 / per, origin=(0, 0))
    openings = []
    for band in bands:
        for h in band.holes:
            at = band.point((h.lo + h.hi) / 2)
            hinge = band.point(h.lo if h.hinge < 0 else h.hi, h.side * band.thick / 2)
            openings.append({"kind": "window" if h.kind == "window" else "door", "how": h.kind,
                             "at": (at[0] / per, at[1] / per), "width": (h.hi - h.lo) / per,
                             "hinge": (hinge[0] / per, hinge[1] / per),
                             "shape": affinity.scale(band.rect(h.lo, h.hi), 1 / per, 1 / per,
                                                     origin=(0, 0))})
    for slant in slants:
        for h in slant.holes:
            at = slant.point((h.lo + h.hi) / 2)
            a, b = slant.point(h.lo), slant.point(h.hi)
            openings.append({"kind": "window" if h.kind == "window" else "door", "how": h.kind,
                             "at": (at[0] / per, at[1] / per), "width": (h.hi - h.lo) / per,
                             "hinge": None, "shape": affinity.scale(
                                 LineString([a, b]).buffer(slant.thick / 2, cap_style="flat"),
                                 1 / per, 1 / per, origin=(0, 0))})
    return {"filled": whole, "openings": openings}


def compare(mine: dict, true: dict) -> dict:
    """All measures of one floor. ``true`` has filled, openings, rooms; ``mine`` from traced."""
    out: dict = {}
    near = true["filled"].buffer(0.6).union(shapely.union_all(true["rooms"]))
    want, ways = _faces(true["filled"])
    got, got_ways = _faces(mine["filled"])
    if len(got):
        inside = shapely.contains_xy(near, got)
        got, got_ways = got[inside], got_ways[inside]
    missed, extra = _off(mine["filled"], want, ways), _off(true["filled"], got, got_ways)
    for reach in REACH:
        out[f"wall{round(reach * 1000)}"] = [int((missed <= reach).sum()), len(want),
                                             int((extra <= reach).sum()), len(got)]
    close = missed[missed <= 0.1] * 1000
    out["wall_mm"] = [round(float(v), 1) for v in np.percentile(close, (50, 95))] \
        if len(close) else None
    have = [o for o in mine["openings"] if shapely.contains_xy(near, *o["at"])]
    pairs = _pairs(have, true["openings"], 0.35)
    for kind in ("door", "window"):
        hit = [(i, j) for i, j in pairs
               if have[i]["kind"] == kind == true["openings"][j]["kind"]]
        out[kind] = [len(hit), sum(o["kind"] == kind for o in true["openings"]),
                     sum(o["kind"] == kind for o in have)]
        out[f"{kind}_mm"] = [round(abs(have[i]["width"] - true["openings"][j]["width"]) * 1000)
                             for i, j in hit]
    wrong_kind = sum(have[i]["kind"] != true["openings"][j]["kind"] for i, j in pairs)
    hung = [(have[i], true["openings"][j]) for i, j in pairs
            if true["openings"][j].get("hinge") and have[i]["kind"] == "door"
            and have[i]["how"] != "double"]
    swung = sum(a["how"] == "door" and a["hinge"] is not None
                and math.dist(a["hinge"], b["hinge"]) < 0.5 * b["width"] for a, b in hung)
    out["swing"] = [swung, len(hung)]
    seen = _rooms(mine["filled"])
    out["rooms"] = _same_rooms(seen, true["rooms"])
    # Passages and verandahs are rooms too, but no wall closes them: these are the closed ones.
    out["closed"] = _same_rooms(seen, _rooms(true["filled"]))
    out["fixes"] = {
        "walls missing": _runs(want, missed > 0.1), "walls extra": _runs(got, extra > 0.1),
        "openings missing": len(true["openings"]) - len(pairs),
        "openings extra": len(have) - len(pairs), "door for window": wrong_kind,
        "swing": len(hung) - swung}
    return out


def one(file: Path, perfect: bool, old: bool = True) -> dict:
    """Read one picture, aged like a scan (always in the same way), and compare it."""
    both = cv2.imread(str(file), 0)
    half = both.shape[0] // 2
    ink, answer = both[:half], both[half:]
    true = pickle.loads(file.with_suffix(".truth.pkl").read_bytes())
    per = 1000 / true["mm"]  # pixels for a metre
    begin = time.time()
    if perfect:
        parts = np.stack([((answer >> n) & 1).astype(np.float32) for n in range(4)])
        # The practice answers colour the pixels on the edges too, and so does the model.
        parts, k = np.stack([cv2.dilate(p, np.ones((2, 2))) if n < 3 else p
                             for n, p in enumerate(parts)]), 1.0
        small = min(1.0, 2700 / max(ink.shape))
        if small < 1:
            parts = np.stack([cv2.resize(p, None, fx=small, fy=small,
                                         interpolation=cv2.INTER_AREA) for p in parts])
            k = small
    else:
        rng = np.random.default_rng(zlib.crc32(file.stem.encode()))
        parts, k = read._size_for_model(age(ink, rng) if old else ink)
    out = compare(traced(parts, per * k), true)
    out["seconds"] = round(time.time() - begin, 1)
    return out


def _ratio(a, b) -> float:
    return a / b if b else float("nan")


def _f(hit, want, got) -> tuple[float, float, float]:
    found, right = _ratio(hit, want), _ratio(hit, got)
    return found, right, _ratio(2 * hit, want + got)


def report(results: dict) -> dict:
    """Everything together, and how the floors spread."""
    every = list(results.values())
    out: dict = {"floors": len(every)}
    for reach in REACH:
        key = f"wall{round(reach * 1000)}"
        a, b, c, d = np.array([r[key] for r in every]).sum(0)
        out[f"wall lines within {key[4:]} mm"] = [round(_ratio(a, b), 3), round(_ratio(c, d), 3)]
    for kind in ("door", "window"):
        found, right, mean = _f(*np.array([r[kind] for r in every]).sum(0))
        out[kind] = [round(found, 3), round(right, 3), round(mean, 3)]
        off = [v for r in every for v in r[f"{kind}_mm"]]
        out[f"{kind} width off, mm"] = [round(float(v)) for v in np.percentile(off, (50, 95))] \
            if off else None
    out["swing right"] = round(_ratio(*np.array([r["swing"] for r in every]).sum(0)), 3)
    hit, got, want = np.array([r["rooms"] for r in every]).sum(0)
    out["rooms"] = [round(v, 3) for v in _f(hit, want, got)]
    shut, drawn, there = np.array([r["closed"] for r in every]).sum(0)
    out["rooms closed by walls"] = [round(v, 3) for v in _f(shut, there, drawn)]
    fixes = {k: sum(r["fixes"][k] for r in every) for k in every[0]["fixes"]}
    each = [sum(r["fixes"].values()) for r in every]
    out["fixes by hand"] = {**fixes, "a floor, middle": float(np.median(each)),
                            "a floor, 95 of 100": float(np.percentile(each, 95)),
                            "for each room": round(sum(each) / max(1, int(want)), 2)}
    out["wall line off, mm"] = [round(float(np.median([r["wall_mm"][n] for r in every
                                                       if r["wall_mm"]])), 1) for n in (0, 1)]
    return out


def chosen(folder: Path, most: int, a_project: int = 2) -> list[Path]:
    """Floors of the projects that are never trained on."""
    seen: dict[str, int] = {}
    out = []
    for file in sorted(folder.glob("*.png")):
        if ".part" in file.name or not file.with_suffix(".truth.pkl").exists() or not held(file):
            continue
        seen[project(file)] = seen.get(project(file), 0) + 1
        if seen[project(file)] <= a_project:
            out.append(file)
    return out[:most]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--perfect", action="store_true")
    parser.add_argument("--clean", action="store_true", help="do not age the pictures")
    parser.add_argument("--most", type=int, default=999)
    parser.add_argument("--out", type=Path)
    given = parser.parse_args()
    if given.model:
        read.MODEL = given.model
        read._model.cache_clear()
    results = {}
    for file in chosen(given.folder, given.most):
        results[file.stem] = one(file, given.perfect, not given.clean)
        if given.out:
            given.out.write_text(json.dumps(results))
    for key, value in report(results).items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
