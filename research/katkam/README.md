# KATKAM — Experimental Multi-Specialist Neural Network Family

`research/katkam/` is a brand-new, standalone experimental neural network family built from [K2_UFIN_Complete_Research_Blueprint.md](../../K2_UFIN_Complete_Research_Blueprint.md), completely separate from the preserved `research/k2_ufin/` baseline.

> **Status:** Complete architecture, training, sparse evolution, bounded search, ONNX export, and benchmarking code implemented. **Not trained yet** (`production_approved: false`). This workstation is CPU-only (`PyTorch 2.14.1+cpu`), so full-scale training runs on Kaggle/cloud CUDA GPUs (`T4 x2` / `A100`) with licensed, identity-disjoint datasets.

## Module Architecture

| Package | Role | Blueprint ID |
|---|---|---|
| `katkam/blocks.py` | InvertedResidual, CentralDifferenceConv2d (CDC), SqueezeExcite, ConvBNAct, safe L2 norm | Core |
| `katkam/specialists/detector.py` | Multiscale P3/P4/P5 FPN detector + 5-landmark head (`nano`/`small`/`base`) | `KATKAM-A` |
| `katkam/specialists/landmarks.py` | Standalone ROI 5-landmark refinement + uncertainty (`log_var`) | `L` / `B5` |
| `katkam/specialists/recognition.py` | Deep inverted-residual + SE + GDC/GAP (`128/256/512-D`), ArcFace, Gram distillation | `R` / `B5` |
| `katkam/specialists/quality.py` | Multi-signal quality head (overall, blur, pose, occlusion, exposure) | `Q` / `B5` |
| `katkam/specialists/pad.py` | Dual-stream CDC spatial texture + 2D FFT log-magnitude frequency PAD specialist | `P` / `B5` |
| `katkam/specialists/temporal.py` | Causal dilated 1D conv over short authorized capture sequences | `T` / `B5` |
| `katkam/baselines/hard_shared.py` | Single shared ROI backbone control | `B6` |
| `katkam/baselines/mmoe.py` | Multi-gate Mixture-of-Experts control | `B7` |
| `katkam/baselines/ple.py` | Progressive Layered Extraction control | `B8` |
| `katkam/prime/` | Private towers + heterogeneous shared experts (`texture`/`geometry`/`semantic`) + counterfactual utility $\Delta_{tj}(x)$ + genuinely sparse top-$k$ execution + mandatory PAD safety expert + PCGrad + gradient cosine monitor $\rho_{ij}$ | `B9` / `B10` |
| `katkam/evolve/` | RigL dynamic sparse mask scheduler (fixed nonzero budget), route latency/memory budgets, cross-route embedding compatibility verifier | `B11` |
| `katkam/genesis/` | Typed config search space, parameter-capped builder, synthetic compute-credit scheduler with kill switch, SHA-256 JSONL lineage ledger, bounded runner | `B12` |
| `katkam/train.py` | Full CUDA AMP training pipeline (resume, margin warmup, SHA-256-verified teacher distillation, optional RigL, strict fail-closed `--device cuda`) | Train |
| `katkam/export_onnx.py` | Static-route ONNX export + multi-input PT/ONNX parity check + SHA-256 manifest | Export |
| `katkam/benchmark.py` | Real parameter counts + cold/warm CPU latency benchmark | Profile |

## Full-Scale Training on Kaggle GPU (`T4 x2`)

```bash
# Train KATKAM-PRIME (256-D, sparse top-2 routing, AMP, SHA-256-verified SFace teacher)
K2_DATASET_BASE_DIR=/kaggle python research/katkam/train.py \
  --family prime \
  --data-dir /kaggle/working/prepared_dataset \
  --output-dir /kaggle/working/katkam_prime_run1 \
  --embedding-dim 256 \
  --epochs 30 --warmup-epochs 10 --batch-size 64 \
  --sparse-prime --sparse-top-k 2 \
  --distill \
  --teacher-onnx /kaggle/working/models/face_recognition_sface_2021dec.onnx \
  --teacher-sha256 0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79 \
  --device cuda
```

## Export Verified ONNX Artifact

```bash
K2_DATASET_BASE_DIR=/kaggle python research/katkam/export_onnx.py \
  --family prime \
  --checkpoint /kaggle/working/katkam_prime_run1/katkam_prime_best.pt \
  --output-dir /kaggle/working/katkam_prime_export \
  --embedding-dim 256
```

## Safety & Governance Rules
- `research/k2_ufin/` is untouched.
- Never train on raw student rosters or unconsented photos.
- Every manifest defaults to `production_approved: false`; promotion requires independent unseen-identity evaluation via `research/k2_ufin/evaluation/` and human sign-off.
