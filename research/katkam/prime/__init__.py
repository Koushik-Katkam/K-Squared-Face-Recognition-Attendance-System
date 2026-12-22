"""KATKAM-PRIME — Private specialists + heterogeneous shared experts + utility sparse routing."""

from .fusion import TaskFusion
from .losses import (
    KatkamPrimeLoss,
    apply_pcgrad,
    compute_gradient_cosine_matrix,
    expert_load_balance_loss,
)
from .model import KatkamPrime
from .private_towers import PrivateTaskTowers
from .router import UtilityBudgetRouter
from .shared_experts import HeterogeneousSharedExperts
from .utility_targets import compute_counterfactual_utility

__all__ = [
    "HeterogeneousSharedExperts",
    "KatkamPrime",
    "KatkamPrimeLoss",
    "PrivateTaskTowers",
    "TaskFusion",
    "UtilityBudgetRouter",
    "apply_pcgrad",
    "compute_counterfactual_utility",
    "compute_gradient_cosine_matrix",
    "expert_load_balance_loss",
]
