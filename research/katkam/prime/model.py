"""KATKAM-PRIME unified multi-specialist model (B9 dense & B10 genuinely sparse)."""

from __future__ import annotations

import time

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
        routing_mode: str = "batch",
        temperature: float = 1.0,
        exclude_expert: int | None = None,
        measure_expert_time: bool = False,
    ) -> dict[str, object]:
        shared_feat = self.shared_stem(x)
        weights, active_indices, expected_cost = self.router(
            shared_feat, sparse=sparse, routing_mode=routing_mode, temperature=temperature
        )
        if exclude_expert is not None:
            active_indices.discard(int(exclude_expert))

        # True sparse execution: only experts inside active_indices are invoked.
        # In per_image sparse mode, only samples routed to an expert run through it.
        expert_outs: dict[int, torch.Tensor] = {}
        expert_exec_ms: dict[int, float] = {}
        expert_sample_counts: dict[int, int] = {}
        is_per_image_sparse = sparse and routing_mode == "per_image"
        batch_size = int(shared_feat.shape[0]) if is_per_image_sparse else -1

        for idx in sorted(active_indices):
            if is_per_image_sparse:
                active_mask = torch.zeros(batch_size, dtype=torch.bool, device=shared_feat.device)
                for t in self.TASKS:
                    active_mask = active_mask | (weights[t][:, idx] > 0)
                sel_idx = torch.nonzero(active_mask, as_tuple=False).squeeze(-1)
                expert_sample_counts[idx] = int(sel_idx.numel())
                if sel_idx.numel() == 0:
                    continue
                t0 = time.perf_counter() if measure_expert_time else 0.0
                sub_out = self.shared_experts.run_expert(idx, shared_feat.index_select(0, sel_idx))
                if measure_expert_time:
                    expert_exec_ms[idx] = round((time.perf_counter() - t0) * 1000.0, 4)
                full_out = torch.zeros(batch_size, self.feature_dim, device=sub_out.device, dtype=sub_out.dtype)
                full_out.index_copy_(0, sel_idx, sub_out)
                expert_outs[idx] = full_out
            else:
                if measure_expert_time:
                    expert_sample_counts[idx] = int(shared_feat.shape[0])
                t0 = time.perf_counter() if measure_expert_time else 0.0
                expert_outs[idx] = self.shared_experts.run_expert(idx, shared_feat)
                if measure_expert_time:
                    expert_exec_ms[idx] = round((time.perf_counter() - t0) * 1000.0, 4)

        fused: dict[str, torch.Tensor] = {}
        for t in self.TASKS:
            priv = self.private_towers.forward_task(t, x)
            w = weights[t]
            mix = torch.zeros_like(priv)
            for idx, e_out in expert_outs.items():
                mix = mix + w[:, idx : idx + 1] * e_out
            fused[t] = self.fusions[t](priv, mix)

        routing_stats = {
            "mode": routing_mode,
            "sparse": bool(sparse),
            "executed_experts": sorted(expert_outs.keys()),
            "expert_sample_counts": expert_sample_counts,
            "expert_exec_ms": expert_exec_ms,
        }
        return {
            "embedding": l2_normalize(self.rec_head(fused["recognition"])),
            "quality_score": torch.sigmoid(self.qual_head(fused["quality"])),
            "pad_logits": self.pad_head(fused["pad"]),
            "gate_weights": weights,
            "active_experts": sorted(expert_outs.keys()),
            "expected_cost": expected_cost,
            "routing_stats": routing_stats,
        }
