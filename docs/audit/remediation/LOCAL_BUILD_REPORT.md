# K^2 FRS Local Build Report

> **V8 Local Build Snapshot (`feat/v8-production-upgrade`):** Hardware, APK signing, and Docker image digests below record the local V8 verification run. On current `main` (`89d1476`), `next@^16.5.0`, `69` Flutter tests (`flutter analyze`: 0 issues), `97` script tests, and `sync_contracts.py --check` (`SHA-256=f65d0e469484`) are verified alongside CI/CD.

- **Snapshot Branch**: `feat/v8-production-upgrade` (evolved on `main` @ `89d1476`)
- **Build Policy**: All builds, container verification, and Android package signing ran strictly locally without GitHub pushes, remote registries, or external deployment.

## 1. Web Console (`apps/admin_console`)

- **Toolchain**: Next.js `16.4.6` (Turbopack), React `19.3.1`, TypeScript
- **Checks & Build**:
  - `npm audit --omit=dev`: `found 0 vulnerabilities` (exit `0`)
  - `npm run typecheck`: `0` TypeScript errors (exit `0`)
  - `npm test`: `3` passed, `0` failed (exit `0`)
  - `npm run build`: compiled in `840 ms`, TypeScript in `636 ms`, `17/17` static + dynamic routes generated cleanly in `1364 ms` (exit `0`)
- **Bundle Integrity**: Zero forbidden hardcoded strings or fallback paths in `apps/admin_console/.next/static/*.js` (`STATIC_HITS: []`).

## 2. Mobile Application (`apps/teacher_mobile`)

- **Static & Unit Checks**:
  - `flutter analyze --no-fatal-infos`: `No issues found!`
  - `flutter test --concurrency=1`: `36` passed, `0` failed
  - `python scripts/sync_contracts.py --check`: `[OK] Contract parity verified (SHA-256=486c027dc83e)`
- **Local Release APK**:
  - Artifact: `d:/k^2/apps/teacher_mobile/build/app/outputs/flutter-apk/app-release.apk` (`211,687,059` bytes / `201.9 MB`)
  - Signing Verification (`apksigner verify --print-certs --verbose`): APK Signature Scheme v2 `true`, signed with gitignored local RSA-2048 keystore `k2-local-release.jks` (`alias=k2_release`, `SHA-256 = 1ee1d34862b3f8a5c5ef63d007ec0b005dcbcd0eaf7a634e7e4c48ea013f1917`)
  - Manifest Guardrails: `android:allowBackup="false"`, `android:fullBackupContent="false"`, `android:usesCleartextTraffic="false"` in release manifest.
- **Physical Device Debug Build (`RMX5003`)**:
  - Artifact: `d:/k^2/apps/teacher_mobile/build/app/outputs/flutter-apk/app-arm64-v8a-debug.apk` (`215,533,046` bytes)
  - Installed on `realme RMX5003` (`versionCode=2004`, `lastUpdateTime=2026-11-28 17:26:26`, `ALLOW_BACKUP` absent in `dumpsys package`).

## 3. Container Stack & Proxy Configurations (`Docker Desktop 29.8.1`)

- **Compose & Proxy Config Validation**:
  - `docker compose -f docker-compose.prod.yml config --quiet`: exit `0`
  - `caddy validate` on [`Caddyfile`](file:///d:/k%5E2/infra/Caddyfile) and [`Caddyfile.local`](file:///d:/k%5E2/infra/Caddyfile.local) via `caddy:2-alpine`: `Valid configuration` (exit `0`)
- **Built Local Container Images**:
  - `k2-admin-console:local-test` (`b093da65250c`, disk `310 MB` / content `77.4 MB`)
  - `k2-backend-api:local-test` (`81244da35fc2`, disk `1.57 GB` / content `493 MB`), verified Python `onnxruntime 1.31.0`, `cv2 4.10.0`
  - `k2-vision-worker:local-test` (`814a4c2e0d89`, disk `1.57 GB` / content `493 MB`), verified baked ONNX weights inside `/app/models`
- **Multi-Container Runtime Verification (`postgres:16-alpine` + Alembic + API + Worker + Web)**:
  - Container Alembic `upgrade head` (`-> c3d4e5f6a7b8`): `CONTAINER_MIGRATE_EXIT: 0`
  - `GET /api/v1/health/liveness` (`Host: kucet.ac.in` and internal DNS `Host: backend-api`): HTTP `200` (`ALIVE`)
  - `GET /api/v1/health/readiness`: verified live cross-container `database: "CONNECTED"`, `worker_heartbeat` (`alive: true`, `models_verified: true`), `models_runtime` (`yunet_verified: true`, `sface_verified: true`), and honest `503 DEGRADED` (`CLOUDINARY_UNCONFIGURED`, `detector_approved: false`) without secret/registry seeding.
  - `GET /login` on `k2-admin-console:local-test`: HTTP `200`

## 4. Isolated Benchmark Binary (No Production Rewrite)

- Crate: [`benchmarks/rust_cosine_bench`](file:///d:/k%5E2/benchmarks/rust_cosine_bench/Cargo.toml) (`rustc` / `cargo 1.100.0`, `--release` build succeeded; strictly standalone).
