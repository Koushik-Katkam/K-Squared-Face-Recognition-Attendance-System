# K² FRS — Classroom Attendance Proposal System

[![CI Pipeline](https://github.com/Koushik-Katkam/K-Squared-Face-Recognition-Attendance-System/actions/workflows/ci.yml/badge.svg)](https://github.com/Koushik-Katkam/K-Squared-Face-Recognition-Attendance-System/actions/workflows/ci.yml)
[![CD Pipeline](https://img.shields.io/badge/CD%20Deployment-GHCR%20%2B%20Signed%20APK-3b82f6.svg?logo=github-actions&logoColor=white)](.github/workflows/deploy.yml)
[![Security Audit](https://img.shields.io/badge/Security%20Audit-CI%20%2B%20Weekly-8b5cf6.svg?logo=github&logoColor=white)](.github/workflows/security.yml)
[![Official Wiki](https://img.shields.io/badge/Official%20Wiki-Documentation%20Mirror-blueviolet.svg?logo=github&logoColor=white)](wiki/Home.md)
[![Architecture Version](https://img.shields.io/badge/Architecture-K%C2%B2_FRS_Canonical-0f172a.svg)](docs/CONTRACT_ARCHITECTURE.md)
[![ADRs](https://img.shields.io/badge/ADRs-5%20Accepted-0284c7.svg)](docs/adr/)
[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](backend/)
[![Flutter](https://img.shields.io/badge/Flutter-3.47-02569B?logo=flutter&logoColor=white)](apps/teacher_mobile/)
[![Next.js](https://img.shields.io/badge/Next.js-16.5-000000?logo=next.js&logoColor=white)](apps/admin_console/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.162.5-009688?logo=fastapi&logoColor=white)](backend/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16%20RLS-4169E1?logo=postgresql&logoColor=white)](docker-compose.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)

**K² FRS** is an institutional classroom-photo attendance proposal system engineered for **Kakatiya University College of Engineering & Technology (KUCET)**.

The platform replaces single-face biometric punch kiosks and paper attendance ledgers with an asynchronous, multi-face classroom sweep workflow. Under this architecture, computer vision operates strictly as an **evidence producer**, not an authoritative decision maker. Faculty capture multi-photo sweeps (or run offline on-device Dual Fusion AI), review candidate proposals against an immutable roster snapshot, resolve lookalike or manual sightings, and execute atomic ledger commits anchored by cryptographic verification.

---

## Documentation Mirror & Technical Wiki

Complete institutional architecture specs live in [`wiki/`](wiki/Home.md):

| Manual | Description | Local Guide |
| :--- | :--- | :---: |
| **Wiki Home & Overview** | Core philosophy, proposal workflow, invariants, and index. | [Home.md](wiki/Home.md) |
| **System Architecture** | Multi-tier topology, cookie BFF, Docker stack, synchronous SQLAlchemy pool. | [System-Architecture.md](wiki/System-Architecture.md) |
| **Data Model & State Machines** | 41 ORM tables, 30 Alembic migrations, session & evidence state machines. | [Data-Model-and-State-Machine.md](wiki/Data-Model-and-State-Machine.md) |
| **Computer Vision Pipeline** | YuNet + SFace 128-D worker, 512-D ArcFace, and mobile Dual Fusion AI. | [Computer-Vision-Pipeline.md](wiki/Computer-Vision-Pipeline.md) |
| **REST API Reference** | OpenAPI 3.1 endpoint catalog (108 routes), envelopes, DTOs. | [API-Reference.md](wiki/API-Reference.md) |
| **Security, Privacy & Governance** | `RECEIPT_SIGNING_KEY`, RLS, MFA, SQLCipher v10, Cloudinary & DPDP governance. | [Security-Privacy-and-Governance.md](wiki/Security-Privacy-and-Governance.md) |
| **Operations & Deployment** | Docker Compose production stack, Alembic migrations, backup & restore drills. | [Operations-and-Deployment.md](wiki/Operations-and-Deployment.md) |
| **Roadmap & Project Status** | Quality gate verification matrix, test coverage, and institutional milestones. | [Roadmap-and-Project-Status.md](wiki/Roadmap-and-Project-Status.md) |

---

## Technical Documentation & Engineering Specifications

* **[Student Enrollment & Gallery Flow](docs/architecture/STUDENT_ENROLLMENT_AND_GALLERY_FLOW.md)**: Student submission workflow, DPDP consent revisions, EXIF sanitization, multi-model template extraction, and deletion queue.
* **[Website Architecture: Student & Admin Portal](docs/architecture/WEBSITE_ADMIN_AND_STUDENT_PORTAL.md)**: Cookie-backed BFF (`/control-plane`), student portal (`/enroll`, `/student`), and administrative workspaces (`/admin/*`, `/governance`, `/audit/logs`, `/reports/attendance`).
* **[Model Artifact Delivery Runbook](docs/operations/MODEL_ARTIFACT_DELIVERY.md)**: SHA-256 model digest verification, Docker image model baking, and fail-closed readiness.
* **[Release Signing Setup Runbook](docs/operations/RELEASE_SIGNING_SETUP.md)**: Fail-closed Android keystore injection, `CLASS_PACK_PUBLIC_KEY_B64`, and `apksigner` digest pinning.
* **[Account Security Operations](docs/operations/ACCOUNT_SECURITY.md)**: Password policy, one-time setup/recovery codes, and privileged TOTP MFA.
* **[K²-UFIN Model Research](research/k2_ufin/README.md)**: Independent Stage A/B training, open-set calibration, and CPU roster retrieval benchmark tools.
* **[Production Operations Runbook](docs/OPERATIONS_RUNBOOK.md)**: RPO/RTO targets, encrypted PostgreSQL backup/restore drills, manual overrides, and incident SLA matrix.
* **[Production Deployment Guide](docs/DEPLOYMENT_GUIDE.md)**: GitHub Actions secrets, `docker-compose.prod.yml` environment variables, and rollout checks.
* **[Master Engineering Checklist](docs/MASTER_ENGINEERING_CHECKLIST.md)** & **[Release Sprint Evidence](docs/audit/remediation/V9_FULL_SPRINT_EVIDENCE.md)**: Engineering inventory and verified test/quality-gate ledger.
* **[Architecture Decision Records (ADRs)](docs/adr/)**: Formal ADRs covering denominator arithmetic, roster freezing, ONNX pipelines, human review, and HMAC receipts.

---

## System Architecture

```mermaid
flowchart TD
    subgraph Client Tier
        TM["Teacher Mobile Client<br/>(Flutter 3.47 / Riverpod 2.6)<br/>ML Kit + Dual Fusion ONNX + SQLCipher v10"]
        AC["Admin Web Console<br/>(Next.js 16.5 / React 19.3)<br/>HttpOnly Cookie BFF"]
    end

    subgraph Control Plane
        API["FastAPI Application Server<br/>(Python 3.12 / FastAPI 0.162.5)<br/>REST Control Plane / RBAC / Rate Limiter"]
    end

    subgraph Processing Tier
        VW["Asynchronous Vision Worker<br/>(OpenCV Zoo ONNX / CPU)<br/>YuNet Detector + SFace 128-D + PAD + Sweeps"]
    end

    subgraph Persistence Tier
        DB[("PostgreSQL 16 / Supabase Database<br/>Authoritative Source of Truth<br/>41 Domain, Auth, Ledger & Queue Tables (RLS)")]
        OBJ[("Cloudinary Authenticated CDN / Local Disk<br/>Portraits & Ephemeral Capture Frames")]
    end

    TM -->|"HTTPS / REST (SHA-256 Verified Frames)"| API
    AC -->|"Same-Origin /control-plane BFF -> REST"| API

    API -->|"Sync SQLAlchemy 2.0 Connection Pool"| DB
    API -->|"StorageService (cloudinary or local)"| OBJ
    API -->|"Enqueue Vision Job (PENDING)"| DB

    VW -->|"SKIP LOCKED Lease (60s Timeout)"| DB
    VW -->|"Read Portrait / Frame Bytes"| OBJ
    VW -->|"Persist Proposals & Run Retention Purge"| DB

    style TM fill:#eff6ff,stroke:#3b82f6,color:#1e3a8a
    style AC fill:#f8fafc,stroke:#64748b,color:#0f172a
    style API fill:#ecfdf5,stroke:#10b981,color:#065f46
    style VW fill:#fffbeb,stroke:#f59e0b,color:#92400e
    style DB fill:#f5f3ff,stroke:#8b5cf6,color:#5b21b6
    style OBJ fill:#fafafa,stroke:#a1a1aa,color:#3f3f46
```

### Architectural Topologies: Server Control Plane vs. Mobile Local-First

K² FRS supports two complementary execution topologies:

1. **Server-Side Asynchronous Proposal Engine:**
   - Mobile clients capture multi-photo sweep bursts and stream SHA-256 verified frames to the FastAPI control plane.
   - Background worker daemons claim `vision_jobs` via `SELECT ... FOR UPDATE SKIP LOCKED` and run YuNet + SFace 128-D inference (`DetectorAdapter` + `RecognizerAdapter`).
   - Proposals are returned to faculty for review, lookalike/manual triage, and atomic ACID commit with HMAC-SHA256 receipts (`RECEIPT_SIGNING_KEY`).

2. **Mobile Local-First & Standalone On-Device Vision Engine:**
   - **Signed Class Data Packs (`ClassDataPackManager`) & `OfflineSyncJournal`:** Faculty sync ECDSA P-256 signed rosters and run on-device inference offline, buffering up to 500 mutations in an AES-GCM encrypted SQLCipher queue before relaying commits on reconnect.
   - **Standalone Offline Visualizer & Recorrection (`OnDeviceVisionService` + `LocalDatabaseService` v10):** Runs Google ML Kit 5-point face detection and on-device ONNXRuntime inference across Dual Fusion AI (`fusion_dual`), ArcFace 512-D, SFace 128-D, and fine-tuned SFace, backed by SQLCipher tables (`standalone_students`, `standalone_embeddings`, `standalone_template_bank`, `standalone_negative_exclusions`) with teacher reference-photo recorrection and hard-negative stranger/false-match suppression.

---

## Core Domain & Mathematical Invariants

### 1. Per-Conducted-Unit Denominator Rule
Attendance percentage is computed strictly as attended units over eligible conducted units:

```math
\text{Attendance Rate (\%)} = 100 \times \frac{\sum_{u \in U_c} \mathbb{I}(\text{status}(s, u) = \text{PRESENT})}{|U_c|}
```

where $U_c$ represents verified conducted units ($1 \le |U_c| \le 4$). When $|U_c| = 0$, attendance percentage evaluates strictly to **`N/A`**, never `0%` or `100%`.

### 2. Immutable Roster Snapshot
Transitioning from `DRAFT` to `ROSTER_FROZEN` snapshots all eligible enrollments (`roster_snapshots`, `snapshot_student_items`). Later roster additions or withdrawals do not retroactively alter frozen session denominators.

### 3. Open-Set Rejection Boundary
Worker and enrollment matching use L2-normalized unit-hypersphere embeddings ($128$-D SFace on $\mathbb{S}^{127}$ or $512$-D MobileFaceNet on $\mathbb{S}^{511}$). Default worker `PolicyVersion` rules (`match_cosine_threshold = 0.363`, `margin_threshold = 0.10`, `min_face_size_pixels = 32`):
- Matches below `0.363` route to `UNKNOWN`.
- Clear top-1 candidates meeting both similarity and margin thresholds propose `CANDIDATE`.
- Borderline top-1 vs. runner-up margins (`margin < 0.10` or size-tier review checks) route to `REVIEW` for explicit faculty adjudication.

### 4. Genuine Inference vs. Cryptographic Hashing
- Neural detection and embedding extraction operate strictly on pixel tensors via ONNXRuntime / OpenCV (`STRICT_INFERENCE=1` fail-closed in production/CI).
- `SHA-256` and `HMAC-SHA256` are used exclusively for frame deduplication, ONNX weight digest pinning, class-pack ECDSA integrity, and commit receipts (`RECEIPT_SIGNING_KEY`).

### 5. Zero Automatic Absence on Uncertainty
Ambiguous detections, low-quality crops, or withheld biometric consent (`BiometricConsentRevision`) never automatically penalize a student; faculty adjudicate every student explicitly (`ManualAttendanceScreen` / `ProposalReviewScreen`).

---

## Mobile On-Device Edge Inference & SQLCipher Storage

| Model Pipeline (`modelId`) | Detector | Recognizer Asset | Vector Space | Role |
| :--- | :--- | :--- | :---: | :--- |
| **`fusion_dual`** (Dual Fusion AI, On-Device Only) | Google ML Kit (5-Point) | `mobilefacenet_w600k.onnx` + `face_recognition_sface_2021dec.onnx` | 512-D + 128-D Fusion | Default offline accuracy mode with Dual Consensus rescue & borderline escalation |
| **`option_1`** / **`ml_kit_v1`** | ML Kit (mobile) / SCRFD-500M (server direct-enroll & demo) | `mobilefacenet_w600k.onnx` | 512-D L2-normalized | High-speed 512-D recognition |
| **`option_3`** | ML Kit (mobile) / YuNet (server) | `face_recognition_sface_2021dec.onnx` | 128-D L2-normalized (BGR `[0..255]`) | OpenCV Zoo SFace standard baseline |
| **`finetuned_v2`** | ML Kit (mobile) / YuNet (server) | `kucet_frs_sface_finetuned.onnx` | 128-D L2-normalized | Domain-calibrated KUCET SFace model (requires approved `ModelArtifact` & `USE_FINETUNED_MODEL`) |

---

## Repository Map

```text
K-Squared-Face-Recognition-Attendance-System/
├── .github/
│   ├── CODEOWNERS
│   ├── dependabot.yml
│   ├── pull_request_template.md
│   └── workflows/
│       ├── ci.yml                     # 15-job CI suite (Mobile, Admin, Backend, PG16 RLS, Playwright, Supply Chain, R&D)
│       ├── deploy.yml                 # Release-gated CD (GHCR containers + fail-closed signed APK + rollout)
│       └── security.yml               # Weekly pip-audit / npm audit / biometric scan & secret hygiene
├── apps/
│   ├── admin_console/                 # Next.js 16.5 / React 19.3 App Router (24 pages + /control-plane BFF)
│   │   ├── app/                       # /, /enroll, /enrollment, /student*, /admin*, /academic/*, /governance, /audit/logs, /reports/attendance, /pilot, /demo, /system/readiness
│   │   ├── components/                # Institutional navigation, sidebar & UI primitives
│   │   ├── lib/                       # Modular API clients (lib/api/*), session helper & barrel export
│   │   ├── test/api.test.mjs          # Node native test runner suite (3/3 passing)
│   │   ├── Dockerfile
│   │   └── package.json
│   └── teacher_mobile/                # Flutter 3.47 / Dart >=3.3.0 / Riverpod 2.6 Android client
│       ├── android/                   # Gradle 9.5.0, AGP 9.3.1, Kotlin 2.2.20, fail-closed release signing
│       ├── lib/
│       │   ├── core/                  # ai/ (OnDeviceVisionService), database/ (SQLCipher v10), network/, hardware/, storage/, permissions/, theme/, widgets/
│       │   ├── data/                  # Canonical Dart contracts synced with packages/contracts
│       │   ├── logic/                 # auth_provider.dart, session_provider.dart
│       │   └── presentation/screens/  # Home, Setup, Capture, Gallery, Review, Manual, Receipt, Demo Visualizer, Enrollment, History, Recovery
│       ├── test/                      # 12 Dart test suites (69/69 passing)
│       └── pubspec.yaml
├── backend/                           # Python 3.12 FastAPI control plane & ONNX worker
│   ├── alembic/versions/              # 30 PostgreSQL migrations (`3a42e90c6daf`..`k2v9_report_audit`)
│   ├── app/
│   │   ├── api/v1/                    # 108 OpenAPI endpoints (academic, attendance, audit, auth, capture, demo, enrollment, events, governance, health, review, sessions, student)
│   │   ├── core/                      # Config, sync SQLAlchemy pool, rate limiter, circuit breaker, SLO, redaction
│   │   ├── domain/models/             # 41 SQLAlchemy ORM tables & canonical enums
│   │   ├── schemas/                   # Pydantic V2 DTOs & response/error envelopes
│   │   ├── seeds/                     # KUCET seed & model/policy registry seeders
│   │   ├── services/                  # Business logic (commit, roster, review, governance, storage, MFA, enrollment, analytics)
│   │   └── worker/                    # SKIP LOCKED daemon, YuNet + SFace + ArcFace + PAD adapters
│   ├── models/                        # ONNX weights & model_manifest.json
│   ├── scripts/                       # Cohort enrollment & embedding extraction helpers
│   ├── tests/                         # 62 pytest modules (unit, PG16 RLS/concurrency, parity, Playwright E2E)
│   ├── requirements*.lock             # Locked runtime, dev & build dependencies
│   ├── Dockerfile / Dockerfile.worker
│   └── pyproject.toml
├── docs/                              # ADRs, architecture specs, operations runbooks, audits & remediation ledger
├── packages/contracts/                # Single source of truth: openapi.json, src/domain_contracts.ts, lib/domain_contracts.dart
├── research/k2_ufin/                  # K²-UFIN Stage A/B training, calibration & retrieval benchmarks
├── scripts/                           # sync_contracts.py, download_vision_models.py, database_backup_restore.py, verify_release_checks.py, scripts/tests/ (97 tests)
├── wiki/                              # Mirror of GitHub technical wiki
├── docker-compose.yml                 # Local multi-service development stack
├── docker-compose.prod.yml            # Production stack with Alembic migration gate, RLS DB roles, Caddy TLS
├── sonar-project.properties           # SonarCloud analysis configuration
├── Makefile / run.ps1                 # Monorepo automation entrypoints
└── LICENSE                            # Apache License, Version 2.0
```

---

## Core API Specification (Selected Routes — 108 OpenAPI Paths Total)

See [API-Reference.md](wiki/API-Reference.md) and [`packages/contracts/openapi.json`](packages/contracts/openapi.json) for the complete catalog:

| Route Group | Key Endpoints | Authorization |
| :--- | :--- | :--- |
| **Health & Telemetry** | `GET /api/v1/health/liveness`, `/readiness`, `/metrics`, `/slos`, `/circuit-breakers`, `/queue/dead-letter` | Public (`liveness`/`readiness`/`metrics`) / `ADMIN` |
| **Auth, MFA & Grants** | `POST /api/v1/auth/login`, `/firebase`, `/refresh`, `/logout`, `/mfa/*`, `/invitations`, `/account-code/redeem`, `GET /auth/sessions` | Public (`login`) / Authenticated / Admin |
| **Academic & Packs** | `GET/POST /api/v1/academic/{departments,cohorts,terms,subjects,offerings,enrollments,faculty,groups,timetable,substitutions,students}`, `GET /offerings/{id}/class-pack` | Authenticated / Role-gated |
| **Sessions & Capture** | `POST /api/v1/sessions`, `GET /sessions/{id}/roster`, `POST /sessions/{id}/frames`, `POST /sessions/{id}/batches/{id}/frames`, `GET /sessions/{id}/proposal`, `POST /sessions/{id}/{manual-review,adjudicate}` | `FACULTY` / Role-gated |
| **Commit & Ledger** | `POST /api/v1/sessions/{id}/commit`, `GET /sessions/{id}/receipt`, `POST /sessions/{id}/receipt/verify`, `POST /sessions/{id}/corrections`, `GET /offerings/{id}/{analytics,export/csv,export/xlsx}` | `FACULTY` / `ADMIN` / Authenticated |
| **Governance & Audit** | `GET /api/v1/governance/status`, `POST /governance/purge`, `POST /governance/consent`, `GET/POST /governance/biometric-deletions/*`, `GET /api/v1/audit/events` | `ADMIN` / `SUPER_ADMIN` |
| **Enrollment & Student** | `POST /api/v1/enrollment/submit` (`STUDENT`), `/mobile/direct-enroll`, `GET /submissions`, `POST /submissions/{id}/{approve,reject,recapture}`, `GET/POST /api/v1/student/*` | `STUDENT` / `ADMIN` / `FACULTY` |
| **Events & Demo** | `POST /api/v1/events/ticket`, `GET /api/v1/events/stream`, `GET/POST /api/v1/demo/{models,models/select,analyze}` | Authenticated / Dev-gated (`DEMO_ENABLED`) |

---

## Security, Privacy & Biometric Governance

1. **Authenticated & Sovereign Storage (`IMAGE_STORAGE_PROVIDER`):** Supports `cloudinary` (`CLOUDINARY_URL`) for hosted deployments and `local` disk storage (`STORAGE_DIR`) for self-hosted deployments, with historical remote cleanup support and SSRF allowlist validation.
2. **PostgreSQL 16 `FORCE ROW LEVEL SECURITY`:** Restricted runtime roles (`k2_app`, `k2_worker`) isolate API requests and background jobs; schema evolves across **30 Alembic migrations** covering **41 relational tables**.
3. **Cryptographic Receipt Verification (`RECEIPT_SIGNING_KEY`):** Commits issue HMAC-SHA256 `CommitReceipt` records signed with `RECEIPT_SIGNING_KEY` (and preserve domain-separated / legacy fallback verification paths), chained across post-commit corrections with `decisions_digest` integrity auditing.
4. **Privileged TOTP MFA & Session Tracking:** `AUTH_REQUIRE_PRIVILEGED_MFA`, encrypted `mfa_credentials` (`AUTH_MFA_ENCRYPTION_KEY`),Tracked `auth_sessions`, and one-time `account_grants`.
5. **HttpOnly Cookie BFF & Log Privacy Redaction:** Admin Console communicates via `/control-plane/[...segments]` (`frs_web_session` HttpOnly cookie, zero browser token storage), while backend `SafePrivacyFormatter` scrubs tokens, secrets, vectors, and base64 blobs from logs.
6. **DPDP Alignment & Durable Deletion:** Explicit `BiometricConsentRevision` history, manual non-biometric roll-call alternatives without penalty, 7-day raw frame retention sweeps (`purge_raw_frames`), and `BiometricDeletionRecord` processing.

---

## Environment Variables Reference

See [`backend/.env.example`](backend/.env.example) and [`docker-compose.prod.yml`](docker-compose.prod.yml):

| Variable | Tier | Default Value | Description |
| :--- | :--- | :--- | :--- |
| `DATABASE_URL` | Backend | `sqlite:///<tempdir>/frs_dev.db` | Sync SQLAlchemy URL (`postgresql+psycopg2://...` required in production/staging). |
| `SECRET_KEY` | Backend | Dev default | JWT signing secret ($\ge 32$ chars required outside dev/test). |
| `RECEIPT_SIGNING_KEY` | Backend | `""` | Dedicated HMAC-SHA256 key for `CommitReceipt` signatures (required in production). |
| `ENVIRONMENT` | Backend | `development` | `development`, `staging`, `production`, or `test`. |
| `CAMPUS_TIMEZONE` | Backend | `Asia/Kolkata` | Institutional IANA timezone for attendance dates & effective schedules. |
| `PHOTO_CAPTURE_ENABLED` | Backend | `true` | Kill switch gating server photo ingress & class-pack biometric bundles. |
| `IMAGE_STORAGE_PROVIDER` | Backend | `cloudinary` | Storage driver (`cloudinary` or `local`). |
| `CLOUDINARY_URL` | Backend | `None` | Cloudinary credentials (`CLOUDINARY_CLOUD_NAME` / `API_KEY` / `API_SECRET` also supported). |
| `ALLOWED_ORIGINS` | Backend | `["http://localhost:3000"]` | Allowed CORS origins (`CORS_ORIGINS` supported in Compose/BFF overlays). |
| `ALLOWED_HOSTS` | Backend | `["localhost","127.0.0.1","kucet.ac.in","backend-api"]` | Trusted `Host` headers. |
| `MAX_UPLOAD_SIZE_MB` | Backend | `50` (`15` in prod Compose) | Request body size guardrail (`413 Payload Too Large`). |
| `STORAGE_DIR` | Backend | `<tempdir>/frs_storage/frames` | Local disk capture frame path (`/data/frames` in Docker). |
| `LOG_LEVEL` / `LOG_FORMAT` | Backend | `INFO` / `text` | Logging verbosity and formatter (`json` in production). |
| `AUTH_REQUIRE_PRIVILEGED_MFA` / `AUTH_MFA_ENCRYPTION_KEY` | Backend | `false` / `""` | Enforces TOTP MFA for privileged admins and Fernet key encryption. |
| `USE_FINETUNED_MODEL` / `DEMO_ENABLED` | Backend | `false` / `false` | Toggles fine-tuned SFace weights and gated `/demo` endpoints. |
| `NEXT_PUBLIC_API_URL` | Web | `http://localhost:8000/api/v1` (`/api/v1` in prod) | Backend REST base URL used by Admin Console & Caddy BFF. |
| `API_URL` | Mobile | `http://127.0.0.1:8000/api/v1` | Default Flutter mobile backend target (`--dart-define`). |

---

## Verification & Test Matrix

Latest verified counts run locally on `main` (`89d1476`):

| Tier | Directory | Command | Verified Result |
| :--- | :--- | :--- | :--- |
| **Control Plane & Worker Suite** | `backend` | `python -m pytest tests/ -m "not playwright" -q` | **276 passed, 41 skipped** (`16` Playwright deselected; Postgres/live-DB tests skip cleanly when unconfigured) |
| **Playwright Browser E2E** | `backend` | `python -m pytest tests/test_playwright_admin_console.py -v` | **16 tests** (executed on CI `playwright-e2e` against Next.js standalone build) |
| **Teacher Mobile Analysis & Tests** | `apps/teacher_mobile` | `flutter analyze && flutter test` | **0 issues**, **69 passed** across 12 test suites |
| **Admin Console Tests & Typecheck** | `apps/admin_console` | `npm test && npm run typecheck` | **3/3 passed**, **0 type errors** (24 App Router pages) |
| **Shared Contracts Parity** | Root | `python scripts/sync_contracts.py --check` | **Passed** (`SHA-256=f65d0e469484`) |
| **Monorepo Tooling Tests** | `scripts` | `python -m pytest scripts/tests/ -q` | **97 passed, 4 subtests passed** |

---

## Community Guidelines, Accessibility & Governance

- **[Accessibility Statement](ACCESSIBILITY.md):** WCAG 2.1 Level AA commitment and non-biometric workflows.
- **[Code of Conduct](CODE_OF_CONDUCT.md):** Contributor Covenant institutional standards.
- **[Contributing Guide](CONTRIBUTING.md):** Architectural invariants, branching rules, and local verification checks.
- **[Security Policy](SECURITY.md):** Vulnerability disclosure timeline and biometric security invariants.

---

## License & Institutional Attribution

Licensed under the [Apache License, Version 2.0](LICENSE).

Copyright 2026 Kakatiya University College of Engineering & Technology (KUCET). All rights reserved.
