# 01 — Complete Repository Inventory

- **Audited Commit**: `8249a44d86e1994e6dd2ab930033cce66cbadf82` (`feat/v8-production-upgrade`)
- **Exclusions**: `.git`, `node_modules`, `build`, `.dart_tool`, `.next`, `__pycache__`, `.venv`, `.pytest_cache`, `.gradle`.
- **Total Files Inventoried**: **591** (350 text/source/config/doc files; 241 binary/asset/IDE files).

---

## 1. Directory-Level Summary

| Directory | Files | Total Lines | Code LOC | Purpose | Importance | Status | Action |
| :--- | :---: | :---: | :---: | :--- | :--- | :--- | :--- |
| `backend/app/` | 73 | 13,717 | 11,681 | FastAPI control plane, worker, services, ORM models | Critical | Active | **IMPROVE** |
| `backend/alembic/` | 9 | 1,042 | 900 | Schema evolution migrations (9 revisions to `a1b2c3d4e5f6`) | Critical | Active | **KEEP** |
| `backend/tests/` | 41 | 9,106 | 7,240 | Pytest unit, integration, ACID, Playwright suites | High | Active | **IMPROVE** |
| `backend/models/` | 9 `.onnx` | — | — | YuNet, SFace, SCRFD-500M/2.5G, MobileFaceNet, Fine-Tuned weights (untracked binaries) | Critical | Active | **KEEP** |
| `apps/teacher_mobile/lib/` | 29 | 12,812 | 11,735 | Flutter Android app, Riverpod workflow, SQLite, ONNX Runtime | Critical | Active | **IMPROVE** |
| `apps/teacher_mobile/test/` | 8 | 1,008 | 832 | Flutter unit & widget tests (31 test cases) | High | Active | **KEEP** |
| `apps/teacher_mobile/assets/` | 9 | ~37,119 JSON | — | 5 Supabase-aligned student packs + 3 bundled `.onnx` models + sweep ground truth | Critical | Active | **KEEP** |
| `apps/admin_console/` | 41 TS/TSX | 10,887 | 10,018 | Next.js 15 administrative console, enrollment & student portals | High | Active | **REFACTOR** |
| `packages/contracts/` | 7 | 6,032 | 5,905 | Shared TypeScript, Dart (`domain_contracts.dart`), and OpenAPI 3.1 JSON | Medium | Drifted | **CONSOLIDATE** |
| `infra/` | 1 | 66 | 48 | Caddyfile reverse proxy with TLS & security headers | High | Active | **VERIFY_REQUIRED** |
| `scripts/` | 8 | 1,559 | 1,295 | Model downloader, release smoke probe, baseline scoreboard | High | Active | **KEEP** |
| `research/` | 18 | 1,371 | 1,075 | K²-UFIN Stage B research, margin warmup training, smoke test | Low (R&D) | Active R&D | **DEVELOPMENT_ONLY** |
| `kaggle/` | 3 | 853 | 719 | Offline GPU fine-tuning notebooks/scripts | Low (R&D) | R&D | **DEVELOPMENT_ONLY** |
| `.github/workflows/` | 8 | 871 | 650 | CI (mobile, admin, backend, Playwright), CD (GHCR + APK), Security | High | Active | **IMPROVE** |
| `docs/` & `wiki/` | 46 | 12,968 | 10,602 | ADRs, runbooks, checklists, wiki mirrors | Medium | Partially stale | **IMPROVE** |
| `models/` (root) | 2 `.onnx` | — | — | Exact duplicate copies of YuNet & SFace ONNX from `backend/models/` | Redundant | Duplicate | **REMOVE** |
| `students/` (untracked) | 43 `.jpeg/.jpg` | — | — | Local student gallery photos & test sweeps (`boys1.jpeg`, `boys2.jpeg`) | Private data | Excluded | **ARCHIVE** (Private) |
| `tmp_hf/` | 1 `.onnx` | — | — | 0.09 MB leftover temp ONNX artifact | Obsolete | Stale | **REMOVE** |

---

## 2. Major Component Inventory & Classification

### 2.1 Backend (`backend/app/`)
| Component Path | Code LOC | Purpose & Actual Usage | Dependencies | Production Relevance | Recommendation |
| :--- | :---: | :--- | :--- | :--- | :--- |
| `main.py` | 219 | App factory, lifespan DB check, CORS, security headers, rate limit, payload check | FastAPI, SQLAlchemy | Critical | **IMPROVE** (Fix body read limits, add outbox relay) |
| `core/config.py` | 160 | Pydantic settings, production validators (`SECRET_KEY`, `DATABASE_URL`) | pydantic-settings | Critical | **IMPROVE** (Remove hardcoded ngrok/Supabase defaults) |
| `core/security.py` | 119 | PBKDF2 password hashing, PyJWT HS256, Firebase ID token verification | PyJWT, firebase-admin | Critical | **IMPROVE** (Add Firebase revocation check) |
| `core/rate_limiter.py` | 82 | In-memory IP sliding-window limiter | stdlib | Medium | **IMPROVE** (Trust `X-Forwarded-For` from Caddy) |
| `core/database.py` | 43 | Sync SQLAlchemy engine + `SessionLocal` dependency | SQLAlchemy, psycopg2 | Critical | **REFACTOR** (Prevent long-lived SSE pool exhaustion) |
| `api/dependencies.py` | 127 | Auth guards, 5-tier RBAC, dept isolation, faculty lookup | FastAPI, SQLAlchemy | Critical | **KEEP** (Clean server-side enforcement) |
| `api/v1/auth.py` | 90 | Login, Firebase token exchange, `/me`, `/refresh`, `/logout`, status | AuthService | Critical | **KEEP** |
| `api/v1/sessions.py` | 141 | Session creation, frozen roster retrieval, unit confirmation | SessionService, RosterService | Critical | **KEEP** |
| `api/v1/capture.py` | 53 | Frame upload (`POST /sessions/{id}/batches/{id}/frames`) | IngressService | Critical | **IMPROVE** (Streamed upload size cap, offload sync I/O) |
| `api/v1/attendance.py` | 342 | Commit, receipt retrieval/verification, corrections, CSV/XLSX export | CommitService, AnalyticsService | Critical | **KEEP** |
| `api/v1/enrollment.py` | 276 | Public enrollment submission, admin review, dashboard stats | EnrollmentService | Critical | **KEEP** |
| `api/v1/academic.py` | 530 | Departments, cohorts, offerings, CSV student import, student CRUD | AcademicService | Critical | **IMPROVE** (Remove hardcoded email checks) |
| `api/v1/events.py` | 100 | Authenticated SSE real-time stream | EventBroadcaster | Medium | **REFACTOR** (Detach DB session before streaming) |
| `api/v1/health.py` | 133 | Liveness, readiness (503 on error), Prometheus `/metrics` | SQLAlchemy, Adapters | Critical | **IMPROVE** (Real worker heartbeat & registry checks) |
| `api/v1/demo.py` | 138 | Demo visualizer & model switcher endpoints (gated out in prod) | DemoService | Dev-only | **DEVELOPMENT_ONLY** |
| `services/commit_service.py` | 454 | ACID commit, idempotency, HMAC receipts, audit trail | SQLAlchemy | Critical | **KEEP** |
| `services/academic_service.py` | 822 | Campus hierarchy CRUD, CSV import, student edits | SQLAlchemy | High | **REFACTOR** (Split god-service, remove email backdoor) |
| `services/enrollment_service.py` | 758 | Enrollment pipeline, SFace embedding extraction, approvals | SQLAlchemy, Adapters | Critical | **REFACTOR** (Split god-service, offload async uploads) |
| `services/demo_service.py` | 696 | Demo gallery analysis & multi-model testing | OpenCV, ORT | Dev-only | **DEVELOPMENT_ONLY** |
| `services/storage_service.py` | 193 | Cloudinary authenticated storage + local disk fallback | cloudinary, urllib | Critical | **IMPROVE** (Fix missing `datetime` import on line 121; reject local fallback in prod) |
| `services/event_broadcaster.py` | 198 | In-memory queues + `outbox_events` persistence | SQLAlchemy, asyncio | High | **IMPROVE** (Wire `dispatch_pending_outbox_events` loop) |
| `worker/worker.py` | 244 | Polling daemon, detection, quality, alignment, matching, PAD, frame batch completion | Adapters, QueueService | Critical | **IMPROVE** (Add worker heartbeat table updates) |
| `worker/adapters/*.py` | 802 | `DetectorAdapter` (YuNet), `RecognizerAdapter` (SFace/ORT), `ArcFaceAdapter` (SCRFD), `PadAdapter` | cv2, onnxruntime, numpy | Critical | **IMPROVE** (Wire real MiniFASNet PAD instead of Laplacian heuristic) |
| `app/migrations/*.py` | 284 | 4 standalone migration/linter/purge scripts never imported by app or Alembic | psycopg2 / sqlalchemy | None | **REMOVE** (Move needed SQL to Alembic or `scripts/`) |
| `seeds/kucet_seed.py` | 498 | Idempotent KUCET institutional seeder | SQLAlchemy | Dev/Init | **DEVELOPMENT_ONLY** |

### 2.2 Mobile Client (`apps/teacher_mobile/lib/`)
| Component Path | Lines | Purpose | Importance | Recommendation |
| :--- | :---: | :--- | :--- | :--- |
| `core/network/api_service.dart` | 718 | HTTP client, JWT auth, multipart frame upload, release HTTPS guard | Critical | **IMPROVE** (Remove `ngrok-skip-browser-warning` in release, reduce `dart:io`/fallback noise) |
| `core/network/offline_sync_journal.dart` | — | AES-GCM/encrypted persistent journal for offline commit mutations | Critical | **KEEP** (Verified by unit tests) |
| `core/database/local_database_service.dart` | 374 | SQLite local roster + embeddings DB (v3, 49 Supabase-matched students) | High | **IMPROVE** (Pass encryption key to `sqflite_sqlcipher` `openDatabase`) |
| `core/ai/on_device_vision_service.dart` | ~680 | ML Kit detection + 5-pt alignment + real `onnxruntime` inference | High | **KEEP** (Verify on physical device with real classroom sweeps) |
| `core/ai/model_pack_manager.dart` | 101 | Manages model list (`option_1`, `option_3`, `finetuned_v2`); simulated download loop | Medium | **REFACTOR** (Remove fake delay downloader; load real assets or signed HTTP downloads) |
| `logic/session_provider.dart` | 476 | Riverpod workflow state machine (roster freeze, frame capture, upload, commit) | Critical | **IMPROVE** (Fail closed if `createSession` fails on backend instead of keeping `SES-...` ID) |
| `data/models/domain_contracts.dart` | — | Dart DTOs & enums | Critical | **CONSOLIDATE** (Re-sync with `packages/contracts/lib/domain_contracts.dart`) |
| `data/kucet_faculty_directory.dart` | ~260 | Static list of faculty personal Gmail emails | Privacy risk | **REMOVE** (Fetch assigned faculty directory dynamically post-login) |
| `presentation/screens/login_screen.dart` | ~580 | Auth screen with hardcoded demo quick-fill button (`soujanyavedh@gmail.com`) | Critical | **IMPROVE** (Gate demo quick-fill strictly to `!kReleaseMode`) |
| `presentation/screens/demo_visualizer_screen.dart` | 1,958 | Monolithic visualizer screen | Dev/Demo | **REFACTOR** (Split widget tree; disable in production flavor) |
| `presentation/screens/developer_student_manager_screen.dart` | 910 | Student directory & profile editor | Admin tool | **REFACTOR** (Split modal sheet, support cloud pagination) |

### 2.3 Web Admin Console (`apps/admin_console/`)
| Component Path | Lines | Purpose | Importance | Recommendation |
| :--- | :---: | :--- | :--- | :--- |
| `lib/api.ts` | 1,309 | API client wrapping FastAPI + dev fallback calls | Critical | **REFACTOR** (Split into domain modules, strip ngrok headers in prod) |
| `lib/supabaseFallback.ts` | 307 | Direct PostgREST fallback when FastAPI offline in dev | Dev-only | **REMOVE** (Or strip completely from production Next.js server bundle) |
| `app/api/fallback/route.ts` | 23 | Unauthenticated Next.js proxy to `supabaseFallback.ts` | Critical flaw | **REMOVE** |
| `app/login/page.tsx` | 209 | Admin login with hardcoded root creds & one-click bypass button | Critical flaw | **REWRITE** (Remove hardcoded credentials & one-click button immediately) |
| `app/students/page.tsx` | 949 | Student directory with auto-root-login & `|| true` auth check | Critical flaw | **REWRITE** (Remove auto-login, fix `isDeveloper` check, split god-component) |
| `app/pilot/page.tsx` | 524 | Pilot dashboard with hardcoded `"READY FOR SIGN-OFF"` badge | Misleading | **IMPROVE** (Derive gate status strictly from live API readiness/metrics) |
| `app/demo/page.tsx` | 1,067 | Web biometric visualizer (calls `/demo/*`) | Dev-only | **DEVELOPMENT_ONLY** |
| `app/enroll/page.tsx` | 928 | Public student enrollment registration form | High | **REFACTOR** (Split components, add CAPTCHA/rate-limit feedback) |
| `app/student/page.tsx` | 575 | Student self-service attendance & appeals portal | High | **KEEP** |

### 2.4 Infrastructure, Contracts, Research, & Docs
- **Infrastructure (`docker-compose.yml`, `docker-compose.prod.yml`, `infra/Caddyfile`, `backend/Dockerfile`, `backend/Dockerfile.worker`, `apps/admin_console/Dockerfile`)**: Active configuration, **VERIFY_REQUIRED** (no evidence of live VPS rollout yet; `./backend/models` host mount risk).
- **CI/CD (`.github/workflows/ci.yml`, `deploy.yml`, `security.yml`)**: Strong multi-job test structure, **IMPROVE** (block release APK fallback self-signed keystore completely for `main` deployments; fail on high `pip-audit`/`npm audit`).
- **Research (`research/k2_ufin/`, `kaggle/train_models.py`, `scripts/benchmark_baseline_scoreboard.py`)**: R&D sandbox for K²-UFIN, **DEVELOPMENT_ONLY**.
