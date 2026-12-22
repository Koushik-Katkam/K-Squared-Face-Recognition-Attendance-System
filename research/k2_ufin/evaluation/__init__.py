"""Candidate-independent evaluation tooling for K²-UFIN research (WP1)."""

from .metrics import (
    OpenSetCalibration,
    OpenSetEvaluation,
    calibrate_open_set_threshold,
    evaluate_open_set_max_score,
    evaluate_verification_pairs,
    zero_event_upper_bound_95,
)
from .model_contract import ModelContract, validate_model_contract, verify_namespace_compatibility
from .performance import (
    LatencySummary,
    measure_callable_latency,
    verify_execution_provider,
    verify_session_provider,
)
from .protocol_schema import (
    ALLOWED_SPLITS,
    ProtocolSample,
    ProtocolValidationError,
    validate_disjoint_protocol,
)
from .statistics import PairedBootstrapResult, paired_clustered_bootstrap

__all__ = [
    "ALLOWED_SPLITS",
    "LatencySummary",
    "ModelContract",
    "OpenSetCalibration",
    "OpenSetEvaluation",
    "PairedBootstrapResult",
    "ProtocolSample",
    "ProtocolValidationError",
    "calibrate_open_set_threshold",
    "evaluate_open_set_max_score",
    "evaluate_verification_pairs",
    "measure_callable_latency",
    "paired_clustered_bootstrap",
    "validate_disjoint_protocol",
    "validate_model_contract",
    "verify_execution_provider",
    "verify_namespace_compatibility",
    "verify_session_provider",
    "zero_event_upper_bound_95",
]
