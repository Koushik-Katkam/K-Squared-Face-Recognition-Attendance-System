"""
K² FRS — Bidirectional Encrypted Student Directory & Biometric Template Sync Service.
Enforces strict RBAC, department scoping, EXIF scrubbing, and LWW incremental convergence.
"""

from concurrent.futures import ThreadPoolExecutor
import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import logging
import re
from typing import Any, Dict, List, Optional
import uuid

from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import BusinessRuleViolationError, PermissionDeniedError
from app.core.sync_crypto import EncryptedEnvelope, SyncCryptoAuthority
from app.domain.enums import AuditAction, EnrollmentSubmissionStatus, StudentLifecycleStatus, UserRole
from app.domain.models.academic import Cohort, Department, User
from app.domain.models.audit import AuditEvent
from app.domain.models.student import (
    BiometricConsentRevision,
    EnrollmentProfile,
    EnrollmentSubmission,
    Student,
)
from app.schemas.events import EventMessage, RealtimeEventType
from app.services.event_broadcaster import broadcaster
from app.services.storage_service import CloudinaryStorageService

logger = logging.getLogger(__name__)

ALLOWED_SYNC_ROLES = {
    UserRole.SUPER_ADMIN,
    UserRole.ADMIN,
    UserRole.SUB_ADMIN,
    UserRole.FACULTY,
    UserRole.DEVELOPER,
}

_MAX_PORTRAIT_BYTES = 10 * 1024 * 1024  # 10 MiB hard ceiling per portrait


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _is_purged_marker(raw_path: Optional[str]) -> bool:
    p = (raw_path or "").strip()
    return (
        p == "[DELETED]"
        or p.startswith("[PENDING_PURGE_")
        or p.startswith("[CONFIRMED_PURGED")
    )


def _strip_exif_and_encode_jpeg(raw_b64: str) -> tuple[bytes, str]:
    clean_b64 = raw_b64.split(",", 1)[-1].strip()
    raw_bytes = base64.b64decode(clean_b64, validate=True)
    if not raw_bytes or len(raw_bytes) > _MAX_PORTRAIT_BYTES:
        raise ValueError("Portrait size exceeds bounds.")
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
        img = ImageOps.exif_transpose(img) or img
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError(f"Unreadable portrait image: {exc}") from exc
    w, h = img.size
    if max(w, h) > 1440:
        img.thumbnail((1440, 1440), Image.Resampling.LANCZOS)
        w, h = img.size
    elif max(w, h) < 480 and min(w, h) > 0:
        scale = 480 / max(w, h)
        img = img.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.Resampling.LANCZOS)
        w, h = img.size
    rgb = Image.new("RGB", (w, h))
    rgb.paste(img.convert("RGB"))
    rgb = ImageOps.autocontrast(rgb, cutoff=1)
    rgb = rgb.filter(ImageFilter.UnsharpMask(radius=1.1, percent=120, threshold=2))
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=92, subsampling=0)
    out_bytes = buf.getvalue()
    sha256 = hashlib.sha256(out_bytes).hexdigest()
    return out_bytes, sha256


def _normalize_pull_portrait_jpeg(raw_bytes: bytes) -> Optional[str]:
    """Produces a crisp HD (<=720px) JPEG data URL suitable for encrypted mobile SQLCipher storage."""
    if not raw_bytes:
        return None
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.load()
            img = ImageOps.exif_transpose(img) or img
            w, h = img.size
            if max(w, h) > 720:
                img.thumbnail((720, 720), Image.Resampling.LANCZOS)
                w, h = img.size
            elif max(w, h) < 480 and min(w, h) > 0:
                scale = 480 / max(w, h)
                img = img.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.Resampling.LANCZOS)
                w, h = img.size
            rgb = Image.new("RGB", (w, h))
            rgb.paste(img.convert("RGB"))
            rgb = ImageOps.autocontrast(rgb, cutoff=1)
            rgb = rgb.filter(ImageFilter.UnsharpMask(radius=1.0, percent=110, threshold=2))
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=84, optimize=True)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None


KUCET_BRANCH_CODES: Dict[str, str] = {
    "00": "CIVIL",
    "03": "MECH",
    "09": "CSE",
    "12": "EEE",
    "15": "ECE",
    "18": "IT",
    "30": "CSD",
}
_LAT_ROLL_RE = re.compile(r"^(\d{2})567(\d{2})[A-Z0-9]{2,}L$")
_REG_ROLL_RE = re.compile(r"^(\d{2})567T(\d{2})[A-Z0-9]{2,}$")
_REG_SHORT_RE = re.compile(r"^(\d{2})567T(\d{2})$")


def _year_label_for_admission(adm_yr: int) -> str:
    if adm_yr >= 2026:
        return "First Year I/IV"
    if adm_yr == 2025:
        return "Second Year II/IV"
    if adm_yr == 2024:
        return "3rd Year III/IV"
    if adm_yr == 2023:
        return "Fourth Year IV/IV"
    return "Final Year IV/IV"


def parse_kucet_roll(roll_number: Optional[str]) -> Optional[tuple[int, int, str, Optional[str], bool]]:
    """
    Parses KUCET regular (<YY>567T<DD><RR>) and lateral (<YY>567<DD><RR>L) roll numbers.
    Returns (cohort_admission_year, cohort_graduation_year, year_label, dept_code, is_lateral).
    """
    roll = (roll_number or "").strip().upper()
    if len(roll) < 4:
        return None

    lat = _LAT_ROLL_RE.match(roll)
    if lat:
        entry_yr = 2000 + int(lat.group(1))
        dept_code = KUCET_BRANCH_CODES.get(lat.group(2))
        adm_yr = entry_yr - 1
        grad_yr = entry_yr + 3
        return (adm_yr, grad_yr, _year_label_for_admission(adm_yr), dept_code, True)

    reg = _REG_ROLL_RE.match(roll) or _REG_SHORT_RE.match(roll)
    if reg:
        adm_yr = 2000 + int(reg.group(1))
        dept_code = KUCET_BRANCH_CODES.get(reg.group(2))
        return (adm_yr, adm_yr + 4, _year_label_for_admission(adm_yr), dept_code, False)

    if not roll.endswith("L"):
        if roll.startswith("2656"):
            return (2026, 2030, "First Year I/IV", None, False)
        if roll.startswith("2556") or roll.startswith("2565"):
            return (2025, 2029, "Second Year II/IV", None, False)
        if roll.startswith("2456"):
            return (2024, 2028, "3rd Year III/IV", None, False)
        if roll.startswith("2356"):
            return (2023, 2027, "Fourth Year IV/IV", None, False)
    return None


class SyncService:

    @staticmethod
    def _ensure_staff_actor(user: User) -> None:
        if user.role not in ALLOWED_SYNC_ROLES or not user.is_active:
            raise PermissionDeniedError(
                message="Institutional faculty or administrator access is required for directory sync.",
                reason_code="SYNC_ACCESS_DENIED",
            )

    @staticmethod
    def _infer_batch_spec(
        academic_year: Optional[str],
        roll_number: Optional[str] = None,
    ) -> Optional[tuple[int, int, str]]:
        ay = (academic_year or "").strip().lower()
        if ay and ay != "all":
            if ay in ("1", "1st", "first", "first year") or "2026-2030" in ay or "class of 2030" in ay or "first year" in ay:
                return (2026, 2030, "First Year I/IV")
            if ay in ("2", "2nd", "second", "second year") or "2025-2029" in ay or "class of 2029" in ay or "second year" in ay:
                return (2025, 2029, "Second Year II/IV")
            if (
                ay in ("3", "3rd", "third", "third year")
                or "2024-2028" in ay
                or "class of 2028" in ay
                or "3rd year" in ay
                or ("third year" in ay and "2027" not in ay)
            ):
                return (2024, 2028, "3rd Year III/IV")
            if (
                ay in ("4", "4th", "fourth", "final", "final year")
                or "2023-2027" in ay
                or "class of 2027" in ay
                or "fourth year" in ay
                or ("final year" in ay and "2026" not in ay)
            ):
                return (2023, 2027, "Fourth Year IV/IV")
            if "2022-2026" in ay or "class of 2026" in ay:
                return (2022, 2026, "Final Year IV/IV")

        parsed = parse_kucet_roll(roll_number)
        if parsed is not None:
            return (parsed[0], parsed[1], parsed[2])
        return None

    @staticmethod
    def _resolve_target_cohort(
        db: Session,
        *,
        user: User,
        department_code: Optional[str],
        academic_year: Optional[str],
        roll_number: Optional[str] = None,
    ) -> Cohort:
        parsed_roll = parse_kucet_roll(roll_number)
        # Non-global roles must stay strictly inside their assigned department.
        is_global = user.role in (UserRole.SUPER_ADMIN, UserRole.DEVELOPER)
        if not is_global:
            if not user.department_id:
                raise PermissionDeniedError(
                    "Department assignment is required before syncing students.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            dept = db.get(Department, user.department_id)
            if not dept:
                raise PermissionDeniedError("Assigned department not found.", reason_code="DEPARTMENT_ACCESS_RESTRICTED")
            if department_code and department_code.strip().upper() not in ("ALL", "", dept.code.upper()):
                raise PermissionDeniedError(
                    f"Sync is restricted to your department ({dept.code}).",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            target_dept = dept
        else:
            req_code = (department_code or "").strip().upper()
            inferred_dept = parsed_roll[3] if parsed_roll is not None else None
            effective_code = req_code if (req_code and req_code != "ALL") else (inferred_dept or "")
            target_dept = None
            if effective_code and effective_code != "ALL":
                target_dept = db.scalar(select(Department).where(Department.code == effective_code))
                if target_dept is None:
                    target_dept = Department(id=str(uuid.uuid4()), code=effective_code, name=effective_code)
                    db.add(target_dept)
                    db.flush()
            else:
                target_dept = db.scalar(select(Department).where(Department.code == "CSE")) or db.scalar(select(Department).limit(1))
                if target_dept is None:
                    target_dept = Department(id=str(uuid.uuid4()), code="GENERAL", name="General")
                    db.add(target_dept)
                    db.flush()

        stmt = select(Cohort).where(Cohort.department_id == target_dept.id, Cohort.is_active.is_(True))
        if academic_year and academic_year.strip() and academic_year.strip().upper() != "ALL":
            ay = academic_year.strip()
            matched = db.scalar(stmt.where(Cohort.name == ay))
            if matched:
                return matched

        batch_spec = SyncService._infer_batch_spec(academic_year, roll_number=roll_number)
        if batch_spec is not None:
            adm_yr, grad_yr, year_label = batch_spec
            candidates = list(
                db.scalars(
                    stmt.where(
                        Cohort.admission_year == adm_yr,
                        Cohort.graduation_year == grad_yr,
                    )
                ).all()
            )
            if candidates:
                if adm_yr == 2023:
                    preferred = next(
                        (c for c in candidates if "fourth" in c.name.lower() or "final" in c.name.lower()),
                        None,
                    )
                    if preferred:
                        return preferred
                return candidates[0]

            cohort_name = f"B.Tech {target_dept.code} Class of {grad_yr} ({year_label})"[:50]
            cohort = Cohort(
                id=str(uuid.uuid4()),
                department_id=target_dept.id,
                name=cohort_name,
                admission_year=adm_yr,
                graduation_year=grad_yr,
                is_active=True,
            )
            db.add(cohort)
            db.flush()
            return cohort

        cohort = db.scalar(stmt.order_by(Cohort.admission_year.desc()).limit(1))
        if cohort:
            return cohort

        now_yr = _utc_now().year
        cohort = Cohort(
            id=str(uuid.uuid4()),
            department_id=target_dept.id,
            name=(academic_year or f"{now_yr}-{now_yr + 4}").strip()[:50],
            admission_year=now_yr,
            graduation_year=now_yr + 4,
            is_active=True,
        )
        db.add(cohort)
        db.flush()
        return cohort

    @staticmethod
    def _enforce_student_scope(db: Session, student: Student, user: User) -> None:
        if user.role in (UserRole.SUPER_ADMIN, UserRole.DEVELOPER):
            return
        cohort = db.get(Cohort, student.cohort_id)
        if not cohort or not user.department_id or cohort.department_id != user.department_id:
            raise PermissionDeniedError(
                "Student belongs to another department.",
                reason_code="DEPARTMENT_ACCESS_RESTRICTED",
            )

    @staticmethod
    def decrypt_push_operations(user: User, envelope: EncryptedEnvelope) -> List[Dict[str, Any]]:
        SyncService._ensure_staff_actor(user)
        raw = SyncCryptoAuthority.decrypt_from_client(
            envelope,
            expected_aad=f"sync-push:{user.id}",
        )
        decoded = json.loads(raw.decode("utf-8"))
        ops = decoded.get("operations", [])
        if not isinstance(ops, list):
            raise BusinessRuleViolationError("Invalid sync payload format.", reason_code="SYNC_PAYLOAD_INVALID")
        # Bound the batch: the mobile offline journal caps queued mutations at
        # 500, so a larger decrypted payload is malformed or hostile. Without
        # a cap one request could hold the write transaction (and pooled
        # connection) open across hundreds of uploads/inference passes.
        if len(ops) > 500:
            raise BusinessRuleViolationError(
                "Sync push batch exceeds the 500-operation limit; split and retry.",
                reason_code="SYNC_BATCH_TOO_LARGE",
            )
        return ops

    @staticmethod
    def apply_push_operations(
        db: Session,
        *,
        user: User,
        ops: List[Dict[str, Any]],
        correlation_id: str,
    ) -> dict[str, Any]:
        SyncService._ensure_staff_actor(user)
        applied_op_ids: List[str] = []
        skipped_op_ids: List[str] = []
        newly_uploaded_urls: List[str] = []
        old_urls_to_delete: List[str] = []
        touched_student_ids: List[str] = []
        now = _utc_now()

        try:
            SyncService._execute_push_ops(
                db,
                user=user,
                ops=ops,
                correlation_id=correlation_id,
                now=now,
                applied_op_ids=applied_op_ids,
                skipped_op_ids=skipped_op_ids,
                newly_uploaded_urls=newly_uploaded_urls,
                old_urls_to_delete=old_urls_to_delete,
                touched_student_ids=touched_student_ids,
            )

            if applied_op_ids:
                touched_channels = {"global:sync"}
                if user.department_id:
                    touched_channels.add(f"department:{user.department_id}")
                for ch in touched_channels:
                    broadcaster._write_outbox(
                        EventMessage(
                            event_type=RealtimeEventType.STUDENT_DIRECTORY_SYNC_REQUIRED,
                            channel=ch,
                            payload={"scope": "students", "updated_at": now.isoformat()},
                        ),
                        db,
                    )
                if db.get_bind().dialect.name != "postgresql":
                    broadcaster.dispatch_pending_outbox_events(db)
            db.commit()
        except Exception:
            db.rollback()
            for orphan_url in newly_uploaded_urls:
                try:
                    CloudinaryStorageService.delete_image(orphan_url)
                except Exception:
                    pass
            raise

        for stale_url in old_urls_to_delete:
            try:
                CloudinaryStorageService.delete_image(stale_url)
            except Exception:
                pass
        # Cursor contract (pull/status/push agree): the cursor is the greatest
        # Student.updated_at actually returned/touched, NEVER wall-clock now.
        # Returning `now` lets a row that commits mid-request with an earlier
        # stamp be jumped over by every later `updated_at > cursor` pull.
        server_cursor = ""
        if touched_student_ids:
            max_touched = db.scalar(
                select(func.max(Student.updated_at)).where(Student.id.in_(touched_student_ids))
            )
            if max_touched is not None:
                server_cursor = max_touched.isoformat()
        return {
            "applied_op_ids": applied_op_ids,
            "skipped_op_ids": skipped_op_ids,
            "server_cursor": server_cursor,
        }

    @staticmethod
    def _execute_push_ops(
        db: Session,
        *,
        user: User,
        ops: List[Dict[str, Any]],
        correlation_id: str,
        now: datetime,
        applied_op_ids: List[str],
        skipped_op_ids: List[str],
        newly_uploaded_urls: List[str],
        old_urls_to_delete: List[str],
        touched_student_ids: Optional[List[str]] = None,
    ) -> None:
        for op in ops:
            if not isinstance(op, dict):
                continue
            op_id = str(op.get("op_id") or "").strip()
            action = str(op.get("action") or "").strip().upper()
            roll = str(op.get("roll_number") or "").strip().upper()
            if not op_id or action not in ("UPSERT", "DELETE"):
                if op_id:
                    skipped_op_ids.append(op_id)
                continue

            if action == "DELETE":
                sid = str(op.get("student_id") or "").strip()
                student = None
                if sid:
                    student = db.get(Student, sid)
                if not student and roll:
                    student = db.scalar(select(Student).where(Student.roll_number == roll))
                if not student:
                    # Already absent on server -> treat as idempotent ack
                    applied_op_ids.append(op_id)
                    continue

                SyncService._enforce_student_scope(db, student, user)
                student.is_active = False
                student.lifecycle_status = StudentLifecycleStatus.WITHDRAWN
                student.updated_at = now
                for prof in db.scalars(select(EnrollmentProfile).where(EnrollmentProfile.student_id == student.id)).all():
                    prof.is_active = False
                for sub in db.scalars(
                    select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == student.roll_number)
                ).all():
                    sub.status = EnrollmentSubmissionStatus.WITHDRAWN
                    if sub.photo_storage_path and sub.photo_storage_path != "[DELETED]":
                        old_urls_to_delete.append(sub.photo_storage_path)
                        sub.photo_storage_path = "[DELETED]"
                db.add(
                    AuditEvent(
                        session_id=None,
                        actor_id=user.id,
                        action=AuditAction.DEVELOPER_STUDENT_MODIFIED,
                        reason=f"Encrypted device sync archived student {student.id}",
                        before_state={"student_id": student.id, "is_active": True},
                        after_state={"student_id": student.id, "is_active": False},
                        correlation_id=correlation_id,
                    )
                )
                applied_op_ids.append(op_id)
                if touched_student_ids is not None:
                    touched_student_ids.append(student.id)
                continue

            # UPSERT
            full_name = str(op.get("full_name") or "").strip()
            if not roll or not full_name:
                skipped_op_ids.append(op_id)
                continue

            dept_code = str(op.get("department") or "").strip()
            academic_year = str(op.get("academic_year") or "").strip()
            op_sid = str(op.get("student_id") or "").strip()
            student = None
            if op_sid and not op_sid.startswith("local_") and not op_sid.startswith("pg_"):
                student = db.get(Student, op_sid)
                if student:
                    SyncService._enforce_student_scope(db, student, user)
                    if student.roll_number != roll:
                        conflict = db.scalar(select(Student).where(Student.roll_number == roll))
                        if conflict and conflict.id != student.id:
                            skipped_op_ids.append(op_id)
                            continue
                        old_roll_val = student.roll_number
                        student.roll_number = roll
                        for old_sub in db.scalars(
                            select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == old_roll_val)
                        ).all():
                            old_sub.roll_number = roll
                        db.flush()
            if not student:
                student = db.scalar(select(Student).where(Student.roll_number == roll))
            if student:
                SyncService._enforce_student_scope(db, student, user)
                student.full_name = full_name
                student.is_active = True
                student.lifecycle_status = StudentLifecycleStatus.ACTIVE
                existing_cohort = db.get(Cohort, student.cohort_id) if student.cohort_id else None
                existing_dept = existing_cohort.department.code if existing_cohort and existing_cohort.department else "ALL"
                parsed_roll = parse_kucet_roll(roll)
                inferred_dept = parsed_roll[3] if (parsed_roll is not None and user.role in (UserRole.SUPER_ADMIN, UserRole.DEVELOPER)) else None
                eff_dept = dept_code if (dept_code and dept_code.upper() != "ALL") else (inferred_dept or existing_dept)
                if (
                    (dept_code and dept_code.upper() != "ALL")
                    or (academic_year and academic_year.upper() != "ALL")
                    or parsed_roll is not None
                ):
                    target_cohort = SyncService._resolve_target_cohort(
                        db,
                        user=user,
                        department_code=eff_dept,
                        academic_year=academic_year,
                        roll_number=roll,
                    )
                    student.cohort_id = target_cohort.id
                student.updated_at = now
            else:
                cohort = SyncService._resolve_target_cohort(
                    db,
                    user=user,
                    department_code=dept_code,
                    academic_year=academic_year,
                    roll_number=roll,
                )
                student = Student(
                    id=str(uuid.uuid4()),
                    roll_number=roll,
                    full_name=full_name,
                    cohort_id=cohort.id,
                    is_active=True,
                    lifecycle_status=StudentLifecycleStatus.ACTIVE,
                    created_at=now,
                    updated_at=now,
                )
                db.add(student)
                db.flush()

            portrait_b64 = op.get("portrait_base64")
            explicit_photo = op.get("explicit_photo_upload") is True
            has_portrait_payload = isinstance(portrait_b64, str) and bool(portrait_b64.strip())
            explicit_clear = op.get("clear_portrait") is True and not has_portrait_payload
            portrait_rejected_by_tombstone = False
            uploaded_clean_jpg: Optional[bytes] = None
            if has_portrait_payload:
                try:
                    sub = db.scalar(
                        select(EnrollmentSubmission)
                        .where(EnrollmentSubmission.roll_number == roll)
                        .order_by(EnrollmentSubmission.created_at.desc())
                        .limit(1)
                    )
                    # Guard: stale device caches must never revive deleted portraits or downgrade HD server photos.
                    if sub and _is_purged_marker(sub.photo_storage_path) and not explicit_photo:
                        portrait_b64 = None
                        portrait_rejected_by_tombstone = True
                    else:
                        clean_jpg, photo_sha = _strip_exif_and_encode_jpeg(portrait_b64)
                        uploaded_clean_jpg = clean_jpg
                        skip_downgrade = False
                        if sub and (sub.photo_storage_path or "").startswith("http") and not explicit_photo:
                            try:
                                existing_bytes = CloudinaryStorageService.load_image_bytes(sub.photo_storage_path)
                                if existing_bytes:
                                    with Image.open(io.BytesIO(existing_bytes)) as ex_im, Image.open(io.BytesIO(clean_jpg)) as new_im:
                                        if (new_im.width * new_im.height) < (ex_im.width * ex_im.height):
                                            skip_downgrade = True
                                else:
                                    skip_downgrade = True
                            except Exception:
                                skip_downgrade = True
                        if not skip_downgrade:
                            already_stored_remote = bool(
                                sub
                                and sub.photo_sha256 == photo_sha
                                and (sub.photo_storage_path or "").startswith("http")
                            )
                            if already_stored_remote:
                                storage_url = sub.photo_storage_path
                            else:
                                storage_url = CloudinaryStorageService.upload_enrollment_portrait(
                                    file_bytes=clean_jpg,
                                    roll_number=roll,
                                )
                                if storage_url and storage_url.startswith("http"):
                                    newly_uploaded_urls.append(storage_url)
                            if sub:
                                old_path = sub.photo_storage_path
                                sub.full_name = full_name
                                sub.photo_storage_path = storage_url
                                sub.photo_sha256 = photo_sha
                                sub.photo_mime = "image/jpeg"
                                sub.status = EnrollmentSubmissionStatus.APPROVED
                                if not already_stored_remote and old_path and old_path != storage_url and old_path != "[DELETED]":
                                    old_urls_to_delete.append(old_path)
                            else:
                                cohort = db.get(Cohort, student.cohort_id)
                                dept = db.get(Department, cohort.department_id) if cohort else None
                                db.add(
                                    EnrollmentSubmission(
                                        id=str(uuid.uuid4()),
                                        roll_number=roll,
                                        full_name=full_name,
                                        institutional_email=student.institutional_email or f"{roll.lower()}@student.local",
                                        department=dept.code if dept else (dept_code or "GENERAL"),
                                        academic_year=academic_year or (cohort.name if cohort else "ALL"),
                                        cohort_id=student.cohort_id,
                                        photo_storage_path=storage_url,
                                        photo_sha256=photo_sha,
                                        photo_mime="image/jpeg",
                                        status=EnrollmentSubmissionStatus.APPROVED,
                                        consent_acknowledged=True,
                                        consent_revision=1,
                                    )
                                )
                                db.flush()
                except ValueError:
                    # Skip malformed portrait image while preserving metadata & vector sync.
                    pass
            elif explicit_clear:
                for sub in db.scalars(
                    select(EnrollmentSubmission).where(EnrollmentSubmission.roll_number == roll)
                ).all():
                    if sub.photo_storage_path and sub.photo_storage_path != "[DELETED]":
                        old_urls_to_delete.append(sub.photo_storage_path)
                    sub.photo_storage_path = "[DELETED]"
                    sub.status = EnrollmentSubmissionStatus.RECAPTURE_REQUIRED
                for prof in db.scalars(
                    select(EnrollmentProfile).where(EnrollmentProfile.student_id == student.id)
                ).all():
                    prof.is_active = False

            embeddings = dict(op.get("embeddings")) if isinstance(op.get("embeddings"), dict) else {}
            if explicit_photo and uploaded_clean_jpg is not None and not portrait_rejected_by_tombstone and not explicit_clear:
                if "mobilefacenet_512d_v1" not in embeddings or "sface_128d_v1" not in embeddings:
                    try:
                        import cv2
                        import numpy as np
                        from app.services.preprocessor import Preprocessor
                        from app.worker.adapters.arcface_adapter import (
                            ArcFaceMobileNetRecognizer,
                            SCRFD500MDetector,
                        )
                        from app.worker.adapters.detector_adapter import DetectorAdapter
                        from app.worker.adapters.recognizer_adapter import RecognizerAdapter

                        pil_clean = Image.open(io.BytesIO(uploaded_clean_jpg)).convert("RGB")
                        cv_clean = cv2.cvtColor(np.array(pil_clean), cv2.COLOR_RGB2BGR)
                        if "mobilefacenet_512d_v1" not in embeddings:
                            scrfd = SCRFD500MDetector()
                            boxes, _, kpss, _ = scrfd.detect(cv_clean, target_size=640, score_thresh=0.25)
                            if len(boxes) > 0 and len(kpss) > 0:
                                arc_vec = ArcFaceMobileNetRecognizer().align_and_extract(cv_clean, kpss[0]).tolist()
                                if arc_vec:
                                    embeddings["mobilefacenet_512d_v1"] = [round(float(x), 6) for x in arc_vec]
                        if "sface_128d_v1" not in embeddings:
                            rec = RecognizerAdapter(strict_mode=False)
                            dets = DetectorAdapter(strict_mode=True).detect_faces(pil_clean)
                            if dets and getattr(dets[0], "raw_face", None) is not None:
                                sf_vec = rec.align_and_compute_embedding(cv_clean, dets[0].raw_face).vector
                            else:
                                cw, ch = pil_clean.size
                                sf_vec = rec.compute_embedding(Preprocessor.extract_face_crop(pil_clean, (0.0, 0.0, 1.0, 1.0), margin=0.05)).vector
                            if sf_vec:
                                embeddings["sface_128d_v1"] = [round(float(x), 6) for x in sf_vec]
                    except Exception:
                        pass

            if not portrait_rejected_by_tombstone and not explicit_clear and embeddings:
                for ns, vec in embeddings.items():
                    if not isinstance(ns, str) or not isinstance(vec, list) or not vec:
                        continue
                    floats = [float(x) for x in vec]
                    existing_prof = db.scalar(
                        select(EnrollmentProfile).where(
                            EnrollmentProfile.student_id == student.id,
                            EnrollmentProfile.embedding_namespace == ns,
                        )
                    )
                    if existing_prof:
                        existing_prof.vector_data = floats
                        existing_prof.embedding_dimension = len(floats)
                        existing_prof.is_active = True
                        existing_prof.profile_version += 1
                    else:
                        db.add(
                            EnrollmentProfile(
                                id=str(uuid.uuid4()),
                                student_id=student.id,
                                model_artifact_id=f"mobile-sync-{ns}",
                                embedding_namespace=ns,
                                embedding_dimension=len(floats),
                                provenance_verified=True,
                                vector_data=floats,
                                profile_version=1,
                                is_active=True,
                            )
                        )

            db.add(
                AuditEvent(
                    session_id=None,
                    actor_id=user.id,
                    action=AuditAction.DEVELOPER_STUDENT_MODIFIED,
                    reason=f"Encrypted device sync upserted student {student.id}",
                    before_state={"student_id": student.id},
                    after_state={"student_id": student.id, "updated_at": now.isoformat()},
                    correlation_id=correlation_id,
                )
            )
            applied_op_ids.append(op_id)
            if touched_student_ids is not None:
                touched_student_ids.append(student.id)

    @staticmethod
    def build_encrypted_pull_bundle(
        db: Session,
        *,
        user: User,
        client_point_b64: str,
        since_cursor: Optional[str],
        metadata_only: bool = False,
    ) -> EncryptedEnvelope:
        SyncService._ensure_staff_actor(user)
        now = _utc_now()

        stmt = (
            select(Student)
            .options(selectinload(Student.cohort).selectinload(Cohort.department), selectinload(Student.profiles))
            # (updated_at, id) is a stable total order for cursor pagination:
            # batch pushes stamp many rows with one timestamp.
            .order_by(Student.updated_at.asc(), Student.id.asc())
        )
        if user.role not in (UserRole.SUPER_ADMIN, UserRole.DEVELOPER):
            if not user.department_id:
                raise PermissionDeniedError("Department assignment required.", reason_code="DEPARTMENT_ACCESS_RESTRICTED")
            stmt = stmt.join(Cohort, Student.cohort_id == Cohort.id).where(Cohort.department_id == user.department_id)

        if since_cursor and since_cursor.strip():
            parsed_since = datetime.fromisoformat(since_cursor.strip().replace("Z", "+00:00"))
            stmt = stmt.where(Student.updated_at > parsed_since)

        students = list(db.scalars(stmt).all())
        rolls = [s.roll_number for s in students]
        student_ids = [s.id for s in students]
        subs_by_roll: Dict[str, EnrollmentSubmission] = {}
        consent_by_sid: Dict[str, bool] = {}
        if student_ids:
            for cons in db.scalars(
                select(BiometricConsentRevision)
                .where(BiometricConsentRevision.student_id.in_(student_ids))
                .order_by(BiometricConsentRevision.revision.asc())
            ).all():
                consent_by_sid[cons.student_id] = bool(cons.granted)
        if rolls:
            for sub in db.scalars(
                select(EnrollmentSubmission)
                .where(EnrollmentSubmission.roll_number.in_(rolls))
                .order_by(EnrollmentSubmission.created_at.asc())
            ).all():
                subs_by_roll[sub.roll_number] = sub

        paths_to_fetch: Dict[str, str] = {}
        if not metadata_only:
            for s in students:
                if not s.is_active or s.lifecycle_status == StudentLifecycleStatus.WITHDRAWN:
                    continue
                if consent_by_sid.get(s.id) is False:
                    continue
                sub = subs_by_roll.get(s.roll_number)
                if sub and sub.status == EnrollmentSubmissionStatus.APPROVED:
                    raw_path = (sub.photo_storage_path or "").strip()
                    if raw_path and not _is_purged_marker(raw_path):
                        paths_to_fetch[s.roll_number] = raw_path

        portraits_by_roll: Dict[str, Optional[str]] = {}
        failed_fetch_rolls: set[str] = set()
        if paths_to_fetch:
            def _fetch_one(item: tuple[str, str]) -> tuple[str, Optional[str], bool]:
                roll_key, rp = item
                try:
                    loaded_bytes = CloudinaryStorageService.load_image_bytes(rp)
                    normalized = _normalize_pull_portrait_jpeg(loaded_bytes) if loaded_bytes else None
                    return roll_key, normalized, normalized is None
                except Exception:
                    return roll_key, None, True

            with ThreadPoolExecutor(max_workers=min(8, len(paths_to_fetch))) as pool:
                for roll_key, pb64, failed in pool.map(_fetch_one, paths_to_fetch.items()):
                    portraits_by_roll[roll_key] = pb64
                    if failed:
                        failed_fetch_rolls.add(roll_key)

        upserts: List[Dict[str, Any]] = []
        deletes: List[Dict[str, Any]] = []
        for s in students:
            upd_iso = (s.updated_at or s.created_at or now).isoformat()
            if not s.is_active or s.lifecycle_status == StudentLifecycleStatus.WITHDRAWN:
                deletes.append({
                    "student_id": s.id,
                    "roll_number": s.roll_number,
                    "updated_at": upd_iso,
                })
                continue

            dept_code = s.cohort.department.code if s.cohort and s.cohort.department else "ALL"
            ay_name = s.cohort.name if s.cohort else "ALL"
            consent_withdrawn = consent_by_sid.get(s.id) is False
            emb_map: Dict[str, List[float]] = {}
            if not metadata_only and not consent_withdrawn:
                for p in s.profiles:
                    if p.is_active and p.vector_data:
                        emb_map[p.embedding_namespace] = p.vector_data

            portrait_b64: Optional[str] = None if (metadata_only or consent_withdrawn) else portraits_by_roll.get(s.roll_number)
            portrait_deleted = consent_withdrawn
            portrait_fetch_failed = (not consent_withdrawn) and (s.roll_number in failed_fetch_rolls)
            sub = subs_by_roll.get(s.roll_number)
            if sub:
                raw_path = (sub.photo_storage_path or "").strip()
                if (
                    not raw_path
                    or _is_purged_marker(raw_path)
                    or sub.status in (
                        EnrollmentSubmissionStatus.REJECTED,
                        EnrollmentSubmissionStatus.WITHDRAWN,
                        EnrollmentSubmissionStatus.RECAPTURE_REQUIRED,
                    )
                ):
                    portrait_deleted = True

            upserts.append({
                "student_id": s.id,
                "roll_number": s.roll_number,
                "full_name": s.full_name,
                "department": dept_code,
                "academic_year": ay_name,
                "portrait_base64": portrait_b64,
                "portrait_deleted": portrait_deleted,
                "portrait_fetch_failed": portrait_fetch_failed,
                "embeddings": emb_map,
                "updated_at": upd_iso,
            })

        # Cursor = greatest updated_at actually returned (students are ordered
        # ascending, so it is the last row's stamp). Wall-clock `now` would
        # silently skip rows committed after the SELECT snapshot but stamped
        # before it. Empty page: retain the caller's cursor (or "" for a
        # never-synced client, which correctly forces a full pull next time).
        if students:
            last = students[-1]
            server_cursor = (last.updated_at or last.created_at or now).isoformat()
        elif since_cursor and since_cursor.strip():
            server_cursor = since_cursor.strip()
        else:
            server_cursor = ""

        bundle_bytes = json.dumps(
            {
                "server_cursor": server_cursor,
                "upserts": upserts,
                "deletes": deletes,
            },
            separators=(",", ":"),
        ).encode("utf-8")

        return SyncCryptoAuthority.encrypt_for_client(
            plaintext=bundle_bytes,
            client_point_b64=client_point_b64,
            aad=f"sync-pull:{user.id}",
        )

    @staticmethod
    def get_sync_status_summary(
        db: Session,
        *,
        user: User,
        since_cursor: Optional[str],
    ) -> Dict[str, Any]:
        """Lightweight metadata check so mobile can auto-apply small deltas silently and prompt only for big downloads."""
        SyncService._ensure_staff_actor(user)
        stmt = select(func.count(Student.id))
        active_stmt = select(func.count(Student.id)).where(
            Student.is_active.is_(True),
            Student.lifecycle_status != StudentLifecycleStatus.WITHDRAWN,
        )
        if user.role not in (UserRole.SUPER_ADMIN, UserRole.DEVELOPER):
            if not user.department_id:
                raise PermissionDeniedError("Department assignment required.", reason_code="DEPARTMENT_ACCESS_RESTRICTED")
            stmt = stmt.select_from(Student).join(Cohort, Student.cohort_id == Cohort.id).where(Cohort.department_id == user.department_id)
            active_stmt = active_stmt.select_from(Student).join(Cohort, Student.cohort_id == Cohort.id).where(Cohort.department_id == user.department_id)
        if since_cursor and since_cursor.strip():
            parsed_since = datetime.fromisoformat(since_cursor.strip().replace("Z", "+00:00"))
            stmt = stmt.where(Student.updated_at > parsed_since)
        pending_changes = int(db.scalar(stmt) or 0)
        server_active_count = int(db.scalar(active_stmt) or 0)
        # latest_cursor must be a row key a pull can resume from, not `now`:
        # use the greatest updated_at in scope (same scoping as the counts,
        # without the since filter). Empty scope retains the caller's cursor.
        max_stmt = select(func.max(Student.updated_at))
        if user.role not in (UserRole.SUPER_ADMIN, UserRole.DEVELOPER):
            max_stmt = max_stmt.select_from(Student).join(Cohort, Student.cohort_id == Cohort.id).where(Cohort.department_id == user.department_id)
        max_updated = db.scalar(max_stmt)
        if max_updated is not None:
            latest_cursor = max_updated.isoformat()
        elif since_cursor and since_cursor.strip():
            latest_cursor = since_cursor.strip()
        else:
            latest_cursor = ""
        requires_prompt = pending_changes > 8
        if pending_changes == 0:
            summary_text = "All student photos are up to date."
        elif requires_prompt:
            summary_text = f"{pending_changes} updated student photos are ready from the college server."
        else:
            summary_text = f"{pending_changes} small update(s) syncing silently."
        return {
            "pending_changes": pending_changes,
            "latest_cursor": latest_cursor,
            "requires_prompt": requires_prompt,
            "summary_text": summary_text,
            "server_active_count": server_active_count,
        }
