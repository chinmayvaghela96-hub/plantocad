"""Reader comparisons. Set PLAN_SPEED to record, check or profile for the full corpus."""

import base64
import cProfile
import json
import math
import os
import pstats
import random
import zlib
from pathlib import Path
from time import perf_counter

import numpy as np
import pytest
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize

from plan2cad import cad_export as cad
from plan2cad import classify, convert, safe
from plan2cad.model import DOOR, WALL, WINDOW, DrawingError, Item


def _rooms(walls, gap: float, at: list[Point] | None) -> list[Polygon]:
    if at is not None:
        walls = cad._round_these(walls, gap, at)
    parts = cad._without_slits(walls, gap).geoms
    thick = shapely.union_all([p.buffer(gap / 2, join_style="mitre") for p in parts])
    rooms = []
    for part in cad._polygons(thick):
        for hole in part.interiors:
            ring = Polygon(hole)
            if at is None or any(ring.distance(p) <= gap for p in at):
                square = ring.buffer(gap / 2, join_style="mitre")
                rooms.extend(cad._polygons(square.intersection(ring.buffer(0.75 * gap))))
    return rooms


def test_rooms_keep_every_corner_in_order():
    rng = random.Random(431)
    for _ in range(12):
        flats = []
        for x in [0, 6, 12, 30]:
            t = rng.uniform(0.1, 0.4)
            flat = box(x, 0, x + 5, 4).difference(box(x + t, t, x + 5 - t, 4 - t))
            flat = flat.difference(box(x + 1, -1, x + rng.uniform(1.2, 2.2), 1))
            flats.append(affinity.rotate(flat, rng.uniform(-8, 8)))
        walls = shapely.union_all(flats)
        gap = rng.choice([0.5, 1.0, 1.3])
        for at in [None, [], [Point(2, 2), Point(14, 1), Point(14, 1)]]:
            expected = _rooms(walls, gap, at)
            actual = cad.rooms_within(walls, gap, at)
            assert [p.wkb for p in actual] == [p.wkb for p in expected]


def _junctions(segments: list, runs: list):
    """All cells against all strips. The test runs have no shared faces or columns."""
    strips = [run.footprint for run in runs]
    lines = [LineString(s) for s in segments] + [s.exterior for s in strips]
    solid = safe.union_all(strips, cad._GRID)
    patches = []
    for cell in polygonize(safe.union_all(lines, cad._GRID)):
        if solid.contains(cell.representative_point()):
            continue
        widths = [r.thickness for r, s in zip(runs, strips) if cell.distance(s) <= 0.005]
        if widths:
            a, b, c, *_ = cell.minimum_rotated_rectangle.exterior.coords
            short, long = sorted((math.dist(a, b), math.dist(b, c)))
            if short <= 1.1 * max(widths) + 0.005 and long <= 2.5 * max(widths):
                patches.append(cell)
    joined = safe.union_all([solid, *patches], cad._GRID)
    return cad._tidy(safe.union_all([joined], cad._GRID))


def test_junction_cells_match_a_full_search():
    rng = random.Random(852)
    for _ in range(20):
        t = rng.choice([0.115, 0.2, 0.23, 0.3])
        runs, segments = [], []
        for x in range(0, 24, 6):
            # An L with the square at the elbow missing, or too long to fill.
            step = rng.choice([t, 3 * t])
            runs.append(cad._WallRun((1, 0), 0, t, x + step, x + 4))
            runs.append(cad._WallRun((0, 1), -x - step, -x, t, 4))
            segments.extend([((x, t), (x, 0)), ((x, 0), (x + step, 0))])
        rng.shuffle(segments)
        rng.shuffle(runs)
        assert cad._fill_junctions(segments, runs).wkb == _junctions(segments, runs).wkb


def test_marked_and_repeated_openings_keep_the_first_gap():
    rng = random.Random(324)
    run = cad._WallRun((1, 0), 0, 0.2, 0, 1)
    for _ in range(12):
        xs = list(range(1, 25, 3))
        solid = box(0, 0, 26, 0.2).difference(shapely.union_all(
            [box(x, -1, x + 1, 1) for x in xs]))
        doors = [Item(i, "poly", [(x, 0), (x, 1)], layer=DOOR)
                 for i, x in enumerate(rng.sample(xs, rng.randrange(len(xs) + 1)))]
        gaps = [cad._Gap(run, x - extra, x + 1) for x in xs for extra in (0, 0.1)]
        rng.shuffle(gaps)
        strips = [run.strip(g.start, g.end) for g in gaps]
        # Every gap is flanked by wall ends. Compare all earlier strips and all symbols.
        seen, expected = [], []
        for strip in strips:
            if any(strip.intersection(s).area > strip.area / 2 for s in seen):
                continue
            seen.append(strip)
            if not any(strip.distance(LineString(d.pts)) <= 0.06 for d in doors):
                expected.append([list(p) for p in strip.exterior.coords])
        got = classify._open_gaps(doors, gaps, strips, solid, 1.0)
        assert [issue["at"] for issue in got] == expected


def test_solid_fills_need_the_matching_outline():
    rng = random.Random(92)
    for _ in range(12):
        width = rng.uniform(6, 12)
        depth = rng.uniform(0.1, 0.3)
        shape = box(0, 0, width, depth)
        line = Item(0, "poly", list(shape.exterior.coords), src=WALL)
        fill = Item(1, "poly", line.pts[:-1], closed=True, filled=True, fill="0.4")
        column = Item(2, "poly", list(box(0, 1, 0.4, 1.4).exterior.coords)[:-1],
                      closed=True, filled=True, fill="0.2")
        names = {WALL: WALL, "": None}
        assert classify._filled_walls([line, column], names, None, 1) == set()
        assert classify._filled_walls([line, column, fill], names, None, 1) == {1}
        fill.pts = [(x, y + 2) for x, y in fill.pts]
        assert classify._filled_walls([line, fill], names, None, 1) == set()


def _flats(seed: int) -> list[Item]:
    """Rows of flats in metres. Some drawings split faces or show a tiled floor."""
    rng = random.Random(seed)
    nx, ny, pieces, tiles = {
        54: (10, 5, 8, 0), 55: (10, 10, 4, 0), 56: (15, 8, 1, 80),
        57: (15, 10, 1, 120), 58: (20, 10, 2, 160), 59: (20, 10, 1, 230),
    }.get(seed, (5 + seed % 4, 4 + seed % 2, 1, 0))
    angle = math.radians((0, 0, 17, 90, -31, 0)[seed % 6])
    c, s = math.cos(angle), math.sin(angle)
    w, h = rng.uniform(3.6, 5), rng.uniform(3, 4)
    outer = rng.choice([0.18, 0.2, 0.23, 0.3])
    inner = rng.choice([0.1, 0.115, 0.15])
    items = []

    def put(layer, points, **fields):
        pts = [(x * c - y * s, x * s + y * c) for x, y in points]
        items.append(Item(len(items), "text" if "text" in fields else "poly",
                          pts, src=layer, **fields))

    def wall(x, y, right, top):
        corners = [(x, y), (right, y), (right, top), (x, top)]
        if seed % 12 == 1:
            put("FILL", corners, closed=True, filled=True, fill="0.2")
        for (a, b), (d, e) in zip(corners, corners[1:] + corners[:1]):
            put(WALL, [(a + (d - a) * t / pieces, b + (e - b) * t / pieces)
                       for t in range(pieces + 1)])

    for j in range(ny + 1):
        y = j * h
        thick = outer if j in (0, ny) else inner
        for i in range(nx):
            x = i * w
            left = x + rng.uniform(0.6, 1.4)
            right = left + rng.choice([0.8, 0.95, 1.15])
            wall(x, y, left, y + thick)
            wall(right, y, x + w + (outer if i == nx - 1 else 0), y + thick)
            if j == ny:
                put(WINDOW, [(left, y), (right, y), (right, y + thick),
                             (left, y + thick)], closed=True)
                continue
            if seed % 3:
                put(DOOR, [(left, y), (right, y)])
            put("TEXT", [(x + w / 2, y + h / 2)], text=rng.choice(
                ["BEDROOM", "KITCHEN", "LIVING ROOM"]), h=0.12, w=0.6)
            if seed % 4 == 0 and i % 2 == 0:
                put(WALL, [(x, y), (x + 0.4, y), (x + 0.4, y + 0.45), (x, y + 0.45)],
                    closed=True, filled=True, fill="0.5")
            for n in range(tiles):
                u = x + 0.4 + (w - 0.6) * n / tiles
                put("HATCH", [(u, y + 0.4), (u, y + h - 0.1)])
        if j < ny:
            for i in range(nx + 1):
                x = i * w
                top = y + h
                if i == 0 and seed % 9 == 5:
                    put("GRID", [(x, y), (x, top)])
                else:
                    wall(x, y + thick, x + (outer if i in (0, nx) else inner), top)
    return items


def _encode(value):
    if isinstance(value, shapely.Geometry):
        return value.wkb_hex
    if isinstance(value, np.generic):
        return value.item()
    return vars(value)


if (mode := os.environ.get("PLAN_SPEED")) in {"record", "check", "profile"}:
    examples = sorted(p for p in Path("plan2cad/static/examples").iterdir()
                      if p.is_file() and p.suffix.lower() != ".key")

    seeds = [0, 1, 5, 54, 56, 57, 59] if mode == "profile" else range(60)

    @pytest.mark.parametrize("case", [*seeds, *examples], ids=str)
    def test_corpus(case, pytestconfig, monkeypatch):
        snapshots = []

        def capture(fn):
            def call(*args, **kwargs):
                result = fn(*args, **kwargs)
                snapshots.append((fn.__name__, result))
                return result

            return call

        for module, name in [(classify, "_solid"), (cad, "_find_gaps"), (cad, "rooms_within")]:
            monkeypatch.setattr(module, name, capture(getattr(module, name)))
        if isinstance(case, int):
            items = _flats(case)
            lines = sum(len(i.segments()) for i in items)
            key = f"flat-{case:02}"
        else:
            data = case.read_bytes()
            key, lines = case.name, 0
        profile = cProfile.Profile()
        if mode == "profile":
            profile.enable()
        start = perf_counter()
        if isinstance(case, int):
            result = classify.classify(items, 1000, set()), items
        else:
            try:
                result = convert._read(data, case.suffix[1:], 1)
            except DrawingError as exc:
                result = str(exc)
        elapsed = perf_counter() - start
        if mode == "profile":
            profile.disable()
        solids = [r[1] for name, r in snapshots if name == "_solid" and r[1] is not None]
        rooms = cad.rooms_within(solids[-1], 1.2) if solids else []
        blob = json.dumps((result, snapshots), default=_encode, allow_nan=False).encode()
        cache = pytestconfig.cache
        path = "speed/" + key
        if mode == "record":
            cache.set(path, base64.b64encode(zlib.compress(blob, 1)).decode())
        else:
            saved = cache.get(path, None)
            if saved is None:
                pytest.fail(f"Record {key} with PLAN_SPEED=record on the original code first.")
            old = zlib.decompress(base64.b64decode(saved))
            if old != blob:
                pytest.fail(f"{key} changed, {len(old)} vs {len(blob)} bytes")
        print(f"BENCH {key} {lines} {len(rooms)} {elapsed:.6f} "
              f"{result if isinstance(result, str) else ''}", flush=True)
        if mode == "profile":
            stats = pstats.Stats(profile).strip_dirs().sort_stats("cumulative")
            stats.print_stats("classify.py|cad_export.py|constructive.py|set_operations.py", 18)
