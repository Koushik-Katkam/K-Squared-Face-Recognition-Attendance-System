# K² FRS — Repository Layout & Contract Architecture

## 1. Directory Structure & Boundary Separation

To maintain strict boundaries between the Python control plane, Next.js admin/enrollment web portal, Flutter teacher mobile client, and generated cross-language contracts, the repository is partitioned as follows:

```text
K-Squared-Face-Recognition-Attendance-System/
├── docs/                                # Architecture specs, ADRs, runbooks, checklists & audit evidence
│   ├── adr/                             # Architecture Decision Records (0001–0005)
│   ├── architecture/                    # Web & biometric enrollment data flows
│   ├── operations/                      # Model delivery, signing & account security runbooks
│   └── audit/                           # Point-in-time audits & living remediation trackers
├── packages/
│   └── contracts/                       # Single source of truth for cross-language API/domain contracts
│       ├── openapi.json                 # Canonical OpenAPI 3.1 schema (108 endpoints)
│       ├── src/                         # Canonical TypeScript DTOs & enums
│       ├── lib/                         # Canonical Dart DTOs & enums (synced with apps/teacher_mobile)
│       └── package.json                 # @frs/contracts typecheck package
├── backend/                             # FastAPI control plane, sync SQLAlchemy 2.0 ORM, ONNX worker
│   ├── pyproject.toml                   # Python 3.12 package & pytest configuration
│   ├── requirements.txt / requirements*.lock  # Locked runtime/dev/build dependencies
│   ├── alembic/                         # 30 PostgreSQL migrations (`3a42e90c6daf`..`k2v9_report_audit`)
│   ├── models/                          # Verified ONNX weights & model_manifest.json
│   ├── scripts/                         # Departmental enrollment & embedding extraction helpers
│   ├── app/
│   │   ├── main.py                      # FastAPI app factory, security headers, CORS, size limits
│   │   ├── core/                        # Config, sync DB pool, circuit breakers, rate limits, SLO, telemetry
│   │   ├── domain/                      # Canonical enums & 41 SQLAlchemy ORM tables
│   │   ├── schemas/                     # Authoritative Pydantic V2 DTOs (auth, academic, enrollment, events, governance, etc.)
│   │   ├── services/                    # Business logic (commit, roster, review, governance, storage, MFA, analytics)
│   │   ├── api/v1/                      # REST routers (academic, auth, attendance, audit, capture, demo, enrollment, events, governance, health, review, sessions, student)
│   │   └── worker/                      # ONNX worker, YuNet detector, SFace & ArcFace adapters, PAD adapter
│   └── tests/                           # 62 pytest modules (unit, RLS/concurrency, parity, benchmark, Playwright E2E)
├── apps/
│   ├── admin_console/                   # Next.js 16.5 / React 19.3 portal (24 App Router pages + HttpOnly BFF proxy)
│   └── teacher_mobile/                  # Flutter 3.47 / Riverpod 2.6 Android client (SQLCipher v10, ML Kit + ONNXRuntime)
├── research/
│   └── k2_ufin/                         # Stage A/B detector & recognizer R&D and open-set calibration tools
├── scripts/                             # Cross-repo CI/contract sync, backup/restore, model download & test suite
│   └── sync_contracts.py                # Syncs OpenAPI, TypeScript, and Dart contracts with SHA-256 verification
└── docs/FRS_V7_1_K2_Master_Project_Handbook_85_Prompt_Shot_Plan.md
```

---

## 2. Shared API Contract Governance

1. **Source of Truth**: The FastAPI control plane in `backend/app/schemas/` and `backend/app/domain/enums.py` is the authoritative source for API contracts.
2. **OpenAPI Generation**: FastAPI publishes OpenAPI 3.1 at `/openapi.json` (and `/docs` outside production).
3. **Zero Drift Enforcement**: Frontends must use `@frs/contracts` (`packages/contracts/src/`) and `apps/teacher_mobile/lib/data/models/domain_contracts.dart` rather than inventing ad-hoc endpoints or enum values.

Synchronize and verify contract parity across Python, OpenAPI, TypeScript, and Dart from the repository root:

```bash
python scripts/sync_contracts.py
python scripts/sync_contracts.py --check
npm --prefix packages/contracts run typecheck
```

---

## 3. Standard Response & Error Envelope

Every API response follows a deterministic envelope structure:

### Successful Response Envelope
```json
{
  "success": true,
  "data": { ... },
  "correlation_id": "req-98f3b14a-7182",
  "timestamp": "2026-12-09T12:00:00Z"
}
```

### Error Response Envelope
```json
{
  "success": false,
  "error": {
    "code": "FORBIDDEN",
    "message": "Faculty assignment has expired or is unauthorized for this subject offering.",
    "details": {},
    "reason_code": "FACULTY_ASSIGNMENT_NOT_EFFECTIVE"
  },
  "correlation_id": "req-98f3b14a-7182",
  "timestamp": "2026-12-09T12:00:00Z"
}
```

---

## 4. Core Domain Status & Role Enums

Frozen in `backend/app/domain/enums.py` and mirrored via `packages/contracts/`:

* **User Roles (`UserRole`)**: `SUPER_ADMIN`, `ADMIN`, `SUB_ADMIN`, `FACULTY`, `STUDENT`, `OPERATOR`, `DEVELOPER`, `WORKER`
* **Session States (`SessionState`)**: `DRAFT`, `ROSTER_FROZEN`, `CAPTURING`, `PROCESSING`, `IN_REVIEW`, `FINALIZED`, `CANCELLED`
* **Unit Finalization States (`UnitStatus`)**: `PENDING`, `CONDUCTED_CONFIRMED`, `NOT_CONDUCTED`, `COMMITTED`
* **Vision Evidence States (`EvidenceState`)**: `CAPTURED`, `VALIDATING`, `QUEUED`, `PROCESSING`, `CANDIDATE`, `UNKNOWN`, `INSUFFICIENT_EVIDENCE`, `RECAPTURE_REQUIRED`, `REVIEW`, `SECURITY_FAIL`, `SECURITY_UNCERTAIN`, `PIPELINE_ERROR`
* **Attendance Ledger States (`AttendanceStatus`)**: `PRESENT_CONFIRMED`, `ABSENT_CONFIRMED`, `EXCUSED`
* **Appeal States (`AppealStatus`)**: `PENDING`, `APPROVED`, `REJECTED`
* **Enrollment States (`EnrollmentStatus`, `EnrollmentSubmissionStatus`)**: `ACTIVE`, `DROPPED`, `SUSPENDED` / `PENDING_REVIEW`, `APPROVED`, `REJECTED`, `RECAPTURE_REQUIRED`, `WITHDRAWN`
* **Queue Job States (`JobState`)**: `PENDING`, `LEASED`, `COMPLETED`, `FAILED`, `DEAD_LETTER`
