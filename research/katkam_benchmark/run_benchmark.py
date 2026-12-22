#!/usr/bin/env python3
"""
Unified Dual-GPU Benchmark Runner (Track 1 LFW Unmasked + Track 2 LFW Masked Stress Test).

- Runs Cohorts A (External Pretrained), B (Previous K²-UFIN), C (KATKAM best + Epoch-30 last +
  routing/alignment ablations), D (Exact Deployed K²-FRS MobileFaceNet + SFace Dual Fusion),
  and optional E (Katkam Prime WSP candidates after DEV/CAL selection).
- Parallelizes embedding extraction across 2 CUDA GPUs (`CUDA_VISIBLE_DEVICES=0` & `1`),
  then measures isolated GPU/CPU latency sequentially on GPU 0.
- Saves Track 1 and Track 2 rankings COMPLETELY SEPARATELY plus a cross-track robustness table
  into `dual_gpu_benchmark_bundle.zip` (aggregate CSVs/JSONs/plots only).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
from typing import Any
import urllib.request
import zipfile

import numpy as np
import torch

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "research"))

from katkam_benchmark.datasets import (
    build_track1_lfw_plan,
    build_track2_masked_plan,
    collect_identities_from_tree,
    materialize_image_tensors,
    maybe_extract_nested_zip,
)
from katkam_benchmark.metrics import evaluate_dual_fusion, evaluate_track_embeddings
from katkam_benchmark.reporting import (
    discover_top_wsp_patches,
    generate_cross_track_report,
    generate_track_report,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_pinned(dest: Path, url: str, sha256: str) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.is_file() or _sha256_file(dest) != sha256:
        urllib.request.urlretrieve(url, dest)
        if _sha256_file(dest) != sha256:
            raise ValueError(f"SHA-256 mismatch on downloaded asset {dest.name}")
    return dest


def _extract_bundle_file(zip_path: Path, member_suffix: str, out_file: Path) -> bool:
    if not zip_path.is_file():
        return False
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if not info.is_dir() and info.filename.replace("\\", "/").endswith(member_suffix):
                out_file.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, out_file.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                return True
    return False


def build_model_registry(
    work_dir: Path,
    search_roots: list[Path],
    *,
    wsp_research_zip: Path | None = None,
    wsp_patch_ids: list[str] | None = None,
) -> tuple[list[dict[str, Any]], Path]:
    models_dir = work_dir / "models_cache"
    models_dir.mkdir(parents=True, exist_ok=True)
    specs: list[dict[str, Any]] = []

    def add_spec(
        name: str,
        cohort: str,
        family: str,
        kind: str,
        path: Path | str,
        preprocess: str,
        dim: int,
        eligibility: str,
        size_mb: float | None = None,
        *,
        image_variant: str = "aligned",
        routing_mode: str = "batch",
        sparse_prime: bool = False,
        wsp_patch: dict[str, Any] | None = None,
        notes: str = "",
    ) -> None:
        if isinstance(path, Path) and not path.is_file():
            return
        sz = size_mb if size_mb is not None else (round(Path(path).stat().st_size / (1024 * 1024), 2) if isinstance(path, Path) else 0.0)
        specs.append({
            "name": name,
            "cohort": cohort,
            "family": family,
            "kind": kind,
            "path": str(path),
            "preprocess": preprocess,
            "embedding_dim": dim,
            "deployment_eligibility": eligibility,
            "size_mb": sz,
            "image_variant": image_variant,
            "routing_mode": routing_mode,
            "sparse_prime": sparse_prime,
            "wsp_patch": wsp_patch,
            "notes": notes,
        })

    # Required YuNet + SFace (OpenCV Zoo Apache-2.0)
    yunet_path = _download_pinned(
        models_dir / "face_detection_yunet_2023mar.onnx",
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    )
    sface_path = _download_pinned(
        models_dir / "face_recognition_sface_2021dec.onnx",
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    )
    add_spec("SFace_FP32_OpenCVZoo", "A_External", "OpenCV Zoo", "onnx", sface_path, "rgb255", 128, "Apache-2.0 (Deployed Secondary)")

    # Exact Deployed K2-FRS MobileFaceNet (cohort D component)
    mbf_candidates = [REPO_ROOT / "apps" / "teacher_mobile" / "assets" / "models" / "mobilefacenet_w600k.onnx"]
    for root in search_roots:
        mbf_candidates.extend(root.rglob("mobilefacenet_w600k.onnx"))
    mbf_deployed = next((p for p in mbf_candidates if p.is_file() and p.stat().st_size > 1_000_000), None)
    if mbf_deployed is not None:
        add_spec(
            "MobileFaceNet_w600k_Deployed",
            "D_Deployed_K2FRS",
            "K2-FRS Deployed Option 1",
            "onnx",
            mbf_deployed,
            "rgb_norm",
            512,
            "Deployed App Weight (Non-commercial WebFace600K)",
            notes=f"sha256={_sha256_file(mbf_deployed)[:16]}",
        )

    # Cohort A: Official InsightFace packs (use FaceAnalysis if available, else direct v0.7 zip fallback for Python 3.13+)
    if_cache = work_dir / "insightface_cache"
    if_cache.mkdir(parents=True, exist_ok=True)
    face_analysis_cls = None
    try:
        from insightface.app import FaceAnalysis as _FA
        face_analysis_cls = _FA
    except Exception:
        face_analysis_cls = None

    for pack, rec_file, label in (
        ("buffalo_l", "w600k_r50.onnx", "InsightFace_ResNet50_w600k"),
        ("buffalo_sc", "w600k_mbf.onnx", "InsightFace_MobileFaceNet_sc"),
        ("antelopev2", "glintr100.onnx", "InsightFace_Glint360k_R100"),
    ):
        hit = next(iter(if_cache.rglob(rec_file)), None)
        if hit is None and face_analysis_cls is not None:
            try:
                face_analysis_cls(name=pack, root=str(if_cache), providers=["CPUExecutionProvider"])
                hit = next(iter(if_cache.rglob(rec_file)), None)
            except Exception:
                hit = None
        if hit is None:
            try:
                pack_zip = if_cache / f"{pack}.zip"
                if not pack_zip.is_file():
                    urllib.request.urlretrieve(
                        f"https://github.com/deepinsight/insightface/releases/download/v0.7/{pack}.zip",
                        pack_zip,
                    )
                with zipfile.ZipFile(pack_zip, "r") as pzf:
                    for info in pzf.infolist():
                        if not info.is_dir() and Path(info.filename).name == rec_file:
                            dest_onnx = if_cache / pack / rec_file
                            dest_onnx.parent.mkdir(parents=True, exist_ok=True)
                            with pzf.open(info, "r") as src, dest_onnx.open("wb") as dst:
                                shutil.copyfileobj(src, dst)
                            hit = dest_onnx
                            break
            except Exception as exc:
                print(f"[WARN] {label} download fallback skipped: {exc}", flush=True)
        if hit is not None and hit.is_file():
            add_spec(label, "A_External", "InsightFace Pretrained", "onnx", hit, "rgb_norm", 512, "Research Only (Non-Commercial)")

    # Cohort A: Official EdgeFace (PyTorch Hub)
    for tag, label, sz in (("edgeface_base", "EdgeFace_Base_Official", 70.0), ("edgeface_xs_gamma_06", "EdgeFace_XS_g06_Official", 7.1)):
        try:
            _m = torch.hub.load("otroshi/edgeface", tag, source="github", pretrained=True, trust_repo=True)
            del _m
            add_spec(label, "A_External", "Idiap EdgeFace", "edgeface_hub", tag, "rgb_norm", 512, "Check Upstream License", size_mb=sz)
        except Exception as exc:
            print(f"[WARN] {label} skipped: {exc}", flush=True)

    # Cohort A: AdaFace IR101 (BGR [-1,1]) + AuraFace V1 (Apache-2.0, RGB [-1,1])
    try:
        from huggingface_hub import hf_hub_download, snapshot_download

        ada_dir = models_dir / "cvlface_AdaFace_IR101_WebFace12M"
        try:
            snapshot_download(repo_id="minchul/cvlface_adaface_ir101_webface12m", local_dir=str(ada_dir))
            add_spec(
                "AdaFace_IR101_WebFace12M",
                "A_External",
                "AdaFace Official",
                "cvlface_hf",
                ada_dir,
                "bgr_norm",
                512,
                "Research Only (Quality-Aware Ref)",
                size_mb=250.0,
            )
        except Exception as exc:
            print(f"[WARN] AdaFace IR101 skipped: {exc}", flush=True)

        try:
            aura_onnx = Path(hf_hub_download(repo_id="fal/AuraFace-v1", filename="glintr100.onnx"))
            add_spec("AuraFace_V1", "A_External", "AuraFace Official", "onnx", aura_onnx, "rgb_norm", 512, "Apache-2.0 Candidate")
        except Exception as exc:
            print(f"[WARN] AuraFace_V1 skipped: {exc}", flush=True)
    except Exception as exc:
        print(f"[WARN] Hugging Face external models skipped: {exc}", flush=True)

    # Cohort B: Previous K2-UFIN ONNX models (from zip bundles, Kaggle extracted dataset dirs, or local runs)
    ufin_out = models_dir / "k2_ufin"
    all_ufin_onnx = [p for r in search_roots for p in r.rglob("k2_ufin_stage_b_128d.onnx") if p.is_file()]
    ufin_targets = (
        ("K2UFIN_Run3_Distilled", "k2_ufin_run3_bundle.zip", "run3_distilled/k2_ufin_stage_b_128d.onnx", REPO_ROOT / "k2_ufin_run3_bundle.zip", "", ("run3_distilled",), ()),
        ("K2UFIN_Run3_Scratch", "k2_ufin_run3_bundle.zip", "run3_scratch/k2_ufin_stage_b_128d.onnx", REPO_ROOT / "k2_ufin_run3_bundle.zip", "", ("run3_scratch",), ()),
        ("K2UFIN_v2_VGG480", "k2_ufin_kaggle_bundle.zip", "stage_b/k2_ufin_stage_b_128d.onnx", REPO_ROOT / "research" / "k2_ufin" / "runs" / "vggface2_480id" / "k2_ufin_stage_b_128d.onnx", "", ("k2_ufin_kaggle_bundle", "vggface2"), ("second", "lfw_distill")),
        ("K2UFIN_v2_LFW_Distilled", "k2_ufin_kaggle_second_bundle.zip", "stage_b/k2_ufin_stage_b_128d.onnx", REPO_ROOT / "research" / "k2_ufin" / "runs" / "lfw_distill" / "stage_b" / "k2_ufin_stage_b_128d.onnx", "SAME_DOMAIN_LFW", ("k2_ufin_kaggle_second_bundle", "lfw_distill"), ()),
    )
    for label, zname, inner, direct_fallback, note, req_tokens, forbid_tokens in ufin_targets:
        found = direct_fallback if direct_fallback.is_file() else None
        if found is None or found.suffix == ".zip":
            # First check already-extracted Kaggle dataset folders under search_roots (normalize '-' <-> '_')
            dir_hit = next(
                (
                    p for p in all_ufin_onnx
                    if any(tok in str(p).replace("\\", "/").replace("-", "_").lower() for tok in req_tokens)
                    and not any(ft in str(p).replace("\\", "/").replace("-", "_").lower() for ft in forbid_tokens)
                ),
                None,
            )
            if dir_hit is not None:
                found = dir_hit
        if found is None or found.suffix == ".zip":
            z_candidates = [REPO_ROOT / zname] + [p for r in search_roots for p in r.rglob(zname)]
            z_hit = next((z for z in z_candidates if z.is_file()), None)
            dest = ufin_out / f"{label}.onnx"
            if z_hit is not None and _extract_bundle_file(z_hit, inner, dest):
                found = dest
        if found is not None and found.suffix == ".onnx":
            add_spec(label, "B_Previous_K2UFIN", "K2-UFIN", "onnx", found, "rgb_norm", 128, "Experimental Research", notes=note)

    # Cohort C: Present KATKAM Checkpoints (ALL 8 architectures x BOTH best.pt AND Epoch-30 last.pt)
    katkam_root = work_dir / "katkam_extracted"
    if not (katkam_root / "model_selection_freeze.json").is_file():
        res_zips = [REPO_ROOT / "research" / "katkam trained model" / "results.zip"] + [p for r in search_roots for p in r.rglob("results*.zip")]
        for rz in res_zips:
            if not rz.is_file():
                continue
            with zipfile.ZipFile(rz, "r") as zf:
                names = set(zf.namelist())
                if any("model_selection_freeze.json" in n for n in names):
                    for info in zf.infolist():
                        if not info.is_dir() and info.filename.endswith((".pt", "run_complete.json", "model_selection_freeze.json", "protocol_manifest.json")):
                            rel = info.filename.split("katkam_experiments/", 1)[-1]
                            dest = katkam_root / rel
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            with zf.open(info, "r") as src, dest.open("wb") as dst:
                                shutil.copyfileobj(src, dst)
                    break
        if not (katkam_root / "model_selection_freeze.json").is_file():
            for r in search_roots:
                hit = next(iter(r.rglob("model_selection_freeze.json")), None)
                if hit is not None:
                    katkam_root = hit.parent
                    break

    katkam_runs = (
        ("recognition_teacher_free", "recognition", False),
        ("recognition_distilled", "recognition", False),
        ("hard_shared_distilled", "hard_shared", False),
        ("mmoe_distilled", "mmoe", False),
        ("ple_distilled", "ple", False),
        ("prime_dense_teacher_free", "prime", False),
        ("prime_dense_distilled", "prime", False),
        ("prime_masked_routed_distilled", "prime", True),
    )
    for run_name, fam, is_sparse in katkam_runs:
        for tag in ("best", "last"):
            ckpt = katkam_root / run_name / f"katkam_{fam}_{tag}.pt"
            if not ckpt.is_file():
                continue
            routing = "per_image" if is_sparse else "batch"
            add_spec(
                f"KATKAM_{run_name}__{tag}",
                "C_Present_KATKAM",
                f"KATKAM ({fam})",
                "katkam_ckpt",
                ckpt,
                "rgb_norm",
                256,
                "Experimental (Unapproved)",
                routing_mode=routing,
                sparse_prime=is_sparse,
                notes=f"aligned; tag={tag}; routing={routing}",
            )
        # Key ablations: direct-resize input match + batch-routing comparison on masked Epoch-30
        last_ckpt = katkam_root / run_name / f"katkam_{fam}_last.pt"
        if last_ckpt.is_file() and run_name in ("mmoe_distilled", "prime_dense_distilled", "prime_masked_routed_distilled"):
            add_spec(
                f"KATKAM_{run_name}__last_direct_resize",
                "C_Present_KATKAM_Ablation",
                f"KATKAM ({fam})",
                "katkam_ckpt",
                last_ckpt,
                "rgb_norm",
                256,
                "Experimental Ablation",
                image_variant="direct",
                routing_mode=("per_image" if is_sparse else "batch"),
                sparse_prime=is_sparse,
                notes="direct_112_resize (no YuNet warp)",
            )
        if is_sparse and last_ckpt.is_file():
            add_spec(
                f"KATKAM_{run_name}__last_batch_routed",
                "C_Present_KATKAM_Ablation",
                f"KATKAM ({fam})",
                "katkam_ckpt",
                last_ckpt,
                "rgb_norm",
                256,
                "Experimental Ablation",
                routing_mode="batch",
                sparse_prime=True,
                notes="batch-coupled top-2 routing comparison",
            )

    # Cohort E: Optional Katkam Prime WSP candidates (supports .zip or extracted patches.json dir)
    if wsp_patch_ids and wsp_research_zip is not None and wsp_research_zip.exists():
        if wsp_research_zip.is_file() and wsp_research_zip.suffix.lower() == ".zip":
            with zipfile.ZipFile(wsp_research_zip, "r") as wzf:
                patches = json.loads(wzf.read("patches.json").decode("utf-8"))
        else:
            pjson = wsp_research_zip if wsp_research_zip.is_file() else next(iter(wsp_research_zip.rglob("patches.json")), None)
            patches = json.loads(pjson.read_text(encoding="utf-8")) if pjson is not None and pjson.is_file() else {}
        for pid in wsp_patch_ids[:3]:
            prec = patches.get(pid)
            if not prec:
                print(f"[WARN] Requested WSP patch '{pid}' not found in patches.json", flush=True)
                continue
            rname = prec["run"]
            tag = prec["snapshot"]
            ckpt = katkam_root / rname / f"katkam_prime_{tag}.pt"
            if ckpt.is_file():
                add_spec(
                    f"KATKAM_WSP_{pid}",
                    "E_Katkam_WSP",
                    "KATKAM Prime WSP",
                    "katkam_ckpt",
                    ckpt,
                    "rgb_norm",
                    256,
                    "Experimental Research Only",
                    routing_mode="per_image",
                    sparse_prime=(rname == "prime_masked_routed_distilled"),
                    wsp_patch=prec,
                    notes=f"WSP patch {pid} (DEV/CAL selected)",
                )

    return specs, yunet_path


def _run_subprocess_extract(spec: dict[str, Any], gpu_id: int, t1_npz: Path | None, t2_npz: Path | None, out_dir: Path) -> None:
    spec_path = out_dir / f"{spec['name']}__spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    env = os.environ.copy()
    env["CUDA_VISIBLE_DEVICES"] = str(gpu_id)
    cmd = [
        sys.executable,
        str(THIS_DIR / "worker.py"),
        "--spec-json", str(spec_path),
        "--out-dir", str(out_dir),
        "--mode", "extract",
        "--device", "cuda:0",
    ]
    if t1_npz is not None:
        cmd += ["--track1-npz", str(t1_npz)]
    if t2_npz is not None:
        cmd += ["--track2-npz", str(t2_npz)]
    subprocess.run(cmd, env=env, check=True)


def _run_isolated_latency(spec: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    spec_path = out_dir / f"{spec['name']}__spec.json"
    env = os.environ.copy()
    env["CUDA_VISIBLE_DEVICES"] = "0"
    subprocess.run(
        [sys.executable, str(THIS_DIR / "worker.py"), "--spec-json", str(spec_path), "--out-dir", str(out_dir), "--mode", "latency", "--device", "cuda:0"],
        env=env,
        check=True,
    )
    return json.loads((out_dir / f"{spec['name']}__latency.json").read_text(encoding="utf-8"))


def _save_track_outputs(rows: list[dict[str, Any]], plan: dict[str, Any], out_dir: Path, track_label: str) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ranked = sorted(rows, key=lambda r: (-r["centroid_top1"], r["eer"], r["test_fnir"]))
    csv_cols = [
        "Rank", "Model", "Cohort", "Family", "Dim", "Size_MB", "Preprocess", "Image_Variant",
        "Deployment_Eligibility", "Centroid_Top1_%", "NN_Top1_%", "EER_%", "TAR@1%_%", "TAR@0.1%_%",
        "AUC", "d_prime", "Cal_Tau_1%", "CAL_FPIR_%", "TEST_FPIR_%", "FPIR_95CI_Low_%", "FPIR_95CI_High_%",
        "TEST_FNIR_%", "Wrong_ID_%", "Gen_Mean", "Imp_Mean", "Sep_Margin", "GPU_p50_ms", "GPU_p95_ms",
        "Throughput_B32_ips", "CPU_p50_ms", "GPU_VRAM_MB", "Providers", "CPU_Fallback", "Notes",
    ]
    table_rows = []
    with (out_dir / f"{track_label}_ranking.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=csv_cols)
        w.writeheader()
        for idx, r in enumerate(ranked, start=1):
            ci = r["clustered_fpir"]
            row = {
                "Rank": idx,
                "Model": r["model"],
                "Cohort": r["cohort"],
                "Family": r["family"],
                "Dim": r["embedding_dim"],
                "Size_MB": r["size_mb"],
                "Preprocess": r["preprocess"],
                "Image_Variant": r["image_variant"],
                "Deployment_Eligibility": r["deployment_eligibility"],
                "Centroid_Top1_%": round(r["centroid_top1"] * 100, 2),
                "NN_Top1_%": round(r["nn_top1"] * 100, 2),
                "EER_%": round(r["eer"] * 100, 2),
                "TAR@1%_%": round(r["tar_1e2"] * 100, 2),
                "TAR@0.1%_%": round(r["tar_1e3"] * 100, 2),
                "AUC": r["auc"],
                "d_prime": r["d_prime"],
                "Cal_Tau_1%": r["cal_threshold_fpir_1pct"],
                "CAL_FPIR_%": round(r["cal_fpir"] * 100, 2),
                "TEST_FPIR_%": round(r["test_fpir"] * 100, 2),
                "FPIR_95CI_Low_%": round(ci["ci_low_95"] * 100, 2) if ci["ci_low_95"] is not None else "",
                "FPIR_95CI_High_%": round(ci["ci_high_95"] * 100, 2) if ci["ci_high_95"] is not None else "",
                "TEST_FNIR_%": round(r["test_fnir"] * 100, 2),
                "Wrong_ID_%": round(r["wrong_id_accept"] * 100, 2),
                "Gen_Mean": r["gen_stats"]["mean"],
                "Imp_Mean": r["imp_stats"]["mean"],
                "Sep_Margin": r["separation_margin"],
                "GPU_p50_ms": r.get("gpu_p50_ms", ""),
                "GPU_p95_ms": r.get("gpu_p95_ms", ""),
                "Throughput_B32_ips": r.get("throughput_b32_ips", ""),
                "CPU_p50_ms": r.get("cpu_p50_ms", ""),
                "GPU_VRAM_MB": r.get("gpu_vram_mb", ""),
                "Providers": ";".join(r.get("active_providers", [])),
                "CPU_Fallback": r.get("cpu_fallback", False),
                "Notes": r.get("notes", ""),
            }
            w.writerow(row)
            table_rows.append(row)

    plan_meta = {k: v for k, v in plan.items() if k != "samples"}
    (out_dir / f"{track_label}_summary.json").write_text(
        json.dumps({"track": track_label, "plan_summary": plan_meta, "ranked_results": ranked}, indent=2),
        encoding="utf-8",
    )
    generate_track_report(table_rows, ranked, plan, out_dir, track_label)
    return table_rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--track1-root", type=Path, required=True, help="Root of quadeer15sh/lfw-facial-recognition")
    parser.add_argument("--track2-root", type=Path, default=None, help="Root of akashguna/lfw-dataset-with-masks")
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--extra-search-dir", type=Path, action="append", default=[])
    parser.add_argument("--wsp-research-zip", type=Path, default=None)
    parser.add_argument("--katkam-dev-cal-zip", type=Path, default=None, help="Optional Stage-1 Katkam_DEV_CAL zip/dir for Cohort E auto-discovery")
    parser.add_argument("--wsp-top-k", type=int, default=3)
    parser.add_argument("--wsp-patch", action="append", default=[])
    parser.add_argument("--target-fpir", type=float, default=0.01)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    extract_tmp = work_dir / "extracted_datasets"

    t1_root = maybe_extract_nested_zip(args.track1_root.resolve(), extract_tmp, "track1_lfw")
    t1_plan = build_track1_lfw_plan(t1_root, seed=args.seed)
    t2_plan = None
    if args.track2_root is not None and args.track2_root.is_dir():
        t2_root = maybe_extract_nested_zip(args.track2_root.resolve(), extract_tmp, "track2_masked")
        unmasked_ref = collect_identities_from_tree(t1_root, max_images_per_id=12)
        t2_plan = build_track2_masked_plan(t2_root, unmasked_reference=unmasked_ref, seed=args.seed)

    search_roots = [d.resolve() for d in args.extra_search_dir] + ([Path("/kaggle/input")] if Path("/kaggle/input").is_dir() else [])
    wsp_patch_ids = list(args.wsp_patch)
    if not wsp_patch_ids and args.wsp_research_zip is not None and args.wsp_research_zip.exists() and args.katkam_dev_cal_zip is not None:
        if args.wsp_research_zip.is_file() and args.wsp_research_zip.suffix.lower() == ".zip":
            with zipfile.ZipFile(args.wsp_research_zip, "r") as wzf:
                patch_keys = list(json.loads(wzf.read("patches.json").decode("utf-8")).keys())
        else:
            pjson = args.wsp_research_zip if args.wsp_research_zip.is_file() else next(iter(args.wsp_research_zip.rglob("patches.json")), None)
            patch_keys = list(json.loads(pjson.read_text(encoding="utf-8")).keys()) if pjson is not None and pjson.is_file() else []
        wsp_patch_ids = discover_top_wsp_patches(args.katkam_dev_cal_zip, patch_keys, top_k=args.wsp_top_k)
        if wsp_patch_ids:
            print(f"Auto-discovered Stage-1 WSP candidates: {wsp_patch_ids}", flush=True)

    specs, yunet_path = build_model_registry(
        work_dir,
        search_roots,
        wsp_research_zip=args.wsp_research_zip,
        wsp_patch_ids=wsp_patch_ids,
    )
    print(f"Registered {len(specs)} model entries across cohorts.", flush=True)

    t1_npz = work_dir / "track1_tensors.npz"
    t1_mat = materialize_image_tensors(t1_plan, yunet_onnx=yunet_path, out_npz=t1_npz)
    print("Track 1 tensors:", t1_mat, flush=True)
    t2_npz = None
    if t2_plan is not None:
        t2_npz = work_dir / "track2_tensors.npz"
        t2_mat = materialize_image_tensors(t2_plan, yunet_onnx=yunet_path, out_npz=t2_npz)
        print("Track 2 tensors:", t2_mat, flush=True)

    # Dual-GPU parallel extraction queue
    num_gpus = max(1, torch.cuda.device_count())
    gpu_q: queue.Queue[int] = queue.Queue()
    for g in range(min(2, num_gpus)):
        gpu_q.put(g)

    emb_dir = work_dir / "worker_outputs"
    emb_dir.mkdir(parents=True, exist_ok=True)
    errors: list[dict[str, str]] = []

    def _dispatch(spec: dict[str, Any]) -> str:
        gpu_id = gpu_q.get()
        try:
            _run_subprocess_extract(spec, gpu_id, t1_npz, t2_npz, emb_dir)
            return spec["name"]
        finally:
            gpu_q.put(gpu_id)

    with ThreadPoolExecutor(max_workers=min(2, num_gpus)) as pool:
        futs = {pool.submit(_dispatch, sp): sp["name"] for sp in specs}
        for fut in as_completed(futs):
            nm = futs[fut]
            try:
                fut.result()
            except Exception as exc:
                errors.append({"model": nm, "stage": "extract", "error": str(exc)})
                print(f"[ERR] {nm}: {exc}", flush=True)

    # Sequential isolated latency pass on GPU 0 (avoids dual-GPU contention)
    lat_by_name: dict[str, dict[str, Any]] = {}
    for sp in specs:
        if any(e["model"] == sp["name"] for e in errors):
            continue
        try:
            lat_by_name[sp["name"]] = _run_isolated_latency(sp, emb_dir)
        except Exception as exc:
            errors.append({"model": sp["name"], "stage": "latency", "error": str(exc)})

    def _score_track(plan: dict[str, Any], suffix: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        embs_cache: dict[str, np.ndarray] = {}
        for sp in specs:
            nm = sp["name"]
            ep = emb_dir / f"{nm}__{suffix}.npy"
            mp = emb_dir / f"{nm}__meta.json"
            if not ep.is_file() or not mp.is_file():
                continue
            embs = np.load(ep)
            embs_cache[nm] = embs
            meta = json.loads(mp.read_text(encoding="utf-8"))
            m = evaluate_track_embeddings(embs, plan, target_fpir=args.target_fpir)
            lat = lat_by_name.get(nm, {})
            gpu_m = lat.get("gpu", {})
            cpu_m = lat.get("cpu", {})
            rows.append({
                "model": nm,
                "cohort": sp["cohort"],
                "family": sp["family"],
                "embedding_dim": sp["embedding_dim"],
                "size_mb": sp["size_mb"],
                "preprocess": sp["preprocess"],
                "image_variant": sp["image_variant"],
                "deployment_eligibility": sp["deployment_eligibility"],
                "notes": sp["notes"],
                "active_providers": meta.get("active_providers", []),
                "cpu_fallback": meta.get("cpu_fallback", False),
                "gpu_p50_ms": gpu_m.get("p50_ms"),
                "gpu_p95_ms": gpu_m.get("p95_ms"),
                "throughput_b32_ips": gpu_m.get("throughput_b32_ips"),
                "gpu_vram_mb": gpu_m.get("vram_allocated_mb"),
                "cpu_p50_ms": cpu_m.get("p50_ms"),
                **m,
            })

        # Add Deployed K2-FRS Dual Fusion (0.60 * MobileFaceNet + 0.40 * SFace), with honest proxy fallback if local mobilefacenet_w600k.onnx is not attached
        mbf_key = "MobileFaceNet_w600k_Deployed" if "MobileFaceNet_w600k_Deployed" in embs_cache else ("InsightFace_MobileFaceNet_sc" if "InsightFace_MobileFaceNet_sc" in embs_cache else None)
        if mbf_key is not None and "SFace_FP32_OpenCVZoo" in embs_cache:
            is_exact_deployed = (mbf_key == "MobileFaceNet_w600k_Deployed")
            fused_m = evaluate_dual_fusion(
                embs_cache[mbf_key],
                embs_cache["SFace_FP32_OpenCVZoo"],
                plan,
                w_primary=0.60,
                w_secondary=0.40,
                target_fpir=args.target_fpir,
            )
            l_mbf = lat_by_name.get(mbf_key, {}).get("gpu", {})
            l_sf = lat_by_name.get("SFace_FP32_OpenCVZoo", {}).get("gpu", {})
            rows.append({
                "model": "K2FRS_Dual_Fusion_Deployed" if is_exact_deployed else "K2FRS_Dual_Fusion_Proxy_MBFsc",
                "cohort": "D_Deployed_K2FRS",
                "family": "K2-FRS Deployed Fusion (0.60*MBF + 0.40*SFace)" if is_exact_deployed else "K2-FRS Proxy Fusion (0.60*MBF_sc + 0.40*SFace)",
                "embedding_dim": 640,
                "size_mb": round(12.99 + 36.90, 2),
                "preprocess": "rgb_norm+rgb255",
                "image_variant": "aligned",
                "deployment_eligibility": "Production App Baseline (Fusion 0.60/0.40)" if is_exact_deployed else "Proxy Baseline (buffalo_sc MBF + SFace)",
                "notes": "on_device_vision_service.dart fusion_dual weights" if is_exact_deployed else "Fallback using buffalo_sc w600k_mbf.onnx",
                "active_providers": ["CUDAExecutionProvider"],
                "cpu_fallback": False,
                "gpu_p50_ms": round(float(l_mbf.get("p50_ms", 0.0) + l_sf.get("p50_ms", 0.0)), 4),
                "gpu_p95_ms": round(float(l_mbf.get("p95_ms", 0.0) + l_sf.get("p95_ms", 0.0)), 4),
                "gpu_vram_mb": max(float(l_mbf.get("vram_allocated_mb", 0.0)), float(l_sf.get("vram_allocated_mb", 0.0))),
                **fused_m,
            })
        return rows

    results_root = work_dir / "benchmark_outputs"
    results_root.mkdir(parents=True, exist_ok=True)
    t1_rows = _score_track(t1_plan, "track1")
    t1_table = _save_track_outputs(t1_rows, t1_plan, results_root / "track1_lfw_unmasked", "track1_lfw_unmasked")
    t2_table: list[dict[str, Any]] = []
    if t2_plan is not None:
        t2_rows = _score_track(t2_plan, "track2")
        t2_table = _save_track_outputs(t2_rows, t2_plan, results_root / "track2_lfw_masked", "track2_lfw_masked")

        # Separate cross-track mask degradation summary (without mixing rankings)
        by_m2 = {r["Model"]: r for r in t2_table}
        cross_rows: list[dict[str, Any]] = []
        with (results_root / "cross_track_mask_robustness.csv").open("w", newline="", encoding="utf-8") as fh:
            cols = ["Model", "Cohort", "Track1_Top1_%", "Track2_Masked_Top1_%", "Top1_Drop_pts", "Track1_TAR@1%_%", "Track2_TAR@1%_%", "Track1_FNIR_%", "Track2_FNIR_%"]
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for r1 in t1_table:
                r2 = by_m2.get(r1["Model"])
                if not r2:
                    continue
                crow = {
                    "Model": r1["Model"],
                    "Cohort": r1["Cohort"],
                    "Track1_Top1_%": r1["Centroid_Top1_%"],
                    "Track2_Masked_Top1_%": r2["Centroid_Top1_%"],
                    "Top1_Drop_pts": round(r1["Centroid_Top1_%"] - r2["Centroid_Top1_%"], 2),
                    "Track1_TAR@1%_%": r1["TAR@1%_%"],
                    "Track2_TAR@1%_%": r2["TAR@1%_%"],
                    "Track1_FNIR_%": r1["TEST_FNIR_%"],
                    "Track2_FNIR_%": r2["TEST_FNIR_%"],
                }
                w.writerow(crow)
                cross_rows.append(crow)
        generate_cross_track_report(cross_rows, results_root)

    (results_root / "errors.json").write_text(json.dumps(errors, indent=2), encoding="utf-8")
    bundle_zip = work_dir / "dual_gpu_benchmark_bundle.zip"
    with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(results_root.rglob("*")):
            if f.is_file():
                zf.write(f, f.relative_to(results_root))
    print(f"Benchmark complete! Outputs packaged in {bundle_zip} (errors={len(errors)})", flush=True)


if __name__ == "__main__":
    main()
