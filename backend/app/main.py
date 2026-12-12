"""
K² FRS — FastAPI Control Plane Application Factory & Lifecycle.
"""

from dotenv import load_dotenv
load_dotenv()

import asyncio
from contextlib import asynccontextmanager, suppress
import logging
import uuid
from fastapi import FastAPI, Request, status, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from app.api.v1.api_router import api_router
from app.core.config import settings
from app.core.database import engine, Base, SessionLocal, set_rls_session_context
from app.core.errors import AppBaseException
from app.core.logging import setup_logging
from app.core.rate_limiter import SlidingWindowRateLimiter, rate_limiting_middleware
from app.schemas.common import ErrorEnvelope, ErrorDetail
from app.services.event_broadcaster import broadcaster

logger = logging.getLogger("app.lifecycle")


def run_outbox_relay_iteration(batch_size: int = 50) -> int:
    """Dispatches pending outbox events once using a short-lived DB session."""
    db = SessionLocal()
    try:
        set_rls_session_context(db, role="OUTBOX_RELAY")
        dispatched = broadcaster.dispatch_pending_outbox_events(db, batch_size=batch_size)
        if dispatched > 0:
            db.commit()
        return dispatched
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Outbox relay iteration DB error: %s", exc)
        return 0
    finally:
        db.close()


async def _outbox_relay_loop(interval_seconds: float = 1.0) -> None:
    """Periodic cross-process relay pushing worker outbox_events to live SSE queues."""
    while True:
        try:
            await asyncio.to_thread(run_outbox_relay_iteration, 50)
        except Exception as exc:
            logger.warning("Outbox relay unexpected error: %s", exc)
        await asyncio.sleep(interval_seconds)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan management."""
    setup_logging()
    relay_task = None
    if settings.ENVIRONMENT in ["production", "staging"]:
        # In production and staging, schema evolution is governed by Alembic migrations.
        # Fail-fast immediately if database is unreachable; never mask persistence failures.
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception as exc:
            logger.critical(f"FATAL: Database connectivity check failed during startup: {exc}")
            raise RuntimeError(f"Database unavailable during {settings.ENVIRONMENT} startup") from exc
    elif settings.ENVIRONMENT != "test":
        try:
            Base.metadata.create_all(bind=engine)
        except Exception as exc:
            logger.warning(f"Development schema sync notice: {exc}")

    if settings.ENVIRONMENT != "test":
        relay_task = asyncio.create_task(_outbox_relay_loop(interval_seconds=1.0))

    try:
        yield
    finally:
        if relay_task is not None:
            relay_task.cancel()
            with suppress(asyncio.CancelledError):
                await relay_task
        if settings.ENVIRONMENT != "test":
            try:
                engine.dispose()
            except Exception as exc:
                logger.debug("Database engine disposal note: %s", exc)
        from app.core.telemetry import shutdown_langfuse

        shutdown_langfuse()


def create_application() -> FastAPI:
    from app.core.sentry_setup import init_sentry

    init_sentry()
    is_prod = settings.ENVIRONMENT == "production"
    app = FastAPI(
        title=settings.APP_NAME,
        # Aligns with backend/pyproject.toml (7.1.0) and core/telemetry.py APP_VERSION default.
        version="7.1.0",
        description="Authoritative API Control Plane for KUCET Classroom Attendance Proposal System.",
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
        lifespan=lifespan,
    )

    if settings.ENVIRONMENT in ["production", "staging"]:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.ALLOWED_HOSTS)

    # 3. Rate Limiting Middleware (Checklist Section 6 & 11)
    app.state.api_rate_limiter = SlidingWindowRateLimiter(requests_per_minute=240, burst_limit=50)
    app.state.login_ip_limiter = SlidingWindowRateLimiter(requests_per_minute=30, burst_limit=10)
    app.state.login_account_limiter = SlidingWindowRateLimiter(requests_per_minute=8, burst_limit=4)
    app.middleware("http")(rate_limiting_middleware)

    # 4. Ingress Payload Size & Media Type Guardrail Middleware (Checklist Controls 28-N006 & 28-B031)
    @app.middleware("http")
    async def payload_guardrail_middleware(request: Request, call_next):
        if request.method in ("POST", "PUT", "PATCH"):
            # A. Enforce Content-Length before expensive parsing or buffering
            content_length = request.headers.get("content-length")
            if content_length:
                try:
                    length = int(content_length)
                    max_allowed = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
                    if length > max_allowed:
                        corr_id = request.headers.get("X-Correlation-ID") or getattr(
                            request.state, "correlation_id", "size-limit"
                        )
                        envelope = ErrorEnvelope(
                            error=ErrorDetail(
                                code="PAYLOAD_TOO_LARGE",
                                message=f"Payload size of {length} bytes exceeds the maximum allowed limit of {max_allowed} bytes ({settings.MAX_UPLOAD_SIZE_MB} MB).",
                                reason_code="CONTENT_LENGTH_EXCEEDED",
                                details={"max_bytes": max_allowed, "received_bytes": length},
                            ),
                            correlation_id=corr_id,
                        )
                        return JSONResponse(
                            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            content=envelope.model_dump(mode="json"),
                        )
                except ValueError:
                    pass

            # B. Enforce Content-Type verification (reject prohibited or executable media types)
            content_type = request.headers.get("content-type")
            if content_type:
                ct_clean = content_type.split(";")[0].strip().lower()
                prohibited_media_types = {
                    "application/x-msdownload",
                    "application/x-sh",
                    "application/x-dosexec",
                }
                if ct_clean in prohibited_media_types:
                    corr_id = request.headers.get("X-Correlation-ID") or getattr(
                        request.state, "correlation_id", "media-type"
                    )
                    envelope = ErrorEnvelope(
                        error=ErrorDetail(
                            code="UNSUPPORTED_MEDIA_TYPE",
                            message=f"Media type '{ct_clean}' is not supported or prohibited by policy.",
                            reason_code="PROHIBITED_MEDIA_TYPE",
                            details={"content_type": ct_clean},
                        ),
                        correlation_id=corr_id,
                    )
                    return JSONResponse(
                        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                        content=envelope.model_dump(mode="json"),
                    )

        return await call_next(request)

    # 4. Correlation ID Middleware (Checklist Section 7 & 33)
    @app.middleware("http")
    async def correlation_id_middleware(request: Request, call_next):
        from app.core.logging import correlation_id_ctx

        corr_id = request.headers.get("X-Correlation-ID") or f"req-{uuid.uuid4().hex[:12]}"
        request.state.correlation_id = corr_id
        token = correlation_id_ctx.set(corr_id)
        try:
            response = await call_next(request)
        finally:
            correlation_id_ctx.reset(token)
        response.headers["X-Correlation-ID"] = corr_id
        return response

    # 5. CORS Middleware (R07: Added last in chain to ensure it executes outermost across all responses)
    _CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    _CORS_HEADERS = [
        "Content-Type",
        "Authorization",
        "X-Correlation-ID",
        "Idempotency-Key",
        "Last-Event-ID",
        "Range",
        "If-None-Match",
    ]
    cors_kwargs = {
        "allow_origins": settings.ALLOWED_ORIGINS,
        "allow_credentials": True,
        "allow_methods": _CORS_METHODS,
        "allow_headers": _CORS_HEADERS,
    }
    if settings.ENVIRONMENT not in ["production", "staging"]:
        cors_kwargs["allow_origin_regex"] = r".*"

    app.add_middleware(
        CORSMiddleware,
        **cors_kwargs,
    )

    # 1. Security Headers & API Availability SLO Middleware.
    # Registered LAST so it is the OUTERMOST middleware: its headers must also
    # land on responses short-circuited by inner middleware (payload guardrail
    # 413/415, rate limiter 429) and on TrustedHost rejections. Starlette runs
    # the last-added middleware first/outermost.
    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        from app.core.slo import slo_registry

        response = await call_next(request)
        if request.url.path.startswith(settings.API_V1_STR):
            slo_registry.record_event("api_availability", is_bad=(response.status_code >= 500))
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        # JSON control plane: nothing here may be framed or load sub-resources.
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
        # Authenticated API JSON must never sit in a shared/browser cache unless
        # an endpoint explicitly sets its own Cache-Control (e.g. SSE streams).
        if request.url.path.startswith(settings.API_V1_STR) and "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "private, no-store"
        if settings.ENVIRONMENT == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    def _create_error_response(request: Request, status_code: int, envelope: ErrorEnvelope) -> JSONResponse:
        origin = request.headers.get("origin")
        headers = {}
        # R07: Strict CORS origin check; do not reflect unapproved origins with credentials
        if origin and (origin in settings.ALLOWED_ORIGINS or settings.ENVIRONMENT not in ["production", "staging"]):
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
            headers["Access-Control-Allow-Methods"] = ", ".join(_CORS_METHODS)
            headers["Access-Control-Allow-Headers"] = ", ".join(_CORS_HEADERS)
        return JSONResponse(
            status_code=status_code,
            content=envelope.model_dump(mode="json"),
            headers=headers,
        )

    # 5. Custom Exception Handlers
    @app.exception_handler(AppBaseException)
    async def app_exception_handler(request: Request, exc: AppBaseException):
        corr_id = getattr(request.state, "correlation_id", "none")
        envelope = ErrorEnvelope(
            error=ErrorDetail(
                code=exc.code,
                message=exc.message,
                reason_code=exc.reason_code,
                details=exc.details,
            ),
            correlation_id=corr_id,
        )
        return _create_error_response(request, exc.status_code, envelope)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        corr_id = getattr(request.state, "correlation_id", "none")
        detail_msg = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        envelope = ErrorEnvelope(
            error=ErrorDetail(
                code="HTTP_ERROR",
                message=detail_msg,
                reason_code=f"HTTP_{exc.status_code}",
                details={"detail": exc.detail},
            ),
            correlation_id=corr_id,
        )
        response = _create_error_response(request, exc.status_code, envelope)
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    @app.exception_handler(ValueError)
    async def value_error_handler(request: Request, exc: ValueError):
        corr_id = getattr(request.state, "correlation_id", "none")
        envelope = ErrorEnvelope(
            error=ErrorDetail(
                code="VALIDATION_ERROR",
                message=str(exc),
                reason_code="VALUE_ERROR",
                details={"error": str(exc)},
            ),
            correlation_id=corr_id,
        )
        return _create_error_response(request, status.HTTP_422_UNPROCESSABLE_ENTITY, envelope)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        corr_id = getattr(request.state, "correlation_id", "none")
        envelope = ErrorEnvelope(
            error=ErrorDetail(
                code="VALIDATION_ERROR",
                message="Request body or query parameters failed schema validation.",
                reason_code="SCHEMA_VALIDATION_FAILED",
                details={"errors": [
                    {field: error[field] for field in ("loc", "msg", "type") if field in error}
                    for error in exc.errors()
                ]},
            ),
            correlation_id=corr_id,
        )
        return _create_error_response(request, status.HTTP_422_UNPROCESSABLE_ENTITY, envelope)

    @app.exception_handler(Exception)
    async def generic_exception_handler(request: Request, exc: Exception):
        corr_id = getattr(request.state, "correlation_id", "none")
        envelope = ErrorEnvelope(
            error=ErrorDetail(
                code="INTERNAL_SERVER_ERROR",
                message="An unexpected internal server error occurred.",
                reason_code="UNHANDLED_EXCEPTION",
                details={"error_type": type(exc).__name__, "error_detail": str(exc)} if settings.DEBUG else None,
            ),
            correlation_id=corr_id,
        )
        return _create_error_response(request, status.HTTP_500_INTERNAL_SERVER_ERROR, envelope)

    # 4. Mount API v1 router
    app.include_router(api_router, prefix=settings.API_V1_STR)

    return app


app = create_application()
