"""
K² FRS — Authentication & User Management Service.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import secrets
from typing import Optional
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session
from app.core.errors import AuthenticationError, PermissionDeniedError, ResourceNotFoundError, BusinessRuleViolationError
from app.core.config import settings
from app.core.database import set_rls_session_context
from app.core.security import (
    DUMMY_PASSWORD_HASH, create_access_token, hash_password, password_hash_needs_upgrade,
    verify_clerk_session_token, verify_firebase_id_token, verify_google_id_token, verify_password,
)
from app.domain.enums import AuditAction, UserRole
from app.domain.models.audit import AuditEvent
from app.domain.models.academic import Cohort, Department, Faculty, User
from app.domain.models.student import Student
from app.domain.models.auth_session import AuthSession
from app.services import auth_session_service, mfa_service
from app.services.clerk_service import ClerkService
from app.schemas.auth import (
    ClerkDirectoryEntry,
    ClerkDirectoryResponse,
    ClerkLoginRequest,
    ClerkProvisionRequest,
    ClerkProvisionResponse,
    FirebaseLoginRequest,
    GoogleLoginRequest,
    LoginRequest,
    TokenResponse,
    UserCreate,
)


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
    def _provision_student_by_verified_email(
        db: Session,
        *,
        normalized_email: str,
        roll_number: Optional[str],
        firebase_uid: Optional[str],
        reason_prefix: str,
    ) -> User:
        """Matches a verified email or roll number to an unclaimed active student profile."""
        student = db.scalar(
            select(Student).where(
                func.lower(Student.institutional_email) == normalized_email,
                Student.is_active.is_(True),
            )
        )
        if not student and roll_number and roll_number.strip():
            roll_norm = roll_number.strip().upper()
            student = db.scalar(
                select(Student).where(
                    func.upper(Student.roll_number) == roll_norm,
                    Student.is_active.is_(True),
                )
            )
            if student and student.institutional_email and student.institutional_email.strip().lower() != normalized_email:
                raise PermissionDeniedError(
                    "This roll number is bound to a different institutional email address.",
                    reason_code="STUDENT_EMAIL_MISMATCH",
                )

        if not student:
            raise AuthenticationError(
                "This email is not matched to an active student record. Enter your roll number or contact your coordinator.",
                reason_code="USER_NOT_REGISTERED",
            )

        existing_claim = db.scalar(select(User.id).where(User.student_id == student.id))
        if existing_claim:
            raise PermissionDeniedError(
                "This student profile is already linked to an active login account.",
                reason_code="STUDENT_ALREADY_REGISTERED",
            )

        dept_id = db.scalar(select(Cohort.department_id).where(Cohort.id == student.cohort_id))
        if not student.institutional_email:
            student.institutional_email = normalized_email
        user = User(
            email=normalized_email,
            hashed_password=hash_password(secrets.token_urlsafe(32)),
            role=UserRole.STUDENT,
            department_id=dept_id,
            student_id=student.id,
            firebase_uid=firebase_uid,
            is_active=True,
        )
        db.add(user)
        db.flush()
        set_rls_session_context(db, user_id=user.id, role=UserRole.STUDENT.value, department_id=dept_id)
        db.add(AuditEvent(
            actor_id=user.id,
            action=AuditAction.FIREBASE_IDENTITY_LINKED if firebase_uid else AuditAction.USER_STATUS_CHANGED,
            reason=reason_prefix,
            before_state={"linked": False},
            after_state={"linked": True, "student_id": student.id},
            correlation_id=f"stu-signup-{user.id[:8]}",
        ))
        db.flush()
        return user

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
                    "Email verification is required before linking this account.",
                    reason_code="EMAIL_NOT_VERIFIED",
                )

            with _login_lookup(db, email=email):
                user = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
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
            user = AuthService._provision_student_by_verified_email(
                db,
                normalized_email=email.strip().lower(),
                roll_number=creds.roll_number,
                firebase_uid=firebase_uid,
                reason_prefix="Student self-registered via verified identity.",
            )

        return AuthService._complete_sign_in(db, user, creds.one_time_code, correlation_id)

    @staticmethod
    def authenticate_google_token(
        db: Session, creds: GoogleLoginRequest, correlation_id: str = "google-sign-in",
    ) -> TokenResponse:
        if not settings.USE_GOOGLE_AUTH:
            raise AuthenticationError("Google Sign-In is disabled.", reason_code="GOOGLE_DISABLED")

        decoded = verify_google_id_token(creds.id_token)
        email = decoded.get("email")
        if not email or not decoded.get("email_verified"):
            raise AuthenticationError(
                "A verified Google email address is required.",
                reason_code="EMAIL_NOT_VERIFIED",
            )
        normalized_email = str(email).strip().lower()
        with _login_lookup(db, email=normalized_email):
            user = db.scalar(select(User).where(func.lower(User.email) == normalized_email))

        if user:
            if not user.is_active:
                raise AuthenticationError("Institutional account is inactive.", reason_code="USER_INACTIVE")
            return AuthService._complete_sign_in(db, user, creds.one_time_code, correlation_id)

        user = AuthService._provision_student_by_verified_email(
            db,
            normalized_email=normalized_email,
            roll_number=creds.roll_number,
            firebase_uid=None,
            reason_prefix="Student registered via verified Google account.",
        )
        return AuthService._complete_sign_in(db, user, creds.one_time_code, correlation_id)

    @staticmethod
    def authenticate_clerk_token(
        db: Session, creds: ClerkLoginRequest, correlation_id: str = "clerk-sign-in",
    ) -> TokenResponse:
        if not settings.USE_CLERK_AUTH:
            raise AuthenticationError("Clerk authentication is disabled.", reason_code="CLERK_DISABLED")

        decoded = verify_clerk_session_token(creds.session_token)
        clerk_sub = decoded.get("sub")
        if not clerk_sub:
            raise AuthenticationError("Clerk subject missing from session token.", reason_code="CLERK_SUB_MISSING")

        candidate_emails: list[str] = []
        claim_email = decoded.get("email")
        if claim_email and decoded.get("email_verified"):
            candidate_emails.append(str(claim_email).strip().lower())

        if not candidate_emails:
            clerk_user = ClerkService.get_clerk_user(clerk_sub)
            if clerk_user.get("banned") or clerk_user.get("locked"):
                raise AuthenticationError("Clerk account is suspended.", reason_code="USER_INACTIVE")
            candidate_emails = ClerkService.extract_verified_emails(clerk_user)

        if not candidate_emails:
            raise AuthenticationError(
                "Clerk account does not have a verified email address.",
                reason_code="EMAIL_NOT_VERIFIED",
            )

        user: Optional[User] = None
        for cand in candidate_emails:
            with _login_lookup(db, email=cand):
                user = db.scalar(select(User).where(func.lower(User.email) == cand))
            if user:
                break

        if not user:
            raise AuthenticationError(
                f"Clerk email '{candidate_emails[0]}' is verified, but not yet authorized in the K² institutional directory.",
                reason_code="USER_NOT_REGISTERED",
            )

        role_enum = user.role if isinstance(user.role, UserRole) else UserRole(str(user.role))
        if role_enum == UserRole.STUDENT:
            raise PermissionDeniedError(
                "Student accounts must sign in or sign up using Firebase Authentication.",
                reason_code="CLERK_STAFF_ONLY",
            )
        if not user.is_active:
            raise AuthenticationError("Institutional account is inactive.", reason_code="USER_INACTIVE")

        return AuthService._complete_sign_in(db, user, creds.one_time_code, correlation_id)

    @staticmethod
    def list_clerk_directory(db: Session, actor: User) -> ClerkDirectoryResponse:
        if actor.role not in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
            raise PermissionDeniedError(message="Administrator privileges are required.")

        departments = {d.id: d.name for d in db.scalars(select(Department)).all()}
        stmt = select(User).where(User.role != UserRole.STUDENT).order_by(User.email)
        if actor.role == UserRole.ADMIN:
            stmt = stmt.where(
                User.department_id == actor.department_id,
                User.role.notin_([UserRole.SUPER_ADMIN.value, UserRole.DEVELOPER.value]),
            )
        local_users = {u.email.strip().lower(): u for u in db.scalars(stmt).all()}
        fac_names = {f.user_id: f.full_name for f in db.scalars(select(Faculty)).all()}

        clerk_configured = ClerkService.is_configured()
        clerk_users_by_email: dict[str, dict] = {}
        invitations_by_email: dict[str, dict] = {}
        if clerk_configured:
            for cu in ClerkService.list_users():
                for addr in ClerkService.extract_verified_emails(cu):
                    clerk_users_by_email.setdefault(addr, cu)
                for raw in cu.get("email_addresses") or []:
                    addr = (raw.get("email_address") or "").strip().lower()
                    if addr:
                        clerk_users_by_email.setdefault(addr, cu)
            for inv in ClerkService.list_invitations():
                addr = (inv.get("email_address") or "").strip().lower()
                if addr:
                    invitations_by_email.setdefault(addr, inv)

        all_emails = sorted(set(local_users) | (set(clerk_users_by_email) | set(invitations_by_email) if actor.role == UserRole.SUPER_ADMIN else set()))
        entries: list[ClerkDirectoryEntry] = []
        for email in all_emails:
            lu = local_users.get(email)
            cu = clerk_users_by_email.get(email)
            inv = invitations_by_email.get(email)
            if cu:
                status_str = "BANNED" if cu.get("banned") else "CLERK_ACTIVE"
            elif inv:
                status_str = "INVITED"
            else:
                status_str = "DIRECTORY_ONLY"
            role_val = None
            if lu:
                role_val = lu.role if isinstance(lu.role, UserRole) else UserRole(str(lu.role))
            clerk_name = None
            if cu:
                parts = [cu.get("first_name") or "", cu.get("last_name") or ""]
                joined = " ".join(p for p in parts if p).strip()
                clerk_name = joined or None
            entries.append(
                ClerkDirectoryEntry(
                    email=email,
                    local_user_id=lu.id if lu else None,
                    role=role_val,
                    department_id=lu.department_id if lu else None,
                    department_name=departments.get(lu.department_id) if (lu and lu.department_id) else None,
                    is_active=bool(lu.is_active) if lu else False,
                    clerk_user_id=cu.get("id") if cu else None,
                    clerk_status=status_str,
                    invitation_id=inv.get("id") if inv else None,
                    full_name=(fac_names.get(lu.id) if lu else None) or clerk_name,
                )
            )
        return ClerkDirectoryResponse(clerk_configured=clerk_configured, entries=entries)

    @staticmethod
    def provision_clerk_account(
        db: Session,
        actor: User,
        req: ClerkProvisionRequest,
        correlation_id: str,
    ) -> ClerkProvisionResponse:
        if actor.role not in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
            raise PermissionDeniedError(message="Administrator privileges are required.")

        target_role = req.role if isinstance(req.role, UserRole) else UserRole(str(req.role))
        department_id = req.department_id
        if actor.role == UserRole.ADMIN:
            if target_role in (UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER):
                raise PermissionDeniedError(
                    message="Department administrators may only provision FACULTY or SUB_ADMIN Clerk accounts.",
                    reason_code="ROLE_NOT_AUTHORIZED",
                )
            if not actor.department_id or (department_id and department_id != actor.department_id):
                raise PermissionDeniedError(
                    message="Department administrators may only provision accounts within their assigned department.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            department_id = actor.department_id

        if target_role in (UserRole.FACULTY, UserRole.SUB_ADMIN, UserRole.ADMIN):
            if not department_id:
                raise BusinessRuleViolationError(
                    "Department selection is required for FACULTY, SUB_ADMIN, and ADMIN roles.",
                    reason_code="DEPARTMENT_REQUIRED",
                )
            dept = db.get(Department, department_id)
            if not dept:
                raise ResourceNotFoundError("Department", department_id)
        else:
            department_id = None

        normalized_email = str(req.email).strip().lower()
        existing = db.scalar(select(User).where(func.lower(User.email) == normalized_email))
        if existing:
            existing_role = existing.role if isinstance(existing.role, UserRole) else UserRole(str(existing.role))
            if existing_role == UserRole.STUDENT:
                raise BusinessRuleViolationError(
                    "Student accounts must remain on Firebase Authentication and cannot be reassigned to Clerk staff roles.",
                    reason_code="STUDENT_CLERK_CONFLICT",
                )
            if actor.role == UserRole.ADMIN and (
                existing_role in (UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.DEVELOPER)
                or existing.department_id != actor.department_id
            ):
                raise PermissionDeniedError(
                    message="Department administrator cannot modify this institutional account.",
                    reason_code="DEPARTMENT_ACCESS_RESTRICTED",
                )
            existing.role = target_role
            existing.department_id = department_id
            existing.is_active = True
            existing.token_version += 1
            user = existing
        else:
            user = User(
                email=normalized_email,
                hashed_password=hash_password(secrets.token_urlsafe(32)),
                role=target_role,
                department_id=department_id,
                is_active=True,
            )
            db.add(user)
            db.flush()

        if target_role in (UserRole.FACULTY, UserRole.SUB_ADMIN):
            fac = db.scalar(select(Faculty).where(Faculty.user_id == user.id))
            if not fac:
                local_prefix = normalized_email.split("@", 1)[0][:18].upper()
                emp_id = (req.employee_id or f"FAC-{local_prefix}-{user.id[:6].upper()}").strip()
                db.add(
                    Faculty(
                        user_id=user.id,
                        department_id=department_id,
                        employee_id=emp_id,
                        full_name=(req.full_name or local_prefix.replace(".", " ").title())[:100],
                    )
                )
            elif req.full_name:
                fac.full_name = req.full_name.strip()[:100]
                fac.department_id = department_id

        clerk_result = ClerkService.invite_or_sync_user(
            email=normalized_email,
            role=target_role.value,
            department_id=department_id,
            send_invite=req.send_clerk_invite,
        )
        db.add(
            AuditEvent(
                actor_id=actor.id,
                action=AuditAction.USER_STATUS_CHANGED,
                reason=f"Provisioned/updated Clerk access ({target_role.value}).",
                after_state={
                    "user_id": user.id,
                    "role": target_role.value,
                    "department_id": department_id,
                    "clerk_status": clerk_result["status"],
                },
                correlation_id=correlation_id,
            )
        )
        db.commit()
        db.refresh(user)
        return ClerkProvisionResponse(
            user_id=user.id,
            email=user.email,
            role=target_role,
            department_id=user.department_id,
            is_active=user.is_active,
            clerk_status=clerk_result["status"],
            clerk_user_id=clerk_result.get("clerk_user_id"),
            invitation_id=clerk_result.get("invitation_id"),
        )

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
