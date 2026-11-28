# K2 FRS — Model Research & Evaluation (`K2-UFIN`)

- **Primary Research Artifact**: [`research/k2_ufin/k2_ufin_stage_b.py`](file:///d:/k%5E2/research/k2_ufin/k2_ufin_stage_b.py)
- **Verification Script**: [`research/k2_ufin/smoke_test_k2_ufin.py`](file:///d:/k%5E2/research/k2_ufin/smoke_test_k2_ufin.py)
- **Checkpoints & Exports**: `research/k2_ufin/checkpoints/k2_ufin_stage_b_final.pt`, `research/k2_ufin/exports/k2_ufin_stage_b_smoke.onnx` (`18,337,831` bytes)

## 1. Architecture & Verified Smoke Test Results

- `K2UFINStageB` implements inverted residual bottlenecks (`InvertedResidual`), Global Depthwise Convolution (GDC), a decoupled early-layer PAD texture branch (`28x28` tap), a quality head, and relational knowledge distillation + ArcFace loss.
- **Verified Smoke Test (`python research/k2_ufin/smoke_test_k2_ufin.py`)**: `7 / 7` checks passed:
  - Parameter count: `4,618,947` (`4.62M`)
  - Forward pass (`batch=4`): embeddings `(4, 128)`, quality `(4, 1)`, PAD logits `(4, 2)`
  - L2 norms: `[1., 1., 1., 0.99999994]`
  - ArcFace loss: `12.4194` (margin `0.20`) -> `21.3190` (margin `0.50`); relational distillation loss: `0.410342`
  - ONNX Runtime batch-6 execution passed on `k2_ufin_stage_b_smoke.onnx`.

## 2. Production Readiness Status

- **Status**: **Research / Experimental Only** (`NOT` promoted to production `RecognizerAdapter` or `model_manifest.json`). Requires held-out KUCET multi-row classroom evaluation (`heldout_kucet`) and SHA-256 manifest approval before any production deployment.
