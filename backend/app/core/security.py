"""
K² FRS — Cryptographic Security, Password Hashing & JWT Management.
Uses NIST-approved PBKDF2-HMAC-SHA256 (standard library) and PyJWT for fail-safe operation.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import logging
import os
from typing import Any, Dict, Optional
import jwt
from app.core.config import settings
from app.core.errors import AuthenticationError

logger = logging.getLogger(__name__)


PASSWORD_ITERATIONS = 600_000
_PASSWORD_HASH_PREFIX = f"pbkdf2_sha256:{PASSWORD_ITERATIONS}:"
DUMMY_PASSWORD_HASH = f"{_PASSWORD_HASH_PREFIX}{'00' * 16}:{'00' * 32}"


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"{_PASSWORD_HASH_PREFIX}{salt.hex()}:{key.hex()}"


def password_hash_needs_upgrade(stored_hash: str) -> bool:
    return not stored_hash.startswith(_PASSWORD_HASH_PREFIX)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Accept the current format and the legacy password hash during migration."""
    try:
        if hashed_password.startswith(_PASSWORD_HASH_PREFIX):
            salt_hex, key_hex = hashed_password.removeprefix(_PASSWORD_HASH_PREFIX).split(":")
            iterations = PASSWORD_ITERATIONS
        else:
            salt_hex, key_hex = hashed_password.split(":")
            iterations = 100_000
        salt = bytes.fromhex(salt_hex)
        expected_key = bytes.fromhex(key_hex)
        if len(salt) != 16 or len(expected_key) != 32:
            return False
        computed_key = hashlib.pbkdf2_hmac("sha256", plain_password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(computed_key, expected_key)
    except (ValueError, TypeError, AttributeError):
        return False


def create_access_token(
    subject: str,
    role: str,
    additional_claims: Optional[Dict[str, Any]] = None,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Creates a signed, scoped JWT access token."""
    now = datetime.now(timezone.utc)
    if expires_delta is not None:
        expire = now + expires_delta
    else:
        expire = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    payload = {
        "sub": subject,
        "role": role,
        "token_version": 1,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
        "iss": settings.APP_NAME,
        "aud": settings.JWT_AUDIENCE,
        "purpose": "access",
    }
    if additional_claims:
        payload.update(additional_claims)

    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_access_token(token: str) -> Dict[str, Any]:
    """Decodes and validates a JWT token; fails closed if expired or altered."""
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            issuer=settings.APP_NAME,
            audience=settings.JWT_AUDIENCE,
            options={"require": ["exp", "iat", "iss", "sub", "aud", "purpose"]},
        )
        return payload
    except jwt.ExpiredSignatureError:
        raise AuthenticationError("Access token has expired", reason_code="TOKEN_EXPIRED")
    except jwt.InvalidTokenError:
        raise AuthenticationError("Invalid access token signature", reason_code="TOKEN_INVALID")


def init_firebase_admin() -> bool:
    """Initializes Firebase Admin SDK if not already initialized."""
    try:
        import firebase_admin
        from firebase_admin import credentials

        if firebase_admin._apps:
            return True

        cred_path = settings.FIREBASE_CREDENTIALS_PATH or os.environ.get("FIREBASE_CREDENTIALS_PATH")
        if cred_path and os.path.exists(cred_path):
            cred = credentials.Certificate(cred_path)
            firebase_admin.initialize_app(cred, {"projectId": settings.FIREBASE_PROJECT_ID})
            return True
        elif os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
            firebase_admin.initialize_app()
            return True
        elif settings.FIREBASE_PROJECT_ID:
            firebase_admin.initialize_app(options={"projectId": settings.FIREBASE_PROJECT_ID})
            return True
    except Exception as exc:
        logger.warning("Firebase Admin SDK initialization failed: %s", exc)
    return False


def verify_firebase_id_token(token: str) -> Dict[str, Any]:
    """
    Verifies a Firebase ID token with revocation checking enabled.
    Returns decoded token dictionary with user identifier and email.
    """
    try:
        from firebase_admin import auth as fb_auth

        init_firebase_admin()
        decoded = fb_auth.verify_id_token(token, check_revoked=True)
        return {
            "sub": decoded.get("uid"),
            "user_id": decoded.get("uid"),
            "email": decoded.get("email"),
            "email_verified": decoded.get("email_verified", False),
            "role": decoded.get("role"),
            "token_type": "firebase_id_token",
            "firebase": decoded,
        }
    except Exception as exc:
        raise AuthenticationError("Firebase identity could not be verified.", reason_code="FIREBASE_TOKEN_INVALID") from exc


_CLERK_JWK_CLIENTS: Dict[str, jwt.PyJWKClient] = {}


def _get_clerk_jwk_client(jwks_url: str) -> jwt.PyJWKClient:
    client = _CLERK_JWK_CLIENTS.get(jwks_url)
    if client is None:
        client = jwt.PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=300)
        _CLERK_JWK_CLIENTS[jwks_url] = client
    return client


def verify_clerk_session_token(token: str) -> Dict[str, Any]:
    """
    Verifies a Clerk RS256 session JWT against the configured Clerk JWKS endpoint
    and issuer. Returns decoded claims containing at least Clerk `sub`.
    """
    jwks_url = settings.resolved_clerk_jwks_url()
    issuer = settings.resolved_clerk_issuer()
    if not jwks_url or not issuer:
        raise AuthenticationError(
            "Clerk authentication is not configured on this server.",
            reason_code="CLERK_NOT_CONFIGURED",
        )
    try:
        jwk_client = _get_clerk_jwk_client(jwks_url)
        signing_key = jwk_client.get_signing_key_from_jwt(token)
        decoded = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=issuer,
            options={"verify_aud": False, "require": ["sub", "exp"]},
        )
        return {
            "sub": decoded.get("sub"),
            "email": decoded.get("email"),
            "email_verified": decoded.get("email_verified", False),
            "token_type": "clerk_session_jwt",
            "clerk": decoded,
        }
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Clerk session token has expired.", reason_code="CLERK_TOKEN_EXPIRED") from exc
    except Exception as exc:
        raise AuthenticationError("Clerk identity could not be verified.", reason_code="CLERK_TOKEN_INVALID") from exc


def verify_google_id_token(token: str) -> Dict[str, Any]:
    """
    Verifies a Google Sign-In OAuth2 ID token against configured Google client IDs.
    Returns decoded claims with verified email and Google subject (`sub`).
    """
    client_id = (settings.GOOGLE_OAUTH_CLIENT_ID or "").strip()
    if not client_id:
        raise AuthenticationError(
            "Google Sign-In is not configured on this server.",
            reason_code="GOOGLE_NOT_CONFIGURED",
        )
    try:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token as google_id_token

        decoded = google_id_token.verify_oauth2_token(
            token,
            google_requests.Request(),
            audience=client_id,
        )
        issuer = decoded.get("iss")
        if issuer not in ("accounts.google.com", "https://accounts.google.com"):
            raise ValueError("Invalid Google token issuer.")
        return {
            "sub": decoded.get("sub"),
            "email": decoded.get("email"),
            "email_verified": bool(decoded.get("email_verified", False)),
            "name": decoded.get("name"),
            "token_type": "google_id_token",
            "google": decoded,
        }
    except AuthenticationError:
        raise
    except Exception as exc:
        raise AuthenticationError(
            "Google Sign-In could not be verified.",
            reason_code="GOOGLE_TOKEN_INVALID",
        ) from exc
