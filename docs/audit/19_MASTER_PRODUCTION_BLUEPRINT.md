# 19 — Master Production Blueprint (Consolidated K² FRS V8 + Engineering Audit)

> **V8 Baseline Blueprint:** Implementation progressed from this V8 blueprint through V9 and PR #51 on `main` (`89d1476`; 41 ORM tables, 30 Alembic migrations, `HttpOnly` cookie BFF, SQLCipher v10 + Dual Fusion AI).

This blueprint consolidates the existing V8 Production Upgrade Blueprint with empirical repository audit findings into a single authoritative execution specification for Kakatiya University College of Engineering & Technology (KUCET).

---

## 1. Architectural Mandate

1. **Zero-Laptop Institutional Operation**: Physical Android devices (`teacher_mobile`) and faculty/admin browsers (`admin_console`) must communicate exclusively over HTTPS TLS 1.3 (`frs.kucet.ac.in` / `api.frs.kucet.ac.in`) to a permanently running container stack, without developer laptops, ADB tunnels, `ngrok`, or localhost fallbacks.
2. **Strict Truthfulness & Fail-Closed Design**:
   - No client-side root bypasses, hardcoded passwords, or mock readiness statuses.
   - No silent absent defaults when biometric recognition is blurred, occluded, spoof-uncertain, or below margin.
   - Authoritative PostgreSQL ledger (`CommitService`, `RosterSnapshot`, `CommitReceipt`) remains the sole source of attendance truth.
3. **Immediate Runtime Choice (Option A -> Optional Option C)**:
   - **Ship Production on Option A (Hardened Python Modular Monolith)**: Fix all P0 security/threading/outbox/readiness bugs inside existing FastAPI + VisionWorker, deploy permanently on Linux VPS behind Caddy 2 TLS, and conduct the physical campus pilot.
   - **Optional Future Scale Path (Option C)**: Once contracts stabilize post-pilot, optionally port control-plane API (`9,082 LOC`) and ONNX worker (`1,121 LOC`) to Rust (`axum` + `sqlx` + `ort`) while retaining Python exclusively for PyTorch K²-UFIN training.

---

## 2. Hardening Requirements Before Campus Rollout

1. **Authentication & Authorization**:
   - Delete `/login` one-click root credentials, `/students` auto-login & `|| true` bypass, `/api/fallback`, `supabaseFallback.ts`, and personal-email authorization hardcodes in `academic_service.py`.
   - Store Web Admin JWT in `HttpOnly; Secure; SameSite=Lax` cookies via server auth route; enforce Firebase `check_revoked=True`.
2. **Mobile Security & Resilience**:
   - Pass Keystore-backed key (`flutter_secure_storage`) into `sqflite_sqlcipher` `openDatabase(password: ...)` (`local_database_service.dart`).
   - Run on-device `onnxruntime` recognition inside background Dart `Isolate`.
   - Keep `EncryptedFileJournalStorage` offline commit queue intact; block unregistered client `SES-...` uploads unless queued cleanly offline.
3. **Control Plane & Worker Reliability**:
   - Release DB connection in `/api/v1/events/stream` before streaming; wire `dispatch_pending_outbox_events` relay loop in `main.py`.
   - Replace hardcoded Prometheus/readiness worker & registry status with `worker_heartbeats` table check (`<30s` freshness) and startup-cached model digest check.
   - Cap `Image.MAX_IMAGE_PIXELS = 40_000_000` and bound streaming upload reads; trust Caddy `X-Forwarded-For` in `rate_limiter.py`.
4. **Deployment & CI/CD Integrity**:
   - Bake verified ONNX weights into backend/worker Docker images (remove `./backend/models` host-mount override).
   - Route `/` and `/api/*` via Caddy same-origin with `NEXT_PUBLIC_API_URL=/api/v1`.
   - Enforce permanent release upload keystore in GitHub Secrets; run CI integration tests against PostgreSQL 16 service container.
   - Configure daily automated `pg_dump` backups + daily 7-day raw capture retention purge task.

---

## 3. Biometric Model & K²-UFIN Governance Policy

1. **Active Production Baseline**: Retain **YuNet + SFace (Apache-2.0, OpenCV Zoo)** as primary server recognizer and verify **MiniFASNet (`kucet_frs_minifasnet_finetuned.onnx`)** alongside faculty-in-the-loop supervision for PAD. Audit/replace InsightFace weights (`w600k`) before any commercial distribution.
2. **K²-UFIN Development Track (Plan C)**:
   - Execute purely in `research/k2_ufin/` (`4.62M`-param GDC Stage B + ArcFace margin warmup).
   - Collect a strictly disjoint, consented physical KUCET multi-row benchmark ($\ge 1,500$ genuine pairs, $\ge 50,000$ impostor pairs).
   - **Hard Promotion Gate**: K²-UFIN replaces SFace **only if** its 95% CI lower bound beats SFace's physical scoreboard `TAR@FAR=1e-3` and sweep latency budget ($\le 2,500\text{ ms}$).

---

## 4. Release Sign-Off Gate

Production sign-off requires executing the complete **18-Step Physical Zero-Laptop Verification** (`16_PRODUCTION_ACCEPTANCE_CHECKLIST.md`) on signed Android hardware over mobile data against the live institutional HTTPS domain, followed by signed database persistence confirmation after service restarts.
