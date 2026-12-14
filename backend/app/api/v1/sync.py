"""
K² FRS — End-to-End Encrypted Bidirectional Sync API.
"""

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_correlation_id, get_db, require_roles
from app.core.sync_crypto import EncryptedEnvelope, SyncCryptoAuthority
from app.domain.enums import UserRole
from app.domain.models.academic import User
from app.schemas.common import ResponseEnvelope
from app.schemas.sync import (
    EncryptedEnvelopePayload,
    EncryptedSyncPullRequest,
    EncryptedSyncPushAck,
    SyncKeyResponse,
    SyncStatusSummaryResponse,
)
from app.services.sync_service import SyncService

router = APIRouter(prefix="/sync", tags=["Encrypted Bidirectional Sync"])

SYNC_ROLES = [
    UserRole.SUPER_ADMIN,
    UserRole.ADMIN,
    UserRole.SUB_ADMIN,
    UserRole.FACULTY,
    UserRole.DEVELOPER,
]


@router.get("/key", response_model=ResponseEnvelope[SyncKeyResponse])
def get_sync_public_key(
    current_user: User = Depends(require_roles(SYNC_ROLES)),
    correlation_id: str = Depends(get_correlation_id),
):
    """Returns the server's EC P-256 public key descriptor for ECDH-HKDF-AES256GCM sync."""
    SyncService._ensure_staff_actor(current_user)
    desc = SyncCryptoAuthority.get_public_key_descriptor()
    return ResponseEnvelope(
        data=SyncKeyResponse(
            key_id=desc["key_id"],
            public_key_point_b64=desc["public_key_point_b64"],
            algorithm=desc["algorithm"],
            server_time=datetime.now(timezone.utc).isoformat(),
        ),
        correlation_id=correlation_id,
    )


@router.get("/students/status", response_model=ResponseEnvelope[SyncStatusSummaryResponse])
def get_student_sync_status(
    since_cursor: str | None = Query(None, max_length=64),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SYNC_ROLES)),
    correlation_id: str = Depends(get_correlation_id),
):
    """Lightweight pending update check so mobile can run small updates silently and prompt for large batches."""
    summary = SyncService.get_sync_status_summary(db, user=current_user, since_cursor=since_cursor)
    return ResponseEnvelope(data=SyncStatusSummaryResponse(**summary), correlation_id=correlation_id)


@router.post("/students/push", response_model=ResponseEnvelope[EncryptedSyncPushAck])
def push_encrypted_student_deltas(
    payload: EncryptedEnvelopePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SYNC_ROLES)),
    correlation_id: str = Depends(get_correlation_id),
):
    """Decrypts an AEAD-protected delta batch from mobile SQLCipher and commits changes to PostgreSQL."""
    try:
        envelope = EncryptedEnvelope(
            key_id=payload.key_id,
            sender_point_b64=payload.sender_point_b64,
            salt_b64=payload.salt_b64,
            nonce_b64=payload.nonce_b64,
            ciphertext_b64=payload.ciphertext_b64,
            aad=payload.aad,
        )
        ops = SyncService.decrypt_push_operations(current_user, envelope)
        ack = SyncService.apply_push_operations(
            db,
            user=current_user,
            ops=ops,
            correlation_id=correlation_id,
        )
        return ResponseEnvelope(data=EncryptedSyncPushAck(**ack), correlation_id=correlation_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post("/students/pull", response_model=ResponseEnvelope[EncryptedEnvelopePayload])
def pull_encrypted_student_deltas(
    payload: EncryptedSyncPullRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SYNC_ROLES)),
    correlation_id: str = Depends(get_correlation_id),
):
    """Returns incremental student upserts/tombstones AEAD-encrypted to the caller's ephemeral P-256 key."""
    try:
        envelope = SyncService.build_encrypted_pull_bundle(
            db,
            user=current_user,
            client_point_b64=payload.client_point_b64,
            since_cursor=payload.since_cursor,
            metadata_only=payload.metadata_only,
            limit=payload.limit,
        )
        return ResponseEnvelope(
            data=EncryptedEnvelopePayload(
                key_id=envelope.key_id,
                sender_point_b64=envelope.sender_point_b64,
                salt_b64=envelope.salt_b64,
                nonce_b64=envelope.nonce_b64,
                ciphertext_b64=envelope.ciphertext_b64,
                aad=envelope.aad,
            ),
            correlation_id=correlation_id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
