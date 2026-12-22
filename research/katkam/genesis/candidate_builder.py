"""Deterministic candidate validator and model factory enforcing parameter bounds."""

from __future__ import annotations

import torch.nn as nn

from ..baselines import KatkamMMoE, KatkamPLE
from ..blocks import count_trainable_parameters
from ..prime import KatkamPrime
from ..specialists import KatkamRecognitionSpecialist
from .search_space import (
    ALLOWED_EMBEDDING_DIMS,
    ALLOWED_FEATURE_DIMS,
    ALLOWED_FUSION_MODES,
    ALLOWED_STEM_CHANNELS,
    ALLOWED_TOP_K,
    CandidateConfig,
)


def validate_candidate_config(cfg: CandidateConfig) -> None:
    if cfg.family not in {"prime", "recognition", "mmoe", "ple"}:
        raise ValueError(f"Unsupported candidate family '{cfg.family}'.")
    if cfg.embedding_dim not in ALLOWED_EMBEDDING_DIMS:
        raise ValueError(f"Disallowed embedding_dim {cfg.embedding_dim}.")
    if cfg.stem_channels not in ALLOWED_STEM_CHANNELS:
        raise ValueError(f"Disallowed stem_channels {cfg.stem_channels}.")
    if cfg.feature_dim not in ALLOWED_FEATURE_DIMS:
        raise ValueError(f"Disallowed feature_dim {cfg.feature_dim}.")
    if cfg.top_k not in ALLOWED_TOP_K:
        raise ValueError(f"Disallowed top_k {cfg.top_k}.")
    if cfg.fusion_mode not in ALLOWED_FUSION_MODES:
        raise ValueError(f"Disallowed fusion_mode '{cfg.fusion_mode}'.")
    if not (0.0 <= cfg.distill_weight <= 1.0):
        raise ValueError("distill_weight must be in [0.0, 1.0].")


def build_candidate_model(cfg: CandidateConfig, *, max_params: int = 25_000_000) -> tuple[nn.Module, int]:
    """Build candidate PyTorch module and fail closed if parameter count exceeds max_params."""
    validate_candidate_config(cfg)
    if cfg.family == "prime":
        model: nn.Module = KatkamPrime(
            embedding_dim=cfg.embedding_dim,
            stem_channels=cfg.stem_channels,
            feature_dim=cfg.feature_dim,
            top_k=cfg.top_k,
            fusion_mode=cfg.fusion_mode,
        )
    elif cfg.family == "recognition":
        model = KatkamRecognitionSpecialist(
            embedding_dim=cfg.embedding_dim,
            use_gdc=cfg.use_gdc,
            use_se=cfg.use_se,
        )
    elif cfg.family == "mmoe":
        model = KatkamMMoE(
            embedding_dim=cfg.embedding_dim,
            stem_channels=cfg.stem_channels,
            expert_dim=cfg.feature_dim,
        )
    else:
        model = KatkamPLE(
            embedding_dim=cfg.embedding_dim,
            shared_dim=cfg.feature_dim,
        )

    param_count = count_trainable_parameters(model)
    if param_count > max_params:
        raise ValueError(f"Candidate parameter count {param_count:,} exceeds cap {max_params:,}.")
    return model, param_count
