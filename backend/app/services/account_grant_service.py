"""Institutional account invitations and password recovery."""

from datetime import datetime, timedelta, timezone
import hashlib
import secrets

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import set_rls_session_context
from app.core.errors import AuthenticationError, BusinessRuleViolationError, PermissionDeniedError
from app.core.security import hash_password, verify_password
from app.domain.enums import AuditAction, UserRole
from app.domain.models.academic import Department, Faculty, User
from app.domain.models.account_grant import AccountGrant
from app.domain.models.audit import AuditEvent
from app.domain.models.student import Student
from app.schemas.auth import AccountInvitationRequest, AccountGrantResponse
from app.services.auth_service import AuthService


def _require_admin_password(actor: User, password: str) -> None:
    if actor.role not in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
        raise PermissionDeniedError(message="Administrator privileges are required.")
    if not verify_password(password, actor.hashed_password):
        raise AuthenticationError("Current password is incorrect.", reason_code="INVALID_CREDENTIALS")


def _issue(
    db: Session, actor: User, account: User, purpose: str, correlation_id: str,
) -> AccountGrantResponse:
    code = secrets.token_urlsafe(32)
    duration = timedelta(hours=24) if purpose == "SETUP" else timedelta(minutes=30)
    expires_at = datetime.now(timezone.utc) + duration
    db.add(AccountGrant(
        digest=hashlib.sha256(code.encode()).hexdigest(), user_id=account.id,
        account_version=account.token_version, purpose=purpose, issued_by=actor.id, expires_at=expires_at,
    ))
    db.add(AuditEvent(
        actor_id=actor.id, action=AuditAction.ACCOUNT_GRANT_ISSUED,
        reason="Administrator issued a one-time account code.",
        after_state={"user_id": account.id, "purpose": purpose},
        correlation_id=correlation_id,
    ))
    db.flush()
    return AccountGrantResponse(code=code, expires_at=expires_at, user_id=account.id)


def invite(
    db: Session, actor: User, request: AccountInvitationRequest, correlation_id: str,
) -> AccountGrantResponse:
    _require_admin_password(actor, request.current_password)
    department_id = request.department_id
    if actor.role == UserRole.ADMIN and (
        request.role == UserRole.ADMIN or not actor.department_id or actor.department_id != department_id
    ):
        raise PermissionDeniedError(message="This invitation is outside your department or role authority.")
    if db.get(Department, department_id) is None:
        raise BusinessRuleViolationError("Choose an existing department.", reason_code="INVALID_DEPARTMENT")
    student = None
    if request.role == UserRole.STUDENT:
        student = db.scalar(select(Student).where(Student.institutional_email == request.email))
        if not student or not student.cohort or student.cohort.department_id != department_id:
            raise BusinessRuleViolationError(
                "The student roster must contain this institutional email in the selected department.",
                reason_code="STUDENT_ROSTER_LINK_REQUIRED",
            )
    if request.role in (UserRole.FACULTY, UserRole.SUB_ADMIN) and not request.employee_id:
        raise BusinessRuleViolationError("Faculty invitations require an employee ID.", reason_code="FACULTY_PROFILE_REQUIRED")

    account = User(
        email=request.email, role=request.role, department_id=department_id,
        student_id=student.id if student else None, is_active=False, hashed_password="",
    )
    try:
        with db.begin_nested():
            db.add(account)
            db.flush()
            if request.employee_id and request.role in (UserRole.FACULTY, UserRole.SUB_ADMIN):
                db.add(Faculty(user_id=account.id, department_id=department_id,
                               employee_id=request.employee_id, full_name=request.full_name))
                db.flush()
    except IntegrityError as exc:
        raise BusinessRuleViolationError(
            "An account or faculty profile already uses these details.", reason_code="ACCOUNT_EXISTS",
        ) from exc
    return _issue(db, actor, account, "SETUP", correlation_id)


def recover(
    db: Session, actor: User, user_id: str, current_password: str, correlation_id: str,
) -> AccountGrantResponse:
    _require_admin_password(actor, current_password)
    account = AuthService.get_managed_account(db, user_id, actor)
    if account.role in (UserRole.SUPER_ADMIN, UserRole.DEVELOPER) or (
        actor.role == UserRole.ADMIN and account.role == UserRole.ADMIN
    ):
        raise PermissionDeniedError(message="This account requires institutional recovery.")
    if account.is_active:
        return _issue(db, actor, account, "RECOVERY", correlation_id)
    if not account.hashed_password:
        return _issue(db, actor, account, "SETUP", correlation_id)
    raise PermissionDeniedError(message="A suspended account must be reviewed by an administrator.")


def redeem(db: Session, code: str, password: str, correlation_id: str) -> None:
    now = datetime.now(timezone.utc)
    digest = hashlib.sha256(code.encode()).hexdigest()
    scoped = db.get_bind().dialect.name == "postgresql"
    if scoped:
        db.execute(text("SELECT set_config('app.account_grant_digest', :digest, true)"), {"digest": digest})
    grant = db.scalar(select(AccountGrant).where(
        AccountGrant.digest == digest, AccountGrant.consumed_at.is_(None), AccountGrant.expires_at > now,
    ).with_for_update())
    invalid = AuthenticationError("Account code is invalid or expired.", reason_code="ACCOUNT_CODE_INVALID")
    if grant is None:
        raise invalid

    grant.consumed_at = now
    db.flush()
    set_rls_session_context(db, user_id=grant.user_id)
    account = db.get(User, grant.user_id, populate_existing=True)
    setup = grant.purpose == "SETUP"
    if (account is None or account.token_version != grant.account_version
            or (setup and (account.is_active or account.hashed_password))
            or (not setup and not account.is_active)):
        raise invalid
    changed = db.execute(update(User).where(
        User.id == account.id, User.token_version == grant.account_version,
    ).values(
        hashed_password=hash_password(password), is_active=True,
        token_version=User.token_version + 1,
    )).rowcount
    if changed != 1:
        raise invalid
    db.add(AuditEvent(
        actor_id=account.id, action=AuditAction.ACCOUNT_GRANT_REDEEMED,
        reason="One-time account code redeemed and previous sessions invalidated.",
        after_state={"user_id": account.id, "purpose": grant.purpose},
        correlation_id=correlation_id,
    ))
    db.flush()
    if scoped:
        db.execute(text("SELECT set_config('app.account_grant_digest', '', true)"))
