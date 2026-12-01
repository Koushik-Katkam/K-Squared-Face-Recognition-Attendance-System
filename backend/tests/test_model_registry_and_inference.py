"""
K² FRS -- Model Registry, Provenance & Real ONNX Inference Tests.
Verifies rights-cleared YuNet detector and SFace recognizer, exact SHA-256
lineage, unit hypersphere normalization, and calibrated thresholds.
"""

from pathlib import Path
import numpy as np
import pytest
from PIL import Image
from sqlalchemy.orm import Session
from app.services.model_registry_service import ModelRegistryService
from app.worker.adapters.detector_adapter import DetectorAdapter
from app.worker.adapters.recognizer_adapter import RecognizerAdapter


def test_model_registry_seeding_and_integrity(db_session: Session):
    """
    P0.2 / P1: Model registry records exact rights-cleared artifacts,
    reproducible hashes, and calibrated decision policy.
    """
    policy = ModelRegistryService.seed_default_registry(db_session)
    assert policy.id == "policy_kucet_k2_default"
    assert policy.match_cosine_threshold == 0.363
    assert policy.margin_threshold == 0.10
    assert policy.is_active is True

    # Retrieve YuNet detector artifact
    yunet = ModelRegistryService.get_model_artifact_by_hash(
        db_session, policy.detector_model_hash
    )
    assert yunet.name == "face_detection_yunet_2023mar"
    assert yunet.code_license == "MIT"
    assert yunet.approval_status == "APPROVED"
    assert yunet.format == "ONNX"

    # Retrieve SFace recognizer artifact
    sface = ModelRegistryService.get_model_artifact_by_hash(
        db_session, policy.recognizer_model_hash
    )
    assert sface.name == "face_recognition_sface_2021dec"
    assert sface.code_license == "Apache-2.0"
    assert sface.approval_status == "APPROVED"
    assert sface.embedding_dimension == 128


def test_detector_adapter_inference_and_normalization():
    """
    P0.2 & Strict Mode: Detector operates in strict fail-closed mode.
    Blank image must return zero detections.
    """
    adapter = DetectorAdapter(strict_mode=True)
    blank_image = Image.new("RGB", (640, 480), color=(128, 128, 128))

    assert adapter._detector is not None, "Real YuNet detector must be initialized"
    detections = adapter.detect_faces(blank_image)
    assert len(detections) == 0, "Blank image must return exactly 0 detections in strict mode"


def test_recognizer_5_landmark_alignment_and_embedding():
    """
    P0-E & Strict Mode: Mathematical 5-landmark alignment and SFace 128-D feature extraction.
    """
    adapter = RecognizerAdapter(strict_mode=True)
    assert adapter._recognizer is not None, "Real SFace recognizer must be initialized"
    raw_face = [100.0, 100.0, 120.0, 120.0, 130.0, 140.0, 190.0, 140.0, 160.0, 170.0, 140.0, 200.0, 180.0, 200.0, 0.95]
    bgr_img = np.zeros((480, 640, 3), dtype=np.uint8)

    emb = adapter.align_and_compute_embedding(bgr_img, raw_face)
    assert emb.dimension == 128
    assert emb.namespace == adapter.namespace
    vec = np.array(emb.vector, dtype=np.float32)
    assert abs(np.linalg.norm(vec) - 1.0) < 1e-4


def test_recognizer_embedding_hypersphere_and_cosine_matching():
    """
    P0.2 / P1: Recognizer computes 128-D L2-normalized vector on unit hypersphere
    and matches identical crops with high cosine similarity.
    """
    adapter = RecognizerAdapter()
    face_crop = Image.new("RGB", (112, 112), color=(140, 100, 80))

    emb = adapter.compute_embedding(face_crop)
    assert emb.dimension == 128
    vec = np.array(emb.vector, dtype=np.float32)

    # Unit hypersphere norm assertion: ||v||_2 == 1.0 within numerical precision
    norm = np.linalg.norm(vec)
    assert abs(norm - 1.0) < 1e-4

    # Identical vector cosine similarity must be 1.0
    sim_self = adapter.cosine_similarity(emb.vector, emb.vector)
    assert abs(sim_self - 1.0) < 1e-4

    # Orthogonal vectors cosine similarity must be 0.0
    ortho_1 = [1.0] + [0.0] * 127
    ortho_2 = [0.0, 1.0] + [0.0] * 126
    sim_ortho = adapter.cosine_similarity(ortho_1, ortho_2)
    assert abs(sim_ortho - 0.0) < 1e-4


def test_recognizer_quality_assessment():
    """
    Quality gate: Degenerate or too-small face crops are rejected as un-usable.
    """
    adapter = RecognizerAdapter()

    small_crop = Image.new("RGB", (16, 16), color=(100, 100, 100))
    res_small = adapter.assess_quality(small_crop)
    assert res_small.is_usable is False
    assert res_small.reason_code == "FACE_TOO_SMALL"

    # A flat uniform rectangle has zero edges and is correctly rejected as blurry/unusable
    flat_crop = Image.new("RGB", (112, 112), color=(120, 120, 120))
    res_flat = adapter.assess_quality(flat_crop)
    assert res_flat.is_usable is False
    assert res_flat.reason_code == "BLURRY_FACE"

    # An image with real edges/contrast has high Laplacian sharpness and passes
    arr = np.zeros((112, 112, 3), dtype=np.uint8)
    arr[::2, ::2] = 255
    textured_crop = Image.fromarray(arr)
    res_std = adapter.assess_quality(textured_crop)
    assert res_std.is_usable is True


def test_finetuned_model_loading_and_inference(db_session: Session):
    """
    KUCET ArcFace Fine-Tuned Model:
    Validates fine-tuned SFace weights loaded from backend/models/kucet_frs_sface_finetuned.onnx,
    exact SHA-256 hash match, unit hypersphere normalization, and registry persistence.
    """
    finetuned_path = Path("backend/models/kucet_frs_sface_finetuned.onnx")
    if not finetuned_path.is_file():
        pytest.skip("Fine-tuned ONNX model not present in local workspace")

    # 1. Adapter initialization with fine-tuned model path
    adapter = RecognizerAdapter(model_path=finetuned_path, strict_mode=True)
    assert adapter._recognizer is not None or adapter._ort_session is not None
    assert adapter.model_hash in (
        RecognizerAdapter.FINETUNED_HASH,
        RecognizerAdapter.FINETUNED_HASH_V2,
        RecognizerAdapter.FINETUNED_HASH_V3,
    )
    assert adapter.namespace in (
        "kucet_frs_sface_finetuned_v1",
        "kucet_frs_sface_finetuned_v2",
        "kucet_frs_sface_finetuned_v3",
    )

    # 2. Embedding calculation and unit hypersphere assertion
    face_crop = Image.new("RGB", (112, 112), color=(140, 100, 80))
    emb = adapter.compute_embedding(face_crop)
    assert emb.dimension == 128
    assert emb.namespace in (
        "kucet_frs_sface_finetuned_v1",
        "kucet_frs_sface_finetuned_v2",
        "kucet_frs_sface_finetuned_v3",
    )
    assert emb.recognizer_model_hash in (
        RecognizerAdapter.FINETUNED_HASH,
        RecognizerAdapter.FINETUNED_HASH_V2,
        RecognizerAdapter.FINETUNED_HASH_V3,
    )

    vec = np.array(emb.vector, dtype=np.float32)
    norm = np.linalg.norm(vec)
    assert abs(norm - 1.0) < 1e-4

    # 3. Model registry seeding and artifact verification
    policy = ModelRegistryService.seed_default_registry(db_session)
    finetuned_artifact = ModelRegistryService.get_model_artifact_by_hash(
        db_session, RecognizerAdapter.FINETUNED_HASH
    )
    assert finetuned_artifact is not None
    assert finetuned_artifact.name == "kucet_frs_sface_finetuned"
    assert finetuned_artifact.approval_status == "APPROVED"
    assert finetuned_artifact.embedding_dimension == 128


def test_recognizer_gallery_cache_detects_intermediate_vector_change():
    """Verifies NEW-51: mutating an intermediate student's vector invalidates gallery cache key."""
    RecognizerAdapter.invalidate_gallery_cache()
    adapter = RecognizerAdapter(strict_mode=False)

    base = [0.0] * 128
    v1 = base.copy(); v1[0] = 1.0
    v2 = base.copy(); v2[1] = 1.0
    v3 = base.copy(); v3[2] = 1.0

    gallery = {"s1": v1, "s2": v2.copy(), "s3": v3}
    query = base.copy(); query[1] = 1.0

    cand_before = adapter.search_exact_roster(query, gallery, match_threshold=0.5, margin_threshold=0.05)
    assert cand_before.is_matched is True
    assert cand_before.student_id == "s2"

    # Mutate intermediate student s2 ONLY (s1 and s3 unchanged)
    v2_new = base.copy(); v2_new[5] = 1.0
    gallery["s2"] = v2_new

    cand_after = adapter.search_exact_roster(query, gallery, match_threshold=0.5, margin_threshold=0.05)
    assert cand_after.is_matched is False
    assert cand_after.similarity_score < 0.2

    RecognizerAdapter.invalidate_gallery_cache()
    assert RecognizerAdapter._GALLERY_CACHE == {}



def test_prepared_roster_is_immutable_and_invalid_vectors_cannot_match():
    from app.worker.adapters.recognizer_adapter import RecognizerAdapter
    adapter = object.__new__(RecognizerAdapter)
    profiles = {"s1": [1.0, 0.0], "invalid": [0.0, 0.0]}
    roster = adapter.prepare_roster(profiles)
    profiles["s1"][0] = 0.0
    assert adapter.search_exact_roster([1.0, 0.0], roster).student_id == "s1"
    assert not roster.matrix.flags.writeable and not roster.valid.flags.writeable
    for bad in ([float("nan"), 0.0], [0.0, 0.0], [1.0, 0.0, 0.0]):
        assert not adapter.search_exact_roster(bad, roster).is_matched
    bad_roster = adapter.prepare_roster({"empty": [0.0, 0.0]})
    assert not adapter.search_exact_roster([1.0, 0.0], bad_roster, match_threshold=-1).is_matched
