# K² Native Core (`k2_core`) — Polyglot Phase 0 / 1 / 2

Pure safe Rust (`#![forbid(unsafe_code)]`) decision core for K²-FRS with zero network, database, or platform I/O dependencies, exposed to Python via PyO3 (`k2_core_py`).

## Modules (`crates/k2_core_lib/src/`)

- `embedding.rs` — Strict unit L2-norm, finite-element, and dimension validation.
- `fusion.rs` — Deterministic dual-model score fusion clamped to `[-1.0, 1.0]`.
- `reconcile.rs` — Deterministic multi-photo reconciliation (`select_unique_linear` for `<= 64`, `select_unique_btree` for `> 64`; exact equivalence verified at `[0, 1, 2, 62, 63, 64, 65, 66, 128]` and via `proptest`).
- `timetable.rs` — Pure half-open `[start_min, end_min)` timetable overlap and conflict detection.
- `search.rs` — Reference single and experimental batched cosine similarity search (`dot_f32` 4-way unrolled).

## Phase 2 Benchmark (`benchmarks/polyglot_phase2_benchmark.py`)

Environment: Windows 11, CPython 3.12.10, `k2_core_py 0.1.0` (`--release` wheel via `maturin 1.16.0`, `numpy = "0.24"`), `dim=128`, `f32`, C-contiguous guard enforced.

### Production baseline (NumPy BLAS) vs Experimental zero-copy Rust NumPy batched search

| `q_count` | Roster `N` | NumPy BLAS p50 / p95 (ms) | Rust zero-copy p50 / p95 (ms) | Rust + contig copy p50 / p95 (ms) | Py peak bytes (NP / RS-zc / RS-copy) | Top-1 mismatch / max score err |
| ---: | ---: | :---: | :---: | :---: | :---: | :---: |
| 1 | 60 | 0.0175 / 0.0194 | **0.0053 / 0.0054** | 0.0124 / 0.0126 | 3,876 / 432 / 31,248 | 0 / `1e-8` |
| 1 | 300 | 0.0222 / 0.0265 | **0.0172 / 0.0175** | 0.0433 / 0.0536 | 5,756 / 432 / 154,128 | 0 / `3e-8` |
| 1 | 1,000 | **0.0335 / 0.0501** | 0.0521 / 0.0524 | 0.1364 / 0.1584 | 11,356 / 432 / 512,528 | 0 / `3e-8` |
| 1 | 5,000 | 0.1945 / 1.3913 | **0.1172 / 0.1921** | 1.1160 / 3.3093 | 43,356 / 432 / 2,560,528 | 0 / `3e-8` |
| 1 | 20,000 | **0.1935 / 0.6058** | 0.8289 / 2.7143 | 5.7097 / 8.3498 | 163,356 / 432 / 10,240,528 | 0 / `0.0` |
| 20 | 60 | **0.0372 / 0.1254** | 0.0632 / 0.0659 | 0.0734 / 0.0804 | 13,184 / 432 / 41,584 | 0 / `7e-8` |
| 20 | 300 | 0.1443 / 3.6898 | **0.1408 / 0.4261** | 0.1629 / 0.3647 | 51,584 / 432 / 164,464 | 0 / `7e-8` |
| 20 | 1,000 | 2.8265 / 6.4684 | **1.0105 / 1.6291** | 1.1100 / 1.9097 | 163,584 / 432 / 522,864 | 0 / `9e-8` |
| 20 | 5,000 | **4.6101** / 12.9999 | 5.2987 / **5.9807** | 6.4521 / 10.4613 | 803,584 / 432 / 2,570,864 | 0 / `1.5e-7` |
| 20 | 20,000 | **6.8530 / 13.9607** | 24.1525 / 26.1885 | 26.5715 / 27.5725 | 3,203,584 / 432 / 10,250,864 | 0 / `1.2e-7` |

**Decision:** Retain **NumPy BLAS** as the production cosine-search baseline (especially for large rosters `N >= 5,000` where SIMD/BLAS matrix-multiply dominates). Zero-copy Rust NumPy (`432 B` Python heap peak vs up to `3.2 MB` for NumPy's temporary similarity matrix) is kept as an experimental module; note that Fortran/non-C-contiguous arrays are explicitly rejected with `ValueError` after catching that `rust-numpy 0.24`'s `as_slice()` alone accepted F-order arrays.

### Phase 3 GIL Mutation-Safety & Controlled-Thread Randomized Benchmark (`benchmarks/polyglot_phase3_benchmark.py`)

- **Buffer-ownership contract (experimental only — NOT for production):**
  - **Neither `flags.writeable == False` nor holding the GIL alone guarantees immutable backing storage** (external non-Python writers such as `mmap`, `multiprocessing.shared_memory`, DMA, or GIL-releasing C/C++/CUDA threads can mutate memory concurrently).
  - `copy_if_writable=True` (default): always snapshots both input arrays into private Rust-owned `Vec<f32>` buffers before releasing the GIL (`py.allow_threads`), eliminating Python-side and post-snapshot aliasing races. Callers must still ensure no concurrent non-Python writer mutates the input buffers during the snapshot copy itself.
  - `copy_if_writable=False`: experimental borrowed-slice mode (does not call `py.allow_threads`). Because holding the GIL alone does not guarantee immutability, callers must independently ensure no concurrent writer mutates the backing buffers for the entire call.
  - `strict_readonly=True`: additionally rejects writeable views, read-only views backed by a writeable NumPy `.base` chain (bounded to 16 hops), and opaque non-ndarray backing objects. This enforces Python/NumPy-tracked writability only and is not a proof against foreign mutators.
- **Memory accounting separation:** `python_tracemalloc_peak_bytes` captures Python heap allocations **only** and is blind to Rust global-allocator `Vec<f32>` buffers and NumPy/OpenBLAS native heaps. The Phase 3 benchmark therefore reports `native_estimated_alloc` separately (`10,250,560` B Rust snapshot at `20 × 20,000 × 128` vs `1,190` B `tracemalloc`) alongside OS page-granular `rss_delta_bytes` / `peak_rss_bytes`.
- **Controlled-thread finding (`OPENBLAS_NUM_THREADS=1`, `MKL_NUM_THREADS=1`, `OMP_NUM_THREADS=1`, `NUMEXPR_NUM_THREADS=1`, randomized execution order, idle baseline):**
  - `20 × 300`: NumPy BLAS **`0.0431 / 0.0475 ms`** vs Rust read-only `0.1387 / 0.1470 ms` (`3.2×` faster in NumPy; `51,752 B` vs `578 B` Py heap).
  - `20 × 1,000`: NumPy BLAS **`0.1279 / 0.2367 ms`** vs Rust read-only `0.4617 / 0.5167 ms` (`3.6×` faster in NumPy; `163,752 B` vs `624 B` Py heap).
  - `20 × 5,000`: NumPy BLAS **`0.8386 / 1.1507 ms`** vs Rust read-only `2.3650 / 2.5829 ms` (`2.8×` faster in NumPy; `803,752 B` vs `574 B` Py heap).
  - `20 × 20,000`: NumPy BLAS **`3.3889 / 4.3624 ms`** vs Rust read-only `10.4318 / 12.9305 ms` (`3.1×` faster in NumPy; `3.2 MB` vs `528 B` Py heap).
  - Uncontrolled default OpenBLAS threads caused `20 × 20,000` p95 tail spikes (`28.76 ms` vs `4.36 ms` single-threaded). Keep **NumPy BLAS** as production baseline.

### Multi-photo reconciliation (63 / 64 / 65 / 400 candidates)

| Candidates | Python p50 / p95 (ms) | Rust PyO3 p50 / p95 (ms) | Speedup (p50) | Py peak bytes (Py / Rs) | Parity |
| ---: | :---: | :---: | ---: | :---: | :---: |
| 63 | 0.0215 / 0.0217 | **0.0161 / 0.0175** | **1.34×** | 5,696 / 2,067 | exact |
| 64 | 0.0195 / 0.0197 | **0.0152 / 0.0171** | **1.28×** | 5,600 / 1,802 | exact |
| 65 | 0.0172 / 0.0177 | **0.0133 / 0.0150** | **1.29×** | 5,536 / 1,484 | exact |
| 400 | 0.1206 / 0.1360 | **0.0775 / 0.0914** | **1.56×** | 9,008 / 3,180 | exact |

## Whole-Application Profile (`benchmarks/app_profile_summary.py`)

| Stage | Backend | p50 (ms) | p95 (ms) | Migration Decision |
| --- | --- | ---: | ---: | --- |
| `cv2_jpeg_decode_1080p` | OpenCV 5.0.0 (`libjpeg`) | **25.4024** | 30.0391 | Defer C++ wrapper (already native C++) |
| `cv2_resize_1080p_to_640x360` | OpenCV 5.0.0 | 0.4514 | 0.6585 | Defer C++ wrapper (already native C++) |
| `numpy_blas_search_20x300x128` | NumPy BLAS | 0.1456 | 5.0165 | Retain NumPy BLAS |
| `cv2_crop_norm_112x112_rgb` | OpenCV 5.0.0 + NumPy | 0.0992 | 0.1813 | Defer C++ wrapper |
| `reconcile_400_rust_pyo3` | Rust `k2_core_py` | 0.0752 | 0.0887 | Keep Rust `k2_core_py` |
| `json_dumps_60_records` | CPython C `_json` | 0.0551 | 0.0662 | Defer Go (C `_json` sub-0.1 ms) |
| `timetable_conflicts_40_rust_pyo3` | Rust `k2_core_py` | 0.0098 | 0.0109 | Keep Rust `k2_core_py` |

No Go or custom C++ migration was performed in Phase 2 because measured CPU bottlenecks are already inside native libraries (`libjpeg`, OpenCV 5.0.0, ONNX Runtime 1.31.0, NumPy BLAS, CPython `_json`).

## Verification

- **Rust unit + `proptest` (WSL2 Ubuntu):** `9/9` unit tests (`0.00s`) + `8/8` `proptest` suites (`250` cases each, `0.41s`), covering empty inputs, malformed gallery shape when `q_count == 0`, non-finite similarity margin overflow (`±f32::MAX`), duplicates, `NaN`/`±Inf`, malformed IDs/intervals, batched-vs-single exact bitwise parity, and exact parity across `[0, 1, 2, 62, 63, 64, 65, 66, 128]`.
  - *Toolchain note:* On Windows `x86_64-pc-windows-gnu`, `proptest 1.12` pulls in `getrandom 0.4` which requires `dlltool.exe`. Run `cargo test --manifest-path native/k2_core/Cargo.toml -p k2_core_lib` on Linux/WSL2 or MSVC.
- **Hypothesis + Python-vs-Rust differential parity:** `10 passed in 2.10s` with `K2_REQUIRE_POLYGLOT_DEPS=1` (`skipped=0`, enforcing hard failures when `hypothesis`, `numpy`, or `k2_core_py` is missing). Includes C-contiguous & alignment guards, read-only views over writable `.base` chains, empty-query gallery validation, margin-overflow fail-closed checks, 62–66 boundary parity, and RSS/native-allocation helper checks.
- **Kani bounded model checking (`kani-verifier 0.68.0` / `CBMC 6.11.0`):** `9/9` harnesses verified (`0` failures), including empty-query malformed-gallery rejection (`0/503`), bounded-finite `3×2` top-1 bounds & non-negative margin (`0/229`), and full-finite-`f32` margin overflow guard (`0/196`).
- **Dedicated CI workflow:** `.github/workflows/polyglot-rust-ci.yml` runs Rust unit tests, `proptest`, Kani `0.68.0`, PyO3 wheel build, and strict zero-skip Python differential tests (`K2_REQUIRE_POLYGLOT_DEPS=1` + JUnit XML check).
- **Experimental Rattle specs:** Isolated under `research/experimental_rattle_verification/` (not in runtime or CI; upstream `anthropics/rattle` needs ~32 GB RAM / 4–6 hr bootstrap on Linux x86-64 AVX2 vs `7.6 GiB` WSL2 RAM).
