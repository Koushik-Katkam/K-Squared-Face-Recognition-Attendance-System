# K^2 FRS Local Test Evidence

> **V8 PG16 + RMX5003 Evidence Snapshot (`feat/v8-production-upgrade`):** The table below records the isolated PG 16 + physical RMX5003 V8 verification run. On current `main` (`89d1476`): backend non-Playwright local pytest is `276 passed, 41 skipped`, `flutter analyze && flutter test` is `0 issues / 69 passed`, Admin Console `npm test && npm run typecheck` is `3/3 passed / 0 errors`, `scripts/tests/` is `97 passed`, and `sync_contracts.py --check` passed (`SHA-256=f65d0e469484`) — see [`V9_FULL_SPRINT_EVIDENCE.md`](V9_FULL_SPRINT_EVIDENCE.md).

- **Snapshot Branch**: `feat/v8-production-upgrade` (evolved on `main` @ `89d1476`)
- **Condition**: Executed strictly locally after all final code & configuration edits, with zero skipped/weakened assertions and explicit reporting of every legitimate environment skip.

## 1. Test & Audit Suite Summary

| Suite / Command | Exact Scope & Target | Latest Verified Outcome | Notes / Exclusions |
| :--- | :--- | :--- | :--- |
| `pytest -m "not playwright" -rs -q` (`TEST_POSTGRES_URL=...:5434/frs_k2_test`) | Full backend unit, Phase 0 security regressions, real PostgreSQL 16 concurrency/RLS, and 20-step local PG 16 E2E acceptance | **199 passed, 15 skipped, 16 deselected** (exit `0`, `113.29 s`) | `16` deselected are Playwright browser specs (`-m "not playwright"`); `15` legitimate skips enumerated in Section 2 |
| `pytest tests/test_playwright_admin_console.py -q` | Built Next.js 16.4.6 Admin Console + real FastAPI JWT login via same-origin `/api/v1` proxy | **16 passed** (exit `0`, `43.05 s`) | Includes `test_e2e_real_fastapi_auth_login_and_students_navigation` against real Uvicorn |
| `pytest tests/test_database_persistence.py tests/test_postgresql_concurrency_integration.py -v` | Isolated WSL2 PostgreSQL `16.16` Alembic schema parity, `FOR UPDATE SKIP LOCKED`, outbox relay, SSE pool bounds, PG RLS, duplicate constraint | **24 passed** (exit `0`, `6.36 s`) | Verified prior + inside `199`-test run; `pg_dump -Fc` + `pg_restore` verified (`RESTORED_DEPT_COUNT=1`) |
| `pytest tests/test_local_e2e_acceptance_pg16.py -v` | 20-step E2E workflow on PG 16 + real ONNX YuNet/SFace + SSE ticket + ACID commit + HMAC verify + CSV/XLSX + appeal + purge + logout revocation | **1 passed (20 steps)** (exit `0`, `16.00 s`) | Also passed inside final `199`-test run |
| `npm audit --omit=dev; npm run typecheck; npm test; npm run build` | `apps/admin_console` (`Next.js 16.4.6`) | **0 vulns; 0 TS errors; 3 passed; build 17/17 routes** (exit `0`) | Compiled `.next/static` scanned (`STATIC_HITS: []`) |
| `pip-audit -r d:\k^2\backend\requirements.lock` | `62` pinned backend Python dependencies | **No known vulnerabilities found** (exit `0`) | `pyasn1` bumped `0.6.4 -> 0.6.5` |
| `flutter analyze --no-fatal-infos; flutter test --concurrency=1` | `apps/teacher_mobile` Dart analyzer + headless unit & widget tests | **No issues found!; 36 passed** (exit `0`, `9 s`) | Does not emulate camera or Android JNI on Windows |
| `python scripts/sync_contracts.py --check` | Shared contract & wire enum parity across Python, TS, Dart | **Passed** (exit `0`, `SHA-256=486c027dc83e`) | Exact byte match |
| Isolated 4-Container Docker Stack Probe (`k2-smoke-net`) | `postgres:16-alpine` + Alembic + `k2-backend-api:local-test` + `k2-vision-worker:local-test` + `k2-admin-console:local-test` + `caddy validate` | **Migration exit 0; Liveness 200; Worker Heartbeat `alive: true`; Web `/login` 200; Caddy Valid** | Readiness returns honest `503 DEGRADED` when Cloudinary/DB `ModelArtifact` registry unseeded |
| Physical Android Hardware (`realme RMX5003`) | `app-arm64-v8a-debug.apk` (`versionCode=2004`) over `adb reverse tcp:8000` -> local Uvicorn + PostgreSQL `16.16` | **Live UI login `200 OK`; 49-student SQLCipher migration verified; `sqlite3` refuses open** | `ALLOW_BACKUP` absent (`dumpsys`); `apksigner` Scheme v2 verified on signed `app-release.apk` |

## 2. Exact Enumeration of 15 Skipped Tests in Final `pytest` Run

Every skipped test in `pytest -m "not playwright" -rs -q` was skipped legitimately due to missing pre-seeded institutional database tables or legacy unseeded gallery rows in the default ephemeral SQLite `SessionLocal` fixture (`conftest.py`):

1. `tests/test_demo_model_switcher.py:74` (`1` skipped): `Requires full seeded PostgreSQL database with >= 28 enrolled students`
2. `tests/test_finetuned_database_embeddings.py:49, 60, 86` (`3` skipped): `Database connection unavailable: (sqlite3.OperationalError) no such table: enrollment_profiles` (`kucet_frs_sface_finetuned_v2`)
3. `tests/test_model_registry_and_inference.py:136` (`1` skipped): `Fine-tuned ONNX model not present in local workspace` (at legacy default path expected by test)
4. `tests/test_option1_database_embeddings.py:47, 58, 69, 77, 107` (`5` skipped): `Database connection unavailable: (sqlite3.OperationalError) no such table: enrollment_profiles` (`mobilefacenet_512d_v1`)
5. `tests/test_option3_database_embeddings.py:47, 58, 69, 77, 99` (`5` skipped): `Database connection unavailable: (sqlite3.OperationalError) no such table: enrollment_profiles` (`sface_128d_v1`)

Real ONNX inference & model integrity without pre-seeded DB tables were verified separately via `ICFD_Samples` (`10` gallery IDs, `30` probes) and inside [`test_local_e2e_acceptance_pg16.py`](file:///d:/k%5E2/backend/tests/test_local_e2e_acceptance_pg16.py).
