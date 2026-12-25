"""Even out light, shadows and paper colour, so only the ink is left."""

import cv2
import numpy as np

PART = 320  # pixels; also the size of a training crop
# Share of the paper's light that the darkest lines still give back. Ink stays below 0.4, and
# thin lines on a sheet that was made small below 0.6.
FAINT = 0.65
_STROKE = 7  # pixels


def flatten(gray: np.ndarray, reach: int = 64) -> np.ndarray:
    """Ink on white from an unevenly lit picture. ``reach`` is wider than any wall, in pixels."""
    h, w = gray.shape
    k = 4
    small = cv2.resize(gray, (max(8, w // k), max(8, h // k)), interpolation=cv2.INTER_AREA)
    size = max(3, reach // k) | 1
    # The paper around a line is the brightest thing nearby; closing removes the ink.
    paper = cv2.morphologyEx(cv2.medianBlur(small, 3), cv2.MORPH_CLOSE,
                             cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size)))
    paper = cv2.GaussianBlur(paper, (0, 0), size / 3)
    paper = cv2.resize(paper, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    x = gray.astype(np.float32) / np.maximum(paper, 1)
    # Pencil and faded prints get the same black as ink, judged part by part of the sheet.
    dark = _darkest(x, 1.0)
    if float(np.percentile(dark, 10)) > FAINT:  # the parts with the darkest lines tell
        return _faint(x)
    dark = cv2.resize(np.minimum(dark, 0.75), (w, h), interpolation=cv2.INTER_LINEAR)
    return ((x - dark) / np.maximum(0.97 - dark, 0.05) * 255).clip(0, 255).astype(np.uint8)


def _darkest(x: np.ndarray, most: float) -> np.ndarray:
    """What counts as black in each part of the sheet."""
    rows, cols = (max(1, round(n / PART)) for n in x.shape)
    return np.array([[min(float(np.percentile(cell, 1.5)), most)
                      for cell in np.array_split(row, cols, 1)]
                     for row in np.array_split(x, rows, 0)], np.float32)


def _faint(x: np.ndarray) -> np.ndarray:
    """Pencil that is hardly darker than the grain of the paper.

    A line goes on in its direction and the grain does not. So every pixel gets the darkest mean
    of the short strokes through it, which leaves the lines and evens out the grain.
    """
    grain = 1.4826 * float(np.median(np.abs(x - cv2.GaussianBlur(x, (0, 0), 2))))
    lines = np.full_like(x, np.inf)
    middle = (_STROKE - 1) / 2
    for angle in np.radians(range(0, 180, 15)):
        stroke = np.zeros((_STROKE, _STROKE), np.float32)
        steps = np.linspace(-middle, middle, 4 * _STROKE)
        stroke[np.rint(middle + np.sin(angle) * steps).astype(int),
               np.rint(middle + np.cos(angle) * steps).astype(int)] = 1
        lines = np.minimum(lines, cv2.filter2D(x, -1, stroke / stroke.sum(),
                                               borderType=cv2.BORDER_REPLICATE))
    lines /= float(np.median(lines))
    dark = _darkest(lines, 0.93)
    # An empty part of the sheet has no black of its own.
    dark = np.minimum(dark, np.percentile(dark, 60))
    dark = cv2.resize(dark, x.shape[::-1], interpolation=cv2.INTER_LINEAR)
    white = 1 - 2 * grain / _STROKE ** 0.5
    return ((lines - dark) / np.maximum(white - dark, 0.02) * 255).clip(0, 255).astype(np.uint8)
