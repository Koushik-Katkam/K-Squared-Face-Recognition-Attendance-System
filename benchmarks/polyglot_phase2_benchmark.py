#!/usr/bin/env python3
"""
Phase 2 — Equivalent-Workload Benchmark: NumPy BLAS (production baseline) vs
Experimental Zero-Copy Rust NumPy Batched Search (`k2_core_py.py_search_exact_roster_batch_numpy`).

Measures ALL conversion costs (including non-contiguous -> C-contiguous copies),
p50, p95, Python heap peak allocation (`tracemalloc`), and numerical parity.
"""

from __future__ import annotations

import json
import math
import time
import tracemalloc
from typing import Any, Callable

import numpy as np


def _numpy_search_batch(queries: np.ndarray, gallery: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    sims = queries @ gallery.T
    if gallery.shape[0] == 1:
        idx = np.zeros(queries.shape[0], dtype=np.int64)
        top1 = sims[:, 0]
        return idx, top1, top1.copy()
    idx = np.argmax(sims, axis=1)
    top1 = sims[np.arange(queries.shape[0]), idx]
    part = np.partition(sims, -2, axis=1)
    margin = top1 - part[:, -2]
    return idx, top1, margin


def _measure(fn: Callable[[], object], *, warmup: int = 5, iters: int = 50) -> dict[str, float]:
    for _ in range(warmup):
        fn()
    samples = np.empty(iters, dtype=np.float64)
    for i in range(iters):
        t0 = time.perf_counter()
        fn()
        samples[i] = (time.perf_counter() - t0) * 1000.0
    tracemalloc.start()
    fn()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "p50_ms": round(float(np.percentile(samples, 50)), 4),
        "p95_ms": round(float(np.percentile(samples, 95)), 4),
        "py_peak_bytes": int(peak),
    }


def _py_reconcile(candidates: list[tuple[str, float, int, int]], min_score: float) -> list[tuple[str, float, int, int]]:
    if not math.isfinite(min_score):
        return []
    filtered = [c for c in candidates if math.isfinite(c[1]) and c[1] >= min_score and c[0]]
    filtered.sort(key=lambda c: (-c[1], c[2], c[3], c[0]))
    seen_s: set[str] = set()
    seen_f: set[tuple[int, int]] = set()
    out: list[tuple[str, float, int, int]] = []
    for c in filtered:
        fk = (c[2], c[3])
        if c[0] in seen_s or fk in seen_f:
            continue
        seen_s.add(c[0])
        seen_f.add(fk)
        out.append(c)
    return out


def main() -> None:
    import k2_core_py  # type: ignore[import-not-found]

    rng = np.random.default_rng(42)
    dim = 128
    search_rows: list[dict[str, Any]] = []

    for q_count in (1, 20):
        queries = rng.standard_normal((q_count, dim)).astype(np.float32)
        queries /= np.linalg.norm(queries, axis=1, keepdims=True)
        queries_f = np.asfortranarray(queries)

        for n in (60, 300, 1000, 5000, 20000):
            gallery = rng.standard_normal((n, dim)).astype(np.float32)
            gallery /= np.linalg.norm(gallery, axis=1, keepdims=True)
            gallery_f = np.asfortranarray(gallery)

            iters = 100 if n <= 5000 else 30
            np_stats = _measure(lambda: _numpy_search_batch(queries, gallery), warmup=5, iters=iters)
            rs_zc_stats = _measure(
                lambda: k2_core_py.py_search_exact_roster_batch_numpy(queries, gallery),
                warmup=5,
                iters=iters,
            )
            rs_copy_stats = _measure(
                lambda: k2_core_py.py_search_exact_roster_batch_numpy(
                    np.ascontiguousarray(queries_f, dtype=np.float32),
                    np.ascontiguousarray(gallery_f, dtype=np.float32),
                ),
                warmup=5,
                iters=iters,
            )

            # Numerical parity verification
            np_idx, np_score, np_margin = _numpy_search_batch(queries, gallery)
            rs_idx, rs_score, rs_margin = k2_core_py.py_search_exact_roster_batch_numpy(queries, gallery)
            idx_mismatch = int(np.sum(np_idx != np.asarray(rs_idx, dtype=np.int64)))
            max_score_err = float(np.max(np.abs(np_score - rs_score)))
            max_margin_err = float(np.max(np.abs(np_margin - rs_margin)))

            # Verify non-contiguous input fails closed without silent UB
            rejected_non_contig = False
            try:
                _ = k2_core_py.py_search_exact_roster_batch_numpy(queries_f, gallery_f)
            except ValueError:
                rejected_non_contig = True

            search_rows.append({
                "q_count": q_count,
                "roster_n": n,
                "dim": dim,
                "numpy_blas": np_stats,
                "rust_zerocopy": rs_zc_stats,
                "rust_with_contig_copy": rs_copy_stats,
                "parity": {
                    "top1_index_mismatches": idx_mismatch,
                    "max_abs_score_err": round(max_score_err, 8),
                    "max_abs_margin_err": round(max_margin_err, 8),
                    "non_contiguous_rejected": rejected_non_contig,
                },
            })

    reconcile_rows: list[dict[str, Any]] = []
    for count in (63, 64, 65, 400):
        cands = [
            (f"S{i % 60:03d}", float(rng.uniform(0.2, 0.99)), i // 40, i % 40)
            for i in range(count)
        ]
        py_stats = _measure(lambda: _py_reconcile(cands, 0.5), warmup=10, iters=200)
        rs_stats = _measure(lambda: k2_core_py.py_reconcile_candidates(cands, 0.5), warmup=10, iters=200)
        py_out = _py_reconcile(cands, 0.5)
        rs_out = k2_core_py.py_reconcile_candidates(cands, 0.5)
        parity_ok = len(py_out) == len(rs_out) and all(
            p[0] == r[0] and p[2] == r[2] and p[3] == r[3] and abs(p[1] - r[1]) < 1e-6
            for p, r in zip(py_out, rs_out)
        )
        reconcile_rows.append({
            "candidates": count,
            "python": py_stats,
            "rust_pyo3": rs_stats,
            "speedup_p50": round(py_stats["p50_ms"] / max(rs_stats["p50_ms"], 1e-9), 2),
            "parity_ok": parity_ok,
        })

    print(json.dumps({"cosine_search": search_rows, "reconciliation": reconcile_rows}, indent=2))


if __name__ == "__main__":
    main()
