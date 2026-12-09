# K^2 FRS Local Performance Benchmarks

> **V8 Local Benchmark Snapshot (`feat/v8-production-upgrade`):** CPU ONNX / NumPy / Rust benchmark measurements evaluated against local-only untracked `ICFD_Samples` fixtures (`main` @ `89d1476` preserves vectorized NumPy `search_exact_roster`).

- **Snapshot Branch**: `feat/v8-production-upgrade`
- **Environment**: Windows x86_64 host, Python 3.12, NumPy, ONNX Runtime CPU (`CPUExecutionProvider`), Rust `rustc` / `cargo 1.100.0` (isolated benchmark crate only)
- **Constraint Compliance**: Zero synthetic/random accuracy claims; ONNX accuracy numbers measured exclusively against real images in `ICFD_Samples` (no fabricated recognition) and negative control blank frames.

## 1. Exact 1:N Cosine Retrieval (`dim=128`, 20 Queries)

Measured on the same Windows host across identical query/gallery dimensions (`dim = 128`, `20` probe queries per gallery size `N`):

| Gallery Size (`N`) | Pure-Python Loop (`BEFORE`, total / avg per query) | Vectorized NumPy `RecognizerAdapter` (`AFTER`, total / avg per query) | NumPy Speedup vs Python | Isolated Rust `--release` Benchmark (total) | Rust Speedup vs Python Loop |
| :---: | :---: | :---: | :---: | :---: | :---: |
| `50` | `10.649 ms` (`0.532 ms/q`) | `4.821 ms` (`0.241 ms/q`) | `2.21x` | `0.0407 ms` | ~`261.6x` |
| `200` | `45.398 ms` (`2.270 ms/q`) | `10.927 ms` (`0.546 ms/q`) | `4.15x` | `0.1626 ms` | ~`279.2x` |
| `1000` | `205.340 ms` (`10.267 ms/q`) | `54.206 ms` (`2.710 ms/q`) | `3.79x` | `0.9417 ms` | ~`218.1x` |
| `5000` | `946.546 ms` (`47.327 ms/q`) | `365.142 ms` (`18.257 ms/q`) | `2.59x` | `3.8818 ms` | ~`243.8x` |

### Implementation & Reproducibility References

- Production vectorized matcher: [`search_exact_roster`](file:///d:/k%5E2/backend/app/worker/adapters/recognizer_adapter.py#L265-L315) computes unit matrix multiplication `(gallery_mat / safe_norms) @ q_unit` followed by linear-time `np.argpartition(sims, -2)` top-2 margin selection.
- Isolated Rust benchmark crate (zero production backend code rewritten): [`main.rs`](file:///d:/k%5E2/benchmarks/rust_cosine_bench/src/main.rs#L1-L75), [`Cargo.toml`](file:///d:/k%5E2/benchmarks/rust_cosine_bench/Cargo.toml).

## 2. Real ONNX Detection & Recognition Pipeline (`ICFD_Samples`)

Evaluated end-to-end with ONNX Runtime CPU execution provider (`YuNet` detector + `SFace` recognizer) on authorized `ICFD_Samples` (`10` enrolled gallery IDs, `30` probe images) plus a `640x480` blank negative-control image:

| Model Artifact | SHA-256 Prefix | Avg Detection Latency (`ms`) | Avg Recognition Latency (`ms`) | TP | FP | Unmatched | Mean TP Cosine Similarity | Blank `640x480` Control |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Stock `face_recognition_sface_2021dec.onnx` | `0ba9fbfa01b5` | `5.08` | `8.14` | `9` | `1` | `20` | `0.5888` | `0` faces |
| Fine-Tuned `kucet_frs_sface_finetuned.onnx` | `e1bf5e2fd83a` | `5.44` | `4.61` | `28` | `2` | `0` | `0.9335` | `0` faces |

- Initial ONNX session init log noise was eliminated by setting `sess_opts.log_severity_level = 3` in [`recognizer_adapter.py`](file:///d:/k%5E2/backend/app/worker/adapters/recognizer_adapter.py).

## 3. Admin Console Build Performance (`Next.js 16.4.6` Turbopack)

Measured from `npm run build` in `apps/admin_console` after splitting `lib/api.ts` into domain modules and adding `export const dynamic = "force-dynamic"` to the 6 SSR pages:

- Turbopack compilation: `840 ms`
- TypeScript check during build: `636 ms`
- Page generation across `15` workers (`17/17` static + dynamic routes): `1364 ms`

## 4. Architecture Decision on Rust Migration

Per [`05_RUST_MIGRATION_FEASIBILITY.md`](file:///d:/k%5E2/docs/audit/05_RUST_MIGRATION_FEASIBILITY.md) and the empirical measurements above:

1. Vectorizing Python matching reduced `N = 1000` roster matching from `10.267 ms` to `2.710 ms` per query — now ~`4x–5x` faster than the ONNX YuNet+SFace inference pass itself (`10.05 ms` to `13.22 ms` per probe).
2. No production FastAPI or ONNX worker code was rewritten to Rust (`benchmarks/rust_cosine_bench` remains strictly isolated as proof of feasibility).
3. Rust migration via PyO3/FFI or a standalone matching service only becomes justified if single-sweep candidate pools exceed several thousand vectors under tight concurrency SLOs.
