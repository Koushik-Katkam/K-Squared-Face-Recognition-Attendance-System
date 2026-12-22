# EXPERIMENTAL — Rattle Formal Mathematical Verification Specs (ISOLATED)

> **⚠️ EXPERIMENTAL RESEARCH ONLY — DO NOT INTEGRATE INTO RUNTIME, BACKEND, MOBILE, OR CI.**
>
> Per upstream `anthropics/rattle`, Rattle is an **unmaintained research preview** (not security audited) and requires **x86-64 Linux, AVX2, ~32 GB RAM, ~10 GB disk, and a 4–6 hour bootstrap from source**.
> On this laptop (7.6 GiB RAM in WSL2), Rattle cannot be bootstrapped safely; these specifications are kept strictly isolated as mathematical proof targets and cross-checked today via **Hypothesis** (`scripts/tests/test_k2_polyglot_hypothesis.py`) and **Kani** (`#[cfg(kani)]` harnesses in `native/k2_core/crates/k2_core_lib/`).

## Files
- [experimental_reconciliation_spec.rattle.md](./experimental_reconciliation_spec.rattle.md) — Formal mathematical proof obligations for zero-duplicate multi-photo reconciliation, bounded score fusion, and half-open timetable disjointness.
- [experimental_attendance_invariants.rattle.md](./experimental_attendance_invariants.rattle.md) — Formal state-machine invariants (`DRAFT → REVIEW → COMMITTED → APPEALED`), `0/0 → N/A` denominator rule, and idempotent commit uniqueness.

## Verification Rule
Any theorem proven here in the future **does not** automatically prove the deployed Python/Rust/SQL code. Equivalence must always be checked via differential tests against `packages/test_vectors/`.
