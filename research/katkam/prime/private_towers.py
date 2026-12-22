"""Guaranteed private task-specific neural paths for recognition, quality, and PAD."""

from __future__ import annotations

import torch
import torch.nn as nn

from ..blocks import CentralDifferenceConv2d, ConvBNAct, InvertedResidualBlock, SqueezeExcite


class PrivateTaskTowers(nn.Module):
    """Each task owns an isolated private encoder operating directly on the aligned ROI."""

    def __init__(self, out_dim: int = 256) -> None:
        super().__init__()
        self.recognition = nn.Sequential(
            ConvBNAct(3, 64, kernel_size=3, stride=2, act="prelu"),
            InvertedResidualBlock(64, 128, stride=2, expand_ratio=2),
            InvertedResidualBlock(128, 128, stride=1, expand_ratio=2),
            InvertedResidualBlock(128, out_dim, stride=2, expand_ratio=4),
            InvertedResidualBlock(out_dim, out_dim, stride=1, expand_ratio=2),
            SqueezeExcite(out_dim),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )
        self.quality = nn.Sequential(
            ConvBNAct(3, 32, kernel_size=3, stride=2, act="silu"),
            InvertedResidualBlock(32, 64, stride=2, expand_ratio=2),
            InvertedResidualBlock(64, out_dim, stride=2, expand_ratio=2),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )
        # Private PAD path uses CDC to preserve screen/print texture independently of identity compression.
        self.pad = nn.Sequential(
            CentralDifferenceConv2d(3, 32, kernel_size=3, stride=2, padding=1, theta=0.7),
            nn.BatchNorm2d(32),
            nn.SiLU(inplace=True),
            CentralDifferenceConv2d(32, 64, kernel_size=3, stride=2, padding=1, theta=0.7),
            nn.BatchNorm2d(64),
            nn.SiLU(inplace=True),
            CentralDifferenceConv2d(64, out_dim, kernel_size=3, stride=2, padding=1, theta=0.7),
            nn.BatchNorm2d(out_dim),
            nn.SiLU(inplace=True),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )
        self.out_dim = out_dim

    def forward_task(self, task: str, x: torch.Tensor) -> torch.Tensor:
        if task == "recognition":
            return self.recognition(x)
        if task == "quality":
            return self.quality(x)
        if task == "pad":
            return self.pad(x)
        raise ValueError(f"Unknown task '{task}'.")
