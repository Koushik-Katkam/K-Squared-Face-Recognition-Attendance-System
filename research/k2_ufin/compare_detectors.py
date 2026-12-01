"""Compare Stage A with the pinned YuNet detector on the same labeled validation frames."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import torch
from k2_ufin_stage_a import K2UFINStageA
from train_stage_a import evaluate, read_manifest, score_detector, synthetic_samples

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.worker.adapters.detector_adapter import DetectorAdapter


def compare(checkpoint_path, yunet_path, manifest, size, yunet_threshold):
    if not 0 <= yunet_threshold <= 1:
        raise ValueError("YuNet score threshold must be in [0,1]")
    checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    config = checkpoint["config"]
    if size not in config["sizes"]:
        raise ValueError("Detector size must be in the checkpoint configuration")
    if manifest is None and not config["synthetic"]:
        raise ValueError(
            "A physical-data checkpoint requires its annotated validation manifest"
        )
    samples, digest = read_manifest(manifest) if manifest else synthetic_samples()
    if digest != config["manifest_sha256"]:
        raise ValueError("Validation samples differ from the checkpoint split")
    with yunet_path.open("rb") as stream:
        if (
            hashlib.file_digest(stream, "sha256").hexdigest()
            != DetectorAdapter.MODEL_HASH
        ):
            raise ValueError("YuNet artifact digest mismatch")
    detector = cv2.FaceDetectorYN.create(
        str(yunet_path), "", (size, size), yunet_threshold, 0.4
    )
    model = K2UFINStageA(config["variant"])
    model.load_state_dict(checkpoint["model"])

    def baseline(image):
        rgb = (image.permute(1, 2, 0).numpy() * 255).round().astype(np.uint8)
        _, rows = detector.detect(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        if rows is None:
            return torch.empty(0, 4), torch.empty(0, 5, 2)
        rows = rows[np.argsort(-rows[:, -1], kind="stable")]
        corners = rows[:, :4].copy()
        corners[:, 2:] += corners[:, :2]
        return torch.from_numpy(np.clip(corners / size, 0, 1)), torch.from_numpy(
            rows[:, 4:14].reshape(-1, 5, 2) / size
        )

    validation = samples["validation"]
    return {
        "validation_manifest_sha256": digest,
        "size": size,
        "synthetic": config["synthetic"],
        "model_selection_split": "validation",
        "production_approved": False,
        "stage_a_score_threshold": config["score_threshold"],
        "yunet_score_threshold": yunet_threshold,
        "stage_a": evaluate(model, validation, size, "cpu", config["score_threshold"]),
        "yunet": score_detector(baseline, validation, size, "cpu"),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--manifest", type=Path)
    mode.add_argument("--synthetic-smoke", action="store_true")
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--yunet", type=Path, required=True)
    parser.add_argument("--yunet-threshold", type=float, required=True)
    parser.add_argument("--size", type=int, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            compare(
                args.checkpoint,
                args.yunet,
                args.manifest,
                args.size,
                args.yunet_threshold,
            )
        )
    )
