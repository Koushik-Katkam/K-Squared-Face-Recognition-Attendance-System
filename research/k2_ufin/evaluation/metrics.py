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
    if not (0.0 < target_fpir < 1.0):
        raise ValueError("target_fpir must lie strictly between 0 and 1.")
    if roster_size <= 0:
        raise ValueError("roster_size must be positive.")
    arr = np.asarray(unknown_max_scores, dtype=np.float64).reshape(-1)
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        raise ValueError("unknown_max_scores must be a non-empty finite array.")

    max_allowed_accepts = int(math.floor(target_fpir * arr.size))
    sorted_desc = np.sort(arr)[::-1]
    if max_allowed_accepts >= arr.size:
        threshold = float(sorted_desc[-1])
    else:
        # Strictly above the (max_allowed_accepts)-th largest unknown score (0-indexed).
        boundary = float(sorted_desc[max_allowed_accepts])
        threshold = float(np.nextafter(boundary, np.inf))

    observed_fpir = float(np.mean(arr >= threshold))
    min_recommended = math.ceil(3.0 / target_fpir)
    warning = None
    if arr.size < min_recommended:
        warning = (
            f"Insufficient unknown calibration probes ({arr.size} < {min_recommended}) "
            f"to bound FPIR <= {target_fpir:.4f} at ~95% confidence."
        )
    return OpenSetCalibration(
        target_fpir=target_fpir,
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
    threshold: float,
) -> OpenSetEvaluation:
    """
    Evaluate open-set identification given [N_known, R] and [N_unknown, R] similarity matrices
    and a frozen max-over-roster threshold.
    """
    k_mat = np.asarray(known_sim_matrix, dtype=np.float64)
    u_mat = np.asarray(unknown_sim_matrix, dtype=np.float64)
    targets = np.asarray(known_targets, dtype=np.int64).reshape(-1)
    if k_mat.ndim != 2 or u_mat.ndim != 2 or k_mat.shape[1] != u_mat.shape[1]:
        raise ValueError("Similarity matrices must be 2D with matching roster width R.")
    if k_mat.shape[0] == 0 or u_mat.shape[0] == 0 or k_mat.shape[0] != targets.size:
        raise ValueError("Probe counts must be non-empty and match known_targets length.")
    if not (np.all(np.isfinite(k_mat)) and np.all(np.isfinite(u_mat))):
        raise ValueError("Similarity matrices must be finite.")

    k_top_idx = np.argmax(k_mat, axis=1)
    k_top_sim = k_mat[np.arange(k_mat.shape[0]), k_top_idx]
    u_top_sim = np.max(u_mat, axis=1)

    false_accepts = u_top_sim >= threshold
    fpir = float(np.mean(false_accepts))
    accepted_known = k_top_sim >= threshold
    wrong_id_accept = float(np.mean(accepted_known & (k_top_idx != targets)))
    fnir = float(np.mean((~accepted_known) | (k_top_idx != targets)))
    zero_ub = zero_event_upper_bound_95(u_mat.shape[0]) if not np.any(false_accepts) else None
    return OpenSetEvaluation(
        threshold=float(threshold),
        roster_size=int(k_mat.shape[1]),
        known_probes=int(k_mat.shape[0]),
        unknown_probes=int(u_mat.shape[0]),
        fpir=fpir,
        fnir=fnir,
        wrong_identity_accept_rate=wrong_id_accept,
        zero_event_fpir_upper_bound_95=zero_ub,
    )
