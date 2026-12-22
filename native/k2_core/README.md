# K² Native Core (`k2_core`) — Polyglot Phase 0 + Phase 1

Pure safe Rust (`#![forbid(unsafe_code)]`) decision core for K²-FRS with zero network, database, or platform I/O dependencies, exposed to Python via PyO3 (`k2_core_py`).

## Modules (`crates/k2_core_lib/src/`)

- `embedding.rs` — Strict unit L2-norm, finite-element, and dimension validation.
- `fusion.rs` — Deterministic dual-model score fusion clamped to `[-1.0, 1.0]`.
- `reconcile.rs` — Deterministic multi-photo reconciliation (`select_unique_indices` uses an L1-friendly linear scan for `<= 64` candidates and `BTreeSet` for larger batches; zero duplicate student IDs or `(photo_index, face_index)` assignments).
- `timetable.rs` — Pure half-open `[start_min, end_min)` timetable overlap and conflict detection.
- `search.rs` — Reference cosine similarity search (retained for benchmarking only; see below).

## Measured Local Benchmark (`benchmarks/polyglot_baseline.py`)

Environment: Windows 11, CPython 3.12.10, `k2_core_py 0.1.0` (`--release` wheel built via `maturin 1.16.0`), `dim=128`, `f32`, 20 queries.

### Cosine similarity search (20 queries × roster `N`)

| Roster `N` | NumPy BLAS (ms) | Rust PyO3 excl. list conv (ms) | Rust PyO3 incl. list conv (ms) |
| ---: | ---: | ---: | ---: |
| 60 | 0.0096 | 0.7220 | 0.7826 |
| 300 | 0.0646 | 4.0524 | 3.8638 |
| 1,000 | 0.2616 | 11.7542 | 14.4896 |
| 5,000 | 0.5051 | 89.5895 | 94.1091 |
| 20,000 | 1.4923 | 380.9557 | 392.7713 |

**Decision:** Keep NumPy BLAS for matrix cosine similarity search. Passing per-query Python lists across PyO3 is ~70×–255× slower than zero-copy NumPy `queries @ gallery.T`.

### Multi-photo reconciliation (400 candidates)

| Implementation | Time (ms) | Speedup |
| --- | ---: | ---: |
| Python reference | 0.1240 | 1.00× |
| Rust PyO3 (`k2_core_py`) | 0.0445 | **2.79×** |

**Decision:** Rust `k2_core_py` wins clearly on discrete multi-photo reconciliation, strict validation, score fusion, and timetable conflict checks, and can be formally bounded-checked with Kani.

## Verification

### Unit tests (Windows or Linux)
```powershell
cargo test --manifest-path native/k2_core/Cargo.toml -p k2_core_lib
```

### Hypothesis property tests + Python-vs-Rust differential parity
```powershell
pytest scripts/tests/test_k2_polyglot_hypothesis.py -v
```

### Kani bounded model checking (WSL2 / Linux x86_64)
Verified with `kani-verifier 0.68.0` / `CBMC 6.11.0`:
- `proof_validate_rejects_wrong_dim_without_panic` — 0 of 85 failed (`0.04s`)
- `proof_validate_rejects_non_finite` — 0 of 85 failed (`0.64s`)
- `proof_fuse_scores_always_finite_and_bounded` — 0 of 11 failed (`1.01s`)
- `proof_overlap_is_symmetric_and_respects_half_open_boundary` — 0 of 247 failed (`0.49s`)
- `proof_eligibility_rejects_non_finite_or_below_threshold` — 0 of 4 failed (`0.05s`)
- `proof_no_duplicate_student_or_face_for_three_candidates` — 0 of 2,761 failed (`21.57s`)

```bash
cd native/k2_core/crates/k2_core_lib
CARGO_TARGET_DIR=/tmp/k2_core_kani cargo kani --default-unwind 8
```

## Experimental Rattle Specs

Isolated specifications live in `research/experimental_rattle_verification/` and are **not** part of runtime or CI. Upstream `anthropics/rattle` is an unmaintained research preview requiring ~32 GB RAM and a 4–6 hour source bootstrap on Linux x86-64 AVX2, so local formal proofs run via Kani + Hypothesis instead.
