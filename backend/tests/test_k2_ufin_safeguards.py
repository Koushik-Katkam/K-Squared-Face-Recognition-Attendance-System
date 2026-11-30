"""
K² FRS — Verification Suite for K²-UFIN Training Safeguards (NEW-41..NEW-44).
Verifies fail-closed dataset guards, disjoint train/val splits, fail-closed teacher
distillation, masked auxiliary heads, and isolated synthetic smoke checkpoints.
"""

from pathlib import Path
import sys
from PIL import Image
import pytest

torch = pytest.importorskip("torch")
torchvision = pytest.importorskip("torchvision")

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "research" / "k2_ufin"))

import train_stage_b_scratch as ufin_train


def test_real_dataset_fails_closed_when_missing(tmp_path: Path):
    with pytest.raises(ValueError, match="Path traversal sequence"):
        ufin_train.RealFacialDataset(root_dir="../../etc/passwd", is_train=True)

    with pytest.raises(FileNotFoundError, match="does not exist"):
        ufin_train.RealFacialDataset(root_dir=str(tmp_path / "nonexistent"), is_train=True)

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="zero identity subdirectories"):
        ufin_train.RealFacialDataset(root_dir=str(empty_dir), is_train=True)


def test_real_dataset_disjoint_split_and_no_grey_substitution(tmp_path: Path):
    # Identity 1: 3 valid images (2 train, 1 disjoint val)
    id1 = tmp_path / "stu_01"
    id1.mkdir()
    for i in range(3):
        Image.new("RGB", (64, 64), color=(i * 40, 10, 10)).save(id1 / f"img_{i}.jpg")

    # Identity 2: 1 image only -> must be in train ONLY, never duplicated into val
    id2 = tmp_path / "stu_02"
    id2.mkdir()
    Image.new("RGB", (64, 64), color=(0, 200, 0)).save(id2 / "only.jpg")

    # Corrupt file in id2 -> skipped, not substituted with grey box
    (id2 / "corrupt.jpg").write_bytes(b"not-an-image")

    train_ds = ufin_train.RealFacialDataset(root_dir=str(tmp_path), is_train=True)
    val_ds = ufin_train.RealFacialDataset(root_dir=str(tmp_path), is_train=False)

    train_paths = {s[0] for s in train_ds.samples}
    val_paths = {s[0] for s in val_ds.samples}

    assert len(train_paths.intersection(val_paths)) == 0, "Validation leaked training images!"
    assert str(id2 / "only.jpg") in train_paths
    assert str(id2 / "only.jpg") not in val_paths
    assert all("corrupt.jpg" not in p for p in train_paths | val_paths)
    # Without labels_manifest.csv, has_pad and has_qual flags must be False (no fabricated 0.85/0)
    assert all(sample[3] is False and sample[5] is False for sample in train_ds.samples)


def test_distill_fails_closed_without_teacher_and_smoke_ckpt_isolated(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="Teacher ONNX model missing"):
        ufin_train.train_stage_b(
            epochs=1,
            enable_distill=True,
            teacher_model_path=str(tmp_path / "missing_teacher.onnx"),
            synthetic_smoke_test=True,
            output_dir=tmp_path,
        )

    with pytest.raises(ValueError, match="--data-dir is mandatory"):
        ufin_train.train_stage_b(epochs=1, data_dir=None, synthetic_smoke_test=False, output_dir=tmp_path)

    ckpt_path = ufin_train.train_stage_b(
        epochs=1,
        batch_size=8,
        enable_distill=False,
        synthetic_smoke_test=True,
        output_dir=tmp_path,
    )
    assert ckpt_path.name == "k2_ufin_stage_b_SMOKE_TEST_SYNTHETIC.pt"
    assert not (tmp_path / "k2_ufin_stage_b_final.pt").exists()
