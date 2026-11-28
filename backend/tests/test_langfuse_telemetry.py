"""
K² FRS — Langfuse Observability & Privacy-Safe Telemetry Tests.
"""

from unittest.mock import patch
from app.core import telemetry


def test_langfuse_disabled_by_default_in_test_environment(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("LANGFUSE_ENABLE_IN_TESTS", raising=False)
    assert telemetry.is_langfuse_enabled() is False
    assert telemetry.get_langfuse_client() is None

    with telemetry.trace_observation("test-span", input={"image_width": 640}) as obs:
        obs.update(output={"detections": 0})
    with telemetry.trace_attributes(session_id="ses-1", tags=["test"]):
        pass


def test_langfuse_trace_wrappers_invoke_client_when_enabled(monkeypatch):
    class FakeSpan:
        def __init__(self):
            self.updated = []

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def update(self, **kwargs):
            self.updated.append(kwargs)
            return self

    class FakeClient:
        def __init__(self):
            self.started = []
            self.flushed = 0

        def start_as_current_observation(self, **kwargs):
            self.started.append(kwargs)
            return FakeSpan()

        def flush(self):
            self.flushed += 1

    fake = FakeClient()
    monkeypatch.setattr(telemetry, "_langfuse_client", fake)
    monkeypatch.setattr(telemetry, "_langfuse_init_failed", False)
    from app.core.config import settings
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test-12345")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test-12345")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

    with telemetry.trace_observation("extract-face-embeddings", as_type="embedding", model="sface_128d_v1") as obs:
        obs.update(output={"extracted_count": 3})
    telemetry.flush_langfuse()

    assert fake.started[0]["name"] == "extract-face-embeddings"
    assert fake.started[0]["as_type"] == "embedding"
    assert fake.started[0]["model"] == "sface_128d_v1"
    assert fake.flushed == 1
