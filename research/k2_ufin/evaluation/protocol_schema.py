"""Strict 4-partition protocol validation rejecting identity, image, and session leakage."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Mapping

ALLOWED_SPLITS: frozenset[str] = frozenset({"train", "dev", "calibration", "sealed_eval"})
ALLOWED_ROLES: frozenset[str] = frozenset({"gallery", "probe", "train"})
EVAL_SPLITS: frozenset[str] = frozenset({"dev", "calibration", "sealed_eval"})
REQUIRED_MANIFEST_FIELDS: tuple[str, ...] = ("protocol_id", "version", "hash_algorithm", "samples")


class ProtocolValidationError(ValueError):
    """Raised when an evaluation protocol violates disjointness or metadata requirements."""


def _validate_non_empty_str(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProtocolValidationError(f"Protocol sample field '{field}' must be a non-empty string.")
    return value.strip()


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

    def __post_init__(self) -> None:
        sample_id = _validate_non_empty_str(self.sample_id, "sample_id")
        identity_id = _validate_non_empty_str(self.identity_id, "identity_id")
        capture_session = _validate_non_empty_str(self.capture_session, "capture_session")
        device_id = _validate_non_empty_str(self.device_id, "device_id")
        sha_raw = _validate_non_empty_str(self.sha256, "sha256").lower()
        if len(sha_raw) != 64 or any(ch not in "0123456789abcdef" for ch in sha_raw):
            raise ProtocolValidationError(f"Invalid SHA-256 digest for sample '{sample_id}'.")
        split = _validate_non_empty_str(self.split, "split")
        if split not in ALLOWED_SPLITS:
            raise ProtocolValidationError(
                f"Invalid split '{split}'. Allowed splits: {sorted(ALLOWED_SPLITS)}."
            )
        role = _validate_non_empty_str(self.role, "role")
        if role not in ALLOWED_ROLES:
            raise ProtocolValidationError(f"Invalid role '{role}' for sample '{sample_id}'.")
        object.__setattr__(self, "sample_id", sample_id)
        object.__setattr__(self, "identity_id", identity_id)
        object.__setattr__(self, "capture_session", capture_session)
        object.__setattr__(self, "device_id", device_id)
        object.__setattr__(self, "sha256", sha_raw)
        object.__setattr__(self, "split", split)
        object.__setattr__(self, "role", role)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, object]) -> "ProtocolSample":
        required = ("sample_id", "identity_id", "capture_session", "device_id", "sha256", "split")
        missing = [k for k in required if not isinstance(raw.get(k), str) or not str(raw[k]).strip()]
        if missing:
            raise ProtocolValidationError(f"Protocol sample missing required fields: {missing}")
        return cls(
            sample_id=str(raw["sample_id"]),
            identity_id=str(raw["identity_id"]),
            capture_session=str(raw["capture_session"]),
            device_id=str(raw["device_id"]),
            sha256=str(raw["sha256"]),
            split=str(raw["split"]),
            role=str(raw.get("role", "probe")),
        )


def validate_disjoint_protocol(
    samples: Iterable[ProtocolSample | Mapping[str, object]],
    *,
    require_unseen_identities: bool = True,
    require_disjoint_sessions: bool = True,
    require_all_four_splits: bool = True,
    require_valid_partition_roles: bool = True,
    require_eval_gallery_and_probe: bool = False,
) -> dict[str, int]:
    """
    Verify zero cross-split leakage of images, capture sessions, and (by default) identities,
    enforce completeness across all four required partitions (`train`, `dev`, `calibration`,
    `sealed_eval`), and validate partition/role compatibility.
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
    roles_by_split: dict[str, set[str]] = defaultdict(set)

    for s in parsed:
        if s.sample_id in sample_ids_seen:
            raise ProtocolValidationError(f"Duplicate sample_id '{s.sample_id}'.")
        if require_valid_partition_roles:
            if s.split == "train" and s.role != "train":
                raise ProtocolValidationError(
                    f"Sample '{s.sample_id}' in split 'train' must have role 'train', got '{s.role}'."
                )
            if s.split in EVAL_SPLITS and s.role not in {"gallery", "probe"}:
                raise ProtocolValidationError(
                    f"Sample '{s.sample_id}' in split '{s.split}' must have role 'gallery' or 'probe', got '{s.role}'."
                )
        sample_ids_seen.add(s.sample_id)
        sha_to_splits[s.sha256].add(s.split)
        id_to_splits[s.identity_id].add(s.split)
        session_to_splits[s.capture_session].add(s.split)
        counts[s.split] += 1
        roles_by_split[s.split].add(s.role)

    if require_all_four_splits:
        missing_splits = sorted(ALLOWED_SPLITS - set(counts.keys()))
        if missing_splits:
            raise ProtocolValidationError(
                f"Protocol is incomplete; missing required partitions: {missing_splits}."
            )

    if require_eval_gallery_and_probe:
        for sp in sorted(EVAL_SPLITS):
            if sp in counts:
                missing_roles = sorted({"gallery", "probe"} - roles_by_split[sp])
                if missing_roles:
                    raise ProtocolValidationError(
                        f"Evaluation split '{sp}' is missing required roles: {missing_roles}."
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


def validate_protocol_manifest(manifest: Mapping[str, object]) -> dict[str, int]:
    """Validate protocol manifest metadata completeness and all four disjoint partitions."""
    missing = [k for k in REQUIRED_MANIFEST_FIELDS if k not in manifest or manifest[k] is None]
    if missing:
        raise ProtocolValidationError(f"Protocol manifest missing required fields: {missing}.")
    for key in ("protocol_id", "version", "hash_algorithm"):
        _validate_non_empty_str(manifest[key], key)
    if str(manifest["hash_algorithm"]).strip().lower() != "sha256":
        raise ProtocolValidationError("Protocol manifest hash_algorithm must be 'sha256'.")
    samples = manifest["samples"]
    if not isinstance(samples, Iterable) or isinstance(samples, (str, bytes, Mapping)):
        raise ProtocolValidationError("Protocol manifest 'samples' must be a sequence of sample entries.")
    return validate_disjoint_protocol(
        samples,
        require_unseen_identities=True,
        require_disjoint_sessions=True,
        require_all_four_splits=True,
        require_valid_partition_roles=True,
        require_eval_gallery_and_probe=True,
    )
