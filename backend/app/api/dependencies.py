"""
K² FRS — FastAPI Security & Route Dependencies.
Enforces scoped authentication, server-side RBAC, and request correlation tracing.
"""

import logging
import uuid
from typing import List, Optional
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.database import get_db, set_rls_session_context
from app.core.errors import AuthenticationError, PermissionDeniedError
from app.core.security import decode_access_token
from app.domain.enums import UserRole
from app.domain.models.academic import User, Faculty
from app.services.auth_session_service import validate_session
from app.services.mfa_service import enforce_session_policy

logger = logging.getLogger(__name__)
security_scheme = HTTPBearer(auto_error=False)


def get_correlation_id(x_correlation_id: Optional[str] = Header(None)) -> str:
    """Extracts or generates an immutable correlation ID for request tracing."""
    return x_correlation_id or f"req-{uuid.uuid4().hex[:12]}"


def get_current_account(
    auth: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Validates the Bearer token (internal JWT) from Authorization header only."""
    if not auth or not auth.credentials or auth.credentials in ("null", "undefined"):
        raise AuthenticationError("Authorization header missing or invalid Bearer token", reason_code="TOKEN_MISSING")

    raw_token = auth.credentials

    payload = decode_access_token(raw_token)

    # Session revocation hardening: raw Firebase/Clerk tokens must be exchanged for an institutional session token
    if payload.get("firebase") is not None or payload.get("clerk") is not None or payload.get("token_type") in ("firebase_id_token", "clerk_session_jwt"):
        raise AuthenticationError(
            "Direct external identity tokens are not permitted for institutional API requests. Please exchange your token via /api/v1/auth/firebase or /api/v1/auth/clerk.",
            reason_code="SESSION_TOKEN_REQUIRED",
        )

    if payload.get("purpose") != "access":
        raise AuthenticationError(
            "This token is not an API access token.",
            reason_code="INVALID_TOKEN_PURPOSE",
        )

    user_id = payload.get("user_id") or payload.get("sub")
    email = payload.get("email")
    payload_role = payload.get("role")
    payload_dept = payload.get("department_id")

    # Bootstrap RLS context for user lookup under restricted non-superuser roles (NEW-16)
    set_rls_session_context(
        db,
        user_id=str(user_id or ""),
        role=str(payload_role or "AUTHENTICATING"),
        department_id=str(payload_dept or ""),
        bypass_rls=False,
    )

    user = None
    if user_id:
        user = db.get(User, user_id)
    if not user and email:
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()

    if not user or not user.is_active:
        raise AuthenticationError("User is inactive or not found", reason_code="USER_NOT_ACTIVE")

    token_ver = payload.get("token_version")
    if token_ver is None or token_ver != user.token_version:
        raise AuthenticationError("Session has been revoked or expired. Please log in again.", reason_code="TOKEN_REVOKED")

    payload_role = payload.get("role")
    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    if payload_role and payload_role != user_role_val:
        raise AuthenticationError("User role permissions changed. Please re-authenticate.", reason_code="ROLE_CHANGED")

    set_rls_session_context(
        db,
        user_id=str(user.id),
        role=user_role_val,
        department_id=str(user.department_id or ""),
        bypass_rls=user.role == UserRole.SUPER_ADMIN,
    )

    session = validate_session(db, user, payload)
    enforce_session_policy(user, session)
    db.info["auth_session"] = session
    return user


def require_institutional_access(user: User) -> User:
    if user.role == UserRole.DEVELOPER:
        raise PermissionDeniedError(
            "Technical operator accounts are limited to account security and system health.",
            reason_code="ROLE_NOT_AUTHORIZED",
        )
    return user


def get_current_user(user: User = Depends(get_current_account)) -> User:
    return require_institutional_access(user)


def get_optional_current_user(
    auth: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
    db: Session = Depends(get_db),
) -> Optional[User]:
    """Optional bearer token authentication; returns None if unauthenticated without rejecting."""
    if not auth:
        return None
    try:
        return get_current_account(auth, db)
    except (AuthenticationError, SQLAlchemyError, ValueError) as exc:
        logger.debug("Optional bearer auth rejected: %s", exc)
        db.rollback()
        db.info.pop("auth_session", None)
        set_rls_session_context(db)
        return None


def require_roles(allowed_roles: List[UserRole]):
    """Allow listed institutional roles (and DEVELOPER only when explicitly included in allowed_roles)."""
    def role_checker(current_user: User = Depends(get_current_account)) -> User:
        user_role = current_user.role
        if user_role == UserRole.DEVELOPER and UserRole.DEVELOPER not in allowed_roles:
            require_institutional_access(current_user)
        is_authorized = user_role in allowed_roles

        # SUPER_ADMIN possesses campus-wide institutional authority and satisfies ADMIN, SUB_ADMIN, FACULTY requirements
        if user_role == UserRole.SUPER_ADMIN:
            if any(r in (UserRole.ADMIN, UserRole.SUB_ADMIN, UserRole.FACULTY) for r in allowed_roles):
                is_authorized = True
        # SUB_ADMIN inherits FACULTY privileges, but FACULTY cannot act as SUB_ADMIN
        elif user_role == UserRole.SUB_ADMIN and UserRole.FACULTY in allowed_roles:
            is_authorized = True

        if not is_authorized:
            raise PermissionDeniedError(
                message=f"Access denied: Operation requires one of {[r.value for r in allowed_roles]}.",
                reason_code="ROLE_NOT_AUTHORIZED",
            )
        return current_user
    return role_checker


def check_department_access(current_user: User, department_id: Optional[str]) -> None:
    """
    Enforces strict department scoping:
    - SUPER_ADMIN has campus-wide access across all departments.
    - ADMIN, SUB_ADMIN, and FACULTY are strictly restricted to their assigned department.
      If their department_id is missing/None, or target department_id is missing/None,
      they fail closed and cannot access any department.
    """
    require_institutional_access(current_user)
    if current_user.role == UserRole.SUPER_ADMIN:
        return

    if not department_id:
        raise PermissionDeniedError(
            message="Operation requires an assigned department context.",
            reason_code="DEPARTMENT_ACCESS_RESTRICTED",
        )

    if current_user.role in (UserRole.ADMIN, UserRole.SUB_ADMIN, UserRole.FACULTY):
        if not current_user.department_id or current_user.department_id != department_id:
            raise PermissionDeniedError(
                message=f"Access denied: User is isolated to department '{current_user.department_id}' and cannot access department '{department_id}'.",
                reason_code="DEPARTMENT_ACCESS_RESTRICTED",
            )


def get_current_faculty(
    current_user: User = Depends(require_roles([UserRole.FACULTY, UserRole.SUB_ADMIN, UserRole.ADMIN])),
    db: Session = Depends(get_db),
) -> Faculty:
    """Resolves the faculty profile linked to the authenticated user."""
    stmt = select(Faculty).where(Faculty.user_id == current_user.id)
    faculty = db.execute(stmt).scalar_one_or_none()
    if not faculty:
        raise PermissionDeniedError(
            message="Authenticated user does not have a linked faculty profile.",
            reason_code="FACULTY_PROFILE_NOT_FOUND",
        )
    return faculty
