"""
K² FRS — Verification Suite for Dynamic Multi-Model Selection in Demo Visualizer.
Verifies switching between Option 1 (ArcFace 512-D), Option 3 (SFace 128-D), and Fine-Tuned SFace.
"""

import io
from pathlib import Path
import pytest
from PIL import Image
from starlette.testclient import TestClient

from app.main import create_application
from app.core.database import SessionLocal, get_db
from app.domain.models.student import Student, EnrollmentProfile
from app.schemas.demo import DemoModelsResponse


@pytest.fixture
def client(db_session):
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as test_client:
        yield test_client


def test_get_available_models(client: TestClient):
    """Verifies that GET /demo/models returns all 4 models with required metadata."""
    res = client.get("/api/v1/demo/models")
    assert res.status_code == 200
    data = res.json()["data"]
    assert "active_model_id" in data
    assert "models" in data
    models = data["models"]
    assert len(models) >= 4

    model_ids = [m["id"] for m in models]
    assert "option_1" in model_ids
    assert "option_3" in model_ids
    assert "finetuned_v2" in model_ids
    assert "ml_kit_v1" in model_ids

    opt1 = next(m for m in models if m["id"] == "option_1")
    assert opt1["dimension"] == 512
    assert "ArcFace" in opt1["name"]
    assert opt1["namespace"] == "mobilefacenet_512d_v1"
    assert opt1["detector"] == "SCRFD-500M-KPS"

    opt3 = next(m for m in models if m["id"] == "option_3")
    assert opt3["dimension"] == 128
    assert "OpenCV Zoo SFace" in opt3["name"]
    assert opt3["namespace"] == "sface_128d_v1"

    mlkit = next(m for m in models if m["id"] == "ml_kit_v1")
    assert mlkit["dimension"] == 512
    assert "Google ML Kit" in mlkit["name"]
    assert mlkit["namespace"] == "mobilefacenet_512d_v1"


def test_select_active_model(client: TestClient, db_session):
    """Verifies that POST /demo/models/select switches active model when authenticated as ADMIN."""
    from app.core.security import create_access_token, hash_password
    from app.domain.enums import UserRole
    from app.domain.models.academic import User

    admin = User(
        id="demo-admin-1",
        email="demo.admin@kucet.ac.in",
        hashed_password=hash_password("StrongPass123!"),
        role=UserRole.ADMIN,
        department_id="dept-cse",
        token_version=1,
        is_active=True,
    )
    db_session.add(admin)
    db_session.commit()
    token = create_access_token(
        subject=admin.id,
        role=UserRole.ADMIN.value,
        additional_claims={"user_id": admin.id, "email": admin.email, "token_version": 1},
    )
    headers = {"Authorization": f"Bearer {token}"}

    res = client.post("/api/v1/demo/models/select", json={"model_id": "option_3"}, headers=headers)
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["active_model_id"] == "option_3"

    res_check = client.get("/api/v1/demo/models")
    assert res_check.json()["data"]["active_model_id"] == "option_3"

    # Switch back to option_1
    res_back = client.post("/api/v1/demo/models/select", json={"model_id": "option_1"}, headers=headers)
    assert res_back.status_code == 200
    assert res_back.json()["data"]["active_model_id"] == "option_1"


def test_enrolled_students_scoped_by_model(client: TestClient):
    """Verifies that GET /demo/enrolled-students?model_id=... returns profiles for the requested model."""
    res_opt1 = client.get("/api/v1/demo/enrolled-students?model_id=option_1")
    assert res_opt1.status_code == 200
    opt1_students = res_opt1.json()["data"]
    if len(opt1_students) < 28:
        pytest.skip("Requires full seeded PostgreSQL database with >= 28 enrolled students")
    assert len(opt1_students) >= 28

    res_opt3 = client.get("/api/v1/demo/enrolled-students?model_id=option_3")
    assert res_opt3.status_code == 200
    opt3_students = res_opt3.json()["data"]
    assert len(opt3_students) >= 28

    res_ft = client.get("/api/v1/demo/enrolled-students?model_id=finetuned_v2")
    assert res_ft.status_code == 200
    ft_students = res_ft.json()["data"]
    assert len(ft_students) >= 28


def test_analyze_photo_with_explicit_model(client: TestClient):
    """Verifies that POST /demo/analyze works with both option_1 and option_3."""
    blank = Image.new("RGB", (320, 320), color=(255, 255, 255))
    buf = io.BytesIO()
    blank.save(buf, format="JPEG")
    raw_bytes = buf.getvalue()

    # Analyze with Option 3 (OpenCV Zoo YuNet + SFace 128-D)
    res_opt3 = client.post(
        "/api/v1/demo/analyze",
        files={"file": ("blank.jpg", raw_bytes, "image/jpeg")},
        data={"model_id": "option_3"},
    )
    assert res_opt3.status_code == 200
    data_opt3 = res_opt3.json()["data"]
    assert data_opt3["model_id"] == "option_3"
    assert data_opt3["embedding_dimension"] == 128

    # Analyze with Option 1 if model weights are present
    scrfd_candidates = [
        Path("backend/models/scrfd_500m_kps.onnx"),
        Path("models/scrfd_500m_kps.onnx"),
    ]
    if any(p.is_file() for p in scrfd_candidates):
        res_opt1 = client.post(
            "/api/v1/demo/analyze",
            files={"file": ("blank.jpg", raw_bytes, "image/jpeg")},
            data={"model_id": "option_1"},
        )
        assert res_opt1.status_code == 200
        data_opt1 = res_opt1.json()["data"]
        assert data_opt1["model_id"] == "option_1"
        assert data_opt1["embedding_dimension"] == 512
