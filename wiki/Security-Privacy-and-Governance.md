# Security, Privacy & Biometric Governance

K² FRS enforces defense-in-depth security controls, institutional biometric governance aligned with India's Digital Personal Data Protection (DPDP) Act 2023, and configurable storage sovereignty.

---

## Biometric Data Lifecycle & Sovereignty

1. **Configurable Sovereign or Authenticated Storage (`IMAGE_STORAGE_PROVIDER`):**
   - Self-hosted deployments configure `IMAGE_STORAGE_PROVIDER=local` to keep all classroom sweeps and enrollment portraits on campus storage (`STORAGE_DIR` / `/data/frames`) with zero third-party image egress.
   - Cloud-managed deployments configure `IMAGE_STORAGE_PROVIDER=cloudinary` (`CLOUDINARY_URL`) with SSRF URL allowlists (`res.cloudinary.com` / `api.cloudinary.com`) and historical remote asset deletion support even after switching back to `local`.
2. **Non-Invertible Mathematical Templates:** Backend inference maps face crops onto unit-hypersphere vectors (`128-D` OpenCV SFace in worker/postgres; `512-D` MobileFaceNet ArcFace in direct-enroll/demo/mobile). Vectors cannot reconstruct original facial photographs.
3. **Ephemeral Retention & Durable Deletion (`GovernanceService`):**
   - Background sweeps run `purge_raw_frames` (configurable `RAW_FRAME_RETENTION_DAYS`, default 7 days) and `process_pending_biometric_deletions` over durable `biometric_deletion_records`.
   - Consent revocation appends an immutable `BiometricConsentRevision`, clears active `EnrollmentProfile.vector_data = []`, queues deletion records, and routes students to manual roll call without academic penalty.

---

## Cryptographic & Application Controls

* **Authoritative Receipt Verification (`RECEIPT_SIGNING_KEY`):** Commits issue HMAC-SHA256 `CommitReceipt` signatures keyed by `RECEIPT_SIGNING_KEY` (preserving explicit domain-separated / legacy fallback verification for historical receipts). Post-commit corrections issue chained `receipt_version > 1` receipts, and `verify_session_receipt` validates signatures alongside immutable `AuditEvent.decisions_digest` records.
* **PostgreSQL 16 `FORCE ROW LEVEL SECURITY`:** Production deployments separate privileged migration execution from restricted `k2_app` and `k2_worker` runtime roles.
* **Privileged MFA & Tracked Sessions:** `AUTH_REQUIRE_PRIVILEGED_MFA=true` enforces TOTP MFA (`mfa_credentials` encrypted with `AUTH_MFA_ENCRYPTION_KEY`), backed by revocable `auth_sessions` and one-time `account_grants`.
* **Same-Origin HttpOnly Cookie BFF (Admin Web):** `/control-plane/[...segments]` keeps JWTs inside an `HttpOnly`, `SameSite=Lax` cookie (`frs_web_session`) with zero token persistence in `localStorage`. `public/robots.txt` blocks search crawlers.
* **Encrypted Mobile Edge Storage (SQLCipher v10):** Teacher Mobile protects offline rosters, adaptive pose templates, negative exclusions, and the 500-entry `OfflineSyncJournal` inside Keystore-backed AES-256 SQLCipher storage, wiping active caches on logout.
* **Ingress & Logging Guardrails:** Pre-parse size checks (`MAX_UPLOAD_SIZE_MB`: `50` default / `15` prod Compose), MIME filtering (`415` on executables/scripts), OWASP security headers, Firebase revocation checking (`check_revoked=True`), and `SafePrivacyFormatter` scrubbing tokens, secrets, vectors, and base64 images from logs.

---

## Role-Based Access Control (RBAC)

`backend/app/domain/enums.py` defines 8 `UserRole` values:
- **`SUPER_ADMIN` / `ADMIN` / `SUB_ADMIN`**: Institutional structure, enrollment approvals (`PENDING_REVIEW` -> `APPROVED`), governance purges, deletion sweeps, appeal reviews, and read-only redacted audit inspection (`audit_events`).
- **`FACULTY`**: Session creation, frozen roster inspection, classroom sweep capture (`PHOTO_CAPTURE_ENABLED`), proposal review, manual roll call, and ledger commits/corrections.
- **`STUDENT`**: Authenticated onboarding submission (`DPDP_ACT_2023_V1` consent), attendance viewing, consent management, and appeals (`/student/*`, `/enroll`).
- **`DEVELOPER` / `OPERATOR` / `WORKER`**: Internal service maintenance (`WORKER` isolates background queue execution via `k2_worker` RLS role rather than interactive API logins).

---

## Immutable Audit Trail (`audit_events`)

State-altering operations append rows to **`audit_events`** (`backend/app/domain/models/audit.py`):
- `id`, `timestamp` (UTC), `actor_user_id`, `action` (29 canonical `AuditAction` values), `resource_type`, `resource_id`, `before_state`, `after_state`, `reason`, and `correlation_id` — strictly free of raw biometric imagery or vector coordinates.
