# K2 FRS — Toolchain Integration Report

- **Updated For**: `main` (`89d1476`) (originally documented on `feat/v8-production-upgrade` @ `8249a44`)

## 1. Integrated Security & Quality Tools

| Tool | Installed Version / Auth Status | Integration Scope & Usage | Privacy / Exclusions |
| :--- | :--- | :--- | :--- |
| **Cloudflare Security Audit Skill** | Local skill at `C:\Users\shiva\.gemini\config\skills\security-audit` | Executed `run-1` (`standard` profile) with 4 Recon (`1a`..`1d`), 3 Hunters, and 3 fresh Phase 3 Verifiers. Artifacts isolated at `C:\Users\shiva\security-audit-skill\k-squared\run-1\`. | Excluded `students/`, `ICFD_Samples/`, `backend/models/*.onnx`. Note: `.cjs` validators require POSIX `O_NOFOLLOW`/`O_NONBLOCK` (unavailable on native Windows Node). |
| **CodeRabbit CLI & GitHub App** | CLI `0.9.7` + PR #51 GitHub App | Audited pre-commit changes and PR #51 threads (all valid PR #51 findings resolved in `af3356b` before squash merge). | Protected via [`.coderabbit.yaml`](file:///d:/k%5E2/.coderabbit.yaml) excluding datasets, ONNX weights, `.env*`, `.db`, `.jks`. |
| **Socket Security** | CLI `1.18.0`, MCP + GitHub PR Checks | Verified dependencies (`next@^16.5.0`, `react@^19.3.1`, `fastapi==0.162.5`/`0.165.1`, `pyjwt==2.15.1` in `82`-package `backend/requirements.lock`) and passed Socket Project Report & PR Alerts on PR #51. | Manifest/package metadata only; zero source or PII sent. |
| **SonarCloud & Snyk** | PR #51 Automated Integrations | Added [`sonar-project.properties`](file:///d:/k%5E2/sonar-project.properties); removed `research/kaggle_model_lab/` from GitHub tracking; passed `SonarCloud Code Analysis` and `security/snyk (koushik-katkam)` on PR #51. | Source/dependency static analysis within repository boundary only. |
| **Sentry CLI & SDK** | CLI `0.51.0` (`kakatiya-university-0g`); SDK hook in [`sentry_setup.py`](file:///d:/k%5E2/backend/app/core/sentry_setup.py) | Wired `init_sentry()` into [`main.py`](file:///d:/k%5E2/backend/app/main.py) with `send_default_pii=False`, `traces_sample_rate=0.0`, and `scrub_sentry_event` `before_send` hook; disabled unless `SENTRY_DSN` is set. | Protected via [`.sentryignore`](file:///d:/k%5E2/.sentryignore) and `scrub_sentry_event` unit tests in [`test_sentry_pii_scrubbing.py`](file:///d:/k%5E2/backend/tests/test_sentry_pii_scrubbing.py). |
| **Langfuse v5** | `5.2.0` in [`telemetry.py`](file:///d:/k%5E2/backend/app/core/telemetry.py) | Evaluated against K2 FRS architecture: K2 FRS uses deterministic ONNX CV pipelines with **zero LLM agents**. Kept strictly optional for dev/eval observability and disabled in tests (`ENVIRONMENT == "test"`) and when keys are unset. | Only aggregate counts, dimensions, latency, and mean similarity are logged (no images, embeddings, or student PII). |

## 2. Unavailable Optional Tools (Honest Disposition)

- `semgrep`, `gitleaks`, `trivy`, `k6`, `cargo-audit`, `pyright`: Not installed on local Windows host. Compensated via Cloudflare Security Audit Skill, CodeRabbit CLI, Socket MCP, `pip-audit`, `npm audit`, `ruff`, and `mypy`.
