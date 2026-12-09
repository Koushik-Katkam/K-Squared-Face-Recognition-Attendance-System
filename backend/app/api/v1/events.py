"""
K² FRS — Real-Time Server-Sent Events (SSE) Route.
Provides authenticated, department-isolated live event streams without holding open DB sessions,
and issues short-lived single-purpose SSE tickets to avoid long-lived tokens in URL logs.
"""

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import logging
import uuid
from typing import Annotated, Iterator, Optional, Set
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_correlation_id, get_current_account, get_db, require_institutional_access, security_scheme
from app.core.database import set_rls_session_context
from app.core.errors import AuthenticationError, PermissionDeniedError
from app.core.security import create_access_token, decode_access_token
from app.domain.enums import UserRole
from app.domain.models.academic import User
from app.domain.models.stream_ticket import StreamTicket
from app.schemas.common import ResponseEnvelope
from app.services.auth_session_service import session_claims, validate_session
from app.services.mfa_service import enforce_session_policy
from app.services.event_broadcaster import broadcaster, validate_channel_subscription

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/events", tags=["events"])


@contextmanager
def _short_lived_db(request: Request) -> Iterator[Session]:
    """Resolves a DB session via get_db (honoring test dependency_overrides) and closes it promptly."""
    db_provider = request.app.dependency_overrides.get(get_db, get_db)
    gen = db_provider()
    if isinstance(gen, Session):
        yield gen  # Test override owns this session.
    else:
        with contextmanager(lambda: gen)() as session:
            yield session


def _resolve_sse_user(
    payload: dict,
    db: Session,
    require_sse_ticket: bool = False,
) -> User:
    if payload.get("firebase") is not None or payload.get("token_type") == "firebase_id_token":
        raise AuthenticationError(
            "Direct Firebase ID tokens are not permitted for SSE streams. Exchange via /api/v1/auth/firebase.",
            reason_code="SESSION_TOKEN_REQUIRED",
        )

    if require_sse_ticket and payload.get("purpose") != "sse_ticket":
        raise AuthenticationError(
            "A scoped single-purpose SSE ticket is required for query-string authentication.",
            reason_code="SSE_TICKET_REQUIRED",
        )

    if not require_sse_ticket and payload.get("purpose") != "access":
        raise AuthenticationError("An API access token is required.", reason_code="INVALID_TOKEN_PURPOSE")

    user_id = payload.get("user_id") or payload.get("sub")
    email = payload.get("email")

    set_rls_session_context(
        db, user_id=str(user_id or ""), role=str(payload.get("role") or "AUTHENTICATING"),
        department_id=str(payload.get("department_id") or ""), bypass_rls=False,
    )
    user = None
    if user_id:
        user = db.get(User, user_id)
    if not user and email:
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()

    if not user or not user.is_active:
        raise AuthenticationError("User is inactive or not found", reason_code="USER_NOT_ACTIVE")

    token_ver = payload.get("token_version")
    if token_ver is None or token_ver != user.token_version:
        raise AuthenticationError("Session has been revoked or expired. Please log in again.", reason_code="TOKEN_REVOKED")

    if payload.get("role") != user.role:
        raise AuthenticationError("User role permissions changed. Please re-authenticate.", reason_code="ROLE_CHANGED")

    set_rls_session_context(
        db, user_id=user.id, role=UserRole(user.role).value,
        department_id=user.department_id or "",
        bypass_rls=user.role == UserRole.SUPER_ADMIN,
    )
    enforce_session_policy(user, validate_session(db, user, payload))
    return user


class StreamTicketRequest(BaseModel):
    channels: list[Annotated[str, StringConstraints(min_length=1, max_length=160)]] = Field(min_length=1, max_length=20)


@router.post("/ticket", response_model=ResponseEnvelope[dict], summary="Issue short-lived SSE connection ticket")
def issue_sse_ticket(
    request: Optional[StreamTicketRequest] = None,
    current_user: User = Depends(get_current_account),
    db: Session = Depends(get_db),
    correlation_id: str = Depends(get_correlation_id),
):
    """Issues a short-lived (45s) single-purpose JWT ticket for browser EventSource handshakes."""
    channels = sorted({channel.strip() for channel in request.channels if channel.strip()}) if request else None
    if not request:
        require_institutional_access(current_user)
    if request and (not channels or any(not validate_channel_subscription(current_user, channel, db)
                                       for channel in channels)):
        raise HTTPException(status_code=403, detail="Access denied for one or more stream channels.")
    lifetime = timedelta(seconds=45)
    now = datetime.now(timezone.utc)
    ticket_id = str(uuid.uuid4())
    db.execute(delete(StreamTicket).where(
        StreamTicket.user_id == current_user.id, StreamTicket.expires_at <= now,
    ))
    db.add(StreamTicket(id=ticket_id, user_id=current_user.id, expires_at=now + lifetime))
    db.commit()
    role_val = current_user.role.value if hasattr(current_user.role, "value") else str(current_user.role)
    ticket = create_access_token(
        subject=current_user.id,
        role=role_val,
        additional_claims={
            "user_id": current_user.id,
            "email": current_user.email,
            "department_id": current_user.department_id,
            "token_version": current_user.token_version,
            "purpose": "sse_ticket",
            "jti": ticket_id,
            "channels": channels,
            **session_claims(db.info.get("auth_session")),
        },
        expires_delta=lifetime,
    )
    return ResponseEnvelope(
        data={"ticket": ticket, "expires_in_seconds": 45},
        correlation_id=correlation_id,
    )


@router.get("/stream", summary="Subscribe to real-time institutional event stream (SSE)")
async def stream_events(
    request: Request,
    channels: str = Query(..., description="Comma-separated list of channels to subscribe to"),
    last_event_id: Optional[str] = Header(None, alias="Last-Event-ID"),
    query_last_event_id: Optional[str] = Query(None, alias="last_event_id"),
    limit: Optional[int] = Query(None, ge=0, description="Optional maximum number of events to receive"),
    ticket: Optional[str] = Query(None, alias="ticket", description="Short-lived scoped SSE ticket"),
    token: Optional[str] = Query(None, alias="token", description="Deprecated query JWT fallback"),
    auth: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
):
    """
    Establish an authenticated Server-Sent Events (SSE) connection.
    Releases all SQLAlchemy DB connections BEFORE entering the long-lived StreamingResponse loop.
    """
    raw_credential = None
    require_sse_ticket = False
    if auth and auth.credentials:
        raw_credential = auth.credentials
    elif ticket:
        raw_credential = ticket
        require_sse_ticket = True
    elif token:
        raw_credential = token
        require_sse_ticket = True

    if not raw_credential or raw_credential in ("null", "undefined"):
        raise AuthenticationError(
            "Authorization header or scoped SSE ticket required for SSE connection",
            reason_code="TOKEN_MISSING",
        )

    effective_last_event_id = last_event_id or query_last_event_id
    requested_channels: Set[str] = {c.strip() for c in channels.split(",") if c.strip()}
    if not requested_channels:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one channel must be specified.",
        )

    # Authenticate, validate channel isolation, and fetch replay events in a short-lived DB scope
    with _short_lived_db(request) as db:
        claims = decode_access_token(raw_credential)
        current_user = _resolve_sse_user(claims, db, require_sse_ticket=require_sse_ticket)
        if require_sse_ticket and claims.get("channels") is not None:
            if set(claims["channels"]) != requested_channels:
                raise HTTPException(status_code=403, detail="Stream channels differ from the ticket scope.")
        for channel in requested_channels:
            if not validate_channel_subscription(current_user, channel, db):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Access denied to subscribe to channel: {channel}",
                )
        if require_sse_ticket:
            consumed = db.execute(delete(StreamTicket).where(
                StreamTicket.id == claims.get("jti"),
                StreamTicket.user_id == current_user.id,
                StreamTicket.expires_at > datetime.now(timezone.utc),
            )).rowcount
            if consumed != 1:
                raise AuthenticationError("Stream ticket expired or already used.", reason_code="SSE_TICKET_CONSUMED")
        initial_cursor = broadcaster.stream_cursor(db, requested_channels, effective_last_event_id)
        if require_sse_ticket:
            db.commit()

    def next_page(cursor):
        # A ticket authorizes the handshake. Recheck the underlying account/session and
        # object permissions on every poll, including idle connections.
        with _short_lived_db(request) as db:
            if not require_sse_ticket or not claims.get("sid"):
                decode_access_token(raw_credential)
            user = _resolve_sse_user(claims, db, require_sse_ticket=require_sse_ticket)
            if not all(validate_channel_subscription(user, channel, db) for channel in requested_channels):
                raise HTTPException(status_code=403, detail="Stream channel authorization changed.")
            return broadcaster.read_published_page(db, requested_channels, cursor)

    async def event_generator():
        yield ": connected\n\n"
        cursor = initial_cursor
        count = 0
        idle_polls = 0
        while limit is None or count < limit:
            if await request.is_disconnected():
                return
            try:
                events, cursor = await asyncio.to_thread(next_page, cursor)
            except (AuthenticationError, PermissionDeniedError, HTTPException):
                return
            for event in events:
                yield event.to_sse()
                count += 1
                if limit is not None and count >= limit:
                    return
            if events:
                idle_polls = 0
            else:
                idle_polls += 1
                if idle_polls % 15 == 0:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(1)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
