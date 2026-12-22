"""Counterfactual leave-one-expert-out utility estimation (blueprint §9.5)."""

from __future__ import annotations

from typing import Callable

import torch


@torch.no_grad()
def compute_counterfactual_utility(
    loss_all: torch.Tensor,
    loss_without_expert_fn: Callable[[int], torch.Tensor],
    num_experts: int,
) -> torch.Tensor:
    """
    Compute Δ_{tj}(x) = ℓ_t(y_t^{(-j)}, y) - ℓ_t(y_t^{(all)}, y) for each expert j.
    Positive values indicate expert j contributed useful evidence for task t.
    """
    if num_experts <= 0:
        raise ValueError("num_experts must be positive.")
    base = loss_all.detach().float()
    deltas = []
    for j in range(num_experts):
        l_minus_j = loss_without_expert_fn(j).detach().float()
        deltas.append(l_minus_j - base)
    return torch.stack(deltas, dim=-1)
