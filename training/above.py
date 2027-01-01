# ruff: noqa: E501  (long lines read better in this one)
"""Trains the finder of vehicles seen straight from above, as a drone films a junction.

The pictures are Songdo Vision (Fonod et al., CC BY 4.0, Korea) and, with ``--more``, UIT-Drone
(University of Information Technology, Ho Chi Minh City, CC BY 4.0), which is full of two-wheelers
and has people on foot. Neither has auto rickshaws, so invented ones are drawn between the real
vehicles. Nothing else is learned from.

    .venv\\Scripts\\python -m training.above run songdo.zip build/above --minutes 200 --more uit
    .venv\\Scripts\\python -m training.above export build/above/last.pt plan2cad/roads/above.onnx
"""

import argparse
import math
import random
import time
import zipfile
from multiprocessing import Process, Queue
from pathlib import Path

import cv2
import numpy as np

KINDS = 6  # two-wheeler, auto rickshaw, car, bus, truck, as in roads.traffic.KINDS, then people
PERSON = 5
OF_SONGDO = {0: 2, 1: 3, 2: 4, 3: 0}
OF_UIT = {0: PERSON, 1: 0, 2: 2, 3: 3, 4: 2, 5: 4, 6: 0}  # a van counts as a car
# Films that are kept for the test, as their makers chose them. The last two are left out of
# everything: their names hint at another collection, whose pictures may not be sold with a product.
UIT_TEST = ("345_", "DJI_0345", "361_", "362_", "AIUit000004", "AIUit000062", "DJI_0063",
            "DJI_0599", "DJI_0606", "DJI_0969", "DJI_0971", "VIS06", "VIS16", "VIS_")
SIDE, STEP = 384, 4
HELD = 60  # pictures that are never learned from


def files(archive: Path) -> list[tuple[str, str]]:
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
    text = {Path(n).stem: n for n in names if n.endswith(".txt") and "label" in n.lower()}
    some = [(n, text[Path(n).stem]) for n in sorted(names)
            if n.endswith(".jpg") and Path(n).stem in text]
    random.Random(4).shuffle(some)
    return some


def load(z: zipfile.ZipFile, pair: tuple[str, str]) -> tuple[np.ndarray, np.ndarray]:
    picture = cv2.imdecode(np.frombuffer(z.read(pair[0]), np.uint8), 1)
    high, wide = picture.shape[:2]
    rows = [r.split() for r in z.read(pair[1]).decode().splitlines() if r.strip()]
    boxes = np.array([[OF_SONGDO[int(r[0])], float(r[1]) * wide, float(r[2]) * high,
                       float(r[3]) * wide, float(r[4]) * high] for r in rows], np.float32)
    return picture, boxes.reshape(-1, 5)


def real(folder: Path, test: bool = False) -> list[tuple[Path, Path, float]]:
    """Picture, boxes and length of a car in this film, for every picture of UIT-Drone."""
    films: dict[str, list] = {}
    for text in sorted((folder / "lab").glob("*.txt")):
        if text.name.startswith(UIT_TEST) == test and not text.name.startswith("VIS"):
            films.setdefault(text.stem.rsplit("_", 1)[0], []).append(text)
    out = []
    for some in films.values():
        rows = np.vstack([np.loadtxt(t, ndmin=2).reshape(-1, 5) for t in some])
        long = (rows[:, 3:] * (3840, 2160)).max(1)
        cars, bikes = long[rows[:, 0] == 2], long[rows[:, 0] == 1]
        # Half of the cars at the edge are cut off, so not the middle one but one above it.
        car = float(np.percentile(cars, 60)) if len(cars) > 9 else 2.3 * float(np.median(bikes))
        out += [(folder / "img" / f"{t.stem}.jpg", t, car) for t in some]
    return out


def load_real(one: tuple[Path, Path, float]) -> tuple[np.ndarray, np.ndarray]:
    picture = cv2.imread(str(one[0]))
    high, wide = picture.shape[:2]
    rows = np.loadtxt(one[1], ndmin=2).reshape(-1, 5)
    rows[:, 1:] *= (wide, high, wide, high)
    rows[:, 0] = [OF_UIT[int(k)] for k in rows[:, 0]]
    return picture, rows.astype(np.float32)


# ---- invented vehicles ----------------------------------------------------------------------

def _colour(rng, bright=(20, 245)) -> tuple:
    base = rng.uniform(*bright)
    return tuple(float(np.clip(base + rng.gauss(0, 28), 0, 255)) for _ in range(3))


def auto(rng, px: float) -> tuple[np.ndarray, np.ndarray]:
    """An auto rickshaw from above, driving to the right: colour and cover. ``px`` pixels a metre."""
    k = 4
    long, wide = rng.uniform(2.5, 3.1) * px * k, rng.uniform(1.25, 1.5) * px * k
    h, w = int(wide * 1.3) + 4, int(long * 1.15) + 4
    ink, cover = np.zeros((h, w, 3), np.float32), np.zeros((h, w), np.float32)
    x0, y0, x1, y1 = (w - long) / 2, (h - wide) / 2, (w + long) / 2, (h + wide) / 2
    nose = rng.uniform(0.2, 0.36) * wide
    shape = np.array([[x0, y0 + 0.06 * wide], [x0 + 0.06 * long, y0], [x0 + 0.62 * long, y0],
                      [x1 - 0.07 * long, h / 2 - nose], [x1, h / 2 - 0.5 * nose],
                      [x1, h / 2 + 0.5 * nose], [x1 - 0.07 * long, h / 2 + nose],
                      [x0 + 0.62 * long, y1], [x0 + 0.06 * long, y1], [x0, y1 - 0.06 * wide]], np.int32)
    roof = rng.choice([(30, 30, 32), (25, 185, 225), (40, 190, 235), (60, 150, 60), (35, 60, 40),
                       (28, 36, 40), (70, 175, 205), _colour(rng)])
    front = rng.choice([(40, 180, 225), (55, 140, 60), (35, 35, 38), roof])
    cv2.fillPoly(cover, [shape], 1.0, cv2.LINE_AA)
    cv2.fillPoly(ink, [shape], front)
    back = rng.uniform(0.6, 0.78)
    cv2.rectangle(ink, (int(x0), int(y0)), (int(x0 + back * long), int(y1)), roof, -1)
    if rng.random() < 0.6:  # the folds of the hood
        for n in range(rng.randint(2, 4)):
            x = int(x0 + back * long * (n + 1) / 5)
            cv2.line(ink, (x, int(y0)), (x, int(y1)), tuple(min(255, c * 1.25 + 8) for c in roof),
                     max(1, int(0.05 * px * k)))
    x = int(x0 + (back + 0.05) * long)
    cv2.line(ink, (x, int(h / 2 - nose)), (x, int(h / 2 + nose)), (70, 60, 50), max(1, int(0.12 * px * k)))
    return ink, cover


def bike(rng, px: float) -> tuple[np.ndarray, np.ndarray]:
    """A two-wheeler with one, two or no riders from above, driving to the right."""
    k = 4
    long, wide = rng.uniform(1.75, 2.1) * px * k, rng.uniform(0.6, 0.85) * px * k
    h, w = int(wide * 1.4) + 4, int(long * 1.1) + 4
    ink, cover = np.zeros((h, w, 3), np.float32), np.zeros((h, w), np.float32)

    def blob(x, across, a, b, colour):
        spot = (int(w / 2 + x * long), int(h / 2 + across * wide))
        size = (max(1, int(a * px * k)), max(1, int(b * px * k)))
        cv2.ellipse(ink, spot, size, 0, 0, 360, colour, -1, cv2.LINE_AA)
        cv2.ellipse(cover, spot, size, 0, 0, 360, 1.0, -1, cv2.LINE_AA)

    body = _colour(rng, (15, 200))
    blob(0, 0, long / px / k / 2, rng.uniform(0.1, 0.17), body)
    blob(-0.12, 0, 0.55, rng.uniform(0.14, 0.2), (25, 25, 28))
    blob(0.27, 0, 0.06, wide / px / k / 2, (30, 30, 30))  # handlebar
    for n in range(rng.choice([0, 1, 1, 1, 2, 2])):
        cloth, x = _colour(rng), 0.04 - 0.24 * n
        blob(x, 0, rng.uniform(0.15, 0.2), rng.uniform(0.21, 0.27), cloth)
        for side in (-1, 1) if n == 0 else ():
            blob(x + 0.1, side * 0.27, 0.2, 0.06, cloth)
        blob(x + 0.02, 0, rng.uniform(0.1, 0.14), rng.uniform(0.1, 0.14),
             rng.choice([(20, 20, 24), (35, 30, 28), _colour(rng)]))
    return ink, cover


def paste(rng, picture: np.ndarray, boxes: list, thing, kind: int, px: float, x: float, y: float) -> None:
    ink, cover = thing(rng, px)
    turn = rng.choice([0, 90, 180, 270]) + rng.gauss(0, 12) if rng.random() < 0.6 else rng.uniform(0, 360)
    h, w = cover.shape
    r = math.hypot(h, w)
    side = int(r / 4) + 3
    m = cv2.getRotationMatrix2D((w / 2, h / 2), turn, 0.25)
    m[:, 2] += np.array([side / 2 - w / 2, side / 2 - h / 2])
    ink = cv2.warpAffine(cv2.GaussianBlur(ink, (0, 0), 1.6), m, (side, side), flags=cv2.INTER_AREA)
    cover = cv2.warpAffine(cv2.GaussianBlur(cover, (0, 0), 1.6), m, (side, side), flags=cv2.INTER_AREA)
    left, top = int(x - side / 2), int(y - side / 2)
    if left < 0 or top < 0 or left + side > picture.shape[1] or top + side > picture.shape[0]:
        return
    yy, xx = np.nonzero(cover > 0.4)
    if not len(xx):
        return
    box = [kind, left + (xx.min() + xx.max() + 1) / 2, top + (yy.min() + yy.max() + 1) / 2,
           xx.max() - xx.min() + 1, yy.max() - yy.min() + 1]
    for b in boxes:
        if abs(b[1] - box[1]) < (b[3] + box[3]) * 0.5 and abs(b[2] - box[2]) < (b[4] + box[4]) * 0.5:
            return
    ground = picture[top:top + side, left:left + side]
    if rng.random() < 0.6:  # its shadow
        dx, dy = rng.uniform(-0.5, 0.5) * px, rng.uniform(-0.5, 0.5) * px
        dark = cv2.warpAffine(cover, np.float32([[1, 0, dx], [0, 1, dy]]), (side, side))
        ground[:] = ground * (1 - rng.uniform(0.3, 0.6) * cv2.GaussianBlur(dark, (0, 0), 0.8)[..., None])
    light = rng.uniform(0.75, 1.15)
    ground[:] = np.clip(ground * (1 - cover[..., None]) + ink * light * cover[..., None], 0, 255)
    boxes.append(box)


# ---- one square to learn from ---------------------------------------------------------------

def square(rng, picture: np.ndarray, boxes: np.ndarray, long: float = 0.0
           ) -> tuple[np.ndarray, np.ndarray]:
    cars = boxes[boxes[:, 0] == 2]
    long = long or (float(np.median(cars[:, 3:].max(1))) if len(cars) > 2 else 60.0)
    # A car becomes 22 to 130 pixels long, small ones more often.
    scale = 22 * (130 / 22) ** rng.random() / long
    size = min(SIDE / scale, min(picture.shape[:2]) - 2)
    scale = SIDE / size
    if len(boxes) and rng.random() < 0.85:
        weight = np.array([5.0, 1, 1, 3, 2.5, 4])[boxes[:, 0].astype(int)]
        one = boxes[rng.choices(range(len(boxes)), weight)[0]]
        x, y = (float(one[n]) + rng.uniform(-0.4, 0.4) * size for n in (1, 2))
    else:
        x, y = rng.uniform(0, picture.shape[1]), rng.uniform(0, picture.shape[0])
    x = min(max(x - size / 2, 0), picture.shape[1] - size)
    y = min(max(y - size / 2, 0), picture.shape[0] - size)
    piece = picture[int(y):int(y + size), int(x):int(x + size)]
    piece = cv2.resize(piece, (SIDE, SIDE), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    piece = piece.astype(np.float32)
    mine = []
    for k, a, b, w, h in boxes:
        a, b, w, h = (a - x) * scale, (b - y) * scale, w * scale, h * scale
        west, north = max(a - w / 2, 0), max(b - h / 2, 0)
        east, south = min(a + w / 2, SIDE), min(b + h / 2, SIDE)
        if east - west > 0.35 * w and south - north > 0.35 * h:
            mine.append([k, (west + east) / 2, (north + south) / 2, east - west, south - north])
    px = long * scale / 4.5
    if rng.random() < 0.75:
        spots = [(b[1], b[2]) for b in mine] or [(SIDE / 2, SIDE / 2)]
        for _ in range(rng.randint(2, 14)):
            a, b = rng.choice(spots)
            thing, kind = (auto, 1) if rng.random() < 0.45 else (bike, 0)
            paste(rng, piece, mine, thing, kind, px * rng.uniform(0.9, 1.1),
                  a + rng.gauss(0, 5) * px, b + rng.gauss(0, 5) * px)
    out = np.array(mine, np.float32).reshape(-1, 5)
    if rng.random() < 0.5:
        piece, out[:, 1] = piece[:, ::-1], SIDE - out[:, 1]
    if rng.random() < 0.5:
        piece = piece.transpose(1, 0, 2)
        out = out[:, [0, 2, 1, 4, 3]]
    if rng.random() < 0.5:
        piece, out[:, 2] = piece[::-1], SIDE - out[:, 2]
    # Other cameras, other light, films pressed small.
    piece = piece * np.float32([rng.uniform(0.85, 1.15) for _ in range(3)]) * rng.uniform(0.65, 1.3)
    piece = (piece - 128) * rng.uniform(0.7, 1.25) + 128 + rng.uniform(-15, 15)
    if rng.random() < 0.15:
        piece = np.repeat(piece.mean(2, keepdims=True), 3, 2)
    if rng.random() < 0.35:
        piece = cv2.GaussianBlur(np.ascontiguousarray(piece), (0, 0), rng.uniform(0.4, 1.3))
    piece = np.clip(piece, 0, 255).astype(np.uint8)
    if rng.random() < 0.5:
        ok, data = cv2.imencode(".jpg", np.ascontiguousarray(piece), [1, rng.randint(30, 90)])
        piece = cv2.imdecode(data, 1)
    return np.ascontiguousarray(piece), out


def targets(boxes: np.ndarray) -> tuple[np.ndarray, ...]:
    """Heat of every kind, and size and place inside the block at every middle."""
    n = SIDE // STEP
    heat, size, mask = np.zeros((KINDS, n, n), np.float32), np.zeros((4, n, n), np.float32), np.zeros((n, n), np.float32)
    grid = np.arange(n, dtype=np.float32)
    for k, x, y, w, h in boxes[np.argsort(-boxes[:, 3] * boxes[:, 4])]:
        cx, cy = min(int(x / STEP), n - 1), min(int(y / STEP), n - 1)
        sx, sy = max(w / STEP / 6, 0.6), max(h / STEP / 6, 0.6)
        spot = np.exp(-((grid - cx) ** 2 / (2 * sx ** 2))[None] - ((grid - cy) ** 2 / (2 * sy ** 2))[:, None])
        np.maximum(heat[int(k)], spot, out=heat[int(k)])
        near = spot > 0.45
        size[0][near], size[1][near] = math.log(max(w, 2) / 16), math.log(max(h, 2) / 16)
        yy, xx = np.nonzero(near)
        size[2][near], size[3][near] = x / STEP - xx, y / STEP - yy
        mask[near] = spot[near]
    return heat, size, mask


def feeder(archive: Path, queue: Queue, seed: int, more: Path | None = None) -> None:
    cv2.setNumThreads(1)
    rng, some = random.Random(seed), files(archive)[HELD:]
    kept: list = []
    others = real(more) if more else []
    with zipfile.ZipFile(archive) as z:
        while True:
            if others and rng.random() < 0.6:
                one = rng.choice(others)
                picture, boxes = load_real(one)
                kept += [(*square(rng, picture, boxes, one[2]), 1.0) for _ in range(8)]
            else:  # people are not marked in these, so nothing is learned about them
                picture, boxes = load(z, rng.choice(some))
                kept += [(*square(rng, picture, boxes), 0.0) for _ in range(8)]
            if len(kept) >= 96:
                rng.shuffle(kept)
                batch, kept = kept[:12], kept[12:]
                queue.put((np.stack([b[0] for b in batch]), *(np.stack(t) for t in zip(*(
                    targets(b[1]) for b in batch), strict=True)),
                    np.float32([b[2] for b in batch])))


# ---- the net --------------------------------------------------------------------------------

def net():
    import torch
    from torch import nn

    from .net import Step

    class Above(nn.Module):
        def __init__(self, widths=(48, 80, 128, 176)) -> None:
            super().__init__()
            first = widths[0]
            self.stem = nn.Sequential(nn.PixelUnshuffle(4), nn.Conv2d(48, first, 3, padding=1, bias=False),
                                      nn.BatchNorm2d(first), nn.ReLU(inplace=True), Step(first, first),
                                      Step(first, first))
            self.down = nn.ModuleList(nn.Sequential(nn.Conv2d(a, b, 2, stride=2), Step(b, b), Step(b, b))
                                      for a, b in zip(widths, widths[1:]))
            self.deep = nn.Sequential(*[Step(widths[-1], widths[-1], s) for s in (2, 4, 1)])
            self.up = nn.ModuleList(nn.Conv2d(b, a, 1) for a, b in zip(widths, widths[1:]))
            self.join = nn.ModuleList(nn.Sequential(Step(a, a), Step(a, a)) for a in widths[:-1])
            self.heat = nn.Sequential(nn.Conv2d(first, 64, 3, padding=1), nn.ReLU(inplace=True),
                                      nn.Conv2d(64, KINDS, 1))
            self.size = nn.Sequential(nn.Conv2d(first, 64, 3, padding=1), nn.ReLU(inplace=True),
                                      nn.Conv2d(64, 4, 1))
            nn.init.constant_(self.heat[-1].bias, -4.0)

        def forward(self, x):
            x, kept = self.stem(x), []
            for down in self.down:
                kept.append(x)
                x = down(x)
            x = self.deep(x)
            for up, join, skip in zip(reversed(self.up), reversed(self.join), reversed(kept)):
                x = join(nn.functional.interpolate(up(x), scale_factor=2.0, mode="nearest") + skip)
            return torch.sigmoid(self.heat(x)), self.size(x)

    return Above()


def loss(heat, size, want, place, mask, people):
    import torch

    heat = heat.clamp(1e-5, 1 - 1e-5)
    hit = (want > 0.999).float()
    many = hit.sum().clamp(min=1)
    on = -(torch.log(heat) * (1 - heat) ** 2 * hit).sum()
    off = -(torch.log(1 - heat) * heat ** 2 * (1 - want) ** 4 * (1 - hit))
    off = off[:, :PERSON].sum() + (off[:, PERSON] * people[:, None, None]).sum()
    ways = (nn_l1(size, place) * mask[:, None]).sum() / mask.sum().clamp(min=1)
    return (on + off) / many, ways


def nn_l1(a, b):
    from torch.nn.functional import smooth_l1_loss

    return smooth_l1_loss(a, b, reduction="none", beta=0.1)


def run(archive: Path, folder: Path, minutes: float, workers: int, rate: float, resume: Path | None,
        more: Path | None = None) -> None:
    import torch

    folder.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(1)
    model = net()
    if resume:
        old = torch.load(resume, weights_only=True)
        for name in ("heat.2.weight", "heat.2.bias"):  # one that did not know people yet
            if len(old[name]) < KINDS:
                fresh = model.state_dict()[name].clone()
                fresh[:len(old[name])] = old[name]
                old[name] = fresh
        model.load_state_dict(old)
    steady = {k: v.clone() for k, v in model.state_dict().items()}
    best = torch.optim.AdamW(model.parameters(), rate, weight_decay=0.02)
    queue: Queue = Queue(12)
    crew = [Process(target=feeder, args=(archive, queue, 100 * int(time.time()) + n, more), daemon=True)
            for n in range(workers)]
    for one in crew:
        one.start()
    start, step, told = time.time(), 0, [0.0, 0.0]
    while (part := (time.time() - start) / 60 / minutes) < 1:
        for group in best.param_groups:
            group["lr"] = rate * min(1, (step + 1) / 200) * (0.5 + 0.5 * math.cos(math.pi * part)) + 1e-6
        x, *rest = queue.get()
        x = torch.from_numpy(x).permute(0, 3, 1, 2).float() / 255
        heat, size = model(x)
        a, b = loss(heat, size, *(torch.from_numpy(t) for t in rest))
        best.zero_grad()
        (a + b).backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
        best.step()
        step += 1
        keep = min(0.998, step / (step + 20))
        for k, v in model.state_dict().items():
            steady[k] = steady[k] * keep + v * (1 - keep) if v.is_floating_point() else v.clone()
        told = [told[0] + float(a), told[1] + float(b)]
        if step % 50 == 0:
            print(f"{step} {(time.time() - start) / 60:.1f} min  heat {told[0] / 50:.3f}  size {told[1] / 50:.3f}",
                  flush=True)
            told = [0.0, 0.0]
        if step % 200 == 0:
            torch.save(steady, folder / "last.pt")
    torch.save(steady, folder / "last.pt")
    for one in crew:
        one.terminate()


def export(weights: Path, out: Path) -> None:
    import torch

    model = net()
    model.load_state_dict(torch.load(weights, weights_only=True))
    model.eval()
    torch.onnx.export(model, torch.zeros(1, 3, SIDE, SIDE), str(out), input_names=["picture"],
                      output_names=["heat", "size"], opset_version=17, dynamo=False,
                      dynamic_axes={n: {0: "n", 2: "h", 3: "w"} for n in ("picture", "heat", "size")})


if __name__ == "__main__":
    ask = argparse.ArgumentParser()
    ask.add_argument("what", choices=["run", "export"])
    ask.add_argument("source", type=Path)
    ask.add_argument("target", type=Path)
    ask.add_argument("--minutes", type=float, default=200)
    ask.add_argument("--workers", type=int, default=1)
    ask.add_argument("--rate", type=float, default=2e-3)
    ask.add_argument("--resume", type=Path)
    ask.add_argument("--more", type=Path)
    got = ask.parse_args()
    if got.what == "run":
        run(got.source, got.target, got.minutes, got.workers, got.rate, got.resume,
            got.more)
    else:
        export(got.source, got.target)
