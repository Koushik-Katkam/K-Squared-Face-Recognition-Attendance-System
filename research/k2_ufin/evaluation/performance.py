"""Stage-separated latency profiling and execution-provider verification."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Callable, Mapping, Sequence

import numpy as np

_GPU_PROVIDERS = frozenset({
    "CUDAExecutionProvider",
    "TensorrtExecutionProvider",
    "ROCMExecutionProvider",
    "DmlExecutionProvider",
    "CoreMLExecutionProvider",
})


@dataclass(frozen=True)
class OperatorPlacementSummary:
    """Actual per-operator execution-provider breakdown extracted from an ORT profile trace."""

    total_nodes: int
    counts_by_provider: dict[str, int]
    requested_provider: str
    classification: str  # "pure_requested" | "mixed_cpu_gpu" | "mixed_providers" | "fallback_only"
    requested_fraction: float
    cpu_fallback_nodes: int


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


def summarize_ort_profile(
    profile_source: str | Path | Sequence[Mapping[str, object]],
    requested_provider: str,
    *,
    require_pure_requested: bool = False,
) -> OperatorPlacementSummary:
    """
    Parse an ONNX Runtime profile JSON file (or decoded event list) and count actual
    executed operator nodes (`cat == "Node"`) per execution provider.
    Explicitly distinguishes pure GPU, mixed CPU/GPU, and fallback-only execution.
    """
    if isinstance(profile_source, (str, Path)):
        raw = json.loads(Path(profile_source).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            events = raw.get("traceEvents", [])
        else:
            events = raw
    else:
        events = profile_source
    if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
        raise ValueError("ORT profile events must be a sequence of event mappings.")

    req = requested_provider.strip()
    if not req:
        raise ValueError("requested_provider must be non-empty.")

    counts: Counter[str] = Counter()
    for ev in events:
        if not isinstance(ev, Mapping) or ev.get("cat") != "Node":
            continue
        args = ev.get("args")
        provider = ""
        if isinstance(args, Mapping):
            provider = str(args.get("provider", "")).strip()
        if not provider:
            provider = "UNKNOWN"
        counts[provider] += 1

    total = sum(counts.values())
    if total == 0:
        raise ValueError("ORT profile contains zero executed Node operator events.")

    req_count = counts.get(req, 0)
    cpu_nodes = counts.get("CPUExecutionProvider", 0)
    has_gpu = any(p in _GPU_PROVIDERS for p in counts)
    has_cpu = cpu_nodes > 0

    if req_count == total:
        classification = "pure_requested"
    elif req_count == 0:
        classification = "fallback_only"
    elif has_gpu and has_cpu:
        classification = "mixed_cpu_gpu"
    else:
        classification = "mixed_providers"

    if require_pure_requested and classification != "pure_requested":
        raise RuntimeError(
            f"Expected pure '{req}' operator execution, got '{classification}': {dict(counts)}."
        )

    return OperatorPlacementSummary(
        total_nodes=total,
        counts_by_provider=dict(counts),
        requested_provider=req,
        classification=classification,
        requested_fraction=float(req_count) / float(total),
        cpu_fallback_nodes=cpu_nodes,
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
