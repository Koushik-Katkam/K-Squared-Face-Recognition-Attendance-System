"""
K² FRS — Production Service Level Indicators (SLIs), Service Level Objectives (SLOs),
and Rolling-Window Error Budget Accounting (NEW-40).
"""

from collections import deque
from dataclasses import dataclass, field
import threading
import time
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Deque, Dict, Optional, Tuple


class AlertSeverity(str, Enum):
    P0_CRITICAL = "P0_CRITICAL"
    P1_HIGH = "P1_HIGH"
    P2_WARNING = "P2_WARNING"
    P3_INFO = "P3_INFO"


@dataclass
class ServiceLevelObjective:
    id: str
    name: str
    description: str
    target_percentage: float
    time_window_days: int
    sli_measurement_unit: str
    error_budget_percentage: float
    alert_burn_rate_1h: float
    # maxlen bounds memory for high-volume SLIs (api_availability records one
    # event per HTTP request); the time-window prune alone is not a bound
    # within a busy 30-day window.
    _events: Deque[Tuple[float, bool]] = field(default_factory=lambda: deque(maxlen=100_000))

    def _prune(self, now_ts: Optional[float] = None) -> None:
        cutoff = (now_ts or time.time()) - (self.time_window_days * 86400.0)
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()

    def record(self, is_bad: bool, timestamp: Optional[float] = None) -> None:
        now = timestamp if timestamp is not None else time.time()
        self._events.append((now, bool(is_bad)))
        self._prune(now)

    @property
    def total_events(self) -> int:
        self._prune()
        return len(self._events)

    @property
    def bad_events(self) -> int:
        self._prune()
        return sum(1 for _, is_bad in self._events if is_bad)

    @property
    def current_performance(self) -> Optional[float]:
        """Returns measured compliance percentage over the rolling window, or None when zero events recorded."""
        total = self.total_events
        if total == 0:
            return None
        good = total - self.bad_events
        return round((good / total) * 100.0, 3)

    @property
    def remaining_budget_percentage(self) -> Optional[float]:
        """Returns remaining error budget percentage, or None when unmeasured (NO_DATA)."""
        total = self.total_events
        if total == 0:
            return None
        bad = self.bad_events
        allowed_bad_events = total * (self.error_budget_percentage / 100.0)
        if allowed_bad_events <= 0:
            return 100.0 if bad == 0 else 0.0
        consumed_ratio = bad / allowed_bad_events
        return max(0.0, min(100.0, round((1.0 - consumed_ratio) * 100.0, 2)))

    @property
    def is_breached(self) -> bool:
        total = self.total_events
        if total == 0:
            return False
        bad = self.bad_events
        allowed_bad_events = total * (self.error_budget_percentage / 100.0)
        return bad > allowed_bad_events

    @property
    def status(self) -> str:
        if self.total_events == 0:
            return "NO_DATA"
        return "BREACHED" if self.is_breached else "PASSING"


class SLORegistry:
    """Thread-safe rolling-window SRE registry tracking measured SLO performance."""

    def __init__(self):
        self._lock = threading.Lock()
        self._slos: Dict[str, ServiceLevelObjective] = {
            "api_availability": ServiceLevelObjective(
                id="api_availability",
                name="API Control Plane Availability",
                description="Proportion of HTTP requests completed without 5xx server errors",
                target_percentage=99.9,
                time_window_days=30,
                sli_measurement_unit="percentage",
                error_budget_percentage=0.1,
                alert_burn_rate_1h=14.4,
            ),
            "sweep_latency_p95": ServiceLevelObjective(
                id="sweep_latency_p95",
                name="4K Classroom Sweep Inference Latency (P95)",
                description="Proportion of sweep frame jobs completing within 2500ms",
                target_percentage=95.0,
                time_window_days=7,
                sli_measurement_unit="milliseconds",
                error_budget_percentage=5.0,
                alert_burn_rate_1h=5.0,
            ),
            "decision_integrity": ServiceLevelObjective(
                id="decision_integrity",
                name="Human-in-the-Loop Review Invariant",
                description="Proportion of attendance marks confirmed by authorized faculty before commit",
                target_percentage=100.0,
                time_window_days=30,
                sli_measurement_unit="percentage",
                error_budget_percentage=0.0,
                alert_burn_rate_1h=0.0,
            ),
            "biometric_retention_purge": ServiceLevelObjective(
                id="biometric_retention_purge",
                name="Biometric Deletion SLA (DPDP Act)",
                description="Proportion of revoked biometric deletion sweeps confirmed without failure",
                target_percentage=100.0,
                time_window_days=30,
                sli_measurement_unit="percentage",
                error_budget_percentage=0.0,
                alert_burn_rate_1h=0.0,
            ),
            "false_accept_rate": ServiceLevelObjective(
                id="false_accept_rate",
                name="False Acceptance Rate (FAR)",
                description="Proportion of unauthorized face sightings rejected below identity match threshold",
                target_percentage=99.999,
                time_window_days=30,
                sli_measurement_unit="percentage",
                error_budget_percentage=0.001,
                alert_burn_rate_1h=1.0,
            ),
        }

    def record_event(self, slo_id: str, is_bad: bool = False, timestamp: Optional[float] = None) -> None:
        with self._lock:
            if slo_id in self._slos:
                self._slos[slo_id].record(is_bad=is_bad, timestamp=timestamp)

    def get_slo(self, slo_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            slo = self._slos.get(slo_id)
            if not slo:
                return None
            return self._serialize_slo(slo)

    def get_all_slos(self) -> Dict[str, Any]:
        with self._lock:
            slos_data = [self._serialize_slo(slo) for slo in self._slos.values()]
            breached_count = sum(1 for s in self._slos.values() if s.is_breached)
            measured_count = sum(1 for s in self._slos.values() if s.total_events > 0)
            if measured_count == 0:
                overall = "NO_DATA"
            elif breached_count > 0:
                overall = "ERROR_BUDGET_EXHAUSTED"
            else:
                overall = "HEALTHY"
            return {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "scope": "in_process_rolling_window",
                "total_slos": len(self._slos),
                "measured_slos": measured_count,
                "breached_slos": breached_count,
                "overall_health": overall,
                "objectives": slos_data,
            }

    @staticmethod
    def _serialize_slo(slo: ServiceLevelObjective) -> Dict[str, Any]:
        return {
            "id": slo.id,
            "name": slo.name,
            "description": slo.description,
            "time_window_days": slo.time_window_days,
            "target_percentage": slo.target_percentage,
            "error_budget_percentage": slo.error_budget_percentage,
            "current_performance": slo.current_performance,
            "total_events": slo.total_events,
            "bad_events": slo.bad_events,
            "remaining_budget_percentage": slo.remaining_budget_percentage,
            "is_breached": slo.is_breached,
            "status": slo.status,
        }


# Singleton registry instance
slo_registry = SLORegistry()
