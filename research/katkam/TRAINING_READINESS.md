# KATKAM GPU Training-Readiness Preflight

> **Status:** Code & preflight verified locally on CPU (`PyTorch 2.14.1+cpu`, no CUDA GPU on this host). **Models are NOT trained yet** (`production_approved: false`). Original `research/k2_ufin/` checkpoints, thresholds, and results are preserved untouched.

## 1. Measured Model Specifications (`preflight_report.py`)

Measured on Windows 11 CPython 3.12.10 (`torch.set_num_threads(2)`, input `[1, 3, 112, 112]` FP32).
*MACs/FLOPs are analytical `Conv2d + Linear` estimates (FFT/CDC overhead excluded).*

| Model | Trainable Params | Est. MACs (M) | Est. FLOPs (M) | FP32 Weights (MB) | Est. AdamW Ckpt (MB) | CPU p50 / p95 (ms) | Est. T4 GPU-hrs (30 ep, ~50k imgs)* |
| --- | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| `katkam_recognition_256d` | 4,711,776 | 582.22 | 1,164.44 | 17.97 | 53.92 | 27.90 / 29.08 | ~1.5–2.5 hrs |
| `b6_hard_shared_256d` | 2,638,659 | 357.85 | 715.70 | 10.07 | 30.20 | 16.95 / 18.26 | ~1.0–1.8 hrs |
| `b7_mmoe_256d` | 1,247,948 | 318.77 | 637.53 | 4.76 | 14.28 | 17.36 / 17.99 | ~1.0–1.6 hrs |
| `b8_ple_256d` | 564,300 | 84.27 | 168.55 | 2.15 | 6.46 | 5.54 / 6.21 | ~0.6–1.0 hrs |
| `b9_prime_dense_256d` | 2,593,676 | 493.11 | 986.22 | 9.89 | 29.68 | 37.28 / 45.85 | ~1.5–2.5 hrs |
| `b10_prime_sparse_top2_256d` | 2,593,676 | 493.11 | 986.22 | 9.89 | 29.68 | 32.72 / 36.68 | ~1.4–2.4 hrs |

*\*Order-of-magnitude planning estimates for a single Kaggle T4 GPU (AMP FP16, `batch_size=64`), NOT measured GPU timings. Add ~25–40% if running SFace ONNX teacher distillation on CPU or FP32 PCGrad.*

## 2. Controlled Equal-Budget Training Order
1. Preserve original `k2_ufin` baseline checkpoints (`run3_scratch_ep16`, `run3_distilled_ep15`) unchanged as reference.
2. `katkam_recognition_256d` (single-task control).
3. Multi-task controls: `hard_shared` (`B6`), `mmoe` (`B7`), `ple` (`B8`).
4. Unified candidate: `prime` dense (`B9`), `prime` sparse top-2 (`B10`), then ablations (`--use-counterfactual-utility`, `--use-pcgrad` in FP32).

Every run uses identical licensed data, `protocol_manifest.json`, `epochs=30`, `warmup_epochs=10`, `batch_size=64`, `lr=1e-3`, `weight_decay=5e-4`, `seed=42`, `val_protocol=identity_disjoint`, and `max_val_samples=2048` (chunked `[128, M]` streaming validation).

## 3. Checkpoint Contract (`.pt`, `weights_only=True` safe)
Every saved checkpoint contains:
- `model_family`: `"katkam"`
- `architecture`, `embedding_dim`, `val_protocol` (`"identity_disjoint"`)
- `routing_mode` (`"batch"` | `"per_image"`), `sparse_prime` (`bool`), `sparse_top_k` (`int`)
- `use_counterfactual_utility`, `use_pcgrad`, `epoch`, `global_step`, `best_val_metric`
- `model`, `arcface`, `optimizer`, `scheduler`, `scaler`
- `evolve_masks` (serialized RigL binary masks when `rigl_sparsity > 0`, required on `--resume`)
- `teacher_sha256`, `param_count`, `production_approved: False`

## 4. ONNX Export Modes (`export_onnx.py`)
- `--export-mode dense`: Dynamic batch axis (`[B, 3, 112, 112]`), verified against PyTorch at batch sizes `[1, 2, 4]`.
- `--export-mode masked_dense_routed` (`sparse` accepted as deprecated alias): Static batch-1 graph (`[1, 3, 112, 112]`), `dynamic_batch_supported: false`, **`true_sparse_skipping: false`**, **`execution_semantics: "masked_dense_all_experts_evaluated"`** (evaluates all experts and multiplies unselected outputs by 0 — NOT hardware sparse expert skipping). Preserves checkpoint `routing_mode`, `sparse_top_k`, and `val_protocol`.

## 5. Authoritative Dataset & Evaluation Guarantees
- `prepare_dataset.py` builds `protocol_manifest.json` (`version: 2.0`), **excluding ALL occurrences of exact cross-identity SHA-256 collisions** (opaque hashes written to `--collision-report`), splitting identities into 4 disjoint partitions (`train`, `dev`, `calibration`, `sealed_eval`), enforcing disjoint `enrolled` vs `unknown` identities inside `calibration` and `sealed_eval`, and **never fabricating `capture_session` metadata** (`null` / `capture_session_source: "unspecified"` unless real metadata is supplied via `--session-map-jsonl`).
- `train.py --protocol-manifest ...` loads **exclusively `train` and `dev`**, verifies every image SHA-256, and never reads `calibration` or `sealed_eval`.
- `evaluate_checkpoint.py` calibrates $\tau$ strictly on `calibration` max-over-roster unknown similarities and reports Top-1, EER, TAR@1e-2, TAR@1e-3, FPIR, FNIR, wrong-ID acceptance, and cluster-aware FPIR 95% CIs on `sealed_eval`.
- `kaggle_katkam_train.ipynb` runs a **1-epoch CUDA pilot for `katkam recognition`** first and gates the 8-run controlled lineup (including **both teacher-free and SFace-distilled controls**) behind `RUN_FULL_SUITE = False`.

## 5. GENESIS Safety Boundary
GENESIS (`research/katkam/genesis/runner.py`) refuses untrusted families outside `{"recognition", "hard_shared", "mmoe", "ple", "prime"}`, refuses evaluator scripts outside `trusted_evaluator_dir` when specified, verifies optional `expected_evaluator_sha256`, enforces subprocess timeouts with `terminate()` → `kill()`, and records parent-measured wall time. It does **not** execute unrestricted candidate code.

## 6. Exact Launch Instructions
Open [kaggle_katkam_train.ipynb](kaggle_katkam_train.ipynb) on Kaggle with a GPU accelerator enabled (`T4 x2` / `P100` / `A100`), point `DATA_DIR` to your licensed `<identity>/<image>` dataset, verify `TEACHER_SHA256`, and execute cells 1–6 sequentially.

## 7. Known Pre-Training Limitations
- `--use-pcgrad` currently requires FP32 (fails closed under CUDA AMP rather than silently dropping PCGrad or regularization objectives).
- `prime/router.py` and `prime/model.py` emit PyTorch legacy TorchScript `TracerWarning` only in sparse `per_image` tracing; static batch-1 export is verified.
- Real unseen-identity accuracy (TAR/EER/FPIR/FNIR) cannot be reported until CUDA training completes on licensed datasets.
