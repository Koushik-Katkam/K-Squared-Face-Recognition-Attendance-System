#!/usr/bin/env python3
"""
K²-UFIN — From-Scratch Training Engine for Stage B with ArcFace Margin Warmup (NEW-41..44).
Safeguards:
1. Fail-closed on missing/empty dataset directories (zero silent synthetic fallback).
2. Explicit --synthetic-smoke-test flag required for synthetic shape checks; writes to a separate
   SMOKE_TEST checkpoint filename so synthetic weights never overwrite genuine model checkpoints.
3. Fail-closed on missing teacher ONNX model when --distill is active (zero torch.randn fallback).
4. Strictly disjoint train/validation splits with zero image overlap.
5. Quality and PAD heads are trained ONLY on samples with verified labels from labels_manifest.csv
   (masked loss when unannotated, eliminating fabricated 0.85/0 labels).
6. Fails/skips corrupt images cleanly rather than substituting blank grey rectangles.
"""

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset
import torchvision.transforms as transforms

sys.path.insert(0, str(Path(__file__).resolve().parent))
from k2_ufin_stage_b import K2UFINStageB, relational_distillation_loss
from dataset_manifest import NearDuplicateIndex, compute_dhash64, resolve_safe_path


class ArcFaceLoss(nn.Module):
    """ArcFace Angular Margin Loss with dynamic margin schedule m(t)."""

    def __init__(self, num_classes: int, embedding_dim: int = 128, scale: float = 32.0, initial_margin: float = 0.20):
        super().__init__()
        self.num_classes = num_classes
        self.embedding_dim = embedding_dim
        self.scale = scale
        self.margin = initial_margin
        self.weights = nn.Parameter(torch.randn(num_classes, embedding_dim) * 0.01)

    def set_margin(self, new_margin: float):
        self.margin = float(new_margin)

    def forward(self, embeddings: torch.Tensor, labels: torch.Tensor) -> torch.Tensor:
        norm_weights = F.normalize(self.weights, p=2, dim=1)
        cosine = F.linear(embeddings, norm_weights).clamp(-1.0 + 1e-7, 1.0 - 1e-7)

        cos_m = math.cos(self.margin)
        sin_m = math.sin(self.margin)
        th = math.cos(math.pi - self.margin)
        mm = math.sin(math.pi - self.margin) * self.margin

        sine = torch.sqrt(1.0 - torch.pow(cosine, 2)).clamp(0, 1)
        phi = cosine * cos_m - sine * sin_m
        phi = torch.where(cosine > th, phi, cosine - mm)

        one_hot = torch.zeros_like(cosine)
        one_hot.scatter_(1, labels.view(-1, 1).long(), 1.0)
        output = (one_hot * phi) + ((1.0 - one_hot) * cosine)
        output *= self.scale
        return F.cross_entropy(output, labels)


class ONNXTeacherModel:
    """Authentic teacher ONNX inference wrapper for knowledge distillation."""

    SFACE_SHA256 = "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"

    def __init__(self, model_path: str, device: torch.device | str = "cpu", expected_hash=None,
                 input_range="rgb255"):
        safe_model_path = resolve_safe_path(model_path, label="teacher ONNX model")
        if not safe_model_path.is_file():
            raise FileNotFoundError(f"Teacher ONNX model weights not found: {safe_model_path}")
        with open(safe_model_path, "rb") as stream:
            self.sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
        if self.sha256 != (expected_hash or self.SFACE_SHA256):
            raise ValueError("Teacher ONNX digest differs from expected SHA-256")
        if input_range not in ("rgb255", "normalized") or (self.sha256 == self.SFACE_SHA256 and input_range != "rgb255"):
            raise ValueError("Invalid teacher preprocessing contract")
        self.input_range = input_range
        import onnxruntime as ort
        ort.disable_telemetry_events()

        self.model_path = str(safe_model_path)
        self.device = device
        dev_str = str(device)
        providers = (
            ["CUDAExecutionProvider", "CPUExecutionProvider"]
            if "cuda" in dev_str and torch.cuda.is_available()
            else ["CPUExecutionProvider"]
        )
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        opts.intra_op_num_threads = max(1, torch.get_num_threads())
        self.session = ort.InferenceSession(str(safe_model_path), opts, providers=providers)
        input_meta = self.session.get_inputs()[0]
        self.input_name = input_meta.name
        self.dynamic_batch = not (isinstance(input_meta.shape[0], int) and input_meta.shape[0] == 1)
        self.output_name = self.session.get_outputs()[0].name

    def __call__(self, images_tensor: torch.Tensor) -> torch.Tensor:
        img_np = images_tensor.detach().cpu().numpy().astype(np.float32)
        if self.input_range == "rgb255":
            img_np = (img_np + 1.0) * 127.5
        batch_size = img_np.shape[0]
        if batch_size == 1 or self.dynamic_batch:
            outputs = self.session.run([self.output_name], {self.input_name: img_np})[0]
        else:
            outs = [
                self.session.run([self.output_name], {self.input_name: img_np[i : i + 1]})[0]
                for i in range(batch_size)
            ]
            outputs = np.concatenate(outs, axis=0)
        out_tensor = torch.from_numpy(outputs).to(images_tensor.device)
        return F.normalize(out_tensor, p=2, dim=1)


def _resolve_safe_dataset_root(raw_root: str) -> Path:
    """
    Validates and resolves a dataset root directory against allowed workspace/temp anchors
    to prevent path traversal via CLI arguments (CWE-22 / SonarCloud).
    """
    return resolve_safe_path(
        raw_root,
        extra_env_vars=("K2_DATASET_BASE_DIR", "K2_RESEARCH_BASE_DIR"),
        label="dataset path",
    )


def _load_annotations_manifest(safe_root: Path) -> Dict[str, Tuple[Optional[float], Optional[int]]]:
    """
    Loads verified per-image quality & PAD labels from `<safe_root>/labels_manifest.csv`.
    Columns: rel_path,quality_score,is_spoof
    """
    resolved_root = safe_root.resolve()
    manifest_path = (resolved_root / "labels_manifest.csv").resolve()
    if not manifest_path.is_relative_to(resolved_root):
        raise ValueError("Path traversal blocked in labels_manifest.csv resolution")
    annotations: Dict[str, Tuple[Optional[float], Optional[int]]] = {}
    if not manifest_path.is_file():
        return annotations

    with open(manifest_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rel = (row.get("rel_path") or "").strip().replace("\\", "/")
            if not rel or ".." in Path(rel).parts:
                continue
            if rel in annotations:
                raise ValueError("Duplicate annotation for the same image")
            q_raw = (row.get("quality_score") or "").strip()
            p_raw = (row.get("is_spoof") or "").strip()
            q_val = float(q_raw) if q_raw != "" else None
            p_val = int(p_raw) if p_raw != "" else None
            if q_val is not None and not (0 <= q_val <= 1):
                raise ValueError("Quality label must be finite and in [0,1]")
            if p_val is not None and p_val not in (0, 1):
                raise ValueError("PAD label must be 0 or 1")
            annotations[rel] = (q_val, p_val)
    return annotations


class RealFacialDataset(Dataset):
    """
    Strict real facial image dataset loader (fail-closed, zero synthetic fallback, zero train/val leakage).
    """

    def __init__(self, root_dir: str, is_train: bool = True):
        safe_root = _resolve_safe_dataset_root(root_dir)
        if not safe_root.is_dir():
            raise FileNotFoundError(
                f"Real facial dataset directory does not exist: '{safe_root}'. Supply --data-dir or use --synthetic-smoke-test."
            )

        self.is_train = is_train
        self.samples: List[Tuple[str, int, int, bool, float, bool]] = []
        self.identity_to_idx: Dict[str, int] = {}

        if is_train:
            self.transform = transforms.Compose([
                transforms.Resize((112, 112)),
                transforms.RandomHorizontalFlip(p=0.5),
                transforms.ColorJitter(brightness=0.2, contrast=0.2, saturation=0.1),
                transforms.ToTensor(),
                transforms.Normalize(mean=[0.5, 0.5, 0.5], std=[0.5, 0.5, 0.5]),
            ])
        else:
            self.transform = transforms.Compose([
                transforms.Resize((112, 112)),
                transforms.ToTensor(),
                transforms.Normalize(mean=[0.5, 0.5, 0.5], std=[0.5, 0.5, 0.5]),
            ])

        annotations = _load_annotations_manifest(safe_root)
        valid_exts = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
        id_dirs = sorted(p.name for p in safe_root.iterdir() if p.is_dir())
        if not id_dirs:
            raise ValueError(f"Dataset directory '{safe_root}' contains zero identity subdirectories.")

        for idx, id_dir in enumerate(id_dirs):
            self.identity_to_idx[id_dir] = idx
            dir_path = (safe_root / id_dir).resolve()
            if not dir_path.is_relative_to(safe_root):
                continue
            img_files = sorted(
                p.name for p in dir_path.iterdir() if p.is_file() and p.suffix.lower() in valid_exts
            )
            if not img_files:
                continue

            # Verify image readability up front; skip corrupted files instead of grey substitution
            verified_files: List[str] = []
            for fname in img_files:
                fpath = (dir_path / fname).resolve()
                if not fpath.is_relative_to(dir_path):
                    continue
                try:
                    with Image.open(fpath) as im:
                        im.verify()
                    verified_files.append(fname)
                except Exception as exc:
                    print(f"[Dataset Warning] Skipping unreadable image {fpath}: {exc}")

            if not verified_files:
                continue

            # Disjoint split (NEW-44): single-sample identities stay in train ONLY, never leaked to val
            if len(verified_files) == 1:
                selected_files = verified_files if is_train else []
            else:
                split_point = max(1, min(len(verified_files) - 1, int(len(verified_files) * 0.8)))
                selected_files = verified_files[:split_point] if is_train else verified_files[split_point:]

            for fname in selected_files:
                img_path = str((dir_path / fname).resolve())
                rel_key = f"{id_dir}/{fname}"
                q_val, p_val = annotations.get(rel_key, (None, None))
                has_qual = q_val is not None
                has_pad = p_val is not None
                self.samples.append((
                    img_path,
                    idx,
                    p_val if p_val is not None else 0,
                    has_pad,
                    q_val if q_val is not None else 0.0,
                    has_qual,
                ))

        if is_train and not self.samples:
            raise ValueError(f"Zero readable training face images found under '{root_dir}'.")

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> Dict[str, torch.Tensor]:
        img_path, id_idx, is_spoof, has_pad, quality, has_qual = self.samples[idx]
        with Image.open(img_path) as img:
            tensor = self.transform(img.convert("RGB"))
        return {
            "image": tensor,
            "label": torch.tensor(id_idx, dtype=torch.long),
            "is_spoof": torch.tensor(is_spoof, dtype=torch.long),
            "has_pad": torch.tensor(has_pad, dtype=torch.bool),
            "quality": torch.tensor(quality, dtype=torch.float32),
            "has_qual": torch.tensor(has_qual, dtype=torch.bool),
        }


class SyntheticSmokeDataset(Dataset):
    """Explicit synthetic shape-verification dataset used ONLY with --synthetic-smoke-test."""

    def __init__(self, is_train: bool = True, num_identities: int = 16, samples_per_id: int = 6):
        self.is_train = is_train
        self.transform = transforms.Compose([
            transforms.ToTensor(),
            transforms.Normalize(mean=[0.5, 0.5, 0.5], std=[0.5, 0.5, 0.5]),
        ])
        self.identity_to_idx = {f"smoke_id_{i}": i for i in range(num_identities)}
        self.samples = []
        for id_idx in range(num_identities):
            for s_idx in range(samples_per_id):
                is_spoof = 1 if (id_idx % 5 == 0 and s_idx == 0) else 0
                quality = 0.85 if is_spoof == 0 else 0.35
                self.samples.append((id_idx, is_spoof, quality))

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> Dict[str, torch.Tensor]:
        id_idx, is_spoof, quality = self.samples[idx]
        rng = np.random.default_rng(idx + (10000 if not self.is_train else 0))
        img_arr = rng.integers(0, 255, size=(112, 112, 3), dtype=np.uint8)
        tensor = self.transform(Image.fromarray(img_arr))
        return {
            "image": tensor,
            "label": torch.tensor(id_idx, dtype=torch.long),
            "is_spoof": torch.tensor(is_spoof, dtype=torch.long),
            "has_pad": torch.tensor(True, dtype=torch.bool),
            "quality": torch.tensor(quality, dtype=torch.float32),
            "has_qual": torch.tensor(True, dtype=torch.bool),
        }


def get_margin_for_epoch(epoch: int, warmup_epochs: int = 10, m_start: float = 0.20, m_end: float = 0.50) -> float:
    if epoch >= warmup_epochs:
        return m_end
    alpha = epoch / float(max(1, warmup_epochs))
    return m_start + alpha * (m_end - m_start)


def _compute_open_set_metrics(embeddings: np.ndarray, labels: np.ndarray) -> Dict[str, Optional[float]]:
    """Compute open-set pairwise cosine verification metrics (EER and TAR@FAR) on a validation split."""
    n = len(embeddings)
    if n < 2:
        return {"eer": None, "tar_at_far_1e2": None, "tar_at_far_1e3": None, "separation_margin": None, "calibrated_threshold": None}
    norms = np.linalg.norm(embeddings, axis=1, keepdims=True).clip(min=1e-12)
    normed = embeddings / norms
    sim = normed @ normed.T
    tri_i, tri_j = np.triu_indices(n, k=1)
    scores = sim[tri_i, tri_j]
    same = labels[tri_i] == labels[tri_j]
    genuine = scores[same]
    impostor = scores[~same]
    if len(genuine) == 0 or len(impostor) == 0:
        return {"eer": None, "tar_at_far_1e2": None, "tar_at_far_1e3": None, "separation_margin": None, "calibrated_threshold": None}

    # Vectorized exact ROC sweep in O(P log P) so large validation splits finish in milliseconds.
    order = np.argsort(scores, kind="mergesort")[::-1]
    sorted_scores = scores[order]
    sorted_same = same[order]
    tp_cum = np.cumsum(sorted_same, dtype=np.float64)
    fp_cum = np.cumsum(~sorted_same, dtype=np.float64)
    distinct = np.r_[np.nonzero(np.diff(sorted_scores))[0], len(sorted_scores) - 1]
    tars = tp_cum[distinct] / len(genuine)
    fars = fp_cum[distinct] / len(impostor)
    frrs = 1.0 - tars
    eer_idx = int(np.argmin(np.abs(fars - frrs)))
    best_eer = float((fars[eer_idx] + frrs[eer_idx]) / 2.0)
    best_thresh = float(sorted_scores[distinct[eer_idx]])
    tar_1e2 = float(tars[fars <= 1e-2].max()) if np.any(fars <= 1e-2) else 0.0
    tar_1e3 = float(tars[fars <= 1e-3].max()) if np.any(fars <= 1e-3) else 0.0
    far_1e2_idx = np.nonzero(fars <= 1e-2)[0]
    thresh_1e2 = float(sorted_scores[distinct[far_1e2_idx[-1]]]) if len(far_1e2_idx) > 0 else best_thresh

    # Open-set identification split (ISO/IEC 19795-1 style FPIR & FNIR) when >= 4 multi-sample classes exist.
    fpir_eer: Optional[float] = None
    fnir_eer: Optional[float] = None
    fpir_1e2: Optional[float] = None
    fnir_1e2: Optional[float] = None
    multi_ids = []
    for uid in sorted(set(labels.tolist())):
        idxs = np.nonzero(labels == uid)[0]
        if len(idxs) >= 2:
            multi_ids.append((uid, idxs))
    if len(multi_ids) >= 4:
        split_cls = len(multi_ids) // 2
        enrolled = multi_ids[:split_cls]
        unknown = multi_ids[split_cls:]
        centroids = []
        gen_embs = []
        gen_targets = []
        for cls_pos, (_, idxs) in enumerate(enrolled):
            g_cnt = max(1, len(idxs) // 2)
            c = normed[idxs[:g_cnt]].mean(axis=0)
            c = c / max(1e-12, float(np.linalg.norm(c)))
            centroids.append(c)
            for p_idx in idxs[g_cnt:]:
                gen_embs.append(normed[p_idx])
                gen_targets.append(cls_pos)
        unk_idx = np.concatenate([idxs for _, idxs in unknown])
        if centroids and gen_embs and len(unk_idx) > 0:
            c_mat = np.stack(centroids, axis=0)
            g_probe = np.stack(gen_embs, axis=0)
            u_probe = normed[unk_idx]
            g_sims = g_probe @ c_mat.T
            u_sims = u_probe @ c_mat.T
            g_top_idx = np.argmax(g_sims, axis=1)
            g_top_sim = g_sims[np.arange(len(g_probe)), g_top_idx]
            u_top_sim = np.max(u_sims, axis=1)
            t_arr = np.asarray(gen_targets)
            fpir_eer = float(np.mean(u_top_sim >= best_thresh))
            fnir_eer = float(np.mean((g_top_sim < best_thresh) | (g_top_idx != t_arr)))
            fpir_1e2 = float(np.mean(u_top_sim >= thresh_1e2))
            fnir_1e2 = float(np.mean((g_top_sim < thresh_1e2) | (g_top_idx != t_arr)))

    return {
        "eer": best_eer,
        "tar_at_far_1e2": tar_1e2,
        "tar_at_far_1e3": tar_1e3,
        "fpir_at_eer": fpir_eer,
        "fnir_at_eer": fnir_eer,
        "fpir_at_far_1e2": fpir_1e2,
        "fnir_at_far_1e2": fnir_1e2,
        "mean_genuine_sim": float(np.mean(genuine)),
        "mean_impostor_sim": float(np.mean(impostor)),
        "separation_margin": float(np.mean(genuine) - np.mean(impostor)),
        "calibrated_threshold": best_thresh,
    }


def train_stage_b(
    epochs: int = 15,
    batch_size: int = 16,
    learning_rate: float = 1e-3,
    warmup_epochs: int = 5,
    m_start: float = 0.20,
    m_end: float = 0.50,
    enable_distill: bool = False,
    data_dir: Optional[str] = None,
    teacher_model_path: Optional[str] = None,
    output_dir: Path = Path("research/k2_ufin/checkpoints"),
    synthetic_smoke_test: bool = False,
    teacher_sha256: Optional[str] = None,
    teacher_input_range: str = "rgb255",
    embedding_dim: int = 128,
    seed: int = 42,
    resume: bool = False,
    num_workers: int = 0,
    use_amp: bool = False,
    early_stopping_patience: int = 0,
) -> Path:
    if embedding_dim not in (128, 256, 512) or batch_size < 2 or epochs < 1:
        raise ValueError("Choose 128, 256 or 512 dimensions, batch size >=2 and positive epochs")
    torch.manual_seed(seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    # 1. Fail closed when --distill is enabled without valid ONNX teacher weights (NEW-42)
    teacher_model: Optional[ONNXTeacherModel] = None
    if enable_distill:
        t_path = teacher_model_path or "backend/models/face_recognition_sface_2021dec.onnx"
        if teacher_model_path is None and not os.path.exists(t_path) and os.path.exists("models/face_recognition_sface_2021dec.onnx"):
            t_path = "models/face_recognition_sface_2021dec.onnx"
        safe_teacher_path = resolve_safe_path(t_path, label="teacher ONNX model")
        if not safe_teacher_path.is_file():
            raise FileNotFoundError(
                f"Teacher ONNX model missing at '{safe_teacher_path}'. Refusing random-tensor distillation fallback."
            )
        teacher_model = ONNXTeacherModel(
            str(safe_teacher_path),
            device=device,
            expected_hash=teacher_sha256,
            input_range=teacher_input_range,
        )

    # 2. Enforce explicit separation between real training and synthetic smoke testing (NEW-41)
    if synthetic_smoke_test:
        if data_dir:
            raise ValueError("Cannot specify --data-dir alongside --synthetic-smoke-test.")
        train_dataset: Dataset = SyntheticSmokeDataset(is_train=True)
        val_dataset: Dataset = SyntheticSmokeDataset(is_train=False)
        num_classes = len(train_dataset.identity_to_idx)  # type: ignore[attr-defined]
        ckpt_filename = "k2_ufin_stage_b_SMOKE_TEST_SYNTHETIC.pt"
    else:
        if not data_dir:
            raise ValueError(
                "--data-dir is mandatory for genuine training. Pass --synthetic-smoke-test only for CI pipeline shape tests."
            )
        train_dataset = RealFacialDataset(root_dir=data_dir, is_train=True)
        val_dataset = RealFacialDataset(root_dir=data_dir, is_train=False)
        num_classes = len(train_dataset.identity_to_idx)  # type: ignore[attr-defined]
        ckpt_filename = "k2_ufin_stage_b_final.pt"

    if len(train_dataset) < 2:
        raise ValueError("At least two training samples are required for batch normalization")
    data_signature = "synthetic-smoke-v1"
    if not synthetic_smoke_test:
        digest = hashlib.sha256()
        seen = set()
        training_images = NearDuplicateIndex()
        for split, ds in (("train", train_dataset), ("validation", val_dataset)):
            for filename, *labels in ds.samples:
                with open(filename, "rb") as stream:
                    signature = hashlib.file_digest(stream, "sha256").hexdigest()
                if signature in seen:
                    raise ValueError("Duplicate image content across training dataset")
                seen.add(signature)
                perceptual = compute_dhash64(Path(filename))
                if split == "train":
                    training_images.add(perceptual)
                elif next(training_images.matches(perceptual), None) is not None:
                    raise ValueError("Possible train/validation near duplicate; adjudicate the dataset")
                digest.update(json.dumps([split, Path(filename).relative_to(Path(data_dir).resolve()).as_posix(),
                                          labels, signature]).encode())
        data_signature = digest.hexdigest()
    config = dict(data_signature=data_signature, synthetic=synthetic_smoke_test, epochs=epochs, seed=seed,
                  embedding_dim=embedding_dim, batch_size=batch_size, warmup_epochs=warmup_epochs,
                  margin_start=m_start, margin_end=m_end, learning_rate=learning_rate, device=str(device),
                  teacher_sha256=teacher_model.sha256 if teacher_model else None,
                  teacher_input_range=teacher_input_range, torch_version=str(torch.__version__))
    model = K2UFINStageB(embedding_dim=embedding_dim).to(device)
    arcface_head = ArcFaceLoss(num_classes=num_classes, embedding_dim=embedding_dim, initial_margin=m_start).to(device)

    pad_criterion = nn.CrossEntropyLoss()
    quality_criterion = nn.MSELoss()

    optimizer = torch.optim.AdamW(
        list(model.parameters()) + list(arcface_head.parameters()),
        lr=learning_rate,
        weight_decay=1e-4,
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(1, epochs), eta_min=1e-5)

    # Fold a singleton tail into the preceding batch instead of passing one example to BatchNorm1d.
    pin_mem = device.type == "cuda"

    def epoch_loader(epoch):
        order = torch.randperm(len(train_dataset), generator=torch.Generator().manual_seed(seed+epoch)).tolist()
        batches = [order[i:i+batch_size] for i in range(0, len(order), batch_size)]
        if len(batches[-1]) == 1:
            batches[-2].extend(batches.pop())
        return DataLoader(train_dataset, batch_sampler=batches, num_workers=num_workers, pin_memory=pin_mem)

    val_loader = (
        DataLoader(val_dataset, batch_size=batch_size, shuffle=False, num_workers=num_workers, pin_memory=pin_mem)
        if len(val_dataset) > 0
        else None
    )

    safe_output_dir = resolve_safe_path(output_dir, label="output directory")
    safe_output_dir.mkdir(parents=True, exist_ok=True)

    checkpoint_path = safe_output_dir / ckpt_filename
    start_epoch = 0
    if resume:
        checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
        if checkpoint.get("config") != config:
            raise ValueError("Checkpoint differs from requested training configuration or dataset")
        model.load_state_dict(checkpoint["model_state_dict"])
        arcface_head.load_state_dict(checkpoint["arcface_state_dict"])
        optimizer.load_state_dict(checkpoint["optimizer_state_dict"])
        scheduler.load_state_dict(checkpoint["scheduler_state_dict"])
        torch.set_rng_state(checkpoint["cpu_rng"])
        if device.type == "cuda":
            torch.cuda.set_rng_state_all(checkpoint["cuda_rng"])
        start_epoch = checkpoint["epoch"]
    elif checkpoint_path.exists():
        raise FileExistsError("Use --resume or a fresh output directory")
    if start_epoch == epochs:
        return checkpoint_path

    amp_enabled = bool(use_amp and device.type == "cuda")
    scaler = torch.amp.GradScaler("cuda", enabled=amp_enabled) if hasattr(torch, "amp") else None
    history: list[dict] = []
    history_path = safe_output_dir / "training_history.json"
    summary_path = safe_output_dir / "run_summary.json"
    best_ckpt_path = safe_output_dir / "k2_ufin_stage_b_best.pt"
    best_score = -1.0
    epochs_without_improve = 0
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)
    if resume and not synthetic_smoke_test and history_path.is_file():
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"))[:start_epoch]
            for h in history:
                h_score = (1.0 - h["eer"]) * 100.0 if h.get("eer") is not None else (h.get("val_acc") if h.get("val_acc") is not None else h.get("train_acc", -1.0))
                best_score = max(best_score, h_score)
        except (OSError, json.JSONDecodeError, TypeError):
            history = []

    if not synthetic_smoke_test:
        pad_train = sum(1 for row in train_dataset.samples if row[3])  # type: ignore[attr-defined]
        qual_train = sum(1 for row in train_dataset.samples if row[5])  # type: ignore[attr-defined]
        print(
            f"[Training] Device={device} | AMP={amp_enabled} | Classes={num_classes} | "
            f"Train={len(train_dataset)} | Val={len(val_dataset)} | Epochs={epochs} | "
            f"PAD_labels={pad_train}/{len(train_dataset)} | Qual_labels={qual_train}/{len(train_dataset)}",
            flush=True,
        )

    for epoch in range(start_epoch + 1, epochs + 1):
        train_loader = epoch_loader(epoch)
        t0 = time.perf_counter()
        current_margin = get_margin_for_epoch(epoch, warmup_epochs, m_start, m_end)
        arcface_head.set_margin(current_margin)
        model.train()

        total_loss = 0.0
        correct_identities = 0
        total_identities = 0

        for batch in train_loader:
            images = batch["image"].to(device, non_blocking=pin_mem)
            labels = batch["label"].to(device, non_blocking=pin_mem)
            spoofs = batch["is_spoof"].to(device, non_blocking=pin_mem)
            has_pad = batch["has_pad"].to(device, non_blocking=pin_mem)
            qualities = batch["quality"].unsqueeze(1).to(device, non_blocking=pin_mem)
            has_qual = batch["has_qual"].to(device, non_blocking=pin_mem)

            optimizer.zero_grad()
            if amp_enabled:
                with torch.amp.autocast("cuda"):
                    embeddings, pred_qualities, pred_pad = model(images)
                    loss = arcface_head(embeddings, labels)
                    if has_pad.any():
                        loss = loss + 0.5 * pad_criterion(pred_pad[has_pad], spoofs[has_pad])
                    if has_qual.any():
                        loss = loss + 0.2 * quality_criterion(pred_qualities[has_qual], qualities[has_qual])
                if enable_distill and teacher_model is not None:
                    teacher_embed = teacher_model(images)
                    loss = loss + 0.3 * relational_distillation_loss(embeddings.float(), teacher_embed)
                assert scaler is not None
                scaler.scale(loss).backward()
                scaler.step(optimizer)
                scaler.update()
            else:
                embeddings, pred_qualities, pred_pad = model(images)

                loss = arcface_head(embeddings, labels)

                # Masked auxiliary supervision: never train PAD or Quality heads on fabricated labels (NEW-43)
                if has_pad.any():
                    loss = loss + 0.5 * pad_criterion(pred_pad[has_pad], spoofs[has_pad])
                if has_qual.any():
                    loss = loss + 0.2 * quality_criterion(pred_qualities[has_qual], qualities[has_qual])

                if enable_distill and teacher_model is not None:
                    teacher_embed = teacher_model(images)
                    loss = loss + 0.3 * relational_distillation_loss(embeddings, teacher_embed)

                loss.backward()
                optimizer.step()

            total_loss += loss.item()
            with torch.no_grad():
                norm_w = F.normalize(arcface_head.weights, p=2, dim=1)
                preds = torch.argmax(F.linear(embeddings.float(), norm_w), dim=1)
                correct_identities += (preds == labels).sum().item()
                total_identities += len(labels)

        scheduler.step()
        train_acc = (correct_identities / max(1, total_identities)) * 100.0

        val_acc_str = "N/A (no disjoint val)"
        val_acc: Optional[float] = None
        val_open: Dict[str, Optional[float]] = {}
        if val_loader is not None:
            model.eval()
            val_correct = 0
            val_total = 0
            val_embs: List[np.ndarray] = []
            val_lbls: List[np.ndarray] = []
            with torch.no_grad():
                for val_batch in val_loader:
                    v_images = val_batch["image"].to(device, non_blocking=pin_mem)
                    v_labels = val_batch["label"].to(device, non_blocking=pin_mem)
                    v_emb, _, _ = model(v_images)
                    norm_w = F.normalize(arcface_head.weights, p=2, dim=1)
                    v_preds = torch.argmax(F.linear(v_emb, norm_w), dim=1)
                    val_correct += (v_preds == v_labels).sum().item()
                    val_total += len(v_labels)
                    val_embs.append(v_emb.cpu().numpy())
                    val_lbls.append(v_labels.cpu().numpy())
            val_acc = (val_correct / max(1, val_total)) * 100.0
            val_acc_str = f"{val_acc:.1f}%"
            if val_embs:
                val_open = _compute_open_set_metrics(np.concatenate(val_embs, axis=0), np.concatenate(val_lbls, axis=0))

        eer_str = f" | Val EER: {val_open['eer']*100:.2f}%" if val_open.get("eer") is not None else ""
        print(
            f"Epoch {epoch:02d}/{epochs:02d} | Margin: {current_margin:.2f} | "
            f"Loss: {total_loss / max(1, len(train_loader)):.4f} | "
            f"Train Acc: {train_acc:.1f}% | Val Acc: {val_acc_str}{eer_str} | Time: {time.perf_counter() - t0:.2f}s"
        )

        payload = {
            "epoch": epoch, "config": config, "is_synthetic_smoke_test": synthetic_smoke_test,
            "model_state_dict": model.state_dict(), "arcface_state_dict": arcface_head.state_dict(),
            "optimizer_state_dict": optimizer.state_dict(), "scheduler_state_dict": scheduler.state_dict(),
            "cpu_rng": torch.get_rng_state(), "cuda_rng": torch.cuda.get_rng_state_all() if device.type == "cuda" else [],
            "margin": current_margin, "embedding_dim": embedding_dim, "production_approved": False,
            "training_loss": total_loss/max(1, len(train_loader)), "train_correct": correct_identities,
            "train_count": total_identities, "validation_correct": val_correct if val_loader else None,
            "validation_count": val_total if val_loader else 0,
            "validation_open_set": val_open,
        }
        temporary = checkpoint_path.with_suffix(".tmp")
        torch.save(payload, temporary)
        os.replace(temporary, checkpoint_path)

        if not synthetic_smoke_test:
            peak_vram_mb = round(torch.cuda.max_memory_allocated(device) / (1024 * 1024), 2) if device.type == "cuda" else 0.0
            history.append({
                "epoch": epoch,
                "margin": current_margin,
                "loss": total_loss / max(1, len(train_loader)),
                "train_acc": train_acc,
                "val_acc": val_acc,
                "peak_vram_mb": peak_vram_mb,
                **val_open,
            })
            history_path.write_text(json.dumps(history, indent=2), encoding="utf-8")
            score = (
                (1.0 - val_open["eer"]) * 100.0
                if val_open.get("eer") is not None
                else (val_acc if val_acc is not None else train_acc)
            )
            if score > best_score:
                best_score = score
                epochs_without_improve = 0
                torch.save(payload, best_ckpt_path)
            else:
                epochs_without_improve += 1
            if early_stopping_patience > 0 and epochs_without_improve >= early_stopping_patience:
                print(
                    f"[Early Stopping] No validation improvement for {early_stopping_patience} epochs (best score={best_score:.4f}).",
                    flush=True,
                )
                break

    if not synthetic_smoke_test:
        pad_train = sum(1 for row in train_dataset.samples if row[3])  # type: ignore[attr-defined]
        qual_train = sum(1 for row in train_dataset.samples if row[5])  # type: ignore[attr-defined]
        pad_val = sum(1 for row in val_dataset.samples if row[3])  # type: ignore[attr-defined]
        qual_val = sum(1 for row in val_dataset.samples if row[5])  # type: ignore[attr-defined]
        summary = {
            "device": str(device),
            "amp": amp_enabled,
            "gpu_name": torch.cuda.get_device_name(device) if device.type == "cuda" else "cpu",
            "peak_vram_mb": round(torch.cuda.max_memory_allocated(device) / (1024 * 1024), 2) if device.type == "cuda" else 0.0,
            "classes": num_classes,
            "train_samples": len(train_dataset),
            "val_samples": len(val_dataset),
            "epochs_completed": len(history),
            "teacher_distillation": bool(enable_distill and teacher_model is not None),
            "teacher_sha256": teacher_model.sha256 if teacher_model else None,
            "teacher_input_range": teacher_input_range if teacher_model else None,
            "annotation_coverage": {
                "train_pad_annotated": pad_train,
                "train_qual_annotated": qual_train,
                "val_pad_annotated": pad_val,
                "val_qual_annotated": qual_val,
            },
            "best_score": best_score,
            "last_epoch": history[-1] if history else None,
        }
        summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\n[Checkpoint Saved] -> {checkpoint_path}")
    return checkpoint_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="K²-UFIN Stage B Training Script")
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--warmup-epochs", type=int, default=3)
    parser.add_argument("--distill", action="store_true")
    parser.add_argument("--data-dir", type=str, default=None)
    parser.add_argument("--teacher-model", type=str, default=None)
    parser.add_argument("--synthetic-smoke-test", action="store_true", help="Explicit CI synthetic pipeline smoke test")
    parser.add_argument("--output", type=Path, default=Path("research/k2_ufin/checkpoints"))
    parser.add_argument("--embedding-dim", type=int, choices=[128, 256, 512], default=128)
    parser.add_argument("--teacher-sha256")
    parser.add_argument("--teacher-input-range", choices=["rgb255", "normalized"], default="rgb255")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--amp", action="store_true", help="Enable CUDA automatic mixed precision")
    parser.add_argument("--early-stopping-patience", type=int, default=0)
    args = parser.parse_args()

    train_stage_b(
        output_dir=args.output, seed=args.seed, resume=args.resume, embedding_dim=args.embedding_dim,
        teacher_sha256=args.teacher_sha256, teacher_input_range=args.teacher_input_range,
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.lr,
        warmup_epochs=args.warmup_epochs,
        enable_distill=args.distill,
        data_dir=args.data_dir,
        teacher_model_path=args.teacher_model,
        synthetic_smoke_test=args.synthetic_smoke_test,
        num_workers=args.num_workers,
        use_amp=args.amp,
        early_stopping_patience=args.early_stopping_patience,
    )
