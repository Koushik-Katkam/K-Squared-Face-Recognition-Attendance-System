"""Standalone recognition-utility quality specialist (blur, pose, occlusion, exposure + overall)."""

from __future__ import annotations

import torch
import torch.nn as nn

from ..blocks import ConvBNAct, InvertedResidualBlock


class KatkamQualitySpecialist(nn.Module):
    """Predicts calibrated recognition suitability and 4 diagnostic sub-scores in [0, 1]."""

    def __init__(self, in_channels: int = 3, base_width: int = 32) -> None:
        super().__init__()
        self.encoder = nn.Sequential(
            ConvBNAct(in_channels, base_width, kernel_size=3, stride=2, act="silu"),
            InvertedResidualBlock(base_width, base_width * 2, stride=2, expand_ratio=2),
            InvertedResidualBlock(base_width * 2, base_width * 4, stride=2, expand_ratio=3),
            InvertedResidualBlock(base_width * 4, base_width * 4, stride=2, expand_ratio=2),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )
        dim = base_width * 4
        self.head = nn.Sequential(
            nn.Linear(dim, 64),
            nn.SiLU(inplace=True),
            nn.Dropout(0.1),
            nn.Linear(64, 5),  # [overall, blur, pose, occlusion, exposure]
        )

    def forward(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        scores = torch.sigmoid(self.head(self.encoder(x)))
        return {
            "quality_score": scores[:, 0:1],
            "sub_scores": scores[:, 1:5],
        }
