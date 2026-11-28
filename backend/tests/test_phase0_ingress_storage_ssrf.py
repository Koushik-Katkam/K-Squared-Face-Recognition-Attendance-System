"""
K² FRS — Phase 0 Adversarial Image Ingress, Storage Signed URL & SSRF Regression Tests.
"""

import io
from unittest.mock import patch
import pytest
from fastapi import HTTPException
from PIL import Image

from app.core.config import settings
from app.core.errors import IngressValidationError
from app.services.ingress_service import IngressService, read_upload_bounded, MAX_SAFE_IMAGE_PIXELS
from app.services.storage_service import CloudinaryStorageService


def test_bounded_upload_reader_rejects_oversized_chunked_stream():
    oversized = io.BytesIO(b"a" * 2048)
    with pytest.raises(HTTPException) as exc:
        read_upload_bounded(oversized, max_bytes=1024, chunk_size=256)
    assert exc.value.status_code == 413


def test_ingress_enforces_decompression_bomb_limit_and_rejects_corrupted_images(db_session):
    assert Image.MAX_IMAGE_PIXELS == MAX_SAFE_IMAGE_PIXELS

    # Malformed non-image bytes
    with pytest.raises(IngressValidationError) as exc_bad:
        IngressService.process_frame_upload(
            db=db_session,
            session_id="ses-x",
            batch_id="bat-x",
            frame_index=0,
            raw_bytes=b"not an image at all",
            correlation_id="corr-1",
        )
    assert exc_bad.value.reason_code == "DECODE_FAILED"

    # Unsupported GIF format rejected cleanly
    gif_buf = io.BytesIO()
    Image.new("RGB", (32, 32)).save(gif_buf, format="GIF")
    with pytest.raises(IngressValidationError) as exc_fmt:
        IngressService.process_frame_upload(
            db=db_session,
            session_id="ses-x",
            batch_id="bat-x",
            frame_index=0,
            raw_bytes=gif_buf.getvalue(),
            correlation_id="corr-2",
        )
    assert exc_fmt.value.reason_code == "UNSUPPORTED_FORMAT"


def test_signed_url_fails_closed_when_unconfigured_and_works_when_configured():
    CloudinaryStorageService._configured = False
    with patch.object(CloudinaryStorageService, "_ensure_configured", return_value=False):
        with pytest.raises(RuntimeError):
            CloudinaryStorageService.generate_signed_url("k2_frs/enrollments/sample")

    with patch.object(CloudinaryStorageService, "_ensure_configured", return_value=True), \
         patch("cloudinary.utils.cloudinary_url", return_value=("https://res.cloudinary.com/demo/image/authenticated/s--abc--/sample", {})):
        signed = CloudinaryStorageService.generate_signed_url("k2_frs/enrollments/sample", expiration_seconds=300)
        assert signed.startswith("https://res.cloudinary.com/")


def test_load_image_bytes_blocks_ssrf_targets():
    blocked_urls = [
        "http://169.254.169.254/latest/meta-data/",
        "https://127.0.0.1/admin",
        "https://localhost/secret",
        "https://evil.example.com/payload.jpg",
        "https://user:pass@res.cloudinary.com/demo.jpg",
        "ftp://res.cloudinary.com/demo.jpg",
    ]
    for bad_url in blocked_urls:
        with pytest.raises(ValueError):
            CloudinaryStorageService.load_image_bytes(bad_url)
