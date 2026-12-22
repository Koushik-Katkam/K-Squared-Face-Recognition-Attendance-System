# K²-UFIN Stage B Model Cards (WP0 Evidence Register)

> **Status:** All models listed here are **research-only** (`production_approved: false`). None are authorized for live classroom attendance decisions.

| Model Card | Role | Training Data | Validation / Holdout Protocol | Top-1 | EER | TAR@FAR 1% | TAR@FAR 0.1% | ONNX SHA-256 (prefix) |
|---|---|---|---|---:|---:|---:|---:|---|
| [run3_scratch_ep16.md](./run3_scratch_ep16.md) | `B0` frozen teacher-free baseline | 3,000 IDs / 50,610 train crops (`CASIA` + `VGGFace2`) | 250-ID / 5,778-img holdout (8,334,221 pairs) | 90.90% | 9.31% | 77.96% | 63.97% | `05ce0aad3c4f65e7` |
| [run3_distilled_ep15.md](./run3_distilled_ep15.md) | `B1` frozen SFace-distilled baseline | 3,000 IDs / 50,610 train crops (`CASIA` + `VGGFace2`) | 250-ID / 5,778-img holdout (8,334,221 pairs) | 91.13% | 9.19% | 78.65% | 64.96% | `6bbade5e931f9ff8` |
| [lfw_distill_ep30.md](./lfw_distill_ep30.md) | Exploratory distilled run (LFW) | 1,563 IDs / 6,962 crops | Same-ID split validation (`val_acc`, NOT unseen-ID) | 40.00% (`val_acc`) | 12.94% | 60.08% | 40.12% | `cf1f300293ec6aeb` |
| [vggface2_480id_ep25.md](./vggface2_480id_ep25.md) | Exploratory run (VGGFace2 480-ID) | 480 IDs / 9,600 crops | Same-ID split validation (`val_acc`, NOT unseen-ID) | 93.49% (`val_acc`) | 4.90% | 88.16% | 75.42% | `adfa2ead535f833e` |

## Shared Caveats Across All Retained Checkpoints
- **Untrained auxiliary heads:** `annotation_coverage` recorded `0` PAD labels and `0` quality labels for Run 3. Do **not** treat quality or PAD outputs as calibrated scores or anti-spoofing defenses.
- **Open-set calibration defect (historical Run 3):** The logged `fpir_at_far_1e2` values (`85.85%`–`99.81%`) came from applying a pairwise threshold to a maximum over many gallery centroids. Use `research/k2_ufin/evaluation/metrics.py` to calibrate open-set thresholds directly on unknown-person search maxima.
- **Artifact storage:** Raw `.pt` and `.onnx` binaries are kept out of git; only JSON metadata, manifests, and SHA-256 digests are tracked here.
