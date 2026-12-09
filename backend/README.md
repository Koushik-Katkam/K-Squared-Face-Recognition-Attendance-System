# K² FRS — Control Plane & Vision Worker

This package provides the FastAPI control plane API and asynchronous ONNX vision worker for the K² FRS classroom attendance proposal system.

---

## Architecture Overview

* **Control Plane (`app/api/v1`):** FastAPI (`0.162.5` lock / `0.165.1` manifest) application enforcing role-based access control (`SUPER_ADMIN`, `ADMIN`, `SUB_ADMIN`, `FACULTY`, `STUDENT`, `OPERATOR`, `DEVELOPER`, `WORKER`), PostgreSQL 16 Row-Level Security (`FORCE ROW LEVEL SECURITY`), immutable roster snapshots, `RECEIPT_SIGNING_KEY` HMAC-SHA256 receipts, and atomic ACID attendance commits.
* **Worker Daemon (`app/worker`):** Synchronous SQLAlchemy 2.0 background worker polling a `SKIP LOCKED` PostgreSQL job queue to perform OpenCV YuNet face detection and OpenCV SFace 128-D (or `kucet_frs_sface_finetuned.onnx` when enabled) embedding extraction, plus passive PAD checks and scheduled retention/deletion sweeps. (`SCRFD500MDetector` and `ArcFaceMobileNetRecognizer` 512-D live in `app/worker/adapters/arcface_adapter.py` for enrollment/demo pipelines.)
* **Database Migrations (`alembic/`):** 30 versioned schema migrations (`3a42e90c6daf` through `k2v9_report_audit`) managing 41 relational, ledger, authentication, governance, and queue tables.

---

## Quickstart

### 1. Environment Setup
```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

### 2. Run Database Migrations
```bash
alembic upgrade head
```

### 3. Run Automated Tests
```bash
# Unit, security, persistence, governance & parity suite (excludes browser Playwright tests)
python -m pytest tests/ -m "not playwright" -v

# Playwright Admin Console E2E suite
python -m pytest tests/test_playwright_admin_console.py -v
```

### 4. Start Local Development Server
```bash
uvicorn app.main:create_application --factory --reload --port 8000
```

