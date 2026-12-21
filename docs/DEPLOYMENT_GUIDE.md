# K² FRS — Production Deployment & Secrets Configuration Guide

## 1. Overview
This document specifies the environment variables, GitHub Actions secrets, and Docker Compose topology used to deploy **K² FRS** at Kakatiya University College of Engineering & Technology (KUCET).

---

## 2. GitHub Actions Deployment Secrets Setup

Configure the following secrets and variables under **GitHub Repository Settings -> Secrets and variables -> Actions**:

### A. Android Release APK Production Signing & Release Gate
| Name | Kind | Description | Mandatory for Production |
| :--- | :--- | :--- | :---: |
| `KEYSTORE_BASE64` | Secret | Base64-encoded binary content of the institutional `.jks` file | Yes |
| `KEYSTORE_PASSWORD` | Secret | Passphrase encrypting the Java KeyStore | Yes |
| `KEY_ALIAS` | Secret | Signing key alias (e.g., `k2_frs_release_key`) | Yes |
| `KEY_PASSWORD` | Secret | Passphrase protecting the private signing key | Yes |
| `CLASS_PACK_PUBLIC_KEY_B64` | Secret | Base64 ECDSA P-256 public key compiled into mobile APK (`--dart-define`) for verifying offline class packs | Yes |
| `EXPECTED_SIGNER_SHA256` | Secret | Expected signing certificate SHA-256 verified against `apksigner` in `deploy.yml` | Yes |
| `PROD_API_URL` | Secret | Production API URL baked into the release APK (defaults to `https://api.frs.kucet.ac.in/api/v1`) | Recommended |
| `RELEASE_REQUIRED_CHECKS` | Variable | Optional comma-separated additional GitHub check contexts enforced by `release-gate` via `scripts/verify_release_checks.py` | Optional |

*(For instructions on generating the keystore, refer to [RELEASE_SIGNING_SETUP.md](file:///d:/k%5E2/docs/operations/RELEASE_SIGNING_SETUP.md).)*

### B. Live Host & Container Stack Deployment
The `.github/workflows/deploy.yml` pipeline supports two production deployment mechanisms:

#### Option 1: Automated Target Host Webhook
| Secret Name | Description |
| :--- | :--- |
| `DEPLOY_WEBHOOK_URL` | HTTPS webhook URL triggered via POST to redeploy updated container images from GHCR |

#### Option 2: Remote SSH Docker Compose Rollout
| Secret Name | Description |
| :--- | :--- |
| `HOST_SSH_IP` | Static IPv4 / FQDN of the institutional server |
| `HOST_SSH_USER` | Deploy user with Docker permissions (e.g., `deploy`) |
| `HOST_SSH_KEY` | Ed25519 or RSA private key for SSH deployment |

When neither rollout secret is configured, `deploy.yml` pushes GHCR images and builds/verifies the signed APK, then skips host rollout.

---

## 3. Production Environment Variables (`.env` for `docker-compose.prod.yml`)

For Docker Compose production deployments (`docker-compose.prod.yml`), configure:

```bash
# Database & Restricted PostgreSQL RLS Roles (Fail-Closed)
POSTGRES_DB=frs_k2_prod
POSTGRES_USER=postgres
POSTGRES_PASSWORD=institutional_superuser_db_password
APP_DB_PASSWORD=k2_app_restricted_rls_password
APP_DB_WORKER_PASSWORD=k2_worker_restricted_rls_password

# Routing & Reverse Proxy (Caddy + Next.js Admin Console)
APP_DOMAIN=frs.kucet.ac.in
ACME_EMAIL=admin@kucet.ac.in
IMAGE_OWNER=katkamkoushik
IMAGE_TAG=latest
NEXT_PUBLIC_API_URL=/api/v1

# Cryptography, Auth & Signed Receipts / Class Packs
SECRET_KEY=institutional_cryptographic_secret_minimum_32_chars
RECEIPT_SIGNING_KEY=institutional_hmac_sha256_signing_key
AUTH_REQUIRE_PRIVILEGED_MFA=true
AUTH_MFA_ENCRYPTION_KEY=32_byte_urlsafe_base64_fernet_key
CLASS_PACK_SIGNING_PRIVATE_KEY_PEM="<paste_ec_p256_private_key_pem_here>"

# Institutional Attendance Policy & Kill Switches
CAMPUS_TIMEZONE=Asia/Kolkata
PHOTO_CAPTURE_ENABLED=true

# Storage Provider ('local' ephemeral disk OR 'cloudinary' authenticated CDN)
IMAGE_STORAGE_PROVIDER=cloudinary
CLOUDINARY_URL=cloudinary://<api_key>:<api_secret>@<cloud_name>
```

*(ONNX models are baked into `/app/models` at image build time by `backend/Dockerfile` and `backend/Dockerfile.worker`.)*

---

## 4. Verification & Health Monitoring

Once deployed:
1. **API Liveness & Readiness Probes:** `GET /api/v1/health/liveness` and `GET /api/v1/health/readiness` verify PostgreSQL pool connectivity, approved ONNX model SHA-256 digests (`ModelArtifact`), storage availability, and worker heartbeats.
2. **Database Migration Gate:** The `alembic-migration` (`frs-k2-migration-prod`) container runs `alembic upgrade head` (migrations `3a42e90c6daf`..`k2v9_report_audit`) and must exit cleanly before `backend-api` starts.
3. **Outbox & Retention Workers:** `vision-worker` dispatches `outbox_events` for SSE delivery (`dispatch_pending_outbox_events()`), purges raw frames past `RAW_FRAME_RETENTION_DAYS`, and processes durable `biometric_deletion_records`.
