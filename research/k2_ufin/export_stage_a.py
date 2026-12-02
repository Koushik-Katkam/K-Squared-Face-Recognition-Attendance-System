"""Export a research checkpoint and verify all detector heads against ONNX Runtime."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import onnxruntime as ort
import torch
from dataset_manifest import resolve_safe_path
from k2_ufin_stage_a import K2UFINStageA


def export(path, directory, size):
    safe_checkpoint = resolve_safe_path(path, label="checkpoint")
    safe_directory = resolve_safe_path(directory, label="output directory")
    checkpoint = torch.load(safe_checkpoint, map_location="cpu", weights_only=True)
    config = checkpoint["config"]
    if size not in config["sizes"]:
        raise ValueError("Choose an input size in the training configuration")
    model = K2UFINStageA(config["variant"]).eval()
    model.load_state_dict(checkpoint["model"])
    sample = torch.rand(1, 3, size, size, generator=torch.Generator().manual_seed(42))
    safe_directory.mkdir(parents=True, exist_ok=True)
    prefix = "synthetic" if config["synthetic"] else "experimental"
    filename = f"{prefix}-stage-a-{size}.onnx"
    with TemporaryDirectory(dir=safe_directory) as temporary:
        candidate = (Path(temporary) / filename).resolve()
        if not candidate.is_relative_to(safe_directory):
            raise ValueError("Export candidate path escaped output directory")
        torch.onnx.export(
            model,
            sample,
            candidate,
            input_names=["rgb"],
            output_names=["logits", "box", "landmarks"],
            opset_version=18,
            external_data=False,
        )
        options = ort.SessionOptions()
        ort.disable_telemetry_events()
        options.intra_op_num_threads = 1
        session = ort.InferenceSession(
            str(candidate), sess_options=options, providers=["CPUExecutionProvider"]
        )
        maxima = np.zeros(3)
        with torch.inference_mode():
            for test_input in (sample, 1 - sample, torch.zeros_like(sample)):
                expected = model(test_input)
                actual = session.run(None, {"rgb": test_input.numpy()})
                for index, (reference, output) in enumerate(
                    zip(expected, actual, strict=True)
                ):
                    reference = reference.numpy()
                    np.testing.assert_allclose(output, reference, rtol=1e-4, atol=1e-5)
                    maxima[index] = max(
                        maxima[index], float(np.abs(output - reference).max())
                    )
        digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
        target_artifact = (safe_directory / filename).resolve()
        if not target_artifact.is_relative_to(safe_directory):
            raise ValueError("Export target path escaped output directory")
        candidate.replace(target_artifact)
    return {
        "artifact": filename,
        "bytes": target_artifact.stat().st_size,
        "sha256": digest,
        "max_abs_error_by_head": maxima.tolist(),
        "parity_inputs": 3,
        "synthetic": config["synthetic"],
        "production_approved": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--size", type=int, default=320)
    args = parser.parse_args()
    print(json.dumps(export(args.checkpoint, args.output, args.size)))
