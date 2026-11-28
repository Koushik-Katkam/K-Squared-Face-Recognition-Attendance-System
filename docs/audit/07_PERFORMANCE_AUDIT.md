# 07 — Performance Engineering Audit

- **Measurement Basis**: Empirical timings recorded in `reports/evidence/baseline_scoreboard.json` (executed locally on CPU via `scripts/benchmark_baseline_scoreboard.py`), static call-path analysis across `backend/`, `apps/admin_console/`, and `apps/teacher_mobile/`.
- **Important Caveat**: Live multi-user HTTP load tests (k6/Locust) against a permanent cloud VPS have **not** been executed; latency figures below distinguish measured single-node ONNX/OpenCV benchmarks from estimated end-to-end classroom totals.

---

## 1. Measured Component Latency Baseline (Local CPU)

From `reports/evidence/baseline_scoreboard.json` (YuNet + SFace, 375 genuine / 10,800 impostor comparisons):
- **Face Detection per Photo (YuNet ONNX)**: P50 = **`31.64 ms`**, P95 = **`35.67 ms`**, P99 = **`35.87 ms`** (standard resolution).
- **Face Embedding per Crop (SFace ONNX)**: P50 = **`1.00 ms`**, P95 = **`1.14 ms`**, P99 = **`1.15 ms`**.
- **Estimated Single Sweep (40 faces, compute only)**: **`81.23 ms`** P95 at standard res (excluding 4K multi-tile overhead, JPEG decode, network upload, DB writes, and Cloudinary RTT).

---

## 2. Verified System Bottlenecks

| ID | Bottleneck | Location | Root Cause | Real-World Impact |
| :--- | :--- | :--- | :--- | :--- |
| **PERF-01** | SSE Connection Pool Exhaustion | `backend/app/api/v1/events.py:67` | Holds `SessionLocal` PostgreSQL connection open across the lifetime of every SSE `StreamingResponse`. | At >30 concurrent dashboards, DB connection pool (`20+10`) blocks all HTTP requests completely. |
| **PERF-02** | Synchronous I/O in Async FastAPI Loop | `academic.py:347, 575`; `enrollment.py:52, 105`; `demo.py:96` | `async def` routes run sync `psycopg2` queries, Pillow resizes, Cloudinary uploads, and ONNX CPU inference directly on the event loop thread. | Stalls concurrent requests (healthchecks, SSE pings, commits) for 500–4,000 ms per upload. |
| **PERF-03** | Unbounded Sequential Mobile Inference & Frame Read | `apps/teacher_mobile/lib/core/ai/on_device_vision_service.dart`; `session_provider.dart:158` | Mobile loops over faces synchronously on the UI Dart isolate for pure-Dart 5-point affine bilinear pixel sampling + `OrtSession.run`, and uploads sweep bursts sequentially instead of bounded concurrency. | UI frame drops / jank during 15+ face crops on mid-range ARM CPUs; slower multi-photo sweep upload. |
| **PERF-04** | Per-Request Gallery Loading & Linear N Search | `backend/app/worker/worker.py:89-96`; `demo_service.py` | Every processed frame reloads all `EnrollmentProfile.vector_data` JSON rows from Postgres and runs Python `for` loops. | Fine at 50–100 students (<5 ms), but degrades at >2,000 students without Redis/memory roster caching or batched NumPy matrix multiply (`Q @ G.T`). |
| **PERF-05** | Double Image Decoding & Unnecessary Re-Encoding | `ingress_service.py:61-98` + `worker.py:100-138` | `IngressService` opens image twice (`verify()` + `Image.open`), re-encodes at JPEG quality 95, uploads to Cloudinary; then `VisionWorker` downloads it again, opens with PIL, and converts PIL -> RGB -> NumPy -> BGR for OpenCV. | Adds ~150–400 ms CPU + network overhead per high-res frame. |
| **PERF-06** | Uninstantiated Adapter Per Readiness Probe | `backend/app/api/v1/health.py:85-86` | `readiness_probe` constructs a brand new `DetectorAdapter(strict_mode=True)` and `RecognizerAdapter(strict_mode=True)` on **every HTTP `/readiness` poll**! That reads and SHA-256 hashes 37+ MB ONNX files from disk and creates new `cv2.FaceDetectorYN` + `ort.InferenceSession` instances every 15 seconds! | Heavy disk I/O + ~200–500 ms spike + native C++ memory fragmentation on every health check! **Severe P1 defect**. |
| **PERF-07** | Worker Single-Frame Sequential Processing & Polling | `backend/app/worker/worker.py:265-286` | Worker sleeps 2 seconds (`JOB_POLL_INTERVAL_SECONDS=2`) between empty polls, processes 1 frame at a time sequentially on CPU, and executes sequential HTTP uploads/reads against Cloudinary. | Worst-case 2s queue pickup latency + linear scaling for multi-photo sweeps. |
| **PERF-08** | N+1 & In-Memory Joins in Client Fallback / Analytics | `supabaseFallback.ts:41-97`; `analytics_service.py` | `supabaseFallback.ts` downloads 11 full tables and does O(N^2) `.find()`/`.filter()` joins in JS; `analytics_service` should ensure DB-side aggregation. | Memory bloat as sessions grow over academic terms. |

---

## 3. Benchmark Expectations by Classroom Scale

*Note: Single-frame YuNet + SFace compute figures below extrapolate from our measured 1-crop/40-face CPU baseline (`31.6 ms` detect + `1.0 ms`/crop + ~150 ms network/DB ingress assuming 4K 4-tile YuNet pass vs single-pass).* **Real multi-student HTTP/4K load tests remain `VERIFY_REQUIRED` on target VPS.**

| Scenario | Est. Faces / Sweeps | Primary Bottleneck | Est. Worker Compute (CPU VPS, 4 vCPU) | Est. End-to-End Turnaround (incl. 4G upload + DB + Cloudinary) |
| :--- | :--- | :--- | :--- | :--- |
| **1 Student (Enrollment / Single)** | 1 face, 1 photo | Upload RTT + Cloudinary | ~35–50 ms | ~0.8–1.5 s |
| **10 Students (Lab)** | 10 faces, 1–2 photos | Tiled YuNet + upload | ~150–250 ms | ~1.5–3.0 s |
| **30 Students (Small Class)** | 30 faces, 2 photos | 4K Tiled YuNet (5–9 tiles) | ~400–800 ms | ~2.5–5.0 s |
| **60 Students (Standard Hall)** | 60 faces, 3 photos | Tiled YuNet + 60 crops + PAD | ~1.0–2.0 s | ~4.0–8.0 s |
| **100 Students (Large Amphitheater)** | 100 faces, 4 photos | Tiling + Worker CPU contention | ~2.5–4.5 s | ~7.0–14.0 s |
| **5 Simultaneous Classrooms** | 5x60 faces = 300 faces | Single-worker queue depth (backlog) | ~8–12 s (1 worker); **~2.5 s** (3–4 workers) | Queueing wait unless scaled horizontally |

---

## 4. High-ROI Optimization Plan (No Language Rewrite Required)

1. **Fix `health.py:85-86` (`PERF-06`) immediately**: Cache singleton `DetectorAdapter` and `RecognizerAdapter` health check state or check SHA-256 once at startup instead of reading 37 MB ONNX files from disk on every 15s readiness check.
2. **Replace Python gallery loops with NumPy matrix dot product** (`query_mat @ gallery_mat.T`): Reduces 1:N search for 100 students across 50 faces to `< 0.1 ms`.
3. **Run ONNX recognition crops in a Dart `Isolate`** (`compute` / background isolate) on mobile so 15+ faces never block the Flutter UI frame rate (60/120 Hz).
4. **Add `asyncpg` or proper sync `def` threadpool separation** on upload routes and **never** inject `get_db` into `StreamingResponse`.
5. **Do NOT assume Rust accelerates neural inference**: 90%+ of worker compute time is spent inside C++ `cv::dnn` / `libonnxruntime.so`. Scaling worker CPU threads and adding tiled batch inference yields 3–5x higher throughput than rewriting FastAPI HTTP routing in Rust.
