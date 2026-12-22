"""Task-conditioned utility + budget router supporting true sparse expert skipping."""

from __future__ import annotations

import torch
import torch.nn as nn


class UtilityBudgetRouter(nn.Module):
    """
    Predicts per-task routing logits over shared experts from pooled stem features.
    Supports:
    - Dense mode (B9): all experts evaluated, soft weighted sum.
    - Sparse mode (B10): top-k experts selected; unchosen experts are NOT executed.
    - Mandatory safety floor: PAD always includes the texture expert (index 0).
    """

    def __init__(
        self,
        in_dim: int,
        tasks: tuple[str, ...] = ("recognition", "quality", "pad"),
        num_experts: int = 3,
        top_k: int = 2,
        expert_costs: tuple[float, ...] | None = None,
    ) -> None:
        super().__init__()
        if not (1 <= top_k <= num_experts):
            raise ValueError("top_k must satisfy 1 <= top_k <= num_experts.")
        self.tasks = tasks
        self.num_experts = num_experts
        self.top_k = top_k
        costs = expert_costs if expert_costs is not None else tuple(1.0 for _ in range(num_experts))
        if len(costs) != num_experts:
            raise ValueError("expert_costs length must match num_experts.")
        self.register_buffer("expert_costs", torch.tensor(costs, dtype=torch.float32))
        self.pool = nn.Sequential(nn.AdaptiveAvgPool2d(1), nn.Flatten())
        self.heads = nn.ModuleDict({
            t: nn.Sequential(nn.Linear(in_dim, 64), nn.SiLU(inplace=True), nn.Linear(64, num_experts))
            for t in tasks
        })

    def forward(
        self,
        shared_feat: torch.Tensor,
        *,
        sparse: bool = False,
        temperature: float = 1.0,
        mandatory_pad_expert: int = 0,
    ) -> tuple[dict[str, torch.Tensor], set[int], torch.Tensor]:
        ctx = self.pool(shared_feat)
        weights: dict[str, torch.Tensor] = {}
        active_indices: set[int] = set()
        expected_cost = torch.tensor(0.0, device=shared_feat.device, dtype=shared_feat.dtype)

        for t in self.tasks:
            logits = self.heads[t](ctx) / max(0.05, float(temperature))
            probs = torch.softmax(logits, dim=-1)  # [B, E]
            if sparse and self.top_k < self.num_experts:
                # Batch-level mean utility determines which experts actually run on hardware.
                mean_scores = probs.mean(dim=0)
                topk_idx = torch.topk(mean_scores, k=self.top_k).indices.tolist()
                if t == "pad" and mandatory_pad_expert not in topk_idx:
                    topk_idx[-1] = mandatory_pad_expert
                mask = torch.zeros(self.num_experts, device=probs.device, dtype=probs.dtype)
                mask[topk_idx] = 1.0
                active_indices.update(int(i) for i in topk_idx)
                masked = probs * mask.unsqueeze(0)
                w = masked / masked.sum(dim=-1, keepdim=True).clamp_min(1e-8)
            else:
                w = probs
                active_indices.update(range(self.num_experts))
            weights[t] = w
            expected_cost = expected_cost + (w * self.expert_costs.to(w.dtype)).sum(dim=-1).mean()

        return weights, active_indices, expected_cost / float(len(self.tasks))
