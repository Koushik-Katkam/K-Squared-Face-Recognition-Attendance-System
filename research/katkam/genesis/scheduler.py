"""Synthetic, non-transferable compute-credit ledger with hard cap and kill switch."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ComputeBudget:
    gpu_seconds: float
    cpu_seconds: float
    max_jobs: int


class ComputeCreditScheduler:
    """
    Enforces global compute quotas externally (no real money, wallets, or trading).
    Candidates stop and are archived once exhausted or when kill switch is engaged.
    """

    def __init__(self, total_budget: ComputeBudget) -> None:
        self.total = total_budget
        self.used_gpu_seconds: float = 0.0
        self.used_cpu_seconds: float = 0.0
        self.jobs_started: int = 0
        self.killed: bool = False

    def trigger_kill_switch(self) -> None:
        self.killed = True

    def can_allocate(self, *, gpu_seconds: float = 0.0, cpu_seconds: float = 0.0) -> bool:
        if self.killed:
            return False
        if gpu_seconds < 0.0 or cpu_seconds < 0.0:
            raise ValueError("Requested compute credits must be non-negative.")
        return (
            (self.jobs_started + 1 <= self.total.max_jobs)
            and (self.used_gpu_seconds + gpu_seconds <= self.total.gpu_seconds)
            and (self.used_cpu_seconds + cpu_seconds <= self.total.cpu_seconds)
        )

    def allocate(self, *, gpu_seconds: float = 0.0, cpu_seconds: float = 0.0) -> None:
        if not self.can_allocate(gpu_seconds=gpu_seconds, cpu_seconds=cpu_seconds):
            raise RuntimeError("Compute credit cap reached or kill switch active; refusing job allocation.")
        self.used_gpu_seconds += gpu_seconds
        self.used_cpu_seconds += cpu_seconds
        self.jobs_started += 1

    @property
    def remaining(self) -> ComputeBudget:
        return ComputeBudget(
            gpu_seconds=max(0.0, self.total.gpu_seconds - self.used_gpu_seconds),
            cpu_seconds=max(0.0, self.total.cpu_seconds - self.used_cpu_seconds),
            max_jobs=max(0, self.total.max_jobs - self.jobs_started),
        )
