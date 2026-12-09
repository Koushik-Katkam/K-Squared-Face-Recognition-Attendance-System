# 18 — Engineering Evidence Register

> **Historical Evidence Snapshot (`8249a44`, 2026-11-28):** Baseline pre-remediation measurements. For current test, contract, and security verification on `main` (`89d1476`), see [`V9_FULL_SPRINT_EVIDENCE.md`](remediation/V9_FULL_SPRINT_EVIDENCE.md) and [`README.md`](../../README.md).

All measurements, static scans, commands, and database queries below were executed directly during this session on commit `8249a44d86e1994e6dd2ab930033cce66cbadf82` (`feat/v8-production-upgrade`).

---

## 1. Commands & Measured Outputs

| Check | Exact Command / Script | Observed Result | Notes / Limitations |
| :--- | :--- | :--- | :--- |
| **Git Baseline** | `git branch --show-current; git rev-parse HEAD` | `feat/v8-production-upgrade` / `8249a44d86e1994e6dd2ab930033cce66cbadf82` | `main` untouched at `52ce93b`. |
| **Repo Inventory & LOC** | Python `os.walk` script excluding build/vendor dirs | **591 total files**, **350 code/text files**. `backend/app`: **11,681 code LOC** (73 files); `apps/teacher_mobile/lib`: **11,735 code LOC** (29 files); `apps/admin_console`: **10,018 code LOC** (41 files); `packages/contracts`: **5,007 LOC**. | Automated script measurement. |
| **Git History Secret Scan** | `git log --all --name-only` filtered for `.env`, `.jks`, `.pem`, `.key`, `serviceAccount` | **0 committed secret files** found in git history. | Checked filenames only; hardcoded string creds *were* found inside tracked TSX/Dart/Py source files (`SEC-01`, `SEC-04`, `SEC-12`). |
| **Supabase Live Schema & RLS** | SQLAlchemy query via `settings.DATABASE_URL` | `pg_tables`: `rowsecurity = True` on `users`, `students`, `face_evidences`, `outbox_events`, `ai_agent_evaluation_benchmarks`. `students`: **49 rows** (`CIVIL`: 41, `CSE`: 4, `CSD`: 2, `MECH`: 2). | Connected live after Supabase project restoration. |
| **Backend Test Suite** | `pytest backend -m "not playwright"` | **172 passed, 16 skipped**, 15 deselected (Playwright). | Ran on commit `d84d8cd` (prior to mobile-only commit `8249a44`); SQLite test DB (`backend/` code unchanged between `d84d8cd` and `8249a44`). |
| **Playwright Admin Suite** | `pytest backend/tests/test_playwright_admin_console.py` | **15 passed**. | Verified against Next.js `next start` with mocked `localStorage` dev token. |
| **Flutter Mobile Suite** | `cd apps/teacher_mobile; flutter analyze ...; flutter test` | **0 analyzer issues; 31/31 tests passed**. | Ran directly on `8249a44` source. |
| **Admin Console Typecheck** | `cd apps/admin_console; npm run typecheck` | **0 TypeScript errors**. | Ran on `8249a44`-equivalent web code. |
| **ONNX Model Parity Check** | Python ORT verification on `students/01.jpeg` and `students/boys1.jpeg` | `SFace ORT (rgb_0_255)`: `cos = 1.000000` (`14/15` on `boys1.jpeg`); `MobileFaceNet`: `cos = 0.9260` (`14/15`); `Fine-Tuned SFace`: `cos = 0.9824` (`15/15`). | Real image crops tested locally against precomputed SQLite gallery vectors. |
| **K²-UFIN Smoke Test** | `python research/k2_ufin/smoke_test_k2_ufin.py` | **7/7 checks passed**: `4,618,947` params, unit hypersphere norms `1.0000`, ArcFace warmup loss, ONNX export (`18.3 MB`), ORT dynamic batch inference. | Untrained random weights only; no dataset training run yet. |
| **Baseline Scoreboard** | `python scripts/benchmark_baseline_scoreboard.py` | `TAR@FAR=1e-3`: **86.13%** (95% CI: `[79.47%, 89.87%]`), `EER`: **0.0240**, Detection P50: `31.64 ms`, Embed P50: `1.00 ms`. | Evaluated 375 genuine / 10,800 impostor pairs from **synthetic fallback set** (`heldout_kucet` absent on disk). |

---

## 2. Unverified Areas & Blockers

1. **Live Cloud Deployment**: No remote VPS or Kubernetes host is currently running or reachable; end-to-end Docker Compose production boot (`docker-compose.prod.yml` + `Caddyfile`) has **not** been tested live on Linux.
2. **Multi-User Load & PostgreSQL Concurrency Testing**: No k6/Locust HTTP load tests or PostgreSQL 16 concurrency runs (`SKIP LOCKED` under contention) have been executed.
3. **Physical Classroom Accuracy Benchmark**: Real-world TAR@FAR on consented multi-row KUCET lecture hall sweeps has not been measured yet due to absence of `research/kaggle_model_lab/data/heldout_kucet`.
4. **On-Device Inference Benchmarking on RMX5003**: Updated APK (`337 MB`) was compiled, installed, and launched via `am start` on `RMX5003`, **but** physical device live inference execution time/accuracy on the user's phone camera photo was not remotely captured via logcat after install.
5. **DPDP Legal Compliance**: Engineering privacy controls reviewed; legal sufficiency under India DPDP Act 2023 requires institutional legal/DPO certification.
