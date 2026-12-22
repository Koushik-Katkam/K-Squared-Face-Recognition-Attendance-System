"""KATKAM Recognition Specialist — deep inverted-residual + SE + GDC/GAP + ArcFace."""

from __future__ import annotations

import math

import torch
import torch.nn as nn
import torch.nn.functional as F

from ..blocks import ConvBNAct, InvertedResidualBlock, SqueezeExcite, l2_normalize


class KatkamRecognitionSpecialist(nn.Module):
    """
    Full-capacity compact identity embedding specialist (~5–6M params depending on width/dim).
    Supports configurable 128-D / 256-D / 512-D embeddings and GDC vs GAP ablation.
    """

    def __init__(
        self,
        embedding_dim: int = 256,
        widths: tuple[int, int, int, int] = (64, 128, 256, 512),
        repeats: tuple[int, int, int] = (3, 4, 3),
        use_gdc: bool = True,
        use_se: bool = True,
    ) -> None:
        super().__init__()
        if embedding_dim <= 0:
            raise ValueError("embedding_dim must be positive.")
        w0, w1, w2, w3 = widths
        self.embedding_dim = embedding_dim
        self.use_gdc = use_gdc

        self.stem = nn.Sequential(
            ConvBNAct(3, w0, kernel_size=3, stride=2, act="prelu"),
            ConvBNAct(w0, w0, kernel_size=3, stride=1, groups=w0, act="prelu"),
        )
        self.stage1 = self._make_stage(w0, w1, repeats[0], first_expand=2, use_se=use_se)
        self.stage2 = self._make_stage(w1, w2, repeats[1], first_expand=4, use_se=use_se)
        self.stage3 = self._make_stage(w2, w3, repeats[2], first_expand=4, use_se=use_se)
        self.conv_last = ConvBNAct(w3, w3, kernel_size=1, stride=1, act="prelu")

        if use_gdc:
            self.pool: nn.Module = nn.Sequential(
                nn.Conv2d(w3, w3, kernel_size=7, stride=1, padding=0, groups=w3, bias=False),
                nn.BatchNorm2d(w3),
            )
        else:
            self.pool = nn.Sequential(
                nn.AdaptiveAvgPool2d(1),
                nn.BatchNorm2d(w3),
            )

        self.proj = nn.Linear(w3, embedding_dim, bias=False)
        self.proj_bn = nn.BatchNorm1d(embedding_dim)
        self.feature_dim = w3

    @staticmethod
    def _make_stage(in_ch: int, out_ch: int, blocks: int, first_expand: int, use_se: bool) -> nn.Sequential:
        layers: list[nn.Module] = [InvertedResidualBlock(in_ch, out_ch, stride=2, expand_ratio=first_expand)]
        for _ in range(blocks - 1):
            layers.append(InvertedResidualBlock(out_ch, out_ch, stride=1, expand_ratio=2))
        if use_se:
            layers.append(SqueezeExcite(out_ch))
        return nn.Sequential(*layers)

    def extract_features(self, x: torch.Tensor) -> torch.Tensor:
        h = self.stem(x)
        h = self.stage1(h)
        h = self.stage2(h)
        h = self.stage3(h)
        h = self.conv_last(h)
        if h.shape[-2:] != (7, 7) and self.use_gdc:
            h = F.adaptive_avg_pool2d(h, (7, 7))
        return self.pool(h).flatten(1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        feat = self.extract_features(x)
        return l2_normalize(self.proj_bn(self.proj(feat)))


class ArcFaceHead(nn.Module):
    """Additive angular margin classification head (training only; not enrolled roster)."""

    def __init__(self, embedding_dim: int, num_classes: int, scale: float = 64.0, margin: float = 0.5) -> None:
        super().__init__()
        self.weight = nn.Parameter(torch.empty(num_classes, embedding_dim))
        nn.init.xavier_uniform_(self.weight)
        self.scale = float(scale)
        self.set_margin(margin)

    def set_margin(self, margin: float) -> None:
        self.margin = float(margin)
        self.cos_m = math.cos(self.margin)
        self.sin_m = math.sin(self.margin)
        self.th = math.cos(math.pi - self.margin)
        self.mm = math.sin(math.pi - self.margin) * self.margin

    def forward(self, embeddings: torch.Tensor, labels: torch.Tensor) -> torch.Tensor:
        cosine = F.linear(l2_normalize(embeddings), l2_normalize(self.weight)).clamp(-1.0 + 1e-7, 1.0 - 1e-7)
        sine = torch.sqrt((1.0 - cosine * cosine).clamp_min(1e-7))
        phi = cosine * self.cos_m - sine * self.sin_m
        phi = torch.where(cosine > self.th, phi, cosine - self.mm)
        one_hot = F.one_hot(labels, num_classes=cosine.shape[1]).to(cosine.dtype)
        logits = one_hot * phi + (1.0 - one_hot) * cosine
        return logits * self.scale


class RelationalDistillationLoss(nn.Module):
    """Batch pairwise Gram-matrix MSE distillation loss (works across different embedding dims)."""

    def forward(self, student_embs: torch.Tensor, teacher_embs: torch.Tensor) -> torch.Tensor:
        es = l2_normalize(student_embs)
        et = l2_normalize(teacher_embs.detach())
        gram_s = es @ es.t()
        gram_t = et @ et.t()
        return F.mse_loss(gram_s, gram_t)
