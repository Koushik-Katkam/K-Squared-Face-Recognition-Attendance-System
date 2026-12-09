# Phase 0 Remaining Blockers, Credential Rotation & Operations Handshake

> **Historical Phase-0 Snapshot (V8):** Items `PG-CONCURRENCY`, `NEXTJS-ADVISORY` (`next@^16.5.0`), and `requirements.lock` / Docker model baking / scheduled retention purge have since been **resolved on `main` (`89d1476`)**. See [`REMAINING_BLOCKERS.md`](REMAINING_BLOCKERS.md) and [`REMAINING_DEPLOYMENT_REQUIREMENTS.md`](REMAINING_DEPLOYMENT_REQUIREMENTS.md) for current open external actions.

## 1. Blockers Still Open After Phase 0 Code Remediation

1. **Institutional Credential Rotation & Token Revocation (`CRED-ROTATION`, P0 Operational Action Required)**:
   - Prior commits on this branch exposed development/seed credentials (`KucetDev@2026`, seed faculty defaults) in git history and earlier web bundles. Removing them from current HEAD stops ongoing exposure, **but historical passwords in live Supabase remain valid until rotated**.
   - **Required Custodian Procedure**:
     1. Connect to Supabase SQL / Admin dashboard or authenticated `/api/v1/auth/change-password` and update password hashes for `koushikkatkam@gmail.com` (reclassify/disable personal email or rotate via CLI), `developer@frs.kucet.ac.in`, `hod.cse@kucet.ac.in`, `hod.ece@kucet.ac.in`, and any seeded faculty accounts using high-entropy unique passwords.
     2. Increment `token_version = token_version + 1` on affected `public.users` rows in PostgreSQL so every previously issued JWT immediately fails `dependencies.py` `token_version` validation.
     3. Rotate `SECRET_KEY` (generate fresh 64-byte secret) in production `.env` / Secret Manager and restart API pods (invalidating all older JWTs).
     4. Verify login fails (`401`) with legacy `KucetDev@2026` / pre-rotation JWTs, and only mark `CRED-ROTATION` `CLOSED` once verified on live Postgres.
2. **Live PostgreSQL 16 Concurrency Verification (`PG-CONCURRENCY`, BLOCKED)**:
   - Local Docker Desktop daemon (`dockerDesktopLinuxEngine`) and local Postgres service were not running during Phase 0 execution. Live institutional Supabase PostgreSQL was intentionally excluded from destructive/concurrency tests.
   - Run `TEST_POSTGRES_URL="postgresql://postgres:pass@localhost:5432/k2_test" pytest backend/tests/test_postgresql_concurrency_integration.py backend/tests/test_database_persistence.py` against an isolated Postgres 16 instance before Phase 1 VPS rollout.
3. **Physical Device RMX5003 SQLCipher & Release APK Verification (`SEC-05` Physical Verification)**:
   - Android Keystore `FlutterSecureStorage` + `sqflite_sqlcipher` passphrase wiring & migration logic passed headless Dart tests, but native `libsqlcipher.so` + Android Keystore execution was not tested on RMX5003 in this turn.
   - Verification step on RMX5003: launch app -> verify `[LocalDatabaseService] SQLCipher encrypted database initialized.` in logcat -> confirm pulled `kucet_frs_offline.db` returns `"file is not a database"` in standard `sqlite3`.
4. **Next.js Security Advisory (`next@16.4.3`)**:
   - `next build` compiled all 23 routes cleanly, then exited non-zero due to a Next.js framework security advisory requiring an upgrade (`npx next upgrade` / patched `next` version in `apps/admin_console/package.json`).
5. **Phase 1 Production Infrastructure Prerequisites (Expected Next Phase)**:
   - Permanent Ubuntu 24.04 VPS provisioning + HTTPS TLS domain via Caddy (`NEXT_PUBLIC_API_URL=/api/v1` same-origin routing), baking ONNX models into Docker images (removing `./backend/models` host mount mask), permanent institutional Android release signing keystore in GitHub Secrets, `backend/requirements.lock` pinning, Caddy `X-Forwarded-For` proxy rate-limiter headers, automated 7-day retention cron, and real held-out multi-row KUCET evaluation (`heldout_kucet`).

## 2. Phase 0 Exit & Phase 1 Readiness Determination

- **Are Code-Level Phase 0 Security & Reliability Controls Implemented & Verified?** **Yes** (`188` backend pytest passing, `36` Flutter tests passing, `15` Playwright tests passing, `0` TS errors, ONNX parity & contract parity verified).
- **Can Phase 1 Deployment Hardening Begin?** **Yes** — Phase 1 infrastructure hardening (VPS, Caddy same-origin TLS, Docker image model baking, Alembic upgrade on target DB, release keystore setup, Next.js dependency patch, and `requirements.lock` generation) can proceed next, **provided live user password rotation & `token_version` bump (`CRED-ROTATION`) and isolated PostgreSQL concurrency validation are executed before exposing any public domain to campus traffic.**
