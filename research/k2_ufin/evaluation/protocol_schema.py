"""Strict 4-partition protocol validation rejecting identity, image, and session leakage."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Mapping

ALLOWED_SPLITS: frozenset[str] = frozenset({"train", "dev", "calibration", "sealed_eval"})


class ProtocolValidationError(ValueError):
    """Raised when an evaluation protocol violates disjointness or metadata requirements."""


@dataclass(frozen=True)
class ProtocolSample:
    """Single sample entry using opaque pseudonymous identifiers (no raw PII)."""

    sample_id: str
    identity_id: str
    capture_session: str
    device_id: str
    sha256: str
    split: str
    role: str = "probe"  # "gallery", "probe", or "train"

    @classmethod
    def from_mapping(cls, raw: Mapping[str, object]) -> "ProtocolSample":
        required = ("sample_id", "identity_id", "capture_session", "device_id", "sha256", "split")
        missing = [k for k in required if not isinstance(raw.get(k), str) or not str(raw[k]).strip()]
        if missing:
            raise ProtocolValidationError(f"Protocol sample missing required fields: {missing}")
        sha = str(raw["sha256"]).strip().lower()
        if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha):
            raise ProtocolValidationError(f"Invalid SHA-256 digest for sample '{raw['sample_id']}'.")
        split = str(raw["split"]).strip()
        if split not in ALLOWED_SPLITS:
            raise ProtocolValidationError(
                f"Invalid split '{split}'. Allowed splits: {sorted(ALLOWED_SPLITS)}."
            )
        role = str(raw.get("role", "probe")).strip()
        if role not in {"gallery", "probe", "train"}:
            raise ProtocolValidationError(f"Invalid role '{role}' for sample '{raw['sample_id']}'.")
        return cls(
            sample_id=str(raw["sample_id"]).strip(),
            identity_id=str(raw["identity_id"]).strip(),
            capture_session=str(raw["capture_session"]).strip(),
            device_id=str(raw["device_id"]).strip(),
            sha256=sha,
            split=split,
            role=role,
        )


def validate_disjoint_protocol(
    samples: Iterable[ProtocolSample | Mapping[str, object]],
    *,
    require_unseen_identities: bool = True,
    require_disjoint_sessions: bool = True,
    require_all_four_splits: bool = True,
) -> dict[str, int]:
    """
    Verify zero cross-split leakage of images, capture sessions, and (by default) identities,
    and (by default) enforce completeness across all four required partitions:
    `train`, `dev`, `calibration`, and `sealed_eval`.
    """
    parsed = [
        s if isinstance(s, ProtocolSample) else ProtocolSample.from_mapping(s)
        for s in samples
    ]
    if not parsed:
        raise ProtocolValidationError("Protocol contains zero samples.")

    sample_ids_seen: set[str] = set()
    sha_to_splits: dict[str, set[str]] = defaultdict(set)
    id_to_splits: dict[str, set[str]] = defaultdict(set)
    session_to_splits: dict[str, set[str]] = defaultdict(set)
    counts: dict[str, int] = defaultdict(int)

    for s in parsed:
        if s.sample_id in sample_ids_seen:
            raise ProtocolValidationError(f"Duplicate sample_id '{s.sample_id}'.")
        sample_ids_seen.add(s.sample_id)
        sha_to_splits[s.sha256].add(s.split)
        id_to_splits[s.identity_id].add(s.split)
        session_to_splits[s.capture_session].add(s.split)
        counts[s.split] += 1

    if require_all_four_splits:
        missing_splits = sorted(ALLOWED_SPLITS - set(counts.keys()))
        if missing_splits:
            raise ProtocolValidationError(
                f"Protocol is incomplete; missing required partitions: {missing_splits}."
            )

    leaked_hashes = sorted(h for h, sp in sha_to_splits.items() if len(sp) > 1)
    if leaked_hashes:
        raise ProtocolValidationError(
            f"Image SHA-256 leakage across splits detected ({len(leaked_hashes)} duplicated digests)."
        )

    if require_unseen_identities:
        leaked_ids = sorted(uid for uid, sp in id_to_splits.items() if len(sp) > 1)
        if leaked_ids:
            raise ProtocolValidationError(
                f"Identity leakage across splits detected ({len(leaked_ids)} overlapping identities)."
            )

    if require_disjoint_sessions:
        leaked_sessions = sorted(ses for ses, sp in session_to_splits.items() if len(sp) > 1)
        if leaked_sessions:
            raise ProtocolValidationError(
                f"Capture session leakage across splits detected ({len(leaked_sessions)} overlapping sessions)."
            )

    return {split: counts[split] for split in sorted(counts)}
