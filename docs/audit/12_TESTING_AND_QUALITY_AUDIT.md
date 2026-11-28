# 12 — Testing and Quality Engineering Audit

---

## 1. Verified Test Execution Summary

| Suite | Command Run | Outcome | Caveats / Limitations |
| :--- | :--- | :--- | :--- |
| **Backend Unit & Integration** | `pytest backend -m "not playwright"` | **172 passed, 16 skipped**, 15 deselected (`playwright`) | Runs mostly against SQLite in-memory/temp DB; 16 database-embedding tests skipped when local gallery/env preconditions absent; `test_realtime_events.py` conflicts with Playwright greenlet loop if executed in the same process. |
| **Backend Playwright E2E** | `pytest backend/tests/test_playwright_admin_console.py` (in isolated run) | **15 passed** | Verifies Next.js SSR/UI DOM structure & badges against mock localStorage token (`mock-developer-token`), NOT live authenticated PostgreSQL backend. |
| **Mobile (Flutter)** | `cd apps/teacher_mobile; flutter test` | **31 passed** in ~5s | Tests Riverpod state machine, offline journal encryption, and empty screen widget rendering. Does **not** exercise live `onnxruntime` Android FFI or ML Kit physical camera frames. |
| **Admin Console (Next.js)** | `cd apps/admin_console; npm run typecheck` | **0 TypeScript errors** | Covers static types; unit test coverage minimal (`3` tests previously observed); `npm run build` not re-run in this audit. |
| **K²-UFIN Smoke Suite** | `python research/k2_ufin/smoke_test_k2_ufin.py` | **7/7 checks passed** | Verifies untrained 4.62M architecture, forward shapes, margin loss, ONNX export & ORT batch execution on random tensors. |

---

## 2. Test Authenticity Audit (Mock vs Real Behavior)

Static analysis of all **40 backend test files** (`7,240 LOC`):
- **Tests using `unittest.mock` / `MagicMock` / `monkeypatch`**: **6 files** (`test_database_persistence.py`, `test_demo_visualizer_pipeline.py`, `test_developer_permissions.py`, `test_hierarchical_rbac_and_department_isolation.py`, `test_phase_b_academic_admin_and_student_portal.py`, `test_student_enrollment_and_admin_lifecycle.py`).
- **Tests generating synthetic/blank `PIL.Image` or random NumPy vectors**: **16 files** (including `test_controlled_pilot_simulation.py`, `test_classroom_sweep_bench.py`, `test_evaluation_benchmark.py`, `test_strict_pad_and_decision_integrity.py`).
- **Real Strengths**: `test_commit_acid.py`, `test_attendance_ledger_completeness_and_corrections.py`, `test_auth_security.py`, `test_faculty_authorization.py`, `test_outbox_broadcaster.py`, `test_payload_guardrails.py`, `test_rate_limiter.py`, `test_roster_snapshot.py` validate genuine business invariants, SQLite ACID transactions, and HTTP error envelopes.

---

## 3. Critical Testing Gaps

| Missing Test Category | Current Coverage | Risk if Unaddressed |
| :--- | :--- | :--- |
| **Live PostgreSQL Concurrency & Isolation Tests** | Tests run on SQLite (which ignores `FOR UPDATE SKIP LOCKED` row locking & serializes writes globally) | Race conditions in `QueueService.claim_jobs`, concurrent commits, or `AttendanceRecord` tuple collisions under real Postgres load remain unverified. |
| **Real Multi-Container Integration & Outbox E2E** | Outbox relay `dispatch_pending_outbox_events` is unit-tested in isolation, not between `vision-worker` and `backend-api` containers | Cross-container SSE updates currently fail silently in Docker Compose (`ARCH-02`). |
| **Authenticated Security Regression Suite** | Missing negative tests checking `/api/fallback` removal, absence of hardcoded root creds in JS bundle, chunked upload DoS (`Transfer-Encoding: chunked`), and `X-Forwarded-For` rate limiting | P0 vulnerabilities pass existing CI silently! |
| **True Classroom Accuracy Evaluation (Held-Out Set)** | Baseline scoreboard (`86.13%` TAR) ran on synthetic fallback vectors (`heldout_kucet` missing on disk) | No quantitative ground truth yet for real back-row faces, fluorescent lighting, or lookalike disambiguation. |
| **Load & Soak Testing (k6 / Locust)** | Absent | SSE DB connection leak (`DB-01`) and `/health/readiness` model reload spike (`PERF-06`) were missed by unit tests. |
| **Physical Android Instrumented Tests** | Zero `integration_test/` suites on RMX5003 testing camera capture, `sqflite_sqlcipher` key unlock, `onnxruntime` memory usage across 20 sweeps, and background sync | Regressions in FFI inference, orientation rotation, or DB upgrades only discovered manually. |

---

## 4. Recommended Testing Strategy

1. **Postgres-Backed CI Service Container**: Add `services: postgres:16` in `.github/workflows/ci.yml` to run ACID, `SKIP LOCKED`, Alembic upgrade/downgrade, and RLS tests against real PostgreSQL.
2. **Containerized Production Smoke Gate (`scripts/smoke_release.py`)**: Expand to test `backend-api` -> `vision-worker` frame processing -> `IN_REVIEW` -> `commit` -> `receipt/verify` end-to-end inside `docker-compose.prod.yml` before tagging releases.
3. **Security CI Gate**: Add CI assertions verifying `grep -R "KucetDev" apps/` returns 0 hits, `/api/fallback` returns 404/absent, and `pip-audit`/`npm audit` fail on Critical/High CVEs with fixes.
4. **Physical Device Acceptance Run**: Run scripted 18-step acceptance checklist on RMX5003 over cellular data against the live VPS (laptop turned off).
