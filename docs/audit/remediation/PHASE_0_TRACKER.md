# Phase 0 Remediation Tracker (Final Status)

> **Historical Phase-0 Snapshot (2026-11-28):** Items marked `OPEN` / `BLOCKED` / `DEVICE VERIFY PENDING` below (`SEC-05`, `SEC-07`, `PG-CONCURRENCY`, `NEXTJS-ADVISORY`) were later closed and landed on `main` (`89d1476`). See [`LOCAL_REMEDIATION_TRACKER.md`](LOCAL_REMEDIATION_TRACKER.md) and [`V9_FULL_SPRINT_EVIDENCE.md`](V9_FULL_SPRINT_EVIDENCE.md).

- **Branch**: `feat/v8-production-upgrade`
- **Audited Base SHA**: `8249a44d86e1994e6dd2ab930033cce66cbadf82`
- **Completion Timestamp**: 2026-11-28T15:45:00+05:30

| ID | Description | Priority | Final Status | Verification Basis & Caveat |
| :--- | :--- | :---: | :---: | :--- |
| **SEC-01 / FB-01** | Client hardcoded root credentials & one-click dev login (`login/page.tsx`, `students/page.tsx`, `kucet_seed.py`) | P0 | **CLOSED** | Removed from TSX & seed; 0 static hits; Playwright & `test_developer_permissions.py` pass |
| **SEC-02 / FB-02** | Client `ensureDeveloperSession()` & `\|\| true` authz bypass (`students/page.tsx`) | P0 | **CLOSED** | Removed; RBAC UI checks & server RBAC enforcement pass |
| **SEC-03 / FB-03 / FB-04** | Unauthenticated `/api/fallback` & synthetic telemetry (`route.ts`, `supabaseFallback.ts`, `api.ts`) | P0 | **CLOSED** | Files deleted; `fetchFromApi` fails closed; `tsc` & `next build` compile clean |
| **SEC-04** | Hardcoded personal email backdoor & unauthenticated fallback (`academic.py:510-529`, `academic_service.py`) | P0 | **CLOSED** | Replaced with `require_roles` RBAC; regression tests prove 401/403 incl. spoofed email |
| **FB-10** | Hardcoded `"Gate G7 Status: READY FOR SIGN-OFF"` & synthetic TAR/FAR cards (`pilot/page.tsx`) | P1 | **CLOSED** | Bound to live telemetry; displays explicit `PENDING PHYSICAL VERIFICATION` / `UNVERIFIED` |
| **SEC-05** | Mobile SQLCipher `openDatabase` missing Keystore key, plaintext migration, Android backup & logout isolation | P0 | **TESTED (Unit); DEVICE VERIFY PENDING** | Code + header/key/migration logic implemented & tested (`flutter test` 36/36); on-device RMX5003 SQLCipher inspection not run yet (`adb` shell verification required) |
| **FB-08** | Client-minted `SES-...` advanced to `rosterFrozen` offline (`session_provider.dart`) | P1 | **CLOSED** | Kept explicit `DRAFT-LOCAL-...` pending draft; tested in `local_database_security_test.dart` & `session_provider_test.dart` |
| **FB-09** | Simulated model pack progress bar (`model_pack_manager.dart`) | P2 | **CLOSED** | Removed `Future.delayed`; fails closed on non-bundled packs; verified by `flutter test` |
| **FB-12 / SEC-12** | Hardcoded faculty Gmail quick-fill & PII directory (`kucet_faculty_directory.dart`, `login_screen.dart`, `home_screen.dart`, `class_pack_manager.dart`) | P1/P2 | **CLOSED** | PII directory & direct Supabase anon REST removed; debug tools gated `!kReleaseMode` |
| **ARC-01 / DB-01 / PERF-01** | SSE route retaining DB connection indefinitely (`events.py`) | P0 | **CLOSED (SQLite/FastAPI); PG CONCURRENCY BLOCKED** | Short-lived `_short_lived_db` context verified closed before `StreamingResponse` (`test_phase0_health_sse_outbox.py`) |
| **ARC-02** | Disconnected transactional outbox relay (`event_broadcaster.py`, `main.py`) | P0 | **CLOSED (Unit/Lifecycle); MULTI-CONTAINER BLOCKED** | Wired `_outbox_relay_loop` into `main.py` lifespan + deduplication + `SKIP LOCKED`; multi-container PG relay blocked on Docker daemon |
| **SEC-07** | SSE Bearer JWT exposed in browser `EventSource` URL query string (`events.py`, `api.ts`) | P1 | **TESTED** | Added `POST /events/ticket` short-lived ticket endpoint & updated `api.ts`; `?token=` kept temporarily for legacy test compatibility |
| **FB-05 / FB-06 / PERF-06** | Readiness 37 MB ONNX reload, fail-open `ModelArtifact` default `True`, hardcoded Prometheus `1`, missing worker heartbeats | P0/P1 | **CLOSED** | Added `WorkerHeartbeat` + Alembic migration `b2c3d4e5f6a7`, cached SHA-256 verifier, fail-closed 503 readiness, real Prometheus gauges |
| **SEC-06** | `MAX_IMAGE_PIXELS = None` & unbounded `UploadFile.read()` (`ingress_service.py`, `enrollment_service.py`, `capture.py`, `academic.py`, `demo.py`, `enrollment.py`) | P0 | **CLOSED** | Restored 40 MP bomb limit & 64 KB bounded `read_upload_bounded()`; adversarial tests pass |
| **FB-14 / SEC-11** | Missing `datetime` import in `generate_signed_url`, unsigned fallback & SSRF risk (`storage_service.py`) | P0/P1 | **CLOSED** | Imported `datetime`, fail closed on signing failure, blocked non-HTTPS/private/metadata SSRF |
| **FB-19 / ARCH-08** | Silent `except Exception: pass` catches in critical paths | P2 | **CLOSED (Phase 0 Backend Paths)** | Replaced silent catches in `security.py`, `dependencies.py`, `worker.py`, `events.py`, `event_broadcaster.py`, `recognizer_adapter.py`, `demo_service.py`, `governance_service.py`, `main.py` |
| **FB-07 / SEC-13 / SEC-14** | Weak staging/prod secret validation, dev tunnel host header exposure | P1 | **CLOSED** | Enforced 32+ char non-insecure `SECRET_KEY` in `staging`/`production`, stripped dev/ngrok hosts, wired `TrustedHostMiddleware` |
| **ARCH-06 (Contracts)** | Drifted `packages/contracts/lib/domain_contracts.dart` vs mobile copy | P1 | **CLOSED** | Synced identical SHA-256 (`486c027dc83e`) + added automated `scripts/sync_contracts.py --check` test |
| **FB-21** | CI throwaway self-signed Android signing fallback (`deploy.yml`, `build.gradle.kts`) | P1 | **CLOSED** | Blocked release builds without explicit keystore secrets; gated local fallback behind explicit `ALLOW_DEBUG_SIGNING_FALLBACK=true` |
| **CLEANUP** | Dead `backend/app/migrations/*.py`, duplicate root `models/`, `tmp_hf/` | P2 | **CLOSED** | Verified zero references, removed 7 dead/duplicate files (284 LOC + 37.22 MB binaries) |
| **CRED-ROTATION** | Institutional DB/Supabase user credential rotation & session revocation | P0 Operational | **OPEN (Operational Action Required)** | Procedure documented; live DB passwords must be rotated by authorized custodian |
| **PG-CONCURRENCY** | Real PostgreSQL 16 concurrency, `SKIP LOCKED`, & RLS integration run | Gate | **BLOCKED** | Local Docker Desktop / PostgreSQL 16 daemon unavailable; live institutional Supabase untouched |
| **NEXTJS-ADVISORY** | Next.js `16.4.3` security advisory flagged during `next build` | P1 Supply Chain | **OPEN** | Build compiled 23 routes cleanly, then flagged known security advisory requiring `next` upgrade |
