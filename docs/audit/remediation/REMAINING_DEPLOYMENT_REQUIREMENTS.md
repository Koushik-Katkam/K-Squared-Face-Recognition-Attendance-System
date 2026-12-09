# K^2 FRS Remaining Deployment Requirements

Everything below lists ONLY prerequisites that intentionally require external infrastructure, custodian secrets, institutional data, or hardware actions outside this local-only workspace.

## 1. Authoritative Infrastructure & Secrets (Phase 1 VPS Cutover)

1. **Permanent Server Provisioning & DNS / TLS Termination**:
   - Provision Ubuntu server with Docker Engine + Compose v2 (`docker-compose.prod.yml`), point institutional DNS (`APP_DOMAIN`, e.g., `frs.kucet.ac.in`) to the host, and configure Caddy ACME (`ACME_EMAIL`) on ports `80` and `443` ([`Caddyfile`](file:///d:/k%5E2/infra/Caddyfile)).
2. **Production Environment Secrets (Never Committed)**:
   - Configure strong `POSTGRES_PASSWORD`, `APP_DB_PASSWORD`, `APP_DB_WORKER_PASSWORD`, `SECRET_KEY` (64+ random bytes), `RECEIPT_SIGNING_KEY`, `AUTH_MFA_ENCRYPTION_KEY`, `AUTH_REQUIRE_PRIVILEGED_MFA`, `CLASS_PACK_SIGNING_PRIVATE_KEY_PEM`, `CAMPUS_TIMEZONE` (`Asia/Kolkata`), `PHOTO_CAPTURE_ENABLED` (`true`), `ALLOWED_HOSTS` (domain + `backend-api`), `IMAGE_STORAGE_PROVIDER` (`local` or `cloudinary`), `CLOUDINARY_URL` / `CLOUDINARY_*`, and Firebase service account credentials in host Secret Manager / `.env`.
3. **Database Migrations & Backups on Production PostgreSQL 16**:
   - Run `alembic upgrade head` through head `k2v9_report_audit` (30 migrations, 41 ORM tables; automated in `alembic-migration` service in `docker-compose.prod.yml`) and schedule recurring encrypted `scripts/database_backup_restore.py` snapshots off-host.
4. **Institutional Credential Rotation (`CRED-ROTATION`)**:
   - Rotate passwords in live Supabase/Firebase for all historical dev/seed accounts, increment `token_version` on `users`, rotate `SECRET_KEY`, and verify pre-rotation JWTs return HTTP `401`.

## 2. Mobile Release Signing & Distribution

1. **Institutional Android Release Keystore & Verification Secrets**:
   - Configure `KEYSTORE_BASE64`, `KEYSTORE_PASSWORD`, `KEY_ALIAS`, `KEY_PASSWORD`, `CLASS_PACK_PUBLIC_KEY_B64`, and `EXPECTED_SIGNER_SHA256` in GitHub Actions Secrets before building CI release artifacts (`.github/workflows/deploy.yml`).
2. **Production Endpoint Build**:
   - Build `--release` APK/AAB with `--dart-define=API_URL=https://<institutional-domain>/api/v1` and `--dart-define=CLASS_PACK_PUBLIC_KEY_B64=...` (relying on `android:usesCleartextTraffic="false"` in [`AndroidManifest.xml`](file:///d:/k%5E2/apps/teacher_mobile/android/app/src/main/AndroidManifest.xml)).

## 3. Biometric & Pilot Acceptance Outside Local Sandbox

1. **Physical Camera Field Test Against Permanent HTTPS Backend**:
   - Verify end-to-end camera sweep capture, storage upload, vision worker processing, SSE streaming, and attendance commit from physical faculty devices over campus Wi-Fi/cellular (not `adb reverse`).
2. **Held-Out Classroom Evaluation (`heldout_kucet`)**:
   - Execute full multi-row classroom accuracy calibration and false-accept thresholding against authorized held-out KUCET classroom cohorts before enabling unattended auto-commit thresholds.
3. **Retention Purge Scheduling Verification**:
   - [`worker.py`](file:///d:/k%5E2/backend/app/worker/worker.py) already runs scheduled `purge_raw_frames` and `process_pending_biometric_deletions`; confirm cadence and deletion audit completion under continuous 24/7 host operation.
