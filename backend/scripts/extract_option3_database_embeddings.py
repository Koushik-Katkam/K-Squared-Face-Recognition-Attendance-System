"""
K² FRS — Option 3 (SCRFD-2.5G-KPS + OpenCV Zoo SFace) Database Embeddings Generator.
Computes 128-D L2-normalized SFace embeddings with SCRFD 5-keypoint alignment
and persists active EnrollmentProfile records with namespace 'sface_128d_v1'.
Shared batch pipeline: _embedding_extraction_common.
"""

import sys
from pathlib import Path
from typing import Optional, Tuple

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _embedding_extraction_common import BACKEND_DIR, select_primary_face
from _embedding_extraction_common import run_extraction as _run_extraction

__all__ = ["MODEL_HASH", "DETECTOR_HASH", "NAMESPACE", "DIMENSION", "select_primary_face", "run_extraction"]

MODEL_HASH = "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"
DETECTOR_HASH = "041f73f47371333d1d17a6fee6c8ab4e6aecabefe398ff32cca4e2d5eaee0af9"
NAMESPACE = "sface_128d_v1"
DIMENSION = 128

_detector = None
_recognizer = None


def _extract(img: np.ndarray) -> Tuple[Optional[np.ndarray], float, Optional[float]]:
    boxes, scores, kpss, _ = _detector.detect(img, target_size=640, score_thresh=0.20)
    if len(boxes) == 0:
        # Retry at 1280 resolution
        boxes, scores, kpss, _ = _detector.detect(img, target_size=1280, score_thresh=0.15)
    if len(boxes) == 0:
        return None, 0.0, None
    best_idx = select_primary_face(boxes, scores, kpss, img.shape)
    embedding = _recognizer.align_and_extract(
        img, kpss[best_idx], bbox=boxes[best_idx], score=float(scores[best_idx])
    )
    return embedding, float(scores[best_idx]), None


def _build_models() -> None:
    global _detector, _recognizer
    from benchmark import SCRFDDetector, SFaceRecognizer

    det_path = BACKEND_DIR / "models" / "scrfd_2.5g_kps.onnx"
    rec_path = BACKEND_DIR / "models" / "face_recognition_sface_2021dec.onnx"
    if not det_path.exists() or not rec_path.exists():
        raise FileNotFoundError(f"Model weights missing in {BACKEND_DIR / 'models'}")
    print("Initializing SCRFD-2.5G-KPS detector and SFace recognizer...")
    _detector = SCRFDDetector(str(det_path), num_threads=2)
    _recognizer = SFaceRecognizer(str(rec_path), num_threads=2)


def run_extraction() -> None:
    _run_extraction(
        title="K² FRS — Extracting Option 3 (SCRFD-2.5G + SFace 128-D) Database Embeddings",
        build_models=_build_models,
        extract_embedding=_extract,
        namespaces=[NAMESPACE],
        model_artifact_id=MODEL_HASH,
        dimension=DIMENSION,
        backup_filename="option3_student_embeddings.json",
        backup_payload=lambda profiles: {
            "model": "SCRFD-2.5G + OpenCV SFace",
            "namespace": NAMESPACE,
            "dimension": DIMENSION,
            "model_hash": MODEL_HASH,
            "count": len(profiles),
            "profiles": profiles,
        },
    )


if __name__ == "__main__":
    run_extraction()
