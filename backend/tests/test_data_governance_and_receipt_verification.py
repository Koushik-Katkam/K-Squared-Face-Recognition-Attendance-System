"""
K² FRS — Data Governance, Biometric Privacy, Retention Purge & Cryptographic Receipt Verification Tests.
Verifies:
1. Server-side HMAC-SHA256 receipt signing and cryptographic tamper verification.
2. Ephemeral raw frame retention purging with physical file wiping and audit event emission.
3. Student biometric consent management and non-biometric manual roll-call routing.
4. Institutional governance compliance telemetry.
"""

from datetime import datetime, timezone, timedelta
import os
import tempfile
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.errors import PermissionDeniedError, ResourceNotFoundError, BusinessRuleViolationError
from app.domain.enums import SessionState, AttendanceStatus, UnitStatus, AuditAction, UserRole, EnrollmentSubmissionStatus, StudentLifecycleStatus, BiometricDeletionStatus
from app.domain.models.academic import User, Faculty, Cohort
from app.domain.models.session import AttendanceSession, AttendanceUnit, RosterSnapshot, SnapshotStudentItem
from app.domain.models.capture import CaptureBatch, Frame
from app.domain.models.student import Student, EnrollmentProfile, EnrollmentSubmission, BiometricDeletionRecord
from app.domain.models.attendance import AttendanceRecord
from app.domain.models.audit import CommitReceipt, AuditEvent
from app.schemas.attendance import AttendanceCommitRequest, StudentUnitDecision
from app.schemas.governance import PurgeRequest, ConsentToggleRequest
from app.services.commit_service import CommitService
from app.services.governance_service import GovernanceService
from app.services.review_service import ReviewService


def test_cryptographic_receipt_hmac_signing_and_tamper_verification(db_session: Session, seed_data):
    """
    Verifies that attendance commits produce HMAC-SHA256 anchored receipts,
    and verify_session_receipt detects tampering with signatures or ledger row counts.
    """
    faculty = seed_data["faculty"]
    fac_user = seed_data["faculty_user"]
    students = seed_data["students"]
    offering = seed_data["offering"]

    session = AttendanceSession(
        offering_id=offering.id,
        faculty_id=faculty.id,
        state=SessionState.IN_REVIEW,
        planned_units=1,
    )
    db_session.add(session)
    db_session.flush()

    u1 = AttendanceUnit(session_id=session.id, unit_index=1, is_conducted=True, status=UnitStatus.PENDING)
    db_session.add(u1)
    db_session.flush()

    snapshot = RosterSnapshot(session_id=session.id, snapshot_version=1, total_eligible_students=len(students))
    db_session.add(snapshot)
    db_session.flush()

    for s in students:
        item = SnapshotStudentItem(
            snapshot_id=snapshot.id,
            student_id=s.id,
            roll_number=s.roll_number,
            full_name=s.full_name,
            cohort_id=s.cohort_id,
        )
        db_session.add(item)
    db_session.flush()

    decisions = [
        StudentUnitDecision(student_id=students[0].id, unit_index=1, status=AttendanceStatus.PRESENT_CONFIRMED),
        StudentUnitDecision(student_id=students[1].id, unit_index=1, status=AttendanceStatus.PRESENT_CONFIRMED),
        StudentUnitDecision(student_id=students[2].id, unit_index=1, status=AttendanceStatus.ABSENT_CONFIRMED),
    ]

    commit_req = AttendanceCommitRequest(
        idempotency_key="idemp_hmac_receipt_001",
        conducted_unit_indices=[1],
        decisions=decisions,
    )

    receipt = CommitService.commit_session_attendance(
        db=db_session,
        session_id=session.id,
        user_id=fac_user.id,
        faculty_id=faculty.id,
        request=commit_req,
        correlation_id="corr-hmac-01",
    )

    assert receipt is not None
    assert receipt.receipt_hash is not None
    assert len(receipt.receipt_hash) == 64

    # 1. Genuine Verification Check -> Valid
    verify_result = CommitService.verify_session_receipt(
        db=db_session,
        session_id=session.id,
        user=fac_user,
    )
    assert verify_result.is_valid is True
    assert verify_result.signature_verified is True
    assert verify_result.ledger_records_matched is True
    assert verify_result.total_present_records == 2
    assert verify_result.total_absent_records == 1

    # 2. Tamper Test 1: Signature corruption detected
    original_hash = receipt.receipt_hash
    receipt.receipt_hash = "f" * 64
    db_session.flush()

    tampered_sig_result = CommitService.verify_session_receipt(
        db=db_session,
        session_id=session.id,
        user=fac_user,
    )
    assert tampered_sig_result.is_valid is False
    assert tampered_sig_result.signature_verified is False

    # Restore signature
    receipt.receipt_hash = original_hash
    db_session.flush()

    # 3. Tamper Test 2: Row discrepancy detected (tampering with underlying ledger)
    fake_rec = AttendanceRecord(
        session_id=session.id,
        unit_id=u1.id,
        student_id="extra_injected_student",
        status=AttendanceStatus.PRESENT_CONFIRMED,
        finalized_by_user_id=fac_user.id,
        reason_code="UNAUTHORIZED_INJECTION",
    )
    db_session.add(fake_rec)
    db_session.flush()

    tampered_row_result = CommitService.verify_session_receipt(
        db=db_session,
        session_id=session.id,
        user=fac_user,
    )
    assert tampered_row_result.is_valid is False
    assert tampered_row_result.ledger_records_matched is False


def test_ephemeral_raw_frame_retention_and_purging(db_session: Session, seed_data):
    """
    Verifies that raw photo frames on disk are physically unlinked and
    marked PURGED post-finalization, emitting DATA_PURGE_EXECUTED audit event.
    """
    faculty = seed_data["faculty"]
    fac_user = seed_data["faculty_user"]
    admin_user = seed_data["admin_user"]
    offering = seed_data["offering"]

    session = AttendanceSession(
        offering_id=offering.id,
        faculty_id=faculty.id,
        state=SessionState.FINALIZED,
        planned_units=1,
        finalized_at=datetime.now(timezone.utc) - timedelta(days=10),  # 10 days ago (past 7-day retention)
    )
    db_session.add(session)
    db_session.flush()

    batch = CaptureBatch(session_id=session.id)
    db_session.add(batch)
    db_session.flush()

    # Create temporary dummy image file strictly inside configured settings.STORAGE_DIR (NEW-55)
    from app.core.config import settings
    os.makedirs(settings.STORAGE_DIR, exist_ok=True)
    dummy_frame_path = os.path.join(settings.STORAGE_DIR, f"test_purge_frame_{session.id}.jpg")
    with open(dummy_frame_path, "wb") as f:
        f.write(b"RAW_CLASSROOM_PIXEL_DATA_TO_BE_PURGED_2026")
    assert os.path.exists(dummy_frame_path)

    # Also test that a frame stored outside STORAGE_DIR (in system temp dir) is safely blocked
    outside_path = os.path.join(tempfile.gettempdir(), f"outside_frame_{session.id}.jpg")
    with open(outside_path, "wb") as f:
        f.write(b"OUTSIDE_ROOT_MUST_NOT_UNLINK")
    outside_frame = Frame(
        batch_id=batch.id,
        frame_index=2,
        content_sha256="sha256_outside_root_frame_02",
        width=1920,
        height=1080,
        storage_path=outside_path,
        status="PROCESSED",
    )
    db_session.add(outside_frame)

    frame = Frame(
        batch_id=batch.id,
        frame_index=1,
        content_sha256="sha256_purge_test_frame_01",
        width=1920,
        height=1080,
        storage_path=dummy_frame_path,
        status="PROCESSED",
    )
    db_session.add(frame)
    db_session.flush()

    # 1. Non-admin cannot execute purge -> PermissionDeniedError
    with pytest.raises(PermissionDeniedError):
        GovernanceService.purge_raw_frames(
            db=db_session,
            request=PurgeRequest(retention_days=7),
            user=fac_user,
            correlation_id="corr-purge-err",
        )

    # 2. Admin executes purge -> physical file unlinked, frame marked PURGED
    purge_resp = GovernanceService.purge_raw_frames(
        db=db_session,
        request=PurgeRequest(retention_days=7),
        user=admin_user,
        correlation_id="corr-purge-ok",
    )

    assert purge_resp.purged_frames_count >= 1
    assert purge_resp.freed_bytes > 0
    assert not os.path.exists(dummy_frame_path)  # File removed from disk
    assert os.path.exists(outside_path)  # Outside STORAGE_DIR must NOT be unlinked
    os.unlink(outside_path)

    db_session.refresh(frame)
    db_session.refresh(outside_frame)
    assert frame.status == "PURGED"
    assert frame.storage_path.startswith("[PURGED_AT_")
    assert outside_frame.status == "DELETION_FAILED"

    # 3. Verify append-only AuditEvent logged
    audit = db_session.get(AuditEvent, purge_resp.audit_event_id)
    assert audit is not None
    assert audit.action == AuditAction.DATA_PURGE_EXECUTED
    assert audit.actor_id == admin_user.id
    assert audit.after_state["freed_bytes"] == purge_resp.freed_bytes


def test_student_biometric_consent_and_non_biometric_fallback(db_session: Session, seed_data):
    """
    Verifies that revoking biometric consent deactivates enrollment profile,
    and ReviewService routes the student to non-biometric manual roll-call.
    """
    faculty = seed_data["faculty"]
    students = seed_data["students"]
    admin_user = seed_data["admin_user"]
    offering = seed_data["offering"]

    target_student = students[0]

    # Create active biometric enrollment profile for student
    profile = EnrollmentProfile(
        student_id=target_student.id,
        model_artifact_id="sface_onnx_hash",
        embedding_namespace="sface_128d_v1",
        embedding_dimension=128,
        vector_data=[0.1] * 128,
        profile_version=1,
        is_active=True,
    )
    db_session.add(profile)
    db_session.flush()

    # Create session with target student
    session = AttendanceSession(
        offering_id=offering.id,
        faculty_id=faculty.id,
        state=SessionState.IN_REVIEW,
        planned_units=1,
    )
    db_session.add(session)
    db_session.flush()

    snapshot = RosterSnapshot(session_id=session.id, snapshot_version=1, total_eligible_students=1)
    db_session.add(snapshot)
    db_session.flush()

    item = SnapshotStudentItem(
        snapshot_id=snapshot.id,
        student_id=target_student.id,
        roll_number=target_student.roll_number,
        full_name=target_student.full_name,
        cohort_id=target_student.cohort_id,
    )
    db_session.add(item)
    db_session.flush()

    # Action 1: Deactivate biometric consent (student opts for non-biometric alternative)
    consent_resp = GovernanceService.toggle_student_biometric_consent(
        db=db_session,
        request=ConsentToggleRequest(
            student_id=target_student.id,
            consent_active=False,
            reason="Student requested alternative non-biometric roll-call procedure.",
        ),
        user=admin_user,
        correlation_id="corr-consent-01",
    )
    assert consent_resp.biometric_consent_active is False
    assert consent_resp.alternative_roll_call_required is True

    db_session.refresh(profile)
    assert profile.is_active is False

    # Action 2: Review proposals routes student to explicit non-biometric alternative
    proposal_resp = ReviewService.generate_session_proposal(db=db_session, session_id=session.id)
    cand = proposal_resp.candidates[0]
    assert cand.student_id == target_student.id
    assert cand.proposal_status is None
    assert cand.evidence_state.value == "UNKNOWN"
    assert cand.requires_manual_attention is True
    assert "NON_BIOMETRIC_ALTERNATIVE_REQUIRED" in cand.uncertainty_reason

    # Action 3: Governance summary reflects consent metrics
    summary = GovernanceService.get_governance_summary(db=db_session)
    assert summary.total_students >= 1
    assert summary.students_withheld_consent >= 1


def test_kucet_institutional_seeder_and_consent_invariants(db_session: Session):
    """
    Verifies that seed_kucet_institutional_data:
    1. Populates official KUCET departments, faculty, subjects, and student cohorts.
    2. Seeds approved OpenCV Zoo models and institutional policy.
    3. Respects DPDP Act consent: student 00622504 (Ch. Rahul) has is_active=False.
    4. Guarantees complete idempotency on repeated execution.
    """
    from app.seeds.kucet_seed import seed_kucet_institutional_data
    from app.domain.models.model_registry import ModelArtifact, PolicyVersion

    res1 = seed_kucet_institutional_data(db_session)
    assert res1["departments"] == 7
    assert res1["faculty"] == 8
    assert res1["subjects"] == 7
    assert res1["students"] == 8
    assert res1["profiles_active"] == 7
    assert res1["profiles_withheld"] == 1

    # Verify student 00622504 withheld consent
    rahul = db_session.execute(select(Student).where(Student.roll_number == "00622504")).scalar_one()
    rahul_profile = db_session.execute(
        select(EnrollmentProfile).where(EnrollmentProfile.student_id == rahul.id)
    ).scalar_one()
    assert rahul_profile.is_active is False
    assert rahul_profile.embedding_dimension == 128
    assert len(rahul_profile.vector_data) == 128

    # Verify student 00622501 active consent
    koushik = db_session.execute(select(Student).where(Student.roll_number == "00622501")).scalar_one()
    koushik_profile = db_session.execute(
        select(EnrollmentProfile).where(EnrollmentProfile.student_id == koushik.id)
    ).scalar_one()
    assert koushik_profile.is_active is True

    # Verify models and policy seeded
    policy = db_session.get(PolicyVersion, "policy_kucet_k2_default")
    assert policy is not None
    assert policy.is_active is True

    # Verify idempotency
    res2 = seed_kucet_institutional_data(db_session)
    assert res2["departments"] == 0
    assert res2["faculty"] == 0
    assert res2["subjects"] == 0
    assert res2["students"] == 0
    assert res2["profiles_active"] == 0
    assert res2["profiles_withheld"] == 0


def test_governance_hierarchical_permissions_and_student_self_consent(db_session: Session, seed_data):
    """
    Verifies that:
    1. SUPER_ADMIN and DEVELOPER roles can trigger frame purges.
    2. STUDENTS can manage their own biometric consent.
    3. Cross-student consent tampering is rejected with STUDENT_OWNERSHIP_REQUIRED.
    4. Unauthorized roles are rejected.
    """
    students = seed_data["students"]
    target_student = students[0]
    other_student = students[1]

    target_student.institutional_email = "aarav@kucet.ac.in"
    other_student.institutional_email = "diya@kucet.ac.in"
    db_session.flush()

    super_admin = User(
        email="superadmin.gov@kucet.edu",
        hashed_password="dummy_hash_super",
        role=UserRole.SUPER_ADMIN,
        is_active=True,
    )
    dev_user = User(
        email="dev.gov@kucet.edu",
        hashed_password="dummy_hash_dev",
        role=UserRole.DEVELOPER,
        is_active=True,
    )
    student_user = User(
        email=target_student.institutional_email,
        hashed_password="dummy_hash_student",
        role=UserRole.STUDENT,
        is_active=True,
    )
    intruder_student = User(
        email="intruder@kucet.edu",
        hashed_password="dummy_hash_intruder",
        role=UserRole.STUDENT,
        is_active=True,
    )
    db_session.add_all([super_admin, dev_user, student_user, intruder_student])
    db_session.flush()

    # 1. Purge permission check: SUPER_ADMIN allowed; developer denied
    # (will return empty purge response when no finalized frames exist, but must NOT raise PermissionDeniedError)
    resp_super = GovernanceService.purge_raw_frames(
        db=db_session,
        request=PurgeRequest(retention_days=30),
        user=super_admin,
        correlation_id="corr-super-purge",
    )
    assert resp_super is not None

    with pytest.raises(PermissionDeniedError):
        GovernanceService.purge_raw_frames(
            db=db_session, request=PurgeRequest(retention_days=30),
            user=dev_user, correlation_id="corr-dev-purge",
        )

    # Student cannot purge raw frames
    with pytest.raises(PermissionDeniedError) as exc_purge:
        GovernanceService.purge_raw_frames(
            db=db_session,
            request=PurgeRequest(retention_days=30),
            user=student_user,
            correlation_id="corr-student-purge",
        )
    assert exc_purge.value.reason_code == "ADMIN_PRIVILEGE_REQUIRED"

    # 2. Student self-consent toggle: Student can update their own consent
    consent_self = GovernanceService.toggle_student_biometric_consent(
        db=db_session,
        request=ConsentToggleRequest(
            student_id=target_student.id,
            consent_active=False,
            reason="Self-revocation for testing",
        ),
        user=student_user,
        correlation_id="corr-student-self-consent",
    )
    assert consent_self.biometric_consent_active is False

    # 3. Cross-student consent tampering: intruder student cannot toggle target_student's consent
    with pytest.raises(PermissionDeniedError) as exc_tamper:
        GovernanceService.toggle_student_biometric_consent(
            db=db_session,
            request=ConsentToggleRequest(
                student_id=target_student.id,
                consent_active=True,
                reason="Unauthorized toggle attempt",
            ),
            user=intruder_student,
            correlation_id="corr-student-tamper",
        )
    assert exc_tamper.value.reason_code == "STUDENT_OWNERSHIP_REQUIRED"


def test_biometric_physical_purge_on_consent_revocation_and_graduation(db_session: Session, seed_data: dict, monkeypatch):
    """
    Verifies PRIV-16 and PRIV-18:
    1. Consent revocation triggers physical purge of enrollment photos & marks submission WITHDRAWN.
    2. Lifecycle transition to GRADUATED deletes embedding profiles and purges enrollment photos.
    """
    from unittest.mock import MagicMock
    import uuid
    from app.services.storage_service import CloudinaryStorageService
    from app.services.academic_service import AcademicService

    mock_delete = MagicMock(return_value=True)
    monkeypatch.setattr(CloudinaryStorageService, "delete_image", mock_delete)

    admin_user = seed_data["admin_user"]
    cohort = seed_data["cohort1"]
    assert cohort is not None and admin_user is not None

    student_id = str(uuid.uuid4())
    roll_num = f"REVOKE_TEST_{student_id[:6]}"
    student = Student(
        id=student_id,
        roll_number=roll_num,
        full_name="Consent Revocation Test Student",
        cohort_id=cohort.id,
        institutional_email=f"{roll_num.lower()}@kucet.ac.in",
        is_active=True,
        lifecycle_status=StudentLifecycleStatus.ACTIVE,
    )
    db_session.add(student)
    db_session.flush()

    profile = EnrollmentProfile(
        id=str(uuid.uuid4()),
        student_id=student.id,
        model_artifact_id="test_model",
        embedding_namespace="sface_128d_v1",
        embedding_dimension=128,
        vector_data=[0.05] * 128,
        profile_version=1,
        is_active=True,
    )
    db_session.add(profile)

    fake_photo_url = "https://res.cloudinary.com/k2frs/image/upload/v1/portraits/test_portrait.jpg"
    submission = EnrollmentSubmission(
        id=str(uuid.uuid4()),
        roll_number=student.roll_number,
        full_name=student.full_name,
        institutional_email=student.institutional_email,
        department="CSE",
        academic_year="2026-2027",
        cohort_id=cohort.id,
        photo_storage_path=fake_photo_url,
        photo_sha256="fake_sha256",
        photo_mime="image/jpeg",
        status=EnrollmentSubmissionStatus.APPROVED,
        consent_acknowledged=True,
    )
    db_session.add(submission)
    db_session.commit()

    # Phase 1: Revoke consent
    GovernanceService.toggle_student_biometric_consent(
        db=db_session,
        request=ConsentToggleRequest(
            student_id=student.id,
            consent_active=False,
            reason="Exercising right to withdraw biometric data.",
        ),
        user=admin_user,
        correlation_id="corr-revoke-test",
    )

    mock_delete.assert_not_called()
    db_session.commit()
    queued = db_session.query(BiometricDeletionRecord).filter_by(target_id=submission.id).one()
    assert queued.status == "PENDING"
    assert queued.storage_path == fake_photo_url
    assert queued.attempt_count == 0
    GovernanceService.process_pending_biometric_deletions(db_session)
    db_session.refresh(profile)
    db_session.refresh(submission)
    assert profile.is_active is False
    assert profile.vector_data == []
    assert submission.status == EnrollmentSubmissionStatus.WITHDRAWN
    assert submission.consent_acknowledged is False
    assert submission.photo_storage_path.startswith("[CONFIRMED_PURGED")
    mock_delete.assert_called_with(fake_photo_url)

    # Verify BiometricDeletionRecord was durably created with CONFIRMED state
    del_rec = db_session.query(BiometricDeletionRecord).filter(
        BiometricDeletionRecord.target_id == submission.id,
        BiometricDeletionRecord.target_type == "ENROLLMENT_PORTRAIT",
    ).first()
    assert del_rec is not None
    assert del_rec.status == BiometricDeletionStatus.CONFIRMED.value
    assert del_rec.confirmed_deleted_at is not None

    # Test reactivation attempt without new enrollment is strictly blocked (Section 4.1)
    with pytest.raises(BusinessRuleViolationError) as exc_reactivate:
        GovernanceService.toggle_student_biometric_consent(
            db=db_session,
            request=ConsentToggleRequest(
                student_id=student.id,
                consent_active=True,
                reason="Attempting to reactivate without new enrollment",
            ),
            user=admin_user,
            correlation_id="corr-reactivate-blocked",
        )
    assert exc_reactivate.value.reason_code == "ENROLLMENT_REQUIRED_FOR_CONSENT"

    # Phase 2: Failure injection and bounded retry engine verification
    mock_delete.reset_mock()
    mock_delete.return_value = False  # Simulate storage transient failure
    submission.photo_storage_path = "https://res.cloudinary.com/k2frs/image/upload/v1/portraits/retry_portrait.jpg"
    submission.status = EnrollmentSubmissionStatus.APPROVED
    db_session.commit()

    AcademicService.update_student_lifecycle(
        db=db_session,
        student_id=student.id,
        status=StudentLifecycleStatus.GRADUATED,
        reason="Graduated Class of 2026",
        user=admin_user,
        correlation_id="corr-grad-test",
    )

    db_session.refresh(student)
    db_session.refresh(submission)
    assert student.lifecycle_status == StudentLifecycleStatus.GRADUATED
    assert student.is_active is False
    assert submission.status == EnrollmentSubmissionStatus.WITHDRAWN
    assert submission.photo_storage_path.startswith("[PENDING_PURGE_")
    mock_delete.assert_not_called()
    db_session.commit()
    assert GovernanceService.process_pending_biometric_deletions(db_session)["failed"] == 1

    del_rec_retry = db_session.query(BiometricDeletionRecord).filter(
        BiometricDeletionRecord.target_id == submission.id,
        BiometricDeletionRecord.storage_path == "https://res.cloudinary.com/k2frs/image/upload/v1/portraits/retry_portrait.jpg",
    ).first()
    assert del_rec_retry is not None
    assert del_rec_retry.status == BiometricDeletionStatus.FAILED.value
    assert del_rec_retry.attempt_count == 1

    # Now fix storage and execute bounded retry engine
    mock_delete.return_value = True
    retry_summary = GovernanceService.process_pending_biometric_deletions(db=db_session)
    assert retry_summary["processed"] >= 1
    assert retry_summary["confirmed"] >= 1

    db_session.refresh(del_rec_retry)
    db_session.refresh(submission)
    assert del_rec_retry.status == BiometricDeletionStatus.CONFIRMED.value
    assert submission.photo_storage_path.startswith("[CONFIRMED_PURGED")

    # Assert enrollment profile was deleted
    assert db_session.query(EnrollmentProfile).filter(EnrollmentProfile.student_id == student.id).count() == 0


def test_biometric_deletion_summary_and_process_endpoints(db_session, seed_data):
    """
    Verifies GET /governance/biometric-deletions/summary and POST /governance/biometric-deletions/process
    with strict role-based access control and state execution.
    """
    from fastapi.testclient import TestClient
    from app.main import create_application
    from app.core.database import get_db
    from app.core.security import create_access_token
    from app.domain.models.academic import User
    from app.domain.enums import UserRole

    app = create_application()
    app.dependency_overrides[get_db] = lambda: db_session

    admin_user = seed_data["admin_user"]
    faculty_user = seed_data["faculty_user"]
    student_user = User(
        id="u-student-0099",
        email="stu0099@kucet.ac.in",
        hashed_password="hashed_pw_test",
        role=UserRole.STUDENT,
        is_active=True,
    )
    db_session.add(student_user)
    db_session.commit()

    admin_token = create_access_token(subject=str(admin_user.id), role="ADMIN")
    faculty_token = create_access_token(subject=str(faculty_user.id), role="FACULTY")
    student_token = create_access_token(subject=str(student_user.id), role="STUDENT")

    client = TestClient(app)

    # 1. Faculty / Student should be rejected (403)
    resp_fac = client.get("/api/v1/governance/biometric-deletions/summary", headers={"Authorization": f"Bearer {faculty_token}"})
    assert resp_fac.status_code == 403

    resp_stu = client.post("/api/v1/governance/biometric-deletions/process", headers={"Authorization": f"Bearer {student_token}"})
    assert resp_stu.status_code == 403

    # 2. Admin can retrieve summary
    resp_adm = client.get("/api/v1/governance/biometric-deletions/summary", headers={"Authorization": f"Bearer {admin_token}"})
    assert resp_adm.status_code == 200
    data = resp_adm.json()["data"]
    assert "pending_count" in data
    assert "confirmed_count" in data
    assert "failed_count" in data
    assert "total_records" in data

    # 3. Admin can trigger batch processing
    resp_proc = client.post("/api/v1/governance/biometric-deletions/process?limit=10", headers={"Authorization": f"Bearer {admin_token}"})
    assert resp_proc.status_code == 200
    proc_data = resp_proc.json()["data"]
    assert "processed" in proc_data
    assert "confirmed" in proc_data
    assert "failed" in proc_data





def test_replaced_deletion_claim_cannot_confirm_storage(db_session, seed_data, monkeypatch):
    from sqlalchemy import update

    job = BiometricDeletionRecord(
        target_type="RAW_FRAME", target_id="test-frame", storage_path="test-path", roll_number="N/A",
    )
    db_session.add(job)
    db_session.commit()

    def reclaim_while_storage_call_runs(path):
        assert path == "test-path"
        db_session.refresh(job)
        assert job.status == "CLAIMED"
        assert job.claim_token
        db_session.execute(update(BiometricDeletionRecord).where(
            BiometricDeletionRecord.id == job.id,
        ).values(claim_token="replacement-token"))
        db_session.commit()
        return True, 12, None

    monkeypatch.setattr(GovernanceService, "_perform_physical_storage_deletion", reclaim_while_storage_call_runs)
    result = GovernanceService.process_pending_biometric_deletions(db_session)
    assert result == {"processed": 1, "confirmed": 0, "failed": 0, "freed_bytes": 0}
    db_session.refresh(job)
    assert job.status == "CLAIMED" and job.claim_token == "replacement-token"
    assert job.confirmed_deleted_at is None


def test_interrupted_deletion_reclaims_same_locator_after_lease(db_session, monkeypatch):
    from datetime import timedelta
    from app.services.governance_service import utc_now

    job = BiometricDeletionRecord(
        target_type="RAW_FRAME", target_id="interrupted-frame", storage_path="original-path", roll_number="N/A",
    )
    db_session.add(job)
    db_session.commit()
    calls = []

    def interrupt_after_claim(path):
        calls.append(path)
        raise RuntimeError("Interrupted before completion")

    monkeypatch.setattr(GovernanceService, "_perform_physical_storage_deletion", interrupt_after_claim)
    with pytest.raises(RuntimeError, match="Interrupted"):
        GovernanceService.process_pending_biometric_deletions(db_session)
    db_session.rollback()
    db_session.refresh(job)
    assert job.claim_token and job.attempt_count == 1 and job.status == "CLAIMED"
    assert GovernanceService.process_pending_biometric_deletions(db_session)["processed"] == 0

    job.updated_at = utc_now() - timedelta(minutes=6)
    db_session.commit()

    def confirm_on_retry(path):
        calls.append(path)
        return True, 0, None

    monkeypatch.setattr(GovernanceService, "_perform_physical_storage_deletion", confirm_on_retry)
    assert GovernanceService.process_pending_biometric_deletions(db_session)["confirmed"] == 1
    db_session.refresh(job)
    assert calls == ["original-path", "original-path"]
    assert job.status == "CONFIRMED" and job.claim_token is None and job.attempt_count == 2
