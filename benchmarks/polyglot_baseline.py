#!/usr/bin/env python3
"""
Phase 0 — Reproducible Polyglot Baseline Profiler (Python / NumPy vs optional Rust k2_core_py).
Measures exact end-to-end times INCLUDING boundary conversion overhead — never micro-kernels alone.
"""

from __future__ import annotations

import json
import math
import time
from typing import Any

import numpy as np


def py_fuse_scores(score_a: float, score_b: float, weight_a: float, weight_b: float) -> float:
    if not all(math.isfinite(x) for x in (score_a, score_b, weight_a, weight_b)):
        raise ValueError("non-finite fusion input")
    if weight_a < 0.0 or weight_b < 0.0:
        raise ValueError("negative fusion weight")
    w_sum = weight_a + weight_b
    if w_sum <= 0.0:
        raise ValueError("fusion weights must sum to a positive value")
    return max(-1.0, min(1.0, (score_a * weight_a + score_b * weight_b) / w_sum))


def py_reconcile(candidates: list[tuple[str, float, int, int]], min_score: float) -> list[tuple[str, float, int, int]]:
    if not math.isfinite(min_score):
        return []
    filtered = [c for c in candidates if math.isfinite(c[1]) and c[1] >= min_score and c[0]]
    filtered.sort(key=lambda c: (-c[1], c[2], c[3], c[0]))
    seen_students: set[str] = set()
    seen_faces: set[tuple[int, int]] = set()
    out: list[tuple[str, float, int, int]] = []
    for c in filtered:
        fk = (c[2], c[3])
        if c[0] in seen_students or fk in seen_faces:
            continue
        seen_students.add(c[0])
        seen_faces.add(fk)
        out.append(c)
    return out


def main() -> None:
    try:
        import k2_core_py  # type: ignore[import-not-found]
        has_rust = True
    except ImportError:
        k2_core_py = None
        has_rust = False

    rng = np.random.default_rng(42)
    dim = 128
    q_count = 20
    queries = rng.standard_normal((q_count, dim)).astype(np.float32)
    queries /= np.linalg.norm(queries, axis=1, keepdims=True)

    rows: list[dict[str, Any]] = []
    for n in (60, 300, 1000, 5000, 20000):
        gallery = rng.standard_normal((n, dim)).astype(np.float32)
        gallery /= np.linalg.norm(gallery, axis=1, keepdims=True)

        # Warm NumPy BLAS
        _ = queries @ gallery.T
        t0 = time.perf_counter()
        iters = 100 if n <= 5000 else 25
        for _ in range(iters):
            sims = queries @ gallery.T
            _ = np.argmax(sims, axis=1)
        np_ms = (time.perf_counter() - t0) * 1000.0 / iters

        entry: dict[str, Any] = {
            "roster_n": n,
            "queries": q_count,
            "numpy_blas_ms_total": round(np_ms, 4),
            "rust_pyo3_available": has_rust,
        }
        if has_rust:
            g_flat = gallery.reshape(-1).tolist()
            q_lists = [q.tolist() for q in queries]
            t1 = time.perf_counter()
            r_iters = 50 if n <= 5000 else 10
            for _ in range(r_iters):
                for q in q_lists:
                    _ = k2_core_py.py_search_exact_roster(q, g_flat, n, dim)
            entry["rust_pyo3_ms_excl_pylist_conv"] = round((time.perf_counter() - t1) * 1000.0 / r_iters, 4)

            t2 = time.perf_counter()
            for _ in range(r_iters):
                gf = gallery.reshape(-1).tolist()
                for q in queries:
                    _ = k2_core_py.py_search_exact_roster(q.tolist(), gf, n, dim)
            entry["rust_pyo3_ms_incl_list_conv"] = round((time.perf_counter() - t2) * 1000.0 / r_iters, 4)
        rows.append(entry)

    # Multi-photo reconciliation benchmark (400 candidate detections)
    cands = [
        (f"S{i % 60:03d}", float(rng.uniform(0.2, 0.99)), i // 40, i % 40)
        for i in range(400)
    ]
    t0 = time.perf_counter()
    for _ in range(500):
        _ = py_reconcile(cands, 0.5)
    py_rec_ms = (time.perf_counter() - t0) * 1000.0 / 500.0
    rec_report: dict[str, Any] = {"candidates": 400, "python_reconcile_ms": round(py_rec_ms, 4)}
    if has_rust:
        t1 = time.perf_counter()
        for _ in range(500):
            _ = k2_core_py.py_reconcile_candidates(cands, 0.5)
        rec_report["rust_pyo3_reconcile_ms"] = round((time.perf_counter() - t1) * 1000.0 / 500.0, 4)

    print(json.dumps({"cosine_search": rows, "reconciliation": rec_report}, indent=2))


if __name__ == "__main__":
    main()
