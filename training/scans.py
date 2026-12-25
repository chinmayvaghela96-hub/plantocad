"""Practice drawings from real scans that nobody has marked.

The present model reads each scan eight ways (turned and mirrored) at two sizes. Where all the
readings agree the answer is used; where they do not, that spot is left out of the practice.
Only the first half of the scans is used. The second half is never trained on.
"""

import sys
from pathlib import Path

import cv2
import numpy as np

from plan2cad.paper import read
from plan2cad.paper.clean import flatten

HERE = Path(__file__).parent
SCANS = HERE / "real" / "habs"
FIRST = 300_000
UNSURE = 1 << 7  # bit of a spot that must not count


def every_way(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Mean and spread of the readings, for each part."""
    seen = []
    for turn in range(4):
        for flip in (False, True):
            view = np.rot90(gray, turn)
            view = np.ascontiguousarray(view[:, ::-1] if flip else view)
            parts = read.parts_of(view)
            parts = parts[:, :, ::-1] if flip else parts
            seen.append(np.rot90(parts, -turn, axes=(1, 2)))
    seen = np.stack(seen)
    return seen.mean(0), seen.max(0) - seen.min(0)


def answer(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    _, k = read._size_for_model(gray)
    small = cv2.resize(gray, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else
                       cv2.INTER_CUBIC)
    mean, spread = every_way(small)
    bits = np.zeros(small.shape, np.uint8)
    unsure = np.zeros(small.shape, bool)
    for n in range(mean.shape[0]):
        bits |= ((mean[n] > 0.5).astype(np.uint8) << n)
        unsure |= (mean[n] > 0.15) & (mean[n] < 0.85) | (spread[n] > 0.6)
    # The rim of every wall is always a little unsure; only wider doubt is left out.
    unsure = cv2.morphologyEx(unsure.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    unsure = cv2.dilate(unsure, np.ones((5, 5), np.uint8)) > 0
    # Dark ink that no part claims may be a wall the model does not know yet.
    ink = cv2.morphologyEx((flatten(small) < 90).astype(np.uint8), cv2.MORPH_OPEN,
                           np.ones((5, 5), np.uint8))
    unsure |= (cv2.dilate(ink, np.ones((3, 3), np.uint8)) > 0) & (bits == 0)
    return small, bits | (unsure * UNSURE).astype(np.uint8)


def main() -> None:
    files = sorted(SCANS.glob("*.png"))
    part, parts = (int(v) for v in sys.argv[1:3]) if len(sys.argv) > 2 else (0, 1)
    for path in files[: len(files) // 2][part::parts]:
        out = HERE / "sheets" / f"{FIRST + int(path.stem)}.png"
        if out.exists():
            continue
        gray = cv2.imread(str(path), 0)
        small, bits = answer(gray)
        known = bits & 15
        share = float((known > 0).mean())
        if not 0.01 < share < 0.35:
            print(path.stem, f"left out, {share:.1%} marked", flush=True)
            continue
        temporary = out.with_suffix(".part.png")
        cv2.imwrite(str(temporary), np.vstack([small, bits]))
        temporary.replace(out)
        print(path.stem, small.shape, f"{share:.1%} marked, "
              f"{(bits >= UNSURE).mean():.1%} left open", flush=True)


if __name__ == "__main__":
    main()
