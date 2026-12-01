"""Create, validate, rotate and revoke individual sign-in sessions."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AuthenticationError, ResourceNotFoundError
from app.domain.enums import AuditAction
from app.domain.models.academic import User
from app.domain.models.audit import AuditEvent
from app.domain.models.auth_session import AuthSession


def create_session(db: Session, user: User, mfa_verified_at: datetime | None = None) -> AuthSession:
    now = datetime.now(timezone.utc)
    session = AuthSession(
        user_id=user.id, account_version=user.token_version,
        created_at=now, last_refreshed_at=now, mfa_verified_at=mfa_verified_at,
        expires_at=now + timedelta(hours=settings.AUTH_SESSION_MAX_HOURS),
    )
    db.add(session)
    db.flush()
    return session


def validate_session(db: Session, user: User, payload: dict) -> AuthSession | None:
    session_id = payload.get("sid")
    if session_id is None:
        if "session_generation" in payload:
            raise AuthenticationError("Invalid session claims.", reason_code="TOKEN_INVALID")
        return None
    session = db.scalar(select(AuthSession).where(
        AuthSession.id == session_id,
        AuthSession.user_id == user.id,
        AuthSession.account_version == user.token_version,
        AuthSession.generation == payload.get("session_generation"),
        AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > datetime.now(timezone.utc),
    ))
    if session is None:
        raise AuthenticationError("Session has expired or been revoked.", reason_code="TOKEN_REVOKED")
    return session


def session_claims(session: AuthSession | None) -> dict:
    return {"sid": session.id, "session_generation": session.generation} if session else {}


def rotate_session(db: Session, session: AuthSession) -> None:
    now = datetime.now(timezone.utc)
    row_count = db.execute(update(AuthSession).where(
        AuthSession.id == session.id,
        AuthSession.generation == session.generation,
        AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > now,
    ).execution_options(synchronize_session=False).values(
        generation=AuthSession.generation + 1,
        last_refreshed_at=now,
    )).rowcount
    if row_count != 1:
        raise AuthenticationError("Session has already changed. Sign in again.", reason_code="TOKEN_REVOKED")
    db.refresh(session)


def list_sessions(db: Session, user: User) -> list[AuthSession]:
    return list(db.scalars(select(AuthSession).where(
        AuthSession.user_id == user.id,
        AuthSession.account_version == user.token_version,
        AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > datetime.now(timezone.utc),
    ).order_by(AuthSession.created_at.desc(), AuthSession.id)))


def revoke_session(
    db: Session, user: User, session_id: str, actor: User, reason: str, correlation_id: str,
) -> None:
    revoked = db.execute(update(AuthSession).where(
        AuthSession.id == session_id,
        AuthSession.user_id == user.id,
        AuthSession.account_version == user.token_version,
        AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > datetime.now(timezone.utc),
    ).execution_options(synchronize_session=False).values(revoked_at=datetime.now(timezone.utc))).rowcount
    if not revoked:
        raise ResourceNotFoundError("AuthSession", session_id)
    db.add(AuditEvent(
        actor_id=actor.id, action=AuditAction.USER_SESSION_REVOKED,
        reason=reason, after_state={"user_id": user.id, "session_id": session_id},
        correlation_id=correlation_id,
    ))
    db.flush()
