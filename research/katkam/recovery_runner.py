#!/usr/bin/env python3
"""
KATKAM Fault-Tolerant Independent Architecture Runner.

Enables running any single KATKAM architecture (or the full 8-run suite) independently,
hydrating verified completed/partial artifacts from read-only recovery directories,
skipping completed runs, resuming partial runs from verified atomic checkpoints,
exporting non-sensitive metrics separately from private weights, and freezing model
selection on `dev` strictly before `sealed_eval`.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "research"))
sys.path.insert(0, str(REPO_ROOT / "research" / "k2_ufin"))

from dataset_manifest import resolve_safe_path
from katkam.recovery import (
    REQUIRED_KATKAM_RUNS,
    freeze_model_selection,
    hydrate_from_private_hf,
    hydrate_from_recovery_dirs,
    sha256_file,
    upload_run_to_private_hf,
    verify_completed_run_dir,
)


def _run_extra_args(run_name: str, teacher_onnx: Path | None, teacher_sha256: str | None, teacher_cache: Path | None) -> list[str]:
    distill: list[str] = []
    if run_name.endswith("_distilled"):
        if teacher_onnx is None or not teacher_sha256:
            raise ValueError(f"Run '{run_name}' requires --teacher-onnx and --teacher-sha256.")
        distill = [
            "--distill",
            "--teacher-onnx", str(teacher_onnx),
            "--teacher-sha256", str(teacher_sha256),
            "--teacher-input-range", "rgb255",
        ]
        if teacher_cache is not None:
            distill += ["--teacher-cache", str(teacher_cache)]
    mapping = {
        "recognition_teacher_free": [],
        "recognition_distilled": [*distill],
        "hard_shared_distilled": [*distill],
        "mmoe_distilled": [*distill],
        "ple_distilled": [*distill],
        "prime_dense_teacher_free": ["--routing-mode", "batch"],
        "prime_dense_distilled": ["--routing-mode", "batch", *distill],
        "prime_masked_routed_distilled": ["--sparse-prime", "--sparse-top-k", "2", "--routing-mode", "batch", *distill],
    }
    if run_name not in mapping:
        raise ValueError(f"Unknown KATKAM run name: '{run_name}'.")
    return mapping[run_name]


def _suite_status(work_dir: Path, manifest_sha: str | None) -> list[dict[str, object]]:
    rows = []
    for run_name, family in REQUIRED_KATKAM_RUNS:
        run_dir = work_dir / run_name
        try:
            rec = verify_completed_run_dir(
                run_dir,
                expected_run_name=run_name,
                expected_family=family,
                expected_manifest_sha256=manifest_sha,
            )
            rows.append({"run_name": run_name, "family": family, "status": "completed", "epochs": f"{rec['completed_epochs']}/{rec['target_epochs']}"})
        except Exception:
            last_pt = run_dir / f"katkam_{family}_last.pt"
            if last_pt.is_file():
                rows.append({"run_name": run_name, "family": family, "status": "partial", "checkpoint": str(last_pt)})
            else:
                rows.append({"run_name": run_name, "family": family, "status": "pending"})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--protocol-manifest", type=Path, default=None)
    parser.add_argument("--recovery-dir", type=Path, action="append", default=[])
    parser.add_argument("--export-dir", type=Path, default=None)
    parser.add_argument("--teacher-onnx", type=Path, default=None)
    parser.add_argument("--teacher-sha256", type=str, default=None)
    parser.add_argument("--teacher-cache", type=Path, default=None)
    parser.add_argument("--labels-jsonl", type=Path, default=None)
    parser.add_argument("--run-name", choices=tuple(n for n, _ in REQUIRED_KATKAM_RUNS), default=None)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--warmup-epochs", type=int, default=10)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--embedding-dim", type=int, default=256)
    parser.add_argument("--num-workers", type=int, default=4)
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="cuda")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--hf-repo-id", type=str, default=None, help="Optional PRIVATE Hugging Face repo_id (reads HF_TOKEN/HUGGINGFACE_TOKEN from env only).")
    parser.add_argument("--hf-prefix", type=str, default="katkam_runs")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--freeze-selection", action="store_true")
    args = parser.parse_args()

    safe_work = resolve_safe_path(args.work_dir, label="work directory")
    manifest_path = resolve_safe_path(args.protocol_manifest, label="protocol manifest") if args.protocol_manifest else (safe_work / "protocol_manifest.json")
    rec_dirs = [resolve_safe_path(d, label="recovery directory") for d in args.recovery_dir]
    hf_token = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_TOKEN") or "").strip()
    hf_repo = (args.hf_repo_id or os.environ.get("HUGGINGFACE_REPO_ID") or "").strip()

    if rec_dirs:
        exp_sha = sha256_file(manifest_path) if manifest_path.is_file() else None
        hyd = hydrate_from_recovery_dirs(
            safe_work,
            rec_dirs,
            expected_manifest_sha256=exp_sha,
            expected_teacher_sha256=args.teacher_sha256,
        )
        print("Recovery summary:", json.dumps(hyd, indent=2), flush=True)

    if hf_repo and hf_token:
        exp_sha = sha256_file(manifest_path) if manifest_path.is_file() else None
        hf_hyd = hydrate_from_private_hf(
            safe_work,
            repo_id=hf_repo,
            token=hf_token,
            prefix=args.hf_prefix,
            expected_manifest_sha256=exp_sha,
        )
        print("HF private recovery summary:", json.dumps(hf_hyd, indent=2), flush=True)

    manifest_sha = sha256_file(manifest_path) if manifest_path.is_file() else None
    if args.status:
        print(json.dumps(_suite_status(safe_work, manifest_sha), indent=2))
        return

    if args.freeze_selection:
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Protocol manifest not found: {manifest_path}")
        frozen = freeze_model_selection(safe_work, manifest_path=manifest_path)
        print("Frozen selection (dev_only):", json.dumps(frozen, indent=2))
        return

    if args.data_dir is None:
        raise ValueError("--data-dir is required to execute training runs.")
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Protocol manifest not found: {manifest_path}")

    safe_data = resolve_safe_path(args.data_dir, label="data directory")
    safe_export = resolve_safe_path(args.export_dir, label="export directory") if args.export_dir else None
    safe_teacher = resolve_safe_path(args.teacher_onnx, label="teacher ONNX") if args.teacher_onnx else None
    safe_cache = resolve_safe_path(args.teacher_cache, label="teacher cache") if args.teacher_cache else (safe_work / "sface_train_cache_orig_hflip.npz")

    targets = [(args.run_name, dict(REQUIRED_KATKAM_RUNS)[args.run_name])] if args.run_name else list(REQUIRED_KATKAM_RUNS)
    for run_name, family in targets:
        out_dir = safe_work / run_name
        try:
            verify_completed_run_dir(
                out_dir,
                expected_run_name=run_name,
                expected_family=family,
                expected_manifest_sha256=manifest_sha,
            )
            print(f"=== Skipping {run_name} (verified run_complete.json) ===", flush=True)
            continue
        except Exception:
            pass

        extra = _run_extra_args(run_name, safe_teacher, args.teacher_sha256, safe_cache)
        cmd = [
            sys.executable, str(THIS_DIR / "train.py"),
            "--family", family,
            "--run-name", run_name,
            "--data-dir", str(safe_data),
            "--protocol-manifest", str(manifest_path),
            "--output-dir", str(out_dir),
            "--embedding-dim", str(args.embedding_dim),
            "--epochs", str(args.epochs),
            "--warmup-epochs", str(args.warmup_epochs),
            "--batch-size", str(args.batch_size),
            "--num-workers", str(args.num_workers),
            "--device", args.device,
            "--seed", str(args.seed),
            *extra,
        ]
        if safe_export is not None:
            cmd += ["--export-dir", str(safe_export)]
        if args.labels_jsonl is not None:
            cmd += ["--labels-jsonl", str(resolve_safe_path(args.labels_jsonl, label="labels jsonl"))]
        if (out_dir / f"katkam_{family}_last.pt").is_file():
            cmd.append("--resume")
        print(f"=== Running {run_name} (family={family}, epochs={args.epochs}) ===", flush=True)
        subprocess.run(cmd, check=True)
        if hf_repo and hf_token:
            uploaded = upload_run_to_private_hf(
                out_dir,
                run_name=run_name,
                family=family,
                repo_id=hf_repo,
                token=hf_token,
                prefix=args.hf_prefix,
            )
            print(f"Backed up {len(uploaded)} files for {run_name} to private HF repo '{hf_repo}'.", flush=True)


if __name__ == "__main__":
    main()
