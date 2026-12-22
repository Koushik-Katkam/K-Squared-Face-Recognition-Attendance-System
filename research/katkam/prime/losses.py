"""KATKAM-PRIME losses, load balance, PCGrad surgery, and gradient cosine monitoring."""

from __future__ import annotations

from typing import Mapping, Sequence

import torch
import torch.nn as nn
import torch.nn.functional as F


def expert_load_balance_loss(gate_weights: Mapping[str, torch.Tensor]) -> torch.Tensor:
    """Encourage balanced non-collapsed expert utilization across tasks."""
    losses = []
    for w in gate_weights.values():
        mean_p = w.mean(dim=0)
        target = torch.full_like(mean_p, 1.0 / mean_p.numel())
        losses.append(F.mse_loss(mean_p, target))
    if not losses:
        return torch.tensor(0.0)
    return torch.stack(losses).mean()


def compute_gradient_cosine_matrix(
    losses: Mapping[str, torch.Tensor],
    shared_params: Sequence[nn.Parameter],
    eps: float = 1e-8,
) -> dict[tuple[str, str], float]:
    """Measure pairwise gradient cosine similarity ρ_ij on shared blocks (negative = potential conflict)."""
    grads: dict[str, torch.Tensor] = {}
    params = [p for p in shared_params if p.requires_grad]
    for name, loss in losses.items():
        if loss is None:
            continue
        gs = torch.autograd.grad(loss, params, retain_graph=True, allow_unused=True)
        flat = torch.cat([
            g.detach().reshape(-1) if g is not None else torch.zeros_like(p).reshape(-1)
            for g, p in zip(gs, params)
        ])
        grads[name] = flat

    names = sorted(grads.keys())
    out: dict[tuple[str, str], float] = {}
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            ga, gb = grads[a], grads[b]
            denom = (ga.norm() * gb.norm()).clamp_min(eps)
            out[(a, b)] = float((ga @ gb / denom).item())
    return out


def apply_pcgrad(
    task_losses: Sequence[torch.Tensor],
    params: Sequence[nn.Parameter],
    *,
    reduction: str = "mean",
) -> None:
    """
    PCGrad (Yu et al., 2020): project conflicting task gradients onto each other's normal plane
    before assigning the combined gradient to param.grad.
    - `reduction="sum"` preserves exact pre-weighted task loss magnitudes (used by KATKAM training).
    - `reduction="mean"` averages projected gradients across tasks.
    """
    if reduction not in {"mean", "sum"}:
        raise ValueError(f"Unsupported PCGrad reduction '{reduction}'.")
    trainable = [p for p in params if p.requires_grad]
    per_task: list[list[torch.Tensor]] = []
    for loss in task_losses:
        gs = torch.autograd.grad(loss, trainable, retain_graph=True, allow_unused=True)
        per_task.append([
            g.detach().clone() if g is not None else torch.zeros_like(p)
            for g, p in zip(gs, trainable)
        ])
    n_tasks = len(per_task)
    projected = [[g.clone() for g in task_g] for task_g in per_task]
    for i in range(n_tasks):
        gi_flat = torch.cat([g.reshape(-1) for g in projected[i]])
        for j in range(n_tasks):
            if i == j:
                continue
            gj_flat = torch.cat([g.reshape(-1) for g in per_task[j]])
            dot = torch.dot(gi_flat, gj_flat)
            if dot < 0.0:
                coeff = dot / gj_flat.dot(gj_flat).clamp_min(1e-12)
                for k in range(len(trainable)):
                    projected[i][k] = projected[i][k] - coeff * per_task[j][k]
                gi_flat = torch.cat([g.reshape(-1) for g in projected[i]])

    denom = float(n_tasks) if reduction == "mean" else 1.0
    for k, p in enumerate(trainable):
        combined = sum(projected[i][k] for i in range(n_tasks)) / denom
        p.grad = combined if p.grad is None else p.grad + combined


class KatkamPrimeLoss(nn.Module):
    """Combined masked multi-task + cost + load-balance + stability objective."""

    def __init__(
        self,
        distill_weight: float = 0.3,
        pad_weight: float = 0.5,
        quality_weight: float = 0.2,
        cost_weight: float = 0.01,
        balance_weight: float = 0.05,
        stability_weight: float = 0.1,
    ) -> None:
        super().__init__()
        self.distill_weight = distill_weight
        self.pad_weight = pad_weight
        self.quality_weight = quality_weight
        self.cost_weight = cost_weight
        self.balance_weight = balance_weight
        self.stability_weight = stability_weight

    def forward(
        self,
        *,
        id_loss: torch.Tensor | None = None,
        rel_distill_loss: torch.Tensor | None = None,
        pad_loss: torch.Tensor | None = None,
        quality_loss: torch.Tensor | None = None,
        expected_cost: torch.Tensor | None = None,
        gate_weights: Mapping[str, torch.Tensor] | None = None,
        stability_loss: torch.Tensor | None = None,
    ) -> torch.Tensor:
        device = next(
            (t.device for t in (id_loss, rel_distill_loss, pad_loss, quality_loss, expected_cost, stability_loss) if t is not None),
            torch.device("cpu"),
        )
        total = torch.tensor(0.0, device=device)
        if id_loss is not None:
            total = total + id_loss
        if rel_distill_loss is not None:
            total = total + self.distill_weight * rel_distill_loss
        if pad_loss is not None:
            total = total + self.pad_weight * pad_loss
        if quality_loss is not None:
            total = total + self.quality_weight * quality_loss
        if expected_cost is not None:
            total = total + self.cost_weight * expected_cost
        if gate_weights:
            total = total + self.balance_weight * expert_load_balance_loss(gate_weights).to(device)
        if stability_loss is not None:
            total = total + self.stability_weight * stability_loss
        return total
