# 08 — AI, Computer Vision & K²-UFIN Model Readiness Audit

---

## 1. Current Production & Experimental Model Inventory

| Pipeline / Model | Detector | Recognizer | Embedding Dim & Namespace | Provenance & SHA-256 Status | Active Location |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Default Production (OpenCV Zoo)** | `face_detection_yunet_2023mar.onnx` (0.22 MB) | `face_recognition_sface_2021dec.onnx` (36.90 MB) | 128-D (`sface_128d_v1`) | OpenCV Zoo (Apache-2.0); SHA-256 pinned in `detector_adapter.py` & `recognizer_adapter.py` | Backend Worker + Mobile Option 3 |
| **Option 1 (ArcFace MobileFaceNet)** | `scrfd_500m_kps.onnx` (2.41 MB) / ML Kit | `mobilefacenet_w600k.onnx` (12.99 MB) | 512-D (`mobilefacenet_512d_v1`) | InsightFace WebFace600K (**Non-Commercial Research License risk!**); SHA-256 pinned for SCRFD-500M only (`arcface_adapter.py:56`), unverified on MBF? | `backend/models/`, Mobile Option 1 (`w600k`) |
| **Fine-Tuned KUCET SFace** | YuNet / ML Kit | `kucet_frs_sface_finetuned.onnx` (42.88 MB) | 128-D (`kucet_frs_sface_finetuned_v2`) | Kaggle fine-tuned weights; hashes pinned in `recognizer_adapter.py:21-23` (`v1`, `v2`, `v3`) | `backend/models/`, Mobile Fine-Tuned |
| **Unused On-Disk Models** | `scrfd_2.5g_kps.onnx` (3.14 MB) | `kucet_frs_edgeface_finetuned.onnx`, `ghostfacenet_finetuned.onnx`, `kucet_frs_minifasnet_finetuned.onnx` | Various | Present in `backend/models/`, not wired into `VisionWorker` | Dormant local assets |
| **K²-UFIN Stage B (Research Only)** | Decoupled Stage A (planned) | `k2_ufin_stage_b.py` (4.62M params) | 128-D + Quality + PAD (`k2_ufin_stage_b_smoke.onnx`) | **Untrained random initialization only**; smoke-tested via `smoke_test_k2_ufin.py` | `research/k2_ufin/` (NOT in app) |

---

## 2. Critical AI/ML Audit Findings

### ML-01 (P0): InsightFace Licensing Risk on Commercial / Institutional Production
- `mobilefacenet_w600k.onnx`, `scrfd_500m_kps.onnx`, and `scrfd_2.5g_kps.onnx` originate from InsightFace model releases whose pretrained weights generally carry **non-commercial research-only** license terms.
- **Mitigation**: Keep **YuNet + SFace (OpenCV Zoo, Apache-2.0)** as the primary production runtime until a custom Apache-2.0 / permissively licensed model (e.g. K²-UFIN trained cleanly from scratch on licensed data) passes independent acceptance gates.

### ML-02 (P1): Mobile Fine-Tuned vs Precomputed Embedding Alignment Nuance
- Measured parity verification (executed in this session against `students/01.jpeg` and `boys1.jpeg`):
  - `face_recognition_sface_2021dec.onnx` (`option_3`) with 5-point aligned RGB `0..255` achieves **`cos = 1.000000`** parity (`14/15` on `boys1.jpeg`).
  - `mobilefacenet_w600k.onnx` (`option_1`) with 5-point aligned normalized RGB achieves **`cos = 0.9260`** parity (`14/15` on `boys1.jpeg`).
  - `kucet_frs_sface_finetuned.onnx` (`finetuned_v2`) achieves **`cos = 0.9824`** (`15/15` on `boys1.jpeg`) **only on unaligned bounding-box crops** because `recognizer_adapter.py:157` cropped by bbox during embedding generation. This makes `finetuned_v2` sensitive to head roll/tilt compared to 5-point affine alignment.

### ML-03 (P1): Passive PAD Heuristic Does Not Defend Against HD Screen Replays
- `backend/app/worker/adapters/pad_adapter.py` checks grayscale gradient variance (`np.var(gnorm) < 5.0` -> `UNCERTAIN`; `>= 5.0` -> linear quality formula).
- High-resolution tablet/phone screens or glossy laser prints easily produce Laplacian gradient variance `> 25.0`, yielding `score >= 0.85` (`PASS`).
- **Disclosure Compliance**: `pad_adapter.py` docstrings and `SecurityResult` flags (`supervised_verification_required=True`) honestly disclose that physical **faculty-in-the-loop supervision** is the primary anti-spoof control rather than claiming still-frame RGB hardware liveness. Note that `kucet_frs_minifasnet_finetuned.onnx` (0.36 MB) exists in `backend/models/` unused—wire and validate it empirically before making any PAD claims.

### ML-04 (P1): Baseline Scoreboard Sample Size & Domain Gap
- `reports/evidence/baseline_scoreboard.json` reports YuNet + SFace:
  - `TAR @ FAR=1e-3`: **`86.13%`** (95% Bootstrap CI: **`[79.47%, 89.87%]`**)
  - `TAR @ FAR=1e-2`: **`96.00%`** (95% Bootstrap CI: **`[93.33%, 97.74%]`**)
  - `EER`: **`0.0240`** (95% Bootstrap CI: **`[0.0161, 0.0322]`**)
- **Audit Limitation**: Evaluated on **375 genuine** and **10,800 impostor** pairs derived from **synthesized/seeded classroom evaluation fallback** (since `research/kaggle_model_lab/data/heldout_kucet` did not exist on disk!). The 10% CI width at `FAR=1e-3` proves we **must** collect an authorized physical KUCET multi-row classroom test set ($\ge 1,500$ genuine pairs across front/middle/back benches, $\ge 50,000$ impostor pairs, strict identity disjointness from training) before making any production accuracy claims or model promotions.

---

## 3. K²-UFIN Readiness Assessment (Plan C)

| Readiness Dimension | Status | Evidence |
| :--- | :--- | :--- |
| **Two-Stage Architecture Design** | **Ready** | Decouples Stage A full-image tiled detection (preserving back-row resolution) from Stage B 112x112 recognition (`k2_ufin_stage_b.py`). |
| **Stage B Backbone Implementation** | **Ready & Smoke-Tested** | 17 inverted residual blocks, **4,618,947 (4.62M)** params, $7\times 7$ GDC spatial head, early $28\times 28$ PAD tap, scalar quality head. Verified ONNX export (18.3 MB) & ORT execution. |
| **From-Scratch Training Engine** | **Ready (Untested at Scale)** | `train_stage_b_scratch.py` implements ArcFace dynamic margin warmup ($0.20 \to 0.50$), cosine LR, and optional relational distillation (`student @ student.T`). Verified 2-epoch synthetic convergence only. |
| **Training Dataset & Licensing** | **BLOCKED / PENDING** | No large-scale licensed identity training dataset (e.g. CASIA-WebFace / clean licensed split) or real attack spoof dataset is ingested yet. |
| **Physical Classroom Held-Out Test Set** | **BLOCKED / PENDING** | `heldout_kucet` directory absent on disk; requires multi-day consented lecture hall sweeps with zero student overlap between train and test. |
| **Trained Production Weights** | **NOT STARTED** | No trained `.pt` or `.onnx` weights exist yet. Production must strictly retain YuNet + SFace until K²-UFIN beats the real-world scoreboard CI lower bound. |
