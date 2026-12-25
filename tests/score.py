"""Score conversions against known answers. Run: python tests/score.py"""

import math
import sys
from collections import Counter

sys.path.insert(0, ".")
import shapely  # noqa: E402
from shapely.geometry import MultiLineString  # noqa: E402

from plan2cad.convert import build_model, read  # noqa: E402
from plan2cad.model import item_from_dict  # noqa: E402
from tests import styles  # noqa: E402
from tests.plans import Truth, house, to_pdf  # noqa: E402

START = 1000  # seeds the rules were never tuned on


def lines(kind, data):
    if kind == "poly":
        pts, closed = data
        pts = [*pts, pts[0]] if closed else pts
    else:
        (cx, cy), r, a0, a1 = data
        pts = [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / 180)),
                cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / 180))) for i in range(181)]
    return list(zip(pts, pts[1:]))


def fine(item):
    """Item segments with curves sampled finely enough not to add error of their own."""
    if item.kind == "poly":
        return item.segments()
    a0, sweep = (0, 360) if item.kind == "circle" else (item.a0, (item.a1 - item.a0) % 360)
    n = max(2, round(sweep))
    pts = [(item.c[0] + item.r * math.cos(math.radians(a0 + sweep * i / n)),
            item.c[1] + item.r * math.sin(math.radians(a0 + sweep * i / n)))
           for i in range(n + 1)]
    return list(zip(pts, pts[1:]))


def evaluate(truth: Truth, result: dict, mm_per_pt: float, origin) -> dict:
    """Layer accuracy by drawn length, plus the worst distance between answer and output."""
    scale = result["scale"]["mm_per_unit"]
    items = [item_from_dict(i) for i in result["items"]]
    got = {}
    for layer in {i.layer for i in items}:
        segs = [((a[0] - origin[0], a[1] - origin[1]), (b[0] - origin[0], b[1] - origin[1]))
                for i in items if i.layer == layer and i.kind != "text" for a, b in fine(i)]
        got[layer] = MultiLineString([[(x * scale, y * scale) for x, y in s] for s in segs])
    every = shapely.union_all(list(got.values()))
    right, total, wrong, worst = Counter(), Counter(), Counter(), 0.0
    for layer, kind, data in truth.items:
        if kind == "text":
            continue
        for seg in lines(kind, data):
            line = shapely.LineString(seg)
            total[layer] += line.length
            mid = line.interpolate(0.5, normalized=True)
            for p in (shapely.Point(seg[0]), mid, shapely.Point(seg[1])):
                worst = max(worst, every.distance(p))
            if layer in got and got[layer].distance(mid) < 2:
                right[layer] += line.length
            else:
                wrong[layer] += line.length
    recall = {layer: right[layer] / total[layer] for layer in total}
    precision = {}
    for layer in ("A-WALL", "A-DOOR", "A-GLAZ"):
        if layer in got and got[layer].length:
            mine = MultiLineString([s for la, k, d in truth.items if la == layer and k != "text"
                                    for s in lines(k, d)]).buffer(2)
            precision[layer] = got[layer].intersection(mine).length / got[layer].length
    return {"scale": scale / mm_per_pt, "worst_mm": worst, "recall": recall,
            "precision": precision}


CASES = {
    "layers in PDF": dict(layers={}),
    "pens only": dict(),
    "one pen": dict(one_pen=True),
    "one pen, arcs as chords": dict(one_pen=True, chords=True),
    "resized sheet": dict(resize=0.9347, note="SCALE 1:100"),
    "open wall ends": dict(style=styles.open_ends),
    "open wall ends, one pen": dict(style=styles.open_ends, one_pen=True),
    "three-line windows": dict(style=styles.three_line_windows),
    "three-line windows, one pen": dict(style=styles.three_line_windows, one_pen=True),
    "thick door leaves, one pen": dict(style=styles.thick_leaves, one_pen=True),
    "coarse coordinates": dict(one_pen=True, digits=2),
}


def main(count: int, only: str = "") -> None:
    for imperial in (False, True):
        for name, options in CASES.items():
            if only and only != name:
                continue
            options = dict(options)
            if "layers" in options:
                options["layers"] = {n: n for n in ("A-WALL",)}
            tally = Counter()
            low = {}
            worst = worst_scale = 0.0
            bad = []
            style = options.pop("style", None)
            for seed in range(START, START + count):
                truth = house(seed, imperial)
                truth = style(truth) if style else truth
                pdf, k, origin = to_pdf(truth, 96 if imperial else 100, **options)
                result = read(pdf, "x.pdf")
                if not result["scale"]["proven"]:
                    tally["no scale"] += 1
                    bad.append((seed, "scale"))
                    continue
                e = evaluate(truth, result, k, origin)
                worst = max(worst, e["worst_mm"])
                worst_scale = max(worst_scale, abs(e["scale"] - 1))
                for label, group in (("found", e["recall"]), ("clean", e["precision"])):
                    for layer, value in group.items():
                        key = f"{layer} {label}"
                        low[key] = min(low.get(key, 1), value)
                        tally[key] += value
                items = [item_from_dict(i) for i in result["items"]]
                model = build_model(items, result["scale"]["mm_per_unit"], 3.0)
                exact = (model.door_count, model.window_count) == (truth.doors, truth.windows)
                size = max(abs(model.width_m * 1000 - truth.size[0]),
                           abs(model.length_m * 1000 - truth.size[1]))
                tally["3D exact"] += exact and size < 2
                tally["issues"] += len(result["issues"])
                bad += [(seed, i["message"][:90]) for i in result["issues"][:2]]
                if not exact or size >= 2:
                    bad.append((seed, f"d{model.door_count}/{truth.doors} "
                                f"w{model.window_count}/{truth.windows} {size:.0f}mm"))
            print(f"\n== {'feet' if imperial else 'mm'} / {name}: worst line error {worst:.2f} mm, "
                  f"scale error {worst_scale * 100:.3f}%, 3D exact {tally['3D exact']}/{count}, "
                  f"false alarms {tally['issues']}")
            weak = [f"{key} avg {tally[key] / count:.3f} min {low[key]:.2f}"
                    for key in sorted(low) if low[key] < 0.995]
            print("  " + (", ".join(weak) or "every layer 100%"))
            if bad:
                print("  misses:", bad[:6])


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20, *sys.argv[2:3])
