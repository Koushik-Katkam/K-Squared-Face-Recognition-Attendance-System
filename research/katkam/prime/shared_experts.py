"""Heterogeneous shared feature experts (Local Texture CDC, Spatial Geometry, Semantic Identity)."""

from __future__ import annotations

import torch
import torch.nn as nn

from ..blocks import CentralDifferenceConv2d, ConvBNAct, InvertedResidualBlock, SqueezeExcite


class LocalTextureExpert(nn.Module):
    """High-frequency texture specialist using Central Difference Convolution."""

    def __init__(self, in_ch: int, out_dim: int, theta: float = 0.7) -> None:
        super().__init__()
        self.net = nn.Sequential(
            CentralDifferenceConv2d(in_ch, out_dim // 2, kernel_size=3, stride=2, padding=1, theta=theta),
            nn.BatchNorm2d(out_dim // 2),
            nn.SiLU(inplace=True),
            CentralDifferenceConv2d(out_dim // 2, out_dim, kernel_size=3, stride=2, padding=1, theta=theta),
            nn.BatchNorm2d(out_dim),
            nn.SiLU(inplace=True),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class SpatialGeometryExpert(nn.Module):
    """Coordinate-aware spatial geometry expert using CoordConv channels + channel attention."""

    def __init__(self, in_ch: int, out_dim: int) -> None:
        super().__init__()
        self.conv = nn.Sequential(
            ConvBNAct(in_ch + 2, out_dim // 2, kernel_size=3, stride=2, act="silu"),
            ConvBNAct(out_dim // 2, out_dim, kernel_size=3, stride=2, act="silu"),
            SqueezeExcite(out_dim),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, _, h, w = x.shape
        if h > 1:
            ys = torch.arange(h, device=x.device, dtype=torch.float32) * (2.0 / float(h - 1)) - 1.0
        else:
            ys = torch.zeros(h, device=x.device, dtype=torch.float32)
        if w > 1:
            xs = torch.arange(w, device=x.device, dtype=torch.float32) * (2.0 / float(w - 1)) - 1.0
        else:
            xs = torch.zeros(w, device=x.device, dtype=torch.float32)
        yy = ys.to(dtype=x.dtype).view(1, 1, h, 1).expand(b, 1, h, w)
        xx = xs.to(dtype=x.dtype).view(1, 1, 1, w).expand(b, 1, h, w)
        return self.conv(torch.cat([x, xx, yy], dim=1))


class SemanticIdentityExpert(nn.Module):
    """Compact semantic representation expert using inverted residuals + SE."""

    def __init__(self, in_ch: int, out_dim: int) -> None:
        super().__init__()
        self.net = nn.Sequential(
            InvertedResidualBlock(in_ch, out_dim // 2, stride=2, expand_ratio=2),
            InvertedResidualBlock(out_dim // 2, out_dim, stride=2, expand_ratio=3),
            SqueezeExcite(out_dim),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class HeterogeneousSharedExperts(nn.Module):
    """Library of heterogeneous experts supporting genuinely selective execution."""

    NAMES: tuple[str, ...] = ("texture", "geometry", "semantic")

    def __init__(self, in_ch: int = 128, out_dim: int = 256) -> None:
        super().__init__()
        self.experts = nn.ModuleList([
            LocalTextureExpert(in_ch, out_dim),
            SpatialGeometryExpert(in_ch, out_dim),
            SemanticIdentityExpert(in_ch, out_dim),
        ])
        self.out_dim = out_dim

    def __len__(self) -> int:
        return len(self.experts)

    def run_expert(self, index: int, shared_feat: torch.Tensor) -> torch.Tensor:
        return self.experts[index](shared_feat)

    def forward_selected(self, shared_feat: torch.Tensor, active_indices: set[int]) -> dict[int, torch.Tensor]:
        """Execute ONLY the experts requested in active_indices (true sparse compute savings)."""
        return {idx: self.experts[idx](shared_feat) for idx in sorted(active_indices)}

    def forward(self, shared_feat: torch.Tensor) -> torch.Tensor:
        return torch.stack([exp(shared_feat) for exp in self.experts], dim=1)
