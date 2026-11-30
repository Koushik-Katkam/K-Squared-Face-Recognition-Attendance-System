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


def test_k2_ufin_stage_a_detector_shapes():
    """Verifies K²-UFIN-A multi-scale classification, box, and 5-landmark output heads (ML-R17..R20)."""
    from k2_ufin_stage_a import K2UFINStageA

    x = torch.randn(1, 3, 640, 640)
    for variant in ("nano", "small", "base"):
        model = K2UFINStageA(variant=variant)
        model.eval()
        with torch.no_grad():
            cls_logits, bbox_deltas, kps_deltas = model(x)
        # Strides 8 (80x80=6400), 16 (40x40=1600), 32 (20x20=400) -> 8400 * 2 anchors = 16800
        assert cls_logits.shape == (1, 16800, 1)
        assert bbox_deltas.shape == (1, 16800, 4)
        assert kps_deltas.shape == (1, 16800, 10)


def test_dataset_manifest_sha256_and_near_duplicate_detection(tmp_path: Path):
    """Verifies authoritative dataset SHA-256 manifest and perceptual duplicate detection (ML-R05, ML-R06)."""
    from dataset_manifest import build_dataset_manifest

    id_a = tmp_path / "student_a"
    id_b = tmp_path / "student_b"
    id_a.mkdir()
    id_b.mkdir()

    grad_a = Image.new("RGB", (64, 64))
    for x in range(64):
        for y in range(64):
            grad_a.putpixel((x, y), (x * 3, y * 3, 128))
    grad_a.save(id_a / "photo_1.png")
    grad_a.save(id_b / "photo_dup.png")

    manifest_path = tmp_path / "manifest.json"
    manifest = build_dataset_manifest(tmp_path, output_manifest_path=manifest_path)

    assert manifest_path.is_file()
    assert manifest["identity_count"] == 2
    assert manifest["image_count"] == 2
    assert manifest["exact_duplicate_count"] == 1
    assert manifest["near_duplicate_count"] >= 1


def test_stage_b_pytorch_to_onnx_numerical_equivalence(tmp_path: Path):
    """Verifies PyTorch K2UFINStageB matches exported ONNX Runtime output within tolerance (ML-R26)."""
    onnxruntime = pytest.importorskip("onnxruntime")
    pytest.importorskip("onnx")
    from k2_ufin_stage_b import K2UFINStageB

    model = K2UFINStageB(embedding_dim=128).eval()
    sample = torch.randn(1, 3, 112, 112)
    with torch.no_grad():
        pt_emb, pt_qual, pt_pad = model(sample)

    onnx_path = tmp_path / "k2_ufin_stage_b_equiv.onnx"
    torch.onnx.export(
        model,
        sample,
        str(onnx_path),
        input_names=["input"],
        output_names=["embedding", "quality", "pad_logits"],
        opset_version=17,
        dynamo=False,
    )

    sess = onnxruntime.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    ort_emb, ort_qual, ort_pad = sess.run(None, {"input": sample.numpy()})

    import numpy as np
    assert np.max(np.abs(pt_emb.numpy() - ort_emb)) < 1e-4
    assert np.max(np.abs(pt_qual.numpy() - ort_qual)) < 1e-4
    assert np.max(np.abs(pt_pad.numpy() - ort_pad)) < 1e-4
