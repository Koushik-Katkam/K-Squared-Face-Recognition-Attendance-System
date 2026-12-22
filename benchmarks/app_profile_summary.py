#!/usr/bin/env python3
"""
Phase 2 — Whole-Application CPU Stage Profiler.
Profiles representative operations across the K² pipeline on this workstation
to decide objectively whether C++ or Go migrations are justified.
No fabricated numbers: every stage reports measured p50/p95 ms or exact skip reason.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

import numpy as np


def _time_ms(fn: Callable[[], object], *, warmup: int = 3, iters: int = 30) -> dict[str, float]:
    for _ in range(warmup):
        fn()
    arr = np.empty(iters, dtype=np.float64)
    for i in range(iters):
        t0 = time.perf_counter()
        fn()
        arr[i] = (time.perf_counter() - t0) * 1000.0
    return {
        "p50_ms": round(float(np.percentile(arr, 50)), 4),
        "p95_ms": round(float(np.percentile(arr, 95)), 4),
    }


def main() -> None:
    report: dict[str, Any] = {"stages": {}}
    rng = np.random.default_rng(7)

    # 1. Image preprocessing / crop resize (OpenCV native C++ already underneath Python)
    try:
        import cv2

        frame = rng.integers(0, 255, size=(1080, 1920, 3), dtype=np.uint8)
        report["stages"]["cv2_resize_1080p_to_640x360"] = {
            "backend": f"OpenCV {cv2.__version__} (native C++ bindings)",
            **_time_ms(lambda: cv2.resize(frame, (640, 360), interpolation=cv2.INTER_LINEAR), iters=40),
        }
        crop = rng.integers(0, 255, size=(224, 224, 3), dtype=np.uint8)
        report["stages"]["cv2_crop_norm_112x112_rgb"] = {
            "backend": f"OpenCV {cv2.__version__} + NumPy",
            **_time_ms(
                lambda: (cv2.cvtColor(cv2.resize(crop, (112, 112)), cv2.COLOR_BGR2RGB).astype(np.float32) / 127.5) - 1.0,
                iters=100,
            ),
        }
    except Exception as exc:
        report["stages"]["cv2_preprocessing"] = {"error": str(exc)}

    # 2. Embedding JPEG encode/decode overhead (classroom 1080p frame)
    try:
        import cv2

        frame = rng.integers(0, 255, size=(1080, 1920, 3), dtype=np.uint8)
        ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        if ok:
            report["stages"]["cv2_jpeg_decode_1080p"] = {
                "backend": f"OpenCV {cv2.__version__} (native libjpeg)",
                "bytes": int(buf.size),
                **_time_ms(lambda: cv2.imdecode(buf, cv2.IMREAD_COLOR), iters=30),
            }
    except Exception as exc:
        report["stages"]["cv2_jpeg_decode_1080p"] = {"error": str(exc)}

    # 3. Cosine search (NumPy BLAS, 20 queries x 300 roster)
    q = rng.standard_normal((20, 128)).astype(np.float32)
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    g = rng.standard_normal((300, 128)).astype(np.float32)
    g /= np.linalg.norm(g, axis=1, keepdims=True)
    report["stages"]["numpy_blas_search_20x300x128"] = {
        "backend": "NumPy BLAS",
        **_time_ms(lambda: np.argmax(q @ g.T, axis=1), iters=100),
    }

    # 4. JSON payload serialization (typical 60-student session response)
    payload = {
        "session_id": "sess-profile",
        "records": [
            {"student_id": f"S{i:03d}", "status": "PRESENT", "score": 0.78, "photo_index": i // 20}
            for i in range(60)
        ],
    }
    report["stages"]["json_dumps_60_records"] = {
        "backend": "CPython C _json",
        **_time_ms(lambda: json.dumps(payload), iters=200),
    }

    # 5. Multi-photo reconciliation (Python vs Rust k2_core_py)
    cands = [(f"S{i % 60:03d}", float(rng.uniform(0.2, 0.99)), i // 40, i % 40) for i in range(400)]
    try:
        import k2_core_py  # type: ignore[import-not-found]

        report["stages"]["reconcile_400_rust_pyo3"] = {
            "backend": "Rust k2_core_py",
            **_time_ms(lambda: k2_core_py.py_reconcile_candidates(cands, 0.5), iters=200),
        }
    except ImportError:
        report["stages"]["reconcile_400_rust_pyo3"] = {"skipped": "k2_core_py not installed"}

    # 6. Timetable conflict detection (40 slots, Rust k2_core_py)
    slots = [
        (f"SL{i:02d}", i % 5, (i % 8) * 60 + 540, (i % 8) * 60 + 600, f"R{i % 4}")
        for i in range(40)
    ]
    try:
        import k2_core_py  # type: ignore[import-not-found]

        report["stages"]["timetable_conflicts_40_rust_pyo3"] = {
            "backend": "Rust k2_core_py",
            **_time_ms(lambda: k2_core_py.py_find_timetable_conflicts(slots), iters=200),
        }
    except ImportError:
        report["stages"]["timetable_conflicts_40_rust_pyo3"] = {"skipped": "k2_core_py not installed"}

    # 7. ONNX Runtime CPU check (only if local ONNX model exists)
    try:
        import onnxruntime as ort

        report["onnxruntime"] = {
            "version": ort.__version__,
            "available_providers": ort.get_available_providers(),
            "note": "No separate C++ wrapper written yet; ORT & OpenCV already execute compiled C++ kernels.",
        }
    except Exception as exc:
        report["onnxruntime"] = {"error": str(exc)}

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
