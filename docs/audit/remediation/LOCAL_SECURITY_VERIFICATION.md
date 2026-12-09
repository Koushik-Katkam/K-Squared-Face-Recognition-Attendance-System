# K^2 FRS Local Security Verification

> **V8 Security Snapshot (`feat/v8-production-upgrade`):** V8 RMX5003 SQLCipher & local PG16 verification baseline; further strengthened on `main` (`89d1476`) with `next@^16.5.0`, `82`-package `backend/requirements.lock` (`fastapi==0.162.5`), `/control-plane` `HttpOnly` cookie BFF, dedicated `RECEIPT_SIGNING_KEY`, `PHOTO_CAPTURE_ENABLED` kill switch, explicit `IMAGE_STORAGE_PROVIDER`/`CLOUDINARY_URL`, SQLCipher v10, and SonarCloud/Snyk/Socket CI gates. *(Archived CycloneDX SBOM files under `sbom/` reflect the V8 62-package lockfile baseline and have not yet been regenerated for 82 packages.)*

- **Snapshot Branch**: `feat/v8-production-upgrade` (evolved on `main` @ `89d1476`)
- **Verification Scope**: Strictly local execution on Windows host, WSL2 Ubuntu PostgreSQL 16.16, local Docker containers, Next.js 16.4.6 build output, and physical Android `realme RMX5003`.

## 1. Web Framework & Supply-Chain Hardening (`NEXTJS-ADVISORY`)

- **Framework Upgrade**: Upgraded `apps/admin_console` to `next@16.4.6`, `react@^19.3.1`, and `react-dom@^19.3.1` inside [`package.json`](file:///d:/k%5E2/apps/admin_console/package.json).
- **Deprecated/Exposed Supabase Client Removal**: Deleted unused `apps/admin_console/lib/supabase.ts` which held hardcoded fallback URL/publishable key constants.
- **Audit & Production Build**:
  - `npm audit --omit=dev`: `found 0 vulnerabilities` (exit `0`).
  - `npm run build` (`Next.js 16.4.6 (Turbopack)`): compiled and generated all `17` static + dynamic routes cleanly with exit `0` (`SecurityFatalError` eliminated).
- **Compiled Bundle Secret Scan**: Scanned every `.js` artifact under `apps/admin_console/.next/static/` for `ngrok`, `sb_publishable`, `KucetDev`, `service_role`, and `hzqbgkdhxcnyakjjbjas` -> `STATIC_HITS: []`.

## 2. Backend Dependency Lockfile & SBOM Generation

- **CVE Remediation**: Upgraded `pyasn1==0.6.4` -> `0.6.5` (resolving `CVE-2026-119194`, `CVE-2026-119195`, `CVE-2026-119196`, `CVE-2026-119197`) and pinned all `62` runtime packages in [`requirements.lock`](file:///d:/k%5E2/backend/requirements.lock).
- **Dependency Scan**: `pip-audit -r d:\k^2\backend\requirements.lock` -> `No known vulnerabilities found` (exit `0`).
- **Docker Container Pinning**: Updated [`Dockerfile`](file:///d:/k%5E2/backend/Dockerfile) and [`Dockerfile.worker`](file:///d:/k%5E2/backend/Dockerfile.worker) to install from `requirements.lock` and enable `--proxy-headers` / `--forwarded-allow-ips=*` for trusted Caddy rate-limiting headers.
- **CycloneDX 1.5 SBOMs** generated under `docs/audit/remediation/sbom/`:
  - [`backend.cdx.json`](file:///d:/k%5E2/docs/audit/remediation/sbom/backend.cdx.json): `16,865` bytes (`62` components)
  - [`web.cdx.json`](file:///d:/k%5E2/docs/audit/remediation/sbom/web.cdx.json): `39,390` bytes (`128` components)
  - [`mobile.cdx.json`](file:///d:/k%5E2/docs/audit/remediation/sbom/mobile.cdx.json): `17,440` bytes (`92` components)

## 3. Authentication, Authorization & Token Revocation

- **Immediate Role-Change Invalidation**: Added `ROLE_CHANGED` session check in [`dependencies.py`](file:///d:/k%5E2/backend/app/api/dependencies.py) (`Enum`/`str` safe) alongside `token_version` checks.
- **Verified Security Regression Coverage**: `test_auth_security.py` + `test_phase0_security_regressions.py` (`9 passed`) verified:
  - Password rotation revokes prior JWTs via `token_version` bump.
  - Explicit logout invalidates active bearer tokens.
  - `SECRET_KEY` rotation invalidates previously signed JWTs.
  - Role downgrade and account suspension invalidate active sessions immediately.
  - Non-admin users receive HTTP `403` on privileged routes.
- **Configuration & Host Header Boundaries**:
  - Removed hardcoded Supabase project URL/key and ngrok URL defaults from [`config.py`](file:///d:/k%5E2/backend/app/core/config.py) and `.env*.example`.
  - Stripped all `"ngrok-skip-browser-warning"` request headers across [`api/`](file:///d:/k%5E2/apps/admin_console/lib/api) and [`api_service.dart`](file:///d:/k%5E2/apps/teacher_mobile/lib/core/network/api_service.dart).
  - Enforced `TrustedHostMiddleware` in production/staging with internal Docker DNS `"backend-api"` permitted alongside institutional domain [`config.py`](file:///d:/k%5E2/backend/app/core/config.py#L52-L57).
- **Institutional Custodian Open Action (`CRED-ROTATION`)**: Historical credentials in external Supabase / Firebase were intentionally untouched by local execution and must still be rotated externally by an authorized custodian.

## 4. Database Isolation & Row-Level Security (PostgreSQL 16.16)

- Migration [`c3d4e5f6a7b8_enforce_rls_all_sensitive_tables.py`](file:///d:/k%5E2/backend/alembic/versions/c3d4e5f6a7b8_enforce_rls_all_sensitive_tables.py) enables PostgreSQL `ENABLE ROW LEVEL SECURITY` across `21` protected tables and reconciles ORM schema parity (`attendance_appeals`, `model_version`, `calibration_threshold`).
- Real PostgreSQL `16.16` integration suite (`test_postgresql_concurrency_integration.py`) verified non-superuser RLS isolation and department boundary enforcement.

## 5. Physical Android Device Security Verification (`realme RMX5003`, `SEC-05`)

- **Manifest & Backup Flags (`dumpsys package com.kucet.frs.frs_teacher_app`, `versionCode=2004`)**:
  - Observed `flags=[ DEBUGGABLE HAS_CODE ALLOW_CLEAR_USER_DATA ]` (`ALLOW_BACKUP` absent, verifying `android:allowBackup="false"`).
  - [`AndroidManifest.xml`](file:///d:/k%5E2/apps/teacher_mobile/android/app/src/main/AndroidManifest.xml#L15-L17) enforces `android:allowBackup="false"`, `android:fullBackupContent="false"`, and `android:usesCleartextTraffic="false"` for release builds, while [`debug/AndroidManifest.xml`](file:///d:/k%5E2/apps/teacher_mobile/android/app/src/debug/AndroidManifest.xml) scopes cleartext loopback (`127.0.0.1` via `adb reverse`) strictly to debug builds.
- **Keystore & SQLCipher At-Rest Encryption (Physical Device Proof)**:
  - Observed on RMX5003 `adb logcat`:
    - `[LocalDatabaseService] Legacy plaintext SQLite detected. Starting verified SQLCipher migration.`
    - `[LocalDatabaseService] SQLCipher migration verified (49 students migrated).`
    - `[LocalDatabaseService] SQLCipher encrypted database initialized.`
  - `run-as com.kucet.frs.frs_teacher_app` confirmed Android Keystore/encrypted prefs (`FlutterSecureKeyStorage.xml`, `FlutterSecureStorage.xml`) and `kucet_frs_offline.db` (`765,952` bytes, mode `rw-------`).
  - Pulled database header inspection & Python `sqlite3` check confirmed `HEADER_PREFIX_IS_PLAINTEXT: False` and `sqlite3.DatabaseError: 'file is not a database'`. Temporary host file was deleted immediately after verification.
- **Release Signing Integrity (`FB-21`)**:
  - `.gitignore` excludes `*.jks`, `*.keystore`, and `**/android/key.properties`.
  - Signed local `app-release.apk` (`201.9 MB`) verified via `apksigner verify --print-certs --verbose`: APK Signature Scheme v2 `true`, local release key `k2_release` (`SHA-256: 1ee1d34862b3f8a5c5ef63d007ec0b005dcbcd0eaf7a634e7e4c48ea013f1917`).
