import random
import zlib

import cv2
import numpy as np
import pytest
import shapely
from shapely.affinity import affine_transform, rotate, scale

from plan2cad.convert import build_dxf, build_model, read
from plan2cad.model import DrawingError, item_from_dict
from plan2cad.paper import sheet as sheets
from plan2cad.paper import words
from plan2cad.paper.clean import flatten
from plan2cad.paper.read import MODEL, parts_of
from plan2cad.paper.trace import Band, Hole, _apart, only_plans, outline, trace
from tests.photos import as_file, photo, scan, sheet
from tests.plans import house
from tests.score_paper import evaluate
from training.plans import make, render

needs_model = pytest.mark.skipif(not MODEL.exists(), reason="the model is not trained yet")


@pytest.mark.parametrize("text, expected", [
    ("12'-6\"", 3810), ("12'-6 1/2\"", 3822.7), ("10'0\"", 3048), ("9'", 2743.2),
    ("3250", 3250), ("3.25", 3250), ("3.25m", 3250), ("3250 mm", 3250), ("32S0", 3250),
    ("1O'-0\"", 3048),
])
def test_sizes_are_understood(text, expected):
    assert words.sizes(words.tidy_text(text))[0][1] == pytest.approx(expected)


def test_lost_marks_leave_more_than_one_reading():
    assert 3810 in [round(mm) for _, mm in words.sizes('126"')]
    assert 5910 in [round(mm) for _, mm in words.sizes("591")]


@pytest.mark.parametrize("text", ["KITCHEN", "", "M.BED", "x", "1", "W.C."])
def test_words_are_not_sizes(text):
    assert words.sizes(text) == []


@pytest.mark.parametrize("seed", range(4))
def test_sheet_is_found_and_levelled(seed):
    gray, *_ = sheet(house(seed), dpi=120)
    flat, found = sheets.flat_sheet(photo(gray, seed, size=(1800, 2400)))
    assert found
    ratio = gray.shape[1] / gray.shape[0]
    assert flat.shape[1] / flat.shape[0] == pytest.approx(ratio, rel=0.01)
    level = sheets.warp(flat, sheets.level_matrix(flatten(flat)))
    lines = sheets.strokes(flatten(level), 0.05 * max(level.shape))
    d = lines[:, 2:] - lines[:, :2]
    off = (np.degrees(np.arctan2(d[:, 1], d[:, 0])) + 45) % 90 - 45
    assert np.median(np.abs(off)) < 0.1


def test_a_scan_is_not_cut():
    gray, *_ = sheet(house(3), dpi=100)
    flat, found = sheets.flat_sheet(scan(gray, 3))
    assert not found and flat.shape == gray.shape


@pytest.mark.parametrize("seed", range(9000, 9006))
def test_walls_and_openings_are_traced(seed):
    """With perfect answers from the model the tracer has to give the plan back."""
    rnd = random.Random(seed)
    plan = make(rnd)
    mm, margin = 12.0, 900
    _, answer = render(plan, rnd, mm, margin)
    parts = np.stack([cv2.GaussianBlur(((answer >> n) & 1).astype(np.float32), (0, 0), 0.8)
                      for n in range(4)])
    bands, slants = trace(parts)
    x0, y0, _, _ = plan.walls.bounds
    shape = affine_transform(outline(bands, slants), [mm, 0, 0, mm, x0 - margin, y0 - margin])
    holes = [o for o in plan.openings if o.kind != "gap"]
    whole = shapely.union_all([plan.walls, *[o.box() for o in holes]])
    assert shape.intersection(whole).area / shape.union(whole).area > 0.85
    assert abs(sum(len(b.holes) for b in bands) - len(holes)) <= 1


def test_wrong_files_are_explained():
    with pytest.raises(DrawingError, match="HEIC"):
        read(b"x", "plan.heic")
    with pytest.raises(DrawingError, match="could not be opened"):
        read(b"not a picture", "plan.jpg")
    with pytest.raises(DrawingError, match="too small"):
        read(as_file(np.full((90, 90), 255, np.uint8), ".png"), "plan.png")


@needs_model
def test_blank_paper_is_refused():
    with pytest.raises(DrawingError, match="No walls"):
        read(as_file(np.full((1200, 1700), 235, np.uint8)), "blank.jpg")


@needs_model
@pytest.mark.parametrize("seed, imperial, taken", [(5000, False, "photo"), (5003, True, "scan")])
def test_paper_becomes_measured_cad(seed, imperial, taken):
    truth = house(seed, imperial)
    gray, *_ = sheet(truth, 96 if imperial else 100)
    picture = photo(gray, seed) if taken == "photo" else scan(gray, seed)
    result = read(as_file(picture), "plan.jpg")
    assert result["type"] == "picture" and result["picture"]["data"].startswith("data:image")
    score = evaluate(truth, result)
    assert score["proven"] and score["size"] < 10
    assert (score["walls"] < 25).mean() > 0.9
    items = [item_from_dict(i) for i in result["items"]]
    assert b"A-WALL" in build_dxf(items, 1.0)
    assert build_model(items, 1.0, 3.0).door_count >= truth.doors - 1


def test_png_with_a_damaged_note_opens():
    gray = np.full((400, 500), 200, np.uint8)
    data = cv2.imencode(".png", gray)[1].tobytes()
    bad = b"\x00\x00\x00\x04iCCPabcd\x00\x00\x00\x00"  # wrong checksum
    assert sheets.open_picture(data[:33] + bad + data[33:]).shape == (400, 500)


def test_lost_feet_marks_are_understood_only_on_a_feet_sheet():
    assert words.uses_feet(["16'-0\" x 12'-6\"", "9'-3\""]) and not words.uses_feet(["160", "3200"])
    assert 4877 in [round(mm) for _, mm in words.sizes("160", True)]
    assert 4877 not in [round(mm) for _, mm in words.sizes("160")]


def _house_bands(x: float, y: float) -> list[Band]:
    level = [Band(True, y + at, 6, x, x + 200) for at in (0, 100, 200)]
    upright = [Band(False, x + at, 6, y, y + 200) for at in (0, 100, 200)]
    return level + upright


def test_the_corner_of_the_paper_is_not_a_second_plan():
    plan = _house_bands(300, 300)
    corner = [Band(True, 0, 6, 0, 60), Band(False, 0, 6, 0, 150),
              Band(False, 60, 6, 0, 90), Band(True, 40, 6, 60, 100)]
    assert only_plans(plan + corner, [])[0] == plan
    assert only_plans(plan + _house_bands(900, 300), [])[0] == plan + _house_bands(900, 300)


def _stilts(posts) -> np.ndarray:
    """Perfect answers for a house of 400 x 300 pixels with columns beside it."""
    wall = np.zeros((700, 1000), np.float32)
    cv2.rectangle(wall, (100, 100), (500, 400), 1, 12)
    cv2.line(wall, (300, 100), (300, 400), 1, 12)
    cv2.line(wall, (100, 250), (500, 250), 1, 12)
    for x, y, w, h in posts:
        wall[y:y + h, x:x + w] = 1
    return np.stack([wall, *np.zeros((3, 700, 1000), np.float32)])


def test_free_columns_of_an_open_ground_floor_are_kept():
    posts = [(560, 120, 30, 30), (560, 240, 30, 60), (560, 380, 30, 30), (200, 480, 60, 30)]
    shape = outline(*only_plans(*trace(_stilts(posts))))
    for x, y, w, h in posts:
        true = shapely.box(x, 700 - y - h, x + w, 700 - y)
        part = [g for g in shape.geoms if g.intersects(true)]
        assert len(part) == 1
        assert part[0].intersection(true).area / part[0].union(true).area > 0.85


def test_one_block_beside_the_plan_is_no_column():
    alone = outline(*only_plans(*trace(_stilts([]))))
    for other in ([(620, 120, 60, 30)], [(560, 120, 300, 20), (560, 200, 300, 20),
                                         (560, 280, 300, 20)]):  # a mark, then lines of a table
        assert outline(*only_plans(*trace(_stilts(other)))).area == pytest.approx(alone.area)


@needs_model
def test_a_plan_reads_the_same_whichever_way_it_lies():
    gray, *_ = sheet(house(5), dpi=75)
    gray = gray[:gray.shape[0] // 32 * 32, :gray.shape[1] // 32 * 32]
    level, turned = parts_of(gray), parts_of(np.ascontiguousarray(np.rot90(gray)))
    assert np.abs(np.rot90(turned, -1, (1, 2)) - level).mean() < 0.01


def _pdf_with_picture(gray: np.ndarray, lines: int) -> bytes:
    """A page with a picture on it, and ``lines`` real lines as frame and title block."""
    high, wide = gray.shape
    page = (wide * 72 / 200, high * 72 / 200)
    data = zlib.compress(gray.tobytes())
    drawn = "\n".join(f"{page[0] - 90} {10 + 2 * n} m {page[0] - 10} {10 + 2 * n} l S"
                      for n in range(lines))
    body = f"q {page[0]} 0 0 {page[1]} 0 0 cm /P Do Q\n{drawn}\n".encode()
    parts = [
        b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 {page[0]} {page[1]}]/Contents 4 0 R"
        "/Resources<</XObject<</P 5 0 R>>>>>>".encode(),
        b"<</Length %d>>stream\n%b\nendstream" % (len(body), body),
        b"<</Type/XObject/Subtype/Image/Width %d/Height %d/ColorSpace/DeviceGray"
        b"/BitsPerComponent 8/Filter/FlateDecode/Length %d>>stream\n%b\nendstream"
        % (wide, high, len(data), data),
    ]
    out, at = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%b\nendobj\n" % (number, part)
    table = b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % a for a in at)
    return out + table + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(out)


@needs_model
def test_a_plan_pasted_as_a_picture_is_read():
    truth = house(5003, True)
    gray, *_ = sheet(truth, 96)
    result = read(_pdf_with_picture(gray, 60), "sheet.pdf")
    assert result["type"] == "scan" and result["scale"]["proven"]
    assert evaluate(truth, result)["size"] < 3


@needs_model
def test_a_picture_that_is_no_plan_says_so():
    rng = np.random.default_rng(4)
    room = np.full((900, 1200), 200, np.uint8)
    for _ in range(9):
        x, y = rng.integers(50, 900), rng.integers(50, 600)
        room[y:y + rng.integers(40, 250), x:x + rng.integers(40, 280)] = rng.integers(20, 150)
    try:
        result = read(as_file(room), "room.jpg")
    except DrawingError:
        return
    assert "may not be a floor plan" in result["warnings"][0]


def test_openings_read_twice_in_one_place_stay_whole():
    small_inside = _apart([Hole("door", 10, 50), Hole("window", 20, 25)])
    assert [(h.kind, h.lo, h.hi) for h in small_inside] == [("door", 10, 50)]
    overlapping = _apart([Hole("window", 40, 80), Hole("door", 10, 50)])
    assert [(h.lo, h.hi) for h in overlapping] == [(10, 45), (45, 80)]


def test_no_wall_ends_at_one_that_was_left_out():
    plan = _house_bands(300, 300)
    stray = Band(True, 350, 6, 900, 900.2)
    plan[0].ends = [plan[3], stray]
    kept = only_plans([*plan, stray], [])[0]
    assert len(kept) == 6 and kept[0].ends == [plan[3], None]


@needs_model
def test_faint_pencil_is_read_like_ink():
    truth = house(5)
    gray, _, _ = sheet(truth)
    rng = np.random.default_rng(1)
    grain = cv2.GaussianBlur(rng.normal(0, 1, gray.shape).astype(np.float32), (0, 0), 0.8)
    ink = (255 - gray.astype(np.float32)) * 0.14 * (1 + 0.45 * grain / grain.std()).clip(0, 1.6)
    faint = ((255 - ink) * 0.9 + rng.normal(0, 3, gray.shape)).clip(0, 255).astype(np.uint8)
    dark, pale = (parts_of(cv2.resize(g, None, fx=0.6, fy=0.6, interpolation=cv2.INTER_AREA))
                  for g in (gray, faint))
    walls = dark[0] > 0.5
    assert (walls & (pale[0] > 0.5)).sum() > 0.75 * walls.sum()


def _turned(angle: float) -> np.ndarray:
    """Four rooms with a door and a window, turned on the sheet, as the net would mark them."""
    parts = np.zeros((4, 900, 900), np.float32)
    for x0, y0, x1, y1 in ((200, 250, 700, 262), (200, 638, 700, 650), (200, 250, 212, 650),
                           (688, 250, 700, 650), (440, 250, 452, 650), (200, 440, 700, 452)):
        parts[0, y0:y1, x0:x1] = 1
    for part, x0, x1 in ((1, 300, 360), (2, 540, 620)):
        parts[0, 250:262, x0:x1], parts[part, 250:262, x0:x1] = 0, 1
    turn = cv2.getRotationMatrix2D((450, 450), angle, 1)
    return np.stack([cv2.warpAffine(p, turn, (900, 900)) for p in parts])


@pytest.mark.parametrize("angle", [30, 45, -12])
def test_a_building_may_stand_at_an_angle_on_its_sheet(angle):
    bands, slants = trace(_turned(angle))
    assert not bands and len(slants) >= 6
    long = sorted(s.long for s in slants)
    assert abs(long[-1] - 500) < 15
    holes = sorted((h.kind == "window", round(h.hi - h.lo)) for s in slants for h in s.holes)
    assert [w for w, _ in holes] == [False, True]
    assert abs(holes[0][1] - 60) <= 3 and abs(holes[1][1] - 80) <= 3
    walls = shapely.union_all([s.rect() for s in slants])
    want = shapely.union_all([shapely.box(200, 250, 700, 262), shapely.box(688, 250, 700, 650)])
    # Rows run down in the picture and up in the answer.
    want = scale(rotate(want, -angle, origin=(450, 450)), 1, -1, origin=(450, 450))
    assert walls.intersection(want).area > 0.85 * want.area
