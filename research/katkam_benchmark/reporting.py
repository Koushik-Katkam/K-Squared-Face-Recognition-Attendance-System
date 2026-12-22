"""
Markdown leaderboards, Matplotlib charts, and Stage-1 DEV/CAL WSP auto-discovery
for the K² Dual-GPU Benchmark Pipeline.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any
import zipfile


def discover_top_wsp_patches(
    dev_cal_source: Path | None,
    patch_keys: set[str] | list[str],
    *,
    top_k: int = 3,
) -> list[str]:
    """
    Auto-discover top Cohort E WSP candidate patch IDs from a Stage-1 Katkam_DEV_CAL
    output archive or directory, matching only verified keys in `patches.json`.
    """
    if dev_cal_source is None or not dev_cal_source.exists() or not patch_keys:
        return []
    valid_keys = set(patch_keys)
    scored: dict[str, tuple[float, float, float]] = {}

    def _consume_csv_text(text: str) -> None:
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            kind = (row.get("kind") or "").strip().lower()
            # When Stage-1 comparison.csv tags row kinds, ignore random/control ablations
            # and select verified target WSP edits only.
            if kind and kind != "target":
                continue
            pid = (
                row.get("patch_id")
                or row.get("patch")
                or row.get("candidate")
                or row.get("model")
                or row.get("name")
                or ""
            ).strip()
            if pid not in valid_keys:
                continue
            tar = _safe_float(
                row.get("open_tar_1e2")
                or row.get("tar_1e2")
                or row.get("tar1")
                or row.get("tar@1%")
                or row.get("cal_tar")
                or row.get("dev_tar"),
                default=0.0,
            )
            top1 = _safe_float(
                row.get("closed_top1")
                or row.get("top1")
                or row.get("centroid_top1")
                or row.get("dev_top1"),
                default=0.0,
            )
            eer = _safe_float(row.get("eer") or row.get("dev_eer"), default=1.0)
            prev = scored.get(pid)
            score_tuple = (tar, top1, -eer)
            if prev is None or score_tuple > prev:
                scored[pid] = score_tuple

    if dev_cal_source.is_file() and dev_cal_source.suffix.lower() == ".zip":
        with zipfile.ZipFile(dev_cal_source, "r") as zf:
            for info in zf.infolist():
                if not info.is_dir() and info.filename.lower().endswith(".csv"):
                    _consume_csv_text(zf.read(info).decode("utf-8", errors="ignore"))
    elif dev_cal_source.is_dir():
        for csv_path in sorted(dev_cal_source.rglob("*.csv")):
            _consume_csv_text(csv_path.read_text(encoding="utf-8", errors="ignore"))

    ordered = sorted(scored.items(), key=lambda kv: kv[1], reverse=True)
    return [pid for pid, _ in ordered[:top_k]]


def _safe_float(val: Any, *, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _md_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for r in rows:
        lines.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(lines)


def generate_track_report(
    table_rows: list[dict[str, Any]],
    ranked_full: list[dict[str, Any]],
    plan: dict[str, Any],
    out_dir: Path,
    track_label: str,
) -> dict[str, Path]:
    """Write separate per-track Markdown leaderboards and diagnostic charts."""
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, Path] = {}

    md_path = out_dir / f"{track_label}_leaderboards.md"
    sections: list[str] = [
        f"# Benchmark Leaderboards — `{track_label}`",
        "",
        f"- **Dataset / Track:** `{plan.get('track', track_label)}` (gallery_domain={plan.get('gallery_domain', 'unmasked')})",
        f"- **Partition Counts:** Enrolled IDs={plan.get('num_enrolled_ids', 'n/a')}, "
        f"CAL Unknown IDs={plan.get('num_cal_unknown_ids', 'n/a')}, "
        f"TEST Unknown IDs={plan.get('num_test_unknown_ids', 'n/a')}",
        f"- **Total Images Evaluated:** `{len(plan.get('samples', []))}`",
        "- **Rule:** Production eligibility is tracked separately from non-commercial research weights.",
        "",
    ]

    # 1. Overall Ranking
    sections.append("## 1. Overall Accuracy & Open-Set Leaderboard")
    sections.append(
        _md_table(
            [
                "Rank", "Model", "Cohort", "Eligibility", "Top-1 %", "EER %",
                "TAR@1% %", "TEST FPIR % [95% CI]", "TEST FNIR %", "Wrong-ID %",
                "GPU p50 ms", "VRAM MB",
            ],
            [
                [
                    r["Rank"],
                    r["Model"],
                    r["Cohort"],
                    r["Deployment_Eligibility"],
                    r["Centroid_Top1_%"],
                    r["EER_%"],
                    r["TAR@1%_%"],
                    f"{r['TEST_FPIR_%']} [{r['FPIR_95CI_Low_%']}, {r['FPIR_95CI_High_%']}]",
                    r["TEST_FNIR_%"],
                    r["Wrong_ID_%"],
                    r["GPU_p50_ms"],
                    r["GPU_VRAM_MB"],
                ]
                for r in table_rows
            ],
        )
    )
    sections.append("")

    # 2. Production-Eligible Candidates Only
    prod_rows = [
        r for r in table_rows
        if "Commercial OK" in str(r["Deployment_Eligibility"])
        or "Production App Baseline" in str(r["Deployment_Eligibility"])
        or "Apache" in str(r["Deployment_Eligibility"])
        or "Internal" in str(r["Deployment_Eligibility"])
    ]
    if prod_rows:
        sections.append("## 2. Deployment-Eligible Models (Excluding Non-Commercial InsightFace Weights)")
        sections.append(
            _md_table(
                ["Track Rank", "Model", "Eligibility", "Top-1 %", "EER %", "TAR@1% %", "TEST FPIR %", "TEST FNIR %"],
                [
                    [
                        r["Rank"], r["Model"], r["Deployment_Eligibility"],
                        r["Centroid_Top1_%"], r["EER_%"], r["TAR@1%_%"],
                        r["TEST_FPIR_%"], r["TEST_FNIR_%"],
                    ]
                    for r in prod_rows
                ],
            )
        )
        sections.append("")

    # 3. K² Progression Summary
    by_name = {r["Model"]: r for r in table_rows}
    prog_candidates = [
        "SFace_FP32_OpenCVZoo",
        "MobileFaceNet_w600k_Deployed",
        "K2FRS_Dual_Fusion_Deployed",
        "K2UFIN_Run3_Scratch",
        "K2UFIN_Run3_Distilled",
        "K2UFIN_v2_VGG480",
        "K2UFIN_v2_LFW_Distilled",
        "KATKAM_recognition_teacher_free__last",
        "KATKAM_recognition_distilled__last",
        "KATKAM_mmoe_distilled__last",
        "KATKAM_ple_distilled__last",
        "KATKAM_prime_dense_distilled__last",
        "KATKAM_prime_masked_routed_distilled__last",
    ]
    prog_rows = [by_name[m] for m in prog_candidates if m in by_name]
    prog_rows.extend([r for r in table_rows if r["Cohort"] == "E_Katkam_WSP"])
    if prog_rows:
        sections.append("## 3. K² Progression (SFace → K²-UFIN → KATKAM → Deployed Fusion → WSP)")
        sections.append(
            _md_table(
                ["Model", "Cohort", "Dim", "Top-1 %", "EER %", "TAR@1% %", "TEST FNIR %", "GPU p50 ms", "Notes"],
                [
                    [
                        r["Model"], r["Cohort"], r["Dim"], r["Centroid_Top1_%"],
                        r["EER_%"], r["TAR@1%_%"], r["TEST_FNIR_%"], r["GPU_p50_ms"], r["Notes"],
                    ]
                    for r in prog_rows
                ],
            )
        )
        sections.append("")

    # 4. KATKAM best.pt vs last.pt & Ablations
    katkam_rows = [r for r in table_rows if str(r["Cohort"]).startswith("C_Present_KATKAM")]
    if katkam_rows:
        sections.append("## 4. KATKAM Checkpoint (`best` vs `last`), Alignment & Routing Ablations")
        sections.append(
            _md_table(
                ["Model", "Image Variant", "Top-1 %", "EER %", "TAR@1% %", "TEST FPIR %", "TEST FNIR %", "Notes"],
                [
                    [
                        r["Model"], r["Image_Variant"], r["Centroid_Top1_%"], r["EER_%"],
                        r["TAR@1%_%"], r["TEST_FPIR_%"], r["TEST_FNIR_%"], r["Notes"],
                    ]
                    for r in katkam_rows
                ],
            )
        )
        sections.append("")

    md_path.write_text("\n".join(sections), encoding="utf-8")
    artifacts["markdown"] = md_path

    # Diagnostic Chart (lazy matplotlib so headless/minimal environments do not crash)
    chart_path = out_dir / f"{track_label}_roc_and_pareto.png"
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, axes = plt.subplots(1, 3, figsize=(20, 6))

        # Panel 1: Top-15 models horizontal bar (Centroid Top-1 %)
        top_n = table_rows[:15][::-1]
        axes[0].barh([r["Model"] for r in top_n], [r["Centroid_Top1_%"] for r in top_n], color="#2563eb")
        axes[0].set_title(f"{track_label}: Top-15 Closed-Set Centroid Top-1 (%)")
        axes[0].set_xlabel("Centroid Top-1 (%)")
        axes[0].grid(axis="x", alpha=0.3)

        # Panel 2: Pareto (GPU Latency p50 ms vs EER %)
        pareto_rows = [r for r in table_rows if str(r["GPU_p50_ms"]) != ""]
        if pareto_rows:
            xs = [float(r["GPU_p50_ms"]) for r in pareto_rows]
            ys = [float(r["EER_%"]) for r in pareto_rows]
            axes[1].scatter(xs, ys, c="#dc2626", alpha=0.8)
            for r in pareto_rows[:10]:
                axes[1].annotate(
                    r["Model"].replace("KATKAM_", "K_"),
                    (float(r["GPU_p50_ms"]), float(r["EER_%"])),
                    fontsize=7,
                    xytext=(3, 3),
                    textcoords="offset points",
                )
        axes[1].set_title(f"{track_label}: GPU Latency vs EER (%)")
        axes[1].set_xlabel("GPU p50 Latency (ms, Batch 1)")
        axes[1].set_ylabel("EER (%) — Lower is better")
        axes[1].grid(alpha=0.3)

        # Panel 3: ROC Curves (Top-8 models with roc_curve data)
        plotted_roc = 0
        for r in ranked_full[:8]:
            roc = r.get("roc_curve") or {}
            fpr = roc.get("fpr")
            tpr = roc.get("tpr")
            if fpr and tpr:
                axes[2].semilogx(
                    [max(float(x), 1e-4) for x in fpr],
                    [float(y) * 100.0 for y in tpr],
                    label=f"{r['model'][:24]} ({r['tar_1e2'] * 100:.1f}%)",
                )
                plotted_roc += 1
        axes[2].set_title(f"{track_label}: Pairwise Verification ROC")
        axes[2].set_xlabel("False Accept Rate (log scale)")
        axes[2].set_ylabel("True Accept Rate (%)")
        axes[2].set_xlim(1e-4, 1.0)
        axes[2].set_ylim(0, 102)
        if plotted_roc > 0:
            axes[2].legend(fontsize=7, loc="lower right")
        axes[2].grid(alpha=0.3)

        plt.tight_layout()
        fig.savefig(chart_path, dpi=150)
        plt.close(fig)
        artifacts["chart"] = chart_path
    except Exception:
        pass

    return artifacts


def generate_cross_track_report(
    cross_rows: list[dict[str, Any]],
    out_dir: Path,
) -> dict[str, Path]:
    """Write separate Cross-Track Mask Robustness Markdown + chart (never mixes track rankings)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, Path] = {}
    if not cross_rows:
        return artifacts

    md_path = out_dir / "cross_track_mask_robustness.md"
    lines = [
        "# Cross-Track Mask Occlusion Robustness (Track 1 Unmasked vs Track 2 Masked)",
        "",
        "> Track 1 and Track 2 rankings remain strictly separated. This table measures accuracy/FNIR shift under surgical mask occlusion.",
        "",
        _md_table(
            ["Model", "Cohort", "Track 1 Top-1 %", "Track 2 Masked Top-1 %", "Drop (pts)", "Track 1 TAR@1%", "Track 2 TAR@1%", "Track 1 FNIR %", "Track 2 FNIR %"],
            [
                [
                    r["Model"], r["Cohort"], r["Track1_Top1_%"], r["Track2_Masked_Top1_%"],
                    r["Top1_Drop_pts"], r["Track1_TAR@1%_%"], r["Track2_TAR@1%_%"],
                    r["Track1_FNIR_%"], r["Track2_FNIR_%"],
                ]
                for r in cross_rows
            ],
        ),
        "",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    artifacts["markdown"] = md_path

    chart_path = out_dir / "cross_track_mask_drop.png"
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        top_cross = cross_rows[:16][::-1]
        fig, ax = plt.subplots(figsize=(10, 6))
        ax.barh([r["Model"] for r in top_cross], [r["Top1_Drop_pts"] for r in top_cross], color="#f59e0b")
        ax.axvline(0.0, color="#111827", linewidth=0.8)
        ax.set_title("Masked Occlusion Top-1 Accuracy Drop (Track 1 Unmasked − Track 2 Masked)")
        ax.set_xlabel("Top-1 Accuracy Drop (percentage points; smaller is more robust)")
        ax.grid(axis="x", alpha=0.3)
        plt.tight_layout()
        fig.savefig(chart_path, dpi=150)
        plt.close(fig)
        artifacts["chart"] = chart_path
    except Exception:
        pass

    return artifacts
