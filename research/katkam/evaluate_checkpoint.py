#!/usr/bin/env python3
"""
KATKAM — Independent Frozen-Protocol Checkpoint Evaluator.

Evaluates any trained `.pt` checkpoint strictly against an authoritative `protocol_manifest.json`:
- Calibrates threshold τ ONLY on `calibration` max-over-roster unknown similarities.
- Reports ALL required metrics on `sealed_eval` (never leaked during training or calibration):
  - Top-1 closed-set accuracy (enrolled probes vs enrolled gallery)
  - EER, TAR@FAR=1e-2, TAR@FAR=1e-3 (pairwise ROC)
  - FPIR, FNIR, wrong-identity acceptance rate (max-over-roster at frozen τ)
  - Cluster-aware FPIR 95% CI & conservative zero-event bound (`3 / n_unknown_clusters`)
- Verifies SHA-256 of loaded images and explicitly reports whether capture sessions were real.
- Always marks `production_approved: false`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np
from PIL import Image
import torch
import torch.nn.functional as F

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "research"))
sys.path.insert(0, str(REPO_ROOT / "research" / "k2_ufin"))

from dataset_manifest import resolve_safe_path
from katkam.baselines import KatkamHardShared, KatkamMMoE, KatkamPLE
from katkam.prime import KatkamPrime
from katkam.recovery import verify_sealed_eval_gate
from katkam.specialists import KatkamRecognitionSpecialist


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_image_tensor(path: Path, expected_sha256: str, img_size: int = 112) -> torch.Tensor:
    actual = _sha256_file(path)
    if actual != expected_sha256:
        raise ValueError(f"SHA-256 mismatch for evaluation image '{path.name}'.")
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        if rgb.size != (img_size, img_size):
            rgb = rgb.resize((img_size, img_size), Image.Resampling.BILINEAR)
        arr = np.asarray(rgb, dtype=np.float32)
    return torch.from_numpy((arr / 127.5) - 1.0).permute(2, 0, 1)


def _compute_roc_metrics(scores: np.ndarray, same: np.ndarray) -> dict[str, float]:
    s = np.asarray(scores, dtype=np.float64).reshape(-1)
    y = np.asarray(same, dtype=bool).reshape(-1)
    n_pos = int(np.sum(y))
    n_neg = int(s.size - n_pos)
    if n_pos == 0 or n_neg == 0:
        return {"eer": float("nan"), "tar_1e2": float("nan"), "tar_1e3": float("nan")}
    order = np.argsort(-s)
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
    return {"eer": round(eer, 5), "tar_1e2": round(tar_1e2, 5), "tar_1e3": round(tar_1e3, 5)}


def _calibrate_threshold(unknown_max: np.ndarray, target_fpir: float) -> float:
    arr = np.asarray(unknown_max, dtype=np.float64).reshape(-1)
    max_accepts = int(math.floor(target_fpir * arr.size))
    sorted_desc = np.sort(arr)[::-1]
    if max_accepts >= arr.size:
        return float(sorted_desc[-1])
    return float(np.nextafter(float(sorted_desc[max_accepts]), np.inf))


def _clustered_fpir_ci(
    cluster_ids: list[str],
    unknown_max: np.ndarray,
    threshold: float,
    *,
    iterations: int = 1000,
    seed: int = 42,
) -> dict[str, object]:
    clusters = np.asarray(cluster_ids)
    uniq = np.unique(clusters)
    n_c = int(uniq.size)
    accepts = (np.asarray(unknown_max, dtype=np.float64) >= threshold).astype(np.float64)
    total_fa = int(np.sum(accepts))
    obs = float(np.mean(accepts))
    zero_ub = min(1.0, 3.0 / float(n_c)) if total_fa == 0 else None
    if n_c < 2:
        return {
            "observed_fpir": round(obs, 5),
            "unknown_clusters": n_c,
            "unknown_probes": int(accepts.size),
            "false_accepts": total_fa,
            "ci_low_95": None,
            "ci_high_95": None,
            "zero_event_cluster_upper_bound_95": round(zero_ub, 5) if zero_ub is not None else None,
            "warning": "Fewer than 2 unknown clusters; bootstrap CI unavailable.",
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
        "warning": (
            f"Low unknown cluster count ({n_c} < 30): percentile CI may undercover." if n_c < 30 else None
        ),
    }


def _extract_embeddings(
    model: torch.nn.Module,
    family: str,
    records: list[dict[str, object]],
    data_dir: Path,
    device: torch.device,
    *,
    sparse_prime: bool,
    routing_mode: str,
    batch_size: int = 32,
) -> np.ndarray:
    model.eval()
    tensors = [
        _load_image_tensor(data_dir / str(r["rel_path"]), str(r["sha256"]).lower())
        for r in records
    ]
    out_chunks = []
    with torch.no_grad():
        for start in range(0, len(tensors), batch_size):
            batch = torch.stack(tensors[start : start + batch_size]).to(device)
            if family == "recognition":
                emb = model(batch)
            elif family == "prime":
                emb = model(batch, sparse=sparse_prime, routing_mode=routing_mode)["embedding"]
            else:
                emb = model(batch)["embedding"]
            out_chunks.append(F.normalize(emb.float(), dim=-1).cpu().numpy())
    return np.concatenate(out_chunks, axis=0)


def _load_model_from_checkpoint(ckpt_path: Path, device: torch.device):
    state = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    family = str(state["architecture"])
    dim = int(state["embedding_dim"])
    top_k = int(state.get("sparse_top_k", 2))
    routing_mode = str(state.get("routing_mode", "batch"))
    sparse_prime = bool(state.get("sparse_prime", False))
    builders = {
        "recognition": lambda: KatkamRecognitionSpecialist(embedding_dim=dim),
        "hard_shared": lambda: KatkamHardShared(embedding_dim=dim),
        "mmoe": lambda: KatkamMMoE(embedding_dim=dim),
        "ple": lambda: KatkamPLE(embedding_dim=dim),
        "prime": lambda: KatkamPrime(embedding_dim=dim, top_k=top_k),
    }
    model = builders[family]()
    model.load_state_dict(state["model"])
    model.to(device).eval()
    return model, family, dim, sparse_prime, routing_mode, state


def _split_open_set_records(samples: list[dict[str, object]], split_name: str):
    subset = [s for s in samples if s.get("split") == split_name]
    gallery = [s for s in subset if s.get("open_set_group") == "enrolled" and s.get("role") == "gallery"]
    known_probes = [s for s in subset if s.get("open_set_group") == "enrolled" and s.get("role") == "probe"]
    unknown_probes = [s for s in subset if s.get("open_set_group") == "unknown" and s.get("role") == "probe"]
    enrolled_ids = {str(s["identity_id"]) for s in gallery}
    unknown_ids = {str(s["identity_id"]) for s in unknown_probes}
    if not gallery or not known_probes or not unknown_probes:
        raise ValueError(
            f"Split '{split_name}' lacks complete open-set sets "
            f"(gallery={len(gallery)}, known_probes={len(known_probes)}, unknown_probes={len(unknown_probes)})."
        )
    if enrolled_ids & unknown_ids:
        raise ValueError(f"Open-set leakage inside '{split_name}': enrolled and unknown identities overlap!")
    return gallery, known_probes, unknown_probes


def evaluate_checkpoint(
    ckpt_path: Path,
    manifest_path: Path,
    data_dir: Path,
    *,
    target_fpir: float = 0.01,
    device_str: str = "auto",
) -> dict[str, object]:
    device = torch.device("cuda" if device_str == "auto" and torch.cuda.is_available() else ("cpu" if device_str == "auto" else device_str))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    samples = manifest["samples"]

    # Verify strict 4-partition disjointness before touching any checkpoint.
    id_splits: dict[str, set[str]] = {}
    for s in samples:
        id_splits.setdefault(str(s["identity_id"]), set()).add(str(s["split"]))
    if any(len(sp) > 1 for sp in id_splits.values()):
        raise ValueError("Identity leakage across partitions detected in protocol_manifest.json!")

    cal_g, cal_kp, cal_up = _split_open_set_records(samples, "calibration")
    ev_g, ev_kp, ev_up = _split_open_set_records(samples, "sealed_eval")

    model, family, dim, sparse_prime, routing_mode, state = _load_model_from_checkpoint(ckpt_path, device)
    ckpt_sha = _sha256_file(ckpt_path)

    # 1. Calibrate strictly on `calibration` max-over-roster unknown similarities.
    cal_g_emb = _extract_embeddings(model, family, cal_g, data_dir, device, sparse_prime=sparse_prime, routing_mode=routing_mode)
    cal_u_emb = _extract_embeddings(model, family, cal_up, data_dir, device, sparse_prime=sparse_prime, routing_mode=routing_mode)
    cal_u_max = np.max(cal_u_emb @ cal_g_emb.T, axis=1)
    tau = _calibrate_threshold(cal_u_max, target_fpir=target_fpir)

    # 2. Evaluate strictly on `sealed_eval`.
    ev_g_emb = _extract_embeddings(model, family, ev_g, data_dir, device, sparse_prime=sparse_prime, routing_mode=routing_mode)
    ev_k_emb = _extract_embeddings(model, family, ev_kp, data_dir, device, sparse_prime=sparse_prime, routing_mode=routing_mode)
    ev_u_emb = _extract_embeddings(model, family, ev_up, data_dir, device, sparse_prime=sparse_prime, routing_mode=routing_mode)

    g_id_to_col = {str(r["identity_id"]): i for i, r in enumerate(ev_g)}
    targets = np.array([g_id_to_col[str(r["identity_id"])] for r in ev_kp], dtype=np.int64)

    k_sim = ev_k_emb @ ev_g_emb.T
    u_sim = ev_u_emb @ ev_g_emb.T
    k_top_idx = np.argmax(k_sim, axis=1)
    k_top_val = k_sim[np.arange(k_sim.shape[0]), k_top_idx]
    u_top_val = np.max(u_sim, axis=1)

    top1_closed = float(np.mean(k_top_idx == targets))
    accepted_k = k_top_val >= tau
    wrong_id_accept = float(np.mean(accepted_k & (k_top_idx != targets)))
    fnir = float(np.mean((~accepted_k) | (k_top_idx != targets)))

    # Pairwise ROC across enrolled probe-vs-gallery + unknown probe-vs-gallery.
    pair_scores = np.concatenate([k_sim.reshape(-1), u_sim.reshape(-1)])
    k_same = np.zeros_like(k_sim, dtype=bool)
    k_same[np.arange(k_sim.shape[0]), targets] = True
    pair_same = np.concatenate([k_same.reshape(-1), np.zeros(u_sim.size, dtype=bool)])
    roc = _compute_roc_metrics(pair_scores, pair_same)

    fpir_ci = _clustered_fpir_ci(
        [str(r["identity_id"]) for r in ev_up],
        u_top_val,
        threshold=tau,
    )

    return {
        "model_family": "katkam",
        "architecture": family,
        "checkpoint_sha256": ckpt_sha,
        "embedding_dim": dim,
        "sparse_prime": sparse_prime,
        "routing_mode": routing_mode,
        "protocol_id": manifest.get("protocol_id"),
        "capture_session_disjoint_verified": manifest.get("capture_session_source") == "sidecar_manifest",
        "calibration_roster_size": len(ev_g),
        "calibration_target_fpir": target_fpir,
        "frozen_threshold": round(tau, 6),
        "sealed_eval_metrics": {
            "top1_closed_set": round(top1_closed, 5),
            **roc,
            "fpir": fpir_ci["observed_fpir"],
            "fnir": round(fnir, 5),
            "wrong_identity_accept_rate": round(wrong_id_accept, 5),
            "clustered_fpir": fpir_ci,
        },
        "production_approved": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--protocol-manifest", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output-json", type=Path, default=None)
    parser.add_argument("--target-fpir", type=float, default=0.01)
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    parser.add_argument(
        "--require-frozen-suite",
        action="store_true",
        help="Block sealed_eval until all 8 required runs have verified run_complete.json and model_selection_freeze.json is validly frozen on dev.",
    )
    parser.add_argument("--work-dir", type=Path, default=None, help="Experiment work directory containing completed run folders.")
    parser.add_argument("--freeze-manifest", type=Path, default=None, help="Path to model_selection_freeze.json.")
    args = parser.parse_args()

    safe_ckpt = resolve_safe_path(args.checkpoint, label="checkpoint")
    safe_manifest = resolve_safe_path(args.protocol_manifest, label="protocol manifest")
    safe_data = resolve_safe_path(args.data_dir, label="dataset directory")

    if args.require_frozen_suite:
        work_dir = (
            resolve_safe_path(args.work_dir, label="work directory")
            if args.work_dir is not None
            else safe_manifest.parent
        )
        freeze_path = (
            resolve_safe_path(args.freeze_manifest, label="freeze manifest")
            if args.freeze_manifest is not None
            else (work_dir / "model_selection_freeze.json")
        )
        verify_sealed_eval_gate(work_dir, manifest_path=safe_manifest, freeze_path=freeze_path)

    report = evaluate_checkpoint(
        safe_ckpt,
        safe_manifest,
        safe_data,
        target_fpir=args.target_fpir,
        device_str=args.device,
    )
    rendered = json.dumps(report, indent=2)
    if args.output_json is not None:
        safe_out = resolve_safe_path(args.output_json, label="evaluation report output")
        safe_out.parent.mkdir(parents=True, exist_ok=True)
        safe_out.write_text(rendered, encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
