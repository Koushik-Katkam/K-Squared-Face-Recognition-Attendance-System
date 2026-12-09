# Data Model & State Machine Specifications

The K² FRS persistence tier runs on **PostgreSQL 16** (with `FORCE ROW LEVEL SECURITY` for `k2_app` and `k2_worker` in production Compose), managing **41 ORM tables** across **30 Alembic migrations** (`3a42e90c6daf_initial_v7_1_baseline.py` through `k2v9_report_audit`). Biometric embeddings are stored as normalized float JSON arrays (`enrollment_profiles.vector_data`) rather than `pgvector`.

---

## Table Categorization Matrix (41 ORM Tables)

| Domain | Tables (`backend/app/domain/models/*.py`) | Responsibility |
| :--- | :--- | :--- |
| **Auth, Sessions & MFA** | `users`, `auth_sessions`, `mfa_credentials`, `account_grants`, `stream_tickets` | Institutional accounts, revocable sessions, Fernet-encrypted TOTP secrets, one-time codes, SSE stream tickets. |
| **Academic Hierarchy** | `departments`, `cohorts`, `academic_years`, `terms`, `subjects`, `subject_offerings`, `authorized_class_groups`, `class_group_member_cohorts`, `faculty`, `faculty_assignments`, `timetable_slots`, `faculty_substitutions`, `timetable_exceptions` | Organizational units, offerings, joint-class cohorts, teaching assignments, schedules & substitutions. |
| **Students, Consent & Biometrics** | `students`, `enrollments`, `enrollment_profiles`, `enrollment_submissions`, `student_data_corrections`, `biometric_deletion_records`, `biometric_consent_revisions` | Student lifecycle, multi-namespace templates (`sface_128d_v1`, `mobilefacenet_512d_v1`, finetuned), staged onboarding, DPDP consent history, deletion queue. |
| **Sessions & Snapshots** | `attendance_sessions`, `roster_snapshots`, `snapshot_student_items`, `attendance_units` | Session lifecycle, immutable frozen denominators, and `1..4` conducted unit state. |
| **Capture & Vision Queue** | `capture_batches`, `frames`, `face_evidences`, `vision_jobs`, `worker_heartbeats`, `model_artifacts`, `policy_versions`, `outbox_events` | Photo sweep metadata, SHA-256 frame checksums, job leasing, model registry approvals, policy thresholds, transactional SSE outbox. |
| **Ledger, Appeals & Audit** | `commit_receipts`, `attendance_records`, `attendance_appeals`, `audit_events` | Atomic attendance rows, HMAC-SHA256 commit receipts (`RECEIPT_SIGNING_KEY`), student appeals, and redacted immutable audit log. |

---

## State Machine Lifecycles

### 1. Attendance Session State (`SessionState`)

```mermaid
stateDiagram-v2
    [*] --> DRAFT : Faculty selects offering
    DRAFT --> ROSTER_FROZEN : Verify assignment & freeze snapshot
    ROSTER_FROZEN --> CAPTURING : Launch sweep capture
    CAPTURING --> CAPTURING : Additional frames uploaded
    CAPTURING --> PROCESSING : Enqueue vision job
    PROCESSING --> IN_REVIEW : Worker completes inference
    IN_REVIEW --> IN_REVIEW : Faculty adjudicates proposals / manual roll call
    IN_REVIEW --> FINALIZED : Atomic ACID commit executed
    DRAFT --> CANCELLED : Abandoned
    ROSTER_FROZEN --> CANCELLED : Cancelled prior to commit
    CAPTURING --> CANCELLED : Cancelled prior to commit
    FINALIZED --> [*]
    CANCELLED --> [*]
```

### 2. Vision Evidence State (`EvidenceState`)

Canonical states in `backend/app/domain/enums.py`:
- Ingress & queue stages: `CAPTURED`, `VALIDATING`, `QUEUED`, `PROCESSING`.
- Inference outcomes (`PolicyVersion` defaults `match_cosine_threshold = 0.363`, `margin_threshold = 0.10`, `min_face_size_pixels = 32`):
  - `CANDIDATE`: `s >= 0.363` and `margin >= 0.10` (and clears small-face review tier).
  - `REVIEW`: Margin conflict (`margin < 0.10`) or size-tier borderline review requiring faculty confirmation.
  - `UNKNOWN`: `s < 0.363` (`BELOW_MATCH_THRESHOLD`).
  - `INSUFFICIENT_EVIDENCE` / `RECAPTURE_REQUIRED` / `SECURITY_FAIL` / `SECURITY_UNCERTAIN` / `PIPELINE_ERROR`.

### 3. Background Job State (`JobState`)

Canonical values in `enums.py`: `PENDING`, `LEASED`, `COMPLETED`, `FAILED`, `DEAD_LETTER`.

---

## Atomic Ledger Commit & Chained HMAC-SHA256 Receipts

`CommitService` enforces ACID integrity when committing a session in `IN_REVIEW`:
1. Verifies faculty ownership and checks `(session_id, idempotency_key)` idempotency on `commit_receipts`.
2. Inserts `AttendanceRecord` rows per frozen student across conducted units (`1..4`) and locks `session.state = FINALIZED`.
3. Computes **HMAC-SHA256** (`RECEIPT_SIGNING_KEY`, or domain-separated `SECRET_KEY` when unset outside production) over canonical sorted JSON:
   - `session_id`, `idempotency_key`, `user_id`, `total_conducted`, `total_present`, `total_absent`, `timestamp` (plus `receipt_version` and `parent_receipt_id` when $>1$).
4. Appends an `AuditEvent` (`ATTENDANCE_COMMITTED`) carrying `decisions_digest` so `verify_session_receipt` detects both receipt tampering and unauthorized ledger row modifications. Post-commit corrections (`POST /api/v1/sessions/{session_id}/corrections`) issue chained successor `CommitReceipt` versions (`receipt_version > 1`).
