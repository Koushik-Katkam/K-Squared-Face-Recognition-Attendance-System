"""
K² FRS — Real-Time Event Broadcaster Service.
Manages subscription queues, replay buffer for reconnection, transactional outbox relay,
and authenticated fan-out without leaking database connections.
"""

import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
import logging
from typing import AsyncGenerator, List, Optional, Set
from pydantic import ValidationError
from sqlalchemy import func, select, text, tuple_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.domain.enums import UserRole
from app.domain.models.academic import SubjectOffering, User
from app.domain.models.session import AttendanceSession
from app.domain.models.outbox import OutboxEvent
from app.schemas.events import EventMessage

logger = logging.getLogger(__name__)


class EventBroadcaster:
    """In-process and database-backed transactional real-time event broadcaster."""

    def __init__(self, buffer_size: int = 1000):
        self._subscribers: Set[asyncio.Queue] = set()
        self._history: deque[EventMessage] = deque(maxlen=buffer_size)
        self._seen_order: deque[str] = deque(maxlen=buffer_size * 4)
        self._seen_ids: Set[str] = set()
        self._lock = asyncio.Lock()
        self._last_written_ts: Optional[datetime] = None

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def _mark_seen(self, event_id: str) -> bool:
        """Tracks seen event IDs cleanly with bounded memory to prevent duplicate fan-out."""
        if event_id in self._seen_ids:
            return False
        if len(self._seen_order) == self._seen_order.maxlen:
            evicted = self._seen_order.popleft()
            self._seen_ids.discard(evicted)
        self._seen_order.append(event_id)
        self._seen_ids.add(event_id)
        return True

    def _enqueue_subscriber(self, q: asyncio.Queue, event: EventMessage) -> bool:
        try:
            q.put_nowait(event)
            return True
        except asyncio.QueueFull:
            logger.warning("Dropping slow SSE subscriber queue after hitting maxsize on event %s", event.event_id)
            return False

    def _write_outbox(self, event: EventMessage, db: Session) -> None:
        """
        Persist event to transactional outbox table inside current database transaction.
        Recorded with is_published=False so the outbox relay guarantees at-least-once delivery.
        """
        try:
            raw_ts = event.timestamp
            if raw_ts.tzinfo is None:
                raw_ts = raw_ts.replace(tzinfo=timezone.utc)
            if self._last_written_ts is not None and raw_ts <= self._last_written_ts:
                raw_ts = self._last_written_ts + timedelta(microseconds=1)
            self._last_written_ts = raw_ts

            outbox_entry = OutboxEvent(
                id=event.event_id,
                event_type=event.event_type.value if hasattr(event.event_type, "value") else str(event.event_type),
                channel=event.channel,
                payload=event.payload,
                created_at=raw_ts,
                is_published=False,
                published_at=None,
            )
            db.add(outbox_entry)
            db.flush()
        except SQLAlchemyError:
            logger.error("Transactional outbox write failed for event %s", event.event_id)
            raise

    def dispatch_pending_outbox_events(self, db: Session, batch_size: int = 50) -> int:
        """Assign a durable publication order after the producing transaction commits."""
        if db.get_bind().dialect.name == "postgresql":
            # Serialize publication (not production). A competing poller returns immediately.
            if not db.scalar(text("SELECT pg_try_advisory_xact_lock(17987, 2)")):
                return 0
        pending = db.scalars(
            select(OutboxEvent).where(OutboxEvent.is_published.is_(False))
            .order_by(OutboxEvent.created_at, OutboxEvent.id).limit(batch_size)
            .with_for_update(skip_locked=True)
        ).all()
        if not pending:
            return 0
        latest = db.scalar(select(func.max(OutboxEvent.published_at)))
        stamp = datetime.now(timezone.utc)
        if latest is not None:
            if latest.tzinfo is None:
                latest = latest.replace(tzinfo=timezone.utc)
            stamp = max(stamp, latest + timedelta(microseconds=1))
        for entry in pending:
            entry.is_published = True
            entry.published_at = stamp
            stamp += timedelta(microseconds=1)
        db.flush()
        return len(pending)

    @staticmethod
    def published_query(channels: Set[str]):
        stmt = select(OutboxEvent).where(OutboxEvent.is_published.is_(True))
        if "all" not in channels:
            stmt = stmt.where(OutboxEvent.channel.in_(channels))
        return stmt

    def stream_cursor(self, db: Session, channels: Set[str], last_event_id: Optional[str]):
        stmt = self.published_query(channels)
        if last_event_id:
            stmt = stmt.where(OutboxEvent.id == last_event_id)
        row = db.scalars(stmt.order_by(OutboxEvent.published_at.desc(), OutboxEvent.id.desc()).limit(1)).first()
        return (row.published_at, row.id) if row else None

    def read_published_page(self, db: Session, channels: Set[str], cursor, limit: int = 100):
        stmt = self.published_query(channels)
        if cursor is not None:
            stmt = stmt.where(tuple_(OutboxEvent.published_at, OutboxEvent.id) > cursor)
        rows = db.scalars(stmt.order_by(OutboxEvent.published_at, OutboxEvent.id).limit(limit)).all()
        events = []
        for row in rows:
            try:
                events.append(EventMessage(event_id=row.id, event_type=row.event_type, timestamp=row.created_at,
                                           channel=row.channel, payload=row.payload))
            except ValidationError:
                logger.warning("Skipping unsupported event %s while replaying the outbox", row.id)
        return events, (rows[-1].published_at, rows[-1].id) if rows else cursor

    def fetch_replay_events(self, db: Session, allowed_channels: Set[str], last_event_id: Optional[str]):
        if not last_event_id:
            return []
        cursor = self.stream_cursor(db, allowed_channels, last_event_id)
        events, _ = self.read_published_page(db, allowed_channels, cursor)
        return events

    async def publish(self, event: EventMessage, db: Optional[Session] = None) -> None:
        """Publish an event to the outbox (if db provided) and connected subscriber queues."""
        if db is not None:
            self._write_outbox(event, db)
            return

        async with self._lock:
            self._mark_seen(event.event_id)
            self._history.append(event)
            dead_queues = set()
            for q in self._subscribers:
                if not self._enqueue_subscriber(q, event):
                    dead_queues.add(q)
            self._subscribers.difference_update(dead_queues)

    def publish_sync(self, event: EventMessage, db: Optional[Session] = None) -> None:
        """Synchronous helper to persist outbox events from worker or sync service transactions."""
        if db is not None:
            self._write_outbox(event, db)
            return

        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.publish(event))
        except RuntimeError:
            self._mark_seen(event.event_id)
            self._history.append(event)

    async def subscribe(
        self,
        allowed_channels: Set[str],
        last_event_id: Optional[str] = None,
        db: Optional[Session] = None,
        preloaded_events: Optional[List[EventMessage]] = None,
    ) -> AsyncGenerator[EventMessage, None]:
        """Subscribe to matching channels using preloaded replay events or in-memory ring buffer."""
        q: asyncio.Queue = asyncio.Queue(maxsize=200)

        async with self._lock:
            self._subscribers.add(q)
            replayed_ids: Set[str] = set()

            if preloaded_events:
                for ev in preloaded_events:
                    if ev.channel in allowed_channels or "all" in allowed_channels:
                        await q.put(ev)
                        replayed_ids.add(ev.event_id)
            elif last_event_id and db is not None:
                for ev in self.fetch_replay_events(db=db, allowed_channels=allowed_channels, last_event_id=last_event_id):
                    await q.put(ev)
                    replayed_ids.add(ev.event_id)

            if last_event_id:
                replay_started = False
                for historical_event in self._history:
                    if historical_event.event_id in replayed_ids:
                        continue
                    if replay_started:
                        if historical_event.channel in allowed_channels or "all" in allowed_channels:
                            await q.put(historical_event)
                    elif historical_event.event_id == last_event_id:
                        replay_started = True

        try:
            while True:
                event = await q.get()
                if event.channel in allowed_channels or "all" in allowed_channels:
                    yield event
        finally:
            async with self._lock:
                self._subscribers.discard(q)


broadcaster = EventBroadcaster()


def validate_channel_subscription(user: User, channel: str, db: Session) -> bool:
    """
    Validate whether the given user has permission to subscribe to a specific channel.
    """
    if channel == "global:sync":
        return user.role in (
            UserRole.SUPER_ADMIN,
            UserRole.ADMIN,
            UserRole.SUB_ADMIN,
            UserRole.FACULTY,
            UserRole.DEVELOPER,
        )
    if user.role == UserRole.DEVELOPER:
        return False
    if user.role == UserRole.SUPER_ADMIN:
        return True

    if channel.startswith("user:"):
        target_uid = channel.split(":", 1)[1]
        return user.id == target_uid or (user.role == UserRole.STUDENT and user.student_id == target_uid)

    if channel.startswith("department:"):
        if user.role not in (UserRole.ADMIN, UserRole.SUB_ADMIN, UserRole.FACULTY):
            return False
        target_dept_id = channel.split(":", 1)[1]
        return user.department_id is not None and user.department_id == target_dept_id

    if channel.startswith("session:"):
        session_id = channel.split(":", 1)[1]
        session = db.query(AttendanceSession).filter(AttendanceSession.id == session_id).first()
        if not session:
            return False

        if session.faculty_id and user.faculty_profile and session.faculty_id == user.faculty_profile.id:
            return True

        if user.role in (UserRole.ADMIN, UserRole.SUB_ADMIN):
            offering = db.query(SubjectOffering).filter(SubjectOffering.id == session.offering_id).first()
            if offering and offering.subject:
                return user.department_id is not None and offering.subject.department_id == user.department_id
            return False

        return False

    if channel == "global:admin":
        return False

    return False
