"""B8 — Progressive Layered Extraction (PLE) baseline (Tang et al., 2020)."""

from __future__ import annotations

import torch
import torch.nn as nn

from ..blocks import ConvBNAct, InvertedResidualBlock, l2_normalize


class _VectorExpert(nn.Module):
    def __init__(self, in_dim: int, out_dim: int) -> None:
        super().__init__()
        self.net = nn.Sequential(nn.Linear(in_dim, out_dim), nn.LayerNorm(out_dim), nn.SiLU(inplace=True))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class KatkamPLE(nn.Module):
    """Task-exclusive private experts + shared experts extracted progressively."""

    def __init__(
        self,
        embedding_dim: int = 256,
        shared_dim: int = 256,
        num_shared_experts: int = 2,
    ) -> None:
        super().__init__()
        self.tasks = ("recognition", "quality", "pad")
        self.stem = nn.Sequential(
            ConvBNAct(3, 64, kernel_size=3, stride=2, act="prelu"),
            InvertedResidualBlock(64, 128, stride=2, expand_ratio=2),
            InvertedResidualBlock(128, shared_dim, stride=2, expand_ratio=2),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )
        self.shared_experts = nn.ModuleList([_VectorExpert(shared_dim, shared_dim) for _ in range(num_shared_experts)])
        self.private_experts = nn.ModuleDict({
            t: _VectorExpert(shared_dim, shared_dim) for t in self.tasks
        })
        total_for_task = 1 + num_shared_experts
        self.gates = nn.ModuleDict({
            t: nn.Linear(shared_dim, total_for_task) for t in self.tasks
        })
        self.rec_tower = nn.Sequential(nn.Linear(shared_dim, embedding_dim, bias=False), nn.BatchNorm1d(embedding_dim))
        self.qual_tower = nn.Sequential(nn.Linear(shared_dim, 64), nn.SiLU(inplace=True), nn.Linear(64, 1))
        self.pad_tower = nn.Sequential(nn.Linear(shared_dim, 64), nn.SiLU(inplace=True), nn.Linear(64, 2))

    def forward(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        h = self.stem(x)
        shared_outs = [exp(h) for exp in self.shared_experts]
        mixed: dict[str, torch.Tensor] = {}
        for t in self.tasks:
            candidates = torch.stack([self.private_experts[t](h), *shared_outs], dim=1)  # [B, 1+S, D]
            w = torch.softmax(self.gates[t](h), dim=-1)
            mixed[t] = (candidates * w.unsqueeze(-1)).sum(dim=1)
        return {
            "embedding": l2_normalize(self.rec_tower(mixed["recognition"])),
            "quality_score": torch.sigmoid(self.qual_tower(mixed["quality"])),
            "pad_logits": self.pad_tower(mixed["pad"]),
        }
