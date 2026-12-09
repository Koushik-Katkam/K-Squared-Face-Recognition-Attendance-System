# 14 — Master Prioritized Remediation Plan

> **Historical Point-in-Time Plan (V8 Audit Baseline):** Phase 0 (`P0-1`..`P0-6`), `P1-1`, `P1-4`, `P1-5`, `P2-1`..`P2-3` code and CI items are now **resolved on `main` (`89d1476`)**; only live VPS/TLS provisioning (`P1-3`), held-out classroom dataset evaluation (`P2-4`), and experimental R&D remain external. See [`MASTER_ENGINEERING_TRACKER.md`](remediation/MASTER_ENGINEERING_TRACKER.md) and [`V9_FULL_SPRINT_EVIDENCE.md`](remediation/V9_FULL_SPRINT_EVIDENCE.md).

All effort estimates are **engineering estimates**, not schedule guarantees. Work is ordered strictly by dependency and production risk reduction.

---

## Phase 0 — Immediate Security & Truthfulness Hardening (P0 Blockers)
*Estimated Total Effort: 3–5 engineering days*

| Priority | Task & Targets | Dependencies | Regression Risk | Acceptance Criteria |
| :---: | :--- | :--- | :---: | :--- |
| **P0-1** | **Eliminate Client Root Auth & Bypass**: Remove `handleDeveloperLogin` / hardcoded credentials (`app/login/page.tsx`), remove `ensureDeveloperSession()` and `\|\| true` bypass (`app/students/page.tsx`), delete `/api/fallback/route.ts` and `supabaseFallback.ts`. Rotate all seeded/dev passwords in Supabase immediately. | None | Low | Static scan for default passwords/root bypasses returns 0 hits; Playwright & admin tests updated for real auth flow; unauthenticated `GET /api/fallback` returns 404. |
| **P0-2** | **Remove Backend Hardcoded Email Checks**: Replace `user.email != "koushikkatkam@gmail.com"` in `academic_service.py` with clean role/scope authorization (`UserRole.SUPER_ADMIN`, `UserRole.ADMIN` department-scoped). | None | Low | `pytest backend/tests/test_developer_permissions.py test_hierarchical_rbac_and_department_isolation.py` pass without personal email checks. |
| **P0-3** | **Fix Mobile SQLCipher Key & Gate Demo UI**: Generate/store cryptographic DB key in `flutter_secure_storage` and pass `password:` to `sqflite_sqlcipher` `openDatabase()` (`local_database_service.dart`). Gate login quick-fill (`login_screen.dart`), remove `kucet_faculty_directory.dart` PII, and hide demo visualizer in release builds. | None | Medium (DB migration v4) | Inspecting pulled mobile DB file via standard `sqlite3` fails without key; `flutter test` passes. |
| **P0-4** | **Fix SSE DB Pool Leak & Wire Outbox Relay**: Release `db` session in `events.py` before returning `StreamingResponse`; add background task in `main.py` lifespan calling `broadcaster.dispatch_pending_outbox_events` every 1–2s (or PG `LISTEN/NOTIFY`). | None | Low | 50 simultaneous SSE connections consume 0 persistent SQLAlchemy pool slots; worker job completion triggers live UI SSE event across separate processes. |
| **P0-5** | **Restore Decompression Bomb Guard & Bounded Upload Read**: Set `Image.MAX_IMAGE_PIXELS = 40_000_000` in `ingress_service.py`; enforce streaming byte cap during `upload_frame` (`capture.py`, `demo.py`, `enrollment.py`) to block chunked OOM DoS. | None | Low | Uploading malformed >50 MB chunked stream or 100 MP decompression bomb fails cleanly with HTTP 413 / 422. |
| **P0-6** | **Fix `health.py` & `storage_service.py` Truthfulness**: Add `worker_heartbeats` table updated by `VisionWorker`; compute real `worker_queue` status in `/readiness` and `/metrics` instead of hardcoded `1`; cache startup adapter probe instead of reloading 37 MB ONNX on every `/readiness`; import `datetime` in `storage_service.py:121`. | Schema migration | Low | Stopping `vision-worker` flips `/readiness` `worker_queue` to `DEGRADED`/`STALE` and Prometheus gauge to `0`. |

---

## Phase 1 — Permanent Zero-Laptop Infrastructure & CI/CD Hardening (P1)
*Estimated Total Effort: 4–7 engineering days*

| Priority | Task & Targets | Dependencies | Regression Risk | Acceptance Criteria |
| :---: | :--- | :--- | :---: | :--- |
| **P1-1** | **Fix Production Container Model Delivery & Next.js Build URL**: Bake verified ONNX models into `backend` images (or init script into Docker volume) removing broken `./backend/models` host-mask trap in `docker-compose.prod.yml`. Serve web & API same-origin via Caddy (`/api/*` -> `backend-api`, `/` -> `admin-console`) with `NEXT_PUBLIC_API_URL=/api/v1`. | P0-6 | Medium | Fresh `docker compose -f docker-compose.prod.yml up -d` passes `scripts/smoke_release.py` on clean Linux host without manual model copying. |
| **P1-2** | **Fix Rate Limiter Proxy Trust & Async Threading**: Configure Uvicorn `--proxy-headers`, parse `X-Forwarded-For` from Caddy internal subnet in `rate_limiter.py`, convert `async def` sync-DB endpoints (`academic.py`, `enrollment.py`) to `def` or `to_thread`. | None | Low | Simultaneous burst from IP A triggers 429 for IP A only; IP B behind Caddy remains unblocked. |
| **P1-3** | **Provision Permanent Cloud Host & Domain TLS**: Provision institutional Linux VPS (4 vCPU / 8 GB RAM), configure DNS A-record, Caddy HTTPS TLS, Supabase Pro or local Postgres 16 + automated encrypted daily `pg_dump`, and Cloudinary production bucket. | P0, P1-1, P1-2 | Medium | `smoke_release.py` passes against `https://api.frs.kucet.ac.in`; DB survives container restart; automated backup tested via restore drill. |
| **P1-4** | **Lock Dependencies & Enforce Production Release Signing**: Generate `backend/requirements.lock` (via `uv`/`pip-compile`); generate permanent institutional Android keystore stored in GitHub Secrets and prohibit CI throwaway self-signed keys for `main` APKs. | None | Low | Signed release APK builds cleanly in GitHub Actions and installs on RMX5003 over cellular/Wi-Fi. |
| **P1-5** | **Fix Mobile Offline Session Registration & Sync (`session_provider.dart`)**: Fail closed or distinguish explicit local-draft mode instead of pushing unregistered `SES-...` UUIDs to upload endpoints; remove fake `ModelPackManager.installPack` timer; run `OnDeviceVisionService` ONNX inference on background Dart `Isolate`. | None | Medium | Disconnected `selectOffering` either queues explicit offline session sync or surfaces truthful offline error; zero UI frame jank during 15-face detection. |

---

## Phase 2 — Architecture Clean-Up, PostgreSQL CI & Real Classroom Validation (P1/P2)
*Estimated Total Effort: 1–2 engineering weeks*

| Priority | Task & Targets | Dependencies | Regression Risk | Acceptance Criteria |
| :---: | :--- | :--- | :---: | :--- |
| **P2-1** | **Dead Code Removal & Contract Unification**: Delete `backend/app/migrations/*.py`, `models/`, `tmp_hf/`; unify `packages/contracts/lib/domain_contracts.dart` with mobile copy; split god-files (`demo_visualizer_screen.dart`, `api.ts`, `academic_service.py`, `enrollment_service.py`). | P0, P1 | Medium | Zero drifted contract hashes; all unit tests pass. |
| **P2-2** | **PostgreSQL CI & Security Regression Gates**: Run backend pytest against PostgreSQL 16 service container in CI (`ci.yml`) to verify `SKIP LOCKED`, Alembic up/down, and `CheckConstraint`s; run `pytest` Playwright tests against live API instead of mock `localStorage`. | P1-4 | Low | CI validates true Postgres concurrency & real E2E auth flows. |
| **P2-3** | **Automated Retention Purge & True Pilot Sign-Off**: Schedule daily 7-day raw capture purge job in worker; replace hardcoded `"READY FOR SIGN-OFF"` on `/pilot` with live DB audit metrics. | P1-3 | Low | Old frames automatically purged after retention window with `AuditEvent` records. |
| **P2-4** | **Physical Campus Pilot & Empirical Baseline Scoreboard**: Collect consented KUCET multi-row test dataset ($\ge 1,500$ genuine pairs, $\ge 50,000$ impostor pairs) across front/middle/back rows; re-run `benchmark_baseline_scoreboard.py`; execute all 18 physical acceptance workflow steps with developer laptop powered off. | P1-3, P1-4 | Low | Signed physical pilot report with true TAR@FAR=1e-3 and end-to-end latency measurements. |

---

## Phase 3 — K²-UFIN Custom Model & Optional Rust Migration (P3/P4)
*Estimated Total Effort: 4–10 engineering weeks (Post-Pilot)*

| Priority | Task & Targets | Dependencies | Regression Risk | Acceptance Criteria |
| :---: | :--- | :--- | :---: | :--- |
| **P3-1** | **Train & Validate K²-UFIN (Plan C)**: Train `k2_ufin_stage_b.py` from scratch on licensed public dataset (with Apache-2.0/clean licensing) -> campus augment -> distillation ablation -> MiniFASNet/early PAD calibration. | P2-4 | High | Only promote if K²-UFIN lower 95% CI beats YuNet + SFace on the locked KUCET physical scoreboard. |
| **P4-1** | **Optional Rust Control-Plane + ORT Runtime Migration (Option C)**: If multi-classroom throughput or VPS RAM limits require it, migrate `9,082` control-plane LOC (`axum` + `sqlx`) and `1,121` worker LOC (`ort`), retaining Python strictly for PyTorch training. | P2-4 | High | Full API contract, HMAC receipt, and embedding cosine parity verified (`<= 1e-5` drift) against existing integration tests. |
