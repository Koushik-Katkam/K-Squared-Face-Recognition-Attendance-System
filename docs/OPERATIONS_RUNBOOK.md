# K² FRS — Production Operations Runbook
*Authoritative Operational Guide for Institutional Attendance Infrastructure at Kakatiya University College of Engineering & Technology (KUCET)*

---

## 1. System Overview & Component Topography

| Subsystem | Technology Stack | Runtime Mode | Default Port / Target | Health Check Probe |
| :--- | :--- | :--- | :--- | :--- |
| **Control Plane API** | FastAPI, SQLAlchemy 2.0 (sync), Pydantic V2 | Multi-worker Uvicorn | `TCP/8000` (`http://localhost:8000`) | `GET /api/v1/health/readiness` |
| **Vision Worker** | Python 3.12, ONNX Runtime, OpenCV | `SKIP LOCKED` Polling Daemon | Internal Process Queue | Worker heartbeat + `GET /api/v1/health/readiness` |
| **Admin Web Console** | Next.js 16.5, React 19.3, Tailwind CSS 4 | Standalone Node.js server | `TCP/3000` (`http://localhost:3000`) | `GET /api/v1/health/liveness` (`/` & `/system/readiness` UI) |
| **Relational Store** | PostgreSQL 16 (Alpine) | ACID Database Container (`FORCE ROW LEVEL SECURITY`) | `TCP/5432` (`postgres_data` / `postgres_data_prod`) | `pg_isready -U postgres -d frs_k2_prod` |
| **Teacher Mobile App** | Flutter 3.47, Dart `>=3.3.0 <4.0.0`, Riverpod 2.6 | Android APK (SQLCipher v10, ML Kit + ONNXRuntime) | Dynamic backend target (`--dart-define` in dev) | Client connectivity probe & offline journal monitor |

---

## 2. Standard Service Lifecycle Operations

### Starting the Stack
```bash
# Production stack (PostgreSQL, Alembic migration gate, API, Vision Worker, Admin Web, Caddy TLS)
docker compose -f docker-compose.prod.yml up -d

# Local development stack
docker compose up -d

# Verify container liveness and health status
docker compose -f docker-compose.prod.yml ps
```

### Checking Real-Time Logs
```bash
# Stream API logs with correlation identifiers
docker compose -f docker-compose.prod.yml logs -f backend-api

# Stream vision worker ONNX inference & retention purge telemetry
docker compose -f docker-compose.prod.yml logs -f vision-worker
```

### Applying Database Schema Migrations
```bash
# Execute backward-compatible Alembic upgrade (runs automatically in alembic-migration service)
docker compose -f docker-compose.prod.yml exec backend-api alembic upgrade head
```

### Graceful Teardown
```bash
# Gracefully signal SIGTERM and stop containers
docker compose -f docker-compose.prod.yml down
```

---

## 3. Database Backup & Disaster Recovery Procedures (Checklist Section 34)

### Recovery Objectives
* **Recovery Point Objective (RPO):** $\le 1$ hour.
* **Recovery Time Objective (RTO):** $\le 15$ minutes.

### Encrypted database backup and recovery drill

Use the PostgreSQL client tools on the recovery host. Set `BACKUP_ENCRYPTION_KEY` and the source `DATABASE_URL` through the operational secret store. Create the destination database with a unique name on the recovery cluster. Set `RESTORE_DATABASE_URL` to its connection URL through the same secret store.

```bash
archive="backups/frs_$(date -u +%Y%m%d_%H%M%SZ).k2bak"
python scripts/database_backup_restore.py pg-backup --out "$archive"
python scripts/database_backup_restore.py pg-verify --in "$archive"
python scripts/database_backup_restore.py pg-restore --in "$archive" --target-db-url "$RESTORE_DATABASE_URL" --restore-privileges
```

The restore command checks that the destination is empty and runs the archive in one PostgreSQL transaction. Compare its Alembic revision, attendance ledger totals and signed receipts with the backup manifest. Provision the restricted application roles and verify permissions before connecting an isolated API and worker. Record elapsed recovery time and the timestamp of the latest recovered transaction. A drill can run alongside the live application.

---

## 4. Emergency Faculty Override & Adjudication Protocol (Checklist Section 44)

In the event of network disruption, sensor failure, or lighting anomalies:
1. **Mobile Fallback:** Faculty opens the **Manual Roll-Call** screen (`manual_attendance_screen.dart`) directly from the mobile app.
2. **Adjudication Sheet:** For ambiguous lookalikes or unrecognized sightings (`UNKNOWN`), faculty manually selects `PRESENT_CONFIRMED` or `ABSENT_CONFIRMED`.
3. **Audit Anchorage:** Initial commit appends an unalterable `ATTENDANCE_COMMITTED` event (`CommitReceipt` signed with `RECEIPT_SIGNING_KEY`). Post-commit modifications via `POST /api/v1/sessions/{session_id}/corrections` append `POST_COMMIT_OVERRIDE` / `APPEAL_PROCESSED` events and issue a chained successor `CommitReceipt` (`receipt_version`, `parent_receipt_id`).
4. **Administrative Audit Review:** Administrative officers review overrides on the Next.js Admin Console via `/audit/logs`.

---

## 5. Model Weight Certification & Rotation Gates (Checklist Section 49)

* **Face Detection Artifact (Worker):** `face_detection_yunet_2023mar.onnx` (plus `scrfd_500m_kps.onnx` in enrollment/demo 512-D pipeline; mobile uses Google ML Kit).
* **Face Embedding Artifacts:** `face_recognition_sface_2021dec.onnx` (`sface_128d_v1` default in worker), optional `kucet_frs_sface_finetuned.onnx` (when `USE_FINETUNED_MODEL=true` and `ModelArtifact` approved), and `mobilefacenet_w600k.onnx` (512-D ArcFace on mobile & demo). All outputs are L2-normalized.
* **Gate Requirement:** Before deploying updated model weights (`ModelArtifact` + `PolicyVersion`), candidate ONNX binaries must match pinned SHA-256 digests and pass benchmark evaluation cleanly without unverified accuracy claims.

---

## 6. Incident Severity & Escalation Matrix (Checklist Section 35)

| Severity | Definition | Examples | SLA Response | Escalation Channel |
| :--- | :--- | :--- | :--- | :--- |
| **SEV-1 (Critical)** | Entire attendance infrastructure unavailable; faculty cannot conduct or commit sessions during exam/class hours. | Database connectivity outage, API crash loop, corrupted attendance receipts. | $\le 15$ minutes | DevOps Lead, Dean Academics |
| **SEV-2 (High)** | Degradation in vision inference; batch jobs queueing without worker processing. | GPU out-of-memory, vision worker starvation, ONNX runtime failure. | $\le 45$ minutes | Computer Vision Engineer, Platform Admin |
| **SEV-3 (Medium)** | Individual mobile device synchronization error; non-blocking UI anomaly. | Rate limit triggered on single IP, image upload retry needed. | $\le 4$ hours | Helpdesk, App Maintainer |
| **SEV-4 (Low)** | Minor cosmetic or documentation inconsistency. | Typo in report text, non-blocking telemetry delay. | Next Sprint | Repository Maintainers |

---

## 7. Postmortems & On-Call

On-call escalation follows the SEV matrix above (DevOps Lead → Dean Academics for
SEV-1; Computer Vision Engineer / Platform Admin for SEV-2). A named incident owner
coordinates from declaration to mitigation and owns the postmortem.

Every SEV-1/SEV-2 incident (and recurring SEV-3s) gets a blameless postmortem from
[`docs/operations/POSTMORTEM_TEMPLATE.md`](operations/POSTMORTEM_TEMPLATE.md), saved under
`docs/postmortems/YYYY-MM-DD-<slug>.md` within 2 business days. Action items must
carry an owner, a due date, and a verification method (test, drill, or dashboard) —
"fixed" without evidence does not close an action. Production-concerns status and
accepted gaps live in [`docs/audit/PRODUCTION_CONCERNS_AUDIT.md`](audit/PRODUCTION_CONCERNS_AUDIT.md).

