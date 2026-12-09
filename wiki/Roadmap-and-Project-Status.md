# Roadmap & Operational Status

This document summarizes the verified engineering state of K² FRS on `main` (`89d1476`), alongside external hardware and pilot sign-offs still required for institutional cutover.

---

## Current Operational Status (V9 on `main`)

Software implementation, cross-language contract parity, V9 Dependabot dependency updates, Dual Fusion AI offline inference, SQLCipher v10 storage, and multi-tier CI workflows (including GitHub Actions, SonarCloud, Snyk, Socket, and Vercel) are merged on `main`. External live deployment secrets, physical classroom evaluation (`heldout_kucet` + consented cohort), and physical Android device testing remain outside automated CI:

- **V9 Sprint & Verification Ledger:** [`docs/audit/remediation/V9_FULL_SPRINT_EVIDENCE.md`](../docs/audit/remediation/V9_FULL_SPRINT_EVIDENCE.md)
- **Production Acceptance Checklist:** [`docs/audit/16_PRODUCTION_ACCEPTANCE_CHECKLIST.md`](../docs/audit/16_PRODUCTION_ACCEPTANCE_CHECKLIST.md)
- **V8 Baseline Manifest (Historical Pending Sign-Off):** [`reports/evidence/v8_release_manifest.yaml`](../reports/evidence/v8_release_manifest.yaml)

---

## Operating Boundaries & Non-Goals

1. **No Authoritative Autonomous Punching:** Computer vision never writes final attendance records without explicit faculty review and commit.
2. **No Permanent Classroom Photo Retention:** Classroom sweep frames are ephemeral and unlinked after the configured retention period (`RAW_FRAME_RETENTION_DAYS`, default 7 days).
3. **Storage Sovereignty Options:** Supports 100% self-hosted on-premise storage (`IMAGE_STORAGE_PROVIDER=local`) or Cloudinary authenticated storage (`cloudinary`), plus full offline mobile execution.
4. **Denominator Invariant:** Zero eligible conducted units render strictly as `N/A`.

---

## Pilot & Institutional Cutover Prerequisites

The automated pilot test (`backend/tests/test_controlled_pilot_simulation.py`) exercises workflow transitions, ledger commits, corrections, and retention using synthetic fixtures — it does not measure real-world face recognition accuracy (TAR/FAR) or live faculty timing. Physical campus cutover requires:
1. Configuring production infrastructure secrets (`DATABASE_URL`, `APP_DB_*`, `RECEIPT_SIGNING_KEY`, `AUTH_MFA_ENCRYPTION_KEY`, `KEYSTORE_BASE64`, `CLASS_PACK_PUBLIC_KEY_B64`, `EXPECTED_SIGNER_SHA256`) and rotating any shared development credentials.
2. Authorizing an institutional pilot cohort and completing physical RMX5003 Android device release-APK verification.
3. Optional K²-UFIN benchmark evaluation (`research/k2_ufin/`) once an independently labeled, privacy-approved held-out classroom dataset is provisioned outside git.

[Pilot readiness dossier](../docs/PILOT_READINESS_DOSSIER.md) · [Controlled pilot protocol](../docs/CONTROLLED_PILOT_PROTOCOL.md)
