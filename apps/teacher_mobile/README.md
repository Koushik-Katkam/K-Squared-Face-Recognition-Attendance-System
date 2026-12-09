# K² FRS — Teacher Mobile Application

The faculty classroom-sweep attendance and on-device vision application built with **Flutter 3.47**, **Dart 3.13** (`>=3.3.0 <4.0.0`), and **Riverpod 2.6** (`flutter_riverpod`).

---

## Capabilities & Architecture

* **Swiss Modernism Theme:** High-contrast, institutional visual language strictly adhering to accessibility guidelines (always pairing semantic colors with explicit text and icons).
* **Multi-Photo Sweep Ingress & Fail-Closed Server Sync:** Captures multiple wide-angle classroom photos, computes `SHA-256` content checksums on-device, streams multipart payloads, and fails closed without fabricated responses when the control plane is unavailable.
* **On-Device Edge Vision (`OnDeviceVisionService`):** Combines Google ML Kit 5-point landmark face detection with hardware/CPU ONNXRuntime inference across **Dual Fusion AI (`fusion_dual`: MobileFaceNet ArcFace 512-D + OpenCV SFace 128-D with consensus rescue)**, single-model `option_1` / `option_3` / `finetuned_v2`, conditional low-light gamma boost, adaptive pose template memory, priority-ordered `deduplicateFaceIndices`, single-reference teacher recorrection, and hard-negative exclusion rules.
* **Encrypted Offline Storage (`LocalDatabaseService`):** Uses SQLCipher AES-256 (schema v10) with Keystore-backed key derivation for signed `ClassDataPackManager` class packs, capture drafts, standalone galleries (`standalone_students`, `standalone_embeddings`, `standalone_template_bank`, `standalone_negative_exclusions`), and an append-only 500-entry `OfflineSyncJournal`.
* **Proposal Review & Atomic Commit Receipts:** Resolves lookalike conflicts across 1 to 4 conducted units and finalizes attendance with idempotency keys and tamper-evident `receipt_hash` verification.

---

## Local Development & Testing

```bash
# Install dependencies
flutter pub get

# Static analysis
flutter analyze

# Run unit and widget test suite
flutter test

# Launch on connected Android device / emulator
flutter run
```
