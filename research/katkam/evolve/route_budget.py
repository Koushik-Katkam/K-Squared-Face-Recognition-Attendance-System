"""Target-device route latency and memory budget enforcement."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence


@dataclass(frozen=True)
class RouteBudgetConfig:
    max_route_latency_ms: float
    max_active_experts: int
    max_peak_memory_mb: float
    mandatory_pad_expert: int = 0


def check_route_budget(
    active_experts: Sequence[int],
    expert_latency_ms: Mapping[int, float],
    peak_memory_mb: float,
    budget: RouteBudgetConfig,
) -> tuple[bool, list[str]]:
    """Return (is_compliant, list_of_violations) for a selected sparse route."""
    violations: list[str] = []
    uniq = sorted(set(active_experts))
    if budget.mandatory_pad_expert not in uniq:
        violations.append(f"Mandatory PAD expert {budget.mandatory_pad_expert} missing from route {uniq}.")
    if len(uniq) > budget.max_active_experts:
        violations.append(f"Active experts {len(uniq)} exceed budget {budget.max_active_experts}.")
    est_latency = sum(float(expert_latency_ms.get(i, 0.0)) for i in uniq)
    if est_latency > budget.max_route_latency_ms:
        violations.append(f"Estimated route latency {est_latency:.2f}ms exceeds {budget.max_route_latency_ms:.2f}ms.")
    if peak_memory_mb > budget.max_peak_memory_mb:
        violations.append(f"Peak memory {peak_memory_mb:.1f}MB exceeds {budget.max_peak_memory_mb:.1f}MB.")
    return (len(violations) == 0, violations)
