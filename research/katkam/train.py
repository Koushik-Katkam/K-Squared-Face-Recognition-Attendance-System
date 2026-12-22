#!/usr/bin/env python3
"""
KATKAM — Full-Scale Multi-Task Training Pipeline (CUDA AMP / Kaggle T4 x2 Ready).
Supports:
- recognition, hard_shared, mmoe, ple, prime (dense, batch-sparse, and per-image-sparse)
- Identity-disjoint validation protocol (default) rejecting train/val identity overlap
- Genuine quality/PAD sidecar label loading (`--labels-jsonl`) and masked training losses
- Counterfactual leave-one-expert-out utility supervision (`--use-counterfactual-utility`)
- PCGrad gradient conflict surgery (`--use-pcgrad`)
- EVOLVE dynamic sparse mask persistence across checkpoint save & resume
- Strict fail-closed `--device cuda` and SHA-256-verified teacher distillation
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random
import sys
import time

import numpy as np
from PIL import Image
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "research"))
sys.path.insert(0, str(REPO_ROOT / "research" / "k2_ufin"))

from dataset_manifest import resolve_safe_path
from katkam.baselines import KatkamHardShared, KatkamMMoE, KatkamPLE
from katkam.blocks import count_trainable_parameters
from katkam.evolve import DynamicSparseMaskScheduler
from katkam.prime import (
    KatkamPrime,
    KatkamPrimeLoss,
    apply_pcgrad,
    compute_counterfactual_utility,
    expert_load_balance_loss,
)
from katkam.recovery import (
    append_jsonl_fsync,
    atomic_savez,
    atomic_torch_save,
    atomic_write_json,
    build_experiment_config,
    compute_config_sha256,
    sha256_file,
    validate_resume_checkpoint,
    write_run_complete_artifacts,
)
from katkam.specialists import ArcFaceHead, KatkamRecognitionSpecialist, RelationalDistillationLoss

VALID_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def load_sidecar_labels(labels_jsonl: Path | None) -> dict[str, tuple[float | None, int | None]]:
    """Load optional sidecar quality/PAD labels keyed by POSIX relative path under data_dir."""
    if labels_jsonl is None:
        return {}
    safe_path = resolve_safe_path(labels_jsonl, label="sidecar labels manifest")
    if not safe_path.is_file():
        raise FileNotFoundError(f"Sidecar labels manifest not found: {safe_path}")
    labels: dict[str, tuple[float | None, int | None]] = {}
    for line_no, raw_line in enumerate(safe_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        rec = json.loads(line)
        rel = str(rec.get("rel_path", "")).replace("\\", "/").strip()
        if not rel:
            raise ValueError(f"Line {line_no} in {safe_path.name} missing 'rel_path'.")
        qual = rec.get("quality")
        if qual is not None:
            qual_f = float(qual)
            if not (0.0 <= qual_f <= 1.0):
                raise ValueError(f"Line {line_no}: quality must be in [0, 1], got {qual_f}.")
            qual = qual_f
        pad_lbl = rec.get("pad_label")
        if pad_lbl is not None:
            if isinstance(pad_lbl, bool) or int(pad_lbl) not in {0, 1}:
                raise ValueError(f"Line {line_no}: pad_label must be 0 or 1, got {pad_lbl!r}.")
            pad_lbl = int(pad_lbl)
        labels[rel] = (qual, pad_lbl)
    return labels


class ManifestFaceDataset(Dataset):
    """Loads <id>/<image> identity folders with optional sidecar quality/PAD label masks and cached teacher embeddings."""

    def __init__(
        self,
        samples: list[tuple[Path, int, float | None, int | None]],
        img_size: int = 112,
        augment: bool = False,
        teacher_cache: dict[str, tuple[np.ndarray, np.ndarray]] | None = None,
    ) -> None:
        self.samples = samples
        self.img_size = img_size
        self.augment = augment
        self.teacher_cache = teacher_cache

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> dict[str, object]:
        path, label, quality, pad_lbl = self.samples[idx]
        with Image.open(path) as im:
            rgb = im.convert("RGB")
            if rgb.size != (self.img_size, self.img_size):
                rgb = rgb.resize((self.img_size, self.img_size), Image.Resampling.BILINEAR)
            arr = np.asarray(rgb, dtype=np.float32)
        flipped = bool(self.augment and random.random() < 0.5)
        if flipped:
            arr = np.ascontiguousarray(arr[:, ::-1, :])
        tensor = torch.from_numpy((arr / 127.5) - 1.0).permute(2, 0, 1)
        item: dict[str, object] = {
            "image": tensor,
            "label": label,
            "has_quality": quality is not None,
            "quality": 0.0 if quality is None else float(quality),
            "has_pad": pad_lbl is not None,
            "pad_label": 0 if pad_lbl is None else int(pad_lbl),
        }
        if self.teacher_cache is not None:
            key = str(path.resolve())
            pair = self.teacher_cache.get(key)
            if pair is None:
                raise KeyError(f"Teacher embedding cache missing entry for '{path.name}'.")
            t_vec = pair[1] if flipped else pair[0]
            item["teacher_emb"] = torch.from_numpy(t_vec.copy())
        return item


def scan_identity_splits(
    data_dir: Path,
    *,
    val_ratio: float = 0.2,
    val_protocol: str = "identity_disjoint",
    sidecar_labels: dict[str, tuple[float | None, int | None]] | None = None,
    seed: int = 42,
) -> tuple[list, list, int, dict[str, int]]:
    """
    Scan `<identity>/<image>` folders.
    - `identity_disjoint` (default): splits WHOLE identities into train vs val with zero overlap.
    - `closed_set`: legacy within-identity image split (MUST NOT be cited as unseen-identity accuracy).
    """
    if val_protocol not in {"identity_disjoint", "closed_set"}:
        raise ValueError(f"Unsupported val_protocol '{val_protocol}'.")
    id_dirs = sorted(p for p in data_dir.iterdir() if p.is_dir())
    if len(id_dirs) < 2:
        raise ValueError(f"Expected >= 2 identity folders under {data_dir}, found {len(id_dirs)}.")

    sidecar = sidecar_labels or {}
    rng = random.Random(seed)
    train_items: list = []
    val_items: list = []

    def _pack(p: Path, cls_idx: int) -> tuple[Path, int, float | None, int | None]:
        rel = p.relative_to(data_dir).as_posix()
        q, pl = sidecar.get(rel, (None, None))
        return (p, cls_idx, q, pl)

    if val_protocol == "identity_disjoint":
        if len(id_dirs) < 4:
            raise ValueError("identity_disjoint validation requires >= 4 identity folders (train>=2, val>=2).")
        shuffled = id_dirs[:]
        rng.shuffle(shuffled)
        n_val_ids = max(2, int(round(len(shuffled) * val_ratio)))
        n_val_ids = min(n_val_ids, len(shuffled) - 2)
        val_dirs = sorted(shuffled[:n_val_ids])
        train_dirs = sorted(shuffled[n_val_ids:])
        train_names = {d.name for d in train_dirs}
        val_names = {d.name for d in val_dirs}
        if train_names & val_names:
            raise AssertionError("Identity leakage detected between train and val splits.")

        for cls_idx, d in enumerate(train_dirs):
            imgs = sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in VALID_EXTS)
            for p in imgs:
                train_items.append(_pack(p, cls_idx))
        for val_idx, d in enumerate(val_dirs):
            imgs = sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in VALID_EXTS)
            for p in imgs:
                val_items.append(_pack(p, val_idx))
        num_classes = len(train_dirs)
        meta = {"train_identities": len(train_dirs), "val_identities": len(val_dirs), "identity_overlap": 0}
    else:
        for cls_idx, d in enumerate(id_dirs):
            imgs = sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in VALID_EXTS)
            if len(imgs) < 2:
                continue
            rng.shuffle(imgs)
            n_val = max(1, int(round(len(imgs) * val_ratio)))
            for p in imgs[:n_val]:
                val_items.append(_pack(p, cls_idx))
            for p in imgs[n_val:]:
                train_items.append(_pack(p, cls_idx))
        num_classes = len(id_dirs)
        meta = {"train_identities": len(id_dirs), "val_identities": len(id_dirs), "identity_overlap": len(id_dirs)}

    if not train_items or not val_items:
        raise ValueError("Dataset produced empty train or val partition.")
    return train_items, val_items, num_classes, meta


def load_authoritative_manifest_splits(
    data_dir: Path,
    manifest_path: Path,
    *,
    sidecar_labels: dict[str, tuple[float | None, int | None]] | None = None,
) -> tuple[list, list, int, dict[str, object]]:
    """
    Load training (`split == "train"`) and validation (`split == "dev"`) EXCLUSIVELY from an
    authoritative `protocol_manifest.json`.
    - `calibration` and `sealed_eval` partitions are NEVER loaded during training.
    - Verifies SHA-256 of every admitted image file so excluded duplicates cannot re-enter.
    - Fails closed on any train/dev identity or SHA-256 overlap.
    """
    safe_manifest = resolve_safe_path(manifest_path, label="protocol manifest")
    if not safe_manifest.is_file():
        raise FileNotFoundError(f"Protocol manifest not found: {safe_manifest}")
    manifest = json.loads(safe_manifest.read_text(encoding="utf-8"))
    if manifest.get("hash_algorithm") != "sha256" or "samples" not in manifest:
        raise ValueError("Invalid protocol_manifest.json: missing hash_algorithm='sha256' or 'samples'.")

    sidecar = sidecar_labels or {}
    train_raw: list[tuple[Path, str, str, float | None, int | None]] = []
    dev_raw: list[tuple[Path, str, str, float | None, int | None]] = []
    train_ids: set[str] = set()
    dev_ids: set[str] = set()
    train_shas: set[str] = set()
    dev_shas: set[str] = set()

    for rec in manifest["samples"]:
        split = str(rec.get("split", "")).strip()
        if split not in {"train", "dev"}:
            # calibration and sealed_eval are strictly reserved outside train.py!
            continue
        rel = str(rec.get("rel_path", "")).replace("\\", "/").strip()
        uid = str(rec.get("identity_id", "")).strip()
        expected_sha = str(rec.get("sha256", "")).strip().lower()
        role = str(rec.get("role", "")).strip()
        if not rel or not uid or len(expected_sha) != 64:
            raise ValueError(f"Malformed manifest sample record for split '{split}'.")
        if split == "train" and role != "train":
            raise ValueError(f"Train split sample must have role='train', got '{role}'.")
        if split == "dev" and role not in {"gallery", "probe"}:
            raise ValueError(f"Dev split sample must have role in {{'gallery','probe'}}, got '{role}'.")

        img_path = (data_dir / rel).resolve()
        if not img_path.is_file() or data_dir.resolve() not in img_path.parents:
            raise FileNotFoundError(f"Manifest image missing or outside data_dir: {rel}")
        actual_sha = _compute_sha256(img_path)
        if actual_sha != expected_sha:
            raise ValueError(f"SHA-256 mismatch for manifest entry '{rel}' (tampered or swapped duplicate).")

        q, pl = sidecar.get(rel, (None, None))
        if split == "train":
            if expected_sha in train_shas:
                raise ValueError("Duplicate SHA-256 detected inside train partition.")
            train_shas.add(expected_sha)
            train_ids.add(uid)
            train_raw.append((img_path, uid, expected_sha, q, pl))
        else:
            if expected_sha in dev_shas:
                raise ValueError("Duplicate SHA-256 detected inside dev partition.")
            dev_shas.add(expected_sha)
            dev_ids.add(uid)
            dev_raw.append((img_path, uid, expected_sha, q, pl))

    if not train_raw or not dev_raw:
        raise ValueError("Manifest produced empty train or dev partition.")
    if train_ids & dev_ids:
        raise ValueError("Identity leakage detected between train and dev partitions in manifest.")
    if train_shas & dev_shas:
        raise ValueError("Image SHA-256 leakage detected between train and dev partitions in manifest.")

    train_id_to_cls = {uid: idx for idx, uid in enumerate(sorted(train_ids))}
    dev_id_to_cls = {uid: idx for idx, uid in enumerate(sorted(dev_ids))}
    train_items = [(p, train_id_to_cls[uid], q, pl) for p, uid, _, q, pl in train_raw]
    dev_items = [(p, dev_id_to_cls[uid], q, pl) for p, uid, _, q, pl in dev_raw]
    meta: dict[str, object] = {
        "source": "protocol_manifest",
        "protocol_id": manifest.get("protocol_id"),
        "train_identities": len(train_ids),
        "val_identities": len(dev_ids),
        "identity_overlap": 0,
        "sha256_overlap": 0,
        "calibration_and_sealed_eval_loaded": False,
    }
    return train_items, dev_items, len(train_ids), meta


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_sha256(path: Path, expected_sha256: str) -> str:
    digest = _compute_sha256(path)
    if digest.lower() != expected_sha256.strip().lower():
        raise ValueError(f"Teacher SHA-256 mismatch: expected {expected_sha256}, got {digest}.")
    return digest


def _build_model(family: str, embedding_dim: int, sparse_top_k: int) -> nn.Module:
    if family == "recognition":
        return KatkamRecognitionSpecialist(embedding_dim=embedding_dim)
    if family == "hard_shared":
        return KatkamHardShared(embedding_dim=embedding_dim)
    if family == "mmoe":
        return KatkamMMoE(embedding_dim=embedding_dim)
    if family == "ple":
        return KatkamPLE(embedding_dim=embedding_dim)
    if family == "prime":
        return KatkamPrime(embedding_dim=embedding_dim, top_k=sparse_top_k)
    raise ValueError(f"Unsupported model family '{family}'.")


def _extract_outputs(
    family: str,
    model: nn.Module,
    x: torch.Tensor,
    *,
    sparse: bool,
    routing_mode: str = "batch",
    exclude_expert: int | None = None,
    measure_expert_time: bool = False,
) -> dict[str, object]:
    if family == "recognition":
        return {"embedding": model(x)}
    if family == "prime":
        return model(
            x,
            sparse=sparse,
            routing_mode=routing_mode,
            exclude_expert=exclude_expert,
            measure_expert_time=measure_expert_time,
        )
    return model(x)


def compute_masked_aux_losses(
    out: dict[str, object],
    batch: dict[str, object],
    device: torch.device,
) -> tuple[torch.Tensor | None, torch.Tensor | None]:
    """Compute masked quality (Smooth L1) and PAD (cross-entropy) losses strictly over labeled items."""
    quality_loss: torch.Tensor | None = None
    pad_loss: torch.Tensor | None = None

    has_q = batch.get("has_quality")
    q_pred = out.get("quality_score")
    if q_pred is not None and has_q is not None:
        q_mask = has_q.to(device=device, dtype=torch.bool)
        if bool(q_mask.any().item()):
            q_tgt = batch["quality"].to(device=device, dtype=q_pred.dtype).view(-1, 1)
            quality_loss = F.smooth_l1_loss(q_pred[q_mask], q_tgt[q_mask])

    has_p = batch.get("has_pad")
    p_pred = out.get("pad_logits")
    if p_pred is not None and has_p is not None:
        p_mask = has_p.to(device=device, dtype=torch.bool)
        if bool(p_mask.any().item()):
            p_tgt = batch["pad_label"].to(device=device, dtype=torch.long)
            pad_loss = F.cross_entropy(p_pred[p_mask], p_tgt[p_mask])

    return quality_loss, pad_loss


def compute_identity_disjoint_val_score(
    embs: torch.Tensor,
    labels: torch.Tensor,
    *,
    chunk_size: int = 128,
) -> dict[str, float]:
    """
    Memory-bounded chunked cosine verification separation on unseen validation identities.
    Computes genuine/impostor statistics in `[chunk_size, M]` strips so the full `[M, M]`
    similarity matrix is never materialized in memory.
    """
    m = int(embs.size(0))
    if m < 2:
        return {"val_pair_count": 0.0, "val_genuine_mean": 0.0, "val_impostor_mean": 0.0, "val_sep": 0.0}
    normed = F.normalize(embs.float(), dim=-1)
    lbl_cpu = labels.reshape(-1)
    gen_sum = 0.0
    gen_cnt = 0
    imp_sum = 0.0
    imp_cnt = 0
    for start in range(0, m, max(1, chunk_size)):
        end = min(m, start + max(1, chunk_size))
        sims_chunk = normed[start:end] @ normed.T  # [c, M]
        row_idx = torch.arange(start, end, device=sims_chunk.device).unsqueeze(1)
        col_idx = torch.arange(m, device=sims_chunk.device).unsqueeze(0)
        upper = col_idx > row_idx
        same = (lbl_cpu[start:end].unsqueeze(1) == lbl_cpu.unsqueeze(0)) & upper
        diff = (lbl_cpu[start:end].unsqueeze(1) != lbl_cpu.unsqueeze(0)) & upper
        if bool(same.any().item()):
            gen_sum += float(sims_chunk[same].sum().item())
            gen_cnt += int(same.sum().item())
        if bool(diff.any().item()):
            imp_sum += float(sims_chunk[diff].sum().item())
            imp_cnt += int(diff.sum().item())
    gen_m = gen_sum / float(gen_cnt) if gen_cnt > 0 else 0.0
    imp_m = imp_sum / float(imp_cnt) if imp_cnt > 0 else 0.0
    return {
        "val_pair_count": float(gen_cnt + imp_cnt),
        "val_genuine_mean": round(gen_m, 4),
        "val_impostor_mean": round(imp_m, 4),
        "val_sep": round(gen_m - imp_m, 4),
    }


def _select_device(requested: str) -> torch.device:
    if requested == "cuda":
        if not torch.cuda.is_available():
            raise RuntimeError("--device cuda requested, but CUDA is unavailable. Refusing silent CPU fallback.")
        return torch.device("cuda")
    if requested == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    return torch.device("cpu")


def _set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def _load_or_build_teacher_cache(
    cache_path: Path,
    train_items: list[tuple[Path, int, float | None, int | None]],
    teacher_onnx: Path,
    expected_sha256: str,
    input_range: str,
    img_size: int = 112,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """
    Precompute (orig, hflip) SFace embeddings for all `train` images ONCE into a SHA-256-bound
    `.npz` cache (~14.6 MB for 14.4k images), eliminating millions of repeated CPU ORT calls
    across epochs and distilled architecture runs.
    """
    expected_sha = expected_sha256.strip().lower()
    paths = [str(item[0].resolve()) for item in train_items]
    if cache_path.is_file():
        data = np.load(cache_path, allow_pickle=False)
        cached_sha = str(data["teacher_sha256"].item()).strip().lower()
        if cached_sha != expected_sha:
            raise ValueError(
                f"Teacher cache SHA-256 mismatch: expected {expected_sha}, got {cached_sha}."
            )
        cached_keys = [str(k) for k in data["keys"].tolist()]
        emb_orig = data["emb_orig"]
        emb_flip = data["emb_flip"]
        if len(cached_keys) == len(paths) and set(paths).issubset(set(cached_keys)):
            lookup = {k: (emb_orig[i], emb_flip[i]) for i, k in enumerate(cached_keys)}
            print(f"Loaded teacher cache: {len(lookup)} train pairs from {cache_path}", flush=True)
            return lookup
        print("Teacher cache incomplete for current train split — rebuilding...", flush=True)

    import onnxruntime as ort

    so = ort.SessionOptions()
    so.log_severity_level = 3
    sess = ort.InferenceSession(str(teacher_onnx), so, providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name
    n = len(train_items)
    t0 = time.perf_counter()
    print(f"Precomputing teacher embeddings (orig + hflip) for {n} train images...", flush=True)
    emb_orig_list: list[np.ndarray] = []
    emb_flip_list: list[np.ndarray] = []
    for idx, (path, _lbl, _q, _p) in enumerate(train_items, start=1):
        with Image.open(path) as im:
            rgb = im.convert("RGB")
            if rgb.size != (img_size, img_size):
                rgb = rgb.resize((img_size, img_size), Image.Resampling.BILINEAR)
            arr = np.asarray(rgb, dtype=np.float32)
        arr_flip = np.ascontiguousarray(arr[:, ::-1, :])
        if input_range == "minus1_1":
            arr_in = ((arr / 127.5) - 1.0).transpose(2, 0, 1)[None, ...]
            flip_in = ((arr_flip / 127.5) - 1.0).transpose(2, 0, 1)[None, ...]
        else:
            arr_in = arr.transpose(2, 0, 1)[None, ...]
            flip_in = arr_flip.transpose(2, 0, 1)[None, ...]
        e_o = sess.run(None, {in_name: np.ascontiguousarray(arr_in, dtype=np.float32)})[0][0].astype(np.float32)
        e_f = sess.run(None, {in_name: np.ascontiguousarray(flip_in, dtype=np.float32)})[0][0].astype(np.float32)
        emb_orig_list.append(e_o)
        emb_flip_list.append(e_f)
        if idx % 2000 == 0 or idx == n:
            elapsed = time.perf_counter() - t0
            print(f"  cached {idx}/{n} ({elapsed:.1f}s, {idx / max(elapsed, 1e-6):.1f} pairs/s)", flush=True)

    emb_orig_arr = np.stack(emb_orig_list, axis=0)
    emb_flip_arr = np.stack(emb_flip_list, axis=0)
    atomic_savez(
        cache_path,
        keys=np.array(paths, dtype=np.str_),
        emb_orig=emb_orig_arr,
        emb_flip=emb_flip_arr,
        teacher_sha256=np.array(expected_sha),
    )
    print(f"Saved teacher cache: {cache_path} ({cache_path.stat().st_size / (1024 * 1024):.2f} MB)", flush=True)
    return {paths[i]: (emb_orig_arr[i], emb_flip_arr[i]) for i in range(n)}


def run_training(args: argparse.Namespace) -> dict[str, object]:
    safe_data = resolve_safe_path(args.data_dir, label="data directory")
    safe_out = resolve_safe_path(args.output_dir, label="output directory")
    safe_out.mkdir(parents=True, exist_ok=True)

    device = _select_device(args.device)
    _set_seed(args.seed)

    sidecar = load_sidecar_labels(args.labels_jsonl)
    manifest_arg = getattr(args, "protocol_manifest", None)
    manifest_sha256: str | None = None
    labels_sha256: str | None = (
        sha256_file(resolve_safe_path(args.labels_jsonl, label="sidecar labels manifest"))
        if args.labels_jsonl is not None
        else None
    )
    if manifest_arg is not None:
        manifest_sha256 = sha256_file(resolve_safe_path(manifest_arg, label="protocol manifest"))
        train_items, val_items, num_classes, split_meta = load_authoritative_manifest_splits(
            safe_data,
            manifest_arg,
            sidecar_labels=sidecar,
        )
        effective_val_protocol = "identity_disjoint"
    else:
        train_items, val_items, num_classes, split_meta = scan_identity_splits(
            safe_data,
            val_protocol=args.val_protocol,
            sidecar_labels=sidecar,
            seed=args.seed,
        )
        effective_val_protocol = args.val_protocol

    teacher_sess = None
    teacher_input_name = None
    teacher_static_batch = None
    teacher_sha_verified = None
    teacher_cache = None
    if args.distill:
        if args.teacher_onnx is None or not args.teacher_sha256:
            raise ValueError("--distill requires both --teacher-onnx and --teacher-sha256.")
        safe_teacher = resolve_safe_path(args.teacher_onnx, label="teacher ONNX model")
        if not safe_teacher.is_file():
            raise FileNotFoundError(f"Teacher model not found: {safe_teacher}")
        teacher_sha_verified = _verify_sha256(safe_teacher, args.teacher_sha256)
        cache_arg = getattr(args, "teacher_cache", None)
        if cache_arg is not None:
            safe_cache = resolve_safe_path(cache_arg, label="teacher embedding cache")
            teacher_cache = _load_or_build_teacher_cache(
                safe_cache,
                train_items,
                safe_teacher,
                teacher_sha_verified,
                args.teacher_input_range,
            )
        else:
            import onnxruntime as ort

            avail = set(ort.get_available_providers())
            providers = (
                ["CUDAExecutionProvider", "CPUExecutionProvider"]
                if device.type == "cuda" and "CUDAExecutionProvider" in avail
                else ["CPUExecutionProvider"]
            )
            so = ort.SessionOptions()
            so.log_severity_level = 3  # Suppress benign SFace initializer-as-input warnings
            teacher_sess = ort.InferenceSession(str(safe_teacher), so, providers=providers)
            teacher_input = teacher_sess.get_inputs()[0]
            teacher_input_name = teacher_input.name
            batch_dim = teacher_input.shape[0] if teacher_input.shape else None
            teacher_static_batch = int(batch_dim) if isinstance(batch_dim, int) and batch_dim > 0 else None
            print(
                f"Teacher loaded: providers={teacher_sess.get_providers()}, "
                f"static_batch={teacher_static_batch or 'dynamic'}",
                flush=True,
            )
    eff_bs = min(args.batch_size, len(train_items))
    train_loader = DataLoader(
        ManifestFaceDataset(train_items, augment=True, teacher_cache=teacher_cache),
        batch_size=eff_bs,
        shuffle=True,
        num_workers=args.num_workers,
        pin_memory=(device.type == "cuda"),
        drop_last=False,
    )
    val_loader = DataLoader(
        ManifestFaceDataset(val_items, augment=False),
        batch_size=max(1, min(args.batch_size, len(val_items))),
        shuffle=False,
        num_workers=args.num_workers,
        pin_memory=(device.type == "cuda"),
    )

    model = _build_model(args.family, args.embedding_dim, args.sparse_top_k).to(device)
    arcface = ArcFaceHead(args.embedding_dim, num_classes=num_classes, scale=64.0, margin=0.2).to(device)
    prime_loss_fn = KatkamPrimeLoss()
    rel_loss_fn = RelationalDistillationLoss()
    mask_sched = DynamicSparseMaskScheduler(model, sparsity=args.rigl_sparsity) if args.rigl_sparsity > 0.0 else None

    params = list(model.parameters()) + list(arcface.parameters())
    optimizer = torch.optim.AdamW(params, lr=args.lr, weight_decay=args.weight_decay)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(1, args.epochs))
    use_amp = device.type == "cuda"
    if args.use_pcgrad and use_amp:
        raise ValueError(
            "--use-pcgrad currently requires FP32 (--device cpu or non-AMP path); "
            "refusing to silently drop PCGrad under CUDA AMP."
        )
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    run_name = str(getattr(args, "run_name", None) or safe_out.name)
    export_dir_arg = getattr(args, "export_dir", None)
    export_dir = resolve_safe_path(export_dir_arg, label="export directory") if export_dir_arg is not None else None
    exp_cfg = build_experiment_config(
        family=args.family,
        embedding_dim=args.embedding_dim,
        epochs=args.epochs,
        warmup_epochs=args.warmup_epochs,
        batch_size=args.batch_size,
        lr=args.lr,
        weight_decay=args.weight_decay,
        seed=args.seed,
        val_protocol=effective_val_protocol,
        routing_mode=args.routing_mode,
        sparse_prime=bool(args.sparse_prime),
        sparse_top_k=int(args.sparse_top_k),
        use_counterfactual_utility=bool(args.use_counterfactual_utility),
        use_pcgrad=bool(args.use_pcgrad),
        rigl_sparsity=float(args.rigl_sparsity),
        rigl_every=int(args.rigl_every),
        distill=bool(args.distill),
        teacher_sha256=teacher_sha_verified,
        teacher_input_range=args.teacher_input_range,
        manifest_sha256=manifest_sha256,
        labels_sha256=labels_sha256,
    )
    config_sha256 = compute_config_sha256(exp_cfg)
    atomic_write_json(safe_out / "run_config.json", {**exp_cfg, "run_name": run_name, "config_sha256": config_sha256})

    ckpt_last = safe_out / f"katkam_{args.family}_last.pt"
    ckpt_best = safe_out / f"katkam_{args.family}_best.pt"
    history_path = safe_out / "training_history.jsonl"

    start_epoch = 1
    best_val_metric = -1e9
    global_step = 0
    if args.resume and ckpt_last.is_file():
        state = torch.load(ckpt_last, map_location=device, weights_only=True)
        resumed_epoch = validate_resume_checkpoint(
            state,
            expected_family=args.family,
            expected_epochs=args.epochs,
            expected_manifest_sha256=manifest_sha256,
            expected_config_sha256=config_sha256,
            expected_teacher_sha256=teacher_sha_verified,
        )
        model.load_state_dict(state["model"])
        arcface.load_state_dict(state["arcface"])
        optimizer.load_state_dict(state["optimizer"])
        scheduler.load_state_dict(state["scheduler"])
        scaler.load_state_dict(state["scaler"])
        if mask_sched is not None:
            if "evolve_masks" not in state or state["evolve_masks"] is None:
                raise RuntimeError("--resume with RigL enabled requires 'evolve_masks' in checkpoint.")
            mask_sched.load_state_dict(state["evolve_masks"])
        start_epoch = resumed_epoch + 1
        best_val_metric = float(state["best_val_metric"])
        global_step = int(state["global_step"])
        print(
            f"Validated resume for {run_name}: epoch={resumed_epoch}/{args.epochs}, "
            f"manifest_sha256={str(manifest_sha256)[:12]}, config_sha256={config_sha256[:12]}",
            flush=True,
        )

    last_rec: dict[str, object] = {}
    if start_epoch > args.epochs and ckpt_best.is_file():
        write_run_complete_artifacts(
            run_dir=safe_out,
            run_name=run_name,
            family=args.family,
            completed_epochs=args.epochs,
            target_epochs=args.epochs,
            manifest_sha256=manifest_sha256,
            config_sha256=config_sha256,
            ckpt_best=ckpt_best,
            ckpt_last=ckpt_last,
            best_val_metric=best_val_metric,
            last_epoch_metrics={"epoch": args.epochs, "skipped_already_complete": True},
            export_dir=export_dir,
        )
        print(f"Run {run_name} already complete ({args.epochs}/{args.epochs} epochs).", flush=True)
        return {"epoch": args.epochs, "skipped_already_complete": True}
    for epoch in range(start_epoch, args.epochs + 1):
        t0 = time.perf_counter()
        if epoch <= args.warmup_epochs:
            margin = 0.2 + (0.5 - 0.2) * (epoch / max(1, args.warmup_epochs))
        else:
            margin = 0.5
        arcface.set_margin(margin)

        model.train()
        arcface.train()
        loss_sum = 0.0
        correct = 0
        total = 0
        last_routing_stats: dict[str, object] | None = None

        for batch in train_loader:
            global_step += 1
            imgs = batch["image"].to(device, non_blocking=True)
            labels = batch["label"].to(device, non_blocking=True)
            if imgs.size(0) < 2:
                continue
            optimizer.zero_grad(set_to_none=True)

            teacher_embs = None
            if "teacher_emb" in batch:
                teacher_embs = batch["teacher_emb"].to(device, non_blocking=True)
            elif teacher_sess is not None:
                np_in = imgs.detach().cpu().numpy().astype(np.float32)
                if args.teacher_input_range == "rgb255":
                    np_in = (np_in + 1.0) * 127.5
                if teacher_static_batch == 1 and np_in.shape[0] != 1:
                    t_out = np.concatenate(
                        [teacher_sess.run(None, {teacher_input_name: np_in[i : i + 1]})[0] for i in range(np_in.shape[0])],
                        axis=0,
                    )
                elif teacher_static_batch is not None and np_in.shape[0] != teacher_static_batch:
                    raise ValueError(
                        f"Teacher expects static batch {teacher_static_batch}, got batch {np_in.shape[0]}."
                    )
                else:
                    t_out = teacher_sess.run(None, {teacher_input_name: np_in})[0]
                teacher_embs = torch.from_numpy(t_out).to(device)

            with torch.amp.autocast("cuda", enabled=use_amp):
                out = _extract_outputs(
                    args.family,
                    model,
                    imgs,
                    sparse=args.sparse_prime,
                    routing_mode=args.routing_mode,
                    measure_expert_time=True,
                )
                last_routing_stats = out.get("routing_stats")
                embs = out["embedding"]
                logits = arcface(embs, labels)
                id_loss = F.cross_entropy(logits, labels)
                qual_loss, pad_loss = compute_masked_aux_losses(out, batch, device)
                rel_loss = rel_loss_fn(embs, teacher_embs) if teacher_embs is not None else None

                utility_loss = None
                if args.use_counterfactual_utility and args.family == "prime" and isinstance(model, KatkamPrime):
                    deltas = compute_counterfactual_utility(
                        id_loss,
                        lambda j: F.cross_entropy(
                            arcface(model(imgs, sparse=False, exclude_expert=j)["embedding"], labels),
                            labels,
                        ),
                        num_experts=len(model.shared_experts),
                    )
                    target_dist = torch.softmax(deltas.unsqueeze(0), dim=-1).expand_as(out["gate_weights"]["recognition"])
                    utility_loss = F.mse_loss(out["gate_weights"]["recognition"], target_dist.detach())

                weighted_primary = [id_loss]
                if rel_loss is not None:
                    weighted_primary.append(prime_loss_fn.distill_weight * rel_loss)
                if pad_loss is not None:
                    weighted_primary.append(prime_loss_fn.pad_weight * pad_loss)
                if qual_loss is not None:
                    weighted_primary.append(prime_loss_fn.quality_weight * qual_loss)
                if utility_loss is not None:
                    weighted_primary.append(prime_loss_fn.stability_weight * utility_loss)

                reg_loss = torch.zeros((), device=device)
                exp_cost = out.get("expected_cost")
                if exp_cost is not None:
                    reg_loss = reg_loss + prime_loss_fn.cost_weight * exp_cost
                gate_w = out.get("gate_weights")
                if gate_w:
                    reg_loss = reg_loss + prime_loss_fn.balance_weight * expert_load_balance_loss(gate_w).to(device)

                loss = prime_loss_fn(
                    id_loss=id_loss,
                    rel_distill_loss=rel_loss,
                    pad_loss=pad_loss,
                    quality_loss=qual_loss,
                    expected_cost=exp_cost,
                    gate_weights=gate_w,
                    stability_loss=utility_loss,
                )

            if args.use_pcgrad and len(weighted_primary) >= 2:
                # Preserve exact pre-weighted task magnitudes (reduction="sum") AND
                # accumulate regularization gradients (cost + load balance) without dropping them.
                apply_pcgrad(weighted_primary, params, reduction="sum")
                if reg_loss.requires_grad:
                    reg_loss.backward()
                torch.nn.utils.clip_grad_norm_(params, max_norm=5.0)
                if mask_sched is not None and global_step % args.rigl_every == 0:
                    mask_sched.step_rewire()
                optimizer.step()
            else:
                scaler.scale(loss).backward()
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(params, max_norm=5.0)
                if mask_sched is not None and global_step % args.rigl_every == 0:
                    mask_sched.step_rewire()
                scaler.step(optimizer)
                scaler.update()

            if mask_sched is not None:
                mask_sched.apply_masks()

            loss_sum += float(loss.item()) * imgs.size(0)
            preds = logits.argmax(dim=1)
            correct += int((preds == labels).sum().item())
            total += int(imgs.size(0))

        scheduler.step()
        model.eval()
        arcface.eval()

        if effective_val_protocol == "identity_disjoint":
            max_val = max(2, int(getattr(args, "max_val_samples", 2048)))
            all_embs = []
            all_lbls = []
            collected = 0
            truncated = False
            with torch.no_grad():
                for batch in val_loader:
                    imgs = batch["image"].to(device, non_blocking=True)
                    lbls = batch["label"].to(device, non_blocking=True)
                    out = _extract_outputs(args.family, model, imgs, sparse=args.sparse_prime, routing_mode=args.routing_mode)
                    e_cpu = out["embedding"].detach().cpu()
                    l_cpu = lbls.detach().cpu()
                    remaining = max_val - collected
                    if remaining <= 0:
                        truncated = True
                        break
                    if e_cpu.size(0) > remaining:
                        e_cpu = e_cpu[:remaining]
                        l_cpu = l_cpu[:remaining]
                        truncated = True
                    all_embs.append(e_cpu)
                    all_lbls.append(l_cpu)
                    collected += int(e_cpu.size(0))
            val_stats = compute_identity_disjoint_val_score(torch.cat(all_embs, dim=0), torch.cat(all_lbls, dim=0))
            val_stats["val_samples_used"] = float(collected)
            val_stats["val_truncated"] = float(1 if truncated else 0)
            val_metric = float(val_stats["val_sep"])
        else:
            val_correct = 0
            val_total = 0
            with torch.no_grad():
                for batch in val_loader:
                    imgs = batch["image"].to(device, non_blocking=True)
                    labels = batch["label"].to(device, non_blocking=True)
                    out = _extract_outputs(args.family, model, imgs, sparse=args.sparse_prime, routing_mode=args.routing_mode)
                    logits = F.linear(F.normalize(out["embedding"]), F.normalize(arcface.weight))
                    val_correct += int((logits.argmax(dim=1) == labels).sum().item())
                    val_total += int(imgs.size(0))
            val_acc = 100.0 * val_correct / max(1, val_total)
            val_stats = {"closed_set_val_acc": round(val_acc, 3)}
            val_metric = val_acc

        train_acc = 100.0 * correct / max(1, total)
        rec = {
            "epoch": epoch,
            "val_protocol": effective_val_protocol,
            "split_meta": split_meta,
            "routing_mode": args.routing_mode,
            "use_counterfactual_utility": bool(args.use_counterfactual_utility),
            "use_pcgrad": bool(args.use_pcgrad),
            "margin": round(margin, 4),
            "loss": round(loss_sum / max(1, total), 5),
            "train_acc": round(train_acc, 3),
            **val_stats,
            "routing_stats": last_routing_stats,
            "seconds": round(time.perf_counter() - t0, 2),
        }
        append_jsonl_fsync(history_path, rec)
        print(json.dumps(rec), flush=True)
        last_rec = rec

        is_best = val_metric > best_val_metric
        if is_best:
            best_val_metric = val_metric

        payload = {
            "model_family": "katkam",
            "run_name": run_name,
            "architecture": args.family,
            "embedding_dim": args.embedding_dim,
            "val_protocol": effective_val_protocol,
            "routing_mode": args.routing_mode,
            "sparse_prime": bool(args.sparse_prime),
            "sparse_top_k": int(args.sparse_top_k),
            "use_counterfactual_utility": bool(args.use_counterfactual_utility),
            "use_pcgrad": bool(args.use_pcgrad),
            "epoch": epoch,
            "target_epochs": int(args.epochs),
            "global_step": global_step,
            "best_val_metric": best_val_metric,
            "manifest_sha256": manifest_sha256,
            "config_sha256": config_sha256,
            "model": model.state_dict(),
            "arcface": arcface.state_dict(),
            "optimizer": optimizer.state_dict(),
            "scheduler": scheduler.state_dict(),
            "scaler": scaler.state_dict(),
            "evolve_masks": mask_sched.state_dict() if mask_sched is not None else None,
            "teacher_sha256": teacher_sha_verified,
            "param_count": count_trainable_parameters(model),
            "production_approved": False,
        }
        # Atomic save every epoch (tmp -> fsync -> os.replace) prevents corrupted checkpoints on abrupt termination.
        atomic_torch_save(payload, ckpt_last)
        if is_best:
            atomic_torch_save(payload, ckpt_best)

    write_run_complete_artifacts(
        run_dir=safe_out,
        run_name=run_name,
        family=args.family,
        completed_epochs=args.epochs,
        target_epochs=args.epochs,
        manifest_sha256=manifest_sha256,
        config_sha256=config_sha256,
        ckpt_best=ckpt_best,
        ckpt_last=ckpt_last,
        best_val_metric=best_val_metric,
        last_epoch_metrics=last_rec,
        export_dir=export_dir,
    )
    return last_rec


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=("recognition", "hard_shared", "mmoe", "ple", "prime"), default="prime")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--protocol-manifest", type=Path, default=None, help="Authoritative protocol_manifest.json (trains on train, validates on dev only).")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--labels-jsonl", type=Path, default=None)
    parser.add_argument("--val-protocol", choices=("identity_disjoint", "closed_set"), default="identity_disjoint")
    parser.add_argument("--max-val-samples", type=int, default=2048, help="Memory cap for chunked identity-disjoint validation.")
    parser.add_argument("--embedding-dim", type=int, default=256)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--warmup-epochs", type=int, default=10)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=5e-4)
    parser.add_argument("--sparse-top-k", type=int, default=2)
    parser.add_argument("--sparse-prime", action="store_true")
    parser.add_argument("--routing-mode", choices=("batch", "per_image"), default="batch")
    parser.add_argument("--use-counterfactual-utility", action="store_true")
    parser.add_argument("--use-pcgrad", action="store_true")
    parser.add_argument("--rigl-sparsity", type=float, default=0.0, help="0 disables RigL dynamic sparsity.")
    parser.add_argument("--rigl-every", type=int, default=200)
    parser.add_argument("--distill", action="store_true")
    parser.add_argument("--teacher-onnx", type=Path, default=None)
    parser.add_argument("--teacher-sha256", type=str, default=None)
    parser.add_argument("--teacher-input-range", choices=("rgb255", "minus1_1"), default="rgb255")
    parser.add_argument("--teacher-cache", type=Path, default=None, help="Optional .npz cache for precomputed (orig, hflip) teacher embeddings.")
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--run-name", type=str, default=None, help="Logical experiment run name recorded in run_complete.json.")
    parser.add_argument("--export-dir", type=Path, default=None, help="Optional root for privacy-separated metrics/ and private_checkpoints/ exports.")
    args = parser.parse_args()
    run_training(args)


if __name__ == "__main__":
    main()
