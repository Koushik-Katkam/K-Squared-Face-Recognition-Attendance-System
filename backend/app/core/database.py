"""
K² FRS — Authoritative Persistence Engine & Database Session Management.
Supports PostgreSQL (Production) and SQLite (Development & Deterministic Testing).
"""

from typing import Generator, Optional
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker, Session
from app.core.config import settings


class Base(DeclarativeBase):
    """Base declarative class for all SQLAlchemy 2.0 ORM entities."""
    pass


# Connection pool configuration depends on target dialect
def build_engine(database_url: str, **custom_kwargs):
    """Builds a SQLAlchemy engine with dialect-specific pooling configuration."""
    if database_url.startswith("postgres://"):
        database_url = "postgresql+psycopg2://" + database_url[len("postgres://"):]
    elif database_url.startswith("postgresql://"):
        database_url = "postgresql+psycopg2://" + database_url[len("postgresql://"):]
    kwargs = {"echo": settings.DEBUG}
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite":
        # timeout=30: concurrent API/worker writers wait instead of failing
        # immediately with "database is locked" (dev/test SQLite only;
        # production mandates PostgreSQL — see config validator).
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        if database_url in ("sqlite://", "sqlite:///:memory:"):
            from sqlalchemy.pool import StaticPool
            kwargs["poolclass"] = StaticPool
    else:
        kwargs["pool_size"] = settings.DATABASE_POOL_SIZE
        kwargs["max_overflow"] = settings.DATABASE_MAX_OVERFLOW
        kwargs["pool_timeout"] = settings.DATABASE_TIMEOUT_SECONDS
        kwargs["pool_recycle"] = settings.DATABASE_POOL_RECYCLE
        kwargs["pool_pre_ping"] = settings.DATABASE_POOL_PRE_PING
    if url.get_driver_name() in {"psycopg2", "psycopg"}:
        connect_args = dict(custom_kwargs.pop("connect_args", {}))
        connect_args.setdefault("connect_timeout", settings.DATABASE_CONNECT_TIMEOUT_SECONDS)
        options = connect_args.get("options", url.query.get("options", ""))
        timeout = settings.DATABASE_STATEMENT_TIMEOUT_MS
        connect_args["options"] = f"{options} -c statement_timeout={timeout}".strip()
        kwargs["connect_args"] = connect_args
    kwargs.update(custom_kwargs)
    built_engine = create_engine(database_url, **kwargs)
    if url.get_backend_name() == "sqlite" and url.database not in (None, "", ":memory:"):
        # File-backed SQLite (local dev): WAL lets one writer proceed while
        # readers continue, and busy_timeout makes contender writers wait.
        @event.listens_for(built_engine, "connect")
        def _sqlite_pragmas(dbapi_connection, _record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA busy_timeout=30000")
            finally:
                cursor.close()

    return built_engine


engine = build_engine(settings.sync_database_url)

SessionLocal = sessionmaker(
    bind=engine,
    class_=Session,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


@event.listens_for(Session, "after_begin")
def _reapply_rls_context_on_new_tx(session: Session, transaction, connection) -> None:
    """
    Reapplies transaction-local RLS configuration parameters whenever a new transaction begins.
    Ensures RLS context survives across session.commit() calls (NEW-17).
    """
    rls_ctx = session.info.get("rls_context")
    if rls_ctx and connection.dialect.name == "postgresql":
        connection.execute(
            text(
                "SELECT set_config('app.current_user_id', :uid, true), "
                "       set_config('app.current_role', :role, true), "
                "       set_config('app.current_department_id', :dept, true), "
                "       set_config('app.bypass_rls', :bypass, true);"
            ),
            rls_ctx,
        )


def set_rls_session_context(
    session: Session,
    user_id: Optional[str] = None,
    role: Optional[str] = None,
    department_id: Optional[str] = None,
    bypass_rls: bool = False,
) -> None:
    """Sets PostgreSQL transaction-local configuration parameters for Row-Level Security isolation.
    Stores context in session.info so subsequent transactions after commit() automatically retain context."""
    ctx = {
        "uid": str(user_id or ""),
        "role": str(role or ""),
        "dept": str(department_id or ""),
        "bypass": "on" if bypass_rls else "off",
    }
    session.info["rls_context"] = ctx
    if session.bind and session.bind.dialect.name == "postgresql":
        session.execute(
            text(
                "SELECT set_config('app.current_user_id', :uid, true), "
                "       set_config('app.current_role', :role, true), "
                "       set_config('app.current_department_id', :dept, true), "
                "       set_config('app.bypass_rls', :bypass, true);"
            ),
            ctx,
        )


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a transactional session."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
