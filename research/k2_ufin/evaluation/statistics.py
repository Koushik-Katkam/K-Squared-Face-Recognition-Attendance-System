"""Paired identity-/session-clustered bootstrap confidence intervals."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np


@dataclass(frozen=True)
class PairedBootstrapResult:
    """Point estimate and 95% confidence interval for metric(candidate) - metric(baseline)."""

    baseline_point: float
    candidate_point: float
    delta_point: float
    ci_low_95: float
    ci_high_95: float
    clusters: int
    iterations: int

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
    seed: int = 42,
) -> PairedBootstrapResult:
    """
    Resample whole clusters (identities or capture sessions) with replacement so correlated
    observations of the same person are never treated as independent samples.
    """
    clusters = np.asarray(cluster_ids).reshape(-1)
    base = np.asarray(baseline_values, dtype=np.float64).reshape(-1)
    cand = np.asarray(candidate_values, dtype=np.float64).reshape(-1)
    if not (clusters.size == base.size == cand.size) or clusters.size == 0:
        raise ValueError("cluster_ids, baseline_values, and candidate_values must be non-empty and equal length.")
    if not (np.all(np.isfinite(base)) and np.all(np.isfinite(cand))):
        raise ValueError("Metric input arrays must be finite.")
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
        deltas[i] = float(metric_fn(cand[sel]) - metric_fn(base[sel]))

    b_pt = float(metric_fn(base))
    c_pt = float(metric_fn(cand))
    return PairedBootstrapResult(
        baseline_point=b_pt,
        candidate_point=c_pt,
        delta_point=c_pt - b_pt,
        ci_low_95=float(np.percentile(deltas, 2.5)),
        ci_high_95=float(np.percentile(deltas, 97.5)),
        clusters=n_clusters,
        iterations=iterations,
    )
