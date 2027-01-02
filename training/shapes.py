"""Teaches a very small network what one piece of pen ink is: a cross, an arrow, a ring, a line or
something else, such as a letter. Every stroke is drawn here; the letters are those of NIST (public
domain, train part) and of fonts under the SIL licence that no test uses.

python -m training.shapes OUT.onnx LETTERS.zip FONT.ttf ...
"""

import gzip
import sys
import zipfile
from pathlib import Path

import cv2
import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont
from torch import nn

from plan2cad.marks import ink

KINDS = ink.KINDS
MANY = 180_000


def _wavy(points, rng, much):
    """A hand shakes in slow waves."""
    p = np.asarray(points, float)
    n, t = len(p), np.linspace(0, 1, len(p))
    size = np.hypot(*np.ptp(p, axis=0))
    for k in range(1, 5):
        for axis in (0, 1):
            p[:, axis] += rng.normal(0, much / k) * size * np.sin(2 * np.pi * k * t + rng.uniform(
                0, 6.3))
    return p + rng.normal(0, 0.15, (n, 2))


def _stroke(m, points, thick, rng):
    """The pen presses harder in some places."""
    p = np.asarray(points) * 8
    press = thick * (1 + 0.25 * np.sin(np.linspace(0, rng.uniform(1, 7), len(p)) + rng.uniform(
        0, 6)) * rng.random())
    for a, b, w in zip(p, p[1:], press):
        cv2.line(m, np.round(a).astype(int).tolist(), np.round(b).astype(int).tolist(), 255,
                 max(1, round(float(w))), cv2.LINE_AA, 3)


def _straight(a, b, rng, bend=0.05, many=24):
    a, b = np.asarray(a, float), np.asarray(b, float)
    t = np.linspace(0, 1, many)[:, None]
    side = np.array([a[1] - b[1], b[0] - a[0]])
    return a + (b - a) * t + side * np.sin(np.pi * t) * rng.normal(0, bend)


def _round(turn):
    return np.array([[np.cos(turn), -np.sin(turn)], [np.sin(turn), np.cos(turn)]])


def cross(m, c, size, thick, rng):
    first = rng.uniform(0, np.pi)
    second = first + np.radians(rng.uniform(48, 132))
    one = size * rng.uniform(0.75, 1.0)
    for turn, long in ((first, one), (second, one * rng.uniform(0.62, 1.0))):
        way = np.array([np.cos(turn), np.sin(turn)])
        at = c + way * rng.uniform(-0.16, 0.16) * long
        line = _straight(at - way * long / 2, at + way * long / 2, rng)
        if rng.random() < 0.15:  # the pen is already on its way to the next stroke
            line = np.vstack([line, line[-1] + rng.normal(0, 0.12 * size, 2)])
        _stroke(m, _wavy(line, rng, 0.012), thick, rng)


def arrow(m, c, size, thick, rng):
    way = _round(rng.uniform(0, 2 * np.pi)) @ np.array([1.0, 0])
    tail, tip = c - way * size / 2, c + way * size / 2
    _stroke(m, _wavy(_straight(tail, tip, rng, 0.08), rng, 0.012), thick, rng)
    long = size * rng.uniform(0.16, 0.5)
    ends = [tip - _round(np.radians(rng.uniform(20, 55) * s)) @ way * long * rng.uniform(0.7, 1.2)
            for s in (1, -1)]
    slip = rng.normal(0, 0.02 * size, 2)
    for end in ends:
        _stroke(m, _wavy(_straight(tip + slip, end, rng), rng, 0.01), thick, rng)
    if rng.random() < 0.15:
        _stroke(m, _straight(*ends, rng), thick, rng)


def ring(m, c, size, thick, rng):
    begin = rng.uniform(0, 2 * np.pi)
    t = np.linspace(begin, begin + 2 * np.pi * rng.uniform(0.86, 1.2), 60)
    p = np.column_stack([np.cos(t) * size / 2, np.sin(t) * size / 2 * rng.uniform(0.18, 1)])
    p *= (1 + rng.uniform(-0.12, 0.12) * np.linspace(0, 1, 60))[:, None]
    _stroke(m, _wavy(p @ _round(rng.uniform(0, 3.2)).T + c, rng, 0.02), thick, rng)


def line(m, c, size, thick, rng):
    way = _round(rng.uniform(0, 2 * np.pi)) @ np.array([size / 2, 0])
    _stroke(m, _wavy(_straight(c - way, c + way, rng, 0.05), rng, 0.012), thick, rng)


def scribble(m, c, size, thick, rng):
    n = rng.integers(4, 12)
    x = np.linspace(-0.5, 0.5, n) * size
    y = np.where(np.arange(n) % 2, 0.5, -0.5) * size * rng.uniform(0.2, 0.7)
    p = np.column_stack([x, y]) + rng.normal(0, 0.05 * size, (n, 2))
    _stroke(m, p @ _round(rng.uniform(0, 3.2)).T + c, thick, rng)


def bent(m, c, size, thick, rng):
    """Ticks, corners, hooks and forks: strokes that meet and do not cross."""
    way = _round(rng.uniform(0, 2 * np.pi))
    a = way @ np.array([size * rng.uniform(0.3, 0.7), 0])
    b = _round(np.radians(rng.uniform(35, 140))) @ a * rng.uniform(0.4, 1.4)
    _stroke(m, _wavy(np.vstack([_straight(c + a, c, rng), _straight(c, c + b, rng)]), rng, 0.012),
            thick, rng)
    if rng.random() < 0.4:
        d = _round(np.radians(rng.uniform(150, 215))) @ a * rng.uniform(0.3, 1)
        _stroke(m, _straight(c, c + d, rng), thick, rng)


def letters_of(path: Path) -> list[np.ndarray]:
    """Written letters and figures, but for the x, which is a cross."""
    with zipfile.ZipFile(path) as z:
        def get(name):
            return gzip.decompress(z.read("gzip/emnist-byclass-" + name))

        names = {int(a): chr(int(b)) for a, b in (
            row.split() for row in z.read("gzip/emnist-byclass-mapping.txt").decode().split("\n")
            if row.strip())}
        pictures = np.frombuffer(get("train-images-idx3-ubyte.gz"), np.uint8, offset=16).reshape(
            -1, 28, 28).transpose(0, 2, 1)
        what = np.frombuffer(get("train-labels-idx1-ubyte.gz"), np.uint8, offset=8)
    keep = np.flatnonzero(~np.isin(what, [k for k, c in names.items() if c in "xX"]))
    return [pictures[i] for i in np.random.default_rng(3).choice(keep, 40_000, False)]


SIGNS = "abcdefghijklmnopqrstuvwyzABCDEFGHIJKLMNOPQRSTUVWYZ0123456789?&%"


def write(m, c, size, rng, letters, fonts):
    """A letter, or two or three that run into each other."""
    at = c[0] - size * 0.4
    for _ in range(rng.choice([1, 1, 1, 2, 3])):
        if rng.random() < 0.5:
            g = letters[rng.integers(len(letters))]
        else:
            font = ImageFont.truetype(fonts[rng.integers(len(fonts))], 40)
            page = Image.new("L", (90, 90))
            ImageDraw.Draw(page).text((25, 15), SIGNS[rng.integers(len(SIGNS))], font=font,
                                      fill=255, stroke_width=int(rng.integers(0, 3)))
            g = np.array(page.rotate(rng.uniform(-15, 15), resample=Image.BICUBIC))
        ys, xs = np.nonzero(g > 60)
        if not len(xs):
            continue
        g = g[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        k = size * rng.uniform(0.6, 1) / g.shape[0]
        g = cv2.resize(g, (max(2, int(g.shape[1] * k)), max(2, int(g.shape[0] * k))),
                       interpolation=cv2.INTER_CUBIC)
        x, y = int(at), int(c[1] - g.shape[0] / 2)
        if x < 0 or y < 0 or x + g.shape[1] > m.shape[1] or y + g.shape[0] > m.shape[0]:
            break
        np.maximum(m[y:y + g.shape[0], x:x + g.shape[1]], g,
                   out=m[y:y + g.shape[0], x:x + g.shape[1]])
        at += g.shape[1] * rng.uniform(0.8, 1.0)


def word(m, c, size, rng, fonts):
    """A short word of a thick pen or a small hand, whose letters ran together into one bar."""
    font = ImageFont.truetype(fonts[rng.integers(len(fonts))], 48)
    said = "".join(rng.choice(list(SIGNS[:25]), rng.integers(3, 10)))
    if rng.random() < 0.25:
        said = said.upper()
    page = Image.new("L", (700, 130))
    ImageDraw.Draw(page).text((40, 30), said, font=font, fill=255,
                              stroke_width=int(rng.integers(1, 8)))
    g = np.array(page.rotate(rng.uniform(-12, 12), resample=Image.BICUBIC, expand=True))
    ys, xs = np.nonzero(g > 60)
    if not len(xs):
        return
    g = g[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    k = size / max(g.shape)
    g = cv2.resize(g, (max(2, int(g.shape[1] * k)), max(2, int(g.shape[0] * k))),
                   interpolation=cv2.INTER_AREA)
    y, x = (int(c[1 - a] - g.shape[a] / 2) for a in (0, 1))
    m[y:y + g.shape[0], x:x + g.shape[1]] = g


def hide(on, size, rng):
    """A thick printed wall, a filled column or dark words lie over the mark: the pen is seen on
    both sides of it and not between."""
    h, w = on.shape
    print_ = np.zeros((h, w), np.uint8)
    for _ in range(rng.integers(1, 4)):
        a = rng.choice([0, 90, rng.uniform(0, 180)]) + rng.normal(0, 4)
        way = np.array([np.cos(np.radians(a)), np.sin(np.radians(a))])
        at = np.array([w, h]) / 2 + rng.normal(0, 0.28 * size, 2)
        ends = [np.round(at + s * way * 2 * size).astype(int).tolist() for s in (1, -1)]
        if rng.random() < 0.25:
            ends = [np.round(at + s * way * 0.12 * size).astype(int).tolist() for s in (1, -1)]
        cv2.line(print_, *ends, 1, max(1, round(size * rng.uniform(0.03, 0.26))))
    some = rng.random((h, w)) < rng.choice([0.0, 0.0, 0.1, 0.25])  # the pen shines through
    return on & ((print_ == 0) | some)


def sample(rng, letters, fonts, hidden=0.35):
    """One piece of ink as the finder would cut it out, and what it is."""
    size = float(np.exp(rng.uniform(np.log(16), np.log(260))))
    side = int(size * 1.7) + 24
    m, c = np.zeros((side, side), np.uint8), np.array([side / 2, side / 2])
    thick = max(1.5, min(rng.uniform(2, 9), 0.24 * size))
    kind = rng.choice(["cross", "cross", "arrow", "ring", "line", "scribble", "bent", "letter",
                       "letter", "letter", "word"])
    if kind == "letter":
        write(m, c, size, rng, letters, fonts)
    elif kind == "word":
        word(m, c, size, rng, fonts)
    else:
        globals()[str(kind)](m, c, size, thick, rng)
    # The camera, and the printed lines that take a piece out of the ink.
    m = cv2.GaussianBlur(m, (0, 0), rng.uniform(0.4, 1.6)).astype(np.float32)
    m += rng.normal(0, rng.uniform(0, 25), m.shape)
    on = m > rng.uniform(60, 150)
    for _ in range(rng.choice([0, 0, 0, 1, 2])):
        at, wide = rng.integers(0, side), rng.integers(1, 3)
        cut = (slice(at, at + wide),) if rng.random() < 0.5 else (slice(None), slice(at, at + wide))
        on[cut] &= rng.random(on[cut].shape) < 0.6
    full = int(on.sum())
    covered = rng.random() < hidden
    if covered:
        on = hide(on, size, rng)
    if rng.random() < 0.3:
        on = cv2.dilate(on.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    # What stands close together is one piece, as the finder joins it across a gap.
    near = on.astype(np.uint8)
    if covered:
        gap = int(rng.integers(3, 24))
        near = cv2.morphologyEx(near, cv2.MORPH_CLOSE, np.ones((gap, gap), np.uint8)) | near
    n, label, stats, _ = cv2.connectedComponentsWithStats(near, connectivity=8)
    if n < 2:
        return None
    k = 1 + int(stats[1:, 4].argmax())
    part = (label == k) & on
    much = int(part.sum())
    if much < 25 or covered and much < 0.4 * full:
        return None
    ys, xs = np.nonzero(part)
    x, y, w, h = xs.min(), ys.min(), np.ptp(xs) + 1, np.ptp(ys) + 1
    if max(w, h) < (0.55 if covered else 0.7) * size and kind != "letter":
        return None  # too little is left to say what it was
    name = {"ring": "loop", "scribble": "other", "bent": "other", "letter": "other",
            "word": "other"}.get(str(kind), str(kind))
    return ink.small(part[y:y + h, x:x + w]), KINDS.index(name)


class Net(nn.Module):
    def __init__(self):
        super().__init__()
        def step(a, b):
            return [nn.Conv2d(a, b, 3, padding=1), nn.BatchNorm2d(b), nn.ReLU(), nn.MaxPool2d(2)]
        self.body = nn.Sequential(*step(1, 16), *step(16, 32), *step(32, 48), nn.Flatten(),
                                  nn.Dropout(0.2), nn.Linear(48 * 25, 48), nn.ReLU(),
                                  nn.Linear(48, len(KINDS)))

    def forward(self, x):
        return self.body(x)


def main(out: str, letters: str, *fonts: str) -> None:
    torch.set_num_threads(3)
    torch.manual_seed(1)
    found = letters_of(Path(letters))
    rng = np.random.default_rng(20)
    made = []
    while len(made) < MANY:
        got = sample(rng, found, fonts)
        if got is not None:
            made.append(got)
    x = torch.tensor(np.stack([a for a, _ in made]))[:, None]
    y = torch.tensor([b for _, b in made])
    held = MANY // 10
    net, rounds = Net(), 12
    steps = rounds * ((MANY - held) // 128)
    optim = torch.optim.AdamW(net.parameters(), 2e-3, weight_decay=1e-3)
    plan = torch.optim.lr_scheduler.OneCycleLR(optim, 4e-3, total_steps=steps + 1)
    for turn in range(rounds):
        net.train()
        for pick in torch.randperm(MANY - held).split(128)[:(MANY - held) // 128]:
            loss = nn.functional.cross_entropy(net(x[held + pick]), y[held + pick],
                                               label_smoothing=0.02)
            optim.zero_grad()
            loss.backward()
            optim.step()
            plan.step()
        net.eval()
        with torch.no_grad():
            said = net(x[:held]).argmax(1)
        right = [f"{k} {float((said[y[:held] == i] == i).float().mean()):.3f}"
                 for i, k in enumerate(KINDS)]
        print(turn, *right, flush=True)
    torch.onnx.export(nn.Sequential(net, nn.Softmax(1)), x[:1], out, input_names=["ink"],
                      output_names=["kind"], dynamic_axes={"ink": {0: "n"}, "kind": {0: "n"}},
                      dynamo=False)


if __name__ == "__main__":
    main(*sys.argv[1:])
