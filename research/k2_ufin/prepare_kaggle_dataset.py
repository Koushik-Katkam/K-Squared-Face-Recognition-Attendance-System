#!/usr/bin/env python3
"""Prepare and align multi-source identity folders into a deduplicated K²-UFIN Stage B dataset."""

import argparse
import csv
import hashlib
import json
import os
import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from dataset_manifest import (
    NearDuplicateIndex,
    build_dataset_manifest,
    resolve_safe_path,
)
from PIL import Image, ImageOps

VALID_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
YUNET_DEFAULT_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"

# Canonical ArcFace 112x112 5-point facial landmarks (left eye, right eye, nose, mouth L/R).
REFERENCE_5_PTS = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
)


def _sanitize_identity_name(raw_name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name.strip()).strip("._")
    if not cleaned or cleaned in (".", ".."):
        raise ValueError(f"Unsafe identity directory name: {raw_name!r}")
    return cleaned


def _compute_dhash64_image(image: Image.Image) -> int:
    gray = image.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    pixels = list(gray.get_flattened_data()) if hasattr(gray, "get_flattened_data") else list(gray.getdata())
    bits = 0
    for row in range(8):
        row_start = row * 9
        for col in range(8):
            bits = (bits << 1) | (1 if pixels[row_start + col] > pixels[row_start + col + 1] else 0)
    return bits


def _load_yunet_detector(yunet_path: Path, expected_sha256: str | None):
    import cv2

    safe_yunet = resolve_safe_path(yunet_path, label="YuNet model")
    if not safe_yunet.is_file():
        raise FileNotFoundError(f"YuNet model not found: {safe_yunet}")
    digest = hashlib.sha256(safe_yunet.read_bytes()).hexdigest()
    if expected_sha256 and digest != expected_sha256:
        raise ValueError(f"YuNet SHA-256 mismatch: expected {expected_sha256}, got {digest}")
    return cv2.FaceDetectorYN.create(str(safe_yunet), "", (320, 320), 0.5, 0.3, 50)


def _align_image(image: Image.Image, target_size: int, detector=None) -> tuple[Image.Image, bool]:
    """Align face via 5-point landmarks if YuNet detects one; otherwise center-crop and resize."""
    rgb_img = ImageOps.exif_transpose(image).convert("RGB")
    if detector is not None:
        import cv2

        bgr = cv2.cvtColor(np.array(rgb_img), cv2.COLOR_RGB2BGR)
        h, w = bgr.shape[:2]
        detector.setInputSize((w, h))
        _, faces = detector.detect(bgr)
        if faces is not None and len(faces) > 0:
            # Prefer highest-confidence primary face.
            face = faces[int(np.argmax(faces[:, -1]))]
            landmarks = face[4:14].reshape((5, 2)).astype(np.float32)
            scale = target_size / 112.0
            matrix, _ = cv2.estimateAffinePartial2D(landmarks, REFERENCE_5_PTS * scale, method=cv2.LMEDS)
            if matrix is not None:
                warped = cv2.warpAffine(bgr, matrix, (target_size, target_size), borderValue=0.0)
                return Image.fromarray(cv2.cvtColor(warped, cv2.COLOR_BGR2RGB)), True
            x1, y1 = max(0, int(face[0])), max(0, int(face[1]))
            x2, y2 = min(w, x1 + int(face[2])), min(h, y1 + int(face[3]))
            if x2 > x1 and y2 > y1:
                cropped = rgb_img.crop((x1, y1, x2, y2)).resize((target_size, target_size), Image.Resampling.BILINEAR)
                return cropped, True

    w, h = rgb_img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    cropped = rgb_img.crop((left, top, left + side, top + side)).resize(
        (target_size, target_size), Image.Resampling.BILINEAR
    )
    return cropped, False


def _read_source_labels(source_root: Path) -> dict[str, tuple[str, str]]:
    manifest = source_root / "labels_manifest.csv"
    labels: dict[str, tuple[str, str]] = {}
    if not manifest.is_file():
        return labels
    with open(manifest, "r", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            rel = (row.get("rel_path") or "").strip().replace("\\", "/")
            if rel and ".." not in Path(rel).parts:
                labels[rel] = ((row.get("quality_score") or "").strip(), (row.get("is_spoof") or "").strip())
    return labels


def _derive_source_tags(safe_sources: Sequence[Path], source_tags: Sequence[str] | None = None) -> list[str]:
    """Build unique, dataset-qualified source tags without collapsing generic names like 'train'."""
    if source_tags is not None:
        if len(source_tags) != len(safe_sources):
            raise ValueError("source_tags length must match sources length")
        raw_tags = [_sanitize_identity_name(t) for t in source_tags]
    else:
        generic_names = {"train", "training", "val", "validation", "test", "data", "dataset", "images", "imgs", "raw"}
        raw_tags = []
        for src in safe_sources:
            base = _sanitize_identity_name(src.name)
            if src.name.lower() in generic_names and src.parent != src:
                parent_tag = _sanitize_identity_name(src.parent.name)
                raw_tags.append(f"{parent_tag}_{base}")
            else:
                raw_tags.append(base)
    seen_counts: dict[str, int] = {}
    unique_tags: list[str] = []
    for tag in raw_tags:
        count = seen_counts.get(tag, 0) + 1
        seen_counts[tag] = count
        unique_tags.append(tag if count == 1 else f"{tag}_s{count}")
    return unique_tags


def _process_identity_candidates(
    identity: str,
    candidates: list[tuple[Path, str, tuple[str, str]]],
    *,
    target_size: int,
    min_images: int,
    max_images_per_id: int,
    detector,
    pil_fmt: str,
    require_alignment: bool,
    seen_sha: set[str],
    near_index: NearDuplicateIndex,
    stats: dict,
    progress_every: int,
) -> list[tuple[bytes, int, str, tuple[str, str], bool]] | None:
    from io import BytesIO

    accepted: list[tuple[bytes, int, str, tuple[str, str], bool]] = []
    for img_path, src_tag, aux in candidates:
        if max_images_per_id > 0 and len(accepted) >= max_images_per_id:
            break
        stats["_scanned"] += 1
        if progress_every > 0 and stats["_scanned"] % progress_every == 0:
            print(
                f"[Prep] scanned={stats['_scanned']} | identities={stats['identities_written']} | "
                f"holdout={stats['holdout_identities_written']} | written={stats['images_written']} | "
                f"dups={stats['images_skipped_duplicate']}",
                flush=True,
            )
        try:
            with Image.open(img_path) as im:
                im.load()
                processed, aligned = _align_image(im, target_size, detector=detector)
        except (OSError, ValueError):
            stats["images_skipped_unreadable"] += 1
            continue

        if require_alignment and not aligned:
            stats["images_skipped_unaligned"] += 1
            continue

        buf = BytesIO()
        if pil_fmt == "JPEG":
            processed.save(buf, format="JPEG", quality=95)
        else:
            processed.save(buf, format="PNG")
        img_bytes = buf.getvalue()
        sha = hashlib.sha256(img_bytes).hexdigest()
        with Image.open(BytesIO(img_bytes)) as encoded_im:
            dhash = _compute_dhash64_image(encoded_im)

        if sha in seen_sha or next(near_index.matches(dhash), None) is not None:
            stats["images_skipped_duplicate"] += 1
            continue

        seen_sha.add(sha)
        near_index.add(dhash)
        accepted.append((img_bytes, len(accepted), src_tag, aux, aligned))

    if len(accepted) < min_images:
        stats["identities_skipped_min_images"] += 1
        return None
    return accepted


def prepare_dataset(
    sources: Sequence[str | Path],
    output_dir: str | Path,
    *,
    target_size: int = 112,
    min_images: int = 2,
    max_images_per_id: int = 0,
    max_identities: int = 0,
    dedup_radius: int = 4,
    yunet_model: str | Path | None = None,
    yunet_sha256: str | None = None,
    image_format: str = "png",
    progress_every: int = 500,
    source_tags: Sequence[str] | None = None,
    qualify_single_source: bool = False,
    balanced_sources: bool = True,
    require_alignment: bool = False,
    holdout_dir: str | Path | None = None,
    holdout_identities: int = 0,
    seed: int = 42,
) -> dict:
    """Curate, align, and deduplicate facial identity folders for Stage B training."""
    import random
    import statistics

    if target_size < 64 or min_images < 1:
        raise ValueError("target_size must be >= 64 and min_images >= 1")
    if holdout_identities < 0 or (holdout_identities > 0 and holdout_dir is None):
        raise ValueError("holdout_dir must be specified when holdout_identities > 0")
    fmt = image_format.lower()
    if fmt not in ("png", "jpg", "jpeg"):
        raise ValueError("image_format must be 'png' or 'jpg'")
    pil_fmt = "PNG" if fmt == "png" else "JPEG"
    ext = "png" if fmt == "png" else "jpg"

    safe_sources = [resolve_safe_path(src, label="source dataset") for src in sources]
    for src in safe_sources:
        if not src.is_dir():
            raise FileNotFoundError(f"Source directory does not exist: {src}")

    safe_output = resolve_safe_path(output_dir, label="output dataset")
    safe_output.mkdir(parents=True, exist_ok=True)
    safe_holdout: Path | None = None
    if holdout_dir is not None and holdout_identities > 0:
        safe_holdout = resolve_safe_path(holdout_dir, label="holdout evaluation dataset")
        safe_holdout.mkdir(parents=True, exist_ok=True)

    detector = _load_yunet_detector(Path(yunet_model), yunet_sha256) if yunet_model else None
    resolved_tags = _derive_source_tags(safe_sources, source_tags=source_tags)
    use_prefix = len(safe_sources) > 1 or qualify_single_source or source_tags is not None

    # Gather eligible raw candidates grouped by dataset-qualified identity, using concurrent os.scandir.
    per_source_identities: list[list[tuple[str, str, list[tuple[Path, str, tuple[str, str]]]]]] = []
    skipped_raw_min = 0
    eligible_cap_per_source = (max_identities + holdout_identities) * 2 if max_identities > 0 else 0

    def _scan_one_identity(args_tuple: tuple[Path, str, dict[str, tuple[str, str]]]):
        id_dir, tag, src_labels = args_tuple
        img_names: list[str] = []
        with os.scandir(id_dir) as it:
            for entry in it:
                if entry.is_file(follow_symlinks=False) and os.path.splitext(entry.name)[1].lower() in VALID_EXTS:
                    img_names.append(entry.name)
        if len(img_names) < min_images:
            return None
        img_names.sort()
        safe_id = _sanitize_identity_name(id_dir.name)
        merged_id = f"{tag}__{safe_id}" if use_prefix else safe_id
        cands = [
            (id_dir / fname, tag, src_labels.get(f"{id_dir.name}/{fname}", ("", "")))
            for fname in img_names
        ]
        return merged_id, tag, cands

    for src_idx, src in enumerate(safe_sources):
        tag = resolved_tags[src_idx]
        src_labels = _read_source_labels(src)
        with os.scandir(src) as it:
            id_dirs = sorted(
                (Path(entry.path) for entry in it if entry.is_dir(follow_symlinks=False)),
                key=lambda p: p.name,
            )
        if balanced_sources:
            random.Random(seed + src_idx).shuffle(id_dirs)

        print(f"[Prep] Indexing {len(id_dirs)} folders from source '{tag}'...", flush=True)
        items: list[tuple[str, str, list[tuple[Path, str, tuple[str, str]]]]] = []
        chunk_size = 256
        with ThreadPoolExecutor(max_workers=16) as pool:
            for start in range(0, len(id_dirs), chunk_size):
                if eligible_cap_per_source > 0 and len(items) >= eligible_cap_per_source:
                    break
                chunk = [(d, tag, src_labels) for d in id_dirs[start : start + chunk_size]]
                for res in pool.map(_scan_one_identity, chunk):
                    if res is None:
                        skipped_raw_min += 1
                    else:
                        items.append(res)
        print(f"[Prep] Indexed source '{tag}': eligible={len(items)} (skipped_sparse={skipped_raw_min})", flush=True)
        per_source_identities.append(items)

    # Interleave identities across datasets round-robin so no source starves the identity cap.
    ordered_identities: list[tuple[str, str, list[tuple[Path, str, tuple[str, str]]]]] = []
    if balanced_sources and len(per_source_identities) > 1:
        max_len = max((len(lst) for lst in per_source_identities), default=0)
        for idx in range(max_len):
            for lst in per_source_identities:
                if idx < len(lst):
                    ordered_identities.append(lst[idx])
    else:
        for lst in per_source_identities:
            ordered_identities.extend(lst)

    seen_sha: set[str] = set()
    near_index = NearDuplicateIndex(radius=dedup_radius)
    stats = {
        "identities_written": 0,
        "holdout_identities_written": 0,
        "identities_skipped_min_images": skipped_raw_min,
        "images_written": 0,
        "holdout_images_written": 0,
        "images_aligned_with_yunet": 0,
        "images_skipped_unaligned": 0,
        "images_skipped_unreadable": 0,
        "images_skipped_duplicate": 0,
        "min_images_threshold": min_images,
        "require_alignment": require_alignment,
        "source_breakdown": {tag: {"train_identities": 0, "train_images": 0, "holdout_identities": 0, "holdout_images": 0} for tag in resolved_tags},
        "_scanned": 0,
    }
    label_rows: list[tuple[str, str, str]] = []
    holdout_label_rows: list[tuple[str, str, str]] = []
    counts_per_train_id: list[int] = []

    # Step 1: Reserve untouched holdout identities first (never seen in train/val), balanced across sources.
    holdout_written = 0
    cursor = 0
    if safe_holdout is not None and holdout_identities > 0:
        while cursor < len(ordered_identities) and holdout_written < holdout_identities:
            identity, src_tag, candidates = ordered_identities[cursor]
            cursor += 1
            accepted = _process_identity_candidates(
                identity,
                candidates,
                target_size=target_size,
                min_images=min_images,
                max_images_per_id=max_images_per_id,
                detector=detector,
                pil_fmt=pil_fmt,
                require_alignment=require_alignment,
                seen_sha=seen_sha,
                near_index=near_index,
                stats=stats,
                progress_every=progress_every,
            )
            if accepted is None:
                continue
            id_out = (safe_holdout / identity).resolve()
            if not id_out.is_relative_to(safe_holdout):
                raise ValueError("Holdout identity directory escaped output root")
            id_out.mkdir(parents=True, exist_ok=True)
            for img_bytes, idx, tag, aux, aligned in accepted:
                fname = f"{tag}_{idx:04d}.{ext}"
                (id_out / fname).write_bytes(img_bytes)
                stats["holdout_images_written"] += 1
                if aligned:
                    stats["images_aligned_with_yunet"] += 1
                if aux[0] or aux[1]:
                    holdout_label_rows.append((f"{identity}/{fname}", aux[0], aux[1]))
            stats["holdout_identities_written"] += 1
            stats["source_breakdown"][src_tag]["holdout_identities"] += 1
            stats["source_breakdown"][src_tag]["holdout_images"] += len(accepted)
            holdout_written += 1

    # Step 2: Populate training/validation identities from remaining disjoint identities.
    for identity, src_tag, candidates in ordered_identities[cursor:]:
        if max_identities > 0 and stats["identities_written"] >= max_identities:
            break
        accepted = _process_identity_candidates(
            identity,
            candidates,
            target_size=target_size,
            min_images=min_images,
            max_images_per_id=max_images_per_id,
            detector=detector,
            pil_fmt=pil_fmt,
            require_alignment=require_alignment,
            seen_sha=seen_sha,
            near_index=near_index,
            stats=stats,
            progress_every=progress_every,
        )
        if accepted is None:
            continue

        id_out = (safe_output / identity).resolve()
        if not id_out.is_relative_to(safe_output):
            raise ValueError("Identity directory escaped output root")
        id_out.mkdir(parents=True, exist_ok=True)

        for img_bytes, idx, tag, aux, aligned in accepted:
            fname = f"{tag}_{idx:04d}.{ext}"
            (id_out / fname).write_bytes(img_bytes)
            stats["images_written"] += 1
            if aligned:
                stats["images_aligned_with_yunet"] += 1
            if aux[0] or aux[1]:
                label_rows.append((f"{identity}/{fname}", aux[0], aux[1]))

        stats["identities_written"] += 1
        counts_per_train_id.append(len(accepted))
        stats["source_breakdown"][src_tag]["train_identities"] += 1
        stats["source_breakdown"][src_tag]["train_images"] += len(accepted)

    stats.pop("_scanned", None)
    if stats["identities_written"] == 0:
        raise ValueError("No identities satisfied min_images and deduplication filters.")

    stats["images_per_identity"] = {
        "min": min(counts_per_train_id),
        "median": float(statistics.median(counts_per_train_id)),
        "mean": round(float(statistics.mean(counts_per_train_id)), 2),
        "max": max(counts_per_train_id),
    }

    if label_rows:
        with open(safe_output / "labels_manifest.csv", "w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["rel_path", "quality_score", "is_spoof"])
            writer.writerows(label_rows)
    if safe_holdout is not None and holdout_label_rows:
        with open(safe_holdout / "labels_manifest.csv", "w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["rel_path", "quality_score", "is_spoof"])
            writer.writerows(holdout_label_rows)

    manifest = build_dataset_manifest(
        safe_output,
        near_dup_hamming_threshold=dedup_radius,
        output_manifest_path=safe_output / "dataset_manifest.json",
    )
    stats["manifest_path"] = str(safe_output / "dataset_manifest.json")
    stats["manifest_exact_duplicates"] = manifest["exact_duplicate_count"]
    stats["manifest_near_duplicates"] = manifest["near_duplicate_count"]

    if safe_holdout is not None and stats["holdout_identities_written"] > 0:
        holdout_manifest = build_dataset_manifest(
            safe_holdout,
            near_dup_hamming_threshold=dedup_radius,
            output_manifest_path=safe_holdout / "dataset_manifest.json",
        )
        stats["holdout_manifest_path"] = str(safe_holdout / "dataset_manifest.json")
        stats["holdout_exact_duplicates"] = holdout_manifest["exact_duplicate_count"]
        stats["holdout_near_duplicates"] = holdout_manifest["near_duplicate_count"]

    (safe_output / "dataset_composition.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", nargs="+", required=True, help="One or more <id>/<image> dataset roots")
    parser.add_argument("--source-tags", nargs="+", default=None, help="Optional dataset-qualified prefix tags matching --sources")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--target-size", type=int, default=112)
    parser.add_argument("--min-images", type=int, default=2)
    parser.add_argument("--max-images-per-id", type=int, default=0)
    parser.add_argument("--max-identities", type=int, default=0)
    parser.add_argument("--dedup-radius", type=int, default=4)
    parser.add_argument("--yunet-model", type=Path, default=None)
    parser.add_argument("--yunet-sha256", type=str, default=None)
    parser.add_argument("--image-format", choices=("png", "jpg"), default="png")
    parser.add_argument("--require-alignment", action="store_true", help="Quarantine faces where YuNet 5-pt alignment fails")
    parser.add_argument("--holdout-dir", type=Path, default=None, help="Optional disjoint identity holdout evaluation directory")
    parser.add_argument("--holdout-identities", type=int, default=0, help="Number of unseen identities reserved in --holdout-dir")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    result = prepare_dataset(
        args.sources,
        args.output,
        target_size=args.target_size,
        min_images=args.min_images,
        max_images_per_id=args.max_images_per_id,
        max_identities=args.max_identities,
        dedup_radius=args.dedup_radius,
        yunet_model=args.yunet_model,
        yunet_sha256=args.yunet_sha256,
        image_format=args.image_format,
        source_tags=args.source_tags,
        require_alignment=args.require_alignment,
        holdout_dir=args.holdout_dir,
        holdout_identities=args.holdout_identities,
        seed=args.seed,
    )
    print(json.dumps(result, indent=2))
