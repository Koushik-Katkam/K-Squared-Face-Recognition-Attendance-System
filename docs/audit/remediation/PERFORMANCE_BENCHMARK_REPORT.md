# K2 FRS — Performance Benchmark & Size Optimization Report

> **V8 Benchmark Snapshot:** Local-only `ICFD_Samples` (`kaggle/` untracked/gitignored outside GitHub) and APK/Docker measurements from V8 optimization phase (`89d1476` preserves R8, `.dockerignore`, and baked `/app/models`).

## 1. End-to-End Computer Vision Pipeline Stage Latency (`ICFD_Samples`)

Evaluated locally on `kaggle/__pycache__/data/icfd_samples/ICFD_Samples` (`200` Gallery images across `10` identities; `200` Probe images -> `197` detected faces) using strict SHA-256 verified ONNX Runtime / OpenCV adapters (`DetectorAdapter`, `PadAdapter`, `RecognizerAdapter`):

| Pipeline Stage | Mean Latency (ms / face) | Share of Total |
| :--- | ---: | ---: |
| Image Decode & RGB->BGR | 1.46 ms | 6.9% |
| YuNet Face Detection | 1.04 ms | 4.9% |
| PAD Passive Liveness Gate | 0.41 ms | 1.9% |
| **SFace ONNX Embedding Extraction** | **17.93 ms** | **85.0%** |
| Exact Cosine Roster Matching (`search_exact_roster`) | 0.2445 ms | 1.2% |
| **Total End-to-End per Face** | **21.09 ms** | **100.0%** |

- **Top-1 Recognition Accuracy (`ICFD_Samples`)**: `149 / 197` (`75.63%`) across unconstrained probe crops.

## 2. Cosine Matching Scaling Benchmark: Adapter vs Prebuilt NumPy BLAS vs Rust (`--release`)

| Dimension | Roster `N` | `RecognizerAdapter.search_exact_roster` (incl. `dict -> np.ndarray`) | Prebuilt NumPy Matrix (`gal @ q`) | Rust `--release` (`rust_cosine_bench.exe`) |
| :---: | ---: | ---: | ---: | ---: |
| 128-D | 50 | 0.1548 ms/q | 0.0166 ms/q | 0.0021 ms/q |
| 128-D | 200 | 0.4855 ms/q | **0.0035 ms/q** | 0.0077 ms/q |
| 128-D | 1000 | 2.4644 ms/q | **0.0099 ms/q** | 0.0377 ms/q |
| 128-D | 5000 | 15.3902 ms/q | **0.1028 ms/q** | 0.1982 ms/q |
| 256-D | 5000 | 26.7151 ms/q | **0.1534 ms/q** | — |
| 512-D | 5000 | 70.1585 ms/q | **0.5060 ms/q** | — |

## 3. APK & Docker Size Analysis & Optimization

- **Teacher Mobile APK**:
  - Measured build outputs: `app-debug.apk` (`321.69 MB`), `app-arm64-v8a-debug.apk` (`205.55 MB`), `app-release.apk` (`201.88 MB`).
  - Breakdown: `assets/models/` bundles 3 ONNX files totaling `92.77 MB` (`face_recognition_sface_2021dec.onnx` 36.90 MB, `kucet_frs_sface_finetuned.onnx` 42.88 MB, `mobilefacenet_w600k.onnx` 12.99 MB), plus universal multi-ABI native `.so` libraries (`116.14 MB` saved by targeting `arm64-v8a` alone).
  - Applied Gradle optimizations in [`build.gradle.kts`](file:///d:/k%5E2/apps/teacher_mobile/android/app/build.gradle.kts): enabled R8 `isMinifyEnabled = true`, `isShrinkResources = true`, and [`proguard-rules.pro`](file:///d:/k%5E2/apps/teacher_mobile/android/app/proguard-rules.pro). Re-building the release APK locally is blocked until the institutional upload keystore is supplied (`MOB-03`).
- **Backend Docker Images**:
  - Added [`backend/.dockerignore`](file:///d:/k%5E2/backend/.dockerignore) (excluding `tests/`, `scripts/`, `data/`, `.pytest_cache/`, `__pycache__/`, `.env*`, `*.db`) and replaced broad `COPY . .` in [`backend/Dockerfile`](file:///d:/k%5E2/backend/Dockerfile) and [`backend/Dockerfile.worker`](file:///d:/k%5E2/backend/Dockerfile.worker) with explicit `COPY app`, `COPY alembic`, `COPY alembic.ini`.
