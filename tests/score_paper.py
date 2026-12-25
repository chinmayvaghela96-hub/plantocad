"""Score photos and scans against known answers. Run: python -m tests.score_paper [COUNT] [START]

The plans come from tests/plans.py, which draws in another style than the practice drawings the
model learned from, so this shows how it does on paper it has not seen the like of.
"""

import sys
import time
from collections import Counter

import numpy as np
import shapely
from shapely.geometry import LineString

from plan2cad.convert import build_model, read
from plan2cad.model import item_from_dict
from tests.photos import as_file, photo, scan, sheet
from tests.plans import house


def evaluate(truth, result) -> dict:
    out = {"proven": result["scale"]["proven"], "agree": result["scale"]["agree"],
           "of": result["scale"]["of"]}
    if not result["scale"]["mm_per_unit"]:
        return out
    items = [item_from_dict(i) for i in result["items"]]
    walls = [LineString(i.pts) for i in items if i.layer == "A-WALL"]
    x0, y0, x1, y1 = shapely.union_all(walls).bounds
    out["size"] = max(abs(x1 - x0 - truth.size[0]), abs(y1 - y0 - truth.size[1]))
    # Distance of every true wall line to the nearest parallel line that was drawn.
    errors = []
    for layer, _, data in truth.items:
        if layer != "A-WALL":
            continue
        a, b = data[0]
        size = np.hypot(b[0] - a[0], b[1] - a[1])
        if size < 400:
            continue
        flat = abs(a[1] - b[1]) < 1
        middle = LineString([a, b]).interpolate(0.5, normalized=True)
        best = 1e9
        for w in walls:
            (ax, ay), (bx, by) = ((p[0] - x0, p[1] - y0) for p in w.coords)
            if (abs(ay - by) < 1) != flat:
                continue
            lo, hi = sorted((ax, bx) if flat else (ay, by))
            if lo - 60 <= (middle.x if flat else middle.y) <= hi + 60:
                best = min(best, abs((ay - middle.y) if flat else (ax - middle.x)))
        errors.append(best)
    out["walls"] = np.array(errors)
    try:
        model = build_model(items, result["scale"]["mm_per_unit"], 3.0)
        out["doors"], out["windows"] = model.door_count, model.window_count
    except Exception as exc:
        out["model"] = str(exc)[:80]
    return out


def main(count: int, start: int) -> None:
    every, tally = [], Counter()
    for seed in range(start, start + count):
        imperial, kind = seed % 2 == 1, ("photo", "scan")[seed // 2 % 2]
        truth = house(seed, imperial)
        gray, *_ = sheet(truth, 96 if imperial else 100)
        picture = photo(gray, seed) if kind == "photo" else scan(gray, seed)
        begin = time.time()
        try:
            e = evaluate(truth, read(as_file(picture), "x.jpg"))
        except Exception as exc:
            print(seed, kind, "FAILED", repr(exc)[:150], flush=True)
            tally["failed"] += 1
            continue
        took = time.time() - begin
        if "walls" not in e:
            print(seed, kind, f"no scale ({e['of']} sizes) {took:.0f} s", flush=True)
            tally["no scale"] += 1
            continue
        every.append(e["walls"])
        exact = (e.get("doors"), e.get("windows")) == (truth.doors, truth.windows)
        tally["openings exact"] += exact
        tally["size exact"] += e["size"] < 3
        print(f"{seed} {kind}: size off {e['size']:.0f} mm, walls within 3 mm "
              f"{(e['walls'] < 3).mean():.0%}, within 25 mm {(e['walls'] < 25).mean():.0%}, "
              f"doors {e.get('doors')}/{truth.doors}, windows {e.get('windows')}/{truth.windows}, "
              f"sizes {e['agree']}/{e['of']}, {took:.0f} s {e.get('model', '')}", flush=True)
    if every:
        walls = np.concatenate(every)
        print(f"\n{count} sheets: walls within 3 mm {(walls < 3).mean():.1%}, 25 mm "
              f"{(walls < 25).mean():.1%}, {dict(tally)}")


if __name__ == "__main__":
    given = [int(v) for v in sys.argv[1:3]]
    main(*given, *(8, 5000)[len(given):])
