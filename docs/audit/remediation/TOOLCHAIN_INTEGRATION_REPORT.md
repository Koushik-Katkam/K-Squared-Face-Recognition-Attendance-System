# K2 FRS — Toolchain Integration Report

- **Branch**: `feat/v8-production-upgrade`
- **Base Commit**: `8249a44d86e1994e6dd2ab930033cce66cbadf82`

## 1. Integrated Security & Quality Tools

| Tool | Installed Version / Auth Status | Integration Scope & Usage | Privacy / Exclusions |
| :--- | :--- | :--- | :--- |
| **Cloudflare Security Audit Skill** | Local skill at `C:\Users\shiva\.gemini\config\skills\security-audit` | Executed `run-1` (`standard` profile) with 4 Recon (`1a`..`1d`), 3 Hunters, and 3 fresh Phase 3 Verifiers. Artifacts isolated at `C:\Users\shiva\security-audit-skill\k-squared\run-1\`. | Excluded `students/`, `ICFD_Samples/`, `backend/models/*.onnx`. Note: `.cjs` validators require POSIX `O_NOFOLLOW`/`O_NONBLOCK` (unavailable on native Windows Node). |
| **CodeRabbit CLI** | `0.9.7` (GitHub user `Koushik-Katkam`) | Executed `coderabbit review --agent --type uncommitted` (`60` findings reviewed; caught `enrollment.py` `_validate_safe_remote_url` import scope, `auth_provider.dart` logout `try/finally`, and `deploy.yml` `build-android` `contents: write`). | Protected via [`.coderabbit.yaml`](file:///d:/k%5E2/.coderabbit.yaml) excluding datasets, ONNX weights, `.env*`, `.db`, `.jks`. |
| **Socket CLI & MCP** | CLI `1.18.0`, MCP `socket` live (`katkamkoushik`, free plan) | Executed `depscore` on `next@16.4.6`, `react@19.3.1`, `fastapi@0.135.1`, `pyjwt@2.12.1` (flagged CVEs on `2.12.1`; verified local runtime has `pyjwt 2.15.1`). Paired with `pip-audit -r requirements.lock` and `npm audit --omit=dev` (`0` vulnerabilities). | Manifest/package metadata only; zero source or PII sent. |
| **Sentry CLI & SDK** | CLI `0.51.0` (`kakatiya-university-0g`); SDK hook in [`sentry_setup.py`](file:///d:/k%5E2/backend/app/core/sentry_setup.py) | Wired `init_sentry()` into [`main.py`](file:///d:/k%5E2/backend/app/main.py) with `send_default_pii=False`, `traces_sample_rate=0.0`, and `scrub_sentry_event` `before_send` hook; disabled unless `SENTRY_DSN` is set. | Protected via [`.sentryignore`](file:///d:/k%5E2/.sentryignore) and `scrub_sentry_event` unit tests in [`test_sentry_pii_scrubbing.py`](file:///d:/k%5E2/backend/tests/test_sentry_pii_scrubbing.py). |
| **Langfuse v5** | `5.2.0` in [`telemetry.py`](file:///d:/k%5E2/backend/app/core/telemetry.py) | Evaluated against K2 FRS architecture: K2 FRS uses deterministic ONNX CV pipelines with **zero LLM agents**. Kept strictly optional for dev/eval observability and disabled in tests (`ENVIRONMENT == "test"`) and when keys are unset. | Only aggregate counts, dimensions, latency, and mean similarity are logged (no images, embeddings, or student PII). |

## 2. Unavailable Optional Tools (Honest Disposition)

- `semgrep`, `gitleaks`, `trivy`, `k6`, `cargo-audit`, `pyright`: Not installed on local Windows host. Compensated via Cloudflare Security Audit Skill, CodeRabbit CLI, Socket MCP, `pip-audit`, `npm audit`, `ruff`, and `mypy`.
