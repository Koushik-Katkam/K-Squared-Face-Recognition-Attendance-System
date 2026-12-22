"""Independent task-specific specialist networks for KATKAM (Idea 1 / B5)."""

from .detector import DETECTOR_VARIANTS, KatkamDetector
from .landmarks import KatkamLandmarkSpecialist
from .pad import KatkamPADSpecialist
from .quality import KatkamQualitySpecialist
from .recognition import ArcFaceHead, KatkamRecognitionSpecialist, RelationalDistillationLoss
from .temporal import KatkamTemporalSpecialist

__all__ = [
    "ArcFaceHead",
    "DETECTOR_VARIANTS",
    "KatkamDetector",
    "KatkamLandmarkSpecialist",
    "KatkamPADSpecialist",
    "KatkamQualitySpecialist",
    "KatkamRecognitionSpecialist",
    "KatkamTemporalSpecialist",
    "RelationalDistillationLoss",
]
