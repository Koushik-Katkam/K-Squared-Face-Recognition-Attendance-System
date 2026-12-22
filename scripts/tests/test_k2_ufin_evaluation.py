"""CPU-fast unit tests for K²-UFIN WP0 configs and WP1 evaluation package."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
K2_UFIN_DIR = REPO_ROOT / "research" / "k2_ufin"
if str(K2_UFIN_DIR) not in sys.path:
    sys.path.insert(0, str(K2_UFIN_DIR))

from evaluation import (
    ProtocolSample,
    ProtocolValidationError,
    calibrate_open_set_threshold,
    clustered_fpir_confidence,
    evaluate_open_set_max_score,
    evaluate_verification_pairs,
    measure_callable_latency,
    paired_clustered_bootstrap,
    summarize_ort_profile,
    validate_disjoint_protocol,
    validate_model_contract,
    validate_protocol_manifest,
    verify_execution_provider,
    verify_namespace_compatibility,
    verify_session_provider,
    zero_event_upper_bound_95,
)

_SHA_A = "a" * 64
_SHA_B = "b" * 64
_SHA_C = "c" * 64
_SHA_D = "d" * 64


def _sample(sample_id: str, identity_id: str, session: str, sha: str, split: str, role: str = "probe") -> dict:
    return {
        "sample_id": sample_id,
        "identity_id": identity_id,
        "capture_session": session,
        "device_id": "dev-1",
        "sha256": sha,
        "split": split,
        "role": role,
    }


def test_disjoint_protocol_passes_clean_four_splits():
    counts = validate_disjoint_protocol([
        _sample("s1", "id1", "ses1", _SHA_A, "train", "train"),
        _sample("s2", "id2", "ses2", _SHA_B, "dev"),
        _sample("s3", "id3", "ses3", _SHA_C, "calibration"),
        _sample("s4", "id4", "ses4", _SHA_D, "sealed_eval"),
    ])
    assert counts == {"calibration": 1, "dev": 1, "sealed_eval": 1, "train": 1}


def test_disjoint_protocol_rejects_image_identity_and_session_leakage():
    with pytest.raises(ProtocolValidationError, match="SHA-256 leakage"):
        validate_disjoint_protocol(
            [
                _sample("s1", "id1", "ses1", _SHA_A, "train", "train"),
                _sample("s2", "id2", "ses2", _SHA_A, "dev"),
            ],
            require_all_four_splits=False,
        )

    with pytest.raises(ProtocolValidationError, match="Identity leakage"):
        validate_disjoint_protocol(
            [
                _sample("s1", "id1", "ses1", _SHA_A, "train", "train"),
                _sample("s2", "id1", "ses2", _SHA_B, "sealed_eval"),
            ],
            require_all_four_splits=False,
        )

    with pytest.raises(ProtocolValidationError, match="Capture session leakage"):
        validate_disjoint_protocol(
            [
                _sample("s1", "id1", "ses1", _SHA_A, "calibration"),
                _sample("s2", "id2", "ses1", _SHA_B, "sealed_eval"),
            ],
            require_all_four_splits=False,
        )


def test_disjoint_protocol_enforces_four_partition_completeness():
    with pytest.raises(ProtocolValidationError, match="missing required partitions"):
        validate_disjoint_protocol([
            _sample("s1", "id1", "ses1", _SHA_A, "train", "train"),
            _sample("s2", "id2", "ses2", _SHA_B, "dev"),
            _sample("s3", "id3", "ses3", _SHA_C, "calibration"),
        ])


def test_disjoint_protocol_rejects_invalid_digest_and_split():
    with pytest.raises(ProtocolValidationError, match="Invalid SHA-256"):
        validate_disjoint_protocol([_sample("s1", "id1", "ses1", "not-a-hash", "train")])
    with pytest.raises(ProtocolValidationError, match="Invalid split"):
        validate_disjoint_protocol([_sample("s1", "id1", "ses1", _SHA_A, "holdout")])


def test_open_set_calibration_and_evaluation_max_over_roster():
    rng = np.random.default_rng(7)
    unknown_max = rng.uniform(0.0, 0.35, size=500)
    cal = calibrate_open_set_threshold(unknown_max, target_fpir=0.01, roster_size=175)
    assert cal.observed_fpir <= 0.01
    assert cal.sample_size_warning is None  # 500 >= ceil(3 / 0.01) = 300

    small_cal = calibrate_open_set_threshold(unknown_max[:50], target_fpir=0.01, roster_size=175)
    assert small_cal.sample_size_warning is not None

    known_sim = np.array([
        [0.90, 0.10, 0.05],
        [0.12, 0.82, 0.15],
        [0.10, 0.50, 0.11],  # wrong identity above threshold
    ])
    targets = np.array([0, 1, 2])
    unknown_sim = np.array([
        [0.10, 0.20, 0.15],
        [0.11, 0.05, 0.19],
    ])
    ev = evaluate_open_set_max_score(known_sim, targets, unknown_sim, threshold=0.40)
    assert ev.fpir == 0.0
    assert ev.zero_event_fpir_upper_bound_95 == pytest.approx(zero_event_upper_bound_95(2))
    assert ev.wrong_identity_accept_rate == pytest.approx(1.0 / 3.0)
    assert ev.fnir == pytest.approx(1.0 / 3.0)


def test_verification_pairs_wrapper():
    res = evaluate_verification_pairs(
        np.array([0.9, 0.8, 0.2, 0.1]),
        np.array([True, True, False, False]),
    )
    assert res["eer"] == 0.0
    assert res["tar_1e2"] == 1.0


def test_open_set_validation_guards_threshold_identity_and_roster():
    known_sim = np.array([[0.90, 0.10, 0.05], [0.12, 0.82, 0.15]])
    unknown_sim = np.array([[0.10, 0.20, 0.15]])
    targets = np.array([0, 1])

    for bad_thr in (float("nan"), float("inf"), float("-inf"), True, None):
        with pytest.raises(ValueError):
            evaluate_open_set_max_score(known_sim, targets, unknown_sim, threshold=bad_thr)

    for bad_targets in (np.array([-1, 1]), np.array([0, 3]), np.array([0.0, 1.0]), np.array([False, True])):
        with pytest.raises(ValueError):
            evaluate_open_set_max_score(known_sim, bad_targets, unknown_sim, threshold=0.4)

    cal_wrong_roster = calibrate_open_set_threshold(np.array([0.1, 0.2, 0.3]), target_fpir=0.5, roster_size=10)
    with pytest.raises(ValueError, match="roster_size"):
        evaluate_open_set_max_score(known_sim, targets, unknown_sim, calibration=cal_wrong_roster)

    cal_ok = calibrate_open_set_threshold(np.array([0.1, 0.2, 0.3]), target_fpir=0.5, roster_size=3)
    ev = evaluate_open_set_max_score(known_sim, targets, unknown_sim, calibration=cal_ok, expected_roster_size=3)
    assert ev.roster_size == 3
    with pytest.raises(ValueError, match="does not match calibration threshold"):
        evaluate_open_set_max_score(known_sim, targets, unknown_sim, threshold=0.99, calibration=cal_ok)


def test_paired_clustered_bootstrap_detects_improvement():
    clusters = np.repeat(np.arange(12), 5)
    base = np.zeros_like(clusters, dtype=np.float64)
    cand = np.full_like(clusters, 0.25, dtype=np.float64)
    out = paired_clustered_bootstrap(clusters, base, cand, iterations=200, seed=123)
    assert out.delta_point == pytest.approx(0.25)
    assert out.significantly_positive
    assert not out.significantly_negative
    assert out.cluster_count_warning is not None  # 12 < 30 clusters

    with pytest.raises(ValueError, match="confidence_level"):
        paired_clustered_bootstrap(clusters, base, cand, confidence_level=1.5)
    with pytest.raises(ValueError, match="non-finite|None"):
        bad_clusters = np.array([None, 1, 2], dtype=object)
        paired_clustered_bootstrap(bad_clusters, np.zeros(3), np.ones(3))
    with pytest.raises(ValueError, match="non-finite bootstrap delta"):
        paired_clustered_bootstrap(clusters, base, cand, metric_fn=lambda _: float("nan"), iterations=20)


def test_performance_provider_verification_and_latency():
    assert verify_execution_provider("CUDAExecutionProvider", ["CUDAExecutionProvider", "CPUExecutionProvider"]) == "CUDAExecutionProvider"
    with pytest.raises(RuntimeError, match="Refusing to label fallback"):
        verify_execution_provider("CUDAExecutionProvider", ["CPUExecutionProvider"])
    with pytest.raises(RuntimeError, match="not primary"):
        verify_execution_provider("CUDAExecutionProvider", ["CPUExecutionProvider", "CUDAExecutionProvider"])
    assert "secondary" in verify_execution_provider(
        "CUDAExecutionProvider",
        ["CPUExecutionProvider", "CUDAExecutionProvider"],
        require_primary=False,
    )

    class _FakeSession:
        def get_providers(self):
            return ["CPUExecutionProvider"]

    with pytest.raises(RuntimeError, match="Refusing to label fallback"):
        verify_session_provider(_FakeSession(), "CUDAExecutionProvider")

    summary = measure_callable_latency("noop", lambda: 1 + 1, warmup_runs=2, timed_runs=10)
    assert summary.warm_runs == 10
    assert summary.p50_ms >= 0.0
    assert summary.p99_ms >= summary.p50_ms


def test_model_contract_and_namespace_compatibility():
    base_raw = {
        "namespace": "k2_ufin_stage_b_128d_run3_distilled",
        "sha256": _SHA_A,
        "input_size": [112, 112],
        "channel_order": "RGB",
        "input_range": "[-1,1]",
        "embedding_dim": 128,
        "output_names": ["embedding", "quality", "pad_logits"],
        "production_approved": False,
    }
    c1 = validate_model_contract(base_raw)
    c2 = validate_model_contract({**base_raw})
    c_diff_weights = validate_model_contract({**base_raw, "sha256": _SHA_B})
    assert verify_namespace_compatibility(c1, c2) is True
    assert verify_namespace_compatibility(c1, c_diff_weights) is False


def test_wp0_configs_and_manifests_parse_cleanly():
    schema = json.loads((K2_UFIN_DIR / "configs" / "experiment_manifest.schema.json").read_text(encoding="utf-8"))
    required = set(schema["required"])
    for rel in (
        "configs/b3_identity_baseline.yaml",
        "experiment_manifests/b0_run3_scratch.yaml",
        "experiment_manifests/b1_run3_distilled.yaml",
    ):
        data = yaml.safe_load((K2_UFIN_DIR / rel).read_text(encoding="utf-8"))
        missing = required - set(data.keys())
        assert not missing, f"{rel} missing required manifest fields: {missing}"
        assert data["promotion"] != "auto_promote"


def test_ort_profile_operator_placement_classification():
    pure_gpu = [
        {"cat": "Node", "args": {"provider": "CUDAExecutionProvider"}},
        {"cat": "Node", "args": {"provider": "CUDAExecutionProvider"}},
        {"cat": "Session", "args": {}},
    ]
    s_gpu = summarize_ort_profile(pure_gpu, "CUDAExecutionProvider", require_pure_requested=True)
    assert s_gpu.classification == "pure_requested"
    assert s_gpu.total_nodes == 2
    assert s_gpu.cpu_fallback_nodes == 0

    mixed = [
        {"cat": "Node", "args": {"provider": "CUDAExecutionProvider"}},
        {"cat": "Node", "args": {"provider": "CPUExecutionProvider"}},
    ]
    s_mix = summarize_ort_profile(mixed, "CUDAExecutionProvider")
    assert s_mix.classification == "mixed_cpu_gpu"
    assert s_mix.cpu_fallback_nodes == 1
    assert s_mix.requested_fraction == pytest.approx(0.5)
    with pytest.raises(RuntimeError, match="mixed_cpu_gpu"):
        summarize_ort_profile(mixed, "CUDAExecutionProvider", require_pure_requested=True)

    fallback = [{"cat": "Node", "args": {"provider": "CPUExecutionProvider"}}]
    assert summarize_ort_profile(fallback, "CUDAExecutionProvider").classification == "fallback_only"
    with pytest.raises(ValueError, match="zero executed Node"):
        summarize_ort_profile([{"cat": "Session", "args": {}}], "CUDAExecutionProvider")


def test_clustered_fpir_confidence_uses_cluster_level_bounds():
    # 5 unknown clusters x 4 correlated frames each (20 probes total), 0 false accepts.
    clusters = np.repeat(np.arange(5), 4)
    scores = np.full(20, 0.20, dtype=np.float64)
    res_zero = clustered_fpir_confidence(clusters, scores, threshold=0.5, iterations=200, seed=1)
    assert res_zero.observed_fpir == 0.0
    assert res_zero.clusters == 5
    assert res_zero.total_probes == 20
    # Must be 3/5 = 0.60, NOT 3/20 = 0.15!
    assert res_zero.zero_event_cluster_upper_bound_95 == pytest.approx(0.6)
    assert res_zero.cluster_count_warning is not None

    scores_fa = scores.copy()
    scores_fa[:4] = 0.85  # entire cluster 0 false-accepts
    res_fa = clustered_fpir_confidence(clusters, scores_fa, threshold=0.5, iterations=300, seed=2)
    assert res_fa.observed_fpir == pytest.approx(0.2)
    assert res_fa.zero_event_cluster_upper_bound_95 is None
    assert res_fa.ci_high > res_fa.ci_low

    with pytest.raises(ValueError, match="threshold"):
        clustered_fpir_confidence(clusters, scores, threshold=float("nan"))
    with pytest.raises(ValueError, match="At least 2"):
        clustered_fpir_confidence(np.zeros(4), np.zeros(4), threshold=0.5)


def test_direct_protocol_sample_validation_roles_and_manifest():
    with pytest.raises(ProtocolValidationError, match="Invalid SHA-256"):
        ProtocolSample("s1", "id1", "ses1", "dev1", "bad-hash", "train", "train")
    with pytest.raises(ProtocolValidationError, match="Invalid split"):
        ProtocolSample("s1", "id1", "ses1", "dev1", _SHA_A, "unknown_split", "train")
    with pytest.raises(ProtocolValidationError, match="Invalid role"):
        ProtocolSample("s1", "id1", "ses1", "dev1", _SHA_A, "train", "bogus")

    # Role mismatch against split
    with pytest.raises(ProtocolValidationError, match="must have role 'train'"):
        validate_disjoint_protocol(
            [ProtocolSample("s1", "id1", "ses1", "dev1", _SHA_A, "train", "probe")],
            require_all_four_splits=False,
        )
    with pytest.raises(ProtocolValidationError, match="must have role 'gallery' or 'probe'"):
        validate_disjoint_protocol(
            [ProtocolSample("s1", "id1", "ses1", "dev1", _SHA_A, "sealed_eval", "train")],
            require_all_four_splits=False,
        )

    # Full manifest validation requires metadata + gallery and probe in every eval split
    def _mk(sid: str, iid: str, ses: str, ch: str, split: str, role: str) -> dict:
        return _sample(sid, iid, ses, ch * 64, split, role)

    good_manifest = {
        "protocol_id": "k2-test-proto",
        "version": "1.0",
        "hash_algorithm": "sha256",
        "samples": [
            _mk("t1", "i1", "s1", "1", "train", "train"),
            _mk("d1", "i2", "s2", "2", "dev", "gallery"),
            _mk("d2", "i2", "s2", "3", "dev", "probe"),
            _mk("c1", "i3", "s3", "4", "calibration", "gallery"),
            _mk("c2", "i3", "s3", "5", "calibration", "probe"),
            _mk("e1", "i4", "s4", "6", "sealed_eval", "gallery"),
            _mk("e2", "i4", "s4", "7", "sealed_eval", "probe"),
        ],
    }
    assert validate_protocol_manifest(good_manifest) == {
        "calibration": 2,
        "dev": 2,
        "sealed_eval": 2,
        "train": 1,
    }

    with pytest.raises(ProtocolValidationError, match="missing required fields"):
        validate_protocol_manifest({"protocol_id": "x"})
    with pytest.raises(ProtocolValidationError, match="missing required roles"):
        bad_manifest = {**good_manifest, "samples": good_manifest["samples"][:-1]}
        validate_protocol_manifest(bad_manifest)


def test_open_set_evaluator_integrates_cluster_aware_fpir():
    known_sim = np.array([[0.90, 0.10, 0.05], [0.12, 0.82, 0.15]])
    targets = np.array([0, 1])
    # 4 unknown clusters x 3 correlated frames = 12 unknown probes, 0 false accepts.
    unknown_sim = np.full((12, 3), 0.15, dtype=np.float64)
    u_clusters = np.repeat(np.arange(4), 3)
    ev = evaluate_open_set_max_score(
        known_sim,
        targets,
        unknown_sim,
        threshold=0.5,
        unknown_cluster_ids=u_clusters,
        fpir_bootstrap_iterations=200,
    )
    assert ev.clustered_fpir is not None
    assert ev.clustered_fpir.clusters == 4
    # Conservative cluster-level upper bound: 3 / 4 = 0.75 (NOT 3 / 12 = 0.25).
    assert ev.zero_event_fpir_upper_bound_95 == pytest.approx(0.75)
