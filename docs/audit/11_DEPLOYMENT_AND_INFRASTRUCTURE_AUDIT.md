# 11 — Deployment, Infrastructure & Zero-Laptop Readiness Audit

---

## 1. Reality Check: Is the System Currently Deployed?

**Verified Answer: NO.**
- As of commit `8249a44d86e1994e6dd2ab930033cce66cbadf82`, **no permanent cloud backend server is confirmed live** (`DEPLOY_WEBHOOK_URL` and `HOST_SSH_IP` are optional conditional secrets in `.github/workflows/deploy.yml`).
- Database (PostgreSQL) lives on managed Supabase Cloud (`hzqbgkdhxcnyakjjbjas.supabase.co`), which entered dormancy hibernation between sessions until manually restored.
- Mobile APK was installed and verified locally over wireless ADB (`192.168.0.6:34541`) in `debug` mode pointing to `127.0.0.1:8000` by default unless configured.

---

## 2. Container, Proxy & CI/CD Findings

| Finding ID | Location | Observed Issue | Production Impact | Fix |
| :--- | :--- | :--- | :--- | :--- |
| **DEP-01 (P0)** | `docker-compose.prod.yml:90, 139`; `backend/.dockerignore` | Compose bind-mounts `./backend/models:/app/models:ro` from the host VPS. Even if CI bakes models during `build`, the host directory mount **masks** `/app/models` inside the container! If the VPS didn't separately run `scripts/download_vision_models.py`, both `backend-api` and `vision-worker` fail `STRICT_INFERENCE=1` readiness (`503`). | Container boot / readiness failure on fresh VPS | Either bake downloaded verified ONNX models directly into the Docker image (remove `./backend/models:/app/models:ro` mount) or make `download_vision_models.py` an init-container step into a named Docker volume. |
| **DEP-02 (P0)** | `.github/workflows/deploy.yml:131-137` | `build-android` falls back to generating a throwaway self-signed CI keystore (`storepass=android`) unless `KEYSTORE_BASE64` or `STRICT_RELEASE_SIGNING=true` is set. | Unverifiable APK signatures; upgrades fail across builds if keystore rotates. | Generate a permanent institutional Android upload keystore once, store in GitHub Secrets, and fail builds without it on `main`. |
| **DEP-03 (P0)** | `.github/workflows/deploy.yml:144`; `docker-compose.prod.yml:166` | `NEXT_PUBLIC_API_URL` defaults to `http://localhost:8000/api/v1` in `docker-compose.prod.yml`. Next.js bakes `NEXT_PUBLIC_*` at **build time** (`apps/admin_console/Dockerfile`), NOT runtime! Passing it only in `docker-compose.prod.yml` `environment:` does **nothing** for prebuilt GHCR Next.js images! | Deployed GHCR `admin-console` image calls `http://localhost:8000/api/v1` inside users' browsers instead of the campus HTTPS domain! | Build Next.js with explicit public `NEXT_PUBLIC_API_URL=https://api.frs.kucet.ac.in/api/v1` build-arg (or use relative `/api/v1` same-origin routing behind Caddy!). |
| **DEP-04 (P1)** | `docker-compose.prod.yml:88-89, 138`; `storage_service.py` | If Cloudinary env vars are missing, `frame_storage_prod` Docker volume shares `/data/frames`. Works on single-VPS Compose, fails completely if `backend-api` and `vision-worker` scale onto separate hosts or PaaS dynos without Cloudinary! | `FileNotFoundError` in worker across multi-host deployments | Require explicit `CLOUDINARY_*` credentials in `ENVIRONMENT=production` startup validator or document strict single-host shared-volume constraint. |
| **DEP-05 (P1)** | `docker-compose.prod.yml:41-55, 76-78, 127` | Uses a local `postgres:16-alpine` container (`POSTGRES_PASSWORD`), whereas production auth/admin data lives on **Supabase PostgreSQL**. Must decide unambiguously whether production runs on Supabase PostgreSQL or self-hosted Postgres 16 container. | Split database risk if teams deploy Compose Postgres while admin/mobile query Supabase. | Configure `docker-compose.prod.yml` cleanly for the chosen single authoritative Postgres (Supabase direct/pooler URL with SSL, OR self-hosted Postgres with automated S3/remote backups). |
| **DEP-06 (P1)** | `infra/Caddyfile`; `docker-compose.prod.yml:184-205` | `APP_DOMAIN` defaults to `localhost` and `Caddyfile` routes `/api/*` + `/`, which is clean, **except** if `backend-api` runs behind Caddy without `--forwarded-allow-ips='*'` on Uvicorn and trusted proxy IP parsing in `rate_limiter.py`. | Rate-limiter DoS (`172.x.x.x` Caddy IP) + wrong scheme detection. | Add `--proxy-headers --forwarded-allow-ips=172.16.0.0/12,10.0.0.0/8` to Uvicorn CMD and update `rate_limiter.py`. |
| **DEP-07 (P2)** | `docker-compose.prod.yml`; Monitoring & Backups | No automated DB backup container/cron, no raw-frame 7-day retention cron runner, no external uptime alerting (e.g. UptimeRobot / Prometheus Alertmanager). | Silent disk fill or backup loss on VPS failure | Add scheduled `pg_dump` off-site cron + retention sweep timer + external `/health/readiness` monitor. |

---

## 3. Recommended Realistic Zero-Laptop Topology

To eliminate all dependency on developer laptops, `localhost`, ADB reverse, or Kaggle notebooks on a minimal budget:
- **Compute**: Single Linux VPS (Ubuntu 24.04 LTS, **4 vCPU, 8 GB RAM, 80 GB NVMe SSD**) — sufficient for Caddy + FastAPI + Vision Worker (running 4 ONNX CPU threads) + Next.js Admin Console (or host Next.js on Vercel pointing at `https://api.<domain>`).
- **DNS & TLS**: Point `api.frs.kucet.ac.in` and `frs.kucet.ac.in` to VPS public IP -> Caddy 2 auto-provisions Let's Encrypt HTTPS TLS 1.3 certificates.
- **Database**: **Option 1**: Supabase Pro (paid tier prevents 7-day free-tier auto-pausing!) OR **Option 2**: Self-hosted PostgreSQL 16 inside `docker-compose.prod.yml` on the VPS with daily encrypted `pg_dump` snapshots to S3/Backblaze B2 (zero dormancy risk, <2 ms LAN latency between API/Worker/Postgres).
- **Object Storage**: Cloudinary authenticated private buckets for enrollment portraits and ephemeral capture frames (with automated 7-day raw-frame purge cron).
- **Important Same-Origin Tip**: Serving Admin Console & FastAPI on the same domain via Caddy (`frs.kucet.ac.in/` -> Next.js, `frs.kucet.ac.in/api/*` -> FastAPI) using `NEXT_PUBLIC_API_URL=/api/v1` completely eliminates CORS headaches AND the Next.js build-time URL baking bug (`DEP-03`)!
