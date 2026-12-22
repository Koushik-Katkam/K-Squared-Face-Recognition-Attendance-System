"""Pure numerical metrics, CAL calibration, clustered FPIR CI, and deployed K²-FRS dual-fusion evaluation."""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def l2_normalize_fp64(embs: np.ndarray) -> np.ndarray:
    arr = np.asarray(embs, dtype=np.float64)
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D embeddings, got shape {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError("Non-finite embedding values detected")
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms > 0.0, norms, 1.0)
    return arr / norms


def _summary_stats(vals: np.ndarray) -> dict[str, float]:
    arr = np.asarray(vals, dtype=np.float64).reshape(-1)
    if arr.size == 0:
        return {"mean": 0.0, "std": 0.0, "p05": 0.0, "p50": 0.0, "p95": 0.0}
    return {
        "mean": round(float(np.mean(arr)), 5),
        "std": round(float(np.std(arr)), 5),
        "p05": round(float(np.percentile(arr, 5)), 5),
        "p50": round(float(np.percentile(arr, 50)), 5),
        "p95": round(float(np.percentile(arr, 95)), 5),
    }


def compute_pairwise_roc(scores: np.ndarray, same: np.ndarray) -> dict[str, float]:
    s = np.asarray(scores, dtype=np.float64).reshape(-1)
    y = np.asarray(same, dtype=bool).reshape(-1)
    n_pos = int(np.sum(y))
    n_neg = int(s.size - n_pos)
    if n_pos == 0 or n_neg == 0:
        return {"eer": float("nan"), "tar_1e2": float("nan"), "tar_1e3": float("nan"), "auc": float("nan")}
    order = np.argsort(-s, kind="mergesort")
    y_sorted = y[order]
    tp = np.cumsum(y_sorted)
    fp = np.cumsum(~y_sorted)
    tpr = tp / float(n_pos)
    fpr = fp / float(n_neg)
    fnr = 1.0 - tpr
    eer_idx = int(np.argmin(np.abs(fpr - fnr)))
    eer = float(0.5 * (fpr[eer_idx] + fnr[eer_idx]))
    tar_1e2 = float(np.max(tpr[fpr <= 1e-2])) if np.any(fpr <= 1e-2) else 0.0
    tar_1e3 = float(np.max(tpr[fpr <= 1e-3])) if np.any(fpr <= 1e-3) else 0.0
    auc = float(np.trapezoid(tpr, fpr)) if hasattr(np, "trapezoid") else float(np.trapz(tpr, fpr))
    return {
        "eer": round(eer, 5),
        "tar_1e2": round(tar_1e2, 5),
        "tar_1e3": round(tar_1e3, 5),
        "auc": round(auc, 5),
    }


def calibrate_threshold_fpir(unknown_max_scores: np.ndarray, target_fpir: float = 0.01) -> float:
    arr = np.asarray(unknown_max_scores, dtype=np.float64).reshape(-1)
    if arr.size == 0:
        raise ValueError("Cannot calibrate threshold without unknown probes")
    max_accepts = int(math.floor(target_fpir * arr.size))
    sorted_desc = np.sort(arr)[::-1]
    if max_accepts >= arr.size:
        return float(sorted_desc[-1])
    return float(np.nextafter(float(sorted_desc[max_accepts]), np.inf))


def clustered_fpir_ci(
    cluster_ids: list[str],
    unknown_max_scores: np.ndarray,
    threshold: float,
    *,
    iterations: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    clusters = np.asarray(cluster_ids)
    uniq = np.unique(clusters)
    n_c = int(uniq.size)
    accepts = (np.asarray(unknown_max_scores, dtype=np.float64) >= threshold).astype(np.float64)
    total_fa = int(np.sum(accepts))
    obs = float(np.mean(accepts)) if accepts.size else 0.0
    zero_ub = min(1.0, 3.0 / float(n_c)) if (total_fa == 0 and n_c > 0) else None
    if n_c < 2:
        return {
            "observed_fpir": round(obs, 5),
            "unknown_clusters": n_c,
            "unknown_probes": int(accepts.size),
            "false_accepts": total_fa,
            "ci_low_95": None,
            "ci_high_95": None,
            "zero_event_cluster_upper_bound_95": round(zero_ub, 5) if zero_ub is not None else None,
        }
    c_sums = np.array([float(np.sum(accepts[clusters == c])) for c in uniq])
    c_lens = np.array([float(np.sum(clusters == c)) for c in uniq])
    rng = np.random.default_rng(seed)
    boot = np.empty(iterations, dtype=np.float64)
    for i in range(iterations):
        sel = rng.integers(0, n_c, size=n_c)
        boot[i] = float(np.sum(c_sums[sel]) / np.sum(c_lens[sel]))
    return {
        "observed_fpir": round(obs, 5),
        "unknown_clusters": n_c,
        "unknown_probes": int(accepts.size),
        "false_accepts": total_fa,
        "ci_low_95": round(float(np.percentile(boot, 2.5)), 5),
        "ci_high_95": round(float(np.percentile(boot, 97.5)), 5),
        "zero_event_cluster_upper_bound_95": round(zero_ub, 5) if zero_ub is not None else None,
    }


def _build_centroids(embs: np.ndarray, labels: np.ndarray, num_classes: int) -> np.ndarray:
    centroids = np.zeros((num_classes, embs.shape[1]), dtype=np.float64)
    for cid in range(num_classes):
        mask = labels == cid
        if not np.any(mask):
            raise ValueError(f"Gallery class {cid} has zero samples")
        centroids[cid] = embs[mask].mean(axis=0)
    return l2_normalize_fp64(centroids)


def _evaluate_similarity_matrices(
    *,
    k_centroid_sim: np.ndarray,
    cal_u_sim: np.ndarray,
    test_u_sim: np.ndarray,
    kp_targets: np.ndarray,
    k_nn_sim: np.ndarray,
    gallery_labels: np.ndarray,
    cal_u_clusters: list[str],
    test_u_clusters: list[str],
    target_fpir: float = 0.01,
) -> dict[str, Any]:
    cal_u_max = np.max(cal_u_sim, axis=1)
    tau = calibrate_threshold_fpir(cal_u_max, target_fpir=target_fpir)
    cal_attained = float(np.mean(cal_u_max >= tau))

    k_top_idx = np.argmax(k_centroid_sim, axis=1)
    k_top_val = k_centroid_sim[np.arange(k_centroid_sim.shape[0]), k_top_idx]
    test_u_max = np.max(test_u_sim, axis=1)

    centroid_top1 = float(np.mean(k_top_idx == kp_targets))
    nn_idx = gallery_labels[np.argmax(k_nn_sim, axis=1)]
    nn_top1 = float(np.mean(nn_idx == kp_targets))

    accepted_k = k_top_val >= tau
    wrong_id_accept = float(np.mean(accepted_k & (k_top_idx != kp_targets)))
    test_fnir = float(np.mean((~accepted_k) | (k_top_idx != kp_targets)))

    # Pairwise ROC across known probes vs centroids + unknown test probes vs centroids
    pair_scores = np.concatenate([k_centroid_sim.reshape(-1), test_u_sim.reshape(-1)])
    k_same = np.zeros_like(k_centroid_sim, dtype=bool)
    k_same[np.arange(k_centroid_sim.shape[0]), kp_targets] = True
    pair_same = np.concatenate([k_same.reshape(-1), np.zeros(test_u_sim.size, dtype=bool)])
    roc = compute_pairwise_roc(pair_scores, pair_same)

    gen_vals = pair_scores[pair_same]
    imp_vals = pair_scores[~pair_same]
    gen_stats = _summary_stats(gen_vals)
    imp_stats = _summary_stats(imp_vals)
    denom = math.sqrt(0.5 * (gen_stats["std"] ** 2 + imp_stats["std"] ** 2))
    d_prime = (gen_stats["mean"] - imp_stats["mean"]) / denom if denom > 1e-12 else 0.0

    fpir_ci = clustered_fpir_ci(test_u_clusters, test_u_max, tau)
    cal_ci = clustered_fpir_ci(cal_u_clusters, cal_u_max, tau)
    return {
        "centroid_top1": round(centroid_top1, 5),
        "nn_top1": round(nn_top1, 5),
        **roc,
        "d_prime": round(float(d_prime), 4),
        "cal_threshold_fpir_1pct": round(float(tau), 6),
        "cal_fpir": round(cal_attained, 5),
        "cal_unknown_clusters": cal_ci["unknown_clusters"],
        "test_fpir": fpir_ci["observed_fpir"],
        "test_fnir": round(test_fnir, 5),
        "wrong_id_accept": round(wrong_id_accept, 5),
        "clustered_fpir": fpir_ci,
        "gen_stats": gen_stats,
        "imp_stats": imp_stats,
        "separation_margin": round(gen_stats["mean"] - imp_stats["mean"], 5),
    }


def evaluate_track_embeddings(
    embs: np.ndarray,
    plan: dict[str, Any],
    *,
    target_fpir: float = 0.01,
) -> dict[str, Any]:
    """
    Evaluate single-model embeddings on a frozen Track 1 or Track 2 plan.
    `embs` aligns row-for-row with `plan["samples"]`.
    """
    normed = l2_normalize_fp64(embs)
    idx_g = np.asarray(plan["idx_gallery"], dtype=np.int64)
    idx_kp = np.asarray(plan["idx_known_probes"], dtype=np.int64)
    idx_cal_u = np.asarray(plan["idx_cal_unknown"], dtype=np.int64)
    idx_test_u = np.asarray(plan["idx_test_unknown"], dtype=np.int64)

    g_labels = np.asarray(plan["gallery_labels"], dtype=np.int64)
    kp_targets = np.asarray(plan["known_probe_targets"], dtype=np.int64)
    num_classes = int(plan["num_enrolled_ids"])

    g_emb = normed[idx_g]
    centroids = _build_centroids(g_emb, g_labels, num_classes)
    kp_emb = normed[idx_kp]
    cal_u_emb = normed[idx_cal_u]
    test_u_emb = normed[idx_test_u]

    return _evaluate_similarity_matrices(
        k_centroid_sim=kp_emb @ centroids.T,
        cal_u_sim=cal_u_emb @ centroids.T,
        test_u_sim=test_u_emb @ centroids.T,
        kp_targets=kp_targets,
        k_nn_sim=kp_emb @ g_emb.T,
        gallery_labels=g_labels,
        cal_u_clusters=plan["cal_unknown_identities"],
        test_u_clusters=plan["test_unknown_identities"],
        target_fpir=target_fpir,
    )


def evaluate_dual_fusion(
    primary_embs: np.ndarray,
    secondary_embs: np.ndarray,
    plan: dict[str, Any],
    *,
    w_primary: float = 0.60,
    w_secondary: float = 0.40,
    target_fpir: float = 0.01,
) -> dict[str, Any]:
    """
    Evaluate exact K²-FRS `fusion_dual` (`0.60 * sim_mobilefacenet + 0.40 * sim_sface`)
    from `apps/teacher_mobile/lib/core/ai/on_device_vision_service.dart`, with
    separate CAL calibration.
    """
    p_norm = l2_normalize_fp64(primary_embs)
    s_norm = l2_normalize_fp64(secondary_embs)
    idx_g = np.asarray(plan["idx_gallery"], dtype=np.int64)
    idx_kp = np.asarray(plan["idx_known_probes"], dtype=np.int64)
    idx_cal_u = np.asarray(plan["idx_cal_unknown"], dtype=np.int64)
    idx_test_u = np.asarray(plan["idx_test_unknown"], dtype=np.int64)
    g_labels = np.asarray(plan["gallery_labels"], dtype=np.int64)
    kp_targets = np.asarray(plan["known_probe_targets"], dtype=np.int64)
    num_classes = int(plan["num_enrolled_ids"])

    pg = p_norm[idx_g]
    sg = s_norm[idx_g]
    pc = _build_centroids(pg, g_labels, num_classes)
    sc = _build_centroids(sg, g_labels, num_classes)

    return _evaluate_similarity_matrices(
        k_centroid_sim=w_primary * (p_norm[idx_kp] @ pc.T) + w_secondary * (s_norm[idx_kp] @ sc.T),
        cal_u_sim=w_primary * (p_norm[idx_cal_u] @ pc.T) + w_secondary * (s_norm[idx_cal_u] @ sc.T),
        test_u_sim=w_primary * (p_norm[idx_test_u] @ pc.T) + w_secondary * (s_norm[idx_test_u] @ sc.T),
        kp_targets=kp_targets,
        k_nn_sim=w_primary * (p_norm[idx_kp] @ pg.T) + w_secondary * (s_norm[idx_kp] @ sg.T),
        gallery_labels=g_labels,
        cal_u_clusters=plan["cal_unknown_identities"],
        test_u_clusters=plan["test_unknown_identities"],
        target_fpir=target_fpir,
    )
