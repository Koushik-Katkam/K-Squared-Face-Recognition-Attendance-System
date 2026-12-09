# K2 FRS — Master Engineering Transformation Tracker

> **Status Note (`main` @ `89d1476`):** Phases A–N below record the V8 transformation (`073fcd5`); V9 and PR #51 further landed on `main` (`89d1476`) — adding Alembic head `k2v9_report_audit` (30 migrations, 41 ORM tables), Dual Fusion AI + SQLCipher v10 (`69` Flutter tests), `3` Admin Console tests on `next@^16.5.0`, `97` `scripts/tests/`, `276 passed / 41 skipped` local non-Playwright backend tests, `82`-package `requirements.lock` (`fastapi==0.162.5`), SonarCloud/Snyk/Socket/CodeRabbit PR checks, and untracking `research/kaggle_model_lab/`.

- **Transformation Base**: `fix/local-production-remediation` (`073fcd500e86718bce19c79a41a764fa3ff1bea5`) -> Landed & evolved on `main` (`89d1476`)

| Phase | Title | Status | Authoritative Deliverable |
| :---: | :--- | :---: | :--- |
| **A** | Repo State & Toolchain Discovery | `DONE` | [TOOLCHAIN_INTEGRATION_REPORT.md](./TOOLCHAIN_INTEGRATION_REPORT.md) |
| **B** | Traceability & Privacy Exclusions | `DONE` | [QUALITY_GATE_TRACEABILITY.md](./QUALITY_GATE_TRACEABILITY.md) |
| **C** | Scoped Cloudflare Security Audit (`run-1`) | `PARTIALLY_VERIFIED` | [SECURITY_VERIFICATION_REPORT.md](./SECURITY_VERIFICATION_REPORT.md) (Validators Blocked on Windows Host) |
| **D** | Security Remediation + CodeRabbit + Socket | `DONE` | [SECURITY_VERIFICATION_REPORT.md](./SECURITY_VERIFICATION_REPORT.md) |
| **E** | PG16 `FORCE RLS`, Readiness & Skips | `DONE` | [`test_postgresql_rls_isolation.py`](../../backend/tests/test_postgresql_rls_isolation.py) |
| **F** | Seven Local Quality Gates & CI Workflows | `DONE` | [`run_quality_gates.ps1`](../../scripts/run_quality_gates.ps1) |
| **G** | Sentry PII Scrubbing & Langfuse Assessment | `DONE` | [`sentry_setup.py`](../../backend/app/core/sentry_setup.py), [`telemetry.py`](../../backend/app/core/telemetry.py) |
| **H** | APK & Docker Size Optimization | `DONE` | [PERFORMANCE_BENCHMARK_REPORT.md](./PERFORMANCE_BENCHMARK_REPORT.md) |
| **I–K** | CV Latency, Rust Decision & K2-UFIN | `DONE` | [RUST_ARCHITECTURE_DECISION.md](./RUST_ARCHITECTURE_DECISION.md), [MODEL_RESEARCH_AND_EVALUATION.md](./MODEL_RESEARCH_AND_EVALUATION.md) |
| **L–N** | Release Acceptance & Remaining Blockers | `DONE` | [LOCAL_RELEASE_ACCEPTANCE.md](./LOCAL_RELEASE_ACCEPTANCE.md), [REMAINING_BLOCKERS.md](./REMAINING_BLOCKERS.md) |

---

## Post-Audit Remediation Register (NEW-01 through NEW-21)

| ID | Priority | Finding & Remediation Scope | Status | Verification & Source Evidence |
| :---: | :---: | :--- | :---: | :--- |
| **NEW-01** | P0 | Dockerfiles missing ONNX model packaging | `RESOLVED` | `COPY models ./models` in `backend/Dockerfile` & `Dockerfile.worker`. |
| **NEW-02** | P0 | Production Compose default PostgreSQL superuser | `RESOLVED` | Non-superuser roles `k2_app` & `k2_worker` created via `init-roles.sh` with `NOSUPERUSER NOBYPASSRLS`. |
| **NEW-03** | P0 | Incomplete RLS write-isolation policies | `RESOLVED` | `d4e5f6a7b8c9` RLS `WITH CHECK` enforces department ownership; `test_postgresql_rls_isolation.py` verifies. |
| **NEW-04** | P0 | Temporary CI Android signing fallback & verification | `RESOLVED` | Tagged releases strictly require institutional keystore; `apksigner verify --verbose --print-certs` implemented in `deploy.yml`. |
| **NEW-05** | P0 | Deployment workflow silent no-op disclosure | `RESOLVED` | `deploy.yml` writes explicit `### ⚠️ Deployment Rollout: SKIPPED` step summary when deployment secrets are unconfigured. |
| **NEW-06** | P1 | Offline journal restart persistence | `RESOLVED` | Persistent key resolution across app restarts implemented in `offline_sync_journal.dart`. |
| **NEW-07** | P1 | Python security audit soft-fail removal | `RESOLVED` | `security.yml` audits `backend/requirements.lock` with zero-tolerance hard-fail. |
| **NEW-08** | P1 | Seven-gate quality runner completeness | `RESOLVED` | `scripts/run_quality_gates.ps1` implements all 7 canonical gates with structured status matrix. |
| **NEW-09** | P1 | Sentry PII sanitization breadth | `RESOLVED` | Deep recursive scrubbing across exceptions, breadcrumbs, stack variables, and logs in `sentry_setup.py`. |
| **NEW-10** | P2 | Generated Rust executable committed | `RESOLVED` | `target/` and `*.exe` added to `.gitignore`; compiled binary purged from Git tracking. |
| **NEW-11** | P1 | Cloudflare security audit completion status | `RESOLVED` | Accurately recorded as `PARTIALLY_VERIFIED` (recon/AST hunting complete; Linux validators required). |
| **NEW-12** | P1 | Publicly committed device screenshots | `RESOLVED` | Untracked device screenshot PNGs purged from version control. |
| **NEW-13** | P2 | Unpinned GitHub Actions | `RESOLVED` | All actions across `ci.yml`, `deploy.yml`, and `security.yml` pinned to immutable commit SHAs. |
| **NEW-14** | P0 | Student biometric data in public repo | `RESOLVED` | Purged raw biometric files (`option1`, `option3`); replaced mobile packs and embeddings with 100% synthetic, non-biometric demonstration data and placeholder images. |
| **NEW-15** | P0 | Hardcoded database runtime passwords | `RESOLVED` | Insecure fallbacks removed from `docker-compose.prod.yml`; passwords dynamically injected via `init-roles.sh` and mandatory environment variables. |
| **NEW-16** | P0 | Potential RLS authentication bootstrap failure | `RESOLVED` | Added `k2_app_users_select` policy in `e5f6a7b8c9d0`; bootstrap RLS context applied in `get_current_user` before user lookup. |
| **NEW-17** | P0 | Worker RLS context and transaction lifecycle | `RESOLVED` | SQLAlchemy `after_begin` listener re-applies RLS context across `session.commit()`; `VisionWorker` loop initializes worker context. |
| **NEW-18** | P0 | Model volume masking baked artifacts | `RESOLVED` | Removed `./backend/models:/app/models:ro` from `docker-compose.prod.yml` to rely on authoritative baked container artifacts. |
| **NEW-19** | P1 | Offline encryption key storage isolation | `RESOLVED` | `offline_sync_journal.dart` upgraded with `JournalKeyProvider` interface and Keystore integration (`SecureStorageJournalKeyProvider`), removing plaintext companion files. |
| **NEW-20** | P1 | Quality gates overstate completed verification | `RESOLVED` | `run_quality_gates.ps1` refactored to report distinct `PASS`, `SKIPPED`, and `BLOCKED` states, explicitly disclosing that physical classroom sweeps remain blocked until field execution. |
| **NEW-21** | P1 | Android lintVital subproject configuration | `RESOLVED` | Documented upstream Flutter plugin compatibility rationale; strict linting maintained via `flutter analyze`. |
| **NEW-22** | P0 | Truthful Durable Biometric Deletion Lifecycle | `RESOLVED` | Implemented `BiometricDeletionRecord` entity, storage return validation, storage path containment, zeroing of vector coordinates on consent withdrawal, and bounded retry engine (`governance_service.py`, `academic_service.py`). |
| **NEW-23** | P0 | Mobile Secure Storage & Keystore Fail-Closed Lifecycle | `RESOLVED` | Removed ephemeral key fallbacks in `offline_sync_journal.dart` and `local_database_service.dart`. Throws `SecureStorageUnavailableException` / `BiometricKeyPersistenceException` and refuses to overwrite encrypted journals on disk if hardware secure storage is unavailable. |
| **NEW-24** | P0 | Class-Pack Distribution Authorization & Security | `RESOLVED` | Added explicit deny-by-default role checks, department isolation, offering access checks, `Cache-Control: no-store` headers, 24h lease, and HMAC-SHA256 integrity signature in `/api/v1/academic/offerings/{id}/class-pack`. |
| **NEW-25** | P1 | Mobile Class-Pack Dynamic API Ingestion | `RESOLVED` | Removed production mock defaults in `class_pack.dart`. Connected `ClassPackManager` and `ClassPackScreen` to `FrsApiService.getAssignedOfferings()` and `getClassPack()`; added full loading/error/empty/downloading UI states and SQLCipher sync. |
| **NEW-26** | P1 | Backend Test Suite & Asyncio Loop Isolation | `RESOLVED` | Fixed asyncio event loop leakage between pytest runs, registered `biometric_deletion_records` in metadata tests. 201 backend unit tests passed + 16 Playwright passed; audited all 29 environment skips with zero unexpected failures. |
| **NEW-27** | P1 | PostgreSQL 16 & Alembic Parity Hardening | `RESOLVED` | Fixed `d4e5f6a7b8c9` Alembic migration with `information_schema.tables` check for table existence before creating RLS policies. Migrated clean schema up to `e5f6a7b8c9d0` on local PostgreSQL 16.16. |

