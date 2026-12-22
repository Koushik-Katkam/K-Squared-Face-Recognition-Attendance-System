#!/usr/bin/env python3
"""
KATKAM — Static-Graph ONNX Exporter with Multi-Input PT/ONNX Parity Verification.
Writes ONNX artifact + SHA-256 contract manifest with production_approved=False.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import torch
import torch.nn as nn

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "research"))
sys.path.insert(0, str(REPO_ROOT / "research" / "k2_ufin"))

from dataset_manifest import resolve_safe_path
from katkam.baselines import KatkamHardShared, KatkamMMoE, KatkamPLE
from katkam.prime import KatkamPrime
from katkam.specialists import KatkamDetector, KatkamRecognitionSpecialist


class _DictEmbeddingWrapper(nn.Module):
    def __init__(self, model: nn.Module, *, sparse: bool = False, routing_mode: str = "batch") -> None:
        super().__init__()
        self.model = model
        self.sparse = sparse
        self.routing_mode = routing_mode

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = (
            self.model(x, sparse=self.sparse, routing_mode=self.routing_mode)
            if isinstance(self.model, KatkamPrime)
            else self.model(x)
        )
        return out["embedding"] if isinstance(out, dict) else out


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def export_embedding_onnx(
    family: str,
    model: nn.Module,
    output_dir: Path,
    *,
    embedding_dim: int = 256,
    opset: int = 17,
    export_mode: str = "dense",
    routing_mode: str = "batch",
    test_batch_sizes: tuple[int, ...] = (1, 2, 4),
    checkpoint_sha256: str | None = None,
    checkpoint_meta: dict[str, object] | None = None,
    parity_inputs: int = 2,
) -> dict[str, object]:
    """
    Export model to ONNX distinguishing `dense` (dynamic batch tested on multiple batch sizes)
    from `sparse` (static batch=1 graph preserving checkpoint routing metadata).
    """
    import onnxruntime as ort

    if export_mode not in {"dense", "masked_dense_routed", "sparse"}:
        raise ValueError(
            f"Unsupported export_mode '{export_mode}'. Expected 'dense', 'masked_dense_routed', or 'sparse' (alias)."
        )
    if routing_mode not in {"batch", "per_image"}:
        raise ValueError(f"Unsupported routing_mode '{routing_mode}'. Expected 'batch' or 'per_image'.")

    # Be strictly honest: ONNX traced graph evaluates all experts and masks unselected outputs by 0.
    is_masked_routed = export_mode in {"masked_dense_routed", "sparse"}
    canonical_mode = "masked_dense_routed" if is_masked_routed else "dense"
    output_dir.mkdir(parents=True, exist_ok=True)
    model.eval()
    wrapper = _DictEmbeddingWrapper(model, sparse=is_masked_routed, routing_mode=routing_mode).eval()
    onnx_path = output_dir / f"katkam_{family}_{canonical_mode}_{embedding_dim}d.onnx"
    dummy = torch.randn(1, 3, 112, 112, dtype=torch.float32)

    dynamic_axes = None if is_masked_routed else {"image": {0: "batch"}, "embedding": {0: "batch"}}
    torch.onnx.export(
        wrapper,
        dummy,
        str(onnx_path),
        input_names=["image"],
        output_names=["embedding"],
        dynamic_axes=dynamic_axes,
        opset_version=opset,
        dynamo=False,
    )

    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    rng = np.random.default_rng(42)
    batches_to_check = (1,) if is_masked_routed else tuple(int(b) for b in test_batch_sizes)
    batch_errors: dict[str, float] = {}
    max_err = 0.0
    for b in batches_to_check:
        b_err = 0.0
        for _ in range(max(1, parity_inputs)):
            arr = rng.uniform(-1.0, 1.0, size=(b, 3, 112, 112)).astype(np.float32)
            with torch.no_grad():
                pt_out = wrapper(torch.from_numpy(arr)).numpy()
            ort_out = sess.run(["embedding"], {"image": arr})[0]
            err = float(np.max(np.abs(pt_out - ort_out)))
            b_err = max(b_err, err)
            max_err = max(max_err, err)
        batch_errors[str(b)] = b_err

    meta = checkpoint_meta or {}
    manifest = {
        "model_family": "katkam",
        "architecture": family,
        "export_mode": canonical_mode,
        "true_sparse_skipping": False,
        "execution_semantics": (
            "masked_dense_all_experts_evaluated" if is_masked_routed else "dense_all_experts_evaluated"
        ),
        "routing_parity_note": (
            "ONNX graph evaluates all experts and multiplies unselected expert outputs by 0; "
            "represents masked dense computation, NOT hardware sparse expert skipping."
            if is_masked_routed
            else "Dense execution across all experts."
        ),
        "dynamic_batch_supported": not is_masked_routed,
        "routing_mode": routing_mode,
        "sparse_top_k": meta.get("sparse_top_k"),
        "val_protocol": meta.get("val_protocol"),
        "onnx_file": onnx_path.name,
        "bytes": onnx_path.stat().st_size,
        "sha256": _sha256_file(onnx_path),
        "checkpoint_sha256": checkpoint_sha256,
        "embedding_dim": embedding_dim,
        "input_size": [112, 112],
        "channel_order": "RGB",
        "input_range": "[-1,1]",
        "opset": opset,
        "tested_batch_sizes": list(batches_to_check),
        "batch_max_abs_errors": batch_errors,
        "parity_inputs_per_batch": parity_inputs,
        "max_abs_error": max_err,
        "production_approved": False,
    }
    manifest_path = output_dir / f"katkam_{family}_{canonical_mode}_{embedding_dim}d_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=("recognition", "hard_shared", "mmoe", "ple", "prime", "detector"), required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--embedding-dim", type=int, default=256)
    parser.add_argument("--opset", type=int, default=17)
    parser.add_argument("--export-mode", choices=("auto", "dense", "masked_dense_routed", "sparse"), default="auto")
    args = parser.parse_args()

    safe_ckpt = resolve_safe_path(args.checkpoint, label="checkpoint")
    safe_out = resolve_safe_path(args.output_dir, label="output directory")
    if not safe_ckpt.is_file():
        raise FileNotFoundError(f"Checkpoint not found: {safe_ckpt}")

    ckpt_sha = _sha256_file(safe_ckpt)
    state = torch.load(safe_ckpt, map_location="cpu", weights_only=True)
    if args.family == "detector":
        det = KatkamDetector(variant="base").eval()
        det.load_state_dict(state["model"] if "model" in state else state)
        safe_out.mkdir(parents=True, exist_ok=True)
        out_path = safe_out / "katkam_detector_base.onnx"
        torch.onnx.export(
            det,
            torch.randn(1, 3, 640, 640),
            str(out_path),
            input_names=["image"],
            output_names=["cls_logits", "box_deltas", "landmarks"],
            opset_version=args.opset,
            dynamo=False,
        )
        print(json.dumps({"onnx": out_path.name, "sha256": _sha256_file(out_path), "production_approved": False}, indent=2))
        return

    ckpt_routing_mode = str(state.get("routing_mode", "batch")) if isinstance(state, dict) else "batch"
    ckpt_sparse = bool(state.get("sparse_prime", False)) if isinstance(state, dict) else False
    ckpt_top_k = int(state.get("sparse_top_k", 2)) if isinstance(state, dict) and state.get("sparse_top_k") else 2
    export_mode = ("sparse" if ckpt_sparse else "dense") if args.export_mode == "auto" else args.export_mode

    builders = {
        "recognition": lambda: KatkamRecognitionSpecialist(embedding_dim=args.embedding_dim),
        "hard_shared": lambda: KatkamHardShared(embedding_dim=args.embedding_dim),
        "mmoe": lambda: KatkamMMoE(embedding_dim=args.embedding_dim),
        "ple": lambda: KatkamPLE(embedding_dim=args.embedding_dim),
        "prime": lambda: KatkamPrime(embedding_dim=args.embedding_dim, top_k=ckpt_top_k),
    }
    model = builders[args.family]()
    model.load_state_dict(state["model"] if isinstance(state, dict) and "model" in state else state)
    manifest = export_embedding_onnx(
        args.family,
        model,
        safe_out,
        embedding_dim=args.embedding_dim,
        opset=args.opset,
        export_mode=export_mode,
        routing_mode=ckpt_routing_mode,
        checkpoint_sha256=ckpt_sha,
        checkpoint_meta={
            "sparse_top_k": ckpt_top_k,
            "val_protocol": state.get("val_protocol") if isinstance(state, dict) else None,
        },
    )
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
