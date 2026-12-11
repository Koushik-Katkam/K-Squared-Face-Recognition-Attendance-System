"""
K² FRS — Health, Liveness, and Readiness Endpoints.
Explicitly separates lightweight process liveness from truthful operational readiness,
caching startup ONNX model checksum verification and observing live worker heartbeats.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter, Depends, Response, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import case, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import require_roles
from app.core.circuit_breaker import get_all_circuit_breakers
from app.core.config import settings
from app.core.database import get_db
from app.core.slo import slo_registry
from app.domain.enums import JobState, UserRole
from app.domain.models.academic import User
from app.domain.models.job import VisionJob, WorkerHeartbeat
from app.domain.models.model_registry import ModelArtifact
from app.domain.models.outbox import OutboxEvent
from app.schemas.common import ResponseEnvelope
from app.services.event_broadcaster import broadcaster
from app.services.queue_service import QueueService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["Health & Observability"])

_START_TIME = time.time()
_HEARTBEAT_STALE_SECONDS = 45
_CACHE_LOCK = threading.Lock()
_CACHED_MODEL_STATE: Optional[Tuple[Tuple[str, Optional[float], Optional[int], str, Optional[float], Optional[int]], Dict[str, Any]]] = None


def reset_health_model_cache() -> None:
    """Resets cached model verification state (primarily for deterministic testing)."""
    global _CACHED_MODEL_STATE
    with _CACHE_LOCK:
        _CACHED_MODEL_STATE = None


def _compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _resolve_model_file(candidates: list[Path]) -> Optional[Path]:
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved.is_file():
            return resolved
    return None


def _verify_models_cached() -> Dict[str, Any]:
    """
    Verifies detector & recognizer ONNX files and SHA-256 digests once per file mtime/size,
    eliminating repeated 37 MB ONNX model reloads on /readiness probes (PERF-06).
    """
    global _CACHED_MODEL_STATE
    from app.worker.adapters.detector_adapter import DetectorAdapter
    from app.worker.adapters.recognizer_adapter import RecognizerAdapter

    backend_root = Path(__file__).resolve().parent.parent.parent.parent
    det_path = _resolve_model_file([
        Path("backend/models") / DetectorAdapter.DEFAULT_FILENAME,
        Path("models") / DetectorAdapter.DEFAULT_FILENAME,
        backend_root / "models" / DetectorAdapter.DEFAULT_FILENAME,
        Path("/app/models") / DetectorAdapter.DEFAULT_FILENAME,
    ])

    use_finetuned = (os.getenv("USE_FINETUNED_MODEL") == "1") or bool(settings.USE_FINETUNED_MODEL)
    rec_primary = RecognizerAdapter.FINETUNED_FILENAME if use_finetuned else RecognizerAdapter.DEFAULT_FILENAME
    rec_path = _resolve_model_file([
        Path("backend/models") / rec_primary,
        Path("models") / rec_primary,
        backend_root / "models" / rec_primary,
        Path("/app/models") / rec_primary,
        Path("backend/models") / RecognizerAdapter.DEFAULT_FILENAME,
        Path("models") / RecognizerAdapter.DEFAULT_FILENAME,
        backend_root / "models" / RecognizerAdapter.DEFAULT_FILENAME,
        Path("/app/models") / RecognizerAdapter.DEFAULT_FILENAME,
    ])

    det_stat = det_path.stat() if det_path and det_path.is_file() else None
    rec_stat = rec_path.stat() if rec_path and rec_path.is_file() else None
    cache_key = (
        det_path.name if det_path else "",
        det_stat.st_mtime if det_stat else None,
        det_stat.st_size if det_stat else None,
        rec_path.name if rec_path else "",
        rec_stat.st_mtime if rec_stat else None,
        rec_stat.st_size if rec_stat else None,
    )

    with _CACHE_LOCK:
        if _CACHED_MODEL_STATE is not None and _CACHED_MODEL_STATE[0] == cache_key:
            return dict(_CACHED_MODEL_STATE[1])

        result: Dict[str, Any] = {
            "yunet_verified": False,
            "sface_verified": False,
            "runtime_ready": False,
            "recognizer_artifact": rec_path.name if rec_path else None,
            "recognizer_namespace": None,
            "is_finetuned": bool(rec_path and "finetuned" in rec_path.name.lower()),
            "error": None,
        }

        if not det_path or not det_path.is_file():
            result["error"] = "Detector ONNX artifact unavailable"
            _CACHED_MODEL_STATE = (cache_key, dict(result))
            return result

        if not rec_path or not rec_path.is_file():
            result["error"] = "Recognizer ONNX artifact unavailable"
            _CACHED_MODEL_STATE = (cache_key, dict(result))
            return result

        det_sha = _compute_file_sha256(det_path)
        rec_sha = _compute_file_sha256(rec_path)

        result["detector_hash"] = det_sha
        result["recognizer_hash"] = rec_sha
        result["yunet_verified"] = (det_sha == DetectorAdapter.MODEL_HASH)
        result["sface_verified"] = (rec_sha in RecognizerAdapter.APPROVED_HASHES)
        if result["sface_verified"]:
            result["recognizer_namespace"] = RecognizerAdapter.APPROVED_HASHES[rec_sha]

        if not result["yunet_verified"]:
            result["error"] = "Detector SHA-256 verification failed"
        elif not result["sface_verified"]:
            result["error"] = "Recognizer SHA-256 verification failed"

        result["runtime_ready"] = bool(result["yunet_verified"] and result["sface_verified"])
        _CACHED_MODEL_STATE = (cache_key, dict(result))
        return result


def _get_storage_disk_free_mb() -> Optional[int]:
    """Returns real available disk space in megabytes for STORAGE_DIR without synthetic defaults."""
    import shutil
    try:
        storage_path = Path(settings.STORAGE_DIR)
        storage_path.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(storage_path)
        return int(usage.free // (1024 * 1024))
    except OSError:
        return None


def _check_storage_ready() -> Tuple[bool, str]:
    """Verifies explicitly selected storage provider (local volume vs Cloudinary) with fail-closed semantics."""
    if settings.IMAGE_STORAGE_PROVIDER == "cloudinary":
        if settings.resolved_cloudinary_credentials():
            return True, "CLOUDINARY_CONFIGURED"
        if settings.ENVIRONMENT in ("production", "staging"):
            return False, "CLOUDINARY_UNCONFIGURED"
        # Dev/test falls through to local shared storage check when Cloudinary credentials are omitted

    try:
        free_mb = _get_storage_disk_free_mb()
        if free_mb is not None and free_mb < 100:
            return False, "STORAGE_DISK_CRITICAL"
        storage_path = Path(settings.STORAGE_DIR)
        storage_path.mkdir(parents=True, exist_ok=True)
        probe_file = storage_path / ".readiness_probe"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink(missing_ok=True)
        return True, "LOCAL_STORAGE_WRITABLE"
    except OSError as exc:
        logger.error("Storage readiness probe failed: %s", exc)
        return False, "STORAGE_UNAVAILABLE"


def _registry_approvals(db: Session, models: dict) -> tuple[bool, bool]:
    expected = {"DETECTION": models.get("detector_hash"), "RECOGNITION": models.get("recognizer_hash")}
    approved = set(db.execute(select(ModelArtifact.task, ModelArtifact.sha256_hash).where(
        ModelArtifact.approval_status == "APPROVED",
        ModelArtifact.sha256_hash.in_(expected.values()),
    )).all())
    return (
        ("DETECTION", expected["DETECTION"]) in approved,
        ("RECOGNITION", expected["RECOGNITION"]) in approved,
    )


def _query_worker_status(db: Session, models: dict) -> Dict[str, Any]:
    """Queries persistent worker heartbeat table and detects missing or stale workers."""
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=_HEARTBEAT_STALE_SECONDS)
        compatible = (
            (WorkerHeartbeat.status == "ACTIVE")
            & (WorkerHeartbeat.last_heartbeat_at >= cutoff)
            & WorkerHeartbeat.models_verified.is_(True)
            & (WorkerHeartbeat.detector_hash == models.get("detector_hash", ""))
            & (WorkerHeartbeat.recognizer_hash == models.get("recognizer_hash", ""))
        )
        latest = db.execute(
            select(WorkerHeartbeat).order_by(
                case((compatible, 1), else_=0).desc(), WorkerHeartbeat.last_heartbeat_at.desc()
            ).limit(1)
        ).scalar_one_or_none()
        if not latest:
            return {"status": "MISSING", "alive": False, "stale": True, "models_verified": False}

        hb_time = latest.last_heartbeat_at
        if hb_time.tzinfo is None:
            hb_time = hb_time.replace(tzinfo=timezone.utc)
        age_seconds = (datetime.now(timezone.utc) - hb_time).total_seconds()
        is_stale = age_seconds > _HEARTBEAT_STALE_SECONDS
        models_match = (
            bool(latest.models_verified and latest.detector_hash and latest.recognizer_hash)
            and latest.detector_hash == models.get("detector_hash")
            and latest.recognizer_hash == models.get("recognizer_hash")
        )
        is_alive = latest.status == "ACTIVE" and not is_stale and models_match
        status_label = latest.status
        if is_stale:
            status_label = "STALE"
        elif latest.status == "ACTIVE" and not models_match:
            status_label = "MODEL_MISMATCH"
        return {
            "status": status_label,
            "alive": is_alive,
            "stale": is_stale,
            "age_seconds": round(max(0.0, age_seconds), 2),
            "models_verified": bool(latest.models_verified),
        }
    except SQLAlchemyError as exc:
        logger.warning("Worker heartbeat table probe failed: %s", exc)
        return {"status": "UNAVAILABLE", "alive": False, "stale": True, "models_verified": False}


@router.get("/liveness", response_model=ResponseEnvelope[dict])
def liveness_probe():
    """Lightweight check confirming API server process is alive."""
    return ResponseEnvelope(
        data={"status": "ALIVE", "service": "FRS Control Plane"},
        correlation_id="liveness-check",
    )


@router.get("/readiness", response_model=ResponseEnvelope[dict])
def readiness_probe(db: Session = Depends(get_db)):
    """
    Truthful readiness probe:
    Verifies database connectivity, approved model registry rows, cached ONNX model hashes,
    storage availability, and active worker heartbeats. Fails closed with HTTP 503.
    """
    try:
        db.execute(text("SELECT 1"))
        db_ready = True
    except SQLAlchemyError as exc:
        logger.error("Database connectivity readiness failure: %s", exc)
        db_ready = False

    if not db_ready:
        payload = ResponseEnvelope(
            data={
                "status": "DEGRADED",
                "api_status": "READY",
                "database": "DISCONNECTED",
                "worker_queue": "UNAVAILABLE",
                "storage": "UNKNOWN",
                "model_registry": {"detector_approved": False, "recognizer_approved": False},
                "models_runtime": {"runtime_ready": False},
            },
            correlation_id="readiness-check",
        )
        return Response(
            content=payload.model_dump_json(),
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            media_type="application/json",
        )

    # Fail closed on ModelArtifact registry query failure (never default to True)
    models_verified = _verify_models_cached()
    detector_approved = False
    recognizer_approved = False
    try:
        detector_approved, recognizer_approved = _registry_approvals(db, models_verified)
    except SQLAlchemyError as exc:
        logger.error("Model registry DB check failed (failing closed): %s", exc)
        detector_approved = False
        recognizer_approved = False

    worker_state = _query_worker_status(db, models_verified)
    storage_ok, storage_mode = _check_storage_ready()
    storage_free_mb = _get_storage_disk_free_mb()

    strict_prod = settings.ENVIRONMENT in ("production", "staging")
    is_system_ready = bool(
        db_ready
        and models_verified["runtime_ready"]
        and storage_ok
        and (
            (worker_state["alive"] and detector_approved and recognizer_approved)
            if strict_prod
            else True
        )
    )

    data = {
        "status": "READY" if is_system_ready else "DEGRADED",
        "api_status": "READY",
        "database": "CONNECTED",
        "worker_queue": worker_state["status"],
        "worker_heartbeat": worker_state,
        "storage": storage_mode,
        "storage_free_mb": storage_free_mb,
        "model_registry": {
            "detector_approved": detector_approved,
            "recognizer_approved": recognizer_approved,
        },
        "models_runtime": models_verified,
        "features": {
            "photo_capture_enabled": bool(settings.PHOTO_CAPTURE_ENABLED),
            "class_pack_signer_configured": bool(
                (os.getenv("CLASS_PACK_SIGNING_PRIVATE_KEY_PEM") or "").strip() or not strict_prod
            ),
            "receipt_signing_key_configured": bool(
                settings.RECEIPT_SIGNING_KEY.get_secret_value().strip() or not strict_prod
            ),
        },
    }

    if not is_system_ready:
        return Response(
            content=ResponseEnvelope(data=data, correlation_id="readiness-check").model_dump_json(),
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            media_type="application/json",
        )

    return ResponseEnvelope(
        data=data,
        correlation_id="readiness-check",
    )


@router.get("/metrics", response_class=PlainTextResponse)
def prometheus_metrics(db: Session = Depends(get_db)):
    """Real Prometheus metrics observed directly from PostgreSQL state, heartbeats, and outbox queue."""
    uptime = time.time() - _START_TIME

    db_status = 0
    worker_status = 0
    registry_status = 0
    pending_jobs = 0
    dead_letter_jobs = 0
    pending_outbox = 0

    try:
        db.execute(text("SELECT 1"))
        db_status = 1

        models = _verify_models_cached()
        worker_state = _query_worker_status(db, models)
        worker_status = 1 if worker_state["alive"] else 0

        detector_ok, recognizer_ok = _registry_approvals(db, models)
        registry_status = int(detector_ok and recognizer_ok and models["runtime_ready"])

        pending_jobs = db.execute(
            select(func.count(VisionJob.id)).where(
                VisionJob.status.in_([JobState.PENDING, JobState.LEASED, JobState.RUNNING])
            )
        ).scalar() or 0
        dead_letter_jobs = db.execute(
            select(func.count(VisionJob.id)).where(VisionJob.status == JobState.TERMINAL_FAILURE)
        ).scalar() or 0
        pending_outbox = db.execute(
            select(func.count(OutboxEvent.id)).where(OutboxEvent.is_published == False)
        ).scalar() or 0
    except SQLAlchemyError as exc:
        logger.warning("Prometheus metrics DB observation error: %s", exc)

    storage_ok, _ = _check_storage_ready()
    storage_status = 1 if storage_ok else 0
    storage_free_mb = _get_storage_disk_free_mb()

    lines = [
        "# HELP frs_uptime_seconds Total seconds elapsed since control plane process start.",
        "# TYPE frs_uptime_seconds gauge",
        f"frs_uptime_seconds {uptime:.2f}",
        "",
        "# HELP frs_service_status Observed indicator for service components (1 = healthy, 0 = unhealthy).",
        "# TYPE frs_service_status gauge",
        'frs_service_status{component="control_plane"} 1',
        f'frs_service_status{{component="database"}} {db_status}',
        f'frs_service_status{{component="worker_queue"}} {worker_status}',
        f'frs_service_status{{component="model_registry"}} {registry_status}',
        f'frs_service_status{{component="storage"}} {storage_status}',
        "",
        "# HELP frs_storage_free_megabytes Measured free disk space on STORAGE_DIR in megabytes (-1 if unavailable).",
        "# TYPE frs_storage_free_megabytes gauge",
        f"frs_storage_free_megabytes {storage_free_mb if storage_free_mb is not None else -1}",
        "",
        "# HELP frs_vision_queue_pending_jobs Current count of pending/active jobs in vision_jobs.",
        "# TYPE frs_vision_queue_pending_jobs gauge",
        f"frs_vision_queue_pending_jobs {pending_jobs}",
        "",
        "# HELP frs_vision_queue_dead_letter_jobs Current count of terminal failure poison-pill jobs in dead-letter queue.",
        "# TYPE frs_vision_queue_dead_letter_jobs gauge",
        f"frs_vision_queue_dead_letter_jobs {dead_letter_jobs}",
        "",
        "# HELP frs_outbox_pending_events Current unpublished events awaiting relay dispatch.",
        "# TYPE frs_outbox_pending_events gauge",
        f"frs_outbox_pending_events {pending_outbox}",
        "",
        "# HELP frs_active_sse_subscribers Connected real-time SSE subscribers.",
        "# TYPE frs_active_sse_subscribers gauge",
        f"frs_active_sse_subscribers {broadcaster.subscriber_count}",
        "",
    ]

    # Circuit breaker states (0 = CLOSED, 1 = OPEN, 2 = HALF_OPEN)
    state_map = {"CLOSED": 0, "OPEN": 1, "HALF_OPEN": 2}
    cb_status = get_all_circuit_breakers()
    if cb_status:
        lines.append("# HELP frs_circuit_breaker_state Circuit breaker status (0=CLOSED, 1=OPEN, 2=HALF_OPEN).")
        lines.append("# TYPE frs_circuit_breaker_state gauge")
        for cb_name, cb_info in cb_status.items():
            st_val = state_map.get(cb_info["state"], 0)
            lines.append(f'frs_circuit_breaker_state{{name="{cb_name}"}} {st_val}')
        lines.append("")

    # SLO remaining error budgets
    slo_data = slo_registry.get_all_slos()
    lines.append("# HELP frs_slo_budget_remaining_percent Remaining error budget percentage for registered SLOs.")
    lines.append("# TYPE frs_slo_budget_remaining_percent gauge")
    for obj in slo_data["objectives"]:
        rem = obj["remaining_budget_percentage"]
        val_str = f"{rem:.2f}" if rem is not None else "NaN"
        lines.append(f'frs_slo_budget_remaining_percent{{slo="{obj["id"]}"}} {val_str}')
    lines.append("")

    return "\n".join(lines)


# Staff roles permitted to read operational telemetry. Students (and anonymous
# callers) must not enumerate SLO burn-down or downstream breaker state; the
# admin console BFF and the mobile developer portal both call these WITH a
# staff Bearer token, so gating on staff roles breaks neither. (/metrics stays
# unauthenticated for Prometheus scrapers but is now rate-limited — see
# core/rate_limiter.py — and should additionally be network-restricted at the
# Caddy/host layer in production.)
_TELEMETRY_ROLES = [
    UserRole.SUPER_ADMIN,
    UserRole.ADMIN,
    UserRole.SUB_ADMIN,
    UserRole.FACULTY,
    UserRole.DEVELOPER,
]


@router.get("/slos", response_model=ResponseEnvelope[dict])
def get_slos_and_error_budgets(
    current_user: User = Depends(require_roles(_TELEMETRY_ROLES)),
):
    """Returns authoritative SLI, SLO performance tracking, and error budget accounting (staff only)."""
    _ = current_user
    return ResponseEnvelope(
        data=slo_registry.get_all_slos(),
        correlation_id="slo-evaluation",
    )


@router.get("/circuit-breakers", response_model=ResponseEnvelope[dict])
def get_circuit_breakers_status(
    current_user: User = Depends(require_roles(_TELEMETRY_ROLES)),
):
    """Returns runtime status and trip counters for all downstream circuit breakers (staff only)."""
    _ = current_user
    return ResponseEnvelope(
        data=get_all_circuit_breakers(),
        correlation_id="circuit-breakers-check",
    )


@router.get("/queue/dead-letter", response_model=ResponseEnvelope[list])
def get_dead_letter_queue(
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.SUPER_ADMIN, UserRole.ADMIN])),
):
    """Inspects poison-pill jobs quarantined in the dead-letter queue (authenticated operators only, sanitized errors)."""
    import re
    safe_limit = max(1, min(200, limit))
    safe_offset = max(0, offset)
    jobs = QueueService.get_dead_letter_jobs(db, limit=safe_limit, offset=safe_offset)

    def _sanitize_error(raw_err: Optional[str]) -> str:
        if not raw_err:
            return "Terminal processing failure"
        # Strip file paths, stack traces, and SQL fragments
        cleaned = re.sub(r"([A-Za-z]:\\|/)[^\s:;\"']+", "[REDACTED_PATH]", str(raw_err))
        cleaned = cleaned.splitlines()[0][:180]
        return cleaned

    serialized = [
        {
            "id": j.id,
            "session_id": j.session_id,
            "frame_id": j.frame_id,
            "attempt_count": j.attempt_count,
            "max_attempts": j.max_attempts,
            "error_message": _sanitize_error(j.error_message),
            "created_at": j.created_at.isoformat() if j.created_at else None,
            "updated_at": j.updated_at.isoformat() if j.updated_at else None,
        }
        for j in jobs
    ]
    return ResponseEnvelope(
        data=serialized,
        correlation_id="dead-letter-inspection",
    )


@router.post("/queue/dead-letter/{job_id}/retry", response_model=ResponseEnvelope[dict])
def retry_dead_letter_job(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([UserRole.SUPER_ADMIN, UserRole.ADMIN])),
):
    """Re-enqueues a terminal failure dead-letter job for fresh worker processing."""
    from fastapi import HTTPException
    try:
        requeued = QueueService.retry_dead_letter_job(db, job_id)
        db.commit()
        return ResponseEnvelope(
            data={"job_id": requeued.id, "status": requeued.status.value, "attempt_count": requeued.attempt_count},
            correlation_id=f"dlq-retry-{job_id}",
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

