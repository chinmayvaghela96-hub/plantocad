"""Save a sheet of practice drawings to look at. Run: python -m training.look OUT.png [SEED]"""

import random
import sys

import cv2
import numpy as np

from . import swiss
from .paper import age
from .plans import make, render

if __name__ == "__main__":
    start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    cells = []
    for seed in range(start, start + 6):
        rnd = random.Random(seed)
        plan = None
        while plan is None:
            try:
                plan = swiss.make(rnd) if seed >= 100_000 else make(rnd)
            except ValueError:
                continue
        ink, answer = render(plan, rnd, rnd.uniform(11, 22), rnd.uniform(400, 2300))
        photo = cv2.cvtColor(age(ink, np.random.default_rng(seed)), cv2.COLOR_GRAY2BGR)
        for bit, color in ((1, (60, 60, 230)), (2, (0, 170, 0)), (4, (230, 120, 0)),
                           (8, (0, 200, 230))):
            on = (answer & bit) > 0
            photo[on] = (photo[on] * 0.6 + np.array(color) * 0.4).astype(np.uint8)
        k = 700 / max(photo.shape[:2])
        photo = cv2.resize(photo, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        tile = np.full((700, 700, 3), 255, np.uint8)
        tile[:photo.shape[0], :photo.shape[1]] = photo
        cells.append(tile)
    cv2.imwrite(sys.argv[1], np.vstack([np.hstack(cells[:3]), np.hstack(cells[3:])]))
