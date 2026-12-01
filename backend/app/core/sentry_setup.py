"""K2 FRS — Privacy-Scrubbed Optional Sentry Error Tracking.

Disabled by default unless SENTRY_DSN is explicitly configured.
Enforces send_default_pii=False and strips biometric vectors, portraits,
credentials, and student/faculty PII before any event leaves the host.
"""

import logging
import os
import re
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "password",
        "hashed_password",
        "secret",
        "secret_key",
        "access_token",
        "refresh_token",
        "id_token",
        "ticket",
        "one_time_code",
        "setup_key",
        "authenticator_uri",
        "recovery_codes",
        "recovery_hashes",
        "vector_data",
        "embedding",
        "embeddings",
        "photo",
        "face_crop_base64",
        "reference_photo_base64",
        "image_bytes",
        "roll_number",
        "full_name",
        "email",
        "institutional_email",
        "firebase_uid",
    }
)

_EMAIL_REGEX = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_AUTH_BEARER_REGEX = re.compile(r"(?:bearer\s+|(?:token|ticket)=)[a-zA-Z0-9_\-\.]+", re.IGNORECASE)
_ACCOUNT_CODE_REGEX = re.compile(r"(?:[0-9]{6}|[0-9a-fA-F]{32}|[A-Za-z0-9_-]{43})")
_ROLL_NUMBER_REGEX = re.compile(r"\b2[0-9]{9}\b|\bKU[0-9]{4,}\b", re.IGNORECASE)


def _scrub_text(text: Any) -> Any:
    if not isinstance(text, str):
        return text
    scrubbed = _EMAIL_REGEX.sub("[REDACTED_EMAIL]", text)
    scrubbed = _AUTH_BEARER_REGEX.sub("[REDACTED_TOKEN]", scrubbed)
    scrubbed = _ROLL_NUMBER_REGEX.sub("[REDACTED_ROLL]", scrubbed)
    return scrubbed


def _scrub_mapping(obj: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "[REDACTED_DEPTH]"
    if isinstance(obj, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in obj.items():
            k_lower = str(k).lower()
            is_account_code = k_lower == "code" and isinstance(v, str) and _ACCOUNT_CODE_REGEX.fullmatch(v)
            sensitive_key = k_lower in _SENSITIVE_KEYS or any(
                term in k_lower for term in ("password", "secret", "token", "cookie", "auth", "email", "roll")
            )
            if is_account_code or sensitive_key:
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = _scrub_mapping(v, depth + 1)
        return cleaned
    if isinstance(obj, list):
        # Never export long numeric vectors (e.g., 128-D / 512-D embeddings)
        if len(obj) >= 16 and all(isinstance(x, (int, float)) for x in obj[:16]):
            return "[REDACTED_VECTOR]"
        return [_scrub_mapping(item, depth + 1) for item in obj[:50]]
    if isinstance(obj, str):
        return _scrub_text(obj)
    return obj


def scrub_sentry_event(event: Dict[str, Any], _hint: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Sentry before_send hook removing PII, tokens, exception details, and biometric payloads."""
    if not isinstance(event, dict):
        return None
    scrubbed = dict(event)
    scrubbed.pop("user", None)

    # 1. Scrub standard mapping containers (request, extra, contexts, tags)
    for section in ("request", "extra", "contexts", "tags"):
        if section in scrubbed and isinstance(scrubbed[section], dict):
            scrubbed[section] = _scrub_mapping(scrubbed[section])

    # 2. Scrub exception messages and stack-frame variables
    if "exception" in scrubbed and isinstance(scrubbed["exception"], dict):
        values = scrubbed["exception"].get("values", [])
        if isinstance(values, list):
            for exc in values:
                if isinstance(exc, dict):
                    if "value" in exc:
                        exc["value"] = _scrub_text(exc["value"])
                    stacktrace = exc.get("stacktrace")
                    if isinstance(stacktrace, dict):
                        frames = stacktrace.get("frames", [])
                        if isinstance(frames, list):
                            for frame in frames:
                                if isinstance(frame, dict):
                                    frame.pop("vars", None)

    # 3. Scrub breadcrumbs
    if "breadcrumbs" in scrubbed and isinstance(scrubbed["breadcrumbs"], dict):
        bc_values = scrubbed["breadcrumbs"].get("values", [])
        if isinstance(bc_values, list):
            for bc in bc_values:
                if isinstance(bc, dict):
                    if "message" in bc:
                        bc["message"] = _scrub_text(bc["message"])
                    if "data" in bc:
                        bc["data"] = _scrub_mapping(bc["data"])

    # 4. Scrub logentry message
    if "logentry" in scrubbed and isinstance(scrubbed["logentry"], dict):
        if "message" in scrubbed["logentry"]:
            scrubbed["logentry"]["message"] = _scrub_text(scrubbed["logentry"]["message"])
        if "formatted" in scrubbed["logentry"]:
            scrubbed["logentry"]["formatted"] = _scrub_text(scrubbed["logentry"]["formatted"])

    return scrubbed


def init_sentry() -> bool:
    """Initializes Sentry SDK only when SENTRY_DSN is set and sentry_sdk is installed."""
    dsn = (os.getenv("SENTRY_DSN") or "").strip()
    if not dsn:
        return False

    try:
        import sentry_sdk  # type: ignore[import-not-found]
    except ImportError:
        logger.info("SENTRY_DSN is configured, but sentry-sdk is not installed; skipping Sentry init.")
        return False

    env_name = os.getenv("ENVIRONMENT", "development")
    sentry_sdk.init(
        dsn=dsn,
        environment=env_name,
        send_default_pii=False,
        max_request_body_size="never",
        traces_sample_rate=0.0,
        before_send=scrub_sentry_event,
    )
    return True
