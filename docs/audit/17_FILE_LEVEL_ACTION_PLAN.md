# 17 — File-Level Action Plan

> **Historical Action Plan (V8 Audit Baseline):** Nearly all planned file creations, deletions (`route.ts`, `supabaseFallback.ts`, `kucet_faculty_directory.dart`, `supabase.ts`), and refactors listed below have been completed on `main` (`89d1476`). Kept as historical traceability alongside [`LOCAL_REMEDIATION_TRACKER.md`](remediation/LOCAL_REMEDIATION_TRACKER.md).

Exact file-level plan aligned to Section 4 & Section 20. (No source modifications performed during this read-only audit.)

| File / Path | Current State | Recommended Action | Target Phase | Notes |
| :--- | :--- | :--- | :---: | :--- |
| `apps/admin_console/app/login/page.tsx` | Hardcoded root creds & one-click button | **MODIFY / REWRITE** | P0-1 | Remove `handleDeveloperLogin` & root banner |
| `apps/admin_console/app/students/page.tsx` | Auto-login + `\|\| true` bypass; 949 lines | **MODIFY / REFACTOR** | P0-1, P2-1 | Remove auto-login & `\|\| true`; extract components |
| `apps/admin_console/app/api/fallback/route.ts` | Unauthenticated Supabase data endpoint | **REMOVE** | P0-1 | Delete file completely |
| `apps/admin_console/lib/supabaseFallback.ts` | Client PostgREST fallback with fake 0/READY data | **REMOVE** | P0-1 | Delete file completely |
| `apps/admin_console/lib/api.ts` | 1,309-line monolith referencing `/api/fallback` & ngrok headers | **MODIFY / REFACTOR** | P0-1, P2-1 | Remove fallback imports; split by API domain |
| `apps/admin_console/app/pilot/page.tsx` | Hardcoded `"Gate G7 Status: READY FOR SIGN-OFF"` | **MODIFY** | P2-3 | Bind badge to verified live API metrics |
| `apps/admin_console/lib/session.ts` | Web storage JWT (`localStorage`/`sessionStorage`) | **IMPROVE** | P1 | Migrate toward `HttpOnly` cookie session pattern |
| `backend/app/services/academic_service.py` | 910 lines; hardcoded personal email guards (`koushikkatkam@...`) | **MODIFY / REFACTOR** | P0-2, P2-1 | Replace email guards with RBAC roles; split service |
| `backend/app/api/v1/events.py` | Holds DB session open during infinite SSE loop | **MODIFY** | P0-4 | Fetch initial replay in context-managed session before `StreamingResponse` |
| `backend/app/services/event_broadcaster.py` & `main.py` | `dispatch_pending_outbox_events` never scheduled | **MODIFY** | P0-4 | Schedule background outbox relay loop in `main.py` lifespan |
| `backend/app/services/ingress_service.py` & `api/v1/capture.py` | `MAX_IMAGE_PIXELS = None`; unbounded `file.file.read()` | **MODIFY** | P0-5 | Cap pixels at 40 MP; stream-check upload byte size |
| `backend/app/api/v1/health.py` | Hardcodes worker=1/registry=1; reloads 37 MB ONNX per probe | **MODIFY** | P0-6 | Check `worker_heartbeats` table; cache startup adapter status |
| `backend/app/services/storage_service.py` | Missing `datetime` import in `generate_signed_url` | **MODIFY** | P0-6 | Import `datetime, timezone`; fail explicitly in prod |
| `backend/app/core/rate_limiter.py` | Reads Caddy Docker IP via `request.client.host` | **MODIFY** | P1-2 | Parse trusted `X-Forwarded-For` from reverse proxy |
| `backend/app/api/v1/academic.py`, `enrollment.py`, `demo.py` | `async def` routes blocking loop with sync SQL/IO | **MODIFY** | P1-2 | Convert to sync `def` or `asyncio.to_thread` |
| `backend/app/core/security.py` | `verify_firebase_id_token` lacks revocation check | **MODIFY** | P1 | Pass `check_revoked=True` |
| `backend/app/migrations/*.py` (4 files) | Dead one-off scripts inside `app/` | **REMOVE** | P2-1 | Superseded by Alembic `backend/alembic/versions/` |
| `backend/app/domain/models/*.py` | Missing DB `CheckConstraint`s; add `WorkerHeartbeat` model | **MODIFY + NEW MIGRATION** | P0-6, P2-2 | Create Alembic migration for `worker_heartbeats` & constraints |
| `backend/requirements.lock` | Does not exist (`pyproject.toml` uses `>=`) | **CREATE** | P1-4 | Lock reproducible production dependencies |
| `apps/teacher_mobile/lib/core/database/local_database_service.dart` | `openDatabase` omits SQLCipher password | **MODIFY** | P0-3 | Key via `flutter_secure_storage` (DB version 4) |
| `apps/teacher_mobile/lib/data/kucet_faculty_directory.dart` | Exposes 20+ personal faculty Gmail emails in APK | **REMOVE** | P0-3 | Delete static PII list |
| `apps/teacher_mobile/lib/presentation/screens/login_screen.dart` | Unconditional demo quick-fill button | **MODIFY** | P0-3 | Restrict quick-fill strictly to `!kReleaseMode` |
| `apps/teacher_mobile/lib/logic/session_provider.dart` | Retains local `SES-...` ID if backend session fails | **MODIFY** | P1-5 | Require explicit offline mode or fail closed |
| `apps/teacher_mobile/lib/core/ai/model_pack_manager.dart` | Fake `Future.delayed` download simulation | **MODIFY** | P1-5 | Bind directly to verified bundled assets / real downloads |
| `apps/teacher_mobile/lib/core/ai/on_device_vision_service.dart` | Runs heavy ONNX + bilinear warp on main UI isolate | **IMPROVE** | P1-5 | Offload crop alignment + ORT inference to background Dart `Isolate` |
| `apps/teacher_mobile/lib/data/models/domain_contracts.dart` | Diverged from `packages/contracts/lib/domain_contracts.dart` | **CONSOLIDATE** | P2-1 | Unify single canonical contract definition |
| `docker-compose.prod.yml` & `backend/Dockerfile*` & `deploy.yml` | Host `./backend/models` mount trap; Next.js build-time URL; throwaway APK keystore fallback | **MODIFY** | P1-1, P1-4 | Bake/init models cleanly; use `/api/v1` same-origin; require keystore secret |
| `models/` (root) & `tmp_hf/` | Duplicate ONNX weights & stale temp ONNX file | **REMOVE** | P2-1 | Keep canonical models exclusively in `backend/models/` |
| `README.md` | Claims `pgvector`, `Async SQLAlchemy`, `SQLCipher`, `Microservices` | **MODIFY** | P2-1 | Align docs 100% with verified code |
| `research/k2_ufin/*` | Untrained R&D backbone, margin warmup trainer, smoke test | **KEEP (`DEVELOPMENT_ONLY`)** | P3-1 | Train on GPU against licensed dataset before touching app |
