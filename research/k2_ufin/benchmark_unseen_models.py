#!/usr/bin/env python3
"""Apples-to-apples unseen-identity benchmark on ICFD_Samples (Gallery vs Probe) on CPU."""

import argparse
import hashlib
import json
import time
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

VALID_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
REFERENCE_5_PTS = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
)


def _align_5pt(bgr: np.ndarray, kps: np.ndarray) -> np.ndarray:
    matrix, _ = cv2.estimateAffinePartial2D(kps, REFERENCE_5_PTS, method=cv2.LMEDS)
    if matrix is not None:
        return cv2.warpAffine(bgr, matrix, (112, 112), borderValue=0.0)
    x1, y1 = max(0, int(np.min(kps[:, 0]))), max(0, int(np.min(kps[:, 1])))
    x2, y2 = min(bgr.shape[1], int(np.max(kps[:, 0]))), min(bgr.shape[0], int(np.max(kps[:, 1])))
    if x2 > x1 and y2 > y1:
        return cv2.resize(bgr[y1:y2, x1:x2], (112, 112))
    return cv2.resize(bgr, (112, 112))


def _load_icfd_detections(icfd_root: Path, yunet_path: Path):
    detector = cv2.FaceDetectorYN.create(str(yunet_path), "", (320, 320), 0.5, 0.3, 50)
    splits = {}
    for split in ("Gallery", "Probe"):
        records = []
        split_dir = icfd_root / split
        for id_dir in sorted(p for p in split_dir.iterdir() if p.is_dir()):
            for img_path in sorted(id_dir.iterdir()):
                if not img_path.is_file() or img_path.suffix.lower() not in VALID_EXTS:
                    continue
                bgr = cv2.imread(str(img_path))
                if bgr is None:
                    continue
                h, w = bgr.shape[:2]
                detector.setInputSize((w, h))
                _, faces = detector.detect(bgr)
                if faces is not None and len(faces) > 0:
                    face = faces[int(np.argmax(faces[:, -1]))]
                    kps = face[4:14].reshape((5, 2)).astype(np.float32)
                    aligned = _align_5pt(bgr, kps)
                    records.append((id_dir.name, bgr, face, aligned))
                else:
                    side = min(h, w)
                    cx, cy = (w - side) // 2, (h - side) // 2
                    aligned = cv2.resize(bgr[cy : cy + side, cx : cx + side], (112, 112))
                    records.append((id_dir.name, bgr, None, aligned))
        splits[split] = records
    return splits


def _evaluate_pair_metrics(gallery_embs: np.ndarray, gallery_labels: np.ndarray, probe_embs: np.ndarray, probe_labels: np.ndarray) -> dict:
    sim = probe_embs @ gallery_embs.T  # [P, G]
    # Top-1 1-NN identification across gallery samples
    nn_idx = np.argmax(sim, axis=1)
    nn_top1 = float(np.mean(gallery_labels[nn_idx] == probe_labels))

    # Centroid Top-1 identification per identity template
    unique_ids = sorted(set(gallery_labels.tolist()))
    centroids = []
    for uid in unique_ids:
        c = gallery_embs[gallery_labels == uid].mean(axis=0)
        c = c / max(1e-12, float(np.linalg.norm(c)))
        centroids.append(c)
    centroid_mat = np.stack(centroids, axis=0)
    centroid_scores = probe_embs @ centroid_mat.T
    centroid_top1 = float(np.mean(np.array([unique_ids[i] for i in np.argmax(centroid_scores, axis=1)]) == probe_labels))

    # Pairwise cross-split ROC/EER sweep
    scores = sim.reshape(-1)
    same = (probe_labels[:, None] == gallery_labels[None, :]).reshape(-1)
    genuine = scores[same]
    impostor = scores[~same]

    order = np.argsort(scores, kind="mergesort")[::-1]
    sorted_scores = scores[order]
    sorted_same = same[order]
    tp_cum = np.cumsum(sorted_same, dtype=np.float64)
    fp_cum = np.cumsum(~sorted_same, dtype=np.float64)
    distinct = np.r_[np.nonzero(np.diff(sorted_scores))[0], len(sorted_scores) - 1]
    tars = tp_cum[distinct] / len(genuine)
    fars = fp_cum[distinct] / len(impostor)
    frrs = 1.0 - tars
    eer_idx = int(np.argmin(np.abs(fars - frrs)))
    eer = float((fars[eer_idx] + frrs[eer_idx]) / 2.0)
    tar_1e2 = float(tars[fars <= 1e-2].max()) if np.any(fars <= 1e-2) else 0.0
    tar_1e3 = float(tars[fars <= 1e-3].max()) if np.any(fars <= 1e-3) else 0.0

    return {
        "centroid_top1_acc": centroid_top1,
        "nearest_neighbor_top1_acc": nn_top1,
        "eer": eer,
        "tar_at_far_1e2": tar_1e2,
        "tar_at_far_1e3": tar_1e3,
        "mean_genuine_sim": float(np.mean(genuine)),
        "mean_impostor_sim": float(np.mean(impostor)),
        "separation_margin": float(np.mean(genuine) - np.mean(impostor)),
        "calibrated_threshold": float(sorted_scores[distinct[eer_idx]]),
        "pairs_evaluated": len(scores),
    }


def _run_model(name: str, model_path: Path, mode: str, splits: dict) -> dict:
    ort.disable_telemetry_events()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.log_severity_level = 3

    sface_cv = cv2.FaceRecognizerSF.create(str(model_path), "") if mode == "sface_cv2" else None
    sess = None if mode == "sface_cv2" else ort.InferenceSession(str(model_path), opts, providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name if sess else None
    out_name = sess.get_outputs()[0].name if sess else None

    latencies_ms = []
    embs_by_split = {}
    labels_by_split = {}

    for split_name, records in splits.items():
        vecs = []
        lbls = []
        for ident, bgr, face_row, aligned in records:
            t0 = time.perf_counter()
            if mode == "sface_cv2":
                crop = sface_cv.alignCrop(bgr, face_row) if face_row is not None else aligned
                feat = sface_cv.feature(crop).reshape(-1).astype(np.float32)
            else:
                rgb = cv2.cvtColor(aligned, cv2.COLOR_BGR2RGB).astype(np.float32)
                tensor = ((rgb / 127.5) - 1.0).transpose(2, 0, 1)[None, ...]
                feat = sess.run([out_name], {in_name: tensor})[0].reshape(-1).astype(np.float32)
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            norm = float(np.linalg.norm(feat))
            if norm > 0:
                feat = feat / norm
            vecs.append(feat)
            lbls.append(ident)
        embs_by_split[split_name] = np.stack(vecs, axis=0)
        labels_by_split[split_name] = np.array(lbls)

    metrics = _evaluate_pair_metrics(
        embs_by_split["Gallery"], labels_by_split["Gallery"],
        embs_by_split["Probe"], labels_by_split["Probe"],
    )
    lat_arr = np.array(latencies_ms)
    return {
        "model": name,
        "onnx_file": model_path.name,
        "size_mb": round(model_path.stat().st_size / (1024 * 1024), 2),
        "embedding_dim": int(embs_by_split["Gallery"].shape[1]),
        "sha256_prefix": hashlib.sha256(model_path.read_bytes()).hexdigest()[:16],
        "cpu_latency_ms_p50": round(float(np.percentile(lat_arr, 50)), 2),
        "cpu_latency_ms_p95": round(float(np.percentile(lat_arr, 95)), 2),
        **metrics,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--icfd", type=Path, default=Path("kaggle/__pycache__/data/icfd_samples/ICFD_Samples"))
    parser.add_argument("--yunet", type=Path, default=Path("backend/models/face_detection_yunet_2023mar.onnx"))
    parser.add_argument("--k2-ufin", type=Path, default=Path("research/k2_ufin/runs/vggface2_480id/k2_ufin_stage_b_128d.onnx"))
    args = parser.parse_args()

    splits = _load_icfd_detections(args.icfd, args.yunet)
    print(f"ICFD_Samples loaded: Gallery={len(splits['Gallery'])} | Probe={len(splits['Probe'])}")

    candidates = [
        ("MobileFaceNet (w600k)", Path("backend/models/mobilefacenet_w600k.onnx"), "arcface_rgb"),
        ("SFace (OpenCV Zoo)", Path("backend/models/face_recognition_sface_2021dec.onnx"), "sface_cv2"),
        ("KUCET Finetuned SFace", Path("backend/models/kucet_frs_sface_finetuned.onnx"), "arcface_rgb"),
        ("K2-UFIN Scratch (VGGFace2-480)", args.k2_ufin, "arcface_rgb"),
    ]
    results = []
    for name, path, mode in candidates:
        if path.is_file():
            results.append(_run_model(name, path, mode, splits))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
