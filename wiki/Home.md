# K² FRS System Documentation

Welcome to the official technical documentation and architecture wiki for **K² FRS**, designed for institutional deployment at **Kakatiya University College of Engineering & Technology (KUCET)**.

K² FRS is a classroom-photo attendance proposal system that replaces single-face biometric kiosks and paper ledgers with an asynchronous, multi-face classroom sweep workflow (and standalone on-device SQLCipher/ONNX inference) that preserves academic governance and faculty authority.

---

## Core System Philosophy

```mermaid
flowchart LR
    A["Classroom Photo Sweeps"] --> B["ONNX Vision Engine<br/>(YuNet+SFace Worker or Mobile Dual Fusion)"]
    C["Candidate Proposal<br/>(Probabilistic Evidence)"]
    D["Faculty Review & Resolution<br/>(Teacher Mobile Client)"]
    E["Atomic Ledger Commit<br/>(PostgreSQL Immutable Record)"]
    A --> B
    B --> C
    C --> D
    D --> E

    style A fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    style B fill:#e0f2fe,stroke:#0284c7,color:#0369a1
    style C fill:#fef3c7,stroke:#d97706,color:#92400e
    style D fill:#ede9fe,stroke:#7c3aed,color:#6d28d9
    style E fill:#dcfce7,stroke:#16a34a,color:#15803d
```

1. **Evidence Producer, Not Decision Maker:** Computer vision pipelines generate similarity proposals and highlight lookalike or quality ambiguity, never committing attendance unilaterally.
2. **Faculty-Governed Commit:** Only the assigned instructor can review proposals, adjudicate `REVIEW` / `UNKNOWN` sightings, perform manual roll call, and sign an atomic ledger commit (`RECEIPT_SIGNING_KEY`).
3. **Immutable Roster Freezing:** Eligibility is snapshotted at `ROSTER_FROZEN` (`roster_snapshots` / `snapshot_student_items`), protecting historical denominators from later enrollment changes.
4. **Denominator Invariant:** Attendance percentages are evaluated per student per conducted unit ($1 \le \text{units} \le 4$). When zero units are conducted, attendance percentage renders strictly as `N/A`.

---

## Documentation Index

| Section | Scope |
| :--- | :--- |
| **[System Architecture](System-Architecture)** | Multi-tier topology, cookie BFF, synchronous SQLAlchemy pool, Docker & local-first edge engine. |
| **[Data Model & State Machines](Data-Model-and-State-Machine)** | 41 relational tables across 30 Alembic migrations, session/evidence/job state machines, HMAC receipts. |
| **[Computer Vision Pipeline](Computer-Vision-Pipeline)** | YuNet + SFace 128-D backend worker, 512-D ArcFace, mobile ML Kit + Dual Fusion AI & negative exclusions. |
| **[REST API Reference](API-Reference)** | OpenAPI 3.1 contract catalog (108 endpoints), envelopes, error codes, and correction/governance routes. |
| **[Security, Privacy & Governance](Security-Privacy-and-Governance)** | `FORCE ROW LEVEL SECURITY`, privileged MFA, `RECEIPT_SIGNING_KEY`, Cloudinary/local sovereignty, DPDP deletion queue. |
| **[Operations & Deployment](Operations-and-Deployment)** | Production Compose topology, Alembic migrations, encrypted backup/restore drills, and verification suite. |
| **[Roadmap & Project Status](Roadmap-and-Project-Status)** | Release verification status (`main`), external pilot boundaries, and live operational prerequisites. |

---

## Project Status At A Glance

* **Current Baseline:** Canonical `main` release (Dependabot dependency upgrades, security/parity hardening, Dual Fusion AI, and CodeRabbit fixes)
* **Backend Control Plane & Tests:** FastAPI `0.162.5` (lock) / `0.165.1` (`requirements.txt`), sync SQLAlchemy `2.0.55`; `276 passed, 41 skipped` locally (`-m "not playwright"` without external Postgres), `16` Playwright E2E tests in `tests/test_playwright_admin_console.py`, and `97 passed` in `scripts/tests/`.
* **Database Schema:** PostgreSQL 16 (with `FORCE ROW LEVEL SECURITY` in production Compose) managing **41 tables** across **30 Alembic migrations** (`3a42e90c6daf`..`k2v9_report_audit`); normalized embeddings stored as JSON arrays in `enrollment_profiles.vector_data`.
* **Computer Vision Inference:** Backend worker uses OpenCV Zoo **YuNet** + **SFace 128-D** (with optional fine-tuned SFace `kucet_frs_sface_finetuned.onnx`, `STRICT_INFERENCE=1` fail-closed); Teacher Mobile uses Google ML Kit + ONNXRuntime **Dual Fusion AI (`fusion_dual`: MobileFaceNet 512-D + SFace 128-D)**, SQLCipher v10 pose memory, and negative exclusions.
* **Teacher Mobile Client:** Flutter `3.47` (CI pins `3.47.9`), Dart `>=3.3.0 <4.0.0`, Riverpod `2.6.1`, Android API `36` (Gradle `9.5.0`, AGP `9.3.1`), `69/69` tests passing and `0` analyzer issues; development presets `127.0.0.1:8000` (ADB Reverse), `127.0.0.1:8080`, Wi-Fi LAN, and `10.0.2.2` (disabled in release builds).
* **Admin Web Console:** Next.js `16.5.0` App Router with React `19.3.1`, **24 App Router pages**, `/control-plane/[...segments]` `HttpOnly` cookie BFF, crawler exclusion (`public/robots.txt`), and `3/3` Node tests passing.
