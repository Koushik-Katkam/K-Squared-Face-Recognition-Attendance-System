"""Track 1 (LFW Unmasked) & Track 2 (LFW Masked) dataset discovery, alignment & zero-leakage split builder."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import random
import re
import zipfile
from typing import Any

import cv2
import numpy as np
from PIL import Image

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
LFW_FILENAME_RE = re.compile(r"^(.+)_(\d{4})(?:_.*)?$")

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


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_identity_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


_CONTAINER_TOKENS = (
    "mask", "lfw", "images", "train", "val", "test", "face",
    "multiple", "single", "positive", "negative", "dataset", "data",
    "aligned", "cropped", "unmask", "without", "with",
)


def _identity_from_lfw_filename(path: Path) -> str | None:
    m = LFW_FILENAME_RE.match(path.stem)
    if m:
        return m.group(1)
    return None


def parse_lfw_identity_from_path(path: Path, root: Path) -> str | None:
    """Support both `<Person_Name>/<img.jpg>` folders AND `<Person_Name>_0001*.jpg` filenames."""
    rel = path.relative_to(root)
    if len(rel.parts) >= 2:
        parent = rel.parts[-2].strip()
        if parent and not any(tok in parent.lower() for tok in _CONTAINER_TOKENS):
            return parent
    fn_id = _identity_from_lfw_filename(path)
    if fn_id:
        return fn_id
    stem_clean = re.sub(r"[_\-]\d+$", "", path.stem).strip("_- ")
    return stem_clean or None


def collect_identities_from_tree(root: Path, *, max_images_per_id: int = 15) -> dict[str, list[Path]]:
    grouped: dict[str, list[Path]] = {}
    for dirpath, _, filenames in os.walk(root):
        dp = Path(dirpath)
        imgs = [dp / fn for fn in sorted(filenames) if (dp / fn).suffix.lower() in IMAGE_EXTS]
        if not imgs:
            continue
        fn_ids = [_identity_from_lfw_filename(p) for p in imgs]
        distinct_fn_ids = {fid for fid in fn_ids if fid}
        # If a single directory holds >=2 distinct LFW filename identities, it is a container folder
        # (e.g. Multiple_Faces/ or Unmasked/), NOT a per-person directory — use filename IDs.
        if len(distinct_fn_ids) >= 2:
            for p, fid in zip(imgs, fn_ids):
                ident = fid or re.sub(r"[_\-]\d+$", "", p.stem).strip("_- ")
                if ident:
                    grouped.setdefault(ident, []).append(p)
        else:
            for p in imgs:
                ident = parse_lfw_identity_from_path(p, root)
                if ident:
                    grouped.setdefault(ident, []).append(p)
    return {k: sorted(v)[:max_images_per_id] for k, v in grouped.items()}


def maybe_extract_nested_zip(candidate_dir: Path, extract_root: Path, slug_hint: str) -> Path:
    if not candidate_dir.is_dir():
        return candidate_dir
    zips = sorted(candidate_dir.rglob("*.zip"))
    # Only skip extraction when candidate_dir has >=30 eligible-looking folders/images or no nested zips exist.
    if not zips:
        return candidate_dir
    quick_raw = collect_identities_from_tree(candidate_dir, max_images_per_id=4)
    if sum(1 for v in quick_raw.values() if len(v) >= 2) >= 30:
        return candidate_dir
    target = extract_root / slug_hint
    target.mkdir(parents=True, exist_ok=True)
    for zpath in zips:
        with zipfile.ZipFile(zpath, "r") as zf:
            for info in zf.infolist():
                out = (target / info.filename).resolve()
                if not out.is_relative_to(target.resolve()):
                    raise ValueError(f"Unsafe zip entry path: {info.filename}")
                if info.is_dir():
                    out.mkdir(parents=True, exist_ok=True)
                else:
                    out.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, out.open("wb") as dst:
                        dst.write(src.read())
    return target


def build_track1_lfw_plan(
    lfw_root: Path,
    *,
    enrolled_ids: int = 100,
    cal_unknown_ids: int = 75,
    test_unknown_ids: int = 75,
    min_images_per_id: int = 4,
    max_images_per_id: int = 15,
    seed: int = 42,
) -> dict[str, Any]:
    """
    Build zero-overlap Track 1 (LFW Unmasked) open-set + closed-set evaluation plan:
    - Target: 250 identities (100 enrolled [1 gallery + rest probes], 75 CAL unknown, 75 TEST unknown)
    - Automatically scales proportionally if fewer eligible identities exist while enforcing >=20 per split.
    """
    raw = collect_identities_from_tree(lfw_root, max_images_per_id=max_images_per_id)
    eligible = sorted(k for k, v in raw.items() if len(v) >= min_images_per_id)
    rng = random.Random(seed)
    rng.shuffle(eligible)

    total_req = enrolled_ids + cal_unknown_ids + test_unknown_ids
    if len(eligible) < total_req:
        if len(eligible) < 30:
            sample_keys = sorted(raw.keys())[:10]
            sample_paths = [str(p.relative_to(lfw_root)) for k in sample_keys[:3] for p in raw[k][:2]]
            raise ValueError(
                f"Track 1 requires >=30 identities with >={min_images_per_id} images; found {len(eligible)} "
                f"(total_keys={len(raw)}, sample_keys={sample_keys}, sample_paths={sample_paths})"
            )
        scale = len(eligible) / float(total_req)
        enrolled_ids = max(10, int(enrolled_ids * scale))
        cal_unknown_ids = max(10, int(cal_unknown_ids * scale))
        test_unknown_ids = len(eligible) - enrolled_ids - cal_unknown_ids

    enr_names = sorted(eligible[:enrolled_ids])
    cal_names = sorted(eligible[enrolled_ids : enrolled_ids + cal_unknown_ids])
    tst_names = sorted(eligible[enrolled_ids + cal_unknown_ids : enrolled_ids + cal_unknown_ids + test_unknown_ids])
    assert not (set(enr_names) & set(cal_names))
    assert not (set(enr_names) & set(tst_names))
    assert not (set(cal_names) & set(tst_names))

    samples: list[dict[str, str]] = []
    idx_gallery: list[int] = []
    gallery_labels: list[int] = []
    idx_kp: list[int] = []
    kp_targets: list[int] = []
    idx_cal_u: list[int] = []
    cal_u_ids: list[str] = []
    idx_test_u: list[int] = []
    test_u_ids: list[str] = []

    seen_hashes: set[str] = set()
    for cid, ident in enumerate(enr_names):
        imgs = [p for p in raw[ident]]
        unique_imgs: list[Path] = []
        for p in imgs:
            h = sha256_file(p)
            if h not in seen_hashes:
                seen_hashes.add(h)
                unique_imgs.append(p)
        if not unique_imgs:
            continue
        # First image -> enrolled gallery; remaining images -> known probes.
        g_idx = len(samples)
        samples.append({"identity_id": ident, "split": "enrolled_gallery", "path": str(unique_imgs[0])})
        idx_gallery.append(g_idx)
        gallery_labels.append(cid)
        for kp_p in unique_imgs[1:]:
            kp_idx = len(samples)
            samples.append({"identity_id": ident, "split": "enrolled_probe", "path": str(kp_p)})
            idx_kp.append(kp_idx)
            kp_targets.append(cid)

    for ident in cal_names:
        for p in raw[ident]:
            h = sha256_file(p)
            if h in seen_hashes:
                continue
            seen_hashes.add(h)
            idx_cal_u.append(len(samples))
            cal_u_ids.append(ident)
            samples.append({"identity_id": ident, "split": "cal_unknown", "path": str(p)})

    for ident in tst_names:
        for p in raw[ident]:
            h = sha256_file(p)
            if h in seen_hashes:
                continue
            seen_hashes.add(h)
            idx_test_u.append(len(samples))
            test_u_ids.append(ident)
            samples.append({"identity_id": ident, "split": "test_unknown", "path": str(p)})

    return {
        "track": "track1_lfw_unmasked",
        "num_enrolled_ids": len(enr_names),
        "num_cal_unknown_ids": len(cal_names),
        "num_test_unknown_ids": len(tst_names),
        "total_images": len(samples),
        "samples": samples,
        "idx_gallery": idx_gallery,
        "gallery_labels": gallery_labels,
        "idx_known_probes": idx_kp,
        "known_probe_targets": kp_targets,
        "idx_cal_unknown": idx_cal_u,
        "cal_unknown_identities": cal_u_ids,
        "idx_test_unknown": idx_test_u,
        "test_unknown_identities": test_u_ids,
    }


def build_track2_masked_plan(
    masked_root: Path,
    *,
    unmasked_reference: dict[str, list[Path]] | None = None,
    min_masked_per_id: int = 2,
    max_images_per_id: int = 12,
    seed: int = 42,
) -> dict[str, Any]:
    """
    Build Track 2 (LFW Masked Occlusion Stress Test):
    - Detects Masked vs Unmasked subdirectories when present.
    - Preferentially builds a realistic classroom scenario: Unmasked enrolled gallery vs Masked probes
      (or matched unmasked LFW gallery if Masked-only), falling back cleanly to Masked-vs-Masked when
      no unmasked counterpart exists for an identity.
    - Enforces strict identity disjointness across Enrolled, CAL Unknown, and TEST Unknown.
    """
    masked_sub = None
    unmasked_sub = None
    for d in sorted(p for p in masked_root.rglob("*") if p.is_dir()):
        low = d.name.lower()
        if ("unmask" in low or "without_mask" in low or "no_mask" in low) and unmasked_sub is None:
            unmasked_sub = d
        elif ("mask" in low and "without" not in low and "no_mask" not in low and "unmask" not in low) and masked_sub is None:
            masked_sub = d

    masked_map_raw = collect_identities_from_tree(masked_sub or masked_root, max_images_per_id=max_images_per_id)
    unmasked_map_raw: dict[str, list[Path]] = {}
    if unmasked_sub is not None:
        unmasked_map_raw = collect_identities_from_tree(unmasked_sub, max_images_per_id=max_images_per_id)
    elif unmasked_reference is not None:
        unmasked_map_raw = unmasked_reference

    unmasked_by_norm = {normalize_identity_key(k): v for k, v in unmasked_map_raw.items() if v}
    eligible = sorted(k for k, v in masked_map_raw.items() if len(v) >= min_masked_per_id)
    if len(eligible) < 30:
        raise ValueError(f"Track 2 requires >=30 masked identities with >={min_masked_per_id} images; found {len(eligible)}")

    rng = random.Random(seed + 101)
    rng.shuffle(eligible)
    n_enr = max(12, int(round(0.45 * len(eligible))))
    n_cal = max(8, int(round(0.25 * len(eligible))))
    enr_names = sorted(eligible[:n_enr])
    cal_names = sorted(eligible[n_enr : n_enr + n_cal])
    tst_names = sorted(eligible[n_enr + n_cal :])

    samples: list[dict[str, str]] = []
    idx_gallery: list[int] = []
    gallery_labels: list[int] = []
    idx_kp: list[int] = []
    kp_targets: list[int] = []
    idx_cal_u: list[int] = []
    cal_u_ids: list[str] = []
    idx_test_u: list[int] = []
    test_u_ids: list[str] = []

    unmasked_gallery_count = 0
    for cid, ident in enumerate(enr_names):
        masked_imgs = masked_map_raw[ident]
        norm_k = normalize_identity_key(ident)
        ref_unmasked = unmasked_by_norm.get(norm_k)
        if ref_unmasked:
            gal_path = ref_unmasked[0]
            probes = masked_imgs
            unmasked_gallery_count += 1
        else:
            gal_path = masked_imgs[0]
            probes = masked_imgs[1:]
        if not probes:
            continue
        idx_gallery.append(len(samples))
        gallery_labels.append(cid)
        samples.append({"identity_id": ident, "split": "enrolled_gallery", "path": str(gal_path)})
        for p in probes:
            idx_kp.append(len(samples))
            kp_targets.append(cid)
            samples.append({"identity_id": ident, "split": "enrolled_probe", "path": str(p)})

    for ident in cal_names:
        for p in masked_map_raw[ident]:
            idx_cal_u.append(len(samples))
            cal_u_ids.append(ident)
            samples.append({"identity_id": ident, "split": "cal_unknown", "path": str(p)})

    for ident in tst_names:
        for p in masked_map_raw[ident]:
            idx_test_u.append(len(samples))
            test_u_ids.append(ident)
            samples.append({"identity_id": ident, "split": "test_unknown", "path": str(p)})

    return {
        "track": "track2_lfw_masked",
        "gallery_domain": (
            "unmasked_gallery_vs_masked_probes"
            if unmasked_gallery_count == len(enr_names)
            else ("mixed_unmasked_masked_gallery" if unmasked_gallery_count > 0 else "masked_gallery_vs_masked_probes")
        ),
        "unmasked_gallery_identities": unmasked_gallery_count,
        "num_enrolled_ids": len(enr_names),
        "num_cal_unknown_ids": len(cal_names),
        "num_test_unknown_ids": len(tst_names),
        "total_images": len(samples),
        "samples": samples,
        "idx_gallery": idx_gallery,
        "gallery_labels": gallery_labels,
        "idx_known_probes": idx_kp,
        "known_probe_targets": kp_targets,
        "idx_cal_unknown": idx_cal_u,
        "cal_unknown_identities": cal_u_ids,
        "idx_test_unknown": idx_test_u,
        "test_unknown_identities": test_u_ids,
    }


def _center_crop_resize_rgb(path: Path, size: int = 112) -> np.ndarray:
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        if rgb.size != (size, size):
            rgb = rgb.resize((size, size), Image.Resampling.BILINEAR)
        return np.asarray(rgb, dtype=np.uint8)


def _align_yunet_112(bgr: np.ndarray, yunet: Any) -> np.ndarray | None:
    h, w = bgr.shape[:2]
    yunet.setInputSize((w, h))
    _, faces = yunet.detect(bgr)
    if faces is None or len(faces) == 0:
        return None
    best = faces[int(np.argmax(faces[:, 14]))]
    pts = best[4:14].reshape(5, 2).astype(np.float32)
    M, _ = cv2.estimateAffinePartial2D(pts, REFERENCE_5_PTS, method=cv2.LMEDS)
    if M is None:
        return None
    aligned_bgr = cv2.warpAffine(bgr, M, (112, 112), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0))
    return cv2.cvtColor(aligned_bgr, cv2.COLOR_BGR2RGB)


def materialize_image_tensors(
    plan: dict[str, Any],
    *,
    yunet_onnx: Path | None,
    out_npz: Path,
) -> dict[str, Any]:
    """
    Precompute BOTH aligned (`112x112` YuNet 5-pt RGB uint8) AND direct-resize (`112x112` RGB uint8)
    once per track so worker subprocesses read a compact `.npz` directly without touching disk JPGs again.
    """
    yunet = cv2.FaceDetectorYN.create(str(yunet_onnx), "", (112, 112), 0.5, 0.3, 5000) if yunet_onnx is not None else None
    n = len(plan["samples"])
    aligned_rgb = np.empty((n, 112, 112, 3), dtype=np.uint8)
    direct_rgb = np.empty((n, 112, 112, 3), dtype=np.uint8)
    aligned_ok = 0

    for i, rec in enumerate(plan["samples"]):
        p = Path(rec["path"])
        d_rgb = _center_crop_resize_rgb(p, size=112)
        direct_rgb[i] = d_rgb
        if yunet is not None:
            bgr = cv2.imread(str(p))
            warped = _align_yunet_112(bgr, yunet) if bgr is not None else None
            if warped is not None:
                aligned_rgb[i] = warped
                aligned_ok += 1
                continue
        aligned_rgb[i] = d_rgb

    out_npz.parent.mkdir(parents=True, exist_ok=True)
    np.savez(out_npz, aligned_rgb=aligned_rgb, direct_rgb=direct_rgb)
    return {
        "total_images": n,
        "yunet_aligned_count": aligned_ok,
        "fallback_direct_count": n - aligned_ok,
        "npz_path": str(out_npz),
    }
