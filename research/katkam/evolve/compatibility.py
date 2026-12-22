"""Cross-route embedding space compatibility verification (blueprint §9.8)."""

from __future__ import annotations

from dataclasses import dataclass

import torch

from ..blocks import l2_normalize


@dataclass(frozen=True)
class CompatibilityReport:
    mean_same_input_cosine: float
    min_same_input_cosine: float
    p05_same_input_cosine: float
    compatible: bool
    requires_new_namespace: bool


@torch.no_grad()
def check_route_embedding_compatibility(
    emb_route_a: torch.Tensor,
    emb_route_b: torch.Tensor,
    *,
    min_mean_cosine: float = 0.95,
    min_p05_cosine: float = 0.90,
) -> CompatibilityReport:
    """
    Compare embeddings produced for identical faces under two routes/versions.
    Forces a separate embedding namespace if drift exceeds configured bounds.
    """
    if emb_route_a.shape != emb_route_b.shape or emb_route_a.ndim != 2:
        raise ValueError("Route embedding tensors must be 2D and share identical shape.")
    ea = l2_normalize(emb_route_a.float())
    eb = l2_normalize(emb_route_b.float())
    sims = (ea * eb).sum(dim=-1)
    mean_c = float(sims.mean().item())
    min_c = float(sims.min().item())
    p05_c = float(torch.quantile(sims, 0.05).item())
    ok = (mean_c >= min_mean_cosine) and (p05_c >= min_p05_cosine)
    return CompatibilityReport(
        mean_same_input_cosine=mean_c,
        min_same_input_cosine=min_c,
        p05_same_input_cosine=p05_c,
        compatible=ok,
        requires_new_namespace=not ok,
    )
