"""
KATKAM — Experimental Multi-Specialist Neural Architecture Family.
Unified, modular research implementation spanning:
- Independent task specialists (Detector, Landmarks, Recognition, Quality, PAD, Temporal)
- Mandatory prior-art controls (Hard-Shared, MMoE, PLE)
- KATKAM-PRIME (private towers + heterogeneous shared experts + counterfactual utility sparse routing)
- KATKAM-EVOLVE (RigL-style dynamic sparse training + static-route export + compatibility checks)
- KATKAM-GENESIS (bounded evolutionary config search with synthetic compute-credit ledger)

Research-only. Zero production approval. Never touches research/k2_ufin/.
"""

__model_family__ = "katkam"
__version__ = "0.1.0-experimental"
__production_approved__ = False
