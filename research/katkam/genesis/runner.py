"""Bounded GENESIS candidate runner enforcing external evaluator and credit caps."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import torch.nn as nn

from .candidate_builder import build_candidate_model
from .lineage import LineageLedger
from .scheduler import ComputeCreditScheduler
from .search_space import CandidateConfig


@dataclass(frozen=True)
class CandidateOutcome:
    candidate_id: str
    eligible: bool
    metrics: dict[str, float]
    param_count: int
    promotion_status: str


class GenesisRunner:
    """
    Runs a bounded list of typed candidate configs through an immutable external evaluator.
    Never modifies evaluator code, never auto-promotes candidates to production.
    """

    def __init__(
        self,
        scheduler: ComputeCreditScheduler,
        ledger_path: Path,
        evaluator_fn: Callable[[CandidateConfig, nn.Module], tuple[bool, dict[str, float], float]],
        *,
        max_params: int = 25_000_000,
    ) -> None:
        self.scheduler = scheduler
        self.ledger = LineageLedger(ledger_path)
        self.evaluator_fn = evaluator_fn
        self.max_params = max_params

    def run_candidates(
        self,
        candidates: Sequence[tuple[str, str | None, str, CandidateConfig]],
        *,
        est_gpu_seconds_each: float = 0.0,
        est_cpu_seconds_each: float = 1.0,
    ) -> list[CandidateOutcome]:
        outcomes: list[CandidateOutcome] = []
        for cand_id, parent_id, hypothesis, cfg in candidates:
            if not self.scheduler.can_allocate(gpu_seconds=est_gpu_seconds_each, cpu_seconds=est_cpu_seconds_each):
                break
            self.scheduler.allocate(gpu_seconds=est_gpu_seconds_each, cpu_seconds=est_cpu_seconds_each)
            model, param_count = build_candidate_model(cfg, max_params=self.max_params)
            eligible, metrics, actual_gpu_sec = self.evaluator_fn(cfg, model)
            entry = self.ledger.record(
                candidate_id=cand_id,
                parent_id=parent_id,
                hypothesis=hypothesis,
                cfg_dict=cfg.to_dict(),
                param_count=param_count,
                eligible=eligible,
                metrics=metrics,
                gpu_seconds_used=actual_gpu_sec,
            )
            outcomes.append(
                CandidateOutcome(
                    candidate_id=cand_id,
                    eligible=eligible,
                    metrics=entry.metrics,
                    param_count=param_count,
                    promotion_status=entry.promotion_status,
                )
            )
        return outcomes
