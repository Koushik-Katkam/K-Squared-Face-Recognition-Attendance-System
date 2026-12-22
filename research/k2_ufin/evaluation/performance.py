"""Stage-separated latency profiling and execution-provider verification."""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Callable, Sequence

import numpy as np


@dataclass(frozen=True)
class LatencySummary:
    """Cold start plus warm percentile timing statistics in milliseconds."""

    stage: str
    cold_ms: float
    warm_runs: int
    p50_ms: float
    p95_ms: float
    p99_ms: float
    provider_label: str


def verify_execution_provider(
    requested_provider: str,
    active_providers: Sequence[str],
    *,
    require_primary: bool = True,
) -> str:
    """
    Validate that the runtime actually engaged the requested provider rather than silently
    falling back to CPU (e.g. a cuDNN error logged as 'GPU').
    When `require_primary` is True (default), refuses runs where another provider sits ahead
    of the requested provider.
    """
    if not active_providers:
        raise RuntimeError("No active execution providers reported by runtime.")
    req = requested_provider.strip()
    active = [p.strip() for p in active_providers if isinstance(p, str) and p.strip()]
    if not req or not active or req not in active:
        raise RuntimeError(
            f"Requested provider '{req}' was not active (active providers: {active}). "
            "Refusing to label fallback execution as requested hardware."
        )
    if active[0] != req:
        if require_primary:
            raise RuntimeError(
                f"Requested provider '{req}' is not primary (active order: {active}). "
                "Refusing to report secondary/fallback execution as primary hardware."
            )
        return f"{req} (secondary behind {active[0]})"
    return req


def verify_session_provider(
    session: object,
    requested_provider: str,
    *,
    require_primary: bool = True,
) -> str:
    """Verify an ONNX Runtime-like session's active `get_providers()` output."""
    get_providers = getattr(session, "get_providers", None)
    if not callable(get_providers):
        raise TypeError("session must expose a callable get_providers() method.")
    return verify_execution_provider(
        requested_provider,
        get_providers(),
        require_primary=require_primary,
    )


def measure_callable_latency(
    stage: str,
    fn: Callable[[], object],
    *,
    warmup_runs: int = 3,
    timed_runs: int = 20,
    provider_label: str = "CPUExecutionProvider",
) -> LatencySummary:
    """Measure one cold invocation followed by warm percentile timings."""
    if timed_runs < 1:
        raise ValueError("timed_runs must be >= 1.")
    if warmup_runs < 0:
        raise ValueError("warmup_runs must be >= 0.")

    t0 = time.perf_counter()
    fn()
    cold_ms = (time.perf_counter() - t0) * 1000.0

    for _ in range(warmup_runs):
        fn()

    samples = np.empty(timed_runs, dtype=np.float64)
    for i in range(timed_runs):
        ts = time.perf_counter()
        fn()
        samples[i] = (time.perf_counter() - ts) * 1000.0

    return LatencySummary(
        stage=stage,
        cold_ms=float(cold_ms),
        warm_runs=timed_runs,
        p50_ms=float(np.percentile(samples, 50)),
        p95_ms=float(np.percentile(samples, 95)),
        p99_ms=float(np.percentile(samples, 99)),
        provider_label=provider_label,
    )
