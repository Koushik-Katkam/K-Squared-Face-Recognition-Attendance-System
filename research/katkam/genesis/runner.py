"""Bounded GENESIS candidate runner enforcing external evaluator and credit caps."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Callable, Sequence

import torch.nn as nn

from .candidate_builder import build_candidate_model
from .lineage import LineageLedger
from .scheduler import ComputeCreditScheduler
from .search_space import CandidateConfig

ALLOWED_TRUSTED_FAMILIES: frozenset[str] = frozenset({"recognition", "hard_shared", "mmoe", "ple", "prime"})


def validate_trusted_candidate_config(cfg: CandidateConfig) -> None:
    """Restrict GENESIS strictly to typed, pre-approved model families (no unrestricted code)."""
    if not isinstance(cfg, CandidateConfig):
        raise TypeError("GENESIS accepts only typed CandidateConfig instances.")
    if cfg.family not in ALLOWED_TRUSTED_FAMILIES:
        raise ValueError(
            f"GENESIS refuses untrusted candidate family '{cfg.family}'. "
            f"Allowed trusted families: {sorted(ALLOWED_TRUSTED_FAMILIES)}."
        )


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class CandidateOutcome:
    candidate_id: str
    eligible: bool
    metrics: dict[str, float]
    param_count: int
    promotion_status: str
    wall_time_s: float = 0.0
    timed_out: bool = False
    exit_code: int = 0


_ISOLATED_WORKER_CODE = """
import importlib.util, json, sys
from pathlib import Path

payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
repo_root = payload["repo_root"]
sys.path.insert(0, str(Path(repo_root) / "research"))

from katkam.genesis.candidate_builder import build_candidate_model
from katkam.genesis.search_space import CandidateConfig

cfg = CandidateConfig(**payload["config"])
model, param_count = build_candidate_model(cfg, max_params=int(payload["max_params"]))

eval_path = Path(payload["evaluator_script"]).resolve()
spec = importlib.util.spec_from_file_location("k2_trusted_evaluator", str(eval_path))
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load evaluator script: {eval_path}")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
eligible, metrics = mod.evaluate_candidate(cfg, model)
result = {
    "eligible": bool(eligible),
    "metrics": {str(k): float(v) for k, v in dict(metrics).items()},
    "param_count": int(param_count),
    "promotion_status": "research_only",
}
Path(sys.argv[2]).write_text(json.dumps(result), encoding="utf-8")
"""


def run_candidate_isolated(
    cfg: CandidateConfig,
    *,
    evaluator_script: Path,
    repo_root: Path,
    trusted_evaluator_dir: Path | None = None,
    expected_evaluator_sha256: str | None = None,
    max_params: int = 25_000_000,
    timeout_seconds: float = 30.0,
) -> tuple[bool, dict[str, float], int, float, bool, int]:
    """
    Execute a single trusted typed candidate config + allowlisted external evaluator in an
    isolated subprocess with enforceable timeout, clean termination, and parent-measured
    wall-time accounting. Refuses unrestricted candidate code.
    Returns `(eligible, metrics, param_count, wall_time_s, timed_out, exit_code)`.
    """
    validate_trusted_candidate_config(cfg)
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive.")
    eval_path = evaluator_script.resolve()
    if not eval_path.is_file():
        raise FileNotFoundError(f"Trusted evaluator script not found: {eval_path}")
    if trusted_evaluator_dir is not None:
        allow_dir = trusted_evaluator_dir.resolve()
        if allow_dir not in eval_path.parents:
            raise PermissionError(
                f"Evaluator script '{eval_path}' is outside trusted_evaluator_dir '{allow_dir}'."
            )
    if expected_evaluator_sha256 is not None:
        actual_sha = _sha256_file(eval_path)
        if actual_sha.lower() != expected_evaluator_sha256.strip().lower():
            raise ValueError(
                f"Evaluator SHA-256 mismatch: expected {expected_evaluator_sha256}, got {actual_sha}."
            )

    with tempfile.TemporaryDirectory(prefix="katkam_genesis_") as tmpdir:
        in_file = Path(tmpdir) / "input.json"
        out_file = Path(tmpdir) / "output.json"
        in_file.write_text(
            json.dumps({
                "repo_root": str(repo_root.resolve()),
                "config": cfg.to_dict(),
                "max_params": int(max_params),
                "evaluator_script": str(eval_path),
            }),
            encoding="utf-8",
        )
        t0 = time.perf_counter()
        proc = subprocess.Popen(
            [sys.executable, "-c", _ISOLATED_WORKER_CODE, str(in_file), str(out_file)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        timed_out = False
        try:
            proc.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.terminate()
            try:
                proc.communicate(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
        wall_time_s = round(time.perf_counter() - t0, 4)
        exit_code = int(proc.returncode if proc.returncode is not None else -1)

        if timed_out or exit_code != 0 or not out_file.is_file():
            return False, {}, 0, wall_time_s, timed_out, exit_code

        parsed = json.loads(out_file.read_text(encoding="utf-8"))
        return (
            bool(parsed.get("eligible", False)),
            {str(k): float(v) for k, v in dict(parsed.get("metrics", {})).items()},
            int(parsed.get("param_count", 0)),
            wall_time_s,
            False,
            exit_code,
        )


class GenesisRunner:
    """
    Runs a bounded list of typed candidate configs through an immutable external evaluator.
    Supports isolated subprocess execution with parent-measured wall-time accounting and
    enforceable timeouts. Never modifies evaluator code and never auto-promotes candidates.
    """

    def __init__(
        self,
        scheduler: ComputeCreditScheduler,
        ledger_path: Path,
        evaluator_fn: Callable[[CandidateConfig, nn.Module], tuple[bool, dict[str, float], float]] | None = None,
        *,
        evaluator_script: Path | None = None,
        trusted_evaluator_dir: Path | None = None,
        expected_evaluator_sha256: str | None = None,
        repo_root: Path | None = None,
        timeout_seconds: float = 30.0,
        max_params: int = 25_000_000,
    ) -> None:
        if evaluator_fn is None and evaluator_script is None:
            raise ValueError("Provide either evaluator_fn or isolated evaluator_script.")
        self.scheduler = scheduler
        self.ledger = LineageLedger(ledger_path)
        self.evaluator_fn = evaluator_fn
        self.evaluator_script = evaluator_script
        self.trusted_evaluator_dir = trusted_evaluator_dir
        self.expected_evaluator_sha256 = expected_evaluator_sha256
        self.repo_root = repo_root or Path(__file__).resolve().parents[3]
        self.timeout_seconds = float(timeout_seconds)
        self.max_params = max_params

    def run_candidates(
        self,
        candidates: Sequence[tuple[str, str | None, str, CandidateConfig]],
        *,
        est_gpu_seconds_each: float = 0.0,
        est_cpu_seconds_each: float = 1.0,
    ) -> list[CandidateOutcome]:
        outcomes: list[CandidateOutcome] = []
        for cand_id, parent_id, hypothesis, cfg in candidates:
            validate_trusted_candidate_config(cfg)
            if not self.scheduler.can_allocate(gpu_seconds=est_gpu_seconds_each, cpu_seconds=est_cpu_seconds_each):
                break
            self.scheduler.allocate(gpu_seconds=est_gpu_seconds_each, cpu_seconds=est_cpu_seconds_each)
            if self.evaluator_script is not None:
                eligible, metrics, param_count, wall_s, timed_out, exit_code = run_candidate_isolated(
                    cfg,
                    evaluator_script=self.evaluator_script,
                    repo_root=self.repo_root,
                    trusted_evaluator_dir=self.trusted_evaluator_dir,
                    expected_evaluator_sha256=self.expected_evaluator_sha256,
                    max_params=self.max_params,
                    timeout_seconds=self.timeout_seconds,
                )
                actual_accounting_sec = wall_s
            else:
                t0 = time.perf_counter()
                model, param_count = build_candidate_model(cfg, max_params=self.max_params)
                assert self.evaluator_fn is not None
                eligible, metrics, reported_sec = self.evaluator_fn(cfg, model)
                wall_s = round(time.perf_counter() - t0, 4)
                # Use trusted parent-measured wall time when reported value is smaller or non-finite.
                actual_accounting_sec = max(wall_s, float(reported_sec)) if reported_sec == reported_sec else wall_s
                timed_out = False
                exit_code = 0

            entry = self.ledger.record(
                candidate_id=cand_id,
                parent_id=parent_id,
                hypothesis=hypothesis,
                cfg_dict=cfg.to_dict(),
                param_count=param_count,
                eligible=eligible,
                metrics=metrics,
                gpu_seconds_used=actual_accounting_sec,
            )
            outcomes.append(
                CandidateOutcome(
                    candidate_id=cand_id,
                    eligible=eligible,
                    metrics=entry.metrics,
                    param_count=param_count,
                    promotion_status=entry.promotion_status,
                    wall_time_s=wall_s,
                    timed_out=timed_out,
                    exit_code=exit_code,
                )
            )
        return outcomes
