"""Unit tests for KATKAM fault-tolerant recovery, verified resume, privacy exports & freeze gate."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "research"))

from katkam import recovery


def _make_manifest(path: Path) -> str:
    recovery.atomic_write_json(path, {"protocol_id": "test_proto", "samples": []})
    return recovery.sha256_file(path)


def test_atomic_write_and_json_roundtrip_leaves_no_tmp_files(tmp_path: Path):
    target = tmp_path / "metrics.json"
    recovery.atomic_write_json(target, {"epoch": 3, "val_sep": 0.31})
    assert json.loads(target.read_text(encoding="utf-8"))["epoch"] == 3
    assert [p.name for p in tmp_path.iterdir()] == ["metrics.json"]


def test_validate_resume_checkpoint_fails_closed_on_any_mismatch():
    base = {
        "architecture": "prime",
        "epoch": 4,
        "manifest_sha256": "aaa",
        "config_sha256": "bbb",
        "teacher_sha256": "ccc",
    }
    assert (
        recovery.validate_resume_checkpoint(
            base,
            expected_family="prime",
            expected_epochs=30,
            expected_manifest_sha256="aaa",
            expected_config_sha256="bbb",
            expected_teacher_sha256="ccc",
        )
        == 4
    )

    for bad_state, match in (
        ({**base, "architecture": "mmoe"}, "architecture mismatch"),
        ({**base, "epoch": 0}, "out of valid range"),
        ({**base, "epoch": 31}, "out of valid range"),
        ({**base, "manifest_sha256": "zzz"}, "manifest SHA-256 mismatch"),
        ({**base, "config_sha256": "zzz"}, "config SHA-256 mismatch"),
        ({**base, "teacher_sha256": "zzz"}, "teacher SHA-256 mismatch"),
    ):
        with pytest.raises(ValueError, match=match):
            recovery.validate_resume_checkpoint(
                bad_state,
                expected_family="prime",
                expected_epochs=30,
                expected_manifest_sha256="aaa",
                expected_config_sha256="bbb",
                expected_teacher_sha256="ccc",
            )


def test_export_non_sensitive_metrics_excludes_biometric_and_binary_artifacts(tmp_path: Path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    recovery.atomic_write_json(run_dir / "run_config.json", {"seed": 42})
    recovery.atomic_write_json(run_dir / "metrics_summary.json", {"best_val_metric": 0.4})
    (run_dir / "private_collision_review.json").write_text("{}", encoding="utf-8")
    (run_dir / "sface_train_cache_orig_hflip.npz").write_bytes(b"fake")
    (run_dir / "face.jpg").write_bytes(b"fake")
    (run_dir / "katkam_prime_best.pt").write_bytes(b"fake")

    out_dir = tmp_path / "public_metrics"
    exported = recovery.export_non_sensitive_metrics(run_dir, out_dir, "prime_dense_distilled")
    assert set(exported) == {"run_config.json", "metrics_summary.json"}
    copied = {p.name for p in (out_dir / "prime_dense_distilled").iterdir()}
    assert copied == {"run_config.json", "metrics_summary.json"}

    with pytest.raises(ValueError, match="sensitive file"):
        recovery._assert_safe_public_filename("private_collision_review.json")
    with pytest.raises(ValueError, match="biometric artifact"):
        recovery._assert_safe_public_filename("sface_train_cache_orig_hflip.npz")


def test_hydrate_completed_and_partial_runs_and_reject_corrupt_artifacts(tmp_path: Path):
    torch = pytest.importorskip("torch")
    work_dir = tmp_path / "work"
    rec_dir = tmp_path / "recovery"
    rec_dir.mkdir()
    m_sha = _make_manifest(rec_dir / "protocol_manifest.json")

    # Save valid teacher cache
    recovery.atomic_savez(
        rec_dir / "sface_train_cache_orig_hflip.npz",
        keys=np.array(["a.jpg"]),
        emb_orig=np.zeros((1, 4), dtype=np.float32),
        emb_flip=np.zeros((1, 4), dtype=np.float32),
        teacher_sha256=np.array("tsha"),
    )

    # Completed run
    c_dir = rec_dir / "recognition_teacher_free"
    c_dir.mkdir()
    best_pt = c_dir / "katkam_recognition_best.pt"
    last_pt = c_dir / "katkam_recognition_last.pt"
    recovery.atomic_torch_save({"epoch": 30, "architecture": "recognition", "manifest_sha256": m_sha}, best_pt)
    recovery.atomic_torch_save({"epoch": 30, "architecture": "recognition", "manifest_sha256": m_sha}, last_pt)
    recovery.atomic_write_json(c_dir / "run_config.json", {"seed": 42})
    recovery.write_run_complete_artifacts(
        run_dir=c_dir,
        run_name="recognition_teacher_free",
        family="recognition",
        completed_epochs=30,
        target_epochs=30,
        manifest_sha256=m_sha,
        config_sha256="cfg1",
        ckpt_best=best_pt,
        ckpt_last=last_pt,
        best_val_metric=0.31,
        last_epoch_metrics={"epoch": 30},
    )

    # Partial run (epoch 7 in recovery vs epoch 3 locally -> should upgrade)
    p_dir = rec_dir / "prime_dense_distilled"
    p_dir.mkdir()
    recovery.atomic_torch_save({"epoch": 7, "architecture": "prime", "manifest_sha256": m_sha}, p_dir / "katkam_prime_last.pt")
    local_p = work_dir / "prime_dense_distilled"
    local_p.mkdir(parents=True)
    recovery.atomic_torch_save({"epoch": 3, "architecture": "prime", "manifest_sha256": m_sha}, local_p / "katkam_prime_last.pt")

    # Corrupted completed run (bad SHA)
    bad_dir = rec_dir / "mmoe_distilled"
    bad_dir.mkdir()
    b_pt = bad_dir / "katkam_mmoe_best.pt"
    l_pt = bad_dir / "katkam_mmoe_last.pt"
    recovery.atomic_torch_save({"epoch": 30}, b_pt)
    recovery.atomic_torch_save({"epoch": 30}, l_pt)
    recovery.write_run_complete_artifacts(
        run_dir=bad_dir,
        run_name="mmoe_distilled",
        family="mmoe",
        completed_epochs=30,
        target_epochs=30,
        manifest_sha256=m_sha,
        config_sha256="cfg2",
        ckpt_best=b_pt,
        ckpt_last=l_pt,
        best_val_metric=0.2,
        last_epoch_metrics={"epoch": 30},
    )
    b_pt.write_bytes(b"corrupted")

    summary = recovery.hydrate_from_recovery_dirs(
        work_dir,
        [rec_dir],
        expected_manifest_sha256=m_sha,
        expected_teacher_sha256="tsha",
    )
    assert summary["manifest_recovered"] is True
    assert summary["teacher_cache_recovered"] is True
    assert summary["completed_runs"] == ["recognition_teacher_free"]
    assert summary["partial_runs"] == [{"run_name": "prime_dense_distilled", "recovered_epoch": 7}]
    assert len(summary["rejected"]) == 1
    assert torch.load(local_p / "katkam_prime_last.pt", weights_only=True)["epoch"] == 7


def test_sealed_eval_gate_blocks_until_all_runs_complete_and_frozen(tmp_path: Path):
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    manifest_path = work_dir / "protocol_manifest.json"
    m_sha = _make_manifest(manifest_path)
    freeze_path = work_dir / "model_selection_freeze.json"

    subset_runs = (("recognition_teacher_free", "recognition"), ("hard_shared_distilled", "hard_shared"))

    # Blocked before freeze file exists
    with pytest.raises(RuntimeError, match="SEALED_EVAL BLOCKED"):
        recovery.verify_sealed_eval_gate(work_dir, manifest_path=manifest_path, freeze_path=freeze_path, required_runs=subset_runs)

    # Complete only first run -> freeze fails closed
    r1 = work_dir / "recognition_teacher_free"
    r1.mkdir()
    (r1 / "run_config.json").write_text("{}", encoding="utf-8")
    b1, l1 = r1 / "katkam_recognition_best.pt", r1 / "katkam_recognition_last.pt"
    b1.write_bytes(b"w1")
    l1.write_bytes(b"w1")
    recovery.write_run_complete_artifacts(
        run_dir=r1,
        run_name="recognition_teacher_free",
        family="recognition",
        completed_epochs=30,
        target_epochs=30,
        manifest_sha256=m_sha,
        config_sha256="c1",
        ckpt_best=b1,
        ckpt_last=l1,
        best_val_metric=0.30,
        last_epoch_metrics={"epoch": 30},
    )
    with pytest.raises(FileNotFoundError):
        recovery.freeze_model_selection(work_dir, manifest_path=manifest_path, required_runs=subset_runs)

    # Complete second run -> freeze succeeds on dev_only and gate passes
    r2 = work_dir / "hard_shared_distilled"
    r2.mkdir()
    (r2 / "run_config.json").write_text("{}", encoding="utf-8")
    b2, l2 = r2 / "katkam_hard_shared_best.pt", r2 / "katkam_hard_shared_last.pt"
    b2.write_bytes(b"w2")
    l2.write_bytes(b"w2")
    recovery.write_run_complete_artifacts(
        run_dir=r2,
        run_name="hard_shared_distilled",
        family="hard_shared",
        completed_epochs=30,
        target_epochs=30,
        manifest_sha256=m_sha,
        config_sha256="c2",
        ckpt_best=b2,
        ckpt_last=l2,
        best_val_metric=0.36,
        last_epoch_metrics={"epoch": 30},
    )
    frozen = recovery.freeze_model_selection(work_dir, manifest_path=manifest_path, required_runs=subset_runs)
    assert frozen["selected_run_by_dev"] == "hard_shared_distilled"
    assert frozen["sealed_eval_accessed"] is False

    verified = recovery.verify_sealed_eval_gate(work_dir, manifest_path=manifest_path, freeze_path=freeze_path, required_runs=subset_runs)
    assert verified["frozen"] is True

    # Tampering with freeze manifest fails closed
    tampered = json.loads(freeze_path.read_text(encoding="utf-8"))
    tampered["selected_run_by_dev"] = "recognition_teacher_free"
    recovery.atomic_write_json(freeze_path, tampered)
    with pytest.raises(RuntimeError, match="tampered"):
        recovery.verify_sealed_eval_gate(work_dir, manifest_path=manifest_path, freeze_path=freeze_path, required_runs=subset_runs)


def test_private_hf_backup_blocks_public_repo_and_allows_verified_restore(tmp_path: Path):
    from types import SimpleNamespace

    class _FakeHfApi:
        def __init__(self, *, is_private: bool):
            self.is_private = is_private
            self.store: dict[str, Path] = {}
            self.backing = tmp_path / "hf_remote"
            self.backing.mkdir(exist_ok=True)

        def create_repo(self, **kwargs):
            return None

        def repo_info(self, **kwargs):
            return SimpleNamespace(private=self.is_private)

        def upload_file(self, *, path_or_fileobj, path_in_repo, **kwargs):
            dst = self.backing / path_in_repo.replace("/", "__")
            dst.write_bytes(Path(path_or_fileobj).read_bytes())
            self.store[path_in_repo] = dst

        def list_repo_files(self, **kwargs):
            return list(self.store.keys())

        def hf_hub_download(self, *, filename, **kwargs):
            return str(self.store[filename])

    run_dir = tmp_path / "src_run"
    run_dir.mkdir()
    b_pt = run_dir / "katkam_recognition_best.pt"
    l_pt = run_dir / "katkam_recognition_last.pt"
    b_pt.write_bytes(b"weights_best")
    l_pt.write_bytes(b"weights_last")
    m_path = tmp_path / "protocol_manifest.json"
    m_sha = _make_manifest(m_path)
    recovery.atomic_write_json(run_dir / "run_config.json", {"seed": 42})
    recovery.write_run_complete_artifacts(
        run_dir=run_dir,
        run_name="recognition_teacher_free",
        family="recognition",
        completed_epochs=30,
        target_epochs=30,
        manifest_sha256=m_sha,
        config_sha256="cfg_hf",
        ckpt_best=b_pt,
        ckpt_last=l_pt,
        best_val_metric=0.35,
        last_epoch_metrics={"epoch": 30},
    )
    (run_dir / "sface_train_cache_orig_hflip.npz").write_bytes(b"biometric_cache")
    (run_dir / "private_collision_review.json").write_text("{}", encoding="utf-8")

    # Public repo MUST fail closed!
    with pytest.raises(RuntimeError, match="PUBLIC"):
        recovery.upload_run_to_private_hf(
            run_dir,
            run_name="recognition_teacher_free",
            family="recognition",
            repo_id="owner/repo",
            token="hf_test",
            api=_FakeHfApi(is_private=False),
        )

    # Private repo uploads allowlisted files only and restores validly
    priv_api = _FakeHfApi(is_private=True)
    uploaded = recovery.upload_run_to_private_hf(
        run_dir,
        run_name="recognition_teacher_free",
        family="recognition",
        repo_id="owner/repo",
        token="hf_test",
        api=priv_api,
    )
    assert all(not p.endswith(".npz") and "private_collision_review" not in p for p in uploaded)
    assert "katkam_runs/recognition_teacher_free/katkam_recognition_best.pt" in uploaded

    dst_work = tmp_path / "restored_work"
    res = recovery.hydrate_from_private_hf(
        dst_work,
        repo_id="owner/repo",
        token="hf_test",
        expected_manifest_sha256=m_sha,
        runs=(("recognition_teacher_free", "recognition"),),
        api=priv_api,
    )
    assert res["restored_runs"] == ["recognition_teacher_free"]
    assert res["rejected"] == []
    assert (dst_work / "recognition_teacher_free" / "katkam_recognition_best.pt").read_bytes() == b"weights_best"

