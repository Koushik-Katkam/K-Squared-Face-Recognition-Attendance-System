#!/usr/bin/env python3
"""Export a K²-UFIN Stage B checkpoint and verify all 3 heads against ONNX Runtime."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import onnxruntime as ort
import torch
from dataset_manifest import resolve_safe_path
from k2_ufin_stage_b import K2UFINStageB


def export_stage_b(checkpoint_path: str | Path, output_dir: str | Path, opset: int = 17) -> dict:
    """Export Stage B weights to a single-file ONNX artifact and verify ORT numerical parity."""
    safe_checkpoint = resolve_safe_path(checkpoint_path, label="checkpoint")
    safe_directory = resolve_safe_path(output_dir, label="output directory")
    if not safe_checkpoint.is_file():
        raise FileNotFoundError(f"Stage B checkpoint not found: {safe_checkpoint}")

    checkpoint = torch.load(safe_checkpoint, map_location="cpu", weights_only=True)
    embedding_dim = int(checkpoint.get("embedding_dim") or checkpoint.get("config", {}).get("embedding_dim", 128))
    is_synthetic = bool(checkpoint.get("is_synthetic_smoke_test", checkpoint.get("config", {}).get("synthetic", False)))

    model = K2UFINStageB(embedding_dim=embedding_dim).eval()
    model.load_state_dict(checkpoint["model_state_dict"])

    sample = torch.rand(1, 3, 112, 112, generator=torch.Generator().manual_seed(42)) * 2.0 - 1.0
    safe_directory.mkdir(parents=True, exist_ok=True)
    prefix = "synthetic" if is_synthetic else "k2_ufin_stage_b"
    filename = f"{prefix}_{embedding_dim}d.onnx"

    with TemporaryDirectory(dir=safe_directory) as temporary:
        candidate = (Path(temporary) / filename).resolve()
        if not candidate.is_relative_to(safe_directory):
            raise ValueError("Export candidate path escaped output directory")

        torch.onnx.export(
            model,
            sample,
            str(candidate),
            input_names=["crops"],
            output_names=["embeddings", "quality", "pad_logits"],
            dynamic_axes={
                "crops": {0: "batch_size"},
                "embeddings": {0: "batch_size"},
                "quality": {0: "batch_size"},
                "pad_logits": {0: "batch_size"},
            },
            opset_version=opset,
            dynamo=False,
        )

        # Ensure single-file self-contained ONNX with zero external data sidecars.
        sidecar = Path(f"{candidate}.data")
        if sidecar.exists():
            raise RuntimeError(f"Unexpected external ONNX data sidecar created: {sidecar.name}")

        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        session = ort.InferenceSession(
            str(candidate), sess_options=options, providers=["CPUExecutionProvider"]
        )

        maxima = np.zeros(3, dtype=np.float64)
        test_inputs = (sample, -sample, torch.zeros_like(sample))
        with torch.inference_mode():
            for test_input in test_inputs:
                expected = model(test_input)
                actual = session.run(None, {"crops": test_input.numpy()})
                for index, (reference, output) in enumerate(zip(expected, actual, strict=True)):
                    ref_np = reference.numpy()
                    np.testing.assert_allclose(output, ref_np, rtol=1e-4, atol=1e-5)
                    maxima[index] = max(maxima[index], float(np.abs(output - ref_np).max()))
                emb_norm = float(np.linalg.norm(actual[0], axis=1)[0])
                if not np.isclose(emb_norm, 1.0, atol=1e-4):
                    raise AssertionError(f"ONNX embedding not L2-normalized: {emb_norm}")

        digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
        target_artifact = (safe_directory / filename).resolve()
        if not target_artifact.is_relative_to(safe_directory):
            raise ValueError("Export target path escaped output directory")
        candidate.replace(target_artifact)

    return {
        "artifact": filename,
        "path": str(target_artifact),
        "bytes": target_artifact.stat().st_size,
        "sha256": digest,
        "embedding_dim": embedding_dim,
        "max_abs_error_by_head": maxima.tolist(),
        "parity_inputs": len(test_inputs),
        "synthetic": is_synthetic,
        "production_approved": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("research/k2_ufin/exports"))
    parser.add_argument("--opset", type=int, default=17)
    args = parser.parse_args()
    print(json.dumps(export_stage_b(args.checkpoint, args.output, opset=args.opset), indent=2))
