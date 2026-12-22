#!/usr/bin/env python3
"""
KATKAM — Full Architecture Parameter & Stage-Separated CPU Latency Benchmark.
Measures real PyTorch forward-pass parameter counts and warm p50/p95 latencies across
every specialist, baseline control, and PRIME (dense vs genuinely sparse).
No fabricated accuracy numbers — accuracy is reported ONLY from real labeled datasets.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time

import numpy as np
import torch

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "research"))

from katkam.baselines import KatkamHardShared, KatkamMMoE, KatkamPLE
from katkam.blocks import count_trainable_parameters
from katkam.prime import KatkamPrime
from katkam.specialists import (
    KatkamDetector,
    KatkamLandmarkSpecialist,
    KatkamPADSpecialist,
    KatkamQualitySpecialist,
    KatkamRecognitionSpecialist,
    KatkamTemporalSpecialist,
)


def _measure_latency_ms(runner, *, warmup_runs: int = 2, timed_runs: int = 10) -> tuple[float, float]:
    for _ in range(warmup_runs):
        runner()
    samples = []
    for _ in range(timed_runs):
        t0 = time.perf_counter()
        runner()
        samples.append((time.perf_counter() - t0) * 1000.0)
    arr = np.asarray(samples, dtype=np.float64)
    return float(np.percentile(arr, 50)), float(np.percentile(arr, 95))


def main() -> None:
    torch.set_num_threads(2)
    x_roi = torch.randn(1, 3, 112, 112)
    x_det = torch.randn(1, 3, 640, 640)
    x_seq = torch.randn(1, 5, 128)

    specs = [
        ("detector_base_640", KatkamDetector("base").eval(), lambda m: m(x_det)),
        ("landmarks_112", KatkamLandmarkSpecialist().eval(), lambda m: m(x_roi)),
        ("recognition_256d", KatkamRecognitionSpecialist(256).eval(), lambda m: m(x_roi)),
        ("quality_112", KatkamQualitySpecialist().eval(), lambda m: m(x_roi)),
        ("pad_cdc_fft_112", KatkamPADSpecialist().eval(), lambda m: m(x_roi)),
        ("temporal_5frames", KatkamTemporalSpecialist().eval(), lambda m: m(x_seq)),
        ("b6_hard_shared_256d", KatkamHardShared(256).eval(), lambda m: m(x_roi)),
        ("b7_mmoe_256d", KatkamMMoE(256).eval(), lambda m: m(x_roi)),
        ("b8_ple_256d", KatkamPLE(256).eval(), lambda m: m(x_roi)),
        ("b9_prime_dense_256d", KatkamPrime(256, top_k=3).eval(), lambda m: m(x_roi, sparse=False)),
        ("b10_prime_sparse_top2_256d", KatkamPrime(256, top_k=2).eval(), lambda m: m(x_roi, sparse=True)),
    ]

    rows = []
    with torch.no_grad():
        for name, model, runner in specs:
            params = count_trainable_parameters(model)
            p50_ms, p95_ms = _measure_latency_ms(lambda m=model, r=runner: r(m), warmup_runs=2, timed_runs=10)
            rows.append({
                "model": name,
                "trainable_params": params,
                "params_m": round(params / 1e6, 3),
                "cpu_p50_ms": round(p50_ms, 2),
                "cpu_p95_ms": round(p95_ms, 2),
            })

    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
