# 00 — Executive Summary: K² FRS Comprehensive Engineering Audit

> **Historical Point-in-Time Snapshot (`8249a44`, 2026-11-28):** This report captures the pre-remediation V8 audit baseline. All code-level P0/P1 findings from this audit (`SEC-01`..`SEC-06`, `ARC-01`..`ARC-02`, `DOC-01`, `NEXTJS-ADVISORY`, `PG-CONCURRENCY`) have since been resolved and landed on `main` (`89d1476`). See [`V9_FULL_SPRINT_EVIDENCE.md`](remediation/V9_FULL_SPRINT_EVIDENCE.md) and [`16_PRODUCTION_ACCEPTANCE_CHECKLIST.md`](16_PRODUCTION_ACCEPTANCE_CHECKLIST.md) for current release status.

- **Project**: K² Face Recognition Attendance System (K² FRS)
- **Target Institution**: Kakatiya University College of Engineering and Technology (KUCET)
- **Audited Branch**: `feat/v8-production-upgrade`
- **Audited Commit SHA**: `8249a44d86e1994e6dd2ab930033cce66cbadf82`
- **Audit Date**: 2026-11-28
- **Audit Mode**: Strict Read-Only Forensic Audit (No application source modified during audit)

---

## 1. Overall Project Assessment

K² FRS is an ambitious institutional classroom-photo attendance system combining a Python/FastAPI control plane, an asynchronous computer vision worker (YuNet, SCRFD, SFace, MobileFaceNet), a Next.js administrative web console, a Flutter Android teacher client with on-device ONNX Runtime inference, PostgreSQL (Supabase), Firebase Auth, and Cloudinary object storage.

**Current Production Verdict: NOT YET PRODUCTION-READY (Critical Security & Deployment Blockers Active).**

While the core **attendance state machine, idempotent commit ledger, frozen roster snapshots, and zero-denominator attendance arithmetic** (`CommitService`, `RosterService`, `AnalyticsService`) are thoughtfully engineered and backed by strong automated unit tests, several **P0 security vulnerabilities, client-side fallbacks, missing runtime relays, and unverified cloud deployment prerequisites** prevent immediate unattended production rollout from physical phones without a developer laptop.

---

## 2. Measured Repository Baseline

| Metric | Measured Value |
| :--- | :--- |
| Total files (excl. `.git`, `node_modules`, `build`, `.dart_tool`, `.next`, `.venv`) | **591** (350 text/source/config files, 241 binary/project files) |
| Backend production code (`backend/app/`) | **11,681 LOC** across 73 files (**10,899 LOC** active runtime excluding seeds & dead `app/migrations/`) |
| Mobile production code (`apps/teacher_mobile/lib/`) | **11,735 LOC** across 29 Dart files |
| Admin console web (`apps/admin_console/`) | **10,018 LOC** across 41 TS/TSX/JS files |
| Shared contracts (`packages/contracts/`) | **5,007 LOC** across 5 files (incl. 4,673-line `openapi.json`) |
| Test suites (`backend/tests/` + `apps/teacher_mobile/test/`) | **8,072 LOC** (7,240 Python + 832 Dart) |
| Research & Kaggle ML (`research/` + `kaggle/`) | **1,646 LOC** across 11 Python files |

---

## 3. Verified Strengths

1. **Proposal-First Ledger Invariants (`CommitService` & `RosterSnapshot`)**: Facial recognition produces candidate evidence only (`EvidenceState`), never direct absent marks. Attendance is committed transactionally against an immutable frozen roster snapshot (`RosterSnapshotItem`) with HMAC-SHA256 receipts (`CommitReceipt`) and replay idempotency keys.
2. **Database-Backed Bounded Job Queue (`QueueService`)**: Uses `SELECT ... FOR UPDATE SKIP LOCKED` with explicit lease timeouts (`JOB_LEASE_TIMEOUT_SECONDS = 60`), heartbeats, and bounded retries (`TERMINAL_FAILURE`).
3. **Production Security Gating Progress (V8 Blueprint)**: CORS wildcard reflection in `production` was removed in `main.py`, `/api/v1/demo` is disabled in `production` (`api_router.py`), cleartext HTTP/loopbacks are blocked in mobile release builds (`api_service.dart`), and Supabase RLS is enforced on `outbox_events` and `ai_agent_evaluation_benchmarks`.
4. **Genuine On-Device Biometric Pipeline (`apps/teacher_mobile`)**: Mobile client bundles `mobilefacenet_w600k.onnx`, `face_recognition_sface_2021dec.onnx`, and `kucet_frs_sface_finetuned.onnx`, executes real `onnxruntime` ARM64 inference with 5-point ArcFace landmark alignment, and encrypts offline commit mutations via `EncryptedFileJournalStorage`.
5. **Empirical Model Baseline Scoreboard (`reports/evidence/baseline_scoreboard.json`)**: Benchmarks YuNet + SFace with bootstrap 95% confidence intervals instead of fabricated accuracy claims.

---

## 4. Critical Production Blockers (P0)

| ID | Summary | Primary Evidence |
| :--- | :--- | :--- |
| **SEC-01** | Hardcoded Tier-1 Root credentials & one-click root login button exposed in client Next.js bundle | `apps/admin_console/app/login/page.tsx:18-24, 102-125`; `apps/admin_console/app/students/page.tsx:84-93` |
| **SEC-02** | Client-side authorization bypass (`|| true`) in student directory management UI | `apps/admin_console/app/students/page.tsx:108` |
| **SEC-03** | Unauthenticated Next.js API route `/api/fallback` without `NODE_ENV` or Bearer guard | `apps/admin_console/app/api/fallback/route.ts:6-23` |
| **SEC-04** | Hardcoded personal email authorization checks in backend service layer | `backend/app/services/academic_service.py:638, 734, 794, 865` |
| **SEC-05** | SQLite local database opened without encryption key despite claiming AES-256 SQLCipher | `apps/teacher_mobile/lib/core/database/local_database_service.dart:34` |
| **DEP-01** | No permanently deployed cloud backend yet; Compose bind-mounts `./backend/models` which fails if host lacks downloaded ONNX files; CI release APK falls back to throwaway keystore if secrets unset | `docker-compose.prod.yml:90, 139`; `.github/workflows/deploy.yml:131-137, 219-222` |
| **ARC-01** | SSE endpoint holds `SessionLocal` DB connection indefinitely across open browser tabs (pool exhaustion) and `dispatch_pending_outbox_events` has zero production callers | `backend/app/api/v1/events.py:67`; `backend/app/services/event_broadcaster.py:51` |
| **SEC-06** | `Image.MAX_IMAGE_PIXELS = None` globally disables decompression bomb guard; `upload_frame` reads unbounded upload streams | `backend/app/services/ingress_service.py:23`; `backend/app/api/v1/capture.py:49` |
| **DOC-01** | Hardcoded `"Gate G7 Status: READY FOR SIGN-OFF"` and mocked readiness/metrics values (`prometheus_metrics` hardcodes worker=1, registry=1) | `apps/admin_console/app/pilot/page.tsx:98`; `backend/app/api/v1/health.py:147-148`; `apps/admin_console/lib/supabaseFallback.ts:288-297` |

---

## 5. Architecture & Rust Migration Verdict

- **Technical Portability of Active Runtime Backend (`backend/app` active runtime = 10,899 LOC)**:
  - **83.3%** (`9,082 LOC`) Control Plane is directly portable to native Rust (`axum`, `tokio`, `sqlx`).
  - **10.3%** (`1,121 LOC`) Worker & ONNX inference adapters can be ported via `ort` + `image`/`ndarray`.
  - **100%** of training & ML research (`research/` 927 LOC, `kaggle/` 719 LOC, `scripts/` benchmarks) must stay in Python (PyTorch / ONNX export).
- **Recommended Target Architecture**:
  - **Immediate (Phase 0-2)**: **Option A (Optimized Python Modular Monolith)** — Harden security, convert DB access to async or properly offloaded FastAPI threadpools, wire outbox relay, fix SSE DB connection holding, fix Nginx/Caddy rate-limiter IP extraction, and deploy permanently on a Linux VPS with Docker Compose + Caddy TLS. Do **not** derail delivery with a multi-month rewrite before fixing P0 blockers and running the physical campus pilot.
  - **Medium-Term Evolution (Phase 3+, optional for throughput)**: **Option C (Rust-First Production Runtime)** (`axum` + `sqlx` + `ort`) only after domain contracts stabilize post-pilot, keeping Python strictly for offline PyTorch `K²-UFIN` training.

---

## 6. Cross-Reference Index

All detailed findings, line-by-line inventories, fallback tables, removal manifests, and the consolidated production blueprint are organized in `docs/audit/01_...` through `19_MASTER_PRODUCTION_BLUEPRINT.md`.
