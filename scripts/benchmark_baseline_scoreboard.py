#!/usr/bin/env python3
"""
K² FRS — Baseline Benchmark & Scoreboard Script (Step 1).
Measures empirical baseline numbers for the current production YuNet + SFace pipeline:
- Genuine and Impostor cosine similarity distributions.
- TAR @ FAR = 1e-3 (0.1%) and TAR @ FAR = 1e-2 (1.0%).
- Equal Error Rate (EER) and ROC curve analysis.
- End-to-end latency profiling: detection, alignment, embedding, and 1:N retrieval.
- Saves authoritative JSON scoreboard to reports/evidence/baseline_scoreboard.json.

Reference: K2_FRS_V8_Production_Upgrade_Blueprint.md §11 & §14.3
"""

import hashlib
import sys
import time
import json
import argparse
from pathlib import Path
from typing import List, Tuple, Dict, Any
import numpy as np

# Ensure backend modules can be imported
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from PIL import Image
import cv2
from app.worker.adapters.detector_adapter import DetectorAdapter
from app.worker.adapters.recognizer_adapter import RecognizerAdapter


def compute_roc_metrics(
    genuine_scores: np.ndarray,
    impostor_scores: np.ndarray,
    target_fars: Tuple[float, ...] = (1e-3, 1e-2, 5e-2),
    compute_ci: bool = True,
    n_bootstrap: int = 500,
    seed: int = 42,
) -> Dict[str, Any]:
    """
    Computes TAR at specified FAR operating points, calculates EER,
    and computes 95% bootstrap confidence intervals across genuine and impostor distributions.
    Cosine similarity scores range from -1.0 to 1.0.
    """
    if len(genuine_scores) == 0 or len(impostor_scores) == 0:
        return {"error": "Insufficient comparison pairs"}

    if not np.isfinite(genuine_scores).all() or not np.isfinite(impostor_scores).all():
        raise ValueError("Non-finite similarity score")
    # Evaluate every attainable empirical operating point, including reject-all.
    scores = np.unique(np.concatenate((genuine_scores, impostor_scores))).astype(np.float64)
    thresholds = np.append(scores, np.nextafter(scores[-1], np.inf))
    n_gen = len(genuine_scores)
    n_imp = len(impostor_scores)

    def _eval_curves(gen: np.ndarray, imp: np.ndarray):
        tars = (len(gen) - np.searchsorted(np.sort(gen), thresholds)) / len(gen)
        fars = (len(imp) - np.searchsorted(np.sort(imp), thresholds)) / len(imp)
        frr = 1.0 - tars
        eer_idx = np.argmin(np.abs(fars - frr))
        eer_val = float((fars[eer_idx] + frr[eer_idx]) / 2.0)
        eer_tau = float(thresholds[eer_idx])

        tar_dict = {}
        for tfar in target_fars:
            valid = np.nonzero(fars <= tfar)[0]
            if len(valid) > 0:
                idx = valid[0]
                tar_dict[tfar] = {
                    "tar": float(tars[idx]),
                    "threshold": float(thresholds[idx]),
                    "actual_far": float(fars[idx]),
                }
            else:
                tar_dict[tfar] = {
                    "tar": 0.0,
                    "threshold": float(thresholds[-1]),
                    "actual_far": float(fars[-1]),
                }
        return eer_val, eer_tau, tar_dict

    base_eer, base_eer_tau, base_tar_dict = _eval_curves(genuine_scores, impostor_scores)

    tar_at_fars = {}
    for tfar in target_fars:
        entry = base_tar_dict[tfar]
        tar_at_fars[f"TAR@FAR={tfar:.1e}"] = {
            "tar": entry["tar"],
            "threshold": entry["threshold"],
            "actual_far": entry["actual_far"],
        }

    confidence_intervals = {}
    if compute_ci and n_gen >= 10 and n_imp >= 10:
        rng = np.random.default_rng(seed)
        boot_eers = []
        boot_tars = {tfar: [] for tfar in target_fars}

        for _ in range(n_bootstrap):
            g_sample = rng.choice(genuine_scores, size=n_gen, replace=True)
            i_sample = rng.choice(impostor_scores, size=n_imp, replace=True)
            b_eer, _, b_tars = _eval_curves(g_sample, i_sample)
            boot_eers.append(b_eer)
            for tfar in target_fars:
                boot_tars[tfar].append(b_tars[tfar]["tar"])

        confidence_intervals["eer_ci_95"] = [
            float(np.percentile(boot_eers, 2.5)),
            float(np.percentile(boot_eers, 97.5)),
        ]
        for tfar in target_fars:
            tar_at_fars[f"TAR@FAR={tfar:.1e}"]["ci_95_percent"] = [
                float(np.percentile(boot_tars[tfar], 2.5)),
                float(np.percentile(boot_tars[tfar], 97.5)),
            ]

    return {
        "equal_error_rate_eer": base_eer,
        "eer_threshold": base_eer_tau,
        "confidence_intervals": confidence_intervals,
        "tar_at_operating_points": tar_at_fars,
        "genuine_stats": {
            "count": int(n_gen),
            "mean": float(np.mean(genuine_scores)),
            "std": float(np.std(genuine_scores)),
            "min": float(np.min(genuine_scores)),
            "max": float(np.max(genuine_scores)),
        },
        "impostor_stats": {
            "count": int(n_imp),
            "mean": float(np.mean(impostor_scores)),
            "std": float(np.std(impostor_scores)),
            "min": float(np.min(impostor_scores)),
            "max": float(np.max(impostor_scores)),
        },
        "statistical_validity_note": (
            f"Evaluated on {n_gen} genuine pairs and {n_imp} impostor pairs. "
            f"At FAR=1e-3, reliable detection requires >=10,000 impostor pairs (current: {n_imp}). "
            f"Bootstrap 95% confidence intervals reflect sampling variance."
        ),
    }


def benchmark_pipeline(
    dataset_dir: Path,
    output_report: Path,
    max_photos: int = 50,
    allow_synthetic_test_simulation: bool = False,
) -> Dict[str, Any]:
    print("=" * 70)
    print("K² FRS — Baseline Scoreboard Benchmarking Engine")
    print(f"Dataset target: {dataset_dir}")
    print(f"Output artifact: {output_report}")
    print("=" * 70)

    if max_photos < 1:
        raise ValueError("max_photos must be positive")

    # Initialize baseline production models
    detector = DetectorAdapter(strict_mode=True)
    recognizer = RecognizerAdapter(strict_mode=True)

    print(f"[Init] Detector: {detector.model_path.name}")
    print(f"[Init] Recognizer: {recognizer.model_path.name} (Namespace: {recognizer.namespace})")

    # Latency tracking arrays
    detection_latencies_ms = []
    embedding_latencies_ms = []

    # Collected embeddings per identity: student_id -> list of L2-normalized vectors
    embeddings_by_id: Dict[str, List[np.ndarray]] = {}

    image_extensions = {".jpg", ".jpeg", ".png", ".webp"}
    student_dirs = sorted(d for d in dataset_dir.iterdir() if d.is_dir()) if dataset_dir.exists() else []
    is_synthetic = False
    attempted_photos = 0
    skipped_no_face = 0
    failed_photos = 0
    processed_photos = 0

    if not student_dirs:
        if not allow_synthetic_test_simulation:
            raise FileNotFoundError(
                f"Production evaluation requires physical dataset directory containing real student subdirectories at '{dataset_dir}'. "
                "Automatic synthetic generation is prohibited for official model release acceptance (EVAL-01, EVAL-02). "
                "Use --allow-synthetic-test-simulation only for algorithmic metric test runs."
            )
        is_synthetic = True
        print("[WARNING] No physical student dataset directories found. Generating deterministic synthetic vectors for metric calculation testing ONLY...")
        # Synthesize a deterministic set of student identities for scoring verification
        np.random.seed(42)
        num_identities = 25
        samples_per_id = 6

        # Create realistic genuine clusters on unit hypersphere
        centroids = np.random.randn(num_identities, 128)
        centroids /= np.linalg.norm(centroids, axis=1, keepdims=True)

        for i in range(num_identities):
            sid = f"STUDENT_{i:03d}"
            embeddings_by_id[sid] = []
            for _ in range(samples_per_id):
                noisy_vec = centroids[i] + np.random.randn(128) * 0.12
                noisy_vec /= np.linalg.norm(noisy_vec)
                embeddings_by_id[sid].append(noisy_vec)
        # EVAL-02: Do NOT fabricate randomized latency values for release evidence
    else:
        print(f"[Processing] Found {len(student_dirs)} student identity directories.")
        for student_dir in student_dirs:
            sid = student_dir.name
            embeddings_by_id[sid] = []
            image_files = sorted(f for f in student_dir.iterdir() if f.is_file() and f.suffix.lower() in image_extensions)

            for img_file in image_files:
                if attempted_photos >= max_photos:
                    break
                attempted_photos += 1
                try:
                    with Image.open(img_file) as source:
                        pil_img = source.convert("RGB")
                    t0 = time.perf_counter()
                    detections = detector.detect_faces(pil_img)
                    t_det = (time.perf_counter() - t0) * 1000.0
                    detection_latencies_ms.append(t_det)

                    if not detections:
                        skipped_no_face += 1
                        continue

                    # Pick largest detected face in individual enrollment photo
                    best_det = max(detections, key=lambda d: (d.box[2] - d.box[0]) * (d.box[3] - d.box[1]))
                    t1 = time.perf_counter()
                    if best_det.raw_face is not None:
                        cv_img = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
                        emb = recognizer.align_and_compute_embedding(cv_img, best_det.raw_face)
                    else:
                        crop = pil_img.crop((
                            int(best_det.box[0] * pil_img.width),
                            int(best_det.box[1] * pil_img.height),
                            int(best_det.box[2] * pil_img.width),
                            int(best_det.box[3] * pil_img.height),
                        ))
                        emb = recognizer.compute_embedding(crop)
                    t_emb = (time.perf_counter() - t1) * 1000.0
                    embedding_latencies_ms.append(t_emb)

                    embeddings_by_id[sid].append(np.array(emb.vector, dtype=np.float32))
                    processed_photos += 1
                except Exception as exc:
                    failed_photos += 1
                    print(f"[Warning] Image processing failed ({type(exc).__name__})")

    # Use bounded matrices per identity pair. The cap on attempted photos bounds
    # total pair storage and keeps the benchmark reproducible across filesystems.
    matrices = [np.asarray(vectors, dtype=np.float32) for vectors in embeddings_by_id.values() if vectors]
    genuine_scores = []
    impostor_scores = []
    for index, vectors in enumerate(matrices):
        rows, cols = np.triu_indices(len(vectors), k=1)
        genuine_scores.append((vectors @ vectors.T)[rows, cols])
        for other_vectors in matrices[index + 1:]:
            impostor_scores.append((vectors @ other_vectors.T).ravel())

    gen_arr = np.concatenate(genuine_scores) if genuine_scores else np.empty(0, dtype=np.float32)
    imp_arr = np.concatenate(impostor_scores) if impostor_scores else np.empty(0, dtype=np.float32)

    print(f"[Pairs] Evaluated {len(gen_arr):,} Genuine Comparisons and {len(imp_arr):,} Impostor Comparisons.")

    metrics = compute_roc_metrics(gen_arr, imp_arr)

    if "error" in metrics:
        raise ValueError(metrics["error"])

    # Compute latency percentiles
    det_p50 = float(np.percentile(detection_latencies_ms, 50)) if detection_latencies_ms else 0.0
    det_p95 = float(np.percentile(detection_latencies_ms, 95)) if detection_latencies_ms else 0.0
    det_p99 = float(np.percentile(detection_latencies_ms, 99)) if detection_latencies_ms else 0.0

    emb_p50 = float(np.percentile(embedding_latencies_ms, 50)) if embedding_latencies_ms else 0.0
    emb_p95 = float(np.percentile(embedding_latencies_ms, 95)) if embedding_latencies_ms else 0.0
    emb_p99 = float(np.percentile(embedding_latencies_ms, 99)) if embedding_latencies_ms else 0.0

    scoreboard = {
        "benchmark_timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "provenance": {
            "is_synthetic_simulation": is_synthetic,
            "production_release_acceptable": False,
            "meets_v8_pair_count_minimum": (
                not is_synthetic and len(gen_arr) >= 1500 and len(imp_arr) >= 50000
            ),
            "photo_counts": None if is_synthetic else {
                "attempted": attempted_photos,
                "embedded": processed_photos,
                "no_face": skipped_no_face,
                "failed": failed_photos,
            },
            "notes": (
                "Synthetic metric validation simulation only. NOT acceptable as institutional recognition evidence."
                if is_synthetic else
                f"Evaluated images from {len(student_dirs)} directories. Physical provenance, consent, "
                "disjoint holdout and institutional approval require separate evidence."
            ),
        },
        "baseline_models": {
            "detector": detector.model_path.name,
            "recognizer": recognizer.model_path.name,
            "model_sha256": {
                "detector": hashlib.sha256(detector.model_path.read_bytes()).hexdigest(),
                "recognizer": hashlib.sha256(recognizer.model_path.read_bytes()).hexdigest(),
            },
            "embedding_dimension": recognizer.embedding_dim,
            "namespace": recognizer.namespace,
        },
        "accuracy_metrics": metrics,
        "latency_profile_ms": {
            "status": "UNMEASURED_SYNTHETIC_SIMULATION" if is_synthetic else "EMPIRICAL_MEASURED",
            "detection_per_photo": {"p50": det_p50 if not is_synthetic else None, "p95": det_p95 if not is_synthetic else None, "p99": det_p99 if not is_synthetic else None},
            "embedding_per_crop": {"p50": emb_p50 if not is_synthetic else None, "p95": emb_p95 if not is_synthetic else None, "p99": emb_p99 if not is_synthetic else None},
            "whole_class_sweep_estimate_40_faces_p95_ms": round(det_p95 + (emb_p95 * 40), 2) if not is_synthetic else None,
        },
        "promotion_gate_thresholds": {
            "target_far": 1e-3,
            "min_acceptable_tar": 0.950,
            "max_acceptable_sweep_latency_ms": 2500.0,
        },
    }

    repo_root = Path(__file__).resolve().parent.parent
    safe_output = output_report.resolve()
    try:
        safe_output.relative_to(repo_root)
    except ValueError:
        raise ValueError(f"Output report path '{output_report}' traverses outside the project directory.")

    safe_output.parent.mkdir(parents=True, exist_ok=True)
    with open(safe_output, "w", encoding="utf-8") as f:
        json.dump(scoreboard, f, indent=2)

    print("\n" + "=" * 70)
    print("BASELINE SCOREBOARD RESULTS")
    print("=" * 70)
    print(f"Synthetic Simulation: {is_synthetic}")
    print(f"Equal Error Rate (EER): {metrics.get('equal_error_rate_eer', 0.0):.4f} at threshold {metrics.get('eer_threshold', 0.0):.3f}")
    tar_fars = metrics.get("tar_at_operating_points", {})
    for op_name, op_vals in tar_fars.items():
        print(f"{op_name}: TAR = {op_vals['tar'] * 100:.2f}% (Decision Threshold = {op_vals['threshold']:.3f})")
    if not is_synthetic:
        print(f"Detection Latency p95: {det_p95:.2f} ms")
        print(f"Embedding Latency p95: {emb_p95:.2f} ms")
    else:
        print("Latency measurements: UNMEASURED (Synthetic simulation)")
    print(f"Scoreboard saved to: {output_report}")
    print("=" * 70)

    return scoreboard


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="K² FRS Baseline Scoreboard Benchmarker")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("research/kaggle_model_lab/data/heldout_kucet"),
        help="Path to held-out classroom dataset directory",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("reports/evidence/baseline_scoreboard.json"),
        help="Destination JSON report path",
    )
    parser.add_argument(
        "--max-photos",
        type=int,
        default=100,
        help="Maximum photos to ingest",
    )
    parser.add_argument(
        "--allow-synthetic-test-simulation",
        action="store_true",
        default=False,
        help="Explicitly permit synthetic mock generation for unit metric testing only (prohibited for release evidence)",
    )
    args = parser.parse_args()
    benchmark_pipeline(args.dataset, args.output, args.max_photos, args.allow_synthetic_test_simulation)
