# 05 — Rust Backend Migration Feasibility & Architecture Alternatives

- **Audited Baseline**: `backend/app/` = **11,681 code LOC** (excluding comments/blanks); **10,899 active runtime LOC** (excluding `seeds/kucet_seed.py` [498 LOC] and unused `app/migrations/*.py` [284 LOC]).
- **Additional Non-Runtime Python**: `research/` (**927 LOC**), `kaggle/` (**719 LOC**), `scripts/` (**1,295 LOC**), `backend/tests/` (**7,240 LOC**).

---

## 1. Subsystem-by-Subsystem Migration Assessment

| Subsystem | Language | Code LOC | Rust Portability | Candidate Rust Crates | Perf Benefit | Effort | Risk | Recommendation |
| :--- | :---: | :---: | :--- | :--- | :---: | :---: | :---: | :--- |
| **HTTP API & Routing** (`api/v1/*`, `dependencies.py`) | Python | 2,376 | **Fully portable** | `axum`, `tower`, `tower-http`, `utoipa` | High (routing/SSE overhead) | Medium | Low | **Phase 2+ Option C** |
| **Core Infra** (`config`, `security`, `rate_limiter`, `logging`, `errors`, `database`, `main.py`) | Python | 784 | **Fully portable** | `tokio`, `serde`, `jsonwebtoken`, `argon2`/`pbkdf2`, `sqlx`, `tracing`, `governor` | High (zero GIL, true async DB) | Low-Med | Low | **Phase 2+ Option C** |
| **Domain Models & DTO Schemas** (`domain/`, `schemas/`) | Python | 1,573 | **Fully portable** | `sqlx` (`FromRow`), `serde`, `utoipa`, `validator` | High (zero-copy structs) | Low-Med | Low | **Phase 2+ Option C** |
| **Ledger, Auth, Session, Academic, Review, Governance, Outbox Services** | Python | 4,349 | **Fully portable** | `sqlx` transactions, `hmac`, `sha2`, `tokio-stream`, `reqwest` | High (true concurrency, low RAM) | Med-High | Medium | **Phase 2+ Option C** |
| **Worker Queue & Image Preprocessor** (`worker/worker.py`, `queue_service.py`, `preprocessor.py`, `contracts.py`) | Python | 441 | **Fully portable** | `sqlx` (`SKIP LOCKED`), `image`, `fast_image_resize` | Moderate | Low | Low | **Phase 2+ Option C** |
| **ONNX Inference Adapters** (`arcface_adapter.py`, `recognizer_adapter.py`, `detector_adapter.py`) | Python | 705 | **Partially / Interop** | `ort` (ONNX Runtime v2), `ndarray`, `image` (avoid `opencv` C++ crate build pain) | Low-Mod (ONNX C++ dominates runtime) | Med-High | Med-High (affine alignment parity) | **Separate ORT verification required** |
| **PAD Texture Adapter** (`pad_adapter.py`) | Python | 97 | **Fully portable** | `ndarray`, `image` (or `ort` for MiniFASNet) | Moderate | Low | Low | **Migrate with Worker** |
| **Demo Service** (`demo_service.py`) | Python | 696 | **Not worth migrating** | — (dev visualizer only) | None | N/A | Low | **Retire in Prod / Keep Dev Python** |
| **Seeds & Dead Scripts** (`seeds/`, `app/migrations/`) | Python | 782 | **Not worth migrating** | — | None | N/A | None | **Keep SQL/CLI or Remove** |
| **ML Training, Scoreboards & Research** (`research/`, `kaggle/`, `scripts/`) | Python | 2,941 | **Better retained in Python** | PyTorch, scikit-learn (Rust `candle`/`burn` lack mature ArcFace/export parity) | **Negative** (high friction) | Very High | High | **Retain 100% in Python** |

---

## 2. Measured Migration Percentages

Using exact measured non-blank, non-comment LOC:

1. **Denominator A — Active Runtime Backend (`backend/app` excluding `seeds/` and unused `app/migrations/`) = `10,899 LOC`**:
   - **Technically Portable to Native Rust**: `9,082` (Control Plane) + `1,121` (Worker + Preprocessor + ORT/PAD Adapters) = **`10,203 LOC` (`93.6%`)**; (`100%` if `demo_service.py` [696 LOC] is excluded as dev-only, or `83.3%` pure control-plane without CV crates).
   - **Technically Portable with Zero C++/OpenCV Bindings (via `ort` + `image`)**: `9,082` + `441` + `189` (`arcface_adapter`) + `97` (`pad`) = `9,809 LOC` (`90.0%`), provided YuNet/SFace `alignCrop` is replaced by pure-Rust Umeyama similarity matrix (trivial `nalgebra` / `ndarray` 5x5 solve) + `ort`!
   - **Requiring Interoperability or Sidecar if retaining `cv2.FaceDetectorYN`/`cv2.FaceRecognizerSF`**: `516 LOC` (`detector_adapter.py` + `recognizer_adapter.py`, `4.7%` of active runtime).
2. **Denominator B — Entire `backend/app/` (`11,681 LOC`)**:
   - Control Plane (`9,082 LOC`) = **`77.8%`**.
   - Control Plane + Worker/Adapters (`10,203 LOC`) = **`87.3%`**.
   - Dev Demo / Seed / Dead Scripts (`1,478 LOC`) = **`12.7%`**.
3. **Denominator C — Complete Python Codebase (`backend/app` + `research` + `kaggle` + `scripts` = `14,622 LOC`, excl. tests & alembic)**:
   - **Recommended to Remain Python permanently**: `research/` (927) + `kaggle/` (719) + `scripts/` (1,295) = **`2,941 LOC` (`20.1%`)** (plus `demo_service.py` during research).
4. **Recommended Migration Percentage Right Now (Pre-Pilot Hardening)**:
   - **Immediate Migration**: **`0%`**. Fix P0 security vulnerabilities and deploy permanently in Python first (`1–2 weeks`).
   - **Target Post-Pilot Production Runtime Migration (if throughput/memory limits hit)**: **`83.3%–93.6%` of active backend runtime** under **Option C** (`axum` + `sqlx` + `ort`).

---

## 3. Rust Crate Maturity & Compatibility Notes

- **Production-Ready**: `axum` (0.7/0.8), `tokio` (1.x), `tower`/`tower-http`, `sqlx` (0.8, compile-time checked Postgres queries), `serde`, `utoipa` (OpenAPI 3.1), `tracing`, `reqwest` + `rustls`, `governor` (or Redis-backed limiters), `cargo-clippy`, `cargo-audit`, `cargo-nextest`.
- **Moderate Caution**: `ort` (`pykeio/ort` — actively maintained Rust wrapper around Microsoft ONNX Runtime C++ binary, handles SCRFD/MobileFaceNet/SFace cleanly, requires shipping `libonnxruntime.so`). `opencv` crate works on Linux Docker builds via `libclang-dev` + `libopencv-dev`, but slows CI compiles and creates cross-compile friction on Windows.
- **Avoid for Production / Training**: `candle` and `burn` are evolving rapidly, but rewriting PyTorch ArcFace margin training, torchvision augmentations, and insightface/OpenCV pre-trained pipelines in Rust yields zero accuracy benefit at massive engineering cost.

---

## 4. Comparison of Four Backend Architecture Alternatives

| Criterion | Option A: Optimized Python (FastAPI + asyncpg) | Option B: Hybrid Rust API + Python Inference Worker | Option C: Rust-First Runtime (`axum` + `sqlx` + `ort`), Python Training | Option D: 100% Rust (Runtime + Burn/Candle Training) |
| :--- | :--- | :--- | :--- | :--- |
| **API / I/O Latency** | Good (once async DB & non-blocking routes fixed) | Excellent (Rust API/SSE, low memory) | **Best** (single binary/workspace, <1ms routing overhead) | Best (same runtime) |
| **Recognition Inference Latency** | **Unchanged** (ONNX Runtime C++ executes inference) | Unchanged (still Python calling ORT/cv2) | **Slightly faster or equal** (`ort` C++ + zero GIL pre/post-proc) | Risky (Burn/Candle lacks calibrated Zoo parity) |
| **Memory Footprint** | Moderate (~350–600 MB per Uvicorn + Worker) | High (two distinct stacks + runtimes) | **Lowest** (~80–250 MB RSS + ONNX models) | Lowest |
| **Development Effort (Next 30 Days)** | **Low (1–2 weeks)** to fix P0s & ship | High (5–8 weeks + IPC/FFI overhead) | Very High (6–10 weeks full rewrite + test port) | Prohibitive (months) |
| **Operational / Deploy Complexity** | **Simple** (2 Python containers, 1 language) | Complex (2 languages, dual CI toolchains) | Clean post-port (static Rust bins + `libonnxruntime.so`) | Simple runtime, broken ML ops |
| **Model & GPU Compatibility** | **Highest** (OpenCV Zoo, PyTorch, TensorRT/CUDA ORT) | Highest | High via `ort` (requires manual alignment port) | Poor for face CV |
| **Security & Type Safety** | Good if P0s fixed & Pydantic strict | Strong API, Python worker stays risky | **Strongest** (memory safety, compile-time SQLx, strict enums) | Strongest memory, immature ML libs |
| **Hosting Cost** | Moderate (2–4 vCPU, 4 GB RAM VPS) | Moderate-High | **Lowest** (easily runs in 2 GB RAM VPS) | Lowest |

---

## 5. Final Architectural Recommendation

1. **Right Now (Pre-Pilot & Institutional Rollout)**: **Adopt Option A (Optimized Python Control Plane)**.
   - Converting FastAPI to Rust does **not** accelerate YuNet (`31.6 ms`) or SFace (`1.0 ms`), nor does it fix client-side hardcoded passwords (`apps/admin_console/app/login/page.tsx`) or unauthenticated Next.js routes (`/api/fallback`).
   - Fixing the P0 security issues, detaching SSE DB sessions, wiring `dispatch_pending_outbox_events`, converting blocking `async def` handlers, and deploying permanently to a VPS under Option A makes the system **genuinely production-ready within ~2 weeks**.
2. **Post-Pilot Scale Path (Optional Phase 3)**: If campus-wide concurrent load exceeds 20+ simultaneous classrooms or RAM budgets require consolidation, migrate toward **Option C (Rust-first `axum` + `sqlx` + `ort` production runtime)** — porting the 9,082 LOC control plane and 1,121 LOC `ort` worker cleanly while leaving **all** PyTorch training (`K²-UFIN`) permanently in Python.
