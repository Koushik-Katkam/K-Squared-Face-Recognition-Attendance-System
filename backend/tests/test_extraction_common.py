"""
Shared extraction-pipeline helpers (backend/scripts/_embedding_extraction_common.py)
and ONNX model discovery (app/worker/adapters/model_discovery.py).

Covers the de-duplication of extract_option1/option3/finetuned scripts and of
arcface/recognizer model-path resolution flagged by SonarCloud.
"""

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "scripts"))

import _embedding_extraction_common as common  # noqa: E402
from app.domain.models.student import EnrollmentProfile  # noqa: E402
from sqlalchemy import select  # noqa: E402


def test_select_primary_face_picks_largest_central_box():
    boxes = np.array(
        [
            [0.0, 0.0, 10.0, 10.0],     # tiny corner box
            [40.0, 40.0, 60.0, 60.0],   # larger, dead-center
            [45.0, 45.0, 55.0, 55.0],   # small but highest raw confidence
        ]
    )
    scores = np.array([0.9, 0.8, 0.99])
    kpss = np.zeros((3, 5, 2), dtype=np.float32)
    # Middle box: larger than the tiny one and dead-center — wins despite the
    # third box's higher raw confidence.
    assert common.select_primary_face(boxes, scores, kpss, (100, 100, 3)) == 1


def test_normalize_embedding_unit_and_zero():
    arr, norm = common.normalize_embedding(np.array([3.0, 4.0]))
    assert norm == pytest.approx(5.0)
    np.testing.assert_allclose(arr, [0.6, 0.8])

    zero, zero_norm = common.normalize_embedding(np.array([0.0, 0.0]))
    assert zero_norm == 0.0
    np.testing.assert_array_equal(zero, [0.0, 0.0])


def test_upsert_profile_inserts_then_updates(db_session, seed_data):
    student = seed_data["students"][0]
    action1 = common.upsert_profile(
        db_session, student=student, namespace="ns_test",
        vector_list=[0.1, 0.2], model_artifact_id="hash1", dimension=2,
    )
    assert action1 == "INSERTED"
    db_session.flush()

    action2 = common.upsert_profile(
        db_session, student=student, namespace="ns_test",
        vector_list=[0.3, 0.4], model_artifact_id="hash2", dimension=2,
    )
    assert action2 == "UPDATED"

    profiles = db_session.scalars(
        select(EnrollmentProfile).where(EnrollmentProfile.student_id == student.id)
    ).all()
    assert len(profiles) == 1
    assert profiles[0].vector_data == [0.3, 0.4]
    assert profiles[0].profile_version == 2
    assert profiles[0].model_artifact_id == "hash2"


def test_thin_scripts_delegate_to_common_pipeline():
    """Each extract_* script must be a thin wrapper (no own batch loop)."""
    for name in (
        "extract_option1_database_embeddings",
        "extract_option3_database_embeddings",
        "extract_finetuned_database_embeddings",
    ):
        spec = importlib.util.spec_from_file_location(name, BACKEND_DIR / "scripts" / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        assert callable(module.run_extraction)
        assert module.DIMENSION in (128, 512)


def test_model_discovery_resolution(tmp_path):
    from app.worker.adapters.model_discovery import (
        first_existing,
        model_candidates,
        resolve_model_path,
    )

    target = tmp_path / "w.onnx"
    target.write_bytes(b"x")
    assert resolve_model_path("w.onnx", target) == target.resolve()
    assert first_existing([tmp_path / "missing.onnx", target]) == target.resolve()
    assert first_existing([tmp_path / "missing.onnx"]) is None
    # Fallback keeps the historical repo-relative default when nothing exists.
    assert resolve_model_path("definitely_missing_model_xyz.onnx") == (
        Path("backend/models") / "definitely_missing_model_xyz.onnx"
    )
    candidates = model_candidates("w.onnx", include_lab=True, include_app=True)
    assert any(str(c).endswith("K2-local-model-lab/weights/w.onnx") or "K2-local-model-lab" in str(c) for c in candidates)
    assert any(str(c).startswith("/app/models") or str(c).startswith("\\app\\models") or "/app/models" in str(c).replace("\\", "/") for c in candidates)
