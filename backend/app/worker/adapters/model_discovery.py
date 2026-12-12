"""
Shared ONNX model discovery + session helpers for worker adapters.

SCRFD/ArcFace (arcface_adapter) and SFace (recognizer_adapter) both resolve
model files from the same candidate locations and build CPU ONNX sessions;
that logic lived (drifted) in each adapter. One implementation here.
"""

from pathlib import Path
from typing import List, Optional, Sequence

import onnxruntime as ort

ort.disable_telemetry_events()


def repo_models_dir() -> Path:
    """backend/models relative to this adapters package (app/worker/adapters/)."""
    return Path(__file__).resolve().parent.parent.parent.parent / "models"


def model_candidates(filename: str, *, include_lab: bool = False, include_app: bool = False) -> List[Path]:
    """Ordered candidate locations for an ONNX weight file."""
    candidates = [
        Path("backend/models") / filename,
        Path("models") / filename,
        repo_models_dir() / filename,
    ]
    if include_app:
        candidates.append(Path("/app/models") / filename)
    if include_lab:
        candidates.append(Path("D:/K2-local-model-lab/weights") / filename)
    return candidates


def first_existing(candidates: Sequence[Path]) -> Optional[Path]:
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved.is_file():
            return resolved
    return None


def resolve_model_path(
    filename: str,
    explicit_path: Optional[Path] = None,
    *,
    include_lab: bool = False,
    include_app: bool = False,
) -> Path:
    """Resolve an explicit path, else the first existing candidate, else the repo default."""
    if explicit_path:
        resolved = Path(explicit_path).resolve()
        if resolved.is_file():
            return resolved
    found = first_existing(model_candidates(filename, include_lab=include_lab, include_app=include_app))
    if found is not None:
        return found
    return Path("backend/models") / filename


def cpu_session_options(num_threads: int = 2, *, quiet: bool = False) -> "ort.SessionOptions":
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = num_threads
    opts.inter_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    if quiet:
        opts.log_severity_level = 3
    return opts
