# 06 — Security, Privacy & Threat Model Audit

- **Scope**: Authentication, RBAC, secrets, input validation, biometric privacy, supply chain, and Indian DPDP Act 2023 alignment.
- **Note**: Per audit rules, literal secret passwords/tokens in code are referenced by exact file/line without reproducing active credentials unnecessarily.

---

## 1. Critical Security Findings (P0)

| ID | Category | Location | Finding & Impact | Recommended Fix |
| :--- | :--- | :--- | :--- | :--- |
| **SEC-01** | Exposed Root Credentials | `apps/admin_console/app/login/page.tsx:18-38, 102-125`; `apps/admin_console/app/students/page.tsx:84-93` | Hardcoded Tier-1 root account email/password and a one-click auto-login button shipped directly inside client-side JS bundles. Any external attacker opening `/login` or `/students` obtains full administrative & destructive database privileges. | Delete hardcoded credentials, one-click root buttons, and `ensureDeveloperSession()` immediately; rotate seeded account passwords in Supabase (`users` table) immediately. |
| **SEC-02** | Client Authz Bypass | `apps/admin_console/app/students/page.tsx:108` | `isDeveloper` check evaluates `... \|\| currentUser?.role === "DEVELOPER" \|\| true`, permanently enabling destructive UI actions (edit/delete student/photo) for every user. | Enforce explicit role check (`role === "ADMIN" \|\| role === "SUPER_ADMIN"`); never append `\|\| true`. |
| **SEC-03** | Unauthenticated Data Proxy | `apps/admin_console/app/api/fallback/route.ts:6-23` | Exposes Next.js server endpoint `GET /api/fallback?endpoint=...` querying Supabase PostgREST directly without checking JWT auth or `NODE_ENV`. | Delete `/api/fallback/route.ts` and `supabaseFallback.ts` from production builds. |
| **SEC-04** | Hardcoded Identity Backdoor | `backend/app/services/academic_service.py:638, 734, 794, 865` | Four administrative/destructive endpoints check `if user.email != "koushikkatkam@gmail.com" and user.role != UserRole.DEVELOPER`, hardcoding a personal Gmail address into authorization logic. | Replace personal email checks with strict RBAC roles (`UserRole.SUPER_ADMIN`, `UserRole.ADMIN`) and audit logs. |
| **SEC-05** | Unencrypted Mobile Biometric DB | `apps/teacher_mobile/lib/core/database/local_database_service.dart:34` | Imports `sqflite_sqlcipher`, but calls `openDatabase(path, version: 3, ...)` **without a `password:` parameter**, writing student names, roll numbers, portraits, and facial embeddings to unencrypted plaintext SQLite on device storage. (Contradicts `README.md` claim of AES-256 SQLCipher). | Generate/retrieve a cryptographic DB key stored in Android Keystore (`flutter_secure_storage`) and pass `password: dbKey` to `openDatabase(...)`. |
| **SEC-06** | DoS / Decompression Bomb | `backend/app/services/ingress_service.py:23`; `backend/app/api/v1/capture.py:49` | `Image.MAX_IMAGE_PIXELS = None` globally disables Pillow decompression bomb protection; `upload_frame` calls `file.file.read()` without chunk-bounded byte limit (bypassing `Content-Length` middleware if sent with `Transfer-Encoding: chunked`). | Restore bounded `Image.MAX_IMAGE_PIXELS` (e.g. `40_000_000` pixels = 40 MP) and enforce streamed byte limit while reading `UploadFile`. |

---

## 2. High-Priority Security Findings (P1 & P2)

| ID | Category | Location | Finding & Impact | Recommended Fix |
| :--- | :--- | :--- | :--- | :--- |
| **SEC-07** | Token Storage (XSS Risk) | `apps/admin_console/lib/session.ts:12, 18`; `apps/admin_console/lib/api.ts` | Admin JWTs stored in `localStorage`/`sessionStorage`, readable by any XSS payload. Combined with `GET /api/v1/events/stream?token=...` (`events.py:25`), JWTs also appear in proxy/HTTP access logs. | Migrate web admin sessions to `HttpOnly; Secure; SameSite=Lax` cookies or short-lived scoped SSE tickets (`POST /events/ticket` 30s TTL). |
| **SEC-08** | Proxy-Blind Rate Limiter | `backend/app/core/rate_limiter.py:86` | `request.client.host` resolves Caddy's Docker bridge IP rather than real client IP. One malicious caller can rate-limit the entire university (429 DoS), or bypass per-IP throttling across workers. | Parse trusted `X-Forwarded-For` from Caddy internal subnet only; tighten `/auth/login` and `/enrollment/submit` to strict per-IP/account limits (e.g. 10/min). |
| **SEC-09** | Unauthenticated Global Model Mutation | `backend/app/api/v1/demo.py:49-53` | `POST /demo/models/select` has zero authentication guard and mutates server-wide `_ACTIVE_MODEL_ID` (mitigated only in `production` because `/demo` router is disabled). | Require `require_roles([UserRole.ADMIN, UserRole.FACULTY])` even in dev/staging. |
| **SEC-10** | Missing Firebase Revocation & Email Enforcement | `backend/app/core/security.py:111` | `fb_auth.verify_id_token(token)` omits `check_revoked=True`. Revoked Google/Firebase tokens remain valid until expiry (up to 1 hour). | Pass `check_revoked=True` on token exchange `/auth/firebase`. |
| **SEC-11** | Signed URL Bug & Local Disk Fallback | `backend/app/services/storage_service.py:121` | `generate_signed_url` uses `datetime.now(timezone.utc)` without importing `datetime`/`timezone`, raising `NameError` caught silently on line 124 and returning unsigned `public_id`. | Import `datetime, timezone` cleanly; fail explicitly rather than masking exceptions. |
| **SEC-12** | Hardcoded PII in Mobile APK | `apps/teacher_mobile/lib/data/kucet_faculty_directory.dart`; `login_screen.dart:28, 516` | Exposes 20+ personal faculty Gmail accounts in decompilable Dart bytecode (`libapp.so`), plus a quick-fill login shortcut. | Remove static directory from mobile APK; load faculty profile strictly from authenticated `/auth/me` & `/academic/offerings`. |
| **SEC-13** | Default Weak Config Secrets | `backend/app/core/config.py:35, 63` | Defaults `ENVIRONMENT="development"` and `SECRET_KEY="dev_insecure_..."`. Safe only if `ENVIRONMENT=production` is explicitly injected in container env. | Require explicit `FRS_ENV` in Docker entrypoint or fail startup if `SECRET_KEY` starts with `dev_insecure_` when binding `0.0.0.0`. |
| **SEC-14** | Weak Production TLS / Header Posture on Direct Bindings | `apps/admin_console/next.config.ts`; `infra/Caddyfile` | Caddy sets HSTS & CSP (`Caddyfile`), good, but `ALLOWED_HOSTS` defaults to include `.ngrok-free.dev` and is not enforced via Starlette `TrustedHostMiddleware` in `main.py`! | Wire `TrustedHostMiddleware(allowed_hosts=settings.ALLOWED_HOSTS)` in `main.py` (enabled in `production`/`staging`). |

---

## 3. Biometric Privacy & DPDP Act (India, 2023) Alignment

Under India's **Digital Personal Data Protection Act, 2023 (DPDP Act)**:
- Facial photographs and derived biometric feature vectors (`128-D` / `512-D` embeddings) constitute personal data of **Data Principals** (students) requiring explicit, itemized, freely given consent (Section 6), purpose limitation, storage limitation (Section 8(7)), security safeguards (Section 8(5)), and an unpenalized right to withdraw consent (Section 6(4)).
- **Positive Controls Observed**:
  - `student_consents` table tracks granular consent (`consent_given`, `withdrawn_at`).
  - Withheld-consent students remain eligible via manual faculty roll-call (`test_controlled_pilot_simulation.py` verifies parity).
  - `delete_student_biometrics` allows purging embeddings/photos.
- **Compliance Gaps Requiring Remediation**:
  1. Do **not** describe embeddings as "irreversible" or "impossible to reconstruct" (academic literature demonstrates partial face reconstruction from white-box embeddings; embeddings remain regulated biometric personal data). (`README.md` was improved in V8, but all client docs/UI banners must maintain accuracy.)
  2. Fix **SEC-05** (`sqflite_sqlcipher` missing encryption password) immediately so cached biometric vectors on teacher phones are actually AES-256 encrypted at rest.
  3. **Automated Retention Purge Scheduler Missing**: `retention_policy_days` (e.g. 7–14 days for raw classroom sweep frames) is implemented as a service/endpoint check, NOT yet triggered by an automated production cron/worker sweep task.
  4. **Unverified Legal Compliance**: Full DPDP compliance requires institutional DPO sign-off, published privacy notice in English + Telugu, verified Cloudinary private-bucket lifecycle rules, and encrypted PostgreSQL backup retention limits. Therefore, legal compliance is **not declared** by this engineering audit.

---

## 4. Git History & Supply Chain Audit
- **Git Secret Scan**: Scanned full git commit log (`git log --all --name-only`) for `.env`, `.jks`, `.pem`, `.key`, `serviceAccount`: **0 committed credential files found**. Supabase publishable key (`sb_publishable_...`) and project URL appear in `config.py` and `supabase_config.dart` (acceptable for anon public keys only when strict RLS blocks sensitive tables, verified live on `students`, `enrollment_profiles`, `outbox_events`, `ai_agent_evaluation_benchmarks`).
- **Dependency Pinning**: `apps/admin_console` uses `package-lock.json` (`npm ci` in CI); `backend/pyproject.toml` uses lower bounds (`>=`) **without a lockfile** (`requirements.lock` / `uv.lock`), creating non-deterministic supply chain risk on rebuilds; `.github/workflows/ci.yml:385, 397` runs `npm audit` and `pip-audit` with `|| echo "::warning::..."` (non-blocking).
