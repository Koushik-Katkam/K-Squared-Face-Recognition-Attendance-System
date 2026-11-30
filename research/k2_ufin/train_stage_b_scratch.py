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

    def __init__(self, model_path: str, device: torch.device | str = "cpu"):
        if not os.path.isfile(model_path):
            raise FileNotFoundError(f"Teacher ONNX model weights not found: {model_path}")
        import onnxruntime as ort

        self.model_path = model_path
        self.device = device
        dev_str = str(device)
        providers = (
            ["CUDAExecutionProvider", "CPUExecutionProvider"]
            if "cuda" in dev_str and torch.cuda.is_available()
            else ["CPUExecutionProvider"]
        )
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(model_path, opts, providers=providers)
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name

    def __call__(self, images_tensor: torch.Tensor) -> torch.Tensor:
        img_np = images_tensor.detach().cpu().numpy().astype(np.float32)
        batch_size = img_np.shape[0]
        if batch_size == 1:
            outputs = self.session.run([self.output_name], {self.input_name: img_np})[0]
        else:
            outs = [
                self.session.run([self.output_name], {self.input_name: img_np[i : i + 1]})[0]
                for i in range(batch_size)
            ]
            outputs = np.concatenate(outs, axis=0)
        out_tensor = torch.from_numpy(outputs).to(images_tensor.device)
        return F.normalize(out_tensor, p=2, dim=1)


import tempfile


def _resolve_safe_dataset_root(raw_root: str) -> Path:
    """
    Validates and resolves a dataset root directory against allowed workspace/temp anchors
    to prevent path traversal via CLI arguments (CWE-22 / SonarCloud).
    """
    if not raw_root or "\0" in raw_root:
        raise ValueError("Invalid dataset directory path.")
    candidate_raw = Path(raw_root)
    if ".." in candidate_raw.parts:
        raise ValueError(f"Path traversal sequence '..' forbidden in dataset path: {raw_root}")

    repo_root = Path(__file__).resolve().parent.parent.parent
    allowed_anchors = [
        repo_root.resolve(),
        Path.cwd().resolve(),
        Path(tempfile.gettempdir()).resolve(),
    ]
    extra_base = os.getenv("K2_DATASET_BASE_DIR")
    if extra_base:
        allowed_anchors.append(Path(extra_base).resolve())

    resolved = candidate_raw.resolve()
    if not any(resolved == anchor or resolved.is_relative_to(anchor) for anchor in allowed_anchors):
        raise ValueError(
            f"Dataset path '{resolved}' must reside within allowed workspace or K2_DATASET_BASE_DIR root."
        )
    return resolved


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
            q_raw = row.get("quality_score", "").strip()
            p_raw = row.get("is_spoof", "").strip()
            q_val = float(q_raw) if q_raw != "" else None
            p_val = int(p_raw) if p_raw != "" else None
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
) -> Path:
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    # 1. Fail closed when --distill is enabled without valid ONNX teacher weights (NEW-42)
    teacher_model: Optional[ONNXTeacherModel] = None
    if enable_distill:
        t_path = teacher_model_path or "backend/models/face_recognition_sface_2021dec.onnx"
        if not os.path.exists(t_path) and os.path.exists("models/face_recognition_sface_2021dec.onnx"):
            t_path = "models/face_recognition_sface_2021dec.onnx"
        if not os.path.isfile(t_path):
            raise FileNotFoundError(
                f"Teacher ONNX model missing at '{t_path}'. Refusing random-tensor distillation fallback."
            )
        teacher_model = ONNXTeacherModel(t_path, device=device)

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

    model = K2UFINStageB(embedding_dim=128).to(device)
    arcface_head = ArcFaceLoss(num_classes=num_classes, embedding_dim=128, initial_margin=m_start).to(device)

    pad_criterion = nn.CrossEntropyLoss()
    quality_criterion = nn.MSELoss()

    optimizer = torch.optim.AdamW(
        list(model.parameters()) + list(arcface_head.parameters()),
        lr=learning_rate,
        weight_decay=1e-4,
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(1, epochs), eta_min=1e-5)

    train_loader = DataLoader(train_dataset, batch_size=batch_size, shuffle=True)
    val_loader = DataLoader(val_dataset, batch_size=batch_size, shuffle=False) if len(val_dataset) > 0 else None

    output_dir.mkdir(parents=True, exist_ok=True)

    for epoch in range(1, epochs + 1):
        t0 = time.perf_counter()
        current_margin = get_margin_for_epoch(epoch, warmup_epochs, m_start, m_end)
        arcface_head.set_margin(current_margin)
        model.train()

        total_loss = 0.0
        correct_identities = 0
        total_identities = 0

        for batch in train_loader:
            images = batch["image"].to(device)
            labels = batch["label"].to(device)
            spoofs = batch["is_spoof"].to(device)
            has_pad = batch["has_pad"].to(device)
            qualities = batch["quality"].unsqueeze(1).to(device)
            has_qual = batch["has_qual"].to(device)

            optimizer.zero_grad()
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
                preds = torch.argmax(F.linear(embeddings, norm_w), dim=1)
                correct_identities += (preds == labels).sum().item()
                total_identities += len(labels)

        scheduler.step()
        train_acc = (correct_identities / max(1, total_identities)) * 100.0

        val_acc_str = "N/A (no disjoint val)"
        if val_loader is not None:
            model.eval()
            val_correct = 0
            val_total = 0
            with torch.no_grad():
                for val_batch in val_loader:
                    v_images = val_batch["image"].to(device)
                    v_labels = val_batch["label"].to(device)
                    v_emb, _, _ = model(v_images)
                    norm_w = F.normalize(arcface_head.weights, p=2, dim=1)
                    v_preds = torch.argmax(F.linear(v_emb, norm_w), dim=1)
                    val_correct += (v_preds == v_labels).sum().item()
                    val_total += len(v_labels)
            val_acc_str = f"{(val_correct / max(1, val_total)) * 100.0:.1f}%"

        print(
            f"Epoch {epoch:02d}/{epochs:02d} | Margin: {current_margin:.2f} | "
            f"Loss: {total_loss / max(1, len(train_loader)):.4f} | "
            f"Train Acc: {train_acc:.1f}% | Val Acc: {val_acc_str} | Time: {time.perf_counter() - t0:.2f}s"
        )

    checkpoint_path = output_dir / ckpt_filename
    torch.save({
        "epoch": epochs,
        "is_synthetic_smoke_test": synthetic_smoke_test,
        "dataset_dir": str(data_dir) if data_dir else None,
        "model_state_dict": model.state_dict(),
        "arcface_state_dict": arcface_head.state_dict(),
        "margin": m_end,
        "embedding_dim": 128,
    }, checkpoint_path)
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
    args = parser.parse_args()

    train_stage_b(
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.lr,
        warmup_epochs=args.warmup_epochs,
        enable_distill=args.distill,
        data_dir=args.data_dir,
        teacher_model_path=args.teacher_model,
        synthetic_smoke_test=args.synthetic_smoke_test,
    )
