#!/usr/bin/env python3
"""
KATKAM — Licensed Dataset Preparation & 4-Partition Identity-Disjoint Manifest Builder.

Performs:
1. Folder scan of `<identity_id>/<image>` under an explicitly scoped `K2_DATASET_BASE_DIR`.
2. Exact SHA-256 duplicate detection across all images (drops cross-identity duplicates; reports counts).
3. Perceptual 64-bit dHash near-duplicate detection across identities (flags for human review).
4. Strictly identity-disjoint 4-partition split: `train`, `dev`, `calibration`, `sealed_eval`.
   Assigns `train` role to `train` split, and alternating `gallery`/`probe` roles inside every
   evaluation split (zero raw PII stored — opaque pseudonymous identity hashes).
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import random
import sys

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "research" / "k2_ufin"))

from dataset_manifest import resolve_safe_path

VALID_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _dhash_64(path: Path) -> str:
    with Image.open(path) as im:
        gray = im.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
        arr = np.asarray(gray, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    bits = 0
    for b in diff.reshape(-1):
        bits = (bits << 1) | int(b)
    return f"{bits:016x}"


def prepare_four_partition_manifest(
    data_dir: Path,
    output_manifest: Path,
    *,
    protocol_id: str = "katkam_licensed_v1",
    seed: int = 42,
    train_frac: float = 0.60,
    dev_frac: float = 0.15,
    cal_frac: float = 0.15,
) -> dict[str, object]:
    """Build an identity-disjoint 4-partition manifest with duplicate & near-duplicate audits."""
    if not (0.0 < train_frac < 1.0 and 0.0 < dev_frac < 1.0 and 0.0 < cal_frac < 1.0):
        raise ValueError("Split fractions must lie strictly in (0, 1).")
    if train_frac + dev_frac + cal_frac >= 1.0:
        raise ValueError("train_frac + dev_frac + cal_frac must leave a positive fraction for sealed_eval.")

    id_dirs = sorted(p for p in data_dir.iterdir() if p.is_dir())
    if len(id_dirs) < 8:
        raise ValueError(
            f"4-partition identity-disjoint split requires >= 8 identity folders, found {len(id_dirs)}."
        )

    sha_to_ids: dict[str, set[str]] = defaultdict(set)
    dhash_to_ids: dict[str, set[str]] = defaultdict(set)
    records_by_id: dict[str, list[dict[str, str]]] = {}

    exact_dups_skipped = 0
    seen_sha_global: set[str] = set()
    for d in id_dirs:
        opaque_id = f"id_{hashlib.sha256(d.name.encode('utf-8')).hexdigest()[:12]}"
        imgs = sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in VALID_EXTS)
        for p in imgs:
            sha = _sha256_file(p)
            sha_to_ids[sha].add(opaque_id)
            if sha in seen_sha_global:
                exact_dups_skipped += 1
                continue
            seen_sha_global.add(sha)
            dh = _dhash_64(p)
            dhash_to_ids[dh].add(opaque_id)
            records_by_id.setdefault(opaque_id, []).append({
                "rel_path": p.relative_to(data_dir).as_posix(),
                "sha256": sha,
                "dhash": dh,
                "identity_id": opaque_id,
            })

    # Keep only identities with >= 2 unique images so eval splits have both gallery & probe.
    eligible_ids = sorted(uid for uid, items in records_by_id.items() if len(items) >= 2)
    if len(eligible_ids) < 8:
        raise ValueError(f"Need >= 8 identities with >= 2 unique images, found {len(eligible_ids)}.")

    rng = random.Random(seed)
    rng.shuffle(eligible_ids)
    n = len(eligible_ids)
    n_train = max(2, int(round(n * train_frac)))
    n_dev = max(2, int(round(n * dev_frac)))
    n_cal = max(2, int(round(n * cal_frac)))
    while n_train + n_dev + n_cal > n - 2:
        n_train -= 1

    split_map: dict[str, str] = {}
    for uid in eligible_ids[:n_train]:
        split_map[uid] = "train"
    for uid in eligible_ids[n_train : n_train + n_dev]:
        split_map[uid] = "dev"
    for uid in eligible_ids[n_train + n_dev : n_train + n_dev + n_cal]:
        split_map[uid] = "calibration"
    for uid in eligible_ids[n_train + n_dev + n_cal :]:
        split_map[uid] = "sealed_eval"

    samples = []
    counts: dict[str, int] = defaultdict(int)
    for uid in eligible_ids:
        split = split_map[uid]
        items = records_by_id[uid]
        for idx, rec in enumerate(items):
            role = "train" if split == "train" else ("gallery" if idx == 0 else "probe")
            samples.append({
                "sample_id": f"{rec['sha256'][:16]}",
                "identity_id": uid,
                "capture_session": f"ses_{uid}_{idx}",
                "device_id": "dataset_import",
                "sha256": rec["sha256"],
                "dhash": rec["dhash"],
                "rel_path": rec["rel_path"],
                "split": split,
                "role": role,
            })
            counts[split] += 1

    cross_id_exact = sum(1 for s in sha_to_ids.values() if len(s) > 1)
    cross_id_near = sum(1 for s in dhash_to_ids.values() if len(s) > 1)
    manifest = {
        "protocol_id": protocol_id,
        "version": "1.0",
        "hash_algorithm": "sha256",
        "seed": seed,
        "summary": {
            "eligible_identities": len(eligible_ids),
            "exact_duplicates_skipped": exact_dups_skipped,
            "cross_identity_exact_collisions": cross_id_exact,
            "cross_identity_dhash_near_dups": cross_id_near,
            "split_counts": dict(counts),
        },
        "samples": samples,
    }
    output_manifest.parent.mkdir(parents=True, exist_ok=True)
    output_manifest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest["summary"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output-manifest", type=Path, required=True)
    parser.add_argument("--protocol-id", type=str, default="katkam_licensed_v1")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    safe_data = resolve_safe_path(args.data_dir, label="licensed dataset directory")
    safe_out = resolve_safe_path(args.output_manifest, label="output manifest")
    summary = prepare_four_partition_manifest(safe_data, safe_out, protocol_id=args.protocol_id, seed=args.seed)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
