# Model Artifact Delivery & Runtime Verification Runbook
**K² FRS Operations Documentation**  
*Status: IMPLEMENTED & VERIFIED*

---

## 1. Overview & Architectural Policy

K² FRS requires verified ONNX model artifacts for facial detection and recognition. Backend services fail closed when required weights are missing or fail SHA-256 validation (`STRICT_INFERENCE=1`).

### Critical Invariants
1. **Cryptographic Integrity:** Every loaded ONNX model must match its approved SHA-256 digest in `detector_adapter.py`, `recognizer_adapter.py`, `arcface_adapter.py`, and `backend/models/model_manifest.json`.
2. **Fail-Closed Availability:** If an ONNX weight file is absent, corrupted, or has an unexpected hash, the worker raises typed exceptions (`FileNotFoundError`, `ValueError` / `RuntimeError`) and `/api/v1/health/readiness` reports degraded runtime status (`DEGRADED`).
3. **No Synthetic Production Vectors:** Production/staging attendance pipelines reject synthetic mock embeddings.
4. **Standard Storage:** Model weights live in `backend/models/` (`MODEL_DIR=/app/models` inside containers).

---

## 2. Canonical Model Manifest

| Pipeline Role | File Name | Architecture | SHA-256 Hash | Namespace / Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Worker Detector** | `face_detection_yunet_2023mar.onnx` | OpenCV Zoo YuNet | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` | Default worker & enrollment detector (`DetectorAdapter`) |
| **Worker Recognizer (Default)** | `face_recognition_sface_2021dec.onnx` | OpenCV Zoo SFace (128-D) | `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` | `sface_128d_v1` (`RecognizerAdapter`) |
| **Worker Recognizer (Fine-Tuned, Optional)** | `kucet_frs_sface_finetuned.onnx` | Fine-Tuned SFace (128-D) | `61c33636...` (`v1`), `0d980b10...` (`v2`), `e1bf5e2f...` (`v3`) | Enabled when `USE_FINETUNED_MODEL=true` + `ModelArtifact` approved |
| **512-D Detector (Direct Enroll / Demo)** | `scrfd_500m_kps.onnx` | InsightFace SCRFD-500M | `010375cf4a39030...` | See `arcface_adapter.py` & `scripts/download_vision_models.py` |
| **512-D Recognizer (Direct Enroll / Demo / Mobile)** | `mobilefacenet_w600k.onnx` | MobileFaceNet ArcFace (512-D) | Approved manifest digest | Used by `ArcFaceMobileNetRecognizer` & mobile `OnDeviceVisionService` |

---

## 3. Automated Model Download & Verification

Download and verify weights from the repository root using the canonical helper:

```bash
python scripts/download_vision_models.py
```

The script downloads missing artifacts into `backend/models/` (and syncs mobile model assets when configured), checks each file against its pinned SHA-256 digest, and exits non-zero if any digest mismatches.

---

## 4. Docker Delivery Architecture

### 4.1 Local Development vs Production Image Baking
- **Local Development (`docker-compose.yml`)**: Mounts `./backend/models:/app/models:ro` and shared `frame_storage:/data/frames` (`MODEL_DIR=/app/models`, `STORAGE_DIR=/data/frames`).
- **Production (`docker-compose.prod.yml`)**: `backend/Dockerfile` and `backend/Dockerfile.worker` copy verified `./models` directly into `/app/models` at image build time (`MODEL_DIR=/app/models`), removing reliance on host-path mounts on production servers.

### 4.2 Non-Root Container Permissions
In `backend/Dockerfile` and `backend/Dockerfile.worker`, the non-root container user runs with read access to `/app/models` and bounded access to `/data/frames`.

---

## 5. CI/CD Integration

Both `.github/workflows/ci.yml` and `.github/workflows/deploy.yml` run `python scripts/download_vision_models.py` prior to running backend vision tests or building production GHCR Docker images.

---

## 6. Runtime Readiness Probe (`GET /api/v1/health/readiness`)

The readiness probe (`backend/app/api/v1/health.py`) inspects:
- Active database connectivity (`SELECT 1`),
- On-disk existence and SHA-256 verification of `face_detection_yunet_2023mar.onnx` and `face_recognition_sface_2021dec.onnx` (and `kucet_frs_sface_finetuned.onnx` when enabled),
- `ModelArtifact` database approval registry and `WorkerHeartbeat` freshness in production/staging,
- Image storage readiness (`IMAGE_STORAGE_PROVIDER=local` writable dir or configured `cloudinary` credentials).

It returns a standard `ResponseEnvelope` reporting `READY` or `DEGRADED` diagnostics.
