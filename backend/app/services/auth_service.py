"""
K² FRS — Authentication & User Management Service.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session
from app.core.errors import AuthenticationError, PermissionDeniedError, ResourceNotFoundError, BusinessRuleViolationError
from app.core.config import settings
from app.core.database import set_rls_session_context
from app.core.security import (
    DUMMY_PASSWORD_HASH, create_access_token, hash_password, password_hash_needs_upgrade,
    verify_firebase_id_token, verify_password,
)
from app.domain.enums import AuditAction, UserRole
from app.domain.models.audit import AuditEvent
from app.domain.models.academic import User, Faculty
from app.domain.models.auth_session import AuthSession
from app.services import auth_session_service, mfa_service
from app.schemas.auth import LoginRequest, TokenResponse, UserCreate, FirebaseLoginRequest


@contextmanager
def _login_lookup(db: Session, *, email: str | None = None, firebase_uid: str | None = None):
    """Expose only the account named by this credential lookup until it finishes."""
    if db.get_bind().dialect.name != "postgresql":
        yield
        return
    statement = text(
        "SELECT set_config('app.login_email', :email, true),"
        " set_config('app.login_firebase_uid', :uid, true)"
    )
    db.execute(statement, {"email": email or "", "uid": firebase_uid or ""})
    try:
        yield
    finally:
        db.execute(statement, {"email": "", "uid": ""})


class AuthService:

    @staticmethod
    def _issue_user_token(
        db: Session, user: User, session: AuthSession | None = None, *,
        mfa_verified_at: datetime | None = None,
    ) -> TokenResponse:
        """Builds scoped claims and issues a fresh signed institutional JWT."""
        if not user.is_active:
            raise AuthenticationError("User account is inactive", reason_code="USER_INACTIVE")

        # Use the verified database identity for faculty lookup at initial login.
        role_str = user.role.value if isinstance(user.role, UserRole) else str(user.role)
        set_rls_session_context(db, user_id=user.id, role=role_str, department_id=user.department_id)
        faculty_id = None
        if user.role in (UserRole.FACULTY, UserRole.SUB_ADMIN):
            fac_result = db.execute(select(Faculty).where(Faculty.user_id == user.id))
            fac = fac_result.scalar_one_or_none()
            if fac:
                faculty_id = fac.id

        if session is None:
            session = auth_session_service.create_session(db, user, mfa_verified_at)
        now = datetime.now(timezone.utc)
        session_expiry = session.expires_at
        if session_expiry.tzinfo is None:
            session_expiry = session_expiry.replace(tzinfo=timezone.utc)
        lifetime = min(timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES), session_expiry - now)

        claims = {
            "user_id": user.id,
            "token_version": user.token_version,
            **auth_session_service.session_claims(session),
        }
        if user.department_id:
            claims["department_id"] = user.department_id
        if faculty_id:
            claims["faculty_id"] = faculty_id

        role_enum = user.role if isinstance(user.role, UserRole) else UserRole(role_str)
        token = create_access_token(
            subject=user.email,
            role=role_str,
            additional_claims=claims,
            expires_delta=lifetime,
        )
        return TokenResponse(
            access_token=token,
            expires_in_minutes=max(1, int(lifetime.total_seconds() + 59) // 60),
            user_id=user.id,
            role=role_enum,
            email=user.email,
            department_id=user.department_id,
        )

    @staticmethod
    def authenticate_firebase_token(
        db: Session, creds: FirebaseLoginRequest, correlation_id: str = "firebase-sign-in",
    ) -> TokenResponse:
        decoded = verify_firebase_id_token(creds.id_token)
        firebase_uid = decoded.get("uid") or decoded.get("user_id")
        if not firebase_uid:
            raise AuthenticationError("Firebase identity could not be verified", reason_code="FIREBASE_UID_MISSING")
        email = decoded.get("email")
        email_verified = decoded.get("email_verified", False)
        if isinstance(decoded.get("firebase"), dict):
            email_verified = decoded["firebase"].get("email_verified", email_verified)

        user = None
        with _login_lookup(db, firebase_uid=firebase_uid):
            user = db.scalar(select(User).where(User.firebase_uid == firebase_uid))

        if not user:
            if not email:
                raise AuthenticationError("Firebase token contains no verified email", reason_code="FIREBASE_EMAIL_MISSING")

            if not email_verified:
                raise AuthenticationError(
                    "Firebase email address has not been verified. Email verification is strictly required before institutional account linking.",
                    reason_code="EMAIL_NOT_VERIFIED",
                )

            with _login_lookup(db, email=email):
                user = db.scalar(select(User).where(User.email == email))
            if user and (not user.is_active or user.firebase_uid):
                raise AuthenticationError("Firebase identity could not be linked", reason_code="FIREBASE_LINK_DENIED")
            if user:
                set_rls_session_context(db, user_id=user.id, role=UserRole(user.role).value,
                                        department_id=user.department_id)
                linked = db.scalar(update(User).where(
                    User.id == user.id, User.firebase_uid.is_(None), User.is_active.is_(True),
                ).values(firebase_uid=firebase_uid).returning(User.id))
                if not linked:
                    raise AuthenticationError("Firebase identity could not be linked", reason_code="FIREBASE_LINK_DENIED")
                db.add(AuditEvent(
                    actor_id=user.id,
                    action=AuditAction.FIREBASE_IDENTITY_LINKED,
                    reason="Verified Firebase identity linked to the institutional account.",
                    before_state={"firebase_linked": False},
                    after_state={"firebase_linked": True},
                    correlation_id=f"fb-link-{user.id[:8]}",
                ))
                db.flush()

        if not user:
            raise AuthenticationError(
                "Firebase identity is not registered in the institutional directory.",
                reason_code="USER_NOT_REGISTERED",
            )

        return AuthService._complete_sign_in(db, user, creds.one_time_code, correlation_id)

    @staticmethod
    def authenticate_user(
        db: Session, creds: LoginRequest, correlation_id: str = "password-sign-in",
    ) -> TokenResponse:
        with _login_lookup(db, email=creds.email):
            user = db.scalar(select(User).where(User.email == creds.email))
        # Give unknown accounts the same password verification workload.
        valid_password = verify_password(creds.password, user.hashed_password if user else DUMMY_PASSWORD_HASH)
        if not user or not valid_password or not user.is_active:
            raise AuthenticationError("Invalid email or password", reason_code="INVALID_CREDENTIALS")

        if password_hash_needs_upgrade(user.hashed_password):
            set_rls_session_context(db, user_id=user.id, role=UserRole(user.role).value,
                                    department_id=user.department_id)
            upgraded = db.scalar(update(User).where(
                User.id == user.id, User.hashed_password == user.hashed_password, User.is_active.is_(True),
            ).values(hashed_password=hash_password(creds.password)).returning(User.id))
            if upgraded is None:
                raise AuthenticationError("Invalid email or password", reason_code="INVALID_CREDENTIALS")
        return AuthService._complete_sign_in(db, user, creds.one_time_code, correlation_id)

    @staticmethod
    def _complete_sign_in(
        db: Session, user: User, one_time_code: str | None, correlation_id: str,
    ) -> TokenResponse:
        set_rls_session_context(
            db, user_id=user.id, role=UserRole(user.role).value, department_id=user.department_id,
        )
        if not user.is_active:
            raise AuthenticationError("User account is inactive", reason_code="USER_INACTIVE")
        assurance = mfa_service.verify_login(db, user, one_time_code, correlation_id)
        return AuthService._issue_user_token(db, user, mfa_verified_at=assurance)

    @staticmethod
    def refresh_user_token(db: Session, user: User) -> TokenResponse:
        session = db.info.get("auth_session")
        if session is None:
            AuthService._rotate_token_version(db, user)
        else:
            auth_session_service.rotate_session(db, session)
        replacement = AuthService._issue_user_token(db, user, session)
        db.commit()
        return replacement

    @staticmethod
    def _rotate_token_version(db: Session, user: User, **changes) -> None:
        version = db.scalar(update(User).where(
            User.id == user.id, User.token_version == user.token_version, User.is_active.is_(True),
        ).values(token_version=User.token_version + 1, **changes).returning(User.token_version))
        if version is None:
            raise AuthenticationError("Session already revoked. Please sign in again.", reason_code="TOKEN_REVOKED")
        db.refresh(user)

    @staticmethod
    def logout_user(db: Session, user: User, correlation_id: str) -> None:
        session = db.info.get("auth_session")
        if session is None:
            AuthService._rotate_token_version(db, user)
        else:
            auth_session_service.revoke_session(db, user, session.id, user, "Signed out", correlation_id)
        db.commit()

    @staticmethod
    def change_password(
        db: Session, user: User, current_password: str, new_password: str, correlation_id: str,
    ) -> None:
        if not verify_password(current_password, user.hashed_password):
            raise AuthenticationError("Current password is incorrect", reason_code="INVALID_CREDENTIALS")
        if not 15 <= len(new_password) <= 1024 or new_password == current_password:
            raise BusinessRuleViolationError(
                "Choose a different password with 15 to 1024 characters.", reason_code="WEAK_PASSWORD",
            )
        AuthService._rotate_token_version(db, user, hashed_password=hash_password(new_password))
        db.add(AuditEvent(
            actor_id=user.id, action=AuditAction.USER_PASSWORD_CHANGED,
            reason="Account holder updated their password.", correlation_id=correlation_id,
        ))
        db.commit()

    @staticmethod
    def update_user_status(
        db: Session,
        target_user_id: str,
        is_active: bool,
        actor: User,
        reason: Optional[str] = None,
        correlation_id: str = "account-status",
    ) -> User:
        target = AuthService.get_managed_account(db, target_user_id, actor)

        previous = target.is_active
        if previous != is_active:
            db.execute(update(User).where(User.id == target.id).values(
                is_active=is_active, token_version=User.token_version + 1,
            ))
            db.add(AuditEvent(
                actor_id=actor.id,
                action=AuditAction.USER_STATUS_CHANGED,
                reason=(reason or "Institutional account status updated.")[:255],
                before_state={"user_id": target.id, "is_active": previous},
                after_state={"user_id": target.id, "is_active": is_active},
                correlation_id=correlation_id,
            ))
        db.commit()
        db.refresh(target)
        return target

    @staticmethod
    def get_managed_account(db: Session, target_user_id: str, actor: User) -> User:
        if actor.role not in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
            raise PermissionDeniedError(message="Administrator privileges are required.")
        target = db.get(User, target_user_id)
        if not target:
            raise ResourceNotFoundError("User", target_user_id)

        if actor.role == UserRole.ADMIN:
            if not actor.department_id or target.department_id != actor.department_id:
                raise PermissionDeniedError(
                    message="Department administrator can only manage user accounts within their assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            if target.role in (UserRole.DEVELOPER, UserRole.SUPER_ADMIN):
                raise PermissionDeniedError(
                    message="Department administrator cannot modify institutional or developer accounts.",
                    reason_code="ROLE_NOT_AUTHORIZED",
                )

        return target

    @staticmethod
    def find_managed_account(db: Session, email: str, actor: User) -> User:
        account_id = db.scalar(select(User.id).where(User.email == email))
        if account_id is None:
            raise ResourceNotFoundError("User", "account")
        return AuthService.get_managed_account(db, account_id, actor)

    @staticmethod
    def revoke_account_sessions(
        db: Session, target_user_id: str, actor: User, reason: str, correlation_id: str,
    ) -> None:
        target = AuthService.get_managed_account(db, target_user_id, actor)
        db.execute(update(User).where(User.id == target.id).values(token_version=User.token_version + 1))
        db.add(AuditEvent(
            actor_id=actor.id,
            action=AuditAction.USER_SESSIONS_REVOKED,
            reason=reason,
            after_state={"user_id": target.id},
            correlation_id=correlation_id,
        ))
        db.flush()

    @staticmethod
    def create_user(db: Session, data: UserCreate) -> User:
        user = User(
            email=data.email,
            hashed_password=hash_password(data.password),
            role=data.role,
            department_id=data.department_id,
        )
        db.add(user)
        db.flush()
        return user
