# Computer Vision Pipeline & Model Specifications

K² FRS uses real ONNX / OpenCV neural inference across both the server worker and the Flutter offline engine, enforcing strict SHA-256 weight verification (`STRICT_INFERENCE=1` fail-closed in backend adapters).

---

## Backend Worker Pipeline (YuNet + SFace 128-D)

```mermaid
flowchart TD
    A["Classroom Image Frame<br/>(JPEG / PNG Sweep)"] --> B["EXIF Stripping & Dimension Validation<br/>(IngressService / Pillow)"]
    B --> C["Face Detection & Bounding Box<br/>(OpenCV Zoo YuNet ONNX)"]
    C --> D["5-Point Facial Landmark Localization"]
    D --> E["Affine Warp & 112x112 Crop Alignment"]
    E --> F["Passive Anti-Spoofing (PAD) Check"]
    F -->|Fail| F1["State: SECURITY_FAIL"]
    F -->|Pass| G["Feature Embedder<br/>(OpenCV Zoo SFace or Fine-Tuned SFace)"]
    G --> H["128-D Float32 Embedding<br/>(L2-Normalized on S^127)"]
    H --> I["Cosine Similarity Against<br/>Frozen Roster EnrollmentProfiles"]

    I --> J{"Threshold & Margin Evaluation<br/>(PolicyVersion: tau=0.363, margin=0.10)"}
    J -->|"s >= 0.363 & margin >= 0.10"| K["State: CANDIDATE<br/>(Proposed Present)"]
    J -->|"s >= 0.363 & margin < 0.10<br/>(or small-face review gate)"| L["State: REVIEW<br/>(Lookalike Ambiguity)"]
    J -->|"s < 0.363"| M["State: UNKNOWN<br/>(BELOW_MATCH_THRESHOLD)"]

    style A fill:#f8fafc,stroke:#94a3b8
    style C fill:#eff6ff,stroke:#3b82f6
    style G fill:#fef3c7,stroke:#f59e0b
    style K fill:#ecfdf5,stroke:#10b981
    style L fill:#fff7ed,stroke:#ea580c
    style M fill:#fef2f2,stroke:#ef4444
    style F1 fill:#fef2f2,stroke:#dc2626
```

---

## Model Specifications

| Component | Architecture | Input Size | ONNX Artifact | Usage |
| :--- | :--- | :--- | :--- | :--- |
| **Worker Detector** | OpenCV Zoo YuNet (`cv2.FaceDetectorYN`) | Dynamic | `face_detection_yunet_2023mar.onnx` | Backend worker & enrollment queue (`DetectorAdapter`) |
| **Worker Embedder** | OpenCV Zoo SFace (128-D) | $112 \times 112$ BGR | `face_recognition_sface_2021dec.onnx` | Default `sface_128d_v1` backend embeddings (`RecognizerAdapter`) |
| **Fine-Tuned SFace (Optional)** | Domain-Calibrated SFace (128-D) | $112 \times 112$ | `kucet_frs_sface_finetuned.onnx` | Enabled when `USE_FINETUNED_MODEL=true` & `ModelArtifact` approved (`v1`–`v3`) |
| **512-D Detector / Embedder** | SCRFD-500M + MobileFaceNet (512-D) | $112 \times 112$ RGB `[-1, 1]` | `scrfd_500m_kps.onnx`, `mobilefacenet_w600k.onnx` | Backend direct-enrollment / demo (`ArcFaceMobileNetRecognizer`) & mobile edge engine |
| **Mobile Edge Detector** | Google ML Kit Face Detector | Preprocessed JPEG (max 1600px) | On-device ML Kit (`landmarks` + Euler Y) | `OnDeviceVisionService` + priority-ordered `deduplicateFaceIndices` |

---

## Mobile Dual Fusion AI (`OnDeviceVisionService`)

The Flutter offline visualizer and standalone attendance engine support **5 selectable pipelines** (`fusion_dual`, `option_1`, `ml_kit_v1`, `option_3`, `finetuned_v2`):
1. **Image Preprocessing & Detection Offload:** Isolate JPEG/EXIF baking (`maxDimension=1600`), ML Kit 5-point detection, and `deduplicateFaceIndices` priority deduplication.
2. **Quality & Lighting Routing:** Computes Laplacian sharpness (`blurThreshold`), conditional low-light BT.601 luminance gamma lift ($\gamma = 0.65$), and extreme profile/size filtering.
3. **Dual Fusion (`fusion_dual`, On-Device Only):** Runs **ArcFace 512-D** primary pass (`mobilefacenet_w600k.onnx`), offloads multi-template gallery scoring to worker isolates, escalates uncertain/low-sharpness candidates to **SFace 128-D** (`face_recognition_sface_2021dec.onnx`), and runs off-isolate 1-to-1 optimal assignment (`_assignFacesOffIsolate`) with Dual Consensus boost.
4. **Teacher Recorrection & Negative Exclusions:** Persists adaptive pose templates (`standalone_template_bank`) and hard-negative stranger/false-match suppression vectors (`standalone_negative_exclusions`) in SQLCipher v10.

---

## Execution Providers & Strict Integrity

- Backend `RecognizerAdapter` and `ArcFaceMobileNetRecognizer` currently execute ONNXRuntime on **`CPUExecutionProvider`** (plus OpenCV CPU inference). CUDA GPUs are not required.
- Both `DetectorAdapter` and `RecognizerAdapter` default to `STRICT_INFERENCE=1`, failing closed (`FileNotFoundError` / `ValueError`) rather than fabricating synthetic embeddings when ONNX weights are missing or unverified.
- Backend test execution downloads verified weights via `python scripts/download_vision_models.py` (`333` backend test cases collected across 62 files).
