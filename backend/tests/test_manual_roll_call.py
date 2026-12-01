"""Verify photo-free attendance through the normal faculty and receipt endpoints."""

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.database import get_db
from app.core.security import create_access_token
from app.domain.enums import AuditAction
from app.domain.models.audit import AuditEvent
from app.main import create_application


def test_photo_free_roll_call_preserves_the_attendance_ledger(db_session, seed_data):
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    faculty = seed_data["faculty_user"]
    token = create_access_token(subject=faculty.email, role=faculty.role.value, additional_claims={"user_id": faculty.id})
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    response = client.post("/api/v1/sessions", json={"offering_id": seed_data["offering"].id, "planned_units": 2})
    assert response.status_code == 201, response.text
    session_id = response.json()["data"]["id"]
    path = f"/api/v1/sessions/{session_id}"
    assert client.post(f"{path}/manual-review").status_code == 200
    replay = client.post(f"{path}/manual-review")
    assert replay.status_code == 200, replay.text
    assert db_session.scalar(select(func.count()).select_from(AuditEvent).where(
        AuditEvent.session_id == session_id, AuditEvent.action == AuditAction.PROPOSAL_REVIEWED,
    )) == 1
    roster = replay.json()["data"]["candidates"]
    assert {row["student_id"] for row in roster} == {student.id for student in seed_data["students"]}
    assert all(row["proposal_status"] is None and row["uncertainty_reason"] == "MANUAL_ROLL_CALL" for row in roster)
    assert client.get(path).json()["data"]["manual_review"] is True
    commit = client.post(f"{path}/commit", json={
        "idempotency_key": "fixture-manual-review-commit",
        "conducted_unit_indices": [1],
        "decisions": [
            {"student_id": row["student_id"], "unit_index": 1, "status": "PRESENT_CONFIRMED"}
            for row in roster
        ],
    })
    assert commit.status_code == 200, commit.text
    assert commit.json()["data"]["total_conducted_units"] == 1
    assert commit.json()["data"]["total_present_records"] == len(roster)
    assert client.post(f"{path}/receipt/verify").status_code == 200
    assert client.post(f"{path}/manual-review").status_code == 409
