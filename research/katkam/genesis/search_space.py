"""Typed, bounded configuration search space for KATKAM-GENESIS (zero arbitrary code edits)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import random

ALLOWED_EMBEDDING_DIMS: tuple[int, ...] = (128, 256, 512)
ALLOWED_FEATURE_DIMS: tuple[int, ...] = (128, 192, 256, 320)
ALLOWED_STEM_CHANNELS: tuple[int, ...] = (64, 96, 128)
ALLOWED_FUSION_MODES: tuple[str, ...] = ("gated_residual", "concat", "film")
ALLOWED_TOP_K: tuple[int, ...] = (1, 2, 3)


@dataclass(frozen=True)
class CandidateConfig:
    """Strictly typed candidate specification (cannot modify evaluator, policy, or filesystem)."""

    family: str  # "prime" | "recognition" | "mmoe" | "ple"
    embedding_dim: int = 256
    stem_channels: int = 128
    feature_dim: int = 256
    top_k: int = 2
    fusion_mode: str = "gated_residual"
    use_gdc: bool = True
    use_se: bool = True
    distill_weight: float = 0.3
    seed: int = 42

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def sample_random_candidate(rng: random.Random, *, family: str = "prime", seed: int | None = None) -> CandidateConfig:
    """Equal-budget random baseline sampler for honest comparison against evolutionary search."""
    return CandidateConfig(
        family=family,
        embedding_dim=rng.choice(ALLOWED_EMBEDDING_DIMS),
        stem_channels=rng.choice(ALLOWED_STEM_CHANNELS),
        feature_dim=rng.choice(ALLOWED_FEATURE_DIMS),
        top_k=rng.choice(ALLOWED_TOP_K),
        fusion_mode=rng.choice(ALLOWED_FUSION_MODES),
        use_gdc=rng.choice((True, False)),
        use_se=rng.choice((True, False)),
        distill_weight=rng.choice((0.0, 0.15, 0.3, 0.5)),
        seed=seed if seed is not None else rng.randint(1, 100_000),
    )
