#!/usr/bin/env python3
"""
KATKAM Fault-Tolerant Training, Verified Resume, Recovery & Freeze-Gate Helpers.

Design principles:
- Atomic writes everywhere (`tmp` in same directory -> flush -> fsync -> os.replace).
- Strict fail-closed resume validation (`architecture`, `epoch`, `manifest_sha256`,
  `config_sha256`, and `teacher_sha256` must match).
- Privacy separation: small non-sensitive JSON/JSONL metrics exports NEVER bundle
  raw face images, `private_collision_review.json`, or teacher embedding caches (`.npz`).
  Model weights (`.pt`) and teacher caches stay strictly in private recovery directories.
- Sealed evaluation freeze gate: `sealed_eval` cannot execute until all required
  runs have verified `run_complete.json` markers AND `model_selection_freeze.json`
  has been frozen strictly from `dev` metrics.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import time
from typing import Any

# Canonical 8-run controlled experimental protocol (unchanged architecture & budgets).
REQUIRED_KATKAM_RUNS: tuple[tuple[str, str], ...] = (
    ("recognition_teacher_free", "recognition"),
    ("recognition_distilled", "recognition"),
    ("hard_shared_distilled", "hard_shared"),
    ("mmoe_distilled", "mmoe"),
    ("ple_distilled", "ple"),
    ("prime_dense_teacher_free", "prime"),
    ("prime_dense_distilled", "prime"),
    ("prime_masked_routed_distilled", "prime"),
)

# Files/suffixes strictly forbidden from non-sensitive metrics export bundles.
FORBIDDEN_PUBLIC_SUBSTRINGS: tuple[str, ...] = ("private_collision_review",)
FORBIDDEN_PUBLIC_SUFFIXES: tuple[str, ...] = (".npz", ".npy", ".jpg", ".jpeg", ".png", ".bmp", ".webp", ".pt", ".onnx")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def compute_config_sha256(config: dict[str, Any]) -> str:
    return sha256_bytes(canonical_json_bytes(config))


def build_experiment_config(
    *,
    family: str,
    embedding_dim: int,
    epochs: int,
    warmup_epochs: int,
    batch_size: int,
    lr: float,
    weight_decay: float,
    seed: int,
    val_protocol: str,
    routing_mode: str,
    sparse_prime: bool,
    sparse_top_k: int,
    use_counterfactual_utility: bool,
    use_pcgrad: bool,
    rigl_sparsity: float,
    rigl_every: int,
    distill: bool,
    teacher_sha256: str | None,
    teacher_input_range: str,
    manifest_sha256: str | None,
    labels_sha256: str | None,
) -> dict[str, Any]:
    return {
        "model_family": "katkam",
        "architecture": family,
        "embedding_dim": int(embedding_dim),
        "epochs": int(epochs),
        "warmup_epochs": int(warmup_epochs),
        "batch_size": int(batch_size),
        "lr": float(lr),
        "weight_decay": float(weight_decay),
        "seed": int(seed),
        "val_protocol": str(val_protocol),
        "routing_mode": str(routing_mode),
        "sparse_prime": bool(sparse_prime),
        "sparse_top_k": int(sparse_top_k),
        "use_counterfactual_utility": bool(use_counterfactual_utility),
        "use_pcgrad": bool(use_pcgrad),
        "rigl_sparsity": float(rigl_sparsity),
        "rigl_every": int(rigl_every),
        "distill": bool(distill),
        "teacher_sha256": teacher_sha256.lower() if teacher_sha256 else None,
        "teacher_input_range": str(teacher_input_range) if distill else None,
        "manifest_sha256": manifest_sha256.lower() if manifest_sha256 else None,
        "labels_sha256": labels_sha256.lower() if labels_sha256 else None,
    }


def _tmp_path_for(target: Path) -> Path:
    return target.with_name(f".{target.name}.tmp.{os.getpid()}.{time.time_ns()}")


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_path_for(path)
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, obj: Any) -> None:
    atomic_write_bytes(path, (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def atomic_copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_path_for(dst)
    try:
        with src.open("rb") as s_fh, tmp.open("wb") as d_fh:
            shutil.copyfileobj(s_fh, d_fh, length=1024 * 1024)
            d_fh.flush()
            os.fsync(d_fh.fileno())
        os.replace(tmp, dst)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise


def append_jsonl_fsync(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def atomic_torch_save(payload: dict[str, Any], path: Path) -> None:
    import torch

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_path_for(path)
    try:
        with tmp.open("wb") as fh:
            torch.save(payload, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise


def atomic_savez(path: Path, **arrays: Any) -> None:
    import numpy as np

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_path_for(path)
    try:
        with tmp.open("wb") as fh:
            np.savez(fh, **arrays)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise


def validate_resume_checkpoint(
    state: dict[str, Any],
    *,
    expected_family: str,
    expected_epochs: int,
    expected_manifest_sha256: str | None,
    expected_config_sha256: str,
    expected_teacher_sha256: str | None,
) -> int:
    """
    Fail-closed resume validator.
    Returns validated integer epoch completed in `state`.
    """
    arch = str(state.get("architecture", ""))
    if arch != expected_family:
        raise ValueError(f"Resume architecture mismatch: expected '{expected_family}', got '{arch}'.")

    if "epoch" not in state:
        raise ValueError("Resume checkpoint missing required 'epoch' field.")
    epoch = int(state["epoch"])
    if epoch < 1 or epoch > expected_epochs:
        raise ValueError(f"Resume checkpoint epoch {epoch} out of valid range [1, {expected_epochs}].")

    ckpt_manifest = state.get("manifest_sha256")
    if expected_manifest_sha256 is not None:
        if not ckpt_manifest or str(ckpt_manifest).lower() != expected_manifest_sha256.lower():
            raise ValueError(
                f"Resume manifest SHA-256 mismatch: expected '{expected_manifest_sha256}', got '{ckpt_manifest}'."
            )
    elif ckpt_manifest is not None:
        raise ValueError("Resume checkpoint was trained with a protocol manifest, but --protocol-manifest was omitted.")

    ckpt_cfg = state.get("config_sha256")
    if not ckpt_cfg or str(ckpt_cfg).lower() != expected_config_sha256.lower():
        raise ValueError(
            f"Resume config SHA-256 mismatch: expected '{expected_config_sha256}', got '{ckpt_cfg}'. "
            "Refusing to mix incompatible experimental configurations."
        )

    ckpt_teacher = state.get("teacher_sha256")
    norm_expected_teacher = expected_teacher_sha256.lower() if expected_teacher_sha256 else None
    norm_ckpt_teacher = str(ckpt_teacher).lower() if ckpt_teacher else None
    if norm_ckpt_teacher != norm_expected_teacher:
        raise ValueError(
            f"Resume teacher SHA-256 mismatch: expected '{norm_expected_teacher}', got '{norm_ckpt_teacher}'."
        )
    return epoch


def _assert_safe_public_filename(name: str) -> None:
    lower = name.lower()
    if any(tok in lower for tok in FORBIDDEN_PUBLIC_SUBSTRINGS):
        raise ValueError(f"Refusing to export sensitive file into non-sensitive metrics bundle: '{name}'.")
    if any(lower.endswith(sfx) for sfx in FORBIDDEN_PUBLIC_SUFFIXES):
        raise ValueError(f"Refusing to export binary/biometric artifact into non-sensitive metrics bundle: '{name}'.")


def export_non_sensitive_metrics(run_dir: Path, export_metrics_dir: Path, run_name: str) -> list[str]:
    """Copy ONLY small non-sensitive JSON/JSONL metrics & summaries into `export_metrics_dir/<run_name>/`."""
    allowed_files = ("run_config.json", "run_complete.json", "metrics_summary.json", "training_history.jsonl")
    dst_dir = export_metrics_dir / run_name
    dst_dir.mkdir(parents=True, exist_ok=True)
    exported: list[str] = []
    for fname in allowed_files:
        _assert_safe_public_filename(fname)
        src = run_dir / fname
        if src.is_file():
            atomic_copy_file(src, dst_dir / fname)
            exported.append(fname)
    return exported


def write_run_complete_artifacts(
    *,
    run_dir: Path,
    run_name: str,
    family: str,
    completed_epochs: int,
    target_epochs: int,
    manifest_sha256: str | None,
    config_sha256: str,
    ckpt_best: Path,
    ckpt_last: Path,
    best_val_metric: float,
    last_epoch_metrics: dict[str, Any],
    export_dir: Path | None = None,
) -> dict[str, Any]:
    if not ckpt_best.is_file() or not ckpt_last.is_file():
        raise FileNotFoundError(f"Cannot mark run '{run_name}' complete without both best.pt and last.pt.")
    best_sha = sha256_file(ckpt_best)
    last_sha = sha256_file(ckpt_last)
    complete_rec = {
        "run_name": run_name,
        "architecture": family,
        "completed_epochs": int(completed_epochs),
        "target_epochs": int(target_epochs),
        "manifest_sha256": manifest_sha256.lower() if manifest_sha256 else None,
        "config_sha256": config_sha256.lower(),
        "best_ckpt_name": ckpt_best.name,
        "best_ckpt_sha256": best_sha,
        "last_ckpt_name": ckpt_last.name,
        "last_ckpt_sha256": last_sha,
        "best_val_metric": float(best_val_metric),
        "last_epoch_metrics": last_epoch_metrics,
        "completed_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "private_weights_only": True,
        "production_approved": False,
    }
    atomic_write_json(run_dir / "run_complete.json", complete_rec)
    atomic_write_json(
        run_dir / "metrics_summary.json",
        {
            "run_name": run_name,
            "architecture": family,
            "completed_epochs": int(completed_epochs),
            "target_epochs": int(target_epochs),
            "manifest_sha256": complete_rec["manifest_sha256"],
            "config_sha256": complete_rec["config_sha256"],
            "best_val_metric": float(best_val_metric),
            "last_epoch_metrics": last_epoch_metrics,
            "contains_biometric_data": False,
            "production_approved": False,
        },
    )
    if export_dir is not None:
        # Strict privacy separation: non-sensitive metrics vs private model weights.
        export_non_sensitive_metrics(run_dir, export_dir / "metrics", run_name)
        priv_dir = export_dir / "private_checkpoints" / run_name
        atomic_copy_file(ckpt_best, priv_dir / ckpt_best.name)
        atomic_copy_file(ckpt_last, priv_dir / ckpt_last.name)
        atomic_copy_file(run_dir / "run_complete.json", priv_dir / "run_complete.json")
        atomic_copy_file(run_dir / "run_config.json", priv_dir / "run_config.json")
        if (run_dir / "training_history.jsonl").is_file():
            atomic_copy_file(run_dir / "training_history.jsonl", priv_dir / "training_history.jsonl")
    return complete_rec


def verify_completed_run_dir(
    run_dir: Path,
    *,
    expected_run_name: str,
    expected_family: str,
    expected_manifest_sha256: str | None = None,
    expected_config_sha256: str | None = None,
) -> dict[str, Any]:
    marker_path = run_dir / "run_complete.json"
    if not marker_path.is_file():
        raise FileNotFoundError(f"Missing run_complete.json for '{expected_run_name}' in {run_dir}")
    rec = json.loads(marker_path.read_text(encoding="utf-8"))
    if rec.get("run_name") != expected_run_name or rec.get("architecture") != expected_family:
        raise ValueError(f"Run marker identity mismatch in {marker_path}.")
    if int(rec.get("completed_epochs", 0)) < int(rec.get("target_epochs", 1)):
        raise ValueError(f"Run '{expected_run_name}' incomplete: {rec.get('completed_epochs')}/{rec.get('target_epochs')}.")
    if expected_manifest_sha256 is not None:
        if str(rec.get("manifest_sha256", "")).lower() != expected_manifest_sha256.lower():
            raise ValueError(f"Run '{expected_run_name}' manifest SHA-256 mismatch.")
    if expected_config_sha256 is not None:
        if str(rec.get("config_sha256", "")).lower() != expected_config_sha256.lower():
            raise ValueError(f"Run '{expected_run_name}' config SHA-256 mismatch.")
    best_path = run_dir / str(rec.get("best_ckpt_name", f"katkam_{expected_family}_best.pt"))
    if not best_path.is_file():
        raise FileNotFoundError(f"Missing best checkpoint for '{expected_run_name}': {best_path}")
    if sha256_file(best_path).lower() != str(rec.get("best_ckpt_sha256", "")).lower():
        raise ValueError(f"SHA-256 mismatch for best checkpoint of '{expected_run_name}'.")
    return rec


def _read_checkpoint_epoch(ckpt_path: Path) -> int:
    try:
        import torch

        state = torch.load(ckpt_path, map_location="cpu", weights_only=True)
        return int(state.get("epoch", 0))
    except Exception:
        return -1


def hydrate_from_recovery_dirs(
    work_dir: Path,
    recovery_dirs: list[Path],
    *,
    expected_manifest_sha256: str | None = None,
    expected_teacher_sha256: str | None = None,
    runs: tuple[tuple[str, str], ...] = REQUIRED_KATKAM_RUNS,
) -> dict[str, Any]:
    """
    Recover verified `protocol_manifest.json`, private SFace teacher cache, completed runs,
    and partial checkpoints from attached read-only recovery directories without overwriting
    newer local progress or accepting corrupted/mismatched artifacts.
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {
        "manifest_recovered": False,
        "teacher_cache_recovered": False,
        "completed_runs": [],
        "partial_runs": [],
        "rejected": [],
    }
    local_manifest = work_dir / "protocol_manifest.json"
    local_cache = work_dir / "sface_train_cache_orig_hflip.npz"

    for root in recovery_dirs:
        if not root.is_dir():
            continue
        # 1. Recover protocol_manifest.json (strictly never private_collision_review.json)
        cand_manifest = root / "protocol_manifest.json"
        if not local_manifest.is_file() and cand_manifest.is_file():
            cand_sha = sha256_file(cand_manifest)
            if expected_manifest_sha256 and cand_sha.lower() != expected_manifest_sha256.lower():
                summary["rejected"].append({"path": str(cand_manifest), "reason": "manifest_sha256_mismatch"})
            else:
                atomic_copy_file(cand_manifest, local_manifest)
                summary["manifest_recovered"] = True

        # Active manifest SHA-256 locks all subsequent run recoveries.
        active_manifest_sha = expected_manifest_sha256
        if active_manifest_sha is None and local_manifest.is_file():
            active_manifest_sha = sha256_file(local_manifest)

        # 2. Recover private SFace teacher cache (.npz) if SHA matches
        cand_cache = root / "sface_train_cache_orig_hflip.npz"
        if not local_cache.is_file() and cand_cache.is_file():
            try:
                import numpy as np

                with np.load(cand_cache, allow_pickle=False) as data:
                    cached_sha = str(data["teacher_sha256"].item()).strip().lower()
                if expected_teacher_sha256 and cached_sha != expected_teacher_sha256.lower():
                    summary["rejected"].append({"path": str(cand_cache), "reason": "teacher_sha256_mismatch"})
                else:
                    atomic_copy_file(cand_cache, local_cache)
                    summary["teacher_cache_recovered"] = True
            except Exception as exc:
                summary["rejected"].append({"path": str(cand_cache), "reason": f"corrupt_cache: {exc}"})

        # 3. Recover completed or partial architecture runs (supporting both flat root/<run> and private_checkpoints/<run>)
        for run_name, family in runs:
            local_run = work_dir / run_name
            if (local_run / "run_complete.json").is_file():
                continue
            candidates = [root / run_name, root / "private_checkpoints" / run_name]
            cand_dir = next((c for c in candidates if c.is_dir()), None)
            if cand_dir is None:
                continue

            if (cand_dir / "run_complete.json").is_file():
                try:
                    verify_completed_run_dir(
                        cand_dir,
                        expected_run_name=run_name,
                        expected_family=family,
                        expected_manifest_sha256=active_manifest_sha,
                    )
                    local_run.mkdir(parents=True, exist_ok=True)
                    for fname in (
                        f"katkam_{family}_best.pt",
                        f"katkam_{family}_last.pt",
                        "training_history.jsonl",
                        "run_config.json",
                        "run_complete.json",
                        "metrics_summary.json",
                    ):
                        src = cand_dir / fname
                        if src.is_file():
                            atomic_copy_file(src, local_run / fname)
                    summary["completed_runs"].append(run_name)
                    continue
                except Exception as exc:
                    summary["rejected"].append({"path": str(cand_dir), "reason": str(exc)})
                    continue

            # Partial run recovery: copy only if candidate last.pt has a strictly newer epoch.
            cand_last = cand_dir / f"katkam_{family}_last.pt"
            if cand_last.is_file():
                cand_ep = _read_checkpoint_epoch(cand_last)
                local_last = local_run / f"katkam_{family}_last.pt"
                local_ep = _read_checkpoint_epoch(local_last) if local_last.is_file() else 0
                if cand_ep > local_ep:
                    local_run.mkdir(parents=True, exist_ok=True)
                    for fname in (
                        f"katkam_{family}_best.pt",
                        f"katkam_{family}_last.pt",
                        "training_history.jsonl",
                        "run_config.json",
                    ):
                        src = cand_dir / fname
                        if src.is_file():
                            atomic_copy_file(src, local_run / fname)
                    summary["partial_runs"].append({"run_name": run_name, "recovered_epoch": cand_ep})
    return summary


def freeze_model_selection(
    work_dir: Path,
    *,
    manifest_path: Path,
    required_runs: tuple[tuple[str, str], ...] = REQUIRED_KATKAM_RUNS,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """
    Freeze model selection strictly using `dev` metrics after ALL required runs complete.
    Never touches `sealed_eval`.
    """
    manifest_sha = sha256_file(manifest_path)
    records: list[dict[str, Any]] = []
    for run_name, family in required_runs:
        rec = verify_completed_run_dir(
            work_dir / run_name,
            expected_run_name=run_name,
            expected_family=family,
            expected_manifest_sha256=manifest_sha,
        )
        records.append({
            "run_name": run_name,
            "architecture": family,
            "completed_epochs": rec["completed_epochs"],
            "target_epochs": rec["target_epochs"],
            "config_sha256": rec["config_sha256"],
            "best_ckpt_sha256": rec["best_ckpt_sha256"],
            "dev_best_val_metric": rec["best_val_metric"],
        })
    ranked = sorted(records, key=lambda r: float(r["dev_best_val_metric"]), reverse=True)
    freeze_payload = {
        "frozen": True,
        "selection_split": "dev_only",
        "sealed_eval_accessed": False,
        "manifest_sha256": manifest_sha,
        "required_run_count": len(required_runs),
        "selected_run_by_dev": ranked[0]["run_name"],
        "runs": records,
    }
    freeze_payload["freeze_sha256"] = compute_config_sha256(freeze_payload)
    freeze_payload["frozen_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    out = output_path or (work_dir / "model_selection_freeze.json")
    atomic_write_json(out, freeze_payload)
    return freeze_payload


def verify_sealed_eval_gate(
    work_dir: Path,
    *,
    manifest_path: Path,
    freeze_path: Path,
    required_runs: tuple[tuple[str, str], ...] = REQUIRED_KATKAM_RUNS,
) -> dict[str, Any]:
    """Fail-closed gate blocking `sealed_eval` until all required runs are complete and frozen."""
    if not freeze_path.is_file():
        raise RuntimeError(
            f"SEALED_EVAL BLOCKED: Missing model selection freeze manifest: {freeze_path}. "
            "Complete all required training runs and freeze selection on `dev` first."
        )
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    if freeze.get("frozen") is not True or freeze.get("sealed_eval_accessed") is not False:
        raise RuntimeError("SEALED_EVAL BLOCKED: model_selection_freeze.json is not validly frozen.")

    recorded_sha = str(freeze.get("freeze_sha256", "")).lower()
    core = {k: v for k, v in freeze.items() if k not in ("freeze_sha256", "frozen_at_utc")}
    if compute_config_sha256(core).lower() != recorded_sha:
        raise RuntimeError("SEALED_EVAL BLOCKED: model_selection_freeze.json SHA-256 verification failed (tampered).")

    manifest_sha = sha256_file(manifest_path)
    if str(freeze.get("manifest_sha256", "")).lower() != manifest_sha.lower():
        raise RuntimeError("SEALED_EVAL BLOCKED: Freeze manifest_sha256 does not match protocol_manifest.json.")

    for run_name, family in required_runs:
        verify_completed_run_dir(
            work_dir / run_name,
            expected_run_name=run_name,
            expected_family=family,
            expected_manifest_sha256=manifest_sha,
        )
    return freeze


def _allowed_hf_backup_files(family: str) -> tuple[str, ...]:
    return (
        f"katkam_{family}_best.pt",
        f"katkam_{family}_last.pt",
        "run_config.json",
        "run_complete.json",
        "metrics_summary.json",
        "training_history.jsonl",
    )


def verify_private_hf_repo(repo_id: str, token: str, *, api: Any = None) -> Any:
    """Ensure the target Hugging Face repository is PRIVATE before any upload or download."""
    if not token or not token.strip():
        raise ValueError("HF_TOKEN / HUGGINGFACE_TOKEN is required for Hugging Face backup.")
    if not repo_id or "/" not in repo_id:
        raise ValueError(f"Invalid Hugging Face repo_id: '{repo_id}'. Expected 'owner/repo'.")
    if api is None:
        from huggingface_hub import HfApi

        api = HfApi(token=token.strip())
    api.create_repo(repo_id=repo_id, repo_type="model", private=True, exist_ok=True)
    info = api.repo_info(repo_id=repo_id, repo_type="model")
    if not bool(getattr(info, "private", False)):
        raise RuntimeError(
            f"HF BACKUP BLOCKED: Repository '{repo_id}' is PUBLIC. "
            "Set it to Private on Hugging Face before uploading model checkpoints."
        )
    return api


def upload_run_to_private_hf(
    run_dir: Path,
    *,
    run_name: str,
    family: str,
    repo_id: str,
    token: str,
    prefix: str = "katkam_runs",
    api: Any = None,
) -> list[str]:
    """Upload ONLY allowlisted `.pt` weights & non-sensitive JSON/JSONL metrics to a PRIVATE HF repo."""
    api = verify_private_hf_repo(repo_id, token, api=api)
    uploaded: list[str] = []
    for fname in _allowed_hf_backup_files(family):
        fpath = run_dir / fname
        if not fpath.is_file():
            continue
        if fname.endswith((".npz", ".npy", ".jpg", ".jpeg", ".png", ".bmp", ".webp")) or "private_collision_review" in fname:
            raise ValueError(f"Refusing to upload restricted file '{fname}' to Hugging Face.")
        path_in_repo = f"{prefix.strip('/')}/{run_name}/{fname}"
        api.upload_file(
            path_or_fileobj=str(fpath),
            path_in_repo=path_in_repo,
            repo_id=repo_id,
            repo_type="model",
            commit_message=f"backup(katkam): {run_name}/{fname}",
        )
        uploaded.append(path_in_repo)
    return uploaded


def hydrate_from_private_hf(
    work_dir: Path,
    *,
    repo_id: str,
    token: str,
    prefix: str = "katkam_runs",
    expected_manifest_sha256: str | None = None,
    runs: tuple[tuple[str, str], ...] = REQUIRED_KATKAM_RUNS,
    api: Any = None,
) -> dict[str, Any]:
    """Restore verified completed runs from a PRIVATE Hugging Face repo into `work_dir`."""
    api = verify_private_hf_repo(repo_id, token, api=api)
    repo_files = set(api.list_repo_files(repo_id=repo_id, repo_type="model"))
    work_dir.mkdir(parents=True, exist_ok=True)
    restored: list[str] = []
    rejected: list[dict[str, str]] = []
    staging = work_dir / ".hf_restore_staging"
    try:
        for run_name, family in runs:
            local_run = work_dir / run_name
            if (local_run / "run_complete.json").is_file():
                continue
            marker_remote = f"{prefix.strip('/')}/{run_name}/run_complete.json"
            if marker_remote not in repo_files:
                continue
            stage_run = staging / run_name
            stage_run.mkdir(parents=True, exist_ok=True)
            for fname in _allowed_hf_backup_files(family):
                remote_path = f"{prefix.strip('/')}/{run_name}/{fname}"
                if remote_path not in repo_files:
                    continue
                downloaded = Path(
                    api.hf_hub_download(
                        repo_id=repo_id,
                        filename=remote_path,
                        repo_type="model",
                        local_dir=str(staging / "_dl"),
                    )
                )
                atomic_copy_file(downloaded, stage_run / fname)
            try:
                verify_completed_run_dir(
                    stage_run,
                    expected_run_name=run_name,
                    expected_family=family,
                    expected_manifest_sha256=expected_manifest_sha256,
                )
                local_run.mkdir(parents=True, exist_ok=True)
                for src in stage_run.iterdir():
                    if src.is_file():
                        atomic_copy_file(src, local_run / src.name)
                restored.append(run_name)
            except Exception as exc:
                rejected.append({"run_name": run_name, "reason": str(exc)})
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    return {"restored_runs": restored, "rejected": rejected}

