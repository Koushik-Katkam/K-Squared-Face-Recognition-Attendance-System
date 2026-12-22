"""Lightweight causal temporal consistency specialist for short authorized capture sequences."""

from __future__ import annotations

import torch
import torch.nn as nn


class KatkamTemporalSpecialist(nn.Module):
    """
    Causal dilated 1D conv over a short authorized frame sequence [B, T, D] (never continuous tracking).
    Emits capture-level consistency score and pooled temporal summary vector.
    """

    def __init__(self, input_dim: int = 128, hidden_dim: int = 128) -> None:
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv1d(input_dim, hidden_dim, kernel_size=3, padding=2, dilation=1),
            nn.SiLU(inplace=True),
            nn.Conv1d(hidden_dim, hidden_dim, kernel_size=3, padding=4, dilation=2),
            nn.SiLU(inplace=True),
        )
        self.consistency_head = nn.Linear(hidden_dim, 1)

    def forward(self, seq: torch.Tensor) -> dict[str, torch.Tensor]:
        # seq: [B, T, D]
        if seq.ndim != 3:
            raise ValueError(f"Expected 3D sequence [B, T, D], got shape {tuple(seq.shape)}.")
        t_len = seq.shape[1]
        h = seq.transpose(1, 2)
        h = self.net[0](h)[..., :t_len]
        h = self.net[1](h)
        h = self.net[2](h)[..., :t_len]
        h = self.net[3](h)
        pooled = h.mean(dim=-1)
        return {
            "consistency_score": torch.sigmoid(self.consistency_head(pooled)),
            "temporal_feature": pooled,
        }
