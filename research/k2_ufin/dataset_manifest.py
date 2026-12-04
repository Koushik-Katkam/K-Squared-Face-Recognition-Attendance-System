"""
K²-UFIN — Authoritative Dataset SHA-256 Manifest & Perceptual Duplicate Scanner (ML-R05, ML-R06).
Produces reproducible dataset manifests with file SHA-256 digests and 64-bit dHash
perceptual hashes to detect cross-identity or train/val near-duplicate leaks before training.
"""

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import ntpath
import os
from pathlib import Path
import re
import tempfile
from typing import Dict, List
from PIL import Image

_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def resolve_safe_path(
    raw_path: str | Path,
    *,
    extra_env_vars: tuple[str, ...] = ("K2_DATASET_BASE_DIR", "K2_RESEARCH_BASE_DIR"),
    label: str = "path",
) -> Path:
    """Validate and resolve a CLI-supplied path within allowed workspace or temp roots."""
    raw_str = os.fspath(raw_path)
    if not raw_str or "\0" in raw_str:
        raise ValueError(f"Invalid {label}.")
    if os.name != "nt" and (_WIN_DRIVE_RE.match(raw_str) or "\\" in raw_str):
        raise ValueError(f"Windows-style path forbidden in {label}: {raw_str}")
    if os.name == "nt" and ntpath.isabs(raw_str) and raw_str.startswith("\\\\"):
        raise ValueError(f"UNC network path forbidden in {label}: {raw_str}")
    candidate_raw = Path(raw_str)
    if ".." in candidate_raw.parts:
        raise ValueError(f"Path traversal sequence '..' forbidden in {label}: {raw_str}")

    repo_root = Path(__file__).resolve().parent.parent.parent
    allowed_anchors = [
        repo_root.resolve(),
        Path.cwd().resolve(),
        Path(tempfile.gettempdir()).resolve(),
    ]
    for env_var in extra_env_vars:
        extra_base = os.getenv(env_var)
        if extra_base:
            allowed_anchors.append(Path(extra_base).resolve())

    resolved = candidate_raw.resolve()
    if not any(resolved == anchor or resolved.is_relative_to(anchor) for anchor in allowed_anchors):
        raise ValueError(
            f"{label} '{resolved}' must reside within allowed workspace, temp, or configured base directory."
        )
    return resolved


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


class NearDuplicateIndex:
    """Exact Hamming-radius lookup: at least one of radius+1 disjoint chunks must match."""
    def __init__(self, radius=4):
        if not 0 <= radius <= 64:
            raise ValueError("dHash radius must be in [0,64]")
        self.radius = radius
        self.hashes = []
        self.buckets = defaultdict(list)
        # With wide radii a linear scan costs less than mostly occupied tiny buckets.
        count = radius + 1 if radius < 8 else 0
        self.chunks = [(start, (1 << (end-start))-1)
                       for start, end in ((64*i//count, 64*(i+1)//count) for i in range(count))]

    def keys(self, value):
        for start, mask in self.chunks:
            yield start, (value >> start) & mask

    def matches(self, value):
        if self.chunks:
            candidates = sorted({i for key in self.keys(value) for i in self.buckets.get(key, ())})
        else:
            candidates = range(len(self.hashes))
        for i in candidates:
            distance = hamming_distance(self.hashes[i], value)
            if distance <= self.radius:
                yield i, distance

    def add(self, value):
        index = len(self.hashes)
        self.hashes.append(value)
        for key in self.keys(value):
            self.buckets[key].append(index)


def build_dataset_manifest(
    dataset_root: str | Path,
    near_dup_hamming_threshold: int = 4,
    output_manifest_path: str | Path | None = None,
) -> Dict:
    root = resolve_safe_path(dataset_root, label="dataset path")
    if not root.is_dir():
        raise FileNotFoundError(f"Dataset root does not exist: {root}")

    valid_exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
    records: List[Dict] = []
    sha_seen: Dict[str, str] = {}
    hash_index = NearDuplicateIndex(near_dup_hamming_threshold)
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

            for index, distance in hash_index.matches(dh):
                previous = records[index]
                near_duplicates.append({
                    "file_a": previous["relative_path"],
                    "identity_a": previous["identity"],
                    "file_b": rel,
                    "identity_b": identity,
                    "hamming_distance": distance,
                })

            hash_index.add(dh)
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
        out_path = resolve_safe_path(output_manifest_path, label="manifest output")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return manifest
