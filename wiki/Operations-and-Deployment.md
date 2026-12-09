# Operations, Infrastructure & Deployment

K² FRS provides Docker Compose stacks for local development (`docker-compose.yml`) and hardened TLS production rollout (`docker-compose.prod.yml` + `infra/Caddyfile`).

---

## Container Stack Topology (`docker-compose.prod.yml`)

```mermaid
flowchart TD
    subgraph Host Server / Docker Network
        C0["frs-k2-caddy-prod<br/>Caddy Reverse Proxy + Auto TLS<br/>Port :80 / :443"]
        C1["frs-k2-postgres-prod<br/>PostgreSQL 16 (FORCE RLS Roles)<br/>Port 127.0.0.1:5432"]
        CM["frs-k2-migration-prod<br/>alembic upgrade head (init gate)"]
        C2["frs-k2-backend-api-prod<br/>FastAPI / Python 3.12<br/>Port 127.0.0.1:8000"]
        C3["frs-k2-vision-worker-prod<br/>OpenCV Zoo YuNet + SFace Daemon<br/>Internal Worker"]
        C4["frs-k2-admin-console-prod<br/>Next.js 16.5 Standalone<br/>Port 127.0.0.1:3000"]
    end

    C0 -->|"/api/* & /docs"| C2
    C0 -->|"/*"| C4
    CM -->|Depends on Healthy| C1
    C2 -->|Depends on Migration & Healthy DB| C1
    C3 -->|Depends on Healthy| C2
    C3 -->|SKIP LOCKED Queue| C1

    style C0 fill:#f1f5f9,stroke:#475569
    style C1 fill:#f5f3ff,stroke:#8b5cf6
    style CM fill:#fef9c3,stroke:#ca8a04
    style C2 fill:#ecfdf5,stroke:#10b981
    style C3 fill:#fffbeb,stroke:#f59e0b
    style C4 fill:#eff6ff,stroke:#3b82f6
```

---

## Local Single-Node Quickstart

```bash
git clone https://github.com/Koushik-Katkam/K-Squared-Face-Recognition-Attendance-System.git
cd K-Squared-Face-Recognition-Attendance-System

# Copy configuration and download verified ONNX models
cp backend/.env.example backend/.env
python scripts/download_vision_models.py

# Launch local stack or production stack
docker compose up -d
# Production: docker compose -f docker-compose.prod.yml up -d
```

---

## Database Migration & Connection Pool Architecture

- **Schema Versioning:** Managed by Alembic (`backend/alembic/versions/`) across **30 revisions** (`3a42e90c6daf` baseline through `k2v9_report_audit`, defining **41 tables**).
- **Pool Configuration (`backend/app/core/config.py` & `database.py`):** Uses synchronous SQLAlchemy 2.0 (`create_engine`) with **`DATABASE_POOL_SIZE = 20`**, **`DATABASE_MAX_OVERFLOW = 10`**, `pool_pre_ping = True`, `pool_recycle = 1800`, fail-closed production URL validation (`validate_database_url`), and secret masking (`mask_database_url`).

---

## Verification & Automated Testing Commands

```bash
# 1. Backend Pytest Suite (non-Playwright: 276 passed, 41 skipped locally without external Postgres)
cd backend && python -m pytest tests/ -m "not playwright" -q

# 2. Playwright Browser E2E Suite (16 tests; executed against standalone Next.js build in CI)
cd backend && python -m pytest tests/test_playwright_admin_console.py -v

# 3. Domain Invariant Acceptance Runner
cd backend && python verify_backend.py

# 4. Shared Contract Parity & Monorepo Script Tests (97 passed)
python scripts/sync_contracts.py --check
python -m pytest scripts/tests/ -q

# 5. Admin Console Tests, Typecheck & Build (3/3 passed)
cd apps/admin_console && npm test && npm run typecheck && npm run build

# 6. Teacher Mobile Analysis & Widget/Vision Tests (0 issues, 69/69 passed)
cd apps/teacher_mobile && flutter analyze && flutter test
```

---

## Environment Variables Reference

| Variable | Target | Default / Note | Description |
| :--- | :--- | :--- | :--- |
| `DATABASE_URL` | `backend-api`, `worker` | `sqlite:///<tempdir>/frs_dev.db` | Sync DB URL (`postgresql+psycopg2://...` required outside dev/test). |
| `SECRET_KEY` / `RECEIPT_SIGNING_KEY` | `backend-api`, `worker` | Required in prod | JWT signing key & dedicated `CommitReceipt` HMAC-SHA256 signing key. |
| `APP_DB_PASSWORD` / `APP_DB_WORKER_PASSWORD` | `postgres`, `backend-api`, `worker` | Required in prod Compose | Passwords for RLS-restricted `k2_app` and `k2_worker` Postgres roles. |
| `AUTH_REQUIRE_PRIVILEGED_MFA` / `AUTH_MFA_ENCRYPTION_KEY` | `backend-api` | `false` / `""` | Enforces TOTP MFA for privileged roles & encrypts TOTP secrets (Fernet). |
| `CLASS_PACK_SIGNING_PRIVATE_KEY_PEM` / `CLASS_PACK_PUBLIC_KEY_B64` | `backend-api` / Mobile | Optional in dev | ECDSA P-256 keypair signing & verifying offline class packs. |
| `CAMPUS_TIMEZONE` / `PHOTO_CAPTURE_ENABLED` | `backend-api` | `Asia/Kolkata` / `true` | Institutional timezone & server capture kill switch. |
| `IMAGE_STORAGE_PROVIDER` / `CLOUDINARY_URL` | `backend-api`, `worker` | `cloudinary` (`local` in Compose prod default) | Chooses Cloudinary authenticated CDN or local `/data/frames` disk storage. |
| `USE_FINETUNED_MODEL` / `STRICT_INFERENCE` | `worker`, `backend-api` | `false` / `"1"` (prod) | Fine-tuned SFace toggle & fail-closed ONNX model check. |
| `ALLOWED_HOSTS` / `ALLOWED_ORIGINS` (`CORS_ORIGINS`) | `backend-api` | Localhost / `APP_DOMAIN` | Trusted Host headers & CORS allowlists. |
| `NEXT_PUBLIC_API_URL` / `BACKEND_INTERNAL_URL` | `admin-console` | `http://localhost:8000/api/v1` (`/api/v1` prod) | Browser base path & BFF proxy target URL. |
| `API_URL` | `teacher_mobile` | `http://127.0.0.1:8000/api/v1` | Mobile backend base URL (`--dart-define` in release). |
