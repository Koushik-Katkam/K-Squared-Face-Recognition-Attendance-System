"""
K² FRS — Authentication Endpoints.
"""

import hashlib
import hmac

from typing import Annotated

from fastapi.responses import JSONResponse
from pydantic import EmailStr

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from sqlalchemy.orm import Session
from app.api.dependencies import get_current_account, get_correlation_id, require_roles
from app.core.config import settings
from app.core.database import get_db
from app.domain.enums import UserRole
from app.domain.models.academic import User
from app.schemas.auth import (
    AuthProvidersConfigResponse,
    LoginRequest,
    MfaConfirmationRequest,
    MfaRecoveryCodesResponse,
    MfaRecoveryReplacementRequest,
    MfaSetupRequest,
    MfaSetupResponse,
    MfaStatus,
    TokenResponse,
    UserResponse,
    FirebaseLoginRequest,
    GoogleLoginRequest,
    ClerkDirectoryResponse,
    ClerkLoginRequest,
    ClerkProvisionRequest,
    ClerkProvisionResponse,
    UserStatusUpdateRequest,
    AccountGrantResponse,
    AccountInvitationRequest,
    AccountRecoveryRequest,
    RedeemAccountGrantRequest,
    AuthSessionResponse,
    ChangePasswordRequest,
    RevokeUserSessionsRequest,
)
from app.schemas.common import ResponseEnvelope
from app.services import account_grant_service, auth_session_service, mfa_service
from app.services.auth_service import AuthService
from app.services.clerk_service import ClerkService

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login", response_model=ResponseEnvelope[TokenResponse])
def login(
    creds: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Issues scoped JWT token for faculty or administrator."""
    account_key = hmac.new(
        settings.SECRET_KEY.encode(), creds.email.casefold().encode(), hashlib.sha256,
    ).hexdigest()
    limited, retry_after = request.app.state.login_account_limiter.is_rate_limited(account_key)
    if limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many sign-in attempts. Try again shortly.",
            headers={"Retry-After": str(retry_after)},
        )
    token = AuthService.authenticate_user(db, creds, correlation_id)
    return ResponseEnvelope(data=token, correlation_id=correlation_id)


@router.get("/providers", response_model=ResponseEnvelope[AuthProvidersConfigResponse])
def get_auth_providers(correlation_id: str = Depends(get_correlation_id)):
    """Returns non-secret client configuration for Sign-In providers."""
    pk = settings.resolved_clerk_publishable_key()
    fapi = settings.resolved_clerk_frontend_api_url()
    gclient = (settings.GOOGLE_OAUTH_CLIENT_ID or "").strip()
    return ResponseEnvelope(
        data=AuthProvidersConfigResponse(
            clerk_enabled=bool(settings.USE_CLERK_AUTH and fapi),
            clerk_publishable_key=pk if settings.USE_CLERK_AUTH else None,
            clerk_frontend_api_url=fapi if settings.USE_CLERK_AUTH else None,
            firebase_enabled=bool(settings.USE_FIREBASE_AUTH and settings.FIREBASE_PROJECT_ID),
            firebase_project_id=settings.FIREBASE_PROJECT_ID if settings.USE_FIREBASE_AUTH else None,
            firebase_api_key=settings.FIREBASE_WEB_API_KEY if settings.USE_FIREBASE_AUTH else None,
            google_enabled=bool(settings.USE_GOOGLE_AUTH and gclient),
            google_client_id=gclient if (settings.USE_GOOGLE_AUTH and gclient) else None,
        ),
        correlation_id=correlation_id,
    )


@router.post("/google", response_model=ResponseEnvelope[TokenResponse])
def google_login(
    creds: GoogleLoginRequest,
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Exchanges a verified Google ID token for a scoped session JWT."""
    token = AuthService.authenticate_google_token(db, creds, correlation_id)
    return ResponseEnvelope(data=token, correlation_id=correlation_id)


@router.post("/firebase", response_model=ResponseEnvelope[TokenResponse])
def firebase_login(
    creds: FirebaseLoginRequest,
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Exchanges a verified Firebase ID token for a scoped institutional JWT token (supports Student login & signup)."""
    token = AuthService.authenticate_firebase_token(db, creds, correlation_id)
    return ResponseEnvelope(data=token, correlation_id=correlation_id)


@router.post("/firebase/signup", response_model=ResponseEnvelope[TokenResponse])
def firebase_student_signup(
    creds: FirebaseLoginRequest,
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Completes Firebase student signup by matching verified Firebase identity against active student directory."""
    token = AuthService.authenticate_firebase_token(db, creds, correlation_id)
    return ResponseEnvelope(data=token, correlation_id=correlation_id)


@router.post("/clerk", response_model=ResponseEnvelope[TokenResponse])
def clerk_login(
    creds: ClerkLoginRequest,
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Exchanges a verified Clerk session JWT for a scoped K² institutional session JWT (staff/admins/developers)."""
    token = AuthService.authenticate_clerk_token(db, creds, correlation_id)
    return ResponseEnvelope(data=token, correlation_id=correlation_id)


@router.get("/clerk/directory", response_model=ResponseEnvelope[ClerkDirectoryResponse])
def list_clerk_directory(
    current_user: User = Depends(require_roles([UserRole.SUPER_ADMIN, UserRole.ADMIN])),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Lists Clerk staff/developer/admin users & pending invitations mapped against PostgreSQL roles."""
    return ResponseEnvelope(
        data=AuthService.list_clerk_directory(db, current_user),
        correlation_id=correlation_id,
    )


@router.post("/clerk/provision", response_model=ResponseEnvelope[ClerkProvisionResponse], status_code=201)
def provision_clerk_user(
    req: ClerkProvisionRequest,
    current_user: User = Depends(require_roles([UserRole.SUPER_ADMIN, UserRole.ADMIN])),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Authorizes/updates a staff/admin/developer email in PostgreSQL and sends a Clerk invitation or metadata sync."""
    res = AuthService.provision_clerk_account(db, current_user, req, correlation_id)
    return ResponseEnvelope(data=res, correlation_id=correlation_id)


@router.delete("/clerk/invitations/{invitation_id}", response_model=ResponseEnvelope[dict])
def revoke_clerk_invitation(
    invitation_id: Annotated[str, Path(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")],
    current_user: User = Depends(require_roles([UserRole.SUPER_ADMIN, UserRole.ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    """Revokes a pending Clerk email invitation."""
    ClerkService.revoke_invitation(invitation_id)
    return ResponseEnvelope(data={"invitation_id": invitation_id, "revoked": True}, correlation_id=correlation_id)


@router.get("/me", response_model=ResponseEnvelope[UserResponse])
def get_me(
    current_user: User = Depends(get_current_account),
    correlation_id: str = Depends(get_correlation_id),
):
    """Returns currently authenticated user profile."""
    return ResponseEnvelope(data=UserResponse.model_validate(current_user), correlation_id=correlation_id)


@router.post("/refresh", response_model=ResponseEnvelope[TokenResponse])
def refresh_token(
    current_user: User = Depends(get_current_account),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Issues a refreshed JWT token for the currently authenticated session."""
    refreshed = AuthService.refresh_user_token(db, current_user)
    return ResponseEnvelope(data=refreshed, correlation_id=correlation_id)


@router.post("/logout", response_model=ResponseEnvelope[dict])
def logout(
    current_user: User = Depends(get_current_account),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Revokes the current sign-in session."""
    AuthService.logout_user(db, current_user, correlation_id)
    return ResponseEnvelope(data={"message": "Logged out successfully. Session revoked."}, correlation_id=correlation_id)


@router.post("/change-password", response_model=ResponseEnvelope[dict])
def change_password(
    req: ChangePasswordRequest,
    current_user: User = Depends(get_current_account),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Changes password for the current user and revokes all older active sessions."""
    AuthService.change_password(db, current_user, req.current_password, req.new_password, correlation_id)
    return ResponseEnvelope(data={"message": "Password updated successfully. Prior sessions revoked."}, correlation_id=correlation_id)


@router.patch("/users/{user_id}/status", response_model=ResponseEnvelope[UserResponse])
def update_user_status(
    user_id: str,
    req: UserStatusUpdateRequest,
    current_user: User = Depends(require_roles([UserRole.SUPER_ADMIN, UserRole.ADMIN])),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Super Admin or Department Admin activates, suspends, or deactivates a user account."""
    updated = AuthService.update_user_status(
        db=db,
        target_user_id=user_id,
        is_active=req.is_active,
        actor=current_user,
        reason=req.reason,
        correlation_id=correlation_id,
    )
    return ResponseEnvelope(data=UserResponse.model_validate(updated), correlation_id=correlation_id)


@router.post("/users/{user_id}/revoke-sessions", response_model=ResponseEnvelope[dict])
def revoke_user_sessions(
    user_id: str,
    req: RevokeUserSessionsRequest,
    current_user: User = Depends(require_roles([UserRole.SUPER_ADMIN, UserRole.ADMIN])),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    AuthService.revoke_account_sessions(db, user_id, current_user, req.reason, correlation_id)
    return ResponseEnvelope(data={"user_id": user_id, "revoked": True}, correlation_id=correlation_id)


def _session_inventory(db: Session, account: User) -> list[AuthSessionResponse]:
    current = db.info.get("auth_session")
    return [
        AuthSessionResponse(
            id=session.id, created_at=session.created_at,
            last_refreshed_at=session.last_refreshed_at, expires_at=session.expires_at,
            current=current is not None and current.id == session.id,
        )
        for session in auth_session_service.list_sessions(db, account)
    ]


@router.get("/sessions", response_model=ResponseEnvelope[list[AuthSessionResponse]])
def list_current_account_sessions(
    current_user: User = Depends(get_current_account),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    return ResponseEnvelope(data=_session_inventory(db, current_user), correlation_id=correlation_id)


@router.delete("/sessions/{session_id}", response_model=ResponseEnvelope[dict])
def revoke_current_account_session(
    session_id: str,
    current_user: User = Depends(get_current_account),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    auth_session_service.revoke_session(
        db, current_user, session_id, current_user, "Revoked by account holder", correlation_id,
    )
    return ResponseEnvelope(data={"revoked": True}, correlation_id=correlation_id)


@router.get("/managed-account", response_model=ResponseEnvelope[UserResponse])
def find_managed_account(
    email: EmailStr,
    current_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    account = AuthService.find_managed_account(db, email, current_user)
    return ResponseEnvelope(data=UserResponse.model_validate(account), correlation_id=correlation_id)


@router.get("/users/{user_id}/sessions", response_model=ResponseEnvelope[list[AuthSessionResponse]])
def list_managed_account_sessions(
    user_id: str,
    current_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    account = AuthService.get_managed_account(db, user_id, current_user)
    return ResponseEnvelope(data=_session_inventory(db, account), correlation_id=correlation_id)


@router.post("/users/{user_id}/sessions/{session_id}/revoke", response_model=ResponseEnvelope[dict])
def revoke_managed_account_session(
    user_id: str,
    session_id: str,
    req: RevokeUserSessionsRequest,
    current_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    account = AuthService.get_managed_account(db, user_id, current_user)
    auth_session_service.revoke_session(db, account, session_id, current_user, req.reason, correlation_id)
    return ResponseEnvelope(data={"revoked": True}, correlation_id=correlation_id)


@router.post("/invitations", response_model=ResponseEnvelope[AccountGrantResponse], status_code=201)
def issue_invitation(
    req: AccountInvitationRequest,
    current_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    grant = account_grant_service.invite(db, current_user, req, correlation_id)
    return JSONResponse(
        status_code=201,
        content=ResponseEnvelope(data=grant, correlation_id=correlation_id).model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


@router.post("/users/{user_id}/recovery-code", response_model=ResponseEnvelope[AccountGrantResponse])
def issue_recovery(
    user_id: str,
    req: AccountRecoveryRequest,
    current_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    grant = account_grant_service.recover(db, current_user, user_id, req.current_password, correlation_id)
    return JSONResponse(
        content=ResponseEnvelope(data=grant, correlation_id=correlation_id).model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


@router.post("/account-code/redeem", response_model=ResponseEnvelope[dict])
def redeem_account_code(
    req: RedeemAccountGrantRequest,
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    account_grant_service.redeem(db, req.code, req.new_password, correlation_id)
    return ResponseEnvelope(data={"password_updated": True}, correlation_id=correlation_id)


@router.get("/mfa/status", response_model=ResponseEnvelope[MfaStatus])
def mfa_status(
    current_user: User = Depends(get_current_account),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    return ResponseEnvelope(
        data=MfaStatus.model_validate(mfa_service.status(db, current_user)), correlation_id=correlation_id,
    )


@router.post("/mfa/setup", response_model=ResponseEnvelope[MfaSetupResponse])
def begin_mfa_setup(
    req: MfaSetupRequest,
    current_user: User = Depends(get_current_account),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    result = ResponseEnvelope(
        data=MfaSetupResponse.model_validate(mfa_service.begin_enrollment(db, current_user, req.current_password)),
        correlation_id=correlation_id,
    )
    return JSONResponse(content=result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})


@router.post("/mfa/confirm", response_model=ResponseEnvelope[MfaRecoveryCodesResponse])
def confirm_mfa_setup(
    req: MfaConfirmationRequest,
    current_user: User = Depends(get_current_account),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    codes = mfa_service.confirm_enrollment(db, current_user, req.code, correlation_id)
    result = ResponseEnvelope(data=MfaRecoveryCodesResponse(recovery_codes=codes), correlation_id=correlation_id)
    return JSONResponse(content=result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})


@router.post("/mfa/recovery-codes", response_model=ResponseEnvelope[MfaRecoveryCodesResponse])
def replace_mfa_recovery_codes(
    req: MfaRecoveryReplacementRequest,
    current_user: User = Depends(get_current_account),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    codes = mfa_service.replace_recovery_codes(db, current_user, req.current_password, req.code, correlation_id)
    result = ResponseEnvelope(data=MfaRecoveryCodesResponse(recovery_codes=codes), correlation_id=correlation_id)
    return JSONResponse(content=result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})
