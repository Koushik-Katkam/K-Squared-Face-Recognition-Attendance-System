# K2 FRS — Remaining Blockers & Open Decisions

1. **Physical Android Release Acceptance (`RMX5003`) & Release Keystore (`BLOCKED_HARDWARE / SECRETS`)**:
   - `adb devices -l` showed zero attached Android devices in this session.
   - Institutional release keystore (`upload-keystore.jks` + `KEYSTORE_PASSWORD` / `KEY_ALIAS` / `KEY_PASSWORD`) is intentionally absent from source control (`MOB-03` fail-closed). Rebuilding signed R8-minified `--split-per-abi` APKs and running the 18-step zero-laptop physical verification on `RMX5003` requires connecting the device and supplying the keystore locally or in CI secrets.
2. **Linux POSIX Validation of Cloudflare `.cjs` Schemas (`BLOCKED_OS_CAPABILITY`)**:
   - `validate-findings.cjs` and `validate-coverage-ledger.cjs` require POSIX `O_NOFOLLOW` / `O_NONBLOCK` (`OS no-follow and nonblocking input protection is unavailable` on Windows Node). Docker Linux `node:22-alpine` validation can be executed once Docker Desktop daemon is started.
3. **Production Deployment, TLS Cutover & Held-Out KUCET Pilot (`OPEN_DEPLOYMENT_PHASE`)**:
   - Permanent VPS provisioning, Caddy TLS 1.3 (`https://api.frs.kucet.ac.in`), `heldout_kucet` multi-row classroom evaluation, and custodial credential rotation in live institutional Supabase/Firebase remain outside the local-only boundary.
4. **GitHub Actions SHA Pinning (`INF-04`) & Legacy `mypy` Annotations**:
   - `.github/workflows/*.yml` still reference major tags (`@v2..@v7`); full 40-char commit SHA pinning is recommended before production release.
   - `mypy app --explicit-package-bases --ignore-missing-imports` reports `64` pre-existing type annotation mismatches in `13` legacy files (non-blocking for runtime, tracked for incremental cleanup).
