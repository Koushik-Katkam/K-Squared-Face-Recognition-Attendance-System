# System Architecture & Component Topology

K² FRS implements a decoupled, asynchronous architecture supporting institutional self-hosted deployments (`IMAGE_STORAGE_PROVIDER=local`) as well as Cloudinary-backed object storage (`IMAGE_STORAGE_PROVIDER=cloudinary`) and local-first offline execution.

---

## Architectural Topology

```mermaid
flowchart TD
    subgraph Client Tier
        TM["Teacher Mobile Client<br/>(Flutter 3.47 / Riverpod 2.6)<br/>ML Kit + Dual Fusion ONNX + SQLCipher v10"]
        AC["Admin Web Console<br/>(Next.js 16.5 / React 19.3)<br/>HttpOnly Cookie BFF"]
    end

    subgraph Edge / Gateway Boundary
        ING["Caddy Reverse Proxy / TLS Ingress<br/>(infra/Caddyfile)"]
    end

    subgraph Application Control Plane
        API["FastAPI Control Plane<br/>(Python 3.12 / FastAPI 0.162.5)<br/>REST Endpoints / ACID Transactions"]
    end

    subgraph Asynchronous Processing Tier
        VW["Vision Worker Process<br/>(OpenCV Zoo ONNX / CPU)<br/>YuNet + SFace 128-D + PAD + Retention Sweeps"]
    end

    subgraph Persistence Tier
        DB[("PostgreSQL 16 / Supabase Database<br/>Authoritative Source of Truth<br/>41 Domain, Auth, Ledger & Queue Tables (RLS)")]
        OBJ[("StorageService<br/>Cloudinary Authenticated CDN or Local Disk (/data/frames)")]
    end

    TM -->|"HTTPS / REST (SHA-256 Hashed Frames)"| ING
    AC -->|"HTTPS / Same-Origin /control-plane BFF"| ING

    ING -->|"Reverse Proxy :8000"| API
    ING -->|"Reverse Proxy :3000"| AC

    API -->|"Sync SQLAlchemy 2.0 Connection Pool"| DB
    API -->|"Upload Portraits / Frames"| OBJ
    API -->|"Enqueue Job (PENDING)"| DB

    VW -->|"SKIP LOCKED Lease (60s Timeout)"| DB
    VW -->|"Read Portrait / Frame Bytes"| OBJ
    VW -->|"Persist Proposals & Purge Expired Frames"| DB

    style TM fill:#eff6ff,stroke:#3b82f6,color:#1e3a8a
    style AC fill:#f8fafc,stroke:#64748b,color:#0f172a
    style API fill:#ecfdf5,stroke:#10b981,color:#065f46
    style VW fill:#fffbeb,stroke:#f59e0b,color:#92400e
    style DB fill:#f5f3ff,stroke:#8b5cf6,color:#5b21b6
    style OBJ fill:#fafafa,stroke:#a1a1aa,color:#3f3f46
```

---

## Component Inventory

### 1. Teacher Mobile Client (`apps/teacher_mobile`)
* **Technology Stack:** Flutter `3.47` (`>=3.3.0 <4.0.0` Dart SDK), `flutter_riverpod` `2.6.1`, Android API `36` (`Gradle 9.5.0`, `AGP 9.3.1`, `Kotlin 2.2.20`).
* **Role:** Primary classroom interaction client supporting:
  * Configurable backend presets in debug/non-release builds (`127.0.0.1:8000` ADB Reverse, `127.0.0.1:8080` Proxy, Wi-Fi LAN `192.168.0.9`, `10.0.2.2` Emulator; locked in release builds via `--dart-define=API_URL=...`).
  * Offering/joint-group selection, conducted unit selection (`1..4`), multi-frame classroom sweeps with client `SHA-256` checksums, and lookalike/manual roll-call adjudication.
  * **On-Device Edge AI (`OnDeviceVisionService`):** ML Kit 5-point detector + ONNXRuntime **Dual Fusion AI (`fusion_dual`: ArcFace 512-D + SFace 128-D)**, single-reference recorrection, and negative exclusions.
  * **SQLCipher v10 & `OfflineSyncJournal` (`LocalDatabaseService`):** Keystore-backed AES-256 encrypted storage with signed `ClassDataPackManager` rosters and a 500-entry append-only outbox journal purged on sign-out.

### 2. Admin Web Console (`apps/admin_console`)
* **Technology Stack:** Next.js `16.5.0` (App Router, `24` pages), React `19.3.1`, TypeScript `7.0.2`, Tailwind CSS `4.3.3`.
* **Security & Cookie BFF:**
  * `/control-plane/[...segments]/route.ts` stores session tokens in an `HttpOnly`, `SameSite=Lax` cookie (`frs_web_session`) and proxies authenticated calls server-side (`cache: "no-store"` in browser fetches).
  * `apps/admin_console/lib/session.ts` syncs sign-out via `window.dispatchEvent(new Event("frs:admin:logout"))` and clears legacy storage keys (`kucet_frs_auth_token`, etc.).
  * `public/robots.txt` disallows crawlers (`User-agent: *`, `Disallow: /`).

### 3. Shared Contracts Package (`packages/contracts`)
* Synchronized via `python scripts/sync_contracts.py --check` (`openapi.json` — 108 paths, `src/domain_contracts.ts`, `lib/domain_contracts.dart`).

### 4. FastAPI Control Plane (`backend/app`)
* **Technology Stack:** Python `3.12`, FastAPI `0.162.5` (lock) / `0.165.1`, synchronous SQLAlchemy `2.0.55`, Pydantic `2.14.4`, Uvicorn.
* **RBAC & RLS:** 8 canonical `UserRole` values (`SUPER_ADMIN`, `ADMIN`, `SUB_ADMIN`, `FACULTY`, `STUDENT`, `OPERATOR`, `DEVELOPER`, `WORKER`) plus PostgreSQL 16 `FORCE ROW LEVEL SECURITY` (`k2_app` / `k2_worker`).
* **Middleware & Guardrails:** Request size guard (`MAX_UPLOAD_SIZE_MB=50` default, `15` in `docker-compose.prod.yml`; Caddy caps at `55MB`), MIME check (`application/x-msdownload`, `application/x-sh`, `application/x-dosexec` returning `415`), sliding-window rate limiter, `TrustedHostMiddleware`, and OWASP headers.
* **Pool & Schema:** Sync SQLAlchemy `create_engine` (`DATABASE_POOL_SIZE=20`, `DATABASE_MAX_OVERFLOW=10`, `pool_pre_ping=True`, `pool_recycle=1800`) managing **41 tables** across **30 Alembic migrations** (`3a42e90c6daf`..`k2v9_report_audit`).

### 5. Vision Worker (`backend/app/worker`)
* Synchronous worker polling `vision_jobs` (`SKIP LOCKED`), running YuNet detection + SFace 128-D (or `kucet_frs_sface_finetuned.onnx` when enabled) + passive PAD texture checks, dispatching `outbox_events`, purging raw frames past `RAW_FRAME_RETENTION_DAYS`, and processing `biometric_deletion_records`.
* Note: Backend worker extracts **128-D** SFace embeddings (`enrollment_profiles.vector_data` JSON); **512-D** MobileFaceNet (`ArcFaceMobileNetRecognizer`) is used on mobile and in gated direct-enrollment/demo routes.
