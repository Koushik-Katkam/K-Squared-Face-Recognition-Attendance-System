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
        routing_mode: str = "batch",
        temperature: float = 1.0,
        mandatory_pad_expert: int = 0,
    ) -> tuple[dict[str, torch.Tensor], set[int], torch.Tensor]:
        if routing_mode not in {"batch", "per_image"}:
            raise ValueError(f"Unsupported routing_mode '{routing_mode}'. Expected 'batch' or 'per_image'.")
        is_per_image = sparse and routing_mode == "per_image"
        batch_size = int(shared_feat.shape[0]) if not torch.jit.is_tracing() or is_per_image else -1
        ctx = self.pool(shared_feat)
        weights: dict[str, torch.Tensor] = {}
        active_indices: set[int] = set()
        expected_cost = ctx.new_zeros(())
        sample_counts = [0 for _ in range(self.num_experts)]

        for t in self.tasks:
            logits = self.heads[t](ctx) / max(0.05, float(temperature))
            probs = torch.softmax(logits, dim=-1)  # [B, E]
            if sparse and self.top_k < self.num_experts:
                if routing_mode == "batch":
                    # Batch-level mean utility selects a shared expert subset across the batch.
                    mean_scores = probs.mean(dim=0)
                    if torch.jit.is_tracing():
                        # Pure comparison mask avoids ScatterElements dtype/optimizer bugs in ORT.
                        kth_val = torch.topk(mean_scores, k=self.top_k).values[-1]
                        mask = (mean_scores >= kth_val).to(probs.dtype)
                        if t == "pad":
                            pad_vec = torch.arange(self.num_experts, device=probs.device) == mandatory_pad_expert
                            mask = torch.maximum(mask, pad_vec.to(probs.dtype))
                        active_indices.update(range(self.num_experts))
                    else:
                        topk_idx = torch.topk(mean_scores, k=self.top_k).indices.tolist()
                        if t == "pad" and mandatory_pad_expert not in topk_idx:
                            topk_idx[-1] = mandatory_pad_expert
                        mask = torch.zeros(self.num_experts, device=probs.device, dtype=probs.dtype)
                        mask[topk_idx] = 1.0
                        for idx in topk_idx:
                            active_indices.add(int(idx))
                            sample_counts[int(idx)] += batch_size
                    masked = probs * mask.unsqueeze(0)
                    w = masked / masked.sum(dim=-1, keepdim=True).clamp_min(1e-8)
                else:
                    # Per-image routing selects top-k independently for every sample in the batch.
                    topk_vals = torch.topk(probs, k=self.top_k, dim=-1).indices  # [B, k]
                    mask = torch.zeros_like(probs)
                    mask = mask.scatter(1, topk_vals, probs.new_ones(topk_vals.shape))
                    if t == "pad":
                        mask[:, mandatory_pad_expert] = 1.0
                    for idx in range(self.num_experts):
                        cnt = int((mask[:, idx] > 0).sum().item())
                        if cnt > 0:
                            active_indices.add(idx)
                            sample_counts[idx] += cnt
                    masked = probs * mask
                    w = masked / masked.sum(dim=-1, keepdim=True).clamp_min(1e-8)
            else:
                w = probs
                active_indices.update(range(self.num_experts))
                for idx in range(self.num_experts):
                    sample_counts[idx] += batch_size
            weights[t] = w
            expected_cost = expected_cost + (w * self.expert_costs.to(w.dtype)).sum(dim=-1).mean()

        self.last_routing_stats = {
            "mode": routing_mode,
            "sparse": bool(sparse),
            "batch_size": batch_size,
            "executed_experts": sorted(active_indices),
            "expert_sample_task_activations": sample_counts,
            "expert_activation_fraction": round(len(active_indices) / float(self.num_experts), 4),
        }
        return weights, active_indices, expected_cost / float(len(self.tasks))
