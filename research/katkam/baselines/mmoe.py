"""B7 — Multi-gate Mixture-of-Experts (MMoE) baseline (Ma et al., 2018)."""

from __future__ import annotations

import torch
import torch.nn as nn

from ..blocks import ConvBNAct, InvertedResidualBlock, l2_normalize


class _CNNExpert(nn.Module):
    def __init__(self, in_ch: int, out_ch: int) -> None:
        super().__init__()
        self.net = nn.Sequential(
            InvertedResidualBlock(in_ch, out_ch, stride=2, expand_ratio=2),
            InvertedResidualBlock(out_ch, out_ch, stride=1, expand_ratio=2),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class KatkamMMoE(nn.Module):
    """Equal-cost shared experts combined via per-task softmax gates."""

    def __init__(
        self,
        embedding_dim: int = 256,
        num_experts: int = 3,
        stem_channels: int = 128,
        expert_dim: int = 256,
    ) -> None:
        super().__init__()
        self.tasks = ("recognition", "quality", "pad")
        self.stem = nn.Sequential(
            ConvBNAct(3, 64, kernel_size=3, stride=2, act="prelu"),
            InvertedResidualBlock(64, stem_channels, stride=2, expand_ratio=2),
        )
        self.experts = nn.ModuleList([_CNNExpert(stem_channels, expert_dim) for _ in range(num_experts)])
        self.gate_pool = nn.Sequential(nn.AdaptiveAvgPool2d(1), nn.Flatten())
        self.gates = nn.ModuleDict({
            t: nn.Linear(stem_channels, num_experts) for t in self.tasks
        })
        self.rec_tower = nn.Sequential(nn.Linear(expert_dim, embedding_dim, bias=False), nn.BatchNorm1d(embedding_dim))
        self.qual_tower = nn.Sequential(nn.Linear(expert_dim, 64), nn.SiLU(inplace=True), nn.Linear(64, 1))
        self.pad_tower = nn.Sequential(nn.Linear(expert_dim, 64), nn.SiLU(inplace=True), nn.Linear(64, 2))

    def forward(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        s = self.stem(x)
        g_in = self.gate_pool(s)
        stacked = torch.stack([exp(s) for exp in self.experts], dim=1)  # [B, E, D]

        mixed: dict[str, torch.Tensor] = {}
        weights: dict[str, torch.Tensor] = {}
        for t in self.tasks:
            w = torch.softmax(self.gates[t](g_in), dim=-1)  # [B, E]
            weights[t] = w
            mixed[t] = (stacked * w.unsqueeze(-1)).sum(dim=1)

        return {
            "embedding": l2_normalize(self.rec_tower(mixed["recognition"])),
            "quality_score": torch.sigmoid(self.qual_tower(mixed["quality"])),
            "pad_logits": self.pad_tower(mixed["pad"]),
            "gate_weights": weights,
        }
