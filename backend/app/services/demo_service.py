"""
K² FRS — Universal Demo Testing & Ground-Truth Analysis Service.
Executes real YuNet detection, 5-landmark alignment, and SFace 128-D embedding matching
against registered students in the database with optional department filtering and
resolution-adaptive open-set thresholding.
"""

import base64
import io
import logging
import math
import os
import time

logger = logging.getLogger(__name__)
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models.student import Student, EnrollmentProfile, EnrollmentSubmission
from app.domain.models.academic import Cohort, Department
from app.domain.enums import EnrollmentSubmissionStatus
from app.services.storage_service import CloudinaryStorageService
from app.core.telemetry import flush_langfuse, trace_attributes, trace_observation
from app.worker.adapters.detector_adapter import DetectorAdapter
from app.worker.adapters.recognizer_adapter import RecognizerAdapter
from app.worker.adapters.arcface_adapter import SCRFD500MDetector, ArcFaceMobileNetRecognizer
from app.worker.preprocessor import Preprocessor
from app.schemas.demo import (
    DemoFaceBox,
    DemoStudentResult,
    DemoEnrolledStudentSummary,
    DemoAnalysisResponse,
    DemoModelOption,
    DemoModelsResponse,
    DemoSelectModelRequest,
)

MODEL_REGISTRY: Dict[str, Dict[str, Any]] = {
    "option_1": {
        "id": "option_1",
        "name": "ArcFace MobileNet (512-D High Speed)",
        "short_name": "ArcFace (512-D)",
        "dimension": 512,
        "detector": "SCRFD-500M-KPS",
        "recognizer": "MobileFaceNet ArcFace",
        "default_threshold": 0.450,
        "default_margin_threshold": 0.080,
        "namespace": "mobilefacenet_512d_v1",
        "badge": "512-D High Speed",
        "description": "512-D normalized ArcFace embeddings with SCRFD 5-keypoint affine alignment.",
    },
    "option_3": {
        "id": "option_3",
        "name": "OpenCV Zoo SFace (128-D Standard)",
        "short_name": "SFace (128-D)",
        "dimension": 128,
        "detector": "SCRFD-2.5G-KPS",
        "recognizer": "OpenCV Zoo SFace",
        "default_threshold": 0.363,
        "default_margin_threshold": 0.045,
        "namespace": "sface_128d_v1",
        "badge": "128-D OpenCV Zoo",
        "description": "128-D official OpenCV Zoo SFace embeddings with SCRFD-2.5G face detection.",
    },
    "finetuned_v2": {
        "id": "finetuned_v2",
        "name": "KUCET Calibrated SFace (128-D Indian-Face Tuned)",
        "short_name": "Calibrated SFace (128-D)",
        "dimension": 128,
        "detector": "YuNet ONNX",
        "recognizer": "KUCET SFace Fine-Tuned (42.88 MB)",
        "default_threshold": 0.950,
        "default_margin_threshold": 0.05,
        "namespace": "kucet_frs_sface_finetuned_v2",
        "badge": "128-D Research Checkpoint",
        "description": "Experimental multi-dataset SFace model (synthetic pre-training checkpoint; genuine teacher distillation pipeline active per NN-01).",
    },
    "ml_kit_v1": {
        "id": "ml_kit_v1",
        "name": "Google ML Kit Parity (SCRFD Backend + MobileFaceNet 512-D)",
        "short_name": "ML Kit Parity (512-D)",
        "dimension": 512,
        "detector": "SCRFD-500M-KPS (Backend parity; mobile runs native Google ML Kit)",
        "recognizer": "MobileFaceNet 512-D Embeddings",
        "default_threshold": 0.450,
        "default_margin_threshold": 0.080,
        "namespace": "mobilefacenet_512d_v1",
        "badge": "512-D Mobile Parity",
        "description": "Backend evaluation parity for the Android Google ML Kit + MobileFaceNet 512-D pipeline (runs SCRFD-500M detection server-side).",
    },
}


class DemoService:
    _ACTIVE_MODEL_ID: str = os.getenv("FRS_ACTIVE_MODEL", "finetuned_v2")
    _REF_PHOTO_THUMB_CACHE: Dict[str, str] = {}
    _REF_DETECTOR: Optional[DetectorAdapter] = None

    @classmethod
    def _get_ref_detector(cls) -> Optional[DetectorAdapter]:
        if cls._REF_DETECTOR is None:
            try:
                cls._REF_DETECTOR = DetectorAdapter(strict_mode=False)
            except Exception:
                cls._REF_DETECTOR = None
        return cls._REF_DETECTOR

    @classmethod
    def get_active_model_id(cls) -> str:
        return cls._ACTIVE_MODEL_ID

    @classmethod
    def set_active_model(cls, model_id: str) -> DemoModelsResponse:
        clean_id = model_id.strip().lower()
        aliases = {
            "option1": "option_1",
            "1": "option_1",
            "option_a": "option_1",
            "optiona": "option_1",
            "arcface": "option_1",
            "option3": "option_3",
            "3": "option_3",
            "option_c": "option_3",
            "optionc": "option_3",
            "sface": "option_3",
            "finetuned": "finetuned_v2",
            "finetuned_v1": "finetuned_v2",
            "finetuned_v3": "finetuned_v2",
            "calibrated": "finetuned_v2",
            "v3": "finetuned_v2",
            "previous": "finetuned_v2",
            "ml_kit": "ml_kit_v1",
            "mlkit": "ml_kit_v1",
            "google_ml_kit": "ml_kit_v1",
            "google": "ml_kit_v1",
            "ml_kit_v1": "ml_kit_v1",
            "option_4": "ml_kit_v1",
            "option4": "ml_kit_v1",
            "4": "ml_kit_v1",
        }
        clean_id = aliases.get(clean_id, clean_id)
        if clean_id not in MODEL_REGISTRY:
            raise ValueError(f"Unknown model option '{model_id}'. Available: {list(MODEL_REGISTRY.keys())}")
        cls._ACTIVE_MODEL_ID = clean_id
        return cls.get_models_info()

    @classmethod
    def get_models_info(cls) -> DemoModelsResponse:
        options = [
            DemoModelOption(**m) for m in MODEL_REGISTRY.values()
        ]
        return DemoModelsResponse(
            active_model_id=cls._ACTIVE_MODEL_ID,
            models=options,
        )

    @classmethod
    def resolve_model_info(cls, model_id: Optional[str] = None) -> Dict[str, Any]:
        if model_id:
            clean_id = model_id.strip().lower()
            aliases = {
                "option1": "option_1",
                "1": "option_1",
                "option_a": "option_1",
                "optiona": "option_1",
                "arcface": "option_1",
                "option3": "option_3",
                "3": "option_3",
                "option_c": "option_3",
                "optionc": "option_3",
                "sface": "option_3",
                "finetuned": "finetuned_v2",
                "finetuned_v1": "finetuned_v2",
                "finetuned_v3": "finetuned_v2",
                "calibrated": "finetuned_v2",
                "v3": "finetuned_v2",
                "previous": "finetuned_v2",
                "ml_kit": "ml_kit_v1",
                "mlkit": "ml_kit_v1",
                "google_ml_kit": "ml_kit_v1",
                "google": "ml_kit_v1",
                "ml_kit_v1": "ml_kit_v1",
                "option_4": "ml_kit_v1",
                "option4": "ml_kit_v1",
                "4": "ml_kit_v1",
            }
            clean_id = aliases.get(clean_id, clean_id)
            if clean_id in MODEL_REGISTRY:
                return MODEL_REGISTRY[clean_id]
        return MODEL_REGISTRY.get(cls._ACTIVE_MODEL_ID, MODEL_REGISTRY["option_1"])

    @staticmethod
    def _pil_to_base64_jpeg(pil_img: Image.Image, quality: int = 90) -> str:
        """Encodes PIL Image into a base64 JPEG data URI."""
        buf = io.BytesIO()
        pil_img.save(buf, format="JPEG", quality=quality)
        b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
        return f"data:image/jpeg;base64,{b64}"

    @staticmethod
    def _create_fallback_avatar(name: str, roll_number: str) -> str:
        """Generates a clean institutional avatar image with initials when disk photo is missing."""
        img = Image.new("RGB", (128, 128), color=(30, 41, 59))  # Slate dark
        draw = ImageDraw.Draw(img)
        initials = "".join([part[0] for part in name.split() if part][:2]).upper() or roll_number[:2]
        draw.ellipse([8, 8, 120, 120], fill=(51, 65, 85), outline=(99, 102, 241), width=2)
        draw.text((44, 48), initials, fill=(248, 250, 252))
        return DemoService._pil_to_base64_jpeg(img)

    @classmethod
    def _crop_and_center_face(cls, pil_img: Image.Image) -> Image.Image:
        """
        Extracts a centered, passport-quality face portrait from student registration photos.
        Uses real YuNet detector with 40% margin when available, with a top-focused
        portrait fallback that ensures the face and hair are centered rather than the neck/chest.
        """
        w, h = pil_img.size
        detector = cls._get_ref_detector()
        if detector is not None:
            try:
                detections = detector.detect_faces(pil_img)
                if detections:
                    best_det = max(
                        detections,
                        key=lambda d: (d.box[2] - d.box[0]) * (d.box[3] - d.box[1])
                    )
                    fx1 = int(best_det.box[0] * w)
                    fy1 = int(best_det.box[1] * h)
                    fx2 = int(best_det.box[2] * w)
                    fy2 = int(best_det.box[3] * h)

                    fw = max(1, fx2 - fx1)
                    fh = max(1, fy2 - fy1)
                    cx = (fx1 + fx2) // 2
                    cy = (fy1 + fy2) // 2

                    side = int(max(fw, fh) * 1.85)
                    crop_cx = cx
                    crop_cy = int(cy - fh * 0.10)

                    x1 = max(0, crop_cx - side // 2)
                    y1 = max(0, crop_cy - side // 2)
                    x2 = min(w, x1 + side)
                    y2 = min(h, y1 + side)

                    if (x2 - x1) < side and x1 > 0:
                        x1 = max(0, x2 - side)
                    if (y2 - y1) < side and y1 > 0:
                        y1 = max(0, y2 - side)

                    if x2 > x1 and y2 > y1:
                        crop = pil_img.crop((x1, y1, x2, y2))
                        return crop.resize((160, 160), Image.Resampling.BILINEAR)
            except Exception as e:
                logger.debug("Face detector on reference photo failed, using fallback: %s", e)

        # Smart fallback for portrait orientation:
        # In institutional registration photos (h > w), the face is located in the upper 4% - 60%
        if h > w:
            crop_size = min(w, int(h * 0.72))
            x1 = (w - crop_size) // 2
            y1 = max(0, int(h * 0.04))
            x2 = x1 + crop_size
            y2 = min(h, y1 + crop_size)
            crop = pil_img.crop((x1, y1, x2, y2))
            return crop.resize((160, 160), Image.Resampling.BILINEAR)
        else:
            crop_size = min(w, h)
            x1 = (w - crop_size) // 2
            y1 = 0
            crop = pil_img.crop((x1, y1, x1 + crop_size, y1 + crop_size))
            return crop.resize((160, 160), Image.Resampling.BILINEAR)

    @classmethod
    def _load_reference_photo_base64(cls, photo_path: Optional[str], full_name: str, roll_number: str) -> str:
        """Loads, face-centers and crops the student reference portrait into base64 thumbnail."""
        if photo_path:
            if photo_path in cls._REF_PHOTO_THUMB_CACHE:
                return cls._REF_PHOTO_THUMB_CACHE[photo_path]
            try:
                raw_bytes = CloudinaryStorageService.load_image_bytes(photo_path)
                ref_img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
                ref_img = ImageOps.exif_transpose(ref_img)
                centered_crop = cls._crop_and_center_face(ref_img)
                result_b64 = cls._pil_to_base64_jpeg(centered_crop, quality=88)
                cls._REF_PHOTO_THUMB_CACHE[photo_path] = result_b64
                return result_b64
            except (OSError, ValueError, RuntimeError) as exc:
                logger.warning("Reference portrait load failed for roll=%s: %s", roll_number, exc)
        return cls._create_fallback_avatar(full_name, roll_number)

    @staticmethod
    def _mask_name(full_name: Optional[str]) -> str:
        """Sanitizes student full name into privacy-preserving masked format for unauthenticated callers."""
        if not full_name:
            return "Enrolled Student"
        parts = full_name.strip().split()
        if len(parts) == 1:
            return parts[0][:2] + "***" if len(parts[0]) > 2 else "Student"
        return f"{parts[0]} {parts[1][:1]}***"

    @staticmethod
    def _derive_academic_year(admission_year: Optional[int], roll_number: str) -> int:
        """Derives academic year 1-4 based on admission year or roll number prefix (2026-2027 academic session)."""
        current_year = 2026
        if admission_year:
            calc = current_year - admission_year + 1
            return max(1, min(4, calc))
        if roll_number and len(roll_number) >= 2 and roll_number[:2].isdigit():
            prefix = int(roll_number[:2])
            if 20 <= prefix <= 30:
                calc = current_year - (2000 + prefix) + 1
                return max(1, min(4, calc))
        return 1

    @staticmethod
    def list_enrolled_demo_students(
        db: Session,
        department_code: Optional[str] = None,
        academic_year: Optional[int] = None,
        cohort_mode: Optional[str] = None,
        is_authorized: bool = True,
        model_id: Optional[str] = None,
    ) -> List[DemoEnrolledStudentSummary]:
        """
        Lists real enrolled students with active face profiles from PostgreSQL.
        Guarantees zero fake or synthetic mock identities (SEC-02 / Zero-Fake Policy).
        Supports department, academic year (1-4), and cohort mode filtering ('standard', 'mixed', 'all').
        """
        stmt = (
            select(Student, EnrollmentSubmission.photo_storage_path, Department.code, Cohort.name, Cohort.admission_year)
            .join(EnrollmentProfile, Student.id == EnrollmentProfile.student_id)
            .outerjoin(Cohort, Student.cohort_id == Cohort.id)
            .outerjoin(Department, Cohort.department_id == Department.id)
            .outerjoin(
                EnrollmentSubmission,
                (Student.roll_number == EnrollmentSubmission.roll_number)
                & (EnrollmentSubmission.status == EnrollmentSubmissionStatus.APPROVED),
            )
            .where(Student.is_active == True)
        )
        if model_id:
            model_info = DemoService.resolve_model_info(model_id)
            stmt = stmt.where(EnrollmentProfile.embedding_namespace == model_info["namespace"])
        else:
            stmt = stmt.where(EnrollmentProfile.is_active == True)

        clean_mode = (cohort_mode or "all").strip().lower()
        clean_dept = department_code.strip().upper() if (department_code and department_code.strip().upper() not in ("ALL", "")) else None

        if clean_mode != "mixed" and clean_dept:
            stmt = stmt.where(Department.code == clean_dept)

        stmt = stmt.order_by(Student.roll_number)
        rows = db.execute(stmt).all()
        seen_ids = set()
        results: List[DemoEnrolledStudentSummary] = []
        for student, photo_path, dept_code, cohort_name, adm_year in rows:
            if student.id in seen_ids:
                continue
            seen_ids.add(student.id)

            derived_year = DemoService._derive_academic_year(adm_year, student.roll_number)
            if academic_year is not None and academic_year in (1, 2, 3, 4) and derived_year != academic_year:
                continue

            display_roll = student.roll_number if is_authorized else (student.roll_number[:4] + "***" if len(student.roll_number) > 4 else student.roll_number[:2] + "***")
            display_name = student.full_name if is_authorized else DemoService._mask_name(student.full_name)
            display_id = student.id if is_authorized else f"anon_{student.id[:8]}"
            display_photo = (
                photo_path
                if (is_authorized and photo_path and (photo_path.startswith("http://") or photo_path.startswith("https://") or os.path.exists(photo_path)))
                else None
            )
            results.append(
                DemoEnrolledStudentSummary(
                    student_id=display_id,
                    roll_number=display_roll,
                    full_name=display_name,
                    is_active=student.is_active,
                    has_reference_photo=bool(photo_path and (photo_path.startswith("http") or os.path.exists(photo_path))),
                    photo_url=display_photo,
                    department_code=dept_code,
                    academic_year=derived_year,
                    cohort_name=cohort_name,
                    cohort_mode=clean_mode,
                )
            )
        return results

    get_demo_enrolled_students = list_enrolled_demo_students

    @staticmethod
    def _run_demo_detection_and_matching(
        *,
        image: Image.Image,
        cv_img: np.ndarray,
        w: int,
        h: int,
        target_model_id: str,
        model_info: Dict[str, Any],
        recognizer: RecognizerAdapter,
        enrolled_gallery: Dict[str, List[float]],
        match_threshold: float,
        eff_margin: float,
        blur_threshold: float,
    ) -> List[Dict[str, Any]]:
        """Executes model-specific face detection, quality gating, and 1:N roster lookup with timed observations."""
        class SimpleDet:
            def __init__(self, box: Tuple[float, float, float, float], score: float):
                self.box = box
                self.score = score

        stage_items: List[Dict[str, Any]] = []

        # Stage 1: Real Face Detection
        with trace_observation(
            "detect-demo-faces",
            as_type="span",
            input={"image_width": w, "image_height": h},
            metadata={"detector_pipeline": model_info.get("name", target_model_id)},
        ) as det_obs:
            if target_model_id in ("option_1", "ml_kit_v1"):
                scrfd_detector = SCRFD500MDetector()
                score_thresh_base = 0.25 if target_model_id == "ml_kit_v1" else 0.30
                raw_boxes, raw_scores, raw_kpss, _ = scrfd_detector.detect(cv_img, target_size=640, score_thresh=score_thresh_base)
                if len(raw_boxes) == 0:
                    score_thresh_fallback = 0.20 if target_model_id == "ml_kit_v1" else 0.25
                    raw_boxes, raw_scores, raw_kpss, _ = scrfd_detector.detect(cv_img, target_size=1280, score_thresh=score_thresh_fallback)
                for idx in range(len(raw_boxes)):
                    bx = raw_boxes[idx]
                    norm_box = (
                        float(max(0.0, bx[0] / w)),
                        float(max(0.0, bx[1] / h)),
                        float(min(1.0, bx[2] / w)),
                        float(min(1.0, bx[3] / h)),
                    )
                    face_w_px = max(1, int(bx[2] - bx[0]))
                    face_h_px = max(1, int(bx[3] - bx[1]))
                    eff_thresh = max(match_threshold, 0.400) if face_w_px < 30 else max(match_threshold, 0.380)
                    stage_items.append({
                        "idx": idx + 1,
                        "det": SimpleDet(box=norm_box, score=float(raw_scores[idx])),
                        "kps": raw_kpss[idx],
                        "face_w_px": face_w_px,
                        "face_h_px": face_h_px,
                        "eff_threshold": eff_thresh,
                    })
            else:
                detector = DetectorAdapter(strict_mode=True)
                detections = detector.detect_faces(image)
                for idx, det in enumerate(detections, start=1):
                    face_w_px = max(1, int((det.box[2] - det.box[0]) * w))
                    face_h_px = max(1, int((det.box[3] - det.box[1]) * h))
                    eff_thresh = max(match_threshold, 0.370) if face_w_px < 25 else match_threshold
                    stage_items.append({
                        "idx": idx,
                        "det": det,
                        "kps": None,
                        "face_w_px": face_w_px,
                        "face_h_px": face_h_px,
                        "eff_threshold": eff_thresh,
                    })
            det_obs.update(output={"faces_detected": len(stage_items)})

        # Stage 2: Quality Guardrail Evaluation
        rejected_reasons: Dict[str, int] = {}
        if target_model_id == "finetuned_v2":
            ft_candidates = [
                Path(__file__).resolve().parent.parent.parent / "models" / "kucet_frs_sface_finetuned.onnx",
                Path("backend/models/kucet_frs_sface_finetuned.onnx").resolve(),
                Path("models/kucet_frs_sface_finetuned.onnx").resolve(),
            ]
            finetuned_path = next((p for p in ft_candidates if p.exists()), ft_candidates[0])
            active_recognizer = RecognizerAdapter(model_path=finetuned_path, strict_mode=False)
        else:
            active_recognizer = recognizer

        arcface_recognizer = ArcFaceMobileNetRecognizer() if target_model_id in ("option_1", "ml_kit_v1") else None

        with trace_observation(
            "evaluate-demo-face-quality",
            as_type="guardrail",
            input={"faces_detected": len(stage_items), "blur_threshold": blur_threshold},
        ) as q_obs:
            usable_items: List[Dict[str, Any]] = []
            for item in stage_items:
                crop = Preprocessor.extract_face_crop(image, item["det"].box, margin=0.18)
                item["crop"] = crop
                item["crop_base64"] = DemoService._pil_to_base64_jpeg(crop, quality=85)
                quality = active_recognizer.assess_quality(crop, min_variance=blur_threshold, min_size=16)
                item["quality"] = quality
                item["is_quality_usable"] = bool(quality.is_usable)
                item["candidate"] = None
                if not quality.is_usable:
                    r = quality.reason_code
                    rejected_reasons[r] = rejected_reasons.get(r, 0) + 1
                else:
                    usable_items.append(item)
            q_obs.update(
                output={
                    "usable_faces": len(usable_items),
                    "rejected_faces": len(stage_items) - len(usable_items),
                    "rejection_reasons": rejected_reasons,
                }
            )

        # Stage 3: Biometric Embedding Extraction
        if usable_items:
            with trace_observation(
                "extract-demo-face-embeddings",
                as_type="embedding",
                model=model_info["namespace"],
                model_parameters={"embedding_dim": model_info["dimension"]},
                usage_details={"faces": len(usable_items)},
                input={"usable_faces": len(usable_items)},
            ) as emb_obs:
                for item in usable_items:
                    if target_model_id in ("option_1", "ml_kit_v1") and arcface_recognizer is not None:
                        item["emb_vec"] = arcface_recognizer.align_and_extract(cv_img, item["kps"]).tolist()
                    else:
                        det = item["det"]
                        if getattr(det, "raw_face", None) is not None:
                            item["emb_vec"] = active_recognizer.align_and_compute_embedding(cv_img, det.raw_face).vector
                        else:
                            item["emb_vec"] = active_recognizer.compute_embedding(item["crop"]).vector
                emb_obs.update(output={"extracted_count": len(usable_items)})

            # Stage 4: Enrolled Roster Retrieval
            with trace_observation(
                "search-demo-enrolled-roster",
                as_type="retriever",
                input={
                    "query_count": len(usable_items),
                    "gallery_size": len(enrolled_gallery),
                    "match_threshold": match_threshold,
                    "margin_threshold": eff_margin,
                },
            ) as ret_obs:
                matched_sims: List[float] = []
                for item in usable_items:
                    candidate = active_recognizer.search_exact_roster(
                        query_vector=item["emb_vec"],
                        enrolled_profiles=enrolled_gallery,
                        match_threshold=item["eff_threshold"],
                        margin_threshold=eff_margin,
                    )
                    item["candidate"] = candidate
                    if candidate.is_matched:
                        matched_sims.append(float(candidate.similarity_score))
                ret_obs.update(
                    output={
                        "pre_exclusivity_matches": len(matched_sims),
                        "mean_matched_similarity": round(sum(matched_sims) / len(matched_sims), 4) if matched_sims else 0.0,
                    }
                )

        return stage_items

    @staticmethod
    def analyze_demo_photo(
        db: Session,
        image_bytes: bytes,
        match_threshold: float = 0.363,
        margin_threshold: float = 0.10,
        blur_threshold: float = 25.0,
        department_code: Optional[str] = None,
        academic_year: Optional[int] = None,
        cohort_mode: Optional[str] = None,
        is_authorized: bool = True,
        model_id: Optional[str] = None,
    ) -> DemoAnalysisResponse:
        """
        Processes a group or individual classroom photograph for ground-truth inspection:
        1. Decodes and transposes EXIF orientation so pixel coordinates match visual upright display.
        2. Detects all faces using model-specific detector (SCRFD-500M / YuNet).
        3. Assesses per-face image quality (Laplacian variance and size).
        4. Calculates face pixel resolution and applies resolution-adaptive cosine thresholding.
        5. Extracts 512-D ArcFace or 128-D SFace embeddings with 5-landmark alignment.
        6. Matches against enrolled student profiles in PostgreSQL (optionally filtered by department, year, or cohort mode).
        7. Enforces two-pass mutual exclusivity to eliminate duplicate face collisions.
        8. Computes attendance breakdown: Granted, Not Granted (Absent), and Unidentified Strangers.
        """
        if model_id:
            model_info = DemoService.resolve_model_info(model_id)
            target_namespace = model_info["namespace"]
            target_dim = model_info["dimension"]
            target_model_id = model_info["id"]
        else:
            model_info = None
            target_namespace = None
            target_dim = None
            target_model_id = None

        calibrated_margin = model_info.get("default_margin_threshold", 0.10) if model_info else 0.10
        is_default_margin = margin_threshold is None or math.isclose(margin_threshold, 0.10, rel_tol=1e-5)
        eff_margin = calibrated_margin if is_default_margin else margin_threshold

        # 1. Decode image and apply EXIF rotation
        try:
            pil_raw = Image.open(io.BytesIO(image_bytes))
            pil_raw.verify()
            image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
            # Crucial: normalize EXIF rotation so bounding boxes align exactly with upright displays
            image = ImageOps.exif_transpose(image)
        except Exception as exc:
            raise ValueError(f"Uploaded file is not a valid decoded image: {exc}") from exc

        w, h = image.size
        if w < 64 or h < 64:
            raise ValueError(f"Image resolution too low ({w}x{h} px).")

        # 2. Fetch enrolled gallery vectors and metadata
        clean_mode = (cohort_mode or "all").strip().lower()
        normalized_dept = department_code.strip().upper() if (department_code and department_code.strip().upper() not in ("ALL", "")) else None
        stmt = (
            select(Student, EnrollmentProfile, EnrollmentSubmission.photo_storage_path, Department.code, Cohort.name, Cohort.admission_year)
            .join(EnrollmentProfile, Student.id == EnrollmentProfile.student_id)
            .outerjoin(Cohort, Student.cohort_id == Cohort.id)
            .outerjoin(Department, Cohort.department_id == Department.id)
            .outerjoin(
                EnrollmentSubmission,
                (Student.roll_number == EnrollmentSubmission.roll_number)
                & (EnrollmentSubmission.status == EnrollmentSubmissionStatus.APPROVED),
            )
            .where(Student.is_active == True)
        )
        if target_namespace:
            stmt = stmt.where(EnrollmentProfile.embedding_namespace == target_namespace)
        else:
            stmt = stmt.where(EnrollmentProfile.is_active == True)

        if clean_mode != "mixed" and normalized_dept:
            stmt = stmt.where(Department.code == normalized_dept)

        enrolled_rows = db.execute(stmt).all()

        if target_dim is None:
            target_dim = 128
            for _, profile, _, _, _, _ in enrolled_rows:
                if profile.vector_data:
                    target_dim = len(profile.vector_data)
                    break
            if target_dim == 512:
                model_info = MODEL_REGISTRY["option_1"]
                target_model_id = "option_1"
            else:
                model_info = MODEL_REGISTRY["option_3"]
                target_model_id = "option_3"

        enrolled_gallery: Dict[str, List[float]] = {}
        student_metadata: Dict[str, Dict[str, Any]] = {}

        for student, profile, photo_path, dept_code, cohort_name, adm_year in enrolled_rows:
            derived_yr = DemoService._derive_academic_year(adm_year, student.roll_number)
            if academic_year is not None and academic_year in (1, 2, 3, 4) and derived_yr != academic_year:
                continue

            if profile.vector_data and len(profile.vector_data) == target_dim:
                enrolled_gallery[student.id] = profile.vector_data
                student_metadata[student.id] = {
                    "roll_number": student.roll_number,
                    "full_name": student.full_name,
                    "photo_path": photo_path,
                    "department_code": dept_code,
                    "academic_year": derived_yr,
                    "cohort_name": cohort_name,
                }

        # 3. Detect and extract faces
        recognizer = RecognizerAdapter(strict_mode=False)
        cv_img = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)

        with trace_observation(
            "analyze-demo-photo",
            as_type="span",
            input={
                "model_id": target_model_id,
                "department_filter": normalized_dept or "ALL",
                "image_width": w,
                "image_height": h,
                "gallery_size": len(enrolled_gallery),
                "match_threshold": match_threshold,
                "margin_threshold": eff_margin,
                "blur_threshold": blur_threshold,
            },
            metadata={
                "model_namespace": model_info["namespace"],
                "embedding_dimension": target_dim,
            },
        ) as demo_root_obs:
            with trace_attributes(
                tags=[
                    "demo-visualizer",
                    f"model:{target_model_id}",
                    f"dept:{normalized_dept or 'ALL'}",
                ]
            ):
                t_det_start = time.perf_counter()
                extracted_faces = DemoService._run_demo_detection_and_matching(
                    image=image,
                    cv_img=cv_img,
                    w=w,
                    h=h,
                    target_model_id=target_model_id,
                    model_info=model_info,
                    recognizer=recognizer,
                    enrolled_gallery=enrolled_gallery,
                    match_threshold=match_threshold,
                    eff_margin=eff_margin,
                    blur_threshold=blur_threshold,
                )
                total_det_rec_ms = round((time.perf_counter() - t_det_start) * 1000.0, 2)
                usable_faces_list = [f for f in extracted_faces if f["is_quality_usable"]]

                # Pass 2: Mutual Exclusivity - A single physical student identity can only be assigned to AT MOST ONE face.
                claimed_students: Dict[str, List[int]] = {}
                for f_idx, item in enumerate(extracted_faces):
                    if item["is_quality_usable"] and item["candidate"] and item["candidate"].is_matched:
                        claimed_students.setdefault(item["candidate"].student_id, []).append(f_idx)

                winning_faces: set = set()
                duplicate_conflicts: Dict[int, Tuple[str, float, float]] = {}

                for s_id, face_indices in claimed_students.items():
                    face_indices.sort(key=lambda i: extracted_faces[i]["candidate"].similarity_score, reverse=True)
                    winner_idx = face_indices[0]
                    winning_faces.add(winner_idx)
                    winner_score = extracted_faces[winner_idx]["candidate"].similarity_score

                    for duplicate_idx in face_indices[1:]:
                        dup_score = extracted_faces[duplicate_idx]["candidate"].similarity_score
                        duplicate_conflicts[duplicate_idx] = (s_id, dup_score, winner_score)

                with trace_observation(
                    "reconcile-demo-exclusivity",
                    as_type="evaluator",
                    input={"usable_faces": len(usable_faces_list), "claimed_identities": len(claimed_students)},
                ) as eval_obs:
                    eval_obs.update(
                        output={
                            "winning_faces": len(winning_faces),
                            "duplicate_conflicts": len(duplicate_conflicts),
                        }
                    )

                demo_root_obs.update(
                    output={
                        "total_detected_faces": len(extracted_faces),
                        "present_count": len(winning_faces),
                        "absent_count": max(0, len(student_metadata) - len(winning_faces)),
                        "unknown_count": len(extracted_faces) - len(winning_faces),
                        "pipeline_latency_ms": total_det_rec_ms,
                    }
                )
        flush_langfuse()

        # Pass 3: Build face boxes with duplicate conflicts and adaptive thresholds clearly documented
        detected_boxes: List[DemoFaceBox] = []
        matched_student_ids: Dict[str, Tuple[float, str]] = {}
        unidentified_boxes: List[DemoFaceBox] = []

        for f_idx, item in enumerate(extracted_faces):
            idx = item["idx"]
            det = item["det"]
            quality = item["quality"]
            crop_base64 = item["crop_base64"]
            eff_thresh = item["eff_threshold"]
            face_w = item["face_w_px"]
            face_h = item["face_h_px"]

            if not item["is_quality_usable"]:
                face_box = DemoFaceBox(
                    face_index=idx,
                    box=det.box,
                    detection_score=det.score,
                    quality_score=quality.score,
                    quality_reason=quality.reason_code,
                    face_crop_base64=crop_base64,
                    status="QUALITY_REJECTED",
                    attendance_granted=False,
                    similarity_score=0.0,
                    margin=0.0,
                    color_hex="#6B7280",  # Slate gray
                    badge_label=f"Low Quality ({quality.reason_code})",
                    face_width_px=face_w,
                    face_height_px=face_h,
                    effective_threshold=eff_thresh,
                )
                detected_boxes.append(face_box)
                unidentified_boxes.append(face_box)
                continue

            candidate = item["candidate"]

            if f_idx in winning_faces and candidate.student_id in student_metadata:
                s_meta = student_metadata[candidate.student_id]
                if is_authorized:
                    ref_b64 = DemoService._load_reference_photo_base64(
                        s_meta["photo_path"], s_meta["full_name"], s_meta["roll_number"]
                    )
                    display_roll = s_meta["roll_number"]
                    display_name = s_meta["full_name"]
                    display_id = candidate.student_id
                else:
                    ref_b64 = None
                    raw_roll = s_meta["roll_number"] or ""
                    display_roll = f"***{raw_roll[-4:]}" if len(raw_roll) >= 4 else "***"
                    display_name = "Enrolled Student (Masked)"
                    display_id = f"ANON-{str(candidate.student_id)[:4]}"
                face_box = DemoFaceBox(
                    face_index=idx,
                    box=det.box,
                    detection_score=det.score,
                    quality_score=quality.score,
                    quality_reason=quality.reason_code,
                    face_crop_base64=crop_base64,
                    status="MATCHED",
                    attendance_granted=True,
                    student_id=display_id,
                    roll_number=display_roll,
                    full_name=display_name,
                    similarity_score=candidate.similarity_score,
                    margin=candidate.margin_to_second,
                    reference_photo_base64=ref_b64,
                    color_hex="#10B981",  # Emerald green
                    badge_label=f"{display_name} ({display_roll})",
                    face_width_px=face_w,
                    face_height_px=face_h,
                    effective_threshold=eff_thresh,
                )
                detected_boxes.append(face_box)
                matched_student_ids[candidate.student_id] = (candidate.similarity_score, crop_base64)

            elif f_idx in duplicate_conflicts:
                s_id, dup_sim, best_sim = duplicate_conflicts[f_idx]
                s_meta = student_metadata.get(s_id, {})
                if is_authorized:
                    display_roll = s_meta.get("roll_number") or ""
                    display_name = s_meta.get("full_name") or "Student"
                    display_id = s_id
                else:
                    raw_roll = s_meta.get("roll_number") or ""
                    display_roll = f"***{raw_roll[-4:]}" if len(raw_roll) >= 4 else "***"
                    display_name = "Enrolled Student (Masked)"
                    display_id = f"ANON-{str(s_id)[:4]}"
                face_box = DemoFaceBox(
                    face_index=idx,
                    box=det.box,
                    detection_score=det.score,
                    quality_score=quality.score,
                    quality_reason=quality.reason_code,
                    face_crop_base64=crop_base64,
                    status="DUPLICATE_CONFLICT",
                    attendance_granted=False,
                    student_id=display_id,
                    roll_number=display_roll,
                    full_name=display_name,
                    similarity_score=dup_sim,
                    margin=candidate.margin_to_second,
                    color_hex="#F59E0B",  # Amber orange
                    badge_label=f"Duplicate Match: {display_name} (Sim: {dup_sim:.3f} < {best_sim:.3f})",
                    face_width_px=face_w,
                    face_height_px=face_h,
                    effective_threshold=eff_thresh,
                )
                detected_boxes.append(face_box)
                unidentified_boxes.append(face_box)

            elif candidate.reason_code == "AMBIGUOUS_LOOKALIKE_CONFLICT":
                s_meta = student_metadata.get(candidate.student_id, {})
                if is_authorized:
                    display_roll = s_meta.get("roll_number") or ""
                    display_name = s_meta.get("full_name") or "Student"
                    display_id = candidate.student_id
                else:
                    raw_roll = s_meta.get("roll_number") or ""
                    display_roll = f"***{raw_roll[-4:]}" if len(raw_roll) >= 4 else "***"
                    display_name = "Enrolled Student (Masked)"
                    display_id = f"ANON-{str(candidate.student_id)[:4]}"
                face_box = DemoFaceBox(
                    face_index=idx,
                    box=det.box,
                    detection_score=det.score,
                    quality_score=quality.score,
                    quality_reason=quality.reason_code,
                    face_crop_base64=crop_base64,
                    status="AMBIGUOUS",
                    attendance_granted=False,
                    student_id=display_id,
                    roll_number=display_roll,
                    full_name=display_name,
                    similarity_score=candidate.similarity_score,
                    margin=candidate.margin_to_second,
                    color_hex="#F59E0B",  # Amber orange
                    badge_label=f"Ambiguous Lookalike (Margin < {eff_margin})",
                    face_width_px=face_w,
                    face_height_px=face_h,
                    effective_threshold=eff_thresh,
                )
                detected_boxes.append(face_box)
                unidentified_boxes.append(face_box)

            else:
                # UNKNOWN_VISITOR (Stranger or below resolution-adaptive threshold)
                if eff_thresh > match_threshold:
                    label = f"Distant Unknown (Sim: {candidate.similarity_score:.3f} < {eff_thresh:.3f})"
                else:
                    label = f"Unknown Visitor (Sim: {candidate.similarity_score:.3f} < {eff_thresh:.3f})"

                face_box = DemoFaceBox(
                    face_index=idx,
                    box=det.box,
                    detection_score=det.score,
                    quality_score=quality.score,
                    quality_reason=quality.reason_code,
                    face_crop_base64=crop_base64,
                    status="UNKNOWN_VISITOR",
                    attendance_granted=False,
                    similarity_score=candidate.similarity_score,
                    margin=candidate.margin_to_second,
                    color_hex="#EF4444",  # Ruby red
                    badge_label=label,
                    face_width_px=face_w,
                    face_height_px=face_h,
                    effective_threshold=eff_thresh,
                )
                detected_boxes.append(face_box)
                unidentified_boxes.append(face_box)

        # 4. Group into Attendance Granted vs Not Granted (Absent)
        attendance_granted_list: List[DemoStudentResult] = []
        attendance_not_granted_list: List[DemoStudentResult] = []

        for s_id, s_meta in student_metadata.items():
            if is_authorized:
                ref_b64 = DemoService._load_reference_photo_base64(
                    s_meta["photo_path"], s_meta["full_name"], s_meta["roll_number"]
                )
                display_roll = s_meta["roll_number"]
                display_name = s_meta["full_name"]
                display_id = s_id
                dept = s_meta.get("department_code")
            else:
                ref_b64 = None
                raw_roll = s_meta["roll_number"] or ""
                display_roll = f"***{raw_roll[-4:]}" if len(raw_roll) >= 4 else "***"
                display_name = "Enrolled Student (Masked)"
                display_id = f"ANON-{str(s_id)[:4]}"
                dept = None
            if s_id in matched_student_ids:
                best_score, crop_b64 = matched_student_ids[s_id]
                attendance_granted_list.append(
                    DemoStudentResult(
                        student_id=display_id,
                        roll_number=display_roll,
                        full_name=display_name,
                        attendance_granted=True,
                        status="PRESENT",
                        similarity_score=best_score,
                        face_crop_base64=crop_b64,
                        reference_photo_base64=ref_b64,
                        department_code=dept,
                        academic_year=s_meta.get("academic_year"),
                        cohort_name=s_meta.get("cohort_name"),
                    )
                )
            else:
                attendance_not_granted_list.append(
                    DemoStudentResult(
                        student_id=display_id,
                        roll_number=display_roll,
                        full_name=display_name,
                        attendance_granted=False,
                        status="ABSENT",
                        similarity_score=None,
                        face_crop_base64=None,
                        reference_photo_base64=ref_b64,
                        department_code=dept,
                        academic_year=s_meta.get("academic_year"),
                        cohort_name=s_meta.get("cohort_name"),
                    )
                )

        attendance_granted_list.sort(key=lambda s: s.roll_number)
        attendance_not_granted_list.sort(key=lambda s: s.roll_number)

        return DemoAnalysisResponse(
            total_detected_faces=len(extracted_faces),
            total_enrolled_students=len(student_metadata),
            present_count=len(attendance_granted_list),
            absent_count=len(attendance_not_granted_list),
            unknown_count=len(unidentified_boxes),
            image_width=w,
            image_height=h,
            department_filter=normalized_dept or "ALL",
            academic_year_filter=academic_year,
            cohort_mode_filter=clean_mode,
            detected_faces=detected_boxes,
            attendance_granted=attendance_granted_list,
            attendance_not_granted=attendance_not_granted_list,
            unidentified_faces=unidentified_boxes,
            model_id=target_model_id,
            model_name=model_info["name"],
            embedding_dimension=target_dim,
        )

    analyze_demo_photograph = analyze_demo_photo

