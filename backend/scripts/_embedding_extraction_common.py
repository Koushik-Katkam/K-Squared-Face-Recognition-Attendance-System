"""
Shared batch-embedding extraction pipeline for the backend/scripts extract_* tools.

Option 1 (ArcFace 512-D), Option 3 (SFace 128-D) and Fine-Tuned SFace (128-D)
differ only in detector/recognizer construction and per-image embedding
extraction. Everything else — paths, primary-face selection, submission loop,
profile upserts, counting, JSON backup export — lives here exactly once.
"""

import json
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
LAB_DIR = Path("D:/K2-local-model-lab")
if LAB_DIR.exists() and str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

from app.core.database import SessionLocal
from app.domain.models.student import EnrollmentProfile, EnrollmentSubmission, Student
from app.services.storage_service import CloudinaryStorageService

# extract_embedding(img_bgr) -> (embedding, confidence, detect_ms_or_None)
ExtractFn = Callable[[np.ndarray], Tuple[np.ndarray, float, Optional[float]]]


def select_primary_face(boxes: np.ndarray, scores: np.ndarray, kpss: np.ndarray, img_shape: tuple) -> int:
    """Select the primary subject face based on area, centrality, and confidence."""
    if len(boxes) == 1:
        return 0

    h, w = img_shape[:2]
    best_idx = 0
    max_rank = -1.0

    for i in range(len(boxes)):
        bw = boxes[i, 2] - boxes[i, 0]
        bh = boxes[i, 3] - boxes[i, 1]
        area = max(0.0, bw * bh)
        cx = (boxes[i, 0] + boxes[i, 2]) / (2.0 * w)
        cy = (boxes[i, 1] + boxes[i, 3]) / (2.0 * h)
        dist = np.sqrt((cx - 0.5) ** 2 + (cy - 0.5) ** 2)
        centrality = max(0.2, 1.0 - dist)
        score = max(0.1, float(scores[i]))
        rank = area * centrality * (score ** 0.5)
        if rank > max_rank:
            max_rank = rank
            best_idx = i

    return best_idx


def normalize_embedding(embedding: np.ndarray) -> Tuple[np.ndarray, float]:
    """L2-normalize unless already unit-norm (zero vectors pass through)."""
    arr = np.asarray(embedding, dtype=np.float64)
    norm = float(np.linalg.norm(arr))
    if norm > 0 and abs(norm - 1.0) > 1e-4:
        arr = arr / norm
    return arr, norm


def upsert_profile(
    db: Session,
    *,
    student: Student,
    namespace: str,
    vector_list: List[float],
    model_artifact_id: str,
    dimension: int,
) -> str:
    """Insert/update the active EnrollmentProfile for one namespace. Returns UPDATED/INSERTED."""
    existing = db.scalars(
        select(EnrollmentProfile).where(
            EnrollmentProfile.student_id == student.id,
            EnrollmentProfile.embedding_namespace == namespace,
        )
    ).first()
    if existing:
        existing.vector_data = vector_list
        existing.embedding_dimension = dimension
        existing.model_artifact_id = model_artifact_id
        existing.is_active = True
        existing.profile_version = getattr(existing, "profile_version", 1) + 1
        return "UPDATED"
    db.add(
        EnrollmentProfile(
            student_id=student.id,
            model_artifact_id=model_artifact_id,
            embedding_namespace=namespace,
            embedding_dimension=dimension,
            vector_data=vector_list,
            profile_version=1,
            is_active=True,
        )
    )
    return "INSERTED"


def run_extraction(
    *,
    title: str,
    build_models: Callable[[], None],
    extract_embedding: ExtractFn,
    namespaces: Sequence[str],
    model_artifact_id: str,
    dimension: int,
    backup_filename: str,
    backup_payload: Callable[[List[Dict]], Dict],
) -> None:
    """Run the shared submissions loop; model specifics come from the callbacks."""
    print("=" * 70)
    print(title)
    print("=" * 70)

    build_models()
    print("Models initialized successfully.")

    db: Session = SessionLocal()
    try:
        submissions = db.scalars(
            select(EnrollmentSubmission).where(EnrollmentSubmission.photo_storage_path.isnot(None))
        ).all()
        print(f"\nFound {len(submissions)} enrollment submissions with photo paths in database.")

        students_by_roll = {
            s.roll_number.strip().upper(): s
            for s in db.scalars(select(Student)).all()
        }

        success_count = 0
        skipped_count = 0
        error_count = 0
        extracted_profiles: List[Dict] = []

        for idx, sub in enumerate(submissions, 1):
            roll = sub.roll_number.strip().upper()
            student = students_by_roll.get(roll)

            if not student:
                print(f"[{idx}/{len(submissions)}] SKIP: No student record for roll '{roll}'")
                skipped_count += 1
                continue

            try:
                image_bytes = CloudinaryStorageService.load_image_bytes(sub.photo_storage_path)
                img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
                if img is None:
                    print(f"[{idx}/{len(submissions)}] ERROR: Failed to decode image for {roll}")
                    error_count += 1
                    continue

                embedding, confidence, detect_ms = extract_embedding(img)
                if embedding is None:
                    print(f"[{idx}/{len(submissions)}] FAIL: No face detected in portrait for {roll}")
                    error_count += 1
                    continue

                embedding, norm = normalize_embedding(embedding)
                vector_list = [round(float(v), 6) for v in embedding]

                action = "INSERTED"
                for ns in namespaces:
                    action = upsert_profile(
                        db,
                        student=student,
                        namespace=ns,
                        vector_list=vector_list,
                        model_artifact_id=model_artifact_id,
                        dimension=dimension,
                    )
                db.flush()

                extracted_profiles.append({
                    "student_id": str(student.id),
                    "roll_number": roll,
                    "full_name": student.full_name,
                    "vector": vector_list,
                    "norm": round(norm, 6),
                    "confidence": round(float(confidence), 4),
                })
                success_count += 1
                timing = f", {detect_ms:.1f}ms" if detect_ms is not None else ""
                print(
                    f"[{idx}/{len(submissions)}] {action} {roll} ({student.full_name}): "
                    f"{dimension}-D vector (norm={norm:.4f}, conf={confidence:.2f}{timing})"
                )

            except Exception as e:
                db.rollback()
                print(f"[{idx}/{len(submissions)}] EXCEPTION for {roll}: {e}")
                error_count += 1

        db.commit()
        print("\n" + "=" * 70)
        print("DATABASE PERSISTENCE COMPLETE:")
        print(f"  Successfully processed : {success_count}")
        print(f"  Skipped (no student)   : {skipped_count}")
        print(f"  Errors / No Face       : {error_count}")
        print(f"  Total Submissions      : {len(submissions)}")
        print("=" * 70)

        data_dir = BACKEND_DIR / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        backup_file = data_dir / backup_filename
        with open(backup_file, "w", encoding="utf-8") as f:
            json.dump(backup_payload(extracted_profiles), f, indent=2)
        print(f"Exported local vector backup to: {backup_file} ({len(extracted_profiles)} profiles)")

    finally:
        db.close()


def utc_timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
