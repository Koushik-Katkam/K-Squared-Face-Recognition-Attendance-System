"""
K²-UFIN — Authoritative Dataset SHA-256 Manifest & Perceptual Duplicate Scanner (ML-R05, ML-R06).
Produces reproducible dataset manifests with file SHA-256 digests and 64-bit dHash
perceptual hashes to detect cross-identity or train/val near-duplicate leaks before training.
"""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Dict, List, Tuple
from PIL import Image


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_dhash64(path: Path) -> int:
    """Computes a 64-bit horizontal-gradient difference hash (dHash) over 9x8 grayscale."""
    with Image.open(path) as img:
        gray = img.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
        pixels = list(gray.getdata())
    bits = 0
    for row in range(8):
        row_start = row * 9
        for col in range(8):
            bits = (bits << 1) | (1 if pixels[row_start + col] > pixels[row_start + col + 1] else 0)
    return bits


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def build_dataset_manifest(
    dataset_root: str | Path,
    near_dup_hamming_threshold: int = 4,
    output_manifest_path: str | Path | None = None,
) -> Dict:
    root = Path(dataset_root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Dataset root does not exist: {root}")

    valid_exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
    records: List[Dict] = []
    sha_seen: Dict[str, str] = {}
    dhash_list: List[Tuple[str, str, int]] = []
    exact_duplicates: List[Dict] = []
    near_duplicates: List[Dict] = []

    identity_dirs = sorted(p for p in root.iterdir() if p.is_dir())
    for id_dir in identity_dirs:
        identity = id_dir.name
        for img_path in sorted(id_dir.iterdir()):
            if not img_path.is_file() or img_path.suffix.lower() not in valid_exts:
                continue
            rel = img_path.relative_to(root).as_posix()
            sha = compute_sha256(img_path)
            dh = compute_dhash64(img_path)

            if sha in sha_seen:
                exact_duplicates.append({"first": sha_seen[sha], "duplicate": rel, "sha256": sha})
            else:
                sha_seen[sha] = rel

            for prev_id, prev_rel, prev_dh in dhash_list:
                dist = hamming_distance(dh, prev_dh)
                if dist <= near_dup_hamming_threshold:
                    near_duplicates.append({
                        "file_a": prev_rel,
                        "identity_a": prev_id,
                        "file_b": rel,
                        "identity_b": identity,
                        "hamming_distance": dist,
                    })

            dhash_list.append((identity, rel, dh))
            records.append({
                "identity": identity,
                "relative_path": rel,
                "sha256": sha,
                "dhash_hex": f"{dh:016x}",
            })

    manifest = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset_root": str(root),
        "identity_count": len(identity_dirs),
        "image_count": len(records),
        "exact_duplicate_count": len(exact_duplicates),
        "near_duplicate_count": len(near_duplicates),
        "exact_duplicates": exact_duplicates,
        "near_duplicates": near_duplicates,
        "entries": records,
    }

    if output_manifest_path is not None:
        out_path = Path(output_manifest_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return manifest
