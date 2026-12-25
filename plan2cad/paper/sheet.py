"""Find the sheet in a photo and lay it flat and level."""

import io
import itertools
import math

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from ..model import DrawingError

MAX_PIXELS = 150_000_000
LONGEST = 5200  # pixels worth keeping; phone cameras go up to about 9000


def open_picture(content: bytes) -> np.ndarray:
    """Gray picture, the right way up according to the camera."""
    try:
        try:
            picture = Image.open(io.BytesIO(content),
                                 formats=["JPEG", "PNG", "TIFF", "BMP", "WEBP"])
        except UnidentifiedImageError:
            picture = _damaged_png(content)
        if picture.width * picture.height > MAX_PIXELS:
            raise DrawingError("This picture is too large. Save it at a lower resolution.")
        picture.draft("L", (LONGEST, LONGEST))
        picture = ImageOps.exif_transpose(picture)
        if picture.mode in ("RGBA", "LA", "PA", "P"):
            picture = picture.convert("RGBA")
            white = Image.new("RGBA", picture.size, "white")
            picture = Image.alpha_composite(white, picture)
        elif picture.mode.startswith(("I", "F")):
            wide = np.asarray(picture, np.float32)
            top = max(float(wide.max()), 1.0)
            picture = Image.fromarray((wide / top * 255).astype(np.uint8))
        gray = np.asarray(picture.convert("L"))
    except DrawingError:
        raise
    except Exception as exc:
        raise DrawingError("This picture could not be opened. Save it as JPG or PNG.") from exc
    if min(gray.shape) < 300:
        raise DrawingError("This picture is too small to read. Use one at least 1500 pixels wide.")
    return shrink(gray, LONGEST)


def _damaged_png(content: bytes) -> Image.Image:
    """A PNG whose colour profile or notes are damaged, while the picture itself is fine."""
    if content[:8] != b"\x89PNG\r\n\x1a\n" or len(content) < 33:
        raise ValueError("not a PNG")
    if int.from_bytes(content[16:20], "big") * int.from_bytes(content[20:24], "big") > MAX_PIXELS:
        raise DrawingError("This picture is too large. Save it at a lower resolution.")
    found = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_UNCHANGED)
    if found is None or found.dtype != np.uint8:
        raise ValueError("no picture")
    if found.ndim == 2:
        return Image.fromarray(found)
    way = cv2.COLOR_BGRA2RGBA if found.shape[2] == 4 else cv2.COLOR_BGR2RGB
    return Image.fromarray(cv2.cvtColor(found, way))


def shrink(gray: np.ndarray, longest: int) -> np.ndarray:
    k = longest / max(gray.shape)
    if k >= 1:
        return gray
    return cv2.resize(gray, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)


# --------------------------------------------------------------------------- #
# The four corners of the paper
# --------------------------------------------------------------------------- #


def find_corners(gray: np.ndarray) -> np.ndarray | None:
    """Corners of the paper (top left first, clockwise), or None if it fills the picture."""
    k = 900 / max(gray.shape)
    small = cv2.resize(gray, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    h, w = small.shape
    # Take the drawing off the paper, so that only paper and table are left.
    plain = cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    plain = cv2.GaussianBlur(plain, (5, 5), 0)
    level, _ = cv2.threshold(plain, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    best = None
    for cut in (level, level * 0.85, level * 1.1, *np.percentile(plain, (25, 40, 55))):
        mask = (plain > cut).astype(np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
        shapes, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        for shape in shapes:
            area = cv2.contourArea(shape)
            if area < 0.15 * h * w:
                continue
            quad = _four_sides(cv2.convexHull(shape), shape)
            if quad is None:
                continue
            fit = area / max(cv2.contourArea(quad.astype(np.float32)), 1)
            edge, sides = _edge_contrast(plain, quad)
            if not 0.9 < fit < 1.06 or edge < 0.1:
                continue
            # A shadow across the paper also has an edge, so the larger outline is the paper,
            # as long as something darker really lies beyond every side.
            value = fit * min(edge, 0.25) * area * 0.6 ** (4 - sides)
            if best is None or value > best[0]:
                best = (value, quad)
    for quad in _from_edges(plain):
        area = cv2.contourArea(quad.astype(np.float32))
        edge, sides = _edge_contrast(plain, quad)
        value = min(edge, 0.25) * area * 0.6 ** (4 - sides)
        if edge >= 0.1 and (best is None or value > 1.03 * best[0]):
            best = (value, quad)
    if best is None:
        return None
    quad = best[1]
    inset = min(quad[:, 0].min(), quad[:, 1].min(), w - quad[:, 0].max(), h - quad[:, 1].max())
    if cv2.contourArea(quad.astype(np.float32)) > 0.985 * h * w and inset > -3:
        return None
    return quad / k


def _from_edges(plain: np.ndarray) -> list[np.ndarray]:
    """Outlines made of the strongest long edges, for paper that is partly in shadow."""
    h, w = plain.shape
    light = (np.log(plain.astype(np.float32) + 8) * 45).clip(0, 255).astype(np.uint8)
    edges = cv2.Canny(light, 8, 24, L2gradient=True)
    found = cv2.HoughLinesP(edges, 1, np.pi / 360, 60, minLineLength=0.2 * min(h, w),
                            maxLineGap=25)
    if found is None:
        return []
    groups: dict[bool, list] = {True: [], False: []}
    for x0, y0, x1, y1 in sorted(found.reshape(-1, 4).astype(float).tolist(),
                                 key=lambda s: -math.dist(s[:2], s[2:])):
        level = abs(x1 - x0) > abs(y1 - y0)
        # Where the edge crosses the middle and how it leans tell two edges apart.
        a, b = ((y0, y1), (x0, x1)) if level else ((x0, x1), (y0, y1))
        lean = (a[1] - a[0]) / (b[1] - b[0])
        at = a[0] + lean * ((w if level else h) / 2 - b[0])
        same = [g for g in groups[level] if abs(g[0] - at) < 6 and abs(g[1] - lean) < 0.04]
        if not same and len(groups[level]) < 9:
            groups[level].append((at, lean))
    out = []
    for top, bottom in itertools.combinations(sorted(groups[True]), 2):
        for left, right in itertools.combinations(sorted(groups[False]), 2):
            if bottom[0] - top[0] < 0.35 * h or right[0] - left[0] < 0.35 * w:
                continue
            quad = []
            for row, col in ((top, left), (top, right), (bottom, right), (bottom, left)):
                # y = row.at + row.lean (x - w/2),  x = col.at + col.lean (y - h/2)
                y = (row[0] + row[1] * (col[0] - col[1] * h / 2 - w / 2)) / (1 - row[1] * col[1])
                quad.append((col[0] + col[1] * (y - h / 2), y))
            quad = np.array(quad)
            if (quad.min() < -0.05 * max(h, w) or quad[:, 0].max() > 1.05 * w
                    or quad[:, 1].max() > 1.05 * h):
                continue
            out.append(quad)
    return out


def _four_sides(hull: np.ndarray, shape: np.ndarray) -> np.ndarray | None:
    for step in (0.02, 0.03, 0.045, 0.06):
        rough = cv2.approxPolyDP(hull, step * cv2.arcLength(hull, True), True)
        if len(rough) == 4:
            break
    else:
        return None
    rough = rough[:, 0].astype(float)
    points = shape[:, 0].astype(float)
    sides = []
    for a, b in zip(rough, np.roll(rough, -1, 0)):
        d = b - a
        size = float(np.hypot(*d))
        if size < 40:
            return None
        d /= size
        t = (points - a) @ d
        off = (points - a) @ (-d[1], d[0])
        close = points[(t > 0.08 * size) & (t < 0.92 * size) & (np.abs(off) < 0.03 * size + 3)]
        if len(close) < 20:
            return None
        vx, vy, x, y = cv2.fitLine(close.astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        sides.append((vy, -vx, vy * x - vx * y))
    corners = []
    for one, two in zip(np.roll(sides, 1, 0), sides):
        matrix = np.array([one[:2], two[:2]])
        if abs(np.linalg.det(matrix)) < 0.3:
            return None
        corners.append(np.linalg.solve(matrix, [one[2], two[2]]))
    quad = np.array(corners)
    d, e = np.roll(quad, -1, 0) - quad, np.roll(quad, -2, 0) - np.roll(quad, -1, 0)
    turn = d[:, 0] * e[:, 1] - d[:, 1] * e[:, 0]
    if not (np.all(turn > 0) or np.all(turn < 0)):
        return None
    if turn[0] < 0:
        quad = quad[::-1]
    return np.roll(quad, -int(np.argmin(quad.sum(1))), 0)


def _edge_contrast(plain: np.ndarray, quad: np.ndarray) -> tuple[float, int]:
    """How much darker it gets beyond the weakest side, and how many sides could be seen."""
    h, w = plain.shape
    middle = quad.mean(0)
    found = []
    for a, b in zip(quad, np.roll(quad, -1, 0)):
        d = (b - a) / max(np.hypot(*(b - a)), 1)
        n = np.array([-d[1], d[0]])
        if (middle - a) @ n < 0:
            n = -n
        t = np.linspace(0.1, 0.9, 40)[:, None]
        on = a + (b - a) * t
        pair = []
        for p in (on + 9 * n, on - 9 * n):
            good = (p[:, 0] >= 0) & (p[:, 0] < w) & (p[:, 1] >= 0) & (p[:, 1] < h)
            pair.append((p.astype(int), good))
        good = pair[0][1] & pair[1][1]
        if good.sum() < 10:  # the sheet runs out of the picture here
            continue
        inside, outside = (plain[p[good][:, 1], p[good][:, 0]].astype(float) for p, _ in pair)
        drop = 1 - outside / np.maximum(inside, 1)
        found.append(min(float(np.median(drop)), 2 * float(np.percentile(drop, 15))))
    return (min(found) if len(found) >= 2 else 0.0), len(found)


def paper_shape(quad: np.ndarray, size: tuple[int, int]) -> float:
    """Width divided by height of the real sheet, from how perspective bent it."""
    tl, tr, br, bl = quad
    width = (np.hypot(*(tr - tl)) + np.hypot(*(br - bl))) / 2
    height = (np.hypot(*(bl - tl)) + np.hypot(*(br - tr))) / 2
    ratio = float(width / height)
    # Zhang and He, "Whiteboard scanning and image enhancement".
    c = np.array([size[1] / 2, size[0] / 2])
    m1, m2, m3, m4 = (np.append(p - c, 1.0) for p in (tl, tr, bl, br))
    k2 = np.dot(np.cross(m1, m4), m3) / np.dot(np.cross(m2, m4), m3)
    k3 = np.dot(np.cross(m1, m4), m2) / np.dot(np.cross(m3, m4), m2)
    n2, n3 = k2 * m2 - m1, k3 * m3 - m1
    lens = None
    if abs(n2[2]) > 0.02 and abs(n3[2]) > 0.02:
        square = -(n2[0] * n3[0] + n2[1] * n3[1]) / (n2[2] * n3[2])
        if square > 0:
            lens = math.sqrt(square)
    # Phone lenses lie in a narrow range; outside it the estimate is noise.
    longest = max(size)
    if lens is None or not 0.6 * longest < lens < 1.5 * longest:
        lens = 0.8 * longest
    a = np.array([n2[0] / lens, n2[1] / lens, n2[2]])
    b = np.array([n3[0] / lens, n3[1] / lens, n3[2]])
    if np.linalg.norm(b) > 0:
        guess = float(np.linalg.norm(a) / np.linalg.norm(b))
        if 0.75 < guess / ratio < 1.33:
            ratio = guess
    for known in (math.sqrt(2), 1.5, 4 / 3, 11 / 8.5):  # A sheets, US architectural, letter
        for standard in (known, 1 / known):
            if abs(ratio / standard - 1) < (0.05 if known == math.sqrt(2) else 0.015):
                return standard
    return ratio


def flat_sheet(gray: np.ndarray) -> tuple[np.ndarray, bool]:
    """The sheet cut out and seen from straight above; False if no edges were found."""
    quad = find_corners(gray)
    if quad is None:
        return gray, False
    ratio = paper_shape(quad, gray.shape)
    sides = np.hypot(*(np.roll(quad, -1, 0) - quad).T)
    width = max(sides[0], sides[2])
    height = max(sides[1], sides[3])
    if width / height > ratio:
        height = width / ratio
    else:
        width = height * ratio
    k = min(1.0, LONGEST / max(width, height))
    width, height = width * k, height * k
    goal = np.array([[0, 0], [width, 0], [width, height], [0, height]], np.float32)
    matrix = cv2.getPerspectiveTransform(quad.astype(np.float32), goal)
    return cv2.warpPerspective(gray, matrix, (round(width), round(height)),
                               flags=cv2.INTER_AREA if k < 0.7 else cv2.INTER_CUBIC,
                               borderMode=cv2.BORDER_REPLICATE), True


# --------------------------------------------------------------------------- #
# Level by the drawing itself
# --------------------------------------------------------------------------- #


def strokes(ink: np.ndarray, shortest: float) -> np.ndarray:
    """Straight strokes as rows of x0, y0, x1, y1."""
    found = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD).detect(ink)[0]
    if found is None:
        return np.zeros((0, 4))
    found = found.reshape(-1, 4).astype(float)
    return found[np.hypot(found[:, 2] - found[:, 0], found[:, 3] - found[:, 1]) > shortest]


def level_matrix(ink: np.ndarray) -> np.ndarray:
    """The 3 x 3 matrix that makes the walls run exactly level and upright.

    Every long stroke of a plan is nearly always one or the other, so the strokes show
    both the turn of the sheet and any perspective that is left.
    """
    h, w = ink.shape
    k = min(1.0, 1800 / max(h, w))
    small = cv2.resize(ink, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else ink
    lines = strokes(small, 0.025 * max(small.shape)) / k
    if len(lines) < 6:
        return np.eye(3)
    d = lines[:, 2:] - lines[:, :2]
    size = np.hypot(*d.T)
    angle = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 90
    # The commonest direction first, then the fine fit around it.
    bins = np.bincount((angle * 4).astype(int) % 360, weights=size, minlength=360)
    bins = bins + np.roll(bins, 1) + np.roll(bins, -1)
    turn = (int(np.argmax(bins)) + 0.5) / 4
    turn = turn - 90 if turn > 45 else turn
    a = math.radians(-turn)
    middle = np.array([w / 2, h / 2])
    unit = max(h, w) / 2
    spin = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    p = ((lines[:, :2] - middle) @ spin.T) / unit
    q = ((lines[:, 2:] - middle) @ spin.T) / unit
    off = np.degrees(np.arctan2(*(q - p).T[::-1]))
    flat = np.abs((off + 90) % 180 - 90) < 6
    upright = np.abs((off % 180) - 90) < 6
    if flat.sum() < 3 or upright.sum() < 3:
        return _around(middle, unit, spin, np.zeros(4))
    use = flat | upright
    p, q, flat, weight = p[use], q[use], flat[use], size[use] / size[use].max()

    def errors(v):
        a, b = _bend(p, v), _bend(q, v)
        d = b - a
        return np.where(flat, d[:, 1], d[:, 0]) / np.hypot(*d.T)

    v = np.zeros(4)
    for _ in range(25):
        e = errors(v)
        spread = max(1.5 * float(np.median(np.abs(e))), 5e-4)
        trust = weight / (1 + (e / spread) ** 2)
        slope = np.stack([(errors(v + s) - e) / 1e-5 for s in np.eye(4) * 1e-5], 1)
        # Perspective needs evidence: hold it near zero unless the strokes insist.
        hold = np.diag([1e-6, 1e-6, 2e-4, 2e-4]) * trust.sum()
        step = np.linalg.solve(slope.T @ (slope * trust[:, None]) + hold,
                               -(slope.T @ (trust * e) + hold @ v))
        v = v + step
        if np.abs(step).max() < 1e-7:
            break
    if np.abs(v).max() > 0.35:
        v = np.zeros(4)
    return _around(middle, unit, spin, v)


def _bend(p, v):
    bottom = 1 + v[2] * p[:, 0] + v[3] * p[:, 1]
    return np.stack([(p[:, 0] + v[0] * p[:, 1]) / bottom, (v[1] * p[:, 0] + p[:, 1]) / bottom], 1)


def _around(middle, unit, spin, v) -> np.ndarray:
    to = np.array([[1 / unit, 0, -middle[0] / unit], [0, 1 / unit, -middle[1] / unit], [0, 0, 1]])
    turn = np.eye(3)
    turn[:2, :2] = spin
    bend = np.array([[1, v[0], 0], [v[1], 1, 0], [v[2], v[3], 1]])
    return np.linalg.inv(to) @ bend @ turn @ to


def warp(gray: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """Apply the matrix and keep the whole sheet in view."""
    h, w = gray.shape
    corners = np.array([[[0, 0], [w, 0], [w, h], [0, h]]], np.float32)
    moved = cv2.perspectiveTransform(corners, matrix)[0]
    low = moved.min(0)
    size = moved.max(0) - low
    size = np.minimum(size, 1.6 * max(h, w))
    shift = np.array([[1, 0, -low[0]], [0, 1, -low[1]], [0, 0, 1]])
    return cv2.warpPerspective(gray, shift @ matrix, (math.ceil(size[0]), math.ceil(size[1])),
                               flags=cv2.INTER_CUBIC, borderValue=255)
