"""CPU privacy provider: Haar face cascades + HOG people detector (always available fallback)."""

from __future__ import annotations

import numpy as np

from app.ai.base import Detection, PrivacyProvider
from app.ai.privacy.detectors import corroborate_persons, detect_faces_haar, detect_persons_hog, haar_available
from app.ai.registry import register_provider


@register_provider
class HaarPrivacyProvider(PrivacyProvider):
    name = "haar"
    priority = 10
    models = ["opencv"]

    def is_available(self) -> tuple[bool, str]:
        return haar_available()

    def detect(self, image: np.ndarray) -> list[Detection]:
        faces = detect_faces_haar(image)
        return faces + corroborate_persons(detect_persons_hog(image), faces)
