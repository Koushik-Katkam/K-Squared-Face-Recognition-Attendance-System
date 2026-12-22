# EXPERIMENTAL — Formal Mathematical Spec: Reconciliation, Fusion & Timetable

**Status:** EXPERIMENTAL specification only (unexecuted; requires external Rattle/AnTT 32 GB RAM x86-64 Linux sandbox).

## 1. Theorem `EXPERIMENTAL_RECONCILE_NO_DUPLICATES`
Let $C = \{(s_i, r_i, p_i, f_i)\}_{i=1}^{n}$ be candidate face matches with student ID $s_i$, score $r_i \in \mathbb{R}$, photo index $p_i \in \mathbb{N}$, face index $f_i \in \mathbb{N}$, and threshold $\tau \in \mathbb{R}$ finite.

Let $A = \operatorname{reconcile}(C, \tau)$.

**Postconditions (proven in Rust via Kani for bounded $n$ and tested in Python via Hypothesis):**
1. **No duplicate students:** $\forall x, y \in A, x \neq y \implies x.s \neq y.s$.
2. **No duplicate faces:** $\forall x, y \in A, x \neq y \implies (x.p, x.f) \neq (y.p, y.f)$.
3. **Sound threshold:** $\forall x \in A, \operatorname{isFinite}(x.r) \land x.r \ge \tau \land x.s \neq \text{""}$.
4. **Determinism:** Output order is invariant to input permutation (strict total order on $(-r, p, f, s)$).

## 2. Theorem `EXPERIMENTAL_FUSION_BOUNDED`
For finite $s_a, s_b \in \mathbb{R}$, non-negative finite weights $w_a, w_b \ge 0$ with $w_a + w_b > 0$:
$$
f(s_a, s_b, w_a, w_b) = \operatorname{clamp}\!\left(\frac{s_a w_a + s_b w_b}{w_a + w_b},\; -1,\; 1\right)
$$
**Postconditions:**
1. $f$ is finite (never `NaN`, never $\pm\infty$).
2. $-1 \le f(s_a, s_b, w_a, w_b) \le 1$.
3. **Convexity preservation:** If $s_a, s_b \in [-1, 1]$, then $\min(s_a, s_b) \le f \le \max(s_a, s_b)$.

## 3. Theorem `EXPERIMENTAL_TIMETABLE_HALF_OPEN`
For intervals $I_1 = [a_1, b_1)$, $I_2 = [a_2, b_2)$ on the same `(day, resource_id)` with $a_k < b_k$:
$$
\operatorname{overlap}(I_1, I_2) \iff a_1 < b_2 \land a_2 < b_1
$$
**Postconditions:**
1. **Symmetry:** $\operatorname{overlap}(I_1, I_2) \iff \operatorname{overlap}(I_2, I_1)$.
2. **Adjacent safety:** $b_1 = a_2 \implies \neg\operatorname{overlap}(I_1, I_2)$.
3. **Zero-length rejection:** $a_k \ge b_k \implies \neg\operatorname{overlap}(I_k, \cdot)$.
