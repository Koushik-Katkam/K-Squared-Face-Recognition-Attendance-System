"""K2 FRS — Privacy-Scrubbed Optional Sentry Error Tracking.

Disabled by default unless SENTRY_DSN is explicitly configured.
Enforces send_default_pii=False and strips biometric vectors, portraits,
credentials, and student/faculty PII before any event leaves the host.
"""

import logging
import os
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


def _scrub_mapping(obj: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "[REDACTED_DEPTH]"
    if isinstance(obj, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in obj.items():
            if str(k).lower() in _SENSITIVE_KEYS:
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = _scrub_mapping(v, depth + 1)
        return cleaned
    if isinstance(obj, list):
        # Never export long numeric vectors (e.g., 128-D / 512-D embeddings)
        if len(obj) >= 16 and all(isinstance(x, (int, float)) for x in obj[:16]):
            return "[REDACTED_VECTOR]"
        return [_scrub_mapping(item, depth + 1) for item in obj[:50]]
    return obj


def scrub_sentry_event(event: Dict[str, Any], _hint: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Sentry before_send hook removing PII, tokens, and biometric payloads."""
    if not isinstance(event, dict):
        return None
    scrubbed = dict(event)
    scrubbed.pop("user", None)
    for section in ("request", "extra", "contexts", "tags"):
        if section in scrubbed:
            scrubbed[section] = _scrub_mapping(scrubbed[section])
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
        traces_sample_rate=0.0,
        before_send=scrub_sentry_event,
    )
    return True
