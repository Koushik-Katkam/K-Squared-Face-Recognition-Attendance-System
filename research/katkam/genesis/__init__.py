"""KATKAM-GENESIS — Bounded evolutionary architecture search with synthetic compute ledger (B12)."""

from .candidate_builder import build_candidate_model, validate_candidate_config
from .lineage import LineageEntry, LineageLedger
from .runner import CandidateOutcome, GenesisRunner
from .scheduler import ComputeBudget, ComputeCreditScheduler
from .search_space import CandidateConfig, sample_random_candidate

__all__ = [
    "CandidateConfig",
    "CandidateOutcome",
    "ComputeBudget",
    "ComputeCreditScheduler",
    "GenesisRunner",
    "LineageEntry",
    "LineageLedger",
    "build_candidate_model",
    "sample_random_candidate",
    "validate_candidate_config",
]
