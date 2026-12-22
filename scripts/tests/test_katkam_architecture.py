"""Comprehensive architecture, invariant, sparse-execution, and contract tests for KATKAM."""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest
import torch
import torch.nn.functional as F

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
    model = KatkamPrime(embedding_dim=128, top_k=3).eval()
    manifest = export_embedding_onnx("prime", model, tmp_path / "onnx_out", embedding_dim=128, parity_inputs=2)
    assert manifest["production_approved"] is False
    assert manifest["max_abs_error"] < 1e-4
    assert len(manifest["sha256"]) == 64
