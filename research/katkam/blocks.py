"""Shared building blocks for KATKAM neural networks (Inverted Residual, CDC, SE, GDC)."""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


class InvertedResidualBlock(nn.Module):
    """MobileNetV2 / MobileFaceNet inverted residual bottleneck with PReLU."""

    def __init__(self, in_channels: int, out_channels: int, stride: int = 1, expand_ratio: int = 2) -> None:
        super().__init__()
        if stride not in (1, 2):
            raise ValueError(f"Unsupported stride {stride}; expected 1 or 2.")
        self.use_residual = stride == 1 and in_channels == out_channels
        hidden = max(out_channels, int(round(in_channels * expand_ratio)))

        layers: list[nn.Module] = []
        if expand_ratio != 1:
            layers.extend([
                nn.Conv2d(in_channels, hidden, kernel_size=1, bias=False),
                nn.BatchNorm2d(hidden),
                nn.PReLU(hidden),
            ])
        layers.extend([
            nn.Conv2d(hidden, hidden, kernel_size=3, stride=stride, padding=1, groups=hidden, bias=False),
            nn.BatchNorm2d(hidden),
            nn.PReLU(hidden),
            nn.Conv2d(hidden, out_channels, kernel_size=1, bias=False),
            nn.BatchNorm2d(out_channels),
        ])
        self.block = nn.Sequential(*layers)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = self.block(x)
        return x + out if self.use_residual else out


class CentralDifferenceConv2d(nn.Module):
    """
    Central Difference Convolution (CDConv) for fine-grained anti-spoofing texture cues.
    Combines vanilla spatial convolution with central-gradient difference term controlled by theta.
    """

    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        kernel_size: int = 3,
        stride: int = 1,
        padding: int = 1,
        groups: int = 1,
        theta: float = 0.7,
        bias: bool = False,
    ) -> None:
        super().__init__()
        self.conv = nn.Conv2d(
            in_channels, out_channels, kernel_size=kernel_size,
            stride=stride, padding=padding, groups=groups, bias=bias,
        )
        self.theta = float(theta)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out_normal = self.conv(x)
        if self.theta == 0.0:
            return out_normal
        # Sum over spatial kernel dims to compute central-difference adjustment.
        kernel_diff = self.conv.weight.sum(dim=(2, 3), keepdim=True)
        out_diff = F.conv2d(
            input=x,
            weight=kernel_diff,
            bias=None,
            stride=self.conv.stride,
            padding=0,
            groups=self.conv.groups,
        )
        return out_normal - self.theta * out_diff


class SqueezeExcite(nn.Module):
    """Channel attention block for feature recalibration."""

    def __init__(self, channels: int, reduction: int = 4) -> None:
        super().__init__()
        mid = max(8, channels // reduction)
        self.fc = nn.Sequential(
            nn.AdaptiveAvgPool2d(1),
            nn.Conv2d(channels, mid, kernel_size=1),
            nn.SiLU(inplace=True),
            nn.Conv2d(mid, channels, kernel_size=1),
            nn.Sigmoid(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x * self.fc(x)


class ConvBNAct(nn.Module):
    """Standard Conv2d + BatchNorm2d + PReLU/SiLU block."""

    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        kernel_size: int = 3,
        stride: int = 1,
        padding: int | None = None,
        groups: int = 1,
        act: str = "prelu",
    ) -> None:
        super().__init__()
        pad = kernel_size // 2 if padding is None else padding
        self.conv = nn.Conv2d(in_channels, out_channels, kernel_size, stride=stride, padding=pad, groups=groups, bias=False)
        self.bn = nn.BatchNorm2d(out_channels)
        if act == "prelu":
            self.act: nn.Module = nn.PReLU(out_channels)
        elif act == "silu":
            self.act = nn.SiLU(inplace=True)
        elif act == "none":
            self.act = nn.Identity()
        else:
            raise ValueError(f"Unsupported activation '{act}'.")

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.act(self.bn(self.conv(x)))


def count_trainable_parameters(module: nn.Module) -> int:
    """Return total number of trainable scalar parameters."""
    return sum(p.numel() for p in module.parameters() if p.requires_grad)


def l2_normalize(x: torch.Tensor, eps: float = 1e-12) -> torch.Tensor:
    """Safe unit-hypersphere normalization."""
    return x / x.norm(dim=-1, keepdim=True).clamp_min(eps)
