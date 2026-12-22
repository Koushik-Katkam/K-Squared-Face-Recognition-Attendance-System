"""Mandatory prior-art multi-task controls for KATKAM (B6 Hard-Shared, B7 MMoE, B8 PLE)."""

from .hard_shared import KatkamHardShared
from .mmoe import KatkamMMoE
from .ple import KatkamPLE

__all__ = ["KatkamHardShared", "KatkamMMoE", "KatkamPLE"]
