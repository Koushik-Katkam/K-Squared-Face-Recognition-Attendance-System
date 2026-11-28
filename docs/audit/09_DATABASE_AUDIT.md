# 09 — Database Engineering Audit

- **Authoritative Engine**: PostgreSQL 16 (Supabase Cloud in live dev/staging; Postgres 16 container in `docker-compose.prod.yml`; SQLite in unit tests/fallback).
- **Schema Governance**: Alembic (`backend/alembic/versions/`), 8/9 migration files, current live Supabase head = `a1b2c3d4e5f6`.

---

## 1. Verified Schema Strengths

1. **Ledger & Snapshot Integrity**:
   - `RosterSnapshot` & `RosterSnapshotItem` freeze eligible students at session start, shielding historical percentages from later roster drops/additions.
   - `AttendanceRecord` (`backend/app/domain/models/attendance.py`) enforces `UniqueConstraint("session_id", "unit_id", "student_id", name="uq_attendance_student_unit")` preventing duplicate student marks per unit.
   - `CommitReceipt` enforces unique `idempotency_key` and `session_id` anchoring server HMAC-SHA256 commit hashes (`CommitService`).
   - `AuditEvent` models an append-only correction/override trail (`before_state`, `after_state`, `reason`).
2. **Row Level Security (RLS) on Supabase**:
   - Live query (`pg_tables`) confirmed `rowsecurity = True` on `users`, `students`, `face_evidences`, `outbox_events`, and `ai_agent_evaluation_benchmarks`, restricting biometric tables strictly to `service_role`.
3. **Bounded Job Queue (`VisionJob`)**:
   - Uses `with_for_update(skip_locked=True)` in `QueueService.claim_jobs` (`queue_service.py:49`), enabling multi-worker horizontal scaling without duplicate frame claims.

---

## 2. Database Defects & Technical Debt

| ID | Issue | Location | Impact | Fix |
| :--- | :--- | :--- | :--- | :--- |
| **DB-01 (P0)** | **SSE Route Connection Leak** | `backend/app/api/v1/events.py:67` | Keeps `SessionLocal` DB connection checked out for duration of SSE stream. Exhausts `pool_size=20 + max_overflow=10` under 31 concurrent browser tabs. | Release DB session immediately after initial replay query; use short-lived sessions or async `LISTEN/NOTIFY`. |
| **DB-02 (P1)** | **Zero Database `CheckConstraint`s** | `backend/app/domain/models/*.py` | Pydantic checks API inputs, but DB schema lacks `CHECK` constraints for ranges (`similarity_score BETWEEN -1 AND 1`, `unit_index >= 0`, `attempt_count <= max_attempts`, `embedding_dimension > 0`). | Add Alembic migration enforcing key domain `CheckConstraint`s. |
| **DB-03 (P1)** | **No `pgvector` Indexing Despite Docs** | `backend/app/domain/models/student.py:81` | `EnrollmentProfile.vector_data` is a plain `JSON` column (`List[float]`), contradicting `README.md:76` ("pgvector"). Works fine at <1,000 students via Python/NumPy dot product, but prevents DB-side ANN search if institutional scale >50k profiles. | Update `README.md` truthfully to `JSON`; adopt `pgvector` only if gallery search moves inside Postgres (>10k roster). |
| **DB-04 (P1)** | **Coexistence of Dead `app/migrations/` Scripts** | `backend/app/migrations/*.py` (4 files, 284 LOC) | Legacy manual scripts sit inside the production `app/` package outside Alembic's version chain. | Remove the 4 unused files (already superseded by Alembic migrations). |
| **DB-05 (P2)** | **No Automated Retention Purge Cron & Missing Worker Heartbeat Table** | `docker-compose.prod.yml`; `worker.py` | Ephemeral raw classroom frames (`frames`) have purge logic in governance endpoints/tests, but no scheduled background purge runner in production Compose. Also, no `worker_heartbeats` table exists for `/health/readiness` & `/metrics` to query. | Add a `worker_heartbeats` table updated every loop by `VisionWorker`, and schedule a daily retention purge job (`cron`/worker tick). |
| **DB-06 (P2)** | **Supabase Inactive Restoration "Unused Index" False Alerts** | Supabase Advisor | Post-dormancy recovery resets `pg_stat_user_indexes.idx_scan = 0`, causing Supabase Performance Advisor to flag all FK/lookup indexes as unused. | **Do NOT drop these indexes**. They are required for FK cascades and query plans once live traffic resumes. |
| **DB-07 (P2)** | **No Automated Off-Site Backup Verification in Prod Compose** | `docker-compose.prod.yml` | Postgres data lives in Docker volume `postgres_data_prod` with no scheduled `pg_dump` / WAL archiving service or restore test documented cleanly. | Add automated encrypted daily `pg_dump` to off-host storage + quarterly restore drill. |
