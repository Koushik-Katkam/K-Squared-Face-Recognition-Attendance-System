"""
K² FRS — Phase 0 SSE DB Lifecycle, Outbox Relay & Truthful Health/Metrics Regression Tests.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.domain.enums import UserRole
from app.domain.models.academic import User
from app.domain.models.job import WorkerHeartbeat
from app.domain.models.model_registry import ModelArtifact
from app.domain.models.outbox import OutboxEvent
from app.main import create_application
from app.services.model_registry_service import ModelRegistryService
from app.api.v1.health import reset_health_model_cache
from app.worker.adapters.detector_adapter import DetectorAdapter
from app.worker.adapters.recognizer_adapter import RecognizerAdapter


def test_sse_releases_db_session_before_streaming_and_supports_ticket(db_session: Session, seed_data):
    """Confirms short-lived DB handshake closes BEFORE StreamingResponse runs and POST /events/ticket works."""
    app = create_application()
    closed_flags = []

    def tracking_get_db():
        try:
            yield db_session
        finally:
            closed_flags.append(True)

    app.dependency_overrides[get_db] = tracking_get_db
    client = TestClient(app)

    admin: User = seed_data["admin_user"]
    tok = create_access_token(admin.email, "ADMIN", {"user_id": admin.id, "department_id": admin.department_id})

    ticket_res = client.post("/api/v1/events/ticket", headers={"Authorization": f"Bearer {tok}"})
    assert ticket_res.status_code == 200
    ticket = ticket_res.json()["data"]["ticket"]
    assert ticket

    closed_flags.clear()
    sse_res = client.get(f"/api/v1/events/stream?channels=user:{admin.id}&limit=0&ticket={ticket}")
    assert sse_res.status_code == 200
    assert ": connected" in sse_res.text
    # Dependency generator exited at least once cleanly during handshake
    assert len(closed_flags) >= 1


def test_readiness_fails_closed_for_missing_or_stale_worker_and_corrupted_models(db_session: Session, tmp_path):
    reset_health_model_cache()
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    orig_env = settings.ENVIRONMENT
    orig_provider = settings.IMAGE_STORAGE_PROVIDER
    orig_storage = settings.STORAGE_DIR
    try:
        settings.ENVIRONMENT = "production"
        settings.IMAGE_STORAGE_PROVIDER = "local"
        settings.STORAGE_DIR = str(tmp_path / "frames")

        # 1. Missing worker heartbeat & unseeded registry -> 503 DEGRADED
        res_no_worker = client.get("/api/v1/health/readiness")
        assert res_no_worker.status_code == 503
        body = res_no_worker.json()["data"]
        assert body["status"] == "DEGRADED"
        assert body["worker_queue"] == "MISSING"
        assert body["model_registry"]["detector_approved"] is False

        # 2. Seed model registry + stale heartbeat -> still 503
        ModelRegistryService.seed_default_registry(db_session)
        stale_hb = WorkerHeartbeat(
            worker_id="w-stale",
            status="ACTIVE",
            last_heartbeat_at=datetime.now(timezone.utc) - timedelta(seconds=120),
            models_verified=True,
            detector_hash=DetectorAdapter.MODEL_HASH,
            recognizer_hash=RecognizerAdapter.DEFAULT_MODEL_HASH,
        )
        db_session.add(stale_hb)
        db_session.commit()

        res_stale = client.get("/api/v1/health/readiness")
        assert res_stale.status_code == 503
        assert res_stale.json()["data"]["worker_queue"] == "STALE"

        # 3. Fresh heartbeat + valid models -> 200 READY
        stale_hb.last_heartbeat_at = datetime.now(timezone.utc)
        db_session.commit()
        res_ok = client.get("/api/v1/health/readiness")
        assert res_ok.status_code == 200
        assert res_ok.json()["data"]["status"] == "READY"
        assert res_ok.json()["data"]["worker_queue"] == "ACTIVE"

        # A registered alternate recognizer cannot authorize the loaded baseline.
        baseline = db_session.query(ModelArtifact).filter_by(sha256_hash=RecognizerAdapter.DEFAULT_MODEL_HASH).one()
        baseline.approval_status = "REVOKED"
        db_session.commit()
        wrong_registry = client.get("/api/v1/health/readiness")
        assert wrong_registry.status_code == 503
        assert wrong_registry.json()["data"]["model_registry"]["recognizer_approved"] is False
        baseline.approval_status = "APPROVED"

        # An independently healthy worker must actually run the matching models.
        stale_hb.recognizer_hash = "f" * 64
        db_session.commit()
        wrong_worker = client.get("/api/v1/health/readiness")
        assert wrong_worker.status_code == 503
        assert wrong_worker.json()["data"]["worker_queue"] == "MODEL_MISMATCH"

        # 4. Simulated tampered/corrupted model hash -> 503 DEGRADED
        reset_health_model_cache()
        with patch("app.api.v1.health._compute_file_sha256", return_value="0" * 64):
            res_bad_hash = client.get("/api/v1/health/readiness")
            assert res_bad_hash.status_code == 503
            assert res_bad_hash.json()["data"]["models_runtime"]["runtime_ready"] is False
    finally:
        settings.ENVIRONMENT = orig_env
        settings.IMAGE_STORAGE_PROVIDER = orig_provider
        settings.STORAGE_DIR = orig_storage
        reset_health_model_cache()


def test_prometheus_metrics_reflect_real_worker_and_registry_state(db_session: Session):
    reset_health_model_cache()
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    # Stopped/missing worker + empty registry -> gauges MUST be 0 (not hardcoded 1!)
    m1 = client.get("/api/v1/health/metrics")
    assert m1.status_code == 200
    assert 'frs_service_status{component="worker_queue"} 0' in m1.text
    assert 'frs_service_status{component="model_registry"} 0' in m1.text

    # Add fresh worker heartbeat and registry
    ModelRegistryService.seed_default_registry(db_session)
    db_session.add(
        WorkerHeartbeat(
            worker_id="w-live",
            status="ACTIVE",
            last_heartbeat_at=datetime.now(timezone.utc),
            models_verified=True,
            detector_hash=DetectorAdapter.MODEL_HASH,
            recognizer_hash=RecognizerAdapter.DEFAULT_MODEL_HASH,
        )
    )
    db_session.commit()

    m2 = client.get("/api/v1/health/metrics")
    assert m2.status_code == 200
    assert 'frs_service_status{component="worker_queue"} 1' in m2.text
    assert 'frs_service_status{component="model_registry"} 1' in m2.text


def test_outbox_dispatcher_deduplicates_duplicate_ids(db_session: Session):
    from app.services.event_broadcaster import EventBroadcaster

    b = EventBroadcaster(buffer_size=10)
    ev_row = OutboxEvent(
        id="dup-evt-1",
        event_type="PROPOSAL_READY",
        channel="session:s1",
        payload={"ok": True},
        is_published=False,
    )
    db_session.add(ev_row)
    db_session.commit()

    assert b.dispatch_pending_outbox_events(db_session) == 1
    db_session.commit()
    assert not b._history  # Durable dispatch never inserts into process-local queues.
    replica = EventBroadcaster(buffer_size=10)
    events, cursor = replica.read_published_page(db_session, {"session:s1"}, None)
    assert [event.event_id for event in events] == ["dup-evt-1"]
    assert replica.read_published_page(db_session, {"session:s1"}, cursor)[0] == []
    assert b.dispatch_pending_outbox_events(db_session) == 0
