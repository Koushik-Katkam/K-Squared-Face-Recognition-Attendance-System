"""
K² FRS -- Recognizer & Exact Roster Search Adapter.
Enforces exact cosine retrieval, margin evaluation, and open-set unknown classification.
Executes rights-cleared OpenCV Zoo SFace ONNX model with strict SHA-256 integrity verification
and fail-closed mathematical inference.
"""

import hashlib
import logging
import math
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import List, Dict, Tuple, Optional
from PIL import Image
import numpy as np
import cv2
from app.worker.contracts import EmbeddingResult, RetrievalCandidate, QualityResult

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreparedRoster:
    """Read-only normalized templates scoped to a single job's consent-checked roster."""
    student_ids: tuple[str, ...]
    matrix: np.ndarray
    valid: np.ndarray


class RecognizerAdapter:

    DEFAULT_MODEL_HASH = "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"
    FINETUNED_HASH = "61c33636f356cd235ac42526231ff54733985a00848a74cf0860d7ccb9617a3e"
    FINETUNED_HASH_V2 = "0d980b104c783bc4230b074d5b44b9bf329b6cc5d457ba92416b5d6b7000755f"
    FINETUNED_HASH_V3 = "e1bf5e2fd83ac6384d562680297451823145f83025aa0e6f2fb9199184205156"
    DEFAULT_NAMESPACE = "sface_128d_v1"
    DEFAULT_EMBEDDING_DIM = 128
    DEFAULT_FILENAME = "face_recognition_sface_2021dec.onnx"
    FINETUNED_FILENAME = "kucet_frs_sface_finetuned.onnx"

    APPROVED_HASHES = {
        DEFAULT_MODEL_HASH: "sface_128d_v1",
        FINETUNED_HASH: "kucet_frs_sface_finetuned_v1",
        FINETUNED_HASH_V2: "kucet_frs_sface_finetuned_v2",
        FINETUNED_HASH_V3: "kucet_frs_sface_finetuned_v3",
    }

    def __init__(self, model_path: Optional[Path] = None, strict_mode: Optional[bool] = None):
        self.strict_mode = strict_mode if strict_mode is not None else (os.getenv("STRICT_INFERENCE", "1") == "1")
        self.model_hash = self.DEFAULT_MODEL_HASH
        self.namespace = self.DEFAULT_NAMESPACE
        self.embedding_dim = self.DEFAULT_EMBEDDING_DIM
        self.embedding_dimension = self.DEFAULT_EMBEDDING_DIM
        self.model_path = self._resolve_model_path(model_path)
        self._recognizer: Optional[cv2.FaceRecognizerSF] = None
        self._ort_session = None
        self._ort_input: str = "input"
        self._ort_output: str = "embedding"
        self._init_recognizer()

    def _compute_sha256(self, path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()

    def _resolve_model_path(self, explicit_path: Optional[Path]) -> Path:
        """Discovers SFace ONNX model path across local, repo-relative, and container locations."""
        if explicit_path:
            return Path(explicit_path)
        try:
            from app.core.config import settings
            use_finetuned = (os.getenv("USE_FINETUNED_MODEL") == "1") or getattr(settings, "USE_FINETUNED_MODEL", False)
        except (ImportError, AttributeError) as cfg_exc:
            logger.debug("Config import fallback to USE_FINETUNED_MODEL env var: %s", cfg_exc)
            use_finetuned = os.getenv("USE_FINETUNED_MODEL", "0") == "1"
        preferred_filename = (
            self.FINETUNED_FILENAME
            if use_finetuned
            else self.DEFAULT_FILENAME
        )
        candidates = [
            Path("backend/models") / preferred_filename,
            Path("models") / preferred_filename,
            Path(__file__).resolve().parent.parent.parent.parent / "models" / preferred_filename,
            Path("/app/models") / preferred_filename,
            Path("backend/models") / self.DEFAULT_FILENAME,
            Path("models") / self.DEFAULT_FILENAME,
            Path(__file__).resolve().parent.parent.parent.parent / "models" / self.DEFAULT_FILENAME,
            Path("/app/models") / self.DEFAULT_FILENAME,
        ]
        for p in candidates:
            resolved = p.resolve()
            if resolved.is_file():
                return resolved
        return Path("backend/models") / preferred_filename

    def _init_recognizer(self):
        resolved = Path(self.model_path).resolve()
        if not resolved.is_file():
            if self.strict_mode:
                raise FileNotFoundError(
                    f"SFace face recognizer ONNX model file not found at {resolved}. "
                    "Run scripts/download_vision_models.py to download weights."
                )
            self._recognizer = None
            return

        actual_hash = self._compute_sha256(resolved)
        if actual_hash not in self.APPROVED_HASHES:
            if self.strict_mode:
                raise ValueError(
                    f"SFace model SHA-256 hash mismatch: expected one of {list(self.APPROVED_HASHES.keys())}, got {actual_hash}"
                )
            self._recognizer = None
            return

        self.model_hash = actual_hash
        self.namespace = self.APPROVED_HASHES[actual_hash]
        self.is_finetuned = actual_hash in (
            self.FINETUNED_HASH,
            self.FINETUNED_HASH_V2,
            self.FINETUNED_HASH_V3,
        )

        try:
            import onnxruntime as ort
            ort.disable_telemetry_events()
            sess_opts = ort.SessionOptions()
            sess_opts.log_severity_level = 3
            self._ort_session = ort.InferenceSession(
                str(resolved),
                sess_options=sess_opts,
                providers=["CPUExecutionProvider"],
            )
            self._ort_input = self._ort_session.get_inputs()[0].name
            self._ort_output = self._ort_session.get_outputs()[0].name
        except (ImportError, OSError, RuntimeError) as ort_exc:
            logger.warning("ONNXRuntime session unavailable for %s (will fall back to cv2 if available): %s", resolved.name, ort_exc)
            self._ort_session = None

        try:
            self._recognizer = cv2.FaceRecognizerSF.create(
                model=str(resolved),
                config="",
            )
        except Exception as exc:
            if self.strict_mode and self._ort_session is None:
                raise RuntimeError(f"Failed to initialize cv2.FaceRecognizerSF from {resolved}: {exc}") from exc
            self._recognizer = None

    def align_and_compute_embedding(
        self,
        cv_bgr_img: np.ndarray,
        raw_face: List[float],
    ) -> EmbeddingResult:
        """
        P0-E: Mathematical face alignment and 128-D embedding extraction.
        Applies standard ArcFace pre-processing and normalized inference.
        """
        if self._ort_session is not None and self.is_finetuned:
            try:
                h, w = cv_bgr_img.shape[:2]
                face_arr = np.array(raw_face, dtype=np.float32)
                if len(face_arr) >= 4:
                    x1 = max(0, int(face_arr[0]))
                    y1 = max(0, int(face_arr[1]))
                    x2 = min(w, int(face_arr[0] + face_arr[2]))
                    y2 = min(h, int(face_arr[1] + face_arr[3]))
                    crop_bgr = cv_bgr_img[y1:y2, x1:x2]
                else:
                    crop_bgr = cv_bgr_img

                if crop_bgr.size == 0:
                    crop_bgr = cv_bgr_img

                crop_resized = cv2.resize(crop_bgr, (112, 112))
                rgb = cv2.cvtColor(crop_resized, cv2.COLOR_BGR2RGB).astype(np.float32)
                tensor = (rgb / 127.5 - 1.0).transpose(2, 0, 1)[None, ...]
                raw_feature = self._ort_session.run([self._ort_output], {self._ort_input: tensor})[0]
                vec = raw_feature.flatten().astype(np.float32)
                norm = np.linalg.norm(vec)
                if norm > 0:
                    vec = vec / norm
                return EmbeddingResult(
                    vector=vec.tolist(),
                    dimension=128,
                    namespace=self.namespace,
                    recognizer_model_hash=self.model_hash,
                )
            except Exception as e:
                raise RuntimeError(f"Fine-tuned SFace feature extraction failed: {e}") from e

        if self._recognizer is None:
            raise RuntimeError(
                f"SFace face recognizer ONNX model is not available or failed to load from {self.model_path}."
            )

        try:
            face_arr = np.array(raw_face, dtype=np.float32)
            aligned_crop = self._recognizer.alignCrop(cv_bgr_img, face_arr)
            raw_feature = self._recognizer.feature(aligned_crop)
            vec = raw_feature.flatten().astype(np.float32)
            norm = np.linalg.norm(vec)
            if norm > 0:
                vec = vec / norm
            return EmbeddingResult(
                vector=vec.tolist(),
                dimension=128,
                namespace=self.namespace,
                recognizer_model_hash=self.model_hash,
            )
        except Exception as e:
            raise RuntimeError(f"SFace alignCrop/feature extraction failed: {e}") from e

    def compute_embedding(self, face_crop: Image.Image) -> EmbeddingResult:
        """
        Computes 128-D L2-normalized embedding vector on unit hypersphere S^127.
        """
        if self._ort_session is not None and self.is_finetuned:
            try:
                crop = face_crop.resize((112, 112), Image.Resampling.BILINEAR)
                rgb = np.array(crop, dtype=np.float32)
                tensor = (rgb / 127.5 - 1.0).transpose(2, 0, 1)[None, ...]
                raw_feature = self._ort_session.run([self._ort_output], {self._ort_input: tensor})[0]
                vec = raw_feature.flatten().astype(np.float32)
                norm = np.linalg.norm(vec)
                if norm > 0:
                    vec = vec / norm
                return EmbeddingResult(
                    vector=vec.tolist(),
                    dimension=128,
                    namespace=self.namespace,
                    recognizer_model_hash=self.model_hash,
                )
            except Exception as e:
                raise RuntimeError(f"Fine-tuned SFace feature extraction failed: {e}") from e

        if self._recognizer is None:
            raise RuntimeError(
                f"SFace face recognizer ONNX model is not available or failed to load from {self.model_path}."
            )

        try:
            crop = face_crop.resize((112, 112), Image.Resampling.BILINEAR)
            cv_img = cv2.cvtColor(np.array(crop), cv2.COLOR_RGB2BGR)
            raw_feature = self._recognizer.feature(cv_img)
            vec = raw_feature.flatten().astype(np.float32)
            norm = np.linalg.norm(vec)
            if norm > 0:
                vec = vec / norm
            return EmbeddingResult(
                vector=vec.tolist(),
                dimension=128,
                namespace=self.namespace,
                recognizer_model_hash=self.model_hash,
            )
        except Exception as e:
            raise RuntimeError(f"SFace feature extraction failed: {e}") from e

    def cosine_similarity(self, v1: List[float], v2: List[float]) -> float:
        """
        Computes cosine similarity between two unit vectors.
        For unit vectors ||u|| = ||v|| = 1.0, cosine similarity is identical to dot product.
        """
        a = np.array(v1, dtype=np.float32)
        b = np.array(v2, dtype=np.float32)
        norm_a = np.linalg.norm(a)
        norm_b = np.linalg.norm(b)
        if math.isclose(float(norm_a), 0.0, abs_tol=1e-9) or math.isclose(float(norm_b), 0.0, abs_tol=1e-9):
            return 0.0
        return float(np.dot(a, b) / (norm_a * norm_b))

    _GALLERY_CACHE: Dict[Tuple[Tuple[str, ...], int, str], Tuple[List[str], np.ndarray, np.ndarray]] = {}
    _GALLERY_CACHE_MAX_ENTRIES: int = 32
    # Guards get/set/clear: gallery prep runs from both the worker thread and
    # FastAPI threadpool paths, and a clear() racing a set() previously could
    # resurrect stale entries or exceed the bound.
    _GALLERY_CACHE_LOCK = threading.Lock()

    @classmethod
    def invalidate_gallery_cache(cls) -> None:
        """Clears cached normalized gallery matrices after enrollment or consent mutations."""
        with cls._GALLERY_CACHE_LOCK:
            cls._GALLERY_CACHE.clear()

    @staticmethod
    def prepare_roster(enrolled_profiles: Dict[str, List[float]]) -> PreparedRoster:
        ids = tuple(enrolled_profiles)
        if not ids:
            return PreparedRoster(ids, np.empty((0, 0), np.float32), np.empty(0, bool))
        matrix = np.array(list(enrolled_profiles.values()), dtype=np.float32)
        if matrix.ndim != 2 or matrix.shape[1] == 0:
            raise ValueError("Invalid roster embedding dimensions")
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        valid = np.isfinite(norms[:, 0]) & (norms[:, 0] > 0)
        matrix[~valid] = 0
        matrix /= np.where(valid[:, None], norms, 1.0)
        matrix.flags.writeable = valid.flags.writeable = False
        return PreparedRoster(ids, matrix, valid)

    @classmethod
    def _get_cached_normalized_gallery(
        cls, enrolled_profiles: Dict[str, List[float]]
    ) -> Tuple[List[str], np.ndarray, np.ndarray]:
        """
        Caches normalized (N, D) float32 gallery matrices per distinct enrolled roster snapshot
        to avoid recomputing L2 norms and reallocating NumPy buffers on every classroom face.
        """
        student_ids = list(enrolled_profiles.keys())
        if not student_ids:
            empty = np.empty((0, 0), dtype=np.float32)
            return [], empty, np.empty((0,), dtype=bool)

        gallery_mat = np.asarray([enrolled_profiles[s_id] for s_id in student_ids], dtype=np.float32)
        digest = hashlib.sha256()
        for s_id in student_ids:
            digest.update(s_id.encode("utf-8"))
            digest.update(b"\x00")
        digest.update(gallery_mat.tobytes())
        sig = (
            tuple(student_ids),
            int(gallery_mat.shape[1]) if gallery_mat.ndim == 2 else cls.DEFAULT_EMBEDDING_DIM,
            digest.hexdigest(),
        )
        with cls._GALLERY_CACHE_LOCK:
            cached = cls._GALLERY_CACHE.get(sig)
        if cached is not None:
            return cached

        norms = np.linalg.norm(gallery_mat, axis=1, keepdims=True)
        valid_mask = np.isfinite(norms.ravel()) & (norms.ravel() > 0.0)
        safe_norms = np.where(norms > 0.0, norms, 1.0)
        normalized_mat = gallery_mat / safe_norms

        with cls._GALLERY_CACHE_LOCK:
            # Re-check: another thread may have populated this signature
            # (or invalidated the cache) while we computed outside the lock.
            cached = cls._GALLERY_CACHE.get(sig)
            if cached is not None:
                return cached
            if len(cls._GALLERY_CACHE) >= cls._GALLERY_CACHE_MAX_ENTRIES:
                cls._GALLERY_CACHE.clear()
            entry = (student_ids, normalized_mat, valid_mask)
            cls._GALLERY_CACHE[sig] = entry
            return entry

    def search_exact_roster(
        self,
        query_vector: List[float],
        enrolled_profiles: Dict[str, List[float]] | PreparedRoster,
        match_threshold: float = 0.363,
        margin_threshold: float = 0.10,
    ) -> RetrievalCandidate:
        """
        Vectorized exact 1:N cosine retrieval across the enrolled roster gallery.
        Reuses cached L2-normalized gallery matrix across faces and evaluates top-1/top-2 margin.
        """
        if isinstance(enrolled_profiles, PreparedRoster):
            student_ids = enrolled_profiles.student_ids
            normalized_mat, valid_mask = enrolled_profiles.matrix, enrolled_profiles.valid
        else:
            student_ids, normalized_mat, valid_mask = self._get_cached_normalized_gallery(enrolled_profiles)
        if not student_ids or not valid_mask.any():
            return RetrievalCandidate(
                student_id="", similarity_score=0.0, margin_to_second=0.0,
                is_matched=False, reason_code="GALLERY_EMPTY_NO_ENROLLED_PROFILES",
            )

        q = np.asarray(query_vector, dtype=np.float32)
        q_norm = float(np.linalg.norm(q))
        if q.shape != (normalized_mat.shape[1],) or not math.isfinite(q_norm) or q_norm < 1e-9:
            return RetrievalCandidate(
                student_id="", similarity_score=0.0, margin_to_second=0.0,
                is_matched=False, reason_code="BELOW_MATCH_THRESHOLD",
            )
        sims = normalized_mat @ (q / q_norm)
        sims = np.where(valid_mask, sims, -np.inf)
        if not valid_mask.all():
            student_ids = [sid for sid, usable in zip(student_ids, valid_mask) if usable]
            sims = sims[valid_mask]

        n = len(student_ids)
        if n == 1:
            top1_idx = 0
            top1_sim = float(sims[0])
            top2_sim = 0.0
        else:
            # Linear-time partial selection of top-2 matches, sorted descending
            top2_indices = np.argpartition(sims, -2)[-2:]
            sorted_top2 = top2_indices[np.argsort(-sims[top2_indices], kind="stable")]
            top1_idx = int(sorted_top2[0])
            top2_idx = int(sorted_top2[1])
            top1_sim = float(sims[top1_idx])
            top2_sim = float(sims[top2_idx])

        top1_id = student_ids[top1_idx]
        margin = top1_sim - top2_sim

        if top1_sim < match_threshold:
            return RetrievalCandidate(
                student_id=top1_id,
                similarity_score=round(top1_sim, 4),
                margin_to_second=round(margin, 4),
                is_matched=False,
                reason_code="BELOW_MATCH_THRESHOLD",
            )

        if n > 1 and margin < margin_threshold:
            return RetrievalCandidate(
                student_id=top1_id,
                similarity_score=round(top1_sim, 4),
                margin_to_second=round(margin, 4),
                is_matched=False,
                reason_code="AMBIGUOUS_LOOKALIKE_CONFLICT",
            )

        return RetrievalCandidate(
            student_id=top1_id,
            similarity_score=round(top1_sim, 4),
            margin_to_second=round(margin, 4),
            is_matched=True,
            reason_code="VERIFIED_HIGH_CONFIDENCE_MATCH",
        )

    def assess_quality(
        self,
        face_crop: Image.Image,
        min_variance: float = 50.0,
        min_size: int = 24,
    ) -> QualityResult:
        """
        Estimates per-face quality (blur via Laplacian variance, size, contrast).
        Rejects tiny faces (< min_size px, default 24) or blurry/flat crops (< min_variance, default 50.0).
        """
        w, h = face_crop.size
        if w < min_size or h < min_size:
            return QualityResult(score=0.15, is_usable=False, reason_code="FACE_TOO_SMALL")

        try:
            crop_cv = cv2.cvtColor(np.array(face_crop.convert("RGB")), cv2.COLOR_RGB2BGR)
            gray = cv2.cvtColor(crop_cv, cv2.COLOR_BGR2GRAY)
            variance = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            if variance < min_variance:
                return QualityResult(
                    score=round(min(0.49, (variance / min_variance) * 0.49), 4),
                    is_usable=False,
                    reason_code="BLURRY_FACE",
                )
            score = round(min(0.98, 0.70 + (variance / 500.0) * 0.28), 4)
            return QualityResult(score=score, is_usable=True, reason_code="QUALITY_ACCEPTABLE")
        except Exception:
            return QualityResult(score=0.0, is_usable=False, reason_code="QUALITY_ASSESSMENT_ERROR")
