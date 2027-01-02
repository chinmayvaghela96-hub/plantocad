"""Real home layouts from ResPlan, as one small zip that train.py can read plan by plan.

    python -m training.fetch_resplan ResPlan.zip

ResPlan (The ResPlan Authors, 2025, https://github.com/m-agour/ResPlan) holds 17,000 homes
as walls, doors, windows and rooms. Its data is CC BY 4.0: it may be used commercially with credit.
The file is a pickle from the internet, so nothing but shapes and numbers is let in.
"""

import json
import pickle
import sys
import zipfile
from pathlib import Path

import numpy as np
import shapely
from shapely.affinity import scale, translate
from shapely.geometry import Polygon

ZIP = Path(__file__).parent / "real" / "resplan.zip"
ROOMS = {"living": "LIVING", "kitchen": "KITCHEN", "bedroom": "BED ROOM", "bathroom": "TOILET",
         "storage": "STORE", "stair": "STAIRCASE"}
SAFE = {("shapely.io", "from_wkb"), ("numpy", "dtype"), ("numpy", "ndarray"),
        ("numpy._core.multiarray", "scalar"), ("numpy.core.multiarray", "scalar"),
        ("numpy._core.multiarray", "_reconstruct"), ("numpy.core.multiarray", "_reconstruct")}


class _Safe(pickle.Unpickler):
    def find_class(self, module, name):
        if (module, name) not in SAFE:
            raise pickle.UnpicklingError(f"{module}.{name} has no place in a file of shapes")
        return super().find_class(module, name)


def parts(shape) -> list[Polygon]:
    return [] if shape is None else [
        p for p in shapely.get_parts(shape) if isinstance(p, Polygon) and p.area > 0]


def in_mm(plan: dict) -> dict | None:
    """Walls, openings and rooms in mm from zero, or None when something is odd."""
    rooms = [(name, p) for key, name in ROOMS.items() for p in parts(plan.get(key))]
    doors, windows = parts(plan.get("door")), parts(plan.get("window"))
    front = parts(plan.get("front_door"))
    area = sum(p.area for _, p in rooms)
    if len(rooms) < 3 or not doors or not area:
        return None
    def long(p):
        c = np.array(p.minimum_rotated_rectangle.exterior.coords)
        return float(np.hypot(*np.diff(c, axis=0).T).max())
    door = float(np.median([long(p) for p in doors]))
    net = float(plan.get("net_area") or 0)
    k = 1000 * (net / area) ** 0.5
    if not 650 <= door * k <= 1150:  # the doors tell the size better than a wrong area
        k = 850 / door
    walls = shapely.make_valid(shapely.union_all(parts(plan["wall"])))
    x0, y0, *_ = walls.bounds
    def mm(shape, smooth=12):
        return shapely.simplify(scale(translate(shape, -x0, -y0), k, k, origin=(0, 0)), smooth)
    walls = mm(walls)
    _, _, w, h = walls.bounds
    if not 4000 < max(w, h) < 40000:
        return None
    out = {"walls": walls.wkt, "rooms": [[n, mm(p).wkt] for n, p in rooms],
           "balconies": [mm(p).wkt for p in parts(plan.get("balcony"))], "openings": []}
    for kind, group in (("door", doors + front), ("window", windows)):
        for p in group:
            frame = mm(p, 1).minimum_rotated_rectangle
            if not isinstance(frame, Polygon):
                continue
            c = np.array(frame.exterior.coords)[:4]
            a, b = c[1] - c[0], c[2] - c[1]
            if np.hypot(*a) < np.hypot(*b):
                a, b = b, a
            wide, thick = float(np.hypot(*a)), float(np.hypot(*b))
            if p.area < 0.9 * p.minimum_rotated_rectangle.area or wide < 1.5 * thick:
                continue
            out["openings"].append([kind, [round(float(v), 1) for v in c.mean(0)],
                                    [round(float(v), 5) for v in a / wide], round(wide, 1),
                                    round(thick, 1)])
    return out


def main(source: str) -> None:
    with zipfile.ZipFile(source) as archive:
        name = next(n for n in archive.namelist() if n.endswith("ResPlan.pkl"))
        with archive.open(name) as file:
            plans = _Safe(file).load()
    ZIP.parent.mkdir(exist_ok=True)
    kept = 0
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as out:
        for n, plan in enumerate(plans):
            try:
                made = in_mm(plan)
            except (shapely.errors.GEOSException, ValueError, KeyError):
                made = None
            if made:
                out.writestr(f"{n}.json", json.dumps(made))
                kept += 1
    print(kept, "of", len(plans), "homes,", ZIP.stat().st_size // 1_000_000, "MB")


if __name__ == "__main__":
    main(sys.argv[1])
