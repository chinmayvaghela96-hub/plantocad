"""A candidate for the paper-plan model: a small transformer that has seen photos, with a U-Net.

The encoder is PVTv2-B0 (Wang et al., weights from timm, trained on ImageNet; both Apache-2.0).
MitUNet (Parashchuk et al., 2026) uses SegFormer's MiT encoder in this place, but those weights
may not be used commercially. The decoder has scSE attention as MitUNet's does, and fine detail
comes past the encoder from blocks of 4 x 4 pixels as in net.py.
"""

import torch
from torch import nn

from .net import CLASSES, Step

WIDTHS = (32, 64, 160, 256)


class Heed(nn.Module):
    """scSE: weighs the channels by the whole picture and every place by its channels."""

    def __init__(self, width: int) -> None:
        super().__init__()
        self.channels = nn.Sequential(
            nn.AdaptiveAvgPool2d(1), nn.Conv2d(width, width // 4, 1), nn.ReLU(inplace=True),
            nn.Conv2d(width // 4, width, 1), nn.Sigmoid())
        self.places = nn.Sequential(nn.Conv2d(width, 1, 1), nn.Sigmoid())

    def forward(self, x):
        return x * self.channels(x) + x * self.places(x)


class Bigger(nn.Module):
    def __init__(self, known: bool = True, heed: bool = True, extra: int = 0) -> None:
        super().__init__()
        import timm

        self.encoder = timm.create_model("pvt_v2_b0.in1k", pretrained=known, features_only=True)
        fine, widths = 40, (48, 72, 112, 144)
        self.fine = nn.Sequential(
            nn.PixelUnshuffle(4), nn.Conv2d(16, fine, 3, padding=1, bias=False),
            nn.BatchNorm2d(fine), nn.ReLU(inplace=True), Step(fine, fine))
        self.side = nn.ModuleList(nn.Conv2d(a, b, 1) for a, b in zip(WIDTHS, widths))
        self.side[0] = nn.Conv2d(WIDTHS[0] + fine, widths[0], 1)
        self.up = nn.ModuleList(nn.Conv2d(b, a, 1) for a, b in zip(widths, widths[1:]))
        self.join = nn.ModuleList(
            nn.Sequential(Step(a, a), Step(a, a), Heed(a) if heed else nn.Identity())
            for a in widths[:-1])
        self.last = nn.Sequential(
            nn.Conv2d(widths[0], 16 * (len(CLASSES) + extra), 3, padding=1), nn.PixelShuffle(4))

    def forward(self, ink):
        seen = self.encoder(((ink - 0.45) / 0.225).expand(-1, 3, -1, -1))
        sides = [self.side[0](torch.cat([seen[0], self.fine(ink)], 1)),
                 *(s(x) for s, x in zip(list(self.side)[1:], seen[1:]))]
        x = sides[-1]
        for up, join, side in zip(reversed(self.up), reversed(self.join), reversed(sides[:-1])):
            x = join(nn.functional.interpolate(up(x), scale_factor=2.0, mode="nearest") + side)
        return self.last(x)
