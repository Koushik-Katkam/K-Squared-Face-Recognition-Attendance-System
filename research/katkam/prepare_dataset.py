#!/usr/bin/env python3
"""
KATKAM — Licensed Dataset Preparation & Authoritative 4-Partition Manifest Builder.

Blocking invariants enforced:
1. Exact cross-identity duplicates (same SHA-256 under >1 identity folder) are COMPLETELY
   EXCLUDED from the manifest (never silently assigned to whichever folder sorts first).
   Opaque hash collision details are written to an optional private review file (no raw PII logged).
2. Intra-identity exact duplicates are deduplicated to one canonical entry.
3. Cross-identity 64-bit dHash near-duplicates are flagged (opaque hashes only) for private review.
4. Splits WHOLE identities into strictly disjoint `train`, `dev`, `calibration`, `sealed_eval`.
5. Inside `calibration` and `sealed_eval`, splits identities into EXPLICITLY DISJOINT
   `enrolled` (1 gallery + >=1 probe) vs `unknown` (probe-only, never in gallery) groups!
6. NEVER fabricates `capture_session` metadata: uses real values only when supplied via
   `--session-map-jsonl`, otherwise records `null` and `capture_session_source: "unspecified"`.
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


def _load_session_map(session_map_jsonl: Path | None) -> dict[str, str]:
    if session_map_jsonl is None:
        return {}
    safe_path = resolve_safe_path(session_map_jsonl, label="session map manifest")
    if not safe_path.is_file():
        raise FileNotFoundError(f"Session map manifest not found: {safe_path}")
    mapping: dict[str, str] = {}
    for line in safe_path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        rec = json.loads(raw)
        rel = str(rec.get("rel_path", "")).replace("\\", "/").strip()
        ses = str(rec.get("capture_session", "")).strip()
        if rel and ses:
            mapping[rel] = ses
    return mapping


def _partition_open_set_identities(ids: list[str], unknown_frac: float = 0.5) -> tuple[set[str], set[str]]:
    """Split an evaluation partition's identities into disjoint enrolled vs unknown sets."""
    if len(ids) < 4:
        raise ValueError(
            f"Open-set evaluation partition requires >= 4 identities (enrolled>=2, unknown>=2), got {len(ids)}."
        )
    n_unknown = max(2, int(round(len(ids) * unknown_frac)))
    n_unknown = min(n_unknown, len(ids) - 2)
    unknown_ids = set(ids[:n_unknown])
    enrolled_ids = set(ids[n_unknown:])
    assert not (enrolled_ids & unknown_ids)
    return enrolled_ids, unknown_ids


def prepare_four_partition_manifest(
    data_dir: Path,
    output_manifest: Path,
    *,
    protocol_id: str = "katkam_licensed_v1",
    seed: int = 42,
    train_frac: float = 0.50,
    dev_frac: float = 0.14,
    cal_frac: float = 0.18,
    unknown_frac: float = 0.50,
    session_map_jsonl: Path | None = None,
    collision_report_path: Path | None = None,
) -> dict[str, object]:
    """Build an authoritative 4-partition manifest with duplicate exclusion & open-set groups."""
    if not (0.0 < train_frac < 1.0 and 0.0 < dev_frac < 1.0 and 0.0 < cal_frac < 1.0):
        raise ValueError("Split fractions must lie strictly in (0, 1).")
    if train_frac + dev_frac + cal_frac >= 1.0:
        raise ValueError("train_frac + dev_frac + cal_frac must leave a positive fraction for sealed_eval.")

    id_dirs = sorted(p for p in data_dir.iterdir() if p.is_dir())
    if len(id_dirs) < 12:
        raise ValueError(
            f"Open-set 4-partition split requires >= 12 identity folders "
            f"(train>=2, dev>=2, cal>=4 [2 enrolled + 2 unknown], sealed_eval>=4 [2 enrolled + 2 unknown]), "
            f"found {len(id_dirs)}."
        )

    session_map = _load_session_map(session_map_jsonl)

    # Pass 1: hash every image so cross-identity collisions are identified globally before admission.
    all_files: list[tuple[str, Path, str, str]] = []
    sha_to_ids: dict[str, set[str]] = defaultdict(set)
    for d in id_dirs:
        opaque_id = f"id_{hashlib.sha256(d.name.encode('utf-8')).hexdigest()[:12]}"
        for p in sorted(f for f in d.iterdir() if f.is_file() and f.suffix.lower() in VALID_EXTS):
            sha = _sha256_file(p)
            rel = p.relative_to(data_dir).as_posix()
            sha_to_ids[sha].add(opaque_id)
            all_files.append((opaque_id, p, rel, sha))

    cross_id_collision_shas = {sha for sha, ids in sha_to_ids.items() if len(ids) > 1}
    dhash_to_ids: dict[str, set[str]] = defaultdict(set)
    records_by_id: dict[str, list[dict[str, str | None]]] = {}
    seen_sha_admitted: set[str] = set()

    cross_id_excluded_count = 0
    intra_id_dups_removed = 0

    for opaque_id, p, rel, sha in all_files:
        if sha in cross_id_collision_shas:
            cross_id_excluded_count += 1
            continue
        if sha in seen_sha_admitted:
            intra_id_dups_removed += 1
            continue
        seen_sha_admitted.add(sha)
        dh = _dhash_64(p)
        dhash_to_ids[dh].add(opaque_id)
        real_ses = session_map.get(rel)
        records_by_id.setdefault(opaque_id, []).append({
            "rel_path": rel,
            "sha256": sha,
            "dhash": dh,
            "identity_id": opaque_id,
            "capture_session": real_ses if real_ses else None,
        })

    cross_id_near_dhashes = sorted(dh for dh, ids in dhash_to_ids.items() if len(ids) > 1)

    if collision_report_path is not None:
        collision_report_path.parent.mkdir(parents=True, exist_ok=True)
        collision_report_path.write_text(
            json.dumps({
                "note": "Opaque hash digests only — resolve privately outside version control.",
                "cross_identity_exact_sha256_excluded": sorted(cross_id_collision_shas),
                "cross_identity_dhash_near_dups_flagged": cross_id_near_dhashes,
            }, indent=2),
            encoding="utf-8",
        )

    # Require >= 2 unique images per eligible identity so every enrolled/dev ID has gallery+probe.
    eligible_ids = sorted(uid for uid, items in records_by_id.items() if len(items) >= 2)
    if len(eligible_ids) < 12:
        raise ValueError(
            f"Need >= 12 eligible identities (>=2 unique collision-free images each), found {len(eligible_ids)}."
        )

    rng = random.Random(seed)
    rng.shuffle(eligible_ids)
    n = len(eligible_ids)
    n_cal = max(4, int(round(n * cal_frac)))
    n_eval = max(4, int(round(n - max(2, int(round(n * train_frac))) - max(2, int(round(n * dev_frac))) - n_cal)))
    n_dev = max(2, int(round(n * dev_frac)))
    n_train = n - n_dev - n_cal - n_eval
    while n_train < 2 and n_eval > 4:
        n_eval -= 1
        n_train += 1
    while n_train < 2 and n_cal > 4:
        n_cal -= 1
        n_train += 1
    while n_train < 2 and n_dev > 2:
        n_dev -= 1
        n_train += 1

    split_ids = {
        "train": eligible_ids[:n_train],
        "dev": eligible_ids[n_train : n_train + n_dev],
        "calibration": eligible_ids[n_train + n_dev : n_train + n_dev + n_cal],
        "sealed_eval": eligible_ids[n_train + n_dev + n_cal :],
    }

    cal_enrolled, cal_unknown = _partition_open_set_identities(split_ids["calibration"], unknown_frac)
    eval_enrolled, eval_unknown = _partition_open_set_identities(split_ids["sealed_eval"], unknown_frac)

    samples = []
    counts: dict[str, int] = defaultdict(int)
    open_set_counts: dict[str, dict[str, int]] = {
        "calibration": {"enrolled_ids": len(cal_enrolled), "unknown_ids": len(cal_unknown)},
        "sealed_eval": {"enrolled_ids": len(eval_enrolled), "unknown_ids": len(eval_unknown)},
    }
    excluded_shas = set(cross_id_collision_shas)
    seen_manifest_shas: set[str] = set()

    for split, uids in split_ids.items():
        for uid in uids:
            items = records_by_id[uid]
            if split == "train":
                open_set_group = "train"
            elif split == "dev":
                open_set_group = "dev"
            elif split == "calibration":
                open_set_group = "enrolled" if uid in cal_enrolled else "unknown"
            else:
                open_set_group = "enrolled" if uid in eval_enrolled else "unknown"

            for idx, rec in enumerate(items):
                sha = str(rec["sha256"])
                assert sha not in excluded_shas, "Excluded duplicate SHA-256 leaked into manifest!"
                assert sha not in seen_manifest_shas, "Duplicate SHA-256 leaked into manifest!"
                seen_manifest_shas.add(sha)

                if split == "train":
                    role = "train"
                elif open_set_group == "unknown":
                    role = "probe"  # Unknown identities are NEVER enrolled in gallery!
                else:
                    role = "gallery" if idx == 0 else "probe"

                samples.append({
                    "sample_id": sha[:16],
                    "identity_id": uid,
                    "capture_session": rec["capture_session"],
                    "device_id": "dataset_import",
                    "sha256": sha,
                    "dhash": rec["dhash"],
                    "rel_path": rec["rel_path"],
                    "split": split,
                    "role": role,
                    "open_set_group": open_set_group,
                })
                counts[split] += 1

    has_real_sessions = any(s["capture_session"] is not None for s in samples)
    manifest = {
        "protocol_id": protocol_id,
        "version": "2.0",
        "hash_algorithm": "sha256",
        "seed": seed,
        "capture_session_source": "sidecar_manifest" if has_real_sessions else "unspecified",
        "excluded_duplicate_sha256_count": len(cross_id_collision_shas),
        "summary": {
            "eligible_identities": len(eligible_ids),
            "intra_identity_exact_dups_removed": intra_id_dups_removed,
            "cross_identity_exact_collision_hashes": len(cross_id_collision_shas),
            "cross_identity_exact_files_excluded": cross_id_excluded_count,
            "cross_identity_dhash_near_dups_flagged": len(cross_id_near_dhashes),
            "split_counts": dict(counts),
            "open_set_identities": open_set_counts,
            "capture_session_source": "sidecar_manifest" if has_real_sessions else "unspecified",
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
    parser.add_argument("--session-map-jsonl", type=Path, default=None)
    parser.add_argument("--collision-report", type=Path, default=None)
    parser.add_argument("--protocol-id", type=str, default="katkam_licensed_v1")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    safe_data = resolve_safe_path(args.data_dir, label="licensed dataset directory")
    safe_out = resolve_safe_path(args.output_manifest, label="output manifest")
    safe_col = resolve_safe_path(args.collision_report, label="collision report") if args.collision_report else None
    summary = prepare_four_partition_manifest(
        safe_data,
        safe_out,
        protocol_id=args.protocol_id,
        seed=args.seed,
        session_map_jsonl=args.session_map_jsonl,
        collision_report_path=safe_col,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
