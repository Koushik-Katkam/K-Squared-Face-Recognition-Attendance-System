# Model Card — `K2-UFIN-StageB-run3_scratch` (`B0`)

- **Role:** Frozen teacher-free research baseline (`B0`)
- **Production approved:** `false`
- **Architecture:** `K2-UFIN Stage B` (128-D, 4,618,947 trainable params; 5,002,947 with 3,000-class ArcFace head)
- **Embedding contract:** `112×112` aligned RGB `(rgb / 127.5) - 1.0` → `(B, 128)` L2-normalized embedding, `(B, 1)` quality (untrained), `(B, 2)` PAD logits (untrained)
- **Teacher distillation:** `false`

## Artifact Integrity
| File | Bytes | SHA-256 |
|---|---:|---|
| `run3_scratch/k2_ufin_stage_b_128d.onnx` | `18,433,786` | `05ce0aad3c4f65e7dba3d4b38cc80ea674ec73cb573b58e5a35c23ed539dae50` |
| `run3_scratch/k2_ufin_stage_b_best.pt` | `59,204,389` | `3b9a3448c1c38c94a84721d2d4cafef721a55356f946c64d46193ec6cb942567` |
| `run3_scratch/k2_ufin_stage_b_final.pt` | `59,205,043` | `603020bec8351e7b37b0afa2a914b1440000d4f8fc85393afc095f24b6c682c4` |

- **PT/ONNX parity (3 inputs):** max abs error by head = `[1.527e-07, 0.0, 5.215e-08]`
- **Local archive:** `k2_ufin_run3_bundle.zip` (untracked)

## Training Summary
- **Hardware:** `Tesla T4`, CUDA AMP (`true`), peak VRAM `1,480.55 MB`
- **Epochs completed:** `23` (best score `86.4626`)
- **Dataset:** `3,000` identities (`2,647` `casia-webface`, `353` `vggface2_train`), `50,610` train / `13,336` val crops (`0` exact/near duplicates within prepared manifest)
- **Supervised auxiliary labels:** `train_pad_annotated=0`, `train_qual_annotated=0`, `val_pad_annotated=0`, `val_qual_annotated=0`
- **Last epoch (ep 23, same-ID val):** `train_acc=96.28%`, `val_acc=71.85%`, `eer=13.94%`, `tar@1%=63.87%`, `tar@0.1%=47.87%`

## Holdout Benchmark (`holdout_benchmark.json`, 250 IDs / 5,778 images / 8,334,221 pairs)
| Metric | Value | Notes |
|---|---:|---|
| Centroid Top-1 | `90.90%` | Closed-set ranking, no rejection |
| Nearest-Neighbor Top-1 | `88.96%` | Closed-set ranking, no rejection |
| EER | `9.31%` | Pairwise verification |
| TAR @ FAR 1% | `77.96%` | Pairwise verification |
| TAR @ FAR 0.1% | `63.97%` | Pairwise verification |
| FPIR @ pairwise FAR 1% thresh | `85.85%` | Unusable — pairwise threshold misapplied to max over 175 centroids |
| CPU latency p50 / p95 | `16.53 ms / 18.35 ms` | Recorded in `holdout_benchmark.json` (not mobile ARM64) |
| Mean genuine / impostor / margin | `0.5148 / 0.0206 / 0.4942` | Cosine similarity |

## Limitations & Risks
- Cross-source real-person overlap between CASIA-WebFace and VGGFace2 is unverified.
- PAD and quality heads are untrained and must remain disabled in any safety check.
- Reference `SFace (OpenCV Zoo)` on the identical holdout achieves `96.73%` Top-1 / `5.85%` EER / `87.86%` TAR@FAR 0.1%.
