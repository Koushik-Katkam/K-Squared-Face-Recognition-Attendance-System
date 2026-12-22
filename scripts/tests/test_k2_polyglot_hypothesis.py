"""
Hypothesis property-based verification & golden-vector differential parity tests
for K²-FRS shared decision logic (Python reference + optional native Rust k2_core_py).
"""

from __future__ import annotations

import importlib
import json
import math
import os
from pathlib import Path

import pytest

_REQUIRE_POLYGLOT = os.environ.get("K2_REQUIRE_POLYGLOT_DEPS") == "1"
if _REQUIRE_POLYGLOT:
    import hypothesis  # Fail loudly in mandatory polyglot CI instead of skipping.
else:
    hypothesis = pytest.importorskip("hypothesis")
given = hypothesis.given
settings = hypothesis.settings
st = hypothesis.strategies


def _require_module(name: str):
    if _REQUIRE_POLYGLOT:
        return importlib.import_module(name)
    return pytest.importorskip(name)

REPO_ROOT = Path(__file__).resolve().parents[2]
VECTORS_DIR = REPO_ROOT / "packages" / "test_vectors"


def _py_validate_unit_embedding(vec: list[float], expected_dim: int, norm_tol: float) -> bool:
    if expected_dim <= 0 or norm_tol < 0.0 or not math.isfinite(norm_tol) or len(vec) != expected_dim:
        return False
    if any(not math.isfinite(v) for v in vec):
        return False
    sq = sum(v * v for v in vec)
    if sq == 0.0:
        return False
    return abs(math.sqrt(sq) - 1.0) <= norm_tol


def _py_fuse_scores(sa: float, sb: float, wa: float, wb: float) -> float:
    if not all(math.isfinite(x) for x in (sa, sb, wa, wb)):
        raise ValueError("non-finite")
    if wa < 0.0 or wb < 0.0 or (wa + wb) <= 0.0:
        raise ValueError("invalid weights")
    return max(-1.0, min(1.0, (sa * wa + sb * wb) / (wa + wb)))


def _py_reconcile(candidates: list[tuple[str, float, int, int]], min_score: float) -> list[tuple[str, float, int, int]]:
    if not math.isfinite(min_score):
        return []
    items = [c for c in candidates if math.isfinite(c[1]) and c[1] >= min_score and c[0]]
    items.sort(key=lambda c: (-c[1], c[2], c[3], c[0]))
    seen_s: set[str] = set()
    seen_f: set[tuple[int, int]] = set()
    out: list[tuple[str, float, int, int]] = []
    for c in items:
        fk = (c[2], c[3])
        if c[0] in seen_s or fk in seen_f:
            continue
        seen_s.add(c[0])
        seen_f.add(fk)
        out.append(c)
    return out


def _py_slots_overlap(a: tuple[str, int, int, int, str], b: tuple[str, int, int, int, str]) -> bool:
    if a[1] != b[1] or a[4] != b[4]:
        return False
    if a[2] >= a[3] or b[2] >= b[3]:
        return False
    return a[2] < b[3] and b[2] < a[3]


def _py_find_conflicts(slots: list[tuple[str, int, int, int, str]]) -> list[tuple[str, str]]:
    out = []
    for i in range(len(slots)):
        for j in range(i + 1, len(slots)):
            if _py_slots_overlap(slots[i], slots[j]):
                a, b = sorted((slots[i][0], slots[j][0]))
                out.append((a, b))
    out.sort()
    return out


def test_golden_vectors_python_reference():
    ev = json.loads((VECTORS_DIR / "unit_vector_validation_vectors.json").read_text(encoding="utf-8"))
    for case in ev["cases"]:
        assert _py_validate_unit_embedding(case["vector"], case["expected_dim"], case["norm_tol"]) is case["expect_valid"]

    fv = json.loads((VECTORS_DIR / "score_fusion_vectors.json").read_text(encoding="utf-8"))
    for case in fv["cases"]:
        got = _py_fuse_scores(case["score_a"], case["score_b"], case["weight_a"], case["weight_b"])
        assert abs(got - case["expected"]) <= fv["tolerance"]

    rv = json.loads((VECTORS_DIR / "reconciliation_vectors.json").read_text(encoding="utf-8"))
    for case in rv["cases"]:
        raw = [(c["student_id"], c["score"], c["photo_index"], c["face_index"]) for c in case["candidates"]]
        got = _py_reconcile(raw, case["min_score"])
        assert sorted(x[0] for x in got) == sorted(case["expected_student_ids"])
        for sid, score, _, _ in got:
            assert abs(score - case["expected_scores"][sid]) <= 1e-6

    tv = json.loads((VECTORS_DIR / "timetable_conflict_vectors.json").read_text(encoding="utf-8"))
    for case in tv["cases"]:
        slots = [(s["slot_id"], s["day"], s["start_min"], s["end_min"], s["resource_id"]) for s in case["slots"]]
        got = _py_find_conflicts(slots)
        assert [list(pair) for pair in got] == case["expected_conflicts"]


@given(
    sa=st.floats(min_value=-10.0, max_value=10.0, allow_nan=False, allow_infinity=False),
    sb=st.floats(min_value=-10.0, max_value=10.0, allow_nan=False, allow_infinity=False),
    wa=st.floats(min_value=0.0, max_value=10.0, allow_nan=False, allow_infinity=False),
    wb=st.floats(min_value=0.0, max_value=10.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=200)
def test_hypothesis_fusion_always_bounded_and_finite(sa: float, sb: float, wa: float, wb: float):
    if wa + wb <= 0.0:
        with pytest.raises(ValueError):
            _py_fuse_scores(sa, sb, wa, wb)
        return
    out = _py_fuse_scores(sa, sb, wa, wb)
    assert math.isfinite(out)
    assert -1.0 <= out <= 1.0


@given(
    candidates=st.lists(
        st.tuples(
            st.sampled_from(["S01", "S02", "S03", "S04", "S05"]),
            st.one_of(
                st.floats(min_value=-1.0, max_value=1.0),
                st.just(float("nan")),
                st.just(float("inf")),
                st.just(float("-inf")),
            ),
            st.integers(min_value=0, max_value=3),
            st.integers(min_value=0, max_value=5),
        ),
        max_size=25,
    ),
    min_score=st.floats(min_value=-0.5, max_value=1.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=200)
def test_hypothesis_reconciliation_no_duplicates_and_threshold_invariant(candidates, min_score: float):
    out = _py_reconcile(candidates, min_score)
    student_ids = [c[0] for c in out]
    face_keys = [(c[2], c[3]) for c in out]
    assert len(student_ids) == len(set(student_ids))
    assert len(face_keys) == len(set(face_keys))
    assert all(math.isfinite(c[1]) and c[1] >= min_score for c in out)


@given(
    s1=st.integers(min_value=0, max_value=1440),
    d1=st.integers(min_value=1, max_value=180),
    s2=st.integers(min_value=0, max_value=1440),
    d2=st.integers(min_value=1, max_value=180),
)
@settings(max_examples=200)
def test_hypothesis_timetable_overlap_symmetric_and_half_open(s1: int, d1: int, s2: int, d2: int):
    a = ("A", 1, s1, s1 + d1, "R1")
    b = ("B", 1, s2, s2 + d2, "R1")
    assert _py_slots_overlap(a, b) == _py_slots_overlap(b, a)
    if s1 + d1 == s2:
        assert not _py_slots_overlap(a, b)


def test_differential_parity_python_vs_rust_k2_core_py():
    k2_core_py = _require_module("k2_core_py")

    ev = json.loads((VECTORS_DIR / "unit_vector_validation_vectors.json").read_text(encoding="utf-8"))
    for case in ev["cases"]:
        assert k2_core_py.py_validate_unit_embedding(case["vector"], case["expected_dim"], case["norm_tol"]) is case["expect_valid"]

    fv = json.loads((VECTORS_DIR / "score_fusion_vectors.json").read_text(encoding="utf-8"))
    for case in fv["cases"]:
        got = k2_core_py.py_fuse_scores(case["score_a"], case["score_b"], case["weight_a"], case["weight_b"])
        py_got = _py_fuse_scores(case["score_a"], case["score_b"], case["weight_a"], case["weight_b"])
        assert abs(got - py_got) <= fv["tolerance"]

    rv = json.loads((VECTORS_DIR / "reconciliation_vectors.json").read_text(encoding="utf-8"))
    for case in rv["cases"]:
        raw = [(c["student_id"], c["score"], c["photo_index"], c["face_index"]) for c in case["candidates"]]
        rust_out = k2_core_py.py_reconcile_candidates(raw, case["min_score"])
        py_out = _py_reconcile(raw, case["min_score"])
        assert [(x[0], x[2], x[3]) for x in rust_out] == [(x[0], x[2], x[3]) for x in py_out]
        for r_item, p_item in zip(rust_out, py_out):
            assert abs(r_item[1] - p_item[1]) <= 1e-6

    tv = json.loads((VECTORS_DIR / "timetable_conflict_vectors.json").read_text(encoding="utf-8"))
    for case in tv["cases"]:
        slots = [(s["slot_id"], s["day"], s["start_min"], s["end_min"], s["resource_id"]) for s in case["slots"]]
        assert k2_core_py.py_find_timetable_conflicts(slots) == _py_find_conflicts(slots)


def test_zerocopy_numpy_batch_parity_and_c_contiguous_guard():
    np = _require_module("numpy")

    k2_core_py = _require_module("k2_core_py")
    rng = np.random.default_rng(123)
    queries = rng.standard_normal((8, 128)).astype(np.float32)
    queries /= np.linalg.norm(queries, axis=1, keepdims=True)
    gallery = rng.standard_normal((150, 128)).astype(np.float32)
    gallery /= np.linalg.norm(gallery, axis=1, keepdims=True)

    sims = queries @ gallery.T
    expected_idx = np.argmax(sims, axis=1)
    expected_top1 = sims[np.arange(queries.shape[0]), expected_idx]
    expected_margin = expected_top1 - np.partition(sims, -2, axis=1)[:, -2]

    rs_idx, rs_top1, rs_margin = k2_core_py.py_search_exact_roster_batch_numpy(queries, gallery)
    assert np.array_equal(expected_idx, np.asarray(rs_idx, dtype=np.int64))
    assert float(np.max(np.abs(expected_top1 - rs_top1))) < 1e-5
    assert float(np.max(np.abs(expected_margin - rs_margin))) < 1e-5

    # Fortran-order (non-C-contiguous) must fail closed instead of silently misreading strides.
    with pytest.raises(ValueError, match="C-contiguous"):
        k2_core_py.py_search_exact_roster_batch_numpy(np.asfortranarray(queries), gallery)
    with pytest.raises(ValueError, match="C-contiguous"):
        k2_core_py.py_search_exact_roster_batch_numpy(queries, np.asfortranarray(gallery))

    # Empty query batch succeeds cleanly; mismatched width fails closed.
    empty_q = np.empty((0, 128), dtype=np.float32)
    ei, es, em = k2_core_py.py_search_exact_roster_batch_numpy(empty_q, gallery)
    assert len(ei) == len(es) == len(em) == 0
    with pytest.raises(ValueError, match="dimensions must match"):
        k2_core_py.py_search_exact_roster_batch_numpy(queries[:, :64].copy(), gallery)

    # Reconciliation parity across the 64-element linear/BTreeSet boundary.
    for count in (62, 63, 64, 65, 66):
        cands = [(f"S{i % 25:02d}", float(rng.uniform(0.1, 0.99)), i // 16, i % 16) for i in range(count)]
        assert [(x[0], x[2], x[3]) for x in k2_core_py.py_reconcile_candidates(cands, 0.4)] == [
            (x[0], x[2], x[3]) for x in _py_reconcile(cands, 0.4)
        ]


def test_readonly_gil_guard_near_ties_thresholds_and_adversarial_numerics():
    np = _require_module("numpy")

    k2_core_py = _require_module("k2_core_py")
    q = np.array([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32)
    g = np.array([
        [0.5, 0.0, 0.0, 0.0],
        [0.5 + 1e-6, 0.0, 0.0, 0.0],
        [0.5 + 2e-6, 0.0, 0.0, 0.0],
    ], dtype=np.float32)

    # Writable arrays MUST be rejected when strict_readonly=True (prevents GIL-release mutation race).
    with pytest.raises(ValueError, match="strict_readonly"):
        k2_core_py.py_search_exact_roster_batch_numpy(q, g, strict_readonly=True)

    # Owned-copy mode (default) and GIL-held borrow mode must match identically.
    oi, os_, om = k2_core_py.py_search_exact_roster_batch_numpy(q, g, strict_readonly=False, copy_if_writable=True)
    gi, gs, gm = k2_core_py.py_search_exact_roster_batch_numpy(q, g, strict_readonly=False, copy_if_writable=False)
    assert np.array_equal(oi, gi) and np.allclose(os_, gs) and np.allclose(om, gm)

    # Writable base alias shared by a NumPy view must still be caught as writeable.
    g_alias = g[:2]
    assert g_alias.flags.writeable
    with pytest.raises(ValueError, match="strict_readonly"):
        k2_core_py.py_search_exact_roster_batch_numpy(q, g_alias, strict_readonly=True)

    q_ro = q.copy()
    g_ro = g.copy()
    q_ro.setflags(write=False)
    g_ro.setflags(write=False)
    idx, scores, margins = k2_core_py.py_search_exact_roster_batch_numpy(q_ro, g_ro, strict_readonly=True)
    assert int(idx[0]) == 2
    assert abs(float(scores[0]) - (0.5 + 2e-6)) < 1e-6
    assert float(margins[0]) > 0.0

    # Exact tie keeps deterministic first-seen index in Rust linear scan (matching np.argmax).
    g_tie = np.array([[0.7, 0.0, 0.0, 0.0], [0.7, 0.0, 0.0, 0.0]], dtype=np.float32)
    t_idx, t_score, t_margin = k2_core_py.py_search_exact_roster_batch_numpy(q, g_tie)
    assert int(t_idx[0]) == int(np.argmax((q @ g_tie.T)[0])) == 0
    assert abs(float(t_score[0]) - 0.7) < 1e-6
    assert abs(float(t_margin[0])) < 1e-7

    # Decision-threshold boundary parity (inclusive >= threshold)
    thr = 0.5
    boundary_cands = [("S1", thr, 0, 0), ("S2", float(np.nextafter(np.float32(thr), np.float32(0.0))), 0, 1)]
    assert [x[0] for x in k2_core_py.py_reconcile_candidates(boundary_cands, thr)] == ["S1"]
    assert [x[0] for x in _py_reconcile(boundary_cands, thr)] == ["S1"]

    # Adversarial NaN / Inf / subnormal handling
    for bad_val in (np.nan, np.inf, -np.inf):
        g_bad = g.copy()
        g_bad[1, 0] = bad_val
        with pytest.raises(ValueError, match="non-finite"):
            k2_core_py.py_search_exact_roster_batch_numpy(q, g_bad)

    sub = np.array([[np.finfo(np.float32).tiny, 0.0, 0.0, 0.0]], dtype=np.float32)
    s_idx, s_score, _ = k2_core_py.py_search_exact_roster_batch_numpy(sub, sub)
    assert int(s_idx[0]) == 0 and math.isfinite(float(s_score[0]))


def test_unaligned_buffer_writable_base_alias_and_empty_query_gallery_validation():
    np = _require_module("numpy")

    k2_core_py = _require_module("k2_core_py")
    q = np.array([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32)
    g = np.array([[0.8, 0.0, 0.0, 0.0], [0.2, 0.0, 0.0, 0.0]], dtype=np.float32)

    # Unaligned C-contiguous float32 buffer must be rejected BEFORE calling rust-numpy as_slice().
    buf = bytearray(17)
    unaligned_q = np.ndarray((1, 4), dtype=np.float32, buffer=buf, offset=1)
    assert unaligned_q.flags.c_contiguous
    assert not unaligned_q.flags.aligned
    with pytest.raises(ValueError, match="aligned"):
        k2_core_py.py_search_exact_roster_batch_numpy(unaligned_q, g)
    with pytest.raises(ValueError, match="aligned"):
        k2_core_py.py_search_exact_roster_batch_numpy(q, unaligned_q)

    # Read-only view over a writable base array: strict_readonly=True must reject the writable base!
    base_g = g.copy()
    ro_view = base_g.view()
    ro_view.setflags(write=False)
    assert base_g.flags.writeable and not ro_view.flags.writeable
    with pytest.raises(ValueError, match="base array is writeable"):
        k2_core_py.py_search_exact_roster_batch_numpy(q, ro_view, strict_readonly=True)
    snap_out = k2_core_py.py_search_exact_roster_batch_numpy(q, ro_view, strict_readonly=False, copy_if_writable=True)
    held_out = k2_core_py.py_search_exact_roster_batch_numpy(q, ro_view, strict_readonly=False, copy_if_writable=False)
    assert np.array_equal(snap_out[0], held_out[0])
    assert np.allclose(snap_out[1], held_out[1])
    assert np.allclose(snap_out[2], held_out[2])

    # Empty query batch with malformed/mismatched gallery width must fail closed.
    empty_q = np.empty((0, 4), dtype=np.float32)
    bad_g = np.empty((1, 2), dtype=np.float32)
    with pytest.raises(ValueError, match="dimensions must match"):
        k2_core_py.py_search_exact_roster_batch_numpy(empty_q, bad_g)
    zero_g = np.empty((0, 4), dtype=np.float32)
    with pytest.raises(ValueError, match="gallery must be non-empty"):
        k2_core_py.py_search_exact_roster_batch_numpy(empty_q, zero_g)


def test_margin_overflow_fails_closed():
    np = _require_module("numpy")
    k2_core_py = _require_module("k2_core_py")

    fmax = float(np.finfo(np.float32).max)
    q = np.array([[1.0, 0.0]], dtype=np.float32)
    g = np.array([[fmax, 0.0], [-fmax, 0.0]], dtype=np.float32)
    with pytest.raises(ValueError, match="non-finite similarity margin"):
        k2_core_py.py_search_exact_roster([1.0, 0.0], [fmax, 0.0, -fmax, 0.0], 2, 2)
    with pytest.raises(ValueError, match="non-finite similarity margin"):
        k2_core_py.py_search_exact_roster_batch_numpy(q, g)
    with pytest.raises(ValueError, match="non-finite similarity margin"):
        k2_core_py.py_search_exact_roster_batch_numpy(np.array([[-1.0, 0.0]], dtype=np.float32), g)


def test_phase3_benchmark_rss_helpers_distinguish_current_vs_peak():
    import importlib.util
    import sys

    bench_path = REPO_ROOT / "benchmarks" / "polyglot_phase3_benchmark.py"
    spec = importlib.util.spec_from_file_location("polyglot_phase3_benchmark", bench_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    cur_rss = mod._get_process_rss_bytes()
    peak_rss = mod._get_peak_rss_bytes()
    if sys.platform.startswith("linux"):
        assert isinstance(cur_rss, int) and cur_rss > 0
        assert isinstance(peak_rss, int) and peak_rss >= cur_rss
    elif sys.platform == "win32":
        assert cur_rss is None or (isinstance(cur_rss, int) and cur_rss > 0)
        assert peak_rss is None

    np_alloc = mod._estimate_native_alloc_bytes("numpy_blas", 20, 1000, 128)
    snap_alloc = mod._estimate_native_alloc_bytes("rust_snapshot_gil_free", 20, 1000, 128)
    zc_alloc = mod._estimate_native_alloc_bytes("rust_zerocopy_gil_held", 20, 1000, 128)
    assert np_alloc["total_estimated_native_bytes"] == 20 * 1000 * 4 * 2
    assert snap_alloc["input_snapshot_bytes"] == (20 * 128 + 1000 * 128) * 4
    assert zc_alloc["input_snapshot_bytes"] == 0
    assert snap_alloc["total_estimated_native_bytes"] > zc_alloc["total_estimated_native_bytes"]


