"""
K² FRS — Authoritative Persistence Engine & Database Session Management.
Supports PostgreSQL (Production) and SQLite (Development & Deterministic Testing).
"""

from typing import Generator, Optional
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker, Session
from app.core.config import settings


class Base(DeclarativeBase):
    """Base declarative class for all SQLAlchemy 2.0 ORM entities."""
    pass


# Connection pool configuration depends on target dialect
def build_engine(database_url: str, **custom_kwargs):
    """Builds a SQLAlchemy engine with dialect-specific pooling configuration."""
    kwargs = {"echo": settings.DEBUG}
    if "sqlite" in database_url:
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_size"] = settings.DATABASE_POOL_SIZE
        kwargs["max_overflow"] = settings.DATABASE_MAX_OVERFLOW
        kwargs["pool_timeout"] = settings.DATABASE_TIMEOUT_SECONDS
        kwargs["pool_recycle"] = settings.DATABASE_POOL_RECYCLE
        kwargs["pool_pre_ping"] = settings.DATABASE_POOL_PRE_PING
    kwargs.update(custom_kwargs)
    return create_engine(database_url, **kwargs)


engine = build_engine(settings.sync_database_url)

SessionLocal = sessionmaker(
    bind=engine,
    class_=Session,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


def set_rls_session_context(
    session: Session,
    user_id: Optional[str] = None,
    role: Optional[str] = None,
    department_id: Optional[str] = None,
    bypass_rls: bool = False,
) -> None:
    """Sets PostgreSQL transaction-local configuration parameters for Row-Level Security isolation."""
    if session.bind and session.bind.dialect.name == "postgresql":
        from sqlalchemy import text
        session.execute(
            text(
                "SELECT set_config('app.current_user_id', :uid, true), "
                "       set_config('app.current_role', :role, true), "
                "       set_config('app.current_department_id', :dept, true), "
                "       set_config('app.bypass_rls', :bypass, true);"
            ),
            {
                "uid": str(user_id or ""),
                "role": str(role or ""),
                "dept": str(department_id or ""),
                "bypass": "on" if bypass_rls else "off",
            },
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
