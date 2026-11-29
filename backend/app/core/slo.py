"""
K² FRS — Production Service Level Indicators (SLIs), Service Level Objectives (SLOs),
and Error Budget Accounting.
Authoritative register for SRE governance, latency monitoring, and automated alerts.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import threading
import time
from typing import Any, Dict, List, Optional


class AlertSeverity(str, Enum):
    P0_CRITICAL = "P0_CRITICAL"   # Immediate page, service disruption or privacy invariant breach
    P1_HIGH = "P1_HIGH"           # Fast burn rate, degraded latency or queue accumulation
    P2_WARNING = "P2_WARNING"     # Moderate budget burn, retryable failures elevated
    P3_INFO = "P3_INFO"           # Operational telemetry info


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
    current_performance: float = 100.0
    total_events: int = 0
    bad_events: int = 0

    @property
    def remaining_budget_percentage(self) -> float:
        """Calculates remaining error budget percentage (100% = full budget intact, 0% = budget exhausted)."""
        if self.total_events == 0:
            return 100.0
        allowed_bad_events = self.total_events * (self.error_budget_percentage / 100.0)
        if allowed_bad_events <= 0:
            return 100.0 if self.bad_events == 0 else 0.0
        consumed_ratio = self.bad_events / allowed_bad_events
        return max(0.0, min(100.0, round((1.0 - consumed_ratio) * 100.0, 2)))

    @property
    def is_breached(self) -> bool:
        if self.total_events == 0:
            return False
        allowed_bad_events = self.total_events * (self.error_budget_percentage / 100.0)
        return self.bad_events > allowed_bad_events


class SLORegistry:
    """Thread-safe SRE registry tracking active SLO performance and alerting thresholds."""

    def __init__(self):
        self._lock = threading.Lock()
        self._slos: Dict[str, ServiceLevelObjective] = {
            "api_availability": ServiceLevelObjective(
                id="api_availability",
                name="API Control Plane Availability",
                description="Proportion of successful HTTP requests without 5xx server errors",
                target_percentage=99.9,
                time_window_days=30,
                sli_measurement_unit="percentage",
                error_budget_percentage=0.1,
                alert_burn_rate_1h=14.4,  # 2% budget in 1 hour
            ),
            "sweep_latency_p95": ServiceLevelObjective(
                id="sweep_latency_p95",
                name="4K Classroom Sweep Inference Latency (P95)",
                description="Proportion of 4K sweep frame analyses completing within 2500ms",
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
                alert_burn_rate_1h=0.0,  # Zero-tolerance
            ),
            "biometric_retention_purge": ServiceLevelObjective(
                id="biometric_retention_purge",
                name="Biometric Deletion SLA (DPDP Act)",
                description="Proportion of revoked biometric records permanently wiped within 24 hours",
                target_percentage=100.0,
                time_window_days=30,
                sli_measurement_unit="percentage",
                error_budget_percentage=0.0,
                alert_burn_rate_1h=0.0,
            ),
            "false_accept_rate": ServiceLevelObjective(
                id="false_accept_rate",
                name="False Acceptance Rate (FAR)",
                description="Proportion of unauthorized face sightings matched to incorrect enrolled identities",
                target_percentage=99.999,
                time_window_days=30,
                sli_measurement_unit="percentage",
                error_budget_percentage=0.001,
                alert_burn_rate_1h=1.0,
            ),
        }

    def record_event(self, slo_id: str, is_bad: bool = False) -> None:
        with self._lock:
            if slo_id in self._slos:
                slo = self._slos[slo_id]
                slo.total_events += 1
                if is_bad:
                    slo.bad_events += 1
                good_events = slo.total_events - slo.bad_events
                slo.current_performance = round((good_events / slo.total_events) * 100.0, 3)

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
            return {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "total_slos": len(self._slos),
                "breached_slos": breached_count,
                "overall_health": "HEALTHY" if breached_count == 0 else "ERROR_BUDGET_EXHAUSTED",
                "objectives": slos_data,
            }

    @staticmethod
    def _serialize_slo(slo: ServiceLevelObjective) -> Dict[str, Any]:
        return {
            "id": slo.id,
            "name": slo.name,
            "description": slo.description,
            "target_percentage": slo.target_percentage,
            "error_budget_percentage": slo.error_budget_percentage,
            "current_performance": slo.current_performance,
            "total_events": slo.total_events,
            "bad_events": slo.bad_events,
            "remaining_budget_percentage": slo.remaining_budget_percentage,
            "is_breached": slo.is_breached,
            "status": "PASSING" if not slo.is_breached else "BREACHED",
        }


# Singleton registry instance
slo_registry = SLORegistry()
