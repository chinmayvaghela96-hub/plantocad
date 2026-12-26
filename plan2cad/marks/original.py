"""The sheet as it was printed, before anybody wrote on it.

Where the open plan came from a PDF, its page can be drawn again just as it was printed, with every
colour, hatch and logo. The photo is then matched with this picture by its small features, and the
pen is whatever the print cannot explain."""

from dataclasses import dataclass

import cv2
import numpy as np

from .. import pages
from ..model import DrawingError, Item
from . import ink, place

LONG = 3400
MATCH = 2300  # pixels of the longer side while matching
LEAST = 0.6  # of the plan's walls have to lie on the lines of the page
SLACK = 48  # so much darker than anything printed near by is the pen


@dataclass
class Original:
    bgr: np.ndarray
    matrix: np.ndarray  # from the units of the drawing to pixels of this picture


def load(content: bytes, page: int, items: list[Item]) -> Original | None:
    """None if the file is no PDF or its page is not the one of the open plan."""
    if not content.startswith(b"%PDF") and b"%PDF" not in content[:1024]:
        return None
    try:
        with pages.opened(content) as document:
            if not 0 <= page < len(document):
                return None
            shown = document[page]
            wide, high = shown.get_size()
            k = LONG / max(wide, high)
            bgr = shown.render(scale=k, may_draw_forms=False, draw_annots=False,
                               prefer_bgrx=False).to_numpy()
    except (DrawingError, pages.BROKEN):
        return None
    if bgr.ndim == 2 or bgr.shape[2] == 1:
        bgr = np.repeat(bgr.reshape(*bgr.shape[:2], 1), 3, 2)
    out = Original(bgr[:, :, :3].copy(), np.array([[k, 0, 0], [0, -k, high * k], [0, 0, 1.0]]))
    try:
        drawn = place.Drawn(items)
    except ValueError:
        return None
    # Pale lines count as well: where they lie matters here, not how strong they are.
    dark = np.where(out.bgr.min(2) < 225, 255, 0).astype(np.uint8)
    return out if place._score(dark, drawn, out.matrix) >= LEAST else None


def _features(gray: np.ndarray):
    k = min(1.0, MATCH / max(gray.shape))
    small = cv2.resize(gray, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else gray
    small = cv2.GaussianBlur(small, (0, 0), 0.8)
    points, what = cv2.SIFT_create(nfeatures=9000, contrastThreshold=0.02).detectAndCompute(
        small, None)
    if what is None or len(points) < 20:
        return None
    what = np.sqrt(what / np.maximum(what.sum(1, keepdims=True), 1e-9))  # compares better so
    return np.array([p.pt for p in points]) / k, what.astype(np.float32)


def _powers(q: np.ndarray, shape) -> np.ndarray:
    x, y = (q / max(shape) - 0.5).T
    return np.stack([x ** a * y ** b for a in range(4) for b in range(4 - a)], 1)


def _bow(p: np.ndarray, q: np.ndarray, m: np.ndarray, shape) -> np.ndarray | None:
    """What the lens and the paper bend beyond a flat sheet: small shifts, smooth over the photo."""
    off = p - place._bend(q, np.linalg.inv(m))
    rows, keep = _powers(q, shape), np.ones(len(q), bool)
    if len(q) < 80:
        return None
    for _ in range(4):
        c = np.linalg.lstsq(rows[keep], off[keep], rcond=None)[0]
        far = np.hypot(*(off - rows @ c).T)
        keep = far < max(1.0, 3 * float(np.median(far[keep])))
        if keep.sum() < 60:
            return None
    better = np.median(far[keep]) < 0.85 * np.median(np.hypot(*off[keep].T))
    return c if better else None


def match(gray: np.ndarray, original: Original, items: list[Item]
          ) -> tuple[place.Placed, np.ndarray] | None:
    """Where the photo lies on the plan, by comparing it with the print itself, and the picture of
    the print as this camera would have seen it without the pen."""
    a = _features(cv2.cvtColor(original.bgr, cv2.COLOR_BGR2GRAY))
    b = _features(gray)
    if a is None or b is None:
        return None
    pairs = cv2.FlannBasedMatcher({"algorithm": 1, "trees": 4}, {"checks": 48}).knnMatch(
        a[1], b[1], k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.8 * p[1].distance]
    if len(good) < 12:
        return None
    p = a[0][[g.queryIdx for g in good]]
    q = b[0][[g.trainIdx for g in good]]
    cv2.setRNGSeed(1)
    m, on = cv2.findHomography(p, q, cv2.USAC_MAGSAC, 0.003 * max(gray.shape), maxIters=20_000,
                               confidence=0.9999)
    if m is None or on.sum() < 12:
        return None
    start = m @ original.matrix
    drawn = place.Drawn(items)
    dark = place.ink_of(gray)
    ways = [start, place._settle(dark, drawn, start, (4, 3))]
    ways = [w / w[2, 2] for w in ways if abs(w[2, 2]) > 1e-12 and np.isfinite(w).all()]
    if not ways:
        return None
    found, _, m = max((place._score(dark, drawn, w), n, w) for n, w in enumerate(ways))
    if found < place.NONE and on.sum() < 60:
        return None
    placed = place._placed(gray, m, found, found >= place.LEAST or on.sum() >= 60, 0.0)
    keep = on.ravel() > 0
    flat = m @ np.linalg.inv(original.matrix)
    return placed, expected(gray.shape, original, flat, _bow(p[keep], q[keep], flat, gray.shape))


def expected(shape: tuple[int, int], original: Original, m: np.ndarray, bow=None) -> np.ndarray:
    """The print as the camera should have seen it, without the pen. ``m``: from the pixels of the
    print to those of the photo."""
    size = np.sqrt(abs(np.linalg.det((m / m[2, 2])[:2, :2])))
    page = original.bgr
    if size < 0.7:  # a smaller picture: thin lines grow pale instead of breaking
        page = cv2.GaussianBlur(page, (0, 0), 0.45 / size)
    if bow is None:
        return cv2.warpPerspective(page, m, shape[::-1], flags=cv2.INTER_LINEAR,
                                   borderValue=(255, 255, 255))
    step = 16
    y, x = np.mgrid[0:shape[0] + step:step, 0:shape[1] + step:step].astype(float)
    q = np.stack([x.ravel(), y.ravel()], 1)
    p = (place._bend(q, np.linalg.inv(m)) + _powers(q, shape) @ bow).reshape(*x.shape, 2)
    whole = np.array([[1 / step, 0, 0], [0, 1 / step, 0]])
    at = [cv2.warpAffine(p[:, :, n].astype(np.float32), whole, shape[::-1],
                         flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                         borderMode=cv2.BORDER_REPLICATE) for n in (0, 1)]
    return cv2.remap(page, *at, cv2.INTER_LINEAR, borderValue=(255, 255, 255))


def as_printed(flat: np.ndarray, expect: np.ndarray, on: np.ndarray) -> np.ndarray:
    """``expect`` in the colours that this printer and this camera made of it, a grey print of a
    coloured sheet as well. The pen covers too little of any colour to matter."""
    code = (expect.astype(np.int32) >> 4) @ np.array([256, 16, 1])
    shift = np.zeros((4096, 3), np.int16)
    use = np.flatnonzero(on.ravel() & (code.ravel() != 4095))
    if len(use) < 500:
        return expect
    order = use[np.argsort(code.ravel()[use], kind="stable")]
    codes, first = np.unique(code.ravel()[order], return_index=True)
    got, want = flat.reshape(-1, 3)[order], expect.reshape(-1, 3)[order]
    for c, a, b in zip(codes, first, [*first[1:], len(order)]):
        if b - a >= 60:
            step = max(1, (b - a) // 4000)
            shift[c] = np.percentile(got[a:b:step].astype(np.int16) - want[a:b:step], 20, axis=0)
    return (expect + np.minimum(shift, 0)[code]).clip(0, 255).astype(np.uint8)


def evidence(flat: np.ndarray, expect: np.ndarray, off: int) -> np.ndarray:
    """How much darker a pixel is, in its strongest channel, than anything the print has within
    ``off`` pixels. ``flat``: the photo with white paper."""
    near = cv2.erode(expect, np.ones((2 * off + 1, 2 * off + 1), np.uint8))
    return (near.astype(np.int16) - flat).max(2).clip(0, 255)


def pen(bgr: np.ndarray, expect: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The pixels of the pen, the same with soft edges to be read (0 to 255), and the lines of the
    print that the pen may cross."""
    on = ink._sheet(bgr) > 0
    flat = cv2.GaussianBlur(ink.balanced(bgr), (0, 0), 0.6)
    expect = as_printed(flat, expect, on)
    off = max(2, round(0.0009 * max(on.shape)))
    more = np.where(on, evidence(flat, expect, off), 0)
    strong, near = more > SLACK, np.ones((2 * off + 1, 2 * off + 1), np.uint8)
    look = flat.astype(np.int16)
    chroma = look.max(2) - look.min(2)
    calm = float(np.percentile(chroma[on][::7], 90)) if on.any() else 0.0
    bright = on & (chroma > max(ink.COLOUR, 1.8 * calm))
    hue = cv2.cvtColor(flat, cv2.COLOR_BGR2HSV)[:, :, 0].astype(np.int16)
    was = expect.astype(np.int16)
    had = was.max(2) - was.min(2) > 20
    was = cv2.cvtColor(expect, cv2.COLOR_BGR2HSV)[:, :, 0].astype(np.int16)
    least = max(25, round(1.5e-5 * on.size))
    weak = more > 0.5 * SLACK
    for middle in ink._hues(hue[strong & bright].astype(np.uint8), least):
        # Where the pen crosses the print, its colour still shows if nothing there has that colour.
        same = np.abs((hue - middle + 90) % 180 - 90) <= 14
        own = had & (np.abs((was - middle + 90) % 180 - 90) <= 30)
        weak |= bright & same & (cv2.dilate(own.astype(np.uint8), near) == 0)
    n, label = cv2.connectedComponents((weak | strong).astype(np.uint8), connectivity=8)
    full = np.bincount(label[strong], minlength=n) >= 4
    full[0] = False
    mask = ink._long_enough(full[label], 0.003 * max(on.shape))
    if not mask.any():
        return mask.astype(np.uint8), mask.astype(np.uint8), mask.astype(np.uint8)
    tone = np.maximum(more, np.where(mask, SLACK, 0)).astype(np.float32)
    usual = max(float(np.percentile(more[mask & strong], 80)), 1.0)
    around = cv2.dilate(mask.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    soft = np.where(around, np.clip(tone / usual, 0, 1) * 255, 0).astype(np.uint8)
    under = cv2.dilate((expect.min(2) < 200).astype(np.uint8), near)
    return mask.astype(np.uint8), soft, under
