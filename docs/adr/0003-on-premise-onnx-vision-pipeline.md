# ADR 0003: On-Premise ONNX Vision Pipeline for Student Privacy

## Status
Accepted *(Implementation Note: Model artifacts evolved from the initial `arcface_w600k_r50_v7.onnx` proposal to the currently shipped model lineup documented below.)*

## Context
Commercial cloud computer vision services (such as AWS Rekognition, Azure Face, or Google Cloud Vision) require transmitting high-resolution classroom photographs containing hundreds of identifiable student faces across public networks to third-party cloud infrastructure. This model introduces substantial student privacy risks, violates the Digital Personal Data Protection (DPDP) Act of India, and incurs recurring cloud egress and per-image inference costs.

## Decision
1. All face detection, landmark alignment, and embedding extraction runs exclusively on-premise on university-controlled infrastructure using ONNX Runtime.
2. The current shipped pipeline utilizes:
   * **Backend Worker:** OpenCV YuNet (`face_detection_yunet_2023mar.onnx`) + OpenCV SFace 128-D (`face_recognition_sface_2021dec.onnx`, or fine-tuned `kucet_frs_sface_finetuned.onnx` when enabled).
   * **512-D & Mobile Edge (`OnDeviceVisionService`):** `scrfd_500m_kps.onnx` / Google ML Kit + `mobilefacenet_w600k.onnx` (512-D) and **Dual Fusion AI (`fusion_dual`)** combining 512-D ArcFace and 128-D SFace. *(Note: `arcface_w600k_r50_v7.onnx` from the initial draft was superseded prior to V7/V9 release.)*
3. Query embeddings are normalized ($\|\mathbf{v}\|_2 = 1.0$), enabling cosine similarity computation via vector dot product against enrolled gallery templates.

## Consequences
### Positive
* Absolute data sovereignty: student biometric data never leaves university campus boundaries.
* Zero external API subscription or egress costs ($0.00$ marginal cost per session).
* Deterministic inference latency ($\le 85\text{ms}$ per candidate face).

### Negative
* Requires local CPU/GPU compute provisioning for background vision worker processes.

