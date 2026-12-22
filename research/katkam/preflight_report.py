#!/usr/bin/env python3
"""
KATKAM — GPU Training-Readiness Preflight Profiler.
Measures real trainable parameter counts, analytical Conv2d/Linear MACs & FLOPs estimates,
FP32 checkpoint sizes, and CPU warm forward latency across the controlled comparison lineup.
Note: T4 GPU-hours are clearly labeled analytical estimates (no CUDA GPU on this host).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time

import numpy as np
import torch
import torch.nn as nn

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "research"))

from katkam.baselines import KatkamHardShared, KatkamMMoE, KatkamPLE
from katkam.blocks import count_trainable_parameters
from katkam.prime import KatkamPrime
from katkam.specialists import KatkamRecognitionSpecialist


def _estimate_macs(model: nn.Module, x: torch.Tensor, runner) -> int:
    total_macs = 0
    handles = []

    def _conv_hook(mod: nn.Conv2d, _inp, out):
        nonlocal total_macs
        if not isinstance(out, torch.Tensor):
            return
        b, c_out, h_out, w_out = out.shape
        k_h, k_w = mod.kernel_size
        macs_per_out = (mod.in_channels // mod.groups) * k_h * k_w
        total_macs += int(b * c_out * h_out * w_out * macs_per_out)

    def _lin_hook(mod: nn.Linear, _inp, out):
        nonlocal total_macs
        if not isinstance(out, torch.Tensor):
            return
        total_macs += int(out.numel() * mod.in_features)

    for m in model.modules():
        if isinstance(m, nn.Conv2d):
            handles.append(m.register_forward_hook(_conv_hook))
        elif isinstance(m, nn.Linear):
            handles.append(m.register_forward_hook(_lin_hook))

    try:
        with torch.no_grad():
            runner(model, x)
    finally:
        for h in handles:
            h.remove()
    return total_macs


def main() -> None:
    torch.set_num_threads(2)
    x = torch.randn(1, 3, 112, 112)
    lineup = [
        ("katkam_recognition_256d", KatkamRecognitionSpecialist(256).eval(), lambda m, t: m(t)),
        ("b6_hard_shared_256d", KatkamHardShared(256).eval(), lambda m, t: m(t)),
        ("b7_mmoe_256d", KatkamMMoE(256).eval(), lambda m, t: m(t)),
        ("b8_ple_256d", KatkamPLE(256).eval(), lambda m, t: m(t)),
        ("b9_prime_dense_256d", KatkamPrime(256, top_k=3).eval(), lambda m, t: m(t, sparse=False)),
        ("b10_prime_sparse_top2_256d", KatkamPrime(256, top_k=2).eval(), lambda m, t: m(t, sparse=True, routing_mode="batch")),
    ]

    rows = []
    for name, model, runner in lineup:
        params = count_trainable_parameters(model)
        macs = _estimate_macs(model, x, runner)
        with torch.no_grad():
            for _ in range(2):
                runner(model, x)
            timings = []
            for _ in range(10):
                t0 = time.perf_counter()
                runner(model, x)
                timings.append((time.perf_counter() - t0) * 1000.0)
        arr = np.asarray(timings, dtype=np.float64)
        fp32_mb = (params * 4.0) / (1024.0 * 1024.0)
        rows.append({
            "model": name,
            "trainable_params": params,
            "params_m": round(params / 1e6, 3),
            "est_m_macs": round(macs / 1e6, 2),
            "est_m_flops": round((2.0 * macs) / 1e6, 2),
            "fp32_weights_mb": round(fp32_mb, 2),
            "est_adamw_ckpt_mb": round(fp32_mb * 3.0, 2),
            "cpu_p50_ms": round(float(np.percentile(arr, 50)), 2),
            "cpu_p95_ms": round(float(np.percentile(arr, 95)), 2),
        })

    print(json.dumps({
        "cuda_available": torch.cuda.is_available(),
        "torch_version": torch.__version__,
        "note": "MACs/FLOPs are analytical Conv2d+Linear estimates (FFT/CDC extra terms excluded).",
        "models": rows,
    }, indent=2))


if __name__ == "__main__":
    main()
