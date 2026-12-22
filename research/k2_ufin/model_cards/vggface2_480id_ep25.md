# Model Card — `K2-UFIN-StageB` (`vggface2_480id`)

- **Role:** Exploratory run on small 480-identity subset (NOT promoted, NOT a primary baseline)
- **Production approved:** `false`
- **Architecture:** `K2-UFIN Stage B` (128-D, 4,618,947 trainable params)
- **Local directory:** `research/k2_ufin/runs/vggface2_480id/` (untracked)

## Artifact Integrity
| File | Bytes | SHA-256 |
|---|---:|---|
| `k2_ufin_stage_b_128d.onnx` | `18,433,786` | `adfa2ead535f833e01eeb9ba09662bdc847d47b268165c45c67e01d07372f903` |
| `k2_ufin_stage_b_best.pt` | `55,333,477` | `94cba1b20e0e454120ef8fb608625365081882bacc43b092fa768f3705df63f0` |

- **PT/ONNX parity (3 inputs):** max abs error by head = `[1.751e-07, 2.980e-08, 5.960e-08]`

## Dataset & Final Epoch Metrics (ep 25) — Same-ID Validation Only
- **Identities written:** `480`
- **Images written / aligned:** `9,600` (`1,961` duplicates skipped; `0` exact/near duplicates in prepared manifest)
- **Final epoch:** `train_acc=99.99%`, `val_acc=93.49%`, `eer=4.90%`, `tar@1%=88.16%`, `tar@0.1%=75.42%`, `mean_genuine=0.5795`, `mean_impostor=0.0014`, `margin=0.5782`, `calibrated_threshold=0.2656`

## Caveats
- **Same-identity file split** — `93.49%` `val_acc` / `4.90%` EER does **not** measure generalization to unseen people.
- Only `480` training identities; far too small for unseen-identity robustness.
- No verified PAD/quality annotations; auxiliary heads must remain disabled.
