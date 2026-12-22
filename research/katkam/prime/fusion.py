"""Configurable private-shared feature fusion (gated residual, concat, FiLM)."""

from __future__ import annotations

import torch
import torch.nn as nn


class TaskFusion(nn.Module):
    """Combines guaranteed private task representation p with routed shared mixture u."""

    def __init__(self, dim: int, mode: str = "gated_residual") -> None:
        super().__init__()
        if mode not in {"gated_residual", "concat", "film"}:
            raise ValueError(f"Unsupported fusion mode '{mode}'.")
        self.mode = mode
        if mode == "gated_residual":
            self.gate = nn.Sequential(nn.Linear(dim * 2, dim), nn.Sigmoid())
        elif mode == "concat":
            self.proj = nn.Sequential(nn.Linear(dim * 2, dim), nn.LayerNorm(dim), nn.SiLU(inplace=True))
        else:  # film
            self.gamma = nn.Linear(dim, dim)
            self.beta = nn.Linear(dim, dim)

    def forward(self, private_feat: torch.Tensor, shared_mix: torch.Tensor) -> torch.Tensor:
        if self.mode == "gated_residual":
            g = self.gate(torch.cat([private_feat, shared_mix], dim=-1))
            return private_feat + g * shared_mix
        if self.mode == "concat":
            return self.proj(torch.cat([private_feat, shared_mix], dim=-1))
        return private_feat * (1.0 + torch.tanh(self.gamma(shared_mix))) + self.beta(shared_mix)
