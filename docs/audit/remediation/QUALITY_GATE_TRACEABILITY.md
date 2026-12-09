# K2 FRS — Quality Gate Traceability Matrix

- **Branch**: `main` (`89d1476`) (evolved from `feat/v8-production-upgrade` @ `8249a44`)
- **Scope**: Consolidates K2 FRS checklist sources into canonical executable quality gates, K2 FRS biometric/attendance invariants, and honest disposition labels.

---

## 1. Authoritative Checklist Inventory

| Source File | Scope | Controls / Items | Role in Traceability |
| :--- | :--- | ---: | :--- |
| [FRS-checklist-coverage.md](file:///d:/k%5E2/docs/engineering/FRS-checklist-coverage.md) | Consolidated SPM (1204) + WEB (919) + CI (874) | 2,997 | Exhaustive engineering control net |
| [MASTER_ENGINEERING_CHECKLIST.md](file:///d:/k%5E2/docs/MASTER_ENGINEERING_CHECKLIST.md) | KUCET K2 FRS Master Checklist | 39 | Core K2 FRS domain & operations controls |
| [16_PRODUCTION_ACCEPTANCE_CHECKLIST.md](file:///d:/k%5E2/docs/audit/16_PRODUCTION_ACCEPTANCE_CHECKLIST.md) | Production Release & Zero-Laptop Acceptance | 33 | Pre-release security, runtime, and 18-step RMX5003 sign-off |
| [github_actions_ci_tests_exhaustive_checklist_expanded.md](file:///d:/k%5E2/docs/references/checklists/github_actions_ci_tests_exhaustive_checklist_expanded.md) | Exhaustive CI & Test Matrix | 874 | Automated CI/CD test, lint, security, and release gates |

---

## 2. Canonical Quality Gates (Gates 1–7)

| Gate | Domain | Canonical Local Command / Check | Mapped Checklist Domains | Current Status |
| :--- | :--- | :--- | :--- | :--- |
| **Gate 1** | Static Analysis, Types & Contract Parity | `ruff check`, `mypy app`, `npm run typecheck`, `flutter analyze`, `python scripts/sync_contracts.py --check` | SPM-L4 (Languages/Quality), ARCH-06, CI-Static | **DONE / Verified** (`SHA-256=f65d0e469484`) |
| **Gate 2** | Backend Unit, Security, PG16 RLS & Concurrency | `pytest` (unit + PG16 integration, concurrency, RLS, readiness) | K2 Invariants, SEC-01..14, ARC-01..02, DB-01, PG-CONCURRENCY | **DONE / Verified** (local + `ci.yml` PG16 jobs) |
| **Gate 3** | Web Build & Real-Auth E2E | `npm test && npm run typecheck && npm run build`, Playwright E2E | NEXTJS-ADVISORY, SEC-01..03, FB-01..04, FB-10 | **DONE / Verified** (`3/3` web tests, `16` Playwright CI tests) |
| **Gate 4** | Mobile Tests, SQLCipher & Signed Release APK | `flutter test` (`69` tests), `flutter build apk --release` (with keystore + `CLASS_PACK_PUBLIC_KEY_B64`), `apksigner` | SEC-05, FB-08..09, FB-21, Mobile Checklist | **DONE / Verified** (hardware acceptance pending `RMX5003`) |
| **Gate 5** | Dependency, Supply-Chain & Secret Hygiene | `pip-audit -r backend/requirements.lock`, `npm audit`, SonarCloud, Snyk, Socket, CodeRabbit | DEP-LOCK, Supply-Chain Security, CI-Security | **DONE / Verified** (PR #51 checks green) |
| **Gate 6** | Container Build, Health & Readiness | `docker compose -f docker-compose.prod.yml` build + health/readiness (`503 DEGRADED` vs `200 READY`) | Infrastructure & Runtime Gates, PERF-06 | **DONE / Verified locally** (live VPS rollout pending) |
| **Gate 7** | End-to-End Biometric Pipeline & Physical Acceptance | Vision pipeline benchmark, physical RMX5003 18-step verification | PILOT-ACCURACY, Physical Acceptance 1–18 | Partial / Hardware-Gated (`RMX5003` & `heldout_kucet` pending) |

---

## 3. Non-Negotiable K2 FRS Biometric & Attendance Invariants

| Invariant ID | Rule | Enforcement Layer | Verification Test Target |
| :--- | :--- | :--- | :--- |
| **INV-01** | Per-conducted-unit denominator ($1 \le \lvert U_c \rvert \le 4$) | `backend/app/services/attendance_service.py` | `test_arithmetic.py` |
| **INV-02** | Immutable roster snapshot freeze on session creation | `backend/app/services/session_service.py` | `test_roster_snapshot.py` |
| **INV-03** | Non-binding AI proposals (`MATCHED`, `REVIEW`, `UNKNOWN`, `INSUFFICIENT_EVIDENCE` — never auto `ABSENT`) | `backend/app/worker/worker.py`, `proposal_service.py` | `test_state_machine.py`, worker tests |
| **INV-04** | Atomic PostgreSQL ACID commit + HMAC-SHA256 `CommitReceipt` idempotency | `backend/app/services/commit_service.py` | `test_commit_acid.py`, PG16 E2E |
| **INV-05** | DPDP consent gate & biometric redaction (no raw photos/embeddings in logs, telemetry, or external SaaS) | `telemetry.py`, `sentry_setup.py`, `.coderabbit.yaml`, `.sentryignore`, RBAC | Security audit + PII scrubbing tests |
| **INV-06** | Strict RBAC & PostgreSQL RLS (`SUB_ADMIN` / `FACULTY` department & owner isolation) | `dependencies.py`, `event_broadcaster.py`, Alembic `c3d4e5f6a7b8`..`k2v9_report_audit` | PG16 RLS non-superuser role tests |
