"""
K² FRS — Fine-Tuned SFace (128-D) Database Embeddings Generator.
Computes 128-D L2-normalized Fine-Tuned SFace embeddings and persists active
EnrollmentProfile records with namespaces 'kucet_frs_sface_finetuned_v2' and
'kucet_frs_sface_finetuned_v3'. Shared batch pipeline: _embedding_extraction_common.
"""

import sys
from pathlib import Path
from typing import Optional, Tuple

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _embedding_extraction_common import BACKEND_DIR, utc_timestamp
from _embedding_extraction_common import run_extraction as _run_extraction

__all__ = ["MODEL_HASH", "NAMESPACES", "DIMENSION", "run_extraction"]

MODEL_HASH = "e1bf5e2fd83ac6384d562680297451823145f83025aa0e6f2fb9199184205156"
NAMESPACES = ["kucet_frs_sface_finetuned_v2", "kucet_frs_sface_finetuned_v3"]
DIMENSION = 128

_detector = None
_recognizer = None


def _extract(img_bgr: np.ndarray) -> Tuple[Optional[np.ndarray], float, Optional[float]]:
    from PIL import Image

    from app.services.enrollment_service import EnrollmentService
    from app.worker.preprocessor import Preprocessor

    pil_img = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
    dets = _detector.detect_faces(pil_img)
    if not dets:
        # Zero-fake policy: never synthesise an embedding without a real face.
        return None, 0.0, None
    primary_det = EnrollmentService._select_primary_face(dets)
    crop_pil = Preprocessor.extract_face_crop(pil_img, primary_det.box)
    emb_result = _recognizer.compute_embedding(crop_pil)
    return np.array(emb_result.vector, dtype=np.float32), float(primary_det.score), None


def _build_models() -> None:
    global _detector, _recognizer
    from app.worker.adapters.detector_adapter import DetectorAdapter
    from app.worker.adapters.recognizer_adapter import RecognizerAdapter

    model_path = BACKEND_DIR / "models" / "kucet_frs_sface_finetuned.onnx"
    if not model_path.exists():
        raise FileNotFoundError(f"Model weights missing: {model_path}")
    print("Initializing YuNet detector and Fine-Tuned SFace recognizer...")
    _detector = DetectorAdapter(strict_mode=True)
    _recognizer = RecognizerAdapter(model_path=model_path, strict_mode=True)


def run_extraction() -> None:
    _run_extraction(
        title="K² FRS — Extracting Fine-Tuned SFace (128-D) Database Embeddings for All Faces",
        build_models=_build_models,
        extract_embedding=_extract,
        namespaces=NAMESPACES,
        model_artifact_id=MODEL_HASH,
        dimension=DIMENSION,
        backup_filename="finetuned_student_embeddings.json",
        backup_payload=lambda profiles: {
            "manifest_version": "7.2.0",
            "extracted_at": utc_timestamp(),
            "model_artifact_id": MODEL_HASH,
            "embedding_namespace": "kucet_frs_sface_finetuned_v2",
            "embedding_dimension": DIMENSION,
            "total_profiles": len(profiles),
            "profiles": profiles,
        },
    )


if __name__ == "__main__":
    run_extraction()
