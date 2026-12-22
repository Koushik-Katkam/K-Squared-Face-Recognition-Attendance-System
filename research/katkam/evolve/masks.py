"""RigL-style dynamic sparse mask scheduler maintaining a fixed nonzero parameter budget."""

from __future__ import annotations

import torch
import torch.nn as nn


class DynamicSparseMaskScheduler:
    """
    Maintains binary masks over 2D/4D weight tensors during offline training:
    periodically prunes lowest-magnitude active weights and regrows highest-gradient
    inactive weights while preserving exact nonzero parameter count.
    Freeze masks before ONNX export — never rewire in production.
    """

    def __init__(self, model: nn.Module, sparsity: float = 0.5, drop_fraction: float = 0.2) -> None:
        if not (0.0 <= sparsity < 1.0):
            raise ValueError("sparsity must lie in [0, 1).")
        if not (0.0 < drop_fraction < 1.0):
            raise ValueError("drop_fraction must lie in (0, 1).")
        self.sparsity = float(sparsity)
        self.drop_fraction = float(drop_fraction)
        self.masks: dict[str, torch.Tensor] = {}
        self.params: dict[str, nn.Parameter] = {}
        self._init_masks(model)

    def _init_masks(self, model: nn.Module) -> None:
        for name, param in model.named_parameters():
            if not param.requires_grad or param.ndim < 2:
                continue
            numel = param.numel()
            k_keep = max(1, int(round(numel * (1.0 - self.sparsity))))
            flat_abs = param.detach().abs().reshape(-1)
            threshold = torch.topk(flat_abs, k=k_keep, largest=True).values[-1]
            mask = (param.detach().abs() >= threshold).to(param.dtype)
            # Enforce exact k_keep on ties.
            excess = int(mask.sum().item()) - k_keep
            if excess > 0:
                eq_idx = torch.nonzero((param.detach().abs() == threshold).reshape(-1)).squeeze(-1)[:excess]
                mask.reshape(-1)[eq_idx] = 0.0
            self.masks[name] = mask.to(param.device)
            self.params[name] = param
        self.apply_masks()

    @torch.no_grad()
    def apply_masks(self) -> None:
        for name, param in self.params.items():
            param.mul_(self.masks[name].to(param.device, param.dtype))

    @torch.no_grad()
    def step_rewire(self) -> dict[str, int]:
        """Prune lowest-magnitude active weights and regrow equal count by gradient magnitude."""
        rewired_counts: dict[str, int] = {}
        for name, param in self.params.items():
            if param.grad is None:
                continue
            mask = self.masks[name].to(param.device)
            active_idx = torch.nonzero(mask.reshape(-1) > 0).squeeze(-1)
            inactive_idx = torch.nonzero(mask.reshape(-1) == 0).squeeze(-1)
            if active_idx.numel() == 0 or inactive_idx.numel() == 0:
                continue
            k_swap = min(
                active_idx.numel(),
                inactive_idx.numel(),
                max(1, int(round(active_idx.numel() * self.drop_fraction))),
            )
            flat_w = param.detach().abs().reshape(-1)
            flat_g = param.grad.detach().abs().reshape(-1)

            drop_local = torch.topk(flat_w[active_idx], k=k_swap, largest=False).indices
            grow_local = torch.topk(flat_g[inactive_idx], k=k_swap, largest=True).indices

            flat_m = mask.reshape(-1)
            flat_m[active_idx[drop_local]] = 0.0
            flat_m[inactive_idx[grow_local]] = 1.0
            param.reshape(-1)[inactive_idx[grow_local]] = 0.0
            self.masks[name] = mask
            rewired_counts[name] = k_swap
        self.apply_masks()
        return rewired_counts

    def active_fraction(self) -> float:
        total = sum(m.numel() for m in self.masks.values())
        active = sum(int(m.sum().item()) for m in self.masks.values())
        return float(active / total) if total > 0 else 0.0

    def state_dict(self) -> dict[str, object]:
        """Serialize masks and hyperparameters for deterministic checkpoint resume."""
        return {
            "sparsity": self.sparsity,
            "drop_fraction": self.drop_fraction,
            "masks": {name: mask.detach().cpu().clone() for name, mask in self.masks.items()},
        }

    def load_state_dict(self, state: dict[str, object]) -> None:
        """Restore masks strictly (fail closed on missing keys or shape mismatch) and apply."""
        saved_masks = state.get("masks")
        if not isinstance(saved_masks, dict):
            raise ValueError("Mask scheduler state_dict missing 'masks' dict.")
        missing = sorted(set(self.masks.keys()) - set(saved_masks.keys()))
        if missing:
            raise ValueError(f"Mask scheduler checkpoint missing parameter masks: {missing}")
        self.sparsity = float(state.get("sparsity", self.sparsity))
        self.drop_fraction = float(state.get("drop_fraction", self.drop_fraction))
        for name, param in self.params.items():
            restored = saved_masks[name]
            if tuple(restored.shape) != tuple(param.shape):
                raise ValueError(
                    f"Mask shape mismatch for '{name}': expected {tuple(param.shape)}, got {tuple(restored.shape)}."
                )
            self.masks[name] = restored.to(device=param.device, dtype=param.dtype)
        self.apply_masks()
