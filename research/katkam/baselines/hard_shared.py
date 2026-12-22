"""B6 — Hard-shared ROI CNN backbone with task heads (measures negative transfer)."""

from __future__ import annotations

import torch
import torch.nn as nn

from ..blocks import ConvBNAct, InvertedResidualBlock, l2_normalize


class KatkamHardShared(nn.Module):
    """Single shared aligned-ROI backbone feeding recognition, quality, and PAD heads."""

    def __init__(self, embedding_dim: int = 256, widths: tuple[int, int, int, int] = (64, 128, 256, 512)) -> None:
        super().__init__()
        w0, w1, w2, w3 = widths
        self.stem = ConvBNAct(3, w0, kernel_size=3, stride=2, act="prelu")
        self.stage1 = nn.Sequential(
            InvertedResidualBlock(w0, w1, stride=2, expand_ratio=2),
            InvertedResidualBlock(w1, w1, stride=1, expand_ratio=2),
        )
        self.stage2 = nn.Sequential(
            InvertedResidualBlock(w1, w2, stride=2, expand_ratio=4),
            InvertedResidualBlock(w2, w2, stride=1, expand_ratio=2),
        )
        self.stage3 = nn.Sequential(
            InvertedResidualBlock(w2, w3, stride=2, expand_ratio=4),
            InvertedResidualBlock(w3, w3, stride=1, expand_ratio=2),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )
        self.rec_head = nn.Sequential(nn.Linear(w3, embedding_dim, bias=False), nn.BatchNorm1d(embedding_dim))
        self.qual_head = nn.Sequential(nn.Linear(w3, 64), nn.SiLU(inplace=True), nn.Linear(64, 1))
        self.pad_head = nn.Sequential(nn.Linear(w3, 64), nn.SiLU(inplace=True), nn.Linear(64, 2))

    def forward(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        feat = self.stage3(self.stage2(self.stage1(self.stem(x))))
        return {
            "embedding": l2_normalize(self.rec_head(feat)),
            "quality_score": torch.sigmoid(self.qual_head(feat)),
            "pad_logits": self.pad_head(feat),
        }
