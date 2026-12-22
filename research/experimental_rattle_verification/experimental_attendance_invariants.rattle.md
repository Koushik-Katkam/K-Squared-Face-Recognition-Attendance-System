# EXPERIMENTAL — Formal Mathematical Spec: Attendance State & Denominator Invariants

**Status:** EXPERIMENTAL specification only (unexecuted; isolated outside runtime and CI).

## 1. Theorem `EXPERIMENTAL_DENOMINATOR_RULE`
For attended units $a \in \mathbb{N}$ and eligible conducted units $d \in \mathbb{N}$ with $a \le d$:
$$
\operatorname{attendance\_pct}(a, d) = \begin{cases}
\text{N/A} & \text{if } d = 0 \\
100 \cdot \frac{a}{d} & \text{if } d > 0
\end{cases}
$$
**Invariant:** `attendance_pct(0, 0)` is strictly `N/A`, never `0.0` or `100.0`.

## 2. Theorem `EXPERIMENTAL_STATE_TRANSITIONS`
Valid attendance session states: `DRAFT`, `REVIEW`, `COMMITTED`, `APPEALED`.
- No computer-vision output may transition directly to `COMMITTED` without an authenticated human review action (`human_in_the_loop = true`).
- `COMMITTED` sessions are immutable except via audited `APPEALED` correction records linked to the original commit receipt.

## 3. Theorem `EXPERIMENTAL_IDEMPOTENT_COMMIT`
For any commit key $k$:
$$
\operatorname{commit}(k, P_1);\;\operatorname{commit}(k, P_2) \implies \text{ledger\_rows}(k) = 1
$$
Enforced at runtime by PostgreSQL `UNIQUE` constraints on commit receipts and idempotency keys.
