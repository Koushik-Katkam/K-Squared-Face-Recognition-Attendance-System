"""
K² FRS — Image Ingress Validation, Metadata Stripping & Storage Service.
Rejects malformed uploads, decompression bombs, unbounded streams, and strips EXIF/GPS metadata.
"""

import hashlib
import io
import logging
import uuid
from pathlib import Path
from typing import BinaryIO
from fastapi import HTTPException, status
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.errors import (
    BusinessRuleViolationError,
    IdempotencyConflictError,
    IngressValidationError,
    ResourceNotFoundError,
    StateTransitionError,
)
from app.domain.enums import JobState, JobType, SessionState
from app.domain.models.session import AttendanceSession
from app.domain.models.capture import CaptureBatch, Frame
from app.domain.models.job import VisionJob
from app.services.storage_service import CloudinaryStorageService

logger = logging.getLogger(__name__)

# Protect server memory from billion-pixel ZIP/PNG decompression bombs (~40 MP ceiling)
MAX_SAFE_IMAGE_PIXELS = 40_000_000
Image.MAX_IMAGE_PIXELS = MAX_SAFE_IMAGE_PIXELS


def read_upload_bounded(file_obj: BinaryIO, max_bytes: int | None = None, chunk_size: int = 65536) -> bytes:
    """
    Reads an uploaded file stream in bounded chunks so chunked requests without Content-Length
    cannot exhaust server RAM before payload limits are enforced (SEC-06).
    """
    limit = max_bytes if max_bytes is not None else (settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024)
    chunks: list[bytes] = []
    total_read = 0
    while True:
        chunk = file_obj.read(chunk_size)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > limit:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Uploaded file exceeds maximum allowed size of {limit} bytes.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


class IngressService:

    @classmethod
    def get_storage_dir(cls) -> Path:
        """Returns the configured shared storage directory, creating it if needed."""
        storage_path = Path(settings.STORAGE_DIR).resolve()
        storage_path.mkdir(parents=True, exist_ok=True)
        return storage_path

    @classmethod
    def process_frame_upload(
        cls,
        db: Session,
        session_id: str,
        batch_id: str,
        frame_index: int,
        raw_bytes: bytes,
        correlation_id: str,
    ) -> Frame:
        """
        Validates, sanitizes, hashes, and stores an incoming classroom photo frame.
        """
        if not settings.PHOTO_CAPTURE_ENABLED:
            raise BusinessRuleViolationError(
                message="Classroom photo capture is disabled for this deployment; complete manual roll call instead.",
                reason_code="PHOTO_CAPTURE_DISABLED",
            )

        cls.get_storage_dir()

        max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
        if not raw_bytes:
            raise IngressValidationError(
                message="Zero-byte image payload rejected.",
                reason_code="EMPTY_PAYLOAD",
            )
        if len(raw_bytes) > max_bytes:
            raise IngressValidationError(
                message=f"Uploaded image exceeds maximum allowed limit of {settings.MAX_UPLOAD_SIZE_MB}MB.",
                reason_code="PAYLOAD_TOO_LARGE",
                details={"size_bytes": len(raw_bytes), "max_allowed": max_bytes},
            )

        # Decode, format check, and decompression bomb verification
        try:
            Image.MAX_IMAGE_PIXELS = MAX_SAFE_IMAGE_PIXELS
            probe_img = Image.open(io.BytesIO(raw_bytes))
            fmt = (probe_img.format or "").upper()
            if fmt not in ("JPEG", "JPG", "PNG"):
                raise IngressValidationError(
                    message=f"Unsupported image format '{fmt}'. Allowed formats: JPEG, PNG.",
                    reason_code="UNSUPPORTED_FORMAT",
                )
            w_raw, h_raw = probe_img.size
            if w_raw <= 0 or h_raw <= 0 or (w_raw * h_raw) > MAX_SAFE_IMAGE_PIXELS:
                raise IngressValidationError(
                    message=f"Image dimensions ({w_raw}x{h_raw}) exceed safe pixel limit ({MAX_SAFE_IMAGE_PIXELS} pixels).",
                    reason_code="DECOMPRESSION_BOMB_REJECTED",
                )
            probe_img.verify()
            image = Image.open(io.BytesIO(raw_bytes))
            image.load()
        except IngressValidationError:
            raise
        except Image.DecompressionBombError as bomb_exc:
            raise IngressValidationError(
                message="Image exceeds safe pixel decompression threshold.",
                reason_code="DECOMPRESSION_BOMB_REJECTED",
                details={"error": str(bomb_exc)},
            ) from bomb_exc
        except (UnidentifiedImageError, OSError, ValueError, EOFError) as decode_exc:
            raise IngressValidationError(
                message="File is corrupted or not a valid decodeable image.",
                reason_code="DECODE_FAILED",
                details={"error": str(decode_exc)},
            ) from decode_exc

        width, height = image.size
        MAX_DIMENSION = 2560
        if width > MAX_DIMENSION or height > MAX_DIMENSION:
            image.thumbnail((MAX_DIMENSION, MAX_DIMENSION), Image.Resampling.LANCZOS)
            width, height = image.size

        try:
            transposed = ImageOps.exif_transpose(image)
            if transposed is not None:
                image = transposed
        except (OSError, ValueError, KeyError) as exif_exc:
            logger.debug("EXIF transpose skipped for frame_index=%s: %s", frame_index, exif_exc)

        if image.mode != "RGB":
            image = image.convert("RGB")

        clean_buffer = io.BytesIO()
        image.save(clean_buffer, format="JPEG", quality=95)
        clean_bytes = clean_buffer.getvalue()

        content_hash = hashlib.sha256(clean_bytes).hexdigest()

        session = db.scalar(select(AttendanceSession).where(
            AttendanceSession.id == session_id
        ).with_for_update().execution_options(populate_existing=True))
        if session is None:
            raise ResourceNotFoundError("AttendanceSession", session_id)
        if session.manual_review:
            raise StateTransitionError("Manual roll call does not accept photos.", session.state, "CAPTURING")

        scoped_batch_id = batch_id if session_id in batch_id else f"{batch_id}_{session_id[:12]}"
        if len(scoped_batch_id) > 36:
            scoped_batch_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"frs:{session_id}:{batch_id}"))
        batch = db.get(CaptureBatch, scoped_batch_id)
        if batch and batch.session_id != session_id:
            raise IdempotencyConflictError(key=batch_id, message="Batch belongs to another session.")
        existing = db.scalar(select(Frame).where(
            Frame.batch_id == scoped_batch_id, Frame.frame_index == frame_index,
        ))
        if existing:
            if existing.content_sha256 != content_hash:
                raise IdempotencyConflictError(key=f"{batch_id}/{frame_index}",
                    message="A different photo has already been accepted at this frame index.")
            return existing
        if session.state in (SessionState.FINALIZED, SessionState.CANCELLED):
            raise StateTransitionError("This session no longer accepts captures.", session.state, "CAPTURING")
        frame_url = CloudinaryStorageService.upload_classroom_frame(
            file_bytes=clean_bytes,
            session_id=session_id,
            frame_index=frame_index,
        )
        if not batch:
            batch = CaptureBatch(id=scoped_batch_id, session_id=session_id)
            db.add(batch)
            db.flush()

        frame = Frame(
            batch_id=batch.id,
            frame_index=frame_index,
            content_sha256=content_hash,
            mime_type="image/jpeg",
            width=width,
            height=height,
            storage_path=frame_url,
            status="QUEUED",
        )
        db.add(frame)
        db.flush()

        job = VisionJob(
            job_type=JobType.FRAME_DETECTION,
            frame_id=frame.id,
            session_id=session_id,
            status=JobState.PENDING,
            idempotency_key=f"detect_job_frame_{frame.id}",
            correlation_id=correlation_id,
        )
        db.add(job)

        if session.state == SessionState.ROSTER_FROZEN:
            session.state = SessionState.CAPTURING

        db.flush()
        return frame
