"""
Cross-surface academic parity, receipt decision digest binding, strict storage provider,
capture gate, and campus timezone regression tests.
"""

import csv
import io
from datetime import date
from unittest.mock import patch

import openpyxl
import pytest
from PIL import Image
from pydantic import SecretStr, ValidationError
from sqlalchemy.orm import Session

from app.api.v1.attendance import export_offering_attendance_csv, export_offering_attendance_xlsx
from app.core.config import Settings, settings
from app.core.errors import BusinessRuleViolationError
from app.domain.enums import AttendanceStatus, EnrollmentStatus, SessionState, UnitStatus
from app.domain.models.attendance import AttendanceRecord
from app.domain.models.session import AttendanceSession, AttendanceUnit
from app.domain.models.student import Enrollment, Student
from app.schemas.attendance import (
    AttendanceCommitRequest,
    AttendanceCorrectionRequest,
    StudentUnitDecision,
)
from app.services.academic_service import AcademicService
from app.services.analytics_service import AnalyticsService, classify_attendance_status
from app.services.commit_service import CommitService
from app.services.ingress_service import IngressService
from app.services.roster_service import RosterService
from app.services.storage_service import CloudinaryStorageService
from app.services.student_service import StudentService


def _tiny_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(120, 140, 160)).save(buf, format="JPEG")
    return buf.getvalue()


def _create_finalized_session(
    db: Session,
    offering_id: str,
    faculty_id: str,
    user_id: str,
    decisions_by_student: dict[str, AttendanceStatus],
    idem_prefix: str,
):
    sess = AttendanceSession(
        offering_id=offering_id,
        faculty_id=faculty_id,
        session_date=settings.campus_today(),
        state=SessionState.IN_REVIEW,
        planned_units=1,
    )
    db.add(sess)
    db.flush()
    db.add(AttendanceUnit(session_id=sess.id, unit_index=1, is_conducted=True, status=UnitStatus.PENDING))
    db.flush()

    RosterService.freeze_session_roster(db, session_id=sess.id, offering_id=offering_id)
    req = AttendanceCommitRequest(
        idempotency_key=f"{idem_prefix}-{sess.id}",
        conducted_unit_indices=[1],
        decisions=[
            StudentUnitDecision(student_id=sid, unit_index=1, status=st, decision_source="MANUAL")
            for sid, st in decisions_by_student.items()
        ],
    )
    return sess, CommitService.commit_session_attendance(
        db=db,
        session_id=sess.id,
        user_id=user_id,
        faculty_id=faculty_id,
        request=req,
        correlation_id=f"corr-{idem_prefix}",
    )


def test_late_enrolled_student_and_excused_parity_across_student_faculty_csv_xlsx(db_session: Session, seed_data):
    offering = seed_data["offering"]
    faculty = seed_data["faculty"]
    fac_user = seed_data["faculty_user"]
    admin_user = seed_data["admin_user"]
    s1, s2, s3 = seed_data["students"]

    # Session 1 before s4 joins: s1=Present, s2=Absent, s3=Absent -> appealed to EXCUSED
    sess1, _ = _create_finalized_session(
        db_session,
        offering.id,
        faculty.id,
        fac_user.id,
        {
            s1.id: AttendanceStatus.PRESENT_CONFIRMED,
            s2.id: AttendanceStatus.ABSENT_CONFIRMED,
            s3.id: AttendanceStatus.ABSENT_CONFIRMED,
        },
        "s1",
    )
    CommitService.apply_attendance_correction(
        db=db_session,
        session_id=sess1.id,
        user=admin_user,
        request=AttendanceCorrectionRequest(
            student_id=s3.id,
            unit_index=1,
            new_status=AttendanceStatus.EXCUSED,
            action_type="APPEAL",
            reason="Approved institutional representation duty.",
            reference_document="DOC-EXCUSE-01",
        ),
        correlation_id="corr-excuse",
    )

    # Late-enrolled student s4 joins before Session 2 and attends Session 2
    s4 = Student(roll_number="23CSE04", full_name="Meera Late", cohort_id=seed_data["cohort1"].id)
    db_session.add(s4)
    db_session.flush()
    db_session.add(
        Enrollment(
            student_id=s4.id,
            offering_id=offering.id,
            status=EnrollmentStatus.ACTIVE,
            effective_start=settings.campus_today(),
        )
    )
    db_session.flush()

    _create_finalized_session(
        db_session,
        offering.id,
        faculty.id,
        fac_user.id,
        {
            s1.id: AttendanceStatus.ABSENT_CONFIRMED,
            s2.id: AttendanceStatus.ABSENT_CONFIRMED,
            s3.id: AttendanceStatus.PRESENT_CONFIRMED,
            s4.id: AttendanceStatus.PRESENT_CONFIRMED,
        },
        "s2",
    )
    db_session.flush()

    analytics = AnalyticsService.get_offering_attendance_analytics(db_session, offering.id)
    faculty_map = {st.roll_number: st for st in analytics.student_stats}

    csv_resp = export_offering_attendance_csv(offering.id, db=db_session, current_user=admin_user, correlation_id="csv-1")
    csv_rows = list(csv.DictReader(io.StringIO(csv_resp.body.decode("utf-8"))))
    csv_map = {row["Roll Number"]: row for row in csv_rows}

    xlsx_resp = export_offering_attendance_xlsx(offering.id, db=db_session, current_user=admin_user, correlation_id="xlsx-1")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.body))
    ws = wb["Attendance Summary"]
    xlsx_rows = list(ws.iter_rows(min_row=2, values_only=True))
    xlsx_map = {row[0]: row for row in xlsx_rows}

    for student in (s1, s2, s3, s4):
        summary = StudentService.get_attendance_summary(db_session, student)
        student_row = next(item for item in summary if item["offering_id"] == offering.id)
        fac_stat = faculty_map[student.roll_number]
        csv_row = csv_map[student.roll_number]
        xlsx_row = xlsx_map[student.roll_number]

        assert student_row["attended_conducted_units"] == fac_stat.attended_conducted_units
        assert student_row["eligible_conducted_units"] == fac_stat.eligible_conducted_units
        assert student_row["attendance_percent"] == fac_stat.attendance_percent
        assert student_row["eligibility_status"] == classify_attendance_status(fac_stat.attendance_percent)

        assert int(csv_row["Attended Units"]) == fac_stat.attended_conducted_units
        assert int(csv_row["Conducted Units"]) == fac_stat.eligible_conducted_units
        assert csv_row["Institutional Status"] == student_row["eligibility_status"]

        assert int(xlsx_row[2]) == fac_stat.attended_conducted_units
        assert int(xlsx_row[3]) == fac_stat.eligible_conducted_units
        assert xlsx_row[5] == student_row["eligibility_status"]

    # Specifically verify late-enrolled s4 and excused s3 invariants
    assert faculty_map["23CSE04"].eligible_conducted_units == 1
    assert faculty_map["23CSE04"].attended_conducted_units == 1
    assert faculty_map["23CSE04"].attendance_percent == 100.0
    assert faculty_map["23CSE03"].attended_conducted_units == 2
    assert faculty_map["23CSE03"].attendance_percent == 100.0


def test_student_ledger_selects_highest_receipt_version_deterministically(db_session: Session, seed_data):
    offering = seed_data["offering"]
    faculty = seed_data["faculty"]
    fac_user = seed_data["faculty_user"]
    s1, s2, s3 = seed_data["students"]

    sess, r1 = _create_finalized_session(
        db_session,
        offering.id,
        faculty.id,
        fac_user.id,
        {
            s1.id: AttendanceStatus.ABSENT_CONFIRMED,
            s2.id: AttendanceStatus.PRESENT_CONFIRMED,
            s3.id: AttendanceStatus.PRESENT_CONFIRMED,
        },
        "ledger-v",
    )
    CommitService.apply_attendance_correction(
        db=db_session,
        session_id=sess.id,
        user=fac_user,
        request=AttendanceCorrectionRequest(
            student_id=s1.id,
            unit_index=1,
            new_status=AttendanceStatus.PRESENT_CONFIRMED,
            action_type="OVERRIDE",
            reason="Late entry verified physically.",
            reference_document=None,
        ),
        correlation_id="corr-ov",
    )
    latest = CommitService.get_session_receipt(db_session, sess.id, fac_user)
    assert latest.receipt_version == 2
    assert latest.receipt_hash != r1.receipt_hash

    ledger = StudentService.get_offering_ledger(db_session, s1, offering.id)
    entry = next(item for item in ledger["sessions"] if item["session_id"] == sess.id)
    assert entry["receipt_hash"] == latest.receipt_hash


def test_receipt_hmac_binds_individual_decisions_and_dedicated_key(db_session: Session, seed_data, monkeypatch):
    offering = seed_data["offering"]
    faculty = seed_data["faculty"]
    fac_user = seed_data["faculty_user"]
    s1, s2, s3 = seed_data["students"]

    monkeypatch.setattr(settings, "RECEIPT_SIGNING_KEY", SecretStr("dedicated-receipt-signing-key-2026-test"))
    sess, _ = _create_finalized_session(
        db_session,
        offering.id,
        faculty.id,
        fac_user.id,
        {
            s1.id: AttendanceStatus.PRESENT_CONFIRMED,
            s2.id: AttendanceStatus.ABSENT_CONFIRMED,
            s3.id: AttendanceStatus.ABSENT_CONFIRMED,
        },
        "digest-bind",
    )
    assert CommitService.verify_session_receipt(db_session, sess.id, fac_user).is_valid is True

    # Aggregate-preserving swap attack: flip s1 Present <-> s2 Absent while totals stay 1P / 2A
    rec1 = db_session.query(AttendanceRecord).filter_by(session_id=sess.id, student_id=s1.id).one()
    rec2 = db_session.query(AttendanceRecord).filter_by(session_id=sess.id, student_id=s2.id).one()
    rec1.status = AttendanceStatus.ABSENT_CONFIRMED
    rec2.status = AttendanceStatus.PRESENT_CONFIRMED
    db_session.flush()

    res = CommitService.verify_session_receipt(db_session, sess.id, fac_user)
    assert res.ledger_records_matched is False
    assert res.is_valid is False


def test_strict_local_storage_ignores_cloudinary_and_uses_opaque_portrait_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "IMAGE_STORAGE_PROVIDER", "local")
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "CLOUDINARY_CLOUD_NAME", "demo-cloud")
    monkeypatch.setattr(settings, "CLOUDINARY_API_KEY", "demo-key")
    monkeypatch.setattr(settings, "CLOUDINARY_API_SECRET", "demo-secret")
    monkeypatch.setattr(CloudinaryStorageService, "_configured", False)

    with patch("app.services.storage_service.cloudinary.uploader.upload") as mock_upload:
        stored_path = CloudinaryStorageService.upload_enrollment_portrait(_tiny_jpeg_bytes(), "23CSE01")
        mock_upload.assert_not_called()

    assert "23CSE01" not in stored_path
    assert "portrait_" in stored_path
    assert stored_path.startswith(str(tmp_path.resolve()))

    # Verify CLOUDINARY_URL parsing when provider='cloudinary'
    monkeypatch.delenv("CLOUDINARY_CLOUD_NAME", raising=False)
    monkeypatch.delenv("CLOUDINARY_API_KEY", raising=False)
    monkeypatch.delenv("CLOUDINARY_API_SECRET", raising=False)
    monkeypatch.delenv("CLOUDINARY_URL", raising=False)
    monkeypatch.setattr(settings, "CLOUDINARY_CLOUD_NAME", None)
    monkeypatch.setattr(settings, "CLOUDINARY_API_KEY", None)
    monkeypatch.setattr(settings, "CLOUDINARY_API_SECRET", None)
    monkeypatch.setattr(settings, "CLOUDINARY_URL", "cloudinary://key999:sec888@campuscloud")  # secret-scan: ignore
    assert settings.resolved_cloudinary_credentials() == ("campuscloud", "key999", "sec888")


def test_photo_capture_disabled_blocks_ingress_and_biometric_pack(db_session: Session, seed_data, monkeypatch):
    offering = seed_data["offering"]
    faculty = seed_data["faculty"]
    admin_user = seed_data["admin_user"]

    sess = AttendanceSession(
        offering_id=offering.id,
        faculty_id=faculty.id,
        session_date=date.today(),
        state=SessionState.CAPTURING,
        planned_units=1,
    )
    db_session.add(sess)
    db_session.flush()

    monkeypatch.setattr(settings, "PHOTO_CAPTURE_ENABLED", False)
    with pytest.raises(BusinessRuleViolationError) as exc_ing:
        IngressService.process_frame_upload(
            db=db_session,
            session_id=sess.id,
            batch_id="batch-1",
            frame_index=0,
            raw_bytes=_tiny_jpeg_bytes(),
            correlation_id="corr-disabled",
        )
    assert exc_ing.value.reason_code == "PHOTO_CAPTURE_DISABLED"

    with pytest.raises(BusinessRuleViolationError) as exc_pack:
        AcademicService.get_offering_class_pack(db_session, offering.id, admin_user)
    assert exc_pack.value.reason_code == "PHOTO_CAPTURE_DISABLED"


def test_campus_timezone_config_validation():
    cfg = Settings(CAMPUS_TIMEZONE="Asia/Kolkata")
    assert cfg.campus_today() is not None
    with pytest.raises(ValidationError):
        Settings(CAMPUS_TIMEZONE="Invalid/Campus_Zone")


def test_legacy_receipt_verification_and_remote_cleanup_in_local_mode(db_session: Session, seed_data, tmp_path, monkeypatch):
    import hashlib
    import hmac
    import json
    from unittest.mock import patch
    from app.domain.models.audit import AuditEvent
    from app.domain.enums import AuditAction

    offering = seed_data["offering"]
    faculty = seed_data["faculty"]
    fac_user = seed_data["faculty_user"]
    s1, s2, s3 = seed_data["students"]

    monkeypatch.setattr(settings, "RECEIPT_SIGNING_KEY", SecretStr(""))
    sess, receipt = _create_finalized_session(
        db_session,
        offering.id,
        faculty.id,
        fac_user.id,
        {
            s1.id: AttendanceStatus.PRESENT_CONFIRMED,
            s2.id: AttendanceStatus.ABSENT_CONFIRMED,
            s3.id: AttendanceStatus.ABSENT_CONFIRMED,
        },
        "legacy-hmac",
    )

    # Simulate historical receipt signed directly with raw SECRET_KEY
    legacy_payload = CommitService.compute_receipt_payload(
        session_id=sess.id,
        idempotency_key=receipt.idempotency_key,
        user_id=receipt.committed_by_user_id,
        total_conducted=receipt.total_conducted_units,
        total_present=receipt.total_present_records,
        total_absent=receipt.total_absent_records,
        committed_at=receipt.committed_at,
        receipt_version=receipt.receipt_version or 1,
        parent_receipt_id=receipt.parent_receipt_id,
    )
    receipt.receipt_hash = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        json.dumps(legacy_payload, sort_keys=True).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    db_session.flush()
    assert CommitService.verify_session_receipt(db_session, sess.id, fac_user).is_valid is True

    # Appending a conflicting digest audit event for the same receipt must fail verification
    db_session.add(
        AuditEvent(
            session_id=sess.id,
            actor_id=fac_user.id,
            action=AuditAction.ATTENDANCE_COMMITTED,
            reason="Forged digest attempt",
            before_state={},
            after_state={"receipt_hash": receipt.receipt_hash, "decisions_digest": "0" * 64},
            correlation_id="forged-digest",
        )
    )
    db_session.flush()
    assert CommitService.verify_session_receipt(db_session, sess.id, fac_user).ledger_records_matched is False

    # Deleting remote Cloudinary URL still works even when IMAGE_STORAGE_PROVIDER='local'
    monkeypatch.setattr(settings, "IMAGE_STORAGE_PROVIDER", "local")
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "CLOUDINARY_CLOUD_NAME", "demo-cloud")
    monkeypatch.setattr(settings, "CLOUDINARY_API_KEY", "demo-key")
    monkeypatch.setattr(settings, "CLOUDINARY_API_SECRET", "demo-secret")
    monkeypatch.setattr(CloudinaryStorageService, "_configured", False)
    with patch("app.services.storage_service.cloudinary.uploader.destroy", return_value={"result": "ok"}) as mock_destroy:
        assert (
            CloudinaryStorageService.delete_image(
                "https://res.cloudinary.com/demo-cloud/image/authenticated/s--sig--/v1/k2_frs/enrollments/portrait_abc.jpg"
            )
            is True
        )
        assert mock_destroy.called
