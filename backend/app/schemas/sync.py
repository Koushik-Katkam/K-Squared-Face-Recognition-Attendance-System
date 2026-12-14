"""
K² FRS — End-to-End Encrypted Bidirectional Sync Schemas.
"""

from typing import List, Optional
from pydantic import BaseModel, Field


class SyncKeyResponse(BaseModel):
    key_id: str
    public_key_point_b64: str
    algorithm: str
    server_time: str


class EncryptedEnvelopePayload(BaseModel):
    key_id: str = Field(..., min_length=8, max_length=64)
    sender_point_b64: str = Field(..., min_length=32, max_length=256)
    salt_b64: str = Field(..., min_length=16, max_length=64)
    nonce_b64: str = Field(..., min_length=12, max_length=64)
    ciphertext_b64: str = Field(..., min_length=16)
    aad: str = Field(..., min_length=3, max_length=128)


class EncryptedSyncPullRequest(BaseModel):
    client_point_b64: str = Field(..., min_length=32, max_length=256)
    since_cursor: Optional[str] = Field(None, max_length=64)
    metadata_only: bool = Field(False, description="When true, omit portraits and embeddings for fast roll reconciliation.")
    limit: int = Field(200, ge=1, le=500, description="Maximum number of student records per pull page.")


class EncryptedSyncPushAck(BaseModel):
    applied_op_ids: List[str]
    skipped_op_ids: List[str]
    server_cursor: str


class SyncStatusSummaryResponse(BaseModel):
    pending_changes: int
    latest_cursor: str
    requires_prompt: bool
    summary_text: str
    server_active_count: Optional[int] = None
