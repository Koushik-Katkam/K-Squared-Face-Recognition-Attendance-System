"""Model manifest contract and embedding-namespace compatibility checks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class ModelContract:
    """Immutable inference contract binding weights, preprocessing, and namespace."""

    namespace: str
    sha256: str
    input_size: tuple[int, int]
    channel_order: str
    input_range: str
    embedding_dim: int
    output_names: tuple[str, ...]
    production_approved: bool


def validate_model_contract(raw: Mapping[str, object]) -> ModelContract:
    """Fail-closed validation of a model contract mapping."""
    required = ("namespace", "sha256", "input_size", "channel_order", "input_range", "embedding_dim", "output_names")
    missing = [k for k in required if k not in raw or raw[k] is None]
    if missing:
        raise ValueError(f"Model contract missing required fields: {missing}")

    sha = str(raw["sha256"]).strip().lower()
    if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha):
        raise ValueError("Model contract sha256 must be a 64-character lowercase hex digest.")

    raw_size = raw["input_size"]
    if not isinstance(raw_size, (list, tuple)) or len(raw_size) != 2 or any(int(v) <= 0 for v in raw_size):
        raise ValueError("Model contract input_size must be a 2-tuple of positive ints.")

    channel_order = str(raw["channel_order"]).strip().upper()
    if channel_order not in {"RGB", "BGR"}:
        raise ValueError(f"Unsupported channel_order '{channel_order}'.")

    embedding_dim = int(raw["embedding_dim"])
    if embedding_dim <= 0:
        raise ValueError("embedding_dim must be positive.")

    outputs = tuple(str(o).strip() for o in raw["output_names"] if str(o).strip())
    if not outputs:
        raise ValueError("output_names must contain at least one output tensor name.")

    return ModelContract(
        namespace=str(raw["namespace"]).strip(),
        sha256=sha,
        input_size=(int(raw_size[0]), int(raw_size[1])),
        channel_order=channel_order,
        input_range=str(raw["input_range"]).strip(),
        embedding_dim=embedding_dim,
        output_names=outputs,
        production_approved=bool(raw.get("production_approved", False)),
    )


def verify_namespace_compatibility(enrolled: ModelContract, candidate: ModelContract) -> bool:
    """
    Equal embedding dimension does NOT imply compatibility across weights or preprocessing.
    Only identical namespace, SHA-256, input shape/order/range, and embedding dim match.
    """
    return (
        enrolled.namespace == candidate.namespace
        and enrolled.sha256 == candidate.sha256
        and enrolled.input_size == candidate.input_size
        and enrolled.channel_order == candidate.channel_order
        and enrolled.input_range == candidate.input_range
        and enrolled.embedding_dim == candidate.embedding_dim
    )
