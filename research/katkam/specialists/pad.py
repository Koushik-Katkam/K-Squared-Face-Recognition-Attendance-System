"""Standalone Presentation Attack Detection (PAD) specialist — CDC texture + 2D FFT spectrum."""

from __future__ import annotations

import torch
import torch.nn as nn

from ..blocks import CentralDifferenceConv2d, ConvBNAct


class KatkamPADSpecialist(nn.Module):
    """
    Dual-stream anti-spoofing specialist preserving fine acquisition/display artifacts:
    - Spatial texture stream: Central Difference Convolutions (CDC)
    - Frequency stream: log-magnitude 2D FFT spectrum CNN (detects moire / halftone / replay)
    """

    def __init__(self, base_width: int = 32, theta: float = 0.7) -> None:
        super().__init__()
        self.spatial_stream = nn.Sequential(
            CentralDifferenceConv2d(3, base_width, kernel_size=3, stride=2, padding=1, theta=theta),
            nn.BatchNorm2d(base_width),
            nn.SiLU(inplace=True),
            CentralDifferenceConv2d(base_width, base_width * 2, kernel_size=3, stride=2, padding=1, theta=theta),
            nn.BatchNorm2d(base_width * 2),
            nn.SiLU(inplace=True),
            CentralDifferenceConv2d(base_width * 2, base_width * 4, kernel_size=3, stride=2, padding=1, theta=theta),
            nn.BatchNorm2d(base_width * 4),
            nn.SiLU(inplace=True),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )
        self.freq_stream = nn.Sequential(
            ConvBNAct(3, base_width, kernel_size=3, stride=2, act="silu"),
            ConvBNAct(base_width, base_width * 2, kernel_size=3, stride=2, act="silu"),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
        )
        fused_dim = base_width * 4 + base_width * 2
        self.classifier = nn.Sequential(
            nn.Linear(fused_dim, 64),
            nn.SiLU(inplace=True),
            nn.Dropout(0.15),
            nn.Linear(64, 2),  # [bona_fide_logit, attack_logit]
        )

    @staticmethod
    def _fft_log_magnitude(x: torch.Tensor) -> torch.Tensor:
        fft = torch.fft.fft2(x.float(), norm="ortho")
        fft_shifted = torch.fft.fftshift(fft, dim=(-2, -1))
        mag = torch.log1p(torch.abs(fft_shifted))
        return mag.to(x.dtype)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        s_feat = self.spatial_stream(x)
        f_feat = self.freq_stream(self._fft_log_magnitude(x))
        return self.classifier(torch.cat([s_feat, f_feat], dim=1))
