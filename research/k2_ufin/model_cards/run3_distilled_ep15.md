# Model Card — `K2-UFIN-StageB-run3_distilled` (`B1`)

- **Role:** Frozen SFace-distilled research baseline (`B1`, preferred anchor)
- **Production approved:** `false`
- **Architecture:** `K2-UFIN Stage B` (128-D, 4,618,947 trainable params; 5,002,947 with 3,000-class ArcFace head)
- **Embedding contract:** `112×112` aligned RGB `(rgb / 127.5) - 1.0` → `(B, 128)` L2-normalized embedding, `(B, 1)` quality (untrained), `(B, 2)` PAD logits (untrained)
- **Teacher distillation:** `true` — relational Gram MSE (`0.3` weight), frozen SFace teacher SHA-256 `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79`, input range `rgb255`

## Artifact Integrity
| File | Bytes | SHA-256 |
|---|---:|---|
| `run3_distilled/k2_ufin_stage_b_128d.onnx` | `18,433,786` | `6bbade5e931f9ff85ab62a00d30d98f3ee7a80fa5f9bb3e116195abb935a0b4c` |
| `run3_distilled/k2_ufin_stage_b_best.pt` | `59,204,453` | `93d225073f691179812b04741c6f3e1499aa3d3ea11ed17948d2eacd805bdd64` |
| `run3_distilled/k2_ufin_stage_b_final.pt` | `59,205,107` | `66f3dfe3021aff62b897e98d75da2ba9a9a7bce4a35c7c89825da5fbf77d4c98` |

- **PT/ONNX parity (3 inputs):** max abs error by head = `[1.341e-07, 5.960e-08, 1.416e-07]`
- **Local archive:** `k2_ufin_run3_bundle.zip` (untracked)

## Training Summary
- **Hardware:** `Tesla T4`, CUDA AMP (`true`), peak VRAM `1,480.83 MB`
- **Epochs completed:** `22` (best score `86.5755`)
- **Dataset:** `3,000` identities (`2,647` `casia-webface`, `353` `vggface2_train`), `50,610` train / `13,336` val crops (`0` exact/near duplicates within prepared manifest)
- **Supervised auxiliary labels:** `train_pad_annotated=0`, `train_qual_annotated=0`, `val_pad_annotated=0`, `val_qual_annotated=0`
- **Last epoch (ep 22, same-ID val):** `train_acc=96.00%`, `val_acc=72.53%`, `eer=13.87%`, `tar@1%=64.59%`, `tar@0.1%=48.26%`

## Holdout Benchmark (`holdout_benchmark.json`, 250 IDs / 5,778 images / 8,334,221 pairs)
| Metric | Value | Notes |
|---|---:|---|
| Centroid Top-1 | `91.13%` | Closed-set ranking, no rejection |
| Nearest-Neighbor Top-1 | `89.30%` | Closed-set ranking, no rejection |
| EER | `9.19%` | Pairwise verification |
| TAR @ FAR 1% | `78.65%` | Pairwise verification |
| TAR @ FAR 0.1% | `64.96%` | Pairwise verification |
| FPIR @ pairwise FAR 1% thresh | `87.08%` | Unusable — pairwise threshold misapplied to max over 175 centroids |
| CPU latency p50 / p95 | `16.63 ms / 18.11 ms` | Recorded in `holdout_benchmark.json` (not mobile ARM64) |
| Mean genuine / impostor / margin | `0.5169 / 0.0164 / 0.5005` | Cosine similarity |

## Limitations & Risks
- On the larger blueprint Stage B cohort (`228` IDs, `1,277` known / `543` unknown probes), `K2UFIN_distilled` recorded **`58.03%` FNIR** (`741/1,277` known probes missed) vs `InsightFace_MobileFaceNet_sc` **`9.32%` FNIR** (`119/1,277`).
- Distillation transfers teacher biases/errors from SFace; cross-source real-person overlap remains unverified.
- PAD and quality heads are untrained and must remain disabled in any safety check.
