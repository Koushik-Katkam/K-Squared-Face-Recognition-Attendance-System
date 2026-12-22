"""Comprehensive architecture, invariant, sparse-execution, and contract tests for KATKAM."""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
F = torch.nn.functional

REPO_ROOT = Path(__file__).resolve().parents[2]
RESEARCH_DIR = REPO_ROOT / "research"
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

from katkam.baselines import KatkamHardShared, KatkamMMoE, KatkamPLE
from katkam.blocks import count_trainable_parameters
from katkam.evolve import (
    DynamicSparseMaskScheduler,
    RouteBudgetConfig,
    check_route_budget,
    check_route_embedding_compatibility,
)
from katkam.export_onnx import export_embedding_onnx
from katkam.genesis import (
    ComputeBudget,
    ComputeCreditScheduler,
    GenesisRunner,
    build_candidate_model,
    sample_random_candidate,
)
from katkam.prime import (
    KatkamPrime,
    KatkamPrimeLoss,
    apply_pcgrad,
    compute_counterfactual_utility,
    compute_gradient_cosine_matrix,
)
from katkam.specialists import (
    ArcFaceHead,
    KatkamDetector,
    KatkamLandmarkSpecialist,
    KatkamPADSpecialist,
    KatkamQualitySpecialist,
    KatkamRecognitionSpecialist,
    KatkamTemporalSpecialist,
    RelationalDistillationLoss,
)


def test_detector_variants_full_shapes():
    x = torch.randn(1, 3, 640, 640)
    for variant in ("nano", "small", "base"):
        det = KatkamDetector(variant=variant).eval()
        with torch.no_grad():
            cls, box, lmk = det(x)
        # 2 * (80^2 + 40^2 + 20^2) = 16,800 anchors
        assert cls.shape == (1, 16800, 1)
        assert box.shape == (1, 16800, 4)
        assert lmk.shape == (1, 16800, 10)


def test_independent_specialists_forward_and_backward():
    x = torch.randn(2, 3, 112, 112)

    lmk_net = KatkamLandmarkSpecialist()
    lmk_out = lmk_net(x)
    assert lmk_out["landmarks"].shape == (2, 5, 2)
    assert lmk_out["log_var"].shape == (2, 5)
    lmk_out["landmarks"].sum().backward()

    rec = KatkamRecognitionSpecialist(embedding_dim=256)
    arc = ArcFaceHead(256, num_classes=10)
    distill = RelationalDistillationLoss()
    emb = rec(x)
    assert emb.shape == (2, 256)
    assert torch.allclose(emb.norm(dim=-1), torch.ones(2), atol=1e-4)
    loss = F.cross_entropy(arc(emb, torch.tensor([0, 3])), torch.tensor([0, 3])) + 0.3 * distill(emb, torch.randn(2, 128))
    loss.backward()

    qual = KatkamQualitySpecialist()
    q_out = qual(x)
    assert q_out["quality_score"].shape == (2, 1)
    assert q_out["sub_scores"].shape == (2, 4)
    assert (q_out["quality_score"] >= 0.0).all() and (q_out["quality_score"] <= 1.0).all()

    pad = KatkamPADSpecialist()
    p_out = pad(x)
    assert p_out.shape == (2, 2)
    p_out.sum().backward()

    temp = KatkamTemporalSpecialist(input_dim=128)
    t_out = temp(torch.randn(2, 5, 128))
    assert t_out["consistency_score"].shape == (2, 1)
    assert t_out["temporal_feature"].shape == (2, 128)


def test_baselines_b6_b7_b8_forward_and_normalized_embeddings():
    x = torch.randn(2, 3, 112, 112)
    for model in (KatkamHardShared(256), KatkamMMoE(256), KatkamPLE(256)):
        out = model(x)
        assert out["embedding"].shape == (2, 256)
        assert torch.allclose(out["embedding"].norm(dim=-1), torch.ones(2), atol=1e-4)
        assert out["quality_score"].shape == (2, 1)
        assert out["pad_logits"].shape == (2, 2)


def test_prime_true_sparse_execution_and_pad_safety_floor():
    model = KatkamPrime(embedding_dim=256, top_k=1).eval()
    calls = [0, 0, 0]

    def _make_hook(idx):
        def _hook(_mod, _inp, _out):
            calls[idx] += 1
        return _hook

    handles = [exp.register_forward_hook(_make_hook(i)) for i, exp in enumerate(model.shared_experts.experts)]
    try:
        x = torch.randn(2, 3, 112, 112)
        with torch.no_grad():
            out = model(x, sparse=True)
    finally:
        for h in handles:
            h.remove()

    # Mandatory PAD expert (index 0) MUST run, and at least one expert can be skipped.
    assert 0 in out["active_experts"]
    assert calls[0] == 1
    assert sum(calls) == len(out["active_experts"])
    assert out["embedding"].shape == (2, 256)


def test_prime_losses_counterfactual_pcgrad_and_cosine_monitor():
    model = KatkamPrime(embedding_dim=128, top_k=2)
    x = torch.randn(2, 3, 112, 112)
    out = model(x, sparse=False)
    l_id = out["embedding"].pow(2).sum()
    l_q = out["quality_score"].mean()
    l_p = out["pad_logits"].pow(2).mean()

    shared_params = list(model.shared_stem.parameters())
    cos_mat = compute_gradient_cosine_matrix({"rec": l_id, "pad": l_p}, shared_params)
    assert ("pad", "rec") in cos_mat

    deltas = compute_counterfactual_utility(
        loss_all=l_id,
        loss_without_expert_fn=lambda j: model(x, sparse=False, exclude_expert=j)["embedding"].pow(2).sum(),
        num_experts=len(model.shared_experts),
    )
    assert deltas.shape == (3,)

    prime_loss = KatkamPrimeLoss()(
        id_loss=l_id,
        quality_loss=l_q,
        pad_loss=l_p,
        expected_cost=out["expected_cost"],
        gate_weights=out["gate_weights"],
    )
    assert prime_loss.isfinite()

    model.zero_grad(set_to_none=True)
    apply_pcgrad([l_id, l_q, l_p], shared_params)
    assert any(p.grad is not None for p in shared_params)


def test_evolve_rigl_budget_and_compatibility():
    rec = KatkamRecognitionSpecialist(embedding_dim=128)
    sched = DynamicSparseMaskScheduler(rec, sparsity=0.5, drop_fraction=0.2)
    init_frac = sched.active_fraction()
    assert 0.48 <= init_frac <= 0.52

    loss = rec(torch.randn(2, 3, 112, 112)).sum()
    loss.backward()
    rewired = sched.step_rewire()
    assert rewired
    # Nonzero budget must remain invariant after rewiring.
    assert abs(sched.active_fraction() - init_frac) < 1e-4

    budget = RouteBudgetConfig(max_route_latency_ms=15.0, max_active_experts=2, max_peak_memory_mb=256.0, mandatory_pad_expert=0)
    ok, viol = check_route_budget([0, 1], {0: 4.0, 1: 5.0, 2: 8.0}, 180.0, budget)
    assert ok and not viol
    bad, viol2 = check_route_budget([1, 2], {0: 4.0, 1: 5.0, 2: 8.0}, 180.0, budget)
    assert not bad and any("Mandatory PAD" in v for v in viol2)

    a = torch.randn(16, 128)
    assert check_route_embedding_compatibility(a, a).compatible is True
    assert check_route_embedding_compatibility(a, -a).requires_new_namespace is True


def test_genesis_credit_cap_kill_switch_and_lineage(tmp_path: Path):
    rng = random.Random(42)
    sched = ComputeCreditScheduler(ComputeBudget(gpu_seconds=20.0, cpu_seconds=10.0, max_jobs=2))
    ledger_path = tmp_path / "lineage.jsonl"

    def fake_eval(cfg, model):
        return (True, {"param_count": float(count_trainable_parameters(model))}, 5.0)

    runner = GenesisRunner(sched, ledger_path, fake_eval, max_params=30_000_000)
    cands = [
        (f"cand-{i}", None, "Random config probe", sample_random_candidate(rng, family="prime"))
        for i in range(4)
    ]
    outcomes = runner.run_candidates(cands, est_gpu_seconds_each=8.0, est_cpu_seconds_each=1.0)
    # Hard cap max_jobs=2 stops execution after 2 candidates.
    assert len(outcomes) == 2
    assert all(o.promotion_status == "human_review_required" for o in outcomes)
    assert len(ledger_path.read_text(encoding="utf-8").strip().splitlines()) == 2

    sched.trigger_kill_switch()
    assert not sched.can_allocate(gpu_seconds=1.0)

    m, n_params = build_candidate_model(cands[0][3], max_params=30_000_000)
    assert n_params > 500_000
    assert m is not None


def test_katkam_prime_onnx_export_parity(tmp_path: Path):
    pytest.importorskip("onnx")
    pytest.importorskip("onnxruntime")
    model = KatkamPrime(embedding_dim=128, top_k=2).eval()
    dense_m = export_embedding_onnx(
        "prime",
        model,
        tmp_path / "onnx_dense",
        embedding_dim=128,
        export_mode="dense",
        routing_mode="batch",
        test_batch_sizes=(1, 2, 4),
        checkpoint_meta={"sparse_top_k": 2, "val_protocol": "identity_disjoint"},
        parity_inputs=1,
    )
    assert dense_m["export_mode"] == "dense"
    assert dense_m["dynamic_batch_supported"] is True
    assert dense_m["tested_batch_sizes"] == [1, 2, 4]
    assert dense_m["val_protocol"] == "identity_disjoint"
    assert dense_m["production_approved"] is False
    assert dense_m["max_abs_error"] < 1e-4

    sparse_m = export_embedding_onnx(
        "prime",
        model,
        tmp_path / "onnx_sparse",
        embedding_dim=128,
        export_mode="masked_dense_routed",
        routing_mode="batch",
        checkpoint_meta={"sparse_top_k": 2, "val_protocol": "identity_disjoint"},
        parity_inputs=1,
    )
    assert sparse_m["export_mode"] == "masked_dense_routed"
    assert sparse_m["true_sparse_skipping"] is False
    assert sparse_m["execution_semantics"] == "masked_dense_all_experts_evaluated"
    assert sparse_m["dynamic_batch_supported"] is False
    assert sparse_m["tested_batch_sizes"] == [1]
    assert sparse_m["sparse_top_k"] == 2
    assert sparse_m["production_approved"] is False
    assert sparse_m["max_abs_error"] < 1e-4


def test_prime_per_image_vs_batch_routing_and_evolve_mask_persistence():
    model = KatkamPrime(embedding_dim=128, top_k=1).eval()
    x = torch.randn(4, 3, 112, 112)
    out_b = model(x, sparse=True, routing_mode="batch", measure_expert_time=True)
    out_p = model(x, sparse=True, routing_mode="per_image", measure_expert_time=True)
    assert out_b["routing_stats"]["mode"] == "batch"
    assert out_p["routing_stats"]["mode"] == "per_image"
    assert isinstance(out_p["routing_stats"]["expert_exec_ms"], dict)
    assert isinstance(out_p["routing_stats"]["expert_sample_counts"], dict)
    with pytest.raises(ValueError, match="Unsupported routing_mode"):
        model(x, sparse=True, routing_mode="invalid_mode")

    sched_a = DynamicSparseMaskScheduler(model, sparsity=0.5)
    saved = sched_a.state_dict()
    sched_b = DynamicSparseMaskScheduler(model, sparsity=0.2)
    sched_b.load_state_dict(saved)
    assert abs(sched_b.active_fraction() - sched_a.active_fraction()) < 1e-6


def test_genesis_isolated_worker_and_timeout_termination(tmp_path: Path):
    from katkam.genesis.runner import run_candidate_isolated

    rng = random.Random(7)
    cfg = sample_random_candidate(rng, family="prime")

    good_eval = tmp_path / "trusted_eval.py"
    good_eval.write_text(
        "def evaluate_candidate(cfg, model):\n"
        "    return True, {'sanity': 1.0}\n",
        encoding="utf-8",
    )
    eligible, metrics, param_count, wall_s, timed_out, exit_code = run_candidate_isolated(
        cfg, evaluator_script=good_eval, repo_root=REPO_ROOT, max_params=30_000_000, timeout_seconds=30.0
    )
    assert eligible is True and timed_out is False and exit_code == 0
    assert metrics == {"sanity": 1.0} and param_count > 500_000 and wall_s > 0.0

    slow_eval = tmp_path / "slow_eval.py"
    slow_eval.write_text(
        "import time\n"
        "def evaluate_candidate(cfg, model):\n"
        "    time.sleep(10)\n"
        "    return True, {'sanity': 1.0}\n",
        encoding="utf-8",
    )
    eligible2, _, _, _, timed_out2, _ = run_candidate_isolated(
        cfg, evaluator_script=slow_eval, repo_root=REPO_ROOT, max_params=30_000_000, timeout_seconds=0.8
    )
    assert eligible2 is False and timed_out2 is True

    # Reject evaluator outside trusted_evaluator_dir allowlist and SHA-256 mismatch.
    allow_dir = tmp_path / "allowlist"
    allow_dir.mkdir()
    with pytest.raises(PermissionError, match="outside trusted_evaluator_dir"):
        run_candidate_isolated(
            cfg,
            evaluator_script=good_eval,
            repo_root=REPO_ROOT,
            trusted_evaluator_dir=allow_dir,
        )
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        run_candidate_isolated(
            cfg,
            evaluator_script=good_eval,
            repo_root=REPO_ROOT,
            expected_evaluator_sha256="0" * 64,
        )


def test_chunked_val_parity_and_dataset_prep_four_partitions(tmp_path: Path, monkeypatch):
    import argparse
    import json
    from PIL import Image
    import numpy as np
    from katkam.evaluate_checkpoint import evaluate_checkpoint
    from katkam.prepare_dataset import prepare_four_partition_manifest
    from katkam.train import compute_identity_disjoint_val_score, run_training

    # Verify chunked validation matches exact full pairwise matrix.
    rng = np.random.default_rng(9)
    embs = torch.from_numpy(rng.standard_normal((25, 16)).astype(np.float32))
    labels = torch.tensor([i % 5 for i in range(25)], dtype=torch.long)
    small_chunk = compute_identity_disjoint_val_score(embs, labels, chunk_size=4)
    full_chunk = compute_identity_disjoint_val_score(embs, labels, chunk_size=100)
    assert small_chunk == full_chunk

    # Verify 4-partition open-set dataset preparation (12+ IDs, exact cross-ID dup FULLY excluded,
    # distinct enrolled vs unknown IDs, and NO fabricated capture_session metadata).
    data_dir = tmp_path / "raw_licensed"
    collided_bytes = None
    for i in range(14):
        d = data_dir / f"person_{i:02d}"
        d.mkdir(parents=True)
        for j in range(3):
            p = d / f"shot_{j}.png"
            arr = rng.integers(0, 255, size=(32, 32, 3), dtype=np.uint8)
            Image.fromarray(arr).save(p)
            if i == 0 and j == 0:
                collided_bytes = p.read_bytes()
    # Add an exact cross-identity collision (BOTH occurrences MUST be excluded from manifest!).
    (data_dir / "person_01" / "dup_of_0.png").write_bytes(collided_bytes)

    manifest_path = tmp_path / "protocol_manifest.json"
    collision_path = tmp_path / "private_collisions.json"
    summary = prepare_four_partition_manifest(
        data_dir, manifest_path, seed=42, collision_report_path=collision_path
    )
    assert summary["cross_identity_exact_collision_hashes"] == 1
    assert summary["cross_identity_exact_files_excluded"] == 2
    assert summary["capture_session_source"] == "unspecified"
    assert set(summary["split_counts"].keys()) == {"train", "dev", "calibration", "sealed_eval"}
    assert collision_path.is_file()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert all(s["capture_session"] is None for s in manifest["samples"])
    col_data = json.loads(collision_path.read_text(encoding="utf-8"))
    excluded_sha = col_data["cross_identity_exact_sha256_excluded"][0]
    assert all(s["sha256"] != excluded_sha for s in manifest["samples"])

    # Verify enrolled vs unknown identities are strictly disjoint inside calibration & sealed_eval.
    for sp in ("calibration", "sealed_eval"):
        enr = {s["identity_id"] for s in manifest["samples"] if s["split"] == sp and s["open_set_group"] == "enrolled"}
        unk = {s["identity_id"] for s in manifest["samples"] if s["split"] == sp and s["open_set_group"] == "unknown"}
        assert len(enr) >= 2 and len(unk) >= 2 and not (enr & unk)
        assert all(s["role"] == "probe" for s in manifest["samples"] if s["split"] == sp and s["open_set_group"] == "unknown")

    # End-to-end authoritative-manifest smoke-train (loads ONLY train+dev) + frozen evaluator!
    monkeypatch.setenv("K2_DATASET_BASE_DIR", str(tmp_path))
    out_dir = tmp_path / "manifest_train"
    train_args = argparse.Namespace(
        family="recognition",
        data_dir=data_dir,
        protocol_manifest=manifest_path,
        output_dir=out_dir,
        labels_jsonl=None,
        val_protocol="identity_disjoint",
        max_val_samples=128,
        embedding_dim=128,
        epochs=1,
        warmup_epochs=1,
        batch_size=4,
        lr=1e-3,
        weight_decay=1e-4,
        sparse_top_k=2,
        sparse_prime=False,
        routing_mode="batch",
        use_counterfactual_utility=False,
        use_pcgrad=False,
        rigl_sparsity=0.0,
        rigl_every=10,
        distill=False,
        teacher_onnx=None,
        teacher_sha256=None,
        teacher_input_range="rgb255",
        device="cpu",
        num_workers=0,
        seed=42,
        resume=False,
    )
    rec = run_training(train_args)
    assert rec["split_meta"]["source"] == "protocol_manifest"
    assert rec["split_meta"]["calibration_and_sealed_eval_loaded"] is False
    assert rec["split_meta"]["identity_overlap"] == 0

    eval_report = evaluate_checkpoint(
        out_dir / "katkam_recognition_best.pt",
        manifest_path,
        data_dir,
        target_fpir=0.5,
        device_str="cpu",
    )
    assert eval_report["production_approved"] is False
    assert eval_report["capture_session_disjoint_verified"] is False
    m = eval_report["sealed_eval_metrics"]
    for key in ("top1_closed_set", "eer", "tar_1e2", "fpir", "fnir", "wrong_identity_accept_rate", "clustered_fpir"):
        assert key in m


def test_katkam_cpu_smoke_train_disjoint_masks_and_checkpoint_resume(tmp_path: Path, monkeypatch):
    import argparse
    import json
    from PIL import Image
    import numpy as np
    from katkam.train import run_training

    data_dir = tmp_path / "synth_data"
    labels_path = tmp_path / "labels.jsonl"
    label_lines = []
    rng = np.random.default_rng(11)
    for id_i in range(4):
        d = data_dir / f"id_{id_i:02d}"
        d.mkdir(parents=True)
        for img_i in range(2):
            p = d / f"img_{img_i}.png"
            arr = rng.integers(0, 255, size=(112, 112, 3), dtype=np.uint8)
            Image.fromarray(arr).save(p)
            if img_i == 0:
                label_lines.append(json.dumps({
                    "rel_path": f"id_{id_i:02d}/img_{img_i}.png",
                    "quality": 0.75,
                    "pad_label": id_i % 2,
                }))
    labels_path.write_text("\n".join(label_lines), encoding="utf-8")

    # resolve_safe_path checks K2_DATASET_BASE_DIR — scope cleanly to tmp_path.
    monkeypatch.setenv("K2_DATASET_BASE_DIR", str(tmp_path))
    out_dir = tmp_path / "train_out"

    args1 = argparse.Namespace(
        family="prime",
        data_dir=data_dir,
        output_dir=out_dir,
        labels_jsonl=labels_path,
        val_protocol="identity_disjoint",
        embedding_dim=128,
        epochs=1,
        warmup_epochs=1,
        batch_size=4,
        lr=1e-3,
        weight_decay=1e-4,
        sparse_top_k=2,
        sparse_prime=True,
        routing_mode="per_image",
        use_counterfactual_utility=True,
        use_pcgrad=True,
        rigl_sparsity=0.5,
        rigl_every=1,
        distill=False,
        teacher_onnx=None,
        teacher_sha256=None,
        teacher_input_range="rgb255",
        device="cpu",
        num_workers=0,
        seed=42,
        resume=False,
    )
    rec1 = run_training(args1)
    assert rec1["epoch"] == 1
    assert rec1["split_meta"]["identity_overlap"] == 0
    assert rec1["use_counterfactual_utility"] is True
    assert rec1["use_pcgrad"] is True
    ckpt_last = out_dir / "katkam_prime_last.pt"
    assert ckpt_last.is_file()
    saved = torch.load(ckpt_last, map_location="cpu", weights_only=True)
    assert saved["production_approved"] is False
    assert saved["evolve_masks"] is not None

    args2 = argparse.Namespace(**{**vars(args1), "epochs": 2, "resume": True})
    rec2 = run_training(args2)
    assert rec2["epoch"] == 2
    assert rec2["split_meta"]["identity_overlap"] == 0
