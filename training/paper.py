"""What paper, pens, scanners and phone cameras do to a drawing."""

import cv2
import numpy as np


def _cloud(rng, h, w, cells) -> np.ndarray:
    """Smooth random field between 0 and 1."""
    small = rng.random((max(2, h // cells + 2), max(2, w // cells + 2)), np.float32)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC).clip(0, 1)


def age(ink: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Turn clean ink (0 black, 255 white) into a gray photo or scan of the same size."""
    h, w = ink.shape
    x = ink.astype(np.float32) / 255
    if rng.random() < 0.25:  # pen pressure and dry strokes
        x = 1 - (1 - x) * (0.55 + 0.45 * _cloud(rng, h, w, int(rng.integers(6, 60))))
    if rng.random() < 0.2:
        size = np.ones((2, 2), np.uint8)
        x = cv2.erode(x, size) if rng.random() < 0.6 else cv2.dilate(x, size)
    strength = rng.uniform(0.35, 1.0) if rng.random() < 0.5 else rng.uniform(0.8, 1.0)
    x = 1 - (1 - x) * strength  # pencil is lighter than ink
    if rng.random() < 0.12:  # squared paper
        step = rng.uniform(9, 40)
        dark = rng.uniform(0.05, 0.25)
        for n in np.arange(rng.uniform(0, step), w, step):
            x[:, int(n):int(n) + 1] *= 1 - dark
        for n in np.arange(rng.uniform(0, step), h, step):
            x[int(n):int(n) + 1] *= 1 - dark
    if rng.random() < 0.08:  # the other side of the sheet shows through
        back = np.roll(x[:, ::-1], rng.integers(0, h, 2), (0, 1))
        x = x * (1 - rng.uniform(0.05, 0.3) * (1 - cv2.GaussianBlur(back, (0, 0), 1.5)))
    paper = rng.uniform(0.6, 1.0)
    light = paper * (1 - rng.uniform(0, 0.45) * _cloud(rng, h, w, int(rng.integers(150, 700))))
    if rng.random() < 0.3:  # the edge of a shadow
        a = rng.uniform(0, 2 * np.pi)
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        d = (xx - rng.uniform(0, w)) * np.cos(a) + (yy - rng.uniform(0, h)) * np.sin(a)
        light = light * (1 - rng.uniform(0.1, 0.5) / (1 + np.exp(-d / rng.uniform(2, 60))))
    if rng.random() < 0.3:  # folds
        for _ in range(rng.integers(1, 4)):
            p, tone = int(rng.uniform(0, w)), rng.uniform(0.75, 1.12)
            t = int(rng.integers(1, 4))
            if rng.random() < 0.5:
                light[:, p:p + t] *= tone
            else:
                light[p % h:p % h + t] *= tone
    x = x * light
    if rng.random() < 0.1:  # rings and spills
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        d = np.hypot(xx - rng.uniform(0, w), yy - rng.uniform(0, h)) - rng.uniform(20, 120)
        ring = np.exp(-(d / rng.uniform(2, 9)) ** 2) + 0.5 * (d < 0) * rng.random()
        x = x * (1 - rng.uniform(0.1, 0.4) * ring.clip(0, 1))
    if rng.random() < 0.6:
        x = cv2.GaussianBlur(x, (0, 0), rng.uniform(0.3, 1.3))
    x = x + rng.normal(0, rng.uniform(0.0, 0.05), (h, w)).astype(np.float32)
    if rng.random() < 0.3:
        x = x + (_cloud(rng, h, w, 3) - 0.5) * rng.uniform(0, 0.1)
    out = (x * 255).clip(0, 255).astype(np.uint8)
    if rng.random() < 0.06:  # a fax or an old copy: only black and white is left
        level = float(np.median(out)) * rng.uniform(0.6, 0.85)
        out = np.where(out > level, 255, 0).astype(np.uint8)
    if rng.random() < 0.5:
        ok, data = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, int(rng.integers(25, 90))])
        out = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    return out
