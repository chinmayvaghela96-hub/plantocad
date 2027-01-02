"""A small U-shaped network, light enough to train and run without a graphics card."""

import torch
from torch import nn

CLASSES = ("wall", "door", "window", "swing")


class Step(nn.Module):
    def __init__(self, a: int, b: int, spread: int = 1) -> None:
        super().__init__()
        self.path = nn.Sequential(
            nn.Conv2d(a, a, 5, padding=2 * spread, dilation=spread, groups=a, bias=False),
            nn.BatchNorm2d(a), nn.Conv2d(a, 2 * b, 1), nn.ReLU(inplace=True),
            nn.Conv2d(2 * b, b, 1, bias=False), nn.BatchNorm2d(b))
        self.same = nn.Identity() if a == b else nn.Conv2d(a, b, 1, bias=False)

    def forward(self, x):
        return torch.relu(self.path(x) + self.same(x))


class Net(nn.Module):
    """Works on blocks of 4 x 4 pixels, which keeps every pixel but is quick to compute."""

    def __init__(self, widths=(40, 64, 112, 160), extra: int = 0) -> None:
        super().__init__()
        first = widths[0]
        self.stem = nn.Sequential(
            nn.PixelUnshuffle(4), nn.Conv2d(16, first, 3, padding=1, bias=False),
            nn.BatchNorm2d(first), nn.ReLU(inplace=True), Step(first, first), Step(first, first))
        self.down = nn.ModuleList(
            nn.Sequential(nn.Conv2d(a, b, 2, stride=2), Step(b, b), Step(b, b))
            for a, b in zip(widths, widths[1:]))
        self.deep = nn.Sequential(*[Step(widths[-1], widths[-1], s) for s in (2, 4, 1)])
        self.up = nn.ModuleList(
            nn.Conv2d(b, a, 1) for a, b in zip(widths, widths[1:]))
        self.join = nn.ModuleList(
            nn.Sequential(Step(a, a), Step(a, a)) for a in widths[:-1])
        self.last = nn.Sequential(nn.Conv2d(first, 16 * (len(CLASSES) + extra), 3, padding=1),
                                  nn.PixelShuffle(4))

    def forward(self, x):
        x = self.stem(x)
        kept = []
        for down in self.down:
            kept.append(x)
            x = down(x)
        x = self.deep(x)
        for up, join, skip in zip(reversed(self.up), reversed(self.join), reversed(kept)):
            x = nn.functional.interpolate(up(x), scale_factor=2.0, mode="nearest")
            x = join(x + skip)
        return self.last(x)
