"""KATKAM-EVOLVE — Dynamic sparse training masks, route budgets, and compatibility checks (B11)."""

from .compatibility import CompatibilityReport, check_route_embedding_compatibility
from .masks import DynamicSparseMaskScheduler
from .route_budget import RouteBudgetConfig, check_route_budget

__all__ = [
    "CompatibilityReport",
    "DynamicSparseMaskScheduler",
    "RouteBudgetConfig",
    "check_route_budget",
    "check_route_embedding_compatibility",
]
