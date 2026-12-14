# K²-UFIN — Unified Face Intelligence Network (Research Lab)

This directory contains the independent research implementation of **K²-UFIN**, a custom deep convolutional neural network designed specifically for KUCET classroom attendance.

---

## Architecture Overview (Stage B)

- **Backbone**: Inverted Residual Bottlenecks with channel expansion factors $t \in [2, 4]$.
- **Parameters**: ~4.62M trainable parameters across 16 convolutional layers.
- **Global Depthwise Convolution (GDC)**: Replaces Global Average Pooling (GAP) with a $7\times 7$ depthwise convolution (`Conv2d(512, 512, kernel_size=7, groups=512)`), preserving critical spatial landmark geometry on the unit hypersphere $\mathbb{S}^{127}$.
- **Decoupled Early-Layer PAD Branch**: Taps Stage 1 / Stage 2 ($28\times 28$) features to evaluate high-frequency skin textures, moiré, and print patterns before identity abstraction.
- **Quality Head**: Evaluates per-face crop usability (sharpness, resolution, exposure).

---

## Workflow & Step-by-Step Usage

### Step 1: Benchmark the Baseline Scoreboard
Measure the current production baseline (YuNet + SFace) on a private held-out classroom test set directory:
```bash
python scripts/benchmark_baseline_scoreboard.py --dataset /private/heldout_kucet --output reports/evidence/baseline_scoreboard.json
```

This outputs:
- Equal Error Rate (EER) and optimal threshold $\tau^*$.
- True Accept Rate at False Accept Rates $\text{TAR} @ \text{FAR}=10^{-3}$ and $\text{TAR} @ \text{FAR}=10^{-2}$.
- Detection and embedding latency profiles ($p50, p95, p99$).

### Step 2: Train Stage B from Scratch (ArcFace + Margin Warmup)
Train the custom Stage B model from pure random initialization:
```bash
K2_DATASET_BASE_DIR=/private python research/k2_ufin/train_stage_b_scratch.py --data-dir /private/authorized-identities --output /private/run-b --epochs 25 --batch-size 32 --warmup-epochs 10
```

- **Margin Warmup**: Starts with $m = 0.20$ and linearly ramps to $m = 0.50$ over the warmup epochs to stabilize initial angular convergence.
- **Distillation Mode (Optional Experiment)**:
  ```bash
  K2_DATASET_BASE_DIR=/private python research/k2_ufin/train_stage_b_scratch.py --data-dir /private/authorized-identities --output /private/run-b-teacher --epochs 25 --distill
  ```
  Applies relational distillation loss comparing batch Gram matrices ($S S^\top \approx T T^\top$) to experimentally test whether teacher guidance improves or degrades accuracy.

The Stage B checkpoint records the optimizer, learning-rate scheduler, classifier, RNG state, dataset signature and validation counts after each epoch. Use the same arguments with --resume to continue an interrupted run. The default teacher verifies the pinned SFace digest and converts normalized student RGB inputs to the 0–255 range expected by the SFace graph. Alternative teachers require a verified --teacher-sha256 and matching --teacher-input-range.

### Step 3: Prepare Kaggle Datasets & Export Verified Stage B ONNX
Align and deduplicate multi-source identity folders into `112x112` crops before training:
```bash
K2_DATASET_BASE_DIR=/kaggle python research/k2_ufin/prepare_kaggle_dataset.py --sources /kaggle/input/my-faces --output /kaggle/working/prepared_dataset --yunet-model /kaggle/working/models/face_detection_yunet_2023mar.onnx
```
Export the trained Stage B checkpoint to a single-file ONNX artifact with 3-input numerical parity checks:
```bash
python research/k2_ufin/export_stage_b.py --checkpoint /private/run-b/k2_ufin_stage_b_best.pt --output /private/export-b
```
For turnkey Kaggle GPU (`T4 x2`) training, import `kaggle/k2_ufin_kaggle_training.ipynb`.

### Independent model promotion

YuNet and SFace remain the operational baseline. Freeze the approved operating envelope, classroom workload, score thresholds, margins and acceptance targets before opening the final holdout. Compare a candidate and the baseline on identical authorized captures with independent labels. Record wrong-person assignments, unknown rejection, review workload, latency and confidence intervals. Promotion requires the artifact digest, rights review, reproducible results and the institution's explicit decision. Training and export scripts generate research artifacts only.

## Stage A detector training and validation

Use the versions in `requirements-ci.lock` with CPython 3.12 on Linux. Keep images, annotation manifests and checkpoints in private local storage. The training input is a JSON manifest located beside the images. Supply a dataset authorization reference, segregate capture groups by split, and use the SHA-256 of each original image. Coordinates follow the decoded RGB raster and are normalized to [0,1]. Each face has four corner coordinates (x1, y1, x2, y2) followed by five x/y points in left eye, right eye, nose, left mouth and right mouth order. Use an empty faces list for an annotated negative image. Supply positive examples in each split. An abbreviated manifest entry looks like this:

```json
{
  "authorization_reference": "dataset-owner-decision-id",
  "samples": [{
    "image": "frames/001.png",
    "sha256": "<64-character image digest>",
    "capture_group": "capture-session-001",
    "split": "train",
    "faces": [[0.2,0.2,0.8,0.8,0.3,0.4,0.7,0.4,0.5,0.5,0.4,0.7,0.6,0.7]]
  }]
}
```

```bash
python research/k2_ufin/train_stage_a.py --manifest /private/cohort/annotations.json --output /private/run-a --epochs 5 --sizes 320 384
python research/k2_ufin/train_stage_a.py --manifest /private/cohort/annotations.json --output /private/run-a --epochs 10 --sizes 320 384 --resume
python research/k2_ufin/export_stage_a.py --checkpoint /private/run-a/experimental-stage-a.pt --size 320 --output /private/export-a
```

Training uses deterministic RGB bilinear resize to the specified square sizes, unit-range input, IoU anchor assignment, hard-negative mining and Smooth L1 box/landmark losses. Validation counts one detection per labeled face at IoU ≥ 0.5 following NMS. Landmark error uses interocular distance and reports its matched-face denominator. The exporter checks the raw logits, box deltas and landmarks on three test inputs before keeping a fixed-size ONNX artifact. Deployment requires the matching preprocessing, anchor decoder and NMS.

For a data-free CPU pipeline check, use `--synthetic-smoke --sizes 64 96 --output /tmp/k2-stage-a-smoke`. Its random RGB patterns and geometric targets exercise optimization and checkpoint recovery. They supply no classroom accuracy evidence.

## Open-set identification calibration

`calibrate_identification.py` consumes labeled top-two cosine scores, with opaque IDs and capture groups. Each file provides `split` (`calibration` or `holdout`), `model_sha256`, `gallery_protocol`, `label_version` and `probes`. Each probe supplies `probe_id`, `capture_group`, independently labeled `truth` (null for an unknown person), `candidate`, `score` and `second_score`. Record extraction/alignment, roster size, template aggregation and the independent ground-truth procedure in the referenced protocol. The depositor is responsible for disjoint authentic captures, consistent pseudonyms and independently reviewed labels.

```bash
python research/k2_ufin/calibrate_identification.py calibrate --scores /private/calibration.json --target-far .001 --margins 0 .05 .1 --output /private/frozen-policy.json
python research/k2_ufin/calibrate_identification.py evaluate --policy /private/frozen-policy.json --scores /private/holdout.json --output /private/holdout-report.json
```

The fit uses calibration unknown probes to bound observed false identifications and selects score/margin limits maximizing correctly identified known probes. The holdout step applies those frozen limits and rejects overlapping probes or capture groups. Reports distinguish wrong known identities from accepted unknown people and abstentions. Wilson 95% intervals use individual probes as the sampling unit. Repeated participants and capture sessions require a separate clustered uncertainty analysis. Sample-size adequacy, blind labeling and institutional sign-off need independent review.

## CPU roster retrieval microbenchmark

```bash
OPENBLAS_NUM_THREADS=1 python research/k2_ufin/benchmark_roster_search.py --roster 300 --probes 40 --iterations 30
```

The comparison times repeated content-hash cache lookup against preparing the same immutable normalized gallery once per job. It checks identical candidate decisions and includes gallery preparation in each new-path job time. Detection, feature extraction, database IO, and network traffic are outside the timer.
