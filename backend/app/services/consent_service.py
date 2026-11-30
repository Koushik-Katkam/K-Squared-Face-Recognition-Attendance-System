"""Authoritative individual consent history for classroom recognition."""
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.domain.models.student import BiometricConsentRevision as Consent, Student


NOTICE_VERSION = "DPDP_ACT_2023_V1"
PURPOSE = "CLASSROOM_ATTENDANCE_RECOGNITION"


def current_consents():
    latest = (
        select(Consent.student_id, func.max(Consent.revision).label("revision"))
        .group_by(Consent.student_id)
        .subquery()
    )
    return select(Consent).join(
        latest, (Consent.student_id == latest.c.student_id) & (Consent.revision == latest.c.revision)
    )


def consenting_students():
    return current_consents().where(
        Consent.granted.is_(True), Consent.notice_version == NOTICE_VERSION, Consent.purpose == PURPOSE
    ).with_only_columns(Consent.student_id)


def lock_consent_revisions(db: Session, student_ids: set[str], *, exclusive: bool) -> None:
    """Serialize publishing recognition evidence against consent changes."""
    if db.get_bind().dialect.name != "postgresql":
        return
    statement = (
        "SELECT pg_advisory_xact_lock(16309, hashtext(:student_id))" if exclusive
        else "SELECT pg_advisory_xact_lock_shared(16309, hashtext(:student_id))"
    )
    for student_id in sorted(student_ids):
        db.execute(text(statement), {"student_id": student_id})


def record_consent(db: Session, student_id: str, granted: bool, actor_id: str, source: str):
    lock_consent_revisions(db, {student_id}, exclusive=True)
    # Serialize grants and withdrawals under the same stable student row, including the first revision.
    db.execute(select(Student.id).where(Student.id == student_id).with_for_update()).scalar_one()
    previous = db.scalar(select(func.max(Consent.revision)).where(Consent.student_id == student_id))
    record = Consent(
        student_id=student_id, revision=(previous or 0) + 1, granted=granted,
        recorded_by=actor_id, source=source, notice_version=NOTICE_VERSION, purpose=PURPOSE,
    )
    db.add(record)
    db.flush()
    return record
