"""Train the paper-plan model on invented drawings.

    python -m training.train sheets 4000        make practice drawings from invented houses
    python -m training.train sheets 4000 --first 100000      the same from real Swiss flats
    python -m training.train run --minutes 60   train, or go on from the last save
    python -m training.train run --plans FOLDER --start saved.mean45.pt --save saved.sixth.pt
                                                the same with real plans whose answers are known
    python -m training.train export             write plan2cad/paper/plan.onnx
    python -m training.train export --nets saved.third.pt saved.fourth.pt     the mean of two
"""

import argparse
import math
import random
import time
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import torch
from torch.utils.data import DataLoader, IterableDataset

from plan2cad.paper.clean import flatten

from . import hard, swiss
from .net import CLASSES, Net
from .paper import age
from .plans import make, render

HERE = Path(__file__).parent
SHEETS, SAVED = HERE / "sheets", HERE / "saved.pt"
MODEL = HERE.parent / "plan2cad" / "paper" / "plan.onnx"
CROP = 256
REAL = 100_000  # drawings from here on use real layouts
HARD = 200_000  # and from here on the awkward cases
HARD_REAL = 250_000  # of these, the ones that use real layouts only
SCAN = 300_000  # and from here on real scans, marked by the model itself where it is sure


def sheet(seed: int) -> None:
    """One drawing: ink in the first channel, the answer bits in the second."""
    path = SHEETS / f"{seed}.png"
    if path.exists():
        return
    rnd = random.Random(seed)
    for _ in range(5):
        try:
            plan = (hard.make(rnd, seed >= HARD_REAL) if seed >= HARD else
                    swiss.make(rnd) if seed >= REAL else make(rnd))
            break
        except Exception:  # an impossible layout; try the next one
            continue
    else:
        return
    x0, y0, x1, y1 = plan.walls.bounds
    least = max(8.0, max(x1 - x0, y1 - y0) / 2400)
    scale, margin = rnd.uniform(least, max(24, least)), rnd.uniform(300, 2300)
    ink, answer = (hard.render if seed >= HARD else render)(plan, rnd, scale, margin)
    part = path.with_suffix(".part.png")
    cv2.imwrite(str(part), np.vstack([ink, answer]))
    part.replace(path)


def project(file: Path) -> str:
    """Real plans are called PROJECT_PAGE_FLOOR."""
    return file.stem.rsplit("_", 2)[0]


def held(file: Path) -> bool:
    """A quarter of the real projects, with all their floors, is never trained on."""
    return zlib.crc32(project(file).encode()) % 4 == 0


class Crops(IterableDataset):
    def __init__(self, files, seed: int, count: int | None = None, plans=()) -> None:
        self.files, self.seed, self.count = files, seed, count
        # Every project counts the same, however many floors it has.
        self.plans = {}
        for file in plans:
            self.plans.setdefault(project(file), []).append(file)
        self.names = sorted(self.plans)
        # The awkward cases make up half of the practice, however many drawings there are.
        self.tough = [f for f in files if HARD <= int(f.stem) < SCAN]
        self.scans = [f for f in files if int(f.stem) >= SCAN]

    def __iter__(self):
        info = torch.utils.data.get_worker_info()
        part, parts = (info.id, info.num_workers) if info else (0, 1)
        cv2.setNumThreads(1)
        rng = np.random.default_rng([self.seed, part])
        left = math.inf if self.count is None else self.count // parts
        while left > 0:
            if self.names and rng.random() < (0.55 if self.files else 1):
                floors = self.plans[self.names[rng.integers(len(self.names))]]
                both = cv2.imread(str(floors[rng.integers(len(floors))]), 0)
                half = both.shape[0] // 2
                for _ in range(4):
                    left -= 1
                    yield self.crop(both[:half], both[half:], rng, plan=True)
                continue
            luck = rng.random()
            pool = self.scans if self.scans and luck < 0.15 else (
                self.tough if self.tough and luck < 0.6 else self.files)
            chosen = pool[rng.integers(len(pool))]
            both = cv2.imread(str(chosen), 0)
            if both is None:  # a drawing that was cut off while it was being saved
                continue
            half = both.shape[0] // 2
            for _ in range(4):
                left -= 1
                yield self.crop(both[:half], both[half:], rng, int(chosen.stem) >= SCAN)

    @staticmethod
    def crop(ink, answer, rng, scan=False, plan=False):
        h, w = ink.shape
        zoom = rng.uniform(0.55, 1.25) if plan else rng.uniform(0.75, 1.3)
        turn = math.radians(rng.normal(0, 1.5) + 90 * rng.integers(4))
        flip = rng.choice([-1, 1])
        # A little more than the crop, so that the light is evened out as on a whole sheet.
        size = CROP + 64
        c, s = math.cos(turn) * zoom, math.sin(turn) * zoom
        x, y = rng.uniform(0.05, 0.95) * w, rng.uniform(0.05, 0.95) * h
        if plan and rng.random() < 0.7:  # big halls are mostly empty: go where something is
            bit = (1, 2, 2, 4, 8)[rng.integers(5)]
            spots = np.flatnonzero(answer[::4, ::4] & bit)
            if len(spots):
                row, column = divmod(int(spots[rng.integers(len(spots))]), (w + 3) // 4)
                x, y = (v * 4 + rng.uniform(-90, 90) / zoom for v in (column, row))
        m = np.array([[c * flip, -s, 0], [s * flip, c, 0]], np.float32)
        m[:, 2] = size / 2 - m[:, :2] @ (x, y)
        a = cv2.warpAffine(ink, m, (size, size), flags=cv2.INTER_AREA if zoom < 1 else
                           cv2.INTER_LINEAR, borderValue=255)
        b = cv2.warpAffine(answer, m, (size, size), flags=cv2.INTER_NEAREST,
                           borderValue=128 if plan else 0)
        # A scan has its own age already; now and then it gets a little more.
        a = flatten(a if scan and rng.random() < 0.6 else age(a, rng))[32:-32, 32:-32]
        b = b[32:-32, 32:-32]
        # The last layer says where the answer counts.
        bits = np.stack([(b >> n) & 1 for n in range(len(CLASSES))] + [1 - (b >> 7)])
        return (torch.from_numpy(a.astype(np.float32) / 255)[None],
                torch.from_numpy(bits.astype(np.float32)))


def loss_of(out, goal):
    counts, goal = goal[:, 4:], goal[:, :4]
    weight = torch.tensor([1.0, 3.0, 3.0, 1.0]).view(1, 4, 1, 1)
    plain = torch.nn.functional.binary_cross_entropy_with_logits(
        out, goal, reduction="none")
    plain = plain * counts
    p = torch.sigmoid(out) * counts
    goal = goal * counts
    both = (p * goal).sum((0, 2, 3))
    dice = 1 - (2 * both + 1) / (p.sum((0, 2, 3)) + goal.sum((0, 2, 3)) + 1)
    return (plain * weight).mean() * 4 + dice.mean()


def score(net, loader) -> list[float]:
    """Overlap (intersection over union) for every class on drawings never trained on."""
    net.eval()
    both, either = torch.zeros(4), torch.zeros(4)
    with torch.no_grad():
        for x, goal in loader:
            counts, goal = goal[:, 4:] > 0, goal[:, :4] * goal[:, 4:]
            on = (net(x) > 0) & counts
            both += (on & (goal > 0)).sum((0, 2, 3))
            either += (on | (goal > 0)).sum((0, 2, 3))
    net.train()
    return [round(v, 3) for v in (both / either.clamp(min=1)).tolist()]


def run(minutes: float, batch: int, speed: float, steps_total: int, fresh: bool,
        real_only: bool = False, threads: int = 4, plans: Path | None = None,
        start: Path | None = None, saved: Path = SAVED) -> None:
    torch.set_num_threads(threads)
    files = sorted(SHEETS.glob("*[0-9].png"), key=lambda p: int(p.stem))
    real = [f for f in files if REAL <= int(f.stem) < HARD]
    tough = [f for f in files if HARD <= int(f.stem) < SCAN]
    hold = files[:40] + real[:40] + tough[:80]
    unseen = [f for f in tough if int(f.stem) >= HARD_REAL][:80]  # to compare two nets with
    use = [f for f in files if f not in {*hold, *unseen}]
    if real_only:
        use = [f for f in use if REAL <= int(f.stem) < HARD or int(f.stem) >= HARD_REAL]
        hold = [*real[:40], *unseen]
    net = Net()
    best = torch.optim.AdamW(net.parameters(), lr=speed, weight_decay=0.01)
    step = 0
    slow = {k: v.clone() for k, v in net.state_dict().items()}
    begin_at = saved if saved.exists() else start
    if begin_at:
        old = torch.load(begin_at, weights_only=True)
        fresh = fresh or "best" not in old
        old.setdefault("net", old["slow"])
        net.load_state_dict(old["net"])
        slow = old["slow"]
        if fresh:  # go on from the averaged weights with a new learning rate
            net.load_state_dict(slow)
        else:
            best.load_state_dict(old["best"])
            step = old["step"]
    known = sorted(p for p in plans.glob("*.png") if ".part" not in p.name) if plans else []
    print(f"{sum(p.numel() for p in net.parameters()) / 1000:.0f} thousand weights, "
          f"{len(use)} drawings, {len(known)} real floors, from step {step}", flush=True)
    test = list(DataLoader(Crops(hold, 1, 160), batch_size=8))
    unseen_plans = list(DataLoader(Crops([], 1, 240, [p for p in known if held(p)]), batch_size=8
                                   )) if known else []
    feed = iter(DataLoader(Crops(use, 1000 + step, plans=[p for p in known if not held(p)]),
                           batch_size=batch, num_workers=2, prefetch_factor=4))
    begin, told, total = time.time(), time.time(), 0.0

    def save():
        temporary = saved.with_suffix(".tmp")
        torch.save({"net": net.state_dict(), "best": best.state_dict(), "slow": slow,
                    "step": step}, temporary)
        temporary.replace(saved)

    def tell(first):
        eye = Net()
        eye.load_state_dict(slow)
        print(f"step {step}, {(time.time() - begin) / 60:.0f} min, loss {total / 100:.3f}, "
              f"overlap {dict(zip(CLASSES, score(eye, test)))}"
              + (f", unseen real plans {score(eye, unseen_plans)}" if unseen_plans else ""),
              flush=True)

    tell(True)
    while time.time() - begin < minutes * 60 and step < steps_total:
        x, goal = next(feed)
        rate = speed * min(1, (step + 1) / 200) * (
            0.02 + 0.98 * 0.5 * (1 + math.cos(math.pi * min(1, step / steps_total))))
        for group in best.param_groups:
            group["lr"] = rate
        loss = loss_of(net(x), goal)
        best.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(net.parameters(), 2.0)
        best.step()
        step += 1
        total = total * 0.99 + loss.item()
        keep = 0.998 if fresh else min(0.998, step / (step + 20))
        for k, v in net.state_dict().items():
            slow[k] = v.clone() if not v.is_floating_point() else slow[k] * keep + v * (1 - keep)
        if time.time() - told > 300:
            told = time.time()
            save()
            tell(False)
    save()
    tell(True)


class Together(torch.nn.Module):
    """The mean answer of several trained nets: steadier on real scans than either alone."""

    def __init__(self, files: list[Path]):
        super().__init__()
        self.nets = torch.nn.ModuleList()
        for file in files:
            net = Net()
            net.load_state_dict(torch.load(file, weights_only=True)["slow"])
            self.nets.append(net)

    def forward(self, ink):
        return sum(torch.sigmoid(net(ink)) for net in self.nets) / len(self.nets)


def export(files: list[Path]) -> None:
    whole = Together(files).eval()
    torch.onnx.export(whole, torch.zeros(1, 1, 256, 256), str(MODEL), dynamo=False,
                      input_names=["ink"], output_names=["parts"], opset_version=17,
                      dynamic_axes={"ink": {2: "h", 3: "w"}, "parts": {2: "h", 3: "w"}})
    print(MODEL, MODEL.stat().st_size // 1000, "kB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=["sheets", "run", "export"])
    parser.add_argument("count", nargs="?", type=int, default=4000)
    parser.add_argument("--first", type=int, default=0)
    parser.add_argument("--minutes", type=float, default=60)
    parser.add_argument("--batch", type=int, default=10)
    parser.add_argument("--speed", type=float, default=2e-3)
    parser.add_argument("--steps", type=int, default=9000)
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--real", action="store_true", help="only layouts of real buildings")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--plans", type=Path, help="folder of real plans with their answers")
    parser.add_argument("--start", help="saved file to begin with")
    parser.add_argument("--save", default=SAVED.name, help="file to save in")
    parser.add_argument("--nets", nargs="*", default=[], help="saved files to average")
    given = parser.parse_args()
    if given.job == "sheets":
        SHEETS.mkdir(exist_ok=True)
        cv2.setNumThreads(1)
        with ProcessPoolExecutor(given.workers) as pool:
            for _ in pool.map(sheet, range(given.first, given.first + given.count),
                              chunksize=20):
                pass
        print(len(list(SHEETS.glob("*[0-9].png"))), "drawings")
    elif given.job == "run":
        run(given.minutes, given.batch, given.speed, given.steps, given.fresh, given.real,
            given.threads, given.plans, HERE / given.start if given.start else None,
            HERE / given.save)
    else:
        export([HERE / name for name in given.nets] or [SAVED])
