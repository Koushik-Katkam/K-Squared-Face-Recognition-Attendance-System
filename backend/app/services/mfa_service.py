"""Time-based one-time passwords, one-use recovery codes, and secure enrollment."""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from urllib.parse import quote, urlencode

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AuthenticationError, BusinessRuleViolationError, PermissionDeniedError
from app.core.security import verify_password
from app.domain.enums import AuditAction, UserRole
from app.domain.models.academic import User
from app.domain.models.audit import AuditEvent
from app.domain.models.auth_session import AuthSession
from app.domain.models.mfa import MfaCredential

PRIVILEGED_ROLES = frozenset((UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.DEVELOPER))


def _key() -> Fernet:
    try:
        return Fernet(settings.AUTH_MFA_ENCRYPTION_KEY.get_secret_value().encode("ascii"))
    except (ValueError, UnicodeError) as exc:
        raise BusinessRuleViolationError(
            "The institution must configure authenticator key storage.", reason_code="MFA_KEY_UNAVAILABLE",
        ) from exc


def _secret(row: MfaCredential) -> bytes:
    try:
        data = _key().decrypt(row.encrypted_secret.encode("ascii"))
        account_id, value = data.split(b":", 1)
        if account_id != row.user_id.encode("ascii") or len(value) != 20:
            raise InvalidToken
        return value
    except (ValueError, InvalidToken) as exc:
        raise AuthenticationError(
            "Authenticator verification is unavailable. Contact your institution.",
            reason_code="MFA_CREDENTIAL_UNAVAILABLE",
        ) from exc


def totp_at_step(secret: bytes, step: int) -> str:
    digest = hmac.digest(secret, step.to_bytes(8, "big"), "sha1")
    offset = digest[-1] & 15
    truncated = int.from_bytes(digest[offset:offset + 4], "big") & 0x7fffffff
    return f"{truncated % 1_000_000:06d}"


def _verified_step(row: MfaCredential, code: str, now: datetime) -> int | None:
    if len(code) != 6 or not code.isascii() or not code.isdecimal():
        return None
    secret = _secret(row)
    step = int(now.timestamp()) // 30
    for candidate in (step, step - 1, step + 1):
        if candidate >= 0 and (row.last_step is None or candidate > row.last_step):
            if hmac.compare_digest(totp_at_step(secret, candidate), code):
                return candidate
    return None


def _digest(code: str) -> str:
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def _new_recovery_codes() -> tuple[list[str], list[str]]:
    codes = [secrets.token_hex(16) for _ in range(8)]
    return codes, [_digest(code) for code in codes]


def _update(db: Session, row: MfaCredential, **values) -> None:
    result = db.execute(
        update(MfaCredential).where(MfaCredential.user_id == row.user_id, MfaCredential.revision == row.revision)
        .values(revision=MfaCredential.revision + 1, **values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise AuthenticationError("Authenticator verification changed. Try a fresh code.", reason_code="MFA_CODE_INVALID")


def _audit(db: Session, user_id: str, action: AuditAction, correlation_id: str, reason: str) -> None:
    db.add(AuditEvent(actor_id=user_id, action=action, reason=reason, correlation_id=correlation_id))


def _lock_privileged_account(db: Session, user: User) -> None:
    if user.role not in PRIVILEGED_ROLES:
        raise PermissionDeniedError("Authenticator settings are available for privileged accounts.")
    # Lock the account before touching its MFA row, including the first enrollment.
    locked = db.scalar(select(User.id).where(
        User.id == user.id, User.role == user.role, User.is_active.is_(True),
        User.token_version == user.token_version,
    ).with_for_update(key_share=True))
    if locked is None:
        raise AuthenticationError("Sign in again to manage your authenticator.", reason_code="TOKEN_REVOKED")


def status(db: Session, user: User) -> dict:
    row = db.get(MfaCredential, user.id)
    return {
        "available": user.role in PRIVILEGED_ROLES and bool(settings.AUTH_MFA_ENCRYPTION_KEY.get_secret_value()),
        "enrolled": bool(row and row.enrolled_at),
        "required": settings.AUTH_REQUIRE_PRIVILEGED_MFA and user.role in PRIVILEGED_ROLES,
    }


def begin_enrollment(db: Session, user: User, password: str) -> dict:
    _lock_privileged_account(db, user)
    if not verify_password(password, user.hashed_password):
        raise AuthenticationError("Current password is incorrect.", reason_code="INVALID_CREDENTIALS")

    row = db.get(MfaCredential, user.id, populate_existing=True)
    if row and row.enrolled_at:
        raise BusinessRuleViolationError("An authenticator is already enrolled.", reason_code="MFA_ALREADY_ENROLLED")
    secret = secrets.token_bytes(20)
    encrypted = _key().encrypt(user.id.encode("ascii") + b":" + secret).decode("ascii")
    expiry = datetime.now(timezone.utc) + timedelta(minutes=10)
    if row is None:
        db.add(MfaCredential(user_id=user.id, encrypted_secret=encrypted, pending_expires_at=expiry))
    else:
        _update(db, row, encrypted_secret=encrypted, pending_expires_at=expiry)
    db.flush()

    setup_key = base64.b32encode(secret).decode("ascii")
    issuer = "KUCET FRS"
    parameters = urlencode({
        "secret": setup_key, "issuer": issuer, "algorithm": "SHA1", "digits": 6, "period": 30,
    })
    label = quote(f"{issuer}:{user.email}", safe=":")
    return {"setup_key": setup_key, "authenticator_uri": f"otpauth://totp/{label}?{parameters}", "expires_at": expiry}


def confirm_enrollment(db: Session, user: User, code: str, correlation_id: str) -> list[str]:
    _lock_privileged_account(db, user)
    now = datetime.now(timezone.utc)
    row = db.scalar(select(MfaCredential).where(
        MfaCredential.user_id == user.id, MfaCredential.enrolled_at.is_(None),
        MfaCredential.pending_expires_at > now,
    ).execution_options(populate_existing=True))
    if row is None:
        raise BusinessRuleViolationError("Start a fresh authenticator setup first.", reason_code="MFA_SETUP_EXPIRED")
    step = _verified_step(row, code, now)
    if step is None:
        raise AuthenticationError("Enter a valid authenticator code.", reason_code="MFA_CODE_INVALID")
    codes, digests = _new_recovery_codes()
    _update(db, row, enrolled_at=now, last_step=step, recovery_hashes=digests)
    # The new factor must be used to create the next session, including in rollout mode.
    db.execute(update(User).where(User.id == user.id).values(token_version=User.token_version + 1))
    _audit(db, user.id, AuditAction.MFA_ENROLLED, correlation_id, "Privileged account enrolled an authenticator.")
    db.flush()
    return codes


def verify_login(db: Session, user: User, code: str | None, correlation_id: str) -> datetime | None:
    if user.role not in PRIVILEGED_ROLES:
        return None
    _lock_privileged_account(db, user)
    row = db.get(MfaCredential, user.id, populate_existing=True)
    if row is None or row.enrolled_at is None:
        if settings.AUTH_REQUIRE_PRIVILEGED_MFA:
            raise AuthenticationError("Authenticator enrollment is required.", reason_code="MFA_ENROLLMENT_REQUIRED")
        return None
    if not code:
        raise AuthenticationError("Enter an authenticator or recovery code.", reason_code="MFA_CODE_REQUIRED")
    now = datetime.now(timezone.utc)
    step = _verified_step(row, code, now)
    if step is not None:
        _update(db, row, last_step=step)
        return now
    if len(code) == 32 and code.isascii():
        digest = _digest(code.lower())
        if any(hmac.compare_digest(item, digest) for item in row.recovery_hashes):
            _update(db, row, recovery_hashes=[item for item in row.recovery_hashes if item != digest])
            _audit(db, user.id, AuditAction.MFA_RECOVERY_USED, correlation_id, "Privileged account used a recovery code.")
            return now
    raise AuthenticationError("The authenticator or recovery code is invalid or already used.", reason_code="MFA_CODE_INVALID")


def replace_recovery_codes(
    db: Session, user: User, password: str, code: str, correlation_id: str,
) -> list[str]:
    _lock_privileged_account(db, user)
    if not verify_password(password, user.hashed_password):
        raise AuthenticationError("Current password is incorrect.", reason_code="INVALID_CREDENTIALS")
    row = db.get(MfaCredential, user.id, populate_existing=True)
    step = _verified_step(row, code, datetime.now(timezone.utc)) if row and row.enrolled_at else None
    if row is None or step is None:
        raise AuthenticationError("Enter a fresh authenticator code.", reason_code="MFA_CODE_INVALID")
    codes, digests = _new_recovery_codes()
    _update(db, row, last_step=step, recovery_hashes=digests)
    _audit(db, user.id, AuditAction.MFA_RECOVERY_REPLACED, correlation_id, "Privileged account replaced recovery codes.")
    db.flush()
    return codes


def enforce_session_policy(user: User, session: AuthSession | None) -> None:
    if (settings.AUTH_REQUIRE_PRIVILEGED_MFA and user.role in PRIVILEGED_ROLES
            and (session is None or session.mfa_verified_at is None)):
        raise AuthenticationError("Sign in with your authenticator.", reason_code="MFA_SESSION_REQUIRED")
