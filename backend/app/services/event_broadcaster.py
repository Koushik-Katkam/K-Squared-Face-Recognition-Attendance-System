"""
K² FRS — Real-Time Event Broadcaster Service.
Manages subscription queues, replay buffer for reconnection, transactional outbox relay,
and authenticated fan-out without leaking database connections.
"""

import asyncio
from collections import deque
from datetime import datetime, timezone
import logging
from typing import AsyncGenerator, List, Optional, Set
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.domain.enums import UserRole
from app.domain.models.academic import SubjectOffering, User
from app.domain.models.session import AttendanceSession
from app.schemas.events import EventMessage, RealtimeEventType

logger = logging.getLogger(__name__)


class EventBroadcaster:
    """In-process and database-backed transactional real-time event broadcaster."""

    def __init__(self, buffer_size: int = 1000):
        self._subscribers: Set[asyncio.Queue] = set()
        self._history: deque[EventMessage] = deque(maxlen=buffer_size)
        self._seen_order: deque[str] = deque(maxlen=buffer_size * 4)
        self._seen_ids: Set[str] = set()
        self._lock = asyncio.Lock()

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
            from app.domain.models.outbox import OutboxEvent
            outbox_entry = OutboxEvent(
                id=event.event_id,
                event_type=event.event_type.value if hasattr(event.event_type, "value") else str(event.event_type),
                channel=event.channel,
                payload=event.payload,
                created_at=event.timestamp,
                is_published=False,
                published_at=None,
            )
            db.add(outbox_entry)
            db.flush()
        except SQLAlchemyError as exc:
            logger.error("Transactional outbox write failed for event %s on channel %s: %s", event.event_id, event.channel, exc, exc_info=True)
            raise

    def dispatch_pending_outbox_events(self, db: Session, batch_size: int = 50) -> int:
        """
        Transactional outbox relay: claims pending outbox rows with SKIP LOCKED on PostgreSQL,
        dispatches unique events to active in-memory subscribers, and marks rows published.
        """
        from app.domain.models.outbox import OutboxEvent

        pending = (
            db.query(OutboxEvent)
            .filter(OutboxEvent.is_published == False)
            .order_by(OutboxEvent.created_at.asc())
            .with_for_update(skip_locked=True)
            .limit(batch_size)
            .all()
        )
        count = 0
        now = datetime.now(timezone.utc)
        for entry in pending:
            try:
                ev_type = RealtimeEventType(entry.event_type)
            except ValueError:
                ev_type = RealtimeEventType.SESSION_STATE_CHANGED
            event = EventMessage(
                event_id=entry.id,
                event_type=ev_type,
                timestamp=entry.created_at,
                channel=entry.channel,
                payload=entry.payload,
            )
            if self._mark_seen(event.event_id):
                self._history.append(event)
                dead_queues = set()
                for q in list(self._subscribers):
                    if not self._enqueue_subscriber(q, event):
                        dead_queues.add(q)
                self._subscribers.difference_update(dead_queues)
            entry.is_published = True
            entry.published_at = now
            count += 1
        if count > 0:
            db.flush()
        return count

    def fetch_replay_events(
        self,
        db: Session,
        allowed_channels: Set[str],
        last_event_id: Optional[str],
    ) -> List[EventMessage]:
        """Fetches missed outbox events synchronously so streaming loops never retain a DB session."""
        if not last_event_id:
            return []
        from app.domain.models.outbox import OutboxEvent

        events: List[EventMessage] = []
        try:
            target_ev = db.query(OutboxEvent).filter(OutboxEvent.id == last_event_id).first()
            query = db.query(OutboxEvent)
            if target_ev:
                query = query.filter(
                    (OutboxEvent.created_at > target_ev.created_at) |
                    ((OutboxEvent.created_at >= target_ev.created_at) & (OutboxEvent.id != target_ev.id))
                )
            query = query.order_by(OutboxEvent.created_at.asc()).limit(100)
            for row in query.all():
                if row.channel in allowed_channels or "all" in allowed_channels:
                    try:
                        ev_type = RealtimeEventType(row.event_type)
                    except ValueError:
                        ev_type = RealtimeEventType.SESSION_STATE_CHANGED
                    events.append(
                        EventMessage(
                            event_id=row.id,
                            event_type=ev_type,
                            timestamp=row.created_at,
                            channel=row.channel,
                            payload=row.payload,
                        )
                    )
        except SQLAlchemyError as exc:
            logger.warning("Failed to load outbox replay events after %s: %s", last_event_id, exc)
        return events

    async def publish(self, event: EventMessage, db: Optional[Session] = None) -> None:
        """Publish an event to the outbox (if db provided) and connected subscriber queues."""
        if db is not None:
            self._write_outbox(event, db)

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
    if user.role in (UserRole.DEVELOPER, UserRole.SUPER_ADMIN):
        return True

    if channel.startswith("user:"):
        target_uid = channel.split(":", 1)[1]
        return user.id == target_uid

    if channel.startswith("department:"):
        if user.role not in (UserRole.DEVELOPER, UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.SUB_ADMIN, UserRole.FACULTY):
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
