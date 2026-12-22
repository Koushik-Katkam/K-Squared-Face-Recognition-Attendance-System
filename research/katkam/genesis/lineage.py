"""Content-hashed JSONL lineage ledger for reproducible GENESIS experiments."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class LineageEntry:
    candidate_id: str
    parent_id: str | None
    hypothesis: str
    config_sha256: str
    param_count: int
    eligible: bool
    metrics: dict[str, float]
    gpu_seconds_used: float
    created_at_utc: str
    promotion_status: str = "human_review_required"


class LineageLedger:
    """Append-only JSONL ledger recording every evaluated and failed candidate."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: list[LineageEntry] = []

    @staticmethod
    def hash_config(cfg_dict: Mapping[str, object]) -> str:
        payload = json.dumps(cfg_dict, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def record(
        self,
        *,
        candidate_id: str,
        parent_id: str | None,
        hypothesis: str,
        cfg_dict: Mapping[str, object],
        param_count: int,
        eligible: bool,
        metrics: Mapping[str, float],
        gpu_seconds_used: float,
    ) -> LineageEntry:
        entry = LineageEntry(
            candidate_id=candidate_id,
            parent_id=parent_id,
            hypothesis=hypothesis,
            config_sha256=self.hash_config(cfg_dict),
            param_count=param_count,
            eligible=eligible,
            metrics={k: float(v) for k, v in metrics.items()},
            gpu_seconds_used=float(gpu_seconds_used),
            created_at_utc=datetime.now(UTC).isoformat(),
            promotion_status="human_review_required" if eligible else "rejected",
        )
        self.entries.append(entry)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(entry), sort_keys=True) + "\n")
        return entry
