"""Local ONNX privacy provider: YuNet face detector (MIT, OpenCV Zoo) + HOG people detector.

Available when ``MODELS_DIR/face_detection_yunet_2023mar.onnx`` exists and loads
(``python -m app.scripts.download_models --only yunet``).
"""

from __future__ import annotations

import numpy as np

from app.ai.base import Detection, PrivacyProvider
from app.ai.licenses import commercial_status, enforce_commercial_license
from app.ai.privacy.detectors import corroborate_persons, detect_faces_yunet, detect_persons_hog, yunet_status
from app.ai.registry import register_provider


@register_provider
class YuNetPrivacyProvider(PrivacyProvider):
    name = "yunet"
    priority = 50
    models = ["yunet", "opencv"]

    def is_available(self) -> tuple[bool, str]:
        ok, reason = commercial_status("yunet")
        if not ok:
            return False, reason
        return yunet_status()

    def detect(self, image: np.ndarray) -> list[Detection]:
        enforce_commercial_license("yunet")
        faces = detect_faces_yunet(image)
        return faces + corroborate_persons(detect_persons_hog(image), faces)
