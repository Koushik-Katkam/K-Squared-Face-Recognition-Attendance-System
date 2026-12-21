"""
K² FRS — Typed Environment Configuration and Secret Boundaries.
Adheres to Pydantic V2 and Clean Architecture principles.
"""

import base64
from datetime import date, datetime
import os
from pathlib import Path
import tempfile
from typing import List, Literal, Optional, Tuple
from urllib.parse import unquote, urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_default_db_path = Path(tempfile.gettempdir()) / "frs_dev.db"


def mask_database_url(url: str) -> str:
    """Masks user credentials in database URL to prevent credential leakage in logs or diagnostics."""
    try:
        parts = urlsplit(url)
        if parts.password:
            user = parts.username or ""
            host = parts.hostname or ""
            netloc = f"{user}:****@{host}"
            if parts.port:
                netloc += f":{parts.port}"
            return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
        return url
    except Exception:
        return "<masked_database_url>"


class Settings(BaseSettings):
    # Application identity
    APP_NAME: str = "K² FRS Control Plane"
    ENVIRONMENT: Literal["development", "staging", "production", "test"] = "development"
    DEBUG: bool = False
    API_V1_STR: str = "/api/v1"
    DEMO_ENABLED: bool = Field(
        default=True,
        description="Enable demo routes. Disabled by default in production; enabled only for dev/test",
    )

    # Server binding
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # CORS & Hosts
    ALLOWED_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]
    ALLOWED_HOSTS: List[str] = [
        "localhost",
        "127.0.0.1",
        "backend-api",
        "kucet.ac.in",
    ]

    # Security & Tokens
    SECRET_KEY: str = Field(
        default="dev_insecure_secret_key_change_in_production_min_32_bytes_len",
        description="Cryptographic secret key for signing JWT tokens",
    )
    ALGORITHM: str = "HS256"
    JWT_AUDIENCE: str = "frs-control-plane"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    AUTH_SESSION_MAX_HOURS: int = Field(default=168, ge=1)
    AUTH_MFA_ENCRYPTION_KEY: SecretStr = SecretStr("")
    AUTH_REQUIRE_PRIVILEGED_MFA: bool = False
    RECEIPT_SIGNING_KEY: SecretStr = SecretStr("")
    CAMPUS_TIMEZONE: str = "Asia/Kolkata"
    PHOTO_CAPTURE_ENABLED: bool = True

    # Persistence Store (Authoritative PostgreSQL in production; SQLite in dev/test)
    DATABASE_URL: str = Field(
        default=f"sqlite:///{_default_db_path.as_posix()}",
        description="Database connection string. PostgreSQL for production, SQLite for dev/test",
    )
    DATABASE_POOL_SIZE: int = 20
    DATABASE_MAX_OVERFLOW: int = 10
    DATABASE_TIMEOUT_SECONDS: int = 30
    DATABASE_CONNECT_TIMEOUT_SECONDS: int = Field(default=5, ge=1)
    DATABASE_STATEMENT_TIMEOUT_MS: int = Field(default=60_000, ge=0)
    DATABASE_POOL_RECYCLE: int = 1800
    DATABASE_POOL_PRE_PING: bool = True

    # Supabase Cloud Persistence & Auth Integration (optional, configured strictly via env)
    SUPABASE_URL: Optional[str] = None
    SUPABASE_KEY: Optional[str] = None
    SUPABASE_SECRET_KEY: Optional[str] = Field(
        default=None,
        description="Supabase Service Role Secret Key (configured via environment, never hardcoded in source)",
    )

    # Firebase Authentication Integration (Students, configured via env)
    FIREBASE_PROJECT_ID: Optional[str] = None
    FIREBASE_CREDENTIALS_PATH: Optional[str] = None
    FIREBASE_WEB_API_KEY: Optional[str] = None
    USE_FIREBASE_AUTH: bool = True

    # Google Sign-In OAuth Verification (configured via env, never hardcoded)
    GOOGLE_OAUTH_CLIENT_ID: Optional[str] = None
    USE_GOOGLE_AUTH: bool = True

    # End-to-End Encrypted Sync EC P-256 Private Key PEM (optional in dev; env-managed in prod)
    SYNC_E2EE_PRIVATE_KEY_PEM: SecretStr = SecretStr("")

    # Clerk Authentication Integration (Faculty, Admins, Super Admins, Developers)
    CLERK_SECRET_KEY: Optional[str] = None
    CLERK_PUBLISHABLE_KEY: Optional[str] = None
    NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: Optional[str] = None
    CLERK_FRONTEND_API_URL: Optional[str] = None
    CLERK_JWKS_URL: Optional[str] = None
    CLERK_ISSUER: Optional[str] = None
    USE_CLERK_AUTH: bool = True

    # Cloudinary Object Storage for Images & Biometrics
    CLOUDINARY_CLOUD_NAME: Optional[str] = Field(default=None, description="Cloudinary cloud name / product environment")
    CLOUDINARY_API_KEY: Optional[str] = Field(default=None, description="Cloudinary API Key")
    CLOUDINARY_API_SECRET: Optional[str] = Field(default=None, description="Cloudinary API Secret")
    CLOUDINARY_URL: Optional[str] = Field(default=None, description="Cloudinary connection URL")
    IMAGE_STORAGE_PROVIDER: Literal["cloudinary", "local"] = "cloudinary"

    # Ingress & File Protection
    MAX_UPLOAD_SIZE_MB: int = 50
    ALLOWED_IMAGE_TYPES: List[str] = ["image/jpeg", "image/png"]
    MAX_IMAGE_WIDTH: int = 16384
    MAX_IMAGE_HEIGHT: int = 16384
    STRIP_EXIF_METADATA: bool = True
    STORAGE_DIR: str = Field(
        default=str(Path(tempfile.gettempdir()) / "frs_storage" / "frames"),
        description="Path to shared frame storage accessible across backend API and vision worker containers",
    )

    # Vision Job Queue & Lease
    JOB_LEASE_TIMEOUT_SECONDS: int = 60
    JOB_MAX_RETRIES: int = 3
    JOB_POLL_INTERVAL_SECONDS: int = 2
    STRICT_CUDA_REQUIRED: bool = False
    USE_FINETUNED_MODEL: bool = False

    # Observability
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "text"
    REDACT_SENSITIVE_LOGS: bool = True
    LANGFUSE_PUBLIC_KEY: Optional[str] = None
    LANGFUSE_SECRET_KEY: Optional[str] = None
    LANGFUSE_BASE_URL: Optional[str] = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    @property
    def campus_zoneinfo(self) -> ZoneInfo:
        """Returns configured campus ZoneInfo (defaults to Asia/Kolkata)."""
        return ZoneInfo(self.CAMPUS_TIMEZONE)

    def campus_today(self) -> date:
        """Returns the current calendar date in the configured campus timezone."""
        return datetime.now(self.campus_zoneinfo).date()

    def resolved_clerk_publishable_key(self) -> Optional[str]:
        """Returns configured Clerk publishable key across backend/Next.js env aliases."""
        pk = (
            self.CLERK_PUBLISHABLE_KEY
            or self.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY
            or os.getenv("CLERK_PUBLISHABLE_KEY")
            or os.getenv("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY")
        )
        return pk.strip() if pk and pk.strip() else None

    def resolved_clerk_frontend_api_url(self) -> Optional[str]:
        """Resolves https://<clerk-domain> from CLERK_FRONTEND_API_URL or publishable key base64 payload."""
        if self.CLERK_FRONTEND_API_URL and self.CLERK_FRONTEND_API_URL.strip():
            return self.CLERK_FRONTEND_API_URL.strip().rstrip("/")
        pk = self.resolved_clerk_publishable_key()
        if not pk:
            return None
        parts = pk.split("_", 2)
        if len(parts) != 3:
            return None
        import base64
        encoded = parts[2]
        padded = encoded + "=" * (-len(encoded) % 4)
        try:
            host = base64.b64decode(padded).decode("utf-8").rstrip("$").strip()
            if host:
                return host if host.startswith("http") else f"https://{host}"
        except Exception:
            return None
        return None

    def resolved_clerk_issuer(self) -> Optional[str]:
        if self.CLERK_ISSUER and self.CLERK_ISSUER.strip():
            return self.CLERK_ISSUER.strip().rstrip("/")
        return self.resolved_clerk_frontend_api_url()

    def resolved_clerk_jwks_url(self) -> Optional[str]:
        if self.CLERK_JWKS_URL and self.CLERK_JWKS_URL.strip():
            return self.CLERK_JWKS_URL.strip()
        issuer = self.resolved_clerk_issuer()
        return f"{issuer}/.well-known/jwks.json" if issuer else None

    def resolved_cloudinary_credentials(self) -> Optional[Tuple[str, str, str]]:
        """Resolves (cloud_name, api_key, api_secret) from explicit settings/env or CLOUDINARY_URL."""
        cloud_name = self.CLOUDINARY_CLOUD_NAME or os.getenv("CLOUDINARY_CLOUD_NAME")
        api_key = self.CLOUDINARY_API_KEY or os.getenv("CLOUDINARY_API_KEY")
        api_secret = self.CLOUDINARY_API_SECRET or os.getenv("CLOUDINARY_API_SECRET")
        if cloud_name and api_key and api_secret:
            return cloud_name.strip(), api_key.strip(), api_secret.strip()

        raw_url = (self.CLOUDINARY_URL or os.getenv("CLOUDINARY_URL") or "").strip()
        if raw_url:
            parsed = urlsplit(raw_url)
            if parsed.scheme == "cloudinary" and parsed.username and parsed.password and parsed.hostname:
                return unquote(parsed.hostname), unquote(parsed.username), unquote(parsed.password)
        return None

    @field_validator("CAMPUS_TIMEZONE")
    @classmethod
    def validate_campus_timezone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Invalid CAMPUS_TIMEZONE '{v}': must be a valid IANA timezone.") from exc
        return v

    @property
    def sync_database_url(self) -> str:
        """Returns synchronous database URL dialect compatible with SQLAlchemy 2.0 sync engine."""
        url = self.DATABASE_URL
        if url.startswith("postgresql+asyncpg://"):
            return url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
        if url.startswith("sqlite+aiosqlite://"):
            return url.replace("sqlite+aiosqlite://", "sqlite://", 1)
        return url

    @property
    def masked_database_url(self) -> str:
        """Returns safe masked database URL string for logging and metrics."""
        return mask_database_url(self.DATABASE_URL)

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, v: str, info) -> str:
        """Enforce strict persistence boundary: PostgreSQL required in production & staging."""
        env = info.data.get("ENVIRONMENT", "development")
        if env in ("production", "staging"):
            if "sqlite" in v.lower():
                raise ValueError(
                    f"CRITICAL ARCHITECTURE VIOLATION: SQLite database URL is forbidden in {env} mode. Authoritative PostgreSQL persistence is mandatory."
                )
            if not (v.startswith("postgresql://") or v.startswith("postgresql+") or v.startswith("postgres://")):
                raise ValueError(
                    f"CRITICAL CONFIGURATION ERROR: Invalid PostgreSQL connection scheme in {env} mode. Expected 'postgresql://' or 'postgresql+psycopg2://', got '{v}'"
                )
        return v

    @field_validator("SECRET_KEY")
    @classmethod
    def validate_secret_key(cls, v: str, info) -> str:
        """Enforce strict fail-closed check for secret key in production and staging."""
        env = info.data.get("ENVIRONMENT", "development")
        if env in ("production", "staging"):
            if "insecure" in v.lower() or len(v) < 32:
                raise ValueError(
                    f"CRITICAL SECURITY FAILURE: In {env} mode, SECRET_KEY must be a cryptographically strong secret of at least 32 characters."
                )
        return v

    @field_validator("ALLOWED_HOSTS")
    @classmethod
    def validate_allowed_hosts(cls, v: List[str], info) -> List[str]:
        """Enforce strict host header validation: reject wildcard '*' in production."""
        env = info.data.get("ENVIRONMENT", "development")
        if env == "production" and ("*" in v or not v):
            raise ValueError(
                "CRITICAL SECURITY CONFIGURATION: Wildcard '*' in ALLOWED_HOSTS is strictly forbidden in production mode. Specify explicit domain hostnames."
            )
        return v

    @model_validator(mode="after")
    def validate_production_boundaries(self):
        """Validate deployment security settings before starting the API."""
        if self.ENVIRONMENT == "production" and "AUTH_REQUIRE_PRIVILEGED_MFA" not in self.model_fields_set:
            self.AUTH_REQUIRE_PRIVILEGED_MFA = True
        mfa_key = self.AUTH_MFA_ENCRYPTION_KEY.get_secret_value()
        if mfa_key or self.AUTH_REQUIRE_PRIVILEGED_MFA:
            try:
                key_bytes = base64.b64decode(mfa_key, altchars=b"-_", validate=True)
            except ValueError as exc:
                raise ValueError("AUTH_MFA_ENCRYPTION_KEY must encode 32 bytes using URL-safe base64.") from exc
            if len(key_bytes) != 32:
                raise ValueError("AUTH_MFA_ENCRYPTION_KEY must encode 32 bytes using URL-safe base64.")
        if self.ENVIRONMENT in ("production", "staging"):
            if self.ENVIRONMENT == "production":
                self.DEMO_ENABLED = False
            self.ALLOWED_ORIGINS = [
                orig for orig in self.ALLOWED_ORIGINS
                if not orig.endswith(".ngrok-free.dev") and "localhost" not in orig and "127.0.0.1" not in orig
            ]
            self.ALLOWED_HOSTS = [
                h for h in self.ALLOWED_HOSTS
                if not h.endswith(".ngrok-free.dev") and h not in ("localhost", "127.0.0.1", "0.0.0.0")
            ] or ["kucet.ac.in"]
        return self


settings = Settings()
