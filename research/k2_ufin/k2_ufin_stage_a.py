"""
K²-UFIN-A — Experimental Stage A Multi-Scale Face Detector & 5-Landmark Head (ML-R17..R20).
Architecture: Lightweight FPN over depthwise-separable backbone producing stride 8/16/32
dense predictions for:
1. Face presence logits [B, N_total, 1]
2. Bounding-box anchor deltas [B, N_total, 4]
3. Five-point facial landmark coordinates [B, N_total, 10] (left eye, right eye, nose, mouth L/R)

Note: Experimental research architecture only. Production runtime uses approved baseline detectors
until independent evaluation and ModelRegistry approval.
"""

from typing import Dict, List, Literal, Tuple
import torch
import torch.nn as nn

from k2_ufin_stage_b import InvertedResidual


class K2UFINStageA(nn.Module):
    """Multi-scale single-stage detector with coupled 5-landmark regression heads."""

    VARIANT_CHANNELS: Dict[str, Tuple[int, int, int, int]] = {
        "nano": (16, 32, 64, 96),
        "small": (24, 48, 96, 144),
        "base": (32, 64, 128, 192),
    }

    def __init__(self, variant: Literal["nano", "small", "base"] = "nano", num_anchors: int = 2):
        super().__init__()
        if variant not in self.VARIANT_CHANNELS:
            raise ValueError(f"Unsupported K2-UFIN-A variant '{variant}'")
        c1, c2, c3, c4 = self.VARIANT_CHANNELS[variant]
        self.variant = variant
        self.num_anchors = num_anchors

        # Stem: HxW -> H/4 x W/4
        self.stem = nn.Sequential(
            nn.Conv2d(3, c1, kernel_size=3, stride=2, padding=1, bias=False),
            nn.BatchNorm2d(c1),
            nn.SiLU(inplace=True),
            InvertedResidual(c1, c2, stride=2, expand_ratio=2),
        )
        # P3 (stride 8)
        self.stage_p3 = nn.Sequential(
            InvertedResidual(c2, c2, stride=2, expand_ratio=2),
            InvertedResidual(c2, c2, stride=1, expand_ratio=2),
        )
        # P4 (stride 16)
        self.stage_p4 = nn.Sequential(
            InvertedResidual(c2, c3, stride=2, expand_ratio=2),
            InvertedResidual(c3, c3, stride=1, expand_ratio=2),
        )
        # P5 (stride 32)
        self.stage_p5 = nn.Sequential(
            InvertedResidual(c3, c4, stride=2, expand_ratio=2),
            InvertedResidual(c4, c4, stride=1, expand_ratio=2),
        )

        # Lightweight FPN lateral projections to shared width `c2`
        self.lat_p5 = nn.Conv2d(c4, c2, kernel_size=1, bias=False)
        self.lat_p4 = nn.Conv2d(c3, c2, kernel_size=1, bias=False)
        self.lat_p3 = nn.Conv2d(c2, c2, kernel_size=1, bias=False)
        self.upsample = nn.Upsample(scale_factor=2, mode="nearest")

        # Shared multi-scale detection heads
        self.cls_heads = nn.ModuleList([nn.Conv2d(c2, num_anchors * 1, kernel_size=3, padding=1) for _ in range(3)])
        self.box_heads = nn.ModuleList([nn.Conv2d(c2, num_anchors * 4, kernel_size=3, padding=1) for _ in range(3)])
        self.kps_heads = nn.ModuleList([nn.Conv2d(c2, num_anchors * 10, kernel_size=3, padding=1) for _ in range(3)])

    @staticmethod
    def _flatten_head(tensor: torch.Tensor, per_anchor_dims: int) -> torch.Tensor:
        b, _, h, w = tensor.shape
        out = tensor.permute(0, 2, 3, 1).contiguous()
        return out.view(b, -1, per_anchor_dims)

    def forward(self, x: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        s0 = self.stem(x)
        c3 = self.stage_p3(s0)
        c4 = self.stage_p4(c3)
        c5 = self.stage_p5(c4)

        p5 = self.lat_p5(c5)
        p4 = self.lat_p4(c4) + self.upsample(p5)
        p3 = self.lat_p3(c3) + self.upsample(p4)

        cls_list: List[torch.Tensor] = []
        box_list: List[torch.Tensor] = []
        kps_list: List[torch.Tensor] = []

        for idx, feat in enumerate((p3, p4, p5)):
            cls_list.append(self._flatten_head(self.cls_heads[idx](feat), 1))
            box_list.append(self._flatten_head(self.box_heads[idx](feat), 4))
            kps_list.append(self._flatten_head(self.kps_heads[idx](feat), 10))

        return (
            torch.cat(cls_list, dim=1),
            torch.cat(box_list, dim=1),
            torch.cat(kps_list, dim=1),
        )
