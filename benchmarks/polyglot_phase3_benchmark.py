#!/usr/bin/env python3
"""
Phase 3 — Controlled-Thread, Randomized-Order, Native-Memory Polyglot Benchmark.
Eliminates cache/ordering bias by shuffling execution order across rounds, records
active BLAS/OpenMP thread environment variables, and explicitly distinguishes:
- `python_tracemalloc_peak_bytes`: Python heap only (blind to Rust/OpenBLAS native heaps)
- `native_estimated_alloc_bytes`: deterministic estimate of known native C/Rust allocations
- `rss_delta_bytes` / `peak_rss_bytes`: OS working-set delta and lifetime peak RSS
NumPy BLAS remains the production cosine similarity baseline.
"""

from __future__ import annotations

import ctypes
import json
import os
import random
import sys
import time
import tracemalloc
from typing import Any, Callable

import numpy as np


def _get_process_rss_bytes() -> int | None:
    try:
        import psutil  # type: ignore[import-not-found]

        return int(psutil.Process().memory_info().rss)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi = ctypes.windll.psapi
            psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), ctypes.c_ulong]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return int(pmc.WorkingSetSize)
        except Exception:
            return None
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/self/statm", encoding="utf-8") as fh:
                resident_pages = int(fh.read().split()[1])
            return resident_pages * int(os.sysconf("SC_PAGE_SIZE"))
        except Exception:
            return None
    return None


def _get_peak_rss_bytes() -> int | None:
    """Return OS lifetime peak RSS separately from current RSS."""
    try:
        import resource

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(rss * (1 if sys.platform == "darwin" else 1024))
    except Exception:
        return None


def _numpy_search_batch(queries: np.ndarray, gallery: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    sims = queries @ gallery.T
    idx = np.argmax(sims, axis=1)
    top1 = sims[np.arange(queries.shape[0]), idx]
    margin = top1 - np.partition(sims, -2, axis=1)[:, -2]
    return idx, top1, margin


def _estimate_native_alloc_bytes(variant_name: str, q_count: int, n: int, dim: int) -> dict[str, int | str]:
    """Deterministically account for known native (non-tracemalloc) allocations per call."""
    f32_bytes = 4
    usize_bytes = ctypes.sizeof(ctypes.c_size_t)
    output_vecs = q_count * (usize_bytes + f32_bytes + f32_bytes)
    if variant_name == "numpy_blas":
        sims = q_count * n * f32_bytes
        partition_copy = q_count * n * f32_bytes
        return {
            "allocator": "numpy_c_heap_and_blas",
            "input_snapshot_bytes": 0,
            "scratch_or_output_bytes": int(sims + partition_copy),
            "total_estimated_native_bytes": int(sims + partition_copy),
        }
    if variant_name == "rust_snapshot_gil_free":
        snapshots = (q_count * dim + n * dim) * f32_bytes
        return {
            "allocator": "rust_global_allocator",
            "input_snapshot_bytes": int(snapshots),
            "scratch_or_output_bytes": int(output_vecs),
            "total_estimated_native_bytes": int(snapshots + output_vecs),
        }
    if variant_name == "rust_zerocopy_gil_held":
        return {
            "allocator": "rust_global_allocator",
            "input_snapshot_bytes": 0,
            "scratch_or_output_bytes": int(output_vecs),
            "total_estimated_native_bytes": int(output_vecs),
        }
    return {
        "allocator": "unknown",
        "input_snapshot_bytes": 0,
        "scratch_or_output_bytes": 0,
        "total_estimated_native_bytes": 0,
    }


def _bench_variants(
    variants: dict[str, Callable[[], object]],
    *,
    q_count: int,
    n: int,
    dim: int,
    warmup: int = 5,
    rounds: int = 40,
    seed: int = 7,
) -> dict[str, dict[str, Any]]:
    rng = random.Random(seed)
    names = list(variants.keys())
    for name in names:
        for _ in range(warmup):
            variants[name]()

    timings: dict[str, list[float]] = {k: [] for k in names}
    for _ in range(rounds):
        order = names[:]
        rng.shuffle(order)
        for name in order:
            t0 = time.perf_counter()
            variants[name]()
            timings[name].append((time.perf_counter() - t0) * 1000.0)

    out: dict[str, dict[str, Any]] = {}
    for name in names:
        arr = np.asarray(timings[name], dtype=np.float64)
        rss_before = _get_process_rss_bytes()
        tracemalloc.start()
        variants[name]()
        _, py_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        rss_after = _get_process_rss_bytes()
        out[name] = {
            "p50_ms": round(float(np.percentile(arr, 50)), 4),
            "p95_ms": round(float(np.percentile(arr, 95)), 4),
            "python_tracemalloc_peak_bytes": int(py_peak),
            "native_estimated_alloc": _estimate_native_alloc_bytes(name, q_count, n, dim),
            "rss_delta_bytes": (rss_after - rss_before) if (rss_before is not None and rss_after is not None) else None,
        }
    return out


def main() -> None:
    import k2_core_py  # type: ignore[import-not-found]

    thread_env = {
        k: os.environ.get(k, "unset")
        for k in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "NUMEXPR_NUM_THREADS")
    }
    rng = np.random.default_rng(42)
    dim = 128
    rows: list[dict[str, Any]] = []

    for q_count, n, rounds in ((1, 300, 80), (20, 300, 60), (20, 1000, 50), (20, 5000, 30), (20, 20000, 20)):
        q_rw = rng.standard_normal((q_count, dim)).astype(np.float32)
        q_rw /= np.linalg.norm(q_rw, axis=1, keepdims=True)
        g_rw = rng.standard_normal((n, dim)).astype(np.float32)
        g_rw /= np.linalg.norm(g_rw, axis=1, keepdims=True)

        q_ro = q_rw.copy()
        g_ro = g_rw.copy()
        q_ro.setflags(write=False)
        g_ro.setflags(write=False)

        res = _bench_variants(
            {
                "numpy_blas": lambda: _numpy_search_batch(q_ro, g_ro),
                "rust_snapshot_gil_free": lambda: k2_core_py.py_search_exact_roster_batch_numpy(
                    q_ro, g_ro, strict_readonly=True, copy_if_writable=True
                ),
                "rust_zerocopy_gil_held": lambda: k2_core_py.py_search_exact_roster_batch_numpy(
                    q_rw, g_rw, strict_readonly=False, copy_if_writable=False
                ),
            },
            q_count=q_count,
            n=n,
            dim=dim,
            warmup=5,
            rounds=rounds,
        )
        np_idx, np_s, _ = _numpy_search_batch(q_ro, g_ro)
        rs_idx, rs_s, _ = k2_core_py.py_search_exact_roster_batch_numpy(q_ro, g_ro, strict_readonly=True)
        rows.append({
            "q_count": q_count,
            "roster_n": n,
            "dim": dim,
            "results": res,
            "parity_top1_mismatch": int(np.sum(np_idx != np.asarray(rs_idx, dtype=np.int64))),
            "parity_max_score_err": round(float(np.max(np.abs(np_s - rs_s))), 8),
        })

    print(json.dumps({
        "production_baseline": "numpy_blas",
        "thread_env": thread_env,
        "rss_baseline_bytes": _get_process_rss_bytes(),
        "peak_rss_bytes": _get_peak_rss_bytes(),
        "memory_measurement_note": (
            "python_tracemalloc_peak_bytes captures Python heap allocations only and is blind to "
            "Rust global-allocator Vec<f32> buffers and NumPy/OpenBLAS native heaps. "
            "See native_estimated_alloc for deterministic native buffer accounting and "
            "rss_delta_bytes/peak_rss_bytes for OS page-granular process RSS."
        ),
        "results": rows,
    }, indent=2))


if __name__ == "__main__":
    main()
