# K^2 FRS Remaining Deployment Requirements

Everything below lists ONLY prerequisites that intentionally require external infrastructure, custodian secrets, institutional data, or hardware actions outside this local-only workspace.

## 1. Authoritative Infrastructure & Secrets (Phase 1 VPS Cutover)

1. **Permanent Server Provisioning & DNS / TLS Termination**:
   - Provision Ubuntu server with Docker Engine + Compose v2 (`docker-compose.prod.yml`), point institutional DNS (`APP_DOMAIN`, e.g., `frs.kucet.ac.in`) to the host, and configure Caddy ACME (`ACME_EMAIL`) on ports `80` and `443` ([`Caddyfile`](file:///d:/k%5E2/infra/Caddyfile)).
2. **Production Environment Secrets (Never Committed)**:
   - Configure strong `POSTGRES_PASSWORD`, `SECRET_KEY` (64+ random bytes), `ALLOWED_HOSTS` (domain + `backend-api`), `CLOUDINARY_*` (`IMAGE_STORAGE_PROVIDER=cloudinary`), and Firebase service account credentials in host Secret Manager / `.env`.
3. **Database Migrations & Backups on Production PostgreSQL 16**:
   - Run `alembic upgrade head` through head `c3d4e5f6a7b8` against the target PostgreSQL 16 database, and schedule recurring encrypted `pg_dump -Fc` snapshots off-host.
4. **Institutional Credential Rotation (`CRED-ROTATION`)**:
   - Rotate passwords in live Supabase/Firebase for all historical dev/seed accounts, increment `token_version` on `users`, rotate `SECRET_KEY`, and verify pre-rotation JWTs return HTTP `401`.

## 2. Mobile Release Signing & Distribution

1. **Institutional Android Release Keystore**:
   - Store the permanent institutional `.jks` keystore and signing secrets (`KEYSTORE_B64`, `KEYSTORE_PASSWORD`, `KEY_ALIAS`, `KEY_PASSWORD`) in GitHub Actions Secrets before building CI release artifacts (`d:/k^2/apps/teacher_mobile/android/k2-local-release.jks` is a gitignored local verification keystore only).
2. **Production Endpoint Build**:
   - Build `--release` APK/AAB with `--dart-define=API_URL=https://<institutional-domain>/api/v1` (relying on `android:usesCleartextTraffic="false"` in [`AndroidManifest.xml`](file:///d:/k%5E2/apps/teacher_mobile/android/app/src/main/AndroidManifest.xml)).

## 3. Biometric & Pilot Acceptance Outside Local Sandbox

1. **Physical Camera Field Test Against Permanent HTTPS Backend**:
   - Verify end-to-end camera sweep capture, Cloudinary upload, vision worker processing, SSE streaming, and attendance commit from physical faculty devices over campus Wi-Fi/cellular (not `adb reverse`).
2. **Held-Out Classroom Evaluation (`heldout_kucet`)**:
   - Execute full multi-row classroom accuracy calibration and false-accept thresholding against authorized held-out KUCET classroom cohorts before enabling unattended auto-commit thresholds.
3. **Retention Purge Scheduling Verification**:
   - Confirm [`worker.py`](file:///d:/k%5E2/backend/app/worker/worker.py) scheduled retention cleanup cadence matches institutional privacy retention policies under continuous 24/7 operation.
