# Model Card — `K2-UFIN-StageB-v2` (`lfw_distill`)

- **Role:** Exploratory distilled run (NOT promoted, NOT a primary baseline)
- **Production approved:** `false`
- **Architecture:** `K2-UFIN Stage B` (128-D, 4,618,947 trainable params)
- **Local directory:** `research/k2_ufin/runs/lfw_distill/stage_b/` (untracked)

## Artifact Integrity
| File | Bytes | SHA-256 |
|---|---:|---|
| `k2_ufin_stage_b_128d.onnx` | `18,433,786` | `cf1f300293ec6aebee24c7e42ac59dc37f6fa94448be25a630b3b790bd6a45c8` |
| `k2_ufin_stage_b_best.pt` | `56,997,093` | `795188c6562e93618a29514036d3a936980fa6cd1c819e038c4ee32f04187c6d` |

- **PT/ONNX parity (3 inputs):** max abs error by head = `[2.747e-07, 2.086e-07, 2.980e-07]`

## Dataset & Final Epoch Metrics (ep 30) — Same-ID Validation Only
- **Identities written:** `1,563` (`4,186` skipped due to min images filter)
- **Images written / aligned:** `6,962` (`933` duplicates skipped; `0` exact/near duplicates in prepared manifest)
- **Final epoch:** `train_acc=100.00%`, `val_acc=40.00%`, `eer=12.94%`, `tar@1%=60.08%`, `tar@0.1%=40.12%`, `mean_genuine=0.3655`, `mean_impostor=0.0010`, `margin=0.3645`, `calibrated_threshold=0.1551`

## Caveats
- Severe train/val overfitting (`100.0%` train vs `40.0%` val accuracy) due to low images per identity (~4.45 mean).
- **Not** an unseen-identity holdout evaluation.
- No verified PAD/quality annotations; auxiliary heads must remain disabled.
