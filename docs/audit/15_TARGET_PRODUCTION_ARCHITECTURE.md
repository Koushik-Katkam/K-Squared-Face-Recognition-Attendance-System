# 15 — Target Production Architecture

This architecture enforces zero developer-laptop dependence, clean modular boundaries, authoritative PostgreSQL truth, and honest fail-closed security.

---

## 1. Recommended Target Topology (Zero-Laptop Production)

```mermaid
flowchart TB
    subgraph Clients["Physical Client Devices (Cellular / Campus Wi-Fi)"]
        MOB["Teacher Android App (Signed Release APK)<br/>Flutter + Encrypted SQLCipher + ONNX Runtime"]
        WEB["Admin & Student Web Portal<br/>Next.js 15 (HTTPS Only, HttpOnly Auth)"]
    end

    subgraph Edge["Permanent Institutional Linux VPS (Ubuntu 24.04, 4 vCPU / 8 GB RAM)"]
        CADDY["Caddy 2 Reverse Proxy<br/>Auto Let's Encrypt TLS 1.3 + Security Headers<br/>/api/* -> API | /* -> Next.js"]
        API["FastAPI Control Plane (Uvicorn, --proxy-headers)<br/>Sync/Offloaded Endpoints + Outbox SSE Relay<br/>(Optional Phase 3: Rust Axum + SQLx)"]
        WRK["Vision Worker Daemon<br/>YuNet + SFace 128-D (SHA-256 Verified)<br/>Heartbeat Reporter + Retention Purge"]
    end

    subgraph Persistence["Authoritative Persistence & Object Storage"]
        PG[("PostgreSQL 16 (Managed Supabase Pro or Local + Off-Site Backup)<br/>28+ Tables, Strict CheckConstraints, RLS")]
        CLD[("Cloudinary Authenticated Private Storage<br/>Encrypted Portraits & Ephemeral 7-Day Frames")]
    end

    MOB -->|"HTTPS TLS 1.3 (api.frs.kucet.ac.in)"| CADDY
    WEB -->|"Same-Origin HTTPS (frs.kucet.ac.in)"| CADDY
    CADDY --> API
    CADDY --> WEB
    API -->|"Pooled SQL + Transactional Outbox"| PG
    API -->|"Signed Private Asset Uploads"| CLD
    WRK -->|"FOR UPDATE SKIP LOCKED + Heartbeat"| PG
    WRK -->|"Fetch Frame Bytes"| CLD
```

---

## 2. Why This Architecture Fits K² FRS

1. **Same-Origin Edge Proxy (`Caddy 2`) Eliminates CORS & Build-Time URL Bugs**:
   Routing `/` to Next.js and `/api/*` to FastAPI under one institutional domain (`frs.kucet.ac.in`) allows `NEXT_PUBLIC_API_URL=/api/v1`, preventing `localhost` baked URLs and allowing `HttpOnly` cookie session hardening.
2. **Modular Monolith Before Microservices**:
   No Kubernetes, Kafka, or Redis is introduced prematurely. PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` handles 1–50 classrooms cleanly; an in-process async outbox relay bridges `vision-worker` -> `outbox_events` -> `backend-api` SSE clients without external brokers.
3. **Strict Biometric Source-of-Truth Separation**:
   - **Authoritative Cloud**: PostgreSQL (`students`, `enrollments`, `attendance_records`, `commit_receipts`) is the sole ledger truth.
   - **Offline Mobile Cache**: Teacher phones use key-encrypted SQLCipher (`flutter_secure_storage` key) and `EncryptedFileJournalStorage` only as an offline execution cache/queue; they never mint authoritative server receipts.
4. **Phased Evolution to Rust (`Option C`, Post-Pilot Optional)**:
   Once domain contracts and physical campus pilot results stabilize, the control plane (`9,082` LOC) and ONNX worker (`1,121` LOC via `ort`) can be cleanly ported behind the exact same PostgreSQL schema and OpenAPI spec, keeping Python permanently for PyTorch K²-UFIN R&D.
