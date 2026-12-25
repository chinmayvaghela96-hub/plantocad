"""Practice photos and scans of plotted plans, for tests. Needs pypdfium2, numpy and OpenCV."""

import math

import cv2
import numpy as np
import pypdfium2

from tests.plans import to_pdf


def sheet(truth, ratio=100, dpi=200, **options) -> tuple[np.ndarray, float, tuple]:
    """Clean gray sheet in A shape, mm per pixel, and the plan's corner in pixels (y down)."""
    pdf, mm_per_pt, origin = to_pdf(truth, ratio, **options)
    page = pypdfium2.PdfDocument(pdf)[0]
    k = dpi / 72
    gray = np.asarray(page.render(scale=k, grayscale=True).to_pil().convert("L"))
    h, w = gray.shape
    goal = math.sqrt(2) if w > h else 1 / math.sqrt(2)
    wide, high = max(w, round(h * goal)), max(h, round(w / goal))
    left, top = (wide - w) // 2, (high - h) // 2
    out = np.full((high, wide), 255, np.uint8)
    out[top:top + h, left:left + w] = gray
    return out, mm_per_pt / k, (origin[0] * k + left, high - (high - h - top) - origin[1] * k)


def scan(gray, seed=0, turn=None) -> np.ndarray:
    """A flatbed scan: slightly skewed, gray paper, some noise."""
    rng = np.random.default_rng(seed)
    h, w = gray.shape
    turn = rng.uniform(-1.8, 1.8) if turn is None else turn
    m = cv2.getRotationMatrix2D((w / 2, h / 2), turn, 1)
    x = cv2.warpAffine(gray, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=255).astype(np.float32)
    x = 255 - (255 - x) * rng.uniform(0.6, 0.95)
    x = cv2.GaussianBlur(x, (0, 0), 0.6) * rng.uniform(0.85, 0.98) + rng.normal(0, 3, (h, w))
    return x.clip(0, 255).astype(np.uint8)


def photo(gray, seed=0, size=(3000, 4000), tilt=9.0, table=None) -> np.ndarray:
    """A phone picture: the sheet lies on a table, seen at an angle, unevenly lit."""
    rng = np.random.default_rng(seed)
    h, w = gray.shape
    high, wide = size if w > h else size[::-1]
    x, y, z = (math.radians(v) for v in (rng.uniform(-tilt, tilt), rng.uniform(-tilt, tilt),
                                         rng.uniform(-6, 6)))
    rx = np.array([[1, 0, 0], [0, math.cos(x), -math.sin(x)], [0, math.sin(x), math.cos(x)]])
    ry = np.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
    rz = np.array([[math.cos(z), -math.sin(z), 0], [math.sin(z), math.cos(z), 0], [0, 0, 1]])
    lens = 0.8 * max(high, wide)
    far = lens / (0.86 * min(wide / w, high / h))
    corners = np.array([[-w / 2, -h / 2, 0], [w / 2, -h / 2, 0], [w / 2, h / 2, 0],
                        [-w / 2, h / 2, 0]]) @ (rz @ ry @ rx).T
    seen = corners[:, :2] / (corners[:, 2:] + far) * lens + (wide / 2, high / 2)
    m = cv2.getPerspectiveTransform(
        np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32), seen.astype(np.float32))
    paper = cv2.warpPerspective(gray, m, (wide, high), flags=cv2.INTER_AREA, borderValue=255)
    inside = cv2.warpPerspective(np.ones_like(gray), m, (wide, high), flags=cv2.INTER_NEAREST)
    paper = 255 - (255 - paper.astype(np.float32)) * rng.uniform(0.65, 0.95)
    paper *= rng.uniform(0.85, 0.97)
    wood = float(rng.uniform(40, 120) if table is None else table)
    grain = cv2.resize(rng.normal(0, 9, (high // 4, 6)).astype(np.float32), (wide, high))
    out = np.where(inside > 0, paper, wood + grain)
    yy, xx = np.mgrid[0:high, 0:wide].astype(np.float32)
    a = rng.uniform(0, 6.28)
    slope = ((xx / wide - 0.5) * math.cos(a) + (yy / high - 0.5) * math.sin(a))
    out = out * (1 - 0.35 * (slope + 0.5).clip(0, 1))
    if rng.random() < 0.5:  # the photographer's shadow
        d = (xx - rng.uniform(0.2, 0.8) * wide) * math.cos(a + 1)
        d += (yy - high / 2) * math.sin(a + 1)
        out = out * (1 - 0.3 / (1 + np.exp(-d / 60)))
    out = cv2.GaussianBlur(out.astype(np.float32), (0, 0), rng.uniform(0.6, 1.2))
    out = (out + rng.normal(0, 3.5, out.shape)).clip(0, 255).astype(np.uint8)
    data = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 85])[1]
    return cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)


def as_file(gray, kind=".jpg") -> bytes:
    return cv2.imencode(kind, gray)[1].tobytes()
