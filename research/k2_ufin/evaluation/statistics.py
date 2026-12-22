"""Paired identity-/session-clustered bootstrap confidence intervals."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Callable

import numpy as np

MIN_RECOMMENDED_CLUSTERS = 30


@dataclass(frozen=True)
class PairedBootstrapResult:
    """Point estimate and confidence interval for metric(candidate) - metric(baseline)."""

    baseline_point: float
    candidate_point: float
    delta_point: float
    ci_low_95: float
    ci_high_95: float
    clusters: int
    iterations: int
    confidence_level: float = 0.95
    cluster_count_warning: str | None = None

    @property
    def significantly_positive(self) -> bool:
        return self.ci_low_95 > 0.0

    @property
    def significantly_negative(self) -> bool:
        return self.ci_high_95 < 0.0


def paired_clustered_bootstrap(
    cluster_ids: np.ndarray,
    baseline_values: np.ndarray,
    candidate_values: np.ndarray,
    *,
    metric_fn: Callable[[np.ndarray], float] = lambda x: float(np.mean(x)),
    iterations: int = 1000,
    confidence_level: float = 0.95,
    seed: int = 42,
) -> PairedBootstrapResult:
    """
    Resample whole clusters (identities or capture sessions) with replacement so correlated
    observations of the same person are never treated as independent samples.
    """
    if isinstance(confidence_level, bool) or not math.isfinite(float(confidence_level)) or not (0.5 < float(confidence_level) < 1.0):
        raise ValueError("confidence_level must be a finite float strictly between 0.5 and 1.0.")
    conf = float(confidence_level)
    clusters = np.asarray(cluster_ids).reshape(-1)
    base = np.asarray(baseline_values, dtype=np.float64).reshape(-1)
    cand = np.asarray(candidate_values, dtype=np.float64).reshape(-1)
    if not (clusters.size == base.size == cand.size) or clusters.size == 0:
        raise ValueError("cluster_ids, baseline_values, and candidate_values must be non-empty and equal length.")
    if not (np.all(np.isfinite(base)) and np.all(np.isfinite(cand))):
        raise ValueError("Metric input arrays must be finite.")
    for cid in clusters:
        if cid is None or (isinstance(cid, float) and not math.isfinite(cid)):
            raise ValueError("cluster_ids must not contain None or non-finite values.")
    if iterations < 10:
        raise ValueError("iterations must be >= 10.")

    unique_clusters = np.unique(clusters)
    if unique_clusters.size < 2:
        raise ValueError("At least 2 distinct clusters are required for clustered bootstrap.")

    idx_by_cluster = [np.nonzero(clusters == cid)[0] for cid in unique_clusters]
    n_clusters = len(idx_by_cluster)
    rng = np.random.default_rng(seed)

    deltas = np.empty(iterations, dtype=np.float64)
    for i in range(iterations):
        sampled = rng.integers(0, n_clusters, size=n_clusters)
        sel = np.concatenate([idx_by_cluster[j] for j in sampled])
        delta_i = float(metric_fn(cand[sel]) - metric_fn(base[sel]))
        if not math.isfinite(delta_i):
            raise ValueError("metric_fn produced a non-finite bootstrap delta.")
        deltas[i] = delta_i

    b_pt = float(metric_fn(base))
    c_pt = float(metric_fn(cand))
    if not (math.isfinite(b_pt) and math.isfinite(c_pt)):
        raise ValueError("metric_fn produced a non-finite point estimate.")
    alpha = (1.0 - conf) * 50.0
    warning = None
    if n_clusters < MIN_RECOMMENDED_CLUSTERS:
        warning = (
            f"Low cluster count ({n_clusters} < {MIN_RECOMMENDED_CLUSTERS}): "
            "percentile clustered bootstrap intervals may undercover."
        )
    return PairedBootstrapResult(
        baseline_point=b_pt,
        candidate_point=c_pt,
        delta_point=c_pt - b_pt,
        ci_low_95=float(np.percentile(deltas, alpha)),
        ci_high_95=float(np.percentile(deltas, 100.0 - alpha)),
        clusters=n_clusters,
        iterations=iterations,
        confidence_level=conf,
        cluster_count_warning=warning,
    )


@dataclass(frozen=True)
class ClusteredFPIRResult:
    """Cluster-aware open-set FPIR estimate grouped by unknown identity or capture session."""

    threshold: float
    observed_fpir: float
    clusters: int
    total_probes: int
    false_accepts: int
    ci_low: float
    ci_high: float
    zero_event_cluster_upper_bound_95: float | None
    confidence_level: float
    iterations: int
    cluster_count_warning: str | None = None


def clustered_fpir_confidence(
    cluster_ids: np.ndarray,
    unknown_max_scores: np.ndarray,
    *,
    threshold: float,
    confidence_level: float = 0.95,
    iterations: int = 1000,
    seed: int = 42,
) -> ClusteredFPIRResult:
    """
    Estimate open-set FPIR uncertainty by resampling whole unknown-person clusters
    rather than treating correlated frames of the same person as independent trials.
    For zero observed false accepts, computes the conservative cluster-level rule-of-three
    bound `min(1.0, 3.0 / n_clusters)` instead of `3.0 / n_probes`.
    """
    if isinstance(threshold, bool) or not math.isfinite(float(threshold)):
        raise ValueError(f"threshold must be a finite number, got {threshold!r}.")
    if isinstance(confidence_level, bool) or not math.isfinite(float(confidence_level)) or not (0.5 < float(confidence_level) < 1.0):
        raise ValueError("confidence_level must be a finite float strictly between 0.5 and 1.0.")
    if iterations < 10:
        raise ValueError("iterations must be >= 10.")

    thr = float(threshold)
    conf = float(confidence_level)
    clusters = np.asarray(cluster_ids).reshape(-1)
    scores = np.asarray(unknown_max_scores, dtype=np.float64).reshape(-1)
    if clusters.size == 0 or clusters.size != scores.size:
        raise ValueError("cluster_ids and unknown_max_scores must be non-empty and equal length.")
    if not np.all(np.isfinite(scores)):
        raise ValueError("unknown_max_scores must be finite.")
    for cid in clusters:
        if cid is None or (isinstance(cid, float) and not math.isfinite(cid)):
            raise ValueError("cluster_ids must not contain None or non-finite values.")

    unique_clusters = np.unique(clusters)
    n_clusters = int(unique_clusters.size)
    if n_clusters < 2:
        raise ValueError("At least 2 distinct unknown clusters are required for clustered FPIR CI.")

    accepts = (scores >= thr).astype(np.float64)
    cluster_sums = np.empty(n_clusters, dtype=np.float64)
    cluster_lens = np.empty(n_clusters, dtype=np.float64)
    for idx, cid in enumerate(unique_clusters):
        mask = clusters == cid
        cluster_sums[idx] = float(np.sum(accepts[mask]))
        cluster_lens[idx] = float(np.sum(mask))

    rng = np.random.default_rng(seed)
    boot_fpir = np.empty(iterations, dtype=np.float64)
    for i in range(iterations):
        sampled = rng.integers(0, n_clusters, size=n_clusters)
        boot_fpir[i] = float(np.sum(cluster_sums[sampled]) / np.sum(cluster_lens[sampled]))

    total_fa = int(np.sum(accepts))
    alpha = (1.0 - conf) * 50.0
    zero_ub = min(1.0, 3.0 / float(n_clusters)) if total_fa == 0 else None
    warning = None
    if n_clusters < MIN_RECOMMENDED_CLUSTERS:
        warning = (
            f"Low unknown cluster count ({n_clusters} < {MIN_RECOMMENDED_CLUSTERS}): "
            "clustered FPIR intervals may undercover."
        )

    return ClusteredFPIRResult(
        threshold=thr,
        observed_fpir=float(np.mean(accepts)),
        clusters=n_clusters,
        total_probes=int(scores.size),
        false_accepts=total_fa,
        ci_low=float(np.percentile(boot_fpir, alpha)),
        ci_high=float(np.percentile(boot_fpir, 100.0 - alpha)),
        zero_event_cluster_upper_bound_95=zero_ub,
        confidence_level=conf,
        iterations=iterations,
        cluster_count_warning=warning,
    )
