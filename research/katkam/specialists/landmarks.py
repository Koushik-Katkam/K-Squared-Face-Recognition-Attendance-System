"""Standalone 5-landmark ROI refinement specialist with per-landmark uncertainty."""

from __future__ import annotations

import torch
import torch.nn as nn

from ..blocks import ConvBNAct, InvertedResidualBlock


class KatkamLandmarkSpecialist(nn.Module):
    """Predicts 5 normalized (x, y) landmarks and 5 log-variance uncertainty estimates."""

    def __init__(self, in_channels: int = 3, base_width: int = 32) -> None:
        super().__init__()
        self.backbone = nn.Sequential(
            ConvBNAct(in_channels, base_width, kernel_size=3, stride=2, act="silu"),
            InvertedResidualBlock(base_width, base_width * 2, stride=2, expand_ratio=2),
            InvertedResidualBlock(base_width * 2, base_width * 2, stride=1, expand_ratio=2),
            InvertedResidualBlock(base_width * 2, base_width * 4, stride=2, expand_ratio=3),
            InvertedResidualBlock(base_width * 4, base_width * 4, stride=1, expand_ratio=2),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )
        feat_dim = base_width * 4
        self.coords = nn.Sequential(
            nn.Linear(feat_dim, feat_dim),
            nn.SiLU(inplace=True),
            nn.Linear(feat_dim, 10),
            nn.Sigmoid(),
        )
        self.log_var = nn.Sequential(
            nn.Linear(feat_dim, 64),
            nn.SiLU(inplace=True),
            nn.Linear(64, 5),
        )

    def forward(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        feat = self.backbone(x)
        return {
            "landmarks": self.coords(feat).view(-1, 5, 2),
            "log_var": self.log_var(feat).clamp(-6.0, 4.0),
        }
