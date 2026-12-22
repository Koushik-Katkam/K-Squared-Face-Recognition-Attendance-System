"""KATKAM-A — Multiscale FPN face detector with 5-landmark head (Nano / Small / Base)."""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F

from ..blocks import ConvBNAct, InvertedResidualBlock

DETECTOR_VARIANTS: dict[str, tuple[int, int, int, int]] = {
    "nano": (16, 32, 64, 96),
    "small": (24, 48, 96, 144),
    "base": (32, 64, 128, 192),
}


class _DetectionHead(nn.Module):
    def __init__(self, fpn_channels: int, num_anchors: int) -> None:
        super().__init__()
        self.cls_head = nn.Sequential(
            ConvBNAct(fpn_channels, fpn_channels, kernel_size=3, act="silu"),
            nn.Conv2d(fpn_channels, num_anchors, kernel_size=1),
        )
        self.box_head = nn.Sequential(
            ConvBNAct(fpn_channels, fpn_channels, kernel_size=3, act="silu"),
            nn.Conv2d(fpn_channels, num_anchors * 4, kernel_size=1),
        )
        self.lmk_head = nn.Sequential(
            ConvBNAct(fpn_channels, fpn_channels, kernel_size=3, act="silu"),
            nn.Conv2d(fpn_channels, num_anchors * 10, kernel_size=1),
        )

    def forward(self, feat: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        b = feat.shape[0]
        cls = self.cls_head(feat).permute(0, 2, 3, 1).reshape(b, -1, 1)
        box = self.box_head(feat).permute(0, 2, 3, 1).reshape(b, -1, 4)
        lmk = self.lmk_head(feat).permute(0, 2, 3, 1).reshape(b, -1, 10)
        return cls, box, lmk


class KatkamDetector(nn.Module):
    """Anchor-based P3/P4/P5 FPN detector emitting presence logits, box deltas, and 5 landmarks."""

    def __init__(self, variant: str = "base", fpn_channels: int = 96, num_anchors: int = 2) -> None:
        super().__init__()
        if variant not in DETECTOR_VARIANTS:
            raise ValueError(f"Unknown detector variant '{variant}'. Choose from {sorted(DETECTOR_VARIANTS)}.")
        c1, c2, c3, c4 = DETECTOR_VARIANTS[variant]
        self.variant = variant
        self.num_anchors = num_anchors

        self.stem = nn.Sequential(
            ConvBNAct(3, c1, kernel_size=3, stride=2, act="silu"),
            ConvBNAct(c1, c1, kernel_size=3, stride=2, groups=c1, act="silu"),
        )
        self.stage_p3 = nn.Sequential(
            InvertedResidualBlock(c1, c2, stride=2, expand_ratio=2),
            InvertedResidualBlock(c2, c2, stride=1, expand_ratio=2),
        )
        self.stage_p4 = nn.Sequential(
            InvertedResidualBlock(c2, c3, stride=2, expand_ratio=4),
            InvertedResidualBlock(c3, c3, stride=1, expand_ratio=2),
            InvertedResidualBlock(c3, c3, stride=1, expand_ratio=2),
        )
        self.stage_p5 = nn.Sequential(
            InvertedResidualBlock(c3, c4, stride=2, expand_ratio=4),
            InvertedResidualBlock(c4, c4, stride=1, expand_ratio=2),
        )

        self.lat_p3 = nn.Conv2d(c2, fpn_channels, kernel_size=1)
        self.lat_p4 = nn.Conv2d(c3, fpn_channels, kernel_size=1)
        self.lat_p5 = nn.Conv2d(c4, fpn_channels, kernel_size=1)
        self.smooth_p3 = ConvBNAct(fpn_channels, fpn_channels, kernel_size=3, act="silu")
        self.smooth_p4 = ConvBNAct(fpn_channels, fpn_channels, kernel_size=3, act="silu")
        self.smooth_p5 = ConvBNAct(fpn_channels, fpn_channels, kernel_size=3, act="silu")

        self.head_p3 = _DetectionHead(fpn_channels, num_anchors)
        self.head_p4 = _DetectionHead(fpn_channels, num_anchors)
        self.head_p5 = _DetectionHead(fpn_channels, num_anchors)

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        s = self.stem(x)
        c3 = self.stage_p3(s)
        c4 = self.stage_p4(c3)
        c5 = self.stage_p5(c4)

        p5 = self.lat_p5(c5)
        p4 = self.lat_p4(c4) + F.interpolate(p5, size=c4.shape[-2:], mode="nearest")
        p3 = self.lat_p3(c3) + F.interpolate(p4, size=c3.shape[-2:], mode="nearest")

        p5 = self.smooth_p5(p5)
        p4 = self.smooth_p4(p4)
        p3 = self.smooth_p3(p3)

        out3 = self.head_p3(p3)
        out4 = self.head_p4(p4)
        out5 = self.head_p5(p5)

        cls = torch.cat([out3[0], out4[0], out5[0]], dim=1)
        box = torch.cat([out3[1], out4[1], out5[1]], dim=1)
        lmk = torch.cat([out3[2], out4[2], out5[2]], dim=1)
        return cls, box, lmk
