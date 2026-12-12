"""
K² FRS — Option 1 (SCRFD-500M-KPS + ArcFace MobileFaceNet) Database Embeddings Generator.
Computes 512-D L2-normalized ArcFace embeddings with 5-keypoint affine alignment
and persists active EnrollmentProfile records with namespace 'mobilefacenet_512d_v1'.
Shared batch pipeline: _embedding_extraction_common.
"""

import sys
from pathlib import Path
from typing import Optional, Tuple

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _embedding_extraction_common import BACKEND_DIR, select_primary_face, utc_timestamp
from _embedding_extraction_common import run_extraction as _run_extraction

__all__ = ["MODEL_HASH", "NAMESPACE", "DIMENSION", "select_primary_face", "run_extraction"]

MODEL_HASH = "9cc6e4a75f0e2bf0b1aed94578f144d15175f357bdc05e815e5c4a02b319eb4f"
NAMESPACE = "mobilefacenet_512d_v1"
DIMENSION = 512

_detector = None
_recognizer = None


def _extract(img: np.ndarray) -> Tuple[Optional[np.ndarray], float, Optional[float]]:
    boxes, scores, kpss, t_det = _detector.detect(img, target_size=640, score_thresh=0.3)
    if len(boxes) == 0:
        # Retry at 1280
        boxes, scores, kpss, t_det = _detector.detect(img, target_size=1280, score_thresh=0.25)
    if len(boxes) == 0:
        return None, 0.0, t_det
    best_idx = select_primary_face(boxes, scores, kpss, img.shape)
    emb = _recognizer.align_and_extract(img, kpss[best_idx])
    return emb, float(scores[best_idx]), t_det


def _build_models() -> None:
    global _detector, _recognizer
    from benchmark import ArcFaceRecognizer, SCRFDDetector

    det_path = BACKEND_DIR / "models" / "scrfd_500m_kps.onnx"
    rec_path = BACKEND_DIR / "models" / "mobilefacenet_w600k.onnx"
    if not det_path.exists() or not rec_path.exists():
        raise FileNotFoundError(f"Model weights missing in {BACKEND_DIR / 'models'}")
    print("Initializing SCRFD-500M-KPS detector and MobileFaceNet recognizer...")
    _detector = SCRFDDetector(str(det_path), num_threads=2)
    _recognizer = ArcFaceRecognizer(str(rec_path), num_threads=2)


def run_extraction() -> None:
    _run_extraction(
        title="K² FRS — Extracting Option 1 (ArcFace 512-D) Embeddings for Database Faces",
        build_models=_build_models,
        extract_embedding=_extract,
        namespaces=[NAMESPACE],
        model_artifact_id=MODEL_HASH,
        dimension=DIMENSION,
        backup_filename="option1_student_embeddings.json",
        backup_payload=lambda profiles: {
            "model": "mobilefacenet_w600k",
            "namespace": NAMESPACE,
            "dimension": DIMENSION,
            "model_artifact_id": MODEL_HASH,
            "count": len(profiles),
            "generated_at": utc_timestamp(),
            "students": profiles,
        },
    )


if __name__ == "__main__":
    run_extraction()
