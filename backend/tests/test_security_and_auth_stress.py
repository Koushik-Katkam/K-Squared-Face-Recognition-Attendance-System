"""
K² FRS — High-Load Security, Rate-Limiter, Login Context & Class Pack Stress Suite.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
import pytest
from unittest.mock import MagicMock

from app.core.rate_limiter import SlidingWindowRateLimiter
from app.core.slo import SLORegistry
from app.domain.enums import EnrollmentStatus
from app.domain.models.student import BiometricConsentRevision, Enrollment, EnrollmentProfile, Student
from app.services.academic_service import AcademicService
from app.services.auth_service import _login_lookup
from app.services.consent_service import record_consent
from app.services.model_registry_service import ModelRegistryService
from app.worker.adapters.recognizer_adapter import RecognizerAdapter


def test_login_lookup_resets_rls_config_even_on_exception():
    """Verify cleanup after yield runs on early exception exit (prevents credential scope leak)."""
    db = MagicMock()
    db.get_bind.return_value.dialect.name = "postgresql"

    with pytest.raises(RuntimeError, match="lookup failure"):
        with _login_lookup(db, email="faculty@kucet.ac.in", firebase_uid="uid-123"):
            raise RuntimeError("lookup failure")

    # Expect both setup set_config AND cleanup reset set_config to empty strings
    assert db.execute.call_count == 2
    cleanup_params = db.execute.call_args_list[1].args[1]
    assert cleanup_params == {"email": "", "uid": ""}


def test_rate_limiter_concurrent_saturation_and_isolation_stress():
    """Hammer sliding-window rate limiter across 50 IPs concurrently without cross-IP interference."""
    limiter = SlidingWindowRateLimiter(requests_per_minute=20, burst_limit=5)

    def probe_ip(ip_idx: int) -> tuple[int, int]:
        ip = f"10.20.{ip_idx // 250}.{(ip_idx % 250) + 1}"
        allowed = 0
        blocked = 0
        for _ in range(12):
            is_limited, retry_after = limiter.is_rate_limited(ip)
            if is_limited:
                assert retry_after >= 1
                blocked += 1
            else:
                allowed += 1
        return allowed, blocked

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(probe_ip, range(50)))

    assert len(results) == 50
    for allowed, blocked in results:
        assert allowed == 5
        assert blocked == 7


def test_slo_registry_high_volume_error_budget_stress():
    """Exercise SLO error budget tracking over 5,000 events across strict and budgeted objectives."""
    registry = SLORegistry()
    # api_availability allows 0.1% bad -> 5 bad out of 5,000 is exactly on budget
    for idx in range(5000):
        registry.record_event("api_availability", is_bad=(idx < 5))
    slo = registry.get_slo("api_availability")
    assert slo is not None
    assert slo["total_events"] == 5000
    assert slo["bad_events"] == 5
    assert slo["is_breached"] is False

    # 1 extra bad event breaches the budget
    registry.record_event("api_availability", is_bad=True)
    breached = registry.get_slo("api_availability")
    assert breached is not None
    assert breached["is_breached"] is True


def test_class_pack_large_roster_consent_and_provenance_stress(db_session, seed_data):
    """Build a 150-student class pack mixing valid consent, withdrawn consent, and unverified profiles."""
    db = db_session
    admin = seed_data["admin_user"]
    dept = seed_data["department"]
    cohort = seed_data["cohort1"]
    offering = seed_data["offering"]
    ModelRegistryService.seed_default_registry(db)

    unit_vec = [1.0] + [0.0] * 127
    created_students = []
    for idx in range(150):
        stu = Student(
            roll_number=f"22567T{idx:04d}",
            full_name=f"Stress Student {idx}",
            cohort_id=cohort.id,
        )
        db.add(stu)
        created_students.append(stu)
    db.flush()

    for idx, stu in enumerate(created_students):
        db.add(
            Enrollment(
                student_id=stu.id,
                offering_id=offering.id,
                status=EnrollmentStatus.ACTIVE,
                effective_start=date.today(),
            )
        )
        consent_active = (idx % 3) != 0
        record_consent(db, stu.id, True, admin.id, "STRESS_ENROLLMENT")
        if not consent_active:
            record_consent(db, stu.id, False, admin.id, "STRESS_WITHDRAWAL")

        # Mix verified valid profiles with wrong-dimension and unverified vectors
        provenance_ok = (idx % 5) != 0
        dim = 128 if (idx % 7) != 0 else 512
        db.add(
            EnrollmentProfile(
                student_id=stu.id,
                profile_version=1,
                model_artifact_id=RecognizerAdapter.DEFAULT_MODEL_HASH,
                embedding_namespace=RecognizerAdapter.DEFAULT_NAMESPACE,
                embedding_dimension=dim,
                vector_data=unit_vec if dim == 128 else [1.0] * 512,
                provenance_verified=provenance_ok,
            )
        )
    db.flush()

    pack = AcademicService.get_offering_class_pack(db, offering.id, admin)
    assert len(pack["students"]) >= 150
    by_roll = {entry["roll_number"]: entry for entry in pack["students"]}

    expected_with_embeddings = 0
    for idx in range(150):
        entry = by_roll[f"22567T{idx:04d}"]
        consent_active = (idx % 3) != 0
        provenance_ok = (idx % 5) != 0
        dim_ok = (idx % 7) != 0
        if consent_active and provenance_ok and dim_ok:
            expected_with_embeddings += 1
            assert RecognizerAdapter.DEFAULT_NAMESPACE in entry["embeddings"]
        else:
            assert entry["embeddings"] == {}
        assert entry["biometric_consent_active"] is consent_active

    assert pack["embeddings_count"] == expected_with_embeddings
