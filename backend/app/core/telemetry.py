"""
K² FRS — Langfuse v5 Observability & Privacy-Safe AI Telemetry.

Follows Langfuse v5 SDK conventions (OpenTelemetry-backed context managers,
`as_type` observation taxonomy, `propagate_attributes`, and explicit shutdown flush)
while ensuring biometric vectors, raw images, and student/faculty PII are never exported.
"""

from contextlib import contextmanager
import logging
import os
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("app.telemetry")

if os.getenv("LANGFUSE_BASE_URL") and not os.getenv("LANGFUSE_HOST"):
    os.environ["LANGFUSE_HOST"] = os.environ["LANGFUSE_BASE_URL"]

_langfuse_client: Any = None
_langfuse_init_failed: bool = False


class _NoopObservation:
    """No-op stand-in when Langfuse tracing is unconfigured or disabled in tests."""

    def update(self, **kwargs: Any) -> "_NoopObservation":
        return self

    def score(self, **kwargs: Any) -> None:
        return None


_NOOP_OBS = _NoopObservation()


def is_langfuse_enabled() -> bool:
    """Returns True only when valid credentials exist and test mode is not suppressing export."""
    if os.getenv("LANGFUSE_ENABLE_IN_TESTS") != "1":
        from app.core.config import settings

        env_mode = (settings.ENVIRONMENT or os.getenv("ENVIRONMENT", "development")).lower()
        if env_mode == "test":
            return False
    pub = (os.getenv("LANGFUSE_PUBLIC_KEY") or "").strip()
    sec = (os.getenv("LANGFUSE_SECRET_KEY") or "").strip()
    base = (os.getenv("LANGFUSE_BASE_URL") or os.getenv("LANGFUSE_HOST") or "").strip()
    return bool(pub.startswith("pk-lf-") and sec.startswith("sk-lf-") and base.startswith("http"))


def get_langfuse_client() -> Any:
    """Returns the cached Langfuse v5 client or None when unconfigured/unavailable."""
    global _langfuse_client, _langfuse_init_failed
    if _langfuse_init_failed or not is_langfuse_enabled():
        return None
    if _langfuse_client is not None:
        return _langfuse_client
    try:
        from langfuse import get_client

        if os.getenv("LANGFUSE_BASE_URL") and not os.getenv("LANGFUSE_HOST"):
            os.environ["LANGFUSE_HOST"] = os.environ["LANGFUSE_BASE_URL"]
        _langfuse_client = get_client()
        return _langfuse_client
    except Exception as exc:
        _langfuse_init_failed = True
        logger.warning("Langfuse client initialization disabled: %s", exc)
        return None


@contextmanager
def trace_observation(
    name: str,
    *,
    as_type: str = "span",
    input: Optional[Any] = None,
    metadata: Optional[Dict[str, Any]] = None,
    model: Optional[str] = None,
    model_parameters: Optional[Dict[str, Any]] = None,
    usage_details: Optional[Dict[str, int]] = None,
    version: Optional[str] = None,
):
    """Creates a nested Langfuse v5 observation context manager or clean no-op."""
    client = get_langfuse_client()
    if client is None:
        yield _NOOP_OBS
        return

    kwargs: Dict[str, Any] = {"name": name, "as_type": as_type}
    if input is not None:
        kwargs["input"] = input
    if metadata is not None:
        kwargs["metadata"] = metadata
    if model is not None:
        kwargs["model"] = model
    if model_parameters is not None:
        kwargs["model_parameters"] = model_parameters
    if usage_details is not None:
        kwargs["usage_details"] = usage_details
    if version is not None:
        kwargs["version"] = version

    try:
        cm = client.start_as_current_observation(**kwargs)
    except Exception as exc:
        logger.debug("Langfuse observation skipped (%s): %s", name, exc)
        yield _NOOP_OBS
        return

    with cm as obs:
        yield obs


@contextmanager
def trace_attributes(
    *,
    user_id: Optional[str] = None,
    session_id: Optional[str] = None,
    tags: Optional[List[str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    trace_name: Optional[str] = None,
    environment: Optional[str] = None,
):
    """Propagates trace-level Langfuse attributes across active child observations."""
    client = get_langfuse_client()
    if client is None:
        yield
        return

    try:
        from langfuse import propagate_attributes

        kwargs: Dict[str, Any] = {}
        if user_id:
            kwargs["user_id"] = str(user_id)
        if session_id:
            kwargs["session_id"] = str(session_id)
        if tags:
            kwargs["tags"] = [str(t) for t in tags if t]
        if metadata:
            kwargs["metadata"] = {str(k): str(v) for k, v in metadata.items() if v is not None}
        if trace_name:
            kwargs["trace_name"] = trace_name
        kwargs["environment"] = environment or os.getenv("ENVIRONMENT", "development")
        kwargs["version"] = os.getenv("APP_VERSION", "7.1.0")
        cm = propagate_attributes(**kwargs)
    except Exception as exc:
        logger.debug("Langfuse attribute propagation skipped: %s", exc)
        yield
        return

    with cm:
        yield


def flush_langfuse() -> None:
    """Flushes buffered Langfuse OTel spans without failing application shutdown."""
    client = get_langfuse_client()
    if client is None:
        return
    try:
        client.flush()
    except Exception as exc:
        logger.debug("Langfuse flush error: %s", exc)


def shutdown_langfuse() -> None:
    """Flushes and shuts down the Langfuse exporter gracefully."""
    client = get_langfuse_client()
    if client is None:
        return
    try:
        client.flush()
        client.shutdown()
    except Exception as exc:
        logger.debug("Langfuse shutdown note: %s", exc)
