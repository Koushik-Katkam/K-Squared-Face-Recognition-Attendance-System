"""Verification and open-set max-over-roster calibration/evaluation metrics."""

from __future__ import annotations

from dataclasses import dataclass
import math
import sys
from pathlib import Path

import numpy as np

_PARENT_DIR = str(Path(__file__).resolve().parent.parent)
if _PARENT_DIR not in sys.path:
    sys.path.insert(0, _PARENT_DIR)

from dataset_manifest import compute_roc_eer_tar
from .statistics import ClusteredFPIRResult, clustered_fpir_confidence


def zero_event_upper_bound_95(n_trials: int) -> float:
    """Rule-of-three approximate one-sided 95% upper bound for 0 events in n independent trials."""
    if n_trials <= 0:
        raise ValueError("n_trials must be positive.")
    return min(1.0, 3.0 / float(n_trials))


def evaluate_verification_pairs(scores: np.ndarray, same: np.ndarray) -> dict[str, float]:
    """Compute vectorized pairwise ROC/EER/TAR metrics using the shared helper."""
    arr_scores = np.asarray(scores, dtype=np.float64).reshape(-1)
    arr_same = np.asarray(same, dtype=bool).reshape(-1)
    if arr_scores.size == 0 or arr_scores.size != arr_same.size:
        raise ValueError("scores and same must be non-empty arrays of matching length.")
    if not np.all(np.isfinite(arr_scores)):
        raise ValueError("scores contains non-finite values.")
    if not np.any(arr_same) or not np.any(~arr_same):
        raise ValueError("scores must contain both genuine and impostor pairs.")
    return compute_roc_eer_tar(arr_scores, arr_same)


@dataclass(frozen=True)
class OpenSetCalibration:
    """Threshold calibrated directly on unknown-person maximum similarity over an enrolled roster."""

    target_fpir: float
    threshold: float
    roster_size: int
    unknown_probe_count: int
    observed_fpir: float
    sample_size_warning: str | None


@dataclass(frozen=True)
class OpenSetEvaluation:
    """Open-set identification rates at a frozen max-over-roster threshold."""

    threshold: float
    roster_size: int
    known_probes: int
    unknown_probes: int
    fpir: float
    fnir: float
    wrong_identity_accept_rate: float
    zero_event_fpir_upper_bound_95: float | None
    clustered_fpir: ClusteredFPIRResult | None = None


def calibrate_open_set_threshold(
    unknown_max_scores: np.ndarray,
    *,
    target_fpir: float,
    roster_size: int,
) -> OpenSetCalibration:
    """
    Choose the lowest threshold τ where observed unknown-probe false accept rate <= target_fpir.
    Calibrates directly on max-over-roster unknown similarities (NOT pairwise impostor scores).
    """
    if isinstance(target_fpir, bool) or not math.isfinite(float(target_fpir)) or not (0.0 < float(target_fpir) < 1.0):
        raise ValueError("target_fpir must be a finite float strictly between 0 and 1.")
    if isinstance(roster_size, bool) or not isinstance(roster_size, int) or roster_size <= 0:
        raise ValueError("roster_size must be a positive integer.")
    arr = np.asarray(unknown_max_scores, dtype=np.float64).reshape(-1)
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        raise ValueError("unknown_max_scores must be a non-empty finite array.")

    target_f = float(target_fpir)
    max_allowed_accepts = int(math.floor(target_f * arr.size))
    sorted_desc = np.sort(arr)[::-1]
    if max_allowed_accepts >= arr.size:
        threshold = float(sorted_desc[-1])
    else:
        # Strictly above the (max_allowed_accepts)-th largest unknown score (0-indexed).
        boundary = float(sorted_desc[max_allowed_accepts])
        threshold = float(np.nextafter(boundary, np.inf))
    if not math.isfinite(threshold):
        raise ValueError("Computed open-set threshold is non-finite.")

    observed_fpir = float(np.mean(arr >= threshold))
    min_recommended = math.ceil(3.0 / target_f)
    warning = None
    if arr.size < min_recommended:
        warning = (
            f"Insufficient unknown calibration probes ({arr.size} < {min_recommended}) "
            f"to bound FPIR <= {target_f:.4f} at ~95% confidence."
        )
    return OpenSetCalibration(
        target_fpir=target_f,
        threshold=threshold,
        roster_size=roster_size,
        unknown_probe_count=int(arr.size),
        observed_fpir=observed_fpir,
        sample_size_warning=warning,
    )


def evaluate_open_set_max_score(
    known_sim_matrix: np.ndarray,
    known_targets: np.ndarray,
    unknown_sim_matrix: np.ndarray,
    *,
    threshold: float | None = None,
    calibration: OpenSetCalibration | None = None,
    expected_roster_size: int | None = None,
    unknown_cluster_ids: np.ndarray | None = None,
    fpir_bootstrap_iterations: int = 1000,
    fpir_bootstrap_seed: int = 42,
) -> OpenSetEvaluation:
    """
    Evaluate open-set identification given [N_known, R] and [N_unknown, R] similarity matrices
    and a frozen max-over-roster threshold (optionally bound to an `OpenSetCalibration` to
    enforce roster-size compatibility).
    """
    if calibration is not None:
        if threshold is None:
            threshold = calibration.threshold
        elif not math.isclose(float(threshold), calibration.threshold, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError(
                f"Provided threshold ({threshold}) does not match calibration threshold ({calibration.threshold})."
            )
    if threshold is None or isinstance(threshold, bool):
        raise ValueError("A finite numeric threshold or calibration object is required.")
    thr = float(threshold)
    if not math.isfinite(thr):
        raise ValueError(f"threshold must be finite, got {threshold!r}.")

    k_mat = np.asarray(known_sim_matrix, dtype=np.float64)
    u_mat = np.asarray(unknown_sim_matrix, dtype=np.float64)
    raw_targets = np.asarray(known_targets)
    if raw_targets.dtype.kind not in {"i", "u"}:
        raise ValueError(f"known_targets must have an integer dtype, got {raw_targets.dtype}.")
    targets = raw_targets.astype(np.int64, copy=False).reshape(-1)
    if k_mat.ndim != 2 or u_mat.ndim != 2 or k_mat.shape[1] != u_mat.shape[1]:
        raise ValueError("Similarity matrices must be 2D with matching roster width R.")
    roster_w = int(k_mat.shape[1])
    if roster_w <= 0:
        raise ValueError("Roster width R must be positive.")
    if calibration is not None and calibration.roster_size != roster_w:
        raise ValueError(
            f"Calibration roster_size ({calibration.roster_size}) does not match evaluation roster width ({roster_w})."
        )
    if expected_roster_size is not None:
        if isinstance(expected_roster_size, bool) or expected_roster_size <= 0:
            raise ValueError("expected_roster_size must be a positive integer.")
        if expected_roster_size != roster_w:
            raise ValueError(
                f"expected_roster_size ({expected_roster_size}) does not match evaluation roster width ({roster_w})."
            )
    if k_mat.shape[0] == 0 or u_mat.shape[0] == 0 or k_mat.shape[0] != targets.size:
        raise ValueError("Probe counts must be non-empty and match known_targets length.")
    if not (np.all(np.isfinite(k_mat)) and np.all(np.isfinite(u_mat))):
        raise ValueError("Similarity matrices must be finite.")
    if np.any(targets < 0) or np.any(targets >= roster_w):
        raise ValueError(
            f"known_targets indices must lie in [0, {roster_w - 1}]; "
            f"got min={int(targets.min())}, max={int(targets.max())}."
        )

    k_top_idx = np.argmax(k_mat, axis=1)
    k_top_sim = k_mat[np.arange(k_mat.shape[0]), k_top_idx]
    u_top_sim = np.max(u_mat, axis=1)

    false_accepts = u_top_sim >= thr
    fpir = float(np.mean(false_accepts))
    accepted_known = k_top_sim >= thr
    wrong_id_accept = float(np.mean(accepted_known & (k_top_idx != targets)))
    fnir = float(np.mean((~accepted_known) | (k_top_idx != targets)))
    zero_ub = zero_event_upper_bound_95(u_mat.shape[0]) if not np.any(false_accepts) else None
    clustered_res: ClusteredFPIRResult | None = None
    if unknown_cluster_ids is not None:
        clustered_res = clustered_fpir_confidence(
            unknown_cluster_ids,
            u_top_sim,
            threshold=thr,
            iterations=fpir_bootstrap_iterations,
            seed=fpir_bootstrap_seed,
        )
        # When clustered IDs are supplied, surface the conservative cluster-level bound.
        if clustered_res.zero_event_cluster_upper_bound_95 is not None:
            zero_ub = clustered_res.zero_event_cluster_upper_bound_95
    return OpenSetEvaluation(
        threshold=thr,
        roster_size=roster_w,
        known_probes=int(k_mat.shape[0]),
        unknown_probes=int(u_mat.shape[0]),
        fpir=fpir,
        fnir=fnir,
        wrong_identity_accept_rate=wrong_id_accept,
        zero_event_fpir_upper_bound_95=zero_ub,
        clustered_fpir=clustered_res,
    )
