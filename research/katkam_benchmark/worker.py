#!/usr/bin/env python3
"""
Isolated Single-Model GPU/CPU Inference & Latency Worker.

Runs inside a subprocess pinned to one GPU (`CUDA_VISIBLE_DEVICES=<gpu_id>`) so
PyTorch, ORT CUDA, and Hugging Face / EdgeFace backbones never contend on VRAM or
CUDA execution contexts across threads.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")

import numpy as np
import torch
import torch.nn.functional as F

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "research"))

from katkam.baselines import KatkamHardShared, KatkamMMoE, KatkamPLE
from katkam.prime import KatkamPrime
from katkam.specialists import KatkamRecognitionSpecialist


def _preprocess_batch(uint8_rgb: np.ndarray, preprocess: str) -> np.ndarray:
    """Convert `[N, 112, 112, 3]` RGB uint8 to exact model-specific CHW float32 tensor."""
    arr = uint8_rgb.astype(np.float32)
    if preprocess == "bgr_norm":
        arr = arr[:, :, :, ::-1]
        arr = (arr - 127.5) / 127.5
    elif preprocess == "rgb_norm":
        arr = (arr - 127.5) / 127.5
    elif preprocess == "rgb255":
        pass
    elif preprocess == "bgr255":
        arr = arr[:, :, :, ::-1]
    else:
        raise ValueError(f"Unknown preprocess spec: {preprocess}")
    return np.ascontiguousarray(arr.transpose(0, 3, 1, 2), dtype=np.float32)


def _apply_wsp_patch(model: torch.nn.Module, patch_rec: dict[str, Any]) -> None:
    """Apply an inspected in-memory WSP tensor patch (`patches.json` schema) onto a cloned/loaded Prime state."""
    state = model.state_dict()
    ops = patch_rec.get("operations")
    if isinstance(ops, dict) and ops:
        for tname, op in ops.items():
            if tname not in state:
                raise KeyError(f"WSP patch target tensor missing: {tname}")
            target = state[tname]
            if list(target.shape) != list(op["shape"]):
                raise ValueError(f"WSP patch shape mismatch for {tname}: {list(target.shape)} != {op['shape']}")
            flat = target.reshape(-1)
            idxs = torch.as_tensor(op["flat_indices"], dtype=torch.long, device=flat.device)
            old = torch.tensor(op["before"], dtype=flat.dtype, device=flat.device)
            new = torch.tensor(op["after"], dtype=flat.dtype, device=flat.device)
            if not torch.equal(flat[idxs], old):
                raise ValueError(f"WSP patch parent tensor value mismatch on {tname}")
            flat[idxs] = new
        model.load_state_dict(state, strict=True)
        return

    deltas = patch_rec.get("deltas") or patch_rec.get("edits") or []
    if not deltas:
        raise ValueError("WSP patch record contains neither 'operations' nor 'deltas'/'edits'")
    for entry in deltas:
        tname = entry["tensor"]
        if tname not in state:
            raise KeyError(f"WSP patch target tensor missing: {tname}")
        target = state[tname]
        flat = target.reshape(-1)
        idxs = torch.as_tensor(entry["indices"], dtype=torch.long, device=flat.device)
        vals = torch.tensor(entry["after"], dtype=flat.dtype, device=flat.device)
        flat[idxs] = vals
    model.load_state_dict(state, strict=True)


def _load_runner(spec: dict[str, Any], device_str: str) -> tuple[Any, dict[str, Any]]:
    kind = spec["kind"]
    preprocess = spec["preprocess"]
    meta: dict[str, Any] = {
        "kind": kind,
        "preprocess": preprocess,
        "active_providers": [],
        "cpu_fallback": False,
        "param_count": None,
    }

    if kind == "onnx":
        import onnxruntime as ort

        try:
            if hasattr(ort, "preload_dlls"):
                ort.preload_dlls()
        except Exception:
            pass
        if hasattr(ort, "disable_telemetry_events"):
            ort.disable_telemetry_events()
        so = ort.SessionOptions()
        so.log_severity_level = 3
        want_cuda = device_str.startswith("cuda")
        avail = set(ort.get_available_providers())
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if (want_cuda and "CUDAExecutionProvider" in avail) else ["CPUExecutionProvider"]
        sess_holder = {"sess": ort.InferenceSession(spec["path"], so, providers=providers)}
        active = sess_holder["sess"].get_providers()
        meta["active_providers"] = active
        if want_cuda and "CUDAExecutionProvider" not in active:
            meta["cpu_fallback"] = True
        in_name = sess_holder["sess"].get_inputs()[0].name
        in_shape = sess_holder["sess"].get_inputs()[0].shape
        static_batch = int(in_shape[0]) if (in_shape and isinstance(in_shape[0], int) and in_shape[0] > 0) else None

        def _exec_ort(batch_np: np.ndarray) -> np.ndarray:
            try:
                return sess_holder["sess"].run(None, {in_name: batch_np})[0]
            except Exception:
                if "CPUExecutionProvider" in sess_holder["sess"].get_providers() and sess_holder["sess"].get_providers()[0] == "CPUExecutionProvider":
                    raise
                # Fallback honestly on Tesla T4 / cuDNN 9.27 CUDNN_FE heuristic failure
                sess_holder["sess"] = ort.InferenceSession(spec["path"], so, providers=["CPUExecutionProvider"])
                meta["active_providers"] = sess_holder["sess"].get_providers()
                meta["cpu_fallback"] = True
                return sess_holder["sess"].run(None, {in_name: batch_np})[0]

        def run_fn(x_np: np.ndarray) -> np.ndarray:
            if static_batch == 1 and x_np.shape[0] != 1:
                outs = [_exec_ort(np.ascontiguousarray(x_np[i : i + 1])) for i in range(x_np.shape[0])]
                return np.concatenate(outs, axis=0)
            return _exec_ort(x_np)

        meta["static_batch"] = static_batch
        return run_fn, meta

    device = torch.device(device_str)
    if device.type == "cuda" and not torch.cuda.is_available():
        raise RuntimeError(f"Requested {device_str}, but CUDA is unavailable inside subprocess.")

    if kind == "edgeface_hub":
        model = torch.hub.load("otroshi/edgeface", spec["path"], source="github", pretrained=True, trust_repo=True)
        model.to(device).eval()
        meta["active_providers"] = [f"PyTorch:{device}"]
        meta["param_count"] = int(sum(p.numel() for p in model.parameters()))
    elif kind == "cvlface_hf":
        from transformers import AutoModel

        local_dir = Path(spec["path"])
        cwd = os.getcwd()
        os.chdir(str(local_dir))
        sys.path.insert(0, str(local_dir))
        try:
            model = AutoModel.from_pretrained(str(local_dir), trust_remote_code=True)
        finally:
            os.chdir(cwd)
            if str(local_dir) in sys.path:
                sys.path.remove(str(local_dir))
        model.to(device).eval()
        meta["active_providers"] = [f"PyTorch:{device}"]
        meta["param_count"] = int(sum(p.numel() for p in model.parameters()))
    elif kind == "katkam_ckpt":
        ck = torch.load(spec["path"], map_location="cpu", weights_only=True)
        arch = str(ck["architecture"])
        dim = int(ck["embedding_dim"])
        top_k = int(ck.get("sparse_top_k", 2))
        builders = {
            "recognition": lambda: KatkamRecognitionSpecialist(embedding_dim=dim),
            "hard_shared": lambda: KatkamHardShared(embedding_dim=dim),
            "mmoe": lambda: KatkamMMoE(embedding_dim=dim),
            "ple": lambda: KatkamPLE(embedding_dim=dim),
            "prime": lambda: KatkamPrime(embedding_dim=dim, top_k=top_k),
        }
        model = builders[arch]()
        model.load_state_dict(ck["model"], strict=True)
        if spec.get("wsp_patch"):
            _apply_wsp_patch(model, spec["wsp_patch"])
        model.to(device).eval()
        meta["active_providers"] = [f"PyTorch:{device}"]
        meta["param_count"] = int(sum(p.numel() for p in model.parameters() if p.is_floating_point()))
        meta["ckpt_epoch"] = int(ck.get("epoch", -1))
        sparse_prime = bool(spec.get("sparse_prime", ck.get("sparse_prime", False)))
        routing_mode = str(spec.get("routing_mode", "per_image" if arch == "prime" else "batch"))
        meta["sparse_prime"] = sparse_prime
        meta["routing_mode"] = routing_mode

        def run_fn(x_np: np.ndarray) -> np.ndarray:
            xt = torch.from_numpy(x_np).to(device)
            with torch.no_grad():
                if arch == "recognition":
                    out = model(xt)
                elif arch == "prime":
                    out = model(xt, sparse=sparse_prime, routing_mode=routing_mode)["embedding"]
                else:
                    out = model(xt)["embedding"]
                return F.normalize(out.float(), dim=-1).cpu().numpy()

        return run_fn, meta
    else:
        raise ValueError(f"Unsupported model kind: {kind}")

    def run_torch(x_np: np.ndarray) -> np.ndarray:
        xt = torch.from_numpy(x_np).to(device)
        with torch.no_grad():
            out = model(xt)
            if isinstance(out, dict):
                out = out["embedding"]
            return F.normalize(out.float(), dim=-1).cpu().numpy()

    return run_torch, meta


def _extract_all(run_fn: Any, uint8_rgb: np.ndarray, preprocess: str, batch_size: int = 64) -> np.ndarray:
    chunks = []
    n = uint8_rgb.shape[0]
    for start in range(0, n, batch_size):
        batch = _preprocess_batch(uint8_rgb[start : start + batch_size], preprocess)
        chunks.append(np.asarray(run_fn(batch), dtype=np.float32))
    return np.concatenate(chunks, axis=0)


def _measure_latency(spec: dict[str, Any], device_str: str) -> dict[str, Any]:
    is_cuda = device_str.startswith("cuda")
    if is_cuda:
        torch.cuda.reset_peak_memory_stats()
    run_fn, meta = _load_runner(spec, device_str)
    x1 = _preprocess_batch(np.zeros((1, 112, 112, 3), dtype=np.uint8), spec["preprocess"])
    x32 = _preprocess_batch(np.zeros((32, 112, 112, 3), dtype=np.uint8), spec["preprocess"])

    def sync() -> None:
        if is_cuda and torch.cuda.is_available():
            torch.cuda.synchronize()

    for _ in range(10):
        run_fn(x1)
    sync()
    t1: list[float] = []
    for _ in range(40):
        sync()
        t0 = time.perf_counter_ns()
        run_fn(x1)
        sync()
        t1.append((time.perf_counter_ns() - t0) / 1e6)

    for _ in range(3):
        run_fn(x32)
    sync()
    t32: list[float] = []
    for _ in range(12):
        sync()
        t0 = time.perf_counter_ns()
        run_fn(x32)
        sync()
        t32.append((time.perf_counter_ns() - t0) / 1e6)

    vram_mb = round(torch.cuda.max_memory_allocated() / (1024 * 1024), 2) if (is_cuda and torch.cuda.is_available()) else 0.0
    p50_b32_ms = float(np.median(t32))
    return {
        "p50_ms": round(float(np.median(t1)), 4),
        "p95_ms": round(float(np.percentile(t1, 95)), 4),
        "throughput_b32_ips": round(32000.0 / max(p50_b32_ms, 1e-6), 2),
        "vram_allocated_mb": vram_mb,
        **meta,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec-json", type=Path, required=True)
    parser.add_argument("--track1-npz", type=Path, default=None)
    parser.add_argument("--track2-npz", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--mode", choices=("extract", "latency"), default="extract")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--batch-size", type=int, default=64)
    args = parser.parse_args()

    spec = json.loads(args.spec_json.read_text(encoding="utf-8"))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    name = spec["name"]

    if args.mode == "latency":
        gpu_lat = _measure_latency(spec, args.device)
        cpu_lat = _measure_latency(spec, "cpu")
        rep = {"model": name, "gpu": gpu_lat, "cpu": {"p50_ms": cpu_lat["p50_ms"], "p95_ms": cpu_lat["p95_ms"]}}
        (args.out_dir / f"{name}__latency.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(json.dumps(rep))
        return

    run_fn, meta = _load_runner(spec, args.device)
    img_variant = str(spec.get("image_variant", "aligned"))
    key_in_npz = "direct_rgb" if img_variant == "direct" else "aligned_rgb"

    out_meta: dict[str, Any] = {"model": name, "image_variant": img_variant, **meta}
    if args.track1_npz is not None and args.track1_npz.is_file():
        with np.load(args.track1_npz) as d1:
            e1 = _extract_all(run_fn, d1[key_in_npz], spec["preprocess"], batch_size=args.batch_size)
        np.save(args.out_dir / f"{name}__track1.npy", e1)
        out_meta["track1_shape"] = list(e1.shape)

    if args.track2_npz is not None and args.track2_npz.is_file():
        with np.load(args.track2_npz) as d2:
            e2 = _extract_all(run_fn, d2[key_in_npz], spec["preprocess"], batch_size=args.batch_size)
        np.save(args.out_dir / f"{name}__track2.npy", e2)
        out_meta["track2_shape"] = list(e2.shape)

    (args.out_dir / f"{name}__meta.json").write_text(json.dumps(out_meta, indent=2), encoding="utf-8")
    print(f"[OK:{os.environ.get('CUDA_VISIBLE_DEVICES', '?')}] {name} -> providers={meta['active_providers']}")


if __name__ == "__main__":
    main()
