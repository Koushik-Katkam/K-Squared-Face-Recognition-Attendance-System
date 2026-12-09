# REST API Specification & Contract Reference

All communication with the FastAPI control plane uses versioned REST endpoints (`/api/v1`) documented in the canonical OpenAPI 3.1 contract ([`packages/contracts/openapi.json`](../packages/contracts/openapi.json) — **108 API paths**).

---

## Common Envelope Contracts

### Success Response (`ResponseEnvelope[DataT]`)
```json
{
  "success": true,
  "data": { ... },
  "correlation_id": "req-98fa-1204b",
  "timestamp": "2026-12-09T10:45:12.384Z"
}
```

### Error Response (`ErrorEnvelope`)
```json
{
  "success": false,
  "error": {
    "code": "NOT_FOUND",
    "message": "Session <id> not found.",
    "reason_code": "RESOURCE_NOT_FOUND",
    "details": null
  },
  "correlation_id": "req-98fa-1204b",
  "timestamp": "2026-12-09T10:45:12.384Z"
}
```

### Ingress Guardrail Responses (`backend/app/main.py`)
- **`413 Content Too Large`**: `code: "PAYLOAD_TOO_LARGE"`, `reason_code: "PAYLOAD_TOO_LARGE"` when request body exceeds `MAX_UPLOAD_SIZE_MB` (default `50` in config, `15` in `docker-compose.prod.yml`).
- **`415 Unsupported Media Type`**: `code: "UNSUPPORTED_MEDIA_TYPE"`, `reason_code: "PROHIBITED_MEDIA_TYPE"` for blocked MIME types (`application/x-msdownload`, `application/x-sh`, `application/x-dosexec`).
- **Headers**: `X-Correlation-ID`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, and production HSTS.

---

## API Router Catalog (108 OpenAPI Paths)

| Router Prefix | Endpoint Highlights | Role Guards |
| :--- | :--- | :--- |
| **`/api/v1/health`** | `GET /liveness`, `GET /readiness`, `GET /metrics`, `GET /slos`, `GET /circuit-breakers`, `GET /queue/dead-letter`, `POST /queue/dead-letter/{job_id}/retry` | Public (`liveness`/`readiness`/`metrics`) / `ADMIN`, `SUPER_ADMIN` |
| **`/api/v1/auth`** | `POST /login`, `/firebase`, `/refresh`, `/logout`, `/change-password`, `/account-code/redeem`, `/invitations`, `/mfa/{setup,confirm,verify,disable,regenerate-recovery-codes}`, `GET /me`, `GET/DELETE /sessions*`, user management | Public (`login`/`firebase`/`redeem`) / Authenticated / `ADMIN`, `SUPER_ADMIN`, `DEVELOPER` |
| **`/api/v1/academic`** | CRUD & queries for `/departments` (`POST`: `SUPER_ADMIN`), `/cohorts`, `/cohorts/rollover`, `/academic-years`, `/terms`, `/subjects`, `/offerings`, `/offerings/{id}/class-pack`, `/class-packs/public-key`, `/enrollments`, `/faculty`, `/faculty-assignments`, `/faculty/me/schedule`, `/groups`, `/timetable`, `/substitutions`, `/timetable-exceptions`, `/students` (+ `/{id}/photo`, `/{id}/lifecycle`), `POST /import/students/csv` | Authenticated / Role-gated (`SUPER_ADMIN`, `ADMIN`, `SUB_ADMIN`, `FACULTY`) |
| **`/api/v1/sessions` & `/capture` & `/review`** | `POST /sessions`, `GET /sessions*`, `/roster`, `POST /sessions/{id}/frames`, `/batches/{batch_id}/frames`, `POST /sessions/{id}/units/{unit_index}/confirm`, `GET /sessions/{id}/proposal`, `POST /sessions/{id}/manual-review`, `POST /sessions/{id}/adjudicate` | `FACULTY` / Role-gated |
| **`/api/v1` (Attendance & Ledger)** | `POST /sessions/{id}/commit`, `GET /sessions/{id}/receipt`, `POST /sessions/{id}/receipt/verify`, `POST /sessions/{id}/corrections`, `GET /offerings/{id}/analytics`, `/export/csv`, `/export/xlsx`, `/corrections/export/csv` | `FACULTY` / `ADMIN`, `SUPER_ADMIN` / Authenticated |
| **`/api/v1/governance` & `/audit`** | `GET /governance/status`, `POST /governance/purge`, `POST /governance/consent`, `GET /governance/biometric-deletions/summary`, `POST /governance/biometric-deletions/process`, `GET /audit/events` | `ADMIN`, `SUPER_ADMIN` |
| **`/api/v1/enrollment`** | `POST /submit` (`STUDENT`), `/mobile/direct-enroll`, `GET /submissions*`, `GET /submissions/{id}/photo`, `POST /submissions/{id}/{approve,reject,recapture}`, `GET /dashboard-stats` | `STUDENT` / `ADMIN`, `FACULTY` |
| **`/api/v1/student`** | Student profile (`GET /me`), attendance overview, session history, appeals submission, consent telemetry (`12` routes) | `STUDENT` |
| **`/api/v1/events`** | `POST /ticket` (short-lived single-use SSE stream ticket), `GET /stream` | Authenticated / Ticket |
| **`/api/v1/demo`** | `GET /models`, `POST /models/select`, `POST /analyze`, `GET /students` (`4` routes) | Dev/test gated (`DEMO_ENABLED=true`) |

---

## Key Governance & Correction Request Shapes

### 1. Authoritative Receipt Verification (`POST /api/v1/sessions/{session_id}/receipt/verify`)
Checks HMAC-SHA256 receipt signature (`RECEIPT_SIGNING_KEY`, plus explicit legacy `SECRET_KEY` verification fallback when `RECEIPT_SIGNING_KEY` is unset) and validates `AuditEvent.decisions_digest` & ledger record totals.

### 2. Post-Commit Attendance Correction (`POST /api/v1/sessions/{session_id}/corrections`)
Records faculty overrides or student appeals after `FINALIZED`, appends `POST_COMMIT_OVERRIDE` / `APPEAL_PROCESSED` audit events, and issues a chained successor `CommitReceipt` (`receipt_version`, `parent_receipt_id`).

### 3. Biometric Consent & Storage Purge (`POST /api/v1/governance/consent` & `/governance/purge`)
Consent toggles append an immutable `BiometricConsentRevision`, wipe active `EnrollmentProfile.vector_data`, and enqueue `BiometricDeletionRecord` jobs. `purge` unlinks raw frames past the retention window.
