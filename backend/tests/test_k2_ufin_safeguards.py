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

    onnxruntime.disable_telemetry_events()
    sess = onnxruntime.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    ort_emb, ort_qual, ort_pad = sess.run(None, {"input": sample.numpy()})

    import numpy as np
    assert np.max(np.abs(pt_emb.numpy() - ort_emb)) < 1e-4
    assert np.max(np.abs(pt_qual.numpy() - ort_qual)) < 1e-4
    assert np.max(np.abs(pt_pad.numpy() - ort_pad)) < 1e-4


def test_stage_a_targets_decode_and_negative_frame():
    from train_stage_a import assign, decode, loss_for_image, make_anchors
    anchors = make_anchors(64, "cpu")
    faces = torch.tensor([[.2,.2,.8,.8,.3,.4,.7,.4,.5,.5,.4,.7,.6,.7]])
    labels, boxes, points = assign(anchors, faces)
    positive = labels == 1
    logits = torch.full((len(anchors), 1), -100.0)
    logits[positive] = 100
    box_output, kps_output = torch.zeros(len(anchors),4), torch.zeros(len(anchors),10)
    box_output[positive], kps_output[positive] = boxes, points
    result, landmarks = decode((logits, box_output, kps_output), anchors, .5)
    torch.testing.assert_close(result, faces[:, :4])
    torch.testing.assert_close(landmarks.flatten(1), faces[:, 4:])
    assert torch.isfinite(loss_for_image((logits, box_output, kps_output), anchors, faces[:0]))


def test_frozen_identification_policy_rejects_overlap_and_counts_unknowns():
    from calibrate_identification import calibrate, evaluate
    def rows(prefix):
        return [dict(probe_id=prefix+"1", capture_group=prefix, truth="A", candidate="A", score=.8, second_score=.2),
                dict(probe_id=prefix+"2", capture_group=prefix, truth=None, candidate="A", score=.79, second_score=.21)]
    data = dict(model_sha256="a"*64, gallery_protocol="two members", label_version="v1", probes=rows("cal"))
    policy = calibrate(data, "digest-1", 0, [0., .1])
    with pytest.raises(ValueError, match="overlap"):
        evaluate(policy, dict(data, split="holdout"), "digest-2")
    report = evaluate(policy, dict(data, probes=rows("hold"), split="holdout"), "digest-3")
    assert report["counts"]["correct"] == 1
    assert report["counts"]["unknown_false_identification_rate"] == 0.0


def test_stage_a_multiscale_resume_replays_uninterrupted_weights(tmp_path):
    import argparse
    from train_stage_a import run
    args = argparse.Namespace(epochs=2, batch_size=2, sizes=[64,96], seed=12, score_threshold=.5,
                              synthetic_smoke=True, variant="nano", device="cpu", output=tmp_path/"full", resume=False)
    run(args)
    args.output = tmp_path/"resumed"
    args.epochs = 1
    run(args)
    args.resume, args.epochs = True, 2
    run(args)
    filename = "synthetic-stage-a.pt"
    full = torch.load(tmp_path/"full"/filename, weights_only=True)
    resumed = torch.load(args.output/filename, weights_only=True)
    for name, weights in full["model"].items():
        torch.testing.assert_close(weights, resumed["model"][name], atol=0, rtol=0)
    assert full["validation"] == resumed["validation"]
    assert not resumed["production_approved"]


def test_stage_a_manifest_detects_tamper_and_capture_group_leakage(tmp_path):
    import hashlib
    import json
    import numpy as np
    from train_stage_a import read_manifest
    rng = np.random.default_rng(42)
    records = []
    for split in ("train", "validation"):
        path = tmp_path / (split + ".png")
        Image.fromarray(rng.integers(0, 256, size=(64, 64, 3), dtype=np.uint8)).save(path)
        records.append(dict(image=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                            split=split, capture_group=split,
                            faces=[[.2,.2,.8,.8,.3,.4,.7,.4,.5,.5,.4,.7,.6,.7]]))
    path = tmp_path/"annotations.json"
    def write_manifest():
        path.write_text(json.dumps({"authorization_reference":"TEST_FIXTURE","samples":records}))
    write_manifest()
    splits, _ = read_manifest(path)
    assert len(splits["validation"]) == 1
    records[1]["capture_group"] = "train"
    write_manifest()
    with pytest.raises(ValueError, match="Capture group"):
        read_manifest(path)
    records[1]["capture_group"] = "validation"
    records[1]["sha256"] = "0"*64
    write_manifest()
    with pytest.raises(ValueError, match="hash mismatch"):
        read_manifest(path)


def test_stage_b_resumes_optimizer_and_rng_after_interruption(tmp_path, monkeypatch):
    import os
    from functools import partial
    monkeypatch.setattr(ufin_train, "SyntheticSmokeDataset",
                        partial(ufin_train.SyntheticSmokeDataset, num_identities=3, samples_per_id=2))
    config = dict(epochs=2, batch_size=5, synthetic_smoke_test=True, embedding_dim=256, seed=99)
    full = ufin_train.train_stage_b(output_dir=tmp_path/"full", **config)
    replace = os.replace
    def interrupt_after_checkpoint(source, target):
        replace(source, target)
        raise KeyboardInterrupt
    with monkeypatch.context() as patch:
        patch.setattr(ufin_train.os, "replace", interrupt_after_checkpoint)
        with pytest.raises(KeyboardInterrupt):
            ufin_train.train_stage_b(output_dir=tmp_path/"resumed", **config)
    resumed = ufin_train.train_stage_b(output_dir=tmp_path/"resumed", resume=True, **config)
    expected = torch.load(full, weights_only=True)
    actual = torch.load(resumed, weights_only=True)
    assert actual["epoch"] == 2 and actual["embedding_dim"] == 256
    for name in ("model_state_dict","arcface_state_dict"):
        for key, tensor in expected[name].items():
            torch.testing.assert_close(actual[name][key], tensor, rtol=0, atol=0)


def test_dhash_index_matches_exhaustive_scan():
    import random
    from dataset_manifest import NearDuplicateIndex
    rng = random.Random(123)
    originals = [rng.getrandbits(64) for _ in range(40)]
    values = originals + [v ^ 0x2000000000000001 for v in originals] + [originals[0]]
    for radius in (0, 1, 2, 4, 8, 64):
        index = NearDuplicateIndex(radius)
        for i, value in enumerate(values):
            expected = [(j, (prev ^ value).bit_count()) for j, prev in enumerate(values[:i])
                        if (prev ^ value).bit_count() <= radius]
            assert list(index.matches(value)) == expected
            index.add(value)


@pytest.mark.parametrize("quality,spoof", [("nan", "0"), ("1.01", ""), (".8", "3")])
def test_invalid_auxiliary_labels_fail_closed(tmp_path, quality, spoof):
    (tmp_path / "labels_manifest.csv").write_text(f"rel_path,quality_score,is_spoof\nidentity/crop.png,{quality},{spoof}\n")
    with pytest.raises(ValueError):
        ufin_train._load_annotations_manifest(tmp_path)


def test_export_stage_b_roundtrip_parity_and_sha256(tmp_path):
    pytest.importorskip("onnxruntime")
    pytest.importorskip("onnx")
    from export_stage_b import export_stage_b

    ckpt = ufin_train.train_stage_b(
        epochs=1,
        batch_size=8,
        synthetic_smoke_test=True,
        embedding_dim=128,
        output_dir=tmp_path / "ckpts",
    )
    report = export_stage_b(ckpt, tmp_path / "exports")
    exported = tmp_path / "exports" / report["artifact"]
    assert exported.is_file()
    assert not (tmp_path / "exports" / f"{report['artifact']}.data").exists()
    assert len(report["sha256"]) == 64
    assert report["parity_inputs"] == 3
    assert max(report["max_abs_error_by_head"]) < 1e-4
    assert report["production_approved"] is False


def test_prepare_kaggle_dataset_aligns_deduplicates_and_trains_real_stage_b(tmp_path):
    import numpy as np
    from prepare_kaggle_dataset import prepare_dataset

    src = tmp_path / "raw_src"
    rng = np.random.default_rng(7)
    for idx, ident in enumerate(("student_1", "student_2", "single_photo_student")):
        d = src / ident
        d.mkdir(parents=True)
        count = 1 if ident == "single_photo_student" else 3
        for j in range(count):
            # Create distinct textured faces so dHash differs per photo
            arr = rng.integers(0, 256, size=(120, 100, 3), dtype=np.uint8)
            Image.fromarray(arr).save(d / f"img_{j}.jpg")
        if idx == 0:
            # Exact duplicate inside student_1 should be filtered out
            (d / "dup.jpg").write_bytes((d / "img_0.jpg").read_bytes())

    prepared = tmp_path / "prepared"
    stats = prepare_dataset([src], prepared, target_size=112, min_images=2, dedup_radius=4, image_format="jpg")
    assert stats["identities_written"] == 2
    assert stats["identities_skipped_min_images"] == 1
    assert stats["images_skipped_duplicate"] >= 1
    assert stats["manifest_exact_duplicates"] == 0
    assert stats["manifest_near_duplicates"] == 0

    ckpt = ufin_train.train_stage_b(
        epochs=2,
        batch_size=4,
        warmup_epochs=1,
        data_dir=str(prepared),
        output_dir=tmp_path / "run_b",
        embedding_dim=128,
    )
    assert ckpt.name == "k2_ufin_stage_b_final.pt"
    assert (tmp_path / "run_b" / "k2_ufin_stage_b_best.pt").is_file()
    assert (tmp_path / "run_b" / "training_history.json").is_file()


def test_open_set_metrics_fast_vectorized_scale():
    import time
    import numpy as np

    rng = np.random.default_rng(123)
    embs = rng.normal(size=(1500, 128)).astype(np.float32)
    labels = np.repeat(np.arange(300), 5)
    t0 = time.perf_counter()
    metrics = ufin_train._compute_open_set_metrics(embs, labels)
    elapsed = time.perf_counter() - t0
    assert elapsed < 2.0
    assert 0.0 <= metrics["eer"] <= 1.0
    assert 0.0 <= metrics["tar_at_far_1e2"] <= 1.0
    assert 0.0 <= metrics["fpir_at_eer"] <= 1.0
    assert 0.0 <= metrics["fnir_at_eer"] <= 1.0


def test_prepare_dataset_balanced_qualified_and_disjoint_holdout(tmp_path):
    import numpy as np
    from prepare_kaggle_dataset import prepare_dataset

    src_a = tmp_path / "vggface2" / "train"
    src_b = tmp_path / "casia_webface" / "train"
    rng = np.random.default_rng(99)

    for src, prefix_ids in ((src_a, ["id_0", "id_1", "id_2"]), (src_b, ["id_0", "id_1", "id_2"])):
        for ident in prefix_ids:
            d = src / ident
            d.mkdir(parents=True)
            for j in range(3):
                arr = rng.integers(0, 256, size=(96, 96, 3), dtype=np.uint8)
                Image.fromarray(arr).save(d / f"f_{j}.jpg")

    out_train = tmp_path / "prepared_train"
    out_holdout = tmp_path / "prepared_holdout"
    stats = prepare_dataset(
        [src_a, src_b],
        out_train,
        target_size=112,
        min_images=3,
        max_identities=2,
        holdout_dir=out_holdout,
        holdout_identities=2,
        balanced_sources=True,
        image_format="jpg",
    )
    train_dirs = {p.name for p in out_train.iterdir() if p.is_dir()}
    holdout_dirs = {p.name for p in out_holdout.iterdir() if p.is_dir()}

    assert stats["identities_written"] == 2
    assert stats["holdout_identities_written"] == 2
    # Both generic 'train' folders must be dataset-qualified by parent dataset name and sampled evenly.
    assert any(name.startswith("vggface2_train__") for name in train_dirs)
    assert any(name.startswith("casia_webface_train__") for name in train_dirs)
    assert train_dirs.isdisjoint(holdout_dirs)
    assert stats["source_breakdown"]["vggface2_train"]["train_identities"] == 1
    assert stats["source_breakdown"]["casia_webface_train"]["train_identities"] == 1
    assert (out_train / "dataset_composition.json").is_file()


def test_stage_b_early_stopping_and_run_summary(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(ufin_train, "_compute_open_set_metrics", lambda *a, **kw: {
        "eer": 0.40,
        "tar_at_far_1e2": 0.1,
        "tar_at_far_1e3": 0.0,
        "fpir_at_eer": 0.4,
        "fnir_at_eer": 0.4,
        "mean_genuine_sim": 0.2,
        "mean_impostor_sim": 0.1,
        "separation_margin": 0.1,
        "calibrated_threshold": 0.15,
    })
    import numpy as np

    rng = np.random.default_rng(77)
    src = tmp_path / "real_mini"
    for i in range(4):
        d = src / f"person_{i}"
        d.mkdir(parents=True)
        for j in range(4):
            arr = rng.integers(0, 256, size=(64, 64, 3), dtype=np.uint8)
            Image.fromarray(arr).save(d / f"img_{j}.png")

    out_dir = tmp_path / "early_stop_out"
    ufin_train.train_stage_b(
        epochs=6,
        batch_size=4,
        warmup_epochs=1,
        data_dir=str(src),
        output_dir=out_dir,
        early_stopping_patience=2,
    )
    summary = json.loads((out_dir / "run_summary.json").read_text(encoding="utf-8"))
    # Improves on epoch 1, fails to beat constant mocked score on epochs 2 and 3 -> stops at epoch 3
    assert summary["epochs_completed"] == 3
    assert summary["teacher_distillation"] is False

