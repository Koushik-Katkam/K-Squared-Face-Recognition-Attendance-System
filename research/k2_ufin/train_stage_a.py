"""Train and validate the experimental Stage A detector with explicit, hashed annotations."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path

import numpy as np
import torch
from dataset_manifest import NearDuplicateIndex, compute_dhash64, resolve_safe_path
from k2_ufin_stage_a import K2UFINStageA
from PIL import Image
from torch.nn import functional as F
from torchvision.ops import box_iou, nms


def make_anchors(size, device):
    """Match the network's level, row, column and anchor-channel order (normalized xyxy)."""
    levels = []
    for stride in (8, 16, 32):
        axis = (torch.arange(size // stride, device=device) + 0.5) * stride / size
        y, x = torch.meshgrid(axis, axis, indexing="ij")
        center = torch.stack((x, y), dim=-1).unsqueeze(-2)
        radius = torch.tensor([stride, 2 * stride], device=device).view(2, 1) / size
        levels.append(
            torch.cat((center - radius, center + radius), dim=-1).reshape(-1, 4)
        )
    return torch.cat(levels)


def geometry(anchors):
    extent = anchors[:, 2:] - anchors[:, :2]
    return anchors[:, :2] + extent * 0.5, extent


def assign(anchors, faces):
    """IoU positives >=.5, negatives <.3, ignore the gap. Give each face a distinct anchor."""
    labels = torch.zeros(len(anchors), device=anchors.device)
    if not len(faces):
        return labels, faces[:, :4], faces[:, 4:]
    if len(faces) > len(anchors):
        raise ValueError("More annotated faces than available anchors")
    overlaps = box_iou(anchors, faces[:, :4])
    best, owner = overlaps.max(dim=1)
    labels[best >= 0.3] = -1
    labels[best >= 0.5] = 1
    reserved = torch.zeros_like(labels, dtype=torch.bool)
    for index in overlaps.amax(dim=0).argsort(descending=True):
        anchor = overlaps[:, index].masked_fill(reserved, -1).argmax()
        labels[anchor] = 1
        owner[anchor] = index
        reserved[anchor] = True
    positive = labels == 1
    target = faces[owner[positive]]
    center, extent = geometry(anchors[positive])
    target_center, target_size = geometry(target[:, :4])
    box = torch.cat(
        ((target_center - center) / extent, (target_size / extent).log()), dim=1
    )
    points = (target[:, 4:].reshape(-1, 5, 2) - center[:, None]) / extent[:, None]
    return labels, box, points.flatten(1)


def loss_for_image(prediction, anchors, faces):
    logits, boxes, points = prediction
    labels, box_targets, point_targets = assign(anchors, faces)
    positive, negative = labels == 1, labels == 0
    count = int(positive.sum())
    # Include true negative frames. Bound background contributions in crowded batches.
    losses = F.binary_cross_entropy_with_logits(
        logits.flatten(), labels.clamp_min(0), reduction="none"
    )
    hard_count = min(int(negative.sum()), 3 * max(1, count))
    classification = (
        losses[positive].sum() + losses[negative].topk(hard_count).values.sum()
    ) / max(1, count)
    if not count:
        return classification
    return (
        classification
        + F.smooth_l1_loss(boxes[positive], box_targets)
        + F.smooth_l1_loss(points[positive], point_targets)
    )


def decode(prediction, anchors, score_threshold, iou_threshold=0.4):
    logits, boxes, points = prediction
    scores = logits.flatten().sigmoid()
    keep = scores >= score_threshold
    scores, boxes, points = scores[keep], boxes[keep], points[keep]
    center, extent = geometry(anchors[keep])
    predicted_center = center + boxes[:, :2] * extent
    half = boxes[:, 2:].clamp(-10, 10).exp() * extent * 0.5
    corners = torch.cat(
        (predicted_center - half, predicted_center + half), dim=1
    ).clamp(0, 1)
    landmarks = points.reshape(-1, 5, 2) * extent[:, None] + center[:, None]
    selected = nms(corners, scores, iou_threshold)
    return corners[selected], landmarks[selected]


def check_annotation(annotation):
    data = np.asarray(annotation, dtype=np.float32)
    if (
        data.shape != (14,)
        or not np.isfinite(data).all()
        or data.min() < 0
        or data.max() > 1
    ):
        raise ValueError("Each face needs 4 box and 10 landmark coordinates in [0,1]")
    if min(data[2:4] - data[:2]) <= 0:
        raise ValueError("Face box must have positive area")


def read_manifest(path):
    safe_path = resolve_safe_path(path, label="manifest")
    raw = safe_path.read_bytes()
    manifest = json.loads(raw)
    if (
        not isinstance(manifest.get("authorization_reference"), str)
        or not manifest["authorization_reference"].strip()
    ):
        raise ValueError("Missing dataset authorization reference")
    splits = {"train": [], "validation": []}
    digests = set()
    groups = {}
    hashes = {"train": NearDuplicateIndex(), "validation": NearDuplicateIndex()}
    for item in manifest["samples"]:
        split = item["split"]
        group = item["capture_group"]
        if split not in splits or not isinstance(group, str) or not group:
            raise ValueError("Missing train/validation split or capture group")
        if groups.setdefault(group, split) != split:
            raise ValueError("Capture group crosses splits")
        image_path = (safe_path.parent / item["image"]).resolve()
        if not image_path.is_relative_to(safe_path.parent.resolve()):
            raise ValueError("Image path outside dataset")
        digest = hashlib.sha256(image_path.read_bytes()).hexdigest()
        if digest != item["sha256"] or digest in digests:
            raise ValueError("Image hash mismatch or duplicate")
        perceptual = compute_dhash64(image_path)
        other = "validation" if split == "train" else "train"
        if next(hashes[other].matches(perceptual), None) is not None:
            raise ValueError(
                "Possible near duplicate crosses splits; adjudicate the manifest"
            )
        hashes[split].add(perceptual)
        digests.add(digest)
        for annotation in item["faces"]:
            check_annotation(annotation)
        splits[split].append(
            (
                image_path,
                digest,
                torch.tensor(item["faces"], dtype=torch.float32).reshape(-1, 14),
            )
        )
    if any(
        not split or not any(len(sample[2]) for sample in split)
        for split in splits.values()
    ):
        raise ValueError("Both splits need annotated positives")
    return splits, hashlib.sha256(raw).hexdigest()


def synthetic_samples():
    # Random RGB patterns and geometric annotations exercise the pipeline without biometric samples.
    rng = np.random.default_rng(1729)
    splits = {"train": [], "validation": []}
    for rows in splits.values():
        for index in range(4):
            raw = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
            faces = (
                []
                if index == 0
                else [
                    [
                        0.2,
                        0.2,
                        0.75,
                        0.8,
                        0.32,
                        0.4,
                        0.62,
                        0.4,
                        0.47,
                        0.5,
                        0.34,
                        0.64,
                        0.61,
                        0.64,
                    ]
                ]
            )
            rows.append((raw, None, torch.tensor(faces).reshape(-1, 14).float()))
    return splits, "synthetic-patterns-v1"


def sample_at(sample, size, device):
    image, digest, annotations = sample
    if isinstance(image, Path):
        raw = image.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Dataset image changed during run")
        with Image.open(io.BytesIO(raw)) as file:
            image = file.convert("RGB")
    else:
        image = Image.fromarray(image)
    rgb = np.array(
        image.resize((size, size), Image.Resampling.BILINEAR), dtype=np.float32
    )
    return torch.from_numpy(rgb).permute(2, 0, 1).to(device) / 255, annotations.to(
        device
    )


@torch.inference_mode()
def evaluate(model, samples, size, device, threshold):
    model.eval()
    anchors = make_anchors(size, device)

    def predict(image):
        prediction = [head[0] for head in model(image[None])]
        return decode(prediction, anchors, threshold)

    return score_detector(predict, samples, size, device)


@torch.inference_mode()
def score_detector(predict, samples, size, device):
    """Score detections in descending confidence order on identical resized inputs."""
    tp = fp = total = landmark_count = 0
    error_sum = 0.0
    for sample in samples:
        image, gt = sample_at(sample, size, device)
        boxes, landmarks = predict(image)
        total += len(gt)
        matched = torch.zeros(len(gt), dtype=torch.bool, device=device)
        overlaps = box_iou(boxes, gt[:, :4])
        for i in range(len(boxes)):
            if len(gt):
                score, index = overlaps[i].masked_fill(matched, -1).max(dim=0)
                if score >= 0.5:
                    matched[index] = True
                    tp += 1
                    points = gt[index, 4:].view(5, 2)
                    eye_distance = torch.linalg.vector_norm(points[0] - points[1])
                    if eye_distance > 0:
                        error_sum += float(
                            torch.linalg.vector_norm(
                                landmarks[i] - points, dim=1
                            ).mean()
                            / eye_distance
                        )
                        landmark_count += 1
                    continue
            fp += 1
    return {
        "images": len(samples),
        "annotated_faces": total,
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": total - tp,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / total if total else None,
        "landmark_nme": error_sum / landmark_count if landmark_count else None,
        "landmark_matched_faces": landmark_count,
    }


def run(args):
    if (
        args.epochs < 1
        or args.batch_size < 1
        or any(s < 64 or s % 32 for s in args.sizes)
    ):
        raise ValueError(
            "Use positive epochs and batch size, and image sizes divisible by 32 and >=64"
        )
    if not 0 <= args.score_threshold <= 1:
        raise ValueError("Score threshold must be in [0,1]")
    torch.manual_seed(args.seed)
    use_cuda = str(args.device).startswith("cuda")
    torch.use_deterministic_algorithms(True, warn_only=use_cuda)
    samples, digest = (
        synthetic_samples() if args.synthetic_smoke else read_manifest(args.manifest)
    )
    config = {
        "manifest_sha256": digest,
        "variant": args.variant,
        "sizes": args.sizes,
        "seed": args.seed,
        "batch_size": args.batch_size,
        "score_threshold": args.score_threshold,
        "synthetic": bool(args.synthetic_smoke),
        "device": args.device,
        "torch_version": str(torch.__version__),
    }
    model = K2UFINStageA(args.variant).to(args.device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
    output_dir = resolve_safe_path(args.output, label="output directory")
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / (
        "synthetic-stage-a.pt" if args.synthetic_smoke else "experimental-stage-a.pt"
    )
    start = 0
    if args.resume:
        checkpoint = torch.load(target, map_location=args.device, weights_only=True)
        if checkpoint["config"] != config:
            raise ValueError(
                "Checkpoint does not match manifest, mode or training configuration"
            )
        model.load_state_dict(checkpoint["model"])
        optimizer.load_state_dict(checkpoint["optimizer"])
        start = checkpoint["epoch"]
    elif target.exists():
        raise FileExistsError(f"Use --resume or a fresh output directory for {target}")
    if start >= args.epochs:
        raise ValueError("--epochs must exceed the completed checkpoint epoch")
    for epoch in range(start, args.epochs):
        model.train()
        generator = torch.Generator().manual_seed(args.seed + epoch)
        order = torch.randperm(len(samples["train"]), generator=generator).tolist()
        loss_sum = 0.0
        for step, offset in enumerate(range(0, len(order), args.batch_size)):
            size = args.sizes[(epoch + step) % len(args.sizes)]
            images, targets = zip(
                *(
                    sample_at(samples["train"][i], size, args.device)
                    for i in order[offset : offset + args.batch_size]
                )
            )
            prediction = model(torch.stack(images))
            anchors = make_anchors(size, args.device)
            loss = torch.stack(
                [
                    loss_for_image(tuple(p[i] for p in prediction), anchors, gt)
                    for i, gt in enumerate(targets)
                ]
            ).mean()
            if not torch.isfinite(loss):
                raise ValueError("Non-finite detector loss")
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            optimizer.step()
            loss_sum += loss.item() * len(images)
        metrics = evaluate(
            model,
            samples["validation"],
            args.sizes[0],
            args.device,
            args.score_threshold,
        )
        report = {
            "config": config,
            "epoch": epoch + 1,
            "training_loss": loss_sum / len(order),
            "validation": metrics,
            "production_approved": False,
        }
        tmp = target.with_suffix(".tmp")
        torch.save(
            dict(**report, model=model.state_dict(), optimizer=optimizer.state_dict()),
            tmp,
        )
        os.replace(tmp, target)
        print(json.dumps(report, sort_keys=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--manifest", type=Path)
    inputs.add_argument("--synthetic-smoke", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--sizes", type=int, nargs="+", default=[320, 384])
    parser.add_argument("--variant", choices=("nano", "small", "base"), default="nano")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--score-threshold", type=float, default=0.5)
    run(parser.parse_args())
