# K^2 FRS Local Remediation Tracker

> **Status Note (`main` @ `89d1476`):** Originally logged on `feat/v8-production-upgrade` (`8249a44`). V8 and V9 remediation plus PR #51 Dependabot/CodeRabbit fixes are now merged on `main` (`89d1476`), including `RECEIPT_SIGNING_KEY`, `PHOTO_CAPTURE_ENABLED`, `CAMPUS_TIMEZONE`, `IMAGE_STORAGE_PROVIDER`/`CLOUDINARY_URL`, Dual Fusion AI, SQLCipher v10, `69` Flutter tests, and `82`-package `backend/requirements.lock`.

- **Base Audit Branch / Commit**: `feat/v8-production-upgrade` (`8249a44d86e1994e6dd2ab930033cce66cbadf82`) -> Merged & superseded on `main` (`89d1476`)
- **Scope**: Combined Phase 0 + V8/V9 Remediation & Verification status across audit finding IDs.

| Finding ID | Description | Final Status | Local Verification Basis & Scope |
| :--- | :--- | :---: | :--- |
| **SEC-01 / FB-01** | Client hardcoded root credentials & one-click dev login (`login/page.tsx`, `students/page.tsx`, `kucet_seed.py`) | **CLOSED** | Removed across web & mobile; verified on physical RMX5003 UI (screenshot purged per `NEW-12`) and real-auth Playwright E2E |
| **SEC-02 / FB-02** | Client `ensureDeveloperSession()` & `\|\| true` authz bypass (`students/page.tsx`) | **CLOSED** | Removed; RBAC UI & backend `require_roles` enforcement verified |
| **SEC-03 / FB-03 / FB-04** | Unauthenticated `/api/fallback` & synthetic telemetry (`route.ts`, `supabaseFallback.ts`, `api.ts`) | **CLOSED** | Files deleted; `lib/api` refactored into modular domain files returning fail-closed errors; `0` `.next/static` hits |
| **SEC-04** | Personal email backdoor & unauthenticated fallback (`academic.py`, `academic_service.py`) | **CLOSED** | Removed; RBAC + spoofed-email 401/403 tests pass |
| **SEC-05** | Mobile SQLCipher Android Keystore passphrase, plaintext migration, `allowBackup="false"`, logout purge | **CLOSED (Debug Verified on RMX5003)** | Tested on physical RMX5003: migrated `49` students, initialized SQLCipher, `sqlite3` fails with `'file is not a database'`, `ALLOW_BACKUP` absent |
| **SEC-06** | `MAX_IMAGE_PIXELS = None` & unbounded `UploadFile.read()` | **CLOSED** | `40 MP` bomb limit + `64 KB` bounded chunked reader enforced across upload endpoints incl. `academic.py:348` CSV route |
| **SEC-07** | SSE Bearer JWT in URL query string (`events.py`, `api/events.ts`) | **CLOSED (Ticket Verified)** | `POST /events/ticket` 45s ticket issuance + consumption verified end-to-end in 20-step PG 16 E2E acceptance suite |
| **SEC-11 / FB-14** | Missing `datetime` import in `generate_signed_url`, unsigned fallback & SSRF | **CLOSED** | Signed URL & private-IP/non-HTTPS SSRF regression tests pass |
| **SEC-12 / FB-12** | Hardcoded faculty PII directory, quick-fill & Supabase anon REST client | **CLOSED** | Deleted directory & Supabase client (`apps/admin_console/lib/supabase.ts` also removed); debug visualizer gated `!kReleaseMode` |
| **SEC-13 / SEC-14 / FB-07** | Weak staging/prod secret validation, ngrok host exposure | **CLOSED** | Scrubbed `config.py` defaults; `TrustedHostMiddleware` + internal `"backend-api"` host configured; `.env*.example` clean |
| **ARC-01 / DB-01 / PERF-01** | SSE route retaining DB connection indefinitely (`events.py`) | **CLOSED** | Short-lived session verified released before stream; PG 16 `pool_size=2, max_overflow=0` test passes (`checkedout() == 0`) |
| **ARC-02** | Disconnected transactional outbox relay + `Frame.session_id` bug + `SUB_ADMIN` SSE owner ACL | **CLOSED** | Outbox relay loop wired in `main.py`; fixed worker `CaptureBatch` join (`worker.py`) & `SUB_ADMIN` SSE ownership (`event_broadcaster.py`) |
| **FB-05 / FB-06 / PERF-06** | Readiness 37 MB ONNX reload, fail-open `ModelArtifact` default, hardcoded metrics, missing worker heartbeats | **CLOSED** | `WorkerHeartbeat` + cached SHA-256 verification + truthful 503 readiness & Prometheus gauges verified |
| **FB-08 / FB-09** | Client-minted `SES-...` offline state & fake download progress loop | **CLOSED** | Verified via `flutter test` (`36/36`) and code cleanup |
| **FB-10** | Hardcoded `"Gate G7 Status: READY FOR SIGN-OFF"` & synthetic TAR/FAR cards (`pilot/page.tsx`) | **CLOSED** | Replaced with live readiness/governance telemetry and honest `UNVERIFIED` / `PENDING` indicators |
| **FB-19 / ARCH-08** | Silent `except Exception: pass` catches & technical debt monoliths | **CLOSED (Targeted Paths + Refactors)** | Split `apps/admin_console/lib/api.ts` into domain modules & extracted `demo_visualizer/{sweep_models,face_boxes_painter}.dart` |
| **FB-21** | Throwaway CI Android signing fallback (`deploy.yml`, `build.gradle.kts`) | **CLOSED** | Local signed release APK verified via `apksigner` (`Scheme v2`); keystore files gitignored |
| **ARCH-06** | Contract drift across Python / TS / Dart & wire enums | **CLOSED** | `python scripts/sync_contracts.py --check` (`SHA-256=486c027dc83e`) passes |
| **PG-CONCURRENCY** | Real PostgreSQL 16 concurrency, `SKIP LOCKED`, schema parity, RLS & dump/restore | **CLOSED (Local PG 16.16)** | Ran against isolated WSL2 PostgreSQL `16.16`; added migration `c3d4e5f6a7b8`; `24/24` persistence/concurrency + `20`-step E2E acceptance pass |
| **NEXTJS-ADVISORY** | Next.js `16.4.3` `SecurityFatalError` during build | **CLOSED** | Upgraded to `next@16.4.6`; `npm audit --omit=dev` shows `0 vulnerabilities`; `npm run build` exits `0` |
| **DEP-LOCK / CVE** | Unpinned backend requirements & `pyasn1 0.6.4` CVEs | **CLOSED** | Generated 62-package `requirements.lock` (`pyasn1==0.6.5`), `pip-audit` `0` vulns, CycloneDX 1.5 SBOMs exported |
| **CRED-ROTATION** | Historical credential rotation & token revocation in live institutional Supabase/Firebase | **OPEN (External Custodial Action Required)** | Code-side `ROLE_CHANGED` + `token_version` + `SECRET_KEY` tests pass locally; live institutional Supabase untouched per local-only policy |
| **PILOT-ACCURACY** | Held-out multi-row classroom KUCET evaluation (`heldout_kucet`) & permanent VPS/TLS cutover | **OPEN (External / Production Deployment Phase)** | Offline `ICFD_Samples` evaluation completed; full classroom held-out pilot & VPS cutover await Phase 1 deployment |
