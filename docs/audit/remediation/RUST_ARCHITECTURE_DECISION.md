# K2 FRS — Rust Architecture Decision Record

- **Decision**: **Do NOT migrate the FastAPI / Vision Worker backend or matching path to Rust.** Keep [`benchmarks/rust_cosine_bench`](file:///d:/k%5E2/benchmarks/rust_cosine_bench/src/main.rs) solely as a reproducible offline benchmark.
- **Evidence**:
  1. **SFace ONNX inference (`17.93 ms/face`) accounts for `85.0%`** of total per-face CV latency, whereas cosine roster matching (`0.2445 ms`) accounts for `1.2%`. Rewriting cosine matching in Rust yields <1% end-to-end speedup.
  2. **Prebuilt NumPy BLAS (`gal @ q`) beats the compiled Rust scalar loop** at every institutional roster size `N >= 200` (`0.0035 ms` vs `0.0077 ms` at `N=200`; `0.0099 ms` vs `0.0377 ms` at `N=1000`; `0.1028 ms` vs `0.1982 ms` at `N=5000`).
  3. The real Python overhead (`15.39 ms` at `N=5000`) is reconstructing the NumPy array from `dict[str, list[float]]` per query; caching the normalized `float32` NumPy matrix per `CaptureBatch` / `VisionJob` eliminates that overhead completely with zero FFI/PyO3 complexity.
