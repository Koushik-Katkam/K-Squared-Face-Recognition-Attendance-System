#!/usr/bin/env python3
"""
KATKAM — Full-Scale Multi-Task Training Pipeline (CUDA AMP / Kaggle T4 x2 Ready).
Supports: recognition, hard_shared, mmoe, ple, prime (dense & sparse), optional RigL masks,
optional relational distillation from a SHA-256-verified ONNX teacher, and full resume support.

Refuses silent CPU fallback when --device cuda is requested.
Refuses missing/unverified teacher weights when --distill is requested.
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
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "research"))
sys.path.insert(0, str(REPO_ROOT / "research" / "k2_ufin"))

from dataset_manifest import resolve_safe_path
from katkam.baselines import KatkamHardShared, KatkamMMoE, KatkamPLE
from katkam.blocks import count_trainable_parameters
from katkam.evolve import DynamicSparseMaskScheduler
from katkam.prime import KatkamPrime, KatkamPrimeLoss
from katkam.specialists import ArcFaceHead, KatkamRecognitionSpecialist, RelationalDistillationLoss


VALID_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


class ManifestFaceDataset(Dataset):
    """Loads <id>/<image> identity folders with optional sidecar quality/PAD label masks."""

    def __init__(self, samples: list[tuple[Path, int, float | None, int | None]], img_size: int = 112, augment: bool = False) -> None:
        self.samples = samples
        self.img_size = img_size
        self.augment = augment

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> dict[str, object]:
        path, label, quality, pad_lbl = self.samples[idx]
        with Image.open(path) as im:
            rgb = im.convert("RGB")
            if rgb.size != (self.img_size, self.img_size):
                rgb = rgb.resize((self.img_size, self.img_size), Image.Resampling.BILINEAR)
            arr = np.asarray(rgb, dtype=np.float32)
        if self.augment and random.random() < 0.5:
            arr = np.ascontiguousarray(arr[:, ::-1, :])
        tensor = torch.from_numpy((arr / 127.5) - 1.0).permute(2, 0, 1)
        return {
            "image": tensor,
            "label": label,
            "has_quality": quality is not None,
            "quality": 0.0 if quality is None else float(quality),
            "has_pad": pad_lbl is not None,
            "pad_label": 0 if pad_lbl is None else int(pad_lbl),
        }


def _scan_identity_folder(data_dir: Path, val_ratio: float = 0.2, seed: int = 42) -> tuple[list, list, int]:
    id_dirs = sorted(p for p in data_dir.iterdir() if p.is_dir())
    if len(id_dirs) < 2:
        raise ValueError(f"Expected >= 2 identity folders under {data_dir}, found {len(id_dirs)}.")
    rng = random.Random(seed)
    train_items: list = []
    val_items: list = []
    for cls_idx, d in enumerate(id_dirs):
        imgs = sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in VALID_EXTS)
        if len(imgs) < 2:
            continue
        rng.shuffle(imgs)
        n_val = max(1, int(round(len(imgs) * val_ratio)))
        for p in imgs[:n_val]:
            val_items.append((p, cls_idx, None, None))
        for p in imgs[n_val:]:
            train_items.append((p, cls_idx, None, None))
    if not train_items or not val_items:
        raise ValueError("Dataset produced empty train or val partition.")
    return train_items, val_items, len(id_dirs)


def _verify_sha256(path: Path, expected_sha256: str) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    digest = h.hexdigest()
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


def _extract_outputs(family: str, model: nn.Module, x: torch.Tensor, *, sparse: bool) -> dict[str, object]:
    if family == "recognition":
        return {"embedding": model(x)}
    if family == "prime":
        return model(x, sparse=sparse)
    return model(x)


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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=("recognition", "hard_shared", "mmoe", "ple", "prime"), default="prime")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--embedding-dim", type=int, default=256)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--warmup-epochs", type=int, default=10)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=5e-4)
    parser.add_argument("--sparse-top-k", type=int, default=2)
    parser.add_argument("--sparse-prime", action="store_true")
    parser.add_argument("--rigl-sparsity", type=float, default=0.0, help="0 disables RigL dynamic sparsity.")
    parser.add_argument("--rigl-every", type=int, default=200)
    parser.add_argument("--distill", action="store_true")
    parser.add_argument("--teacher-onnx", type=Path, default=None)
    parser.add_argument("--teacher-sha256", type=str, default=None)
    parser.add_argument("--teacher-input-range", choices=("rgb255", "minus1_1"), default="rgb255")
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    parser.add_argument("--num-workers", type=int, default=2)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    safe_data = resolve_safe_path(args.data_dir, label="data directory")
    safe_out = resolve_safe_path(args.output_dir, label="output directory")
    safe_out.mkdir(parents=True, exist_ok=True)

    device = _select_device(args.device)
    _set_seed(args.seed)

    teacher_sess = None
    teacher_input_name = None
    teacher_sha_verified = None
    if args.distill:
        if args.teacher_onnx is None or not args.teacher_sha256:
            raise ValueError("--distill requires both --teacher-onnx and --teacher-sha256.")
        import onnxruntime as ort
        safe_teacher = resolve_safe_path(args.teacher_onnx, label="teacher ONNX model")
        if not safe_teacher.is_file():
            raise FileNotFoundError(f"Teacher model not found: {safe_teacher}")
        teacher_sha_verified = _verify_sha256(safe_teacher, args.teacher_sha256)
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if device.type == "cuda" else ["CPUExecutionProvider"]
        teacher_sess = ort.InferenceSession(str(safe_teacher), providers=providers)
        teacher_input_name = teacher_sess.get_inputs()[0].name

    train_items, val_items, num_classes = _scan_identity_folder(safe_data, seed=args.seed)
    train_loader = DataLoader(
        ManifestFaceDataset(train_items, augment=True),
        batch_size=args.batch_size,
        shuffle=True,
        num_workers=args.num_workers,
        pin_memory=(device.type == "cuda"),
        drop_last=True,
    )
    val_loader = DataLoader(
        ManifestFaceDataset(val_items, augment=False),
        batch_size=args.batch_size,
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
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    ckpt_last = safe_out / f"katkam_{args.family}_last.pt"
    ckpt_best = safe_out / f"katkam_{args.family}_best.pt"
    history_path = safe_out / "training_history.jsonl"

    start_epoch = 1
    best_val_acc = -1.0
    global_step = 0
    if args.resume and ckpt_last.is_file():
        state = torch.load(ckpt_last, map_location=device, weights_only=False)
        model.load_state_dict(state["model"])
        arcface.load_state_dict(state["arcface"])
        optimizer.load_state_dict(state["optimizer"])
        scheduler.load_state_dict(state["scheduler"])
        scaler.load_state_dict(state["scaler"])
        start_epoch = int(state["epoch"]) + 1
        best_val_acc = float(state["best_val_acc"])
        global_step = int(state["global_step"])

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

        for batch in train_loader:
            global_step += 1
            imgs = batch["image"].to(device, non_blocking=True)
            labels = batch["label"].to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)

            teacher_embs = None
            if teacher_sess is not None:
                np_in = imgs.detach().cpu().numpy()
                if args.teacher_input_range == "rgb255":
                    np_in = (np_in + 1.0) * 127.5
                t_out = teacher_sess.run(None, {teacher_input_name: np_in.astype(np.float32)})[0]
                teacher_embs = torch.from_numpy(t_out).to(device)

            with torch.amp.autocast("cuda", enabled=use_amp):
                out = _extract_outputs(args.family, model, imgs, sparse=args.sparse_prime)
                embs = out["embedding"]
                logits = arcface(embs, labels)
                id_loss = F.cross_entropy(logits, labels)
                rel_loss = rel_loss_fn(embs, teacher_embs) if teacher_embs is not None else None
                loss = prime_loss_fn(
                    id_loss=id_loss,
                    rel_distill_loss=rel_loss,
                    expected_cost=out.get("expected_cost"),
                    gate_weights=out.get("gate_weights"),
                )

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
        val_correct = 0
        val_total = 0
        with torch.no_grad():
            for batch in val_loader:
                imgs = batch["image"].to(device, non_blocking=True)
                labels = batch["label"].to(device, non_blocking=True)
                out = _extract_outputs(args.family, model, imgs, sparse=args.sparse_prime)
                logits = F.linear(F.normalize(out["embedding"]), F.normalize(arcface.weight))
                val_correct += int((logits.argmax(dim=1) == labels).sum().item())
                val_total += int(imgs.size(0))

        train_acc = 100.0 * correct / max(1, total)
        val_acc = 100.0 * val_correct / max(1, val_total)
        rec = {
            "epoch": epoch,
            "margin": round(margin, 4),
            "loss": round(loss_sum / max(1, total), 5),
            "train_acc": round(train_acc, 3),
            "val_acc": round(val_acc, 3),
            "seconds": round(time.perf_counter() - t0, 2),
        }
        with history_path.open("a", encoding="utf-8") as hf:
            hf.write(json.dumps(rec) + "\n")
        print(json.dumps(rec), flush=True)

        payload = {
            "model_family": "katkam",
            "architecture": args.family,
            "embedding_dim": args.embedding_dim,
            "epoch": epoch,
            "global_step": global_step,
            "best_val_acc": max(best_val_acc, val_acc),
            "model": model.state_dict(),
            "arcface": arcface.state_dict(),
            "optimizer": optimizer.state_dict(),
            "scheduler": scheduler.state_dict(),
            "scaler": scaler.state_dict(),
            "teacher_sha256": teacher_sha_verified,
            "param_count": count_trainable_parameters(model),
            "production_approved": False,
        }
        torch.save(payload, ckpt_last)
        if val_acc > best_val_acc:
            best_val_acc = val_acc
            torch.save(payload, ckpt_best)


if __name__ == "__main__":
    main()
