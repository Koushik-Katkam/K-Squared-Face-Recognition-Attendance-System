# 04 — Vibe-Coded Architecture & Code Quality Audit

This audit evaluates structural integrity, concurrency, SOLID adherence, state ownership, and AI-assisted anti-patterns observed across the codebase.

---

## 1. Architectural Anti-Patterns & Concrete Evidence

### ARCH-01 (P0): Long-Lived DB Session Leak in SSE Stream Endpoint
- **Location**: `backend/app/api/v1/events.py:61-106`, `backend/app/core/database.py:44-54`
- **Observed**: `stream_events` depends on `db: Session = Depends(get_db)` and returns a `StreamingResponse(event_generator())`. Because `get_db()` uses `yield session` with `finally: session.close()`, the PostgreSQL connection stays checked out from `SessionLocal` (`pool_size=20, max_overflow=10`) for the **entire lifetime of the open HTTP SSE connection**.
- **Impact**: 31 concurrent open browser dashboards starve all backend API database connections, locking out mobile uploads and attendance commits.
- **Fix**: Resolve `current_user` and replay missed outbox events using a short-lived context-managed session *before* returning `StreamingResponse`; pass zero active SQLAlchemy `Session` into the generator loop.

### ARCH-02 (P0): Disconnected Outbox Relay Across API and Worker Processes
- **Location**: `backend/app/services/event_broadcaster.py:51-90`, `backend/app/worker/worker.py`
- **Observed**: `EventBroadcaster.dispatch_pending_outbox_events()` exists and is tested in `test_outbox_broadcaster.py`, yet has **zero production callers**. When `vision-worker` runs in a separate Docker container and calls `publish_sync()`, events stay in `vision-worker`'s in-memory `deque` or sit in `outbox_events` with `is_published = False`. `backend-api` SSE subscribers never receive worker job completion events.
- **Fix**: Run a lightweight async relay task in `backend-api`'s lifespan (polling `outbox_events` or subscribing to PostgreSQL `LISTEN/NOTIFY`) to dispatch pending outbox events to connected SSE clients.

### ARCH-03 (P1): Synchronous SQLAlchemy Blocking Async FastAPI Event Loop
- **Location**: `backend/app/core/database.py:18-33`, `backend/app/api/v1/academic.py:347, 575`, `enrollment.py:52, 105`, `demo.py:96`
- **Observed**: Seven FastAPI endpoints are declared `async def` (primarily to `await file.read()`) while accepting synchronous `db: Session = Depends(get_db)` and executing synchronous `psycopg2` queries, synchronous Cloudinary HTTP uploads (`urllib` / `cloudinary.uploader.upload`), and synchronous ONNX/OpenCV inference directly on the single `asyncio` event loop thread!
- **Impact**: A single slow Cloudinary upload or multi-face ONNX analysis inside `async def` stalls every concurrent coroutine on that Uvicorn worker (including `/health/liveness` and SSE heartbeats).
- **Fix**: Either declare image upload endpoints as sync `def` (so FastAPI executes them in its bounded AnyIO worker threadpool while streaming `file.file.read`) OR explicitly wrap blocking DB/Cloudinary/CV calls in `await asyncio.to_thread(...)`.

### ARCH-04 (P1): Process-Global Mutable State in Demo Model Switcher
- **Location**: `backend/app/services/demo_service.py:81-109`
- **Observed**: `DemoService._ACTIVE_MODEL_ID` is a mutable class attribute mutated without authentication by `POST /api/v1/demo/models/select` (`demo.py:49`).
- **Impact**: Non-thread-safe across workers, lost on container restart, and breaks isolation between concurrent users.

### ARCH-05 (P1): Overloaded "God Files" & Mixed Responsibilities
Measured oversized source files violating Single Responsibility Principle:
1. `apps/teacher_mobile/lib/presentation/screens/demo_visualizer_screen.dart` (**1,958 lines**): Mixes UI layout, tab controllers, camera capture orchestration, local SQLite fallback counting, API networking, and overlay bounding box painting in one stateful widget.
2. `apps/admin_console/lib/api.ts` (**1,309 lines**): Mixes auth token persistence, TypeScript domain interfaces, REST clients for 7 domains, error extraction, and fallback orchestration.
3. `apps/admin_console/app/demo/page.tsx` (**1,067 lines**), `app/students/page.tsx` (**949 lines**), `app/enroll/page.tsx` (**928 lines**): Monolithic React client pages embedding raw `fetch` calls, modal forms, CSV/file encoding, and table state.
4. `backend/app/services/academic_service.py` (**910 lines / 822 code LOC**) & `enrollment_service.py` (**880 lines / 758 code LOC**): Combine persistence queries, RBAC checks, CSV parsing, image preprocessing, and business workflows.

### ARCH-06 (P1): Unclear Ownership of State & Multiple Sources of Truth
- **Contracts**: `packages/contracts/lib/domain_contracts.dart` and `apps/teacher_mobile/lib/data/models/domain_contracts.dart` have diverged (`SHA-256` mismatch), while `apps/admin_console/lib/api.ts` defines parallel TypeScript DTOs separate from `packages/contracts/src/domain_contracts.ts`.
- **Database Migrations**: Both `backend/alembic/versions/` (formal Alembic chain) and `backend/app/migrations/*.py` (ad-hoc scripts) coexist inside `backend/`.
- **Offline Rosters vs Cloud Database**: Until commit `8249a44`, mobile bundled packs had drifted completely from live Supabase cohorts (labeling all 49 students as `CSE`), and `ModelPackManager` simulated local model installs with `Future.delayed`.
- **Admin Direct Supabase Access**: `supabaseFallback.ts` bypasses the backend control plane to reconstruct dashboard metrics directly via PostgREST with hardcoded zeros (`total_captured_frames: 0`, `disk_usage_bytes: 0`).

### ARCH-07 (P1): Proxy-Blind In-Memory Rate Limiter
- **Location**: `backend/app/core/rate_limiter.py:86`, `infra/Caddyfile`
- **Observed**: `client_ip = request.client.host` reads the TCP peer IP (`172.x.x.x` Caddy container IP in Docker Compose) rather than the validated `X-Forwarded-For` header from Caddy. All campus users behind Caddy share a single 240 req/min rate limit bucket, enabling trivial single-user DoS of the entire college.

### ARCH-08 (P2): Silent Exception Swallowing (36 Sites)
Across non-test files, 36 `catch (_) {}` / `except Exception: pass` blocks obscure failures in `security.py`, `events.py`, `worker.py`, `recognizer_adapter.py`, `api_service.dart`, and `demo_visualizer_screen.dart`. Critical examples include silent `NameError` swallowing in `storage_service.py:124` and silent token fallback catches.

---

## 2. Principles Scorecard

| Principle | Assessment | Notes |
| :--- | :--- | :--- |
| **Domain Invariants** | **Strong (Backend Ledger)** | `CommitService`, `RosterSnapshot`, and `AttendanceUnit` arithmetic invariants are clean and strictly enforced. |
| **Separation of Concerns** | **Weak (UI & God Services)** | UI pages contain raw network/auth/fallback logic; `EnrollmentService` mixes HTTP framing, Pillow, and SQL. |
| **DRY** | **Weak** | Duplicate contract files, duplicate ONNX files, duplicate matching loops across `worker.py`, `demo_service.py`, `enrollment_service.py`. |
| **Async Discipline** | **Defective** | Sync DB/HTTP/ONNX inside `async def` FastAPI routes; unclosed SSE DB dependency. |
| **Observability** | **Partial** | Good correlation IDs and JSON logging setup, undermined by hardcoded Prometheus metrics and bare `except` catches. |
