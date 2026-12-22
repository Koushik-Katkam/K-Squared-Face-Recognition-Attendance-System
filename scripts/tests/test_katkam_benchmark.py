"""Unit and integration tests for research/katkam_benchmark pipeline."""

from __future__ import annotations

import csv
from pathlib import Path
import sys
import zipfile

import numpy as np
from PIL import Image
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "research"))

from katkam_benchmark import run_benchmark, worker
from katkam_benchmark.datasets import build_track1_lfw_plan, build_track2_masked_plan
from katkam_benchmark.metrics import evaluate_dual_fusion, evaluate_track_embeddings
from katkam_benchmark.reporting import discover_top_wsp_patches, generate_cross_track_report


def _make_synthetic_dataset(root: Path, *, num_ids: int, imgs_per_id: int, masked: bool = False) -> None:
    rng = np.random.default_rng(7)
    for idx in range(num_ids):
        ident = f"Person_{idx:03d}"
        id_dir = root / ident
        id_dir.mkdir(parents=True, exist_ok=True)
        for k in range(imgs_per_id):
            arr = rng.integers(0, 255, size=(32, 32, 3), dtype=np.uint8)
            suffix = "_Surgical" if masked else ""
            Image.fromarray(arr).save(id_dir / f"{ident}_{k + 1:04d}{suffix}.jpg")


def _build_synthetic_plan_and_embeddings(
    *,
    enrolled_ids: int = 12,
    cal_ids: int = 9,
    test_ids: int = 9,
    dim: int = 64,
    seed: int = 123,
) -> tuple[dict, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    total_ids = enrolled_ids + cal_ids + test_ids
    centers = rng.normal(size=(total_ids, dim))
    centers /= np.linalg.norm(centers, axis=1, keepdims=True)

    samples = []
    idx_gallery: list[int] = []
    gallery_labels: list[int] = []
    idx_kp: list[int] = []
    kp_targets: list[int] = []
    idx_cal_u: list[int] = []
    cal_u_ids: list[str] = []
    idx_test_u: list[int] = []
    test_u_ids: list[str] = []

    embs_primary = []
    embs_secondary = []
    idx = 0
    for ident_idx in range(total_ids):
        ident = f"ID_{ident_idx:03d}"
        n_imgs = 4 if ident_idx < enrolled_ids else 3
        for img_k in range(n_imgs):
            if ident_idx < enrolled_ids:
                if img_k < 2:
                    split = "enrolled_gallery"
                    idx_gallery.append(idx)
                    gallery_labels.append(ident_idx)
                else:
                    split = "enrolled_probe"
                    idx_kp.append(idx)
                    kp_targets.append(ident_idx)
            elif ident_idx < enrolled_ids + cal_ids:
                split = "cal_unknown"
                idx_cal_u.append(idx)
                cal_u_ids.append(ident)
            else:
                split = "test_unknown"
                idx_test_u.append(idx)
                test_u_ids.append(ident)

            samples.append({"identity_id": ident, "split": split, "path": f"{ident}_{img_k}.jpg"})
            e1 = centers[ident_idx] + rng.normal(scale=0.12, size=dim)
            e2 = centers[ident_idx] + rng.normal(scale=0.22, size=dim)
            embs_primary.append(e1)
            embs_secondary.append(e2)
            idx += 1

    plan = {
        "track": "synthetic",
        "num_enrolled_ids": enrolled_ids,
        "num_cal_unknown_ids": cal_ids,
        "num_test_unknown_ids": test_ids,
        "total_images": len(samples),
        "samples": samples,
        "idx_gallery": idx_gallery,
        "gallery_labels": gallery_labels,
        "idx_known_probes": idx_kp,
        "known_probe_targets": kp_targets,
        "idx_cal_unknown": idx_cal_u,
        "cal_unknown_identities": cal_u_ids,
        "idx_test_unknown": idx_test_u,
        "test_unknown_identities": test_u_ids,
    }
    return plan, np.asarray(embs_primary, dtype=np.float32), np.asarray(embs_secondary, dtype=np.float32)


def test_track1_and_track2_plans_are_strictly_identity_disjoint(tmp_path: Path) -> None:
    t1_dir = tmp_path / "lfw_unmasked"
    t2_dir = tmp_path / "lfw_masked"
    _make_synthetic_dataset(t1_dir, num_ids=32, imgs_per_id=5, masked=False)
    _make_synthetic_dataset(t2_dir, num_ids=32, imgs_per_id=3, masked=True)

    p1 = build_track1_lfw_plan(t1_dir, enrolled_ids=12, cal_unknown_ids=10, test_unknown_ids=10, min_images_per_id=4, seed=42)
    assert p1["num_enrolled_ids"] == 12
    assert p1["num_cal_unknown_ids"] == 10
    assert p1["num_test_unknown_ids"] == 10

    by_role: dict[str, set[str]] = {}
    for s in p1["samples"]:
        by_role.setdefault(s["split"], set()).add(s["identity_id"])
    assert by_role["enrolled_gallery"] == by_role["enrolled_probe"]
    assert by_role["enrolled_gallery"].isdisjoint(by_role["cal_unknown"])
    assert by_role["enrolled_gallery"].isdisjoint(by_role["test_unknown"])
    assert by_role["cal_unknown"].isdisjoint(by_role["test_unknown"])

    # Track 2 pairs unmasked gallery counterparts from Track 1 with masked probes & disjoint unknowns
    unmasked_ref = {f"Person_{i:03d}": [t1_dir / f"Person_{i:03d}" / f"Person_{i:03d}_0001.jpg"] for i in range(32)}
    p2 = build_track2_masked_plan(t2_dir, unmasked_reference=unmasked_ref, min_masked_per_id=2, seed=42)
    assert p2["gallery_domain"] == "unmasked_gallery_vs_masked_probes"
    assert p2["unmasked_gallery_identities"] == p2["num_enrolled_ids"]

    roles2: dict[str, set[str]] = {}
    for s in p2["samples"]:
        roles2.setdefault(s["split"], set()).add(s["identity_id"])
        if s["split"] == "enrolled_gallery":
            assert str(t1_dir) in s["path"]
        else:
            assert str(t2_dir) in s["path"]
    assert roles2["enrolled_gallery"] == roles2["enrolled_probe"]
    assert roles2["enrolled_gallery"].isdisjoint(roles2["cal_unknown"])
    assert roles2["enrolled_gallery"].isdisjoint(roles2["test_unknown"])
    assert roles2["cal_unknown"].isdisjoint(roles2["test_unknown"])


def test_metrics_and_dual_fusion_weighted_scores_work_end_to_end() -> None:
    plan, e1, e2 = _build_synthetic_plan_and_embeddings()
    m1 = evaluate_track_embeddings(e1, plan, target_fpir=0.05)
    m2 = evaluate_track_embeddings(e2, plan, target_fpir=0.05)
    fused = evaluate_dual_fusion(e1, e2, plan, w_primary=0.60, w_secondary=0.40, target_fpir=0.05)

    assert m1["centroid_top1"] >= 0.90
    assert 0.0 <= m1["eer"] <= 0.15
    assert "ci_low_95" in m1["clustered_fpir"]
    assert fused["centroid_top1"] >= m2["centroid_top1"]
    assert fused["separation_margin"] > 0.0


def test_metrics_rejects_non_finite_embeddings() -> None:
    plan, e1, _ = _build_synthetic_plan_and_embeddings()
    e1[0, 0] = np.nan
    with pytest.raises(ValueError, match="Non-finite"):
        evaluate_track_embeddings(e1, plan)


def test_reporting_and_separate_track_outputs(tmp_path: Path) -> None:
    plan1, e1, _ = _build_synthetic_plan_and_embeddings(seed=1)
    plan2, e2, _ = _build_synthetic_plan_and_embeddings(seed=2)
    m1 = evaluate_track_embeddings(e1, plan1, target_fpir=0.05)
    m2 = evaluate_track_embeddings(e2, plan2, target_fpir=0.05)

    base_meta = {
        "model": "KATKAM_prime_dense_distilled__last",
        "cohort": "C_Present_KATKAM",
        "family": "KATKAM (prime)",
        "embedding_dim": 64,
        "size_mb": 45.2,
        "preprocess": "rgb_norm",
        "image_variant": "aligned",
        "deployment_eligibility": "Experimental (Unapproved)",
        "gpu_p50_ms": 1.25,
        "gpu_p95_ms": 1.45,
        "throughput_b32_ips": 950.0,
        "cpu_p50_ms": 9.8,
        "gpu_vram_mb": 120.0,
        "active_providers": ["CUDAExecutionProvider"],
        "cpu_fallback": False,
        "notes": "aligned; tag=last",
    }

    t1_dir = tmp_path / "benchmark_outputs" / "track1_lfw_unmasked"
    t2_dir = tmp_path / "benchmark_outputs" / "track2_lfw_masked"
    t1_rows = run_benchmark._save_track_outputs([{**base_meta, **m1}], plan1, t1_dir, "track1_lfw_unmasked")
    t2_rows = run_benchmark._save_track_outputs([{**base_meta, **m2}], plan2, t2_dir, "track2_lfw_masked")

    assert (t1_dir / "track1_lfw_unmasked_ranking.csv").is_file()
    assert (t1_dir / "track1_lfw_unmasked_leaderboards.md").is_file()
    assert (t2_dir / "track2_lfw_masked_ranking.csv").is_file()
    assert (t2_dir / "track2_lfw_masked_leaderboards.md").is_file()

    with (t1_dir / "track1_lfw_unmasked_ranking.csv").open("r", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
        assert len(rows) == 1
        assert rows[0]["Model"] == "KATKAM_prime_dense_distilled__last"

    cross_arts = generate_cross_track_report(
        [{
            "Model": t1_rows[0]["Model"],
            "Cohort": t1_rows[0]["Cohort"],
            "Track1_Top1_%": t1_rows[0]["Centroid_Top1_%"],
            "Track2_Masked_Top1_%": t2_rows[0]["Centroid_Top1_%"],
            "Top1_Drop_pts": round(t1_rows[0]["Centroid_Top1_%"] - t2_rows[0]["Centroid_Top1_%"], 2),
            "Track1_TAR@1%_%": t1_rows[0]["TAR@1%_%"],
            "Track2_TAR@1%_%": t2_rows[0]["TAR@1%_%"],
            "Track1_FNIR_%": t1_rows[0]["TEST_FNIR_%"],
            "Track2_FNIR_%": t2_rows[0]["TEST_FNIR_%"],
        }],
        tmp_path / "benchmark_outputs",
    )
    assert cross_arts["markdown"].is_file()


def test_discover_top_wsp_patches_from_dev_cal_zip(tmp_path: Path) -> None:
    dc_zip = tmp_path / "Katkam_DEV_CAL.zip"
    csv_body = "\n".join([
        "model,kind,tar1,centroid_top1,eer",
        "prime_masked_routed_distilled__last__pr26_random811,random,0.99,0.99,0.01",
        "P001,target,0.52,0.84,0.09",
        "P002,target,0.68,0.88,0.06",
        "P999,target,0.99,0.99,0.01",  # Not in valid patch_keys -> must be ignored
        "P003,target,0.61,0.86,0.07",
    ])
    with zipfile.ZipFile(dc_zip, "w") as zf:
        zf.writestr("comparison.csv", csv_body)

    winners = discover_top_wsp_patches(
        dc_zip,
        {"P001", "P002", "P003", "prime_masked_routed_distilled__last__pr26_random811"},
        top_k=2,
    )
    assert winners == ["P002", "P003"]


def test_model_registry_offline_contracts_and_preprocessing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    work_dir = tmp_path / "work"
    cache = work_dir / "models_cache"
    cache.mkdir(parents=True, exist_ok=True)
    yunet_dummy = cache / "face_detection_yunet_2023mar.onnx"
    sface_dummy = cache / "face_recognition_sface_2021dec.onnx"
    yunet_dummy.write_bytes(b"yunet")
    sface_dummy.write_bytes(b"sface")

    mbf_dummy = tmp_path / "apps" / "teacher_mobile" / "assets" / "models" / "mobilefacenet_w600k.onnx"
    mbf_dummy.parent.mkdir(parents=True, exist_ok=True)
    mbf_dummy.write_bytes(b"\0" * 1_100_000)

    monkeypatch.setattr(run_benchmark, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(run_benchmark, "_download_pinned", lambda dest, url, sha256: dest)
    monkeypatch.setattr(run_benchmark.urllib.request, "urlretrieve", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline")))
    # Prevent external network calls during offline unit test
    monkeypatch.setitem(sys.modules, "insightface", None)
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    monkeypatch.setattr(run_benchmark.torch.hub, "load", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline")))

    specs, yunet = run_benchmark.build_model_registry(work_dir, [])
    assert yunet == yunet_dummy
    by_name = {s["name"]: s for s in specs}

    assert by_name["SFace_FP32_OpenCVZoo"]["preprocess"] == "rgb255"
    assert by_name["MobileFaceNet_w600k_Deployed"]["preprocess"] == "rgb_norm"
    assert by_name["MobileFaceNet_w600k_Deployed"]["embedding_dim"] == 512


def test_apply_wsp_patch_matches_patches_json_operations_schema() -> None:
    import torch

    lin = torch.nn.Linear(4, 3, bias=True)
    with torch.no_grad():
        lin.bias.copy_(torch.tensor([1.0, 2.0, 3.0]))
    patch_rec = {
        "operations": {
            "bias": {
                "flat_indices": [1],
                "shape": [3],
                "before": [2.0],
                "after": [5.5],
            }
        }
    }
    worker._apply_wsp_patch(lin, patch_rec)
    assert float(lin.bias[1].item()) == pytest.approx(5.5)

    with pytest.raises(ValueError, match="parent tensor value mismatch"):
        worker._apply_wsp_patch(lin, patch_rec)


def test_model_registry_discovers_extracted_ufin_and_wsp_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    work_dir = tmp_path / "work"
    cache = work_dir / "models_cache"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "face_detection_yunet_2023mar.onnx").write_bytes(b"yunet")
    (cache / "face_recognition_sface_2021dec.onnx").write_bytes(b"sface")

    inp = tmp_path / "kaggle_input"
    for rel in (
        "k2_ufin_run3_bundle/run3_distilled/k2_ufin_stage_b_128d.onnx",
        "k2_ufin_run3_bundle/run3_scratch/k2_ufin_stage_b_128d.onnx",
        "k2_ufin_kaggle_bundle/stage_b/k2_ufin_stage_b_128d.onnx",
        "k2_ufin_kaggle_second_bundle/stage_b/k2_ufin_stage_b_128d.onnx",
    ):
        f = inp / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"onnx")

    res_dir = inp / "results"
    (res_dir / "prime_masked_routed_distilled").mkdir(parents=True, exist_ok=True)
    (res_dir / "model_selection_freeze.json").write_text("{}", encoding="utf-8")
    (res_dir / "prime_masked_routed_distilled" / "katkam_prime_last.pt").write_bytes(b"pt")

    wsp_json = inp / "Katkam_Prime_WSP_Research" / "patches.json"
    wsp_json.parent.mkdir(parents=True, exist_ok=True)
    wsp_json.write_text('{"P001": {"run": "prime_masked_routed_distilled", "snapshot": "last"}}', encoding="utf-8")

    monkeypatch.setattr(run_benchmark, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(run_benchmark, "_download_pinned", lambda dest, url, sha256: dest)
    monkeypatch.setattr(run_benchmark.urllib.request, "urlretrieve", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setitem(sys.modules, "insightface", None)
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    monkeypatch.setattr(run_benchmark.torch.hub, "load", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline")))

    specs, _ = run_benchmark.build_model_registry(
        work_dir,
        [inp],
        wsp_research_zip=wsp_json,
        wsp_patch_ids=["P001"],
    )
    names = {s["name"] for s in specs}
    assert {
        "K2UFIN_Run3_Distilled",
        "K2UFIN_Run3_Scratch",
        "K2UFIN_v2_VGG480",
        "K2UFIN_v2_LFW_Distilled",
        "KATKAM_prime_masked_routed_distilled__last",
        "KATKAM_WSP_P001",
    }.issubset(names)


def test_flat_container_folders_with_lfw_filenames_do_not_collapse_identities(tmp_path: Path) -> None:
    root = tmp_path / "lfw-facial-recognition" / "Face_Data"
    rng = np.random.default_rng(11)
    for bucket in ("Bucket_A", "Bucket_B"):
        bdir = root / bucket
        bdir.mkdir(parents=True, exist_ok=True)
        for pid in range(16):
            person = f"Celebrity_{bucket}_{pid:02d}"
            for k in range(4):
                arr = rng.integers(0, 255, size=(16, 16, 3), dtype=np.uint8)
                Image.fromarray(arr).save(bdir / f"{person}_{k + 1:04d}.jpg")

    plan = build_track1_lfw_plan(root, enrolled_ids=12, cal_unknown_ids=10, test_unknown_ids=10, min_images_per_id=4, seed=42)
    assert plan["num_enrolled_ids"] == 12
    assert plan["num_cal_unknown_ids"] == 10
    assert plan["num_test_unknown_ids"] == 10


def test_hyphenated_kaggle_ufin_dirs_and_ort_without_disable_telemetry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import types

    work_dir = tmp_path / "work"
    cache = work_dir / "models_cache"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "face_detection_yunet_2023mar.onnx").write_bytes(b"yunet")
    (cache / "face_recognition_sface_2021dec.onnx").write_bytes(b"sface")

    inp = tmp_path / "kaggle_input"
    for rel in (
        "k2-ufin-kaggle-bundle/stage_b/k2_ufin_stage_b_128d.onnx",
        "k2-ufin-kaggle-second-bundle/stage_b/k2_ufin_stage_b_128d.onnx",
    ):
        f = inp / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"onnx")

    monkeypatch.setattr(run_benchmark, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(run_benchmark, "_download_pinned", lambda dest, url, sha256: dest)
    monkeypatch.setattr(run_benchmark.urllib.request, "urlretrieve", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setitem(sys.modules, "insightface", None)
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    monkeypatch.setattr(run_benchmark.torch.hub, "load", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline")))

    specs, _ = run_benchmark.build_model_registry(work_dir, [inp])
    names = {s["name"] for s in specs}
    assert {"K2UFIN_v2_VGG480", "K2UFIN_v2_LFW_Distilled"}.issubset(names)

    # Simulate ORT 1.32.0 without disable_telemetry_events
    class FakeTensorMeta:
        def __init__(self, name: str, shape: list[int]) -> None:
            self.name = name
            self.shape = shape

    class FakeSession:
        def __init__(self, *a, **kw) -> None:
            pass

        def get_providers(self) -> list[str]:
            return ["CPUExecutionProvider"]

        def get_inputs(self) -> list[FakeTensorMeta]:
            return [FakeTensorMeta("input", [1, 3, 112, 112])]

        def run(self, _out, feed):
            return [np.ones((feed["input"].shape[0], 128), dtype=np.float32)]

    fake_ort = types.SimpleNamespace(
        SessionOptions=lambda: types.SimpleNamespace(log_severity_level=3),
        get_available_providers=lambda: ["CPUExecutionProvider"],
        InferenceSession=FakeSession,
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    fn, meta = worker._load_runner({"kind": "onnx", "path": str(cache / "face_recognition_sface_2021dec.onnx"), "preprocess": "rgb255"}, "cpu")
    out = fn(np.zeros((2, 3, 112, 112), dtype=np.float32))
    assert out.shape == (2, 128)
    assert meta["cpu_fallback"] is False


def test_ort_cudnn_fe_runtime_failure_falls_back_cleanly_with_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import types

    dummy_onnx = tmp_path / "m.onnx"
    dummy_onnx.write_bytes(b"onnx")

    class FakeTensorMeta:
        def __init__(self, name: str, shape: list[int]) -> None:
            self.name = name
            self.shape = shape

    class FakeSession:
        def __init__(self, _path: str, _so: object, providers: list[str]) -> None:
            self._prov = list(providers)

        def get_providers(self) -> list[str]:
            return self._prov

        def get_inputs(self) -> list[FakeTensorMeta]:
            return [FakeTensorMeta("input", [1, 3, 112, 112])]

        def run(self, _out, feed):
            if self._prov[0] == "CUDAExecutionProvider":
                raise RuntimeError("CUDNN_FE failure 8: HEURISTIC_QUERY_FAILED")
            return [np.ones((feed["input"].shape[0], 128), dtype=np.float32)]

    fake_ort = types.SimpleNamespace(
        SessionOptions=lambda: types.SimpleNamespace(log_severity_level=3),
        get_available_providers=lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"],
        InferenceSession=FakeSession,
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    fn, meta = worker._load_runner({"kind": "onnx", "path": str(dummy_onnx), "preprocess": "rgb255"}, "cuda:0")
    out = fn(np.zeros((2, 3, 112, 112), dtype=np.float32))
    assert out.shape == (2, 128)
    assert meta["cpu_fallback"] is True
    assert meta["active_providers"] == ["CPUExecutionProvider"]
