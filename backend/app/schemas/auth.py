"""
K² FRS — Authentication & User Contracts.
"""

from datetime import datetime
from typing import Annotated, Literal, Optional
from pydantic import BaseModel, ConfigDict, EmailStr, StringConstraints
from app.domain.enums import UserRole


OneTimeCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
NewPassword = Annotated[str, StringConstraints(min_length=15, max_length=1024)]


class LoginRequest(BaseModel):
    email: EmailStr
    password: str
    one_time_code: Optional[OneTimeCode] = None


class FirebaseLoginRequest(BaseModel):
    id_token: str
    roll_number: Optional[str] = None
    one_time_code: Optional[OneTimeCode] = None
    remember: bool = True


class ClerkLoginRequest(BaseModel):
    session_token: str
    one_time_code: Optional[OneTimeCode] = None
    remember: bool = True


class GoogleLoginRequest(BaseModel):
    id_token: str
    roll_number: Optional[str] = None
    one_time_code: Optional[OneTimeCode] = None
    remember: bool = True


class AuthProvidersConfigResponse(BaseModel):
    clerk_enabled: bool
    clerk_publishable_key: Optional[str] = None
    clerk_frontend_api_url: Optional[str] = None
    firebase_enabled: bool
    firebase_project_id: Optional[str] = None
    firebase_api_key: Optional[str] = None
    google_enabled: bool = False
    google_client_id: Optional[str] = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int
    user_id: str
    role: UserRole
    email: str
    department_id: Optional[str] = None


class UserCreate(BaseModel):
    email: EmailStr
    password: NewPassword
    role: UserRole = UserRole.FACULTY
    department_id: Optional[str] = None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    role: UserRole
    department_id: Optional[str] = None
    firebase_uid: Optional[str] = None
    is_active: bool


class UserStatusUpdateRequest(BaseModel):
    is_active: bool
    reason: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: NewPassword


class FacultyProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    employee_id: str
    full_name: str
    department_id: str


class RevokeUserSessionsRequest(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=255)]


class AuthSessionResponse(BaseModel):
    id: str
    created_at: datetime
    last_refreshed_at: datetime
    expires_at: datetime
    current: bool


class AccountInvitationRequest(BaseModel):
    email: EmailStr
    role: Literal[UserRole.FACULTY, UserRole.SUB_ADMIN, UserRole.STUDENT, UserRole.ADMIN]
    department_id: Annotated[str, StringConstraints(min_length=1, max_length=36)]
    full_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
    employee_id: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]] = None
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class AccountRecoveryRequest(BaseModel):
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class AccountGrantResponse(BaseModel):
    code: str
    user_id: str
    expires_at: datetime


class RedeemAccountGrantRequest(BaseModel):
    code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_-]{43}$")]
    new_password: NewPassword


class MfaStatus(BaseModel):
    available: bool
    enrolled: bool
    required: bool


class MfaSetupRequest(BaseModel):
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class MfaSetupResponse(BaseModel):
    setup_key: str
    authenticator_uri: str
    expires_at: datetime


class MfaConfirmationRequest(BaseModel):
    code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9]{6}$")]


class MfaRecoveryReplacementRequest(MfaSetupRequest, MfaConfirmationRequest):
    pass


class MfaRecoveryCodesResponse(BaseModel):
    recovery_codes: list[str]


class ClerkDirectoryEntry(BaseModel):
    email: str
    local_user_id: Optional[str] = None
    role: Optional[UserRole] = None
    department_id: Optional[str] = None
    department_name: Optional[str] = None
    is_active: bool = False
    clerk_user_id: Optional[str] = None
    clerk_status: str
    invitation_id: Optional[str] = None
    full_name: Optional[str] = None


class ClerkDirectoryResponse(BaseModel):
    clerk_configured: bool
    entries: list[ClerkDirectoryEntry]


class ClerkProvisionRequest(BaseModel):
    email: EmailStr
    role: Literal[
        UserRole.FACULTY,
        UserRole.SUB_ADMIN,
        UserRole.ADMIN,
        UserRole.SUPER_ADMIN,
        UserRole.DEVELOPER,
    ]
    department_id: Optional[Annotated[str, StringConstraints(min_length=1, max_length=36)]] = None
    full_name: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]] = None
    employee_id: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]] = None
    send_clerk_invite: bool = True


class ClerkProvisionResponse(BaseModel):
    user_id: str
    email: str
    role: UserRole
    department_id: Optional[str] = None
    is_active: bool
    clerk_status: str
    clerk_user_id: Optional[str] = None
    invitation_id: Optional[str] = None
