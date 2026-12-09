# Security & Vulnerability Reporting Policy

The **K² FRS** engineering team takes the security of university systems, student records, and biometric data with the utmost seriousness.

---

## Supported Versions

Security updates and patches are actively applied to the following release lines:

| Version | Supported | Status |
| :--- | :--- | :--- |
| **2.x (`main`)** | Yes | Active Primary Support |
| < 2.0.0 | No | End of Life / Superseded |

---

## Reporting a Security Vulnerability

If you discover a security vulnerability or potential privacy leak (particularly concerning biometric data exposure, presentation attacks, or unauthorized attendance ledger manipulation), please report it responsibly:

> **DO NOT file a public GitHub issue.**

Please report vulnerabilities via confidential communication to:
* **Primary Contact:** `security-frs@kucet.ac.in`
* **Subject Line:** `[SECURITY] K² FRS Potential Vulnerability - <Brief Description>`

### Please Include:
1. Description of the vulnerability and attack vector.
2. Steps to reproduce or proof-of-concept script.
3. Affected components (`teacher_mobile`, `admin_console`, `backend`, or `worker`).
4. Potential impact on student records or biometric privacy.

---

## Response Timeline

* **Initial Acknowledgment:** Within 48 hours of receipt.
* **Triage & Severity Assessment:** Within 5 business days.
* **Remediation & Patch Deployment:** Critical vulnerabilities will be addressed via hotfix within 14 days prior to public disclosure.

---

## Biometric Privacy & Invariant Protections

Security audits should verify that the system strictly adheres to our privacy and security invariants:
* Biometric embeddings normalized on the unit hypersphere (`128-D` OpenCV SFace in backend/worker; `512-D` MobileFaceNet ArcFace and `128-D` SFace on-device and in gated enrollment/demo paths) with model SHA-256 provenance checks.
* Ephemeral classroom photo frame purging (`purge_raw_frames`) and durable `biometric_deletion_records` processing after the configurable retention window (`RAW_FRAME_RETENTION_DAYS`, default 7 days).
* Complete biometric redaction across administrative views (`SafePrivacyFormatter`), audit logs, and BFF `HttpOnly` cookie sessions (`/control-plane/[...segments]`).
* Role-based access control (`SUPER_ADMIN`, `ADMIN`, `SUB_ADMIN`, `FACULTY`, `STUDENT`, `OPERATOR`, `DEVELOPER`, `WORKER`), PostgreSQL 16 `FORCE ROW LEVEL SECURITY`, privileged TOTP MFA (`AUTH_MFA_ENCRYPTION_KEY`, `AUTH_REQUIRE_PRIVILEGED_MFA`), dedicated HMAC-SHA256 `RECEIPT_SIGNING_KEY`, Cloudinary SSRF host validation, and SQLCipher v10 AES-256 mobile storage.

