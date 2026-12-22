"""KATKAM-PRIME unified multi-specialist model (B9 dense & B10 genuinely sparse)."""

from __future__ import annotations

import torch
import torch.nn as nn

from ..blocks import ConvBNAct, InvertedResidualBlock, l2_normalize
from .fusion import TaskFusion
from .private_towers import PrivateTaskTowers
from .router import UtilityBudgetRouter
from .shared_experts import HeterogeneousSharedExperts


class KatkamPrime(nn.Module):
    """
    Combines guaranteed private task paths with heterogeneous shared experts routed by
    task-conditioned utility + budget gates. In sparse mode, unselected experts are NEVER executed.
    """

    TASKS: tuple[str, ...] = ("recognition", "quality", "pad")

    def __init__(
        self,
        embedding_dim: int = 256,
        stem_channels: int = 128,
        feature_dim: int = 256,
        top_k: int = 2,
        fusion_mode: str = "gated_residual",
        expert_costs: tuple[float, float, float] = (1.0, 1.1, 1.4),
    ) -> None:
        super().__init__()
        self.embedding_dim = embedding_dim
        self.shared_stem = nn.Sequential(
            ConvBNAct(3, 64, kernel_size=3, stride=2, act="prelu"),
            InvertedResidualBlock(64, stem_channels, stride=2, expand_ratio=2),
        )
        self.shared_experts = HeterogeneousSharedExperts(in_ch=stem_channels, out_dim=feature_dim)
        self.private_towers = PrivateTaskTowers(out_dim=feature_dim)
        self.router = UtilityBudgetRouter(
            in_dim=stem_channels,
            tasks=self.TASKS,
            num_experts=len(self.shared_experts),
            top_k=top_k,
            expert_costs=expert_costs,
        )
        self.fusions = nn.ModuleDict({
            t: TaskFusion(feature_dim, mode=fusion_mode) for t in self.TASKS
        })
        self.rec_head = nn.Sequential(nn.Linear(feature_dim, embedding_dim, bias=False), nn.BatchNorm1d(embedding_dim))
        self.qual_head = nn.Sequential(nn.Linear(feature_dim, 64), nn.SiLU(inplace=True), nn.Linear(64, 1))
        self.pad_head = nn.Sequential(nn.Linear(feature_dim, 64), nn.SiLU(inplace=True), nn.Linear(64, 2))
        self.feature_dim = feature_dim

    def forward(
        self,
        x: torch.Tensor,
        *,
        sparse: bool = False,
        temperature: float = 1.0,
        exclude_expert: int | None = None,
    ) -> dict[str, object]:
        shared_feat = self.shared_stem(x)
        weights, active_indices, expected_cost = self.router(
            shared_feat, sparse=sparse, temperature=temperature
        )
        if exclude_expert is not None:
            active_indices.discard(int(exclude_expert))

        # True sparse execution: only experts inside active_indices are invoked.
        expert_outs = self.shared_experts.forward_selected(shared_feat, active_indices)

        fused: dict[str, torch.Tensor] = {}
        for t in self.TASKS:
            priv = self.private_towers.forward_task(t, x)
            w = weights[t]
            mix = torch.zeros_like(priv)
            for idx, e_out in expert_outs.items():
                mix = mix + w[:, idx : idx + 1] * e_out
            fused[t] = self.fusions[t](priv, mix)

        return {
            "embedding": l2_normalize(self.rec_head(fused["recognition"])),
            "quality_score": torch.sigmoid(self.qual_head(fused["quality"])),
            "pad_logits": self.pad_head(fused["pad"]),
            "gate_weights": weights,
            "active_experts": sorted(active_indices),
            "expected_cost": expected_cost,
        }
